/* SHA-256 (FIPS 180-4). Pure C11. */
#ifndef LS_SHA256_H
#define LS_SHA256_H
#include <stddef.h>
#include <stdint.h>

typedef struct { uint32_t h[8]; uint64_t nbytes; uint8_t buf[64]; size_t nbuf; } ls_sha256_t;
void ls_sha256_init(ls_sha256_t *c);
void ls_sha256_update(ls_sha256_t *c, const void *data, size_t n);
void ls_sha256_final(ls_sha256_t *c, uint8_t out[32]);
void ls_sha256(const void *data, size_t n, uint8_t out[32]);
void ls_hex(const uint8_t *in, size_t n, char *out /* 2n+1 */);
int ls_unhex(const char *in, uint8_t *out, size_t n); /* 0 ok */
#endif
