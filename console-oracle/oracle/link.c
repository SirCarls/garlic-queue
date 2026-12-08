/* USB link framing: see link.h. */
#include <string.h>
#include "link.h"

uint32_t link_crc32(uint32_t crc, const uint8_t *p, size_t n) {
    static uint32_t table[256];
    static int ready;
    if (!ready) {
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
        ready = 1;
    }
    crc = ~crc;
    while (n--) crc = table[(crc ^ *p++) & 0xFF] ^ (crc >> 8);
    return ~crc;
}

static void put_frame(link_t *l, uint8_t type, uint8_t seq, const uint8_t *data, size_t len) {
    uint8_t hdr[6] = {0xA5, 0x5A, type, seq, (uint8_t)(len >> 8), (uint8_t)len};
    uint32_t crc = link_crc32(0, hdr + 2, 4);
    if (len) crc = link_crc32(crc, data, len);
    uint8_t tail[4] = {(uint8_t)(crc >> 24), (uint8_t)(crc >> 16), (uint8_t)(crc >> 8), (uint8_t)crc};
    l->write(hdr, 6);
    if (len) l->write(data, len);
    l->write(tail, 4);
}

void link_init(link_t *l, link_write_fn w, uint8_t *req_buf, size_t req_cap, uint8_t *reply_buf, size_t reply_cap) {
    memset(l, 0, sizeof(*l));
    l->write = w;
    l->req = req_buf;
    l->req_cap = req_cap;
    l->reply = reply_buf;
    l->reply_cap = reply_cap;
}

/* Reply frames carry their index (2 bytes) before the data, so the PC can ask
 * for the rest from the first one it is missing. */
#define REPLY_DATA (LINK_MAX_OUT - 2)

static void send_reply_frames(link_t *l, unsigned from, unsigned count) {
    size_t total = l->reply_len ? (l->reply_len + REPLY_DATA - 1) / REPLY_DATA : 1;
    uint8_t buf[LINK_MAX_OUT];
    size_t end = (size_t)from + count < total ? (size_t)from + count : total;
    for (size_t k = from; k < end; k++) {
        size_t off = k * REPLY_DATA, n = l->reply_len - off;
        if (n > REPLY_DATA) n = REPLY_DATA;
        buf[0] = (uint8_t)(k >> 8);
        buf[1] = (uint8_t)k;
        memcpy(buf + 2, l->reply + off, n);
        put_frame(l, k + 1 == total ? LINK_T_RLAST : LINK_T_RDATA, l->tag, buf, n + 2);
    }
}

void link_reply(link_t *l, const uint8_t *head, size_t head_len, const uint8_t *body, size_t body_len) {
    if (head_len > l->reply_cap) head_len = l->reply_cap;
    if (body_len > l->reply_cap - head_len) body_len = l->reply_cap - head_len;
    memcpy(l->reply, head, head_len);
    if (body_len) memcpy(l->reply + head_len, body, body_len);
    l->reply_len = head_len + body_len;
    send_reply_frames(l, 0, 0xFFFFu);
}

static const char too_large[] =
    "HTTP/1.1 413 Payload Too Large\r\nContent-Type: application/json\r\nContent-Length: 30\r\n"
    "Connection: close\r\n\r\n{\"error\":\"Request too large\"}\n";

/* Handles one checked frame; returns 1 when a request is complete. */
static int on_frame(link_t *l, uint8_t type, uint8_t seq, const uint8_t *data, size_t len) {
    switch (type) {
    case LINK_T_RESET:
        l->tag = seq;          /* the request's tag: every reply frame carries it */
        l->req_len = 0;
        l->overflow = 0;
        l->in_request = 1;
        l->expect_seq = (uint8_t)(seq + 1);
        put_frame(l, LINK_T_ACK, seq, &l->tag, 1);
        return 0;
    case LINK_T_DATA:
    case LINK_T_LAST:
        /* ACKs are cumulative ("everything up to seq arrived") and a NAK names the frame
         * wanted next, so the PC can keep several frames in flight (link.h). */
        if ((uint8_t)(l->expect_seq - 1 - seq) < 128) {
            /* Already taken (its ACK was lost): say again how far we are, don't take it twice. */
            put_frame(l, LINK_T_ACK, (uint8_t)(l->expect_seq - 1), &l->tag, 1);
            return 0;
        }
        if (!l->in_request) return 0;
        if (seq != l->expect_seq || len > LINK_MAX_IN) { put_frame(l, LINK_T_NAK, l->expect_seq, &l->tag, 1); return 0; }
        if (l->req_len + len > l->req_cap) l->overflow = 1;
        else { memcpy(l->req + l->req_len, data, len); l->req_len += len; }
        l->expect_seq++;
        put_frame(l, LINK_T_ACK, seq, &l->tag, 1);
        if (type == LINK_T_LAST) {
            l->in_request = 0;
            if (l->overflow) { link_reply(l, (const uint8_t *)too_large, sizeof(too_large) - 1, NULL, 0); return 0; }
            l->req[l->req_len] = '\0';
            l->requests++;
            return 1;
        }
        return 0;
    case LINK_T_RESEND:          /* not acknowledged: the reply frames are the answer */
        if (l->reply_len)
            send_reply_frames(l, len >= 2 ? ((unsigned)data[0] << 8) | data[1] : 0,
                              len >= 4 ? ((unsigned)data[2] << 8) | data[3] : 0xFFFFu);
        return 0;
    default:
        return 0;
    }
}

int link_feed(link_t *l, const uint8_t *p, size_t n, size_t *used) {
    size_t i = 0;
    int done = 0;
    while (i < n && !done) {
        uint8_t b = p[i++];
        if (l->have == 0 && b != 0xA5) continue;
        if (l->have == 1 && b != 0x5A) { l->have = (b == 0xA5); continue; }
        l->frame[l->have++] = b;
        if (l->have < 6) continue;
        size_t len = ((size_t)l->frame[4] << 8) | l->frame[5];
        if (len > LINK_MAX_IN) { l->have = 0; l->frames_bad++; continue; } /* not a frame start: resync */
        if (l->have < 6 + len + 4) continue;
        uint32_t want = link_crc32(0, l->frame + 2, 4 + len);
        const uint8_t *t = l->frame + 6 + len;
        uint32_t got = ((uint32_t)t[0] << 24) | ((uint32_t)t[1] << 16) | ((uint32_t)t[2] << 8) | t[3];
        l->have = 0;
        if (got != want) {
            l->frames_bad++;
            if (l->in_request) put_frame(l, LINK_T_NAK, l->expect_seq, &l->tag, 1);
            continue;
        }
        l->frames_ok++;
        done = on_frame(l, l->frame[2], l->frame[3], l->frame + 6, len);
    }
    if (used) *used = i;
    return done;
}
