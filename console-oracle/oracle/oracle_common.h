/* Shared by the PS3 and Xbox 360 oracles: request parsing, the instruction
 * runner, and the /ops, /exec and /exec-bin endpoints. Both consoles are
 * big-endian PowerPC, so records are copied as they are. */
#pragma once
#include <stdint.h>
#include <stddef.h>

typedef struct {
    const char *name;
    uint8_t nimm;
    int16_t imm[3];
    uint8_t cls;
    uint32_t word;
    uint8_t mem;    /* memory entries: access size | ORACLE_MEM_SELF_ALIGN | ORACLE_MEM_UNALIGNED_OK */
} oracle_op_t;

/* What an op touches (matches ops_table.py). */
#define ORACLE_VEC   1
#define ORACLE_FPU   2
#define ORACLE_GPR   4
#define ORACLE_CR    8
#define ORACLE_XER   16
#define ORACLE_VSCR  32
#define ORACLE_FPSCR 64
#define ORACLE_MEM   128 /* reads or writes memory: only the scratch buffer below (Xbox 360 only) */

/* Memory entries. The runner sets rA (r6) to the scratch buffer and clamps rB (r7, the offset) so the access stays
 * inside it; nothing else in memory can be reached. The buffer is aligned to its size, so it sits in one page and an
 * address's low bits equal the offset's. */
#define ORACLE_SCRATCH_SIZE      256
#define ORACLE_MEM_SIZE_MASK     0x3F
#define ORACLE_MEM_SELF_ALIGN    0x80
#define ORACLE_MEM_UNALIGNED_OK  0x40
/* oracle_state_t.mem_flags (from the request): allow an unaligned offset for an ORACLE_MEM_UNALIGNED_OK entry. */
#define ORACLE_MEMF_UNALIGNED    1u

/* Register file seen by the instruction. Offsets are used by the runner's
 * assembly; oracle_common.c checks them at compile time. */
typedef struct __attribute__((aligned(16))) {
    uint8_t  vr[4][16];     /*   0  v1..v4 = vD vA vB vC, in and out */
    uint8_t  vscr_in[16];   /*  64  VSCR in word 3 */
    uint8_t  vscr_out[16];  /*  80 */
    uint8_t  vscr_save[16]; /*  96  the caller's VSCR, put back afterwards */
    uint64_t fpr[4];        /* 112  f1..f4 = fD fA fB fC bit patterns */
    uint64_t fpscr_in;      /* 144  low 32 bits used */
    uint64_t fpscr_out;     /* 152 */
    uint64_t fpscr_save;    /* 160  the caller's FPSCR */
    uint64_t gpr[4];        /* 168  r5..r8 = rD rA rB rC */
    uint64_t xer;           /* 200 */
    uint32_t cr;            /* 208 */
    uint32_t mem_flags;     /* 212  ORACLE_MEMF_*, read by the runner, not by the instruction */
    uint32_t pad[2];
} oracle_state_t;

/* Binary batch record (POST /exec-bin): ORACLE_REC_SIZE bytes, big-endian.
 *   0  u32  op index (reply: 0 = ran, 1 = no such op)
 *   4  u32  CR
 *   8  u32  FPSCR
 *  12  u32  VSCR
 *  16  u64  XER
 *  24  u64  rD rA rB rC
 *  56  u64  fD fA fB fC (bit patterns)
 *  88  u32  reserved (reply: the instruction word)
 *  92  u32  memory entries: ORACLE_MEMF_* flags (reply: CRC-32 of the scratch buffer afterwards, else 0)
 *  96  16B  vD vA vB vC
 */
#define ORACLE_REC_SIZE  160
#define ORACLE_MAX_BATCH 400

/* Memory batch record (POST /exec-mem, Xbox 360): a 160-byte record as above, then the 256-byte scratch buffer
 * (in: its contents before the instruction; reply: after). For memory entries rB is the offset into the buffer;
 * the reply's rA is 0 and its rB is the offset actually used (clamped, and aligned unless the flags allow). */
#define ORACLE_MEM_REC_SIZE  (ORACLE_REC_SIZE + ORACLE_SCRATCH_SIZE)
#define ORACLE_MEM_MAX_BATCH 150

typedef struct {
    int status;
    const char *ctype;
    const uint8_t *body;
    size_t len;
} oracle_reply_t;

extern const unsigned oracle_num_ops;
extern const char oracle_table_hash[];
extern const char oracle_target[];

/* Run op `index` on the state. index must be < oracle_num_ops. */
void oracle_run(oracle_state_t *s, uint32_t index);
int oracle_find_op(const char *name, int nimm, const int *imm);

/* Short text about the last instruction call ("fadds -> 3.5", "batch of 40 instructions"), set by the
 * handlers below and the compact forms, for the TV screen's list of recent calls. No address or key in it. */
#define ORACLE_CALL_TEXT 72
extern char oracle_last_call[ORACLE_CALL_TEXT];

/* Handles GET /ops, GET /ops-list, POST /exec, POST /exec-bin, POST /exec-mem and POST /sweep. `head` is the request line
 * and headers (NUL-terminated). Returns 1 and fills *r when the path is one of
 * these, 0 otherwise. The caller checks the API key first. */
int oracle_route(const char *head, const uint8_t *body, size_t body_len, oracle_reply_t *r);

/* Key check with a per-address lockout: ORACLE_LOCK_AFTER wrong keys in a row
 * lock that address out for ORACLE_LOCK_MS (doubling each time, up to 15 min). */
#define ORACLE_AUTH_OK     0
#define ORACLE_AUTH_BAD    1
#define ORACLE_AUTH_LOCKED 2
#define ORACLE_LOCK_AFTER  8
#define ORACLE_LOCK_MS     30000u
int oracle_auth(uint32_t ip, const char *got_key, const char *key, uint32_t now_ms);

/* Sweep: see oracle_common.c. Each program supplies oracle_now_ms(). */
uint32_t oracle_now_ms(void);
/* A short description of the hardware, e.g. "Xbox 360 Jasper (CPU PVR 0x00710500)". */
const char *oracle_model(void);
uint64_t oracle_sweep(const oracle_state_t *base, uint32_t index, int counter_field, uint64_t seed,
                      uint64_t start, uint64_t count);
uint64_t oracle_sweep_hash_case(uint64_t h, const oracle_state_t *s, uint8_t cls);
/* Sweep masks: which output bits a sweep hashes (a model that keeps only some of them, or a field the ISA
 * leaves undefined, can still be compared). Each word is ANDed before it goes into the hash, so all ones
 * (the default) hashes exactly as a sweep without masks, and 0 still feeds a 0: the hash always takes the
 * same words per case. vd applies to both 64-bit halves of vD. */
typedef struct {
    uint64_t vd, vscr, fd, fpscr, rd, xer, cr;
} oracle_sweep_masks_t;
#define ORACLE_SWEEP_MASKS_ALL {~0ull, ~0ull, ~0ull, ~0ull, ~0ull, ~0ull, ~0ull}
uint64_t oracle_sweep_hash_case_masked(uint64_t h, const oracle_state_t *s, uint8_t cls,
                                       const oracle_sweep_masks_t *m);
uint64_t oracle_sweep_masked(const oracle_state_t *base, uint32_t index, int counter_field, uint64_t seed,
                             uint64_t start, uint64_t count, const oracle_sweep_masks_t *m);
uint64_t oracle_f32_to_f64_bits(uint32_t w);

/* GET / and GET /index.html: the web page (no key needed; it asks for one). */
int oracle_page(const char *head, oracle_reply_t *r);

/* Checks run from the TV panel. Each writes one line for the screen.
 * oracle_selftest returns 1 when every known answer matched. */
int oracle_selftest(char *msg, size_t n);
void oracle_speedtest(char *msg, size_t n);

/* Compact answers for the Bluetooth link (oracle/btlink.h): the same parsing and checks as
 * /exec, /sweep and /exec-bin, binary results (first byte 0 = ok, 1 = error text follows).
 * Each returns the reply length, or 0 when the request is malformed or the reply won't fit. */
size_t oracle_hello_compact(uint8_t *out, size_t cap);
size_t oracle_exec_compact(const char *json, uint8_t *out, size_t cap);
size_t oracle_sweep_compact(const char *json, uint8_t *out, size_t cap);
size_t oracle_batch_compact(const uint8_t *in, size_t len, uint8_t *out, size_t cap);

/* Small helpers both programs use. */
const char *json_find_val(const char *json, const char *key);
int json_get_str(const char *json, const char *key, char *out, size_t max_len);
int json_get_u64(const char *json, const char *key, uint64_t *out);
int json_get_f64(const char *json, const char *key, double *out);
int parse_hex_any(const char *hex, uint8_t *out, size_t max_bytes);
int get_header_value(const char *headers, const char *name, char *out, size_t max_len);
int secure_eq(const char *a, const char *b);
int is_private_lan(uint32_t ip_host_order);
/* Who may connect: a private (RFC 1918) address on the console's own subnet. Addresses are in host
 * order; pass 0 for my_ip/my_mask while the console has no address yet (then any private peer). */
int oracle_peer_allowed(uint32_t peer, uint32_t my_ip, uint32_t my_mask);
/* Checks the Host, Origin and Sec-Fetch-Site headers of a request (head = request line and headers):
 * 0 means refuse with 403. Stops other websites, and DNS-rebinding tricks, from using the browser of
 * someone on your network to reach the console. */
int oracle_check_request(const char *head);

/* Hardware "try / catch" exception recovery record for single-snippet execution. */
typedef struct {
    volatile uint32_t armed;      /* 1 while executing a single 2-word (insn + blr) snippet */
    volatile uint32_t trapped;    /* 1 if an exception (0x700 / 0x600 / 0xF20) was caught */
    volatile uint32_t vector;     /* exception vector caught, e.g. 0x700, 0x600, 0xF20 */
    volatile uint64_t srr0;       /* faulting instruction address before skipping +4 to blr */
    volatile uint64_t srr1;       /* machine state / trap reason bits from SRR1 */
    volatile uint64_t resume_pc;  /* expected address of the trailing blr instruction */
    volatile uint32_t trap_count; /* lifetime caught traps since boot */
} oracle_try_state_t;

extern oracle_try_state_t oracle_try_ctx;
int oracle_try_handle_exception(uint32_t vector, uint64_t *srr0, uint64_t srr1);

/* Optional cooperative input-poll hook called periodically during long sweeps/batches
 * so controller/HID input never stalls while processing requests. Default NULL. */
extern void (*oracle_input_poll_hook)(void);
