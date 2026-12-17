/*
 * garlic_input_pad.h — Unified Multi-Console Gamepad + USB Keyboard C99 Input Abstraction.
 */
#ifndef GARLIC_INPUT_PAD_H
#define GARLIC_INPUT_PAD_H

#include <stdint.h>

typedef enum {
    GPAD_NONE      = 0u,
    GPAD_UP        = (1u << 0),
    GPAD_DOWN      = (1u << 1),
    GPAD_LEFT      = (1u << 2),
    GPAD_RIGHT     = (1u << 3),
    GPAD_CONFIRM   = (1u << 4),
    GPAD_CANCEL    = (1u << 5),
    GPAD_ACTION_X  = (1u << 6),
    GPAD_ACTION_Y  = (1u << 7),
    GPAD_L1        = (1u << 8),
    GPAD_R1        = (1u << 9),
    GPAD_START     = (1u << 10),
    GPAD_SELECT    = (1u << 11),
    GPAD_EMERGENCY_OFF = (1u << 12)
} GarlicPadMask;

typedef struct {
    uint32_t held;
    uint32_t pressed;
    uint32_t released;
    int16_t lx;
    int16_t ly;
    char key_ascii;
} GarlicPadState;

static inline void garlic_pad_update(GarlicPadState *st, uint32_t raw_mask, char ascii_key) {
    if (!st) return;
    uint32_t prev = st->held;
    if (ascii_key == '\r' || ascii_key == '\n') raw_mask |= GPAD_CONFIRM;
    else if (ascii_key == 27) raw_mask |= GPAD_CANCEL;
    else if (ascii_key == 'w' || ascii_key == 'W') raw_mask |= GPAD_UP;
    else if (ascii_key == 's' || ascii_key == 'S') raw_mask |= GPAD_DOWN;
    else if (ascii_key == 'a' || ascii_key == 'A') raw_mask |= GPAD_LEFT;
    else if (ascii_key == 'd' || ascii_key == 'D') raw_mask |= GPAD_RIGHT;
    else if (ascii_key == 3) raw_mask |= GPAD_EMERGENCY_OFF;

    if ((raw_mask & (GPAD_L1 | GPAD_R1 | GPAD_START)) == (GPAD_L1 | GPAD_R1 | GPAD_START)) {
        raw_mask |= GPAD_EMERGENCY_OFF;
    }
    st->held = raw_mask;
    st->pressed = raw_mask & ~prev;
    st->released = prev & ~raw_mask;
    st->key_ascii = ascii_key;
}

#endif
