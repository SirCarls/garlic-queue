/* Added by the oracle builder (console oracle, MIT licence): a USB Bluetooth
 * adapter as raw HCI, for the Bluetooth adapter link (oracle/btadapter.c in the
 * oracle's sources). The builder copies this file into libxenon as
 * drivers/usb/usbbt.c and lists it in the driver table (usbdevs.c).
 *
 * Bluetooth's USB transport (Core specification, Vol 4 Part B): HCI commands go
 * to the control endpoint as a class request (bmRequestType 0x20, bRequest 0),
 * events come from the interrupt IN endpoint and ACL data uses the bulk
 * endpoints, all on interface 0. Received bytes go straight to the program's
 * hooks (called from usb_do_poll, on the program's own thread); sending is
 * synchronous, like the serial driver's. Only adapters that work without a
 * firmware download are useful: CSR8510-based dongles (0a12:0001) and Broadcom
 * BCM20702 ones (0a5c:21e8, ASUS USB-BT400 0b05:17cb). */
#ifndef _CFE_
#include <stdio.h>
#include <time.h>
#include <memory.h>
#include <stdint.h>
#include "usbhack.h"
#include "lib_malloc.h"
#include "lib_queue.h"
#else
#include "cfe.h"
#endif

#include "usbchap9.h"
#include "usbd.h"

#define BT_CACHE_ALIGN 32
#define BT_BUFF_ALIGN  16
#define BT_ALIGN(n, a) (((n) + ((a) - 1)) & ~((a) - 1))
#define bt_dma_alloc(n) (KMALLOC(BT_ALIGN((n), BT_CACHE_ALIGN), BT_BUFF_ALIGN))
#define bt_dma_free(p)  (KFREE(p))

#define BT_ACL_IN 512

void (*usbbt_event_hook)(const uint8_t *data, int len) = 0;
void (*usbbt_acl_hook)(const uint8_t *data, int len) = 0;

typedef struct {
    int intpipe, inpipe, outpipe;
    int intmps;
    uint8_t *intbuf, *inbuf;
} usbbt_softc_t;

static usbdev_t *usbbt_dev;

static int usbbt_attach(usbdev_t *dev, usb_driver_t *drv);
static int usbbt_detach(usbdev_t *dev);

usb_driver_t usbbt_driver = {
    "USB Bluetooth adapter",
    usbbt_attach,
    usbbt_detach
};

static int usbbt_gone(usbreq_t *ur) {
    return ur->ur_status == UR_ERR_CANCELLED || ur->ur_status == UR_ERR_DEVICENOTRESPONDING;
}

static int usbbt_event_callback(usbreq_t *ur) {
    if (usbbt_gone(ur)) { usb_free_request(ur); return 0; }
    if (ur->ur_status == 0 && ur->ur_xferred > 0 && usbbt_event_hook)
        usbbt_event_hook(ur->ur_buffer, ur->ur_xferred);
    usb_queue_request(ur);
    return 0;
}

static int usbbt_acl_callback(usbreq_t *ur) {
    if (usbbt_gone(ur)) { usb_free_request(ur); return 0; }
    if (ur->ur_status == 0 && ur->ur_xferred > 0 && usbbt_acl_hook)
        usbbt_acl_hook(ur->ur_buffer, ur->ur_xferred);
    usb_queue_request(ur);
    return 0;
}

static int usbbt_attach(usbdev_t *dev, usb_driver_t *drv) {
    usb_config_descr_t *cfgdscr = dev->ud_cfgdescr;
    usb_endpoint_descr_t *ep, *intdscr = NULL, *indscr = NULL, *outdscr = NULL;
    usbbt_softc_t *softc;
    usbreq_t *ur;
    int idx;

    dev->ud_drv = drv;
    dev->ud_private = NULL;
    if (cfgdscr == NULL || usbbt_dev != NULL) return 0;   /* one adapter at a time */

    /* Interface 0's endpoints come first; interface 1 (audio) has only isochronous ones. */
    for (idx = 0; (ep = usb_find_cfg_descr(dev, USB_ENDPOINT_DESCRIPTOR_TYPE, idx)) != NULL; idx++) {
        int type = ep->bmAttributes & USB_ENDPOINT_TYPE_MASK;
        int out = USB_ENDPOINT_DIR_OUT(ep->bEndpointAddress);
        if (type == USB_ENDPOINT_TYPE_INTERRUPT && !out) { if (!intdscr) intdscr = ep; }
        else if (type == USB_ENDPOINT_TYPE_BULK && !out) { if (!indscr) indscr = ep; }
        else if (type == USB_ENDPOINT_TYPE_BULK) { if (!outdscr) outdscr = ep; }
    }
    if (!intdscr || !indscr || !outdscr) {
        printf("USB Bluetooth adapter: endpoints missing\n");
        return 0;
    }

    softc = KMALLOC(sizeof(usbbt_softc_t), 0);
    if (softc == NULL) return 0;
    memset(softc, 0, sizeof(usbbt_softc_t));

    usb_set_configuration(dev, cfgdscr->bConfigurationValue);
    softc->intpipe = usb_open_pipe(dev, intdscr);
    softc->inpipe = usb_open_pipe(dev, indscr);
    softc->outpipe = usb_open_pipe(dev, outdscr);
    softc->intmps = GETUSBFIELD(intdscr, wMaxPacketSize);
    if (softc->intmps <= 0 || softc->intmps > 64) softc->intmps = 16;
    softc->intbuf = bt_dma_alloc(softc->intmps);
    softc->inbuf = bt_dma_alloc(BT_ACL_IN);
    if (softc->intpipe < 0 || softc->inpipe < 0 || softc->outpipe < 0 || !softc->intbuf || !softc->inbuf) {
        if (softc->intbuf) bt_dma_free(softc->intbuf);
        if (softc->inbuf) bt_dma_free(softc->inbuf);
        KFREE(softc);
        return 0;
    }
    dev->ud_private = softc;

    ur = usb_make_request(dev, softc->intpipe, softc->intbuf, softc->intmps, UR_FLAG_IN | UR_FLAG_SHORTOK);
    ur->ur_callback = usbbt_event_callback;
    usb_queue_request(ur);
    ur = usb_make_request(dev, softc->inpipe, softc->inbuf, BT_ACL_IN, UR_FLAG_IN | UR_FLAG_SHORTOK);
    ur->ur_callback = usbbt_acl_callback;
    usb_queue_request(ur);

    usbbt_dev = dev;
    printf("USB Bluetooth adapter connected\n");
    return 0;
}

static int usbbt_detach(usbdev_t *dev) {
    usbbt_softc_t *softc = dev->ud_private;
    if (usbbt_dev == dev) usbbt_dev = NULL;
    if (softc) {
        if (softc->intbuf) bt_dma_free(softc->intbuf);
        if (softc->inbuf) bt_dma_free(softc->inbuf);
        dev->ud_private = NULL;
        KFREE(softc);
    }
    return 0;
}

int usbbt_hook_ready(void) {
    return usbbt_dev != NULL && usbbt_dev->ud_private != NULL;
}

/* One HCI command packet to the control endpoint. 0 when it was sent. */
int usbbt_hook_cmd(const void *pkt, int len) {
    if (!usbbt_hook_ready() || len <= 0 || len > 3 + 255) return -1;
    return usb_std_request(usbbt_dev, 0x20, 0, 0, 0, (uint8_t *)pkt, len) == len ? 0 : -1;
}

/* One HCI ACL packet to the bulk OUT endpoint. 0 when it was sent. */
int usbbt_hook_acl(const void *pkt, int len) {
    usbbt_softc_t *softc;
    usbreq_t *ur;
    uint8_t *b;
    int sent;
    if (!usbbt_hook_ready() || len <= 0) return -1;
    softc = usbbt_dev->ud_private;
    b = bt_dma_alloc(len);
    if (b == NULL) return -1;
    memcpy(b, pkt, len);
    ur = usb_make_request(usbbt_dev, softc->outpipe, b, len, UR_FLAG_OUT);
    usb_sync_request(ur);
    sent = ur->ur_xferred;
    usb_free_request(ur);
    bt_dma_free(b);
    return sent == len ? 0 : -1;
}
