/**
 * 业务化的追踪场景：用 flomo 的写 / 搜 / 读 / 删语义演示四类典型用法。
 *
 * - basic   ：单 trace + 1 个 span + 1 个 event（最小可用链路）
 * - nested  ：父子 span 嵌套（树形层级、逐层耗时）
 * - custom  ：自定义属性（userId / sessionId / tags / metadata / score）
 * - error   ：异常链路（span 失败 → level=ERROR → error 事件）
 *
 * 说明：v6 SDK 的 span 父子关系由 OTel active context 决定，
 * 在父 span 的回调里再开 span 即自动成为子节点。
 */
import type { Logger } from "./logger.js";
import type { TracingClient } from "./tracing.js";

export interface ScenarioResult {
  scenario: string;
  traceId: string;
  traceUrl: string;
  summary: Record<string, unknown>;
}

interface Note {
  id: number;
  content: string;
  tag: string;
}

/** 内存数据：与 flomo MCP 项目的 mock 库保持一致，便于对照测试预期。 */
const NOTES: Note[] = [
  { id: 1, content: "今天学习了 MCP 协议 #AI", tag: "AI" },
  { id: 2, content: "买牛奶、鸡蛋、面包 #生活", tag: "生活" },
  { id: 3, content: "Python 接口自动化练习 #技术", tag: "技术" },
];

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** 场景一：基础追踪（写笔记）。 */
export async function runBasicTrace(
  tracing: TracingClient,
  logger: Logger,
  content = "Langfuse 基础追踪 #观测",
): Promise<ScenarioResult> {
  const run = await tracing.runTrace(
    {
      name: "write_note",
      input: { content },
      metadata: { module: "flomo", scenario: "basic" },
      tags: ["write", "basic"],
    },
    async (trace) => {
      trace.event("validate_input", { output: { valid: true }, metadata: { length: content.length } });
      const submitted = await trace.span(
        "submit_webhook",
        async () => {
          await sleep(5); // 模拟网络往返
          return { status: 200, message: "mock写入成功" };
        },
        { input: { content } },
      );
      trace.finish({ success: true, ...submitted });
      return submitted;
    },
  );
  logger.info("基础追踪完成", { traceId: run.traceId });
  return { scenario: "basic", traceId: run.traceId, traceUrl: run.traceUrl, summary: { ...run.result } };
}

/** 场景二：嵌套 span（搜索笔记：解析关键词 → 扫描存储）。 */
export async function runNestedSpans(tracing: TracingClient, logger: Logger, keyword = "AI"): Promise<ScenarioResult> {
  const run = await tracing.runTrace(
    { name: "search_note", input: { keyword }, metadata: { module: "flomo", scenario: "nested" }, tags: ["search", "nested"] },
    async (trace) => {
      const summary = await trace.span(
        "parse_keyword",
        async () => {
          const normalized = keyword.trim().toLowerCase();
          trace.event("keyword_normalized", { output: { normalized } });

          // 在父 span 回调内再开 span → 自动形成 parse_keyword → scan_store 的嵌套
          return trace.span(
            "scan_store",
            async () => {
              await sleep(3);
              const hits = NOTES.filter(
                (note) => note.content.toLowerCase().includes(normalized) || note.tag.toLowerCase().includes(normalized),
              );
              trace.event("cache_miss", { metadata: { store: "memory", scanned: NOTES.length, hits: hits.length } });
              return { keyword, total: hits.length, ids: hits.map((note) => note.id) };
            },
            { input: { keyword: normalized } },
          );
        },
        { input: { keyword } },
      );
      trace.finish(summary);
      return summary;
    },
  );
  logger.info("嵌套 span 追踪完成", { traceId: run.traceId, total: run.result.total });
  return { scenario: "nested", traceId: run.traceId, traceUrl: run.traceUrl, summary: { ...run.result } };
}

/** 场景三：自定义属性（读取笔记：用户、会话、标签、元数据、评分）。 */
export async function runCustomAttributes(
  tracing: TracingClient,
  logger: Logger,
  noteId = 1,
): Promise<ScenarioResult> {
  const run = await tracing.runTrace(
    {
      name: "read_note",
      input: { id: noteId },
      userId: "user-42",
      sessionId: "session-2026-12-18",
      metadata: { module: "flomo", scenario: "custom", userTier: "pro", channel: "cli" },
      tags: ["read", "custom", "pro-user"],
    },
    async (trace) => {
      const note = await trace.span(
        "load_from_store",
        async () => {
          await sleep(2);
          const found = NOTES.find((item) => item.id === noteId);
          if (!found) throw new Error(`找不到 ID 为 ${noteId} 的笔记`);
          trace.event("record_access", {
            input: { id: noteId },
            output: { found: true },
            metadata: { tier: "pro", index: NOTES.indexOf(found) },
          });
          return found;
        },
        { input: { id: noteId }, metadata: { store: "memory", attempt: 1 } },
      );
      trace.score({ name: "response_quality", value: 1, comment: "mock 数据命中，字段完整" });
      trace.finish(note);
      return note;
    },
  );
  logger.info("自定义属性追踪完成", { traceId: run.traceId, noteId });
  return { scenario: "custom", traceId: run.traceId, traceUrl: run.traceUrl, summary: { ...run.result } };
}

/**
 * 场景四：异常链路（删除受限笔记）。
 *
 * 故意抛错，验证"错误也能被完整观测"：
 * span → level=ERROR + statusMessage；trace → level=ERROR 的 error 事件。
 */
export async function runErrorTrace(tracing: TracingClient, logger: Logger, noteId = 3): Promise<ScenarioResult> {
  const run = await tracing.runTrace(
    { name: "delete_note", input: { id: noteId }, metadata: { module: "flomo", scenario: "error" }, tags: ["delete", "error-path"] },
    async (trace) => {
      let failed = false;
      try {
        await trace.span(
          "check_permission",
          async () => {
            await sleep(1);
            throw new Error(`无法删除 ID 为 ${noteId} 的笔记，权限不足(mock模拟)`);
          },
          { input: { id: noteId } },
        );
      } catch (error) {
        failed = true;
        const message = error instanceof Error ? error.message : String(error);
        trace.event("error", {
          level: "ERROR",
          statusMessage: `[check_permission] ${message}`,
          metadata: { errorStage: "check_permission" },
        });
        logger.warn("异常链路已按预期记录", { traceId: trace.traceId });
      }
      trace.finish({ success: !failed });
      return { expectedFailure: failed };
    },
  );
  return { scenario: "error", traceId: run.traceId, traceUrl: run.traceUrl, summary: { ...run.result } };
}

export const SCENARIOS = {
  basic: runBasicTrace,
  nested: runNestedSpans,
  custom: runCustomAttributes,
  error: runErrorTrace,
} as const;

export type ScenarioName = keyof typeof SCENARIOS;
