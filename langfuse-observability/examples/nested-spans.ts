/**
 * 示例 2：嵌套 span（parse_keyword → scan_store 两级结构）。
 *
 * 运行：npm run example:nested
 * 预期：控制台中 search_note 下看到父子嵌套的 span 树，
 *       scan_store 的 metadata 含 scanned / hits，内部有 cache_miss 事件。
 */
import { ConfigError, loadConfig } from "../src/config.js";
import { createLogger } from "../src/logger.js";
import { runNestedSpans } from "../src/scenarios.js";
import { TracingClient } from "../src/tracing.js";

async function main() {
  // 1) 配置校验：缺密钥 / 地址非法会在这一步失败（退出码 2）
  const config = loadConfig();
  // 2) 日志带上 example 标签，便于在日志系统里按示例过滤
  const logger = createLogger(config.logLevel, { example: "nested-spans" });
  // 3) 初始化 OTel + Langfuse 导出链路
  const tracing = new TracingClient(config.langfuse, logger);
  try {
    // 4) 执行场景：parse_keyword 内再开 scan_store，形成两级嵌套
    const result = await runNestedSpans(tracing, logger, "AI");
    // 5) 冲刷队列，确保退出前所有 span 已发出
    await tracing.flush();
    logger.info("示例执行完成", result);
  } finally {
    // 6) 无论成功失败都关闭 provider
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
