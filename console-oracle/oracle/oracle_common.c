/* ORACLE_HELPERS_ONLY (the original Xbox program, xbox/): only the key check, request checks and JSON helpers. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <errno.h>
#include <math.h>
#include "oracle_common.h"
#ifndef ORACLE_HELPERS_ONLY
#include "oracle_ops.h"  /* generated: the op table and the snippets */
#include "oracle_page.h" /* generated from oracle/page.html */
#endif /* ORACLE_HELPERS_ONLY */
#include "link.h"        /* link_crc32 */

#ifndef ORACLE_HELPERS_ONLY
extern const uint32_t oracle_snippets[];
#endif /* ORACLE_HELPERS_ONLY */

/* FPSCR bits a request may set. The five exception-enable bits (VE OE UE ZE XE,
 * mask 0xF8) are always cleared: with them set, an exception would trap and
 * stop the console program. The sticky status bits, NI and RN go in as given. */
#define ORACLE_FPSCR_IN_MASK 0xFFFFFF07u

#ifndef ORACLE_HELPERS_ONLY
const unsigned oracle_num_ops = ORACLE_NUM_OPS;
const char oracle_table_hash[] = ORACLE_TABLE_HASH;
const char oracle_target[] = ORACLE_TARGET;

#endif /* ORACLE_HELPERS_ONLY */

oracle_try_state_t oracle_try_ctx = {0, 0, 0, 0, 0, 0, 0};
void (*oracle_input_poll_hook)(void) = NULL;

int oracle_try_handle_exception(uint32_t vector, uint64_t *srr0, uint64_t srr1) {
    if (!oracle_try_ctx.armed || !srr0) return 0;
    oracle_try_ctx.trapped = 1;
    oracle_try_ctx.vector = vector;
    oracle_try_ctx.srr0 = *srr0;
    oracle_try_ctx.srr1 = srr1;
    oracle_try_ctx.trap_count += 1;
    oracle_try_ctx.armed = 0;
    *srr0 = oracle_try_ctx.resume_pc ? oracle_try_ctx.resume_pc : (*srr0 + 4u);
    return 1;
}

/* Byte-order independent loads and stores (the wire format is big-endian). */
__attribute__((unused)) static void be32_store(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}

static uint32_t be32_load(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static uint64_t be64_load(const uint8_t *p) {
    return ((uint64_t)be32_load(p) << 32) | be32_load(p + 4);
}

#ifndef ORACLE_HELPERS_ONLY

#define OFF_CHECK(m, o) _Static_assert(offsetof(oracle_state_t, m) == (o), #m)
OFF_CHECK(vr, 0);
OFF_CHECK(vscr_in, 64);
OFF_CHECK(vscr_out, 80);
OFF_CHECK(vscr_save, 96);
OFF_CHECK(fpr, 112);
OFF_CHECK(fpscr_in, 144);
OFF_CHECK(fpscr_out, 152);
OFF_CHECK(fpscr_save, 160);
OFF_CHECK(gpr, 168);
OFF_CHECK(xer, 200);
OFF_CHECK(cr, 208);

/* The runner has three parts so a sweep can save and restore the caller's
 * FPSCR and VSCR once instead of around every case (mtfsf, mtvscr and friends
 * stall the pipeline on these CPUs). Only volatile registers of both ABIs are
 * used: v0-v4, f0-f4, r5-r10. CR fields are listed as clobbered so the
 * compiler saves cr2-cr4. Building with ORACLE_HOST_TEST (PC tests only)
 * replaces the three with a stand-in from the test. */
#ifndef ORACLE_HOST_TEST
static inline void save_caller(oracle_state_t *s) {
    __asm__ volatile(
        "mffs 0\n\t"
        "stfd 0,160(%0)\n\t"
        "mfvscr 0\n\t"
        "li 9,96\n\t"
        "stvx 0,%0,9\n\t"
        : : "b"(s) : "r9", "fr0", "v0", "memory");
}

static inline void restore_caller(oracle_state_t *s) {
    __asm__ volatile(
        "lfd 0,160(%0)\n\t"
        "mtfsf 0xff,0\n\t"
        "li 9,96\n\t"
        "lvx 0,%0,9\n\t"
        "mtvscr 0\n\t"
        : : "b"(s) : "r9", "fr0", "v0", "memory");
}

/* Loads the register state, calls the op's two-word snippet (the instruction,
 * then blr) and stores everything back, FPSCR and VSCR included. */
static inline void run_core(oracle_state_t *s, const uint32_t *fn) {
    __asm__ volatile(
        "li 9,64\n\t"
        "lvx 0,%0,9\n\t"
        "mtvscr 0\n\t"
        "li 9,0\n\t"
        "lvx 1,%0,9\n\t"
        "li 9,16\n\t"
        "lvx 2,%0,9\n\t"
        "li 9,32\n\t"
        "lvx 3,%0,9\n\t"
        "li 9,48\n\t"
        "lvx 4,%0,9\n\t"
        "lfd 1,112(%0)\n\t"
        "lfd 2,120(%0)\n\t"
        "lfd 3,128(%0)\n\t"
        "lfd 4,136(%0)\n\t"
        "ld 5,168(%0)\n\t"
        "ld 6,176(%0)\n\t"
        "ld 7,184(%0)\n\t"
        "ld 8,192(%0)\n\t"
        "ld 9,200(%0)\n\t"
        "mtxer 9\n\t"
        "lwz 9,208(%0)\n\t"
        "mtcrf 0xff,9\n\t"
        "lfd 0,144(%0)\n\t"
        "mtfsf 0xff,0\n\t"
        "mtctr %1\n\t"
        "mflr 10\n\t"
        "bctrl\n\t"
        "mtlr 10\n\t"
        "mffs 0\n\t"
        "stfd 0,152(%0)\n\t"
        "mfcr 9\n\t"
        "stw 9,208(%0)\n\t"
        "mfxer 9\n\t"
        "std 9,200(%0)\n\t"
        "std 5,168(%0)\n\t"
        "std 6,176(%0)\n\t"
        "std 7,184(%0)\n\t"
        "std 8,192(%0)\n\t"
        "stfd 1,112(%0)\n\t"
        "stfd 2,120(%0)\n\t"
        "stfd 3,128(%0)\n\t"
        "stfd 4,136(%0)\n\t"
        "mfvscr 0\n\t"
        "li 9,80\n\t"
        "stvx 0,%0,9\n\t"
        "li 9,0\n\t"
        "stvx 1,%0,9\n\t"
        "li 9,16\n\t"
        "stvx 2,%0,9\n\t"
        "li 9,32\n\t"
        "stvx 3,%0,9\n\t"
        "li 9,48\n\t"
        "stvx 4,%0,9\n\t"
        :
        : "b"(s), "r"(fn)
        : "r5", "r6", "r7", "r8", "r9", "r10", "ctr", "xer",
          "cr0", "cr1", "cr2", "cr3", "cr4", "cr5", "cr6", "cr7",
          "fr0", "fr1", "fr2", "fr3", "fr4",
          "v0", "v1", "v2", "v3", "v4", "memory");
}
#else
void host_save_caller(oracle_state_t *s);
void host_restore_caller(oracle_state_t *s);
void host_run_core(oracle_state_t *s, uint32_t index);
#define save_caller host_save_caller
#define restore_caller host_restore_caller
#define run_core(s, fn) host_run_core((s), (uint32_t)((fn) - oracle_snippets) / 2u)
#endif

/* ------------------------------------------------- memory entries (360)
 *
 * The only memory an entry can reach. rA is set to this buffer and rB clamped into it before every memory entry
 * runs, whatever the request said, so a request can't make an instruction read or write anything else. Aligned to
 * its own size: it sits inside one 4 KB page and two 128-byte cache lines, so even dcbz128 (which clears the whole
 * 128-byte line holding the address) stays inside, and lvsl/lvlx/dcbz results depend only on the offset. */
static uint8_t oracle_scratch[ORACLE_SCRATCH_SIZE] __attribute__((aligned(ORACLE_SCRATCH_SIZE)));
/* Set by a caller that filled oracle_scratch itself; otherwise the runner fills it with bytes 00 01 02 .. FF. */
static int scratch_loaded;

static void scratch_fill_pattern(void) {
    for (int i = 0; i < ORACLE_SCRATCH_SIZE; i++) oracle_scratch[i] = (uint8_t)i;
}

/* Points rA at the buffer and turns rB into an offset whose access fits inside it. */
static void mem_prepare(oracle_state_t *s, const oracle_op_t *o) {
    uint64_t off = s->gpr[2] % ORACLE_SCRATCH_SIZE;
    if (!(o->mem & ORACLE_MEM_SELF_ALIGN)) {
        uint32_t size = o->mem & ORACLE_MEM_SIZE_MASK;
        if (size == 0 || size > 16) size = 16;
        if (off > ORACLE_SCRATCH_SIZE - size) off = ORACLE_SCRATCH_SIZE - size;
        if (!((o->mem & ORACLE_MEM_UNALIGNED_OK) && (s->mem_flags & ORACLE_MEMF_UNALIGNED))) off &= ~(uint64_t)(size - 1);
    }
    if (!scratch_loaded) scratch_fill_pattern();
    scratch_loaded = 0;
    s->gpr[1] = (uint64_t)(uintptr_t)oracle_scratch;
    s->gpr[2] = off;
}

void oracle_run(oracle_state_t *s, uint32_t index) {
    const oracle_op_t *o = &oracle_ops[index];
    const uint32_t *fn = oracle_snippets + (size_t)index * 2u;
    if (o->cls & ORACLE_MEM) mem_prepare(s, o);
    save_caller(s);
    oracle_try_ctx.trapped = 0;
    oracle_try_ctx.vector = 0;
    oracle_try_ctx.srr0 = 0;
    oracle_try_ctx.srr1 = 0;
    oracle_try_ctx.resume_pc = (uint64_t)(uintptr_t)(fn + 1);
    oracle_try_ctx.armed = 1;
    run_core(s, fn);
    oracle_try_ctx.armed = 0;
    restore_caller(s);
    if (o->cls & ORACLE_MEM) s->gpr[1] = 0; /* report the base as 0: the buffer's address means nothing to a client */
}

#endif /* ORACLE_HELPERS_ONLY */
/* ---------------------------------------------------------------- auth */

#define AUTH_SLOTS 16
typedef struct { uint32_t ip, fails, locks, until_ms, last_ms; } auth_slot_t;
static auth_slot_t auth_slots[AUTH_SLOTS];

static auth_slot_t *auth_slot(uint32_t ip, uint32_t now_ms) {
    auth_slot_t *oldest = &auth_slots[0];
    for (int i = 0; i < AUTH_SLOTS; i++) {
        if (auth_slots[i].ip == ip && (auth_slots[i].fails || auth_slots[i].until_ms)) return &auth_slots[i];
        if ((int32_t)(auth_slots[i].last_ms - oldest->last_ms) < 0) oldest = &auth_slots[i];
    }
    /* Never evict an address that is locked out right now. */
    auth_slot_t *free_slot = NULL;
    for (int i = 0; i < AUTH_SLOTS; i++) {
        auth_slot_t *a = &auth_slots[i];
        if (a->fails == 0 && (a->until_ms == 0 || (int32_t)(now_ms - a->until_ms) >= 0)) { free_slot = a; break; }
    }
    if (free_slot) oldest = free_slot;
    else if (oldest->until_ms && (int32_t)(now_ms - oldest->until_ms) < 0) return oldest;
    memset(oldest, 0, sizeof(*oldest));
    oldest->ip = ip;
    oldest->last_ms = now_ms;
    return oldest;
}

int oracle_auth(uint32_t ip, const char *got_key, const char *key, uint32_t now_ms) {
    auth_slot_t *a = auth_slot(ip, now_ms);
    a->last_ms = now_ms;
    if (a->until_ms && (int32_t)(now_ms - a->until_ms) < 0) return ORACLE_AUTH_LOCKED;
    if (got_key && got_key[0] && secure_eq(got_key, key)) {
        a->fails = 0;
        a->locks = 0;
        a->until_ms = 0;
        return ORACLE_AUTH_OK;
    }
    if (++a->fails >= ORACLE_LOCK_AFTER) {
        uint32_t ms = ORACLE_LOCK_MS << (a->locks < 5 ? a->locks : 5);
        if (ms > 900000u) ms = 900000u;
        a->until_ms = now_ms + ms;
        if (a->until_ms == 0) a->until_ms = 1;
        a->locks++;
        a->fails = 0;
    }
    return ORACLE_AUTH_BAD;
}

#ifndef ORACLE_HELPERS_ONLY
int oracle_find_op(const char *name, int nimm, const int *imm) {
    for (unsigned i = 0; i < ORACLE_NUM_OPS; i++) {
        const oracle_op_t *o = &oracle_ops[i];
        if (strcmp(o->name, name) != 0 || o->nimm != nimm) continue;
        int ok = 1;
        for (int k = 0; k < nimm; k++) if (o->imm[k] != imm[k]) ok = 0;
        if (ok) return (int)i;
    }
    return -1;
}

#endif /* ORACLE_HELPERS_ONLY */
/* ---------------------------------------------------------------- helpers */

static int ascii_strncasecmp(const char *a, const char *b, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned char ca = (unsigned char)a[i], cb = (unsigned char)b[i];
        if (tolower(ca) != tolower(cb)) return tolower(ca) - tolower(cb);
        if (ca == '\0') return 0;
    }
    return 0;
}

int secure_eq(const char *a, const char *b) {
    size_t la = strlen(a), lb = strlen(b);
    if (la != lb) return 0;
    unsigned char diff = 0;
    for (size_t i = 0; i < la; i++) diff |= (unsigned char)(a[i] ^ b[i]);
    return diff == 0;
}

int is_private_lan(uint32_t ip) {
    uint8_t a = (ip >> 24) & 0xFF, b = (ip >> 16) & 0xFF;
    return a == 10 || (a == 192 && b == 168) || (a == 172 && b >= 16 && b <= 31);
}

int oracle_peer_allowed(uint32_t peer, uint32_t my_ip, uint32_t my_mask) {
    if (!is_private_lan(peer)) return 0;
    /* Same subnet as the console when its address is known (a /8 to /30 mask). */
    if (my_ip && my_mask >= 0xFF000000u && my_mask <= 0xFFFFFFFCu) return (peer & my_mask) == (my_ip & my_mask);
    return 1;
}

/* "a.b.c.d" or "a.b.c.d:port", nothing else. */
static int is_ipv4_host(const char *h) {
    int parts = 0, digits = 0, val = 0;
    for (;; h++) {
        if (*h >= '0' && *h <= '9') {
            val = val * 10 + (*h - '0');
            if (++digits > 3 || val > 255) return 0;
        } else if (*h == '.' || *h == ':' || *h == '\0') {
            if (!digits) return 0;
            parts++;
            digits = val = 0;
            if (*h == '.') { if (parts > 3) return 0; continue; }
            if (parts != 4) return 0;
            if (*h == '\0') return 1;
            h++; /* port */
            int n = 0;
            while (*h >= '0' && *h <= '9') { h++; if (++n > 5) return 0; }
            return n > 0 && *h == '\0';
        } else {
            return 0;
        }
    }
}

int oracle_check_request(const char *head) {
    char host[64], origin[96], site[24];
    /* The browser must have been pointed at the console's IP address: a DNS name could be one an
     * outside website controls (DNS rebinding), which would make that site "same origin". */
    if (!get_header_value(head, "Host", host, sizeof(host)) || !is_ipv4_host(host)) return 0;
    /* Requests started by a page from somewhere else are refused. */
    if (get_header_value(head, "Origin", origin, sizeof(origin))) {
        if (strncmp(origin, "http://", 7) != 0 || strcmp(origin + 7, host) != 0) return 0;
    }
    if (get_header_value(head, "Sec-Fetch-Site", site, sizeof(site)) && strcmp(site, "cross-site") == 0 &&
        strncmp(head, "GET / ", 6) != 0)
        return 0;
    return 1;
}

int get_header_value(const char *headers, const char *name, char *out, size_t max_len) {
    size_t nlen = strlen(name);
    const char *line = strstr(headers, "\r\n");
    while (line) {
        line += 2;
        if (*line == '\0' || (*line == '\r' && line[1] == '\n')) break;
        if (ascii_strncasecmp(line, name, nlen) == 0 && line[nlen] == ':') {
            const char *v = line + nlen + 1;
            while (*v == ' ' || *v == '\t') v++;
            size_t i = 0;
            while (*v && *v != '\r' && *v != '\n' && i < max_len - 1) out[i++] = *v++;
            while (i > 0 && (out[i - 1] == ' ' || out[i - 1] == '\t')) i--;
            out[i] = '\0';
            return 1;
        }
        line = strstr(line, "\r\n");
    }
    return 0;
}

const char *json_find_val(const char *json, const char *key) {
    char pattern[64];
    snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    size_t plen = strlen(pattern);
    const char *p = json;
    while ((p = strstr(p, pattern)) != NULL) {
        if (p == json || p[-1] == '{' || p[-1] == ',' || isspace((unsigned char)p[-1])) {
            const char *c = p + plen;
            while (*c && isspace((unsigned char)*c)) c++;
            if (*c == ':') {
                c++;
                while (*c && isspace((unsigned char)*c)) c++;
                return c;
            }
        }
        p += plen;
    }
    return NULL;
}

int json_get_str(const char *json, const char *key, char *out, size_t max_len) {
    const char *c = json_find_val(json, key);
    if (!c || *c != '"') return 0;
    c++;
    size_t i = 0;
    while (*c && *c != '"' && i < max_len - 1) {
        if (*c == '\\' && c[1]) c++;
        out[i++] = *c++;
    }
    if (*c != '"') { out[0] = '\0'; return 0; }
    out[i] = '\0';
    return 1;
}

static int json_raw_token(const char *json, const char *key, char *tmp, size_t cap) {
    const char *c = json_find_val(json, key);
    if (!c) return 0;
    if (*c == '"') return json_get_str(json, key, tmp, cap);
    size_t i = 0;
    while (*c && !isspace((unsigned char)*c) && *c != ',' && *c != '}' && *c != ']' && i < cap - 1) tmp[i++] = *c++;
    tmp[i] = '\0';
    return i > 0;
}

int json_get_u64(const char *json, const char *key, uint64_t *out) {
    char tmp[40] = {0};
    if (!json_raw_token(json, key, tmp, sizeof(tmp)) || tmp[0] == '-') return 0;
    char *endp = NULL;
    errno = 0;
    unsigned long long v = strtoull(tmp, &endp, 0);
    if (errno != 0 || endp == tmp || *endp != '\0') return 0;
    *out = (uint64_t)v;
    return 1;
}

int parse_hex_any(const char *hex, uint8_t *out, size_t max_bytes) {
    if (hex[0] == '0' && (hex[1] == 'x' || hex[1] == 'X')) hex += 2;
    size_t len = strlen(hex);
    if (len == 0 || (len & 1u) != 0 || len / 2 > max_bytes) return -1;
    for (size_t i = 0; i < len / 2; i++) {
        char hi = hex[2 * i], lo = hex[2 * i + 1];
        if (!isxdigit((unsigned char)hi) || !isxdigit((unsigned char)lo)) return -1;
        uint8_t vhi = (uint8_t)(isdigit((unsigned char)hi) ? hi - '0' : tolower((unsigned char)hi) - 'a' + 10);
        uint8_t vlo = (uint8_t)(isdigit((unsigned char)lo) ? lo - '0' : tolower((unsigned char)lo) - 'a' + 10);
        out[i] = (uint8_t)((vhi << 4) | vlo);
    }
    return (int)(len / 2);
}

/* Decimal, or IEEE bits as 0x + 8 hex digits (float) or 16 (double). */
int json_get_f64(const char *json, const char *key, double *out) {
    char tmp[48] = {0};
    if (!json_raw_token(json, key, tmp, sizeof(tmp))) return 0;
    if (tmp[0] == '0' && (tmp[1] == 'x' || tmp[1] == 'X')) {
        uint8_t raw[8] = {0};
        int nb = parse_hex_any(tmp, raw, sizeof(raw));
        if (nb == 4) { uint32_t w = be32_load(raw); float f; memcpy(&f, &w, 4); *out = (double)f; return 1; }
        if (nb == 8) { uint64_t w = be64_load(raw); memcpy(out, &w, 8); return 1; }
        return 0;
    }
    char *endp = NULL;
    double v = strtod(tmp, &endp);
    if (endp == tmp || *endp != '\0') return 0;
    *out = v;
    return 1;
}

/* Float operands keep their exact bits: 0x + 16 hex digits go straight in; 0x + 8 widens bit-exact (sNaN/denormal safe). */
__attribute__((unused)) static int json_get_fbits(const char *json, const char *key, uint64_t *bits) {
    char tmp[48] = {0};
    if (!json_raw_token(json, key, tmp, sizeof(tmp))) return 0;
    if (tmp[0] == '0' && (tmp[1] == 'x' || tmp[1] == 'X')) {
        size_t tlen = strlen(tmp);
        if (tlen == 18) {
            uint8_t raw[8];
            if (parse_hex_any(tmp, raw, 8) != 8) return -1;
            *bits = be64_load(raw);
            return 1;
        }
#ifndef ORACLE_HELPERS_ONLY
        if (tlen == 10) {
            uint8_t raw[4];
            if (parse_hex_any(tmp, raw, 4) != 4) return -1;
            *bits = oracle_f32_to_f64_bits(be32_load(raw));
            return 1;
        }
#endif
    }
    double d;
    if (!json_get_f64(json, key, &d)) return -1;
    memcpy(bits, &d, 8);
    return 1;
}

__attribute__((unused)) static int json_get_imm(const char *json, int *imm, int max) {
    const char *c = json_find_val(json, "imm");
    if (!c) return 0;
    int n = 0;
    if (*c == '[') {
        c++;
        while (*c && *c != ']') {
            while (*c == ' ' || *c == ',') c++;
            if (*c == ']') break;
            char *endp = NULL;
            long v = strtol(c, &endp, 0);
            if (endp == c || n >= max) return -1;
            imm[n++] = (int)v;
            c = endp;
        }
        return n;
    }
    char *endp = NULL;
    long v = strtol(c, &endp, 0);
    if (endp == c) return -1;
    imm[0] = (int)v;
    return 1;
}

#ifndef ORACLE_HELPERS_ONLY
/* ---------------------------------------------------------------- /exec */

static char json_out[3072];
_Static_assert(sizeof(json_out) > 1400 + ORACLE_SCRATCH_SIZE * 2, "json_out must hold a memory reply");
static uint8_t bin_out[ORACLE_MAX_BATCH * ORACLE_REC_SIZE];

static void hex16(char *dst, const uint8_t *v) {
    for (int i = 0; i < 16; i++) snprintf(dst + i * 2, 3, "%02x", v[i]);
}

static int reply_json(oracle_reply_t *r, int status, const char *text) {
    if (text != json_out) snprintf(json_out, sizeof(json_out), "%s", text);
    r->status = status;
    r->ctype = "application/json";
    r->body = (const uint8_t *)json_out;
    r->len = strlen(json_out);
    return 1;
}

static void state_defaults(oracle_state_t *s) {
    memset(s, 0, sizeof(*s));
    s->vscr_in[14] = 0x01; /* VSCR = 0x00010000: NJ set, the AltiVec reset value */
}

/* Parses op, imm and the operands into *s. Returns the op index, or -1 after
 * filling *r with the error. */
static int parse_request(const char *body, oracle_state_t *s, oracle_reply_t *r) {
    char op[32];
    if (!json_get_str(body, "op", op, sizeof(op))) { reply_json(r, 400, "{\"error\":\"missing op\"}"); return -1; }
    int imm[3] = {0, 0, 0};
    int nimm = json_get_imm(body, imm, 3);
    if (nimm < 0) { reply_json(r, 400, "{\"error\":\"bad imm (a number or a list of up to 3)\"}"); return -1; }
    int idx = oracle_find_op(op, nimm, imm);
    if (idx < 0) {
        reply_json(r, 404, "{\"error\":\"no such op on this console (name and imm must match /ops)\"}");
        return -1;
    }
    state_defaults(s);
    static const char *vk[4] = {"vd", "va", "vb", "vc"};
    static const char *fk[4] = {"fd", "fa", "fb", "fc"};
    static const char *rk[4] = {"rd", "ra", "rb", "rc"};
    char hex[48];
    for (int i = 0; i < 4; i++) {
        if (json_find_val(body, vk[i]) &&
            (!json_get_str(body, vk[i], hex, sizeof(hex)) || parse_hex_any(hex, s->vr[i], 16) != 16)) {
            reply_json(r, 400, "{\"error\":\"vector operands are 32 hex digits\"}");
            return -1;
        }
        if (json_find_val(body, fk[i]) && json_get_fbits(body, fk[i], &s->fpr[i]) != 1) {
            reply_json(r, 400, "{\"error\":\"float operands: a number, or 0x + 8 or 16 hex digits\"}");
            return -1;
        }
        if (json_find_val(body, rk[i]) && !json_get_u64(body, rk[i], &s->gpr[i])) {
            reply_json(r, 400, "{\"error\":\"integer operands: unsigned, decimal or 0x hex\"}");
            return -1;
        }
    }
    static const char *ck[4] = {"fpscr", "vscr", "xer", "cr"};
    uint64_t cv[4] = {0, 0x00010000u, 0, 0};
    for (int i = 0; i < 4; i++)
        if (json_find_val(body, ck[i]) && !json_get_u64(body, ck[i], &cv[i])) {
            reply_json(r, 400, "{\"error\":\"fpscr, vscr, xer and cr are unsigned, decimal or 0x hex\"}");
            return -1;
        }
    s->fpscr_in = cv[0] & ORACLE_FPSCR_IN_MASK;
    be32_store(&s->vscr_in[12], (uint32_t)cv[1]);
    s->xer = cv[2];
    s->cr = (uint32_t)cv[3];
    return idx;
}

/* One short line about the last instruction call, for the console's TV screen ("fadds -> 3.5"). Each program
 * shows it in its list of recent calls; it holds no address and no key. */
char oracle_last_call[ORACLE_CALL_TEXT];

static void note_call(const oracle_op_t *o, const oracle_state_t *s) {
    if (o->cls & ORACLE_FPU) {
        double d;
        memcpy(&d, &s->fpr[0], 8);
        snprintf(oracle_last_call, sizeof(oracle_last_call), "%s -> %.9g", o->name, d);
    } else if (o->cls & ORACLE_VEC) {
        float f[4];
        for (int i = 0; i < 4; i++) {
            uint32_t w = be32_load(&s->vr[0][i * 4]);
            memcpy(&f[i], &w, 4);
        }
        snprintf(oracle_last_call, sizeof(oracle_last_call), "%s -> %.5g %.5g %.5g %.5g", o->name, f[0], f[1], f[2],
                 f[3]);
    } else if (o->cls & ORACLE_GPR) {
        snprintf(oracle_last_call, sizeof(oracle_last_call), "%s -> 0x%llx", o->name,
                 (unsigned long long)s->gpr[0]);
    } else {
        snprintf(oracle_last_call, sizeof(oracle_last_call), "%s", o->name);
    }
}

static int handle_exec_json(const char *body, oracle_reply_t *r) {
    static oracle_state_t s;
    static char memhex[ORACLE_SCRATCH_SIZE * 2 + 8];
    int idx = parse_request(body, &s, r);
    if (idx < 0) return 1;
    const oracle_op_t *o = &oracle_ops[idx];
    if (o->cls & ORACLE_MEM) {
        /* "mem": up to 256 bytes of hex for the start of the buffer (the rest keeps the 00 01 .. FF pattern),
         * "unaligned": 1 to keep an unaligned offset for an integer access. rB is the offset. */
        uint64_t unal = 0;
        if (json_find_val(body, "unaligned") && !json_get_u64(body, "unaligned", &unal))
            return reply_json(r, 400, "{\"error\":\"unaligned is 0 or 1\"}");
        s.mem_flags = unal ? ORACLE_MEMF_UNALIGNED : 0;
        scratch_fill_pattern();
        if (json_find_val(body, "mem")) {
            if (!json_get_str(body, "mem", memhex, sizeof(memhex)) ||
                parse_hex_any(memhex, oracle_scratch, ORACLE_SCRATCH_SIZE) < 0)
                return reply_json(r, 400, "{\"error\":\"mem is up to 512 hex digits\"}");
        }
        scratch_loaded = 1;
    }

    oracle_run(&s, (uint32_t)idx);

    note_call(o, &s);
    char vh[4][33];
    for (int i = 0; i < 4; i++) { hex16(vh[i], s.vr[i]); vh[i][32] = '\0'; }
    float lanes[4];
    memcpy(lanes, s.vr[0], 16);
    double fdv;
    memcpy(&fdv, &s.fpr[0], 8);
    uint32_t vscr_out = be32_load(&s.vscr_out[12]);
    char immtxt[32] = "[]";
    if (o->nimm == 1) snprintf(immtxt, sizeof(immtxt), "[%d]", o->imm[0]);
    if (o->nimm == 2) snprintf(immtxt, sizeof(immtxt), "[%d,%d]", o->imm[0], o->imm[1]);
    if (o->nimm == 3) snprintf(immtxt, sizeof(immtxt), "[%d,%d,%d]", o->imm[0], o->imm[1], o->imm[2]);
    snprintf(json_out, sizeof(json_out),
        "{\"target\":\"%s\",\"op\":\"%s\",\"imm\":%s,\"index\":%d,\"word\":\"0x%08x\","
        "\"vd\":\"%s\",\"va\":\"%s\",\"vb\":\"%s\",\"vc\":\"%s\","
        "\"vd_f32\":[\"%.9g\",\"%.9g\",\"%.9g\",\"%.9g\"],"
        "\"fd\":\"0x%016llx\",\"fa\":\"0x%016llx\",\"fb\":\"0x%016llx\",\"fc\":\"0x%016llx\","
        "\"fd_value\":\"%.17g\","
        "\"rd\":\"0x%016llx\",\"ra\":\"0x%016llx\",\"rb\":\"0x%016llx\",\"rc\":\"0x%016llx\","
        "\"cr\":\"0x%08x\",\"xer\":\"0x%016llx\",\"fpscr\":\"0x%08x\",\"vscr\":\"0x%08x\"}",
        oracle_target, o->name, immtxt, idx, (unsigned)o->word,
        vh[0], vh[1], vh[2], vh[3],
        lanes[0], lanes[1], lanes[2], lanes[3],
        (unsigned long long)s.fpr[0], (unsigned long long)s.fpr[1],
        (unsigned long long)s.fpr[2], (unsigned long long)s.fpr[3], fdv,
        (unsigned long long)s.gpr[0], (unsigned long long)s.gpr[1],
        (unsigned long long)s.gpr[2], (unsigned long long)s.gpr[3],
        (unsigned)s.cr, (unsigned long long)s.xer, (unsigned)(s.fpscr_out & 0xFFFFFFFFu), (unsigned)vscr_out);
    if (o->cls & ORACLE_MEM) {
        /* Append the offset used and the whole buffer afterwards: replace the closing brace. */
        size_t used = strlen(json_out);
        if (used + 40 + ORACLE_SCRATCH_SIZE * 2 < sizeof(json_out)) {
            used--;
            used += (size_t)snprintf(json_out + used, sizeof(json_out) - used, ",\"offset\":%u,\"mem\":\"",
                                     (unsigned)s.gpr[2]);
            for (int i = 0; i < ORACLE_SCRATCH_SIZE; i++, used += 2)
                snprintf(json_out + used, 3, "%02x", oracle_scratch[i]);
            snprintf(json_out + used, sizeof(json_out) - used, "\"}");
        }
    }
    return reply_json(r, 200, json_out);
}

static int handle_exec_bin(const uint8_t *body, size_t len, oracle_reply_t *r) {
    if (len == 0 || len % ORACLE_REC_SIZE != 0 || len / ORACLE_REC_SIZE > ORACLE_MAX_BATCH)
        return reply_json(r, 400, "{\"error\":\"body must be 1-400 records of 160 bytes\"}");
    static oracle_state_t s;
    size_t n = len / ORACLE_REC_SIZE;
    for (size_t k = 0; k < n; k++) {
        const uint8_t *in = body + k * ORACLE_REC_SIZE;
        uint8_t *out = bin_out + k * ORACLE_REC_SIZE;
        uint32_t idx, fpscr, vscr;
        memcpy(&idx, in, 4);
        memset(out, 0, ORACLE_REC_SIZE);
        if (idx >= ORACLE_NUM_OPS) { uint32_t one = 1; memcpy(out, &one, 4); continue; }
        state_defaults(&s);
        memcpy(&s.cr, in + 4, 4);
        memcpy(&fpscr, in + 8, 4);
        memcpy(&vscr, in + 12, 4);
        memcpy(&s.xer, in + 16, 8);
        memcpy(s.gpr, in + 24, 32);
        memcpy(s.fpr, in + 56, 32);
        memcpy(s.vr, in + 96, 64);
        s.fpscr_in = fpscr & ORACLE_FPSCR_IN_MASK;
        be32_store(&s.vscr_in[12], vscr);
        memcpy(&s.mem_flags, in + 92, 4);

        oracle_run(&s, idx); /* a memory entry starts from the 00 01 .. FF buffer */
        if ((k & 63u) == 63u && oracle_input_poll_hook) oracle_input_poll_hook();

        uint32_t fpscr_out = (uint32_t)s.fpscr_out, vscr_out, word = oracle_ops[idx].word;
        uint32_t mem_crc = (oracle_ops[idx].cls & ORACLE_MEM) ? link_crc32(0, oracle_scratch, ORACLE_SCRATCH_SIZE) : 0;
        memcpy(out + 92, &mem_crc, 4);
        vscr_out = be32_load(&s.vscr_out[12]);
        memcpy(out + 4, &s.cr, 4);
        memcpy(out + 8, &fpscr_out, 4);
        memcpy(out + 12, &vscr_out, 4);
        memcpy(out + 16, &s.xer, 8);
        memcpy(out + 24, s.gpr, 32);
        memcpy(out + 56, s.fpr, 32);
        memcpy(out + 88, &word, 4);
        memcpy(out + 96, s.vr, 64);
    }
    snprintf(oracle_last_call, sizeof(oracle_last_call), "batch of %u instructions", (unsigned)n);
    r->status = 200;
    r->ctype = "application/octet-stream";
    r->body = bin_out;
    r->len = n * ORACLE_REC_SIZE;
    return 1;
}

/* POST /exec-mem: records of ORACLE_MEM_REC_SIZE bytes, a /exec-bin record then the scratch buffer before (in) and
 * after (reply). Register-only entries run too; their buffer comes back unchanged. */
static int handle_exec_mem(const uint8_t *body, size_t len, oracle_reply_t *r) {
    if (len == 0 || len % ORACLE_MEM_REC_SIZE != 0 || len / ORACLE_MEM_REC_SIZE > ORACLE_MEM_MAX_BATCH)
        return reply_json(r, 400, "{\"error\":\"body must be 1-150 records of 416 bytes\"}");
    _Static_assert(ORACLE_MEM_MAX_BATCH * ORACLE_MEM_REC_SIZE <= sizeof(bin_out), "bin_out too small for /exec-mem");
    static oracle_state_t s;
    size_t n = len / ORACLE_MEM_REC_SIZE;
    for (size_t k = 0; k < n; k++) {
        const uint8_t *in = body + k * ORACLE_MEM_REC_SIZE;
        uint8_t *out = bin_out + k * ORACLE_MEM_REC_SIZE;
        uint32_t idx, fpscr, vscr;
        memcpy(&idx, in, 4);
        memset(out, 0, ORACLE_MEM_REC_SIZE);
        if (idx >= ORACLE_NUM_OPS) { uint32_t one = 1; memcpy(out, &one, 4); continue; }
        state_defaults(&s);
        memcpy(&s.cr, in + 4, 4);
        memcpy(&fpscr, in + 8, 4);
        memcpy(&vscr, in + 12, 4);
        memcpy(&s.xer, in + 16, 8);
        memcpy(s.gpr, in + 24, 32);
        memcpy(s.fpr, in + 56, 32);
        memcpy(&s.mem_flags, in + 92, 4);
        memcpy(s.vr, in + 96, 64);
        s.fpscr_in = fpscr & ORACLE_FPSCR_IN_MASK;
        be32_store(&s.vscr_in[12], vscr);
        memcpy(oracle_scratch, in + ORACLE_REC_SIZE, ORACLE_SCRATCH_SIZE);
        scratch_loaded = 1;

        oracle_run(&s, idx);
        scratch_loaded = 0; /* a register-only entry doesn't consume it */

        uint32_t fpscr_out = (uint32_t)s.fpscr_out, vscr_out = be32_load(&s.vscr_out[12]), word = oracle_ops[idx].word;
        uint32_t mem_crc = link_crc32(0, oracle_scratch, ORACLE_SCRATCH_SIZE);
        memcpy(out + 4, &s.cr, 4);
        memcpy(out + 8, &fpscr_out, 4);
        memcpy(out + 12, &vscr_out, 4);
        memcpy(out + 16, &s.xer, 8);
        memcpy(out + 24, s.gpr, 32);
        memcpy(out + 56, s.fpr, 32);
        memcpy(out + 88, &word, 4);
        memcpy(out + 92, &mem_crc, 4);
        memcpy(out + 96, s.vr, 64);
        memcpy(out + ORACLE_REC_SIZE, oracle_scratch, ORACLE_SCRATCH_SIZE);
    }
    snprintf(oracle_last_call, sizeof(oracle_last_call), "memory batch of %u instructions", (unsigned)n);
    r->status = 200;
    r->ctype = "application/octet-stream";
    r->body = bin_out;
    r->len = n * ORACLE_MEM_REC_SIZE;
    return 1;
}

/* ---------------------------------------------------------------- /sweep */
#define SWEEP_MAX_COUNT (1u << 26)

static inline uint64_t mix64(uint64_t z) {
    z ^= z >> 30;
    z *= 0xBF58476D1CE4E5B9ull;
    z ^= z >> 27;
    z *= 0x94D049BB133111EBull;
    z ^= z >> 31;
    return z;
}

static inline uint64_t sweep_rnd(uint64_t seed, uint64_t i, uint32_t k) {
    return mix64(seed + i * 0x9E3779B97F4A7C15ull + (uint64_t)(k + 1u) * 0xD1B54A32D192ED03ull);
}

/* Exact float32 -> float64 bit conversion (denormals normalised, NaN payloads kept). */
uint64_t oracle_f32_to_f64_bits(uint32_t w) {
    uint64_t sign = (uint64_t)(w >> 31) << 63;
    int e = (int)((w >> 23) & 0xFF);
    uint64_t m = w & 0x7FFFFFu;
    if (e == 0xFF) return sign | (0x7FFull << 52) | (m << 29);
    if (e == 0) {
        if (m == 0) return sign;
        e = 1;
        while (!(m & 0x800000u)) { m <<= 1; e--; }
        m &= 0x7FFFFFu;
    }
    return sign | ((uint64_t)(e - 127 + 1023) << 52) | (m << 29);
}

static int op_is_single(const oracle_op_t *o) {
    return (o->cls & ORACLE_FPU) && (o->word >> 26) == 59u;
}

static void sweep_fill_random(oracle_state_t *s, const oracle_op_t *o, uint64_t seed, uint64_t i) {
    uint64_t sel0 = sweep_rnd(seed, i, 0), sel1 = sweep_rnd(seed, i, 17);
#define SWEEP_SEL(slot) ((unsigned)(((slot) < 21 ? sel0 >> (3 * (slot)) : sel1 >> (3 * ((slot) - 21))) & 7u))
    if (o->cls & ORACLE_VEC) {
        for (int slot = 0; slot < 16; slot++) {
            uint64_t rr = sweep_rnd(seed, i, 1u + (uint32_t)slot / 2u);
            uint32_t w = (slot & 1) ? (uint32_t)rr : (uint32_t)(rr >> 32);
            if (SWEEP_SEL(slot) == 0) w = oracle_f32_edge[w % ORACLE_F32_EDGE_N];
            be32_store(&s->vr[slot / 4][(slot % 4) * 4], w);
        }
    }
    if (o->cls & ORACLE_FPU) {
        int single = op_is_single(o);
        for (int j = 0; j < 4; j++) {
            uint64_t rr = sweep_rnd(seed, i, 9u + (uint32_t)j);
            if (single) {
                uint32_t w = (uint32_t)(rr >> 32);
                if (SWEEP_SEL(16 + j) == 0) w = oracle_f32_edge[w % ORACLE_F32_EDGE_N];
                s->fpr[j] = oracle_f32_to_f64_bits(w);
            } else {
                s->fpr[j] = SWEEP_SEL(16 + j) == 0 ? oracle_f64_edge[rr % ORACLE_F64_EDGE_N] : rr;
            }
        }
    }
    if (o->cls & ORACLE_GPR) {
        for (int j = 0; j < 4; j++) {
            uint64_t rr = sweep_rnd(seed, i, 13u + (uint32_t)j);
            s->gpr[j] = SWEEP_SEL(20 + j) == 0 ? oracle_int_edge[rr % ORACLE_INT_EDGE_N] : rr;
        }
    }
#undef SWEEP_SEL
}

/* field: 0-3 vD vA vB vC, 4-7 fD fA fB fC, 8-11 rD rA rB rC */
static void sweep_fill_counter(oracle_state_t *s, int field, uint32_t c) {
    if (field < 4) {
        for (uint32_t lane = 0; lane < 4; lane++) be32_store(&s->vr[field][lane * 4], c * 4u + lane);
    } else if (field < 8) {
        s->fpr[field - 4] = oracle_f32_to_f64_bits(c);
    } else {
        s->gpr[field - 8] = c;
    }
}

static inline uint64_t sweep_feed(uint64_t h, uint64_t w) {
    return mix64(h + w + 0x9E3779B97F4A7C15ull);
}

static const oracle_sweep_masks_t sweep_masks_all = ORACLE_SWEEP_MASKS_ALL;

/* What one case contributes: the outputs of the register kinds the op uses, each ANDed with its mask. */
uint64_t oracle_sweep_hash_case_masked(uint64_t h, const oracle_state_t *s, uint8_t cls,
                                       const oracle_sweep_masks_t *m) {
    if (!m) m = &sweep_masks_all;
    if (cls & ORACLE_VEC) {
        h = sweep_feed(h, be64_load(&s->vr[0][0]) & m->vd);
        h = sweep_feed(h, be64_load(&s->vr[0][8]) & m->vd);
        h = sweep_feed(h, be32_load(&s->vscr_out[12]) & m->vscr);
    }
    if (cls & ORACLE_FPU) {
        h = sweep_feed(h, s->fpr[0] & m->fd);
        h = sweep_feed(h, s->fpscr_out & 0xFFFFFFFFu & m->fpscr);
    }
    if (cls & ORACLE_GPR) {
        h = sweep_feed(h, s->gpr[0] & m->rd);
        h = sweep_feed(h, s->xer & m->xer);
    }
    if (cls & ORACLE_CR) h = sweep_feed(h, s->cr & m->cr);
    return h;
}

uint64_t oracle_sweep_hash_case(uint64_t h, const oracle_state_t *s, uint8_t cls) {
    return oracle_sweep_hash_case_masked(h, s, cls, NULL);
}

#define SWEEP_HASH_INIT 0x6A09E667F3BCC908ull

uint64_t oracle_sweep(const oracle_state_t *base, uint32_t index, int counter_field, uint64_t seed,
                      uint64_t start, uint64_t count) {
    return oracle_sweep_masked(base, index, counter_field, seed, start, count, NULL);
}

uint64_t oracle_sweep_masked(const oracle_state_t *base, uint32_t index, int counter_field, uint64_t seed,
                             uint64_t start, uint64_t count, const oracle_sweep_masks_t *m) {
    static oracle_state_t s, saved;
    const oracle_op_t *o = &oracle_ops[index];
    const uint32_t *fn = oracle_snippets + (size_t)index * 2u;
    uint64_t h = SWEEP_HASH_INIT;
    if (o->cls & ORACLE_MEM) return 0; /* run_core here skips mem_prepare: memory entries never sweep */
    save_caller(&saved);
    for (uint64_t i = 0; i < count; i++) {
        memcpy(&s, base, sizeof(s));
        if (counter_field >= 0) sweep_fill_counter(&s, counter_field, (uint32_t)(start + i));
        else sweep_fill_random(&s, o, seed, start + i);
        run_core(&s, fn);
        h = oracle_sweep_hash_case_masked(h, &s, o->cls, m);
        if ((i & 4095u) == 4095u && oracle_input_poll_hook) {
            restore_caller(&saved);
            oracle_input_poll_hook();
            save_caller(&saved);
        }
    }
    restore_caller(&saved);
    return h;
}

/* Runs a sweep request. Returns 0 and fills the results, or -1 with the error reply in *r. */
static const char *const sweep_mask_keys[7] = {"mask_vd", "mask_vscr", "mask_fd", "mask_fpscr", "mask_rd",
                                               "mask_xer", "mask_cr"};

/* Reads the optional masks. Returns 1 when any was given, 0 when none, -1 when one isn't a number. */
static int sweep_parse_masks(const char *body, oracle_sweep_masks_t *m) {
    uint64_t *slot[7] = {&m->vd, &m->vscr, &m->fd, &m->fpscr, &m->rd, &m->xer, &m->cr};
    int any = 0;
    *m = sweep_masks_all;
    for (int k = 0; k < 7; k++) {
        if (!json_find_val(body, sweep_mask_keys[k])) continue;
        if (!json_get_u64(body, sweep_mask_keys[k], slot[k])) return -1;
        any = 1;
    }
    return any;
}

static int sweep_core(const char *body, oracle_reply_t *r, int *idx_out, int *field_out, uint64_t *seed_out,
                      uint64_t *start_out, uint64_t *count_out, uint64_t *hash_out, uint32_t *ms_out,
                      oracle_sweep_masks_t *masks_out, int *masked_out) {
    static oracle_state_t base;
    int idx = parse_request(body, &base, r);
    if (idx < 0) return -1;
    if (oracle_ops[idx].cls & ORACLE_MEM) {
        reply_json(r, 400, "{\"error\":\"memory instructions don't sweep: use /exec-mem\"}");
        return -1;
    }
    char mode[16] = "random", field[8] = "";
    json_get_str(body, "mode", mode, sizeof(mode));
    uint64_t seed = 1, start = 0, count = 0;
    if ((json_find_val(body, "seed") && !json_get_u64(body, "seed", &seed)) ||
        (json_find_val(body, "start") && !json_get_u64(body, "start", &start)) ||
        !json_get_u64(body, "count", &count) || count == 0 || count > SWEEP_MAX_COUNT) {
        reply_json(r, 400, "{\"error\":\"sweep needs count 1-67108864; seed and start are unsigned\"}");
        return -1;
    }
    int counter_field = -1;
    if (strcmp(mode, "counter") == 0) {
        static const char *names[12] = {"vd", "va", "vb", "vc", "fd", "fa", "fb", "fc", "rd", "ra", "rb", "rc"};
        json_get_str(body, "field", field, sizeof(field));
        for (int k = 0; k < 12; k++) if (strcmp(field, names[k]) == 0) counter_field = k;
        if (counter_field < 0) {
            reply_json(r, 400, "{\"error\":\"counter mode needs field: vd va vb vc fd fa fb fc rd ra rb rc\"}");
            return -1;
        }
    } else if (strcmp(mode, "random") != 0) {
        reply_json(r, 400, "{\"error\":\"mode is random or counter\"}");
        return -1;
    }
    int masked = sweep_parse_masks(body, masks_out);
    if (masked < 0) {
        reply_json(r, 400, "{\"error\":\"sweep masks (mask_vd mask_vscr mask_fd mask_fpscr mask_rd mask_xer "
                           "mask_cr) are unsigned numbers or 0x hex strings\"}");
        return -1;
    }
    *masked_out = masked;
    uint32_t t0 = oracle_now_ms();
    *hash_out = oracle_sweep_masked(&base, (uint32_t)idx, counter_field, seed, start, count, masks_out);
    *ms_out = oracle_now_ms() - t0;
    *idx_out = idx;
    *field_out = counter_field;
    *seed_out = seed;
    *start_out = start;
    *count_out = count;
    return 0;
}

static int handle_sweep(const char *body, oracle_reply_t *r) {
    static const char *names[12] = {"vd", "va", "vb", "vc", "fd", "fa", "fb", "fc", "rd", "ra", "rb", "rc"};
    int idx, field, masked = 0;
    uint64_t seed, start, count, h;
    uint32_t ms;
    oracle_sweep_masks_t m;
    if (sweep_core(body, r, &idx, &field, &seed, &start, &count, &h, &ms, &m, &masked) != 0) return 1;
    const oracle_op_t *o = &oracle_ops[idx];
    snprintf(oracle_last_call, sizeof(oracle_last_call), "sweep %s, %llu cases%s", o->name,
             (unsigned long long)count, masked ? ", masked" : "");
    int n = snprintf(json_out, sizeof(json_out),
        "{\"target\":\"%s\",\"op\":\"%s\",\"index\":%d,\"mode\":\"%s\",\"field\":\"%s\","
        "\"seed\":\"0x%016llx\",\"start\":%llu,\"count\":%llu,\"hash\":\"0x%016llx\",\"ms\":%u,"
        "\"masked\":%s",
        oracle_target, o->name, idx, field >= 0 ? "counter" : "random", field >= 0 ? names[field] : "",
        (unsigned long long)seed, (unsigned long long)start, (unsigned long long)count,
        (unsigned long long)h, (unsigned)ms, masked ? "true" : "false");
    if (masked && n > 0 && (size_t)n < sizeof(json_out))
        n += snprintf(json_out + n, sizeof(json_out) - (size_t)n,
            ",\"masks\":{\"vd\":\"0x%016llx\",\"vscr\":\"0x%016llx\",\"fd\":\"0x%016llx\","
            "\"fpscr\":\"0x%016llx\",\"rd\":\"0x%016llx\",\"xer\":\"0x%016llx\",\"cr\":\"0x%016llx\"}",
            (unsigned long long)m.vd, (unsigned long long)m.vscr, (unsigned long long)m.fd,
            (unsigned long long)m.fpscr, (unsigned long long)m.rd, (unsigned long long)m.xer,
            (unsigned long long)m.cr);
    if (n > 0 && (size_t)n < sizeof(json_out) - 1) {
        json_out[n++] = '}';
        json_out[n] = '\0';
    }
    return reply_json(r, 200, json_out);
}

/* --------------------------------------- compact forms (Bluetooth link, PS3) */

static uint8_t *put_be(uint8_t *p, uint64_t v, int bytes) {
    for (int i = bytes - 1; i >= 0; i--) *p++ = (uint8_t)(v >> (8 * i));
    return p;
}

static uint64_t get_be(const uint8_t *p, int bytes) {
    uint64_t v = 0;
    for (int i = 0; i < bytes; i++) v = (v << 8) | p[i];
    return v;
}

/* Results are sent as a flags byte (bit 0 vD, 1 fD, 2 rD, 3 CR, 4 XER, 5 FPSCR, 6 VSCR) plus the values
 * whose bits are set: every output that differs from its input value. That is exact whatever the
 * instruction touched (including status bits the hardware recomputes), and usually short. */
#define OUT_MAX (1 + 16 + 8 + 8 + 4 + 8 + 4 + 4)

static uint8_t *put_outputs(uint8_t *p, const oracle_state_t *in, const oracle_state_t *s) {
    uint8_t *flags = p++;
    uint32_t vscr_in = be32_load(&in->vscr_in[12]), vscr_out = be32_load(&s->vscr_out[12]);
    uint32_t fpscr_in = (uint32_t)in->fpscr_in, fpscr_out = (uint32_t)s->fpscr_out;
    *flags = 0;
    if (memcmp(s->vr[0], in->vr[0], 16) != 0) { *flags |= 1; memcpy(p, s->vr[0], 16); p += 16; }
    if (s->fpr[0] != in->fpr[0]) { *flags |= 2; p = put_be(p, s->fpr[0], 8); }
    if (s->gpr[0] != in->gpr[0]) { *flags |= 4; p = put_be(p, s->gpr[0], 8); }
    if (s->cr != in->cr) { *flags |= 8; p = put_be(p, s->cr, 4); }
    if (s->xer != in->xer) { *flags |= 16; p = put_be(p, s->xer, 8); }
    if (fpscr_out != fpscr_in) { *flags |= 32; p = put_be(p, fpscr_out, 4); }
    if (vscr_out != vscr_in) { *flags |= 64; p = put_be(p, vscr_out, 4); }
    return p;
}

/* CRC-32 of the parsed inputs, so the PC can confirm it read the request the same way. */
static uint32_t input_crc(const oracle_state_t *s) {
    uint8_t buf[148], *p = buf;
    memcpy(p, s->vr, 64); p += 64;
    for (int i = 0; i < 4; i++) p = put_be(p, s->fpr[i], 8);
    for (int i = 0; i < 4; i++) p = put_be(p, s->gpr[i], 8);
    p = put_be(p, (uint32_t)s->fpscr_in, 4);
    p = put_be(p, be32_load(&s->vscr_in[12]), 4);
    p = put_be(p, s->xer, 8);
    p = put_be(p, s->cr, 4);
    return link_crc32(0, buf, (size_t)(p - buf));
}

static size_t compact_error(const oracle_reply_t *r, uint8_t *out, size_t cap) {
    size_t n = r->len < cap - 1 ? r->len : cap - 1;
    if (n > 120) n = 120;
    out[0] = 1;
    memcpy(out + 1, r->body, n);
    return n + 1;
}

size_t oracle_hello_compact(uint8_t *out, size_t cap) {
    if (cap < 12) return 0;
    uint8_t *p = out;
    *p++ = (uint8_t)(strcmp(oracle_target, "ps3") == 0 ? 0 : 1);
    uint8_t h[8] = {0};
    parse_hex_any(oracle_table_hash, h, 8);
    memcpy(p, h, 8); p += 8;
    p = put_be(p, oracle_num_ops, 2);
    return (size_t)(p - out);
}

size_t oracle_exec_compact(const char *json, uint8_t *out, size_t cap) {
    static oracle_state_t s;
    oracle_reply_t r;
    int idx = parse_request(json, &s, &r);
    if (idx < 0) return compact_error(&r, out, cap);
    static oracle_state_t in;
    if (cap < 7 + OUT_MAX) return 0;
    uint32_t crc = input_crc(&s);
    in = s;
    oracle_run(&s, (uint32_t)idx);
    note_call(&oracle_ops[idx], &s);
    uint8_t *p = out;
    *p++ = 0;
    p = put_be(p, (uint32_t)idx, 2);
    p = put_be(p, crc, 4);
    p = put_outputs(p, &in, &s);
    return (size_t)(p - out);
}

size_t oracle_sweep_compact(const char *json, uint8_t *out, size_t cap) {
    oracle_reply_t r;
    int idx, field, masked = 0;
    uint64_t seed, start, count, h;
    uint32_t ms;
    oracle_sweep_masks_t m;
    if (sweep_core(json, &r, &idx, &field, &seed, &start, &count, &h, &ms, &m, &masked) != 0)
        return compact_error(&r, out, cap);
    snprintf(oracle_last_call, sizeof(oracle_last_call), "sweep %s, %llu cases", oracle_ops[idx].name,
             (unsigned long long)count);
    if (cap < 16) return 0;
    uint8_t *p = out;
    *p++ = 0;
    p = put_be(p, (uint32_t)idx, 2);
    *p++ = (uint8_t)(int8_t)field;
    p = put_be(p, h, 8);
    p = put_be(p, ms, 4);
    return (size_t)(p - out);
}

/* Records: count(2), then per record: op index(2), present mask(2) and the present fields in the order
 * vD vA vB vC (16 each), fD fA fB fC, rD rA rB rC (8 each), CR(4) XER(8) FPSCR(4) VSCR(4).
 * Answer: 0, count(2), then per record a status byte (0 ran, 1 no such op) and its changed outputs. */
size_t oracle_batch_compact(const uint8_t *in, size_t len, uint8_t *out, size_t cap) {
    static oracle_state_t s;
    static const uint8_t sizes[16] = {16, 16, 16, 16, 8, 8, 8, 8, 8, 8, 8, 8, 4, 8, 4, 4};
    if (len < 2 || cap < 3) return 0;
    size_t n = (size_t)get_be(in, 2), pos = 2;
    uint8_t *p = out, *end = out + cap;
    *p++ = 0;
    p = put_be(p, n, 2);
    snprintf(oracle_last_call, sizeof(oracle_last_call), "batch of %u instructions", (unsigned)n);
    for (size_t k = 0; k < n; k++) {
        if (pos + 4 > len) return 0;
        uint32_t idx = (uint32_t)get_be(in + pos, 2);
        uint32_t mask = (uint32_t)get_be(in + pos + 2, 2);
        pos += 4;
        state_defaults(&s);
        uint32_t fpscr = 0, vscr = 0x00010000u;
        for (int f = 0; f < 16; f++) {
            if (!(mask & (1u << f))) continue;
            if (pos + sizes[f] > len) return 0;
            const uint8_t *v = in + pos;
            if (f < 4) memcpy(s.vr[f], v, 16);
            else if (f < 8) s.fpr[f - 4] = get_be(v, 8);
            else if (f < 12) s.gpr[f - 8] = get_be(v, 8);
            else if (f == 12) s.cr = (uint32_t)get_be(v, 4);
            else if (f == 13) s.xer = get_be(v, 8);
            else if (f == 14) fpscr = (uint32_t)get_be(v, 4);
            else vscr = (uint32_t)get_be(v, 4);
            pos += sizes[f];
        }
        s.fpscr_in = fpscr & ORACLE_FPSCR_IN_MASK;
        be32_store(&s.vscr_in[12], vscr);
        if (idx >= ORACLE_NUM_OPS) {
            if (p + 1 > end) return 0;
            *p++ = 1;
            continue;
        }
        static oracle_state_t before;
        if (p + 1 + OUT_MAX > end) return 0;
        before = s;
        oracle_run(&s, idx);
        *p++ = 0;
        p = put_outputs(p, &before, &s);
    }
    return pos == len ? (size_t)(p - out) : 0;
}

/* ------------------------------------------------- on-console checks (TV) */

typedef struct {
    const char *op;
    uint32_t vin[4]; /* every lane of vD vA vB vC (float bits) */
    uint64_t fin[4]; /* fD fA fB fC bits */
    uint64_t rin[4]; /* rD rA rB rC */
    int out_kind;    /* 0 vector lane 0..3 all equal, 1 float fD, 2 integer rD */
    uint64_t want;
} selftest_case_t;

/* Exact results, so every console must give them bit for bit. */
static const selftest_case_t selftest_cases[] = {
    {"fadd", {0}, {0, 0x3FF8000000000000ull, 0x4002000000000000ull, 0}, {0}, 1, 0x400E000000000000ull}, /* 1.5+2.25 */
    {"fmul", {0}, {0, 0x4008000000000000ull, 0, 0x3FE0000000000000ull}, {0}, 1, 0x3FF8000000000000ull}, /* 3*0.5 */
    {"fsqrt", {0}, {0, 0, 0x4002000000000000ull, 0}, {0}, 1, 0x3FF8000000000000ull},                    /* sqrt 2.25 */
    {"add.", {0}, {0}, {0, 2, 3, 0}, 2, 5},
    {"mullw.", {0}, {0}, {0, 7, 6, 0}, 2, 42},
    {"vaddfp", {0, 0x3F800000u, 0x40000000u, 0}, {0}, {0}, 0, 0x40400000u},                              /* 1+2 */
    {"vmaddfp", {0, 0x40000000u, 0x3F800000u, 0x41200000u}, {0}, {0}, 0, 0x41A80000u},                   /* 2*10+1 */
    {"vmaddfp128", {0x3F800000u, 0x40000000u, 0x41200000u, 0}, {0}, {0}, 0, 0x41A80000u},                /* 360: 2*10+1 */
    /* 360 memory entries, on the 00 01 .. FF buffer (rB = offset) */
    {"lwbrx", {0}, {0}, {0, 0, 4, 0}, 2, 0x07060504u},
    {"lhbrx", {0}, {0}, {0, 0, 2, 0}, 2, 0x0302u},
    {"ldx", {0}, {0}, {0, 0, 8, 0}, 2, 0x08090A0B0C0D0E0Full},
};

int oracle_selftest(char *msg, size_t n) {
    static oracle_state_t s;
    unsigned run = 0, bad = 0;
    const char *first_bad = NULL;
    for (size_t k = 0; k < sizeof(selftest_cases) / sizeof(selftest_cases[0]); k++) {
        const selftest_case_t *t = &selftest_cases[k];
        int idx = oracle_find_op(t->op, 0, NULL);
        if (idx < 0) continue; /* e.g. VMX128 on the PS3 */
        state_defaults(&s);
        for (int i = 0; i < 4; i++) {
            for (int lane = 0; lane < 4; lane++) be32_store(&s.vr[i][lane * 4], t->vin[i]);
            s.fpr[i] = t->fin[i];
            s.gpr[i] = t->rin[i];
        }
        oracle_run(&s, (uint32_t)idx);
        int ok;
        if (t->out_kind == 1) ok = s.fpr[0] == t->want;
        else if (t->out_kind == 2) ok = s.gpr[0] == t->want;
        else {
            ok = 1;
            for (int lane = 0; lane < 4; lane++) ok &= be32_load(&s.vr[0][lane * 4]) == (uint32_t)t->want;
        }
        run++;
        if (!ok) { bad++; if (!first_bad) first_bad = t->op; }
    }
    /* A sweep must give the same hash twice (the generator and runner are deterministic). */
    int det_ok = 1;
    int fi = oracle_find_op("fmadd", 0, NULL);
    if (fi >= 0) {
        state_defaults(&s);
        uint64_t h1 = oracle_sweep(&s, (uint32_t)fi, -1, 12345, 0, 2000);
        uint64_t h2 = oracle_sweep(&s, (uint32_t)fi, -1, 12345, 0, 2000);
        /* Masks: all ones hashes as no masks; clearing fD changes the hash (fmadd's fD always varies). */
        oracle_sweep_masks_t all = ORACLE_SWEEP_MASKS_ALL, no_fd = ORACLE_SWEEP_MASKS_ALL;
        no_fd.fd = 0;
        uint64_t h3 = oracle_sweep_masked(&s, (uint32_t)fi, -1, 12345, 0, 2000, &all);
        uint64_t h4 = oracle_sweep_masked(&s, (uint32_t)fi, -1, 12345, 0, 2000, &no_fd);
        det_ok = h1 == h2 && h1 == h3 && h4 != h1;
    }
    if (bad || !det_ok)
        snprintf(msg, n, "Self-test FAILED: %u of %u wrong%s%s%s", bad, run, first_bad ? " (first: " : "",
                 first_bad ? first_bad : "", first_bad ? ")" : "");
    else
        snprintf(msg, n, "Self-test passed: %u instructions exact, sweeps repeatable", run);
    if (!det_ok && !bad) snprintf(msg, n, "Self-test FAILED: the same sweep gave two hashes");
    return !bad && det_ok;
}

void oracle_speedtest(char *msg, size_t n) {
    static oracle_state_t s;
    const char *ops[2] = {"fmadd", "vmaddfp"};
    double rate[2] = {0, 0};
    for (int k = 0; k < 2; k++) {
        int idx = oracle_find_op(ops[k], 0, NULL);
        if (idx < 0) continue;
        state_defaults(&s);
        uint64_t count = 20000;
        uint32_t ms = 0;
        /* Grow until the run takes long enough to time (at least 200 ms). */
        for (;;) {
            uint32_t t0 = oracle_now_ms();
            (void)oracle_sweep(&s, (uint32_t)idx, -1, 7, 0, count);
            ms = oracle_now_ms() - t0;
            if (ms >= 200 || count >= (1u << 24)) break;
            count *= 4;
        }
        rate[k] = ms ? (double)count * 1000.0 / ms : 0;
    }
    snprintf(msg, n, "Speed: %.2f M cases/s (fmadd), %.2f M cases/s (vmaddfp), one core",
             rate[0] / 1e6, rate[1] / 1e6);
}

/* ----------------------------------------------------------------- routes */

int oracle_page(const char *head, oracle_reply_t *r) {
    if (strncmp(head, "GET / ", 6) != 0 && strncmp(head, "GET /index.html ", 16) != 0) return 0;
    r->status = 200;
    r->ctype = "text/html; charset=utf-8";
    r->body = (const uint8_t *)oracle_page_html;
    r->len = sizeof(oracle_page_html) - 1;
    return 1;
}

int oracle_route(const char *head, const uint8_t *body, size_t body_len, oracle_reply_t *r) {
    if (strncmp(head, "GET /ops-list ", 14) == 0) {
        r->status = 200;
        r->ctype = "application/json";
        r->body = (const uint8_t *)oracle_ops_json;
        r->len = sizeof(oracle_ops_json) - 1;
        return 1;
    }
    if (strncmp(head, "GET /ops ", 9) == 0) {
        snprintf(json_out, sizeof(json_out),
            "{\"target\":\"%s\",\"model\":\"%s\",\"hash\":\"%s\",\"count\":%u,\"record_size\":%d,"
            "\"max_batch\":%d,\"mem_record_size\":%d,\"mem_max_batch\":%d}",
            oracle_target, oracle_model(), oracle_table_hash, oracle_num_ops, ORACLE_REC_SIZE, ORACLE_MAX_BATCH,
            ORACLE_MEM_REC_SIZE, ORACLE_MEM_MAX_BATCH);
        return reply_json(r, 200, json_out);
    }
    if (strncmp(head, "POST /exec ", 11) == 0) {
        /* The body was NUL-terminated by the caller. */
        return handle_exec_json((const char *)body, r);
    }
    if (strncmp(head, "POST /exec-bin ", 15) == 0) return handle_exec_bin(body, body_len, r);
    if (strncmp(head, "POST /exec-mem ", 15) == 0) return handle_exec_mem(body, body_len, r);
    if (strncmp(head, "POST /sweep ", 12) == 0) return handle_sweep((const char *)body, r);
    return 0;
}

#endif /* ORACLE_HELPERS_ONLY */
