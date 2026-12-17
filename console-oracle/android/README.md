# Console Oracle Android APK

Lightweight, AMOLED dark-mode monospace status console for **Android 5.0+ (`minSdk = 21`, tested for Samsung Galaxy S5)** that monitors headless consoles (**PS4, PS3, Xbox, Xbox 360**) and **Local LLMs** over LAN/USB.

## Features
- **Pure AMOLED Dark Mode & Keep-Awake**: `#000000` background and `FLAG_KEEP_SCREEN_ON` so a phone plugged into a console via USB stays on as a live status display without burn-in.
- **Auto-Refresh (15s) + Live Header**: Shows USB/AC power status, active network interfaces, live online nodes, and a scrolling timestamped log.
- **Real Garlic Queue & Console Oracle Probes**:
  - **PS4**: Garlic-LLM (`:8080` `/v1/models` & `/health`), GoldHEN FTP (`:2121`)
  - **PS3**: webMAN MOD (`:80` `/cpursx.ps3` with CPU/RSX temps), Console Oracle (`:8080`/`:8081` `/api/status`), FTP (`:21`)
  - **Xbox 360 / Xbox**: Console Oracle (`:8080`/`:8081` `/api/status`), Aurora Nova HTTP (`:9999`), FTP (`:21`), Xbox HTTP (`:80`)
  - **Local LLMs**: Garlic-LLM / llama.cpp (`:8080`, `:9931`), LM Studio (`:1234`), Ollama (`:11434`), OpenAI-compatible APIs (`:8000`) with loaded model names
- **Zero OS-Drive Clutter**: `build-apk.sh` / `build-apk.bat` pin `GRADLE_USER_HOME`, `ANDROID_USER_HOME`, and `TMPDIR` inside `console-oracle/android/.toolchain/`.

## Easy Build
- **Linux / macOS** (auto-selects JDK 17–21, bootstraps SDK/Gradle into `.toolchain/`, and auto-copies to a connected MTP phone):
  ```bash
  cd console-oracle/android
  ./build-apk.sh
  ```
- **Windows**:
  ```bat
  cd console-oracle\android
  build-apk.bat
  ```
- **Android Studio**: Open `console-oracle/android/` and click **Build > Build APK(s)**.

## Install on Phone
Copy `app/build/outputs/apk/debug/app-debug.apk` to your phone's `Download/` folder via USB (MTP) and tap it to install, or run:
```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```
