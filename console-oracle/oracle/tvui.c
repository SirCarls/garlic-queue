/* On-TV control panel shared by both programs: see tvui.h. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "tvui.h"
#include "font8x8_basic.h" /* dhepper/font8x8 (public domain), pinned by the builder */

#define C_BG        0x0d1117u
#define C_CARD      0x161b22u
#define C_BORDER    0x30363du
#define C_BTN       0x21262du
#define C_BTN_HOVER 0x30363du
#define C_BTN_FOCUS 0x1f6febu
#define C_FOCUS_BD  0x93c5fdu
#define C_ACCENT    0x22c55eu
#define C_ARMED     0xb45309u

void tvui_init(tvui_t *u, const char *title) {
    memset(u, 0, sizeof(*u));
    u->title = title;
    u->armed = -1;
    u->last_nlines = -1;
    u->dirty = 1;
}

int tvui_add_button(tvui_t *u, const char *label, char key, int confirm) {
    if (u->nbuttons >= TVUI_MAX_BUTTONS) return -1;
    tvui_button_t *b = &u->button[u->nbuttons];
    snprintf(b->label, sizeof(b->label), "%s", label);
    b->key = key;
    b->confirm = (char)(confirm != 0);
    b->enabled = 1;
    u->laid_out = 0;
    u->dirty = 1;
    return u->nbuttons++;
}

void tvui_set_label(tvui_t *u, int id, const char *label) {
    if (id < 0 || id >= u->nbuttons || strcmp(u->button[id].label, label) == 0) return;
    snprintf(u->button[id].label, sizeof(u->button[id].label), "%s", label);
    u->laid_out = 0;
    u->dirty = 1;
}

void tvui_set_line(tvui_t *u, int i, uint32_t color, const char *fmt, ...) {
    if (i < 0 || i >= TVUI_MAX_LINES) return;
    char tmp[TVUI_LINE_LEN];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(tmp, sizeof(tmp), fmt, ap);
    va_end(ap);
    if (i >= u->nlines) {
        u->nlines = i + 1;
        u->laid_out = 0;
        u->dirty = 1;
    }
    if (u->color[i] != color || strcmp(u->line[i], tmp) != 0) {
        memcpy(u->line[i], tmp, sizeof(tmp));
        u->color[i] = color;
        u->dirty = 1;
    }
}

void tvui_set_note(tvui_t *u, uint32_t color, const char *fmt, ...) {
    char tmp[TVUI_LINE_LEN];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(tmp, sizeof(tmp), fmt, ap);
    va_end(ap);
    if (u->note_color != color || strcmp(u->note, tmp) != 0) {
        memcpy(u->note, tmp, sizeof(tmp));
        u->note_color = color;
        u->dirty = 1;
    }
}

/* ------------------------------------------------------------------ input */

static void set_focus(tvui_t *u, int id) {
    if (id < 0 || id >= u->nbuttons) return;
    if (id != u->focus) { u->focus = id; u->dirty = 1; }
    if (u->armed >= 0 && u->armed != id) { u->armed = -1; u->dirty = 1; }
}

static int activate(tvui_t *u, int id) {
    if (id < 0 || id >= u->nbuttons || !u->button[id].enabled) return -1;
    set_focus(u, id);
    if (u->button[id].confirm && u->armed != id) {
        u->armed = id;
        u->dirty = 1;
        return -1;
    }
    u->armed = -1;
    u->dirty = 1;
    return id;
}

static int vertical_neighbour(const tvui_t *u, int dir) {
    if (!u->laid_out) return -1;
    int f = u->focus, cx = u->bx[f] + u->bw[f] / 2, best = -1, best_dy = 0, best_dx = 0;
    for (int i = 0; i < u->nbuttons; i++) {
        int dy = (u->by[i] - u->by[f]) * dir;
        if (dy <= 0) continue;
        int dx = u->bx[i] + u->bw[i] / 2 - cx;
        if (dx < 0) dx = -dx;
        if (best < 0 || dy < best_dy || (dy == best_dy && dx < best_dx)) {
            best = i; best_dy = dy; best_dx = dx;
        }
    }
    return best;
}

int tvui_key(tvui_t *u, int key) {
    if (u->nbuttons == 0) return -1;
    int n = u->nbuttons, v;
    switch (key) {
    case TVUI_KEY_LEFT: case TVUI_KEY_BACKTAB: set_focus(u, (u->focus + n - 1) % n); return -1;
    case TVUI_KEY_RIGHT: case TVUI_KEY_TAB:    set_focus(u, (u->focus + 1) % n); return -1;
    case TVUI_KEY_UP:
        v = vertical_neighbour(u, -1);
        set_focus(u, v >= 0 ? v : (u->focus + n - 1) % n);
        return -1;
    case TVUI_KEY_DOWN:
        v = vertical_neighbour(u, 1);
        set_focus(u, v >= 0 ? v : (u->focus + 1) % n);
        return -1;
    case TVUI_KEY_ENTER: case ' ': return activate(u, u->focus);
    case TVUI_KEY_ESC:
        if (u->armed >= 0) { u->armed = -1; u->dirty = 1; }
        return -1;
    default:
        break;
    }
    if (key > 0 && key < 0x80) {
        char c = (char)key;
        if (c >= 'A' && c <= 'Z') c = (char)(c - 'A' + 'a');
        for (int i = 0; i < n; i++)
            if (u->button[i].key && u->button[i].key == c) return activate(u, i);
    }
    return -1;
}

static int hit(const tvui_t *u, int x, int y) {
    if (!u->laid_out) return -1;
    for (int i = 0; i < u->nbuttons; i++)
        if (x >= u->bx[i] && x < u->bx[i] + u->bw[i] &&
            y >= u->by[i] && y < u->by[i] + u->bh[i]) return i;
    return -1;
}

int tvui_mouse(tvui_t *u, int dx, int dy, int left_down) {
    int w = u->w > 0 ? u->w : 1280, h = u->h > 0 ? u->h : 720;
    if (!u->mouse_shown) { u->mouse_shown = 1; u->mouse_x = w / 2; u->mouse_y = h / 2; u->dirty = 1; }
    if (dx > 6 || dx < -6) dx *= 2;
    if (dy > 6 || dy < -6) dy *= 2;
    if (dx || dy) {
        u->mouse_x += dx;
        u->mouse_y += dy;
        if (u->mouse_x < 0) u->mouse_x = 0;
        if (u->mouse_y < 0) u->mouse_y = 0;
        if (u->mouse_x > w - 1) u->mouse_x = w - 1;
        if (u->mouse_y > h - 1) u->mouse_y = h - 1;
        u->dirty = 1;
        int over = hit(u, u->mouse_x, u->mouse_y);
        if (over >= 0) set_focus(u, over);
    }
    int pressed = left_down && !u->mouse_left;
    u->mouse_left = left_down != 0;
    if (pressed) {
        int over = hit(u, u->mouse_x, u->mouse_y);
        if (over >= 0) return activate(u, over);
        if (u->armed >= 0) { u->armed = -1; u->dirty = 1; }
    }
    return -1;
}

void tvui_seen(tvui_t *u, int dev) {
    if ((u->input_devices & dev) != dev) { u->input_devices |= dev; u->dirty = 1; }
}

int tvui_from_hid(uint8_t usage, int shift) {
    if (usage >= 0x04 && usage <= 0x1d) return 'a' + (usage - 0x04);
    if (usage >= 0x1e && usage <= 0x26) return '1' + (usage - 0x1e);
    switch (usage) {
    case 0x27: return '0';
    case 0x28: case 0x58: return TVUI_KEY_ENTER;
    case 0x29: return TVUI_KEY_ESC;
    case 0x2b: return shift ? TVUI_KEY_BACKTAB : TVUI_KEY_TAB;
    case 0x2c: return ' ';
    case 0x2d: case 0x56: return '-';
    case 0x2e: case 0x57: return '+';
    case 0x4f: return TVUI_KEY_RIGHT;
    case 0x50: return TVUI_KEY_LEFT;
    case 0x51: return TVUI_KEY_DOWN;
    case 0x52: return TVUI_KEY_UP;
    default:   return 0;
    }
}

/* ---------------------------------------------------------------- drawing */

static void text(const tvui_canvas_t *c, int x, int y, const char *s, int sc, uint32_t rgb, int max_chars) {
    for (int n = 0; *s && n < max_chars; n++, s++, x += 8 * sc) {
        unsigned char ch = (unsigned char)*s;
        if (ch > 127) ch = '?';
        for (int r = 0; r < 8; r++) {
            unsigned bits = (unsigned char)font8x8_basic[ch][r];
            for (int col = 0; col < 8;) {
                if (!(bits & (1u << col))) { col++; continue; }
                int start = col;
                while (col < 8 && (bits & (1u << col))) col++;
                c->fill(c->ctx, x + start * sc, y + r * sc, (col - start) * sc, sc, rgb);
            }
        }
    }
}

static void frame(const tvui_canvas_t *c, int x, int y, int w, int h, int t, uint32_t rgb) {
    c->fill(c->ctx, x, y, w, t, rgb);
    c->fill(c->ctx, x, y + h - t, w, t, rgb);
    c->fill(c->ctx, x, y, t, h, rgb);
    c->fill(c->ctx, x + w - t, y, t, h, rgb);
}

static void button_text(const tvui_button_t *b, char *out, size_t n) {
    if (b->key >= 'a' && b->key <= 'z') snprintf(out, n, "%s (%c)", b->label, b->key - 'a' + 'A');
    else if (b->key) snprintf(out, n, "%s (%c)", b->label, b->key);
    else snprintf(out, n, "%s", b->label);
}

static void layout(tvui_t *u, int sc, int x0, int x1, int y0) {
    int pad = 5 * sc, gap = 4 * sc, x = x0, y = y0, bh = 8 * sc + 2 * pad;
    for (int i = 0; i < u->nbuttons; i++) {
        char t[48];
        button_text(&u->button[i], t, sizeof(t));
        int bw = (int)strlen(t) * 8 * sc + 2 * pad;
        if (x > x0 && x + bw > x1) { x = x0; y += bh + gap; }
        u->bx[i] = x; u->by[i] = y; u->bw[i] = bw; u->bh[i] = bh;
        x += bw + gap;
    }
    u->laid_out = 1;
}

static const char *const cursor_rows[] = {
    "X", "XX", "X.X", "X..X", "X...X", "X....X", "X.....X", "X......X", "X.......X", "X........X",
    "X.....XXXX", "X..X..X", "X.X X..X", "XX  X..X", "X   X..X", "    X..X", "     XX",
};

static void draw_cursor(const tvui_canvas_t *c, int x, int y, int sc) {
    int s = sc > 1 ? sc - 1 : 1;
    for (int r = 0; r < (int)(sizeof(cursor_rows) / sizeof(cursor_rows[0])); r++)
        for (int k = 0; cursor_rows[r][k]; k++) {
            char p = cursor_rows[r][k];
            if (p == 'X') c->fill(c->ctx, x + k * s, y + r * s, s, s, 0x000000u);
            else if (p == '.') c->fill(c->ctx, x + k * s, y + r * s, s, s, 0xffffffu);
        }
}

void tvui_draw(tvui_t *u, const tvui_canvas_t *c) {
    int w = c->w, h = c->h;
    if (w <= 0 || h <= 0) return;
    if (w != u->w || h != u->h) { u->w = w; u->h = h; u->laid_out = 0; }
    int nlines = u->nlines;
    if (nlines < 0) nlines = 0;
    if (nlines > TVUI_MAX_LINES) nlines = TVUI_MAX_LINES;
    if (nlines != u->last_nlines) { u->last_nlines = nlines; u->laid_out = 0; }

    int sc = w >= 1600 ? 3 : (w >= 900 ? 2 : 1);
    int mx = w / 16, my = h / 14, lh = 12 * sc;
    int cols = (w - 2 * mx - 4 * sc) / (8 * sc);
    if (cols < 1) cols = 1;

    c->fill(c->ctx, 0, 0, w, h, C_BG);
    c->fill(c->ctx, mx, my, w - 2 * mx, 3 * sc, C_ACCENT);
    text(c, mx, my + 8 * sc, u->title ? u->title : "", sc + 1, TVUI_GREEN, (w - 2 * mx) / (8 * (sc + 1)));

    int y = my + 8 * sc + 8 * (sc + 1) + 3 * lh / 2;
    int card_y = y - lh / 2;
    int hy = h - my - lh;
    int max_card_bottom = hy - 5 * lh - (8 * sc + 10 * sc);
    int visible_lines = nlines;
    while (visible_lines > 1 && card_y + visible_lines * lh + lh > max_card_bottom) visible_lines--;
    int card_h = visible_lines * lh + lh;
    c->fill(c->ctx, mx, card_y, w - 2 * mx, card_h, C_CARD);
    frame(c, mx, card_y, w - 2 * mx, card_h, 1, C_BORDER);
    for (int i = 0; i < visible_lines; i++, y += lh)
        text(c, mx + 4 * sc, y, u->line[i], sc, u->color[i] ? u->color[i] : TVUI_TEXT, cols);

    y = card_y + card_h + lh;
    if (!u->laid_out) layout(u, sc, mx, w - mx, y);
    for (int i = 0; i < u->nbuttons; i++) {
        const tvui_button_t *b = &u->button[i];
        int focus = i == u->focus, armed = i == u->armed;
        int over = u->mouse_shown && u->mouse_x >= u->bx[i] && u->mouse_x < u->bx[i] + u->bw[i] &&
            u->mouse_y >= u->by[i] && u->mouse_y < u->by[i] + u->bh[i];
        uint32_t bg = armed ? C_ARMED : focus ? C_BTN_FOCUS : over ? C_BTN_HOVER : C_BTN;
        c->fill(c->ctx, u->bx[i], u->by[i], u->bw[i], u->bh[i], bg);
        frame(c, u->bx[i], u->by[i], u->bw[i], u->bh[i], focus ? 2 * sc : 1, focus ? C_FOCUS_BD : C_BORDER);
        char t[48];
        button_text(b, t, sizeof(t));
        text(c, u->bx[i] + 5 * sc, u->by[i] + 5 * sc, t, sc, b->enabled ? 0xffffffu : TVUI_MUTED, 47);
    }
    int last = u->nbuttons ? u->by[u->nbuttons - 1] + u->bh[u->nbuttons - 1] : y;
    y = last + lh;
    if (u->armed >= 0 && u->armed < u->nbuttons) {
        char t[TVUI_LINE_LEN];
        snprintf(t, sizeof(t), "Press \"%s\" again to confirm (move away to cancel).", u->button[u->armed].label);
        text(c, mx, y, t, sc, TVUI_YELLOW, cols);
    } else if (u->note[0]) {
        text(c, mx, y, u->note, sc, u->note_color ? u->note_color : TVUI_TEXT, cols);
    }

    text(c, mx, hy - 2 * lh, u->help ? u->help : "Move: D-pad/arrows   Press: Enter   Cancel: Esc", sc, TVUI_MUTED, cols);
    text(c, mx, hy - lh, "Keyboard: the key in ( ) presses that button.   Mouse: point, click.", sc, TVUI_MUTED, cols);
    char dev[96];
    snprintf(dev, sizeof(dev), "Input seen: %s%s%s%s",
        (u->input_devices & TVUI_DEV_PAD) ? "gamepad " : "",
        (u->input_devices & TVUI_DEV_KB) ? "keyboard " : "",
        (u->input_devices & TVUI_DEV_MOUSE) ? "mouse (point and click)" : "",
        u->input_devices ? "" : "none yet (plug in a pad, keyboard or mouse)");
    text(c, mx, hy, dev, sc, TVUI_MUTED, cols);

    if (u->mouse_shown) draw_cursor(c, u->mouse_x, u->mouse_y, sc);
    u->dirty = 0;
}
