#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
ROOT_DIR="$(pwd)"
TOOLCHAIN_DIR="${GARLIC_WORK_DIR_ANDROID:-$ROOT_DIR/.toolchain}"

# Keep all Gradle, Android SDK caches, and temp files inside TOOLCHAIN_DIR (never $HOME or /tmp)
export GRADLE_USER_HOME="${GRADLE_USER_HOME:-$TOOLCHAIN_DIR/.gradle-home}"
export ANDROID_USER_HOME="${ANDROID_USER_HOME:-$TOOLCHAIN_DIR/.android-home}"
export TMPDIR="${TMPDIR:-$TOOLCHAIN_DIR/.tmp}"
mkdir -p "$GRADLE_USER_HOME" "$ANDROID_USER_HOME" "$TMPDIR"

# 1. Select a Gradle-compatible JDK (17 or 21; Gradle 8.9 fails on JDK 23+)
select_jdk() {
    local current_ver=""
    if command -v java >/dev/null 2>&1; then
        current_ver="$(java -version 2>&1 | sed -n 's/.*version "\([0-9]*\).*/\1/p' | head -n 1 || true)"
    fi
    if [ -n "$current_ver" ] && [ "$current_ver" -ge 17 ] && [ "$current_ver" -le 21 ]; then
        return 0
    fi
    for candidate in \
        "/usr/lib/jvm/java-21-openjdk-amd64" \
        "/usr/lib/jvm/java-17-openjdk-amd64" \
        "/usr/lib/jvm/default-java"; do
        if [ -x "$candidate/bin/java" ]; then
            local ver
            ver="$("$candidate/bin/java" -version 2>&1 | sed -n 's/.*version "\([0-9]*\).*/\1/p' | head -n 1 || true)"
            if [ -n "$ver" ] && [ "$ver" -ge 17 ] && [ "$ver" -le 21 ]; then
                export JAVA_HOME="$candidate"
                export PATH="$JAVA_HOME/bin:$PATH"
                echo ">>> Using JDK $ver at $JAVA_HOME"
                return 0
            fi
        fi
    done
    echo "ERROR: Gradle 8.9 requires JDK 17-21 (found JDK ${current_ver:-none}). Install openjdk-21-jdk or set JAVA_HOME."
    exit 1
}
select_jdk

# 2. Locate or bootstrap Android SDK
if [ -z "${ANDROID_HOME:-}" ] && [ -z "${ANDROID_SDK_ROOT:-}" ]; then
    for candidate in "$TOOLCHAIN_DIR/android-sdk" "$HOME/Android/Sdk" "/usr/lib/android-sdk" "/opt/android-sdk"; do
        if [ -d "$candidate" ]; then
            export ANDROID_HOME="$candidate"
            export ANDROID_SDK_ROOT="$candidate"
            break
        fi
    done
fi

if [ -z "${ANDROID_HOME:-}" ]; then
    echo ">>> Downloading Android Command-line Tools into $TOOLCHAIN_DIR/android-sdk ..."
    mkdir -p "$TOOLCHAIN_DIR/android-sdk/cmdline-tools"
    CMDLINE_ZIP="$TOOLCHAIN_DIR/cmdline-tools.zip"
    curl -fL "https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip" -o "$CMDLINE_ZIP"
    unzip -q -o "$CMDLINE_ZIP" -d "$TOOLCHAIN_DIR/android-sdk/cmdline-tools"
    mv "$TOOLCHAIN_DIR/android-sdk/cmdline-tools/cmdline-tools" "$TOOLCHAIN_DIR/android-sdk/cmdline-tools/latest"
    rm -f "$CMDLINE_ZIP"
    export ANDROID_HOME="$TOOLCHAIN_DIR/android-sdk"
    export ANDROID_SDK_ROOT="$TOOLCHAIN_DIR/android-sdk"
fi

SDKMANAGER="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
if [ -x "$SDKMANAGER" ] && [ ! -d "$ANDROID_HOME/platforms/android-34" ]; then
    echo ">>> Installing Android SDK 34 & Build-Tools 34.0.0 ..."
    yes | "$SDKMANAGER" --licenses >/dev/null || true
    "$SDKMANAGER" "platforms;android-34" "build-tools;34.0.0"
fi

# 3. Locate or bootstrap Gradle
GRADLE_BIN=""
if [ -x "./gradlew" ]; then
    GRADLE_BIN="./gradlew"
elif command -v gradle >/dev/null 2>&1; then
    GRADLE_BIN="gradle"
elif [ -x "$TOOLCHAIN_DIR/gradle-8.9/bin/gradle" ]; then
    GRADLE_BIN="$TOOLCHAIN_DIR/gradle-8.9/bin/gradle"
else
    echo ">>> Downloading Gradle 8.9 into $TOOLCHAIN_DIR ..."
    mkdir -p "$TOOLCHAIN_DIR"
    GRADLE_ZIP="$TOOLCHAIN_DIR/gradle.zip"
    curl -fL "https://services.gradle.org/distributions/gradle-8.9-bin.zip" -o "$GRADLE_ZIP"
    unzip -q -o "$GRADLE_ZIP" -d "$TOOLCHAIN_DIR"
    rm -f "$GRADLE_ZIP"
    GRADLE_BIN="$TOOLCHAIN_DIR/gradle-8.9/bin/gradle"
fi

# 4. Build APK
echo ">>> Building debug APK ..."
"$GRADLE_BIN" assembleDebug

APK="$ROOT_DIR/app/build/outputs/apk/debug/app-debug.apk"
echo ""
echo "Built: $APK"

# 5. Auto-detect a connected MTP phone (or use MTP_URI if passed) and copy APK
MTP_URI="${MTP_URI:-${1:-}}"
if [ -z "$MTP_URI" ] && command -v gio >/dev/null 2>&1; then
    MTP_URI="$(gio mount -l 2>/dev/null | grep -oE 'mtp://[^ ]+' | head -n 1 || true)"
fi

if [ -n "$MTP_URI" ] && command -v gio >/dev/null 2>&1; then
    MTP_URI="${MTP_URI%/}"
    STORAGE_DIR="$(gio list "$MTP_URI/" 2>/dev/null | head -n 1 || true)"
    if [ -n "$STORAGE_DIR" ]; then
        DEST="$MTP_URI/$STORAGE_DIR/Download/ConsoleOracle-debug.apk"
        echo ">>> Copying APK to $DEST ..."
        if gio copy "$APK" "$DEST"; then
            echo "Done! Open My Files -> Download -> ConsoleOracle-debug.apk on your phone to install."
            exit 0
        fi
    fi
fi

echo "Connect/unlock your Android phone (MTP File Transfer) and copy:"
echo "  $APK -> <phone>/Download/ConsoleOracle-debug.apk"
echo "Or install via ADB:"
echo "  adb install -r \"$APK\""
