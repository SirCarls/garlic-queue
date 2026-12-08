# Shared by launch_gui.sh and launch_webui.sh: checks this PC can build, then sets up the
# portable runtime in .runtime/ (nothing is installed system-wide). Sourced, not run.

fail() {
    echo
    echo "Can't start: $1"
    shift
    for line in "$@"; do echo "  $line"; done
    echo
    exit 1
}

preflight() {
    case "$(uname -s)" in
        Linux) ;;
        Darwin) fail "this builder runs on Linux only (the PS3 and 360 tools it downloads are Linux builds)." \
                     "Use a Linux PC, or a Linux virtual machine on this Mac." ;;
        *) fail "this builder runs on Linux only." \
                "On Windows, install WSL 2 with Ubuntu (in PowerShell: wsl --install), then run this inside Ubuntu," \
                "from a folder in your Ubuntu home (e.g. ~/oracle), not from C:\\ (/mnt/c)." ;;
    esac
    if [ "$(id -u)" = "0" ]; then
        fail "please don't run this as root or with sudo." \
             "Run it as your normal user: bash $(basename "$0")"
    fi
    # make and the PS3/360 SDK makefiles can't handle spaces or unusual characters in paths.
    if ! printf '%s' "$DIR" | LC_ALL=C grep -qE '^[A-Za-z0-9/._+@-]+$'; then
        fail "the folder path has spaces or special characters:" \
             "  $DIR" \
             "The build tools can't handle those. Move the folder somewhere simple, e.g.:" \
             "  mv \"$DIR\" ~/oracle    then run:  bash ~/oracle/$(basename "$0")"
    fi
    case "$DIR" in
        /mnt/[a-z]/*) if grep -qi microsoft /proc/version 2>/dev/null; then
            fail "this folder is on a Windows drive ($DIR)." \
                 "Builds there are very slow and break (no Linux permissions or links)." \
                 "Copy the folder into your Ubuntu home first:  cp -r \"$DIR\" ~/oracle" ; fi ;;
    esac
    # The tools need a drive that can run programs and keep Linux links and permissions
    # (FAT/exFAT/NTFS USB drives and 'noexec' mounts can't).
    local t="$DIR/.runtime/.check.$$"
    mkdir -p "$DIR/.runtime" 2>/dev/null || fail "can't write to this folder ($DIR)." "Check you own it: ls -ld \"$DIR\""
    if ! { printf '#!/bin/sh\nexit 0\n' > "$t" && chmod +x "$t" && "$t" && ln -sf "$t" "$t.l" && [ -L "$t.l" ]; } 2>/dev/null; then
        rm -f "$t" "$t.l"
        fail "this folder is on a drive that can't run programs or keep Linux links (USB stick or" \
             "Windows-formatted drive?). Move the folder to your home folder, e.g. ~/oracle, and run it there."
    fi
    rm -f "$t" "$t.l"
    local free_kb
    free_kb=$(df -Pk "$DIR" 2>/dev/null | awk 'NR==2{print $4}')
    if [ -n "$free_kb" ] && [ "$free_kb" -lt 3000000 ]; then
        fail "less than 3 GB free on this drive ($((free_kb / 1024)) MB)." \
             "The PS3 tools need about 3 GB; the 360 tools about 8 GB more while they build."
    elif [ -n "$free_kb" ] && [ "$free_kb" -lt 12000000 ]; then
        echo "Note: $((free_kb / 1024 / 1024)) GB free. Enough for the PS3; the Xbox 360 tools need about 12 GB while building."
    fi
}

setup_runtime() {   # $1 = 1 to include Tk (desktop window)
    RUNTIME_DIR="$DIR/.runtime"
    ENV_DIR="$RUNTIME_DIR/env"
    MM_BIN="$RUNTIME_DIR/bin/micromamba"
    STATE_DIR="$DIR/.local_state"
    mkdir -p "$RUNTIME_DIR/bin" "$STATE_DIR/home" "$STATE_DIR/tmp" \
             "$STATE_DIR/cache" "$STATE_DIR/config" "$STATE_DIR/share" \
             "$STATE_DIR/pip_cache" "$STATE_DIR/pkgs"

    ORIG_HOME="${HOME:-}"
    if [ -z "${XAUTHORITY:-}" ] && [ -n "$ORIG_HOME" ] && [ -f "$ORIG_HOME/.Xauthority" ]; then
        export XAUTHORITY="$ORIG_HOME/.Xauthority"
    fi
    export HOME="$STATE_DIR/home"
    export TMPDIR="$STATE_DIR/tmp"
    export XDG_CACHE_HOME="$STATE_DIR/cache"
    export XDG_CONFIG_HOME="$STATE_DIR/config"
    export XDG_DATA_HOME="$STATE_DIR/share"
    export PIP_CACHE_DIR="$STATE_DIR/pip_cache"
    export PIP_CONFIG_FILE=/dev/null
    export PIP_DISABLE_PIP_VERSION_CHECK=1
    export MAMBA_ROOT_PREFIX="$RUNTIME_DIR"
    export CONDA_PKGS_DIRS="$STATE_DIR/pkgs"
    export PYTHONNOUSERSITE=1
    export PYTHONDONTWRITEBYTECODE=1

    if [ ! -x "$MM_BIN" ]; then
        echo "First start: downloading the portable package manager (micromamba) into $RUNTIME_DIR ..."
        local sub
        case "$(uname -m)" in
            x86_64|amd64) sub="linux-64" ;;
            aarch64|arm64) sub="linux-aarch64" ;;
            *) fail "this PC's processor ($(uname -m)) isn't supported; use a 64-bit Intel/AMD or ARM PC." ;;
        esac
        local url="https://micro.mamba.pm/api/micromamba/${sub}/latest"
        local arc="$STATE_DIR/tmp/micromamba.tar.bz2"
        if command -v curl >/dev/null 2>&1 && command -v bzip2 >/dev/null 2>&1; then
            curl -fsSL --retry 3 "$url" -o "$arc" && tar -xjf "$arc" -C "$RUNTIME_DIR" bin/micromamba
        elif command -v python3 >/dev/null 2>&1; then
            python3 - "$url" "$arc" "$RUNTIME_DIR" << 'PYBOOT'
import sys, tarfile, urllib.request
url, arc, dest = sys.argv[1], sys.argv[2], sys.argv[3]
urllib.request.urlretrieve(url, arc)
with tarfile.open(arc, "r:bz2") as tf:
    tf.extract("bin/micromamba", dest)
PYBOOT
        else
            fail "neither curl+bzip2 nor python3 is installed, so the first download can't start." \
                 "Ubuntu/Debian: sudo apt install curl bzip2    Fedora: sudo dnf install curl bzip2" \
                 "Arch: sudo pacman -S curl bzip2"
        fi
        rm -f "$arc"
        [ -f "$MM_BIN" ] || fail "the download didn't work. Check this PC is online, then run this again."
        chmod +x "$MM_BIN"
    fi

    local tk=""
    [ "$1" = 1 ] && tk="tk=8.6"
    if [ ! -x "$ENV_DIR/bin/python" ] || [ ! -x "$ENV_DIR/bin/make" ]; then
        echo "First start: installing portable Python, make and helpers into $ENV_DIR (a few minutes) ..."
        "$MM_BIN" create -y -p "$ENV_DIR" --root-prefix "$RUNTIME_DIR" -c conda-forge --override-channels \
            python=3.12 pip $tk ca-certificates \
            make bash coreutils sed grep tar zstd gzip xz bzip2 \
            gmp mpfr mpc zlib \
            || fail "installing the portable runtime failed (see above). Check this PC is online and run this again;" \
                    "it continues where it stopped."
    elif [ -n "$tk" ] && ! "$ENV_DIR/bin/python" -c "import tkinter" >/dev/null 2>&1; then
        echo "Adding portable Tk 8.6 to $ENV_DIR ..."
        "$MM_BIN" install -y -p "$ENV_DIR" --root-prefix "$RUNTIME_DIR" -c conda-forge --override-channels tk=8.6 \
            || fail "installing Tk failed. Check this PC is online and run this again."
    fi

    export PATH="$ENV_DIR/bin"
    [ -f "$ENV_DIR/ssl/cacert.pem" ] && export SSL_CERT_FILE="$ENV_DIR/ssl/cacert.pem"
    for d in "$ENV_DIR"/lib/tcl8.* "$ENV_DIR"/lib/tcl9.*; do [ -d "$d" ] && export TCL_LIBRARY="$d" && break; done
    for d in "$ENV_DIR"/lib/tk8.* "$ENV_DIR"/lib/tk9.*; do [ -d "$d" ] && export TK_LIBRARY="$d" && break; done

    if ! "$ENV_DIR/bin/python" -c "import mcp" >/dev/null 2>&1; then
        echo "Installing the MCP library into the portable runtime ..."
        "$ENV_DIR/bin/python" -m pip install --no-user -q mcp \
            || echo "Note: couldn't install 'mcp' (only needed for the MCP tools); the builder works without it."
    fi
}
