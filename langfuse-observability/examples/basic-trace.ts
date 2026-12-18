/**
 * 示例 1：基础追踪（单 Trace + 1 span + 1 event）。
 *
 * 运行：npm run example:basic
 * 预期：控制台输出 traceId 与 Langfuse 链接；控制台 Trace 列表能看到 write_note，
 *       其下有 submit_webhook span 和 validate_input 事件。
 */
import { ConfigError, loadConfig } from "../src/config.js";
import { createLogger } from "../src/logger.js";
import { runBasicTrace } from "../src/scenarios.js";
import { TracingClient } from "../src/tracing.js";

async function main() {
  // 1) 读取并校验配置：缺密钥会直接抛 ConfigError（退出码 2），不会带着错误配置继续跑
  const config = loadConfig();
  // 2) 结构化日志：example 字段用于区分示例来源，便于日志检索
  const logger = createLogger(config.logLevel, { example: "basic-trace" });
  // 3) 初始化客户端：注册 OTel provider + LangfuseSpanProcessor
  const tracing = new TracingClient(config.langfuse, logger);
  try {
    // 4) 执行场景：内部创建 trace → span → event，并写入 input/output
    const result = await runBasicTrace(tracing, logger);
    // 5) 显式 flush：OTel 是批量导出，进程退出前必须冲刷，否则残留数据丢失
    await tracing.flush();
    logger.info("示例执行完成", result);
  } finally {
    // 6) shutdown 兜底：即使上面抛错也会先 flush 再关闭 provider
    await tracing.shutdown();
  }
}

main().catch((error) => {
  createLogger("error").error("示例执行失败", {
    error: error instanceof Error ? error.message : String(error),
    isConfigError: error instanceof ConfigError,
  });
  process.exit(error instanceof ConfigError ? 2 : 1);
});
