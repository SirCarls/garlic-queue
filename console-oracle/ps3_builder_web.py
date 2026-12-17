#!/usr/bin/env python3
from __future__ import annotations
import http.cookies
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from builder_auth import AuthError, AuthManager
from ps3_oracle_core import LOCAL_STATE, BuilderBackend, ensure_local_state_dirs, new_api_key

AUTH = AuthManager(LOCAL_STATE / "builder_auth.json")
COOKIE = "ps3b_sid"
BACKEND = None  # created in main(), after --reset-password is handled

PC_WEBUI_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PS3 + Xbox 360 PowerPC Oracle — Portable Builder</title>
<style>
:root{color-scheme:dark;--bg:#0d1117;--card:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--ac:#22c55e;--cy:#38bdf8;--pu:#8b5cf6;--bl:#2563eb;--rd:#f87171;--am:#f59e0b}
*{box-sizing:border-box}
body{margin:0;padding:20px;background:var(--bg);color:var(--tx);font-family:system-ui,-apple-system,sans-serif}
.wrap{max-width:1040px;margin:0 auto;display:grid;gap:14px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px}
h1{margin:0 0 6px;font-size:21px;color:var(--ac)}
.meta{font-family:monospace;font-size:12px;color:var(--mut);margin-bottom:8px;word-break:break-all}
.pills{display:flex;gap:8px;flex-wrap:wrap}
.pill{background:#0b0f14;border:1px solid var(--bd);border-radius:999px;padding:4px 10px;font-size:12px;font-family:monospace}
.pill b{color:var(--cy)}
.tele{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:12px 16px}
.tele-left{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-family:monospace;font-size:13px}
.tele-right{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--mut)}
.dot{width:10px;height:10px;border-radius:50%;background:#484f58;display:inline-block}
.dot.on{background:var(--ac);box-shadow:0 0 8px var(--ac)}
.dot.off{background:var(--rd)}
.tchip{background:#0b0f14;border:1px solid var(--bd);border-radius:6px;padding:4px 9px}
.tchip .lbl{color:var(--mut);margin-right:4px}
.t-cool{color:var(--ac);font-weight:700}
.t-warm{color:var(--am);font-weight:700}
.t-hot{color:var(--rd);font-weight:700}
.t-mut{color:var(--mut)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
label{display:block;font-size:12px;color:var(--mut);margin-bottom:4px}
input,select{width:100%;padding:8px 10px;border-radius:6px;border:1px solid var(--bd);background:#0b0f14;color:var(--tx);font-family:monospace;font-size:13px}
.inline{display:flex;gap:6px}
.btns{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:8px;margin-top:10px}
button,a.btn{display:inline-flex;align-items:center;justify-content:center;padding:9px 12px;border-radius:7px;border:0;color:#fff;font-weight:600;font-size:13px;cursor:pointer;text-decoration:none;background:#30363d}
button.sm{padding:5px 10px;font-size:12px}
button:disabled{opacity:0.45;cursor:not-allowed}
button:hover:not(:disabled),a.btn:hover{filter:brightness(1.12)}
.g{background:#16a34a}.g2{background:#15803d}.pu{background:#7c3aed}.bl{background:#2563eb}.cy{background:#0891b2}.rd{background:#991b1b}
#log{background:#070a0f;border:1px solid var(--bd);border-radius:8px;padding:12px;height:300px;overflow:auto;font-family:ui-monospace,SFMono-Regular,monospace;font-size:12px;line-height:1.45;white-space:pre-wrap;color:#cbd5e1;margin:0}
.bar{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.badge{font-size:12px;font-family:monospace;color:var(--ac)}
.authbg{position:fixed;inset:0;background:rgba(5,8,12,.92);display:flex;align-items:center;justify-content:center;z-index:9}
.authbox{width:min(420px,92vw)}.authbox input{margin-bottom:6px}
</style>
</head>
<body>
<div id="auth" class="authbg" style="display:none">
  <div class="card authbox">
    <h1 id="authTitle">Log in</h1>
    <div id="authSetup" style="display:none">
      <p class="meta">Choose the password for this builder. The setup code is printed in the terminal that started it.</p>
      <label>Setup code (from the terminal)</label><input id="authCode" autocomplete="off">
    </div>
    <div id="authCurrentRow" style="display:none"><label>Current password</label><input id="authCurrent" type="password" autocomplete="current-password"></div>
    <label id="authPwLabel">Password</label><input id="authPw" type="password" autocomplete="current-password">
    <div id="authConfirmRow" style="display:none"><label>Repeat password (10+ characters)</label><input id="authConfirm" type="password" autocomplete="new-password"></div>
    <div class="btns" style="grid-template-columns:1fr 1fr"><button class="g" id="authGo" onclick="authSubmit()">Log in</button>
    <button id="authCancel" style="display:none" onclick="hideAuth()">Cancel</button></div>
    <div id="authMsg" class="meta" style="margin-top:10px;color:#f87171"></div>
  </div>
</div>
<div class="wrap">
  <div class="card">
    <div class="bar"><h1>PS3 + Xbox 360 PowerPC / FPU / VMX / VMX128 Oracle — Portable Builder</h1>
    <span><button type="button" class="sm no-lock" onclick="showChange()">Change password</button>
    <button type="button" class="sm no-lock" onclick="logout()">Log out</button></span></div>
    <div class="meta" id="rootPath">Portable Root: ...</div>
    <div class="pills" id="pills"></div>
  </div>

  <div class="card tele">
    <div class="tele-left">
      <span class="dot" id="teleDot"></span>
      <span style="font-weight:700;color:#e6edf3">webMAN MOD</span>
      <span class="tchip"><span class="lbl">CPU</span><span id="tCpu" class="t-mut">--</span></span>
      <span class="tchip"><span class="lbl">RSX</span><span id="tRsx" class="t-mut">--</span></span>
      <span class="tchip"><span class="lbl">FAN</span><span id="tFan" class="t-mut">--</span></span>
      <span class="tchip" id="tExtraWrap" style="display:none"><span id="tExtra" class="t-mut"></span></span>
      <span id="tNote" style="font-size:12px;color:#8b949e">Waiting for PS3...</span>
    </div>
    <div class="tele-right">
      <label style="display:inline-flex;align-items:center;gap:5px;margin:0;cursor:pointer">
        <input id="teleAuto" type="checkbox" checked style="width:auto;margin:0"> Auto (5s)
      </label>
      <button type="button" class="sm no-lock" onclick="pollTelemetry(true)">Refresh</button>
    </div>
  </div>

  <div class="card">
    <div class="grid">
      <div><label>Default Port (1024-65535)</label><input id="port"></div>
      <div>
        <label>X-API-Key (baked into PS3 PKG &amp; MCP)</label>
        <div class="inline"><input id="api_key" type="password" autocomplete="off"><button type="button" onclick="randKey()">Random</button></div>
      </div>
      <div><label>PS3 LAN IP (webMAN / Test / Live UI)</label><input id="ps3_ip"></div>
      <div><label>webMAN FTP User</label><input id="ftp_user"></div>
      <div><label>webMAN FTP / HTTP Password (optional)</label><input id="ftp_pass" type="password" placeholder="blank for anonymous"></div>
      <div><label>XMB App Title</label><input id="title"></div>
      <div><label>PS3 App ID (9 chars A-Z0-9)</label><input id="appid" maxlength="9"></div>
      <div><label>PS3 USB link cable, PC end (optional)</label><input id="ps3_link" placeholder="blank: network; /dev/ttyUSB0, or the BT adapter address on the TV"></div>
      <div>
        <label>Local Toolchain Archive (optional, in folder or path)</label>
        <div class="inline"><input id="archive_path" placeholder="drop .tar.gz/.zip in folder"><button type="button" onclick="loadArchive()">Load</button></div>
      </div>
    </div>

    <div class="btns">
      <button class="g2" onclick="runAction('/api/setup')">1. Download Toolchain &amp; Deps</button>
      <button class="g" onclick="runAction('/api/build')">2. Build &amp; Verify .pkg</button>
      <button class="pu" onclick="deployWebman()">3. Deploy via webMAN MOD</button>
      <button class="bl" onclick="runAction('/api/export_mcp')">4. Export Portable MCP</button>
      <button class="cy" onclick="runAction('/api/test')">Test PS3 Node (All Ops)</button>
      <button class="g" onclick="runAction('/api/selftest', {which: 'ps3'})">Self-test PS3</button>
      <button onclick="runAction('/api/speedtest', {which: 'ps3'})">Speed test PS3</button>
      <a class="btn" id="openPs3" href="#" target="_blank" rel="noopener">Open PS3 Live Web UI</a>
      <button class="rd" onclick="cleanBuild()">Clean Build</button>
    </div>
  </div>

  <div class="card">
    <div style="font-weight:700;color:#38bdf8;margin-bottom:8px">Xbox 360 oracle (libxenon, started from XeLL)</div>
    <div class="grid">
      <div><label>360 LAN IP</label><input id="x360_ip"></div>
      <div><label>360 Port (1024-65535)</label><input id="x360_port"></div>
      <div>
        <label>360 X-API-Key (baked into xenon.elf)</label>
        <div class="inline"><input id="x360_key" type="password" autocomplete="off"><button type="button" onclick="randKey360()">Random</button></div>
      </div>
      <div><label>360 USB folder (FAT32 stick root on this PC)</label><input id="x360_usb" placeholder="the stick's mount folder"></div>
      <div><label><input type="checkbox" id="x360_is_e" style="width:auto"> The 360 is a 360 E (for the Bad Update stick)</label></div>
      <div><label>Existing libxenon toolchain (optional)</label><input id="x360_devkit" placeholder="blank: build one in .xenondev/"></div>
      <div><label>360 USB link cable, PC end (optional)</label><input id="x360_link" placeholder="blank: network; /dev/ttyUSB1, or the BT adapter address on the TV"></div>
      <div style="grid-column:1/-1;font-size:12px;color:#fbbf24">USB link: two USB-to-TTL serial adapters (PL2303 at the console end) wired as in the README. Never join a console and the PC with a plain USB cable: it can damage the USB ports.</div>
    </div>
    <div class="btns">
      <button class="g2" onclick="runAction('/api/x360_toolchain')">A. Build 360 Toolchain (long)</button>
      <button class="g" onclick="runAction('/api/x360_build')">B. Build 360 Oracle</button>
      <button onclick="usbAction('/api/x360_softmod_usb', 'Put Peer Pressure installer on')">First time: put Peer Pressure on the USB stick</button>
      <button onclick="usbAction('/api/x360_badupdate_usb', 'Write Bad Update files to')">Or: make the Bad Update stick (from x360/badupdate/)</button>
      <button class="pu" onclick="usbAction('/api/x360_deploy', 'Copy xenon.elf to')">C. Copy to USB as xenon.elf</button>
      <button class="cy" onclick="runAction('/api/x360_test')">Test 360 Node</button>
      <button class="g" onclick="runAction('/api/selftest', {which: 'x360'})">Self-test 360</button>
      <button onclick="runAction('/api/speedtest', {which: 'x360'})">Speed test 360</button>
      <a class="btn" id="open360" href="#" target="_blank" rel="noopener">Open 360 Web UI</a>
      <button class="bl" onclick="runAction('/api/compare')">Compare PS3 vs 360</button>
    </div>
  </div>

  <div class="card">
    <div class="bar">
      <span style="font-weight:600;font-size:14px">Build &amp; Deploy Console</span>
      <span class="badge" id="busyBadge">IDLE</span>
    </div>
    <pre id="log"></pre>
  </div>
</div>

<script>
let TOKEN = "";
let authMode = "login";

function show(id, on) { document.getElementById(id).style.display = on ? '' : 'none'; }
function setAuthMode(mode, msg) {
  authMode = mode;
  document.getElementById('authTitle').textContent = mode === 'setup' ? 'Set a password' : mode === 'change' ? 'Change password' : 'Log in';
  document.getElementById('authGo').textContent = mode === 'setup' ? 'Set password' : mode === 'change' ? 'Change' : 'Log in';
  document.getElementById('authPwLabel').textContent = mode === 'login' ? 'Password' : 'New password';
  show('authSetup', mode === 'setup'); show('authConfirmRow', mode !== 'login');
  show('authCurrentRow', mode === 'change'); show('authCancel', mode === 'change');
  document.getElementById('authMsg').textContent = msg || '';
  ['authPw', 'authConfirm', 'authCurrent'].forEach(i => document.getElementById(i).value = '');
  document.getElementById('auth').style.display = 'flex';
  document.getElementById(mode === 'setup' ? 'authCode' : mode === 'change' ? 'authCurrent' : 'authPw').focus();
}
function hideAuth() { document.getElementById('auth').style.display = 'none'; }
function showChange() { setAuthMode('change'); }
async function authCheck(msg) {
  try {
    const r = await fetch('/api/auth', {credentials: 'same-origin'});
    const d = await r.json();
    if (d.logged_in && d.token) { TOKEN = d.token; hideAuth(); startApp(); return; }
    TOKEN = '';
    setAuthMode(d.configured ? 'login' : 'setup', msg);
  } catch (e) { setAuthMode('login', 'Builder unreachable: ' + e); }
}
async function authSubmit() {
  const v = id => document.getElementById(id).value;
  let path = '/api/auth/login', body = {password: v('authPw')};
  if (authMode === 'setup') { path = '/api/auth/setup'; body = {code: v('authCode'), password: v('authPw'), confirm: v('authConfirm')}; }
  if (authMode === 'change') { path = '/api/auth/change'; body = {current: v('authCurrent'), password: v('authPw'), confirm: v('authConfirm')}; }
  const headers = {'Content-Type': 'application/json'};
  if (TOKEN) headers['X-Builder-Token'] = TOKEN;
  const r = await fetch(path, {method: 'POST', credentials: 'same-origin', headers, body: JSON.stringify(body)});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { document.getElementById('authMsg').textContent = d.error || ('Failed: ' + r.status); return; }
  TOKEN = d.token; hideAuth(); startApp();
}
document.getElementById('auth').addEventListener('keydown', e => { if (e.key === 'Enter') authSubmit(); });
async function logout() {
  await fetch('/api/auth/logout', {method: 'POST', credentials: 'same-origin', headers: {'X-Builder-Token': TOKEN}});
  TOKEN = ''; hydrated = false; setAuthMode('login', 'Logged out.');
}
function authLost(r) { if (r.status === 401 || r.status === 403) { TOKEN = ''; authCheck('Session ended. Log in again.'); return true; } return false; }
let logIdx = 0;
let hydrated = false;

function gatherCfg() {
  return {
    port: document.getElementById('port').value.trim(),
    api_key: document.getElementById('api_key').value.trim(),
    ps3_ip: document.getElementById('ps3_ip').value.trim(),
    ftp_user: document.getElementById('ftp_user').value.trim(),
    ftp_pass: document.getElementById('ftp_pass').value,
    title: document.getElementById('title').value.trim(),
    appid: document.getElementById('appid').value.trim().toUpperCase(),
    x360_ip: document.getElementById('x360_ip').value.trim(),
    x360_port: document.getElementById('x360_port').value.trim(),
    x360_key: document.getElementById('x360_key').value.trim(),
    x360_usb: document.getElementById('x360_usb').value.trim(),
    x360_devkit: document.getElementById('x360_devkit').value.trim(),
    ps3_link: document.getElementById('ps3_link').value.trim(),
    x360_link: document.getElementById('x360_link').value.trim(),
    x360_is_e: document.getElementById('x360_is_e').checked ? '1' : ''
  };
}

function updatePs3Link() {
  const ip = document.getElementById('ps3_ip').value.trim() || '192.168.1.50';
  const port = document.getElementById('port').value.trim() || '8080';
  document.getElementById('openPs3').href = 'http://' + ip + ':' + port + '/';
  const xip = document.getElementById('x360_ip').value.trim() || '192.168.1.60';
  const xport = document.getElementById('x360_port').value.trim() || '8080';
  document.getElementById('open360').href = 'http://' + xip + ':' + xport + '/';
}
['ps3_ip','port','x360_ip','x360_port'].forEach(id => document.getElementById(id).addEventListener('input', updatePs3Link));

function tempClass(c) {
  if (c === null || c === undefined) return 't-mut';
  if (c >= 75) return 't-hot';
  if (c >= 68) return 't-warm';
  return 't-cool';
}

function renderPills(s) {
  const pills = document.getElementById('pills');
  pills.textContent = '';
  [['Runtime', s.runtime], ['PS3 Toolchain', s.toolchain], ['C Deps', s.deps], ['PKG', s.pkg], ['360 Toolchain', s.x360_toolchain], ['360 ELF', s.x360_elf]].forEach(([k, val]) => {
    const sp = document.createElement('span');
    sp.className = 'pill';
    sp.append(k + ': ');
    const b = document.createElement('b');
    b.textContent = String(val);
    sp.append(b);
    pills.append(sp);
  });
}

async function pollTelemetry(force) {
  if (!TOKEN) return;
  const dot = document.getElementById('teleDot');
  const tCpu = document.getElementById('tCpu');
  const tRsx = document.getElementById('tRsx');
  const tFan = document.getElementById('tFan');
  const tNote = document.getElementById('tNote');
  const extraWrap = document.getElementById('tExtraWrap');
  const tExtra = document.getElementById('tExtra');
  const cfg = gatherCfg();
  try {
    const r = await fetch('/api/telemetry', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Builder-Token': TOKEN},
      body: JSON.stringify({ps3_ip: cfg.ps3_ip, ftp_user: cfg.ftp_user, ftp_pass: cfg.ftp_pass, force: !!force})
    });
    if (authLost(r) || !r.ok) return;
    const d = await r.json();
    if (!d.ok) {
      dot.className = 'dot off';
      tCpu.className = tRsx.className = tFan.className = 't-mut';
      tCpu.textContent = tRsx.textContent = tFan.textContent = '--';
      extraWrap.style.display = 'none';
      tNote.textContent = (d.ip ? d.ip + ' offline' : 'Offline') + (d.error ? ' (' + d.error + ')' : '');
      return;
    }
    dot.className = 'dot on';
    tCpu.className = tempClass(d.cpu_c);
    tRsx.className = tempClass(d.rsx_c);
    tCpu.textContent = d.cpu_c !== null ? (d.cpu_c + '°C') : '--';
    tRsx.textContent = d.rsx_c !== null ? (d.rsx_c + '°C') : '--';
    tFan.className = d.fan_pct !== null ? 't-cool' : 't-mut';
    tFan.textContent = d.fan_pct !== null ? (d.fan_pct + '%' + (d.fan_mode ? ' ' + d.fan_mode : '')) : '--';
    const extras = [];
    if (d.mem_free) extras.push('MEM ' + d.mem_free);
    if (d.hdd_free) extras.push('HDD ' + d.hdd_free);
    if (extras.length) {
      extraWrap.style.display = 'inline';
      tExtra.textContent = extras.join(' | ');
    } else {
      extraWrap.style.display = 'none';
    }
    tNote.textContent = d.ip + ' • ' + (d.thermal_status || 'ok').toUpperCase();
  } catch (_) {
    dot.className = 'dot off';
    tNote.textContent = 'Telemetry unavailable';
  }
}

async function apiPost(path, payload) {
  const r = await fetch(path, {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Builder-Token': TOKEN},
    body: JSON.stringify(payload || {})
  });
  const data = await r.json().catch(() => ({}));
  if (authLost(r)) return data;
  if (!r.ok) alert(data.error || ('Request failed: ' + r.status));
  return data;
}

async function runAction(path, extra) {
  await apiPost(path, Object.assign(gatherCfg(), extra || {}));
  pollState();
}
async function usbAction(path, label) {
  const cfg = gatherCfg();
  if (!cfg.x360_usb) { alert('Set the 360 USB folder first.'); return; }
  if (!confirm(label + ' USB stick:\n\n' + cfg.x360_usb + '\n\nMake sure this is your FAT32 Xbox 360 USB stick.')) return;
  await runAction(path);
}

async function randKey() {
  const d = await apiPost('/api/randomize_key', gatherCfg());
  if (d.api_key) document.getElementById('api_key').value = d.api_key;
}

async function randKey360() {
  const d = await apiPost('/api/randomize_x360_key', gatherCfg());
  if (d.x360_key) document.getElementById('x360_key').value = d.x360_key;
}

async function loadArchive() {
  const ap = document.getElementById('archive_path').value.trim();
  if (!ap) { alert('Enter an archive filename in the workspace or full path.'); return; }
  await apiPost('/api/load_archive', {archive_path: ap});
  pollState();
}

async function deployWebman() {
  const cfg = gatherCfg();
  if (!confirm('Upload finalized .pkg to ftp://' + (cfg.ftp_user || 'anonymous') + '@' + cfg.ps3_ip + '/dev_hdd0/packages/ps3-math-node.pkg and trigger webMAN MOD install?\n\nEnsure your PS3 is on the XMB.')) return;
  await apiPost('/api/deploy', cfg);
  pollState();
}

async function cleanBuild() {
  if (!confirm('Delete build/, temp files, and compiled .elf/.self/.pkg files?\n(.runtime and .ps3dev will be kept.)')) return;
  await apiPost('/api/clean', {});
  pollState();
}

async function pollState() {
  if (!TOKEN) return;
  try {
    const r = await fetch('/api/state?since=' + logIdx, {headers: {'X-Builder-Token': TOKEN}});
    if (authLost(r) || !r.ok) return;
    const s = await r.json();
    document.getElementById('rootPath').textContent = 'Portable Root: ' + s.work_dir;
    renderPills(s);

    if (!hydrated && s.config) {
      for (const k of ['port','api_key','ps3_ip','ftp_user','ftp_pass','title','appid','x360_ip','x360_port','x360_key','x360_usb','x360_devkit','ps3_link','x360_link']) {
        if (s.config[k] !== undefined) document.getElementById(k).value = s.config[k];
      }
      document.getElementById('x360_is_e').checked = s.config.x360_is_e === '1';
      if (s.archives && s.archives.length && !document.getElementById('archive_path').value) {
        document.getElementById('archive_path').value = s.archives[0];
      }
      updatePs3Link();
      hydrated = true;
      pollTelemetry(false);
    }

    document.getElementById('busyBadge').textContent = s.busy ? 'RUNNING...' : 'IDLE';
    document.querySelectorAll('button:not(.no-lock)').forEach(b => b.disabled = !!s.busy);

    if (s.logs && s.logs.length) {
      const box = document.getElementById('log');
      box.textContent += s.logs.join('\n') + '\n';
      logIdx = s.next_index;
      box.scrollTop = box.scrollHeight;
    }
  } catch (_) {}
}

let started = false;
function startApp() {
  pollState();
  if (started) return;
  started = true;
  setInterval(pollState, 450);
  setInterval(() => { if (TOKEN && hydrated && document.getElementById('teleAuto').checked) pollTelemetry(false); }, 5000);
}
authCheck();
</script>
</body>
</html>
"""


class BuilderHTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send(self, code: int, ctype: str, body: bytes, extra: list[tuple[str, str]] | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra or []:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, obj: dict, extra: list[tuple[str, str]] | None = None):
        self._send(code, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"), extra)

    def _sid(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            c = http.cookies.SimpleCookie(raw)
        except http.cookies.CookieError:
            return None
        return c[COOKIE].value if COOKIE in c else None

    def _cookie(self, sid: str, max_age: int = 12 * 3600) -> tuple[str, str]:
        return ("Set-Cookie", f"{COOKIE}={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}")

    def _check_origin(self) -> bool:
        """Requests that change things must come from this page (not another site)."""
        port = self.server.server_port
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site")
        if (origin and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")) or \
                (site and site not in ("same-origin", "none")):
            self._send_json(403, {"error": "Cross-site request refused."})
            return False
        return True

    def _read_json(self) -> dict | None:
        cl_raw = self.headers.get("Content-Length")
        try:
            length = int(cl_raw) if cl_raw is not None else 0
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length header"})
            return None
        if length < 0 or length > 65536:
            self._send_json(413 if length > 0 else 400, {"error": "Bad request size"})
            return None
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length > 0 else "{}"
        try:
            data = json.loads(raw) if raw.strip() else {}
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            self._send_json(400, {"error": "Invalid JSON body"})
            return None
        return data

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self._send_json(403, {"error": "Invalid Host header."})
            return False
        return True

    def _check_token(self) -> bool:
        """A valid login cookie and that session's token, on every API call."""
        if not AUTH.check(self._sid(), self.headers.get("X-Builder-Token", "")):
            self._send_json(401, {"error": "Log in first."})
            return False
        return True

    def _auth_post(self, path: str) -> None:
        data = self._read_json()
        if data is None:
            return
        s = lambda k: str(data.get(k, ""))  # noqa: E731
        try:
            if path == "/api/auth/logout":
                if not self._check_token():
                    return
                AUTH.logout(self._sid())
                self._send_json(200, {"ok": True}, [self._cookie("", 0)])
                return
            if path == "/api/auth/setup":
                sid, csrf = AUTH.set_first_password(s("code"), s("password"), s("confirm"))
            elif path == "/api/auth/login":
                sid, csrf = AUTH.login(s("password"))
            elif path == "/api/auth/change":
                if not self._check_token():
                    return
                sid, csrf = AUTH.change_password(self._sid() or "", s("current"), s("password"), s("confirm"))
            else:
                self._send_json(404, {"error": "Unknown auth route"})
                return
        except AuthError as exc:
            extra = [("Retry-After", str(exc.retry_after))] if exc.retry_after else None
            self._send_json(exc.status, {"error": str(exc)}, extra)
            return
        self._send_json(200, {"ok": True, "token": csrf}, [self._cookie(sid)])

    def do_GET(self):
        if not self._check_host():
            return
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(200, "text/html; charset=utf-8", PC_WEBUI_HTML.encode("utf-8"))
            return
        if parsed.path == "/api/auth":
            sid = self._sid()
            ok = AUTH.check(sid, None)
            self._send_json(200, {"configured": AUTH.configured(), "logged_in": ok,
                                  "token": AUTH.csrf_for(sid) if ok else None})
            return
        if parsed.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if parsed.path == "/api/state":
            if not self._check_token():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            since = int(qs.get("since", ["0"])[0]) if qs.get("since", ["0"])[0].isdigit() else 0
            self._send_json(200, BACKEND.get_state(since))
            return
        if parsed.path == "/api/telemetry":
            if not self._check_token():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            ip_override = qs.get("ip", [""])[0].strip() or None
            self._send_json(200, BACKEND.get_telemetry(ip_override=ip_override))
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if not self._check_host() or not self._check_origin():
            return
        if self.path.startswith("/api/auth/"):
            self._auth_post(self.path)
            return
        if not self._check_token():
            return
        data = self._read_json()
        if data is None:
            return

        try:
            if self.path == "/api/telemetry":
                res = BACKEND.get_telemetry(
                    ip_override=str(data.get("ps3_ip", "")).strip() if "ps3_ip" in data else None,
                    user_override=str(data.get("ftp_user", "")).strip() if "ftp_user" in data else None,
                    pass_override=str(data.get("ftp_pass", "")) if "ftp_pass" in data else None,
                    force=bool(data.get("force", False)),
                )
                self._send_json(200, res)
            elif self.path == "/api/randomize_key":
                new_key = new_api_key()
                data["api_key"] = new_key
                BACKEND.save_cfg(data)
                self._send_json(200, {"api_key": new_key})
            elif self.path == "/api/randomize_x360_key":
                new_key = new_api_key()
                data["x360_key"] = new_key
                BACKEND.save_cfg(data)
                self._send_json(200, {"x360_key": new_key})
            elif self.path == "/api/x360_toolchain":
                BACKEND.action_x360_toolchain(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/x360_build":
                BACKEND.action_x360_build(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/x360_badupdate_usb":
                BACKEND.action_x360_badupdate_usb(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/x360_softmod_usb":
                BACKEND.action_x360_softmod_usb(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/x360_deploy":
                BACKEND.action_x360_deploy(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/x360_test":
                BACKEND.action_x360_test(data)
                self._send_json(200, {"ok": True})
            elif self.path in ("/api/selftest", "/api/speedtest"):
                which = str(data.pop("which", ""))
                if which not in ("ps3", "x360"):
                    raise ValueError("which must be ps3 or x360")
                (BACKEND.action_selftest if self.path == "/api/selftest" else BACKEND.action_speedtest)(data, which)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/compare":
                BACKEND.action_compare(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/setup":
                BACKEND.action_setup(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/load_archive":
                BACKEND.action_load_archive(str(data.get("archive_path", "")).strip())
                self._send_json(200, {"ok": True})
            elif self.path == "/api/build":
                BACKEND.action_build(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/deploy":
                BACKEND.action_deploy(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/export_mcp":
                BACKEND.action_export_mcp(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/test":
                BACKEND.action_test(data)
                self._send_json(200, {"ok": True})
            elif self.path == "/api/clean":
                BACKEND.action_clean()
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"error": "Unknown API route"})
        except (ValueError, RuntimeError) as exc:
            self._send_json(400, {"error": str(exc)})


def main():
    global BACKEND
    ensure_local_state_dirs()
    if "--reset-password" in sys.argv[1:]:
        print("Password removed. Start the builder again to set a new one." if AUTH.reset()
              else "No password was set.")
        return
    BACKEND = BuilderBackend()
    base_port = int(os.environ.get("WEBUI_PORT", "8787"))
    server = None
    bound_port = base_port
    for p in range(base_port, base_port + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), BuilderHTTPHandler)
            bound_port = p
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"Could not bind localhost ports {base_port}-{base_port + 19}.")

    print("\n  PS3 + Xbox 360 Oracle Builder Web UI")
    print(f"  Open on your PC:  http://127.0.0.1:{bound_port}/")
    if not AUTH.configured():
        print(f"  First start: set a password with this one-time setup code:  {AUTH.new_setup_code()}")
    else:
        print("  Log in with your builder password (forgot it? bash launch_webui.sh --reset-password).")
    print("  Press Ctrl+C to stop.\n", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Web UI...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
