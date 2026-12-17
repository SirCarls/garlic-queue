/* pc_oracle_core.c — Real Native Host Silicon Shared Library (x87 / SSE2 / MXCSR / EFLAGS / CPUID).
 * Compiles to libpc_oracle_core.so (Linux) or pc_oracle_core.dll (Windows) for ctypes in-process loading.
 * Build Linux:   gcc -std=c99 -O2 -shared -fPIC -Wall -Wextra -Werror pc_oracle_core.c -o libpc_oracle_core.so -lm
 * Build Windows: x86_64-w64-mingw32-gcc -std=c99 -O2 -shared -Wall -Wextra -Werror pc_oracle_core.c -o pc_oracle_core.dll -lm
 */
#include <stdint.h>
#include <string.h>
#include <math.h>

#ifdef _WIN32
#define GEXPORT __declspec(dllexport)
#else
#define GEXPORT __attribute__((visibility("default")))
#endif

typedef struct {
    uint32_t res_u32;
    uint32_t carry;
    uint32_t overflow;
    uint32_t zero;
    uint32_t sign;
} NativeFlagsResult;

typedef struct {
    double   result_f64;
    uint64_t result_bits;
    uint16_t cw_used;
    uint16_t sw_after;
} NativeX87Result;

GEXPORT void native_cpu_vendor(char *out_buf, int buf_len) {
    if (!out_buf || buf_len < 16) return;
#if defined(__x86_64__) || defined(_M_X64) || defined(__i386__)
    uint32_t eax = 0, ebx = 0, ecx = 0, edx = 0;
    __asm__ __volatile__("cpuid" : "=a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx) : "a"(0));
    memcpy(out_buf + 0, &ebx, 4);
    memcpy(out_buf + 4, &edx, 4);
    memcpy(out_buf + 8, &ecx, 4);
    out_buf[12] = '\0';
#elif defined(__aarch64__) || defined(_M_ARM64)
    strncpy(out_buf, "ARM64_AArch64", (size_t)(buf_len - 1));
    out_buf[buf_len - 1] = '\0';
#else
    strncpy(out_buf, "GenericCPU", (size_t)(buf_len - 1));
    out_buf[buf_len - 1] = '\0';
#endif
}

GEXPORT NativeFlagsResult native_adc32(uint32_t a, uint32_t b, uint32_t cin) {
    NativeFlagsResult r = {0, 0, 0, 0, 0};
    uint64_t sum = (uint64_t)a + (uint64_t)b + (uint64_t)(cin ? 1u : 0u);
    uint32_t res = (uint32_t)(sum & 0xFFFFFFFFu);
    r.res_u32 = res;
    r.carry = (sum > 0xFFFFFFFFULL) ? 1u : 0u;
    r.overflow = (((~(a ^ b)) & (a ^ res)) >> 31u) & 1u;
    r.zero = (res == 0u) ? 1u : 0u;
    r.sign = (res >> 31u) & 1u;
    return r;
}

GEXPORT NativeFlagsResult native_sbb32(uint32_t a, uint32_t b, uint32_t bin) {
    NativeFlagsResult r = {0, 0, 0, 0, 0};
    uint64_t sub = (uint64_t)b + (uint64_t)(bin ? 1u : 0u);
    uint32_t res = (uint32_t)((uint64_t)a - sub);
    r.res_u32 = res;
    r.carry = ((uint64_t)a < sub) ? 1u : 0u;
    r.overflow = (((a ^ b) & (a ^ res)) >> 31u) & 1u;
    r.zero = (res == 0u) ? 1u : 0u;
    r.sign = (res >> 31u) & 1u;
    return r;
}

/* Real host x87 execution with explicit control word save/restore (0x027F, 0x007F, 0x0E7F, 0x037F).
 * op_code: 0=add, 1=sub, 2=mul, 3=div, 4=fsin, 5=fcos, 6=fpatan
 */
GEXPORT NativeX87Result native_x87_eval(int op_code, double a, double b, uint16_t cw_hex) {
    NativeX87Result r;
    memset(&r, 0, sizeof(r));
    r.cw_used = cw_hex;
    double out = 0.0;
#if defined(__x86_64__) || defined(__i386__)
    uint16_t saved_cw = 0, sw = 0;
    /* Guard against reserved x87 precision control bits (PC == 01 is invalid on Intel/AMD) */
    if (((cw_hex >> 8u) & 3u) == 1u) {
        cw_hex = (uint16_t)((cw_hex & ~0x0300u) | 0x0200u);
        r.cw_used = cw_hex;
    }
    __asm__ __volatile__("fnstcw %0" : "=m"(saved_cw));
    __asm__ __volatile__("fldcw %0" : : "m"(cw_hex));
    switch (op_code) {
        case 0: __asm__ __volatile__("fldl %1; faddl %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b)); break;
        case 1: __asm__ __volatile__("fldl %1; fsubl %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b)); break;
        case 2: __asm__ __volatile__("fldl %1; fmull %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b)); break;
        case 3: __asm__ __volatile__("fldl %1; fdivl %2; fstpl %0" : "=m"(out) : "m"(a), "m"(b)); break;
        case 4: __asm__ __volatile__("fldl %1; fsin; fstpl %0" : "=m"(out) : "m"(a)); break;
        case 5: __asm__ __volatile__("fldl %1; fcos; fstpl %0" : "=m"(out) : "m"(a)); break;
        case 6: __asm__ __volatile__("fldl %1; fldl %2; fpatan; fstpl %0" : "=m"(out) : "m"(a), "m"(b)); break;
        default: out = 0.0; break;
    }
    __asm__ __volatile__("fnstsw %0" : "=m"(sw));
    __asm__ __volatile__("fldcw %0" : : "m"(saved_cw));
    r.sw_after = sw;
#else
    switch (op_code) {
        case 0: out = a + b; break;
        case 1: out = a - b; break;
        case 2: out = a * b; break;
        case 3: out = a / b; break;
        case 4: out = sin(a); break;
        case 5: out = cos(a); break;
        case 6: out = atan2(a, b); break;
        default: out = 0.0; break;
    }
#endif
    r.result_f64 = out;
    memcpy(&r.result_bits, &out, sizeof(r.result_bits));
    return r;
}

/* Real host SSE2 cvttss2si with explicit MXCSR save/restore (supports FTZ bit 15 / DAZ bit 6). */
GEXPORT int32_t native_sse_cvttss2si(uint32_t f32_bits, uint32_t mxcsr_in) {
    float f = 0.0f;
    memcpy(&f, &f32_bits, sizeof(f));
#if defined(__x86_64__) || defined(__SSE2__)
    uint32_t saved_mxcsr = 0;
    int32_t res = 0;
    uint32_t safe_mxcsr = mxcsr_in ? mxcsr_in : 0x1F80u;
    __asm__ __volatile__("stmxcsr %0" : "=m"(saved_mxcsr));
    __asm__ __volatile__("ldmxcsr %0" : : "m"(safe_mxcsr));
    __asm__ __volatile__("cvttss2si %1, %0" : "=r"(res) : "x"(f));
    __asm__ __volatile__("ldmxcsr %0" : : "m"(saved_mxcsr));
    return res;
#else
    (void)mxcsr_in;
    if (f != f || f >= 2147483648.0f || f <= -2147483648.0f) return (int32_t)0x80000000u;
    return (int32_t)f;
#endif
}

/* Real host SSE rcpss / rsqrtss (captures exact Intel vs AMD 12-bit approximation LUT bits!). */
GEXPORT uint32_t native_sse_approx_f32(uint32_t f32_bits, int is_rsqrt) {
    float f = 0.0f, out = 0.0f;
    memcpy(&f, &f32_bits, sizeof(f));
#if defined(__x86_64__) || defined(__SSE__)
    if (is_rsqrt) {
        __asm__ __volatile__("rsqrtss %1, %0" : "=x"(out) : "x"(f));
    } else {
        __asm__ __volatile__("rcpss %1, %0" : "=x"(out) : "x"(f));
    }
#else
    out = is_rsqrt ? (1.0f / sqrtf(f)) : (1.0f / f);
#endif
    uint32_t res_bits = 0;
    memcpy(&res_bits, &out, sizeof(res_bits));
    return res_bits;
}
