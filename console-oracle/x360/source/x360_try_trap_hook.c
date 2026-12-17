/* Xbox 360 libxenon exception hook forwarding 0x700 / 0x600 / 0xF20 traps
 * into `oracle_try_handle_exception()` when `oracle_try_ctx.armed` is set. */
#include <stddef.h>
#include <stdint.h>
#include "x360_try_trap_hook.h"

#if defined(__powerpc__) || defined(__PPC__) || defined(_ARCH_PPC)
#if defined(LIBXENON_HAS_SET_EXCEPTION_HANDLER)
extern void set_exception_handler(uint32_t vector, void (*handler)(void *));

static void x360_vec_700_cb(void *ctx) {
    (void)ctx;
    uint64_t srr0 = 0, srr1 = 0;
    __asm__ volatile("mfspr %0, 26; mfspr %1, 27" : "=r"(srr0), "=r"(srr1));
    if (oracle_try_handle_exception(0x700u, &srr0, srr1)) {
        __asm__ volatile("mtspr 26, %0" : : "r"(srr0));
    }
}

static void x360_vec_600_cb(void *ctx) {
    (void)ctx;
    uint64_t srr0 = 0, srr1 = 0;
    __asm__ volatile("mfspr %0, 26; mfspr %1, 27" : "=r"(srr0), "=r"(srr1));
    if (oracle_try_handle_exception(0x600u, &srr0, srr1)) {
        __asm__ volatile("mtspr 26, %0" : : "r"(srr0));
    }
}

static void x360_vec_f20_cb(void *ctx) {
    (void)ctx;
    uint64_t srr0 = 0, srr1 = 0;
    __asm__ volatile("mfspr %0, 26; mfspr %1, 27" : "=r"(srr0), "=r"(srr1));
    if (oracle_try_handle_exception(0xF20u, &srr0, srr1)) {
        __asm__ volatile("mtspr 26, %0" : : "r"(srr0));
    }
}

void x360_install_try_trap_handlers(void) {
    set_exception_handler(0x700u, x360_vec_700_cb);
    set_exception_handler(0x600u, x360_vec_600_cb);
    set_exception_handler(0xF20u, x360_vec_f20_cb);
}
#else
void x360_install_try_trap_handlers(void) {}
#endif
#else
void x360_install_try_trap_handlers(void) {}
#endif
