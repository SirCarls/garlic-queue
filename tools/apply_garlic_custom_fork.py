#!/usr/bin/env python3
"""Idempotent Custom Fork Patcher for `leonardo-alegria/garlic-llm` (GRLCCST01 — v5.2).

Upgrades v5.1 with PlayGo `pad_body` fix for `--embed-models`, `--thin-shell` mode,
lazy 2.0 MiB `audio_out.c` ring buffer, 8-slot `conv_disk.h` KV cache, `ROW_CACHE=8192`,
lossless PS4 CU thermal profiles, `TCP_NODELAY`, PS4 revision telemetry in `/garlic/memory`,
multi-model `/v1/models` + exact-slug auto-switch, and `-DTERN_MVN` 27B prefill export."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

RESERVED_STOCK_IDS = (
    "PSAI00001",
    "PSAI00002",
    "PSAI00003",
    "PSAI00009",
    "PSAI00027",
    "PSAI00029",
)


def _normalize_lines(text: str) -> list[str]:
    return [re.sub(r"[ \t]+", " ", ln.strip()) for ln in text.splitlines()]


def _find_smart_span(haystack: str, needle: str) -> list[tuple[int, int]]:
    '''Find exact line-span matches ignoring horizontal whitespace drift.'''
    h_lines = haystack.splitlines(keepends=True)
    n_norm = _normalize_lines(needle)
    if not n_norm:
        return []
    h_norm = [re.sub(r"[ \t]+", " ", ln.strip()) for ln in h_lines]
    spans: list[tuple[int, int]] = []
    win = len(n_norm)
    offsets: list[int] = []
    pos = 0
    for ln in h_lines:
        offsets.append(pos)
        pos += len(ln)
    offsets.append(pos)
    for i in range(0, len(h_norm) - win + 1):
        if h_norm[i : i + win] == n_norm:
            spans.append((offsets[i], offsets[i + win]))
    return spans


def _reindent_to_match(template_line: str, replacement: str, old_template: str = "") -> str:
    """Adjust leading indentation from old_template's base indent to matched template_line's indent."""
    m = re.match(r"^([ \t]*)", template_line)
    base = m.group(1) if m else ""
    rep_lines = replacement.splitlines()
    if not rep_lines:
        return replacement
    old_first = next((ln for ln in old_template.splitlines() if ln.strip()), "")
    old_m = re.match(r"^([ \t]*)", old_first)
    old_base = old_m.group(1) if old_m else ""
    if base == old_base:
        return replacement
    out: list[str] = []
    for ln in rep_lines:
        if not ln.strip():
            out.append("")
        elif ln.startswith("#") and not old_base:
            out.append(ln)
        elif old_base and ln.startswith(old_base):
            out.append(base + ln[len(old_base):])
        elif ln.startswith((" ", "\t")):
            out.append(ln if len(old_base) else (base + ln))
        else:
            out.append(base + ln)
    return "\n".join(out)

def _patch_file(
    path: Path,
    replacements: list[tuple[str, str]],
    *,
    dry_run: bool,
    optional: bool = False,
) -> dict[str, Any]:
    if not path.is_file():
        return {"file": str(path), "status": "skipped_optional" if optional else "missing"}
    original = path.read_text(encoding="utf-8")
    updated = original
    applied = 0
    already = 0
    mismatches: list[str] = []

    for old, new in replacements:
        if new in updated or _find_smart_span(updated, new):
            already += 1
            continue
        cnt = updated.count(old)
        if cnt == 1:
            idx = updated.find(old)
            line_start = updated.rfind("\n", 0, idx) + 1
            prefix = updated[line_start:idx]
            if prefix and not prefix.strip(" \t"):
                first_old = next((ln for ln in old.splitlines() if ln.strip()), "")
                trailing_nl = "\n" if new.endswith("\n") else ""
                rep = _reindent_to_match(prefix + first_old, new, old) + trailing_nl
                updated = updated[:line_start] + rep + updated[idx + len(old):]
            else:
                updated = updated.replace(old, new, 1)
            applied += 1
            continue
        spans = _find_smart_span(updated, old)
        if len(spans) == 1:
            start, end = spans[0]
            matched_block = updated[start:end]
            trailing_nl = "\n" if matched_block.endswith("\n") and not new.endswith("\n") else ""
            first_line = matched_block.splitlines()[0] if matched_block.splitlines() else ""
            rep = _reindent_to_match(first_line, new, old) + trailing_nl
            updated = updated[:start] + rep + updated[end:]
            applied += 1
        else:
            mismatches.append(f"anchor_count={len(spans)}:{old[:72]!r}")

    if mismatches:
        return {
            "file": str(path),
            "status": "anchor_mismatch",
            "applied": applied,
            "already": already,
            "mismatches": mismatches,
        }
    if applied == 0:
        return {"file": str(path), "status": "already_patched", "already": already}
    if dry_run:
        return {"file": str(path), "status": "would_patch", "changes": applied, "already": already}

    bak = path.with_suffix(path.suffix + ".orig_bak")
    if not bak.exists():
        shutil.copyfile(path, bak)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(updated, encoding="utf-8")
    os.replace(tmp, path)
    return {"file": str(path), "status": "patched", "changes": applied, "backup": str(bak)}


_API_C_CUSTOM_DEFS = r'''#ifdef GARLIC_CUSTOM_FORK
#define GARLIC_CUSTOM_DIR "/data/garlic_custom"
#define API_KEY_FILE "/data/garlic_custom/api_key.txt"
#define GARLIC_SWITCH_TARGET_FILE "/data/garlic_custom/switch_target.txt"
#define GARLIC_ZIM_CFG_FILE "/data/garlic_custom/zim_proxy.json"
#define GARLIC_ORACLE_CFG_FILE "/data/garlic_custom/oracle_bridge.json"
#define GARLIC_VOICE_KILL_FILE "/data/garlic_custom/voice_killswitch.txt"
#define GARLIC_CU_PROFILE_FILE "/data/garlic_custom/cu_profile.txt"
#define API_TCP_NODELAY 1
extern int eng_cu_profile;
static volatile int voice_kill_flag = 1;
static volatile unsigned mem_flex_free_kib, mem_gpu_used_mib, mem_gpu_total_mib;
static volatile int hw_neo_hw, hw_neo_active, hw_cu_count = 18, hw_pf_rows = 32, hw_ext_mem_mib;
static char custom_idx_9b[128] = "/app0/assets/model.idx";
static char custom_idx_27b[128] = "";
static char consoles_cache_json[4096] = "{\"ok\":true,\"probed\":false,\"consoles\":[]}";
static void ensure_custom_dir(void) { mkdir(GARLIC_CUSTOM_DIR, 0777); mkdir(GARLIC_CUSTOM_DIR "/models", 0777); }
int api_voice_kill_get(void) { return voice_kill_flag; }
void api_voice_kill_set(int killed) {
  voice_kill_flag = killed ? 1 : 0;
  ensure_custom_dir();
  FILE* vf = fopen(GARLIC_VOICE_KILL_FILE, "wb");
  if (vf) { fwrite(voice_kill_flag ? "1" : "0", 1, 1, vf); fclose(vf); }
}
void api_set_mem_stats(unsigned flex_free_kib, unsigned gpu_used_mib, unsigned gpu_total_mib) {
  mem_flex_free_kib = flex_free_kib;
  mem_gpu_used_mib = gpu_used_mib;
  mem_gpu_total_mib = gpu_total_mib;
}
void api_set_hw_info(int neo_hw, int neo_active, int cu_count, int pf_rows, int ext_mem_mib) {
  hw_neo_hw = neo_hw ? 1 : 0;
  hw_neo_active = neo_active ? 1 : 0;
  hw_cu_count = cu_count > 0 ? cu_count : (hw_neo_active ? 36 : 18);
  hw_pf_rows = pf_rows > 0 ? pf_rows : (hw_neo_active ? 64 : 32);
  hw_ext_mem_mib = ext_mem_mib >= 0 ? ext_mem_mib : 0;
}
static const char* cu_profile_name(int p) {
  switch (p) {
    case 1: return "base18";
    case 2: return "quiet";
    case 3: return "silent";
    default: return "auto";
  }
}
void api_set_custom_idxs(const char* idx9b, const char* idx27b) {
  if (idx9b && idx9b[0]) snprintf(custom_idx_9b, sizeof(custom_idx_9b), "%s", idx9b);
  snprintf(custom_idx_27b, sizeof(custom_idx_27b), "%s", idx27b ? idx27b : "");
}
#else
#define API_KEY_FILE "/data/garlic_api_key.txt" // optional: if it holds a key, requests need "Authorization: Bearer <key>"
#endif'''

_API_C_CUSTOM_HELPERS = r'''#ifdef GARLIC_CUSTOM_FORK
#include <math.h>
#include "models.h"

static int parse_ipv4_quad(const char* host, uint32_t* out_net) {
  if (!host || !host[0]) return 0;
  unsigned a = 0, b = 0, c = 0, d = 0;
  char tail = 0;
  if (sscanf(host, "%u.%u.%u.%u%c", &a, &b, &c, &d, &tail) != 4) return 0;
  if (a > 255 || b > 255 || c > 255 || d > 255) return 0;
  uint8_t oct[4] = {(uint8_t)a, (uint8_t)b, (uint8_t)c, (uint8_t)d};
  uint32_t net = 0;
  memcpy(&net, oct, 4);
  if (!is_private_lan_ipv4(net)) return 0;
  *out_net = net;
  return 1;
}

static int json_get_str(const char* body, const char* field, char* out, size_t max) {
  out[0] = 0;
  if (!body || !field || !max) return 0;
  char pat[64];
  snprintf(pat, sizeof(pat), "\"%s\"", field);
  const char* p = strstr(body, pat);
  if (!p) return 0;
  p = strchr(p + strlen(pat), ':');
  if (!p) return 0;
  p = strchr(p, '"');
  if (!p) return 0;
  p++;
  size_t j = 0;
  const char* q = p;
  while (*q && *q != '"' && j + 1 < max) {
    if (*q == '\\' && q[1]) {
      q++;
      char esc = *q;
      if (esc == 'n') esc = '\n';
      else if (esc == 'r') esc = '\r';
      else if (esc == 't') esc = '\t';
      out[j++] = esc;
      q++;
      continue;
    }
    out[j++] = *q++;
  }
  out[j] = 0;
  return j > 0;
}

static int json_get_int(const char* body, const char* field, long long* out) {
  if (!body || !field) return 0;
  char pat[64];
  snprintf(pat, sizeof(pat), "\"%s\"", field);
  const char* p = strstr(body, pat);
  if (!p) return 0;
  p = strchr(p + strlen(pat), ':');
  if (!p) return 0;
  p++;
  while (*p == ' ' || *p == '\t' || *p == '"') p++;
  char* end = NULL;
  long long v = strtoll(p, &end, 0);
  if (end == p) return 0;
  *out = v;
  return 1;
}

static int json_get_double(const char* body, const char* field, double* out) {
  if (!body || !field) return 0;
  char pat[64];
  snprintf(pat, sizeof(pat), "\"%s\"", field);
  const char* p = strstr(body, pat);
  if (!p) return 0;
  p = strchr(p + strlen(pat), ':');
  if (!p) return 0;
  p++;
  while (*p == ' ' || *p == '\t' || *p == '"') p++;
  char* end = NULL;
  double v = strtod(p, &end);
  if (end == p) return 0;
  *out = v;
  return 1;
}

static int validate_custom_slug_dir(const char* slug, char* out_dir, size_t out_n, int* out_is_27b) {
  if (out_is_27b) *out_is_27b = 0;
  if (!model_name_ok(slug)) return -1;
  static const char* const roots[2] = {MODELS_DIR, EMBEDDED_MODELS_DIR};
  for (int r = 0; r < 2; r++) {
    snprintf(out_dir, out_n, "%s/%s", roots[r], slug);
    char why[192], shown[96];
    if (custom_idx_9b[0] && model_check(custom_idx_9b, out_dir, why, sizeof(why), shown, sizeof(shown)) == 0)
      return r;
    if (custom_idx_27b[0] && model_check(custom_idx_27b, out_dir, why, sizeof(why), shown, sizeof(shown)) == 0) {
      if (out_is_27b) *out_is_27b = 1;
      return r;
    }
  }
  return -1;
}

static int slug_seen(char seen[][MODEL_NAME_MAX], int n_seen, const char* slug) {
  for (int i = 0; i < n_seen; i++)
    if (!strcmp(seen[i], slug)) return 1;
  return 0;
}

static void append_scanned_models(
    Sb* s, const char* root, const char* idx_path, const char* source,
    const char* engine_tag, int* first, char seen[][MODEL_NAME_MAX], int* n_seen, int max_seen, int openai_fmt) {
  if (!idx_path || !idx_path[0]) return;
  char wname[64];
  if (model_idx_file(idx_path, wname, sizeof(wname)) != 0) return;
  static char names[MODELS_MAX][MODEL_NAME_MAX];
  int n = models_scan(root, wname, names, MODELS_MAX);
  for (int i = 0; i < n; i++) {
    if (slug_seen(seen, *n_seen, names[i])) continue;
    char dir[256], why[192], shown[96];
    snprintf(dir, sizeof(dir), "%s/%s", root, names[i]);
    int valid = model_check(idx_path, dir, why, sizeof(why), shown, sizeof(shown)) == 0;
    if (openai_fmt && !valid) continue;
    if (*n_seen < max_seen) snprintf(seen[(*n_seen)++], MODEL_NAME_MAX, "%s", names[i]);
    if (!*first) sb_str(s, ",");
    *first = 0;
    if (openai_fmt) {
      sb_str(s, "{\"id\":"); sb_json_str(s, names[i], strlen(names[i]));
      sb_str(s, ",\"object\":\"model\",\"owned_by\":\"garlic-custom\",\"loaded\":");
      sb_str(s, !strcmp(names[i], model_name) ? "true" : "false");
      sb_str(s, ",\"source\":"); sb_json_str(s, source, strlen(source));
      sb_str(s, ",\"engine\":"); sb_json_str(s, engine_tag, strlen(engine_tag));
      if (!strcmp(names[i], model_name)) { sb_str(s, ",\"context_length\":"); sb_int(s, context_length); }
      sb_str(s, "}");
    } else {
      sb_str(s, "{\"id\":"); sb_json_str(s, names[i], strlen(names[i]));
      sb_str(s, ",\"source\":"); sb_json_str(s, source, strlen(source));
      sb_str(s, ",\"engine\":"); sb_json_str(s, engine_tag, strlen(engine_tag));
      sb_str(s, ",\"loaded\":"); sb_str(s, !strcmp(names[i], model_name) ? "true" : "false");
      sb_str(s, ",\"valid\":"); sb_str(s, valid ? "true" : "false");
      sb_str(s, "}");
    }
  }
}

static uint32_t garlic_crc32_bytes(const uint8_t* p, size_t n) {
  uint32_t crc = 0xFFFFFFFFu;
  for (size_t i = 0; i < n; i++) {
    crc ^= p[i];
    for (int b = 0; b < 8; b++) crc = (crc & 1u) ? ((crc >> 1) ^ 0xEDB88320u) : (crc >> 1);
  }
  return ~crc;
}

static void serve_builtin_oracle_eval(int fd, const char* body) {
  char op[48] = {0}, fn[32] = {0};
  json_get_str(body, "op", op, sizeof(op));
  json_get_str(body, "fn", fn, sizeof(fn));
  Sb s; sb_init(&s);
  if (!strcmp(op, "ieee754_f32")) {
    double da = 0.0, db = 0.0;
    json_get_double(body, "a", &da); json_get_double(body, "b", &db);
    float fa = (float)da, fb = (float)db, fr = fa;
    if (!strcmp(fn, "add")) fr = fa + fb;
    else if (!strcmp(fn, "sub")) fr = fa - fb;
    else if (!strcmp(fn, "mul")) fr = fa * fb;
    else if (!strcmp(fn, "div")) fr = fa / fb;
    else if (!strcmp(fn, "sqrt")) fr = sqrtf(fa);
    else if (!strcmp(fn, "fma")) { double dc = 0.0; json_get_double(body, "c", &dc); fr = fmaf(fa, fb, (float)dc); }
    uint32_t bits = 0; memcpy(&bits, &fr, 4);
    char hex[16], val[64];
    snprintf(hex, sizeof(hex), "0x%08X", bits);
    snprintf(val, sizeof(val), "%.9g", (double)fr);
    sb_str(&s, "{\"ok\":true,\"arch\":\"x86_64\",\"silicon_scope\":\"ps4_jaguar_x86_64\","
               "\"not_authoritative_for\":[\"ppc_x360_vmx128\",\"cell_ppu_spu\",\"x87_80bit_extended\"],"
               "\"op\":\"ieee754_f32\",\"fn\":"); sb_json_str(&s, fn[0] ? fn : "echo", strlen(fn[0] ? fn : "echo"));
    sb_str(&s, ",\"f32_value\":"); sb_json_str(&s, val, strlen(val));
    sb_str(&s, ",\"u32_bits\":"); sb_json_str(&s, hex, strlen(hex));
    sb_str(&s, ",\"sign\":"); sb_int(&s, (bits >> 31) & 1u);
    sb_str(&s, ",\"exponent\":"); sb_int(&s, (bits >> 23) & 0xFFu);
    sb_str(&s, ",\"mantissa\":"); sb_int(&s, bits & 0x7FFFFFu);
    sb_str(&s, "}");
    reply(fd, 200, "OK", "application/json", s.p, s.n);
  } else if (!strcmp(op, "ieee754_f64")) {
    double da = 0.0, db = 0.0, dr = 0.0;
    json_get_double(body, "a", &da); json_get_double(body, "b", &db);
    dr = da;
    if (!strcmp(fn, "add")) dr = da + db;
    else if (!strcmp(fn, "sub")) dr = da - db;
    else if (!strcmp(fn, "mul")) dr = da * db;
    else if (!strcmp(fn, "div")) dr = da / db;
    else if (!strcmp(fn, "sqrt")) dr = sqrt(da);
    else if (!strcmp(fn, "fma")) { double dc = 0.0; json_get_double(body, "c", &dc); dr = fma(da, db, dc); }
    uint64_t bits = 0; memcpy(&bits, &dr, 8);
    char hex[24], val[64];
    snprintf(hex, sizeof(hex), "0x%016llX", (unsigned long long)bits);
    snprintf(val, sizeof(val), "%.17g", dr);
    sb_str(&s, "{\"ok\":true,\"arch\":\"x86_64\",\"silicon_scope\":\"ps4_jaguar_x86_64\","
               "\"not_authoritative_for\":[\"ppc_x360_vmx128\",\"cell_ppu_spu\",\"x87_80bit_extended\"],"
               "\"op\":\"ieee754_f64\",\"f64_value\":"); sb_json_str(&s, val, strlen(val));
    sb_str(&s, ",\"u64_bits\":"); sb_json_str(&s, hex, strlen(hex));
    sb_str(&s, "}");
    reply(fd, 200, "OK", "application/json", s.p, s.n);
  } else if (!strcmp(op, "alu_u32") || !strcmp(op, "alu_u64")) {
    long long ia = 0, ib = 0;
    json_get_int(body, "a", &ia); json_get_int(body, "b", &ib);
    int is64 = !strcmp(op, "alu_u64");
    uint64_t ua = is64 ? (uint64_t)ia : (uint32_t)ia;
    uint64_t ub = is64 ? (uint64_t)ib : (uint32_t)ib;
    uint64_t r = ua;
    if (!strcmp(fn, "add")) r = ua + ub;
    else if (!strcmp(fn, "sub")) r = ua - ub;
    else if (!strcmp(fn, "mul")) r = ua * ub;
    else if (!strcmp(fn, "and")) r = ua & ub;
    else if (!strcmp(fn, "or")) r = ua | ub;
    else if (!strcmp(fn, "xor")) r = ua ^ ub;
    else if (!strcmp(fn, "shl")) r = ua << (ub & (is64 ? 63u : 31u));
    else if (!strcmp(fn, "shr")) r = ua >> (ub & (is64 ? 63u : 31u));
    else if (!strcmp(fn, "rotl")) { unsigned sh = (unsigned)(ub & (is64 ? 63u : 31u)); r = is64 ? (sh ? ((ua << sh) | (ua >> (64 - sh))) : ua) : (uint32_t)(sh ? (((uint32_t)ua << sh) | ((uint32_t)ua >> (32 - sh))) : (uint32_t)ua); }
    else if (!strcmp(fn, "bswap")) r = is64 ? __builtin_bswap64(ua) : (uint64_t)__builtin_bswap32((uint32_t)ua);
    else if (!strcmp(fn, "popcnt")) r = (uint64_t)(is64 ? __builtin_popcountll(ua) : __builtin_popcount((uint32_t)ua));
    if (!is64) r = (uint32_t)r;
    char hex[24];
    if (is64) snprintf(hex, sizeof(hex), "0x%016llX", (unsigned long long)r);
    else snprintf(hex, sizeof(hex), "0x%08X", (unsigned)(uint32_t)r);
    sb_str(&s, "{\"ok\":true,\"arch\":\"x86_64\",\"silicon_scope\":\"ps4_jaguar_x86_64\",\"op\":");
    sb_json_str(&s, op, strlen(op));
    sb_str(&s, ",\"fn\":"); sb_json_str(&s, fn[0] ? fn : "echo", strlen(fn[0] ? fn : "echo"));
    sb_str(&s, ",\"u64\":"); sb_int(&s, (long long)r);
    sb_str(&s, ",\"hex\":"); sb_json_str(&s, hex, strlen(hex));
    sb_str(&s, "}");
    reply(fd, 200, "OK", "application/json", s.p, s.n);
  } else if (!strcmp(op, "crc32_ieee")) {
    char text[512] = {0};
    json_get_str(body, "text", text, sizeof(text));
    uint32_t crc = garlic_crc32_bytes((const uint8_t*)text, strlen(text));
    char hex[16]; snprintf(hex, sizeof(hex), "0x%08X", crc);
    sb_str(&s, "{\"ok\":true,\"arch\":\"x86_64\",\"op\":\"crc32_ieee\",\"crc32\":");
    sb_json_str(&s, hex, strlen(hex));
    sb_str(&s, ",\"len\":"); sb_int(&s, (long long)strlen(text));
    sb_str(&s, "}");
    reply(fd, 200, "OK", "application/json", s.p, s.n);
  } else if (!strcmp(op, "mem_budget")) {
    char mj[384];
    snprintf(mj, sizeof(mj),
      "{\"ok\":true,\"arch\":\"x86_64\",\"op\":\"mem_budget\","
      "\"neo_hw\":%s,\"neo_active\":%s,\"cu_count\":%d,\"cu_profile\":\"%s\","
      "\"flex_free_kib\":%u,\"gpu_used_mib\":%u,\"gpu_total_mib\":%u,\"ext_mem_mib\":%d,\"voice_killed\":%s}",
      hw_neo_hw ? "true" : "false", hw_neo_active ? "true" : "false", hw_cu_count, cu_profile_name(eng_cu_profile),
      mem_flex_free_kib, mem_gpu_used_mib, mem_gpu_total_mib, hw_ext_mem_mib, api_voice_kill_get() ? "true" : "false");
    reply(fd, 200, "OK", "application/json", mj, strlen(mj));
  } else {
    reply_json_error(fd, 400, "Bad Request",
      "Unknown built-in oracle op. Use ieee754_f32, ieee754_f64, alu_u32, alu_u64, crc32_ieee, or mem_budget.",
      "invalid_request_error", "invalid_oracle_op");
  }
  sb_free(&s);
}

static int probe_lan_tcp_health(const char* host, int port, int* latency_ms, char* snippet, size_t snip_n) {
  snippet[0] = 0;
  *latency_ms = 0;
  uint32_t net = 0;
  if (!parse_ipv4_quad(host, &net) || port <= 0 || port > 65535) return -1;
  uint64_t t0 = sceKernelGetProcessTime();
  OrbisNetId s = sceNetSocket("garlic_probe", ORBIS_NET_AF_INET, ORBIS_NET_SOCK_STREAM, API_IPPROTO_TCP);
  if (s < 0) return -2;
  struct { long sec, usec; } tmo = {0, 600000};
  sceNetSetsockopt(s, API_SOL_SOCKET, API_SO_SNDTIMEO, &tmo, sizeof(tmo));
  sceNetSetsockopt(s, API_SOL_SOCKET, API_SO_RCVTIMEO, &tmo, sizeof(tmo));
  ApiSockaddrIn a; memset(&a, 0, sizeof(a));
  a.len = sizeof(a); a.family = ORBIS_NET_AF_INET; a.port = sceNetHtons((uint16_t)port); a.addr = net;
  int rc = sceNetConnect(s, (const OrbisNetSockaddr*)&a, sizeof(a));
  if (rc == 0) {
    char req[128];
    int rn = snprintf(req, sizeof(req), "GET /health HTTP/1.0\r\nHost: %s:%d\r\nConnection: close\r\n\r\n", host, port);
    sceNetSend(s, req, (size_t)rn, 0);
    char buf[256] = {0};
    int nr = sceNetRecv(s, buf, sizeof(buf) - 1, 0);
    if (nr > 0) {
      const char* body = strstr(buf, "\r\n\r\n");
      body = body ? body + 4 : buf;
      size_t j = 0;
      for (; body[j] && j + 1 < snip_n; j++) snippet[j] = (body[j] >= 0x20 && body[j] < 0x7f) ? body[j] : ' ';
      snippet[j] = 0;
    }
  }
  sceNetSocketClose(s);
  *latency_ms = (int)((sceKernelGetProcessTime() - t0) / 1000ull);
  return rc == 0 ? 1 : 0;
}

static void serve_lan_consoles_probe(int fd, const char* req_body) {
  char* file_buf = NULL;
  const char* src = (req_body && strstr(req_body, "\"targets\"")) ? req_body : NULL;
  if (!src) {
    size_t fsz = 0;
    file_buf = (char*)read_all(GARLIC_ORACLE_CFG_FILE, &fsz);
    if (!file_buf) file_buf = (char*)read_all("/data/garlic_custom/oracles.json", &fsz);
    src = file_buf;
  }
  Sb s; sb_init(&s);
  sb_str(&s, "{\"ok\":true,\"probed\":true,\"rfc1918_only\":true,\"keys_host_only\":true,\"consoles\":[");
  int count = 0;
  const char* p = src;
  while (p && count < 16) {
    const char* hp = strstr(p, "\"host\"");
    if (!hp) break;
    const char* obj_start = hp;
    while (obj_start > src && *obj_start != '{') obj_start--;
    const char* obj_end = strchr(hp, '}');
    if (!obj_end) break;
    size_t olen = (size_t)(obj_end - obj_start + 1);
    if (olen < 512) {
      char slice[512]; memcpy(slice, obj_start, olen); slice[olen] = 0;
      char host[64] = {0}, name[64] = {0}, kind[32] = {0};
      long long port = 8080;
      json_get_str(slice, "host", host, sizeof(host));
      json_get_str(slice, "name", name, sizeof(name));
      json_get_str(slice, "kind", kind, sizeof(kind));
      json_get_int(slice, "port", &port);
      uint32_t net = 0;
      int priv = parse_ipv4_quad(host, &net);
      int lat = 0; char snip[128] = {0};
      int st = priv ? probe_lan_tcp_health(host, (int)port, &lat, snip, sizeof(snip)) : -1;
      if (count > 0) sb_str(&s, ",");
      count++;
      sb_str(&s, "{\"name\":"); sb_json_str(&s, name[0] ? name : host, strlen(name[0] ? name : host));
      sb_str(&s, ",\"kind\":"); sb_json_str(&s, kind[0] ? kind : "console", strlen(kind[0] ? kind : "console"));
      sb_str(&s, ",\"host\":"); sb_json_str(&s, host, strlen(host));
      sb_str(&s, ",\"port\":"); sb_int(&s, port);
      sb_str(&s, ",\"allowed_private_lan\":"); sb_str(&s, priv ? "true" : "false");
      sb_str(&s, ",\"online\":"); sb_str(&s, st == 1 ? "true" : "false");
      sb_str(&s, ",\"latency_ms\":"); sb_int(&s, lat);
      sb_str(&s, ",\"health\":"); sb_json_str(&s, snip, strlen(snip));
      sb_str(&s, "}");
    }
    p = obj_end + 1;
  }
  sb_str(&s, "]}");
  if (!s.oom && s.n < sizeof(consoles_cache_json)) {
    memcpy(consoles_cache_json, s.p, s.n + 1);
  }
  reply(fd, 200, "OK", "application/json", s.p, s.n);
  sb_free(&s);
  free(file_buf);
}
#endif'''

_API_C_ROUTES = r'''#ifdef GARLIC_CUSTOM_FORK
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/memory")) {
    Sb mj; sb_init(&mj);
    scePthreadMutexLock(&api_mu);
    size_t qb = job_bytes; int qj = jobs;
    scePthreadMutexUnlock(&api_mu);
    char buf_m[512];
    snprintf(buf_m, sizeof(buf_m),
      "{\"ok\":true,\"neo_hw\":%s,\"neo_active\":%s,\"cu_count\":%d,\"cu_profile\":\"%s\","
      "\"pf_rows\":%d,\"mtp_drafts\":%d,\"ext_mem_mib\":%d,\"ctx_max\":%d,"
      "\"flex_free_kib\":%u,\"gpu_used_mib\":%u,\"gpu_total_mib\":%u,"
      "\"queue_jobs\":%d,\"queue_bytes\":%zu,\"queue_cap_bytes\":%u,\"voice_killed\":%s,\"active_model\":",
      hw_neo_hw ? "true" : "false", hw_neo_active ? "true" : "false",
      hw_cu_count, cu_profile_name(eng_cu_profile),
      hw_pf_rows, hw_neo_active ? 3 : 2, hw_ext_mem_mib, context_length,
      mem_flex_free_kib, mem_gpu_used_mib, mem_gpu_total_mib,
      qj, qb, (unsigned)API_QUEUE_BYTES, api_voice_kill_get() ? "true" : "false");
    sb_str(&mj, buf_m);
    sb_json_str(&mj, model_name, strlen(model_name));
    sb_str(&mj, "}");
    reply(fd, 200, "OK", "application/json", mj.p, mj.n);
    sb_free(&mj);
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/cu-profile")) {
    char cj[160];
    snprintf(cj, sizeof(cj),
      "{\"ok\":true,\"cu_profile\":\"%s\",\"neo_hw\":%s,\"cu_count\":%d,\"lossless\":true}",
      cu_profile_name(eng_cu_profile), hw_neo_hw ? "true" : "false", hw_cu_count);
    reply(fd, 200, "OK", "application/json", cj, strlen(cj));
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/cu-profile")) {
    char prof[32] = {0};
    json_get_str(req.body ? req.body : "", "profile", prof, sizeof(prof));
    int np = -1;
    if (!strcmp(prof, "auto") || !strcmp(prof, "full") || !strcmp(prof, "turbo_36")) np = 0;
    else if (!strcmp(prof, "base18") || !strcmp(prof, "18cu")) np = 1;
    else if (!strcmp(prof, "quiet") || !strcmp(prof, "balanced")) np = 2;
    else if (!strcmp(prof, "silent") || !strcmp(prof, "cool")) np = 3;
    if (np < 0) {
      reply_json_error(fd, 400, "Bad Request", "Unknown profile. Use auto, base18, quiet, or silent.",
        "invalid_request_error", "invalid_cu_profile");
    } else {
      eng_cu_profile = np;
      ensure_custom_dir();
      FILE* cf = fopen(GARLIC_CU_PROFILE_FILE, "wb");
      if (cf) { const char* pn = cu_profile_name(np); fwrite(pn, 1, strlen(pn), cf); fclose(cf); }
      char cj[192];
      snprintf(cj, sizeof(cj),
        "{\"ok\":true,\"cu_profile\":\"%s\",\"persisted\":true,\"lossless\":true}", cu_profile_name(np));
      reply(fd, 200, "OK", "application/json", cj, strlen(cj));
    }
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/models")) {
    Sb ms; sb_init(&ms);
    char seen[MODELS_MAX * 2 + 4][MODEL_NAME_MAX];
    int n_seen = 0, first = 1;
    sb_str(&ms, "{\"ok\":true,\"active\":"); sb_json_str(&ms, model_name, strlen(model_name));
    sb_str(&ms, ",\"context_length\":"); sb_int(&ms, context_length);
    sb_str(&ms, ",\"dual_other\":"); sb_json_str(&ms, other_name, strlen(other_name));
    sb_str(&ms, ",\"models\":[");
    snprintf(seen[n_seen++], MODEL_NAME_MAX, "%s", model_name);
    sb_str(&ms, "{\"id\":"); sb_json_str(&ms, model_name, strlen(model_name));
    sb_str(&ms, ",\"source\":\"active\",\"engine\":"); sb_json_str(&ms, own_tag[0] ? own_tag : "active", strlen(own_tag[0] ? own_tag : "active"));
    sb_str(&ms, ",\"loaded\":true,\"valid\":true}");
    first = 0;
    if (other_name[0] && !slug_seen(seen, n_seen, other_name)) {
      snprintf(seen[n_seen++], MODEL_NAME_MAX, "%s", other_name);
      sb_str(&ms, ",{\"id\":"); sb_json_str(&ms, other_name, strlen(other_name));
      sb_str(&ms, ",\"source\":\"dual\",\"engine\":"); sb_json_str(&ms, other_tag, strlen(other_tag));
      sb_str(&ms, ",\"loaded\":false,\"valid\":true}");
    }
    append_scanned_models(&ms, MODELS_DIR, custom_idx_9b, "custom", "9b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 0);
    append_scanned_models(&ms, EMBEDDED_MODELS_DIR, custom_idx_9b, "embedded", "9b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 0);
    append_scanned_models(&ms, MODELS_DIR, custom_idx_27b, "custom", "27b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 0);
    append_scanned_models(&ms, EMBEDDED_MODELS_DIR, custom_idx_27b, "embedded", "27b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 0);
    sb_str(&ms, "]}");
    reply(fd, 200, "OK", "application/json", ms.p, ms.n);
    sb_free(&ms);
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/voice-killswitch")) {
    char vj[128]; int vk = api_voice_kill_get();
    snprintf(vj, sizeof(vj), "{\"ok\":true,\"voice_killed\":%s,\"voice_allowed\":%s}",
      vk ? "true" : "false", vk ? "false" : "true");
    reply(fd, 200, "OK", "application/json", vj, strlen(vj));
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/voice-killswitch")) {
    const char* bdy = req.body ? req.body : "";
    int cur_k = api_voice_kill_get(), next_k = cur_k;
    if (strstr(bdy, "\"toggle\":true") || strstr(bdy, "\"toggle\": true")) next_k = !cur_k;
    else if (strstr(bdy, "\"killed\":false") || strstr(bdy, "\"killed\": false")) next_k = 0;
    else if (strstr(bdy, "\"killed\":true") || strstr(bdy, "\"killed\": true")) next_k = 1;
    api_voice_kill_set(next_k);
    char vj[160];
    snprintf(vj, sizeof(vj), "{\"ok\":true,\"voice_killed\":%s,\"voice_allowed\":%s,\"persisted\":true}",
      next_k ? "true" : "false", next_k ? "false" : "true");
    reply(fd, 200, "OK", "application/json", vj, strlen(vj));
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/switch-model")) {
    int busy_now = console_busy;
    scePthreadMutexLock(&api_mu);
    busy_now |= answering || (jobs > 0);
    scePthreadMutexUnlock(&api_mu);
    int force_sw = req.body && (strstr(req.body, "\"force\":true") || strstr(req.body, "\"force\": true"));
    char want[64] = {0};
    json_get_str(req.body ? req.body : "", "model", want, sizeof(want));
    if (!want[0]) {
      reply_json_error(fd, 400, "Bad Request", "Missing model slug.", "invalid_request_error", "missing_model");
    } else if (!strcmp(want, model_name)) {
      const char* ok_same = "{\"ok\":true,\"status\":\"already_loaded\",\"restarted\":false}";
      reply(fd, 200, "OK", "application/json", ok_same, strlen(ok_same));
    } else if (busy_now && !force_sw) {
      reply_json_error(fd, 409, "Conflict", "PS4 is currently busy; retry when idle or pass force=true.",
        "server_error", "busy");
    } else {
      int is_builtin = !strcmp(want, "builtin") || !strcmp(want, "stock") || !strcmp(want, "default") ||
                       !strcmp(want, "9b") || !strcmp(want, "27b") || !strcmp(want, "Qwen3.5-9B") ||
                       !strcmp(want, "Ternary Bonsai 2.5 27B");
      char vdir[256]; int is27 = 0;
      if (!is_builtin && validate_custom_slug_dir(want, vdir, sizeof(vdir), &is27) < 0) {
        reply_json_error(fd, 422, "Unprocessable Entity",
          "Target model folder missing or failed model_check (switch blocked to prevent softlock).",
          "invalid_request_error", "invalid_model_folder");
      } else {
        ensure_custom_dir();
        FILE* tf = fopen(GARLIC_SWITCH_TARGET_FILE, "wb");
        int wok = tf && fwrite(want, 1, strlen(want), tf) == strlen(want);
        if (tf) fclose(tf);
        if (!wok) {
          reply_json_error(fd, 500, "Internal Server Error", "Could not persist switch target.", "server_error", NULL);
        } else {
          switch_wanted = 1;
          reply_switching(fd, "Garlic Custom is switching models; retry after reload.");
        }
      }
    }
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/oracle/info")) {
    const char* info = "{\"ok\":true,\"arch\":\"x86_64\",\"silicon_scope\":\"ps4_jaguar_x86_64\","
                       "\"not_authoritative_for\":[\"ppc_x360_vmx128\",\"cell_ppu_spu\",\"x87_80bit_extended\"],"
                       "\"ops\":[\"ieee754_f32\",\"ieee754_f64\",\"alu_u32\",\"alu_u64\",\"crc32_ieee\",\"mem_budget\"]}";
    reply(fd, 200, "OK", "application/json", info, strlen(info));
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/oracle/eval")) {
    if (!req.body || req.body_len == 0 || req.body_len > 4096) {
      reply_json_error(fd, 400, "Bad Request", "Invalid oracle eval payload.", "invalid_request_error", "invalid_body");
    } else {
      serve_builtin_oracle_eval(fd, req.body);
    }
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/consoles")) {
    reply(fd, 200, "OK", "application/json", consoles_cache_json, strlen(consoles_cache_json));
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/consoles/probe")) {
    if (req.body && req.body_len > 16384) {
      reply_json_error(fd, 400, "Bad Request", "Probe target payload too large.", "invalid_request_error", "invalid_body");
    } else {
      serve_lan_consoles_probe(fd, req.body ? req.body : "");
    }
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/zim-config")) {
    if (!req.body || req.body_len == 0 || req.body_len > 8192) reply_json_error(fd, 400, "Bad Request", "Invalid ZIM proxy config payload.", "invalid_request_error", "invalid_zim_config");
    else { ensure_custom_dir(); FILE* zf = fopen(GARLIC_ZIM_CFG_FILE, "wb"); int wok = zf && fwrite(req.body, 1, req.body_len, zf) == req.body_len; if (zf) fclose(zf); if (wok) { const char* zok = "{\"ok\":true,\"saved\":true}"; reply(fd, 200, "OK", "application/json", zok, strlen(zok)); } else reply_json_error(fd, 500, "Internal Server Error", "Could not save ZIM proxy config.", "server_error", NULL); }
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/zim-config")) {
    FILE* zf = fopen(GARLIC_ZIM_CFG_FILE, "rb");
    if (zf) { fclose(zf); const char* has = "{\"ok\":true,\"configured\":true,\"token_redacted\":true}"; reply(fd, 200, "OK", "application/json", has, strlen(has)); }
    else { const char* none = "{\"ok\":true,\"configured\":false}"; reply(fd, 200, "OK", "application/json", none, strlen(none)); }
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/garlic/oracle-config")) {
    if (!req.body || req.body_len == 0 || req.body_len > 16384) reply_json_error(fd, 400, "Bad Request", "Invalid LAN oracle bridge config payload.", "invalid_request_error", "invalid_oracle_config");
    else if (strstr(req.body, "\"api_key\"") || strstr(req.body, "\"Authorization\"")) reply_json_error(fd, 400, "Bad Request", "Secrets must stay host-only.", "invalid_request_error", "secrets_not_allowed");
    else { ensure_custom_dir(); FILE* of = fopen(GARLIC_ORACLE_CFG_FILE, "wb"); int wok = of && fwrite(req.body, 1, req.body_len, of) == req.body_len; if (of) fclose(of); if (wok) { const char* ook = "{\"ok\":true,\"saved\":true,\"keys_host_only\":true}"; reply(fd, 200, "OK", "application/json", ook, strlen(ook)); } else reply_json_error(fd, 500, "Internal Server Error", "Could not save oracle bridge config.", "server_error", NULL); }
  } else if (!strcmp(req.method, "GET") && !strcmp(req.path, "/garlic/oracle-config")) {
    FILE* of = fopen(GARLIC_ORACLE_CFG_FILE, "rb");
    if (of) { fclose(of); const char* has = "{\"ok\":true,\"configured\":true,\"keys_host_only\":true}"; reply(fd, 200, "OK", "application/json", has, strlen(has)); }
    else { const char* none = "{\"ok\":true,\"configured\":false}"; reply(fd, 200, "OK", "application/json", none, strlen(none)); }
#endif
  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/v1/chat/completions")) {'''

_API_C_V1_MODELS_CUSTOM = r'''#ifdef GARLIC_CUSTOM_FORK
    Sb s;
    sb_init(&s);
    char seen[MODELS_MAX * 2 + 4][MODEL_NAME_MAX];
    int n_seen = 0, first = 1;
    sb_str(&s, "{\"object\":\"list\",\"data\":[");
    snprintf(seen[n_seen++], MODEL_NAME_MAX, "%s", model_name);
    sb_str(&s, "{\"id\":"); sb_json_str(&s, model_name, strlen(model_name));
    sb_str(&s, ",\"object\":\"model\",\"owned_by\":\"garlic-custom\",\"loaded\":true,\"context_length\":");
    sb_int(&s, context_length);
    sb_str(&s, "}");
    first = 0;
    if (other_name[0] && !slug_seen(seen, n_seen, other_name)) {
      snprintf(seen[n_seen++], MODEL_NAME_MAX, "%s", other_name);
      sb_str(&s, ",{\"id\":"); sb_json_str(&s, other_name, strlen(other_name));
      sb_str(&s, ",\"object\":\"model\",\"owned_by\":\"garlic-custom\",\"loaded\":false}");
    }
    append_scanned_models(&s, MODELS_DIR, custom_idx_9b, "custom", "9b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 1);
    append_scanned_models(&s, EMBEDDED_MODELS_DIR, custom_idx_9b, "embedded", "9b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 1);
    append_scanned_models(&s, MODELS_DIR, custom_idx_27b, "custom", "27b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 1);
    append_scanned_models(&s, EMBEDDED_MODELS_DIR, custom_idx_27b, "embedded", "27b", &first, seen, &n_seen, MODELS_MAX * 2 + 4, 1);
    sb_str(&s, "]}");
    reply(fd, 200, "OK", "application/json", s.p, s.n);
    sb_free(&s);
#else
    Sb s;
    sb_init(&s);
    if (other_name[0]) api_json_models_two(&s, model_name, 0, context_length, other_name);
    else api_json_models(&s, model_name, 0, context_length);
    reply(fd, 200, "OK", "application/json", s.p, s.n);
    sb_free(&s);
#endif'''

_API_C_SERVE_CHAT_SWITCH = r'''#ifdef GARLIC_CUSTOM_FORK
  if (cr.model[0] && strcmp(cr.model, model_name) != 0) {
    char vdir[256];
    int is27 = 0;
    if (validate_custom_slug_dir(cr.model, vdir, sizeof(vdir), &is27) >= 0) {
      ensure_custom_dir();
      FILE* tf = fopen(GARLIC_SWITCH_TARGET_FILE, "wb");
      if (tf) { fwrite(cr.model, 1, strlen(cr.model), tf); fclose(tf); }
      switch_wanted = 1;
      reply_switching(fd, "Garlic Custom is switching to the requested model slug; retry after reload.");
      return 0;
    }
  }
#endif
  if (wants_other(cr.model)) { // (the package with both models) the app restarts with the other one'''

_MAIN_C_CUSTOM_FUNCS = r'''#ifdef GARLIC_CUSTOM_FORK
#ifdef GARLIC_27B
#define CUSTOM_IDX_9B (dual ? "/app0/assets_9b/model.idx" : "")
#define CUSTOM_IDX_27B (ASSETS "/model.idx")
#else
#define CUSTOM_IDX_9B (ASSETS "/model.idx")
#define CUSTOM_IDX_27B (dual ? DUAL_ASSETS_27B "/model.idx" : "")
#endif

static int custom_resolve_model_dir(const char* slug, const char* idx_path, char* out, size_t out_n) {
  if (!slug || !slug[0] || !idx_path || !idx_path[0] || !model_name_ok(slug)) return -1;
  static const char* const roots[2] = {MODELS_DIR, EMBEDDED_MODELS_DIR};
  char why[300], shown[160];
  for (int r = 0; r < 2; r++) {
    snprintf(out, out_n, "%s/%s", roots[r], slug);
    if (model_check(idx_path, out, why, sizeof(why), shown, sizeof(shown)) == 0) {
      say("custom resolve: %s -> %s (%s)", slug, out, why);
      return r;
    }
  }
  return -1;
}

static void custom_rollback_on_boot_if_needed(void) {
  char trying[MODEL_NAME_MAX] = {0}, good[MODEL_NAME_MAX] = {0};
  model_last_get(MODEL_TRY_FILE, trying, sizeof(trying));
  if (!trying[0]) return;
  unlink(MODEL_TRY_FILE);
  model_last_get(MODEL_LAST_GOOD_FILE, good, sizeof(good));
  say("custom rollback: last switch to '%s' did not reach ready; reverting to '%s'", trying, good[0] ? good : "built-in");
  model_last_set(MODEL_LAST_FILE, good);
  ui_models_note = "Previous model did not finish loading — safely reverted.";
}

static void custom_cu_profile_load(void) {
  extern int eng_cu_profile;
  size_t sz = 0;
  char* cf = (char*)read_all("/data/garlic_custom/cu_profile.txt", &sz);
  if (cf && sz) {
    if (!strncmp(cf, "base18", 6)) eng_cu_profile = 1;
    else if (!strncmp(cf, "quiet", 5)) eng_cu_profile = 2;
    else if (!strncmp(cf, "silent", 6)) eng_cu_profile = 3;
    else eng_cu_profile = 0;
  }
  free(cf);
}

static int custom_relaunch_eboot(const char* eboot_path) {
  if (api_enabled()) write_file(DUAL_API_FILE, "1", 1);
#ifndef GARLIC_4B
  ext_try_end();
#endif
  ext_block_close();
  int r = sceSystemServiceLoadExec(eboot_path, NULL);
  unlink(DUAL_API_FILE);
  unlink(MODEL_AUTO_FILE);
  unlink(MODEL_TRY_FILE);
  say("custom reload failed (0x%08x) on %s", (unsigned)r, eboot_path);
  return r;
}

static void custom_switch_to(const char* target_slug) {
  char msg[256];
  const char* clean = (target_slug && target_slug[0]) ? target_slug : "builtin";
  if (!strcmp(clean, "27b") || !strcmp(clean, "Ternary Bonsai 2.5 27B")) {
#ifndef GARLIC_4B
    if (dual) {
      snprintf(msg, sizeof(msg), "Switching to %s...", DUAL_NAME_27B);
      api_refuse_waiting(msg, DUAL_SWITCH_SECS);
      dual_switch(27);
      return;
    }
#endif
    toast_text = "27B dual eboot not present in this PKG.";
    toast_until = now() + 3.5;
    return;
  }
  if (!strcmp(clean, "9b") || !strcmp(clean, "Qwen3.5-9B") || !strcmp(clean, "builtin") || !strcmp(clean, "stock") || !strcmp(clean, "default")) {
    model_last_set(MODEL_LAST_FILE, "");
    model_last_set(MODEL_AUTO_FILE, "builtin");
#ifndef GARLIC_4B
    if (dual && DUAL_SELF == 27 && strcmp(clean, "builtin") != 0 && strcmp(clean, "stock") != 0 && strcmp(clean, "default") != 0) {
      api_refuse_waiting("Switching back to built-in 9B...", DUAL_SWITCH_SECS);
      dual_switch(9);
      return;
    }
#endif
    api_refuse_waiting("Reloading built-in model cleanly...", 20);
    loading("Switching to built-in model...", 0.0f, NULL);
    custom_relaunch_eboot(DUAL_SELF == 27 ? DUAL_EBOOT_27B : DUAL_EBOOT_9B);
    show_error("Model reload cancelled; press Cross/Circle to recover built-in 9B.");
    return;
  }
  char dir[256];
  int found9 = custom_resolve_model_dir(clean, CUSTOM_IDX_9B, dir, sizeof(dir)) >= 0;
  int found27 = !found9 && custom_resolve_model_dir(clean, CUSTOM_IDX_27B, dir, sizeof(dir)) >= 0;
  if (!found9 && !found27) {
    say("custom switch: invalid model '%s' rejected cleanly", clean);
    toast_text = "Model folder invalid/missing — stayed on current model.";
    toast_until = now() + 4.0;
    return;
  }
  if (found27) {
    model_last_set("/data/garlic_custom/model_27b.txt", clean);
    model_last_set(MODEL_AUTO_FILE, clean);
    api_refuse_waiting("Switching to custom 27B model...", DUAL_SWITCH_SECS);
    loading("Switching to 27B custom model...", 0.0f, NULL);
    if (DUAL_SELF == 27) {
      custom_relaunch_eboot(DUAL_EBOOT_27B);
      show_error("Custom 27B model reload failed; press Cross/Circle to recover.");
    } else {
      dual_switch(27);
    }
    return;
  }
  model_last_set("/data/garlic_custom/model_9b.txt", clean);
  model_last_set(MODEL_AUTO_FILE, clean);
  api_refuse_waiting("Switching to custom 9B model...", 25);
  loading("Switching custom model...", 0.0f, NULL);
#ifndef GARLIC_4B
  if (dual && DUAL_SELF == 27) dual_set(9);
#endif
  custom_relaunch_eboot(DUAL_EBOOT_9B);
  show_error("Custom model reload failed; press Cross/Circle for built-in 9B.");
}

static void custom_switch_api(void) {
  size_t sz = 0;
  char* tf = (char*)read_all(SWITCH_TARGET_FILE, &sz);
  unlink(SWITCH_TARGET_FILE);
  char target[MODEL_NAME_MAX] = {0};
  if (tf && sz) {
    while (sz && (tf[sz - 1] == '\n' || tf[sz - 1] == '\r' || tf[sz - 1] == ' ')) sz--;
    if (sz >= sizeof(target)) sz = sizeof(target) - 1;
    memcpy(target, tf, sz);
    target[sz] = 0;
  }
  free(tf);
  if (target[0]) {
    custom_switch_to(target);
    return;
  }
#ifndef GARLIC_4B
  if (dual) dual_switch_api();
#endif
}

static void custom_model_menu(void) {
  static char items_buf[MODELS_MAX + 4][MODEL_NAME_MAX];
  const char* items[MODELS_MAX + 4];
  static char names9[MODELS_MAX][MODEL_NAME_MAX], names27[MODELS_MAX][MODEL_NAME_MAX];
  int count = 0, cur = 0;
  snprintf(items_buf[count], MODEL_NAME_MAX, "%s", "builtin");
  items[count] = BUILTIN_NAME " (built-in)";
  count++;
  char widx[64];
  if (model_idx_file(MODEL_IDX, widx, sizeof(widx)) == 0) {
    int n1 = models_scan(MODELS_DIR, widx, names9, MODELS_MAX);
    for (int i = 0; i < n1 && count < MODELS_MAX + 2; i++) {
      snprintf(items_buf[count], MODEL_NAME_MAX, "%s", names9[i]);
      if (!strcmp(names9[i], model_folder)) cur = count;
      items[count] = items_buf[count];
      count++;
    }
    int n2 = models_scan(EMBEDDED_MODELS_DIR, widx, names27, MODELS_MAX);
    for (int i = 0; i < n2 && count < MODELS_MAX + 2; i++) {
      int dup = 0;
      for (int j = 1; j < count; j++) if (!strcmp(items_buf[j], names27[i])) dup = 1;
      if (dup) continue;
      snprintf(items_buf[count], MODEL_NAME_MAX, "%s", names27[i]);
      if (!strcmp(names27[i], model_folder)) cur = count;
      items[count] = items_buf[count];
      count++;
    }
  }
#ifndef GARLIC_4B
  if (dual && DUAL_SELF != 27 && count < MODELS_MAX + 3) {
    snprintf(items_buf[count], MODEL_NAME_MAX, "%s", "27b");
    items[count] = DUAL_NAME_27B;
    count++;
  } else if (dual && DUAL_SELF == 27 && count < MODELS_MAX + 3) {
    snprintf(items_buf[count], MODEL_NAME_MAX, "%s", "9b");
    items[count] = DUAL_NAME_9B;
    count++;
  }
#endif
  int k = page_menu("Custom Model Switcher", items, count, cur, cur);
  if (k < 0 || k == cur) return;
  custom_switch_to(items_buf[k]);
}
#endif'''

_CHAT_HTML_DRAWER_CSS = r'''.cbtn{height:2.125rem;padding:0 .75rem;border:1px solid var(--line-hi);border-radius:99px;font-size:.8125rem;font-weight:600;color:var(--accent-hi);background:rgba(var(--accent-rgb),.12);margin-inline-end:.5rem}
.cdraw{margin-top:.5rem;padding:.875rem;border:1px solid var(--line-hi);border-radius:14px;background:var(--panel);font-size:.875rem}
.crow{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center;margin-bottom:.625rem}
.crow:last-child{margin-bottom:0}
.csel{flex:1;min-width:11rem;height:2.25rem;padding:0 .625rem;border:1px solid var(--line-hi);border-radius:8px;background:var(--surface);color:var(--text)}
.cact{height:2.25rem;padding:0 .875rem;border-radius:8px;background:var(--accent);color:#fff;font-weight:600}
.csec{height:2.25rem;padding:0 .75rem;border:1px solid var(--line-hi);border-radius:8px;background:var(--surface);color:var(--text-dim);font-weight:600}
.cpre{max-height:9rem;overflow:auto;padding:.5rem .625rem;border:1px solid var(--line);border-radius:8px;background:var(--surface);font:500 .75rem var(--mono);color:var(--text-dim);white-space:pre-wrap}
</style>'''

_CHAT_HTML_HEADER_HOOK = r'''<button type="button" class="cbtn" id="ctog">Models &amp; Tools</button>
<button type="button" class="btn" id="new"><svg class="i" aria-hidden="true"><use href="#i-plus"/></svg><span data-t="new"></span></button>
</header>
<div class="cdraw" id="cdraw" hidden>
  <div class="crow">
    <b>Model:</b>
    <select class="csel" id="cmod"></select>
    <button type="button" class="cact" id="csw">Switch Model</button>
    <select class="csel" id="ccu" style="max-width:8.5rem">
      <option value="auto">CU: Auto/Full</option>
      <option value="base18">CU: Base 18</option>
      <option value="quiet">CU: Quiet</option>
      <option value="silent">CU: Silent</option>
    </select>
    <button type="button" class="csec" id="cvk">Voice Kill: …</button>
    <span id="cmem" style="color:var(--text-muted);font:500 .75rem var(--mono)"></span>
  </div>
  <div class="crow">
    <b>Oracle (x86_64):</b>
    <select class="csel" id="cop" style="max-width:11rem">
      <option value="ieee754_f32">ieee754_f32</option>
      <option value="ieee754_f64">ieee754_f64</option>
      <option value="alu_u32">alu_u32</option>
      <option value="alu_u64">alu_u64</option>
      <option value="crc32_ieee">crc32_ieee</option>
      <option value="mem_budget">mem_budget</option>
    </select>
    <input class="csel" id="cfn" placeholder="fn (add/mul/rotl)" value="add" style="max-width:8rem">
    <input class="csel" id="ca" placeholder="a / text" value="1.5" style="max-width:7rem">
    <input class="csel" id="cb" placeholder="b" value="2.25" style="max-width:7rem">
    <button type="button" class="csec" id="coeval">Run Oracle</button>
  </div>
  <div class="crow">
    <b>LAN Consoles:</b>
    <input class="csel" id="chost" placeholder="LAN IP e.g. 192.168.1.50" style="max-width:12rem">
    <input class="csel" id="cport" placeholder="port" value="8080" style="max-width:5rem">
    <button type="button" class="csec" id="cprobe">Probe LAN</button>
  </div>
  <pre class="cpre" id="cout">Custom Fork Tools ready.</pre>
</div>'''

_CHAT_HTML_JS_HOOK = r'''function customInit(){
  var dr=$("cdraw"),bt=$("ctog"),out=$("cout");
  if(!dr||!bt)return;
  function postJSON(path,obj){
    var c=new AbortController(),tm=setTimeout(function(){c.abort()},8000);
    return fetch(path,{method:"POST",headers:hdrs(1),body:JSON.stringify(obj||{}),signal:c.signal,cache:"no-store"})
      .then(function(r){return r.json().catch(function(){return null}).then(function(j){return {s:r.status,j:j}})},function(){return {s:0,j:null}})
      .finally(function(){clearTimeout(tm)});
  }
  function refreshCustom(){
    getJSON("/garlic/models",5000).then(function(r){
      if(r.s!=200||!r.j||!r.j.models)return;
      var sel=$("cmod"); sel.innerHTML="";
      r.j.models.forEach(function(m){
        var o=d.createElement("option"); o.value=m.id;
        o.textContent=(m.loaded?"● ":"○ ")+m.id+" ("+m.source+")"+(m.valid===false?" [INVALID]":"");
        if(m.loaded)o.selected=true;
        sel.appendChild(o);
      });
    });
    getJSON("/garlic/memory",4000).then(function(r){
      if(r.s==200&&r.j){
        var rev=r.j.neo_hw?(r.j.neo_active?"Pro 36CU":"Pro 18CU"):"Base/Slim 18CU";
        $("cmem").textContent=rev+" · GPU "+r.j.gpu_used_mib+"/"+r.j.gpu_total_mib+" MiB · Flex "+(r.j.flex_free_kib>>10)+" MiB · Ext "+r.j.ext_mem_mib+" MiB";
        $("cvk").textContent=r.j.voice_killed?"Voice Kill: ON":"Voice Kill: OFF";
        if($("ccu")&&r.j.cu_profile)$("ccu").value=r.j.cu_profile;
      }
    });
  }
  bt.onclick=function(){dr.hidden=!dr.hidden;if(!dr.hidden)refreshCustom();};
  $("csw").onclick=function(){
    var mid=$("cmod").value; if(!mid)return;
    out.textContent="Requesting switch to "+mid+"…";
    postJSON("/garlic/switch-model",{model:mid}).then(function(r){
      out.textContent=JSON.stringify(r.j||r,null,2);
      setTimeout(function(){health();loadModels();refreshCustom();},3000);
    });
  };
  if($("ccu"))$("ccu").onchange=function(){
    postJSON("/garlic/cu-profile",{profile:$("ccu").value}).then(function(r){
      out.textContent=JSON.stringify(r.j||r,null,2);
      refreshCustom();
    });
  };
  $("cvk").onclick=function(){
    postJSON("/garlic/voice-killswitch",{toggle:true}).then(function(r){
      out.textContent=JSON.stringify(r.j||r,null,2);
      refreshCustom();
    });
  };
  $("coeval").onclick=function(){
    var op=$("cop").value,fn=$("cfn").value,va=$("ca").value,vb=$("cb").value;
    var payload=op=="crc32_ieee"?{op:op,text:va}:{op:op,fn:fn,a:Number(va)||0,b:Number(vb)||0};
    postJSON("/garlic/oracle/eval",payload).then(function(r){out.textContent=JSON.stringify(r.j||r,null,2);});
  };
  $("cprobe").onclick=function(){
    var h=$("chost").value.trim(),p=parseInt($("cport").value,10)||8080;
    var pl=h?{targets:[{name:h,kind:"console",host:h,port:p}]}:{};
    postJSON("/garlic/consoles/probe",pl).then(function(r){out.textContent=JSON.stringify(r.j||r,null,2);});
  };
}
if(UIKEY&&!KEY)askKey(false);else loadModels();
customInit();'''


def patch_garlic_llm_repo(repo_dir: str | Path, *, dry_run: bool = True) -> dict[str, Any]:
    root = Path(repo_dir).resolve()
    if not (root / "build_chat.py").is_file():
        return {"ok": False, "error": f"build_chat.py not found in {root}"}
    results: list[dict[str, Any]] = []

    results.append(_patch_file(root / "build_chat.py", [
        (
            'B27 = "--27b" in sys.argv\nDUAL = "--dual" in sys.argv',
            'B27 = "--27b" in sys.argv\nCUSTOM = "--custom" in sys.argv\nTHIN_SHELL = "--thin-shell" in sys.argv\n'
            'DUAL = ("--dual" in sys.argv) or CUSTOM\n'
            'EMBED_MODELS = [Path(p.strip()) for a in sys.argv if a.startswith("--embed-models=") for p in a.split("=", 1)[1].split(",") if p.strip()]',
        ),
        (
            '    TITLE, VERSION, TITLE_ID, SUFFIX = ("Garlic LLM" if DUAL else "Garlic LLM 9B"), "1.22", "PSAI00001", "01"\n'
            '    REMOTE = "/data/pkg/Garlic-LLM.pkg"',
            '    if CUSTOM:\n'
            '        TITLE, VERSION, TITLE_ID, SUFFIX = ("Garlic LLM Custom Shell" if THIN_SHELL else "Garlic LLM Custom"), "1.22", "GRLCCST01", "C1"\n'
            '        REMOTE = "/data/pkg/Garlic-LLM-Custom.pkg"\n'
            '    else:\n'
            '        TITLE, VERSION, TITLE_ID, SUFFIX = ("Garlic LLM" if DUAL else "Garlic LLM 9B"), "1.22", "PSAI00001", "01"\n'
            '        REMOTE = "/data/pkg/Garlic-LLM.pkg"',
        ),
        (
            'CONTENT_ID = f"IV0000-{TITLE_ID}_00-PS4LOCALAICHAT{SUFFIX}"',
            'if CUSTOM and B27 and TITLE_ID == "PSAI00027":\n'
            '    TITLE, VERSION, TITLE_ID, SUFFIX = "Garlic LLM Custom 27B", "1.22", "GRLCCST27", "C7"\n'
            '    REMOTE = "/data/pkg/Garlic-LLM-Custom-27B.pkg"\n'
            'if CUSTOM and TITLE_ID in ("PSAI00001", "PSAI00002", "PSAI00003", "PSAI00009", "PSAI00027", "PSAI00029"):\n'
            '    sys.exit(f"Refusing to overwrite stock Title ID {TITLE_ID} in --custom mode!")\n'
            'CONTENT_ID = f"IV0000-{TITLE_ID}_00-GARLICCUSTOM0001" if CUSTOM else f"IV0000-{TITLE_ID}_00-PS4LOCALAICHAT{SUFFIX}"',
        ),
        (
            '        if flex:\n            model.append(f"-DGARLIC_FLEX_MIB={flex}")',
            '        if CUSTOM:\n            model.append("-DGARLIC_CUSTOM_FORK")\n        if flex:\n            model.append(f"-DGARLIC_FLEX_MIB={flex}")',
        ),
        (
            '    if FULL:\n        (PKGDIR / "models").mkdir()\n        for name in FULL_MODELS:  # hard links: no second copy on the disk\n            os.link(ROOT / "models" / name, PKGDIR / "models" / name)',
            '    if (FULL and not THIN_SHELL) or EMBED_MODELS:\n'
            '        import json as _json\n'
            '        (PKGDIR / "models").mkdir(exist_ok=True)\n'
            '        manifest_entries = []\n'
            '        if FULL and not THIN_SHELL:\n'
            '            for name in FULL_MODELS:  # hard links: no second copy on the disk\n'
            '                try:\n'
            '                    os.link(ROOT / "models" / name, PKGDIR / "models" / name)\n'
            '                except OSError:\n'
            '                    shutil.copy2(ROOT / "models" / name, PKGDIR / "models" / name)\n'
            '        for mdir in EMBED_MODELS:\n'
            '            if not mdir.is_dir():\n'
            '                sys.exit(f"--embed-models folder not found: {mdir}")\n'
            '            dst_m = PKGDIR / "models" / mdir.name\n'
            '            dst_m.mkdir(parents=True, exist_ok=True)\n'
            '            m_bytes = 0\n'
            '            m_engine = "27b" if (mdir / "bonsai-2.5-27b-t1.bin").is_file() else "9b"\n'
            '            for mf in sorted(mdir.iterdir()):\n'
            '                if mf.is_file():\n'
            '                    m_bytes += mf.stat().st_size\n'
            '                    try:\n'
            '                        os.link(mf, dst_m / mf.name)\n'
            '                    except OSError:\n'
            '                        shutil.copy2(mf, dst_m / mf.name)\n'
            '            manifest_entries.append({"slug": mdir.name, "engine": m_engine, "bytes": m_bytes, "source": "embedded"})\n'
            '        if CUSTOM:\n'
            '            (PKGDIR / "models" / "models_manifest.json").write_text(\n'
            '                _json.dumps({"title_id": TITLE_ID, "thin_shell": THIN_SHELL, "embedded": manifest_entries}, indent=2) + "\\n",\n'
            '                encoding="utf-8",\n'
            '            )',
        ),
        (
            '    if FULL:\n        pad_body(PKGDIR / "sce_sys")',
            '    if (FULL and not THIN_SHELL) or EMBED_MODELS:\n        pad_body(PKGDIR / "sce_sys")',
        ),
        (
            '    if FULL:\n        files += [f"models/{name}" for name in FULL_MODELS]',
            '    if (FULL and not THIN_SHELL) or EMBED_MODELS:\n        files += [p.relative_to(PKGDIR).as_posix() for p in sorted((PKGDIR / "models").rglob("*")) if p.is_file()]',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "models.h", [
        (
            '#define MODELS_DIR "/data/garlic/models"\n'
            '#ifdef GARLIC_27B // (each app its own: the 9B\'s folders are not the 27B\'s)\n'
            '#define MODEL_LAST_FILE "/data/garlic_model_27b.txt"\n'
            '#else\n'
            '#define MODEL_LAST_FILE "/data/garlic_model.txt" // the folder chosen last; empty or missing: the built-in model\n'
            '#endif',
            '#ifdef GARLIC_CUSTOM_FORK\n'
            '#define MODELS_DIR "/data/garlic_custom/models"\n'
            '#define EMBEDDED_MODELS_DIR "/app0/models"\n'
            '#ifdef GARLIC_27B\n'
            '#define MODEL_LAST_FILE "/data/garlic_custom/model_27b.txt"\n'
            '#define MODEL_LAST_GOOD_FILE "/data/garlic_custom/model_27b_good.txt"\n'
            '#else\n'
            '#define MODEL_LAST_FILE "/data/garlic_custom/model_9b.txt"\n'
            '#define MODEL_LAST_GOOD_FILE "/data/garlic_custom/model_9b_good.txt"\n'
            '#endif\n'
            '#define MODEL_TRY_FILE "/data/garlic_custom/model_try.txt"\n'
            '#define MODEL_AUTO_FILE "/data/garlic_custom/model_auto.txt"\n'
            '#else\n'
            '#define MODELS_DIR "/data/garlic/models"\n'
            '#ifdef GARLIC_27B // (each app its own: the 9B\'s folders are not the 27B\'s)\n'
            '#define MODEL_LAST_FILE "/data/garlic_model_27b.txt"\n'
            '#else\n'
            '#define MODEL_LAST_FILE "/data/garlic_model.txt" // the folder chosen last; empty or missing: the built-in model\n'
            '#endif\n'
            '#endif',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "audio_out.c", [
        (
            'static float ring[RING];',
            '#ifdef GARLIC_CUSTOM_FORK\n#include <stdlib.h>\nstatic float* ring;\n#else\nstatic float ring[RING];\n#endif',
        ),
        (
            '    for (int i = 0; i < CHUNK; i++) w[2 * TAPS - 1 + i] = i < n ? ring[(rd + i) & (RING - 1)] : 0.0f;',
            '    for (int i = 0; i < CHUNK; i++) w[2 * TAPS - 1 + i] = (i < n && ring) ? ring[(rd + i) & (RING - 1)] : 0.0f;',
        ),
        (
            'int aout_init(int32_t user_id) {\n  if (port >= 0) return 0;',
            'int aout_init(int32_t user_id) {\n#ifdef GARLIC_CUSTOM_FORK\n  extern int api_voice_kill_get(void);\n  if (api_voice_kill_get()) return -1;\n  if (!ring) {\n    ring = (float*)calloc(RING, sizeof(float));\n    if (!ring) return -1;\n  }\n#endif\n  if (port >= 0) return 0;',
        ),
        (
            'void aout_push(const float* pcm, int n) {\n  int64_t w0 = wr;',
            'void aout_push(const float* pcm, int n) {\n#ifdef GARLIC_CUSTOM_FORK\n  if (!ring) return;\n#endif\n  int64_t w0 = wr;',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "conv_disk.h", [
        (
            '#define CONV_SLOTS_MAX 4',
            '#ifdef GARLIC_CUSTOM_FORK\n#define CONV_SLOTS_MAX 8\n#else\n#define CONV_SLOTS_MAX 4\n#endif',
        ),
    ], dry_run=dry_run, optional=True))

    results.append(_patch_file(root / "chat" / "engine.c", [
        (
            '#define ROW_CACHE 4096 // embedding rows kept in memory (power of two)',
            '#ifdef GARLIC_CUSTOM_FORK\n#define ROW_CACHE 8192 // embedding rows kept in memory (power of two; uses reclaimed flex RAM)\n#else\n#define ROW_CACHE 4096 // embedding rows kept in memory (power of two)\n#endif',
        ),
        (
            'int eng_neo_off;',
            'int eng_neo_off;\nint eng_cu_profile;',
        ),
        (
            '  set_sh(e, SH_STATIC_THREAD_MGMT_SE0, 2, all);\n'
            '  // (a PS4 Pro in Neo mode: shader engines 2 and 3 as well, or, the Pro mode off in Settings, none of their units)\n'
            '  if (e->neo_hw) set_sh(e, SH_STATIC_THREAD_MGMT_SE2, 2, e->neo ? all : none);',
            '  uint32_t mask0[2] = {all[0], all[1]}, mask2[2] = {all[0], all[1]};\n'
            '#ifdef GARLIC_CUSTOM_FORK\n'
            '  if (eng_cu_profile == 2) { mask0[0] = mask0[1] = mask2[0] = mask2[1] = 0x00FF00FFu; }\n'
            '  else if (eng_cu_profile == 3) { mask0[0] = mask0[1] = mask2[0] = mask2[1] = 0x007F007Fu; }\n'
            '  int use_se2 = e->neo && (eng_cu_profile != 1);\n'
            '  set_sh(e, SH_STATIC_THREAD_MGMT_SE0, 2, mask0);\n'
            '  if (e->neo_hw) set_sh(e, SH_STATIC_THREAD_MGMT_SE2, 2, use_se2 ? mask2 : none);\n'
            '#else\n'
            '  set_sh(e, SH_STATIC_THREAD_MGMT_SE0, 2, all);\n'
            '  // (a PS4 Pro in Neo mode: shader engines 2 and 3 as well, or, the Pro mode off in Settings, none of their units)\n'
            '  if (e->neo_hw) set_sh(e, SH_STATIC_THREAD_MGMT_SE2, 2, e->neo ? all : none);\n'
            '#endif',
        ),
    ], dry_run=dry_run, optional=True))

    results.append(_patch_file(root / "chat" / "api.h", [
        (
            'void api_set_ui(const char* json);\n\n#endif',
            'void api_set_ui(const char* json);\n#ifdef GARLIC_CUSTOM_FORK\n'
            'int api_voice_kill_get(void);\nvoid api_voice_kill_set(int killed);\n'
            'void api_set_mem_stats(unsigned flex_free_kib, unsigned gpu_used_mib, unsigned gpu_total_mib);\n'
            'void api_set_hw_info(int neo_hw, int neo_active, int cu_count, int pf_rows, int ext_mem_mib);\n'
            'void api_set_custom_idxs(const char* idx9b, const char* idx27b);\n#endif\n\n#endif',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "api.c", [
        ('#include <unistd.h>', '#include <sys/stat.h>\n#include <unistd.h>'),
        (
            '#define API_KEY_FILE "/data/garlic_api_key.txt" // optional: if it holds a key, requests need "Authorization: Bearer <key>"',
            _API_C_CUSTOM_DEFS,
        ),
        (
            '#ifdef GARLIC_LEAN // their bodies together, past the first (the 27B: ~10 MiB of system RAM in all)\n#define API_QUEUE_BYTES (2u << 20)\n#else\n#define API_QUEUE_BYTES (8u << 20)\n#endif',
            '#ifdef GARLIC_LEAN // their bodies together, past the first (the 27B: ~10 MiB of system RAM in all)\n#define API_QUEUE_BYTES (2u << 20)\n#elif defined(GARLIC_CUSTOM_FORK)\n#define API_QUEUE_BYTES (4u << 20) // Dual 112 MiB flex safety cap\n#else\n#define API_QUEUE_BYTES (8u << 20)\n#endif',
        ),
        (
            'static int authorized(const HttpRequest* r) {\n  scePthreadMutexLock(&cfg_mu);\n  size_t k = strlen(key);\n'
            '  int ok = !k || (strncmp(r->auth, "Bearer ", 7) == 0 && strlen(r->auth + 7) == k && !memcmp(r->auth + 7, key, k));\n'
            '  scePthreadMutexUnlock(&cfg_mu);\n  return ok;\n}',
            'static int ct_eq_bytes(const char* a, size_t la, const char* b, size_t lb) {\n  size_t m = la > lb ? la : lb;\n'
            '  unsigned char diff = (unsigned char)(la ^ lb);\n  for (size_t i = 0; i < m; i++) {\n'
            '    unsigned char ca = i < la ? (unsigned char)a[i] : 0u;\n    unsigned char cb = i < lb ? (unsigned char)b[i] : 0u;\n'
            '    diff |= (unsigned char)(ca ^ cb);\n  }\n  return diff == 0u;\n}\n'
            'static int is_private_lan_ipv4(uint32_t addr_net) {\n  const uint8_t* b = (const uint8_t*)&addr_net;\n'
            '  if (b[0] == 127 || b[0] == 10) return 1;\n  if (b[0] == 172 && b[1] >= 16 && b[1] <= 31) return 1;\n'
            '  if (b[0] == 192 && b[1] == 168) return 1;\n  if (b[0] == 169 && b[1] == 254) return 1;\n  return 0;\n}\n'
            'static int authorized(const HttpRequest* r) {\n  scePthreadMutexLock(&cfg_mu);\n  size_t k = strlen(key);\n'
            '  int ok = !k || (strncmp(r->auth, "Bearer ", 7) == 0 && ct_eq_bytes(r->auth + 7, strlen(r->auth + 7), key, k));\n'
            '  scePthreadMutexUnlock(&cfg_mu);\n  return ok;\n}\n' + _API_C_CUSTOM_HELPERS,
        ),
        (
            '  FILE* f = fopen(API_KEY_FILE, "wb");',
            '#ifdef GARLIC_CUSTOM_FORK\n  ensure_custom_dir();\n#endif\n  FILE* f = fopen(API_KEY_FILE, "wb");',
        ),
        (
            '  if (wants_other(cr.model)) { // (the package with both models) the app restarts with the other one',
            _API_C_SERVE_CHAT_SWITCH,
        ),
        (
            '  sceNetSetsockopt(fd, API_SOL_SOCKET, API_SO_NOSIGPIPE, &one, sizeof(one));',
            '  sceNetSetsockopt(fd, API_SOL_SOCKET, API_SO_NOSIGPIPE, &one, sizeof(one));\n'
            '#ifdef GARLIC_CUSTOM_FORK\n  sceNetSetsockopt(fd, API_IPPROTO_TCP, API_TCP_NODELAY, &one, sizeof(one));\n#endif',
        ),
        (
            '    Sb s;\n    sb_init(&s);\n    if (other_name[0]) api_json_models_two(&s, model_name, 0, context_length, other_name);\n    else api_json_models(&s, model_name, 0, context_length);\n    reply(fd, 200, "OK", "application/json", s.p, s.n);\n    sb_free(&s);',
            _API_C_V1_MODELS_CUSTOM,
        ),
        (
            '  } else if (!strcmp(req.method, "POST") && !strcmp(req.path, "/v1/chat/completions")) {',
            _API_C_ROUTES,
        ),
        (
            '    if (fd >= 0 && !(on && handle(fd))) sceNetSocketClose(fd);',
            '    if (fd >= 0) {\n#ifdef GARLIC_CUSTOM_FORK\n      if (!is_private_lan_ipv4(peer.addr)) {\n'
            '        reply_json_error(fd, 403, "Forbidden", "Private LAN clients only.", "invalid_request_error", "lan_only");\n'
            '        sceNetSocketClose(fd);\n      } else\n#endif\n      if (!(on && handle(fd))) {\n        sceNetSocketClose(fd);\n      }\n    }',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "main.c", [
        ('#include <unistd.h>', '#include <sys/stat.h>\n#include <unistd.h>'),
        (
            '#if defined(GARLIC_4B)\n#define LOG_NAME "/data/ps4ai_log_4b"\n#elif defined(GARLIC_27B)\n#define LOG_NAME "/data/ps4ai_log_27b"\n#else\n#define LOG_NAME "/data/ps4ai_log"\n#endif',
            '#ifdef GARLIC_CUSTOM_FORK\n#if defined(GARLIC_4B)\n#define LOG_NAME "/data/garlic_custom/log_4b"\n#elif defined(GARLIC_27B)\n#define LOG_NAME "/data/garlic_custom/log_27b"\n#else\n#define LOG_NAME "/data/garlic_custom/log"\n#endif\n#elif defined(GARLIC_4B)\n#define LOG_NAME "/data/ps4ai_log_4b"\n#elif defined(GARLIC_27B)\n#define LOG_NAME "/data/ps4ai_log_27b"\n#else\n#define LOG_NAME "/data/ps4ai_log"\n#endif',
        ),
        (
            '#define DUAL_FILE "/data/garlic_dual.txt" // "9b" or "27b"; missing: the list at the first start\n'
            '#define DUAL_API_FILE "/data/garlic_dual_api.txt" // the API was on at the switch: on again after it (then deleted)',
            '#ifdef GARLIC_CUSTOM_FORK\n#define GARLIC_CUSTOM_DIR "/data/garlic_custom"\n'
            '#define DUAL_FILE "/data/garlic_custom/dual.txt"\n#define DUAL_API_FILE "/data/garlic_custom/dual_api.txt"\n'
            '#define VOICE_KILL_FILE "/data/garlic_custom/voice_killswitch.txt"\n'
            '#define SWITCH_TARGET_FILE "/data/garlic_custom/switch_target.txt"\n#else\n'
            '#define DUAL_FILE "/data/garlic_dual.txt" // "9b" or "27b"; missing: the list at the first start\n'
            '#define DUAL_API_FILE "/data/garlic_dual_api.txt" // the API was on at the switch: on again after it (then deleted)\n#endif',
        ),
        (
            '  for (;;) {\n#ifndef GARLIC_4B\n    uint32_t b = read_buttons(), pressed = b & ~prev;\n    prev = b;\n'
            '    if (dual && (pressed & ORBIS_PAD_BUTTON_CROSS)) {\n      ui_error_other = 0;\n'
            '      loading((void*)tr(S_DUAL_SWITCHING), 0.0f, NULL);\n      dual_exec(other); // (returns only if it did not start)\n'
            '      dual_set(other);\n      ui_error_other = 1;\n    }\n#endif\n    draw_error(what);\n    present();\n  }',
            '  uint32_t cprev = read_buttons();\n  for (;;) {\n#ifndef GARLIC_4B\n    uint32_t b = read_buttons(), pressed = b & ~cprev;\n    cprev = b;\n'
            '    if (dual && (pressed & ORBIS_PAD_BUTTON_CROSS)) {\n      ui_error_other = 0;\n'
            '      loading((void*)tr(S_DUAL_SWITCHING), 0.0f, NULL);\n      dual_exec(other);\n'
            '      dual_set(other);\n      ui_error_other = 1;\n    }\n#ifdef GARLIC_CUSTOM_FORK\n'
            '    if (pressed & ORBIS_PAD_BUTTON_CIRCLE) {\n      model_last_set(MODEL_LAST_FILE, "");\n'
            '      unlink(MODEL_TRY_FILE);\n      unlink(SWITCH_TARGET_FILE);\n'
            '      if (dual) dual_set(9);\n      loading("Recovering built-in 9B...", 0.0f, NULL);\n'
            '      sceSystemServiceLoadExec(DUAL_EBOOT_9B, NULL);\n    }\n#endif\n#endif\n    draw_error(what);\n    present();\n  }',
        ),
        (
            'static int16_t rec_buf[REC_RATE * REC_MAX_S];',
            '#ifdef GARLIC_CUSTOM_FORK\nstatic int16_t* rec_buf;\n#else\nstatic int16_t rec_buf[REC_RATE * REC_MAX_S];\n#endif',
        ),
        (
            'static int mic_open(void) {\n  if (mic >= 0) return 0;',
            '#ifdef GARLIC_CUSTOM_FORK\nstatic int voice_killed = 1;\n'
            'static void mic_close_now(void) { if (rec_run) { rec_run = 0; scePthreadJoin(rec_thread, NULL); } if (mic >= 0) { sceAudioInClose(mic); mic = -1; say("voice killswitch: hardware mic closed"); } if (rec_buf) { free(rec_buf); rec_buf = NULL; } }\n'
            'static void voice_kill_toast(int killed) { toast_text = killed ? "VOICE & MIC KILLED (Mic closed) · L1+R1+Square to toggle" : "VOICE & MIC ENABLED · L1+R1+Square to kill"; toast_until = now() + 3.5; say("voice killswitch: %s", toast_text); }\n'
            'static void voice_kill_apply(int killed, int show_banner) { voice_killed = killed ? 1 : 0; api_voice_kill_set(voice_killed); if (voice_killed) { mic_close_now(); aout_clear(); } if (show_banner) voice_kill_toast(voice_killed); }\n'
            'static void voice_kill_load(void) { size_t vsz = 0; char* vf = (char*)read_all(VOICE_KILL_FILE, &vsz); int k = (vf && vsz && vf[0] == \'0\') ? 0 : 1; free(vf); voice_kill_apply(k, 0); }\n'
            '#endif\nstatic int mic_open(void) {\n#ifdef GARLIC_CUSTOM_FORK\n  if (voice_killed) return -1;\n  if (!rec_buf) { rec_buf = (int16_t*)malloc((size_t)REC_RATE * REC_MAX_S * sizeof(int16_t)); if (!rec_buf) return -1; }\n#endif\n  if (mic >= 0) return 0;',
        ),
        (
            'static int voice_to_text(uint32_t button, DrawUnder under, char* text, int max) {',
            'static int voice_to_text(uint32_t button, DrawUnder under, char* text, int max) {\n#ifdef GARLIC_CUSTOM_FORK\n  if (voice_killed) { text[0] = 0; mic_close_now(); voice_kill_toast(1); return 0; }\n#endif',
        ),
        (
            'static void voice_mode(void) {\n  in_voice_mode = 1;',
            'static void voice_mode(void) {\n#ifdef GARLIC_CUSTOM_FORK\n  if (voice_killed) { mic_close_now(); voice_kill_toast(1); return; }\n#endif\n  in_voice_mode = 1;',
        ),
        (
            'static void push_to_talk(void) {\n  static char text[2048];',
            'static void push_to_talk(void) {\n#ifdef GARLIC_CUSTOM_FORK\n  if (voice_killed) { mic_close_now(); voice_kill_toast(1); return; }\n#endif\n  static char text[2048];',
        ),
        (
            '#define API_FILE "/data/garlic_api.txt" // "1": the API is on when the app starts (Settings; until 1.20, L3 wrote it)',
            '#ifdef GARLIC_CUSTOM_FORK\n#define API_FILE "/data/garlic_custom/api.txt"\n#else\n#define API_FILE "/data/garlic_api.txt" // "1": the API is on when the app starts (Settings; until 1.20, L3 wrote it)\n#endif',
        ),
        (
            'static void model_choose(void) {\n  static char names[MODELS_MAX + 1][MODEL_NAME_MAX], notes[MODELS_MAX + 1][MODEL_NAME_MAX + 24];',
            'static void custom_choose_or_stock(void);\nstatic void model_choose(void) {\n#ifdef GARLIC_CUSTOM_FORK\n  custom_choose_or_stock();\n}\nstatic void custom_choose_or_stock(void) {\n#endif\n  static char names[MODELS_MAX + 1][MODEL_NAME_MAX], notes[MODELS_MAX + 1][MODEL_NAME_MAX + 24];',
        ),
        (
            '  int n = models_scan(MODELS_DIR, weights, names + 1, MODELS_MAX);\n  if (n <= 0) return; // no other model: the app starts as always',
            '  int n = models_scan(MODELS_DIR, weights, names + 1, MODELS_MAX);\n#ifdef GARLIC_CUSTOM_FORK\n'
            '  if (n < 0) n = 0;\n'
            '  static char emb_names[MODELS_MAX][MODEL_NAME_MAX];\n'
            '  int n_emb = models_scan(EMBEDDED_MODELS_DIR, weights, emb_names, MODELS_MAX);\n'
            '  for (int ei = 0; ei < n_emb && n < MODELS_MAX; ei++) {\n'
            '    int dup = 0;\n'
            '    for (int di = 1; di <= n; di++) if (!strcmp(names[di], emb_names[ei])) { dup = 1; break; }\n'
            '    if (!dup) snprintf(names[1 + (n++)], MODEL_NAME_MAX, "%s", emb_names[ei]);\n'
            '  }\n#endif\n'
            '  if (n <= 0) return; // no other model: the app starts as always',
        ),
        (
            '  uint32_t prev = read_buttons(); // (a button still down from the home screen is not a choice)\n'
            '  for (;;) {\n    uint32_t pressed = newly_pressed(&prev);\n'
            '    if ((pressed & ORBIS_PAD_BUTTON_UP) && sel > 0) sel--;\n'
            '    if ((pressed & ORBIS_PAD_BUTTON_DOWN) && sel < n - 1) sel++;\n'
            '    if (pressed & ORBIS_PAD_BUTTON_CROSS) break;\n    draw_models(name_p, note_p, n, sel);\n    present();\n  }',
            '#ifdef GARLIC_CUSTOM_FORK\n  size_t st_sz = 0; char* st_f = (char*)read_all(MODEL_AUTO_FILE, &st_sz);\n'
            '  if (!st_f) st_f = (char*)read_all(SWITCH_TARGET_FILE, &st_sz);\n'
            '  if (st_f) { unlink(MODEL_AUTO_FILE); unlink(SWITCH_TARGET_FILE); free(st_f); } else {\n#endif\n'
            '  uint32_t prev = read_buttons(); // (a button still down from the home screen is not a choice)\n'
            '  for (;;) {\n    uint32_t pressed = newly_pressed(&prev);\n'
            '    if ((pressed & ORBIS_PAD_BUTTON_UP) && sel > 0) sel--;\n'
            '    if ((pressed & ORBIS_PAD_BUTTON_DOWN) && sel < n - 1) sel++;\n'
            '    if (pressed & ORBIS_PAD_BUTTON_CIRCLE) { sel = 0; break; }\n'
            '    if (pressed & ORBIS_PAD_BUTTON_CROSS) break;\n    draw_models(name_p, note_p, n, sel);\n    present();\n  }\n#ifdef GARLIC_CUSTOM_FORK\n  }\n#endif',
        ),
        (
            '  snprintf(model_dir, sizeof(model_dir), "%s/%s", MODELS_DIR, names[sel]);',
            '#ifdef GARLIC_CUSTOM_FORK\n  if (access(MODELS_DIR, F_OK) != 0) mkdir(MODELS_DIR, 0777);\n'
            '  snprintf(model_dir, sizeof(model_dir), "%s/%s", MODELS_DIR, names[sel]);\n'
            '  if (access(model_dir, F_OK) != 0) snprintf(model_dir, sizeof(model_dir), "%s/%s", EMBEDDED_MODELS_DIR, names[sel]);\n'
            '  model_last_set(MODEL_TRY_FILE, names[sel]);\n'
            '#else\n  snprintf(model_dir, sizeof(model_dir), "%s/%s", MODELS_DIR, names[sel]);\n#endif',
        ),
        ('#else\nstatic void dual_menu(void) {}\n#endif', '#else\nstatic void dual_menu(void) {}\n#endif\n' + _MAIN_C_CUSTOM_FUNCS),
        (
            'int main(void) {\n  __libc.threads_minus_1 = 1;',
            'int main(void) {\n  __libc.threads_minus_1 = 1;\n#ifdef GARLIC_CUSTOM_FORK\n'
            '  mkdir(GARLIC_CUSTOM_DIR, 0777);\n  mkdir(MODELS_DIR, 0777);\n  voice_kill_load();\n  custom_cu_profile_load();\n  custom_rollback_on_boot_if_needed();\n#endif',
        ),
        (
            '  api_set_model(MODEL_SHOWN);\n  api_set_context((int)eng.max_seq); // (GET /v1/models reports it, so clients size their prompts)',
            '  api_set_model(MODEL_SHOWN);\n  api_set_context((int)eng.max_seq); // (GET /v1/models reports it, so clients size their prompts)\n'
            '#ifdef GARLIC_CUSTOM_FORK\n  api_set_custom_idxs(CUSTOM_IDX_9B, CUSTOM_IDX_27B);\n'
            '  api_set_hw_info(eng.neo_hw, eng.neo, eng.neo ? 36 : 18, (int)eng.pf_rows, (int)(eng.blk2_size >> 20));\n'
            '  unlink(MODEL_TRY_FILE);\n  model_last_set(MODEL_LAST_GOOD_FILE, model_folder);\n#endif',
        ),
        (
            '    api_console_busy(generating); // (for GET /health; the modes below that keep the model say so before)',
            '    api_console_busy(generating); // (for GET /health; the modes below that keep the model say so before)\n#ifdef GARLIC_CUSTOM_FORK\n'
            '    if (api_voice_kill_get() != voice_killed) voice_kill_apply(api_voice_kill_get(), 1);\n'
            '    api_set_mem_stats(flex_kib(), (unsigned)(eng.next >> 20), (unsigned)(eng.mem_size >> 20));\n#endif',
        ),
        (
            '    if (dual && !generating && !in_voice_mode && api_switch_wanted()) dual_switch_api();',
            '#ifdef GARLIC_CUSTOM_FORK\n    if (!generating && !in_voice_mode && api_switch_wanted()) custom_switch_api();\n'
            '#else\n    if (dual && !generating && !in_voice_mode && api_switch_wanted()) dual_switch_api();\n#endif',
        ),
        (
            '    } else if (pressed & ORBIS_PAD_BUTTON_SQUARE) {\n      api_console_busy(1);\n      push_to_talk();\n      prev = read_buttons();',
            '    } else if ((buttons & (ORBIS_PAD_BUTTON_L1 | ORBIS_PAD_BUTTON_R1)) == (ORBIS_PAD_BUTTON_L1 | ORBIS_PAD_BUTTON_R1) && (pressed & ORBIS_PAD_BUTTON_SQUARE)) {\n#ifdef GARLIC_CUSTOM_FORK\n'
            '      voice_kill_apply(!voice_killed, 1);\n      prev = read_buttons();\n#endif\n    } else if (pressed & ORBIS_PAD_BUTTON_SQUARE) {\n'
            '      api_console_busy(1);\n      push_to_talk();\n      prev = read_buttons();',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "settings.inc", [
        (
            '  if (dual) // (the package with both models: which one runs; the app restarts with the other)\n'
            '    rows[n++] = (SetRow){tr(S_DUAL_ROW), tr(S_DUAL_ROW_DESC), DUAL_SELF_NAME, SR_CHOICE, 0};',
            '#ifdef GARLIC_CUSTOM_FORK\n  rows[n++] = (SetRow){"Model Switcher", "Built-in, /data/garlic_custom/models, /app0/models", MODEL_SHOWN, SR_CHOICE, 0};\n'
            '#else\n  if (dual) // (the package with both models: which one runs; the app restarts with the other)\n'
            '    rows[n++] = (SetRow){tr(S_DUAL_ROW), tr(S_DUAL_ROW_DESC), DUAL_SELF_NAME, SR_CHOICE, 0};\n#endif',
        ),
        (
            '  if (dual) k--; // (the model\'s row came first: -1)\n  if (k < 0) dual_menu();',
            '#ifdef GARLIC_CUSTOM_FORK\n  k--;\n  if (k < 0) custom_model_menu();\n#else\n'
            '  if (dual) k--; // (the model\'s row came first: -1)\n  if (k < 0) dual_menu();\n#endif',
        ),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "chat" / "assets" / "chat.html", [
        ('</style>', _CHAT_HTML_DRAWER_CSS),
        (
            '<button type="button" class="btn" id="new"><svg class="i" aria-hidden="true"><use href="#i-plus"/></svg><span data-t="new"></span></button>\n</header>',
            _CHAT_HTML_HEADER_HOOK,
        ),
        ('if(UIKEY&&!KEY)askKey(false);else loadModels();', _CHAT_HTML_JS_HOOK),
    ], dry_run=dry_run))

    results.append(_patch_file(root / "pc" / "export_kernels_27b.py", [
        (
            '    export_chat.CLANG = export_chat.CLANG + ["-DTQ_BLOCKS=4"]',
            '    extra_27 = ["-DTQ_BLOCKS=4"] + (["-DTERN_MVN"] if ("--mvn" in sys.argv or "--custom" in sys.argv) else [])\n'
            '    export_chat.CLANG = export_chat.CLANG + extra_27',
        ),
    ], dry_run=dry_run, optional=True))

    results.append(_patch_file(root / "pc" / "upload_model.py", [
        (
            'MODELS_DIR = "/data/garlic/models" # chat/models.h',
            'MODELS_DIR = "/data/garlic_custom/models" if "--custom" in sys.argv else "/data/garlic/models" # chat/models.h',
        ),
    ], dry_run=dry_run))

    ok = all(
        r["status"] in ("patched", "would_patch", "already_patched", "skipped_optional")
        for r in results
    )
    return {"ok": ok, "version": "5.2", "dry_run": dry_run, "repo_dir": str(root), "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotent Custom Fork Patcher for garlic-llm (GRLCCST01 v5.2)."
    )
    parser.add_argument("repo_dir", help="Path to local garlic-llm-main directory")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply patches with .orig_bak backups (default is dry-run)",
    )
    args = parser.parse_args(argv)
    res = patch_garlic_llm_repo(args.repo_dir, dry_run=not args.execute)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
