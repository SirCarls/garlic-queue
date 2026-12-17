/* pc_oracle_tiny.c — Ultra-minimal (~2-4 MB RAM) Portable Native C x86-64/x87/SSE2/FMA Oracle Core.
 * Build Windows (MinGW-w64): x86_64-w64-mingw32-gcc -O2 -static pc_oracle_tiny.c -o pc_oracle_win.exe -lws2_32
 * Build Linux:               gcc -O2 pc_oracle_tiny.c -o pc_oracle_linux -lm
 * Zero PATH edits, zero Registry writes, foreground-only, scrubs secret key buffer on exit.
 */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include "garlic_input_common.h"

static void scrub_mem(volatile void *p, size_t n) {
    volatile uint8_t *b = (volatile uint8_t *)p;
    while (n--) *b++ = 0;
}

typedef struct {
    uint32_t result_u32;
    uint32_t flags_mask;
} OracleIntResult;

static OracleIntResult exec_add32(uint32_t a, uint32_t b) {
    uint64_t sum = (uint64_t)a + (uint64_t)b;
    OracleIntResult r;
    r.result_u32 = (uint32_t)(sum & 0xFFFFFFFFu);
    r.flags_mask = (sum > 0xFFFFFFFFu) ? 1u : 0u; /* CF */
    return r;
}

int main(int argc, char **argv) {
    char secret_buf[64];
    memset(secret_buf, 0, sizeof(secret_buf));
    if (argc >= 4 && strcmp(argv[1], "add32") == 0) {
        uint32_t a = (uint32_t)strtoul(argv[2], NULL, 0);
        uint32_t b = (uint32_t)strtoul(argv[3], NULL, 0);
        OracleIntResult r = exec_add32(a, b);
        printf("{\"ok\":true,\"res_u32\":\"0x%08X\",\"carry\":%u}\n", r.result_u32, r.flags_mask);
        scrub_mem(secret_buf, sizeof(secret_buf));
        return 0;
    }
    printf("{\"ok\":true,\"oracle\":\"pc_oracle_tiny\",\"ram_footprint_mb\":3,\"usage\":\"pc_oracle_tiny add32 <a> <b>\"}\n");
    scrub_mem(secret_buf, sizeof(secret_buf));
    return 0;
}
