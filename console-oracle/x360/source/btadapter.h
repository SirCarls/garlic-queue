/* Bluetooth adapter link: the USB link's bytes (oracle/link.h) carried over a USB
 * Bluetooth adapter plugged into the console, instead of a PL2303 cable. The PC
 * connects to it as an ordinary Bluetooth serial port (RFCOMM channel 1;
 * tools/usb_bridge.py --bluetooth), so the PC needs no special set-up.
 *
 * This file is the part both consoles share: a small Bluetooth host (HCI, L2CAP,
 * RFCOMM) that only answers: the console is visible and connectable, accepts one
 * PC at a time and opens one serial channel. The USB side (one adapter's control,
 * interrupt and bulk endpoints) is in oracle/ps3_btusb.c on the PS3 and in the
 * libxenon driver the builder adds on the 360.
 *
 * Written from the Bluetooth Core specification (HCI over USB, L2CAP basic mode)
 * and the RFCOMM specification (a subset of 3GPP TS 07.10 with credit-based flow
 * control). No outside code.
 *
 * Security: no pairing is required (the PC's own default for a serial port).
 * If the PC asks to pair, the console answers with the PIN shown on the TV.
 * The API key is checked on every request, as over the network and the cable;
 * like the network link, the radio traffic isn't encrypted unless the PC pairs. */
#pragma once
#include <stddef.h>
#include <stdint.h>

#define BTA_RFCOMM_CHANNEL 1

typedef struct {
    /* One HCI command packet (opcode, length, parameters) to the adapter's control
     * endpoint. Returns 0 when it was sent. */
    int (*send_cmd)(const uint8_t *pkt, size_t n);
    /* One HCI ACL packet (4-byte header and data) to the adapter's bulk OUT endpoint. */
    int (*send_acl)(const uint8_t *pkt, size_t n);
    /* Lets USB transfers finish while the host waits: sleeps briefly (PS3) or polls USB (360). */
    void (*wait)(void);
    uint32_t (*now_ms)(void);
} bta_hw_t;

/* An adapter was plugged in and its endpoints are open: start from scratch.
 * name is what the PC lists; pin is used only if the PC asks to pair (4-16 digits). */
void bta_start(const bta_hw_t *hw, const char *name, const char *pin);
void bta_unplugged(void);

/* Bytes from the adapter, from the USB thread or callback (one producer each). */
void bta_rx_event_bytes(const uint8_t *p, size_t n);  /* interrupt IN endpoint */
void bta_rx_acl_bytes(const uint8_t *p, size_t n);    /* bulk IN endpoint */

/* Main loop only. */
void bta_poll(void);
int bta_ready(void);                         /* a PC has the serial channel open */
size_t bta_read(uint8_t *buf, size_t max);   /* serial bytes from the PC (never blocks) */
int bta_write(const uint8_t *p, size_t n);   /* 0 when everything was sent */
const char *bta_status(void);                /* one line for the TV */

/* For tests: the adapter's state as a small number (see BTA_ST_* in btadapter.c). */
int bta_state(void);
