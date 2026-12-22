#!/usr/bin/env bash
# 装到模拟器并拉起。前提：已用 build.sh 构建过一次。
#
# 两个坑已在这里规避：
# 1. `-showBuildSettings` 不带 `-destination` 会解析到 Debug-iphoneos，
#    simctl install 会报 "No such file or directory"；
# 2. 设备名带空格，直接 grep 容易把 "(Shutdown)" 一起带出来，用 awk 按括号切分取第二段。
set -euo pipefail
cd "$(dirname "$0")/.."

BUNDLE_ID="com.zengzini.flomotest"
DEV="${SIMULATOR_UDID:-$(xcrun simctl list devices available | awk -F '[()]' '/iPhone 17 Pro \(/{print $2; exit}')}"

if [ -z "${DEV:-}" ]; then
  echo "找不到可用的 iPhone 17 Pro 模拟器，请先创建或设置 SIMULATOR_UDID" >&2
  exit 1
fi

xcrun simctl bootstatus "$DEV" -b

APP=$(xcodebuild -showBuildSettings -project FlomoTest.xcodeproj -scheme FlomoTest \
  -destination "id=$DEV" 2>/dev/null \
  | awk '/ BUILT_PRODUCTS_DIR/{d=$3} / FULL_PRODUCT_NAME/{n=$3} END{print d"/"n}')

if [ ! -d "$APP" ]; then
  echo "未找到构建产物：$APP（先执行 bash Scripts/build.sh）" >&2
  exit 1
fi

xcrun simctl install "$DEV" "$APP"
xcrun simctl launch "$DEV" "$BUNDLE_ID"
