/* The on-TV control panel shared by the PS3 and Xbox 360 programs.
 *
 * Hardened against UI softlocks:
 * - Tracks last_nlines so growing/shrinking status cards always re-layout buttons
 *   below the card instead of painting over Exit / Reboot / Power off.
 *
 * Drawing goes through one callback that fills a rectangle, so each program
 * decides how pixels reach the screen. Colours are 0xRRGGBB. */
#pragma once
#include <stdint.h>

#define TVUI_MAX_BUTTONS 10
#define TVUI_MAX_LINES 14
#define TVUI_LINE_LEN 100

/* Keys other than printable ASCII. */
enum {
    TVUI_KEY_LEFT = 0x100, TVUI_KEY_RIGHT, TVUI_KEY_UP, TVUI_KEY_DOWN,
    TVUI_KEY_ENTER, TVUI_KEY_ESC, TVUI_KEY_TAB, TVUI_KEY_BACKTAB
};

/* Colours used by the panel and the programs. */
#define TVUI_TEXT   0xe6edf3u
#define TVUI_MUTED  0x8b949eu
#define TVUI_GREEN  0x4ade80u
#define TVUI_CYAN   0x38bdf8u
#define TVUI_RED    0xf87171u
#define TVUI_YELLOW 0xfacc15u

typedef struct {
    void (*fill)(void *ctx, int x, int y, int w, int h, uint32_t rgb);
    void *ctx;
    int w, h;
} tvui_canvas_t;

typedef struct {
    char label[32];
    char key;      /* shortcut letter (lower case), or 0 */
    char confirm;  /* needs a second press, e.g. Exit */
    char enabled;
} tvui_button_t;

typedef struct {
    const char *title;
    const char *help;  /* first help line; NULL for the default */
    char line[TVUI_MAX_LINES][TVUI_LINE_LEN];
    uint32_t color[TVUI_MAX_LINES];
    int nlines;
    int last_nlines;   /* detects direct ui.nlines changes for dynamic re-layout */
    char note[TVUI_LINE_LEN]; /* message under the buttons */
    uint32_t note_color;
    tvui_button_t button[TVUI_MAX_BUTTONS];
    int nbuttons;
    int focus;
    int armed;         /* button waiting for its confirm press, or -1 */
    int mouse_x, mouse_y, mouse_shown, mouse_left;
    int input_devices; /* bit 0 pad, 1 keyboard, 2 mouse: shown in the help line */
    /* Layout of the last draw, used for mouse hits and up/down moves. */
    int w, h;
    int bx[TVUI_MAX_BUTTONS], by[TVUI_MAX_BUTTONS], bw[TVUI_MAX_BUTTONS], bh[TVUI_MAX_BUTTONS];
    int laid_out;
    int dirty;
} tvui_t;

#define TVUI_DEV_PAD   1
#define TVUI_DEV_KB    2
#define TVUI_DEV_MOUSE 4

void tvui_init(tvui_t *u, const char *title);
int  tvui_add_button(tvui_t *u, const char *label, char key, int confirm);
void tvui_set_label(tvui_t *u, int id, const char *label);
void tvui_set_line(tvui_t *u, int i, uint32_t color, const char *fmt, ...)
    __attribute__((format(printf, 4, 5)));
void tvui_set_note(tvui_t *u, uint32_t color, const char *fmt, ...)
    __attribute__((format(printf, 3, 4)));

/* Input. Each returns the id of the button that was pressed, or -1. */
int tvui_key(tvui_t *u, int key);
int tvui_mouse(tvui_t *u, int dx, int dy, int left_down);

void tvui_draw(tvui_t *u, const tvui_canvas_t *c);
void tvui_seen(tvui_t *u, int dev);
int  tvui_from_hid(uint8_t usage, int shift);
