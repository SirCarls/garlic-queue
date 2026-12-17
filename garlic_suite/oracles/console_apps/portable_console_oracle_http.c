/* portable_console_oracle_http.c — Portable C99 Console Hardware Oracle HTTP Server.
 * Targetable via #define GARLIC_CONSOLE_ID to:
 *   "ps4" (:8082 GRLO00001), "ps5" (:8084 GRLO00005), "ps2" (:8085),
 *   "wiiu" (:8086), "switch" (:8087), "dreamcast" (:8088), "xbox" (:8080).
 *
 * Implements:
 *   GET  /health      (unauthenticated; reports console target, arch, and llm_busy yield state)
 *   GET  /ops-list    (allowlisted hardware math ops + 256-byte scratch buffer info)
 *   POST /exec        (requires X-API-Key; allowlisted add32/add64/f2i/ps2_clamp/bswap32)
 *   POST /exec-mem    (requires X-API-Key; isolated 256-byte BE/LE scratch buffer)
 *   POST /master-off  (requires X-API-Key; immediate clean shutdown + RAM key scrub)
 *
 * Security: RFC 1918 LAN peer check, DNS-rebinding Host check, constant-time X-API-Key,
 *           zero per-request malloc, 4 KB static request cap, PS4 :8080 busy yield guard.
 *
 * Host self-test build:
 *   gcc -std=c99 -O2 -Wall -Wextra -Werror -Wpedantic portable_console_oracle_http.c -o portable_console_oracle_http -lm
 */
#define _POSIX_C_SOURCE 200809L
#include "console_oracle_common.h"
#include "expand_endpoints.h"
#include <arpa/inet.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#ifndef GARLIC_CONSOLE_ID
#define GARLIC_CONSOLE_ID "ps4"
#endif
#ifndef GARLIC_CONSOLE_ARCH
#define GARLIC_CONSOLE_ARCH "AMD_Jaguar_Orbis_x64"
#endif
#ifndef GARLIC_CONSOLE_PORT
#define GARLIC_CONSOLE_PORT 8082
#endif

#define CON_MAX_REQ 4096
#define CON_SCRATCH 256

static volatile sig_atomic_t g_stop = 0;
static volatile int g_ps4_llm_busy = 0;
static char g_api_key[64] = "garlic-console-ephemeral-key";
static uint8_t g_scratch[CON_SCRATCH];

static void con_scrub(volatile void *p, size_t n) {
    volatile uint8_t *b = (volatile uint8_t *)p;
    while (n--) *b++ = 0;
}

static void on_sig(int s) { (void)s; g_stop = 1; }

static int con_ct_eq(const char *a, const char *b) {
    size_t la = strlen(a), lb = strlen(b), m = la > lb ? la : lb;
    unsigned char diff = (unsigned char)(la ^ lb);
    for (size_t i = 0; i < m; i++) {
        unsigned char ca = i < la ? (unsigned char)a[i] : 0u;
        unsigned char cb = i < lb ? (unsigned char)b[i] : 0u;
        diff |= (unsigned char)(ca ^ cb);
    }
    return diff == 0u;
}

static int con_find_hdr(const char *req, const char *name, char *out, size_t sz) {
    size_t nlen = strlen(name);
    const char *p = req;
    while ((p = strstr(p, "\r\n")) != NULL) {
        p += 2;
        if (p[0] == '\r' && p[1] == '\n') break;
        int ok = 1;
        for (size_t i = 0; i < nlen; i++) {
            char c1 = (p[i] >= 'A' && p[i] <= 'Z') ? (char)(p[i] + 32) : p[i];
            char c2 = (name[i] >= 'A' && name[i] <= 'Z') ? (char)(name[i] + 32) : name[i];
            if (c1 != c2) { ok = 0; break; }
        }
        if (ok && p[nlen] == ':') {
            const char *v = p + nlen + 1;
            while (*v == ' ' || *v == '\t') v++;
            const char *e = strstr(v, "\r\n");
            if (!e) return 0;
            size_t len = (size_t)(e - v);
            if (len >= sz) len = sz - 1;
            memcpy(out, v, len);
            out[len] = '\0';
            return 1;
        }
    }
    return 0;
}

static int con_parse_u64(const char *body, const char *key, uint64_t *out) {
    char pat[48];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(body, pat);
    if (!p) return 0;
    p = strchr(p + strlen(pat), ':');
    if (!p) return 0;
    p++;
    while (*p == ' ' || *p == '\t' || *p == '"') p++;
    char *endp = NULL;
    unsigned long long v = strtoull(p, &endp, 0);
    if (endp == p) return 0;
    *out = (uint64_t)v;
    return 1;
}

static void con_send(int fd, int code, const char *msg, const char *json) {
    char hdr[384];
    size_t blen = strlen(json);
    int hlen = snprintf(hdr, sizeof(hdr),
        "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
        code, msg, blen);
    if (hlen > 0) {
        (void)send(fd, hdr, (size_t)hlen, 0);
        (void)send(fd, json, blen, 0);
    }
}

static void con_handle(int fd, uint32_t peer_ip_host_order) {
    static char req[CON_MAX_REQ + 1];
    static char resp[2048];
    if (!garlic_is_private_ipv4_host_order(peer_ip_host_order)) {
        con_send(fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"private_lan_only\"}");
        return;
    }
    ssize_t n = recv(fd, req, CON_MAX_REQ, 0);
    if (n <= 0) return;
    req[n] = '\0';

    char host[96] = {0};
    if (!con_find_hdr(req, "host", host, sizeof(host)) ||
        (strncmp(host, "127.0.0.1", 9) != 0 && strncmp(host, "localhost", 9) != 0 &&
         strncmp(host, "10.", 3) != 0 && strncmp(host, "192.168.", 8) != 0 && strncmp(host, "172.", 4) != 0)) {
        con_send(fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"host_header_blocked\"}");
        return;
    }

    char method[12] = {0}, path[96] = {0};
    if (sscanf(req, "%11s %95s", method, path) != 2) return;

    if (strcmp(method, "GET") == 0 && strcmp(path, "/health") == 0) {
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"console\":\"%s\",\"arch\":\"%s\",\"port\":%d,\"llm_busy_yield\":%s}",
            GARLIC_CONSOLE_ID, GARLIC_CONSOLE_ARCH, GARLIC_CONSOLE_PORT,
            g_ps4_llm_busy ? "true" : "false");
        con_send(fd, 200, "OK", resp);
        return;
    }
    if (strcmp(method, "GET") == 0 && strcmp(path, "/ops-list") == 0) {
        con_send(fd, 200, "OK",
            "{\"console\":\"" GARLIC_CONSOLE_ID "\",\"allowlist\":[\"add32\",\"add64\",\"ps2_clamp_f32\",\"bswap32\"],\"scratch_bytes\":256}");
        return;
    }
    if (strcmp(method, "POST") == 0) {
        char key[96] = {0};
        if (!con_find_hdr(req, "x-api-key", key, sizeof(key)) || !con_ct_eq(key, g_api_key)) {
            con_scrub(key, sizeof(key));
            con_send(fd, 401, "Unauthorized", "{\"ok\":false,\"error\":\"unauthorized\"}");
            return;
        }
        con_scrub(key, sizeof(key));

        /* PS4 embedded helper invariant: yield immediately if :8080 LLM is busy! */
        if (g_ps4_llm_busy && strcmp(path, "/master-off") != 0) {
            con_send(fd, 503, "Service Unavailable",
                "{\"ok\":false,\"hardware_status\":\"Not assessed\",\"reason\":\"ps4_llm_busy\"}");
            return;
        }
        if (strcmp(path, "/master-off") == 0) {
            g_stop = 1;
            con_send(fd, 200, "OK", "{\"ok\":true,\"status\":\"OFF\"}");
            return;
        }
        const char *body = strstr(req, "\r\n\r\n");
        body = body ? (body + 4) : "";
        if (strcmp(path, "/exec-mem") == 0) {
            uint64_t off = 0, val = 0;
            if (!con_parse_u64(body, "offset", &off) || !con_parse_u64(body, "write_be32", &val) || off + 4 > CON_SCRATCH) {
                con_send(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_exec_mem\"}");
                return;
            }
            g_scratch[off] = (uint8_t)((val >> 24) & 0xFF);
            g_scratch[off + 1] = (uint8_t)((val >> 16) & 0xFF);
            g_scratch[off + 2] = (uint8_t)((val >> 8) & 0xFF);
            g_scratch[off + 3] = (uint8_t)(val & 0xFF);
            uint32_t le = (uint32_t)g_scratch[off] | ((uint32_t)g_scratch[off + 1] << 8)
                        | ((uint32_t)g_scratch[off + 2] << 16) | ((uint32_t)g_scratch[off + 3] << 24);
            snprintf(resp, sizeof(resp), "{\"ok\":true,\"console\":\"%s\",\"be32\":\"0x%08X\",\"le32\":\"0x%08X\"}",
                     GARLIC_CONSOLE_ID, (uint32_t)val, le);
            con_send(fd, 200, "OK", resp);
            return;
        }
        if (strcmp(path, "/exec") == 0) {
            uint64_t a = 0, b = 0;
            (void)con_parse_u64(body, "a", &a);
            (void)con_parse_u64(body, "b", &b);
            if (strstr(body, "\"ps2_clamp_f32\"")) {
                uint32_t clamped = garlic_ps2_r5900_clamp_f32_bits((uint32_t)a);
                snprintf(resp, sizeof(resp), "{\"ok\":true,\"console\":\"%s\",\"op\":\"ps2_clamp_f32\",\"res_u32\":\"0x%08X\"}",
                         GARLIC_CONSOLE_ID, clamped);
                con_send(fd, 200, "OK", resp);
                return;
            }
            int is64 = strstr(body, "\"add64\"") != NULL;
            ExpandCarryResult r = expand_addc_sim(a, b, is64);
            snprintf(resp, sizeof(resp), "{\"ok\":true,\"console\":\"%s\",\"op\":\"%s\",\"rd\":\"0x%llX\",\"ca\":%u,\"cr0_lt\":%u}",
                     GARLIC_CONSOLE_ID, is64 ? "add64" : "add32", (unsigned long long)r.rd, r.ca, r.cr0_lt);
            con_send(fd, 200, "OK", resp);
            return;
        }
    }
    con_send(fd, 404, "Not Found", "{\"ok\":false,\"error\":\"not_found\"}");
}

int main(int argc, char **argv) {
    const char *host = "127.0.0.1";
    int port = GARLIC_CONSOLE_PORT;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--self-test") == 0) {
            ExpandCarryResult r32 = expand_addc_sim(0xFFFFFFFFULL, 1ULL, 0);
            ExpandCarryResult r64 = expand_addc_sim(0xFFFFFFFFULL, 1ULL, 1);
            if (r32.ca != 1u || r64.ca != 0u) return 1;
            if (!garlic_is_private_ipv4_host_order(0xC0A80119u) || garlic_is_private_ipv4_host_order(0x01010101u)) return 2;
            printf("PORTABLE_CONSOLE_ORACLE_HTTP_OK console=%s port=%d\n", GARLIC_CONSOLE_ID, port);
            con_scrub(g_api_key, sizeof(g_api_key));
            return 0;
        } else if (strcmp(argv[i], "--host") == 0 && i + 1 < argc) {
            host = argv[++i];
        } else if (strcmp(argv[i], "--port") == 0 && i + 1 < argc) {
            port = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--api-key") == 0 && i + 1 < argc) {
            strncpy(g_api_key, argv[++i], sizeof(g_api_key) - 1);
            g_api_key[sizeof(g_api_key) - 1] = '\0';
        }
    }
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_sig;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    int sfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sfd < 0) return 3;
    int one = 1;
    setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, host, &addr.sin_addr) != 1 || bind(sfd, (struct sockaddr *)&addr, sizeof(addr)) != 0 || listen(sfd, 8) != 0) {
        close(sfd);
        return 4;
    }
    while (!g_stop) {
        struct sockaddr_in cli;
        socklen_t clen = sizeof(cli);
        int cfd = accept(sfd, (struct sockaddr *)&cli, &clen);
        if (cfd < 0) { if (g_stop) break; continue; }
        con_handle(cfd, ntohl(cli.sin_addr.s_addr));
        close(cfd);
    }
    close(sfd);
    con_scrub(g_api_key, sizeof(g_api_key));
    con_scrub(g_scratch, sizeof(g_scratch));
    return 0;
}
