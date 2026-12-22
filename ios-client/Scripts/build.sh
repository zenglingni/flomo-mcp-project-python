#!/usr/bin/env bash
# 构建到模拟器。可从任意目录执行：脚本自己切到工程根。
set -euo pipefail
cd "$(dirname "$0")/.."

DEST="${DEST:-platform=iOS Simulator,name=iPhone 17 Pro}"

# 工程文件是生成物（见 .gitignore），每次构建前重新生成，避免 project.yml 与 .xcodeproj 漂移
xcodegen generate

xcodebuild -project FlomoTest.xcodeproj -scheme FlomoTest \
  -destination "$DEST" \
  build | xcbeautify
