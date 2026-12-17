/* Unified Multi-Gamepad & Keyboard Abstraction Header for Garlic Console Apps (PC/PS3/PS4/PS5/X360/PS2).
 * Maps D-Pad/Arrows, Confirm (Cross/A/Enter), Back (Circle/B/Esc), Self-Test (Square/X/T),
 * Quick Guide (Triangle/Y/H), Logs (L1/LB/L), and Master-OFF (Select+Start / Ctrl+Q) identically everywhere.
 */
#ifndef GARLIC_INPUT_COMMON_H
#define GARLIC_INPUT_COMMON_H

#include <stdint.h>

typedef enum {
    GINPUT_NONE       = 0,
    GINPUT_UP         = 1u << 0,
    GINPUT_DOWN       = 1u << 1,
    GINPUT_LEFT       = 1u << 2,
    GINPUT_RIGHT      = 1u << 3,
    GINPUT_CONFIRM    = 1u << 4, /* Cross / A / Enter / Space */
    GINPUT_BACK       = 1u << 5, /* Circle / B / Esc / Backspace */
    GINPUT_SELFTEST   = 1u << 6, /* Square / X / Key 'T' */
    GINPUT_GUIDE      = 1u << 7, /* Triangle / Y / Key 'H' */
    GINPUT_LOGS       = 1u << 8, /* L1 / LB / Key 'L' */
    GINPUT_MASTER_OFF = 1u << 9  /* L1+R1+Start / Ctrl+Q -> Safe Instant Shutdown */
} GarlicInputMask;

typedef struct {
    uint32_t held;
    uint32_t pressed;      /* Edge-triggered: prevents startup held-button ghosts */
    uint8_t  boot_cleared; /* Must see 0 held before accepting presses */
} GarlicInputState;

static inline void garlic_input_update(GarlicInputState *st, uint32_t raw_mask) {
    if (!st->boot_cleared) {
        if (raw_mask == 0) st->boot_cleared = 1;
        st->held = raw_mask;
        st->pressed = 0;
        return;
    }
    st->pressed = raw_mask & ~st->held;
    st->held = raw_mask;
}

#endif
