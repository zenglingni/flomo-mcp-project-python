/**
 * 结构化日志：一行一条 JSON，方便被日志采集系统直接解析。
 *
 * 约束：
 * - 字段名命中 key/secret/token/password 时自动脱敏，避免密钥进日志；
 * - 错误对象只输出 name/message/stack 摘要，避免循环引用与超大对象。
 */
import type { LogLevel } from "./config.js";

const LEVEL_WEIGHT: Record<LogLevel, number> = { debug: 10, info: 20, warn: 30, error: 40 };
const SENSITIVE_KEY = /(key|secret|token|password|authorization)/i;

export interface Logger {
  debug(message: string, fields?: object): void;
  info(message: string, fields?: object): void;
  warn(message: string, fields?: object): void;
  error(message: string, fields?: object): void;
  child(fields: object): Logger;
}

function sanitize(value: unknown, keyHint = ""): unknown {
  if (SENSITIVE_KEY.test(keyHint) && typeof value === "string") {
    return value.length <= 8 ? "***" : `${value.slice(0, 7)}…${value.slice(-4)}`;
  }
  if (value instanceof Error) {
    return { name: value.name, message: value.message, stack: value.stack?.split("\n").slice(0, 6).join("\n") };
  }
  if (Array.isArray(value)) return value.map((item) => sanitize(item));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, sanitize(v, k)]));
  }
  return value;
}

export function createLogger(level: LogLevel = "info", baseFields: object = {}): Logger {
  const threshold = LEVEL_WEIGHT[level];

  const emit = (entryLevel: LogLevel, message: string, fields: object = {}) => {
    if (LEVEL_WEIGHT[entryLevel] < threshold) return;
    const line = JSON.stringify({
      ts: new Date().toISOString(),
      level: entryLevel,
      msg: message,
      ...(sanitize(baseFields) as Record<string, unknown>),
      ...(sanitize(fields) as Record<string, unknown>),
    });
    // warn/error 走 stderr，其余走 stdout：便于日志系统按流分流
    if (entryLevel === "warn" || entryLevel === "error") process.stderr.write(`${line}\n`);
    else process.stdout.write(`${line}\n`);
  };

  return {
    debug: (message, fields) => emit("debug", message, fields),
    info: (message, fields) => emit("info", message, fields),
    warn: (message, fields) => emit("warn", message, fields),
    error: (message, fields) => emit("error", message, fields),
    child: (fields) => createLogger(level, { ...baseFields, ...fields }),
  };
}
