/* USB link: the oracle's HTTP requests and replies carried over a serial line
 * (two USB-to-serial adapters wired back to back, one in the console, one in
 * the PC; tools/usb_bridge.py is the PC end). Shared by the PS3 and 360
 * programs, and independent of the hardware: the program feeds received bytes
 * in and gives a function that writes bytes out.
 *
 * Every frame:   A5 5A  type  seq  len(2, big-endian)  payload  crc32(4, big-endian)
 * The CRC (zlib's CRC-32) covers type, seq, len and payload.
 *
 * PC -> console: RESET (starts a request), DATA / LAST (request bytes, at most
 * LINK_MAX_IN each), RESEND (send the last reply again). The console answers
 * each of these with ACK or NAK carrying the same seq, so the PC never sends
 * faster than the console reads (the adapters have no flow control wired).
 * ACKs are cumulative (ACK n: every frame up to n arrived) and NAK n names the
 * frame the console needs next, so the PC keeps a small window of frames in
 * flight instead of waiting for each one. ACK and NAK carry the request's tag
 * as their one payload byte, so a late one from an earlier request is ignored.
 * RESET's seq is a tag the PC picks for each request; DATA/LAST frames count on
 * from it. Console -> PC: the reply as RDATA frames and one RLAST, each with
 * seq = the request's tag; each payload starts
 * with the frame's index (2 bytes, big-endian). RESEND's payload is the first
 * index and the count to send again (2 bytes each), so a damaged frame costs
 * one frame, not the whole reply.
 * Requests and replies are the same bytes as over the network (an HTTP request
 * and an HTTP response), so the key and every check still apply. */
#pragma once
#include <stddef.h>
#include <stdint.h>

#define LINK_T_RESET  0x01
#define LINK_T_DATA   0x02
#define LINK_T_LAST   0x03
#define LINK_T_RESEND 0x04
#define LINK_T_ACK    0x81
#define LINK_T_NAK    0x82
#define LINK_T_RDATA  0x83
#define LINK_T_RLAST  0x84

#define LINK_MAX_IN    256   /* request payload per frame */
#define LINK_MAX_OUT   514   /* reply payload per frame: 2-byte index + 512 bytes */
#define LINK_BAUD      921600

typedef int (*link_write_fn)(const uint8_t *p, size_t n); /* returns 0 when all bytes went out */

typedef struct {
    link_write_fn write;
    uint8_t *req;            /* request being assembled (cap bytes + 1 for a NUL) */
    size_t req_cap, req_len;
    int overflow;
    uint8_t *reply;          /* last reply, kept for RESEND */
    size_t reply_cap, reply_len;
    /* frame parser */
    uint8_t frame[6 + LINK_MAX_OUT + 4];
    size_t have;
    uint8_t expect_seq;
    uint8_t tag;             /* RESET's seq: reply frames carry it, so a late reply to an
                                earlier request can never be taken for this one */
    int in_request;
    unsigned frames_ok, frames_bad, requests;
    uint32_t last_rx_ms;
} link_t;

void link_init(link_t *l, link_write_fn w, uint8_t *req_buf, size_t req_cap, uint8_t *reply_buf, size_t reply_cap);

/* Feed received bytes. Stops early and returns 1 when a whole request is ready
 * in l->req (l->req_len bytes, NUL-terminated); *used says how many bytes were
 * taken. Answer with link_reply, then feed the rest. A request that didn't fit
 * gets a 413 reply here and isn't returned. */
int link_feed(link_t *l, const uint8_t *p, size_t n, size_t *used);

/* Sends one reply: `head` (status line and headers) then `body`. */
void link_reply(link_t *l, const uint8_t *head, size_t head_len, const uint8_t *body, size_t body_len);

uint32_t link_crc32(uint32_t crc, const uint8_t *p, size_t n);
