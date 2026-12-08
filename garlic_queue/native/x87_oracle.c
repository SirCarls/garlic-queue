/* x87_oracle.c: runs one x87 instruction on this PC's own FPU, for garlic-queue's x87_eval tool (localtools.py).
 *
 * The Original Xbox's games run their float math on the x87 unit of its Pentium III, mostly with MSVC's control word
 * 0x027F (53-bit precision, round to nearest). Every x86 CPU since still has the same x87 unit, so the result here is
 * the hardware's own answer for + - * / and sqrt, which IEEE 754 fixes exactly. fsin, fcos and fpatan are
 * approximations whose last bits can differ between CPU makers (and generations): the CPU's maker is printed so the
 * caller can say whose answer it is.
 *
 * Usage: x87_oracle OP W_A A W_B B CW
 *   OP      add sub mul div sqrt sin cos atan2 fstps fistp fistpll
 *   W_, A/B each input's width and bits, in hex: 32 (a float, loaded with flds), 64 (a double, fldl) or 80 (an
 *           80-bit value, fldt; 20 hex digits, sign and exponent first). Loading at the input's own width is what
 *           a game's code does, so the status word shows what the load itself signals (a denormal operand, a
 *           signaling NaN) exactly as on the console.
 *   CW      the control word, in hex. The six exception mask bits are always set, so nothing traps.
 * Prints one line of name=hex pairs: the result as an 80-bit value and as a double stored under the same control
 * word (fstpl), or as a single (fstps) or integer (fistp); the status word right after the instruction, and after
 * the store; and cpu=<maker>. The caller's control word is put back before returning.
 *
 * Builds with gcc or clang on x86 and x86-64 (Linux, Windows with MinGW, macOS on Intel). MIT, like garlic-queue.
 */
#include <cpuid.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct __attribute__((packed)) {
    uint64_t mantissa;
    uint16_t sign_exponent;
} extended80;

typedef union {
    uint32_t f32;
    uint64_t f64;
    extended80 x80;
} operand;

/* Save the caller's control word, clear old exception flags, load the requested control word. */
#define BEGIN "fnstcw %[old]\n\tfnclex\n\tfldcw %[cw]\n\t"
/* Push one input at its own width: flds, fldl or fldt (numeric labels are local to each use). */
#define LOAD(V)                                                                                         \
    "cmpl $32, %[w" #V "]\n\tje 1f\n\tcmpl $64, %[w" #V "]\n\tje 2f\n\tfldt %[x" #V "]\n\tjmp 3f\n"     \
    "1:\n\tflds %[s" #V "]\n\tjmp 3f\n2:\n\tfldl %[d" #V "]\n3:\n\t"
/* With the result in st(0): the status word, the 80-bit result, then the result stored as a double (popped). */
#define STORE_BOTH "fnstsw %[sw]\n\tfld %%st(0)\n\tfstpt %[r]\n\tfstpl %[d]\n\tfnstsw %[sw2]\n\t"
#define END "fldcw %[old]\n\t"
#define OUTPUTS [r] "=m"(r), [d] "=m"(d), [sw] "=m"(sw), [sw2] "=m"(sw2), [old] "+m"(old)
#define INPUTS                                                                                          \
    [wa] "m"(wa), [sa] "m"(a.f32), [da] "m"(a.f64), [xa] "m"(a.x80), [wb] "m"(wb), [sb] "m"(b.f32),     \
        [db] "m"(b.f64), [xb] "m"(b.x80), [cw] "m"(cw)

/* "32"/"64"/"80" and the hex bits as an operand; 0 on a bad width. */
static int parse(const char *width, const char *hex, operand *out, int *w) {
    memset(out, 0, sizeof(*out));
    *w = atoi(width);
    if (*w == 32) {
        out->f32 = (uint32_t)strtoul(hex, NULL, 16);
    } else if (*w == 64) {
        out->f64 = strtoull(hex, NULL, 16);
    } else if (*w == 80) {
        if (strlen(hex) != 20) return 0;
        char se[5] = {0};
        memcpy(se, hex, 4);
        out->x80.sign_exponent = (uint16_t)strtoul(se, NULL, 16);
        out->x80.mantissa = strtoull(hex + 4, NULL, 16);
    } else {
        return 0;
    }
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 7) {
        fprintf(stderr, "usage: x87_oracle OP W_A A W_B B CW\n");
        return 2;
    }
    const char *op = argv[1];
    operand a, b;
    int wa = 0, wb = 0;
    if (!parse(argv[2], argv[3], &a, &wa) || !parse(argv[4], argv[5], &b, &wb)) {
        fprintf(stderr, "widths are 32, 64 or 80 (80: 20 hex digits)\n");
        return 2;
    }
    uint16_t cw = (uint16_t)(strtoul(argv[6], NULL, 16) | 0x3F), old = 0, sw = 0, sw2 = 0;
    extended80 r = {0, 0};
    uint64_t d = 0, i64 = 0;
    uint32_t f = 0, i32 = 0;

    unsigned int eax = 0, ebx = 0, ecx = 0, edx = 0;
    char maker[13] = "unknown";
    if (__get_cpuid(0, &eax, &ebx, &ecx, &edx)) {
        memcpy(maker, &ebx, 4);
        memcpy(maker + 4, &edx, 4);
        memcpy(maker + 8, &ecx, 4);
        maker[12] = 0;
        for (int i = 0; i < 12; i++)
            if (maker[i] < '!' || maker[i] > '~') maker[i] = '_';
    }

    /* st(0) = a, st(1) = b; INSN st(1), st computes st(0) = a OP b (the unambiguous form in AT&T syntax). */
#define BINARY(INSN)                                                                                    \
    __asm__ volatile(BEGIN LOAD(b) LOAD(a) INSN " %%st(1), %%st\n\t" STORE_BOTH "fstp %%st(0)\n\t" END    \
                     : OUTPUTS : INPUTS : "memory", "cc")
#define UNARY(INSN) \
    __asm__ volatile(BEGIN LOAD(a) INSN "\n\t" STORE_BOTH END : OUTPUTS : INPUTS : "memory", "cc")

    if (!strcmp(op, "add")) BINARY("fadd");
    else if (!strcmp(op, "sub")) BINARY("fsub");
    else if (!strcmp(op, "mul")) BINARY("fmul");
    else if (!strcmp(op, "div")) BINARY("fdiv");
    else if (!strcmp(op, "sqrt")) UNARY("fsqrt");
    else if (!strcmp(op, "sin")) UNARY("fsin");
    else if (!strcmp(op, "cos")) UNARY("fcos");
    else if (!strcmp(op, "atan2")) {
        /* fpatan: st(1) = arctan(st(1) / st(0)) with the quadrant from both signs, then pops: atan2(a, b). */
        __asm__ volatile(BEGIN LOAD(a) LOAD(b) "fpatan\n\t" STORE_BOTH END : OUTPUTS : INPUTS : "memory", "cc");
    } else if (!strcmp(op, "fstps")) {
        __asm__ volatile(BEGIN LOAD(a) "fstps %[f]\n\tfnstsw %[sw]\n\t" END
                         : [f] "=m"(f), [sw] "=m"(sw), [old] "+m"(old) : INPUTS : "memory", "cc");
        printf("f32=%08x sw=%04x cpu=%s\n", (unsigned)f, (unsigned)sw, maker);
        return 0;
    } else if (!strcmp(op, "fistp")) {
        __asm__ volatile(BEGIN LOAD(a) "fistpl %[i]\n\tfnstsw %[sw]\n\t" END
                         : [i] "=m"(i32), [sw] "=m"(sw), [old] "+m"(old) : INPUTS : "memory", "cc");
        printf("i32=%08x sw=%04x cpu=%s\n", (unsigned)i32, (unsigned)sw, maker);
        return 0;
    } else if (!strcmp(op, "fistpll")) {
        __asm__ volatile(BEGIN LOAD(a) "fistpll %[i]\n\tfnstsw %[sw]\n\t" END
                         : [i] "=m"(i64), [sw] "=m"(sw), [old] "+m"(old) : INPUTS : "memory", "cc");
        printf("i64=%016llx sw=%04x cpu=%s\n", (unsigned long long)i64, (unsigned)sw, maker);
        return 0;
    } else {
        fprintf(stderr, "unknown op %s\n", op);
        return 2;
    }
    printf("r80=%04x%016llx f64=%016llx sw=%04x sw_store=%04x cpu=%s\n", (unsigned)r.sign_exponent,
           (unsigned long long)r.mantissa, (unsigned long long)d, (unsigned)sw, (unsigned)sw2, maker);
    return 0;
}
