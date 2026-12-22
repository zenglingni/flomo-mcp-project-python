#!/usr/bin/env bash
# 启动 AVD（未运行则后台拉起）→ 安装 APK → 启动 App。
# 前提：已执行过 Scripts/build.sh（或至少 assembleDebug）。
set -euo pipefail
cd "$(dirname "$0")/.."

SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ADB="$SDK/platform-tools/adb"
EMU="$SDK/emulator/emulator"
BUNDLE_ID="com.zengzini.flomotest"

# 允许用 AVD=xxx 覆盖；默认取第一个已建 AVD
AVD_NAME="${AVD:-$("$EMU" -list-avds | head -1)}"
if [ -z "$AVD_NAME" ]; then
  echo "找不到任何 AVD，请先在 Android Studio 里创建，或设置 AVD=<名字>" >&2
  exit 1
fi

"$ADB" start-server >/dev/null 2>&1 || true
ONLINE="$("$ADB" devices | awk 'NR>1 && $2=="device"')"

if [ -z "$ONLINE" ]; then
  echo "启动 AVD：$AVD_NAME"
  nohup "$EMU" -avd "$AVD_NAME" -no-snapshot-save >/dev/null 2>&1 &
  "$ADB" wait-for-device
  # 只等 device 状态不够：系统还没起完时 install 会报 "device offline"
  printf "等待系统启动"
  for _ in $(seq 1 90); do
    if [ "$("$ADB" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; then
      echo " 完成"
      break
    fi
    printf "."
    sleep 2
  done
fi

APK="app/build/outputs/apk/debug/app-debug.apk"
if [ ! -f "$APK" ]; then
  echo "未找到 APK：$APK（先执行 bash Scripts/build.sh）" >&2
  exit 1
fi

"$ADB" install -r "$APK"
"$ADB" shell am start -W -n "$BUNDLE_ID/.MainActivity"
