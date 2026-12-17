/* PS3 USB Bluetooth adapter driver for the Bluetooth adapter link: see ps3_btusb.h.
 *
 * Bluetooth's USB transport (Core specification, Vol 4 Part B): HCI commands go
 * to the control endpoint as a class request (bmRequestType 0x20, bRequest 0),
 * events come from the interrupt IN endpoint, ACL data uses the bulk endpoints,
 * all on interface 0. The system's USB thread calls attach/detach and the
 * transfer callbacks, which only queue bytes; the main loop does the rest.
 *
 * Any standard adapter is taken: one whose first interface is the Bluetooth
 * class (0xE0, subclass 1, protocol 1), the generic kind that needs no driver of
 * its own (CSR8510 "Bluetooth 4.0" dongles, 0a12:0001, are the common one).
 * Broadcom BCM20702 adapters (0a5c:21e8, ASUS USB-BT400 0b05:17cb) label
 * themselves vendor-specific, so they are also taken by id. Adapters that need a
 * firmware download (most Realtek and Intel ones) answer nothing and the TV says
 * so. The PS3's own Bluetooth belongs to the system and is never offered here. */
#include <ppu-types.h>
#include <usb/usb.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/time.h>

#include "ps3_btusb.h"
#include "btadapter.h"

#define EV_SIZE  64
#define ACL_IN   1024
#define ACL_OUT  1100
#define CMD_SIZE 264

enum { ST_NONE, ST_ATTACHED, ST_READY, ST_FAILED };

static volatile int state = ST_NONE;
static volatile s32 dev = -1;
static s32 ctrl_pipe = -1, int_pipe = -1, in_pipe = -1, out_pipe = -1;
static u8 config_value = 1;
static u8 *ev_buf, *acl_in_buf, *acl_out_buf, *cmd_buf;
static usbDeviceRequest cmd_req;
static volatile int cmd_done, out_done;
static volatile s32 cmd_result, out_result, out_count;
static char pin[8];

static uint32_t now_ms(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (uint32_t)((uint64_t)tv.tv_sec * 1000u + (uint64_t)tv.tv_usec / 1000u);
}

/* ------------------------------------------------------------ USB thread */

static void ev_cb(s32 result, s32 count, void *arg) {
    (void)arg;
    if (state != ST_READY) return;
    if (result == 0 && count > 0) bta_rx_event_bytes(ev_buf, (size_t)count);
    usbInterruptTransfer(int_pipe, ev_buf, EV_SIZE, ev_cb, NULL);
}

static void acl_cb(s32 result, s32 count, void *arg) {
    (void)arg;
    if (state != ST_READY) return;
    if (result == 0 && count > 0) bta_rx_acl_bytes(acl_in_buf, (size_t)count);
    usbBulkTransfer(in_pipe, acl_in_buf, ACL_IN, acl_cb, NULL);
}

static void cmd_cb(s32 result, s32 count, void *arg) {
    (void)count; (void)arg;
    cmd_result = result;
    __sync_synchronize();
    cmd_done = 1;
}

static void out_cb(s32 result, s32 count, void *arg) {
    (void)arg;
    out_result = result;
    out_count = count;
    __sync_synchronize();
    out_done = 1;
}

static s32 ldd_probe_by_id(s32 dev_id) {
    (void)dev_id;
    return USB_PROBE_SUCCEEDED; /* registered for the listed adapters only */
}

/* Any device: only a standard Bluetooth adapter (first interface E0/01/01) is taken. */
static s32 ldd_probe_class(s32 dev_id) {
    usbInterfaceDescriptor *id = usbScanStaticDescriptor(dev_id, NULL, USB_DESCRIPTOR_TYPE_INTERFACE);
    if (id && id->bInterfaceClass == 0xE0 && id->bInterfaceSubClass == 0x01 && id->bInterfaceProtocol == 0x01)
        return USB_PROBE_SUCCEEDED;
    return USB_PROBE_FAILED;
}

static s32 ldd_attach(s32 dev_id) {
    if (dev >= 0) return USB_ATTACH_FAILED; /* one adapter at a time */
    usbConfigurationDescriptor *cd = usbScanStaticDescriptor(dev_id, NULL, USB_DESCRIPTOR_TYPE_CONFIG);
    if (!cd) return USB_ATTACH_FAILED;
    config_value = cd->bConfigurationValue;
    usbEndpointDescriptor *int_ep = NULL, *in_ep = NULL, *out_ep = NULL;
    void *p = cd;
    /* Interface 0's endpoints come first; interface 1 (audio) has only isochronous ones. */
    while ((p = usbScanStaticDescriptor(dev_id, p, USB_DESCRIPTOR_TYPE_ENDPOINT)) != NULL) {
        usbEndpointDescriptor *ep = p;
        u8 type = ep->bmAttributes & USB_ENDPOINT_TRANSFER_TYPE_BITS;
        int is_in = (ep->bEndpointAddress & USB_ENDPOINT_DIRECTION_IN) != 0;
        if (type == USB_ENDPOINT_TRANSFER_TYPE_INTERRUPT && is_in) { if (!int_ep) int_ep = ep; }
        else if (type == USB_ENDPOINT_TRANSFER_TYPE_BULK && is_in) { if (!in_ep) in_ep = ep; }
        else if (type == USB_ENDPOINT_TRANSFER_TYPE_BULK) { if (!out_ep) out_ep = ep; }
    }
    if (!int_ep || !in_ep || !out_ep) return USB_ATTACH_FAILED;
    ctrl_pipe = usbOpenPipe(dev_id, NULL);
    int_pipe = usbOpenPipe(dev_id, int_ep);
    in_pipe = usbOpenPipe(dev_id, in_ep);
    out_pipe = usbOpenPipe(dev_id, out_ep);
    if (ctrl_pipe < 0 || int_pipe < 0 || in_pipe < 0 || out_pipe < 0) return USB_ATTACH_FAILED;
    dev = dev_id;
    __sync_synchronize();
    state = ST_ATTACHED; /* the main loop sets it up */
    return USB_ATTACH_SUCCEEDED;
}

static s32 ldd_detach(s32 dev_id) {
    if (dev_id != dev) return USB_DETACH_SUCCEEDED;
    state = ST_NONE;
    dev = -1;
    ctrl_pipe = int_pipe = in_pipe = out_pipe = -1; /* the system closes the pipes */
    bta_unplugged();
    return USB_DETACH_SUCCEEDED;
}

static usbLddOps ldd_any = {"oracle_bt", ldd_probe_class, ldd_attach, ldd_detach};
static usbLddOps ldd_bcm = {"oracle_bt_bcm", ldd_probe_by_id, ldd_attach, ldd_detach};
static usbLddOps ldd_asus = {"oracle_bt_bt400", ldd_probe_by_id, ldd_attach, ldd_detach};

/* ------------------------------------------------------------- main loop */

static int wait_flag(volatile int *flag, uint32_t ms) {
    uint32_t t0 = now_ms();
    while (!*flag) {
        if (now_ms() - t0 > ms || (state != ST_READY && state != ST_ATTACHED)) return -1;
        usleep(200);
    }
    return 0;
}

static int control(u8 type, u8 request, u16 value, u16 index, const u8 *data, u16 len) {
    if (len > CMD_SIZE) return -1;
    cmd_req.bmRequestType = type;
    cmd_req.bRequest = request;
    cmd_req.wValue = value;   /* host order: the system puts them on the wire */
    cmd_req.wIndex = index;
    cmd_req.wLength = len;
    if (data && len) memcpy(cmd_buf, data, len);
    cmd_done = 0;
    __sync_synchronize();
    if (usbControlTransfer(ctrl_pipe, &cmd_req, len ? cmd_buf : NULL, cmd_cb, NULL) != 0) return -1;
    if (wait_flag(&cmd_done, 1000) != 0) return -1;
    return cmd_result == 0 ? 0 : -1;
}

static int hw_send_cmd(const uint8_t *p, size_t n) {
    if (state != ST_READY) return -1;
    return control(0x20, 0x00, 0, 0, p, (u16)n); /* HCI command: class request to interface 0 */
}

static int hw_send_acl(const uint8_t *p, size_t n) {
    if (state != ST_READY || n > ACL_OUT) return -1;
    memcpy(acl_out_buf, p, n);
    out_done = 0;
    __sync_synchronize();
    if (usbBulkTransfer(out_pipe, acl_out_buf, (s32)n, out_cb, NULL) != 0) return -1;
    if (wait_flag(&out_done, 2000) != 0) return -1;
    return out_result == 0 && out_count == (s32)n ? 0 : -1;
}

static void hw_wait(void) {
    usleep(200); /* the USB thread delivers in the meantime */
}

static const bta_hw_t hw = {hw_send_cmd, hw_send_acl, hw_wait, now_ms};

void btusb_poll(void) {
    if (state == ST_ATTACHED) {
        if (control(0x00, USB_REQUEST_SET_CONFIGURATION, config_value, 0, NULL, 0) != 0) {
            state = ST_FAILED;
            return;
        }
        state = ST_READY;
        __sync_synchronize();
        bta_start(&hw, "PS3 oracle", pin);
        if (usbInterruptTransfer(int_pipe, ev_buf, EV_SIZE, ev_cb, NULL) != 0 ||
            usbBulkTransfer(in_pipe, acl_in_buf, ACL_IN, acl_cb, NULL) != 0) {
            state = ST_FAILED;
            return;
        }
    }
    bta_poll();
}

int btusb_start(void) {
    /* A PIN in case the PC asks to pair; shown on the TV. */
    snprintf(pin, sizeof(pin), "%04u", (unsigned)((now_ms() * 2654435761u) >> 7) % 10000u);
    if (usbAllocateMemory((void **)&ev_buf, EV_SIZE) != 0 || usbAllocateMemory((void **)&acl_in_buf, ACL_IN) != 0 ||
        usbAllocateMemory((void **)&acl_out_buf, ACL_OUT) != 0 || usbAllocateMemory((void **)&cmd_buf, CMD_SIZE) != 0)
        return -1;
    int ok = 0;
    ok += usbRegisterLdd(&ldd_any) == 0;
    ok += usbRegisterExtraLdd(&ldd_bcm, 0x0a5c, 0x21e8) == 0;
    ok += usbRegisterExtraLdd(&ldd_asus, 0x0b05, 0x17cb) == 0;
    return ok ? 0 : -1;
}

void btusb_stop(void) {
    state = ST_NONE;
    usbUnregisterLdd(&ldd_any);
    usbUnregisterExtraLdd(&ldd_bcm);
    usbUnregisterExtraLdd(&ldd_asus);
}
