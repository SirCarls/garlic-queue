/* Xbox 360 PowerPC / VMX128 instruction oracle (libxenon, started from XeLL).
 * Hardened & User-Friendly TV UI edition (v2.23.0 fast + friendly suite):
 * - Fixes poll_pads() uninitialized stack struct (eliminates phantom Reboot / Power off).
 * - Fixes reply() silent 0-byte 200 OK on oversized bodies + widens & clamps c->hdr[512].
 * - Fixes try_process() Content-Length ERANGE / 32-bit size_t overflow.
 * - Guards framebuffer malloc() against 0 dimensions and partial-allocation leaks.
 * - Escapes JSON strings in GET /api/status and clears stale server_msg on stop.
 * - Formats every TV status line, note, and help bar to <= 66 chars so NOTHING is ever
 *   clipped on 480p, 720p, or 1080p TVs (tvui.c draws 69 columns at all resolutions).
 * - Adds a full on-TV Quick Help page (press Y or select 'Quick help'; B/Y returns) showing
 *   the exact live IP address and garlic-queue --on x360 instructions, plus D-pad / Left Stick
 *   navigation, A or Start to select, X for one-tap CPU Self-test, and 2-step confirm on
 *   Reboot / Power off while keeping the API key completely hidden off-screen.
 */
#include <errno.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include <stdarg.h>

#include <xenos/xenos.h>
#include <console/console.h>
#include <xenon_soc/xenon_power.h>
#include <network/network.h>
#include <ppc/timebase.h>
#if defined(__powerpc__) || defined(__PPC__)
#include <ppc/cache.h>
#endif
#include <lwip/tcp.h>
#include <lwip/def.h>
#include <xb360/xb360.h>
#include <xenon_smc/xenon_smc.h>
#include <usb/usbmain.h>
#include <input/input.h>

#include "build_config.h"
#ifndef BUILD_ID
#define BUILD_ID "dev"
#endif
#include "oracle_common.h"
#include "x360_try_trap_hook.h"
#include "tvui.h"
#include "link.h"
#include "btadapter.h"

#define MAX_CONN 4
#define REQ_CAP (ORACLE_MAX_BATCH * ORACLE_REC_SIZE + 4096)
#define IDLE_POLLS 20 /* tcp_poll every ~0.5 s: about 10 s without progress */
#define CLOSE_WAIT_POLLS 1

typedef struct {
    int used;
    struct tcp_pcb *pcb;
    uint32_t peer; /* remote IPv4, host order */
    size_t len;    /* request bytes received */
    int replying;
    int closing;   /* reply fully queued, waiting for the PC to close first */
    int polls;
    char hdr[512]; /* widened from 384 and strictly clamped in reply() */
    size_t hdr_len, hdr_sent;
    size_t out_len, out_sent;
    uint8_t req[REQ_CAP + 1];
    uint8_t out[REQ_CAP];
} conn_t;

static conn_t conns[MAX_CONN];
#if defined(LIBXENON_SERIAL_HOOKS) || defined(LIBXENON_BT_HOOKS)
#define ORACLE_LINKS 1
static conn_t link_conn;
static link_t *link_cur;
#endif
#ifdef LIBXENON_SERIAL_HOOKS
static link_t lk;
static uint8_t link_reply_buf[REQ_CAP + 512];
#endif
#ifdef LIBXENON_BT_HOOKS
static link_t bk;
static uint8_t bt_req[REQ_CAP + 1];
static uint8_t bt_reply_buf[REQ_CAP + 512];
#endif

static struct tcp_pcb *listen_pcb; /* NULL while the server is stopped */
static unsigned req_count, blocked_count, oracle_count;
static int in_oracle_work = 0, pending_action = -1;
static uint64_t boot_tb, last_net_tb;
static uint32_t last_seen_ip;
static char last_status[80] = "Waiting for first request";
static char model_txt[64] = "Xbox 360";

/* Zero-allocation circular activity log (RAM-only, zero NAND/HDD writes, no secrets). */
#define LOG_CAP 32
#define LOG_TEXT_LEN 72
typedef struct {
    uint32_t ms;
    uint32_t color;
    char text[LOG_TEXT_LEN];
} log_entry_t;

static log_entry_t app_logs[LOG_CAP];
static unsigned log_head, log_total;
static int log_mode, log_scroll;
static volatile int log_dirty;

static void detect_model(void) {
    static const char *names[] = {
        "Xenon", "Zephyr", "Falcon", "Jasper", "Trinity",
        "Corona", "Corona (Phison)", "Winchester", "Winchester (eMMC)"
    };
    int t = xenon_get_console_type();
    unsigned pvr = xenon_get_CPU_PVR();
    const char *n = (t >= 0 && t < (int)(sizeof(names) / sizeof(names[0]))) ? names[t] : "unknown board";
    snprintf(model_txt, sizeof(model_txt), "Xbox 360 %s (PVR 0x%08x)", n, pvr);
}

const char *oracle_model(void) {
    return model_txt;
}

uint32_t oracle_now_ms(void) {
    return (uint32_t)(mftb() / (PPC_TIMEBASE_FREQ / 1000));
}

static void json_escape_copy(char *dst, size_t dst_sz, const char *src) {
    if (dst_sz == 0) return;
    size_t j = 0;
    for (size_t i = 0; src && src[i] && j + 1 < dst_sz; i++) {
        unsigned char ch = (unsigned char)src[i];
        if (ch == '"' || ch == '\\') {
            if (j + 2 >= dst_sz) break;
            dst[j++] = '\\';
            dst[j++] = (char)ch;
        } else if (ch >= 0x20 && ch <= 0x7E) {
            dst[j++] = (char)ch;
        } else {
            dst[j++] = ' ';
        }
    }
    dst[j] = '\0';
}

static void secure_wipe(void *ptr, size_t n) {
    volatile unsigned char *p = (volatile unsigned char *)ptr;
    while (n--) *p++ = 0;
}

static void log_push(uint32_t color, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void log_push(uint32_t color, const char *fmt, ...) {
    log_entry_t *e = &app_logs[log_head];
    e->ms = boot_tb ? (uint32_t)tb_diff_msec(mftb(), boot_tb) : 0u;
    e->color = color ? color : TVUI_TEXT;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(e->text, sizeof(e->text), fmt, ap);
    va_end(ap);
    for (char *p = e->text; *p; p++) {
        if ((unsigned char)*p < 0x20 || (unsigned char)*p > 0x7E) *p = ' ';
    }
    log_head = (log_head + 1u) % LOG_CAP;
    log_total++;
    log_dirty = 1;
}

/* ------------------------------------------------------------ connections */

static void conn_free(conn_t *c) {
    c->used = 0;
    c->pcb = NULL;
}

static int aborted_in_cb;

static void conn_close(conn_t *c) {
    struct tcp_pcb *pcb = c->pcb;
    if (pcb) {
        tcp_arg(pcb, NULL);
        tcp_recv(pcb, NULL);
        tcp_sent(pcb, NULL);
        tcp_err(pcb, NULL);
        tcp_poll(pcb, NULL, 0);
        if (tcp_close(pcb) != ERR_OK) {
            tcp_abort(pcb);
            aborted_in_cb = 1;
        }
    }
    conn_free(c);
}

static void send_more(conn_t *c) {
    struct tcp_pcb *pcb = c->pcb;
    if (!pcb) return;
    int sent_any = 0;
    while (c->hdr_sent < c->hdr_len || c->out_sent < c->out_len) {
        u16_t room = tcp_sndbuf(pcb);
        if (room == 0) break;
        const void *p;
        size_t left;
        if (c->hdr_sent < c->hdr_len) {
            p = c->hdr + c->hdr_sent;
            left = c->hdr_len - c->hdr_sent;
        } else {
            p = c->out + c->out_sent;
            left = c->out_len - c->out_sent;
        }
        u16_t n = (u16_t)(left < room ? left : room);
        if (tcp_write(pcb, p, n, TCP_WRITE_FLAG_COPY) != ERR_OK) break;
        sent_any = 1;
        if (c->hdr_sent < c->hdr_len) c->hdr_sent += n;
        else c->out_sent += n;
    }
    if (sent_any) tcp_output(pcb);
    if (c->hdr_sent == c->hdr_len && c->out_sent == c->out_len && !c->closing) {
        c->closing = 1;
        c->polls = 0;
    }
}

static void reply(conn_t *c, int status, const char *ctype, const void *body, size_t len) {
    const char *st =
        status == 200 ? "OK" :
        status == 204 ? "No Content" :
        status == 401 ? "Unauthorized" :
        status == 403 ? "Forbidden" :
        status == 404 ? "Not Found" :
        status == 411 ? "Length Required" :
        status == 413 ? "Payload Too Large" :
        status == 429 ? "Too Many Requests" :
        status == 500 ? "Internal Server Error" : "Bad Request";

    if (len > sizeof(c->out)) {
        static const char err_big[] = "{\"error\":\"Reply exceeds Xbox 360 output buffer\"}";
        status = 500;
        st = "Internal Server Error";
        ctype = "application/json";
        body = err_big;
        len = sizeof(err_big) - 1;
    }
    if (len > 0 && body != NULL) {
        memcpy(c->out, body, len);
    } else if (len > 0) {
        len = 0;
    }
    c->out_len = len;
    c->out_sent = 0;

    int h = snprintf(
        c->hdr, sizeof(c->hdr),
        "HTTP/1.1 %d %s\r\nContent-Type: %s\r\nX-Content-Type-Options: nosniff\r\n"
        "X-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n"
        "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'\r\n"
        "Cache-Control: no-store\r\nContent-Length: %u\r\nConnection: close\r\n\r\n",
        status, st, ctype, (unsigned)len);
    c->hdr_len = h <= 0 ? 0 : ((size_t)h >= sizeof(c->hdr) ? sizeof(c->hdr) - 1 : (size_t)h);
    c->hdr_sent = 0;

#ifdef ORACLE_LINKS
    if (c == &link_conn) {
        link_reply(link_cur, (const uint8_t *)c->hdr, c->hdr_len, c->out, c->out_len);
        c->replying = 0;
        return;
    }
#endif
    c->replying = 1;
    send_more(c);
}

static void reply_json(conn_t *c, int status, const char *json) {
    reply(c, status, "application/json", json, strlen(json));
}

static void handle_request(conn_t *c, char *head, uint8_t *body, size_t body_len) {
    if (!oracle_check_request(head)) {
        blocked_count++;
        log_push(TVUI_YELLOW, "Blocked bad Host/Origin (403)");
        reply_json(c, 403, "{\"error\":\"Open the console by its IP address; requests from other sites are refused\"}");
        return;
    }
    oracle_reply_t page;
    if (oracle_page(head, &page)) {
        reply(c, 200, page.ctype, page.body, page.len);
        return;
    }
    if (strncmp(head, "HEAD / ", 7) == 0) {
        reply(c, 200, "text/html; charset=utf-8", "", 0);
        return;
    }
    if (strncmp(head, "GET /favicon.ico ", 17) == 0) {
        reply(c, 204, "text/plain", "", 0);
        return;
    }

    char key[72] = {0};
    get_header_value(head, "X-API-Key", key, sizeof(key));
    int auth = oracle_auth(c->peer, key, DEFAULT_API_KEY, oracle_now_ms());
    secure_wipe(key, sizeof(key));
    if (auth != ORACLE_AUTH_OK) {
        blocked_count++;
        log_push(TVUI_YELLOW, auth == ORACLE_AUTH_LOCKED ? "Auth lockout (429)" : "Rejected bad API key (401)");
        if (auth == ORACLE_AUTH_LOCKED)
            reply_json(c, 429, "{\"error\":\"Too many wrong keys from this address; try again later\"}");
        else
            reply_json(c, 401, "{\"error\":\"Invalid or missing X-API-Key\"}");
        return;
    }
    req_count++;
    last_net_tb = mftb();
    if (strncmp(head, "GET /api/status ", 16) == 0) {
        char s[896];
        char ipbuf[20];
        char safe_model[96];
        char safe_status[128];
        uint32_t ip = ntohl(netif.ip_addr.addr);
        snprintf(ipbuf, sizeof(ipbuf), "%u.%u.%u.%u", ip >> 24, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255);
        json_escape_copy(safe_model, sizeof(safe_model), model_txt);
        json_escape_copy(safe_status, sizeof(safe_status), last_status);
        snprintf(
            s, sizeof(s),
            "{\"ip\":\"%s\",\"port\":%d,\"running\":%s,\"requests\":%u,\"blocked\":%u,\"oracle_calls\":%u,"
            "\"build\":\"%s\",\"endian\":\"big\",\"arch\":\"Xenon PPU + VMX128\",\"mode_bits\":32,\"cache_line_bytes\":32,"
            "\"trap_count\":%u,\"last_trap_vector\":\"0x%X\",\"model\":\"%s\",\"last_status\":\"%s\","
            "\"oracle\":{\"target\":\"%s\",\"hash\":\"%s\",\"ops\":%u,\"sweep_masks\":true}}",
            ipbuf, DEFAULT_PORT, listen_pcb ? "true" : "false", req_count, blocked_count, oracle_count,
            BUILD_ID, (unsigned)oracle_try_ctx.trap_count, (unsigned)oracle_try_ctx.vector,
            safe_model, safe_status, oracle_target, oracle_table_hash, oracle_num_ops);
        reply_json(c, 200, s);
        return;
    }
    if (strncmp(head, "GET /api/logs ", 14) == 0) {
        static char lresp[4096];
        int lp = snprintf(lresp, sizeof(lresp), "{\"total\":%u,\"capacity\":%u,\"entries\":[", log_total, (unsigned)LOG_CAP);
        unsigned avail = log_total < LOG_CAP ? log_total : LOG_CAP;
        int first_e = 1;
        for (unsigned k = 0; k < avail && lp > 0 && (size_t)lp < sizeof(lresp) - 128; k++) {
            unsigned idx = (log_head + LOG_CAP - 1u - k) % LOG_CAP;
            const log_entry_t *e = &app_logs[idx];
            char esc[LOG_TEXT_LEN * 2];
            json_escape_copy(esc, sizeof(esc), e->text);
            size_t rem = sizeof(lresp) - (size_t)lp;
            int w = snprintf(lresp + lp, rem, "%s{\"ms\":%u,\"msg\":\"%s\"}", first_e ? "" : ",", (unsigned)e->ms, esc);
            if (w < 0 || (size_t)w >= rem - 4) break;
            lp += w;
            first_e = 0;
        }
        if (lp < 0 || (size_t)lp >= sizeof(lresp) - 3) lp = (int)sizeof(lresp) - 3;
        memcpy(lresp + lp, "]}", 3);
        reply_json(c, 200, lresp);
        return;
    }
    oracle_reply_t r;
    in_oracle_work = 1;
    int routed = oracle_route(head, body, body_len, &r);
    in_oracle_work = 0;
    if (routed) {
        oracle_count++;
        const char *ep =
            strncmp(head, "POST /exec-mem", 14) == 0 ? "exec-mem" :
            strncmp(head, "POST /exec-bin", 14) == 0 ? "exec-bin" :
            strncmp(head, "POST /exec", 10) == 0 ? "exec" :
            strncmp(head, "POST /sweep", 11) == 0 ? "sweep" : "ops";
        snprintf(last_status, sizeof(last_status), "%s -> %d (%uB)", ep, r.status, (unsigned)r.len);
        log_push(r.status == 200 ? TVUI_GREEN : TVUI_RED, "#%u %s (%s)",
                 oracle_count, oracle_last_call[0] ? oracle_last_call : ep,
                 r.status == 200 ? "OK" : "ERR");
        reply(c, r.status, r.ctype, r.body, r.len);
        return;
    }
    reply_json(c, 404, "{\"error\":\"Unknown endpoint\"}");
}

/* Returns 1 once a whole request is in and has been answered. */
static int try_process(conn_t *c) {
    c->req[c->len] = '\0';
    char *hdr_end = strstr((char *)c->req, "\r\n\r\n");
    if (!hdr_end) {
        if (c->len >= 8192) {
            reply_json(c, 413, "{\"error\":\"Headers too large\"}");
            return 1;
        }
        return 0;
    }
    size_t hdr_len = (size_t)(hdr_end - (char *)c->req) + 4;
    *hdr_end = '\0';
    char te[16], cl_str[24];
    long cl = 0;
    if (get_header_value((char *)c->req, "Transfer-Encoding", te, sizeof(te))) {
        reply_json(c, 400, "{\"error\":\"chunked bodies are not supported\"}");
        return 1;
    }
    if (get_header_value((char *)c->req, "Content-Length", cl_str, sizeof(cl_str))) {
        char *endp = NULL;
        errno = 0;
        cl = strtol(cl_str, &endp, 10);
        if (errno == ERANGE || endp == cl_str || *endp != '\0' || cl < 0) {
            reply_json(c, 400, "{\"error\":\"bad Content-Length\"}");
            return 1;
        }
    } else if (strncmp((char *)c->req, "GET ", 4) != 0 && strncmp((char *)c->req, "HEAD ", 5) != 0) {
        reply_json(c, 411, "{\"error\":\"Content-Length required\"}");
        return 1;
    }
    if (hdr_len > REQ_CAP || (size_t)cl > REQ_CAP - hdr_len) {
        reply_json(c, 413, "{\"error\":\"Request too large\"}");
        return 1;
    }
    if (c->len < hdr_len + (size_t)cl) {
        *hdr_end = '\r';
        return 0;
    }
    uint8_t *body = c->req + hdr_len;
    body[cl] = '\0';
    handle_request(c, (char *)c->req, body, (size_t)cl);
    return 1;
}

static err_t on_recv(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err) {
    conn_t *c = (conn_t *)arg;
    (void)err;
    aborted_in_cb = 0;
    if (!c) {
        if (p) pbuf_free(p);
        return ERR_OK;
    }
    if (!p) {
        conn_close(c);
        return aborted_in_cb ? ERR_ABRT : ERR_OK;
    }
    c->polls = 0;
    if (c->replying) {
        tcp_recved(pcb, p->tot_len);
        pbuf_free(p);
        return ERR_OK;
    }
    if (c->len > REQ_CAP) c->len = REQ_CAP;
    size_t room = REQ_CAP - c->len;
    size_t take = p->tot_len < room ? p->tot_len : room;
    pbuf_copy_partial(p, c->req + c->len, (u16_t)take, 0);
    c->len += take;
    tcp_recved(pcb, p->tot_len);
    int overflow = p->tot_len > room;
    pbuf_free(p);
    if (overflow) reply_json(c, 413, "{\"error\":\"Request too large\"}");
    else try_process(c);
    return aborted_in_cb ? ERR_ABRT : ERR_OK;
}

static err_t on_sent(void *arg, struct tcp_pcb *pcb, u16_t len) {
    conn_t *c = (conn_t *)arg;
    (void)pcb;
    (void)len;
    aborted_in_cb = 0;
    if (c && c->replying) {
        c->polls = 0;
        send_more(c);
    }
    return aborted_in_cb ? ERR_ABRT : ERR_OK;
}

static void on_err(void *arg, err_t err) {
    (void)err;
    if (arg) conn_free((conn_t *)arg);
}

static err_t on_poll(void *arg, struct tcp_pcb *pcb) {
    conn_t *c = (conn_t *)arg;
    if (!c) {
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    if (c->closing) {
        if (++c->polls > CLOSE_WAIT_POLLS) {
            aborted_in_cb = 0;
            conn_close(c);
            return aborted_in_cb ? ERR_ABRT : ERR_OK;
        }
        return ERR_OK;
    }
    if (c->replying) {
        aborted_in_cb = 0;
        send_more(c);
        if (aborted_in_cb) return ERR_ABRT;
        if (c->closing) return ERR_OK;
    }
    if (++c->polls > IDLE_POLLS) {
        tcp_arg(pcb, NULL);
        tcp_abort(pcb);
        conn_free(c);
        return ERR_ABRT;
    }
    return ERR_OK;
}

static err_t on_accept(void *arg, struct tcp_pcb *pcb, err_t err) {
    (void)arg;
    if (err != ERR_OK || pcb == NULL) return ERR_VAL;
    if (listen_pcb) tcp_accepted(listen_pcb);
    uint32_t peer = ntohl(pcb->remote_ip.addr);
    conn_t *c = NULL;
    int ok = oracle_peer_allowed(peer, ntohl(netif.ip_addr.addr), ntohl(netif.netmask.addr));
    for (int i = 0; i < MAX_CONN; i++) {
        if (!conns[i].used) {
            c = &conns[i];
            break;
        }
    }
    if (ok && !c) {
        for (int i = 0; i < MAX_CONN; i++) {
            if (conns[i].used && conns[i].closing) {
                conn_close(&conns[i]);
                aborted_in_cb = 0;
                c = &conns[i];
                break;
            }
        }
    }
    if (!ok || !c) {
        if (!ok) { blocked_count++; log_push(TVUI_YELLOW, "Blocked non-LAN peer"); }
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    c->used = 1;
    c->pcb = pcb;
    c->peer = peer;
    c->len = 0;
    c->replying = 0;
    c->closing = 0;
    c->polls = 0;
    c->hdr_len = c->hdr_sent = c->out_len = c->out_sent = 0;
#ifdef tcp_nagle_disable
    tcp_nagle_disable(pcb);
#elif defined(TF_NODELAY)
    pcb->flags |= TF_NODELAY;
#endif
    last_net_tb = mftb();
    tcp_arg(pcb, c);
    tcp_recv(pcb, on_recv);
    tcp_sent(pcb, on_sent);
    tcp_err(pcb, on_err);
    tcp_poll(pcb, on_poll, 1);
    return ERR_OK;
}

/* ------------------------------------------------------------ server on/off */

static char server_msg[64] = "";

static int start_server(void) {
    if (listen_pcb) return 1;
    struct tcp_pcb *pcb = tcp_new();
    if (!pcb) {
        snprintf(server_msg, sizeof(server_msg), "out of memory");
        return 0;
    }
    if (tcp_bind(pcb, IP_ADDR_ANY, DEFAULT_PORT) != ERR_OK) {
        tcp_close(pcb);
        snprintf(server_msg, sizeof(server_msg), "port %d busy", DEFAULT_PORT);
        return 0;
    }
    struct tcp_pcb *l = tcp_listen(pcb);
    if (!l) {
        tcp_close(pcb);
        snprintf(server_msg, sizeof(server_msg), "listen failed");
        return 0;
    }
    listen_pcb = l;
    tcp_accept(listen_pcb, on_accept);
    server_msg[0] = '\0';
    return 1;
}

static void stop_server(void) {
    if (listen_pcb) {
        tcp_accept(listen_pcb, NULL);
        tcp_close(listen_pcb);
        listen_pcb = NULL;
    }
    server_msg[0] = '\0';
}

static void close_all_conns(void) {
    for (int i = 0; i < MAX_CONN; i++) {
        if (conns[i].used) conn_close(&conns[i]);
    }
}

/* True while any LAN request is actively receiving or transmitting (never stall it with TV redraws). */
static int conn_busy(void) {
    for (int i = 0; i < MAX_CONN; i++) {
        if (conns[i].used && !conns[i].closing) return 1;
    }
    return 0;
}

/* ------------------------------------------------------------------ screen */

static uint32_t *shadow, *shown;
static int scr_w, scr_h;

static void shadow_fill(void *ctx, int x, int y, int w, int h, uint32_t rgb) {
    (void)ctx;
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > scr_w) w = scr_w - x;
    if (y + h > scr_h) h = scr_h - y;
    if (w <= 0 || h <= 0) return;
    uint64_t pair = ((uint64_t)rgb << 32) | (uint64_t)rgb;
    for (int j = y; j < y + h; j++) {
        uint32_t *row = shadow + (size_t)j * scr_w + x;
        int i = 0;
        if ((((uintptr_t)row) & 7u) != 0 && i < w) {
            row[i++] = rgb;
        }
        uint64_t *row64 = (uint64_t *)(row + i);
        int pairs = (w - i) >> 1;
        for (int k = 0; k < pairs; k++) row64[k] = pair;
        i += pairs << 1;
        if (i < w) row[i] = rgb;
    }
}

static uint32_t *direct_fb = NULL;
static int direct_fb_w = 0, direct_fb_h = 0;

/* Reuse XeLL's already-active Xenos framebuffer so we NEVER call xenos_init(VIDEO_MODE_AUTO)
 * or xenon_smc_ana_write(0xdf, 0), avoiding HDMI signal drops that turn off/reset TVs. */
static int init_video_preserve_hdmi(void) {
#if defined(__powerpc__) || defined(__PPC__)
    struct x360_ati_info {
        uint32_t unknown1[4];
        uint32_t base;
        uint32_t unknown2[8];
        uint32_t width;
        uint32_t height;
    } __attribute__((__packed__));
    volatile struct x360_ati_info *ai = (volatile struct x360_ati_info *)0xec806100ULL;
    uint32_t base = ai->base, w = ai->width, h = ai->height;
    if (base != 0 && w >= 320 && w <= 1920 && h >= 240 && h <= 1080) {
        direct_fb = (uint32_t *)(uintptr_t)(base | 0x80000000u);
        direct_fb_w = ((int)w + 31) & ~31;
        direct_fb_h = ((int)h + 31) & ~31;
        scr_w = (int)w;
        scr_h = (int)h;
        size_t n = (size_t)direct_fb_w * (size_t)direct_fb_h;
        memset(direct_fb, 0, n * sizeof(uint32_t));
        memdcbst(direct_fb, n * sizeof(uint32_t));
        return 1;
    }
#endif
    xenos_init(VIDEO_MODE_AUTO);
    console_init();
    return 0;
}

/* Fast row-diffing present: skips unchanged rows in one memcmp() so partial redraws don't thrash L2 cache. */
static void present(void) {
    size_t row_bytes = (size_t)scr_w * sizeof(uint32_t);
    int dirty = 0;
    for (int y = 0; y < scr_h; y++) {
        uint32_t *a = shadow + (size_t)y * scr_w;
        uint32_t *b = shown + (size_t)y * scr_w;
        if (memcmp(a, b, row_bytes) == 0) continue;
        dirty = 1;
        for (int x = 0; x < scr_w; x++) {
            uint32_t px = a[x];
            if (px != b[x]) {
                b[x] = px;
                unsigned r = (px >> 16) & 255u, g = (px >> 8) & 255u, bl = px & 255u;
                if (direct_fb) {
                    int idx = (((y >> 5) * 32 * direct_fb_w + ((x >> 5) << 10)
                                + (x & 3) + ((y & 1) << 2) + (((x & 31) >> 2) << 3)
                                + (((y & 31) >> 1) << 6)) ^ ((y & 8) << 2));
                    direct_fb[idx] = (bl << 24) | (g << 16) | (r << 8);
                } else {
                    console_pset(x, y, (unsigned char)r, (unsigned char)g, (unsigned char)bl);
                }
            }
        }
    }
#if defined(__powerpc__) || defined(__PPC__)
    if (dirty && direct_fb) {
        memdcbst(direct_fb, (size_t)direct_fb_w * (size_t)direct_fb_h * sizeof(uint32_t));
    }
#else
    (void)dirty;
#endif
}

extern void (*stdout_hook)(const char *buf, int len);
static char log_line[TVUI_LINE_LEN] = "", log_build[TVUI_LINE_LEN];
static size_t log_len;
static volatile int log_changed;

static void panel_stdout(const char *buf, int len) {
    if (!buf || len <= 0) return;
    for (int i = 0; i < len; i++) {
        char ch = buf[i];
        if (ch == '\n' || ch == '\r') {
            if (log_len) {
                log_build[log_len] = '\0';
                memcpy(log_line, log_build, log_len + 1);
                log_len = 0;
                log_changed = 1;
            }
        } else if (log_len < sizeof(log_build) - 1) {
            log_build[log_len++] = (ch >= ' ' && ch <= '~') ? ch : '?';
        }
    }
}

/* ---------------------------------------------------------------- USB link */

#ifdef LIBXENON_SERIAL_HOOKS
#define RX_RING 16384
static uint8_t rx_ring[RX_RING];
static volatile unsigned rx_head, rx_tail, rx_dropped;

static void on_serial_rx(const uint8_t *data, int len) {
    for (int i = 0; i < len; i++) {
        if (rx_head - rx_tail >= RX_RING) {
            rx_dropped++;
            return;
        }
        rx_ring[rx_head++ % RX_RING] = data[i];
    }
}

static int serial_write(const uint8_t *p, size_t n) {
    return usbserial_hook_write(p, (int)n) == (int)n ? 0 : -1;
}
#endif

#ifdef ORACLE_LINKS
static void serve_link(link_t *l, const uint8_t *buf, size_t n) {
    if (!listen_pcb) return;
    size_t off = 0;
    while (off < n) {
        size_t used = 0;
        int ready = link_feed(l, buf + off, n - off, &used);
        if (used == 0 && !ready) break;
        off += used;
        if (!ready) continue;
        conn_t *c = &link_conn;
        link_cur = l;
        c->used = 1;
        c->pcb = NULL;
        c->peer = 0;
        c->replying = 0;
        c->hdr_len = c->hdr_sent = c->out_len = c->out_sent = 0;
        if (l->req_len > REQ_CAP) {
            reply_json(c, 413, "{\"error\":\"Request too large\"}");
            c->used = 0;
            continue;
        }
        if (l->req != c->req) {
            memcpy(c->req, l->req, l->req_len);
            c->req[l->req_len] = '\0';
        }
        c->len = l->req_len;
        if (!try_process(c)) reply_json(c, 400, "{\"error\":\"incomplete request\"}");
        c->used = 0;
    }
}
#endif

#ifdef LIBXENON_SERIAL_HOOKS
static void link_poll(void) {
    uint8_t buf[512];
    while (rx_tail != rx_head) {
        size_t n = 0;
        while (n < sizeof(buf) && rx_tail != rx_head) buf[n++] = rx_ring[rx_tail++ % RX_RING];
        serve_link(&lk, buf, n);
    }
}
#endif

#ifdef LIBXENON_BT_HOOKS
static int bt_started;
static char bt_pin[8];

static void on_bt_event(const uint8_t *data, int len) { if (len > 0) bta_rx_event_bytes(data, (size_t)len); }
static void on_bt_acl(const uint8_t *data, int len) { if (len > 0) bta_rx_acl_bytes(data, (size_t)len); }
static int bt_send_cmd(const uint8_t *p, size_t n) { return usbbt_hook_cmd(p, (int)n); }
static int bt_send_acl(const uint8_t *p, size_t n) { return usbbt_hook_acl(p, (int)n); }
static void bt_wait(void) { usb_do_poll(); }

static const bta_hw_t bt_hw = {bt_send_cmd, bt_send_acl, bt_wait, oracle_now_ms};

static void bt_poll(void) {
    int present_bt = usbbt_hook_ready();
    if (present_bt && !bt_started) {
        bt_started = 1;
        bta_start(&bt_hw, "Xbox 360 oracle", bt_pin);
    } else if (!present_bt && bt_started) {
        bt_started = 0;
        bta_unplugged();
    }
    bta_poll();
    if (!bta_ready()) return;
    uint8_t buf[512];
    size_t n;
    while ((n = bta_read(buf, sizeof(buf))) > 0) serve_link(&bk, buf, n);
}
#endif

/* ------------------------------------------------------------------- panel */

static tvui_t ui;
static int usb_ok, got_input, help_mode;
static char test_msg[TVUI_LINE_LEN];
static uint32_t test_color;
enum { B_SERVER, B_SELFTEST, B_SPEED, B_LOGS, B_HELP, B_REBOOT, B_POWER };

/* All TV lines are <= 66 chars and <= 10 lines so nothing overlaps on 480p/720p/1080p. */
static void update_panel(void) {
    uint32_t ip = ntohl(netif.ip_addr.addr);
    if (ip != 0 && ip != last_seen_ip) {
        last_seen_ip = ip;
        log_push(TVUI_CYAN, "LAN IP ready: %u.%u.%u.%u:%d",
                 ip >> 24, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255, DEFAULT_PORT);
    } else if (ip == 0 && last_seen_ip != 0) {
        last_seen_ip = 0;
        log_push(TVUI_YELLOW, "Ethernet link lost (waiting for DHCP)");
    }
    int i = 0;

    if (log_mode) {
        unsigned avail = log_total < LOG_CAP ? log_total : LOG_CAP;
        int max_scroll = avail > 8u ? (int)(avail - 8u) : 0;
        if (log_scroll < 0) log_scroll = 0;
        if (log_scroll > max_scroll) log_scroll = max_scroll;
        tvui_set_line(&ui, i++, TVUI_CYAN,
                      "Xbox 360 Activity Log (%u/%u) | LB/RB Scroll | B Back",
                      avail, log_total);
        if (avail == 0) {
            tvui_set_line(&ui, i++, TVUI_MUTED, "No log entries recorded yet.");
        } else {
            unsigned shown_n = avail < 8u ? avail : 8u;
            for (unsigned k = 0; k < shown_n; k++) {
                unsigned age = (unsigned)log_scroll + k;
                unsigned idx = (log_head + LOG_CAP - 1u - age) % LOG_CAP;
                const log_entry_t *e = &app_logs[idx];
                unsigned sec = e->ms / 1000u;
                tvui_set_line(&ui, i++, e->color, "[%02u:%02u] %.56s",
                              (sec / 60u) % 100u, sec % 60u, e->text);
            }
        }
        if (ui.nlines != i) { ui.nlines = i; ui.laid_out = 0; ui.dirty = 1; }
        tvui_set_label(&ui, B_SERVER, listen_pcb ? "Stop server" : "Start server");
        tvui_set_label(&ui, B_LOGS, "Back");
        tvui_set_label(&ui, B_HELP, "Quick help");
        tvui_set_note(&ui, TVUI_MUTED, "Dark UI | LB/RB scroll logs | GET /api/logs | B=Back");
        return;
    }

    if (help_mode) {
        tvui_set_line(&ui, i++, TVUI_CYAN,   "Quick Setup Guide (Press Y or B to return to live status)");
        tvui_set_line(&ui, i++, TVUI_TEXT,   "1. Network : Plug WIRED Ethernet to router/PC (no Wi-Fi).");
        if (ip) {
            tvui_set_line(&ui, i++, TVUI_GREEN,
                          "2. Address : http://%u.%u.%u.%u:%d/ (local LAN only)",
                          ip >> 24, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255, DEFAULT_PORT);
        } else {
            tvui_set_line(&ui, i++, TVUI_YELLOW, "2. Address : Waiting for DHCP... check Ethernet cable.");
        }
        tvui_set_line(&ui, i++, TVUI_TEXT,   "3. On PC   : Enter this address in garlic-queue (--on x360).");
        tvui_set_line(&ui, i++, TVUI_TEXT,   "4. Logs    : Select 'Logs' or call GET /api/logs on LAN.");
        tvui_set_line(&ui, i++, TVUI_TEXT,   "5. Safety  : Read-only RAM app; NEVER writes to NAND/HDD.");
        tvui_set_line(&ui, i++, TVUI_TEXT,   "6. Privacy : API key stays hidden; safe to photo this TV.");
        tvui_set_line(&ui, i++, TVUI_MUTED,  "Controls   : D-pad/Stick move | A press | Reboot/Off=2x A");
        if (ui.nlines != i) { ui.nlines = i; ui.laid_out = 0; ui.dirty = 1; }
        tvui_set_label(&ui, B_SERVER, listen_pcb ? "Stop server" : "Start server");
        tvui_set_label(&ui, B_LOGS, "Logs");
        tvui_set_label(&ui, B_HELP, "Back");
        tvui_set_note(&ui, TVUI_CYAN, "Press Y, B, or 'Back' to return to live status.");
        return;
    }

    if (!listen_pcb) {
        if (server_msg[0]) {
            tvui_set_line(&ui, i++, TVUI_RED, "Status  : PAUSED (%.45s)", server_msg);
        } else {
            tvui_set_line(&ui, i++, TVUI_RED, "Status  : PAUSED - Select 'Start server' to resume");
        }
    } else if (ip) {
        tvui_set_line(&ui, i++, TVUI_GREEN, "Status  : READY - Listening for garlic-queue (--on x360)");
    } else {
        tvui_set_line(&ui, i++, TVUI_YELLOW, "Status  : WAITING FOR ETHERNET (wired cable required)");
    }

    if (ip) {
        tvui_set_line(&ui, i++, TVUI_CYAN,
                      "Address : http://%u.%u.%u.%u:%d/  (home LAN only)",
                      ip >> 24, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255, DEFAULT_PORT);
    } else {
        tvui_set_line(&ui, i++, TVUI_YELLOW, "Address : Waiting for DHCP... plug Ethernet into router/PC");
    }

    tvui_set_line(&ui, i++, TVUI_TEXT, "Safety  : Local LAN only | Key hidden | No NAND writes");
    tvui_set_line(&ui, i++, TVUI_TEXT, "Console : %s", model_txt);
    tvui_set_line(&ui, i++, TVUI_TEXT, "Ops     : %u PPC/VMX128 ops (table %.12s)", oracle_num_ops, oracle_table_hash);
    {
        unsigned up_m = (unsigned)(((mftb() - boot_tb) / PPC_TIMEBASE_FREQ) / 60u);
        tvui_set_line(&ui, i++, TVUI_TEXT, "Counts  : %u req | %u ops | %u blk | Up %uh %02um",
                      req_count, oracle_count, blocked_count, up_m / 60u, up_m % 60u);
    }
    tvui_set_line(&ui, i++, oracle_last_call[0] ? TVUI_CYAN : TVUI_MUTED,
                  "Last op : %.55s", oracle_last_call[0] ? oracle_last_call : last_status);

#ifdef LIBXENON_SERIAL_HOOKS
    if (i < 10 && usbserial_hook_ready()) {
        tvui_set_line(&ui, i++, TVUI_GREEN, "USB Link: PL2303 connected (%u requests)", lk.requests);
    }
#endif
#ifdef LIBXENON_BT_HOOKS
    if (i < 10 && bta_ready()) {
        tvui_set_line(&ui, i++, TVUI_GREEN, "BT Link : %s (%u requests)", bta_status(), bk.requests);
    }
#endif
    /* Show the latest 2 timestamped log lines right on the main card (capped at 10 lines). */
    unsigned avail = log_total < LOG_CAP ? log_total : LOG_CAP;
    for (unsigned k = 0; k < avail && k < 2u && i < 10; k++) {
        unsigned idx = (log_head + LOG_CAP - 1u - k) % LOG_CAP;
        const log_entry_t *e = &app_logs[idx];
        unsigned sec = e->ms / 1000u;
        tvui_set_line(&ui, i++, k == 0 ? e->color : TVUI_MUTED,
                      "Log %02u:%02u %.54s", (sec / 60u) % 100u, sec % 60u, e->text);
    }
    if (i < 10 && log_line[0]) {
        tvui_set_line(&ui, i++, TVUI_MUTED, "System  : %.55s", log_line);
    }

    if (ui.nlines != i) {
        ui.nlines = i;
        ui.laid_out = 0;
        ui.dirty = 1;
    }
    tvui_set_label(&ui, B_SERVER, listen_pcb ? "Stop server" : "Start server");
    tvui_set_label(&ui, B_LOGS, "Logs");
    tvui_set_label(&ui, B_HELP, "Quick help");

    if (test_msg[0]) {
        tvui_set_note(&ui, test_color, "%.65s", test_msg);
    } else if (!usb_ok) {
        tvui_set_note(&ui, TVUI_YELLOW, "USB input off on this boot; PC network oracle still works.");
    } else if (!ip) {
        tvui_set_note(&ui, TVUI_YELLOW, "Plug wired Ethernet now, or press Y for Quick Setup Guide.");
    } else {
        tvui_set_note(&ui, TVUI_MUTED, "Tip: X=Test | Logs(L)=History | Y=Help | B=Clear");
    }
}

static void draw_now(void) {
    if (!shadow || !shown) return;
    update_panel();
    tvui_canvas_t c = {shadow_fill, NULL, scr_w, scr_h};
    tvui_draw(&ui, &c);
    present();
}

static void do_action(int id) {
    /* Never re-enter oracle_run() or tear down active lwIP PCBs from inside on_recv()/oracle_route(). */
    if (in_oracle_work && (id == B_SERVER || id == B_SELFTEST || id == B_SPEED || id == B_REBOOT || id == B_POWER)) {
        pending_action = id;
        return;
    }
    switch (id) {
        case B_SERVER:
            help_mode = 0; log_mode = 0;
            if (listen_pcb) {
                stop_server();
                snprintf(test_msg, sizeof(test_msg), "Server paused. Select 'Start server' to resume.");
                test_color = TVUI_YELLOW;
                log_push(TVUI_YELLOW, "Server paused by user");
            } else if (start_server()) {
                snprintf(test_msg, sizeof(test_msg), "Server running and ready for garlic-queue.");
                test_color = TVUI_GREEN;
                log_push(TVUI_GREEN, "Server resumed on :%d", DEFAULT_PORT);
            } else {
                snprintf(test_msg, sizeof(test_msg), "Start failed: %s", server_msg);
                test_color = TVUI_RED;
                log_push(TVUI_RED, "Server bind failed: %.40s", server_msg);
            }
            break;
        case B_SELFTEST:
            help_mode = 0; log_mode = 0;
            snprintf(test_msg, sizeof(test_msg), "Running CPU self-test...");
            test_color = TVUI_YELLOW;
            draw_now();
            test_color = oracle_selftest(test_msg, sizeof(test_msg)) ? TVUI_GREEN : TVUI_RED;
            log_push(test_color, "%.60s", test_msg);
            break;
        case B_SPEED:
            help_mode = 0; log_mode = 0;
            snprintf(test_msg, sizeof(test_msg), "Running CPU speed test (please wait)...");
            test_color = TVUI_YELLOW;
            draw_now();
            oracle_speedtest(test_msg, sizeof(test_msg));
            test_color = TVUI_CYAN;
            log_push(TVUI_CYAN, "%.60s", test_msg);
            break;
        case B_LOGS:
            help_mode = 0;
            log_mode = !log_mode;
            log_scroll = 0;
            break;
        case B_HELP:
            log_mode = 0;
            help_mode = !help_mode;
            break;
        case B_REBOOT:
            help_mode = 0; log_mode = 0;
            stop_server();
            close_all_conns();
            snprintf(test_msg, sizeof(test_msg), "Rebooting Xbox 360...");
            test_color = TVUI_YELLOW;
            draw_now();
            xenon_smc_power_reboot();
            break;
        case B_POWER:
            help_mode = 0; log_mode = 0;
            stop_server();
            close_all_conns();
            snprintf(test_msg, sizeof(test_msg), "Powering off Xbox 360...");
            test_color = TVUI_YELLOW;
            draw_now();
            xenon_smc_power_shutdown();
            break;
        default:
            break;
    }
}

static void key_event(int key) {
    if (!key) return;
    got_input = 1;
    if (log_mode && (key == '[' || key == ']')) {
        log_scroll += (key == '[') ? 4 : -4;
        ui.dirty = 1;
        return;
    }
    if (key == TVUI_KEY_ESC && ui.armed < 0) {
        if (log_mode || help_mode) {
            log_mode = 0;
            help_mode = 0;
            ui.dirty = 1;
            return;
        }
        if (test_msg[0]) {
            test_msg[0] = '\0';
            ui.dirty = 1;
            return;
        }
    }
    do_action(tvui_key(&ui, key));
}

/* Gamepads: D-pad/Left Stick moves, A/Start selects, B cancels/backs, X=Self-test, Y=Quick help.
 * Note: libxenon's get_controller_data() clears valid[p] after each read and returns 0 on idle
 * frames when no new USB packet arrived — never reset old_btn/pad_ready on 0, or every single
 * button press after an idle frame would be swallowed. */
static void poll_pads(void) {
    static uint32_t old_btn[4];
    int in_boot_grace = tb_diff_msec(mftb(), boot_tb) < 500;
    for (int p = 0; p < 4; p++) {
        struct controller_data_s c;
        memset(&c, 0, sizeof(c));
        if (!get_controller_data(&c, p)) continue;
        tvui_seen(&ui, TVUI_DEV_PAD);
        int left  = c.left  || (c.s1_x < -16000);
        int right = c.right || (c.s1_x >  16000);
        int up    = c.up    || (c.s1_y >  16000);
        int down  = c.down  || (c.s1_y < -16000);
        int sel   = c.a     || c.start;
        uint32_t btn =
            (uint32_t)!!left  |
            ((uint32_t)!!right << 1) |
            ((uint32_t)!!up    << 2) |
            ((uint32_t)!!down  << 3) |
            ((uint32_t)!!sel   << 4) |
            ((uint32_t)!!c.b   << 5) |
            ((uint32_t)!!c.lb  << 6) |
            ((uint32_t)!!c.rb  << 7) |
            ((uint32_t)!!c.x   << 8) |
            ((uint32_t)!!c.y   << 9);
        /* Absorb buttons still held from DashLaunch/XeLL boot (e.g. Hold Y) for the first 500 ms. */
        if (in_boot_grace) {
            old_btn[p] = btn;
            continue;
        }
        uint32_t pressed = btn & ~old_btn[p];
        old_btn[p] = btn;
        const int map[] = {
            TVUI_KEY_LEFT, TVUI_KEY_RIGHT, TVUI_KEY_UP, TVUI_KEY_DOWN,
            TVUI_KEY_ENTER, TVUI_KEY_ESC,
            log_mode ? '[' : TVUI_KEY_LEFT, log_mode ? ']' : TVUI_KEY_RIGHT,
            't', 'h'
        };
        for (int k = 0; k < 10; k++) {
            if (pressed & (1u << k)) key_event(map[k]);
        }
    }
}

#ifdef LIBXENON_HID_HOOKS
#define EVQ 64
static volatile int evq[EVQ];
static volatile unsigned evq_head, evq_tail;
static volatile int mouse_dx, mouse_dy, mouse_left, mouse_moved;

static void on_key(uint8_t usage, uint8_t mods, int pressed) {
    if (!pressed) return;
    int key = tvui_from_hid(usage, (mods & 0x22) != 0);
    if (key && evq_head - evq_tail < EVQ) evq[evq_head++ % EVQ] = key;
    tvui_seen(&ui, TVUI_DEV_KB);
}

static void on_mouse(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) {
    (void)wheel;
    mouse_dx += dx;
    mouse_dy += dy;
    mouse_left = buttons & 1;
    mouse_moved = 1;
    tvui_seen(&ui, TVUI_DEV_MOUSE);
}

static void poll_hid(void) {
    while (evq_tail != evq_head) key_event(evq[evq_tail++ % EVQ]);
    if (mouse_moved) {
        int dx = mouse_dx, dy = mouse_dy, left = mouse_left;
        mouse_dx = mouse_dy = 0;
        mouse_moved = 0;
        got_input = 1;
        do_action(tvui_mouse(&ui, dx, dy, left));
    }
}
#endif

static uint64_t last_draw = 0, last_input = 0, last_usb = 0;

/* Called cooperatively during long sweeps/batches so controller input never stalls. */
static void x360_poll_input_during_work(void) {
    if (!usb_ok) return;
    uint64_t now = mftb();
    if (tb_diff_msec(now, last_usb) < 16) return;
    last_usb = now;
    got_input = 0;
    usb_do_poll();
    poll_pads();
#ifdef LIBXENON_HID_HOOKS
    poll_hid();
#endif
    if (got_input) last_input = now;
}

int main(void) {
    boot_tb = mftb();
    oracle_input_poll_hook = x360_poll_input_during_work;
    x360_install_try_trap_handlers();
    int kept_xell_video = init_video_preserve_hdmi();
    xenon_make_it_faster(XENON_SPEED_FULL);
    detect_model();

#ifdef LIBXENON_HID_HOOKS
    usbhid_key_hook = on_key;
    usbhid_mouse_hook = on_mouse;
#endif
#ifdef LIBXENON_SERIAL_HOOKS
    link_init(&lk, serial_write, link_conn.req, REQ_CAP, link_reply_buf, sizeof(link_reply_buf));
    usbserial_hook_baud = LINK_BAUD;
    usbserial_rx_hook = on_serial_rx;
#endif
#ifdef LIBXENON_BT_HOOKS
    link_init(&bk, bta_write, bt_req, REQ_CAP, bt_reply_buf, sizeof(bt_reply_buf));
    snprintf(bt_pin, sizeof(bt_pin), "%04u", (unsigned)((mftb() * 2654435761u) >> 7) % 10000u);
    usbbt_event_hook = on_bt_event;
    usbbt_acl_hook = on_bt_acl;
#endif
    usb_ok = usb_init() == 0;
    if (usb_ok) usb_do_poll();

    network_init();
    network_print_config();
    start_server();

    if (!kept_xell_video) {
        unsigned cols = 0, rows = 0;
        console_get_dimensions(&cols, &rows);
        scr_w = (int)cols * 8;
        scr_h = (int)rows * 16;
    }
    if (scr_w > 0 && scr_h > 0) {
        size_t fb_bytes = (size_t)scr_w * (size_t)scr_h * 4u;
        shadow = malloc(fb_bytes);
        shown = malloc(fb_bytes);
        if (shadow && shown) {
            memset(shown, 0xFF, fb_bytes);
            stdout_hook = panel_stdout;
        } else {
            free(shadow);
            free(shown);
            shadow = NULL;
            shown = NULL;
            printf(" ! Not enough memory for the panel; the web page still works.\n");
        }
    }

    log_push(TVUI_CYAN, "Booted %s (%u ops)", model_txt, oracle_num_ops);
    log_push(listen_pcb ? TVUI_GREEN : TVUI_RED, listen_pcb ? "HTTP oracle listening on :%d" : "HTTP server failed to bind", DEFAULT_PORT);

    tvui_init(&ui, "Xbox 360 Instruction Oracle");
    ui.help = "D-pad/Stick: Move | A/Start: Select | B: Back | X: Test | Y: Help";
    tvui_add_button(&ui, "Stop server", 's', 0);
    tvui_add_button(&ui, "Self-test", 't', 0);
    tvui_add_button(&ui, "Speed test", 'm', 0);
    tvui_add_button(&ui, "Logs", 'l', 0);
    tvui_add_button(&ui, "Quick help", 'h', 0);
    tvui_add_button(&ui, "Reboot", 'r', 1);
    tvui_add_button(&ui, "Power off", 'o', 1);

    for (;;) {
        network_poll();
        if (pending_action >= 0) {
            int act = pending_action;
            pending_action = -1;
            do_action(act);
        }
        uint64_t now = mftb();
        got_input = 0;
        int link_up = 0;
#ifdef LIBXENON_SERIAL_HOOKS
        link_up = usb_ok && usbserial_hook_ready();
#endif
#ifdef LIBXENON_BT_HOOKS
        if (usb_ok && usbbt_hook_ready()) link_up = 1;
#endif
        /* Poll USB at ~60 Hz (16 ms) for pads/HID; every pass when a USB link cable/BT adapter is active. */
        if (usb_ok && (link_up || tb_diff_msec(now, last_usb) >= 16)) {
            int input_due = tb_diff_msec(now, last_usb) >= 16;
            usb_do_poll();
#ifdef LIBXENON_SERIAL_HOOKS
            link_poll();
#endif
#ifdef LIBXENON_BT_HOOKS
            bt_poll();
#endif
            if (input_due) {
                last_usb = now;
                poll_pads();
#ifdef LIBXENON_HID_HOOKS
                poll_hid();
#endif
            }
        }
        if (got_input) last_input = now;
        if (!shadow || !shown) continue;
        /* Keep UI responsive at 30 Hz when the user is actively pressing buttons,
         * while still deferring background redraws during unattended PC bursts. */
        int user_active = got_input || (last_input && tb_diff_msec(now, last_input) < 1000);
        if (!user_active && conn_busy()) continue;
#ifdef LIBXENON_SERIAL_HOOKS
        if (link_up && lk.in_request) continue;
#endif
#ifdef LIBXENON_BT_HOOKS
        if (bta_ready() && bk.in_request) continue;
#endif
        /* 30 Hz during controller use, 1 Hz during active PC bursts (max oracle speed), 4 Hz otherwise. */
        unsigned gap = tb_diff_msec(now, last_input) < 1000 ? 33 :
                       (last_net_tb && tb_diff_msec(now, last_net_tb) < 2000) ? 1000 : 250;
        if (tb_diff_msec(now, last_draw) < gap) continue;
        update_panel();
        if (ui.dirty || log_changed || log_dirty) {
            log_changed = 0;
            log_dirty = 0;
            tvui_canvas_t c = {shadow_fill, NULL, scr_w, scr_h};
            tvui_draw(&ui, &c);
            present();
        }
        last_draw = mftb();
    }
    return 0;
}
