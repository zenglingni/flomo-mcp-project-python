#!/usr/bin/env bash
# 一键执行：全量评测 + 结构化报告生成
#
# 可复现性保障：
#   1. promptfoo 版本固定（默认 0.127.0），避免 latest 漂移导致断言行为变化；
#   2. Python 解释器固定为项目 .venv，避免 PATH 上的 python 缺少依赖；
#   3. 回放模式（EVAL_MODE=replay）下模型决策确定，同一用例输出可逐字比对；
#   4. 关闭缓存，确保每次都是真实执行而不是复用旧结果；
#   5. promptfoo 配置目录落到仓库内，避免因 $HOME 只读导致 SQLite 写入失败。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
EVAL_DIR="$ROOT/evals/promptfoo"

PROMPTFOO_VERSION="${PROMPTFOO_VERSION:-0.127.0}"
EVAL_MODE="${EVAL_MODE:-replay}"
REPORT_DIR="$EVAL_DIR/reports"
RESULTS="$REPORT_DIR/promptfoo-results.json"

export PATH="$ROOT/.venv/bin:$PATH"
export PROMPTFOO_PYTHON="${PROMPTFOO_PYTHON:-$ROOT/.venv/bin/python}"
export PROMPTFOO_DISABLE_TELEMETRY=1
export PROMPTFOO_DISABLE_UPDATE=1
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

echo "==> 生成对比报告"
"$ROOT/.venv/bin/python" scripts/build_report.py \
  --results "$RESULTS" \
  --cases tests/cases.yaml \
  --out-dir "$REPORT_DIR" \
  --promptfoo-version "$PROMPTFOO_VERSION"

echo "==> 完成：$REPORT_DIR/version-comparison.md"
exit "$EVAL_CODE"
