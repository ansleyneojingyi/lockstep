/* Host-shim IPC semantics (runtime/plat_posix.c): held replies, one outstanding request per client (MsgSend
 * blocking), disconnect events, ESRCH on replying to a dead client, token-gated takeover permission. */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "ls_test.h"
#include "plat.h"

#include <errno.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

static char run_dir[128];
static ls_plat_t *P;

static int wait_ev(ls_pev_t *e, int kind, uint64_t ms) {
  uint64_t dl = ls_plat_now_ms() + ms;
  while (ls_plat_now_ms() < dl) {
    if (ls_plat_wait(P, e, dl) == 1 && e->kind == kind) return 0;
  }
  return -1;
}

/* REQ-GATE-009 held reply: the client stays blocked until the server replies (later) */
TEST(test_shim_held_reply_and_ordering) {
  pid_t c = fork();
  if (c == 0) {
    int h = ls_plat_connect(run_dir, LS_SVC_CMD);
    uint32_t v = 1; int32_t st; size_t rl; uint32_t rep = 0;
    if (h < 0) _exit(10);
    uint64_t t0 = ls_plat_now_ms();
    if (ls_plat_send(h, 42, 0, &v, 4, &rep, 4, &rl, &st) != 0) _exit(11);
    uint64_t dt = ls_plat_now_ms() - t0;
    if (rep != 1001 || st != 7 || dt < 150) _exit(12);      /* was really held */
    v = 2;
    if (ls_plat_send(h, 42, 0, &v, 4, &rep, 4, &rl, &st) != 0 || rep != 1002) _exit(13);
    _exit(0);
  }
  ls_pev_t e;
  CHECK_EQ_INT(wait_ev(&e, LS_PEV_CONNECT, 2000), 0);
  CHECK_EQ_INT(e.svc, LS_SVC_CMD);
  CHECK_EQ_INT(wait_ev(&e, LS_PEV_MSG, 2000), 0);
  CHECK_EQ_INT(e.type, 42);
  ls_rcvid_t held = e.rcvid;
  /* nothing else arrives while the request is held (the client is REPLY-blocked) */
  ls_pev_t e2;
  CHECK_EQ_INT(wait_ev(&e2, LS_PEV_MSG, 200), -1);
  uint32_t rep = 1001;
  CHECK_EQ_INT(ls_plat_reply(P, held, 7, &rep, 4), 0);
  CHECK_EQ_INT(ls_plat_reply(P, held, 7, &rep, 4), -1);    /* double reply refused */
  CHECK_EQ_INT(wait_ev(&e, LS_PEV_MSG, 2000), 0);
  rep = 1002;
  CHECK_EQ_INT(ls_plat_reply(P, e.rcvid, 0, &rep, 4), 0);
  int st = 0; waitpid(c, &st, 0);
  CHECK(WIFEXITED(st) && WEXITSTATUS(st) == 0);
  CHECK_EQ_INT(wait_ev(&e, LS_PEV_DISCONNECT, 2000), 0);
}

/* REQ-GATE-010 death while held: DISCONNECT event and ESRCH on the late reply */
TEST(test_shim_death_while_held) {
  pid_t c = fork();
  if (c == 0) {
    int h = ls_plat_connect(run_dir, LS_SVC_CMD);
    uint32_t v = 1, rep; int32_t st; size_t rl;
    ls_plat_send(h, 43, 0, &v, 4, &rep, 4, &rl, &st);
    _exit(0);
  }
  ls_pev_t e;
  CHECK_EQ_INT(wait_ev(&e, LS_PEV_MSG, 2000), 0);
  ls_rcvid_t held = e.rcvid;
  uint32_t client = e.client;
  kill(c, SIGKILL);
  CHECK_EQ_INT(wait_ev(&e, LS_PEV_DISCONNECT, 2000), 0);
  CHECK_EQ_INT(e.client, client);
  errno = 0;
  CHECK_EQ_INT(ls_plat_reply(P, held, 0, NULL, 0), -1);
  CHECK_EQ_INT(errno, ESRCH);
  waitpid(c, NULL, 0);
}

/* REQ-GATE-011 takeover permission (host-shim token) */
TEST(test_shim_takeover_token) {
  for (int variant = 0; variant < 2; variant++) {
    pid_t c = fork();
    if (c == 0) {
      int h = ls_plat_connect(run_dir, LS_SVC_TAKEOVER);
      if (h < 0) _exit(10);
      if (variant == 1 && ls_plat_auth(h, run_dir, NULL) != 0) _exit(11);
      if (variant == 0) {
        char bad[] = "/dev/null";
        if (ls_plat_auth(h, run_dir, bad) == 0) _exit(12);   /* wrong token refused */
      }
      uint32_t v = 0, rep; int32_t st; size_t rl;
      ls_plat_send(h, LS_MSG_TAKEOVER, 0, &v, 4, &rep, 4, &rl, &st);
      _exit(0);
    }
    ls_pev_t e;
    CHECK_EQ_INT(wait_ev(&e, LS_PEV_MSG, 2000), 0);
    CHECK_EQ_INT(e.svc, LS_SVC_TAKEOVER);
    CHECK_EQ_INT(e.permitted, variant);
    ls_plat_reply(P, e.rcvid, 0, NULL, 0);
    int st = 0; waitpid(c, &st, 0);
    CHECK(WIFEXITED(st) && WEXITSTATUS(st) == 0);
  }
}

int main(void) {
  snprintf(run_dir, sizeof run_dir, "/tmp/ls_shim_%d", (int)getpid());
  if (ls_plat_server_init(&P, run_dir) != 0) { perror("server init"); return 2; }
  RUN(test_shim_held_reply_and_ordering);
  RUN(test_shim_death_while_held);
  RUN(test_shim_takeover_token);
  ls_plat_server_close(P);
  rmdir(run_dir);
  TEST_DONE();
}
