/* Hash-chained decision log (CONTRACTS §8) + canonical JSON writer. Pure C11, no allocation.
 *
 * Canonical JSON == Python json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
 * restricted to: objects, arrays of integers, strings (ASCII only), integers, true/false/null.
 * Floats are deliberately NOT supported: quantities are logged as scaled integers (e.g. "q_urad").
 *
 * Line hash: h = sha256("LSv1\0" || prev(32 raw bytes) || canonical_json(line without "prev","h")).
 * Genesis prev = 32 zero bytes. Each written line is canonical JSON including "prev" and "h" (hex). */
#ifndef LS_CHAIN_H
#define LS_CHAIN_H

#include <stddef.h>
#include <stdint.h>

#define LS_JOBJ_MAX_MEMBERS 24
#define LS_JOBJ_ARENA 3072

typedef struct {
  uint16_t key_off[LS_JOBJ_MAX_MEMBERS];
  uint16_t val_off[LS_JOBJ_MAX_MEMBERS];
  uint16_t val_len[LS_JOBJ_MAX_MEMBERS];
  uint8_t n;
  uint8_t err;               /* sticky: overflow / bad input / duplicate key */
  uint16_t used;
  char arena[LS_JOBJ_ARENA];
} ls_jobj_t;

void ls_jobj_init(ls_jobj_t *o);
void ls_jobj_int(ls_jobj_t *o, const char *key, int64_t v);
void ls_jobj_str(ls_jobj_t *o, const char *key, const char *s);
void ls_jobj_bool(ls_jobj_t *o, const char *key, int v);
void ls_jobj_null(ls_jobj_t *o, const char *key);
void ls_jobj_ints(ls_jobj_t *o, const char *key, const int64_t *v, size_t n);
void ls_jobj_obj(ls_jobj_t *o, const char *key, const ls_jobj_t *child);
/* Canonical serialisation. Returns length (excluding NUL) or 0 on error/insufficient capacity. */
size_t ls_jobj_write(const ls_jobj_t *o, char *out, size_t cap);
/* Escape a string as a JSON string literal (with quotes). Returns length or 0 on error. */
size_t ls_json_str(const char *s, char *out, size_t cap);

typedef struct { uint64_t seq; uint8_t prev[32]; } ls_chain_t;

void ls_chain_init(ls_chain_t *c);
/* h = sha256("LSv1\0" || prev || canon[0..n)) */
void ls_chain_hash(const uint8_t prev[32], const char *canon, size_t n, uint8_t out[32]);
/* Adds "seq" to body, hashes, writes canonical line + '\n' into out. Advances the chain.
 * Returns bytes written (incl. newline) or 0 on error (chain unchanged). body is modified. */
size_t ls_chain_append(ls_chain_t *c, ls_jobj_t *body, char *out, size_t cap);
/* Convenience: standard record {"seq","tick","kind","mode","reason","inputs","decision"}. */
size_t ls_chain_record(ls_chain_t *c, uint32_t tick, const char *kind, const char *mode, const char *reason,
                       const ls_jobj_t *inputs, const ls_jobj_t *decision, char *out, size_t cap);

#endif /* LS_CHAIN_H */
