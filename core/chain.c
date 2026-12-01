#include "chain.h"
#include "sha256.h"

#include <string.h>

void ls_jobj_init(ls_jobj_t *o) { o->n = 0; o->err = 0; o->used = 0; }

static int put(ls_jobj_t *o, const char *s, size_t n, uint16_t *off) {
  if ((size_t)o->used + n + 1u > LS_JOBJ_ARENA) { o->err = 1; return -1; }
  *off = o->used;
  memcpy(o->arena + o->used, s, n);
  o->arena[o->used + n] = '\0';
  o->used = (uint16_t)(o->used + n + 1u);
  return 0;
}

static int key_ok(const char *k) {
  if (!k || !*k) return 0;
  for (const unsigned char *p = (const unsigned char *)k; *p; p++)
    if (*p < 0x20 || *p >= 0x7F || *p == '"' || *p == '\\') return 0;
  return 1;
}

static void add(ls_jobj_t *o, const char *key, const char *val, size_t vlen) {
  if (o->err) return;
  if (o->n >= LS_JOBJ_MAX_MEMBERS || !key_ok(key)) { o->err = 1; return; }
  for (unsigned i = 0; i < o->n; i++)
    if (strcmp(o->arena + o->key_off[i], key) == 0) { o->err = 1; return; }
  uint16_t ko, vo;
  if (put(o, key, strlen(key), &ko) || put(o, val, vlen, &vo)) return;
  o->key_off[o->n] = ko; o->val_off[o->n] = vo; o->val_len[o->n] = (uint16_t)vlen;
  o->n++;
}

static size_t fmt_i64(int64_t v, char *b) { /* b >= 21 bytes */
  char t[24]; size_t n = 0;
  uint64_t u = (v < 0) ? (uint64_t)0 - (uint64_t)v : (uint64_t)v;
  do { t[n++] = (char)('0' + (u % 10u)); u /= 10u; } while (u);
  size_t k = 0;
  if (v < 0) b[k++] = '-';
  while (n) b[k++] = t[--n];
  b[k] = '\0';
  return k;
}

void ls_jobj_int(ls_jobj_t *o, const char *key, int64_t v) { char b[24]; size_t n = fmt_i64(v, b); add(o, key, b, n); }
void ls_jobj_bool(ls_jobj_t *o, const char *key, int v) { add(o, key, v ? "true" : "false", v ? 4 : 5); }
void ls_jobj_null(ls_jobj_t *o, const char *key) { add(o, key, "null", 4); }

size_t ls_json_str(const char *s, char *out, size_t cap) {
  static const char hx[] = "0123456789abcdef";
  size_t k = 0;
#define EMIT(c) do { if (k + 1u >= cap) return 0; out[k++] = (c); } while (0)
  EMIT('"');
  for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
    unsigned c = *p;
    if (c >= 0x80) return 0;                 /* ASCII only */
    if (c == '"') { EMIT('\\'); EMIT('"'); }
    else if (c == '\\') { EMIT('\\'); EMIT('\\'); }
    else if (c == '\n') { EMIT('\\'); EMIT('n'); }
    else if (c == '\r') { EMIT('\\'); EMIT('r'); }
    else if (c == '\t') { EMIT('\\'); EMIT('t'); }
    else if (c == '\b') { EMIT('\\'); EMIT('b'); }
    else if (c == '\f') { EMIT('\\'); EMIT('f'); }
    else if (c < 0x20 || c == 0x7F) { EMIT('\\'); EMIT('u'); EMIT('0'); EMIT('0'); EMIT(hx[c >> 4]); EMIT(hx[c & 15]); }
    else EMIT((char)c);
  }
  EMIT('"');
#undef EMIT
  out[k] = '\0';
  return k;
}

void ls_jobj_str(ls_jobj_t *o, const char *key, const char *s) {
  char b[1024];
  size_t n = s ? ls_json_str(s, b, sizeof b) : 0;
  if (!n) { o->err = 1; return; }
  add(o, key, b, n);
}

void ls_jobj_ints(ls_jobj_t *o, const char *key, const int64_t *v, size_t n) {
  char b[1024]; size_t k = 0;
  b[k++] = '[';
  for (size_t i = 0; i < n; i++) {
    if (k + 26u > sizeof b) { o->err = 1; return; }
    if (i) b[k++] = ',';
    k += fmt_i64(v[i], b + k);
  }
  b[k++] = ']';
  add(o, key, b, k);
}


void ls_jobj_obj(ls_jobj_t *o, const char *key, const ls_jobj_t *child) {
  char b[LS_JOBJ_ARENA];
  size_t n = child ? ls_jobj_write(child, b, sizeof b) : 0;
  if (!n) { o->err = 1; return; }
  add(o, key, b, n);
}

size_t ls_jobj_write(const ls_jobj_t *o, char *out, size_t cap) {
  if (o->err || cap < 3) return 0;
  uint8_t idx[LS_JOBJ_MAX_MEMBERS];
  for (unsigned i = 0; i < o->n; i++) idx[i] = (uint8_t)i;
  for (unsigned i = 1; i < o->n; i++) {               /* insertion sort by key bytes */
    uint8_t t = idx[i]; unsigned j = i;
    while (j > 0 && strcmp(o->arena + o->key_off[idx[j-1]], o->arena + o->key_off[t]) > 0) { idx[j] = idx[j-1]; j--; }
    idx[j] = t;
  }
  size_t k = 0;
  out[k++] = '{';
  for (unsigned i = 0; i < o->n; i++) {
    const char *key = o->arena + o->key_off[idx[i]];
    size_t kl = strlen(key), vl = o->val_len[idx[i]];
    if (k + (i ? 1u : 0u) + kl + 3u + vl + 2u > cap) return 0;   /* member + closing brace + NUL */
    if (i) out[k++] = ',';
    out[k++] = '"'; memcpy(out + k, key, kl); k += kl; out[k++] = '"'; out[k++] = ':';
    memcpy(out + k, o->arena + o->val_off[idx[i]], vl); k += vl;
  }
  if (k + 2u > cap) return 0;
  out[k++] = '}';
  out[k] = '\0';
  return k;
}

void ls_chain_init(ls_chain_t *c) { c->seq = 0; memset(c->prev, 0, sizeof c->prev); }

void ls_chain_hash(const uint8_t prev[32], const char *canon, size_t n, uint8_t out[32]) {
  ls_sha256_t s;
  ls_sha256_init(&s);
  ls_sha256_update(&s, "LSv1\0", 5);
  ls_sha256_update(&s, prev, 32);
  ls_sha256_update(&s, canon, n);
  ls_sha256_final(&s, out);
}

size_t ls_chain_append(ls_chain_t *c, ls_jobj_t *body, char *out, size_t cap) {
  ls_jobj_int(body, "seq", (int64_t)c->seq);
  char canon[LS_JOBJ_ARENA + 256];
  size_t n = ls_jobj_write(body, canon, sizeof canon);
  if (!n) return 0;
  uint8_t h[32];
  ls_chain_hash(c->prev, canon, n, h);
  char hp[65], hh[65];
  ls_hex(c->prev, 32, hp);
  ls_hex(h, 32, hh);
  ls_jobj_t full = *body;
  ls_jobj_str(&full, "prev", hp);
  ls_jobj_str(&full, "h", hh);
  size_t m = ls_jobj_write(&full, out, cap > 0 ? cap - 1u : 0);
  if (!m || m + 2u > cap) return 0;
  out[m++] = '\n';
  out[m] = '\0';
  memcpy(c->prev, h, 32);
  c->seq++;
  return m;
}

size_t ls_chain_record(ls_chain_t *c, uint32_t tick, const char *kind, const char *mode, const char *reason,
                       const ls_jobj_t *inputs, const ls_jobj_t *decision, char *out, size_t cap) {
  ls_jobj_t b;
  ls_jobj_init(&b);
  ls_jobj_int(&b, "tick", tick);
  ls_jobj_str(&b, "kind", kind);
  ls_jobj_str(&b, "mode", mode);
  ls_jobj_str(&b, "reason", reason);
  if (inputs) ls_jobj_obj(&b, "inputs", inputs); else { ls_jobj_t e; ls_jobj_init(&e); ls_jobj_obj(&b, "inputs", &e); }
  if (decision) ls_jobj_obj(&b, "decision", decision); else { ls_jobj_t e; ls_jobj_init(&e); ls_jobj_obj(&b, "decision", &e); }
  return ls_chain_append(c, &b, out, cap);
}
