/* console_oracle_common.h — Unified 10-Console Oracle Descriptors, Safety Guards & Math Helpers (C99). */
#ifndef GARLIC_CONSOLE_ORACLE_COMMON_H
#define GARLIC_CONSOLE_ORACLE_COMMON_H

#include <stdint.h>
#include "garlic_input_common.h"

typedef struct {
    const char *id;
    const char *arch;
    uint16_t    default_port;
    uint8_t     pointer_bits;
    uint8_t     big_endian;
    const char *safe_title_id;
} ConsoleTargetSpec;

static const ConsoleTargetSpec GARLIC_10_CONSOLES[10] = {
    {"x360",      "PPC32_Xenon_VMX128",    8080, 32, 1, "X360ORCL0"},
    {"ps3",       "Cell_PPU64_SPU_RSX",    8080, 64, 1, "GRLC00003"},
    {"ps2",       "MIPS_R5900_EE_VU_IOP",  8085, 32, 0, "GARLICPS2"},
    {"ps4",       "AMD_Jaguar_Orbis_x64",  8082, 64, 0, "GRLO00001"},
    {"ps5",       "AMD_Zen2_Prospero_x64", 8084, 64, 0, "GRLO00005"},
    {"xbox",      "Intel_P3_x86_32_x87",   8092, 32, 0, "XBOXORCL0"},
    {"wiiu",      "PPC32_Espresso_GX2",    8086, 32, 1, "WIIUORCL0"},
    {"switch",    "ARM64_Tegra_NVN",       8087, 64, 0, "SWCHORCL0"},
    {"dreamcast", "Hitachi_SH4_PVR2",      8088, 32, 0, "DCSTORCL0"},
    {"n64",       "MIPS_R4300i_RSP_RDP",   8090, 32, 1, "N64ORACL0"}
};

static inline int garlic_is_private_ipv4_host_order(uint32_t ip) {
    uint8_t a = (uint8_t)(ip >> 24);
    uint8_t b = (uint8_t)((ip >> 16) & 0xFFu);
    if (a == 127u || a == 10u) return 1;
    if (a == 172u && b >= 16u && b <= 31u) return 1;
    if (a == 192u && b == 168u) return 1;
    return 0;
}

static inline uint32_t garlic_ps2_r5900_clamp_f32_bits(uint32_t u) {
    uint32_t sign = u & 0x80000000u;
    uint32_t exp  = (u >> 23u) & 0xFFu;
    if (exp == 0u) return sign; /* FTZ subnormal */
    if (exp == 0xFFu) return sign | 0x7F7FFFFFu; /* No NaN/Inf -> +/-FLT_MAX */
    return u;
}

#endif
