/* Feetech STS protocol subset. See sts_proto.h. */
#include "sts_proto.h"
#include "ls_math.h"

#include <string.h>

uint8_t ls_sts_checksum(uint8_t id, uint8_t len, uint8_t instr, const uint8_t *p, size_t n) {
  unsigned s = (unsigned)id + len + instr;
  for (size_t i = 0; i < n; i++) s += p[i];
  return (uint8_t)(~s & 0xFFu);
}

static size_t put_pkt(uint8_t *out, size_t cap, uint8_t id, uint8_t ie, const uint8_t *p, size_t n) {
  if (n > LS_STS_MAX_PARAMS || out == NULL || cap < n + 6u || (n > 0 && p == NULL)) return 0;
  uint8_t len = (uint8_t)(n + 2u);
  out[0] = 0xFF; out[1] = 0xFF; out[2] = id; out[3] = len; out[4] = ie;
  if (n) memcpy(out + 5, p, n);
  out[5 + n] = ls_sts_checksum(id, len, ie, p, n);
  return n + 6u;
}

size_t ls_sts_encode(uint8_t *out, size_t cap, uint8_t id, uint8_t instr, const uint8_t *p, size_t n) {
  if (id == 0xFF) return 0;
  return put_pkt(out, cap, id, instr, p, n);
}
size_t ls_sts_encode_status(uint8_t *out, size_t cap, uint8_t id, uint8_t err, const uint8_t *p, size_t n) {
  if (id == 0xFF || id == LS_STS_BROADCAST) return 0;
  return put_pkt(out, cap, id, err, p, n);
}
size_t ls_sts_encode_read(uint8_t *out, size_t cap, uint8_t id, uint8_t addr, uint8_t len) {
  uint8_t p[2] = {addr, len};
  return ls_sts_encode(out, cap, id, LS_STS_READ, p, 2);
}
size_t ls_sts_encode_sync_read(uint8_t *out, size_t cap, uint8_t addr, uint8_t len, const uint8_t *ids, size_t nid) {
  uint8_t p[LS_STS_MAX_PARAMS];
  if (nid == 0 || nid + 2u > LS_STS_MAX_PARAMS) return 0;
  p[0] = addr; p[1] = len;
  memcpy(p + 2, ids, nid);
  return ls_sts_encode(out, cap, LS_STS_BROADCAST, LS_STS_SYNC_READ, p, nid + 2u);
}
size_t ls_sts_encode_sync_write(uint8_t *out, size_t cap, uint8_t addr, uint8_t dlen, const uint8_t *ids,
                                const uint8_t *data, size_t nid) {
  uint8_t p[LS_STS_MAX_PARAMS];
  size_t n = 2u + nid * (1u + dlen);
  if (nid == 0 || dlen == 0 || n > LS_STS_MAX_PARAMS) return 0;
  p[0] = addr; p[1] = dlen;
  size_t k = 2;
  for (size_t i = 0; i < nid; i++) {
    p[k++] = ids[i];
    memcpy(p + k, data + i * dlen, dlen);
    k += dlen;
  }
  return ls_sts_encode(out, cap, LS_STS_BROADCAST, LS_STS_SYNC_WRITE, p, n);
}
size_t ls_sts_encode_goals(uint8_t *out, size_t cap, const uint16_t goal_ticks[LS_NJ]) {
  static const uint8_t ids[LS_NJ] = {1, 2, 3, 4, 5, 6};
  uint8_t d[LS_NJ * 2];
  for (int i = 0; i < LS_NJ; i++) ls_put_u16le(d + 2 * i, goal_ticks[i]);
  return ls_sts_encode_sync_write(out, cap, LS_REG_GOAL_POSITION, 2, ids, d, LS_NJ);
}

/* parser states */
enum { S_H1 = 0, S_H2, S_ID, S_LEN, S_IE, S_P, S_CHK };

void ls_sts_parser_init(ls_sts_parser_t *ps) { memset(ps, 0, sizeof *ps); }

int ls_sts_feed(ls_sts_parser_t *ps, uint8_t b, ls_sts_pkt_t *out) {
  switch (ps->state) {
    case S_H1: if (b == 0xFF) ps->state = S_H2; return LS_STS_NEED_MORE;
    case S_H2: ps->state = (b == 0xFF) ? S_ID : S_H1; return LS_STS_NEED_MORE;
    case S_ID:
      if (b == 0xFF) return LS_STS_NEED_MORE;          /* FF FF FF ...: keep waiting for ID */
      ps->id = b; ps->state = S_LEN; return LS_STS_NEED_MORE;
    case S_LEN:
      if (b < 2u) { ps->state = S_H1; return LS_STS_E_LEN; }
      ps->len = b; ps->state = S_IE; return LS_STS_NEED_MORE;
    case S_IE:
      ps->ie = b; ps->got = 0;
      ps->state = (ps->len == 2u) ? S_CHK : S_P; return LS_STS_NEED_MORE;
    case S_P:
      ps->p[ps->got++] = b;
      if (ps->got == (uint8_t)(ps->len - 2u)) ps->state = S_CHK;
      return LS_STS_NEED_MORE;
    default: { /* S_CHK */
      uint8_t n = (uint8_t)(ps->len - 2u);
      ps->state = S_H1;
      if (ls_sts_checksum(ps->id, ps->len, ps->ie, ps->p, n) != b) return LS_STS_E_CHECKSUM;
      out->id = ps->id; out->instr_or_err = ps->ie; out->n = n;
      memcpy(out->p, ps->p, n);
      return LS_STS_PACKET;
    }
  }
}

int ls_sts_decode(const uint8_t *buf, size_t n, ls_sts_pkt_t *out, size_t *consumed) {
  ls_sts_parser_t ps;
  ls_sts_parser_init(&ps);
  for (size_t i = 0; i < n; i++) {
    int r = ls_sts_feed(&ps, buf[i], out);
    if (r != LS_STS_NEED_MORE) { if (consumed) *consumed = i + 1; return r; }
  }
  if (consumed) *consumed = n;
  return LS_STS_NEED_MORE;
}

uint16_t ls_rad_to_ticks(double rad) {
  if (!(rad > -100.0 && rad < 100.0)) return (rad > 0.0) ? 4095u : 0u;  /* NaN -> 0 */
  long long t = (long long)ls_rint(rad * LS_TICKS_PER_RAD) + LS_TICK_ZERO;   /* == sim/units.py rad_to_ticks */
  if (t < 0) t = 0;
  if (t > 4095) t = 4095;
  return (uint16_t)t;
}
double ls_ticks_to_rad(uint16_t ticks) { return ((double)ticks - (double)LS_TICK_ZERO) * (1.0 / LS_TICKS_PER_RAD); } /* == sim/units.py */

int16_t ls_sm_decode(uint16_t raw, unsigned sign_bit) {
  uint16_t mag = (uint16_t)(raw & ((1u << sign_bit) - 1u));
  return (raw & (1u << sign_bit)) ? (int16_t)-(int32_t)mag : (int16_t)mag;
}
uint16_t ls_sm_encode(int32_t v, unsigned sign_bit) {
  uint32_t maxmag = (1u << sign_bit) - 1u;
  uint32_t mag = (uint32_t)(v < 0 ? -(int64_t)v : v);
  if (mag > maxmag) mag = maxmag;
  return (uint16_t)(mag | (v < 0 ? (1u << sign_bit) : 0u));
}

uint16_t ls_get_u16le(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
void ls_put_u16le(uint8_t *p, uint16_t v) { p[0] = (uint8_t)(v & 0xFF); p[1] = (uint8_t)(v >> 8); }
uint32_t ls_get_u32le(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
void ls_put_u32le(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}

int ls_present_decode(const uint8_t *p, size_t n, ls_present_t *o) {
  if (n < LS_PRESENT_BLOCK_LEN) return -1;
  o->pos = ls_get_u16le(p);
  o->speed = ls_sm_decode(ls_get_u16le(p + 2), 15);
  o->load = ls_sm_decode(ls_get_u16le(p + 4), 10);
  return 0;
}
size_t ls_present_encode(uint8_t *p, size_t cap, const ls_present_t *v) {
  if (cap < LS_PRESENT_BLOCK_LEN) return 0;
  ls_put_u16le(p, v->pos);
  ls_put_u16le(p + 2, ls_sm_encode(v->speed, 15));
  ls_put_u16le(p + 4, ls_sm_encode(v->load, 10));
  return LS_PRESENT_BLOCK_LEN;
}

int ls_tracker_decode(const uint8_t *p, size_t n, ls_tracker_t *o) {
  if (n < LS_TRACKER_LEN) return -1;
  o->x_um = (int32_t)ls_get_u32le(p);
  o->y_um = (int32_t)ls_get_u32le(p + 4);
  o->z_um = (int32_t)ls_get_u32le(p + 8);
  o->qw = (int16_t)ls_get_u16le(p + 12);
  o->qx = (int16_t)ls_get_u16le(p + 14);
  o->qy = (int16_t)ls_get_u16le(p + 16);
  o->qz = (int16_t)ls_get_u16le(p + 18);
  o->valid = p[20];
  o->seq = p[21];
  return 0;
}
size_t ls_tracker_encode(uint8_t *p, size_t cap, const ls_tracker_t *v) {
  if (cap < LS_TRACKER_LEN) return 0;
  ls_put_u32le(p, (uint32_t)v->x_um); ls_put_u32le(p + 4, (uint32_t)v->y_um); ls_put_u32le(p + 8, (uint32_t)v->z_um);
  ls_put_u16le(p + 12, (uint16_t)v->qw); ls_put_u16le(p + 14, (uint16_t)v->qx);
  ls_put_u16le(p + 16, (uint16_t)v->qy); ls_put_u16le(p + 18, (uint16_t)v->qz);
  p[20] = v->valid; p[21] = v->seq;
  return LS_TRACKER_LEN;
}
int ls_target_decode(const uint8_t *p, size_t n, ls_target_t *o) {
  if (n < LS_TARGET_LEN) return -1;
  o->x_um = (int32_t)ls_get_u32le(p); o->y_um = (int32_t)ls_get_u32le(p + 4); o->z_um = (int32_t)ls_get_u32le(p + 8);
  return 0;
}
size_t ls_target_encode(uint8_t *p, size_t cap, const ls_target_t *v) {
  if (cap < LS_TARGET_LEN) return 0;
  ls_put_u32le(p, (uint32_t)v->x_um); ls_put_u32le(p + 4, (uint32_t)v->y_um); ls_put_u32le(p + 8, (uint32_t)v->z_um);
  return LS_TARGET_LEN;
}
