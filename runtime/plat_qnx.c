/* QNX Neutrino 8.0 implementation of plat.h (SYS).
 *
 * STATUS: compiled with qcc (SDP 8.0, -Wall -Wextra -Werror) and run on a QNX 8.0 x86_64 guest under QEMU
 * (docs/QNX_BUILD.md; API sources in docs/research/SYS.md). Build: qnx/build.sh. Guarded by __QNXNTO__.
 *
 * Plat event log (QNX only): /dev/shmem/lockstep_plat_events.jsonl (override: $LS_PLAT_EVENTS) gets one JSON line
 * per security/death-relevant platform event — open/deny of the cmd/takeover/ghost paths (with the ability and
 * class results), close_ocb, process-death pulses for tracked clients, waitid reaps, io_unblock requests,
 * MsgError replies. Lines carry a sequence number only (ordering), never a time.
 * Trace markers: ls_plat_send() inserts user string events (TraceEvent _NTO_TRACE_INSERTUSRSTREVENT) around HELP
 * and takeover ops so a tracelogger ring can be turned into an event-ORDER lane (qnx/trace_order.py).
 *
 * Threads:
 *   control thread (caller of ls_plat_wait; SCHED_FIFO, priority LS_QNX_CTL_PRIO >= 64) blocks in MsgReceivePulse()
 *     on a PRIVATE channel created with ChannelCreatePulsePool(); it receives: timer pulses (tick deadline),
 *     "event queued" pulses from the resmgr thread, and process-death pulses (procmgr_event_notify_add).
 *   resmgr thread (lower priority) runs the resource manager for /dev/lockstep/{cmd,takeover,status,ghost,log}
 *     on a public channel created with _NTO_CHF_FIXED_PRIORITY|_NTO_CHF_UNBLOCK|_NTO_CHF_DISCONNECT. Every
 *     _IO_MSG becomes an event with its rcvid and the handler returns _RESMGR_NOREPLY: the control thread replies
 *     with MsgReply() whenever the gate decides — immediately, or much later for a held HELP.
 */
#ifdef __QNXNTO__

#ifndef _QNX_SOURCE
#define _QNX_SOURCE
#endif
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/procmgr.h>
#include <sys/stat.h>
#include <sys/trace.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

struct ls_attr;
struct ls_ocb;
#define IOFUNC_ATTR_T struct ls_attr
#define IOFUNC_OCB_T struct ls_ocb
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/resmgr.h>
#include <secpol/secpol.h>

#include "plat.h"

extern char **environ;

#define LS_IOMGR (_IOMGR_PRIVATE_BASE + 0x4C)     /* 'L'; range _IOMGR_PRIVATE_BASE.._IOMGR_PRIVATE_MAX */
#define LS_QNX_CTL_PRIO 64                        /* control loop priority band (needs PROCMGR_AID_PRIORITY) */
#define LS_QNX_RM_PRIO 30                         /* resource manager thread */
#define LS_POLICY_UID 1100                        /* dedicated non-root credentials of the spawned policy */
#define LS_POLICY_GID 1100
#define PULSE_TIMER (_PULSE_CODE_MINAVAIL + 1)
#define PULSE_EVENT (_PULSE_CODE_MINAVAIL + 2)
#define PULSE_DEATH (_PULSE_CODE_MINAVAIL + 3)
#define QCAP 64
#define LS_TRACE_EV 0x2A                          /* user trace event code (_NTO_TRACE_USERFIRST.._USERLAST) */
#define NTRACK 32                                 /* client pids tracked for death-pulse attribution */

typedef struct { uint16_t type, subtype; uint32_t len; } ls_qhdr_t;     /* follows struct _io_msg */
typedef struct { shm_handle_t h; uint64_t len; } ls_wh_t;              /* weights handle message */

struct ls_attr { iofunc_attr_t hdr; int svc; };
struct ls_ocb { iofunc_ocb_t hdr; uint32_t client; int32_t pid; uint8_t permitted; };

static const char *const SVC_NAMES[LS_SVC_COUNT] = {"cmd", "takeover", "status", "ghost", "log"};
const char *ls_svc_name(int svc) { return (svc >= 0 && svc < LS_SVC_COUNT) ? SVC_NAMES[svc] : "?"; }
const char *ls_plat_name(void) { return "qnx"; }
const char *ls_plat_default_run_dir(void) {
  const char *e = getenv("LS_RUN_DIR");
  return (e && *e) ? e : "/dev/lockstep";
}
uint64_t ls_plat_now_ms(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

struct ls_plat {
  char run_dir[128];
  int ctl_chid, ctl_coid;
  timer_t timer;
  int death_handle;
  dispatch_t *dpp;
  struct ls_attr attr[LS_SVC_COUNT];
  pthread_t rm_thread;
  pthread_mutex_t mu;
  ls_pev_t q[QCAP];
  int qhead, qn;
  uint32_t next_client;
  char status[8192];
  size_t status_len;
  int takeover_able;                    /* custom ability id for lockstep/takeover */
  secpol_permission_t *perm_takeover;   /* class lockstep { takeover } */
  secpol_permission_t *perm_svc[LS_SVC_COUNT];   /* per-path permission, NULL = open to all */
  uint32_t self_type;
  int wfd; uint64_t wlen;               /* sealed weights object */
};

static ls_plat_t *g_p;                  /* resmgr callbacks reach the instance through this */

/* ------------------------------------------------------------------------------------- plat event log */
static FILE *g_note;
static unsigned g_note_n;
static pthread_mutex_t g_note_mu = PTHREAD_MUTEX_INITIALIZER;
static int32_t g_track[NTRACK];         /* pids that opened cmd/takeover/ghost */

static void pnote(const char *fmt, ...) {
  if (!g_note) return;
  va_list ap;
  va_start(ap, fmt);
  pthread_mutex_lock(&g_note_mu);
  fprintf(g_note, "{\"n\":%u,", ++g_note_n);
  vfprintf(g_note, fmt, ap);
  fputs("}\n", g_note);
  fflush(g_note);
  pthread_mutex_unlock(&g_note_mu);
  va_end(ap);
}
static void track_pid(int32_t pid) {
  pthread_mutex_lock(&g_note_mu);
  int free_i = -1;
  for (int i = 0; i < NTRACK; i++) {
    if (g_track[i] == pid) { free_i = -2; break; }
    if (g_track[i] == 0 && free_i == -1) free_i = i;
  }
  if (free_i >= 0) g_track[free_i] = pid;
  pthread_mutex_unlock(&g_note_mu);
}
static int untrack_pid(int32_t pid) {
  int hit = 0;
  pthread_mutex_lock(&g_note_mu);
  for (int i = 0; i < NTRACK; i++)
    if (g_track[i] == pid) { g_track[i] = 0; hit = 1; }
  pthread_mutex_unlock(&g_note_mu);
  return hit;
}
static int noted_svc(int svc) { return svc == LS_SVC_CMD || svc == LS_SVC_TAKEOVER || svc == LS_SVC_GHOST; }
static void trace_mark(const char *what) { (void)TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, LS_TRACE_EV, what); }
static resmgr_connect_funcs_t connect_funcs;
static resmgr_io_funcs_t io_funcs;

static void enqueue(ls_plat_t *p, const ls_pev_t *e) {
  pthread_mutex_lock(&p->mu);
  if (p->qn < QCAP) { p->q[(p->qhead + p->qn) % QCAP] = *e; p->qn++; }
  pthread_mutex_unlock(&p->mu);
  MsgSendPulse(p->ctl_coid, LS_QNX_CTL_PRIO, PULSE_EVENT, 0);   /* wake the control thread */
}
static int dequeue(ls_plat_t *p, ls_pev_t *e) {
  int got = 0;
  pthread_mutex_lock(&p->mu);
  if (p->qn > 0) { *e = p->q[p->qhead]; p->qhead = (p->qhead + 1) % QCAP; p->qn--; got = 1; }
  pthread_mutex_unlock(&p->mu);
  return got;
}

/* ------------------------------------------------------------------------------------- resmgr handlers */
static int ls_open(resmgr_context_t *ctp, io_open_t *msg, struct ls_attr *attr, void *extra) {
  int st = iofunc_open(ctp, msg, &attr->hdr, NULL, NULL);
  if (st != EOK) return st;
  /* QNX-EVIDENCE:F06 per-path custom-class check: cmd needs lockstep{act}, ghost lockstep{replay}, takeover
   * lockstep{takeover}; a type without it gets EPERM at open (e.g. ghost_t on the cmd/arm path) */
  if (g_p->perm_svc[attr->svc] && secpol_check_permission(&ctp->info, g_p->self_type, g_p->perm_svc[attr->svc]) != 0) {
    pnote("\"path\":\"open_denied\",\"svc\":\"%s\",\"pid\":%d,\"check\":\"class\"", ls_svc_name(attr->svc), (int)ctp->info.pid);
    return EPERM;
  }
  struct ls_ocb *ocb = calloc(1, sizeof *ocb);
  if (!ocb) return ENOMEM;
  ocb->pid = ctp->info.pid;
  if (attr->svc == LS_SVC_TAKEOVER) {
    /* QNX-EVIDENCE:F07 custom ability lockstep/takeover checked on the client (ConnectClientInfoAble) */
    struct _client_able able = {.ability = (unsigned)g_p->takeover_able, .flags = 0, .range_lo = 0, .range_hi = 0};
    int has_able = g_p->takeover_able >= 0 &&
                   ConnectClientInfoAble(ctp->info.scoid, NULL, 0, &able, 1) == EOK && able.flags != 0;
    /* QNX-EVIDENCE:F06 secpol custom class lockstep{takeover}: allow console_t rtcore_t:lockstep takeover */
    int has_class = 1;
    if (g_p->perm_takeover) has_class = secpol_check_permission(&ctp->info, g_p->self_type, g_p->perm_takeover) == 0;
    ocb->permitted = (uint8_t)(has_able && has_class);
    pnote("\"path\":\"open\",\"svc\":\"takeover\",\"pid\":%d,\"ability\":%d,\"class\":%d,\"permitted\":%d",
          (int)ocb->pid, has_able, has_class, (int)ocb->permitted);
  } else if (noted_svc(attr->svc)) {
    pnote("\"path\":\"open\",\"svc\":\"%s\",\"pid\":%d", ls_svc_name(attr->svc), (int)ocb->pid);
  }
  if (noted_svc(attr->svc)) track_pid(ocb->pid);
  st = iofunc_ocb_attach(ctp, msg, &ocb->hdr, &attr->hdr, &io_funcs);
  if (st != EOK) { free(ocb); return st; }
  ocb->client = __atomic_add_fetch(&g_p->next_client, 1, __ATOMIC_RELAXED);
  ls_pev_t e;
  memset(&e, 0, offsetof(ls_pev_t, data));
  e.kind = LS_PEV_CONNECT; e.svc = attr->svc; e.client = ocb->client; e.pid = ocb->pid; e.permitted = ocb->permitted;
  enqueue(g_p, &e);
  (void)extra;
  return EOK;
}

static int ls_close_ocb(resmgr_context_t *ctp, void *reserved, struct ls_ocb *ocb) {
  /* QNX-EVIDENCE:F04 last close of the client's OCB (explicit close, process death, _PULSE_CODE_DISCONNECT) */
  ls_pev_t e;
  memset(&e, 0, offsetof(ls_pev_t, data));
  e.kind = LS_PEV_DISCONNECT; e.svc = ocb->hdr.attr->svc; e.client = ocb->client; e.pid = ocb->pid;
  if (noted_svc(e.svc)) pnote("\"path\":\"close_ocb\",\"svc\":\"%s\",\"pid\":%d", ls_svc_name(e.svc), (int)ocb->pid);
  enqueue(g_p, &e);
  iofunc_ocb_detach(ctp, &ocb->hdr);
  free(ocb);
  (void)reserved;
  return EOK;
}

static int ls_io_msg(resmgr_context_t *ctp, io_msg_t *msg, struct ls_ocb *ocb) {
  struct { struct _io_msg hdr; ls_qhdr_t q; } h;
  if (resmgr_msgget(ctp, &h, sizeof h, 0) < (ssize_t)sizeof h) return EBADMSG;
  if (h.hdr.mgrid != LS_IOMGR) return ENOSYS;
  if (h.q.len > LS_FRAME_MAX) return EMSGSIZE;
  ls_pev_t e;
  memset(&e, 0, offsetof(ls_pev_t, data));
  if (h.q.len && resmgr_msgget(ctp, e.data, h.q.len, sizeof h) < (ssize_t)h.q.len) return EBADMSG;
  e.kind = LS_PEV_MSG; e.svc = ocb->hdr.attr->svc; e.client = ocb->client; e.pid = ctp->info.pid;
  e.permitted = ocb->permitted; e.rcvid = (ls_rcvid_t)ctp->rcvid;
  e.type = h.q.type; e.subtype = h.q.subtype; e.len = h.q.len;
  enqueue(g_p, &e);
  (void)msg;
  /* QNX-EVIDENCE:F02 no reply here: the control thread MsgReply()s later (immediately, or when HELP is resolved) */
  return _RESMGR_NOREPLY;
}

static int ls_unblock(resmgr_context_t *ctp, io_pulse_t *msg, struct ls_ocb *ocb) {
  /* QNX-EVIDENCE:F03 io_unblock (channel has _NTO_CHF_UNBLOCK): a REPLY-blocked client got a signal/timeout.
   * The control thread decides: defer while a human is in control, otherwise MsgError(EINTR). */
  struct _msg_info info;
  if (MsgInfo(ctp->rcvid, &info) == -1 || !(info.flags & _NTO_MI_UNBLOCK_REQ)) return _RESMGR_NOREPLY;
  ls_pev_t e;
  memset(&e, 0, offsetof(ls_pev_t, data));
  e.kind = LS_PEV_UNBLOCK; e.svc = ocb->hdr.attr->svc; e.client = ocb->client; e.rcvid = (ls_rcvid_t)ctp->rcvid;
  pnote("\"path\":\"io_unblock\",\"svc\":\"%s\",\"pid\":%d", ls_svc_name(e.svc), (int)info.pid);
  enqueue(g_p, &e);
  (void)msg;
  return _RESMGR_NOREPLY;
}

static int ls_read(resmgr_context_t *ctp, io_read_t *msg, struct ls_ocb *ocb) {
  int st = iofunc_read_verify(ctp, msg, &ocb->hdr, NULL);
  if (st != EOK) return st;
  if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
  if (ocb->hdr.attr->svc != LS_SVC_STATUS && ocb->hdr.attr->svc != LS_SVC_LOG) return EBADF;
  char buf[8192];
  pthread_mutex_lock(&g_p->mu);
  size_t len = g_p->status_len;
  memcpy(buf, g_p->status, len);
  pthread_mutex_unlock(&g_p->mu);
  size_t off = (size_t)ocb->hdr.offset;
  size_t n = off < len ? len - off : 0;
  if (n > (size_t)_IO_READ_GET_NBYTES(msg)) n = (size_t)_IO_READ_GET_NBYTES(msg);
  ocb->hdr.offset += n;
  ocb->hdr.attr->hdr.flags |= IOFUNC_ATTR_ATIME;
  MsgReply(ctp->rcvid, (long)n, buf + off, n);
  return _RESMGR_NOREPLY;
}

static void *rm_main(void *arg) {
  ls_plat_t *p = arg;
  struct sched_param sp = {.sched_priority = LS_QNX_RM_PRIO};
  pthread_setschedparam(pthread_self(), SCHED_RR, &sp);
  resmgr_context_t *ctp = resmgr_context_alloc(p->dpp);
  for (;;) {
    ctp = resmgr_block(ctp);
    if (!ctp) break;
    resmgr_handler(ctp);
  }
  return NULL;
}

/* ----------------------------------------------------------------------------------------------- server */
int ls_plat_server_init(ls_plat_t **out, const char *run_dir) {
  ls_plat_t *p = calloc(1, sizeof *p);
  if (!p) return -1;
  g_p = p;
  snprintf(p->run_dir, sizeof p->run_dir, "%s", run_dir);
  pthread_mutex_init(&p->mu, NULL);
  p->wfd = -1;
  const char *np = getenv("LS_PLAT_EVENTS");
  g_note = fopen((np && *np) ? np : "/dev/shmem/lockstep_plat_events.jsonl", "w");   /* best effort */

  /* control loop priority band */
  struct sched_param sp = {.sched_priority = LS_QNX_CTL_PRIO};
  pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);   /* QNX-EVIDENCE:F10 control loop in the >= 64 band */

  /* QNX-EVIDENCE:F10 private control channel with a pre-allocated pulse pool (no pulse allocation in the loop) */
  struct nto_channel_config cfg;
  memset(&cfg, 0, sizeof cfg);
  cfg.num_pulses = 64;
  p->ctl_chid = ChannelCreatePulsePool(_NTO_CHF_PRIVATE, &cfg);
  if (p->ctl_chid == -1) return -1;
  p->ctl_coid = ConnectAttach(0, 0, p->ctl_chid, _NTO_SIDE_CHANNEL, 0);
  if (p->ctl_coid == -1) return -1;

  struct sigevent tev;
  SIGEV_PULSE_INIT(&tev, p->ctl_coid, LS_QNX_CTL_PRIO, PULSE_TIMER, 0);
  if (timer_create(CLOCK_MONOTONIC, &tev, &p->timer) == -1) return -1;

  /* QNX-EVIDENCE:F04 process-death notification (pid delivered in the pulse value; event must be registered) */
  struct sigevent dev;
  /* Fixed priority, not SIGEV_PULSE_PRIO_INHERIT: the death event fires for EVERY process exit in the system and is
   * sent by procnto at a low priority; receiving it with PRIO_INHERIT dropped the control thread to that priority
   * (pidin on the QNX-2 secure lane: rt_core control thread "10f" right after a shell pipeline exited) until the
   * next timer pulse. Found on target; the control thread now stays in its band for every pulse it receives. */
  SIGEV_PULSE_INIT(&dev, p->ctl_coid, LS_QNX_CTL_PRIO, PULSE_DEATH, 0);
  SIGEV_MAKE_UPDATEABLE(&dev);
  if (MsgRegisterEvent(&dev, SYSMGR_COID) == -1) return -1;
  p->death_handle = procmgr_event_notify_add(PROCMGR_EVENT_PROCESS_DEATH, &dev);

  /* QNX-EVIDENCE:F07 custom ability lockstep/takeover with NO default domain: nobody (root included) holds it
   * unless the security policy grants it (`allow console_t self:ability { lockstep/takeover };`). The first
   * version passed PROCMGR_ADN_ROOT|PROCMGR_ADN_NONROOT, which per the procmgr_ability_create() page makes the
   * ability a DEFAULT for every process — found on the open image (every opener had it). It must still be
   * CREATED by a process (a policy `ability` declaration alone left it "uncreated": a lookup-only variant
   * returned an id but secpolgenerate reported "failed to use uncreated ability" and nobody held it). */
  int created = 1;
  p->takeover_able = procmgr_ability_create("lockstep/takeover", 0);
  if (p->takeover_able < 0) { created = 0; p->takeover_able = procmgr_ability_lookup("lockstep/takeover"); }
  pnote("\"path\":\"ability_create\",\"name\":\"lockstep/takeover\",\"ok\":%d,\"created\":%d,"
        "\"default_domains\":\"none\"", p->takeover_able >= 0, created);
  p->perm_takeover = secpol_get_permission(NULL, "lockstep", "takeover", 0);   /* NULL if no policy loaded */
  p->perm_svc[LS_SVC_CMD] = secpol_get_permission(NULL, "lockstep", "act", 0);
  p->perm_svc[LS_SVC_GHOST] = secpol_get_permission(NULL, "lockstep", "replay", 0);
  p->perm_svc[LS_SVC_TAKEOVER] = p->perm_takeover;
  p->self_type = secpol_type_id();

  /* QNX-EVIDENCE:F10 command channel: fixed priority (no client priority inheritance), unblock + disconnect */
  int chid = ChannelCreate(_NTO_CHF_FIXED_PRIORITY | _NTO_CHF_UNBLOCK | _NTO_CHF_DISCONNECT);
  if (chid == -1) return -1;
  p->dpp = dispatch_create_channel(chid, 0);
  if (!p->dpp) return -1;
  iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect_funcs, _RESMGR_IO_NFUNCS, &io_funcs);
  connect_funcs.open = ls_open;
  io_funcs.msg = ls_io_msg;
  io_funcs.unblock = ls_unblock;
  io_funcs.close_ocb = ls_close_ocb;
  io_funcs.read = ls_read;
  io_funcs.read64 = ls_read;
  resmgr_attr_t rattr;
  memset(&rattr, 0, sizeof rattr);
  rattr.nparts_max = 2;
  rattr.msg_max_size = sizeof(struct _io_msg) + sizeof(ls_qhdr_t) + LS_FRAME_MAX;
  for (int s = 0; s < LS_SVC_COUNT; s++) {
    /* status/log are world-readable text; cmd/ghost/takeover are guarded by secpol allow_attach + channel rules */
    /* File permissions are a coarse first layer; the type rules (secpol channel connect + lockstep class) decide.
     * cmd/ghost: owner root, group LS_POLICY_GID (the uid/gid rt_core spawns its policy with), 0660;
     * takeover: root only (0600); status/log: world-readable text. */
    mode_t mode = (s == LS_SVC_STATUS || s == LS_SVC_LOG) ? (S_IFNAM | 0444)
                : (s == LS_SVC_TAKEOVER) ? (S_IFNAM | 0600) : (S_IFNAM | 0660);
    iofunc_attr_init(&p->attr[s].hdr, mode, NULL, NULL);
    p->attr[s].hdr.uid = 0;
    p->attr[s].hdr.gid = (s == LS_SVC_CMD || s == LS_SVC_GHOST) ? LS_POLICY_GID : 0;
    p->attr[s].svc = s;
    char path[192];
    snprintf(path, sizeof path, "%s/%s", run_dir, ls_svc_name(s));
    /* QNX-EVIDENCE:F13 resource manager path /dev/lockstep/<svc> */
    if (resmgr_attach(p->dpp, &rattr, path, _FTYPE_ANY, 0, &connect_funcs, &io_funcs, &p->attr[s]) == -1) return -1;
  }
  if (pthread_create(&p->rm_thread, NULL, rm_main, p) != 0) return -1;
  *out = p;
  return 0;
}

static void reap(ls_plat_t *p) {
  for (;;) {
    siginfo_t si;
    memset(&si, 0, sizeof si);
    if (waitid(P_ALL, 0, &si, WEXITED | WNOHANG) != 0 || si.si_pid == 0) break;   /* third death path */
    ls_pev_t e;
    memset(&e, 0, offsetof(ls_pev_t, data));
    e.kind = LS_PEV_CHILD_EXIT; e.pid = si.si_pid; e.exit_status = si.si_status;
    pnote("\"path\":\"waitid\",\"pid\":%d,\"code\":%d,\"status\":%d", (int)si.si_pid, si.si_code, si.si_status);
    pthread_mutex_lock(&p->mu);
    if (p->qn < QCAP) { p->q[(p->qhead + p->qn) % QCAP] = e; p->qn++; }
    pthread_mutex_unlock(&p->mu);
  }
}

int ls_plat_wait(ls_plat_t *p, ls_pev_t *ev, uint64_t deadline_ms) {
  for (;;) {
    if (dequeue(p, ev)) return 1;
    uint64_t now = ls_plat_now_ms();
    if (now >= deadline_ms) return 0;
    struct itimerspec its;
    memset(&its, 0, sizeof its);
    its.it_value.tv_sec = (time_t)(deadline_ms / 1000u);
    its.it_value.tv_nsec = (long)(deadline_ms % 1000u) * 1000000L;
    timer_settime(p->timer, TIMER_ABSTIME, &its, NULL);
    struct _pulse pulse;
    if (MsgReceivePulse(p->ctl_chid, &pulse, sizeof pulse, NULL) == -1) {
      if (errno == EINTR) continue;
      return -1;
    }
    if (pulse.code == PULSE_DEATH) {
      /* a process died: if it is our child, reap it (waitid); clients are also seen through close_ocb.
       * The event is updateable, so the kernel put the dead pid in the pulse value. */
      int32_t dpid = (int32_t)pulse.value.sival_int;
      if (untrack_pid(dpid)) pnote("\"path\":\"procmgr_death\",\"pid\":%d", (int)dpid);
      reap(p);
    }
    /* PULSE_TIMER / PULSE_EVENT: loop re-checks queue and deadline */
  }
}

int ls_plat_reply(ls_plat_t *p, ls_rcvid_t rcvid, int32_t status, const void *data, size_t len) {
  (void)p;
  /* The application status travels in the reply header, NOT as the MsgReply status: a negative MsgReply status
   * would make the client's MsgSend() return -1 (= kernel error). Header: u32 payload length, i32 status. */
  struct { uint32_t len; int32_t status; } h = {(uint32_t)len, status};
  iov_t iov[2];
  SETIOV(&iov[0], &h, sizeof h);
  SETIOV(&iov[1], (void *)(uintptr_t)data, len);
  if (MsgReplyv((rcvid_t)rcvid, 0, iov, 2) == -1) return -1;   /* ESRCH: client died while held */
  return 0;
}

int ls_plat_reply_err(ls_plat_t *p, ls_rcvid_t rcvid, int err) {
  (void)p;
  pnote("\"path\":\"msg_error\",\"errno\":\"%s\"", err == EINTR ? "EINTR" : err == EPERM ? "EPERM" : "other");
  return MsgError((rcvid_t)rcvid, err) == -1 ? -1 : 0;
}

void ls_plat_set_status_text(ls_plat_t *p, const char *text, size_t len) {
  pthread_mutex_lock(&p->mu);
  if (len >= sizeof p->status) len = sizeof p->status - 1;
  memcpy(p->status, text, len);
  p->status[len] = '\0';
  p->status_len = len;
  pthread_mutex_unlock(&p->mu);
}

int ls_plat_spawn(ls_plat_t *p, int role, char *const argv[], pid_t *pid) {
  (void)p;
  posix_spawnattr_t attr;
  posix_spawnattr_init(&attr);
  const char *type = (role == LS_ROLE_GHOST) ? "ghost_t" : "policy_t";
  const char *derived = (role == LS_ROLE_GHOST) ? "ghost" : "policy";
  /* QNX-EVIDENCE:F08 child gets its secpol type at spawn (no transition window). Preferred: the derived type
   * (`derive_type rtcore_t policy policy_t;`), so the policy file decides; fallback: the literal type name.
   * Both are no-ops when no policy is loaded. */
  if (secpol_posix_spawnattr_settypeid(NULL, &attr, derived, 0) != 0)
    secpol_posix_spawnattr_settypeid(NULL, &attr, type, SECPOL_TYPE_NAME);
  uint32_t xf = 0;
  posix_spawnattr_getxflags(&attr, &xf);
  /* QNX-EVIDENCE:F08 POSIX_SPAWN_HOLD: child is created stopped until abilities are locked */
  xf |= POSIX_SPAWN_HOLD | POSIX_SPAWN_SETCRED | POSIX_SPAWN_SETSCHEDULER | POSIX_SPAWN_SETSCHEDPARAM;
  posix_spawnattr_setxflags(&attr, xf);
  posix_spawnattr_setcred(&attr, LS_POLICY_UID, LS_POLICY_GID);   /* dedicated non-root uid/gid for the policy (see qnx/README) */
  /* QNX-EVIDENCE:F10 policy scheduled SCHED_SPORADIC: bounded CPU budget per period, below the control band */
  struct sched_param sp;
  memset(&sp, 0, sizeof sp);
  sp.sched_priority = 20;
  sp.sched_ss_low_priority = 8;
  sp.sched_ss_max_repl = 4;
  sp.sched_ss_repl_period.tv_nsec = 50 * 1000000L;
  sp.sched_ss_init_budget.tv_nsec = 20 * 1000000L;
  posix_spawnattr_setschedpolicy(&attr, SCHED_SPORADIC);
  posix_spawnattr_setschedparam(&attr, &sp);
  int rc = posix_spawn(pid, argv[0], NULL, &attr, argv, environ);
  posix_spawnattr_destroy(&attr);
  if (rc != 0) { pnote("\"path\":\"spawn_failed\",\"errno\":%d", rc); errno = rc; return -1; }
  pnote("\"path\":\"spawn\",\"pid\":%d,\"role\":\"%s\",\"held\":1", (int)*pid, derived);
  track_pid(*pid);
  /* QNX-EVIDENCE:F07 deny + lock abilities of the held child (PROT_EXEC / MAP_FIXED stay as default) */
  const unsigned D = PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY | PROCMGR_AOP_LOCK;
  if (procmgr_ability(*pid, D | PROCMGR_AID_SPAWN, D | PROCMGR_AID_FORK, D | PROCMGR_AID_SETUID,
                      D | PROCMGR_AID_SETGID, D | PROCMGR_AID_PRIORITY, D | PROCMGR_AID_PUBLIC_CHANNEL,
                      D | PROCMGR_AID_PATHSPACE, D | PROCMGR_AID_ABLE_CREATE, D | PROCMGR_AID_SETTYPEID,
                      D | PROCMGR_AID_MAC_POLICY, D | PROCMGR_AID_SPAWN_SETUID, D | PROCMGR_AID_SPAWN_SETGID,
                      D | PROCMGR_AID_WAIT, PROCMGR_AID_EOL) != EOK) {
    kill(*pid, SIGKILL);
    return -1;
  }
  kill(*pid, SIGCONT);   /* release the held child */
  pnote("\"path\":\"spawn_released\",\"pid\":%d,\"abilities_locked\":1", (int)*pid);
  return 0;
}

int ls_plat_weights_prepare(ls_plat_t *p, const char *path) {
  int fd = open(path, O_RDONLY);
  if (fd < 0) return -1;
  struct stat st;
  if (fstat(fd, &st) != 0) { close(fd); return -1; }
  p->wlen = (uint64_t)st.st_size;
  p->wfd = shm_open(SHM_ANON, O_RDWR | O_CREAT, 0600);
  if (p->wfd < 0) { close(fd); return -1; }
  if (shm_ctl(p->wfd, SHMCTL_ANON | SHMCTL_REVOCABLE, 0, p->wlen) == -1) { close(fd); return -1; }
  void *m = mmap(NULL, p->wlen, PROT_READ | PROT_WRITE, MAP_SHARED, p->wfd, 0);
  if (m == MAP_FAILED) { close(fd); return -1; }
  ssize_t n = read(fd, m, p->wlen);
  munmap(m, p->wlen);
  close(fd);
  if (n != (ssize_t)p->wlen) return -1;
  /* QNX-EVIDENCE:F09 seal: size/layout of the weights object can no longer change */
  if (shm_ctl(p->wfd, SHMCTL_SEAL, 0, 0) == -1) return -1;
  return 0;
}

int ls_plat_weights_grant(ls_plat_t *p, int32_t pid, void *handle, size_t cap, size_t *hlen) {
  if (p->wfd < 0 || cap < sizeof(ls_wh_t)) { errno = ENOSYS; return -1; }
  ls_wh_t w;
  /* QNX-EVIDENCE:F09 single-use, pid-bound, read-only handle */
  if (shm_create_handle(p->wfd, pid, O_RDONLY, &w.h, 0) == -1) return -1;
  w.len = p->wlen;
  memcpy(handle, &w, sizeof w);
  *hlen = sizeof w;
  return 0;
}

int ls_plat_weights_revoke(ls_plat_t *p) {
  if (p->wfd < 0) return 0;
  return shm_revoke(p->wfd, -1) == -1 ? -1 : 0;   /* QNX-EVIDENCE:F15 revoke every mapping of the weights */
}

void ls_plat_server_close(ls_plat_t *p) {
  if (!p) return;
  if (p->death_handle > 0) procmgr_event_notify_delete(p->death_handle);
  /* resmgr paths disappear with the process; detach explicitly for a clean shutdown */
  free(p);
  g_p = NULL;
}

/* ----------------------------------------------------------------------------------------------- client */
int ls_plat_connect(const char *run_dir, int svc) {
  char path[192];
  snprintf(path, sizeof path, "%s/%s", run_dir, ls_svc_name(svc));
  return open(path, O_RDWR);   /* secpol decides: EPERM/EACCES for types without the channel/attach rights */
}

static int send_impl(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                     size_t *rlen, int32_t *rstatus, const uint64_t *reply_ns);

int ls_plat_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                 size_t *rlen, int32_t *rstatus) {
  return send_impl(h, type, subtype, msg, len, reply, rcap, rlen, rstatus, NULL);
}

/* QNX-only (not in plat.h; used by qnx/probe/ls_probe.c): same as ls_plat_send(), but arms a one-shot kernel
 * REPLY timeout with TimerTimeout() immediately before MsgSendv(). It must be armed here, after the trace marker:
 * TimerTimeout() is consumed by the NEXT kernel call, and TraceEvent() is a kernel call. */
int ls_plat_qnx_send_reply_timeout(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply,
                                   size_t rcap, size_t *rlen, int32_t *rstatus, uint64_t reply_ns) {
  return send_impl(h, type, subtype, msg, len, reply, rcap, rlen, rstatus, &reply_ns);
}

static int send_impl(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                     size_t *rlen, int32_t *rstatus, const uint64_t *reply_ns) {
  struct { struct _io_msg hdr; ls_qhdr_t q; } m;
  memset(&m, 0, sizeof m);
  m.hdr.type = _IO_MSG;
  m.hdr.combine_len = sizeof m.hdr;
  m.hdr.mgrid = LS_IOMGR;
  m.hdr.subtype = type;
  m.q.type = type; m.q.subtype = subtype; m.q.len = (uint32_t)len;
  iov_t siov[2], riov[2];
  struct { uint32_t len; int32_t status; } rh = {0, 0};
  SETIOV(&siov[0], &m, sizeof m);
  SETIOV(&siov[1], (void *)(uintptr_t)msg, len);
  SETIOV(&riov[0], &rh, sizeof rh);
  SETIOV(&riov[1], reply, rcap);
  /* QNX-EVIDENCE:F12 user trace events mark HELP / takeover ops for the kernel-trace event-order lane */
  const char *mark = NULL;
  if (type == LS_MSG_HELP) mark = "ls:help_send";
  else if (type == LS_MSG_TAKEOVER && msg && len >= sizeof(uint32_t)) {
    uint32_t op;
    memcpy(&op, msg, sizeof op);
    mark = op == LS_OP_TAKE ? "ls:takeover_take" : op == LS_OP_RESOLVE ? "ls:takeover_resolve"
         : op == LS_OP_RELEASE ? "ls:takeover_release" : op == LS_OP_QUARANTINE ? "ls:takeover_quarantine" : "ls:takeover_cmd";
  }
  if (mark) trace_mark(mark);
  if (reply_ns) TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_REPLY, NULL, reply_ns, NULL);   /* nothing in between */
  long st = MsgSendv(h, siov, 2, riov, 2);    /* SEND- then REPLY-blocked until rt_core replies */
  if (type == LS_MSG_HELP) trace_mark(st == -1 ? "ls:help_error" : "ls:help_replied");
  if (st == -1) return -1;                    /* kernel/server error (MsgError), errno set */
  if (rstatus) *rstatus = rh.status;
  if (rlen) *rlen = rh.len < rcap ? rh.len : rcap;
  return 0;
}

int ls_plat_auth(int h, const char *run_dir, const char *token_file) {
  (void)h; (void)run_dir; (void)token_file;
  return 0;   /* permission is the client's secpol type + ability, checked by rt_core at open */
}

void ls_plat_close(int h) { if (h >= 0) close(h); }

int ls_plat_weights_map(const void *handle, size_t hlen, const void **buf, size_t *len) {
  if (hlen < sizeof(ls_wh_t)) { errno = EINVAL; return -1; }
  ls_wh_t w;
  memcpy(&w, handle, sizeof w);
  int fd = shm_open_handle(w.h, O_RDONLY);
  if (fd < 0) return -1;
  void *m = mmap(NULL, w.len, PROT_READ, MAP_SHARED, fd, 0);
  close(fd);
  if (m == MAP_FAILED) return -1;
  *buf = m;
  *len = (size_t)w.len;
  return 0;
}

int ls_plat_confine(int role, const char *run_dir) {
  (void)role; (void)run_dir;
  /* QNX-EVIDENCE:F11 after connecting, the policy drops the abilities it would need to reach anything else
   * (secpol on the secure image additionally gives policy_t no socket()/no arm path: EPERM) */
  const unsigned D = PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY | PROCMGR_AOP_LOCK;
  if (procmgr_ability(0, D | PROCMGR_AID_SPAWN, D | PROCMGR_AID_FORK, D | PROCMGR_AID_CHANNEL_CONNECT,
                      D | PROCMGR_AID_CONNECTION, D | PROCMGR_AID_PUBLIC_CHANNEL, D | PROCMGR_AID_PATHSPACE,
                      PROCMGR_AID_EOL) != EOK)
    return -1;
  return 0;
}

#else
/* Host builds use plat_posix.c; this translation unit is intentionally empty there. */
typedef int ls_plat_qnx_not_built_on_host;
#endif /* __QNXNTO__ */
