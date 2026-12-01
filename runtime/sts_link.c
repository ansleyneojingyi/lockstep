#include "sts_link.h"
#include "plat.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>

int ls_link_open(ls_link_t *l, const char *spec, uint32_t timeout_ms, uint32_t retries) {
  memset(l, 0, sizeof *l);
  snprintf(l->spec, sizeof l->spec, "%s", spec);
  l->timeout_ms = timeout_ms;
  l->retries = retries;
  ls_sts_parser_init(&l->ps);
  l->fd = ls_bus_open(spec);
  return l->fd >= 0 ? 0 : -1;
}

int ls_link_up(const ls_link_t *l) { return l->fd >= 0; }

int ls_link_reconnect(ls_link_t *l) {
  if (l->fd >= 0) return 0;
  l->fd = ls_bus_open(l->spec);
  if (l->fd >= 0) { l->n_reconnects++; ls_sts_parser_init(&l->ps); return 0; }
  return -1;
}

static void link_down(ls_link_t *l) {
  if (l->fd >= 0) { ls_bus_close(l->fd); l->fd = -1; l->n_link_down++; }
}

static int tx(ls_link_t *l, const uint8_t *b, size_t n) {
  if (l->fd < 0) return -1;
  if (ls_bus_write(l->fd, b, n) != 0) { link_down(l); return -1; }
  l->n_tx_frames++;
  return 0;
}

/* Receive status packets until `want` packets from the given ids arrived or the per-transaction timeout
 * expires. got[i] is set for each id received. Returns number received, -1 on link error. */
static int rx_status(ls_link_t *l, const uint8_t *ids, size_t nid, uint8_t *got, ls_sts_pkt_t *pk_out,
                     int *bad) {
  size_t have = 0;
  uint64_t deadline = ls_plat_now_ms() + l->timeout_ms;
  uint8_t buf[256];
  *bad = 0;
  while (have < nid) {
    uint64_t now = ls_plat_now_ms();
    if (now >= deadline) { l->n_timeouts++; break; }
    int n = ls_bus_read(l->fd, buf, sizeof buf, (int)(deadline - now));
    if (n < 0) { link_down(l); return -1; }
    if (n == 0) { l->n_timeouts++; break; }
    for (int i = 0; i < n; i++) {
      ls_sts_pkt_t pk;
      int r = ls_sts_feed(&l->ps, buf[i], &pk);
      if (r == LS_STS_E_CHECKSUM) { l->n_chk_err++; (*bad)++; continue; }
      if (r == LS_STS_E_LEN) { l->n_len_err++; (*bad)++; continue; }
      if (r != LS_STS_PACKET) continue;
      l->n_rx_frames++;
      for (size_t k = 0; k < nid; k++)
        if (ids[k] == pk.id && !got[k]) { got[k] = 1; pk_out[k] = pk; have++; break; }
    }
  }
  return (int)have;
}

static int transact(ls_link_t *l, const uint8_t *req, size_t rn, const uint8_t *ids, size_t nid, ls_sts_pkt_t *pk,
                    size_t min_len) {
  for (uint32_t attempt = 0; attempt <= l->retries; attempt++) {
    if (attempt) l->n_retries++;
    if (l->fd < 0) return -1;
    ls_bus_drain(l->fd);
    ls_sts_parser_init(&l->ps);
    if (tx(l, req, rn) != 0) return -1;
    uint8_t got[LS_NJ + 2] = {0};
    int bad = 0;
    int n = rx_status(l, ids, nid, got, pk, &bad);
    if (n < 0) return -1;
    int ok = (size_t)n == nid;
    for (size_t k = 0; ok && k < nid; k++) if (pk[k].instr_or_err != 0 || pk[k].n < min_len) ok = 0;
    if (ok) return 0;
  }
  return -1;
}

int ls_link_sense(ls_link_t *l, ls_sense_t *s) {
  static const uint8_t ids[LS_NJ] = {1, 2, 3, 4, 5, 6};
  uint8_t req[64];
  ls_sts_pkt_t pk[LS_NJ];
  memset(s, 0, sizeof *s);
  if (l->fd < 0 && ls_link_reconnect(l) != 0) return -1;
  size_t n = ls_sts_encode_sync_read(req, sizeof req, LS_REG_PRESENT_POSITION, LS_PRESENT_BLOCK_LEN, ids, LS_NJ);
  if (transact(l, req, n, ids, LS_NJ, pk, LS_PRESENT_BLOCK_LEN) != 0) return -1;
  for (int j = 0; j < LS_NJ; j++) ls_present_decode(pk[j].p, pk[j].n, &s->servo[j]);
  s->servo_ok = 1;
  uint8_t tid = LS_ID_TRACKER, gid = LS_ID_TARGET;
  n = ls_sts_encode_read(req, sizeof req, LS_ID_TRACKER, 0, LS_TRACKER_LEN);
  if (transact(l, req, n, &tid, 1, pk, LS_TRACKER_LEN) == 0 && ls_tracker_decode(pk[0].p, pk[0].n, &s->tr) == 0)
    s->tr_ok = 1;
  if (l->fd < 0) return -1;
  n = ls_sts_encode_read(req, sizeof req, LS_ID_TARGET, 0, LS_TARGET_LEN);
  if (transact(l, req, n, &gid, 1, pk, LS_TARGET_LEN) == 0 && ls_target_decode(pk[0].p, pk[0].n, &s->tg) == 0)
    s->tg_ok = 1;
  if (l->fd < 0) return -1;
  return 0;
}

int ls_link_write_goals(ls_link_t *l, const uint16_t ticks[LS_NJ]) {
  uint8_t req[64];
  size_t n = ls_sts_encode_goals(req, sizeof req, ticks);
  if (tx(l, req, n) != 0) return -1;
  l->n_goal_writes++;
  return 0;
}

void ls_link_close(ls_link_t *l) { link_down(l); }
