/* Bluetooth link (PS3): oracle commands from a PC that has paired with the PS3
 * as a Bluetooth keyboard (tools/bt_bridge.py), answers back through the
 * keyboard's indicator lights. No plugin and no network are involved: the PS3's
 * own Bluetooth keyboard support carries everything.
 *
 * PC -> PS3: keyboard reports. A data report presses exactly 6 keys out of 48
 * "safe" keys (letters, digits, punctuation: never Enter, Esc, F-keys, lock
 * keys or anything the system reacts to) plus a modifier byte. The 6-key set
 * carries 23 bits (as a combination: order doesn't matter), the modifiers 2
 * sequence bits and 6 more data bits: 29 bits per report. Control reports press
 * one key with all eight modifiers: A starts a message, B resumes the message
 * that was cut short (after a RETRY that said how much arrived). Reports with no
 * keys are ignored: the PS3 also returns those when nothing changed. Messages are
 *     len(2) payload crc32(4)        big-endian, packed into the 29-bit symbols.
 * Before the link takes a keyboard over, the PC presses F24 with all eight
 * modifiers (no real keyboard sends that); until then the keyboard is an
 * ordinary one for the TV panel.
 *
 * PS3 -> PC: the five keyboard lights. Kana is a clock (it flips on every
 * update); Num, Caps, Scroll and Compose carry 4 bits. A reply is
 *     A 5 (sync)   tag(2) len(2) crc16(2) hcrc8(1)   blocks
 * in nibbles, bytes high nibble first. The sync goes out as soon as a request has
 * arrived whole, before the work, so the PC knows quickly when a request was lost.
 * tag is the low 16 bits of the request's CRC-32 (0 on a RETRY), so a reply can
 * never be taken for the answer to another request. crc16 covers the whole reply.
 * The reply bytes go in blocks of 8, each followed by crc8(block index(2), bytes):
 * when a light update is missed the PC keeps the blocks before it and asks for
 * the rest with RESEND <first missing block>, instead of the whole reply again.
 *
 * Every command is answered (or NAKed), commands have no side effects (so the
 * PC can safely send one again), and a session must start with the API key. */
#pragma once
#include <stddef.h>
#include <stdint.h>

#define BT_SAFE_KEYS      48
#define BT_MAX_MSG        2048   /* request payload bytes */
#define BT_MAX_REPLY      2048
#define BT_MAGIC_KEY      0x73   /* F24: marks a keyboard as the link (with all modifiers) */
#define BT_KEY_START      0x04   /* "a" with all modifiers: a message starts */
#define BT_KEY_RESUME     0x05   /* "b" with all modifiers: the cut-short message goes on */
#define BT_BLOCK          8      /* reply bytes per checked block */

/* Command bytes (first payload byte). */
#define BT_CMD_HELLO   'H'   /* key -> status, target, table hash, op count */
#define BT_CMD_EXEC    'X'   /* /exec JSON body -> compact result */
#define BT_CMD_SWEEP   'S'   /* /sweep JSON body -> compact result */
#define BT_CMD_BATCH   'B'   /* compact records -> compact results */
#define BT_CMD_SOLVE   'E'   /* PS3 math: expression -> double */
#define BT_CMD_RESEND  'R'   /* block(2): send the last reply again from that block */
#define BT_CMD_PACE    'P'   /* light update interval, ms */

/* Reply status (first reply byte). */
#define BT_OK          0
#define BT_ERR_REQ     1     /* bad request: an error text follows */
#define BT_ERR_AUTH    2     /* no session: send HELLO with the key */
#define BT_ERR_LOCKED  3     /* too many wrong keys: wait */
#define BT_ERR_RETRY   4     /* the request arrived damaged: symbols(2) follow, how many arrived
                                * good; the PC resumes there (0: send it all again) */
#define BT_ERR_OFF     5     /* the server is stopped on the PS3 */

typedef struct {
    /* Program hooks. */
    void (*set_leds)(void *ctx, uint8_t leds);    /* bit0 Num ... bit4 Kana */
    void *ctx;
    /* Called for each whole, checked request; writes the reply (status first). */
    size_t (*handle)(void *ctx, const uint8_t *req, size_t len, uint8_t *reply, size_t cap);
    /* receive */
    uint8_t msg[BT_MAX_MSG + 8];
    size_t bits;                /* bits collected into msg */
    int receiving;
    int pending;                /* a whole request waits in msg for its answer (after the sync) */
    size_t pending_len;
    uint16_t pending_tag;
    size_t partial;             /* good symbols of a cut-short message (for RESUME), or 0 */
    uint8_t next_seq;
    uint32_t last_state_mods;   /* last report seen (to skip repeats of the same state) */
    uint8_t last_keys[6];
    int last_nkeys;
    /* transmit: nibbles waiting for the lights */
    uint8_t tx[2 * (BT_MAX_REPLY + BT_MAX_REPLY / BT_BLOCK + 16)];
    size_t tx_len, tx_pos;
    uint8_t leds;               /* last value written */
    unsigned interval_ms;       /* between light updates */
    uint32_t last_tx_ms;
    uint8_t reply[BT_MAX_REPLY];
    size_t reply_len;
    uint16_t reply_tag;
    unsigned requests, bad;
} btlink_t;

void btlink_init(btlink_t *b, void (*set_leds)(void *, uint8_t), void *ctx,
                 size_t (*handle)(void *, const uint8_t *, size_t, uint8_t *, size_t));
/* One keyboard report as the PS3 reports it: modifier byte and the pressed keys (HID usage codes). */
void btlink_report(btlink_t *b, uint8_t mods, const uint8_t *keys, int nkeys);
/* Call often (every main-loop pass): sends the next light update when it is due. */
void btlink_tick(btlink_t *b, uint32_t now_ms);
int btlink_busy(const btlink_t *b);          /* receiving or still sending */

/* Shared with tests and the PC side's description. */
int bt_key_index(uint8_t usage);             /* 0..47, or -1 for keys that never carry data */
uint8_t bt_key_usage(int index);
uint16_t bt_crc16(const uint8_t *p, size_t n);
uint8_t bt_crc8(uint8_t crc, const uint8_t *p, size_t n);
