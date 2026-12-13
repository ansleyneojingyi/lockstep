/* rt-core side of the STS bus: one control tick = SYNC_READ(pos/speed/load) -> READ tracker -> READ target ->
 * SYNC_WRITE(goals) (CONTRACTS §2). Timeouts / checksum errors are retried; persistent servo failure is a
 * bus fault (gate -> HOLD, LS_R_BUS_FAULT). Tracker/target failures only invalidate the cube/target reading. */
#ifndef LS_STS_LINK_H
#define LS_STS_LINK_H

#include "sts_proto.h"

typedef struct {
  ls_present_t servo[LS_NJ];
  uint8_t servo_ok;        /* all 6 servos replied with valid frames */
  ls_tracker_t tr; uint8_t tr_ok;
  ls_target_t tg; uint8_t tg_ok;
} ls_sense_t;

typedef struct {
  int fd;
  char spec[160];
  uint32_t timeout_ms, retries;
  ls_sts_parser_t ps;
  /* counters (status / log only) */
  uint32_t n_tx_frames, n_rx_frames, n_chk_err, n_len_err, n_timeouts, n_retries, n_reconnects, n_link_down;
  uint32_t n_goal_writes;
} ls_link_t;

int ls_link_open(ls_link_t *l, const char *spec, uint32_t timeout_ms, uint32_t retries);
int ls_link_up(const ls_link_t *l);
int ls_link_reconnect(ls_link_t *l);
/* 0 if servos ok (tracker/target flags separate), -1 bus fault. */
int ls_link_sense(ls_link_t *l, ls_sense_t *s);
int ls_link_write_goals(ls_link_t *l, const uint16_t ticks[LS_NJ]);
void ls_link_close(ls_link_t *l);

#endif
