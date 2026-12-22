#!/usr/bin/env bash
# 测试三档：
#   unit —— 只跑 JVM 单测（秒级，改逻辑时用）
#   ui   —— 只跑设备上的 Compose UI 测试（需要 AVD/真机在线）
#   all  —— 单测 + UI 测试（默认，提交前用）
set -euo pipefail
cd "$(dirname "$0")/.."

export JAVA_HOME="${JAVA_HOME:-$HOME/Library/Java/JavaVirtualMachines/temurin-17.jdk/Contents/Home}"
SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ADB="$SDK/platform-tools/adb"

# 同 build.sh：优先用本机已解压的 Gradle 发行包，避免每次构建都去联网校验发行包
PACKAGED_GRADLE="$(ls -d "$HOME"/.gradle/wrapper/dists/gradle-8.7-all/*/gradle-8.7/bin/gradle 2>/dev/null | head -1 || true)"
if [ -n "$PACKAGED_GRADLE" ] && [ -x "$PACKAGED_GRADLE" ]; then
  GRADLE=("$PACKAGED_GRADLE")
else
  GRADLE=(sh ./gradlew)
fi

MODE="${1:-all}"

run_unit() {
  "${GRADLE[@]}" :app:testDebugUnitTest
}

wait_device() {
  "$ADB" start-server >/dev/null 2>&1 || true
  if [ -z "$("$ADB" devices | awk 'NR>1 && $2=="device"')" ]; then
    echo "没有在线设备，先启动 AVD：bash Scripts/install.sh（或手动启动模拟器）" >&2
    exit 1
  fi
}

run_ui() {
  wait_device
  "${GRADLE[@]}" :app:connectedDebugAndroidTest
}

case "$MODE" in
  unit) run_unit ;;
  ui) run_ui ;;
  all)
    run_unit
    run_ui
    ;;
  *)
    echo "用法: bash Scripts/test.sh [all|unit|ui]" >&2
    exit 2
    ;;
esac
