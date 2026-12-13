/* Feetech STS (SCServo) byte protocol subset + Lockstep virtual sensor frames (CONTRACTS §2).
 * Packet: FF FF ID LEN INSTR P0..Pn CHK, LEN = n+2, CHK = ~(ID+LEN+INSTR+sum(P)) & 0xFF.
 * Status: FF FF ID LEN ERR P0..Pn CHK. Pure C11, no OS calls, no allocation. */
#ifndef LS_STS_PROTO_H
#define LS_STS_PROTO_H

#include "ls_types.h"

#define LS_STS_BROADCAST 0xFEu
#define LS_STS_MAX_PARAMS 253u           /* LEN is one byte and includes INSTR + CHK */
#define LS_STS_MAX_PKT (LS_STS_MAX_PARAMS + 6u)

enum { LS_STS_PING = 0x01, LS_STS_READ = 0x02, LS_STS_WRITE = 0x03, LS_STS_SYNC_READ = 0x82, LS_STS_SYNC_WRITE = 0x83 };
enum { LS_REG_TORQUE_ENABLE = 0x28, LS_REG_GOAL_POSITION = 0x2A, LS_REG_PRESENT_POSITION = 0x38,
       LS_REG_PRESENT_SPEED = 0x3A, LS_REG_PRESENT_LOAD = 0x3C, LS_REG_STATUS = 0x41 };
#define LS_ID_TRACKER 0x20u
#define LS_ID_TARGET 0x21u
#define LS_TRACKER_LEN 22u
#define LS_TARGET_LEN 12u
#define LS_PRESENT_BLOCK_LEN 6u          /* pos u16, speed sm16(bit15), load sm16(bit10) */

typedef struct { uint8_t id; uint8_t instr_or_err; uint8_t n; uint8_t p[LS_STS_MAX_PARAMS]; } ls_sts_pkt_t;

typedef struct { uint8_t state; uint8_t id, len, ie, got, sum; uint8_t p[LS_STS_MAX_PARAMS]; } ls_sts_parser_t;
enum { LS_STS_NEED_MORE = 0, LS_STS_PACKET = 1, LS_STS_E_CHECKSUM = -1, LS_STS_E_LEN = -2 };

typedef struct { int32_t x_um, y_um, z_um; int16_t qw, qx, qy, qz; uint8_t valid, seq; } ls_tracker_t;
typedef struct { int32_t x_um, y_um, z_um; } ls_target_t;
typedef struct { uint16_t pos; int16_t speed; int16_t load; } ls_present_t;

uint8_t ls_sts_checksum(uint8_t id, uint8_t len, uint8_t instr, const uint8_t *p, size_t n);
/* All encoders return total packet bytes written, or 0 if it does not fit / invalid. */
size_t ls_sts_encode(uint8_t *out, size_t cap, uint8_t id, uint8_t instr, const uint8_t *p, size_t n);
size_t ls_sts_encode_status(uint8_t *out, size_t cap, uint8_t id, uint8_t err, const uint8_t *p, size_t n);
size_t ls_sts_encode_read(uint8_t *out, size_t cap, uint8_t id, uint8_t addr, uint8_t len);
size_t ls_sts_encode_sync_read(uint8_t *out, size_t cap, uint8_t addr, uint8_t len, const uint8_t *ids, size_t nid);
/* data = nid * dlen bytes, servo i's bytes at data[i*dlen] */
size_t ls_sts_encode_sync_write(uint8_t *out, size_t cap, uint8_t addr, uint8_t dlen, const uint8_t *ids,
                                const uint8_t *data, size_t nid);
/* Goal-position SYNC_WRITE for ids 1..6 from tick values. */
size_t ls_sts_encode_goals(uint8_t *out, size_t cap, const uint16_t goal_ticks[LS_NJ]);

/* Streaming parser (resynchronises on FF FF). Feed one byte; returns LS_STS_PACKET with *out filled. */
void ls_sts_parser_init(ls_sts_parser_t *ps);
int ls_sts_feed(ls_sts_parser_t *ps, uint8_t b, ls_sts_pkt_t *out);
/* One-shot: decode the first packet in buf. Returns LS_STS_PACKET / error / NEED_MORE; *consumed = bytes used. */
int ls_sts_decode(const uint8_t *buf, size_t n, ls_sts_pkt_t *out, size_t *consumed);

/* Unit & register helpers */
uint16_t ls_rad_to_ticks(double rad);       /* rint_half_even(rad*4096/2pi) + 2048, clamped 0..4095 (== sim/units.py) */
double ls_ticks_to_rad(uint16_t ticks);
int16_t ls_sm_decode(uint16_t raw, unsigned sign_bit);   /* Feetech sign-magnitude */
uint16_t ls_sm_encode(int32_t v, unsigned sign_bit);     /* saturates magnitude to sign_bit bits */
uint16_t ls_get_u16le(const uint8_t *p);
void ls_put_u16le(uint8_t *p, uint16_t v);
uint32_t ls_get_u32le(const uint8_t *p);
void ls_put_u32le(uint8_t *p, uint32_t v);

int ls_present_decode(const uint8_t *p, size_t n, ls_present_t *o);   /* 0 ok, -1 short */
size_t ls_present_encode(uint8_t *p, size_t cap, const ls_present_t *v);
int ls_tracker_decode(const uint8_t *p, size_t n, ls_tracker_t *o);   /* 0 ok, -1 short. i32/i16 two's complement LE */
size_t ls_tracker_encode(uint8_t *p, size_t cap, const ls_tracker_t *v);
int ls_target_decode(const uint8_t *p, size_t n, ls_target_t *o);
size_t ls_target_encode(uint8_t *p, size_t cap, const ls_target_t *v);

#endif /* LS_STS_PROTO_H */
