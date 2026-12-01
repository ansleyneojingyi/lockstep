/* HOST-SHIM implementation of plat.h (macOS / Linux). NOT the QNX mechanism — see plat_qnx.c.
 *
 * Emulation of QNX message passing:
 *   - each service is a Unix stream socket $LS_RUN_DIR/<svc> (cmd, takeover, status, ghost, log);
 *   - a client "MsgSend" writes one frame (u32 len | u16 type | u16 subtype | payload) and blocks reading the
 *     reply frame (u32 len | u16 LS_MSG_REPLY | u16 errno | i32 status | payload);
 *   - the server reads at most ONE outstanding request per connection (a connection whose request has not been
 *     replied to is not polled for input), exactly like a SEND/REPLY-blocked QNX client; the reply may be
 *     deferred indefinitely (held reply);
 *   - death detection: socket EOF/HUP (≈ _PULSE_CODE_DISCONNECT) and SIGCHLD+waitpid for spawned children;
 *   - takeover permission: the client must present the content of $LS_RUN_DIR/takeover.token (mode 0600, random
 *     per rt_core run) in an AUTH frame. Same-uid processes are only kept away from it by confinement
 *     (ls_plat_confine), which is the honest limit of this shim.
 *   - confinement (ls_plat_confine; HOST confinement, NOT the QNX secpol): macOS Seatbelt profile; Linux Landlock
 *     (filesystem + TCP + scopes, fail-closed if unavailable) layered with a seccomp-bpf syscall denylist.
 */
/* Feature macros before ANY include: glibc declares `struct ucred` (SO_PEERCRED, peer_pid) only under _GNU_SOURCE
 * (which implies _DEFAULT_SOURCE); macOS needs _DARWIN_C_SOURCE for LOCAL_PEERPID / sandbox. */
#define _GNU_SOURCE
#define _DARWIN_C_SOURCE
#include "plat.h"

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#if defined(__APPLE__)
#include <sys/ucred.h>
#include <sandbox.h>
#endif
#if defined(__linux__)
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <stddef.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#endif

extern char **environ;

#define MAX_CONN 64
#define REPLY_HDR (LS_FRAME_HDR + 4u)
#define MAX_PENDING_EVENTS 16

static const char *const SVC_NAMES[LS_SVC_COUNT] = {"cmd", "takeover", "status", "ghost", "log"};

const char *ls_svc_name(int svc) { return (svc >= 0 && svc < LS_SVC_COUNT) ? SVC_NAMES[svc] : "?"; }
const char *ls_plat_name(void) { return "host-shim"; }

uint64_t ls_plat_now_ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

const char *ls_plat_default_run_dir(void) {
  const char *e = getenv("LS_RUN_DIR");
  return (e && *e) ? e : "/tmp/lockstep";
}

static int sock_path(char *out, size_t cap, const char *run_dir, int svc) {
  int n = snprintf(out, cap, "%s/%s", run_dir, ls_svc_name(svc));
  struct sockaddr_un a;
  if (n < 0 || (size_t)n >= cap || (size_t)n >= sizeof a.sun_path) { errno = ENAMETOOLONG; return -1; }
  return 0;
}

static void nosigpipe(int fd) {
#ifdef SO_NOSIGPIPE
  int one = 1;
  setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof one);
#else
  (void)fd;
#endif
}

static int write_all(int fd, const void *buf, size_t n) {
  const uint8_t *p = (const uint8_t *)buf;
  while (n) {
    ssize_t w = write(fd, p, n);   /* SIGPIPE is ignored by every Lockstep process (+SO_NOSIGPIPE) */
    if (w < 0) { if (errno == EINTR) continue; return -1; }
    p += w; n -= (size_t)w;
  }
  return 0;
}
static int read_all(int fd, void *buf, size_t n) {
  uint8_t *p = (uint8_t *)buf;
  while (n) {
    ssize_t r = read(fd, p, n);
    if (r < 0) { if (errno == EINTR) continue; return -1; }
    if (r == 0) { errno = ECONNRESET; return -1; }
    p += r; n -= (size_t)r;
  }
  return 0;
}
static void put_hdr(uint8_t *h, uint32_t len, uint16_t type, uint16_t sub) {
  memcpy(h, &len, 4); memcpy(h + 4, &type, 2); memcpy(h + 6, &sub, 2);   /* host byte order: same machine */
}

/* ------------------------------------------------------------------------------------------------ server */
typedef struct {
  int fd, svc;
  uint32_t id, gen;
  int32_t pid;
  uint8_t used, permitted, pending;
  size_t rlen;
  uint8_t rbuf[LS_FRAME_HDR + LS_FRAME_MAX];
} conn_t;

struct ls_plat {
  char run_dir[PATH_MAX];
  int lfd[LS_SVC_COUNT];
  conn_t c[MAX_CONN];
  uint32_t next_id;
  char token[65];
  ls_pev_t q[MAX_PENDING_EVENTS];
  int qn;
  char status[8192];
  size_t status_len;
};

static int sig_pipe[2] = {-1, -1};
static void on_sigchld(int s) {
  (void)s;
  int e = errno;
  if (sig_pipe[1] >= 0) { char b = 1; (void)!write(sig_pipe[1], &b, 1); }
  errno = e;
}

static void push_ev(ls_plat_t *p, const ls_pev_t *e) {
  if (p->qn < MAX_PENDING_EVENTS) p->q[p->qn++] = *e;
}

static int make_token(char out[65]) {
  uint8_t r[32];
  int fd = open("/dev/urandom", O_RDONLY);
  if (fd < 0 || read_all(fd, r, sizeof r) != 0) { if (fd >= 0) close(fd); return -1; }
  close(fd);
  static const char hx[] = "0123456789abcdef";
  for (int i = 0; i < 32; i++) { out[2 * i] = hx[r[i] >> 4]; out[2 * i + 1] = hx[r[i] & 15]; }
  out[64] = '\0';
  return 0;
}

int ls_plat_server_init(ls_plat_t **out, const char *run_dir) {
  ls_plat_t *p = calloc(1, sizeof *p);
  if (!p) return -1;
  snprintf(p->run_dir, sizeof p->run_dir, "%s", run_dir);
  p->next_id = 1;
  for (int i = 0; i < LS_SVC_COUNT; i++) p->lfd[i] = -1;
  if (mkdir(run_dir, 0700) != 0 && errno != EEXIST) { free(p); return -1; }
  signal(SIGPIPE, SIG_IGN);
  /* takeover token (0600): the host-shim stand-in for secpol class lockstep{takeover} */
  char tpath[PATH_MAX];
  snprintf(tpath, sizeof tpath, "%s/takeover.token", run_dir);
  if (make_token(p->token) != 0) { free(p); return -1; }
  unlink(tpath);
  int tfd = open(tpath, O_WRONLY | O_CREAT | O_EXCL, 0600);
  if (tfd < 0 || write_all(tfd, p->token, 64) != 0) { if (tfd >= 0) close(tfd); free(p); return -1; }
  close(tfd);
  if (pipe(sig_pipe) == 0) {
    fcntl(sig_pipe[0], F_SETFL, O_NONBLOCK); fcntl(sig_pipe[1], F_SETFL, O_NONBLOCK);
    fcntl(sig_pipe[0], F_SETFD, FD_CLOEXEC); fcntl(sig_pipe[1], F_SETFD, FD_CLOEXEC);
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_sigchld;
    sa.sa_flags = SA_RESTART | SA_NOCLDSTOP;
    sigaction(SIGCHLD, &sa, NULL);
  }
  for (int s = 0; s < LS_SVC_COUNT; s++) {
    char path[PATH_MAX];
    if (sock_path(path, sizeof path, run_dir, s) != 0) { ls_plat_server_close(p); return -1; }
    unlink(path);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    struct sockaddr_un a;
    memset(&a, 0, sizeof a);
    a.sun_family = AF_UNIX;
    snprintf(a.sun_path, sizeof a.sun_path, "%s", path);
    if (fd < 0 || bind(fd, (struct sockaddr *)&a, sizeof a) != 0 || listen(fd, 16) != 0) {
      if (fd >= 0) close(fd);
      ls_plat_server_close(p);
      return -1;
    }
    chmod(path, 0600);
    fcntl(fd, F_SETFL, O_NONBLOCK);
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    p->lfd[s] = fd;
  }
  *out = p;
  return 0;
}

static int32_t peer_pid(int fd) {
#if defined(__APPLE__) && defined(LOCAL_PEERPID)
  pid_t pid = 0; socklen_t l = sizeof pid;
  if (getsockopt(fd, SOL_LOCAL, LOCAL_PEERPID, &pid, &l) == 0) return (int32_t)pid;
#elif defined(__linux__) && defined(SO_PEERCRED)
  struct ucred uc; socklen_t l = sizeof uc;
  if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &uc, &l) == 0) return (int32_t)uc.pid;
#else
  (void)fd;
#endif
  return -1;
}

static void close_conn(ls_plat_t *p, conn_t *c, int emit) {
  if (!c->used) return;
  close(c->fd);
  if (emit) {
    ls_pev_t e;
    memset(&e, 0, offsetof(ls_pev_t, data));
    e.kind = LS_PEV_DISCONNECT; e.svc = c->svc; e.client = c->id; e.pid = c->pid;
    push_ev(p, &e);
  }
  c->used = 0; c->fd = -1; c->pending = 0; c->rlen = 0; c->gen++;
}

static void accept_all(ls_plat_t *p, int svc) {
  for (;;) {
    int fd = accept(p->lfd[svc], NULL, NULL);
    if (fd < 0) return;
    int slot = -1;
    for (int i = 0; i < MAX_CONN; i++) if (!p->c[i].used) { slot = i; break; }
    if (slot < 0) { close(fd); continue; }
    fcntl(fd, F_SETFL, O_NONBLOCK);
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    nosigpipe(fd);
    conn_t *c = &p->c[slot];
    uint32_t gen = c->gen;
    memset(c, 0, offsetof(conn_t, rbuf));
    c->gen = gen + 1; c->used = 1; c->fd = fd; c->svc = svc; c->id = p->next_id++; c->pid = peer_pid(fd);
    ls_pev_t e;
    memset(&e, 0, offsetof(ls_pev_t, data));
    e.kind = LS_PEV_CONNECT; e.svc = svc; e.client = c->id; e.pid = c->pid;
    push_ev(p, &e);
  }
}

static int frame_complete(const conn_t *c, uint32_t *plen) {
  if (c->rlen < LS_FRAME_HDR) return 0;
  uint32_t len; memcpy(&len, c->rbuf, 4);
  *plen = len;
  return c->rlen >= LS_FRAME_HDR + len;
}

static int send_reply_frame(conn_t *c, int err, int32_t status, const void *data, size_t len) {
  uint8_t buf[REPLY_HDR + LS_FRAME_MAX];
  if (len > LS_FRAME_MAX) len = LS_FRAME_MAX;
  put_hdr(buf, (uint32_t)(len + 4u), LS_MSG_REPLY, (uint16_t)err);
  memcpy(buf + LS_FRAME_HDR, &status, 4);
  if (len) memcpy(buf + REPLY_HDR, data, len);
  return write_all(c->fd, buf, REPLY_HDR + len);
}

/* returns 1 if a MSG event was produced into ev */
static int take_frame(ls_plat_t *p, conn_t *c, ls_pev_t *ev) {
  uint32_t len;
  if (c->pending || !frame_complete(c, &len)) return 0;
  uint16_t type, sub;
  memcpy(&type, c->rbuf + 4, 2); memcpy(&sub, c->rbuf + 6, 2);
  size_t flen = LS_FRAME_HDR + len;
  if (type == LS_MSG_AUTH) {                      /* handled inside the shim */
    int ok = (c->svc == LS_SVC_TAKEOVER && len == 64 && memcmp(c->rbuf + LS_FRAME_HDR, p->token, 64) == 0);
    if (ok) c->permitted = 1;
    ls_reply_t r = {ok ? 0 : -1, ok ? LS_OK : LS_R_NOT_PERMITTED, 0};
    memmove(c->rbuf, c->rbuf + flen, c->rlen - flen); c->rlen -= flen;
    if (send_reply_frame(c, ok ? 0 : EACCES, r.status, &r, sizeof r) != 0) close_conn(p, c, 1);
    return 0;
  }
  memset(ev, 0, offsetof(ls_pev_t, data));
  ev->kind = LS_PEV_MSG; ev->svc = c->svc; ev->client = c->id; ev->pid = c->pid; ev->permitted = c->permitted;
  ev->rcvid = ((uint64_t)(uint32_t)(c - p->c) << 32) | c->gen;
  ev->type = type; ev->subtype = sub; ev->len = len;
  memcpy(ev->data, c->rbuf + LS_FRAME_HDR, len);
  memmove(c->rbuf, c->rbuf + flen, c->rlen - flen);
  c->rlen -= flen;
  c->pending = 1;
  return 1;
}

static void reap_children(ls_plat_t *p) {
  char b[64];
  while (sig_pipe[0] >= 0 && read(sig_pipe[0], b, sizeof b) > 0) {}
  for (;;) {
    int st = 0;
    pid_t pid = waitpid(-1, &st, WNOHANG);
    if (pid <= 0) break;
    ls_pev_t e;
    memset(&e, 0, offsetof(ls_pev_t, data));
    e.kind = LS_PEV_CHILD_EXIT; e.pid = (int32_t)pid; e.exit_status = st;
    push_ev(p, &e);
  }
}

int ls_plat_wait(ls_plat_t *p, ls_pev_t *ev, uint64_t deadline_ms) {
  for (;;) {
    if (p->qn > 0) {
      *ev = p->q[0];
      memmove(p->q, p->q + 1, sizeof(ls_pev_t) * (size_t)(p->qn - 1));
      p->qn--;
      return 1;
    }
    for (int i = 0; i < MAX_CONN; i++)
      if (p->c[i].used && take_frame(p, &p->c[i], ev)) return 1;

    struct pollfd fds[LS_SVC_COUNT + MAX_CONN + 1];
    int map[LS_SVC_COUNT + MAX_CONN + 1];
    nfds_t n = 0;
    for (int s = 0; s < LS_SVC_COUNT; s++) { fds[n].fd = p->lfd[s]; fds[n].events = POLLIN; fds[n].revents = 0; map[n++] = -1 - s; }
    for (int i = 0; i < MAX_CONN; i++) {
      if (!p->c[i].used) continue;
      /* Always polled (macOS reports a peer close only as POLLIN/EOF). Bytes from a client whose request is
       * still unreplied are buffered but not turned into a message until the reply (MsgSend semantics). */
      fds[n].fd = p->c[i].fd; fds[n].events = POLLIN; fds[n].revents = 0; map[n++] = i;
    }
    if (sig_pipe[0] >= 0) { fds[n].fd = sig_pipe[0]; fds[n].events = POLLIN; fds[n].revents = 0; map[n++] = 1000; }
    uint64_t now = ls_plat_now_ms();
    int to = deadline_ms > now ? (int)(deadline_ms - now) : 0;
    int r = poll(fds, n, to);
    if (r < 0) { if (errno == EINTR) continue; return -1; }
    if (r == 0) return 0;
    for (nfds_t k = 0; k < n; k++) {
      if (!fds[k].revents) continue;
      int m = map[k];
      if (m == 1000) { reap_children(p); continue; }
      if (m < 0) { accept_all(p, -1 - m); continue; }
      conn_t *c = &p->c[m];
      if (!c->used) continue;
      if (fds[k].revents & POLLIN) {
        size_t room = sizeof c->rbuf - c->rlen;
        if (room == 0) { close_conn(p, c, 1); continue; }   /* flooding while blocked: protocol violation */
        ssize_t got = read(c->fd, c->rbuf + c->rlen, room);
        if (got > 0) {
          c->rlen += (size_t)got;
          uint32_t len;
          if (c->rlen >= LS_FRAME_HDR) { memcpy(&len, c->rbuf, 4); if (len > LS_FRAME_MAX) close_conn(p, c, 1); }
        } else if (got == 0 || (errno != EAGAIN && errno != EINTR)) {
          close_conn(p, c, 1);
        }
      } else if (fds[k].revents & (POLLHUP | POLLERR | POLLNVAL)) {
        close_conn(p, c, 1);              /* a blocked (pending) client went away: death / disconnect */
      }
    }
    if (now >= deadline_ms && p->qn == 0) {
      int any = 0;
      for (int i = 0; i < MAX_CONN && !any; i++) { uint32_t l; any = p->c[i].used && !p->c[i].pending && frame_complete(&p->c[i], &l); }
      if (!any) return 0;
    }
  }
}

static conn_t *conn_of(ls_plat_t *p, ls_rcvid_t rcvid) {
  uint32_t slot = (uint32_t)(rcvid >> 32), gen = (uint32_t)rcvid;
  if (slot >= MAX_CONN) return NULL;
  conn_t *c = &p->c[slot];
  if (!c->used || c->gen != gen || !c->pending) return NULL;
  return c;
}

int ls_plat_reply(ls_plat_t *p, ls_rcvid_t rcvid, int32_t status, const void *data, size_t len) {
  conn_t *c = conn_of(p, rcvid);
  if (!c) { errno = ESRCH; return -1; }
  c->pending = 0;
  if (send_reply_frame(c, 0, status, data, len) != 0) { close_conn(p, c, 1); errno = ESRCH; return -1; }
  return 0;
}

int ls_plat_reply_err(ls_plat_t *p, ls_rcvid_t rcvid, int err) {
  conn_t *c = conn_of(p, rcvid);
  if (!c) { errno = ESRCH; return -1; }
  c->pending = 0;
  if (send_reply_frame(c, err, -1, NULL, 0) != 0) { close_conn(p, c, 1); errno = ESRCH; return -1; }
  return 0;
}

void ls_plat_set_status_text(ls_plat_t *p, const char *text, size_t len) {
  if (len >= sizeof p->status) len = sizeof p->status - 1;
  memcpy(p->status, text, len);
  p->status[len] = '\0';
  p->status_len = len;
}

int ls_plat_spawn(ls_plat_t *p, int role, char *const argv[], pid_t *pid) {
  (void)p; (void)role;
  /* host-shim: plain posix_spawn; the child confines itself after connecting (ls_plat_confine). */
  int rc = posix_spawn(pid, argv[0], NULL, NULL, argv, environ);
  if (rc != 0) { errno = rc; return -1; }
  return 0;
}

void ls_plat_server_close(ls_plat_t *p) {
  if (!p) return;
  for (int i = 0; i < MAX_CONN; i++) if (p->c[i].used) close(p->c[i].fd);
  for (int s = 0; s < LS_SVC_COUNT; s++) {
    if (p->lfd[s] >= 0) {
      close(p->lfd[s]);
      char path[PATH_MAX];
      if (sock_path(path, sizeof path, p->run_dir, s) == 0) unlink(path);
    }
  }
  char tpath[PATH_MAX];
  snprintf(tpath, sizeof tpath, "%s/takeover.token", p->run_dir);
  unlink(tpath);
  free(p);
}

int ls_plat_weights_prepare(ls_plat_t *p, const char *path) { (void)p; (void)path; return 0; }
int ls_plat_weights_grant(ls_plat_t *p, int32_t pid, void *handle, size_t cap, size_t *hlen) {
  (void)p; (void)pid; (void)handle; (void)cap; (void)hlen;
  errno = ENOSYS;
  return -1;
}
int ls_plat_weights_revoke(ls_plat_t *p) { (void)p; return 0; }

/* ------------------------------------------------------------------------------------------------ client */
int ls_plat_weights_map(const void *handle, size_t hlen, const void **buf, size_t *len) {
  (void)handle; (void)hlen; (void)buf; (void)len;
  errno = ENOSYS;
  return -1;
}

int ls_plat_connect(const char *run_dir, int svc) {
  char path[PATH_MAX];
  if (sock_path(path, sizeof path, run_dir, svc) != 0) return -1;
  int fd = socket(AF_UNIX, SOCK_STREAM, 0);
  if (fd < 0) return -1;
  struct sockaddr_un a;
  memset(&a, 0, sizeof a);
  a.sun_family = AF_UNIX;
  snprintf(a.sun_path, sizeof a.sun_path, "%s", path);
  if (connect(fd, (struct sockaddr *)&a, sizeof a) != 0) { int e = errno; close(fd); errno = e; return -1; }
  nosigpipe(fd);
  fcntl(fd, F_SETFD, FD_CLOEXEC);
  signal(SIGPIPE, SIG_IGN);
  return fd;
}

int ls_plat_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                 size_t *rlen, int32_t *rstatus) {
  uint8_t buf[LS_FRAME_HDR + LS_FRAME_MAX];
  if (len > LS_FRAME_MAX) { errno = EMSGSIZE; return -1; }
  put_hdr(buf, (uint32_t)len, type, subtype);
  if (len) memcpy(buf + LS_FRAME_HDR, msg, len);
  if (write_all(h, buf, LS_FRAME_HDR + len) != 0) return -1;
  uint8_t hdr[LS_FRAME_HDR];
  if (read_all(h, hdr, sizeof hdr) != 0) return -1;              /* blocks: SEND/REPLY-blocked */
  uint32_t plen; uint16_t rtype, err;
  memcpy(&plen, hdr, 4); memcpy(&rtype, hdr + 4, 2); memcpy(&err, hdr + 6, 2);
  if (rtype != LS_MSG_REPLY || plen < 4 || plen > LS_FRAME_MAX + 4u) { errno = EPROTO; return -1; }
  int32_t st;
  if (read_all(h, &st, 4) != 0) return -1;
  size_t body = plen - 4u;
  uint8_t tmp[LS_FRAME_MAX];
  if (read_all(h, tmp, body) != 0) return -1;
  size_t cp = body < rcap ? body : rcap;
  if (cp && reply) memcpy(reply, tmp, cp);
  if (rlen) *rlen = cp;
  if (rstatus) *rstatus = st;
  if (err) { errno = err; return -1; }
  return 0;
}

int ls_plat_auth(int h, const char *run_dir, const char *token_file) {
  char path[PATH_MAX], tok[64];
  if (token_file) snprintf(path, sizeof path, "%s", token_file);
  else snprintf(path, sizeof path, "%s/takeover.token", run_dir);
  int fd = open(path, O_RDONLY);
  if (fd < 0) return -1;
  int rc = read_all(fd, tok, sizeof tok);
  close(fd);
  if (rc != 0) { errno = EACCES; return -1; }
  ls_reply_t r;
  size_t rl = 0; int32_t st = -1;
  if (ls_plat_send(h, LS_MSG_AUTH, 0, tok, sizeof tok, &r, sizeof r, &rl, &st) != 0) return -1;
  return st == 0 ? 0 : -1;
}

void ls_plat_close(int h) { if (h >= 0) close(h); }

#if defined(__linux__)
/* ------------------------------------------------------------------ Linux host confinement ([HOST], not QNX secpol)
 * After ls_plat_confine the process cannot open, create, remove or execute ANY path (the takeover token, the bus
 * device, /proc/<pid>/mem, ...) and cannot create or connect sockets. File descriptors already open (the rt_core
 * socket, stdout/stderr) keep working, as with the macOS profile (which only names the token).
 * Layer 1, Landlock (Linux >= 5.13, CONFIG_SECURITY_LANDLOCK, `landlock` in the active LSM list): an allow-list
 * ruleset that handles every filesystem right the running kernel knows and grants none. ABI >= 4 also denies TCP
 * bind/connect; ABI >= 6 also scopes abstract unix sockets and signals to the domain (no kill() of rt_core or the
 * console). A Landlock domain also forbids ptrace of processes outside it.
 * Layer 2, seccomp-bpf, always: EACCES for every path-taking open/create/exec/modify syscall (so the filesystem stays
 * closed even where Landlock is missing), EPERM for socket/connect/bind/listen, io_uring_* (would bypass both
 * filters), ptrace, process_vm_readv/writev; a foreign syscall ABI (and x32 on x86_64) kills the process.
 * Landlock unavailable (e.g. Docker Desktop's LinuxKit kernel has no CONFIG_SECURITY_LANDLOCK): reported on stderr,
 * layer 2 still closes the filesystem; LS_CONFINE_REQUIRE_LANDLOCK=1 makes it fail closed instead. seccomp
 * unavailable: ls_plat_confine fails (fail closed) and the policy exits.
 * The UAPI constants are defined here (stable kernel ABI) so the build does not depend on the libc's kernel headers. */
#ifndef __NR_landlock_create_ruleset
#define __NR_landlock_create_ruleset 444
#endif
#ifndef __NR_landlock_add_rule
#define __NR_landlock_add_rule 445
#endif
#ifndef __NR_landlock_restrict_self
#define __NR_landlock_restrict_self 446
#endif
#define LS_LL_CREATE_RULESET_VERSION (1u << 0)
#define LS_LL_RULE_PATH_BENEATH 1
#define LS_LL_FS_EXECUTE (1ull << 0)
#define LS_LL_FS_WRITE_FILE (1ull << 1)
#define LS_LL_FS_READ_FILE (1ull << 2)
#define LS_LL_FS_READ_DIR (1ull << 3)
#define LS_LL_FS_MAKE_DIR (1ull << 7)
#define LS_LL_FS_MAKE_REG (1ull << 8)
#define LS_LL_FS_ABI1 ((1ull << 13) - 1)   /* EXECUTE .. MAKE_SYM */
#define LS_LL_FS_REFER (1ull << 13)        /* ABI 2 */
#define LS_LL_FS_TRUNCATE (1ull << 14)     /* ABI 3 */
#define LS_LL_FS_IOCTL_DEV (1ull << 15)    /* ABI 5 */
#define LS_LL_NET_BIND_TCP (1ull << 0)     /* ABI 4 */
#define LS_LL_NET_CONNECT_TCP (1ull << 1)  /* ABI 4 */
#define LS_LL_SCOPE_ABSTRACT_UNIX (1ull << 0) /* ABI 6 */
#define LS_LL_SCOPE_SIGNAL (1ull << 1)     /* ABI 6 */

struct ls_ll_ruleset_attr { uint64_t handled_access_fs, handled_access_net, scoped; };
struct ls_ll_path_beneath { uint64_t allowed_access; int32_t parent_fd; } __attribute__((packed));

/* Landlock ABI version of the running kernel; < 1 (errno set) if unavailable. */
static int ll_abi(void) {
  return (int)syscall(__NR_landlock_create_ruleset, NULL, (size_t)0, LS_LL_CREATE_RULESET_VERSION);
}

#if defined(LS_COVERAGE)
/* Coverage builds only (`make coverage` passes -DLS_COVERAGE): the profile runtime must still write its .gcda files
 * beneath the coverage build dir at exit. Allow file read/write/create beneath the directory that holds this
 * executable's obj/ tree, nothing else. Never compiled into normal builds. */
static void ll_allow_coverage_dir(int rfd, uint64_t handled) {
  char exe[PATH_MAX];
  ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
  if (n <= 0) return;
  exe[n] = '\0';
  for (int up = 0; up < 3; up++) {
    char *sl = strrchr(exe, '/');
    if (!sl || sl == exe) return;
    *sl = '\0';
    char probe[PATH_MAX + 8];
    snprintf(probe, sizeof probe, "%s/obj", exe);
    if (access(probe, F_OK) == 0) {
      struct ls_ll_path_beneath pb;
      pb.allowed_access = handled & (LS_LL_FS_READ_FILE | LS_LL_FS_WRITE_FILE | LS_LL_FS_READ_DIR |
                                     LS_LL_FS_MAKE_REG | LS_LL_FS_MAKE_DIR | LS_LL_FS_TRUNCATE);
      pb.parent_fd = open(exe, O_PATH | O_CLOEXEC);
      if (pb.parent_fd < 0) return;
      (void)syscall(__NR_landlock_add_rule, rfd, LS_LL_RULE_PATH_BENEATH, &pb, 0u);
      close(pb.parent_fd);
      return;
    }
  }
}
#endif

/* 0 = Landlock domain active, 1 = Landlock unavailable on this kernel (tolerated: layer 2 closes the filesystem),
 * -1 = error or unavailable with LS_CONFINE_REQUIRE_LANDLOCK=1 (fail closed). */
static int confine_landlock(void) {
  int abi = ll_abi();
  if (abi < 1) {
    int e = errno;
    const char *req = getenv("LS_CONFINE_REQUIRE_LANDLOCK");
    int required = req && req[0] == '1';
    fprintf(stderr, "ls_plat_confine: [HOST] Landlock unavailable (%s; needs Linux >= 5.13 with "
                    "CONFIG_SECURITY_LANDLOCK and landlock in the LSM list): %s\n", strerror(e),
            required ? "LS_CONFINE_REQUIRE_LANDLOCK=1, refusing to run (fail closed)"
                     : "filesystem closed by the seccomp layer only (every open/create/exec syscall denied)");
    if (required) { errno = (e == ENOSYS || e == EOPNOTSUPP) ? e : EOPNOTSUPP; return -1; }
    return 1;
  }
  struct ls_ll_ruleset_attr ra;
  memset(&ra, 0, sizeof ra);
  size_t sz = sizeof ra.handled_access_fs;
  ra.handled_access_fs = LS_LL_FS_ABI1;
  if (abi >= 2) ra.handled_access_fs |= LS_LL_FS_REFER;
  if (abi >= 3) ra.handled_access_fs |= LS_LL_FS_TRUNCATE;
  if (abi >= 5) ra.handled_access_fs |= LS_LL_FS_IOCTL_DEV;
  if (abi >= 4) { ra.handled_access_net = LS_LL_NET_BIND_TCP | LS_LL_NET_CONNECT_TCP; sz = 2 * sizeof(uint64_t); }
  if (abi >= 6) { ra.scoped = LS_LL_SCOPE_ABSTRACT_UNIX | LS_LL_SCOPE_SIGNAL; sz = sizeof ra; }
  int rfd = (int)syscall(__NR_landlock_create_ruleset, &ra, sz, 0u);
  if (rfd < 0) {
    int e = errno;
    fprintf(stderr, "ls_plat_confine: landlock_create_ruleset (ABI %d): %s\n", abi, strerror(e));
    errno = e;
    return -1;
  }
#if defined(LS_COVERAGE)
  ll_allow_coverage_dir(rfd, ra.handled_access_fs);
#endif
  if (syscall(__NR_landlock_restrict_self, rfd, 0u) != 0) {
    int e = errno;
    close(rfd);
    fprintf(stderr, "ls_plat_confine: landlock_restrict_self: %s\n", strerror(e));
    errno = e;
    return -1;
  }
  close(rfd);
  return 0;
}

#if defined(__x86_64__)
#define LS_AUDIT_ARCH AUDIT_ARCH_X86_64
#elif defined(__aarch64__)
#define LS_AUDIT_ARCH AUDIT_ARCH_AARCH64
#endif

#ifdef LS_AUDIT_ARCH
#define LS_DENY(nr, e) BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (uint32_t)(nr), 0, 1), \
                       BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | ((e) & SECCOMP_RET_DATA))
/* deny_fs = 0 only in a coverage build whose Landlock domain carries the .gcda allowance (see ll_allow_coverage_dir) */
static int confine_seccomp(int deny_fs) {
  struct sock_filter f[] = {
    BPF_STMT(BPF_LD | BPF_W | BPF_ABS, (uint32_t)offsetof(struct seccomp_data, arch)),
    BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, LS_AUDIT_ARCH, 1, 0),
    BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
    BPF_STMT(BPF_LD | BPF_W | BPF_ABS, (uint32_t)offsetof(struct seccomp_data, nr)),
#if defined(__x86_64__)
    BPF_JUMP(BPF_JMP | BPF_JGE | BPF_K, 0x40000000u, 0, 1),   /* x32 ABI aliases */
    BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
#endif
    LS_DENY(__NR_socket, EPERM),
    LS_DENY(__NR_connect, EPERM),
    LS_DENY(__NR_bind, EPERM),
    LS_DENY(__NR_listen, EPERM),
    LS_DENY(__NR_io_uring_setup, EPERM),
    LS_DENY(__NR_io_uring_enter, EPERM),
    LS_DENY(__NR_io_uring_register, EPERM),
    LS_DENY(__NR_ptrace, EPERM),
    LS_DENY(__NR_process_vm_readv, EPERM),
    LS_DENY(__NR_process_vm_writev, EPERM),
    /* deny_fs == 0 skips the filesystem block below */
    BPF_JUMP(BPF_JMP | BPF_JA | BPF_K, 0, 0, 0),
    LS_DENY(__NR_openat, EACCES),
#ifdef __NR_openat2
    LS_DENY(__NR_openat2, EACCES),
#endif
#ifdef __NR_open
    LS_DENY(__NR_open, EACCES),
#endif
#ifdef __NR_creat
    LS_DENY(__NR_creat, EACCES),
#endif
    LS_DENY(__NR_open_by_handle_at, EACCES),
    LS_DENY(__NR_name_to_handle_at, EACCES),
    LS_DENY(__NR_execve, EACCES),
    LS_DENY(__NR_execveat, EACCES),
    LS_DENY(__NR_mknodat, EACCES),
    LS_DENY(__NR_mkdirat, EACCES),
    LS_DENY(__NR_unlinkat, EACCES),
    LS_DENY(__NR_renameat2, EACCES),
    LS_DENY(__NR_linkat, EACCES),
    LS_DENY(__NR_symlinkat, EACCES),
    LS_DENY(__NR_truncate, EACCES),
    LS_DENY(__NR_fchmodat, EACCES),
#ifdef __NR_fchmodat2
    LS_DENY(__NR_fchmodat2, EACCES),
#endif
    LS_DENY(__NR_fchownat, EACCES),
    LS_DENY(__NR_utimensat, EACCES),
    LS_DENY(__NR_setxattr, EACCES),
    LS_DENY(__NR_lsetxattr, EACCES),
    LS_DENY(__NR_removexattr, EACCES),
    LS_DENY(__NR_lremovexattr, EACCES),
#ifdef __NR_renameat
    LS_DENY(__NR_renameat, EACCES),
#endif
#ifdef __NR_mknod
    LS_DENY(__NR_mknod, EACCES),
    LS_DENY(__NR_mkdir, EACCES),
    LS_DENY(__NR_rmdir, EACCES),
    LS_DENY(__NR_unlink, EACCES),
    LS_DENY(__NR_rename, EACCES),
    LS_DENY(__NR_link, EACCES),
    LS_DENY(__NR_symlink, EACCES),
    LS_DENY(__NR_chmod, EACCES),
    LS_DENY(__NR_chown, EACCES),
    LS_DENY(__NR_lchown, EACCES),
#endif
#ifdef __NR_uselib
    LS_DENY(__NR_uselib, EACCES),
#endif
    BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW),
  };
  size_t n = sizeof f / sizeof f[0];
  /* patch the skip: find the BPF_JA placeholder and, if the filesystem block is not wanted, jump over it */
  for (size_t i = 0; i < n; i++) {
    if (f[i].code == (BPF_JMP | BPF_JA | BPF_K)) { f[i].k = deny_fs ? 0u : (uint32_t)(n - 2 - i); break; }
  }
  struct sock_fprog prog = {(unsigned short)n, f};
  if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog) != 0) {
    int e = errno;
    fprintf(stderr, "ls_plat_confine: seccomp: %s\n", strerror(e));
    errno = e;
    return -1;
  }
  return 0;
}
#undef LS_DENY
#endif
#endif /* __linux__ */

#if defined(LS_COVERAGE)
/* Coverage builds only: a SIGTERM (rt_core stopping its policy child, test teardown) would otherwise end the process
 * without flushing coverage counters. rt_core installs its own SIGTERM handler later and overrides this one. */
extern void __gcov_dump(void);
static void cov_on_term(int sig) { (void)sig; __gcov_dump(); _exit(128 + SIGTERM); }
__attribute__((constructor)) static void cov_install(void) { signal(SIGTERM, cov_on_term); }
#endif

int ls_plat_confine(int role, const char *run_dir) {
  (void)role;
#if defined(__APPLE__)
  /* macOS Seatbelt: deny any new network/IPC socket connection (TCP bus, takeover socket) and reading the
   * takeover token. Already-connected sockets keep working. sandbox_init is deprecated but functional. */
  char real[PATH_MAX], prof[2 * PATH_MAX];
  if (!realpath(run_dir, real)) snprintf(real, sizeof real, "%s", run_dir);
  snprintf(prof, sizeof prof,
           "(version 1)(allow default)(deny network*)(deny file-read* file-write* (literal \"%s/takeover.token\"))",
           real);
  char *err = NULL;
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
  int rc = sandbox_init(prof, 0, &err);
  if (rc != 0) { if (err) { fprintf(stderr, "sandbox_init: %s\n", err); sandbox_free_error(err); } errno = EPERM; return -1; }
#pragma clang diagnostic pop
  return 0;
#elif defined(__linux__) && defined(LS_AUDIT_ARCH)
  (void)run_dir;   /* Landlock is an allow-list with nothing allowed: the token is covered without naming it */
  if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0) return -1;
  int ll = confine_landlock();
  if (ll < 0) return -1;
#if defined(LS_COVERAGE)
  return confine_seccomp(ll != 0);   /* coverage build: Landlock (if active) carries the .gcda allowance */
#else
  return confine_seccomp(1);
#endif
#else
  (void)run_dir;
  errno = ENOSYS;
  return -1;
#endif
}
