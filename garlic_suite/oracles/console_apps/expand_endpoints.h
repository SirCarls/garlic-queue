#ifndef GARLIC_EXPAND_ENDPOINTS_H
#define GARLIC_EXPAND_ENDPOINTS_H

#include <stdint.h>
#include <stddef.h>

typedef struct {
    uint64_t rd;
    uint32_t ca;
    uint32_t cr0_lt;
} ExpandCarryResult;

ExpandCarryResult expand_addc_sim(uint64_t a, uint64_t b, int is_64bit);
uint32_t expand_morton_2d_safe(uint32_t x, uint32_t y, uint32_t width, uint32_t height);
uint32_t expand_xenos_tiled_2d(uint32_t x, uint32_t y, uint32_t pitch, uint32_t bpp);
int32_t expand_f2i_x86_vs_arm64(float v, int is_arm64);

#endif
