/* PS3 only: the USB side of the Bluetooth adapter link (oracle/btadapter.h).
 * Finds a supported USB Bluetooth adapter through the system's USB driver
 * interface (PSL1GHT usb/usb.h, the LDD API) and connects its endpoints to the
 * shared Bluetooth host. Call usbInit() first; read, write and status go through
 * bta_* in btadapter.h. */
#pragma once

int btusb_start(void);   /* call once at start-up, after usbInit(); 0 = registered */
void btusb_stop(void);   /* before usbEnd() */
void btusb_poll(void);   /* call from the main loop: sets up a newly plugged adapter, runs the host */
