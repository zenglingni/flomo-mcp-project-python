/**
 * 配置校验测试：只测纯函数，不触网、不依赖本机 .env。
 *
 * 为什么全部传 `loadEnv: false`：避免本机真实 .env 注入导致断言不稳定。
 * 运行：npm test
 */
import { describe, expect, it } from "vitest";

import { ConfigError, loadConfig, maskSecret } from "../src/config.js";

/** 一组最小合法配置，供"覆盖单个字段"的用例复用。 */
const baseEnv = {
  LANGFUSE_PUBLIC_KEY: "pk-lf-1234567890",
  LANGFUSE_SECRET_KEY: "sk-lf-1234567890",
} as NodeJS.ProcessEnv;

describe("loadConfig", () => {
  it("缺少密钥时抛出明确错误，并给出修复提示", () => {
    // 断言点：错误类型、message、details 中的变量名与修复指引（便于用户自助解决）
    expect(() => loadConfig({ env: {}, loadEnv: false })).toThrowError(ConfigError);
    try {
      loadConfig({ env: {}, loadEnv: false });
    } catch (error) {
      const err = error as ConfigError;
      expect(err.message).toContain("Langfuse 配置不完整");
      expect(err.details.join("\n")).toContain("LANGFUSE_PUBLIC_KEY");
      expect(err.details.join("\n")).toContain("LANGFUSE_SECRET_KEY");
      expect(err.details.join("\n")).toContain(".env.example");
    }
  });

  it("LANGFUSE_ENABLED=false 时允许缺失密钥（离线演示）", () => {
    const config = loadConfig({ env: { LANGFUSE_ENABLED: "false" }, loadEnv: false });
    expect(config.langfuse.enabled).toBe(false);
    expect(config.langfuse.host).toBe("https://cloud.langfuse.com");
  });

  it("默认值与去尾斜杠生效", () => {
    const config = loadConfig({
      env: { ...baseEnv, LANGFUSE_HOST: "http://localhost:3000///", LANGFUSE_ENVIRONMENT: "ci" },
      loadEnv: false,
    });
    expect(config.langfuse.host).toBe("http://localhost:3000");
    expect(config.langfuse.flushAt).toBe(10);
    expect(config.langfuse.flushInterval).toBe(2000);
    expect(config.langfuse.environment).toBe("ci");
    expect(config.logLevel).toBe("info");
  });

  it("非法地址抛出配置错误", () => {
    expect(() => loadConfig({ env: { ...baseEnv, LANGFUSE_HOST: "not-a-url" }, loadEnv: false })).toThrowError(
      /不是合法 URL/,
    );
    expect(() => loadConfig({ env: { ...baseEnv, LANGFUSE_HOST: "ftp://x.y" }, loadEnv: false })).toThrowError(
      /仅支持 http\/https/,
    );
  });

  it("数值配置非法时抛出配置错误", () => {
    expect(() => loadConfig({ env: { ...baseEnv, LANGFUSE_FLUSH_AT: "0" }, loadEnv: false })).toThrowError(
      /LANGFUSE_FLUSH_AT/,
    );
    expect(() => loadConfig({ env: { ...baseEnv, LANGFUSE_FLUSH_INTERVAL: "abc" }, loadEnv: false })).toThrowError(
      /LANGFUSE_FLUSH_INTERVAL/,
    );
  });

  it("LOG_LEVEL 只接受约定枚举", () => {
    expect(() => loadConfig({ env: { ...baseEnv, LOG_LEVEL: "verbose" }, loadEnv: false })).toThrowError(/LOG_LEVEL/);
    expect(loadConfig({ env: { ...baseEnv, LOG_LEVEL: "debug" }, loadEnv: false }).logLevel).toBe("debug");
  });

  it("密钥脱敏不泄露完整值", () => {
    const masked = maskSecret("pk-lf-1234567890abcdef");
    expect(masked).not.toContain("1234567890abcdef");
    expect(masked.startsWith("pk-lf-1")).toBe(true);
    expect(maskSecret("")).toBe("<empty>");
  });
});
