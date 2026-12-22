#!/usr/bin/env bash
# 跑全部测试：单元测试 + UI 测试。
#
# 想只跑单测（快，约 5 秒）：
#   bash Scripts/test.sh unit
# 想只跑 UI 测试（约 50 秒，走 fixture、不需要真实服务）：
#   bash Scripts/test.sh ui
set -euo pipefail
cd "$(dirname "$0")/.."

DEST="${DEST:-platform=iOS Simulator,name=iPhone 17 Pro}"
SCOPE="${1:-all}"

# 与 build.sh 同理：不重新生成会把新增源文件漏在工程之外，表现为 "cannot find type in scope"
xcodegen generate

case "$SCOPE" in
  unit) ONLY=(-only-testing:FlomoTestTests) ;;
  ui)   ONLY=(-only-testing:FlomoTestUITests) ;;
  all)  ONLY=(-only-testing:FlomoTestTests -only-testing:FlomoTestUITests) ;;
  *)    echo "用法: bash Scripts/test.sh [all|unit|ui]" >&2; exit 2 ;;
esac

xcodebuild test -project FlomoTest.xcodeproj -scheme FlomoTest \
  -destination "$DEST" \
  "${ONLY[@]}" | xcbeautify
