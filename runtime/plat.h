/* Lockstep OS abstraction (SYS). Two implementations:
 *   plat_posix.c — HOST-SHIM (macOS/Linux): emulates QNX MsgSend/held-reply semantics over Unix stream sockets in
 *                  $LS_RUN_DIR; death detection by socket close + waitpid; takeover permission via a 0600 token
 *                  file; policy confinement via the macOS sandbox / Linux seccomp. Development and CI only.
 *   plat_qnx.c   — QNX Neutrino 8.0: resource manager paths /dev/lockstep/<svc>, _IO_MSG held replies
 *                  (_RESMGR_NOREPLY + MsgReply), io_unblock, disconnect + procmgr death events, private pulse
 *                  channel for the control loop, secpol/abilities for takeover, POSIX_SPAWN_HOLD|SETTYPEID spawn.
 * The application code (rt_core_main.c, policy_main.c, console_cli.c) is identical for both. */
#ifndef LS_PLAT_H
#define LS_PLAT_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#include "ls_msgs.h"

typedef enum { LS_SVC_CMD = 0, LS_SVC_TAKEOVER, LS_SVC_STATUS, LS_SVC_GHOST, LS_SVC_LOG, LS_SVC_COUNT } ls_svc_t;
typedef enum { LS_ROLE_RTCORE = 0, LS_ROLE_POLICY, LS_ROLE_GHOST, LS_ROLE_CONSOLE } ls_role_t;

typedef uint64_t ls_rcvid_t;

typedef enum { LS_PEV_CONNECT = 1, LS_PEV_DISCONNECT, LS_PEV_MSG, LS_PEV_CHILD_EXIT, LS_PEV_UNBLOCK } ls_pev_kind_t;

typedef struct {
  int kind;
  int svc;
  uint32_t client;       /* connection id, unique for the server lifetime (never reused) */
  int32_t pid;           /* peer pid (CONNECT/MSG) or exited child (CHILD_EXIT) */
  int32_t exit_status;   /* CHILD_EXIT: raw wait status */
  uint8_t permitted;     /* takeover permission of this connection */
  ls_rcvid_t rcvid;      /* MSG / UNBLOCK */
  uint16_t type, subtype;
  uint32_t len;
  uint8_t data[LS_FRAME_MAX];
} ls_pev_t;

typedef struct ls_plat ls_plat_t;

/* ---- common ---- */
const char *ls_svc_name(int svc);            /* "cmd","takeover","status","ghost","log" */
uint64_t ls_plat_now_ms(void);               /* monotonic; watchdog only, never logged */
const char *ls_plat_default_run_dir(void);   /* $LS_RUN_DIR or /tmp/lockstep (host) | /dev/lockstep (QNX) */
const char *ls_plat_name(void);              /* "host-shim" | "qnx" */

/* ---- server (rt_core) ---- */
int ls_plat_server_init(ls_plat_t **out, const char *run_dir);
/* Waits for the next event until deadline_ms (absolute, ls_plat_now_ms clock). 1 = event, 0 = deadline, -1 err. */
int ls_plat_wait(ls_plat_t *p, ls_pev_t *ev, uint64_t deadline_ms);
/* Reply to a MSG (possibly much later: held reply). -1 with errno=ESRCH if the client is gone. */
int ls_plat_reply(ls_plat_t *p, ls_rcvid_t rcvid, int32_t status, const void *data, size_t len);
int ls_plat_reply_err(ls_plat_t *p, ls_rcvid_t rcvid, int err);
/* Text served for reads of the status path (QNX io_read); the host-shim also returns it for LS_MSG_STATUS. */
void ls_plat_set_status_text(ls_plat_t *p, const char *text, size_t len);
/* Spawn a confined child (policy/ghost). QNX: POSIX_SPAWN_HOLD|SETTYPEID|SETCRED + abilities + SIGCONT. */
int ls_plat_spawn(ls_plat_t *p, int role, char *const argv[], pid_t *pid);
void ls_plat_server_close(ls_plat_t *p);
/* Policy weights distribution. QNX: rt_core copies the .lsw into SHM_ANON, shm_ctl(SEAL|REVOCABLE), grants a
 * pid-bound read-only handle (shm_create_handle) on request, revokes it on QUARANTINE (shm_revoke).
 * Host-shim: prepare is a no-op and grant fails with ENOSYS (the policy reads the file itself). */
int ls_plat_weights_prepare(ls_plat_t *p, const char *path);
int ls_plat_weights_grant(ls_plat_t *p, int32_t pid, void *handle, size_t cap, size_t *hlen);
int ls_plat_weights_revoke(ls_plat_t *p);

/* ---- client (policy, ghost, console) ---- */
int ls_plat_connect(const char *run_dir, int svc);                        /* handle >= 0, or -1/errno */
/* MsgSend: blocks until the server replies (possibly held). Returns 0 and fills rstatus and rlen, or -1/errno. */
int ls_plat_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                 size_t *rlen, int32_t *rstatus);
/* Host-shim: present the takeover token from token_file (NULL = <run_dir>/takeover.token). QNX: no-op (the
 * permission is the secpol class / ability checked by the server at open time). 0 ok, -1/errno. */
int ls_plat_auth(int h, const char *run_dir, const char *token_file);
void ls_plat_close(int h);
/* Client: map weights from a handle received in a LS_MSG_WEIGHTS reply (QNX), read-only. */
int ls_plat_weights_map(const void *handle, size_t hlen, const void **buf, size_t *len);
/* Drop privileges for the calling process (after it connected). Host: sandbox (no new network/IPC connections,
 * no token read). QNX: procmgr_ability deny+lock. 0 ok, -1/errno. */
int ls_plat_confine(int role, const char *run_dir);

/* ---- STS bus byte stream ---- */
int ls_bus_open(const char *spec);           /* "tcp:HOST:PORT" or a serial device path (raw 1 Mbaud 8N1) */
int ls_bus_write(int fd, const uint8_t *b, size_t n);
int ls_bus_read(int fd, uint8_t *b, size_t cap, int timeout_ms);   /* >0 bytes, 0 timeout, -1 error/EOF */
void ls_bus_drain(int fd);
void ls_bus_close(int fd);

#endif /* LS_PLAT_H */
