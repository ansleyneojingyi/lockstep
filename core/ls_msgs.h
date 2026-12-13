/* rt-core <-> policy <-> console messages. CONTRACTS §4 (types copied verbatim; framing constants added). */
#ifndef LS_MSGS_H
#define LS_MSGS_H

#include "ls_types.h"

typedef enum { LS_MODE_BOOT = 0, LS_MODE_HOLD = 1, LS_MODE_POLICY = 2, LS_MODE_HELP = 3, LS_MODE_HUMAN = 4 } ls_mode_t;
typedef enum { LS_OK = 0, LS_R_LEASE_EXPIRED, LS_R_STALE_EPOCH, LS_R_REPLAY_SEQ, LS_R_LIMIT_POS, LS_R_LIMIT_VEL,
  LS_R_LIMIT_WORKSPACE, LS_R_BAD_MSG, LS_R_NOT_PERMITTED, LS_R_POLICY_DEATH, LS_R_BUS_FAULT,
  LS_R_HELP_PENDING, LS_R_MODE, LS_R_INVALID } ls_reason_t;
#define LS_REASON_COUNT 14
#define LS_MODE_COUNT 5

typedef struct { uint32_t epoch, seq, tick; float q[LS_NJ], qd[LS_NJ]; float cube[7]; uint8_t cube_valid;
  float target[3]; uint8_t mode; } ls_obs_t;                    /* published by rt-core each tick */
typedef struct { uint32_t epoch, seq, base_tick; uint16_t n; float a[LS_H][LS_NJ]; } ls_act_msg_t;  /* joint targets, rad */
typedef struct { uint32_t epoch, seq, tick; float score, threshold; } ls_help_msg_t;               /* held reply */
typedef enum { LS_RES_RESUME = 1, LS_RES_CORRECTED = 2, LS_RES_ABORT = 3 } ls_resolution_t;
typedef struct { int32_t status; uint32_t reason; uint32_t resolution; } ls_reply_t;
typedef struct { uint32_t op; uint32_t arg; float a[LS_NJ]; } ls_takeover_msg_t; /* op: TAKE=1, CMD=2, RELEASE=3, RESOLVE=4(arg=resolution), QUARANTINE=5 */

enum { LS_OP_TAKE = 1, LS_OP_CMD = 2, LS_OP_RELEASE = 3, LS_OP_RESOLVE = 4, LS_OP_QUARANTINE = 5 };

/* ---- Framing (host-shim: u32 len | u16 type | u16 subtype | payload; QNX: _IO_MSG mgrid/subtype) ----
 * len = number of payload bytes (header excluded). */
#define LS_FRAME_HDR 8u
#define LS_FRAME_MAX 4096u
enum {
  LS_MSG_OBS = 1,       /* req: u32 after_tick (subtype 1 = wait for tick > after_tick); reply ls_obs_t */
  LS_MSG_ACT = 2,       /* req: ls_act_msg_t;  reply ls_reply_t */
  LS_MSG_HELP = 3,      /* req: ls_help_msg_t; reply ls_reply_t (HELD until RESOLVE) */
  LS_MSG_TAKEOVER = 4,  /* req: ls_takeover_msg_t; reply ls_reply_t */
  LS_MSG_STATUS = 5,    /* req: empty; reply: JSON text (status service) */
  LS_MSG_AUTH = 6,      /* host-shim only: req token bytes; reply ls_reply_t */
  LS_MSG_GHOST_ACT = 7, /* req: ls_act_msg_t from ghost process; logged/compared, never actuated */
  LS_MSG_LOGHEAD = 8,   /* req: empty; reply: JSON {"seq":n,"head":"hex"} */
  LS_MSG_WEIGHTS = 9,   /* req: empty; reply: opaque weights handle (QNX shm_create_handle), host-shim: ENOSYS */
  LS_MSG_REPLY = 0x100  /* reply frames carry this type; subtype = 0 ok / errno */
};

#endif /* LS_MSGS_H */
