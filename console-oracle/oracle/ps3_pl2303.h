/* PS3 only: a minimal driver for a Prolific PL2303 USB-serial adapter (USB id
 * 067b:2303), used as the console end of the USB link (oracle/link.h). Built on
 * the system's USB driver interface (PSL1GHT usb/usb.h, the LDD API). */
#pragma once
#include <stddef.h>
#include <stdint.h>

int pl2303_start(uint32_t baud);  /* call once at start-up, after usbInit(); 0 = registered */
void pl2303_stop(void);
void pl2303_poll(void);           /* call from the main loop: finishes setting up a newly plugged adapter */
int pl2303_ready(void);           /* an adapter is plugged in and set up */
size_t pl2303_read(uint8_t *buf, size_t max);       /* bytes received so far (never blocks) */
int pl2303_write(const uint8_t *p, size_t n);       /* 0 when everything was sent */
const char *pl2303_status(void);  /* one line for the TV */
