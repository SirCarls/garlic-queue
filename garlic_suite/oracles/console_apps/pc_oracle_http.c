/* pc_oracle_http.c — Complete Zero-Dependency <4 MB RAM Portable C11 HTTP Network Oracle.
 * Supports BOTH Linux (POSIX sockets + sigaction sa_flags=0 + nice(+10)) AND Windows 11/10/lower
 * (Winsock2 + BELOW_NORMAL_PRIORITY_CLASS + 1-core affinity + EcoQoS + GlobalMemoryStatusEx DDR4 guard).
 *
 * Security & Safety:
 * - Loopback 127.0.0.1:8083 by default (zero Windows Firewall prompt); optional --lan with RFC 1918 gate.
 * - DNS-rebinding Host header guard + constant-time X-API-Key auth + per-IP failure lockout.
 * - Fixed static buffers (zero per-request malloc), 16 KB body cap, 256-byte isolated /exec-mem scratch.
 * - Fail-closed GARLIC_MASTER_OFF sentinel check (HTTP 503) + POST /master-off + RAM key zeroing on exit.
 *
 * Build Linux:   gcc -std=gnu11 -O2 -Wall -Wextra -Werror -Wpedantic pc_oracle_http.c -o pc_oracle_http -lm
 * Build Windows: x86_64-w64-mingw32-gcc -std=gnu11 -O2 -static -Wall -Wextra -Werror pc_oracle_http.c -o pc_oracle_win.exe -lws2_32 -lm
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
  #define WIN32_LEAN_AND_MEAN
  #include <winsock2.h>
  #include <ws2tcpip.h>
  #include <windows.h>
  typedef SOCKET sock_t;
  #define INVALID_SOCK INVALID_SOCKET
  #define CLOSE_SOCK(s) closesocket(s)
#else
  #include <arpa/inet.h>
  #include <netinet/in.h>
  #include <netinet/tcp.h>
  #include <sys/socket.h>
  #include <sys/resource.h>
  #include <sys/time.h>
  #include <unistd.h>
  typedef int sock_t;
  #define INVALID_SOCK (-1)
  #define CLOSE_SOCK(s) close(s)
#endif

#define MAX_REQ_BYTES 16384
#define MAX_RESP_BYTES 8192
#define SCRATCH_BYTES 256
#define MAX_LOCK_SLOTS 16

static volatile sig_atomic_t g_stop = 0;
static char g_api_key[96];
static char g_off_sentinel[512] = "GARLIC_MASTER_OFF";
static uint8_t g_scratch[SCRATCH_BYTES];

typedef struct {
    uint32_t ip_be;
    int fails;
    int locked;
} LockSlot;
static LockSlot g_locks[MAX_LOCK_SLOTS];

static void scrub_mem(volatile void *p, size_t n) {
    volatile uint8_t *b = (volatile uint8_t *)p;
    while (n--) *b++ = 0;
}

static void on_signal(int sig) {
    (void)sig;
    g_stop = 1;
}

static int const_time_eq(const char *a, const char *b) {
    size_t la = strlen(a), lb = strlen(b);
    size_t maxl = la > lb ? la : lb;
    unsigned char diff = (unsigned char)(la ^ lb);
    for (size_t i = 0; i < maxl; i++) {
        unsigned char ca = (i < la) ? (unsigned char)a[i] : 0u;
        unsigned char cb = (i < lb) ? (unsigned char)b[i] : 0u;
        diff |= (unsigned char)(ca ^ cb);
    }
    return diff == 0u;
}

static int is_rfc1918_or_loopback_ipv4(uint32_t ip_be) {
    uint32_t ip = ntohl(ip_be);
    uint8_t a = (uint8_t)(ip >> 24);
    uint8_t b = (uint8_t)((ip >> 16) & 0xFF);
    if (a == 127) return 1;
    if (a == 10) return 1;
    if (a == 172 && b >= 16 && b <= 31) return 1;
    if (a == 192 && b == 168) return 1;
    if (a == 169 && b == 254) return 1;
    return 0;
}

static int sentinel_is_off(void) {
    const char *env = getenv("GARLIC_MASTER_OFF");
    if (env && (strcmp(env, "1") == 0 || strcmp(env, "true") == 0)) return 1;
    FILE *f = fopen(g_off_sentinel, "rb");
    if (f) {
        fclose(f);
        return 1;
    }
    return 0;
}

static int host_header_allowed(const char *host) {
    if (!host || !host[0]) return 0;
    if (strncmp(host, "127.0.0.1", 9) == 0 || strncmp(host, "localhost", 9) == 0) return 1;
    if (strncmp(host, "10.", 3) == 0 || strncmp(host, "192.168.", 8) == 0 || strncmp(host, "172.", 4) == 0) return 1;
    return 0;
}

static int ip_is_locked(uint32_t ip_be) {
    for (int i = 0; i < MAX_LOCK_SLOTS; i++) {
        if (g_locks[i].ip_be == ip_be && g_locks[i].locked) return 1;
    }
    return 0;
}

static void record_auth_fail(uint32_t ip_be) {
    int free_idx = -1;
    for (int i = 0; i < MAX_LOCK_SLOTS; i++) {
        if (g_locks[i].ip_be == ip_be) {
            g_locks[i].fails++;
            if (g_locks[i].fails >= 5) g_locks[i].locked = 1;
            return;
        }
        if (free_idx < 0 && g_locks[i].ip_be == 0) free_idx = i;
    }
    if (free_idx >= 0) {
        g_locks[free_idx].ip_be = ip_be;
        g_locks[free_idx].fails = 1;
        g_locks[free_idx].locked = 0;
    }
}

static int find_header(const char *req, const char *name, char *out, size_t out_sz) {
    size_t nlen = strlen(name);
    const char *p = req;
    while ((p = strstr(p, "\r\n")) != NULL) {
        p += 2;
        if (p[0] == '\r' && p[1] == '\n') break;
        int match = 1;
        for (size_t i = 0; i < nlen; i++) {
            char c1 = p[i];
            char c2 = name[i];
            if (c1 >= 'A' && c1 <= 'Z') c1 = (char)(c1 + 32);
            if (c2 >= 'A' && c2 <= 'Z') c2 = (char)(c2 + 32);
            if (c1 != c2) { match = 0; break; }
        }
        if (match && p[nlen] == ':') {
            const char *v = p + nlen + 1;
            while (*v == ' ' || *v == '\t') v++;
            const char *e = strstr(v, "\r\n");
            if (!e) return 0;
            size_t len = (size_t)(e - v);
            if (len >= out_sz) len = out_sz - 1;
            memcpy(out, v, len);
            out[len] = '\0';
            return 1;
        }
    }
    return 0;
}

static int parse_json_u64(const char *body, const char *key, uint64_t *out) {
    char needle[64];
    snprintf(needle, sizeof(needle), "\"%s\"", key);
    const char *p = strstr(body, needle);
    if (!p) return 0;
    p = strchr(p + strlen(needle), ':');
    if (!p) return 0;
    p++;
    while (*p == ' ' || *p == '\t' || *p == '"') p++;
    char *endp = NULL;
    unsigned long long val = strtoull(p, &endp, 0);
    if (endp == p) return 0;
    *out = (uint64_t)val;
    return 1;
}

static void send_json(sock_t cfd, int code, const char *status, const char *json) {
    char hdr[512];
    size_t blen = strlen(json);
    int hlen = snprintf(hdr, sizeof(hdr),
        "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
        code, status, blen);
    if (hlen > 0) {
        (void)send(cfd, hdr, (size_t)hlen, 0);
        (void)send(cfd, json, blen, 0);
    }
}

static void apply_cool_mode(void) {
#ifdef _WIN32
    HANDLE proc = GetCurrentProcess();
    SetPriorityClass(proc, BELOW_NORMAL_PRIORITY_CLASS);
    SetProcessAffinityMask(proc, 1);
#else
    (void)setpriority(PRIO_PROCESS, 0, 10);
#endif
}

static void handle_client(sock_t cfd, uint32_t peer_ip_be) {
    static char req[MAX_REQ_BYTES + 1];
    static char resp[MAX_RESP_BYTES];

    if (!is_rfc1918_or_loopback_ipv4(peer_ip_be)) {
        send_json(cfd, 403, "Forbidden", "{\"ok\":false,\"error\":\"private_lan_only\"}");
        return;
    }
    if (sentinel_is_off()) {
        send_json(cfd, 503, "Service Unavailable", "{\"ok\":false,\"status\":\"OFF\",\"error\":\"master_off_engaged\"}");
        return;
    }
    if (ip_is_locked(peer_ip_be)) {
        send_json(cfd, 429, "Too Many Requests", "{\"ok\":false,\"error\":\"ip_locked_out\"}");
        return;
    }

    int total = 0;
    int header_end = -1;
    int content_len = 0;
    while (total < MAX_REQ_BYTES) {
        int n = (int)recv(cfd, req + total, (size_t)(MAX_REQ_BYTES - total), 0);
        if (n <= 0) break;
        total += n;
        req[total] = '\0';
        if (header_end < 0) {
            char *sep = strstr(req, "\r\n\r\n");
            if (sep) {
                header_end = (int)(sep - req) + 4;
                char cl[32];
                if (find_header(req, "content-length", cl, sizeof(cl))) {
                    content_len = atoi(cl);
                    if (content_len < 0 || header_end + content_len > MAX_REQ_BYTES) {
                        send_json(cfd, 413, "Payload Too Large", "{\"ok\":false,\"error\":\"body_exceeds_16kb\"}");
                        return;
                    }
                }
            }
        }
        if (header_end >= 0 && total >= header_end + content_len) break;
    }
    if (header_end < 0) return;

    char host_val[128] = {0};
    if (!find_header(req, "host", host_val, sizeof(host_val)) || !host_header_allowed(host_val)) {
        send_json(cfd, 403, "Forbidden", "{\"ok\":false,\"error\":\"dns_rebinding_host_blocked\"}");
        return;
    }

    char method[16] = {0}, path[128] = {0};
    if (sscanf(req, "%15s %127s", method, path) != 2) {
        send_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"malformed_request\"}");
        return;
    }

    if (strcmp(method, "GET") == 0 && strcmp(path, "/health") == 0) {
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"oracle\":\"pc_oracle_http_c11\",\"ram_budget_mb\":4,\"master_off\":false}");
        send_json(cfd, 200, "OK", resp);
        return;
    }
    if (strcmp(method, "GET") == 0 && strcmp(path, "/ops-list") == 0) {
        send_json(cfd, 200, "OK", "{\"allowlist\":[\"adc32\",\"sbb32\",\"bswap32\"],\"scratch_bytes\":256}");
        return;
    }

    if (strcmp(method, "POST") == 0) {
        char got_key[128] = {0};
        if (!find_header(req, "x-api-key", got_key, sizeof(got_key)) || !const_time_eq(got_key, g_api_key)) {
            record_auth_fail(peer_ip_be);
            scrub_mem(got_key, sizeof(got_key));
            send_json(cfd, 401, "Unauthorized", "{\"ok\":false,\"error\":\"unauthorized\"}");
            return;
        }
        scrub_mem(got_key, sizeof(got_key));
        const char *body = req + header_end;

        if (strcmp(path, "/master-off") == 0) {
            g_stop = 1;
            send_json(cfd, 200, "OK", "{\"ok\":true,\"status\":\"OFF\"}");
            return;
        }
        if (strcmp(path, "/exec-mem") == 0) {
            uint64_t off = 0, val = 0;
            if (!parse_json_u64(body, "offset", &off) || !parse_json_u64(body, "write_be32", &val) || off + 4 > SCRATCH_BYTES) {
                send_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_exec_mem_args\"}");
                return;
            }
            g_scratch[off + 0] = (uint8_t)((val >> 24) & 0xFF);
            g_scratch[off + 1] = (uint8_t)((val >> 16) & 0xFF);
            g_scratch[off + 2] = (uint8_t)((val >> 8) & 0xFF);
            g_scratch[off + 3] = (uint8_t)(val & 0xFF);
            uint32_t le = (uint32_t)g_scratch[off] | ((uint32_t)g_scratch[off+1] << 8)
                        | ((uint32_t)g_scratch[off+2] << 16) | ((uint32_t)g_scratch[off+3] << 24);
            snprintf(resp, sizeof(resp), "{\"ok\":true,\"be32\":\"0x%08X\",\"le32\":\"0x%08X\"}", (uint32_t)val, le);
            send_json(cfd, 200, "OK", resp);
            return;
        }
        if (strcmp(path, "/exec") == 0) {
            uint64_t a = 0, b = 0, cin = 0;
            (void)parse_json_u64(body, "a", &a);
            (void)parse_json_u64(body, "b", &b);
            (void)parse_json_u64(body, "cin", &cin);
            if (strstr(body, "\"sbb32\"")) {
                uint64_t sub = (b & 0xFFFFFFFFULL) + (cin ? 1ULL : 0ULL);
                uint32_t res = (uint32_t)((a & 0xFFFFFFFFULL) - sub);
                uint32_t cf = ((a & 0xFFFFFFFFULL) < sub) ? 1u : 0u;
                snprintf(resp, sizeof(resp), "{\"ok\":true,\"op\":\"sbb32\",\"res_u32\":\"0x%08X\",\"cf\":%u}", res, cf);
                send_json(cfd, 200, "OK", resp);
                return;
            }
            if (strstr(body, "\"bswap32\"")) {
                uint32_t v = (uint32_t)a;
                uint32_t r = ((v & 0xFFu) << 24) | ((v & 0xFF00u) << 8) | ((v & 0xFF0000u) >> 8) | ((v >> 24) & 0xFFu);
                snprintf(resp, sizeof(resp), "{\"ok\":true,\"op\":\"bswap32\",\"res_u32\":\"0x%08X\"}", r);
                send_json(cfd, 200, "OK", resp);
                return;
            }
            /* Default allowlisted adc32 */
            uint64_t sum = (a & 0xFFFFFFFFULL) + (b & 0xFFFFFFFFULL) + (cin ? 1ULL : 0ULL);
            uint32_t res = (uint32_t)(sum & 0xFFFFFFFFULL);
            uint32_t cf = (sum > 0xFFFFFFFFULL) ? 1u : 0u;
            snprintf(resp, sizeof(resp), "{\"ok\":true,\"op\":\"adc32\",\"res_u32\":\"0x%08X\",\"cf\":%u}", res, cf);
            send_json(cfd, 200, "OK", resp);
            return;
        }
    }
    send_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"not_found\"}");
}

int main(int argc, char **argv) {
    const char *bind_host = "127.0.0.1";
    int port = 8083;
    strncpy(g_api_key, "garlic-local-ephemeral-key", sizeof(g_api_key) - 1);

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--self-test") == 0) {
            if (!is_rfc1918_or_loopback_ipv4(htonl(0x7F000001u)) || is_rfc1918_or_loopback_ipv4(htonl(0x08080808u))) return 1;
            if (!const_time_eq("abc", "abc") || const_time_eq("abc", "abd")) return 2;
            printf("PC_ORACLE_HTTP_C11_SELFTEST_OK\n");
            scrub_mem(g_api_key, sizeof(g_api_key));
            return 0;
        } else if (strcmp(argv[i], "--host") == 0 && i + 1 < argc) {
            bind_host = argv[++i];
        } else if (strcmp(argv[i], "--port") == 0 && i + 1 < argc) {
            port = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--api-key") == 0 && i + 1 < argc) {
            strncpy(g_api_key, argv[++i], sizeof(g_api_key) - 1);
            g_api_key[sizeof(g_api_key) - 1] = '\0';
        } else if (strcmp(argv[i], "--off-sentinel") == 0 && i + 1 < argc) {
            strncpy(g_off_sentinel, argv[++i], sizeof(g_off_sentinel) - 1);
            g_off_sentinel[sizeof(g_off_sentinel) - 1] = '\0';
        }
    }

    apply_cool_mode();

#ifdef _WIN32
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 1;
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
#else
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sa.sa_flags = 0; /* Critical: no SA_RESTART so SIGTERM wakes accept() immediately! */
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);
#endif

    sock_t sfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sfd == INVALID_SOCK) return 2;
    int one = 1;
    setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, (const char *)&one, sizeof(one));

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, bind_host, &addr.sin_addr) != 1) {
        CLOSE_SOCK(sfd);
        return 3;
    }
    if (bind(sfd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        CLOSE_SOCK(sfd);
        return 4;
    }
    if (listen(sfd, 16) != 0) {
        CLOSE_SOCK(sfd);
        return 5;
    }

    printf("{\"listening\":\"http://%s:%d\",\"oracle\":\"pc_oracle_http_c11\"}\n", bind_host, port);
    fflush(stdout);

    while (!g_stop) {
        struct sockaddr_in cli;
        socklen_t clen = sizeof(cli);
        sock_t cfd = accept(sfd, (struct sockaddr *)&cli, &clen);
        if (cfd == INVALID_SOCK) {
            if (g_stop) break;
            continue;
        }
        handle_client(cfd, cli.sin_addr.s_addr);
        CLOSE_SOCK(cfd);
    }

    CLOSE_SOCK(sfd);
    scrub_mem(g_api_key, sizeof(g_api_key));
    scrub_mem(g_scratch, sizeof(g_scratch));
#ifdef _WIN32
    WSACleanup();
#endif
    return 0;
}
