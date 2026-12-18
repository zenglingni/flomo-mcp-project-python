#!/usr/bin/env bash
# 一键执行：全量评测 + 结构化报告生成
#
# --- 在评测链路中的位置 ---
#   本脚本是「唯一入口」：读取 promptfooconfig.yaml → 调用 promptfoo eval（3 个版本 × 全部用例）
#   → 产出 reports/promptfoo-results.json → 再调用 scripts/build_report.py 聚合成
#   version-comparison.md / version-comparison.json / per-case-results.csv。
#   前置：Python 侧需项目 .venv（内含 mcp / openai 依赖），Node 侧需 promptfoo（本地或 npx）。
#
# --- 输入（均可通过环境变量覆盖）---
#   EVAL_MODE          replay（默认，离线确定性）/ real（真实 DeepSeek，需额度）
#   PROMPTFOO_VERSION  promptfoo 版本，仅在本地依赖缺失、走 npx 时生效
#   PROMPTFOO_BIN      显式指定启动命令（如 "node /path/to/entrypoint.js"），优先级最高
#   PROMPTFOO_CONFIG_DIR promptfoo 配置/日志目录，默认落在本目录 .promptfoo 内
#   PROMPTFOO_PYTHON   Python Provider 使用的解释器，默认项目 .venv/bin/python
#
# --- 输出 / 退出码 ---
#   输出：reports/promptfoo-results.json、version-comparison.md/.json、per-case-results.csv
#   退出码：0 = 全部用例通过；非 0 = 存在失败用例（报告仍会生成，便于先看数据再修）。
#
# 可复现性保障：
#   1. promptfoo 版本固定（默认 0.127.0），避免 latest 漂移导致断言行为变化；
#   2. Python 解释器固定为项目 .venv，避免 PATH 上的 python 缺少依赖；
#   3. 回放模式（EVAL_MODE=replay）下模型决策确定，同一用例输出可逐字比对；
#   4. 关闭缓存，确保每次都是真实执行而不是复用旧结果；
#   5. promptfoo 配置目录落到仓库内，避免因 $HOME 只读导致 SQLite 写入失败。
set -euo pipefail

# ROOT = 仓库根目录（本脚本位于 <root>/evals/promptfoo/）；EVAL_DIR = 评测子项目目录
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
EVAL_DIR="$ROOT/evals/promptfoo"

PROMPTFOO_VERSION="${PROMPTFOO_VERSION:-0.127.0}"
EVAL_MODE="${EVAL_MODE:-replay}"
REPORT_DIR="$EVAL_DIR/reports"
RESULTS="$REPORT_DIR/promptfoo-results.json"

# 把 .venv 放到 PATH 最前：Provider 内部 import mcp / openai 依赖它。
# PROMPTFOO_PYTHON 显式告诉 promptfoo 用哪个解释器执行 file://*.py Provider，
# 避免误用系统 python 导致 "ModuleNotFoundError: mcp"。
export PATH="$ROOT/.venv/bin:$PATH"
export PROMPTFOO_PYTHON="${PROMPTFOO_PYTHON:-$ROOT/.venv/bin/python}"
# 关闭遥测与自动更新检查：离线环境不因外网请求阻塞或报错
export PROMPTFOO_DISABLE_TELEMETRY=1
export PROMPTFOO_DISABLE_UPDATE=1
# 配置目录落到仓库内：避免 $HOME 只读时 SQLite (promptfoo.db) 写入失败
export PROMPTFOO_CONFIG_DIR="${PROMPTFOO_CONFIG_DIR:-$EVAL_DIR/.promptfoo}"
export EVAL_MODE

mkdir -p "$REPORT_DIR" "$PROMPTFOO_CONFIG_DIR"

# 启动命令优先级：显式注入 > 本地固定依赖 > npx 固定版本。
# 本地依赖可离线复现，npx 适合首次运行或 CI 缓存为空的情况。
LOCAL_PF="$EVAL_DIR/node_modules/promptfoo/dist/src/entrypoint.js"
if [[ -n "${PROMPTFOO_BIN:-}" ]]; then
  read -r -a PF_CMD <<< "$PROMPTFOO_BIN"
elif [[ -f "$LOCAL_PF" ]]; then
  PF_CMD=(node "$LOCAL_PF")
else
  PF_CMD=(npx -y "promptfoo@$PROMPTFOO_VERSION")
fi

# 必须切到配置目录：file:// 相对路径以工作目录为基准，切目录后行为与"以配置目录为基准"一致
cd "$EVAL_DIR"

echo "==> promptfoo $("${PF_CMD[@]}" --version) | mode=$EVAL_MODE"

# --no-cache：必须真实调用，不能用缓存冒充本次结果。
# 注意：存在失败用例时 promptfoo 会返回非 0，但报告仍必须生成，
# 因此先接住退出码，生成完报告后再用它作为脚本退出码。
set +e
"${PF_CMD[@]}" eval \
  -c promptfooconfig.yaml \
  --max-concurrency 1 \
  --no-cache \
  --output reports/promptfoo-results.json
EVAL_CODE=$?
set -e
echo "==> promptfoo 退出码: ${EVAL_CODE}（非 0 表示存在失败用例，不影响报告生成）"

# 报告生成与评测解耦：即使评测有失败用例，也要先产出可分析的 Markdown/JSON/CSV，
# 再用 EVAL_CODE 把"存在失败"传递给 CI。
echo "==> 生成对比报告"
"$ROOT/.venv/bin/python" scripts/build_report.py \
  --results "$RESULTS" \
  --cases tests/cases.yaml \
  --out-dir "$REPORT_DIR" \
  --promptfoo-version "$PROMPTFOO_VERSION"

echo "==> 完成：$REPORT_DIR/version-comparison.md"
exit "$EVAL_CODE"
