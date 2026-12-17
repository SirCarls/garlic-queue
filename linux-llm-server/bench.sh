#!/usr/bin/env bash
# ==============================================================================
# bench.sh — Run the 10-question math/logic/code benchmark against localhost
# ==============================================================================

set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
CONF="$HERE/config.env"
KEY_FILE="$HERE/secrets/api.key"
Q_FILE="$HERE/bench-questions.json"

if [ ! -f "$Q_FILE" ]; then
    echo "Missing bench-questions.json in $HERE" >&2
    exit 1
fi

PORT="8080"
[ -f "$CONF" ] && source "$CONF"
API_KEY=""
[ -f "$KEY_FILE" ] && API_KEY="$(tr -d '\r\n' < "$KEY_FILE")"

mkdir -p "$HERE/logs"
OUT_CSV="$HERE/logs/bench-$(date +%Y%m%d-%H%M%S).csv"

python3 - "$Q_FILE" "$PORT" "$API_KEY" "$OUT_CSV" <<'PY'
import csv, json, sys, time, urllib.request, urllib.error

q_file, port, api_key, out_csv = sys.argv[1:5]
data = json.load(open(q_file, encoding="utf-8"))
suffix = data.get("suffix", "")
url = f"http://127.0.0.1:{port}/v1/chat/completions"

headers = {"Content-Type": "application/json"}
if api_key:
    headers["Authorization"] = f"Bearer {api_key}"

passed = 0
rows = []
print(f"Benchmarking http://127.0.0.1:{port} ({len(data['questions'])} questions)...")
for item in data["questions"]:
    prompt = f"{item['q']}\n{suffix}".strip()
    body = json.dumps({
        "model": "local",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": 256,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        text = res["choices"][0]["message"]["content"]
    except Exception as exc:
        print(f"  [ERROR] {item['id']}: {exc}")
        print("Make sure ./start.sh is running in another terminal first!")
        sys.exit(1)
    dt = round(time.time() - t0, 2)
    low = text.lower()
    ok_expect = all(any(opt.lower() in low for opt in group) for group in item.get("expect", []))
    ok_forbid = not any(bad.lower() in low for bad in item.get("forbid", []))
    ok = ok_expect and ok_forbid
    passed += int(ok)
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {item['id']:<14} ({dt}s)")
    rows.append([item["id"], status, dt, text.replace("\n", " ")[:200]])

with open(out_csv, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["id", "status", "seconds", "reply_snippet"])
    w.writerows(rows)

print(f"\nScore: {passed}/{len(data['questions'])} passed. Saved to: {out_csv}")
PY
