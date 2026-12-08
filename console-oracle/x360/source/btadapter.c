/* Bluetooth adapter link: a small answering-only Bluetooth host. See btadapter.h.
 *
 * Layers, bottom up:
 *   HCI     commands to the adapter, events and ACL data from it (USB transport:
 *           commands on the control endpoint, events on interrupt IN, ACL on bulk).
 *   L2CAP   basic mode, one channel: the PC's connection to PSM 3 (RFCOMM).
 *   RFCOMM  the multiplexer on DLCI 0 and one data channel, with credit-based
 *           flow control when the PC asks for it (every PC stack does).
 * Everything runs on the main loop; the USB side only queues bytes (rings below).
 * All multi-byte HCI and L2CAP fields are little-endian. */
#include "btadapter.h"

#include <string.h>
#include <stdio.h>

enum { BTA_ST_OFF, BTA_ST_INIT, BTA_ST_READY, BTA_ST_FAILED };

/* ------------------------------------------------------------------ rings */

typedef struct {
    uint8_t *buf;
    uint32_t size;               /* a power of two */
    volatile uint32_t head, tail;
    volatile uint32_t dropped;
} ring_t;

static uint8_t ev_mem[4096], acl_mem[32768], app_mem[32768];
static ring_t ev_ring = {ev_mem, sizeof(ev_mem), 0, 0, 0};
static ring_t acl_ring = {acl_mem, sizeof(acl_mem), 0, 0, 0};
static ring_t app_ring = {app_mem, sizeof(app_mem), 0, 0, 0};

static void ring_clear(ring_t *r) { r->head = r->tail = 0; r->dropped = 0; }
static uint32_t ring_used(const ring_t *r) { return r->head - r->tail; }

static void ring_push(ring_t *r, const uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if (r->head - r->tail >= r->size) { r->dropped++; return; }
        r->buf[r->head & (r->size - 1)] = p[i];
        __sync_synchronize();
        r->head++;
    }
}

static int ring_get(ring_t *r, uint8_t *b) {
    if (r->tail == r->head) return 0;
    __sync_synchronize();
    *b = r->buf[r->tail & (r->size - 1)];
    r->tail++;
    return 1;
}

/* ------------------------------------------------------------------ state */

#define L2_OUR_MTU     1024      /* the largest L2CAP payload we take */
#define RFC_MAX_N1     1000      /* the largest RFCOMM frame payload we take */
#define RFC_RX_CREDITS 7         /* frames the PC may send before we hand out more */
#define ACL_MAX_IN     1024
#define OUR_CID        0x0040
#define NO_HANDLE      0xFFFF

static const bta_hw_t *hw;
static int state = BTA_ST_OFF;
static volatile int unplug_pending;
static char dev_name[64] = "Console oracle";
static char pin_code[17] = "0000";
static char status_line[96] = "no USB Bluetooth adapter (optional; see the README)";
static uint8_t own_addr[6];

/* HCI commands: one queue, sent as the adapter allows (Num_HCI_Command_Packets). */
#define CMDQ 8
static uint8_t cmdq[CMDQ][3 + 248];
static size_t cmdq_len[CMDQ];
static unsigned cmdq_head, cmdq_tail;
static int cmd_credits;

/* Start-up: one command at a time, each waits for its Command Complete. */
static int init_step, init_tries;
static uint16_t init_waiting;
static uint32_t init_sent_ms;

/* The adapter's ACL buffers (Read_Buffer_Size) and how many are free. */
static uint16_t acl_mtu = 27;
static int acl_total = 1, acl_free = 1;

/* The PC's connection. */
static uint16_t conn = NO_HANDLE;
static uint8_t peer[6];

/* L2CAP: the one RFCOMM channel. */
static int l2_open;             /* the channel exists (connection accepted) */
static int l2_in_ok, l2_out_ok; /* their configuration accepted, ours accepted */
static uint16_t l2_their_cid;
static uint16_t l2_remote_mtu = 672;
static uint8_t l2_sig_id = 1;
static int l2_out_retry;

/* RFCOMM */
static int rfc_mux;             /* DLCI 0 open */
static int rfc_open;            /* the data channel is open */
static uint8_t rfc_dlci;
static int rfc_pn;              /* parameters negotiated for the coming data channel */
static uint8_t rfc_pn_dlci;
static int rfc_cfc;             /* credit-based flow control */
static uint16_t rfc_n1 = 127;
static int rfc_tx_credits;      /* frames we may still send */
static int rfc_rx_credits;      /* frames the PC may still send */
static int rfc_paused;          /* FCoff, or MSC flow control without credits */
static int rfc_msc_sent;

/* Receive-side parsers (the USB endpoints give a byte stream). */
static uint8_t ev_acc[2 + 255];
static size_t ev_have;
static uint8_t acl_acc[4 + ACL_MAX_IN];
static size_t acl_have;
static uint32_t acl_skip;
static uint8_t l2_acc[4 + L2_OUR_MTU];
static size_t l2_have, l2_need;
static int l2_collecting;

static uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static void wr16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }

static void addr_text(char *out, size_t cap, const uint8_t *a) {
    /* BD_ADDR is sent least significant byte first; people write it the other way round. */
    snprintf(out, cap, "%02X:%02X:%02X:%02X:%02X:%02X", a[5], a[4], a[3], a[2], a[1], a[0]);
}

static void set_ready_status(void) {
    char a[20];
    addr_text(a, sizeof(a), own_addr);
    snprintf(status_line, sizeof(status_line), "ready at %s (PIN %s), waiting for the PC", a, pin_code);
}

/* ------------------------------------------------------------------- HCI */

static void cmd_flush(void) {
    while (cmd_credits > 0 && cmdq_tail != cmdq_head) {
        unsigned i = cmdq_tail % CMDQ;
        if (hw->send_cmd(cmdq[i], cmdq_len[i]) != 0) {
            state = BTA_ST_FAILED;
            snprintf(status_line, sizeof(status_line), "Bluetooth adapter stopped answering; replug it");
            return;
        }
        cmdq_tail++;
        cmd_credits--;
    }
}

static void cmd(uint16_t opcode, const uint8_t *params, uint8_t plen) {
    if (cmdq_head - cmdq_tail >= CMDQ || plen > 248) return;
    unsigned i = cmdq_head % CMDQ;
    wr16(cmdq[i], opcode);
    cmdq[i][2] = plen;
    if (plen) memcpy(cmdq[i] + 3, params, plen);
    cmdq_len[i] = 3u + plen;
    cmdq_head++;
    cmd_flush();
}

#define OP_RESET            0x0C03
#define OP_READ_BUFFER_SIZE 0x1005
#define OP_READ_BD_ADDR     0x1009
#define OP_WRITE_LOCAL_NAME 0x0C13
#define OP_WRITE_COD        0x0C24
#define OP_WRITE_SCAN       0x0C1A
#define OP_ACCEPT_CONN      0x0409
#define OP_REJECT_CONN      0x040A
#define OP_LINK_KEY_REPLY   0x040B
#define OP_LINK_KEY_NEG     0x040C
#define OP_PIN_REPLY        0x040D

static const uint16_t init_ops[] = {
    OP_RESET, OP_READ_BUFFER_SIZE, OP_READ_BD_ADDR, OP_WRITE_LOCAL_NAME, OP_WRITE_COD, OP_WRITE_SCAN,
};
#define INIT_STEPS (int)(sizeof(init_ops) / sizeof(init_ops[0]))

static void init_send(void) {
    uint16_t op = init_ops[init_step];
    uint8_t p[248];
    uint8_t n = 0;
    memset(p, 0, sizeof(p));
    if (op == OP_WRITE_LOCAL_NAME) {
        memcpy(p, dev_name, strlen(dev_name));  /* zero-padded to 248 bytes */
        n = 248;
    } else if (op == OP_WRITE_COD) {
        p[0] = 0x00; p[1] = 0x01; p[2] = 0x00;  /* major class: computer */
        n = 3;
    } else if (op == OP_WRITE_SCAN) {
        p[0] = 0x03;                            /* visible and connectable */
        n = 1;
    }
    init_waiting = op;
    init_sent_ms = hw->now_ms();
    if (op == OP_RESET) cmd_credits = 1;        /* a reset is always allowed */
    cmd(op, p, n);
}

/* Link keys from pairing, kept while the program runs (the PC may ask for one again). */
#define KEYS 4
static uint8_t key_addr[KEYS][6], key_val[KEYS][16];
static int key_used[KEYS];
static unsigned key_next;

static void rfc_reset(void);
static void l2_reset(void);

static void on_command_done(uint16_t op, const uint8_t *ret, size_t n) {
    if (state != BTA_ST_INIT || op != init_waiting) return;
    uint8_t status = n ? ret[0] : 0xFF;
    if (op == OP_RESET && status != 0) return;  /* the timeout tries again */
    if (op == OP_READ_BUFFER_SIZE && status == 0 && n >= 8) {
        uint16_t len = rd16(ret + 1), num = rd16(ret + 4);
        acl_mtu = len > ACL_MAX_IN ? ACL_MAX_IN : (len ? len : 27);
        acl_total = acl_free = num ? (num > 64 ? 64 : num) : 1;
    }
    if (op == OP_READ_BD_ADDR && status == 0 && n >= 7) memcpy(own_addr, ret + 1, 6);
    init_tries = 0;
    if (++init_step < INIT_STEPS) {
        init_send();
    } else {
        init_waiting = 0;
        state = BTA_ST_READY;
        set_ready_status();
    }
}

static void on_event(uint8_t code, const uint8_t *p, size_t n) {
    switch (code) {
    case 0x0E: /* Command Complete */
        if (n >= 3) {
            cmd_credits = p[0];
            on_command_done(rd16(p + 1), p + 3, n - 3);
        }
        break;
    case 0x0F: /* Command Status */
        if (n >= 4) cmd_credits = p[1];
        break;
    case 0x04: /* Connection Request: addr(6) class(3) link type(1) */
        if (n >= 10) {
            uint8_t r[7];
            memcpy(r, p, 6);
            if (p[9] == 0x01 && conn == NO_HANDLE && state == BTA_ST_READY) {
                r[6] = 0x01;                     /* stay the follower: the PC leads */
                cmd(OP_ACCEPT_CONN, r, 7);
            } else {
                r[6] = 0x0D;                     /* limited resources: one PC at a time, no audio */
                cmd(OP_REJECT_CONN, r, 7);
            }
        }
        break;
    case 0x03: /* Connection Complete: status handle(2) addr(6) type enc */
        if (n >= 11 && p[0] == 0 && p[9] == 0x01) {
            conn = rd16(p + 1) & 0x0FFF;
            memcpy(peer, p + 3, 6);
            acl_free = acl_total;
            char a[20];
            addr_text(a, sizeof(a), peer);
            snprintf(status_line, sizeof(status_line), "PC %s connected, opening the serial channel", a);
        }
        break;
    case 0x05: /* Disconnection Complete: status handle(2) reason */
        if (n >= 4 && p[0] == 0 && (rd16(p + 1) & 0x0FFF) == conn) {
            conn = NO_HANDLE;
            acl_free = acl_total;
            l2_reset();
            rfc_reset();
            if (state == BTA_ST_READY) set_ready_status();
        }
        break;
    case 0x13: /* Number Of Completed Packets: count, then (handle(2), packets(2)) pairs */
        if (n >= 1) {
            for (unsigned i = 0; i < p[0] && 1 + 4 * i + 4 <= n; i++) {
                acl_free += rd16(p + 1 + 4 * i + 2);
                if (acl_free > acl_total) acl_free = acl_total;
            }
        }
        break;
    case 0x16: /* PIN Code Request: addr(6) */
        if (n >= 6) {
            uint8_t r[6 + 1 + 16];
            memset(r, 0, sizeof(r));
            memcpy(r, p, 6);
            r[6] = (uint8_t)strlen(pin_code);
            memcpy(r + 7, pin_code, r[6]);
            cmd(OP_PIN_REPLY, r, sizeof(r));
        }
        break;
    case 0x17: /* Link Key Request: addr(6) */
        if (n >= 6) {
            for (int k = 0; k < KEYS; k++) {
                if (key_used[k] && memcmp(key_addr[k], p, 6) == 0) {
                    uint8_t r[22];
                    memcpy(r, p, 6);
                    memcpy(r + 6, key_val[k], 16);
                    cmd(OP_LINK_KEY_REPLY, r, sizeof(r));
                    return;
                }
            }
            cmd(OP_LINK_KEY_NEG, p, 6);
        }
        break;
    case 0x18: /* Link Key Notification: addr(6) key(16) type */
        if (n >= 22) {
            int k = -1;
            for (int i = 0; i < KEYS; i++) if (key_used[i] && memcmp(key_addr[i], p, 6) == 0) k = i;
            if (k < 0) k = (int)(key_next++ % KEYS);
            memcpy(key_addr[k], p, 6);
            memcpy(key_val[k], p + 6, 16);
            key_used[k] = 1;
        }
        break;
    case 0x10: /* Hardware Error: start again */
        if (hw) bta_start(hw, dev_name, pin_code);
        break;
    default:
        break;
    }
}

/* ------------------------------------------------------------------- ACL */

static int wait_acl_buffer(void);

/* Sends one L2CAP frame, split into ACL packets as large as the adapter takes. */
static int l2_send(uint16_t cid, const uint8_t *a, size_t an, const uint8_t *b, size_t bn) {
    if (conn == NO_HANDLE) return -1;
    size_t total = an + bn;
    uint8_t pkt[4 + ACL_MAX_IN];
    uint8_t hdr[4];
    wr16(hdr, (uint16_t)total);
    wr16(hdr + 2, cid);
    size_t pos = 0, all = 4 + total;  /* bytes of (header, a, b) sent so far */
    int first = 1;
    while (pos < all) {
        if (wait_acl_buffer() != 0) return -1;
        size_t k = all - pos;
        if (k > acl_mtu) k = acl_mtu;
        for (size_t i = 0; i < k; i++) {
            size_t at = pos + i;
            pkt[4 + i] = at < 4 ? hdr[at] : at < 4 + an ? a[at - 4] : b[at - 4 - an];
        }
        /* PB flag: 10 = first part of a flushable packet, 01 = a continuation. */
        wr16(pkt, (uint16_t)(conn | ((first ? 0x2 : 0x1) << 12)));
        wr16(pkt + 2, (uint16_t)k);
        if (hw->send_acl(pkt, 4 + k) != 0) return -1;
        acl_free--;
        pos += k;
        first = 0;
    }
    return 0;
}

/* ----------------------------------------------------------------- RFCOMM */

/* TS 07.10 frame check: CRC-8 (polynomial x^8+x^2+x+1, bit-reversed), sent as its complement. */
static uint8_t rfc_fcs(const uint8_t *p, size_t n) {
    uint8_t crc = 0xFF;
    for (size_t i = 0; i < n; i++) {
        crc ^= p[i];
        for (int b = 0; b < 8; b++) crc = (crc & 1) ? (uint8_t)((crc >> 1) ^ 0xE0) : (uint8_t)(crc >> 1);
    }
    return (uint8_t)(0xFF - crc);
}

#define RFC_SABM 0x2F
#define RFC_UA   0x63
#define RFC_DM   0x0F
#define RFC_DISC 0x43
#define RFC_UIH  0xEF
#define RFC_PF   0x10

#define MUX_PN   0x80
#define MUX_TEST 0x20
#define MUX_FCON 0xA0
#define MUX_FCOFF 0x60
#define MUX_MSC  0xE0
#define MUX_NSC  0x10
#define MUX_RPN  0x90
#define MUX_RLS  0x50

/* The PC opened the multiplexer, so it is the initiator: our commands carry C/R 0,
 * our responses C/R 1 (TS 07.10 clause 5.2.1, item 2). Data (UIH) frames count as commands. */
static int rfc_frame(uint8_t dlci, uint8_t ctrl, int response, int credits, const uint8_t *data, size_t len) {
    uint8_t f[6];  /* address, control, length (1-2), credits */
    size_t h = 0;
    f[h++] = (uint8_t)((dlci << 2) | (response ? 0x02 : 0x00) | 0x01);
    f[h++] = ctrl;
    if (len <= 127) {
        f[h++] = (uint8_t)((len << 1) | 1);
    } else {
        f[h++] = (uint8_t)((len & 0x7F) << 1);
        f[h++] = (uint8_t)(len >> 7);
    }
    /* The check covers address and control for UIH, and the length too for the others. */
    uint8_t fcs = rfc_fcs(f, (ctrl & ~RFC_PF) == RFC_UIH ? 2 : h);
    if (credits >= 0) f[h++] = (uint8_t)credits;
    /* header, data and the check go out as one L2CAP frame */
    uint8_t buf[6 + RFC_MAX_N1 + 1];
    if (h + len + 1 > sizeof(buf)) return -1;
    memcpy(buf, f, h);
    if (len) memcpy(buf + h, data, len);
    buf[h + len] = fcs;
    return l2_send(l2_their_cid, buf, h + len + 1, NULL, 0);
}

static void mux_send(uint8_t type, int command, const uint8_t *v, size_t vn) {
    uint8_t m[2 + 16];
    if (vn > 16) return;
    m[0] = (uint8_t)(type | (command ? 0x02 : 0x00) | 0x01);
    m[1] = (uint8_t)((vn << 1) | 1);
    memcpy(m + 2, v, vn);
    rfc_frame(0, RFC_UIH, 0, -1, m, 2 + vn);
}

static void rfc_send_msc(void) {
    uint8_t v[2] = {(uint8_t)((rfc_dlci << 2) | 0x02 | 0x01), 0x8D}; /* DV, RTR, RTC on; EA */
    mux_send(MUX_MSC, 1, v, 2);
    rfc_msc_sent = 1;
}

static void rfc_reset(void) {
    rfc_mux = rfc_open = 0;
    rfc_pn = 0;
    rfc_cfc = 0;
    rfc_n1 = 127;
    rfc_tx_credits = rfc_rx_credits = 0;
    rfc_paused = 0;
    rfc_msc_sent = 0;
}

static uint16_t rfc_n1_limit(void) {
    uint16_t lim = RFC_MAX_N1;
    if (l2_remote_mtu >= 6 && (uint16_t)(l2_remote_mtu - 6) < lim) lim = (uint16_t)(l2_remote_mtu - 6);
    return lim;
}

static void mux_rx(const uint8_t *p, size_t n) {
    while (n >= 2) {
        uint8_t t = p[0];
        size_t vn, h;
        if (p[1] & 1) { vn = p[1] >> 1; h = 2; }
        else { if (n < 3) return; vn = (size_t)(p[1] >> 1) | ((size_t)p[2] << 7); h = 3; }
        if (h + vn > n) return;
        const uint8_t *v = p + h;
        uint8_t type = t & 0xFC;
        int command = (t & 0x02) != 0;
        if (command) {
            if (type == MUX_PN && vn >= 8) {
                uint8_t r[8];
                uint16_t want = rd16(v + 4), lim = rfc_n1_limit();
                rfc_pn = 1;
                rfc_pn_dlci = v[0] & 0x3F;
                rfc_n1 = want && want < lim ? want : lim;
                rfc_cfc = (v[1] >> 4) == 0xF;
                rfc_tx_credits = rfc_cfc ? (v[7] & 0x07) : 0;
                rfc_rx_credits = rfc_cfc ? RFC_RX_CREDITS : 0;
                r[0] = v[0] & 0x3F;
                r[1] = rfc_cfc ? 0xE0 : 0x00;
                r[2] = v[2];
                r[3] = 0;
                wr16(r + 4, rfc_n1);
                r[6] = 0;
                r[7] = rfc_cfc ? RFC_RX_CREDITS : 0;
                mux_send(MUX_PN, 0, r, 8);
            } else if (type == MUX_MSC && vn >= 2) {
                mux_send(MUX_MSC, 0, v, vn);
                if (!rfc_cfc) rfc_paused = (v[1] & 0x02) != 0;
                if (rfc_open && !rfc_msc_sent) rfc_send_msc();
            } else if (type == MUX_RPN) {
                if (vn >= 8) {
                    mux_send(MUX_RPN, 0, v, 8);
                } else {
                    /* a query: 115200 baud, 8 data bits, no parity, 1 stop bit, no flow control */
                    uint8_t r[8] = {vn ? v[0] : 0, 0x07, 0x03, 0x00, 0x11, 0x13, 0xFF, 0x3F};
                    mux_send(MUX_RPN, 0, r, 8);
                }
            } else if (type == MUX_RLS || type == MUX_TEST) {
                mux_send(type, 0, v, vn > 16 ? 16 : vn);
            } else if (type == MUX_FCON || type == MUX_FCOFF) {
                rfc_paused = type == MUX_FCOFF;
                mux_send(type, 0, NULL, 0);
            } else {
                uint8_t r[1] = {t};
                mux_send(MUX_NSC, 0, r, 1);
            }
        }
        p += h + vn;
        n -= h + vn;
    }
}

static void rfc_rx(const uint8_t *p, size_t n) {
    if (n < 4) return;
    uint8_t addr = p[0], ctrl = p[1];
    uint8_t dlci = addr >> 2, kind = ctrl & (uint8_t)~RFC_PF;
    int pf = (ctrl & RFC_PF) != 0;
    size_t len, h;
    if (p[2] & 1) { len = p[2] >> 1; h = 3; }
    else { len = (size_t)(p[2] >> 1) | ((size_t)p[3] << 7); h = 4; }
    size_t fcs_span = kind == RFC_UIH ? 2 : h;
    int credits = 0;
    if (kind == RFC_UIH && pf && dlci != 0 && rfc_cfc) {
        if (h >= n) return;
        credits = p[h];
        h++;
    }
    if (h + len + 1 > n) return;
    if (rfc_fcs(p, fcs_span) != p[h + len]) return;  /* damaged: ignored, the PC's stack sends again */
    const uint8_t *data = p + h;

    if (kind == RFC_SABM) {
        if (dlci == 0) {
            rfc_reset();
            rfc_mux = 1;
            rfc_frame(0, RFC_UA | RFC_PF, 1, -1, NULL, 0);
        } else if (!rfc_mux || (rfc_open && dlci != rfc_dlci)) {
            rfc_frame(dlci, RFC_DM | RFC_PF, 1, -1, NULL, 0);
        } else {
            if (!rfc_pn || rfc_pn_dlci != dlci) {
                rfc_n1 = 127 < rfc_n1_limit() ? 127 : rfc_n1_limit();
                rfc_cfc = 0;
            }
            rfc_dlci = dlci;
            rfc_open = 1;
            rfc_msc_sent = 0;
            rfc_frame(dlci, RFC_UA | RFC_PF, 1, -1, NULL, 0);
            rfc_send_msc();
            char a[20];
            addr_text(a, sizeof(a), peer);
            snprintf(status_line, sizeof(status_line), "linked to PC %s", a);
        }
    } else if (kind == RFC_DISC) {
        if (dlci == 0) {
            rfc_frame(0, RFC_UA | RFC_PF, 1, -1, NULL, 0);
            rfc_reset();
        } else if (rfc_open && dlci == rfc_dlci) {
            rfc_frame(dlci, RFC_UA | RFC_PF, 1, -1, NULL, 0);
            rfc_open = 0;
            rfc_pn = 0;
        } else {
            rfc_frame(dlci, RFC_DM | RFC_PF, 1, -1, NULL, 0);
        }
        if (!rfc_open && state == BTA_ST_READY && conn != NO_HANDLE) {
            char a[20];
            addr_text(a, sizeof(a), peer);
            snprintf(status_line, sizeof(status_line), "PC %s connected, serial channel closed", a);
        }
    } else if (kind == RFC_DM) {
        if (dlci == rfc_dlci) rfc_open = 0;
    } else if (kind == RFC_UIH) {
        if (dlci == 0) {
            mux_rx(data, len);
        } else if (rfc_open && dlci == rfc_dlci) {
            rfc_tx_credits += credits;
            if (len) {
                ring_push(&app_ring, data, len);
                if (rfc_cfc && rfc_rx_credits > 0) rfc_rx_credits--;
            }
        }
    }
}

/* ------------------------------------------------------------------ L2CAP */

static void l2_reset(void) {
    l2_open = l2_in_ok = l2_out_ok = 0;
    l2_remote_mtu = 672;
    l2_out_retry = 0;
    l2_collecting = 0;
}

static void sig_send(uint8_t code, uint8_t id, const uint8_t *data, size_t n) {
    uint8_t c[4];
    c[0] = code;
    c[1] = id;
    wr16(c + 2, (uint16_t)n);
    l2_send(0x0001, c, 4, data, n);
}

static void l2_send_config(int with_mtu) {
    uint8_t r[8];
    wr16(r, l2_their_cid);
    wr16(r + 2, 0);
    r[4] = 0x01; r[5] = 2;               /* option MTU: what we take */
    wr16(r + 6, L2_OUR_MTU);
    if (++l2_sig_id == 0) l2_sig_id = 1;
    sig_send(0x04, l2_sig_id, r, with_mtu ? 8 : 4);
}

static void sig_rx(const uint8_t *p, size_t n) {
    while (n >= 4) {
        uint8_t code = p[0], id = p[1];
        size_t len = rd16(p + 2);
        if (4 + len > n) return;
        const uint8_t *d = p + 4;
        uint8_t r[16];
        switch (code) {
        case 0x02: /* Connection Request: psm(2) source cid(2) */
            if (len >= 4) {
                uint16_t psm = rd16(d), scid = rd16(d + 2);
                uint16_t result;
                if (psm != 0x0003) result = 0x0002;          /* PSM not supported */
                else if (l2_open) result = 0x0004;           /* no resources: one channel */
                else result = 0x0000;
                wr16(r, result == 0 ? OUR_CID : 0);
                wr16(r + 2, scid);
                wr16(r + 4, result);
                wr16(r + 6, 0);
                sig_send(0x03, id, r, 8);
                if (result == 0) {
                    l2_reset();
                    rfc_reset();
                    l2_open = 1;
                    l2_their_cid = scid;
                    l2_send_config(1);
                }
            }
            break;
        case 0x04: /* Configuration Request: dest cid(2) flags(2) options */
            if (len >= 4 && l2_open && rd16(d) == OUR_CID) {
                uint16_t flags = rd16(d + 2);
                int bad_mode = 0;
                for (size_t o = 4; o + 2 <= len;) {
                    uint8_t type = d[o] & 0x7F, ol = d[o + 1];
                    if (o + 2 + ol > len) break;
                    if (type == 0x01 && ol >= 2) {
                        uint16_t mtu = rd16(d + o + 2);
                        l2_remote_mtu = mtu < 48 ? 48 : mtu;
                    } else if (type == 0x04 && ol >= 1 && d[o + 2] != 0) {
                        bad_mode = 1;                    /* only basic mode */
                    }
                    o += 2u + ol;
                }
                uint8_t c[6 + 11];
                wr16(c, l2_their_cid);
                wr16(c + 2, flags & 0x0001);
                if (bad_mode) {
                    wr16(c + 4, 0x0001);                 /* unacceptable: suggest basic mode */
                    c[6] = 0x04; c[7] = 9;
                    memset(c + 8, 0, 9);
                    sig_send(0x05, id, c, 17);
                } else {
                    wr16(c + 4, 0x0000);
                    sig_send(0x05, id, c, 6);
                    if (!(flags & 0x0001)) l2_in_ok = 1;
                }
            } else if (len >= 4) {
                /* not our channel: command reject, invalid CID */
                r[0] = 0x02; r[1] = 0x00;
                memcpy(r + 2, d, 2);
                wr16(r + 4, 0);
                sig_send(0x01, id, r, 6);
            }
            break;
        case 0x05: /* Configuration Response: source cid(2) flags(2) result(2) */
            if (len >= 6 && l2_open && rd16(d) == OUR_CID) {
                if (rd16(d + 4) == 0) l2_out_ok = 1;
                else if (!l2_out_retry) { l2_out_retry = 1; l2_send_config(0); } /* try with their default MTU */
                else l2_out_ok = 1;
            }
            break;
        case 0x06: /* Disconnection Request: dest cid(2) source cid(2) */
            if (len >= 4) {
                memcpy(r, d, 4);
                sig_send(0x07, id, r, 4);
                if (l2_open && rd16(d) == OUR_CID) {
                    l2_reset();
                    rfc_reset();
                }
            }
            break;
        case 0x08: /* Echo Request */
            sig_send(0x09, id, d, len);
            break;
        case 0x0A: /* Information Request: type(2) */
            if (len >= 2) {
                uint16_t t = rd16(d);
                wr16(r, t);
                if (t == 0x0002) {          /* extended features: none (basic mode only) */
                    wr16(r + 2, 0);
                    memset(r + 4, 0, 4);
                    sig_send(0x0B, id, r, 8);
                } else if (t == 0x0003) {   /* fixed channels: signaling only */
                    wr16(r + 2, 0);
                    memset(r + 4, 0, 8);
                    r[4] = 0x02;
                    sig_send(0x0B, id, r, 12);
                } else {
                    wr16(r + 2, 0x0001);    /* not supported */
                    sig_send(0x0B, id, r, 4);
                }
            }
            break;
        case 0x01: /* Command Reject */
        case 0x03: /* Connection Response */
        case 0x07: /* Disconnection Response */
        case 0x09: /* Echo Response */
        case 0x0B: /* Information Response */
            break;
        default:   /* not understood */
            r[0] = 0x00; r[1] = 0x00;
            sig_send(0x01, id, r, 2);
            break;
        }
        p += 4 + len;
        n -= 4 + len;
    }
}

static void l2_frame(uint16_t cid, const uint8_t *p, size_t n) {
    if (cid == 0x0001) sig_rx(p, n);
    else if (cid == OUR_CID && l2_open) rfc_rx(p, n);
}

static void acl_packet(const uint8_t *p, size_t n) {
    uint16_t h = rd16(p);
    uint16_t handle = h & 0x0FFF;
    int pb = (h >> 12) & 0x3;
    const uint8_t *d = p + 4;
    size_t dn = n - 4;
    if (handle != conn) return;
    if (pb == 0x2 || pb == 0x0) {          /* the start of an L2CAP frame */
        l2_collecting = 0;
        if (dn < 4) return;
        l2_need = 4u + rd16(d);
        if (l2_need > sizeof(l2_acc)) return;   /* larger than we said we take: dropped */
        l2_have = 0;
        l2_collecting = 1;
    } else if (pb != 0x1 || !l2_collecting) {
        return;
    }
    if (l2_have + dn > l2_need) { l2_collecting = 0; return; }
    memcpy(l2_acc + l2_have, d, dn);
    l2_have += dn;
    if (l2_have == l2_need) {
        l2_collecting = 0;
        l2_frame(rd16(l2_acc + 2), l2_acc + 4, l2_need - 4);
    }
}

/* ------------------------------------------------------------- the streams */

static void drain_events(void) {
    uint8_t b;
    while (ring_get(&ev_ring, &b)) {
        ev_acc[ev_have++] = b;
        if (ev_have >= 2 && ev_have == 2u + ev_acc[1]) {
            ev_have = 0;
            on_event(ev_acc[0], ev_acc + 2, ev_acc[1]);
            if (state == BTA_ST_OFF) return;
        }
    }
}

static void drain_acl(void) {
    uint8_t b;
    while (ring_get(&acl_ring, &b)) {
        if (acl_skip) { acl_skip--; continue; }
        acl_acc[acl_have++] = b;
        if (acl_have == 4) {
            uint16_t len = rd16(acl_acc + 2);
            if (len > ACL_MAX_IN) { acl_skip = len; acl_have = 0; continue; }
        }
        if (acl_have >= 4 && acl_have == 4u + rd16(acl_acc + 2)) {
            acl_have = 0;
            acl_packet(acl_acc, 4u + rd16(acl_acc + 2));
        }
    }
}

static int wait_acl_buffer(void) {
    uint32_t t0 = hw->now_ms();
    while (acl_free <= 0) {
        drain_events();       /* only events: Number Of Completed Packets frees buffers */
        if (acl_free > 0) break;
        if (conn == NO_HANDLE || state != BTA_ST_READY) return -1;
        if ((uint32_t)(hw->now_ms() - t0) > 3000u) return -1;
        hw->wait();
    }
    return 0;
}

static void do_unplug(void) {
    unplug_pending = 0;
    state = BTA_ST_OFF;
    conn = NO_HANDLE;
    l2_reset();
    rfc_reset();
    snprintf(status_line, sizeof(status_line), "no USB Bluetooth adapter (optional; see the README)");
}

/* -------------------------------------------------------------- interface */

void bta_start(const bta_hw_t *h, const char *name, const char *pin) {
    hw = h;
    if (name != dev_name) snprintf(dev_name, sizeof(dev_name), "%s", name && *name ? name : "Console oracle");
    if (pin != pin_code) snprintf(pin_code, sizeof(pin_code), "%s", pin && *pin ? pin : "0000");
    unplug_pending = 0;
    ring_clear(&ev_ring);
    ring_clear(&acl_ring);
    ring_clear(&app_ring);
    ev_have = acl_have = 0;
    acl_skip = 0;
    cmdq_head = cmdq_tail = 0;
    cmd_credits = 1;
    conn = NO_HANDLE;
    acl_mtu = 27;
    acl_total = acl_free = 1;
    memset(own_addr, 0, sizeof(own_addr));
    l2_reset();
    rfc_reset();
    state = BTA_ST_INIT;
    init_step = 0;
    init_tries = 0;
    snprintf(status_line, sizeof(status_line), "Bluetooth adapter found, starting it");
    init_send();
}

void bta_unplugged(void) {
    unplug_pending = 1;   /* may run on the USB thread: the main loop does the rest */
}

void bta_rx_event_bytes(const uint8_t *p, size_t n) { ring_push(&ev_ring, p, n); }
void bta_rx_acl_bytes(const uint8_t *p, size_t n) { ring_push(&acl_ring, p, n); }

void bta_poll(void) {
    if (unplug_pending) do_unplug();
    if (state == BTA_ST_OFF || state == BTA_ST_FAILED || !hw) return;
    drain_events();
    if (state == BTA_ST_OFF) return;
    drain_acl();
    if (state == BTA_ST_INIT && init_waiting &&
        (uint32_t)(hw->now_ms() - init_sent_ms) > 2000u) {
        if (++init_tries > 3) {
            state = BTA_ST_FAILED;
            snprintf(status_line, sizeof(status_line), "Bluetooth adapter didn't answer; replug it or try another");
            return;
        }
        cmdq_head = cmdq_tail;           /* drop what is queued and send the step again */
        cmd_credits = 1;                 /* no answer came, so nothing is outstanding */
        init_send();
    }
    cmd_flush();
    /* Hand the PC more credits once it is low and we have room for what it may send. */
    if (rfc_open && rfc_cfc && rfc_rx_credits <= RFC_RX_CREDITS / 2 &&
        app_ring.size - ring_used(&app_ring) >= (uint32_t)(RFC_RX_CREDITS + 1) * rfc_n1) {
        int give = RFC_RX_CREDITS - rfc_rx_credits;
        if (rfc_frame(rfc_dlci, RFC_UIH | RFC_PF, 0, give, NULL, 0) == 0) rfc_rx_credits += give;
    }
}

int bta_ready(void) {
    return state == BTA_ST_READY && conn != NO_HANDLE && l2_in_ok && l2_out_ok && rfc_open;
}

size_t bta_read(uint8_t *buf, size_t max) {
    size_t n = 0;
    while (n < max && ring_get(&app_ring, &buf[n])) n++;
    return n;
}

int bta_write(const uint8_t *p, size_t n) {
    while (n) {
        if (!bta_ready()) return -1;
        uint32_t t0 = hw->now_ms();
        while ((rfc_cfc && rfc_tx_credits <= 0) || rfc_paused) {
            if (unplug_pending) do_unplug();
            drain_events();
            drain_acl();
            if (!bta_ready()) return -1;
            if (!((rfc_cfc && rfc_tx_credits <= 0) || rfc_paused)) break;
            if ((uint32_t)(hw->now_ms() - t0) > 5000u) return -1;
            hw->wait();
        }
        size_t k = n < rfc_n1 ? n : rfc_n1;
        if (rfc_frame(rfc_dlci, RFC_UIH, 0, -1, p, k) != 0) return -1;
        if (rfc_cfc) rfc_tx_credits--;
        p += k;
        n -= k;
    }
    return 0;
}

const char *bta_status(void) {
    return status_line;
}

int bta_state(void) {
    return state;
}
