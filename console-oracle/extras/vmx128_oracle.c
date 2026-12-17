// Build: gcc -O2 -msse4.1 vmx128_oracle.c -o vmx128_oracle
#include <smmintrin.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void parse_vec4(const char *s, float out[4]) {
    char buf[256];
    strncpy(buf, s, sizeof(buf) - 1);
    buf[sizeof(buf) - 1] = '\0';
    char *tok = strtok(buf, ",");
    for (int i = 0; i < 4; i++) {
        if (!tok) { out[i] = 0.0f; continue; }
        while (*tok == ' ') tok++;
        if (strncmp(tok, "0x", 2) == 0 || strncmp(tok, "0X", 2) == 0) {
            uint32_t bits = (uint32_t)strtoul(tok, NULL, 16);
            memcpy(&out[i], &bits, sizeof(float));
        } else {
            out[i] = strtof(tok, NULL);
        }
        tok = strtok(NULL, ",");
    }
}

static void print_vec4(const float v[4]) {
    uint32_t h[4];
    memcpy(h, v, sizeof(h));
    printf("{\"f32\": [%.9g, %.9g, %.9g, %.9g], "
           "\"hex\": [\"0x%08x\", \"0x%08x\", \"0x%08x\", \"0x%08x\"]}\n",
           v[0], v[1], v[2], v[3], h[0], h[1], h[2], h[3]);
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "Usage: %s <op> <a> [b] [imm]\n", argv[0]);
        fprintf(stderr, "Ops: vmsum3fp vmsum4fp vpermwi128 vrlimi128 vpkd3d_d3dcolor vupkd3d_d3dcolor\n");
        return 1;
    }

    const char *op = argv[1];
    float a[4] = {0}, b[4] = {0}, out[4] = {0};
    int imm = (argc >= 5) ? (int)strtol(argv[4], NULL, 0) : 0;

    if (strcmp(op, "vupkd3d_d3dcolor") == 0) {
        uint32_t packed = (uint32_t)strtoul(argv[2], NULL, 0);
        uint32_t u[4] = {
            0x40400000u | ((packed >> 24) & 0xFFu),
            0x40400000u | ((packed >> 16) & 0xFFu),
            0x40400000u | ((packed >>  8) & 0xFFu),
            0x40400000u | ( packed        & 0xFFu)
        };
        memcpy(out, u, sizeof(out));
        print_vec4(out);
        return 0;
    }

    parse_vec4(argv[2], a);
    if (argc >= 4 && argv[3][0] != '\0') parse_vec4(argv[3], b);

    if (strcmp(op, "vmsum3fp") == 0) {
        __m128 va = _mm_loadu_ps(a), vb = _mm_loadu_ps(b);
        __m128 res = _mm_dp_ps(va, vb, 0x7F);
        _mm_storeu_ps(out, res);
        print_vec4(out);
    } else if (strcmp(op, "vmsum4fp") == 0) {
        __m128 va = _mm_loadu_ps(a), vb = _mm_loadu_ps(b);
        __m128 res = _mm_dp_ps(va, vb, 0xFF);
        _mm_storeu_ps(out, res);
        print_vec4(out);
    } else if (strcmp(op, "vpermwi128") == 0) {
        // Xenon big-endian lane numbering: lane 0 = MSB word, lane 3 = LSB word
        out[0] = a[(imm >> 6) & 3];
        out[1] = a[(imm >> 4) & 3];
        out[2] = a[(imm >> 2) & 3];
        out[3] = a[ imm       & 3];
        print_vec4(out);
    } else if (strcmp(op, "vrlimi128") == 0) {
        int rot  = imm & 3;
        int mask = (imm >> 4) & 0xF;
        for (int i = 0; i < 4; i++) {
            float rotated = b[(i + rot) & 3];
            out[i] = ((mask >> (3 - i)) & 1) ? rotated : a[i];
        }
        print_vec4(out);
    } else if (strcmp(op, "vpkd3d_d3dcolor") == 0) {
        // Matches real Xenon hardware: non-saturating low-8-bit extraction per lane
        uint32_t u[4];
        memcpy(u, a, sizeof(u));
        uint32_t packed = ((u[0] & 0xFFu) << 24) |
                          ((u[1] & 0xFFu) << 16) |
                          ((u[2] & 0xFFu) <<  8) |
                          ( u[3] & 0xFFu);
        printf("{\"packed\": \"0x%08x\"}\n", packed);
    } else {
        fprintf(stderr, "Unknown op: %s\n", op);
        return 1;
    }
    return 0;
}
