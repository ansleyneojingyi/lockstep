/* Learned help head (HELP-IQ): "should the robot ask for help now?" Pure C11, no libm, no allocation, ReLU only.
 * Python reference (bit-exact, same platform): ml/help_head.py::features + Head.forward_ref.
 *
 * File `.lsh` (little-endian, 4-byte aligned buffer, weights are not copied):
 *   char magic[8] = "LSHELP01"; u32 n_in; u32 n_layers; u32 dims[n_layers+1] (dims[0]=n_in, dims[last]=1);
 *   u32 x_dim (=25); u32 use_time; f32 x_mean[25], x_std[25]; f32 mu[n_in], sd[n_in];
 *   per layer: f32 W[out][in] row-major, f32 b[out];  f64 threshold; f64 t_scale (=400).
 *   magic "LSHELP02" (hybrid "deadline OR head", EVAL-2 / preregistration help_iq_hybrid): the same layout followed
 *   by f64 deadline_ticks (>= 0). The runtime then also asks once per task when the task tick reaches the deadline.
 *   LSHELP01 files load with deadline = -1 (no deadline).
 *   magic "LSHELP03" (conformal recoverability gate, evalx/preregistration_v2.yaml): the LSHELP02 layout followed by
 *   u32 mode (0 = OR, identical to LSHELP02; 1 = AND) and u32 window_ticks. AND = "deadline AND recoverable": ask
 *   only at task ticks t in [deadline, deadline + window_ticks] with logit > threshold, at most once per task; when
 *   the window has passed without an ask and the task is still running the runtime emits one NEEDS_RESET event.
 *   LSHELP01/02 files load with mode = OR, window = 0.
 * Features (float32):
 *   f[0..24] = (x[i] - x_mean[i]) / x_std[i]       x = ls_mlp_obs_to_input(obs)
 *   f[25]    = (float)t / (float)t_scale           only if use_time; t = task tick (ls_hh_task_t)
 *   f[last]  = (float)(sw / (1.0 + sw))            sw = windowed §5 ensemble score (double, ls_help_push)
 * Forward: z[i] = (f[i] - mu[i]) / sd[i]; per layer y[o] = b[o]; y[o] = y[o] + W[o][i] * h[i] for i ascending
 *   (no FMA: -ffp-contract=off); hidden ReLU (y > 0 ? y : +0.0f); output = logit (float). Ask iff logit > threshold.
 */
#ifndef LS_HELP_HEAD_H
#define LS_HELP_HEAD_H

#include <stddef.h>
#include <stdint.h>

#define LS_HH_MAX_LAYERS 4
#define LS_HH_MAX_DIM 64
#define LS_HH_X_DIM 25

enum { LS_HH_OK = 0, LS_HH_E_SHORT = -1, LS_HH_E_MAGIC = -2, LS_HH_E_SHAPE = -3, LS_HH_E_ALIGN = -4,
       LS_HH_E_NONFINITE = -5, LS_HH_E_STD = -6, LS_HH_E_TRAILING = -7, LS_HH_E_MODE = -8 };
enum { LS_HH_MODE_OR = 0, LS_HH_MODE_AND = 1 };

typedef struct {
  uint32_t n_in, n_layers, use_time;
  uint32_t dims[LS_HH_MAX_LAYERS + 1];
  const float *x_mean, *x_std, *mu, *sd;
  const float *W[LS_HH_MAX_LAYERS], *b[LS_HH_MAX_LAYERS];
  double threshold, t_scale;
  double deadline;   /* task ticks; < 0 = no deadline (LSHELP01) */
  uint32_t mode;     /* LS_HH_MODE_OR (LSHELP01/02, LSHELP03 mode 0) or LS_HH_MODE_AND (LSHELP03 mode 1) */
  uint32_t window;   /* AND mode: gate window length in task ticks (0 for LSHELP01/02) */
} ls_hh_t;

/* Task clock: ticks since the current task's target first appeared (a new target = a new task/episode). */
typedef struct {
  int have;
  float target[3];
  int64_t start;
} ls_hh_task_t;

int ls_hh_load(ls_hh_t *h, const void *buf, size_t len);
const char *ls_hh_strerror(int rc);
/* f must hold n_in floats. Returns n_in. */
uint32_t ls_hh_features(const ls_hh_t *h, const float x[LS_HH_X_DIM], int64_t t, double sw, float *f);
float ls_hh_forward(const ls_hh_t *h, const float *f);
/* features + forward */
float ls_hh_score(const ls_hh_t *h, const float x[LS_HH_X_DIM], int64_t t, double sw);
/* Task tick for an observation at absolute tick `tick` with `target`: restarts at 0 whenever the target changes. */
int64_t ls_hh_task_tick(ls_hh_task_t *tk, int64_t tick, const float target[3]);
void ls_hh_task_reset(ls_hh_task_t *tk);
/* 1 iff the head has a deadline and task tick t has reached it (the caller fires it once per task). */
int ls_hh_deadline_due(const ls_hh_t *h, int64_t t);
/* AND mode (LSHELP03 mode 1). Gate states for task tick t: LS_HH_GATE_BEFORE (t < deadline), LS_HH_GATE_OPEN
 * (deadline <= t <= deadline + window), LS_HH_GATE_PAST (t > deadline + window). OR-mode heads return
 * LS_HH_GATE_NONE. */
enum { LS_HH_GATE_NONE = 0, LS_HH_GATE_BEFORE = 1, LS_HH_GATE_OPEN = 2, LS_HH_GATE_PAST = 3 };
int ls_hh_gate_state(const ls_hh_t *h, int64_t t);
/* One AND-mode decision per eligible tick. *done is per-task state (0 at the start of a task; the caller resets it on
 * a new task). Returns 1 = ASK now, 2 = NEEDS_RESET now (window passed without an ask), 0 = nothing. After 1 or 2
 * *done is set and the function returns 0 for the rest of the task. */
enum { LS_HH_ACT_NONE = 0, LS_HH_ACT_ASK = 1, LS_HH_ACT_NEEDS_RESET = 2 };
int ls_hh_and_decide(const ls_hh_t *h, int64_t t, float logit, int *done);

#endif
