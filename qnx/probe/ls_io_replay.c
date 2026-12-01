/* ls_io_replay.c — host side of the host<->QNX agreement check (QNX-SEC; qnx/io_agreement.py).
 *
 * `policy_replay` is runtime/policy_main.c compiled UNCHANGED for the host with
 *   -Dls_plat_send=ls_rp_send -Dls_plat_connect=ls_rp_connect -Dls_plat_weights_map=ls_rp_weights_map
 *   -Dls_plat_confine=ls_rp_confine -Dls_plat_close=ls_rp_close -Dls_plat_default_run_dir=ls_rp_default_run_dir
 * and linked with this file instead of a platform layer. It reads the `IO ...` lines recorded on the QNX target by
 * policy_io (qnx/probe/ls_io_tap.c) from $LS_IO_REPLAY and serves them back: each send the host policy makes must have
 * the recorded message type/subtype; its request bytes (OBS after_tick, ACT chunk, HELP message = the policy's
 * outputs) are compared with what the QNX policy sent, and the recorded reply (observation, gate reply, held-HELP
 * resolution = the policy's inputs) is returned. WEIGHTS gets "no handle" so the host reads the same .lsw file the
 * image staged. The first type mismatch (e.g. the host would ACT where QNX asked for HELP) ends the replay.
 * Result JSON -> $LS_IO_REPLAY_OUT (or stderr). No clocks are read.
 * SPDX-License-Identifier: Apache-2.0 */
#define _DEFAULT_SOURCE
#include "ls_msgs.h"
#include "plat.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int ls_rp_connect(const char *run_dir, int svc);
int ls_rp_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
               size_t *rlen, int32_t *rstatus);
int ls_rp_weights_map(const void *handle, size_t hlen, const void **buf, size_t *len);
int ls_rp_confine(int role, const char *run_dir);
void ls_rp_close(int h);
const char *ls_rp_default_run_dir(void);

#define MAXB 1024
typedef struct {
  unsigned long n;
  unsigned type, sub;
  int ret, err, st;
  unsigned char req[MAXB], rep[MAXB];
  size_t reqn, repn;
} rec_t;

static FILE *g_in;
static struct {
  unsigned long records, obs, obs_req_equal, act, act_equal, help, help_equal;
  unsigned long type_mismatch;
  double act_max_abs_diff;
  long first_diff_tick;
  char first_mismatch[256];
  unsigned long first_tick, last_tick;
  int have_tick;
} S = {.first_diff_tick = -1};

static int unhex(const char *s, unsigned char *out, size_t *n) {
  *n = 0;
  if (!strcmp(s, "-")) return 0;
  size_t l = strlen(s);
  if (l % 2 || l / 2 > MAXB) return -1;
  for (size_t i = 0; i < l; i += 2) {
    unsigned v;
    if (sscanf(s + i, "%2x", &v) != 1) return -1;
    out[(*n)++] = (unsigned char)v;
  }
  return 0;
}

static int next_rec(rec_t *r) {
  static char line[8192];
  while (g_in && fgets(line, sizeof line, g_in)) {
    if (strncmp(line, "IO ", 3)) continue;
    char rq[4200], rp[4200];
    if (sscanf(line, "IO %lu %u %u %d %d %d %4199s %4199s", &r->n, &r->type, &r->sub, &r->ret, &r->err, &r->st, rq,
               rp) != 8)
      continue;   /* a truncated last line (policy killed mid-print) is skipped */
    if (unhex(rq, r->req, &r->reqn) || unhex(rp, r->rep, &r->repn)) continue;
    return 1;
  }
  return 0;
}

static void dump(void) {
  const char *o = getenv("LS_IO_REPLAY_OUT");
  FILE *f = o ? fopen(o, "w") : stderr;
  if (!f) f = stderr;
  fprintf(f,
          "{\"records\":%lu,\"obs\":%lu,\"obs_req_equal\":%lu,\"act\":%lu,\"act_bitwise_equal\":%lu,"
          "\"act_max_abs_diff\":%.9g,\"help\":%lu,\"help_bitwise_equal\":%lu,\"type_mismatch\":%lu,"
          "\"first_diff_tick\":%ld,\"first_mismatch\":\"%s\",\"first_tick\":%lu,\"last_tick\":%lu}\n",
          S.records, S.obs, S.obs_req_equal, S.act, S.act_equal, S.act_max_abs_diff, S.help, S.help_equal,
          S.type_mismatch, S.first_diff_tick, S.first_mismatch, S.first_tick, S.last_tick);
  if (f != stderr) fclose(f);
}

int ls_rp_connect(const char *run_dir, int svc) {
  (void)run_dir; (void)svc;
  const char *p = getenv("LS_IO_REPLAY");
  g_in = p ? fopen(p, "r") : NULL;
  if (!g_in) { errno = ENOENT; return -1; }
  atexit(dump);
  return 3;
}

int ls_rp_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
               size_t *rlen, int32_t *rstatus) {
  (void)h;
  rec_t r;
  if (!next_rec(&r)) { errno = EPIPE; return -1; }   /* end of the recording: the policy exits "rt_core_gone" */
  S.records++;
  if (r.type != type || r.sub != subtype) {
    S.type_mismatch++;
    snprintf(S.first_mismatch, sizeof S.first_mismatch, "record %lu: QNX sent type %u/%u, host wants %u/%u", r.n,
             r.type, r.sub, (unsigned)type, (unsigned)subtype);
    errno = EPIPE;
    fclose(g_in); g_in = NULL;
    return -1;
  }
  int eq = r.reqn == len && (len == 0 || memcmp(r.req, msg, len) == 0);
  if (type == LS_MSG_OBS) {
    S.obs++;
    S.obs_req_equal += (unsigned long)eq;
  } else if (type == LS_MSG_ACT || type == LS_MSG_GHOST_ACT) {
    S.act++;
    S.act_equal += (unsigned long)eq;
    if (r.reqn == sizeof(ls_act_msg_t) && len == sizeof(ls_act_msg_t)) {
      ls_act_msg_t a, b;
      memcpy(&a, r.req, sizeof a);
      memcpy(&b, msg, sizeof b);
      if (!S.have_tick) { S.first_tick = a.base_tick; S.have_tick = 1; }
      S.last_tick = a.base_tick;
      for (int i = 0; i < LS_H; i++)
        for (int j = 0; j < LS_NJ; j++) {
          double d = (double)a.a[i][j] - (double)b.a[i][j];
          if (d < 0) d = -d;
          if (d > S.act_max_abs_diff) S.act_max_abs_diff = d;
        }
      if (!eq && S.first_diff_tick < 0) S.first_diff_tick = (long)a.base_tick;
    }
  } else if (type == LS_MSG_HELP) {
    S.help++;
    S.help_equal += (unsigned long)eq;
    if (!eq && S.first_diff_tick < 0 && r.reqn == sizeof(ls_help_msg_t)) {
      ls_help_msg_t m;
      memcpy(&m, r.req, sizeof m);
      S.first_diff_tick = (long)m.tick;
    }
  }
  if (r.ret != 0) { errno = r.err; return -1; }
  if (type == LS_MSG_WEIGHTS) { errno = ENOSYS; return -1; }   /* host reads the staged .lsw itself */
  size_t n = r.repn < rcap ? r.repn : rcap;
  memcpy(reply, r.rep, n);
  if (rlen) *rlen = r.repn;
  if (rstatus) *rstatus = r.st;
  return 0;
}

int ls_rp_weights_map(const void *handle, size_t hlen, const void **buf, size_t *len) {
  (void)handle; (void)hlen; (void)buf; (void)len;
  errno = ENOSYS;
  return -1;
}

int ls_rp_confine(int role, const char *run_dir) { (void)role; (void)run_dir; return 0; }
void ls_rp_close(int h) { (void)h; }
const char *ls_rp_default_run_dir(void) { return "/dev/lockstep"; }
