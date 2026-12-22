#!/usr/bin/env bash
# 跑单测（当前只有 FlomoTestTests；T4.3 加 UITests 后在此追加 -only-testing）。
set -euo pipefail
cd "$(dirname "$0")/.."

DEST="${DEST:-platform=iOS Simulator,name=iPhone 17 Pro}"

# 与 build.sh 同理：不重新生成会把新增源文件漏在工程之外，表现为 "cannot find type in scope"
xcodegen generate

xcodebuild test -project FlomoTest.xcodeproj -scheme FlomoTest \
  -destination "$DEST" \
  -only-testing:FlomoTestTests | xcbeautify
