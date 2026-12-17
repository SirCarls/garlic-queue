// Build: gcc -O2 x87_oracle.c -o x87_oracle
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static double parse_val(const char *s) {
    if (strncmp(s, "0x", 2) == 0 || strncmp(s, "0X", 2) == 0) {
        uint64_t bits = strtoull(s, NULL, 16);
        double d;
        memcpy(&d, &bits, sizeof(d));
        return d;
    }
    return strtod(s, NULL);
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "Usage: %s <op> <a> [b] [cw_hex]\n", argv[0]);
        fprintf(stderr, "Ops: add sub mul div sqrt sin cos atan2 f32_round fistp\n");
        return 1;
    }

    const char *op = argv[1];
    double a = parse_val(argv[2]);
    double b = (argc >= 4) ? parse_val(argv[3]) : 0.0;
    uint16_t cw = (argc >= 5) ? (uint16_t)strtoul(argv[4], NULL, 16) : 0x027F;

    uint16_t old_cw = 0, sw = 0;
    double out = 0.0;
    int is_int = 0, is_f32 = 0;
    int64_t out_i64 = 0;
    float out_f32 = 0.0f;

    __asm__ __volatile__("fnstcw %0" : "=m"(old_cw) : : "memory");
    __asm__ __volatile__("fnclex; fldcw %0" : : "m"(cw) : "memory");

    if (strcmp(op, "add") == 0) {
        __asm__ __volatile__("fldl %1; faddl %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b) : "memory");
    } else if (strcmp(op, "sub") == 0) {
        __asm__ __volatile__("fldl %1; fsubl %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b) : "memory");
    } else if (strcmp(op, "mul") == 0) {
        __asm__ __volatile__("fldl %1; fmull %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b) : "memory");
    } else if (strcmp(op, "div") == 0) {
        __asm__ __volatile__("fldl %1; fdivl %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b) : "memory");
    } else if (strcmp(op, "sqrt") == 0) {
        __asm__ __volatile__("fldl %1; fsqrt; fstpl %0" : "=m"(out) : "m"(a) : "memory");
    } else if (strcmp(op, "sin") == 0) {
        __asm__ __volatile__("fldl %1; fsin; fstpl %0" : "=m"(out) : "m"(a) : "memory");
    } else if (strcmp(op, "cos") == 0) {
        __asm__ __volatile__("fldl %1; fcos; fstpl %0" : "=m"(out) : "m"(a) : "memory");
    } else if (strcmp(op, "atan2") == 0) {
        __asm__ __volatile__("fldl %1; fldl %2; fpatan; fstpl %0" : "=m"(out) : "m"(a), "m"(b) : "memory");
    } else if (strcmp(op, "f32_round") == 0) {
        is_f32 = 1;
        __asm__ __volatile__("fldl %1; fstps %0" : "=m"(out_f32) : "m"(a) : "memory");
    } else if (strcmp(op, "fistp") == 0) {
        is_int = 1;
        __asm__ __volatile__("fldl %1; fistpll %0" : "=m"(out_i64) : "m"(a) : "memory");
    } else {
        __asm__ __volatile__("fldcw %0" : : "m"(old_cw) : "memory");
        fprintf(stderr, "Unknown op: %s\n", op);
        return 1;
    }

    __asm__ __volatile__("fnstsw %0" : "=m"(sw) : : "memory");
    __asm__ __volatile__("fldcw %0" : : "m"(old_cw) : "memory");

    if (is_int) {
        printf("{\"result\": %lld, \"hex\": \"0x%016llx\", \"cw\": \"0x%04x\", \"sw\": \"0x%04x\"}\n",
               (long long)out_i64, (unsigned long long)out_i64, cw, sw);
    } else if (is_f32) {
        uint32_t fbits;
        memcpy(&fbits, &out_f32, sizeof(fbits));
        printf("{\"result\": %.9g, \"hex\": \"0x%08x\", \"cw\": \"0x%04x\", \"sw\": \"0x%04x\"}\n",
               (double)out_f32, fbits, cw, sw);
    } else {
        uint64_t dbits;
        memcpy(&dbits, &out, sizeof(dbits));
        printf("{\"result\": %.17g, \"hex\": \"0x%016llx\", \"cw\": \"0x%04x\", \"sw\": \"0x%04x\"}\n",
               out, (unsigned long long)dbits, cw, sw);
    }
    return 0;
}
