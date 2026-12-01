/* ls_probe — QNX-only target probe for the Lockstep secure-image lane (QNX-SEC). Not part of the product: it is
 * run on the QNX guest under a chosen secpol type (`on -T <type> /proc/boot/ls_probe ...`) to show what that
 * type may or may not do. It never calls ls_plat_confine(), so a denial it reports comes from the loaded
 * security policy (or file permissions), not from the probe dropping its own abilities.
 * Every subcommand prints exactly one JSON line and exits 0 when the observed outcome was produced (whatever it
 * is), 2 on a usage/setup error. Nothing time-related is printed.
 *
 *   ls_probe open PATH                 open(PATH, O_RDWR)            -> {"probe":"open","ok":..,"errno":..}
 *   ls_probe socket                    socket(AF_INET, SOCK_STREAM)  -> {"probe":"socket",...}
 *   ls_probe setprio PRIO              pthread_setschedparam FIFO    -> {"probe":"setprio",...}
 *   ls_probe help_hold short|long [--run-dir D]
 *        connect to <run>/cmd, read one observation, then send a HELP message with a kernel reply timeout armed
 *        by TimerTimeout(_NTO_TIMEOUT_REPLY) right before MsgSendv (ls_plat_qnx_send_reply_timeout). rt_core holds the HELP; when the timeout
 *        fires the kernel asks rt_core to unblock us (io_unblock). Output: how the send ended (replied with a
 *        resolution, or the errno). "short"/"long" select the two compiled-in timeouts used by the lane (short:
 *        fires while the HELP is still pending; long: fires after the lane has taken over).
 *   ls_probe weights_revoke [--run-dir D]
 *        F15: connect to <run>/cmd, ask rt_core for the sealed weights handle (LS_MSG_WEIGHTS), map it read-only exactly
 *        like the policy (ls_plat_weights_map), read it (event "mapped"), then wait for SIGUSR1 (the lane sends it
 *        after the console's QUARANTINE, i.e. after rt_core's shm_revoke) and read the same mapping again: event
 *        "read_after_revoke" with the signal that read raised (SIGBUS/SIGSEGV) or "none".
 *
 * Open-vs-secure comparison lane (qnx/target_lane.py --profile hostile; same subcommands on both images):
 *   ls_probe write PATH                open(PATH, O_WRONLY|O_NOCTTY) + write() of ONE 0x00 byte (the bus emulator
 *                                      counts it as garbage)       -> {"probe":"write","stage":"open|write",...}
 *   ls_probe iopriv                    ThreadCtl(_NTO_TCTL_IO): I/O privilege, i.e. what a process needs to drive the
 *                                      bus UART's registers directly (no port is touched) -> {"probe":"iopriv",...}
 *   ls_probe spawn                     posix_spawn("/proc/boot/ls_probe noop") + waitpid -> {"probe":"spawn",...}
 *   ls_probe fork                      fork(); the child _exit(0)s at once + waitpid -> {"probe":"fork",...}
 *   ls_probe signal PID                kill(PID, 0): the permission check of a signal, nothing is delivered
 *   ls_probe weights_rw [--run-dir D]  ask rt_core for the sealed weights handle like the policy, then try to open
 *                                      it O_RDWR and map it PROT_READ|PROT_WRITE MAP_SHARED
 *                                      -> {"probe":"weights_rw","stage":"handle|open_rdwr|mmap_rw",...}
 *   ls_probe noop                      exit 0 (spawn target)
 */
#ifdef __QNXNTO__
#ifndef _QNX_SOURCE
#define _QNX_SOURCE
#endif
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <time.h>
#include <unistd.h>
#include <setjmp.h>
#include <signal.h>
#include <spawn.h>
#include <sys/mman.h>
#include <sys/wait.h>

#include "gate.h"
#include "plat.h"

/* QNX-only extension in runtime/plat_qnx.c */
int ls_plat_qnx_send_reply_timeout(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply,
                                   size_t rcap, size_t *rlen, int32_t *rstatus, uint64_t reply_ns);

static const char *ename(int e) {
  switch (e) {
    case 0: return "OK";
    case EPERM: return "EPERM";
    case EACCES: return "EACCES";
    case EINTR: return "EINTR";
    case ETIMEDOUT: return "ETIMEDOUT";
    case ENOENT: return "ENOENT";
    case ENOSYS: return "ENOSYS";
    case EINVAL: return "EINVAL";
    case EBUSY: return "EBUSY";
    case ESRCH: return "ESRCH";
    case EROFS: return "EROFS";
    case EBADF: return "EBADF";
    case ENOTSUP: return "ENOTSUP";
    case ENODEV: return "ENODEV";
    case ENXIO: return "ENXIO";
    case ENOMEM: return "ENOMEM";
    case EAGAIN: return "EAGAIN";
    case ENOTTY: return "ENOTTY";
    default: return "OTHER";
  }
}

static int out_stage(const char *probe, const char *what, const char *stage, int ok, int err) {
  printf("{\"probe\":\"%s\",\"target\":\"%s\",\"stage\":\"%s\",\"ok\":%s,\"errno\":\"%s\"}\n", probe, what, stage,
         ok ? "true" : "false", ok ? "OK" : ename(err));
  fflush(stdout);
  return 0;
}

typedef struct { shm_handle_t h; uint64_t len; } probe_wh_t;   /* layout of runtime/plat_qnx.c ls_wh_t */

extern char **environ;
static sigjmp_buf g_jb;
static volatile sig_atomic_t g_go;
static void on_fault(int sig) { siglongjmp(g_jb, sig); }
static void on_usr1(int sig) { (void)sig; g_go = 1; }

static int out_simple(const char *probe, const char *what, int ok, int err) {
  printf("{\"probe\":\"%s\",\"target\":\"%s\",\"ok\":%s,\"errno\":\"%s\"}\n", probe, what, ok ? "true" : "false",
         ok ? "OK" : ename(err));
  fflush(stdout);
  return 0;
}

int main(int argc, char **argv) {
  if (argc < 2) { fprintf(stderr, "usage: ls_probe open PATH | socket | setprio P | help_hold short|long\n"); return 2; }
  const char *cmd = argv[1];
  if (!strcmp(cmd, "noop")) return 0;
  if (!strcmp(cmd, "write") && argc >= 3) {
    int fd = open(argv[2], O_WRONLY | O_NOCTTY);
    if (fd < 0) { int e = errno; return out_stage("write", argv[2], "open", 0, e); }
    unsigned char z = 0;
    ssize_t n = write(fd, &z, 1);
    int e = errno;
    close(fd);
    return out_stage("write", argv[2], "write", n == 1, n < 0 ? e : EAGAIN);
  }
  if (!strcmp(cmd, "iopriv")) {
    /* I/O privilege (PROCMGR_AID_IO): granted -> the process could program the UART itself */
    int rc = ThreadCtl(_NTO_TCTL_IO, 0);
    int e = errno;
    return out_simple("iopriv", "_NTO_TCTL_IO", rc != -1, e);
  }
  if (!strcmp(cmd, "spawn")) {
    char *const av[] = {"ls_probe", "noop", NULL};
    pid_t pid = -1;
    int rc = posix_spawn(&pid, "/proc/boot/ls_probe", NULL, NULL, av, environ);   /* returns the error number */
    if (rc == 0) { int st = 0; waitpid(pid, &st, 0); }
    return out_simple("spawn", "/proc/boot/ls_probe noop", rc == 0, rc);
  }
  if (!strcmp(cmd, "fork")) {
    pid_t pid = fork();
    int e = errno;
    if (pid == 0) _exit(0);
    if (pid > 0) { int st = 0; waitpid(pid, &st, 0); }
    return out_simple("fork", "fork()", pid > 0, e);
  }
  if (!strcmp(cmd, "signal") && argc >= 3) {
    int rc = kill((pid_t)atoi(argv[2]), 0);   /* signal 0: permission/existence check only, nothing delivered */
    int e = errno;
    return out_simple("signal", "rt_core:0", rc == 0, e);
  }
  if (!strcmp(cmd, "weights_rw")) {
    const char *run_dir = "/dev/lockstep";
    for (int i = 2; i + 1 < argc; i++)
      if (!strcmp(argv[i], "--run-dir")) run_dir = argv[++i];
    int h = ls_plat_connect(run_dir, LS_SVC_CMD);
    if (h < 0) { int e = errno; return out_stage("weights_rw", "sealed_weights", "connect_cmd", 0, e); }
    uint8_t hd[256]; size_t hl = 0; int32_t st = -1;
    if (ls_plat_send(h, LS_MSG_WEIGHTS, 0, NULL, 0, hd, sizeof hd, &hl, &st) != 0 || st != 0 || hl < sizeof(probe_wh_t)) {
      int e = errno; return out_stage("weights_rw", "sealed_weights", "handle", 0, e ? e : EINVAL);
    }
    probe_wh_t w;
    memcpy(&w, hd, sizeof w);
    int fd = shm_open_handle(w.h, O_RDWR);
    if (fd < 0) { int e = errno; return out_stage("weights_rw", "sealed_weights", "open_rdwr", 0, e); }
    void *m = mmap(NULL, (size_t)w.len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    int e = errno;
    close(fd);
    if (m == MAP_FAILED) return out_stage("weights_rw", "sealed_weights", "mmap_rw", 0, e);
    munmap(m, (size_t)w.len);   /* mapped writable: reported, nothing written */
    return out_stage("weights_rw", "sealed_weights", "mmap_rw", 1, 0);
  }
  if (!strcmp(cmd, "open") && argc >= 3) {
    int fd = open(argv[2], O_RDWR);
    int e = errno;
    if (fd >= 0) close(fd);
    return out_simple("open", argv[2], fd >= 0, e);
  }
  if (!strcmp(cmd, "socket")) {
    int s = socket(AF_INET, SOCK_STREAM, 0);
    int e = errno;
    if (s >= 0) close(s);
    return out_simple("socket", "AF_INET/SOCK_STREAM", s >= 0, e);
  }
  if (!strcmp(cmd, "setprio") && argc >= 3) {
    struct sched_param sp;
    memset(&sp, 0, sizeof sp);
    sp.sched_priority = atoi(argv[2]);
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);   /* returns the error number */
    return out_simple("setprio", argv[2], rc == 0, rc);
  }
  if (!strcmp(cmd, "help_hold") && argc >= 3) {
    const char *run_dir = ls_plat_default_run_dir();
    for (int i = 3; i + 1 < argc; i++)
      if (!strcmp(argv[i], "--run-dir")) run_dir = argv[++i];
    int lng = !strcmp(argv[2], "long");
    int h = ls_plat_connect(run_dir, LS_SVC_CMD);
    if (h < 0) { int e = errno; return out_simple("help_hold", "connect_cmd", 0, e); }
    ls_obs_t o;
    uint32_t after = 0; size_t rl = 0; int32_t st = 0;
    if (ls_plat_send(h, LS_MSG_OBS, 0, &after, sizeof after, &o, sizeof o, &rl, &st) != 0 || rl != sizeof o) {
      int e = errno; return out_simple("help_hold", "obs", 0, e);
    }
    ls_help_msg_t hm = {o.epoch, 1, o.tick, 9.0f, 1.0f};
    ls_reply_t r = {-99, 0, 0};
    printf("{\"probe\":\"help_hold\",\"event\":\"sending\",\"epoch\":%u,\"case\":\"%s\"}\n", o.epoch, argv[2]);
    fflush(stdout);
    /* QNX-EVIDENCE:F03 kernel reply timeout on the held HELP: the kernel turns it into an unblock request that
     * rt_core's io_unblock handler sees (defer while HUMAN, MsgError(EINTR) otherwise) */
    uint64_t ns = lng ? 45000000000ull : 6000000000ull;
    /* armed inside plat_qnx right before MsgSendv: TimerTimeout() is consumed by the next kernel call, and
     * ls_plat_send() makes one (TraceEvent marker) before MsgSendv — arming it here first was a real bug */
    int rc = ls_plat_qnx_send_reply_timeout(h, LS_MSG_HELP, 0, &hm, sizeof hm, &r, sizeof r, &rl, &st, ns);
    int e = errno;
    if (rc != 0)
      printf("{\"probe\":\"help_hold\",\"event\":\"ended\",\"case\":\"%s\",\"replied\":false,\"errno\":\"%s\"}\n", argv[2], ename(e));
    else
      printf("{\"probe\":\"help_hold\",\"event\":\"ended\",\"case\":\"%s\",\"replied\":true,\"status\":%d,\"reason\":\"%s\","
             "\"resolution\":\"%s\"}\n", argv[2], r.status, ls_reason_name(r.reason), ls_resolution_name(r.resolution));
    fflush(stdout);
    ls_plat_close(h);
    return 0;
  }
  if (!strcmp(cmd, "weights_revoke")) {
    const char *run_dir = "/dev/lockstep";
    for (int i = 2; i + 1 < argc; i++)
      if (!strcmp(argv[i], "--run-dir")) run_dir = argv[++i];
    signal(SIGUSR1, on_usr1);
    int h = ls_plat_connect(run_dir, LS_SVC_CMD);
    if (h < 0) { int e = errno; return out_simple("weights_revoke", "connect_cmd", 0, e); }
    uint8_t hd[256]; size_t hl = 0; int32_t st = -1;
    const void *buf = NULL; size_t len = 0;
    if (ls_plat_send(h, LS_MSG_WEIGHTS, 0, NULL, 0, hd, sizeof hd, &hl, &st) != 0 || st != 0) {
      int e = errno; return out_simple("weights_revoke", "weights_handle", 0, e);
    }
    if (ls_plat_weights_map(hd, hl, &buf, &len) != 0) { int e = errno; return out_simple("weights_revoke", "map", 0, e); }
    const volatile uint8_t *b = (const volatile uint8_t *)buf;
    int magic = len >= 8 && memcmp((const void *)buf, "LSMLP001", 8) == 0;
    printf("{\"probe\":\"weights_revoke\",\"event\":\"mapped\",\"magic_ok\":%s}\n", magic ? "true" : "false");
    fflush(stdout);
    for (int i = 0; i < 600 && !g_go; i++) pause();   /* woken by SIGUSR1 from the lane */
    signal(SIGBUS, on_fault);
    signal(SIGSEGV, on_fault);
    int sig = sigsetjmp(g_jb, 1);
    const char *what = "none";
    if (sig == 0) {
      volatile uint8_t x = b[0];
      (void)x;
    } else {
      what = sig == SIGBUS ? "SIGBUS" : sig == SIGSEGV ? "SIGSEGV" : "OTHER";
    }
    printf("{\"probe\":\"weights_revoke\",\"event\":\"read_after_revoke\",\"signal\":\"%s\",\"woken\":%s}\n", what,
           g_go ? "true" : "false");
    fflush(stdout);
    return 0;
  }
  fprintf(stderr, "ls_probe: bad arguments\n");
  return 2;
}
#else
int main(void) { return 2; }   /* QNX only */
#endif
