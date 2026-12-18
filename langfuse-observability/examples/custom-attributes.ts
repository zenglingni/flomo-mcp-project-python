/**
 * 示例 3：自定义属性上报（userId / sessionId / tags / metadata / score）。
 *
 * 运行：npm run example:custom
 * 预期：控制台 read_note trace 上能看到用户、会话、标签与 response_quality 评分，
 *       load_from_store span 内有 record_access 事件与自定义 metadata。
 */
import { ConfigError, loadConfig } from "../src/config.js";
import { createLogger } from "../src/logger.js";
import { runCustomAttributes } from "../src/scenarios.js";
import { TracingClient } from "../src/tracing.js";

async function main() {
  // 1) 配置校验：保证后续不会因缺密钥产生静默失败
  const config = loadConfig();
  // 2) 结构化日志：所有输出为单行 JSON，敏感字段自动脱敏
  const logger = createLogger(config.logLevel, { example: "custom-attributes" });
  // 3) 初始化客户端（OTel provider 为进程级单例）
  const tracing = new TracingClient(config.langfuse, logger);
  try {
    // 4) 执行场景：注入 userId / sessionId / tags / metadata，并写一条自定义评分
    const result = await runCustomAttributes(tracing, logger, 1);
    // 5) flush 同时冲刷 span 与评分两个队列
    await tracing.flush();
    logger.info("示例执行完成", result);
  } finally {
    // 6) 关闭客户端，避免定时器悬挂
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
