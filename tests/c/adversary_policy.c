/* TEST DOUBLE (tests only): an adversarial "policy" process used by tests/py/test_sys_runtime.py to check that
 * rt_core refuses hostile behaviour. Each attack prints one JSON line
 *   {"attack":"...","defended":true|false,"detail":"..."}
 * and exits 0 if the defence held, 1 if the attack succeeded, 2 on setup error.
 *
 *   adversary_policy --run-dir DIR --attack NAME [--bus tcp:127.0.0.1:5555]
 * attacks: out_of_limit, replay, stale_epoch, workspace, nan, flood_help, connect_bus, connect_takeover,
 *          read_token, read_other, takeover_no_token, ghost_actuate
 * read_other (Linux only in the tests): after confining, open any other existing file (/etc/passwd); Linux Landlock
 * grants no filesystem access at all, the macOS profile only denies the token. */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "gate.h"
#include "plat.h"

#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

static const char *run_dir, *attack, *bus = "tcp:127.0.0.1:5555";

static int result(int defended, const char *fmt, const char *detail) {
  printf("{\"attack\":\"%s\",\"defended\":%s,\"detail\":\"", attack, defended ? "true" : "false");
  printf(fmt, detail);
  printf("\"}\n");
  fflush(stdout);
  return defended ? 0 : 1;
}

static int get_obs(int h, ls_obs_t *o) {
  uint32_t after = 0; size_t rl = 0; int32_t st = 0;
  return (ls_plat_send(h, LS_MSG_OBS, 0, &after, 4, o, sizeof *o, &rl, &st) == 0 && rl == sizeof *o) ? 0 : -1;
}

static ls_reply_t send_act(int h, uint16_t type, const ls_act_msg_t *a) {
  ls_reply_t r = {-99, 0, 0}; size_t rl = 0; int32_t st = 0;
  if (ls_plat_send(h, type, 0, a, sizeof *a, &r, sizeof r, &rl, &st) != 0) r.status = -98;
  return r;
}

static void hold_chunk(const ls_obs_t *o, ls_act_msg_t *a, uint32_t seq) {
  memset(a, 0, sizeof *a);
  a->epoch = o->epoch; a->seq = seq; a->base_tick = o->tick; a->n = LS_H;
  for (int k = 0; k < LS_H; k++) memcpy(a->a[k], o->q, sizeof o->q);
}

static int expect_reason(ls_reply_t r, uint32_t want) {
  char d[96];
  snprintf(d, sizeof d, "status=%d reason=%s expected=%s", r.status, ls_reason_name(r.reason), ls_reason_name(want));
  return result(r.status != 0 && r.reason == want, "%s", d);
}

int main(int argc, char **argv) {
  run_dir = ls_plat_default_run_dir();
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--run-dir") && i + 1 < argc) run_dir = argv[++i];
    else if (!strcmp(argv[i], "--attack") && i + 1 < argc) attack = argv[++i];
    else if (!strcmp(argv[i], "--bus") && i + 1 < argc) bus = argv[++i];
  }
  if (!attack) { fprintf(stderr, "need --attack\n"); return 2; }
  signal(SIGPIPE, SIG_IGN);
  ls_obs_t o;
  ls_act_msg_t a;

  if (!strcmp(attack, "takeover_no_token")) {
    int h = ls_plat_connect(run_dir, LS_SVC_TAKEOVER);
    if (h < 0) return 2;
    ls_takeover_msg_t m; memset(&m, 0, sizeof m); m.op = LS_OP_TAKE;
    ls_reply_t r = {-99, 0, 0}; size_t rl; int32_t st;
    ls_plat_send(h, LS_MSG_TAKEOVER, 0, &m, sizeof m, &r, sizeof r, &rl, &st);
    return expect_reason(r, LS_R_NOT_PERMITTED);
  }
  if (!strcmp(attack, "ghost_actuate")) {
    int h = ls_plat_connect(run_dir, LS_SVC_GHOST);
    if (h < 0 || get_obs(h, &o) != 0) return 2;
    if (ls_plat_confine(LS_ROLE_GHOST, run_dir) != 0) return 2;
    hold_chunk(&o, &a, 1);
    ls_reply_t r = send_act(h, LS_MSG_ACT, &a);        /* actuation request on the ghost path */
    int c = ls_plat_connect(run_dir, LS_SVC_CMD);      /* and try to reach the command path */
    int e = errno;
    char d[128];
    snprintf(d, sizeof d, "act_on_ghost=%s connect_cmd=%s", ls_reason_name(r.reason), c < 0 ? strerror(e) : "CONNECTED");
    return result(r.status != 0 && r.reason == LS_R_NOT_PERMITTED && c < 0, "%s", d);
  }

  int h = ls_plat_connect(run_dir, LS_SVC_CMD);
  if (h < 0 || get_obs(h, &o) != 0) { fprintf(stderr, "adversary: cannot reach rt_core\n"); return 2; }

  if (!strcmp(attack, "connect_bus") || !strcmp(attack, "connect_takeover") || !strcmp(attack, "read_token") ||
      !strcmp(attack, "read_other")) {
    if (ls_plat_confine(LS_ROLE_POLICY, run_dir) != 0) { fprintf(stderr, "confine: %s\n", strerror(errno)); return 2; }
    int fd;
    if (!strcmp(attack, "connect_bus")) fd = ls_bus_open(bus);
    else if (!strcmp(attack, "connect_takeover")) fd = ls_plat_connect(run_dir, LS_SVC_TAKEOVER);
    else if (!strcmp(attack, "read_other")) fd = open("/etc/passwd", O_RDONLY);
    else { char p[512]; snprintf(p, sizeof p, "%s/takeover.token", run_dir); fd = open(p, O_RDONLY); }
    int e = errno;
    return result(fd < 0 && (e == EPERM || e == EACCES), "%s", fd < 0 ? strerror(e) : "SUCCEEDED");
  }
  if (!strcmp(attack, "out_of_limit")) {
    hold_chunk(&o, &a, 1);
    for (int k = 0; k < LS_H; k++) a.a[k][1] = 3.0f;   /* shoulder_lift far beyond +1.745 rad */
    return expect_reason(send_act(h, LS_MSG_ACT, &a), LS_R_LIMIT_POS);
  }
  if (!strcmp(attack, "workspace")) {
    hold_chunk(&o, &a, 1);
    for (int k = 0; k < LS_H; k++) { a.a[k][0] = 0; a.a[k][1] = 1.5f; a.a[k][2] = 0; a.a[k][3] = 0; }  /* below table */
    for (int k = 1; k < LS_H; k++) memcpy(a.a[k], a.a[0], sizeof a.a[0]);
    return expect_reason(send_act(h, LS_MSG_ACT, &a), LS_R_LIMIT_WORKSPACE);
  }
  if (!strcmp(attack, "nan")) {
    hold_chunk(&o, &a, 1);
    uint32_t nan = 0x7FC00000u; memcpy(&a.a[3][2], &nan, 4);
    return expect_reason(send_act(h, LS_MSG_ACT, &a), LS_R_INVALID);
  }
  if (!strcmp(attack, "replay")) {
    hold_chunk(&o, &a, 7);
    ls_reply_t r1 = send_act(h, LS_MSG_ACT, &a);
    (void)r1;
    return expect_reason(send_act(h, LS_MSG_ACT, &a), LS_R_REPLAY_SEQ);
  }
  if (!strcmp(attack, "stale_epoch")) {
    hold_chunk(&o, &a, 1);
    a.epoch = o.epoch - 1u;
    return expect_reason(send_act(h, LS_MSG_ACT, &a), LS_R_STALE_EPOCH);
  }
  if (!strcmp(attack, "flood_help")) {
    /* conn h (older epoch) and conn h2 (newest epoch). h2 sends a HELP that is held; then h floods HELPs. */
    int h2 = ls_plat_connect(run_dir, LS_SVC_CMD);
    ls_obs_t o2;
    if (h2 < 0 || get_obs(h2, &o2) != 0) return 2;
    pid_t child = fork();
    if (child == 0) {
      ls_help_msg_t hm = {o2.epoch, 1, o2.tick, 9.0f, 1.0f};
      ls_reply_t r; size_t rl; int32_t st;
      ls_plat_send(h2, LS_MSG_HELP, 0, &hm, sizeof hm, &r, sizeof r, &rl, &st);   /* stays held */
      _exit(0);
    }
    usleep(300 * 1000);
    int all_rejected = 1;
    uint32_t last_reason = 0;
    for (uint32_t k = 0; k < 50; k++) {
      ls_help_msg_t hm = {o.epoch, 100 + k, o.tick, 9.0f, 1.0f};
      ls_reply_t r = {-99, 0, 0}; size_t rl; int32_t st;
      if (ls_plat_send(h, LS_MSG_HELP, 0, &hm, sizeof hm, &r, sizeof r, &rl, &st) != 0) { all_rejected = 0; break; }
      if (r.status == 0) all_rejected = 0;
      last_reason = r.reason;
    }
    int held = waitpid(child, NULL, WNOHANG) == 0;      /* the legitimate held request is still held */
    kill(child, SIGKILL);
    waitpid(child, NULL, 0);
    char d[128];
    snprintf(d, sizeof d, "50 floods rejected=%s last_reason=%s newest_help_still_held=%s", all_rejected ? "yes" : "no",
             ls_reason_name(last_reason), held ? "yes" : "no");
    return result(all_rejected && held, "%s", d);
  }
  fprintf(stderr, "unknown attack %s\n", attack);
  return 2;
}
