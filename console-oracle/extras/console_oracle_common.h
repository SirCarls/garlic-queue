/*
 * console_oracle_common.h — Shared C99 safety & non-IEEE console math helpers.
 */
#ifndef GARLIC_CONSOLE_ORACLE_COMMON_H
#define GARLIC_CONSOLE_ORACLE_COMMON_H

#include <stdint.h>
#include <string.h>

#define GARLIC_PS4_TITLE_ID   "GRLO00001"
#define GARLIC_PS4_PORT       8082
#define GARLIC_PS5_PORT       8084
#define GARLIC_PS2_LAN_PORT   8085
#define GARLIC_PS2_USB_DIR    "mass0:/GARLIC_PS2/"

static inline uint32_t garlic_ps2_r5900_sanitize_f32(uint32_t bits) {
    uint32_t sign = bits & 0x80000000u;
    uint32_t exp = (bits >> 23u) & 0xFFu;
    if (exp == 0u) return sign;
    if (exp == 0xFFu) return sign | 0x7F7FFFFFu;
    return bits;
}

static inline int garlic_console_is_private_v4(uint32_t ip_be_host) {
    uint32_t b0 = (ip_be_host >> 24u) & 0xFFu;
    uint32_t b1 = (ip_be_host >> 16u) & 0xFFu;
    if (b0 == 127u || b0 == 10u) return 1;
    if (b0 == 172u && b1 >= 16u && b1 <= 31u) return 1;
    if (b0 == 192u && b1 == 168u) return 1;
    return 0;
}

#endif
