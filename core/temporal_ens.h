/* ACT-style temporal ensembling of overlapping action chunks + windowed help decision (RT-ML; ML-1 items 2 & 6).
 * Pure C11, no libm, no allocation. Bit-exact C mirror of ml/rollout.py (TemporalEnsembler + run_episode's ask
 * rule) on IEEE-754 binary64 with -ffp-contract=off.
 *
 * Chunks: the policy's mean chunk A_b[k][j] (float32 from ls_mlp_forward, stored widened to double exactly as
 * numpy's np.asarray(chunk, np.float64)) predicted at tick b covers ticks b..b+LS_H-1. Per ML-1 item 1 the MLP
 * output is already absolute radians (residual-to-current-q de-normalised inside the .lsw), so no q is added here.
 *
 * Executed action at tick t (ml/rollout.py TemporalEnsembler.action / _combine, Zhao et al. 2023 ACT):
 *   preds  = [A_b[t-b] for chunks with 0 <= t-b < LS_H], sorted by b ascending (i = 0 is the OLDEST)
 *   w[i]   = exp(-m * i)                        (exp evaluated in double-double, see ls_te_exp)
 *   num[j] = ((w0*p0[j] + w1*p1[j]) + w2*p2[j]) + ...          (numpy axis-0 reduce: sequential)
 *   den    = numpy 1-D pairwise sum of w (n < 8: sequential from 0.0; 8..10: 8 accumulators)
 *   a[j]   = num[j] / den
 * mode LATEST: a = newest prediction (ml.rollout te_mode="latest").
 * Buffer rule on add(t): keep chunks with b > t - LS_H (as rollout.py).
 *
 * Help decision (ml/rollout.py run_episode, calib.json keys "threshold", "window", "refractory"):
 *   scores = per-tick §5 ensemble score (float32 widened to double), reset whenever the ensembler is reset
 *   sw     = (s_{n-w} + ... + s_{n-1}) / w'   with w' = min(window, n)   (np.mean of the last `window` scores;
 *            numpy pairwise order, which is sequential for w' < 8)
 *   ask    = sw > threshold && t >= refr_until; on ask refr_until = t + refractory (caller may extend it, e.g.
 *            rollout's takeover sets t + takeover_ticks + refractory). */
#ifndef LS_TEMPORAL_ENS_H
#define LS_TEMPORAL_ENS_H

#include <stddef.h>
#include <stdint.h>

#include "ls_types.h"

#define LS_TE_MODE_TE 0
#define LS_TE_MODE_LATEST 1
#define LS_HELP_MAX_WINDOW 64

typedef struct {
  double m;                           /* ACT exponent (ML v1: -0.5 => newest weighted most) */
  int mode;                           /* LS_TE_MODE_TE | LS_TE_MODE_LATEST */
  double w[LS_H];                     /* w[i] = exp(-m*i), i = 0 oldest */
  uint32_t n;                         /* chunks held, oldest first */
  int64_t base[LS_H];
  double chunk[LS_H][LS_H][LS_NJ];
} ls_te_t;

typedef struct {
  double threshold;                   /* < 0 or NaN => never ask */
  uint32_t window, refractory;
  uint32_t n;                         /* scores held (<= window), oldest first */
  double s[LS_HELP_MAX_WINDOW];
  int64_t refr_until;
  double last_sw;
} ls_help_t;

/* m must satisfy |m|*(LS_H-1) <= 700. Returns 0, or -1 on bad args. */
int ls_te_init(ls_te_t *te, double m, int mode);
void ls_te_reset(ls_te_t *te);
/* chunk: LS_H*LS_NJ floats, row-major [h][j]. t must be strictly increasing between resets; a t not greater
 * than the newest held base resets the buffer first (rollout.py never does this). Returns chunks held. */
uint32_t ls_te_add(ls_te_t *te, int64_t t, const float *chunk);
/* Same as add, with a double-precision chunk (for the Python reference parity harness). */
uint32_t ls_te_add_d(ls_te_t *te, int64_t t, const double *chunk);
/* Ensembled action for tick t. Returns number of predictions combined (0 => none, a untouched). */
uint32_t ls_te_action(const ls_te_t *te, int64_t t, double a[LS_NJ]);
/* Ensembled plan for ticks t..t+LS_H-1 using chunks with base <= upto (pass INT64_MAX for all). Rows without a
 * prediction get have[k] = 0 and are left untouched. Row 0 with upto >= t equals ls_te_action(t). Returns rows set. */
uint32_t ls_te_plan(const ls_te_t *te, int64_t t, int64_t upto, double plan[LS_H][LS_NJ], uint8_t have[LS_H]);
/* exp(x) for |x| <= 700, no libm: Cody-Waite reduction + Taylor series in double-double (~1e-30 rel.), so the
 * result is the correctly rounded binary64 value except in astronomically rare near-tie cases. */
double ls_te_exp(double x);
/* numpy 1-D float64 add.reduce (pairwise_sum) order, n <= any. */
double ls_te_np_sum(const double *a, size_t n);
size_t ls_te_sizeof(void);

int ls_help_init(ls_help_t *h, double threshold, uint32_t window, uint32_t refractory);
void ls_help_reset_scores(ls_help_t *h);   /* refr_until is kept */
/* Pushes the tick's score, computes the windowed mean (written to *sw if non-NULL) and the ask decision.
 * Returns 1 if an ask fires at tick t (refr_until then becomes t + refractory), else 0. */
int ls_help_step(ls_help_t *h, int64_t t, float score, double *sw);
/* Same with a double score (parity harness). */
int ls_help_step_d(ls_help_t *h, int64_t t, double score, double *sw);
void ls_help_set_refr_until(ls_help_t *h, int64_t refr_until);
/* The two halves of ls_help_step_d: push a score and return the windowed mean; then decide (and start the
 * refractory period on an ask). A caller that is not allowed to ask this tick (e.g. rt-core not in POLICY) only
 * pushes, so the window stays aligned with rollout.py while the refractory clock is untouched. */
double ls_help_push(ls_help_t *h, double score);
int ls_help_decide(ls_help_t *h, int64_t t, double sw);
size_t ls_help_sizeof(void);

#endif /* LS_TEMPORAL_ENS_H */
