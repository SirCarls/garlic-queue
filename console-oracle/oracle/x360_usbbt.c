/* Added by the oracle builder (console oracle, MIT licence): a USB Bluetooth
 * adapter as raw HCI, for the Bluetooth adapter link (oracle/btadapter.c).
 *
 * Memory & safety hardening:
 * - Refcounted softc lifetime (refs): usbbt_detach() never frees DMA buffers
 *   while IN usbreq_t transfers are still queued (fixes Use-After-Free on unplug).
 * - Pre-allocates a reusable BT_ACL_OUT (1100 B) DMA buffer in softc instead of
 *   calling bt_dma_alloc()/bt_dma_free() on every single ACL packet (prevents
 *   libxenon KMALLOC heap fragmentation under long oracle bursts).
 * - Checks usb_make_request() != NULL on every call and bounds ur_xferred against
 *   buffer sizes before calling hooks.
 */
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

#define BT_ACL_IN  512
#define BT_ACL_OUT 1100

void (*usbbt_event_hook)(const uint8_t *data, int len) = 0;
void (*usbbt_acl_hook)(const uint8_t *data, int len) = 0;

typedef struct {
    int intpipe, inpipe, outpipe;
    int intmps;
    int detached;
    int refs; /* 1 for attach + 1 per active queued IN transfer */
    uint8_t *intbuf, *inbuf, *outbuf;
} usbbt_softc_t;

static usbdev_t *usbbt_dev;

static int usbbt_attach(usbdev_t *dev, usb_driver_t *drv);
static int usbbt_detach(usbdev_t *dev);

usb_driver_t usbbt_driver = {
    "USB Bluetooth adapter",
    usbbt_attach,
    usbbt_detach
};

static void softc_release(usbbt_softc_t *softc) {
    if (!softc) return;
    if (--softc->refs > 0) return;
    if (softc->intbuf) bt_dma_free(softc->intbuf);
    if (softc->inbuf) bt_dma_free(softc->inbuf);
    if (softc->outbuf) bt_dma_free(softc->outbuf);
    KFREE(softc);
}

static int usbbt_gone(usbreq_t *ur) {
    return ur->ur_status == UR_ERR_CANCELLED || ur->ur_status == UR_ERR_DEVICENOTRESPONDING;
}

static int usbbt_event_callback(usbreq_t *ur) {
    usbbt_softc_t *softc = (usbbt_softc_t *)ur->ur_ref;
    if (!softc || softc->detached || usbbt_gone(ur)) {
        usb_free_request(ur);
        softc_release(softc);
        return 0;
    }
    if (ur->ur_status == 0 && ur->ur_xferred > 0 && usbbt_event_hook) {
        int n = ur->ur_xferred > softc->intmps ? softc->intmps : ur->ur_xferred;
        usbbt_event_hook(ur->ur_buffer, n);
    }
    usb_queue_request(ur);
    return 0;
}

static int usbbt_acl_callback(usbreq_t *ur) {
    usbbt_softc_t *softc = (usbbt_softc_t *)ur->ur_ref;
    if (!softc || softc->detached || usbbt_gone(ur)) {
        usb_free_request(ur);
        softc_release(softc);
        return 0;
    }
    if (ur->ur_status == 0 && ur->ur_xferred > 0 && usbbt_acl_hook) {
        int n = ur->ur_xferred > BT_ACL_IN ? BT_ACL_IN : ur->ur_xferred;
        usbbt_acl_hook(ur->ur_buffer, n);
    }
    usb_queue_request(ur);
    return 0;
}

static int usbbt_attach(usbdev_t *dev, usb_driver_t *drv) {
    usb_config_descr_t *cfgdscr = dev->ud_cfgdescr;
    usb_endpoint_descr_t *ep, *intdscr = NULL, *indscr = NULL, *outdscr = NULL;
    usbbt_softc_t *softc;
    usbreq_t *ur_ev, *ur_acl;
    int idx;

    dev->ud_drv = drv;
    dev->ud_private = NULL;
    if (cfgdscr == NULL || usbbt_dev != NULL) return 0;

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
    softc->refs = 1;

    usb_set_configuration(dev, cfgdscr->bConfigurationValue);
    softc->intpipe = usb_open_pipe(dev, intdscr);
    softc->inpipe = usb_open_pipe(dev, indscr);
    softc->outpipe = usb_open_pipe(dev, outdscr);
    softc->intmps = GETUSBFIELD(intdscr, wMaxPacketSize);
    if (softc->intmps <= 0 || softc->intmps > 64) softc->intmps = 16;
    softc->intbuf = bt_dma_alloc(softc->intmps);
    softc->inbuf = bt_dma_alloc(BT_ACL_IN);
    softc->outbuf = bt_dma_alloc(BT_ACL_OUT);
    if (softc->intpipe < 0 || softc->inpipe < 0 || softc->outpipe < 0 ||
        !softc->intbuf || !softc->inbuf || !softc->outbuf) {
        softc_release(softc);
        return 0;
    }

    ur_ev = usb_make_request(dev, softc->intpipe, softc->intbuf, softc->intmps, UR_FLAG_IN | UR_FLAG_SHORTOK);
    ur_acl = usb_make_request(dev, softc->inpipe, softc->inbuf, BT_ACL_IN, UR_FLAG_IN | UR_FLAG_SHORTOK);
    if (!ur_ev || !ur_acl) {
        if (ur_ev) usb_free_request(ur_ev);
        if (ur_acl) usb_free_request(ur_acl);
        softc_release(softc);
        return 0;
    }

    dev->ud_private = softc;
    softc->refs += 2;
    ur_ev->ur_ref = softc;
    ur_ev->ur_callback = usbbt_event_callback;
    usb_queue_request(ur_ev);

    ur_acl->ur_ref = softc;
    ur_acl->ur_callback = usbbt_acl_callback;
    usb_queue_request(ur_acl);

    usbbt_dev = dev;
    printf("USB Bluetooth adapter connected\n");
    return 0;
}

static int usbbt_detach(usbdev_t *dev) {
    usbbt_softc_t *softc = dev->ud_private;
    if (usbbt_dev == dev) usbbt_dev = NULL;
    if (softc) {
        softc->detached = 1;
        dev->ud_private = NULL;
        softc_release(softc);
    }
    return 0;
}

int usbbt_hook_ready(void) {
    if (usbbt_dev == NULL || usbbt_dev->ud_private == NULL) return 0;
    usbbt_softc_t *softc = usbbt_dev->ud_private;
    return !softc->detached;
}

int usbbt_hook_cmd(const void *pkt, int len) {
    if (!usbbt_hook_ready() || !pkt || len <= 0 || len > 3 + 255) return -1;
    return usb_std_request(usbbt_dev, 0x20, 0, 0, 0, (uint8_t *)pkt, len) == len ? 0 : -1;
}

int usbbt_hook_acl(const void *pkt, int len) {
    usbbt_softc_t *softc;
    usbreq_t *ur;
    int sent;
    if (!usbbt_hook_ready() || !pkt || len <= 0 || len > BT_ACL_OUT) return -1;
    softc = usbbt_dev->ud_private;
    if (!softc || !softc->outbuf) return -1;
    memcpy(softc->outbuf, pkt, (size_t)len);
    ur = usb_make_request(usbbt_dev, softc->outpipe, softc->outbuf, len, UR_FLAG_OUT);
    if (!ur) return -1;
    usb_sync_request(ur);
    sent = ur->ur_xferred;
    usb_free_request(ur);
    return sent == len ? 0 : -1;
}
