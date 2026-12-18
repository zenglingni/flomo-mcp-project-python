/**
 * Langfuse 追踪封装（v6 / OpenTelemetry 版）。
 *
 * 背景：Langfuse v4 服务端已下线旧的 `/api/public/ingestion` 观测写入（仅保留 score），
 * 观测数据必须走 OpenTelemetry（`/api/public/otel/v1/traces`）。
 * 因此这里使用官方当前一代 SDK：
 *   - @langfuse/otel    → LangfuseSpanProcessor（OTLP 导出）
 *   - @langfuse/tracing → startActiveObservation / startObservation / propagateAttributes
 *   - @langfuse/client  → 评分写入与 trace URL 查询
 *
 * 设计目标：
 * - 对业务侧保持简单语义：runTrace / span / event / score；
 * - 统一注入 environment、release、userId/sessionId/tags/metadata；
 * - span 异常自动标记 ERROR + statusMessage；
 * - flush / shutdown 收口，避免进程退出丢批次。
 */
import { LangfuseClient } from "@langfuse/client";
import { LangfuseSpanProcessor } from "@langfuse/otel";
import {
  getActiveTraceId,
  propagateAttributes,
  startActiveObservation,
  startObservation,
} from "@langfuse/tracing";
import { NodeSDK } from "@opentelemetry/sdk-node";

import { maskSecret, type LangfuseConfig } from "./config.js";
import type { Logger } from "./logger.js";

export interface TraceOptions {
  name: string;
  input?: unknown;
  userId?: string;
  sessionId?: string;
  metadata?: Record<string, unknown>;
  tags?: string[];
}

export interface SpanOptions {
  input?: unknown;
  metadata?: Record<string, unknown>;
}

export interface EventOptions {
  input?: unknown;
  output?: unknown;
  metadata?: Record<string, unknown>;
  level?: "DEBUG" | "DEFAULT" | "WARNING" | "ERROR";
  statusMessage?: string;
}

export interface ScoreOptions {
  name: string;
  value: number;
  comment?: string;
}

/** 业务侧拿到的 Trace 句柄：span / event / score / finish。 */
export interface TraceHandle {
  readonly traceId: string;
  span<T>(name: string, fn: () => Promise<T>, options?: SpanOptions): Promise<T>;
  event(name: string, options?: EventOptions): void;
  score(options: ScoreOptions): void;
  finish(output?: unknown): void;
}

export interface TraceRunResult<T> {
  result: T;
  traceId: string;
  traceUrl: string;
}

export interface ConnectionCheck {
  ok: boolean;
  host: string;
  status?: number;
  message: string;
  skipped?: boolean;
}

export class TracingClient {
  private readonly config: LangfuseConfig;
  private readonly logger: Logger;
  /** 评分与 trace URL 走 REST 客户端 */
  private readonly restClient: LangfuseClient;
  private readonly processor?: LangfuseSpanProcessor;
  private readonly sdk?: NodeSDK;

  constructor(config: LangfuseConfig, logger: Logger) {
    this.config = config;
    this.logger = logger.child({ module: "tracing" });

    this.restClient = new LangfuseClient({
      publicKey: config.publicKey,
      secretKey: config.secretKey,
      baseUrl: config.host,
    });

    if (config.enabled) {
      this.processor = new LangfuseSpanProcessor({
        publicKey: config.publicKey,
        secretKey: config.secretKey,
        baseUrl: config.host,
        flushAt: config.flushAt,
        // 注意：ots 配置是「秒」，本项目配置是「毫秒」
        flushInterval: Math.max(1, Math.round(config.flushInterval / 1000)),
      });
      // 用 NodeSDK 注册 OTel provider：内部会把 span 交给 LangfuseSpanProcessor 导出
      this.sdk = new NodeSDK({ spanProcessors: [this.processor] });
      this.sdk.start();
    }

    this.logger.info("Langfuse 客户端初始化完成", {
      host: config.host,
      enabled: config.enabled,
      transport: "otlp",
      publicKey: maskSecret(config.publicKey),
    });
  }

  /**
   * 执行一条 Trace：内部创建一个根 span，并注入 traceName / userId / sessionId 等属性。
   *
   * 返回 traceId 与控制台 URL，方便示例与测试直接引用。
   */
  async runTrace<T>(options: TraceOptions, fn: (trace: TraceHandle) => Promise<T>): Promise<TraceRunResult<T>> {
    if (!this.config.enabled) {
      // 关闭上报时保持业务可运行：不创建 OTel span，只返回一个仅本地的 traceId
      const trace = this.createNoopTrace(`disabled-${Date.now()}`);
      const result = await fn(trace);
      return { result, traceId: trace.traceId, traceUrl: "" };
    }

    let capturedTraceId = "";
    const result = await propagateAttributes(
      {
        traceName: options.name,
        userId: options.userId,
        sessionId: options.sessionId,
        tags: options.tags,
        metadata: options.metadata,
        version: this.config.release,
        environment: this.config.environment,
      },
      () =>
        startActiveObservation(
          options.name,
          async (root) => {
            capturedTraceId = getActiveTraceId() ?? "";
            root.update({ input: options.input, metadata: options.metadata });

            const trace = this.createTraceHandle(capturedTraceId, root);
            try {
              const output = await fn(trace);
              return output;
            } catch (error) {
              const message = error instanceof Error ? error.message : String(error);
              root.update({ level: "ERROR", statusMessage: message });
              this.logger.error("trace 执行失败", { traceId: capturedTraceId, error: message });
              throw error;
            }
          },
          { asType: "span" },
        ),
    );

    return {
      result,
      traceId: capturedTraceId,
      traceUrl: await this.traceUrl(capturedTraceId),
    };
  }

  /** 组装业务句柄：span 嵌套依赖 OTel 的 active context，天然形成父子关系。 */
  private createTraceHandle(traceId: string, root: { update: (attributes: any) => void }): TraceHandle {
    return {
      traceId,
      span: async <T>(name: string, fn: () => Promise<T>, spanOptions?: SpanOptions): Promise<T> => {
        return startActiveObservation(
          name,
          async (span) => {
            span.update({ input: spanOptions?.input, metadata: spanOptions?.metadata });
            const startedAt = Date.now();
            try {
              const output = await fn();
              span.update({ output, metadata: { durationMs: Date.now() - startedAt } });
              return output;
            } catch (error) {
              const message = error instanceof Error ? error.message : String(error);
              span.update({
                level: "ERROR",
                statusMessage: message,
                metadata: { durationMs: Date.now() - startedAt },
              });
              this.logger.error("span 执行失败", { span: name, traceId, error: message });
              throw error;
            }
          },
          { asType: "span" },
        );
      },
      event: (name: string, eventOptions: EventOptions = {}) => {
        // event 在 v6 中自动结束，无需显式 end()
        startObservation(
          name,
          {
            input: eventOptions.input,
            output: eventOptions.output,
            metadata: eventOptions.metadata,
            level: eventOptions.level ?? "DEFAULT",
            statusMessage: eventOptions.statusMessage,
          },
          { asType: "event" },
        );
        this.logger.debug("event 已记录", { event: name, traceId });
      },
      score: (scoreOptions: ScoreOptions) => {
        this.restClient.score.create({
          traceId,
          environment: this.config.environment,
          name: scoreOptions.name,
          value: scoreOptions.value,
          comment: scoreOptions.comment,
        });
        this.logger.debug("score 已入队", { score: scoreOptions.name, traceId });
      },
      finish: (output?: unknown) => root.update({ output }),
    };
  }

  /** 关闭上报时的空实现：保证业务逻辑与日志仍然可运行。 */
  private createNoopTrace(traceId: string): TraceHandle {
    return {
      traceId,
      span: async (_name, fn) => fn(),
      event: () => undefined,
      score: () => undefined,
      finish: () => undefined,
    };
  }

  /** trace 在控制台的访问地址（异步：需要走 REST API 拼装）。 */
  async traceUrl(traceId: string): Promise<string> {
    if (!traceId || !this.config.enabled) return "";
    try {
      return await this.restClient.getTraceUrl(traceId);
    } catch (error) {
      this.logger.warn("获取 trace URL 失败", { traceId, error: error instanceof Error ? error.message : String(error) });
      return "";
    }
  }

  /**
   * 连通性校验：打 `/api/public/projects`。
   * 200=可用；401/403=密钥错误；网络异常=地址不可达。
   */
  async verifyConnection(): Promise<ConnectionCheck> {
    if (!this.config.enabled) {
      return { ok: true, host: this.config.host, message: "LANGFUSE_ENABLED=false，已跳过远端校验", skipped: true };
    }
    const auth = Buffer.from(`${this.config.publicKey}:${this.config.secretKey}`).toString("base64");
    try {
      const response = await fetch(`${this.config.host}/api/public/projects`, {
        headers: { Authorization: `Basic ${auth}` },
        signal: AbortSignal.timeout(this.config.requestTimeout),
      });
      if (response.ok) {
        return { ok: true, host: this.config.host, status: response.status, message: "连接成功，密钥有效" };
      }
      const hint = response.status === 401 || response.status === 403 ? "密钥无效或无权访问该项目" : "服务端返回异常状态";
      return { ok: false, host: this.config.host, status: response.status, message: `${hint}（HTTP ${response.status}）` };
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      return { ok: false, host: this.config.host, message: `无法连接 Langfuse：${message}` };
    }
  }

  /** 强制导出所有 span，并冲刷评分队列。 */
  async flush(): Promise<void> {
    if (this.processor) await this.processor.forceFlush();
    await this.restClient.flush();
    this.logger.info("事件已 flush");
  }

  /** 关闭：先 flush 再停止 provider，防止进程退出丢数据。 */
  async shutdown(): Promise<void> {
    if (this.sdk) await this.sdk.shutdown();
    await this.restClient.shutdown();
    this.logger.info("Langfuse 客户端已关闭");
  }
}
