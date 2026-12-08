/* Xbox 360 PowerPC / VMX128 instruction oracle (libxenon, started from XeLL).
 *
 * Serves the same endpoints as the PS3 program's oracle part:
 *   GET  /             web page (oracle/page.html)
 *   GET  /api/status   console state                    (X-API-Key)
 *   GET  /ops          table hash and size              (X-API-Key)
 *   GET  /ops-list     every instruction with its formula (X-API-Key)
 *   POST /exec         one instruction, JSON            (X-API-Key)
 *   POST /exec-bin     up to 400 binary records         (X-API-Key)
 *   POST /sweep        millions of generated cases, one hash back (X-API-Key)
 * Only private (RFC 1918) addresses may connect. Nothing is written to the
 * console's storage, and no game code is ever run: only the compiled-in
 * instruction table (oracle/ops_table.py).
 *
 * The TV shows a control panel (oracle/tvui.c) driven by a gamepad, a USB
 * keyboard or a USB mouse. Gamepads work with any libxenon; keyboard and mouse
 * need the small libxenon patch the builder applies (LIBXENON_HID_HOOKS).
 *
 * Works on every Xbox 360 board (Xenon, Zephyr, Falcon, Jasper, Trinity,
 * Corona, Winchester): the oracle uses only the CPU, the network and libxenon's
 * video console, which handles the board differences itself. Input uses
 * libxenon's USB stack; if USB fails to start on a board, the oracle still
 * runs and the panel says so. The board and CPU revision are reported in
 * /api/status and /ops, so results can be compared across models. */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

#include <xenos/xenos.h>
#include <console/console.h>
#include <xenon_soc/xenon_power.h>
#include <network/network.h>
#include <ppc/timebase.h>
#include <lwip/tcp.h>
#include <lwip/def.h>
#include <xb360/xb360.h>
#include <xenon_smc/xenon_smc.h>
#include <usb/usbmain.h>
#include <input/input.h>

#include "build_config.h"
#include "oracle_common.h"
#include "tvui.h"
#include "link.h"
#include "btadapter.h"

#define MAX_CONN   4
#define REQ_CAP    (ORACLE_MAX_BATCH * ORACLE_REC_SIZE + 4096)
#define IDLE_POLLS 20 /* tcp_poll every ~0.5 s: about 10 s without progress */
/* After a whole reply is queued, wait up to this many polls (~0.5 s each) for the PC to close first, like the PS3
 * app since 2026-12-08: the side that closes first keeps the connection in TIME_WAIT. lwIP recycles its oldest
 * TIME_WAIT connection when it runs short, so this matters less here than on the PS3, but it keeps both consoles
 * the same, and a slot waiting like this is given to a new connection at once (on_accept). [console-oracles] */
#define CLOSE_WAIT_POLLS 1

typedef struct {
    int used;
    struct tcp_pcb *pcb;
    uint32_t peer;       /* remote IPv4, host order */
    size_t len;          /* request bytes received */
    int replying;
    int closing;         /* reply fully queued, waiting for the PC to close first */
    int polls;
    char hdr[384];
    size_t hdr_len, hdr_sent;
    size_t out_len, out_sent;
    uint8_t req[REQ_CAP + 1];
    uint8_t out[REQ_CAP];
} conn_t;

static conn_t conns[MAX_CONN];
#if defined(LIBXENON_SERIAL_HOOKS) || defined(LIBXENON_BT_HOOKS)
#define ORACLE_LINKS 1
/* USB link (oracle/link.h): requests that came over the PL2303 cable or a USB
 * Bluetooth adapter use this pseudo-connection, so they take exactly the
 * network's path and checks. */
static conn_t link_conn;
static link_t *link_cur; /* the link link_conn's request came from */
#endif
#ifdef LIBXENON_SERIAL_HOOKS
static link_t lk;
static uint8_t link_reply_buf[REQ_CAP + 512];
#endif
#ifdef LIBXENON_BT_HOOKS
static link_t bk; /* the same link over a USB Bluetooth adapter (oracle/btadapter.h) */
static uint8_t bt_req[REQ_CAP + 1];
static uint8_t bt_reply_buf[REQ_CAP + 512];
#endif
static struct tcp_pcb *listen_pcb; /* NULL while the server is stopped */
static unsigned req_count, blocked_count, oracle_count;
static char last_status[80] = "Ready.";

static char model_txt[64] = "Xbox 360";

static void detect_model(void) {
    static const char *names[] = {"Xenon", "Zephyr", "Falcon", "Jasper", "Trinity", "Corona", "Corona (Phison)",
                                  "Winchester", "Winchester (eMMC)"};
    int t = xenon_get_console_type();
    unsigned pvr = xenon_get_CPU_PVR();
    const char *n = (t >= 0 && t < (int)(sizeof(names) / sizeof(names[0]))) ? names[t] : "unknown board";
    snprintf(model_txt, sizeof(model_txt), "Xbox 360 %s (CPU PVR 0x%08x)", n, pvr);
}

const char *oracle_model(void) {
    return model_txt;
}

uint32_t oracle_now_ms(void) {
    return (uint32_t)(mftb() / (PPC_TIMEBASE_FREQ / 1000));
}

/* ------------------------------------------------------------ connections */

static void conn_free(conn_t *c) {
    c->used = 0;
    c->pcb = NULL;
}

/* Set when a callback had to abort its pcb; the callback must then return ERR_ABRT. */
static int aborted_in_cb;

static void conn_close(conn_t *c) {
    struct tcp_pcb *pcb = c->pcb;
    if (pcb) {
        tcp_arg(pcb, NULL);
        tcp_recv(pcb, NULL);
        tcp_sent(pcb, NULL);
        tcp_err(pcb, NULL);
        tcp_poll(pcb, NULL, 0);
        if (tcp_close(pcb) != ERR_OK) { tcp_abort(pcb); aborted_in_cb = 1; }
    }
    conn_free(c);
}

static void send_more(conn_t *c) {
    struct tcp_pcb *pcb = c->pcb;
    while (c->hdr_sent < c->hdr_len || c->out_sent < c->out_len) {
        u16_t room = tcp_sndbuf(pcb);
        if (room == 0) break;
        const void *p;
        size_t left;
        if (c->hdr_sent < c->hdr_len) { p = c->hdr + c->hdr_sent; left = c->hdr_len - c->hdr_sent; }
        else { p = c->out + c->out_sent; left = c->out_len - c->out_sent; }
        u16_t n = (u16_t)(left < room ? left : room);
        if (tcp_write(pcb, p, n, TCP_WRITE_FLAG_COPY) != ERR_OK) break;
        if (c->hdr_sent < c->hdr_len) c->hdr_sent += n; else c->out_sent += n;
    }
    tcp_output(pcb);
    if (c->hdr_sent == c->hdr_len && c->out_sent == c->out_len && !c->closing) {
        c->closing = 1; /* lwIP sends what is queued; we close (FIN) when the PC has, or at the poll after next */
        c->polls = 0;
    }
}

static void reply(conn_t *c, int status, const char *ctype, const void *body, size_t len) {
    const char *st = status == 200 ? "OK" : status == 204 ? "No Content" : status == 401 ? "Unauthorized" : status == 403 ? "Forbidden" :
                     status == 404 ? "Not Found" : status == 411 ? "Length Required" :
                     status == 413 ? "Payload Too Large" : status == 429 ? "Too Many Requests" : "Bad Request";
    if (len > sizeof(c->out)) len = 0;
    memcpy(c->out, body, len);
    c->out_len = len;
    c->out_sent = 0;
    int h = snprintf(c->hdr, sizeof(c->hdr),
        "HTTP/1.1 %d %s\r\nContent-Type: %s\r\nX-Content-Type-Options: nosniff\r\n"
        "X-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n"
        "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'\r\n"
        "Cache-Control: no-store\r\nContent-Length: %u\r\nConnection: close\r\n\r\n",
        status, st, ctype, (unsigned)len);
    c->hdr_len = h > 0 ? (size_t)h : 0;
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
        reply_json(c, 403, "{\"error\":\"Open the console by its IP address; requests from other sites are refused\"}");
        return;
    }
    oracle_reply_t page;
    if (oracle_page(head, &page)) {
        reply(c, 200, page.ctype, page.body, page.len);
        return;
    }
    if (strncmp(head, "GET /favicon.ico ", 17) == 0) { reply(c, 204, "text/plain", "", 0); return; }

    char key[72] = {0};
    get_header_value(head, "X-API-Key", key, sizeof(key));
    int auth = oracle_auth(c->peer, key, DEFAULT_API_KEY, oracle_now_ms());
    if (auth != ORACLE_AUTH_OK) {
        blocked_count++;
        if (auth == ORACLE_AUTH_LOCKED)
            reply_json(c, 429, "{\"error\":\"Too many wrong keys from this address; try again later\"}");
        else
            reply_json(c, 401, "{\"error\":\"Invalid or missing X-API-Key\"}");
        return;
    }
    req_count++;
    if (strncmp(head, "GET /api/status ", 16) == 0) {
        char s[768];
        char ipbuf[20];
        uint32_t ip = ntohl(netif.ip_addr.addr);
        snprintf(ipbuf, sizeof(ipbuf), "%u.%u.%u.%u", ip >> 24, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255);
        snprintf(s, sizeof(s),
            "{\"ip\":\"%s\",\"port\":%d,\"running\":%s,\"requests\":%u,\"blocked\":%u,\"oracle_calls\":%u,"
            "\"endian\":\"big\",\"arch\":\"Xenon PPU + VMX128\",\"model\":\"%s\",\"last_status\":\"%s\","
            "\"oracle\":{\"target\":\"%s\",\"hash\":\"%s\",\"ops\":%u,\"sweep_masks\":true}}",
            ipbuf, DEFAULT_PORT, listen_pcb ? "true" : "false", req_count, blocked_count, oracle_count, model_txt, last_status,
            oracle_target, oracle_table_hash, oracle_num_ops);
        reply_json(c, 200, s);
        return;
    }
    oracle_reply_t r;
    if (oracle_route(head, body, body_len, &r)) {
        oracle_count++;
        snprintf(last_status, sizeof(last_status), "%s -> %d (%u bytes)",
                 strncmp(head, "POST /exec-mem", 14) == 0 ? "exec-mem" :
                 strncmp(head, "POST /exec-bin", 14) == 0 ? "exec-bin" : strncmp(head, "POST /exec", 10) == 0 ? "exec" :
                 strncmp(head, "POST /sweep", 11) == 0 ? "sweep" : "ops",
                 r.status, (unsigned)r.len);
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
        if (c->len >= 8192) { reply_json(c, 413, "{\"error\":\"Headers too large\"}"); return 1; }
        return 0;
    }
    size_t hdr_len = (size_t)(hdr_end - (char *)c->req) + 4;
    *hdr_end = '\0'; /* headers become a C string for the lookups below */
    char te[16], cl_str[24];
    long cl = 0;
    if (get_header_value((char *)c->req, "Transfer-Encoding", te, sizeof(te))) {
        reply_json(c, 400, "{\"error\":\"chunked bodies are not supported\"}");
        return 1;
    }
    if (get_header_value((char *)c->req, "Content-Length", cl_str, sizeof(cl_str))) {
        char *endp = NULL;
        cl = strtol(cl_str, &endp, 10);
        if (endp == cl_str || *endp != '\0' || cl < 0) { reply_json(c, 400, "{\"error\":\"bad Content-Length\"}"); return 1; }
    } else if (strncmp((char *)c->req, "GET ", 4) != 0) {
        reply_json(c, 411, "{\"error\":\"Content-Length required\"}");
        return 1;
    }
    if (hdr_len + (size_t)cl > REQ_CAP) { reply_json(c, 413, "{\"error\":\"Request too large\"}"); return 1; }
    if (c->len < hdr_len + (size_t)cl) { *hdr_end = '\r'; return 0; } /* wait for the rest */
    uint8_t *body = c->req + hdr_len;
    body[cl] = '\0';
    handle_request(c, (char *)c->req, body, (size_t)cl);
    return 1;
}

static err_t on_recv(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err) {
    conn_t *c = (conn_t *)arg;
    (void)err;
    aborted_in_cb = 0;
    if (!c) { if (p) pbuf_free(p); return ERR_OK; }
    if (!p) { conn_close(c); return aborted_in_cb ? ERR_ABRT : ERR_OK; }
    c->polls = 0;
    if (c->replying) { tcp_recved(pcb, p->tot_len); pbuf_free(p); return ERR_OK; }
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
    (void)pcb; (void)len;
    aborted_in_cb = 0;
    if (c && c->replying) { c->polls = 0; send_more(c); }
    return aborted_in_cb ? ERR_ABRT : ERR_OK;
}

static void on_err(void *arg, err_t err) {
    (void)err;
    if (arg) conn_free((conn_t *)arg); /* lwIP has already freed the pcb */
}

static err_t on_poll(void *arg, struct tcp_pcb *pcb) {
    conn_t *c = (conn_t *)arg;
    if (!c) { tcp_abort(pcb); return ERR_ABRT; }
    if (c->closing) {
        if (++c->polls > CLOSE_WAIT_POLLS) {
            aborted_in_cb = 0;
            conn_close(c); /* the PC kept its side open: close anyway, as before */
            return aborted_in_cb ? ERR_ABRT : ERR_OK;
        }
        return ERR_OK;
    }
    if (c->replying) {
        /* A reply that couldn't be queued (no buffer memory, nothing in flight to trigger on_sent)
         * is retried here, every half second. */
        aborted_in_cb = 0;
        send_more(c);
        if (aborted_in_cb) return ERR_ABRT;
        if (c->closing) return ERR_OK; /* everything queued; now waiting for the PC to close */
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
    tcp_accepted(listen_pcb);
    uint32_t peer = ntohl(pcb->remote_ip.addr);
    conn_t *c = NULL;
    int ok = oracle_peer_allowed(peer, ntohl(netif.ip_addr.addr), ntohl(netif.netmask.addr));
    for (int i = 0; i < MAX_CONN; i++) if (!conns[i].used) { c = &conns[i]; break; }
    if (ok && !c) {
        /* Every slot busy: take one that only waits for its PC to close (its reply is already queued). */
        for (int i = 0; i < MAX_CONN; i++)
            if (conns[i].used && conns[i].closing) {
                conn_close(&conns[i]); /* closes that other connection; this callback's pcb is untouched */
                aborted_in_cb = 0;
                c = &conns[i];
                break;
            }
    }
    if (!ok || !c) {
        if (!ok) blocked_count++;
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
    if (!pcb) { snprintf(server_msg, sizeof(server_msg), "out of memory"); return 0; }
    if (tcp_bind(pcb, IP_ADDR_ANY, DEFAULT_PORT) != ERR_OK) {
        tcp_close(pcb);
        snprintf(server_msg, sizeof(server_msg), "could not use port %d", DEFAULT_PORT);
        return 0;
    }
    struct tcp_pcb *l = tcp_listen(pcb);
    if (!l) { tcp_close(pcb); snprintf(server_msg, sizeof(server_msg), "listen failed"); return 0; }
    listen_pcb = l;
    tcp_accept(listen_pcb, on_accept);
    server_msg[0] = '\0';
    return 1;
}

static void stop_server(void) {
    /* Connections already open finish normally; new ones are refused. */
    if (listen_pcb) { tcp_close(listen_pcb); listen_pcb = NULL; }
}

/* ------------------------------------------------------------------ screen */

/* The panel is drawn into `shadow`; only pixels that changed since the last
 * frame are written to the (tiled) framebuffer, so nothing flickers. */
static uint32_t *shadow, *shown;
static int scr_w, scr_h;

static void shadow_fill(void *ctx, int x, int y, int w, int h, uint32_t rgb) {
    (void)ctx;
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > scr_w) w = scr_w - x;
    if (y + h > scr_h) h = scr_h - y;
    if (w <= 0 || h <= 0) return;
    for (int j = y; j < y + h; j++) {
        uint32_t *row = shadow + (size_t)j * scr_w + x;
        for (int i = 0; i < w; i++) row[i] = rgb;
    }
}

static void present(void) {
    for (int y = 0; y < scr_h; y++) {
        uint32_t *a = shadow + (size_t)y * scr_w, *b = shown + (size_t)y * scr_w;
        for (int x = 0; x < scr_w; x++)
            if (a[x] != b[x]) {
                b[x] = a[x];
                console_pset(x, y, (a[x] >> 16) & 255, (a[x] >> 8) & 255, a[x] & 255);
            }
    }
}

/* After start-up, libxenon's own messages (USB, network) go to one panel line
 * instead of scrolling over it. */
extern void (*stdout_hook)(const char *buf, int len);
static char log_line[TVUI_LINE_LEN] = "", log_build[TVUI_LINE_LEN];
static size_t log_len;
static volatile int log_changed;

static void panel_stdout(const char *buf, int len) {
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
/* Bytes from the cable arrive in libxenon's USB polling (this thread); kept here until the main loop reads them. */
#define RX_RING 16384
static uint8_t rx_ring[RX_RING];
static volatile unsigned rx_head, rx_tail, rx_dropped;

static void on_serial_rx(const uint8_t *data, int len) {
    for (int i = 0; i < len; i++) {
        if (rx_head - rx_tail >= RX_RING) { rx_dropped++; return; } /* the link resends what is lost */
        rx_ring[rx_head++ % RX_RING] = data[i];
    }
}

static int serial_write(const uint8_t *p, size_t n) {
    return usbserial_hook_write(p, (int)n) == (int)n ? 0 : -1;
}
#endif

#ifdef ORACLE_LINKS
/* Answers every whole request in these bytes from one link (cable or Bluetooth adapter). */
static void serve_link(link_t *l, const uint8_t *buf, size_t n) {
    if (!listen_pcb) return; /* "Stop server" stops the links too: requests are dropped unanswered */
    size_t off = 0;
    while (off < n) {
        size_t used = 0;
        int ready = link_feed(l, buf + off, n - off, &used);
        off += used;
        if (!ready) continue;
        conn_t *c = &link_conn;
        if (l->req != c->req) memcpy(c->req, l->req, l->req_len + 1);
        link_cur = l;
        c->used = 1;
        c->pcb = NULL;
        c->peer = 0;          /* not a network address; the key is still required */
        c->len = l->req_len;
        c->replying = 0;
        c->hdr_len = c->hdr_sent = c->out_len = c->out_sent = 0;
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
/* The Bluetooth adapter link: libxenon's driver hands over the adapter's bytes during
 * usb_do_poll (this thread); oracle/btadapter.c does the rest. */
static int bt_started;
static char bt_pin[8];

static void on_bt_event(const uint8_t *data, int len) { if (len > 0) bta_rx_event_bytes(data, (size_t)len); }
static void on_bt_acl(const uint8_t *data, int len) { if (len > 0) bta_rx_acl_bytes(data, (size_t)len); }
static int bt_send_cmd(const uint8_t *p, size_t n) { return usbbt_hook_cmd(p, (int)n); }
static int bt_send_acl(const uint8_t *p, size_t n) { return usbbt_hook_acl(p, (int)n); }
static void bt_wait(void) { usb_do_poll(); }

static const bta_hw_t bt_hw = {bt_send_cmd, bt_send_acl, bt_wait, oracle_now_ms};

static void bt_poll(void) {
    int present = usbbt_hook_ready();
    if (present && !bt_started) {
        bt_started = 1;
        bta_start(&bt_hw, "Xbox 360 oracle", bt_pin);
    } else if (!present && bt_started) {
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
static int usb_ok, got_input;
static char test_msg[TVUI_LINE_LEN];
static uint32_t test_color;
enum { B_SERVER, B_SELFTEST, B_SPEED, B_REBOOT, B_POWER };

static void update_panel(void) {
    uint32_t ip = ntohl(netif.ip_addr.addr);
    int i = 0;
    if (ip)
        tvui_set_line(&ui, i++, TVUI_CYAN, "Open on your PC : http://%u.%u.%u.%u:%d/", ip >> 24, (ip >> 16) & 255,
                      (ip >> 8) & 255, ip & 255, DEFAULT_PORT);
    else
        tvui_set_line(&ui, i++, TVUI_YELLOW, "Open on your PC : no address yet (DHCP) - check the network cable");
    tvui_set_line(&ui, i++, listen_pcb ? TVUI_GREEN : TVUI_RED, "Server         : %s%s%s",
                  listen_pcb ? "running (your subnet only, key required)" : "stopped",
                  server_msg[0] ? " - " : "", server_msg);
    /* The key is never put on the TV, not even in part: the screen may be filmed or streamed. */
    tvui_set_line(&ui, i++, TVUI_TEXT, "Key            : built into the app, never shown on screen");
    tvui_set_line(&ui, i++, TVUI_TEXT, "Console        : %s", model_txt);
    tvui_set_line(&ui, i++, TVUI_TEXT, "Instructions   : %u (table %.12s)", oracle_num_ops, oracle_table_hash);
    tvui_set_line(&ui, i++, TVUI_TEXT, "Requests       : %u   instructions run: %u   refused: %u", req_count, oracle_count, blocked_count);
    tvui_set_line(&ui, i++, TVUI_MUTED, "Last           : %s", last_status);
#ifdef LIBXENON_SERIAL_HOOKS
    if (usbserial_hook_ready())
        tvui_set_line(&ui, i++, TVUI_GREEN, "USB link       : PL2303 cable connected, %u requests", lk.requests);
    else
        tvui_set_line(&ui, i++, TVUI_MUTED, "USB link       : no PL2303 cable (optional; see the README)");
#endif
#ifdef LIBXENON_BT_HOOKS
    if (bta_ready())
        tvui_set_line(&ui, i++, TVUI_GREEN, "BT adapter     : %s, %u requests", bta_status(), bk.requests);
    else
        tvui_set_line(&ui, i++, bta_state() == 0 ? TVUI_MUTED : TVUI_YELLOW, "BT adapter     : %s", bta_status());
#endif
    tvui_set_line(&ui, i++, TVUI_MUTED, "System         : %s", log_line[0] ? log_line : "-");
    ui.nlines = i;
    tvui_set_label(&ui, B_SERVER, listen_pcb ? "Stop server" : "Start server");
    if (test_msg[0]) tvui_set_note(&ui, test_color, "%s", test_msg);
    else if (!usb_ok) tvui_set_note(&ui, TVUI_YELLOW, "USB did not start: no pad, keyboard or mouse. The web page still works.");
}

static void do_action(int id) {
    switch (id) {
    case B_SERVER: if (listen_pcb) stop_server(); else start_server(); break;
    case B_SELFTEST: test_color = oracle_selftest(test_msg, sizeof(test_msg)) ? TVUI_GREEN : TVUI_RED; break;
    case B_SPEED: oracle_speedtest(test_msg, sizeof(test_msg)); test_color = TVUI_CYAN; break;
    case B_REBOOT: xenon_smc_power_reboot(); break;
    case B_POWER: xenon_smc_power_shutdown(); break;
    default: break;
    }
}

static void key_event(int key) {
    if (key) { got_input = 1; do_action(tvui_key(&ui, key)); }
}

/* Gamepads: D-pad moves, A presses, B cancels, LB/RB too. */
static void poll_pads(void) {
    static uint32_t old_btn[4];
    for (int p = 0; p < 4; p++) {
        struct controller_data_s c;
        if (get_controller_data(&c, p)) tvui_seen(&ui, TVUI_DEV_PAD);
        uint32_t btn = (uint32_t)!!c.left | (uint32_t)!!c.right << 1 | (uint32_t)!!c.up << 2 | (uint32_t)!!c.down << 3 |
                       (uint32_t)!!c.a << 4 | (uint32_t)!!c.b << 5 | (uint32_t)!!c.lb << 6 | (uint32_t)!!c.rb << 7;
        uint32_t pressed = btn & ~old_btn[p];
        old_btn[p] = btn;
        static const int map[] = {TVUI_KEY_LEFT, TVUI_KEY_RIGHT, TVUI_KEY_UP, TVUI_KEY_DOWN,
                                  TVUI_KEY_ENTER, TVUI_KEY_ESC, TVUI_KEY_LEFT, TVUI_KEY_RIGHT};
        for (int k = 0; k < 8; k++) if (pressed & (1u << k)) key_event(map[k]);
    }
}

#ifdef LIBXENON_HID_HOOKS
/* Called from libxenon's USB polling (usb_do_poll), on this thread: queue only. */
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

int main(void) {
    xenos_init(VIDEO_MODE_AUTO);
    console_init();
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

    unsigned cols = 0, rows = 0;
    console_get_dimensions(&cols, &rows);
    scr_w = (int)cols * 8;
    scr_h = (int)rows * 16;
    shadow = malloc((size_t)scr_w * scr_h * 4);
    shown = malloc((size_t)scr_w * scr_h * 4);
    if (shadow && shown) {
        memset(shown, 0xFF, (size_t)scr_w * scr_h * 4); /* first frame draws everything */
        stdout_hook = panel_stdout;
    } else {
        printf(" ! Not enough memory for the panel; the web page still works.\n");
    }

    tvui_init(&ui, "Xbox 360 instruction oracle");
    ui.help = "Move: D-pad/arrows   Press: A/Enter   Cancel: B/Esc";
    tvui_add_button(&ui, "Stop server", 's', 0);
    tvui_add_button(&ui, "Self-test", 't', 0);
    tvui_add_button(&ui, "Speed test", 'm', 0);
    tvui_add_button(&ui, "Reboot", 'r', 1);
    tvui_add_button(&ui, "Power off", 'o', 1);

    uint64_t last_draw = 0, last_input = 0, last_usb = 0;
    for (;;) {
        network_poll();
        uint64_t now = mftb();
        got_input = 0;
        int link_up = 0;
#ifdef LIBXENON_SERIAL_HOOKS
        link_up = usb_ok && usbserial_hook_ready();
#endif
#ifdef LIBXENON_BT_HOOKS
        if (usb_ok && usbbt_hook_ready()) link_up = 1; /* its data arrives during USB polling too */
#endif
        /* USB at ~125 Hz for input; every pass while a USB link cable is attached (its data arrives this way). */
        if (usb_ok && (link_up || tb_diff_msec(now, last_usb) >= 8)) {
            int input_due = tb_diff_msec(now, last_usb) >= 8;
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
#ifdef LIBXENON_SERIAL_HOOKS
        /* While a request is arriving over the USB link, keep polling USB instead of drawing:
         * a full redraw takes long enough for the adapter's small buffer to overflow. */
        if (link_up && lk.in_request) continue;
#endif
#ifdef LIBXENON_BT_HOOKS
        if (bta_ready() && bk.in_request) continue;
#endif
        /* Redraw at most 30 times a second for about a second after input, otherwise 5 times. */
        unsigned gap = tb_diff_msec(now, last_input) < 1000 ? 33 : 200;
        if (tb_diff_msec(now, last_draw) < gap) continue;
        update_panel();
        if (ui.dirty || log_changed) {
            log_changed = 0;
            update_panel();
            tvui_canvas_t c = {shadow_fill, NULL, scr_w, scr_h};
            tvui_draw(&ui, &c);
            present();
        }
        last_draw = mftb();
    }
    return 0;
}
