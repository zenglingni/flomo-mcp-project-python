/**
 * 对外导出：新模块接入只需三样东西。
 *
 * 典型用法：
 *   import { loadConfig, createLogger, TracingClient } from "flomo-langfuse-observability";
 *   const config = loadConfig();
 *   const tracing = new TracingClient(config.langfuse, createLogger(config.logLevel));
 *   await tracing.runTrace({ name: "my_task" }, async (trace) => { ... });
 *   await tracing.flush(); await tracing.shutdown();
 */

// 配置：加载 + 启动期校验 + 密钥脱敏
export { loadConfig, maskSecret, ConfigError, type AppConfig, type LangfuseConfig } from "./config.js";
// 日志：结构化 JSON，敏感字段自动脱敏
export { createLogger, type Logger } from "./logger.js";
// 追踪：runTrace / span / event / score / flush / verifyConnection
export { TracingClient, type ConnectionCheck, type TraceOptions } from "./tracing.js";
// 业务场景：既可直接复用，也可作为 runTrace 的调用范例
export {
  SCENARIOS,
  runBasicTrace,
  runNestedSpans,
  runCustomAttributes,
  runErrorTrace,
  type ScenarioName,
  type ScenarioResult,
} from "./scenarios.js";
