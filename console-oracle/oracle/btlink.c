/* Bluetooth link framing (PS3 side): see btlink.h. Hardware-free, so it is
 * tested on the PC against tools/bt_bridge.py. */
#include <string.h>
#include "btlink.h"
#include "link.h" /* link_crc32 */

/* ------------------------------------------------------------------ keys */

/* 48 keys that never do anything but type: a-z, 1-0, and - = [ ] \ # ; ' ` , . /
 * (USB HID usages 0x04-0x27 and 0x2D-0x38). Enter, Esc, Backspace, Tab, Space,
 * F-keys, lock keys and keypad keys are never used for data. */
int bt_key_index(uint8_t usage) {
    if (usage >= 0x04 && usage <= 0x27) return usage - 0x04;          /* 0..35 */
    if (usage >= 0x2D && usage <= 0x38) return 36 + (usage - 0x2D);   /* 36..47 */
    return -1;
}

uint8_t bt_key_usage(int index) {
    return (uint8_t)(index < 36 ? 0x04 + index : 0x2D + (index - 36));
}

static uint32_t choose(int n, int k) {
    if (k < 0 || n < k) return 0;
    uint32_t r = 1;
    for (int i = 1; i <= k; i++) r = r * (uint32_t)(n - k + i) / (uint32_t)i; /* exact at every step */
    return r;
}

uint16_t bt_crc16(const uint8_t *p, size_t n) {
    uint16_t crc = 0xFFFF; /* CRC-16/CCITT-FALSE */
    while (n--) {
        crc ^= (uint16_t)(*p++) << 8;
        for (int k = 0; k < 8; k++) crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
    return crc;
}

uint8_t bt_crc8(uint8_t crc, const uint8_t *p, size_t n) {
    while (n--) { /* CRC-8/SMBUS, polynomial 0x07 */
        crc ^= *p++;
        for (int k = 0; k < 8; k++) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
    }
    return crc;
}

/* --------------------------------------------------------------- transmit */

/* The sync nibbles A 5 go out first, as soon as a request has arrived whole: the PC then knows
 * it got through and waits for the answer, however long the work takes. */
static void queue_sync(btlink_t *b) {
    b->tx[0] = 0xA;
    b->tx[1] = 0x5;
    b->tx_len = 2;
    b->tx_pos = 0;
}

static size_t put_byte(btlink_t *b, size_t k, uint8_t v) {
    b->tx[k++] = v >> 4;
    b->tx[k++] = v & 0xF;
    return k;
}

/* Header and blocks after the sync, from block `first` on. Only real answers are kept for
 * RESEND (keep = 1); status-only answers (RETRY, PACE) are not, so asking again still gets
 * the real answer. */
static void append_body(btlink_t *b, const uint8_t *p, size_t n, uint16_t tag, int keep, size_t first) {
    if (n > BT_MAX_REPLY) n = BT_MAX_REPLY;
    if (keep) {
        if (p != b->reply) memcpy(b->reply, p, n);
        b->reply_len = n;
        b->reply_tag = tag;
        p = b->reply;
    }
    uint16_t crc = bt_crc16(p, n);
    uint8_t h[7] = {(uint8_t)(tag >> 8), (uint8_t)tag, (uint8_t)(n >> 8), (uint8_t)n, (uint8_t)(crc >> 8), (uint8_t)crc, 0};
    h[6] = bt_crc8(0, h, 6);
    size_t k = b->tx_len;
    for (int i = 0; i < 7; i++) k = put_byte(b, k, h[i]);
    for (size_t blk = first; blk * BT_BLOCK < n; blk++) {
        size_t at = blk * BT_BLOCK, len = n - at < BT_BLOCK ? n - at : BT_BLOCK;
        uint8_t idx[2] = {(uint8_t)(blk >> 8), (uint8_t)blk};
        for (size_t i = 0; i < len; i++) k = put_byte(b, k, p[at + i]);
        k = put_byte(b, k, bt_crc8(bt_crc8(0, idx, 2), p + at, len));
    }
    b->tx_len = k;
}

static void queue_bytes(btlink_t *b, const uint8_t *p, size_t n, uint16_t tag, int keep, size_t first) {
    queue_sync(b);
    append_body(b, p, n, tag, keep, first);
}

static void queue_status(btlink_t *b, uint8_t status, uint16_t tag) {
    queue_bytes(b, &status, 1, tag, 0, 0);
}

static void stop_tx(btlink_t *b) {
    b->tx_len = b->tx_pos = 0;
}

void btlink_tick(btlink_t *b, uint32_t now_ms) {
    if (b->pending && b->tx_pos >= b->tx_len) {
        /* The sync is out: now do the work and queue the answer behind it. */
        static uint8_t out[BT_MAX_REPLY];
        size_t n = b->handle(b->ctx, b->msg + 2, b->pending_len, out, sizeof(out));
        if (n == 0) { out[0] = BT_ERR_REQ; n = 1; }
        b->pending = 0;
        append_body(b, out, n, b->pending_tag, 1, 0);
    }
    if (b->tx_pos >= b->tx_len) return;
    if ((uint32_t)(now_ms - b->last_tx_ms) < b->interval_ms) return;
    uint8_t clock = (uint8_t)((~b->leds >> 4) & 1);  /* flips on every update */
    b->leds = (uint8_t)((clock << 4) | (b->tx[b->tx_pos++] & 0xF));
    b->set_leds(b->ctx, b->leds);
    b->last_tx_ms = now_ms;
}

int btlink_busy(const btlink_t *b) {
    return b->receiving || b->pending || b->tx_pos < b->tx_len;
}

/* ---------------------------------------------------------------- receive */

void btlink_init(btlink_t *b, void (*set_leds)(void *, uint8_t), void *ctx,
                 size_t (*handle)(void *, const uint8_t *, size_t, uint8_t *, size_t)) {
    memset(b, 0, sizeof(*b));
    b->set_leds = set_leds;
    b->ctx = ctx;
    b->handle = handle;
    b->interval_ms = 12;
    b->last_nkeys = -1;
}

static void put_bits(btlink_t *b, uint32_t v, int n) {
    for (int i = n - 1; i >= 0; i--) {
        size_t byte = b->bits >> 3;
        if (byte >= sizeof(b->msg)) return;
        if ((b->bits & 7) == 0) b->msg[byte] = 0;
        if ((v >> i) & 1) b->msg[byte] |= (uint8_t)(0x80 >> (b->bits & 7));
        b->bits++;
    }
}

/* A report didn't fit: keep the good symbols, so the PC can resume after them. */
static void abort_message(btlink_t *b) {
    b->receiving = 0;
    b->bad++;
    b->partial = b->bits >= 16 ? b->bits / 29 : 0;   /* only once the length is in */
    uint8_t r[3] = {BT_ERR_RETRY, (uint8_t)(b->partial >> 8), (uint8_t)b->partial};
    queue_bytes(b, r, 3, 0, 0, 0);
}

static void message_done(btlink_t *b, size_t len) {
    const uint8_t *payload = b->msg + 2;
    const uint8_t *t = payload + len;
    uint32_t got = ((uint32_t)t[0] << 24) | ((uint32_t)t[1] << 16) | ((uint32_t)t[2] << 8) | t[3];
    uint16_t tag = (uint16_t)got;
    b->receiving = 0;
    b->partial = 0;
    if (len == 0 || got != link_crc32(0, b->msg, 2 + len)) {
        uint8_t r[3] = {BT_ERR_RETRY, 0, 0};
        b->bad++;
        queue_bytes(b, r, 3, 0, 0, 0);
        return;
    }
    b->requests++;
    switch (payload[0]) {
    case BT_CMD_RESEND: {
        size_t first = len >= 3 ? ((size_t)payload[1] << 8) | payload[2] : 0;
        if (b->reply_len) queue_bytes(b, b->reply, b->reply_len, b->reply_tag, 0, first);
        else queue_status(b, BT_ERR_REQ, tag);   /* nothing to send again */
        return;
    }
    case BT_CMD_PACE: {
        unsigned ms = len >= 2 ? payload[1] : 12;
        b->interval_ms = ms < 2 ? 2 : ms > 200 ? 200 : ms;
        queue_status(b, BT_OK, tag);
        return;
    }
    default:
        /* Answered from btlink_tick once the sync is out (the request stays in msg until then). */
        b->pending = 1;
        b->pending_len = len;
        b->pending_tag = tag;
        queue_sync(b);
        return;
    }
}

void btlink_report(btlink_t *b, uint8_t mods, const uint8_t *keys, int nkeys) {
    /* Sort the keys (the PS3 may list them in any order) and skip repeats of the same state.
     * No keys at all is not a state here: the PS3 reports that when nothing changed too. */
    uint8_t k[6];
    int n = nkeys < 0 ? 0 : nkeys;
    if (n == 0) return;
    if (n > 6) { if (b->receiving) abort_message(b); return; }
    for (int i = 0; i < n; i++) k[i] = keys[i];
    for (int i = 1; i < n; i++)
        for (int j = i; j > 0 && k[j - 1] > k[j]; j--) { uint8_t t = k[j]; k[j] = k[j - 1]; k[j - 1] = t; }
    if (n == b->last_nkeys && mods == b->last_state_mods && memcmp(k, b->last_keys, (size_t)n) == 0) return;
    b->last_nkeys = n;
    b->last_state_mods = mods;
    memcpy(b->last_keys, k, (size_t)n);

    if (n == 1 && mods == 0xFF) {
        if (k[0] == BT_KEY_START) {         /* a new message (drops one still waiting or sending) */
            stop_tx(b);
            b->pending = 0;
            b->partial = 0;
            b->receiving = 1;
            b->bits = 0;
            b->next_seq = 0;
        } else if (k[0] == BT_KEY_RESUME) { /* the cut-short message goes on after its good symbols */
            stop_tx(b);
            b->pending = 0;
            if (b->partial) {
                b->receiving = 1;
                b->bits = b->partial * 29;
                b->next_seq = (uint8_t)(b->partial & 3);
            } else {
                b->receiving = 0;
                uint8_t r[3] = {BT_ERR_RETRY, 0, 0};
                queue_bytes(b, r, 3, 0, 0, 0);
            }
        }
        return;
    }
    if (!b->receiving) return;
    if (n != 6) { abort_message(b); return; }
    uint32_t rank = 0;
    for (int i = 0; i < 6; i++) {
        int idx = bt_key_index(k[i]);
        if (idx < 0 || (i > 0 && k[i] == k[i - 1])) { abort_message(b); return; }
        rank += choose(idx, i + 1);         /* combinadic: k[] sorted ascending, so idx too */
    }
    if (rank >= (1u << 23) || (mods & 3) != b->next_seq) { abort_message(b); return; }
    b->next_seq = (uint8_t)((b->next_seq + 1) & 3);
    put_bits(b, (uint32_t)(mods >> 2), 6);
    put_bits(b, rank, 23);
    if (b->bits >= 16) {
        size_t len = ((size_t)b->msg[0] << 8) | b->msg[1];
        if (len > BT_MAX_MSG) { b->bits = 0; abort_message(b); return; }
        if (b->bits >= (2 + len + 4) * 8) message_done(b, len);
    }
}
