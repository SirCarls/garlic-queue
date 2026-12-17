@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "ROOT_DIR=%cd%"
set "TOOLCHAIN_DIR=%ROOT_DIR%\.toolchain"
set "GRADLE_USER_HOME=%TOOLCHAIN_DIR%\.gradle-home"
set "ANDROID_USER_HOME=%TOOLCHAIN_DIR%\.android-home"
set "TEMP=%TOOLCHAIN_DIR%\.tmp"
set "TMP=%TOOLCHAIN_DIR%\.tmp"

if not exist "%GRADLE_USER_HOME%" mkdir "%GRADLE_USER_HOME%"
if not exist "%ANDROID_USER_HOME%" mkdir "%ANDROID_USER_HOME%"
if not exist "%TEMP%" mkdir "%TEMP%"

if "%ANDROID_HOME%"=="" (
    if exist "%TOOLCHAIN_DIR%\android-sdk" (
        set "ANDROID_HOME=%TOOLCHAIN_DIR%\android-sdk"
    ) else if exist "%LOCALAPPDATA%\Android\Sdk" (
        set "ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk"
    )
)

if "%ANDROID_HOME%"=="" (
    echo ERROR: ANDROID_HOME is not set and no Android SDK was found.
    echo Install Android Studio or Android SDK Command-line Tools, then set ANDROID_HOME.
    exit /b 1
)
set "ANDROID_SDK_ROOT=%ANDROID_HOME%"

if exist "gradlew.bat" (
    call gradlew.bat assembleDebug
) else (
    where gradle >nul 2>nul
    if %errorlevel%==0 (
        call gradle assembleDebug
    ) else (
        echo ERROR: Neither gradlew.bat nor gradle was found.
        echo Open "%ROOT_DIR%" in Android Studio or install Gradle and re-run build-apk.bat.
        exit /b 1
    )
)

if %errorlevel% neq 0 exit /b %errorlevel%

echo.
echo Built: %ROOT_DIR%\app\build\outputs\apk\debug\app-debug.apk
echo Copy it to your phone's Download folder and tap it to install, or run:
echo   adb install -r app\build\outputs\apk\debug\app-debug.apk
