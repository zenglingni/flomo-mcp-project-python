/**
 * 上报链路测试：用本地 Mock OTLP 服务替代 Langfuse 服务端。
 *
 * 为什么改 Mock OTLP：Langfuse v4 服务端已下线旧 ingestion 的观测写入，
 * v6 SDK 通过 `/api/public/otel/v1/traces`（gzip JSON）上报 span。
 *
 * 验证点（对应需求 6「无连接异常或数据丢失」）：
 * 1. 客户端能初始化并成功发起 OTLP 上报（Basic Auth + gzip）；
 * 2. Trace / Span / Event / Score 四类数据都到达；
 * 3. 嵌套 span 的 parentSpanId 正确串联；
 * 4. 自定义属性（userId/sessionId/tags/metadata）完整；
 * 5. 异常链路 level=ERROR + statusMessage 被记录；
 * 6. flush 后无残留、无错误响应。
 */
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { gunzipSync } from "node:zlib";

import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";

import type { LangfuseConfig } from "../src/config.js";
import { createLogger } from "../src/logger.js";
import { runBasicTrace, runCustomAttributes, runErrorTrace, runNestedSpans } from "../src/scenarios.js";
import { TracingClient } from "../src/tracing.js";

type OtlpSpan = {
  traceId: string;
  spanId: string;
  parentSpanId?: string;
  name: string;
  attributes?: { key: string; value: any }[];
};
type OtlpPayload = { resourceSpans?: { scopeSpans: { spans: OtlpSpan[] }[] }[] };

const silentLogger = createLogger("error");
let server: Server;
let baseUrl = "";
let otlpPayloads: OtlpPayload[] = [];
const scorePayloads: any[] = [];
let lastAuthHeader = "";
let lastContentType = "";
/** OTel provider 是进程级单例：整个测试文件复用一个客户端，避免重复注册/关闭互相干扰。 */
let tracing: TracingClient;

/** OTLP 属性值解码：string/bool/int/double/array。 */
function decode(value: any): unknown {
  if (value === undefined) return undefined;
  if ("stringValue" in value) return value.stringValue;
  if ("boolValue" in value) return value.boolValue;
  if ("intValue" in value) return Number(value.intValue);
  if ("doubleValue" in value) return value.doubleValue;
  if ("arrayValue" in value) return (value.arrayValue.values ?? []).map(decode);
  return undefined;
}

function attr(span: OtlpSpan, key: string): unknown {
  return decode(span.attributes?.find((item) => item.key === key)?.value);
}

function spans(): OtlpSpan[] {
  return otlpPayloads.flatMap((payload) =>
    (payload.resourceSpans ?? []).flatMap((resource) => resource.scopeSpans.flatMap((scope) => scope.spans)),
  );
}

function findSpan(name: string): OtlpSpan | undefined {
  return spans().find((span) => span.name === name);
}

async function waitFor(predicate: () => boolean, timeoutMs = 3000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error("等待上报数据超时");
}

function makeConfig(overrides: Partial<LangfuseConfig> = {}): LangfuseConfig {
  return {
    publicKey: "pk-lf-mock-0001",
    secretKey: "sk-lf-mock-0001",
    host: baseUrl,
    enabled: true,
    flushAt: 1, // 立即导出，测试不必等定时器
    flushInterval: 60_000,
    requestTimeout: 5_000,
    environment: "test",
    release: "flomo-langfuse-observability@test",
    ...overrides,
  };
}

beforeAll(async () => {
  server = createServer((req, res) => {
    if (req.method === "GET" && req.url === "/api/public/projects") {
      lastAuthHeader = String(req.headers.authorization ?? "");
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ data: [{ id: "mock-project", name: "mock-project" }] }));
      return;
    }
    const chunks: Buffer[] = [];
    req.on("data", (chunk: Buffer) => chunks.push(chunk));
    req.on("end", () => {
      let raw = Buffer.concat(chunks);
      if (req.headers["content-encoding"] === "gzip") {
        try {
          raw = gunzipSync(raw);
        } catch {
          /* 非 gzip 体直接解析 */
        }
      }
      const text = raw.toString("utf8");
      if (req.method === "POST" && req.url === "/api/public/otel/v1/traces") {
        lastAuthHeader = String(req.headers.authorization ?? "");
        lastContentType = String(req.headers["content-type"] ?? "");
        otlpPayloads.push(JSON.parse(text) as OtlpPayload);
      } else if (req.method === "POST") {
        // 评分仍走旧 ingestion 端点（v4 服务端仅保留 score 写入）
        scorePayloads.push({ url: req.url, body: JSON.parse(text) });
      }
      res.writeHead(207, { "content-type": "application/json" });
      res.end(JSON.stringify({ partialSuccess: {}, successes: [], errors: [] }));
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  tracing = new TracingClient(makeConfig(), silentLogger);
});

afterAll(async () => {
  await tracing.shutdown();
  await new Promise<void>((resolve) => server.close(() => resolve()));
});

beforeEach(() => {
  otlpPayloads = [];
  scorePayloads.length = 0;
});

describe("Langfuse 上报链路（Mock OTLP）", () => {
  it("基础追踪：trace / span / event 全量到达且校验可用", async () => {
    const check = await tracing.verifyConnection();
    expect(check.ok).toBe(true);
    expect(check.status).toBe(200);
    expect(lastAuthHeader.startsWith("Basic ")).toBe(true);

    const result = await runBasicTrace(tracing, silentLogger, "基础追踪 #测试");
    await tracing.flush();
    await waitFor(() => findSpan("submit_webhook") !== undefined);

    expect(lastContentType).toContain("application/json");
    const root = findSpan("write_note")!;
    expect(root).toBeDefined();
    expect(attr(root, "langfuse.internal.is_app_root")).toBe(true);
    expect(attr(root, "langfuse.trace.name")).toBe("write_note");
    expect(attr(root, "langfuse.environment")).toBe("test");
    expect(attr(root, "langfuse.observation.input")).toContain("基础追踪 #测试");

    const span = findSpan("submit_webhook")!;
    expect(span.parentSpanId).toBe(root.spanId);
    expect(attr(span, "langfuse.observation.type")).toBe("span");
    expect(attr(span, "langfuse.observation.output")).toContain("mock写入成功");

    const event = findSpan("validate_input")!;
    expect(attr(event, "langfuse.observation.type")).toBe("event");
    expect(event.parentSpanId).toBe(root.spanId);

    expect(result.traceId).toBe(root.traceId);
    expect(result.traceUrl).toContain(result.traceId);
  });

  it("嵌套 span：parentSpanId 正确串联父子层级", async () => {
    await runNestedSpans(tracing, silentLogger, "AI");
    await tracing.flush();
    await waitFor(() => findSpan("cache_miss") !== undefined);

    const root = findSpan("search_note")!;
    const parse = findSpan("parse_keyword")!;
    const scan = findSpan("scan_store")!;
    const cacheMiss = findSpan("cache_miss")!;

    expect(parse.parentSpanId).toBe(root.spanId);
    expect(scan.parentSpanId).toBe(parse.spanId);
    expect(cacheMiss.parentSpanId).toBe(scan.spanId);
    // 数值型 metadata 以字符串形式落库（OTel 属性无原生 number）
    expect(attr(cacheMiss, "langfuse.observation.metadata.hits")).toBe("1");
    expect(attr(cacheMiss, "langfuse.observation.metadata.scanned")).toBe("3");
  });

  it("自定义属性：userId / sessionId / tags / metadata / score 完整上报", async () => {
    const result = await runCustomAttributes(tracing, silentLogger, 1);
    await tracing.flush();
    await waitFor(() => findSpan("load_from_store") !== undefined);
    await waitFor(() => scorePayloads.length > 0);

    const root = findSpan("read_note")!;
    // SDK 的传播属性键为 user.id / session.id（由 LangfuseSpanProcessor 映射到控制台字段）
    expect(attr(root, "user.id")).toBe("user-42");
    expect(attr(root, "session.id")).toBe("session-2026-12-18");
    expect(attr(root, "langfuse.trace.tags")).toEqual(["read", "custom", "pro-user"]);
    expect(String(attr(root, "langfuse.trace.metadata.userTier"))).toContain("pro");

    const span = findSpan("load_from_store")!;
    expect(span.parentSpanId).toBe(root.spanId);
    expect(String(attr(span, "langfuse.observation.metadata.store"))).toContain("memory");
    expect(findSpan("record_access")).toBeDefined();

    // 评分：v6 客户端 POST /api/public/scores（body 为数组），traceId 必须指向本条 trace
    const scoreItem = scorePayloads
      .flatMap((payload) => (Array.isArray(payload.body) ? payload.body : (payload.body.batch ?? [])))
      .find((item: any) => item.name === "response_quality");
    expect(scoreItem).toBeDefined();
    expect(scoreItem.value).toBe(1);
    expect(scoreItem.traceId).toBe(result.traceId);
    expect(scoreItem.environment).toBe("test");
    expect(scorePayloads[0].url).toBe("/api/public/scores");
  });

  it("异常链路：span 与 error 事件都标记 ERROR 且带 statusMessage", async () => {
    const result = await runErrorTrace(tracing, silentLogger, 3);
    await tracing.flush();
    await waitFor(() => findSpan("error") !== undefined);

    const permission = findSpan("check_permission")!;
    expect(attr(permission, "langfuse.observation.level")).toBe("ERROR");
    expect(String(attr(permission, "langfuse.observation.status_message"))).toContain("权限不足");

    const errorEvent = findSpan("error")!;
    expect(attr(errorEvent, "langfuse.observation.type")).toBe("event");
    expect(attr(errorEvent, "langfuse.observation.level")).toBe("ERROR");
    expect(String(attr(errorEvent, "langfuse.observation.status_message"))).toContain("check_permission");
    expect(String(attr(errorEvent, "langfuse.observation.metadata.errorStage"))).toContain("check_permission");
    expect(result.summary.expectedFailure).toBe(true);
  });

  it("LANGFUSE_ENABLED=false 时降级为 no-op，不发起上报", async () => {
    const tracing = new TracingClient(makeConfig({ enabled: false }), silentLogger);
    try {
      const check = await tracing.verifyConnection();
      expect(check.skipped).toBe(true);
      await runBasicTrace(tracing, silentLogger, "离线模式");
      await tracing.flush();
      expect(otlpPayloads.length).toBe(0);
      expect(scorePayloads.length).toBe(0);
    } finally {
      await tracing.shutdown();
    }
  });
});
