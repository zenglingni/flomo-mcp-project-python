/**
 * CLI 入口：
 *   tsx src/main.ts demo [--scenario=basic|nested|custom|error|all]
 *   tsx src/main.ts verify
 *
 * 退出码约定（便于 CI 直接使用）：
 *   0 成功；1 运行期错误；2 配置缺失或非法。
 */
import { pathToFileURL } from "node:url";

import { ConfigError, loadConfig, maskSecret } from "./config.js";
import { createLogger } from "./logger.js";
import { SCENARIOS, type ScenarioName, type ScenarioResult } from "./scenarios.js";
import { TracingClient } from "./tracing.js";

interface CliArgs {
  command: "demo" | "verify";
  scenario: ScenarioName | "all";
  json: boolean;
}

const VALID_SCENARIOS: readonly (ScenarioName | "all")[] = ["basic", "nested", "custom", "error", "all"];

/**
 * 解析命令行参数。
 *
 * - 默认命令为 demo（不传参数直接跑全部场景）；
 * - `--scenario=` 只允许预定枚举，避免拼写错误导致"静默不跑"；
 * - `--json` 控制最终汇总是否缩进输出，便于人工阅读或机器解析。
 */
function parseArgs(argv: string[]): CliArgs {
  const command = argv[0] === "verify" ? "verify" : "demo";
  const scenarioArg = argv.find((arg) => arg.startsWith("--scenario="))?.split("=")[1] ?? "all";
  if (!VALID_SCENARIOS.includes(scenarioArg as ScenarioName | "all")) {
    throw new Error(`--scenario=${scenarioArg} 非法，可选：${VALID_SCENARIOS.join(" / ")}`);
  }
  return { command, scenario: scenarioArg as ScenarioName | "all", json: argv.includes("--json") };
}

/** 依次执行场景（error 场景是"预期失败"，放在最后，避免干扰正常场景判断）。 */
async function runDemo(tracing: TracingClient, logger: ReturnType<typeof createLogger>, scenario: ScenarioName | "all") {
  const names: ScenarioName[] = scenario === "all" ? ["basic", "nested", "custom", "error"] : [scenario];
  const results: ScenarioResult[] = [];
  for (const name of names) {
    const runner = SCENARIOS[name];
    results.push(await runner(tracing, logger));
  }
  // 关键：显式 flush，确保批量队列全部上报后再退出，避免进程退出丢数据
  await tracing.flush();
  return results;
}

export async function main(argv: string[] = process.argv.slice(2)): Promise<number> {
  const startedAt = Date.now();
  let args: CliArgs;
  try {
    args = parseArgs(argv);
  } catch (error) {
    createLogger("error").error("参数非法", { error: (error as Error).message });
    return 2;
  }

  let config;
  try {
    config = loadConfig();
  } catch (error) {
    if (error instanceof ConfigError) {
      const logger = createLogger("error");
      logger.error(error.message, { details: error.details, code: error.code });
      return 2;
    }
    throw error;
  }

  const logger = createLogger(config.logLevel, { app: "langfuse-observability" });
  logger.info("配置校验通过", {
    host: config.langfuse.host,
    enabled: config.langfuse.enabled,
    publicKey: maskSecret(config.langfuse.publicKey),
    environment: config.langfuse.environment,
  });

  const tracing = new TracingClient(config.langfuse, logger);
  try {
    if (args.command === "verify") {
      const check = await tracing.verifyConnection();
      logger.info("连通性校验结果", check);
      if (check.ok) {
        // 校验成功后也走一次 flush/shutdown，验证上报链路完整
        await tracing.flush();
      }
      process.stdout.write(`${JSON.stringify({ command: "verify", ...check, elapsedMs: Date.now() - startedAt })}\n`);
      return check.ok ? 0 : 1;
    }

    const results = await runDemo(tracing, logger, args.scenario);
    if (!args.json) {
      for (const result of results) {
        logger.info(`场景完成: ${result.scenario}`, { traceId: result.traceId, url: result.traceUrl });
      }
    }
    process.stdout.write(
      `${JSON.stringify({ command: "demo", elapsedMs: Date.now() - startedAt, results }, null, args.json ? 2 : 0)}\n`,
    );
    return 0;
  } catch (error) {
    logger.error("执行失败", { error: error instanceof Error ? error.message : String(error) });
    return 1;
  } finally {
    // shutdown 内部会先 flush；即使上面抛错也不丢已入队事件
    await tracing.shutdown();
  }
}

// 直接用 tsx / node 运行时才执行；被测试 import 时不自动跑
const entry = process.argv[1] ? pathToFileURL(process.argv[1]).href : "";
if (import.meta.url === entry) {
  main()
    .then((code) => process.exit(code))
    .catch((error) => {
      createLogger("error").error("未捕获异常", { error: error instanceof Error ? error.message : String(error) });
      process.exit(1);
    });
}
