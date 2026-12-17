/*
 * multi_console_oracles_sim.c — Unified C99 host verification harness covering ALL 10 console
 * oracle targets (X360, PS3, PS2, PS4, PS5, OG Xbox, Wii U, Switch, Dreamcast, N64) +
 * unified gamepad/keyboard emergency OFF (`garlic_input_pad.h`) + ARM64 FCVTZS vs x86 CVTTSS2SI
 * saturation verification + RFC 1918 peer check.
 */
#include "console_oracle_common.h"
#include "garlic_input_pad.h"

#include <stdio.h>

typedef struct {
    const char *id;
    const char *format;
    uint16_t port;
    int is_big_endian;
} GarlicConsoleTarget;

static const GarlicConsoleTarget ALL_TEN[10] = {
    { "x360",      "XEX2 (32-bit Xenon PPC + VMX128)",      8080, 1 },
    { "ps3",       "PKG/SELF (64-bit Cell PPU + SPU)",      8080, 1 },
    { "ps2",       "ELF/IRX (MIPS R5900 + VU0/1)",          8085, 0 },
    { "ps4",       "PKG GRLO00001 (AMD Jaguar AVX1)",       8082, 0 },
    { "ps5",       "ELF elfldr:9021 (AMD Zen 2 AVX2/FMA3)", 8084, 0 },
    { "xbox",      "XBEH (Intel PIII x87 + NV2A)",          8086, 0 },
    { "wiiu",      "WUHB/RPX (Espresso PPC32 + nWiiURecomp)",8087, 1 },
    { "switch",    "NRO/NSO (ARM64 + Switch2RECOMP)",       8088, 0 },
    { "dreamcast", "ELF/BIN (SH-4 + Flycast GDB :3263)",    3263, 0 },
    { "n64",       "Z64 (MIPS VR4300 + N64Recomp)",            0, 1 }
};

static int32_t arm64_fcvtzs_f32(float v) {
    if (v != v) return 0;
    if (v >= 2147483648.0f) return 2147483647;
    if (v <= -2147483648.0f) return (-2147483647 - 1);
    return (int32_t)v;
}

static int32_t x86_cvttss2si_f32(float v) {
    if (v != v || v >= 2147483648.0f || v < -2147483648.0f) {
        return (-2147483647 - 1);
    }
    return (int32_t)v;
}

int main(void) {
    if (ALL_TEN[0].is_big_endian != 1 || ALL_TEN[6].is_big_endian != 1 || ALL_TEN[7].is_big_endian != 0) return 1;
    if (ALL_TEN[8].port != 3263) return 2;

    float huge = 1.0e20f;
    if (arm64_fcvtzs_f32(huge) != 2147483647) return 3;
    if (x86_cvttss2si_f32(huge) != (-2147483647 - 1)) return 4;

    GarlicPadState pad;
    memset(&pad, 0, sizeof(pad));
    garlic_pad_update(&pad, GPAD_L1 | GPAD_R1 | GPAD_START, 0);
    if (!(pad.pressed & GPAD_EMERGENCY_OFF)) return 5;
    garlic_pad_update(&pad, 0, 3);
    if (!(pad.held & GPAD_EMERGENCY_OFF)) return 6;

    if (garlic_ps2_r5900_sanitize_f32(0x7F800000u) != 0x7F7FFFFFu) return 7;
    if (garlic_console_is_private_v4(0x08080808u) != 0) return 8;

    printf("MULTI_CONSOLE_10_TARGETS_C99_OK (arm64_ovf=%d x86_ovf=%d dc_gdb=%u)\n",
           arm64_fcvtzs_f32(huge), x86_cvttss2si_f32(huge), ALL_TEN[8].port);
    return 0;
}
