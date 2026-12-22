#!/usr/bin/env bash
# 构建 debug APK。可从任意目录执行：脚本自己切到工程根。
set -euo pipefail
cd "$(dirname "$0")/.."

# 本机装的是 Temurin 17；AGP 8.6 要求 17+，低于 17 会直接报错
export JAVA_HOME="${JAVA_HOME:-$HOME/Library/Java/JavaVirtualMachines/temurin-17.jdk/Contents/Home}"

# Gradle 选择顺序：
#   1) 本机已有解压好的 8.7 发行包 —— 直接用，不联网；
#   2) 否则回退 wrapper（首次会下载发行包，换机器时用这条）。
PACKAGED_GRADLE="$(ls -d "$HOME"/.gradle/wrapper/dists/gradle-8.7-all/*/gradle-8.7/bin/gradle 2>/dev/null | head -1 || true)"
if [ -n "$PACKAGED_GRADLE" ] && [ -x "$PACKAGED_GRADLE" ]; then
  GRADLE=("$PACKAGED_GRADLE")
else
  GRADLE=(sh ./gradlew)
fi

"${GRADLE[@]}" :app:assembleDebug

APK="app/build/outputs/apk/debug/app-debug.apk"
if [ ! -f "$APK" ]; then
  echo "构建结束但未找到 APK：$APK" >&2
  exit 1
fi
echo "APK: $APK"
