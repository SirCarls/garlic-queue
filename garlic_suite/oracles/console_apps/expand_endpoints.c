/* Strict C99 multi-console expansion harness (/exec-seq, /exec-mem, /exec-spu, /exec-vec + host-sim).
 * Build host-sim: gcc -std=c99 -O2 -Wall -Wextra -Werror -Wpedantic -DEXPAND_HOST_SIM=1 expand_endpoints.c -o expand_host_sim
 */
#include "expand_endpoints.h"
#include "garlic_input_common.h"
#include <math.h>
#include <stdio.h>

ExpandCarryResult expand_addc_sim(uint64_t a, uint64_t b, int is_64bit) {
    ExpandCarryResult r = {0, 0, 0};
    if (!is_64bit) {
        uint64_t s = (a & 0xFFFFFFFFULL) + (b & 0xFFFFFFFFULL);
        r.rd = s & 0xFFFFFFFFULL;
        r.ca = (s > 0xFFFFFFFFULL) ? 1u : 0u;
        r.cr0_lt = (r.rd & 0x80000000ULL) ? 1u : 0u;
    } else {
        uint64_t s = a + b;
        r.rd = s;
        r.ca = (s < a) ? 1u : 0u;
        r.cr0_lt = (s & 0x8000000000000000ULL) ? 1u : 0u;
    }
    return r;
}

uint32_t expand_morton_2d_safe(uint32_t x, uint32_t y, uint32_t width, uint32_t height) {
    uint32_t min_dim = (width < height) ? width : height;
    uint32_t bits = 0;
    uint32_t tmp = (min_dim > 0) ? (min_dim - 1u) : 0u;
    while (tmp > 0u) {
        bits++;
        tmp >>= 1u;
    }
    uint32_t res = 0;
    for (uint32_t i = 0; i < bits; i++) {
        res |= ((x >> i) & 1u) << (2u * i);
        res |= ((y >> i) & 1u) << (2u * i + 1u);
    }
    if (width > height) res |= (x >> bits) << (2u * bits);
    else if (height > width) res |= (y >> bits) << (2u * bits);
    return res;
}

uint32_t expand_xenos_tiled_2d(uint32_t x, uint32_t y, uint32_t pitch, uint32_t bpp) {
    uint32_t aligned = (pitch + 31u) & ~31u;
    uint32_t log_bpp = (bpp >> 2u) + ((bpp >> 1u) >> (bpp >> 2u));
    uint32_t macro = ((x >> 5u) + (y >> 5u) * (aligned >> 5u)) << (log_bpp + 7u);
    uint32_t micro = (((x & 7u) + ((y & 6u) << 2u)) << log_bpp);
    uint32_t off = macro + ((micro & ~15u) << 1u) + (micro & 15u) + ((y & 8u) << (3u + log_bpp)) + ((y & 1u) << 4u);
    return (((off & ~511u) << 3u) + ((off & 448u) << 2u) + (off & 63u)
            + ((y & 16u) << 7u) + (((((y & 8u) >> 2u) + (x >> 3u)) & 3u) << 6u)) >> log_bpp;
}

int32_t expand_f2i_x86_vs_arm64(float v, int is_arm64) {
    if (v != v) return is_arm64 ? 0 : (int32_t)0x80000000u;
    if (v >= 2147483648.0f) return is_arm64 ? 0x7FFFFFFF : (int32_t)0x80000000u;
    if (v <= -2147483648.0f) return (int32_t)0x80000000u;
    return (int32_t)v;
}

#ifdef EXPAND_HOST_SIM
int main(void) {
    ExpandCarryResult x360 = expand_addc_sim(0xFFFFFFFFULL, 1ULL, 0);
    ExpandCarryResult ps3  = expand_addc_sim(0xFFFFFFFFULL, 1ULL, 1);
    uint32_t m = expand_morton_2d_safe(15u, 7u, 16u, 8u);
    uint32_t xt = expand_xenos_tiled_2d(12u, 9u, 256u, 4u);
    int32_t x86_ovf = expand_f2i_x86_vs_arm64(3.0e9f, 0);
    int32_t arm_ovf = expand_f2i_x86_vs_arm64(3.0e9f, 1);
    GarlicInputState inp = {0, 0, 0};
    garlic_input_update(&inp, GINPUT_CONFIRM);
    if (inp.pressed != 0u) return 2;
    garlic_input_update(&inp, 0u);
    garlic_input_update(&inp, GINPUT_SELFTEST);
    if (inp.pressed != GINPUT_SELFTEST) return 3;
    if (x360.ca != 1u || ps3.ca != 0u || m != 127u || x86_ovf != (int32_t)0x80000000u || arm_ovf != 0x7FFFFFFF) return 1;
    printf("EXPAND_C99_HOST_SIM_OK x360_ca=%u ps3_ca=%u morton=%u xenos_off=%u\n", x360.ca, ps3.ca, m, xt);
    return 0;
}
#endif
