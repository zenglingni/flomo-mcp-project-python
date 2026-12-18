/**
 * 配置加载与启动期校验。
 *
 * 设计要点：
 * 1. 所有敏感配置只从环境变量（或 .env）读取，代码里不出现明文密钥；
 * 2. 启动即校验：缺失 / 非法时抛 `ConfigError`，消息里明确指出变量名与修复方式；
 * 3. `LANGFUSE_ENABLED=false` 是显式开关，用于无密钥的本地演示与 CI 冒烟。
 */
import { config as loadEnvFile } from "dotenv";

export type LogLevel = "debug" | "info" | "warn" | "error";

export interface LangfuseConfig {
  publicKey: string;
  secretKey: string;
  /** 已去掉末尾斜杠的地址，如 https://cloud.langfuse.com */
  host: string;
  enabled: boolean;
  flushAt: number;
  flushInterval: number;
  requestTimeout: number;
  environment: string;
  release: string;
}

export interface AppConfig {
  langfuse: LangfuseConfig;
  logLevel: LogLevel;
}

/** 配置错误：调用方据此返回明确提示，而不是抛裸 Error。 */
export class ConfigError extends Error {
  readonly code = "CONFIG_INVALID";
  readonly details: string[];

  constructor(message: string, details: string[] = []) {
    super(message);
    this.name = "ConfigError";
    this.details = details;
  }
}

export interface LoadConfigOptions {
  /** 注入环境变量（测试用），默认 process.env */
  env?: NodeJS.ProcessEnv;
  /** 是否读取 .env 文件；测试中建议关闭，避免本机配置干扰断言 */
  loadEnv?: boolean;
}

const VALID_LOG_LEVELS: readonly LogLevel[] = ["debug", "info", "warn", "error"];

/** 密钥脱敏：日志与报错里只保留前后各 4 位。 */
export function maskSecret(value: string): string {
  if (!value) return "<empty>";
  if (value.length <= 8) return "***";
  return `${value.slice(0, 7)}…${value.slice(-4)}`;
}

function readInt(
  env: NodeJS.ProcessEnv,
  name: string,
  fallback: number,
  { min = 1, max = Number.MAX_SAFE_INTEGER }: { min?: number; max?: number } = {},
): number {
  const raw = env[name];
  if (raw === undefined || raw.trim() === "") return fallback;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new ConfigError(`${name}=${raw} 非法，必须是 ${min}~${max} 的整数`, [`检查 ${name} 的取值`]);
  }
  return value;
}

function normalizeHost(raw: string | undefined): string {
  const value = (raw ?? "https://cloud.langfuse.com").trim().replace(/\/+$/, "");
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new ConfigError(`LANGFUSE_HOST=${raw} 不是合法 URL`, [
      "示例：LANGFUSE_HOST=https://cloud.langfuse.com",
      "自建实例：LANGFUSE_HOST=http://localhost:3000",
    ]);
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    throw new ConfigError(`LANGFUSE_HOST 仅支持 http/https，当前为 ${url.protocol}`, []);
  }
  return value;
}

/**
 * 读取并校验配置。
 *
 * @throws ConfigError 当启用上报但缺少密钥、地址非法、数值配置非法时
 */
export function loadConfig(options: LoadConfigOptions = {}): AppConfig {
  if (options.loadEnv !== false) {
    // .env 不存在时 dotenv 静默返回，不阻塞纯环境变量场景
    loadEnvFile({ path: options.loadEnv === undefined ? ".env" : undefined, quiet: true });
  }
  const env = options.env ?? process.env;
  const problems: string[] = [];

  const enabled = (env.LANGFUSE_ENABLED ?? "true").toLowerCase() !== "false";
  const publicKey = (env.LANGFUSE_PUBLIC_KEY ?? "").trim();
  const secretKey = (env.LANGFUSE_SECRET_KEY ?? "").trim();

  if (enabled) {
    if (!publicKey) problems.push("缺少 LANGFUSE_PUBLIC_KEY");
    if (!secretKey) problems.push("缺少 LANGFUSE_SECRET_KEY");
  }
  if (problems.length > 0) {
    throw new ConfigError("Langfuse 配置不完整，已终止启动", [
      ...problems,
      "修复：cp .env.example .env，并填入控制台 Project Settings → API Keys 的密钥",
      "如只想本地离线演示，可设置 LANGFUSE_ENABLED=false",
    ]);
  }

  const logLevelRaw = (env.LOG_LEVEL ?? "info").toLowerCase() as LogLevel;
  if (!VALID_LOG_LEVELS.includes(logLevelRaw)) {
    throw new ConfigError(`LOG_LEVEL=${env.LOG_LEVEL} 非法，可选值：${VALID_LOG_LEVELS.join(" / ")}`, []);
  }

  return {
    langfuse: {
      publicKey,
      secretKey,
      host: normalizeHost(env.LANGFUSE_HOST),
      enabled,
      flushAt: readInt(env, "LANGFUSE_FLUSH_AT", 10, { min: 1, max: 1000 }),
      flushInterval: readInt(env, "LANGFUSE_FLUSH_INTERVAL", 2000, { min: 100, max: 600_000 }),
      requestTimeout: readInt(env, "LANGFUSE_REQUEST_TIMEOUT", 10_000, { min: 100, max: 600_000 }),
      environment: (env.LANGFUSE_ENVIRONMENT ?? "local").trim() || "local",
      release: (env.LANGFUSE_RELEASE ?? "flomo-langfuse-observability@1.0.0").trim(),
    },
    logLevel: logLevelRaw,
  };
}
