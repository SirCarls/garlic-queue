#!/usr/bin/env bash
# ==============================================================================
# rotate-key.sh — Generate a brand-new secrets/api.key (chmod 600)
# ==============================================================================

set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
mkdir -p "$HERE/secrets"
chmod 700 "$HERE/secrets"
KEY_FILE="$HERE/secrets/api.key"

if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32 > "$KEY_FILE"
else
    python3 -c 'import secrets; print(secrets.token_hex(32))' > "$KEY_FILE"
fi
chmod 600 "$KEY_FILE"

echo "New private API key generated at: $KEY_FILE"
echo "Restart ./start.sh so the old key stops working immediately."
