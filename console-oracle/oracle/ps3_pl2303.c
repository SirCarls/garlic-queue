/* PS3 PL2303 USB-serial driver for the USB link: see ps3_pl2303.h.
 *
 * The set-up requests follow the Linux pl2303 driver (drivers/usb/serial/pl2303.c,
 * reference only): the vendor "magic" reads and writes, then the CDC line
 * coding (baud, 8N1). The system's USB thread calls attach/detach and the
 * transfer callbacks; the main loop does the set-up, so nothing here blocks the
 * USB thread. Only the PL2303 HX/TA family (067b:2303) is supported. */
#include <ppu-types.h>
#include <usb/usb.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/time.h>

#include "ps3_pl2303.h"

#define PL_VID 0x067b
#define PL_PID 0x2303
#define RX_RING 16384
#define IN_SIZE 256
#define OUT_SIZE 4096

enum { ST_NONE, ST_ATTACHED, ST_READY, ST_FAILED };

static volatile int state = ST_NONE;
static volatile s32 dev = -1;
static s32 ctrl_pipe = -1, in_pipe = -1, out_pipe = -1;
static u8 config_value = 1, is_hx = 1;
static uint32_t line_baud = 921600;
static u8 *in_buf, *out_buf, *ctl_buf;
static usbDeviceRequest ctl_req;
static volatile int ctl_done, out_done;
static volatile s32 ctl_result, out_result, out_count;
static volatile int in_running;
static char status_line[80] = "no PL2303 cable (optional; see the README)";

static u8 rx_ring[RX_RING];
static volatile u32 rx_head, rx_tail, rx_dropped;

static uint32_t now_ms(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (uint32_t)((uint64_t)tv.tv_sec * 1000u + (uint64_t)tv.tv_usec / 1000u);
}

/* ------------------------------------------------------------ USB thread */

static void in_done(s32 result, s32 count, void *arg) {
    (void)arg;
    if (state != ST_READY) { in_running = 0; return; }
    if (result == 0 && count > 0) {
        for (s32 i = 0; i < count; i++) {
            if (rx_head - rx_tail >= RX_RING) { rx_dropped++; break; } /* the link resends what is lost */
            rx_ring[rx_head % RX_RING] = in_buf[i];
            __sync_synchronize();
            rx_head++;
        }
    }
    if (usbBulkTransfer(in_pipe, in_buf, IN_SIZE, in_done, NULL) != 0) in_running = 0;
}

static void ctl_cb(s32 result, s32 count, void *arg) {
    (void)count; (void)arg;
    ctl_result = result;
    __sync_synchronize();
    ctl_done = 1;
}

static void out_cb(s32 result, s32 count, void *arg) {
    (void)arg;
    out_result = result;
    out_count = count;
    __sync_synchronize();
    out_done = 1;
}

static s32 ldd_probe(s32 dev_id) {
    (void)dev_id;
    return USB_PROBE_SUCCEEDED; /* registered for 067b:2303 only */
}

static s32 ldd_attach(s32 dev_id) {
    if (dev >= 0) return USB_ATTACH_FAILED; /* one adapter at a time */
    usbDeviceDescriptor *dd = usbScanStaticDescriptor(dev_id, NULL, USB_DESCRIPTOR_TYPE_DEVICE);
    usbConfigurationDescriptor *cd = usbScanStaticDescriptor(dev_id, NULL, USB_DESCRIPTOR_TYPE_CONFIG);
    if (!dd || !cd) return USB_ATTACH_FAILED;
    is_hx = dd->bMaxPacketSize0 == 0x40;
    config_value = cd->bConfigurationValue;
    usbEndpointDescriptor *in_ep = NULL, *out_ep = NULL;
    void *p = cd;
    while ((p = usbScanStaticDescriptor(dev_id, p, USB_DESCRIPTOR_TYPE_ENDPOINT)) != NULL) {
        usbEndpointDescriptor *ep = p;
        if ((ep->bmAttributes & USB_ENDPOINT_TRANSFER_TYPE_BITS) != USB_ENDPOINT_TRANSFER_TYPE_BULK) continue;
        if (ep->bEndpointAddress & USB_ENDPOINT_DIRECTION_IN) { if (!in_ep) in_ep = ep; }
        else if (!out_ep) out_ep = ep;
    }
    if (!in_ep || !out_ep) return USB_ATTACH_FAILED;
    ctrl_pipe = usbOpenPipe(dev_id, NULL);
    in_pipe = usbOpenPipe(dev_id, in_ep);
    out_pipe = usbOpenPipe(dev_id, out_ep);
    if (ctrl_pipe < 0 || in_pipe < 0 || out_pipe < 0) return USB_ATTACH_FAILED;
    dev = dev_id;
    __sync_synchronize();
    state = ST_ATTACHED; /* the main loop sets it up */
    return USB_ATTACH_SUCCEEDED;
}

static s32 ldd_detach(s32 dev_id) {
    if (dev_id != dev) return USB_DETACH_SUCCEEDED;
    state = ST_NONE;
    dev = -1;
    ctrl_pipe = in_pipe = out_pipe = -1; /* the system closes the pipes */
    return USB_DETACH_SUCCEEDED;
}

static usbLddOps ldd = {"oracle_pl2303", ldd_probe, ldd_attach, ldd_detach};

/* ------------------------------------------------------------- main loop */

static int ctl(u8 type, u8 request, u16 value, u16 index, const u8 *data, u16 len) {
    if (len > 64) return -1;
    ctl_req.bmRequestType = type;
    ctl_req.bRequest = request;
    ctl_req.wValue = value;   /* host order: the system puts them on the wire */
    ctl_req.wIndex = index;
    ctl_req.wLength = len;
    if (data && len) memcpy(ctl_buf, data, len);
    ctl_done = 0;
    __sync_synchronize();
    if (usbControlTransfer(ctrl_pipe, &ctl_req, len ? ctl_buf : NULL, ctl_cb, NULL) != 0) return -1;
    uint32_t t0 = now_ms();
    while (!ctl_done) {
        if (now_ms() - t0 > 1000 || state == ST_NONE) return -1;
        usleep(200);
    }
    return ctl_result == 0 ? 0 : -1;
}

static int vendor_read(u16 value) { return ctl(0xC0, 0x01, value, 0, NULL, 1); }
static int vendor_write(u16 value, u16 index) { return ctl(0x40, 0x01, value, index, NULL, 0); }

static int set_up(void) {
    if (ctl(0x00, USB_REQUEST_SET_CONFIGURATION, config_value, 0, NULL, 0) != 0) return -1;
    /* Prolific's undocumented start-up sequence, as the Linux driver sends it. */
    int bad = 0;
    bad |= vendor_read(0x8484);
    bad |= vendor_write(0x0404, 0);
    bad |= vendor_read(0x8484);
    bad |= vendor_read(0x8383);
    bad |= vendor_read(0x8484);
    bad |= vendor_write(0x0404, 1);
    bad |= vendor_read(0x8484);
    bad |= vendor_read(0x8383);
    bad |= vendor_write(0, 1);
    bad |= vendor_write(1, 0);
    bad |= vendor_write(2, is_hx ? 0x44 : 0x24);
    if (bad) return -1;
    /* CDC SET_LINE_CODING: baud (little-endian), 1 stop bit, no parity, 8 data bits. */
    u8 coding[7] = {(u8)line_baud, (u8)(line_baud >> 8), (u8)(line_baud >> 16), (u8)(line_baud >> 24), 0, 0, 8};
    if (ctl(0x21, 0x20, 0, 0, coding, 7) != 0) return -1;
    if (ctl(0x21, 0x22, 0x0003, 0, NULL, 0) != 0) return -1; /* DTR and RTS on */
    return 0;
}

void pl2303_poll(void) {
    if (state == ST_ATTACHED) {
        if (set_up() != 0) {
            state = ST_FAILED;
            snprintf(status_line, sizeof(status_line), "PL2303 cable found but set-up failed; replug it");
            return;
        }
        rx_head = rx_tail = 0;
        state = ST_READY;
        __sync_synchronize();
        in_running = 1;
        if (usbBulkTransfer(in_pipe, in_buf, IN_SIZE, in_done, NULL) != 0) {
            in_running = 0;
            state = ST_FAILED;
            snprintf(status_line, sizeof(status_line), "PL2303 cable found but reading failed; replug it");
            return;
        }
        snprintf(status_line, sizeof(status_line), "PL2303 cable connected (%u baud)", (unsigned)line_baud);
    } else if (state == ST_NONE && dev < 0) {
        snprintf(status_line, sizeof(status_line), "no PL2303 cable (optional; see the README)");
    }
}

int pl2303_ready(void) {
    return state == ST_READY;
}

size_t pl2303_read(uint8_t *buf, size_t max) {
    size_t n = 0;
    while (n < max && rx_tail != rx_head) {
        __sync_synchronize();
        buf[n++] = rx_ring[rx_tail % RX_RING];
        rx_tail++;
    }
    return n;
}

int pl2303_write(const uint8_t *p, size_t n) {
    while (n) {
        if (state != ST_READY) return -1;
        size_t k = n < OUT_SIZE ? n : OUT_SIZE;
        memcpy(out_buf, p, k);
        out_done = 0;
        __sync_synchronize();
        if (usbBulkTransfer(out_pipe, out_buf, (s32)k, out_cb, NULL) != 0) return -1;
        uint32_t t0 = now_ms();
        while (!out_done) {
            if (now_ms() - t0 > 2000 || state != ST_READY) return -1;
            usleep(100);
        }
        if (out_result != 0 || out_count != (s32)k) return -1;
        p += k;
        n -= k;
    }
    return 0;
}

const char *pl2303_status(void) {
    return status_line;
}

int pl2303_start(uint32_t baud) {
    line_baud = baud; /* the caller has run usbInit() */
    if (usbAllocateMemory((void **)&in_buf, IN_SIZE) != 0 || usbAllocateMemory((void **)&out_buf, OUT_SIZE) != 0 ||
        usbAllocateMemory((void **)&ctl_buf, 64) != 0) {
        snprintf(status_line, sizeof(status_line), "USB link unavailable (no USB memory)");
        return -1;
    }
    if (usbRegisterExtraLdd(&ldd, PL_VID, PL_PID) != 0) {
        snprintf(status_line, sizeof(status_line), "USB link unavailable (driver registration failed)");
        return -1;
    }
    return 0;
}

void pl2303_stop(void) {
    state = ST_NONE;
    usbUnregisterExtraLdd(&ldd); /* the caller runs usbEnd() */
}
