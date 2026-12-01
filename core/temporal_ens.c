/* ACT temporal ensembling + windowed help decision. See temporal_ens.h for the exact operation order (mirror of
 * ml/rollout.py). Pure C11, no libm, no allocation. Build with -ffp-contract=off (no FMA contraction). */
#include "temporal_ens.h"

#include <string.h>

/* ---------------------------------------------------------------------------------------------- exp (no libm)
 * double-double arithmetic (Dekker 1971; Hida, Li & Bailey, QD library) — only + - * / on binary64. */
typedef struct { double hi, lo; } dd_t;

static dd_t two_sum(double a, double b) {
  double s = a + b, bb = s - a;
  dd_t r = {s, (a - (s - bb)) + (b - bb)};
  return r;
}
static dd_t quick_two_sum(double a, double b) {
  double s = a + b;
  dd_t r = {s, b - (s - a)};
  return r;
}
static void split(double a, double *hi, double *lo) {
  double t = 134217729.0 * a;   /* 2^27 + 1 */
  *hi = t - (t - a);
  *lo = a - *hi;
}
static dd_t two_prod(double a, double b) {
  double p = a * b, ah, al, bh, bl;
  split(a, &ah, &al);
  split(b, &bh, &bl);
  dd_t r = {p, ((ah * bh - p) + ah * bl + al * bh) + al * bl};
  return r;
}
static dd_t dd_add(dd_t a, dd_t b) {
  dd_t s = two_sum(a.hi, b.hi), t = two_sum(a.lo, b.lo);
  s.lo += t.hi;
  s = quick_two_sum(s.hi, s.lo);
  s.lo += t.lo;
  return quick_two_sum(s.hi, s.lo);
}
static dd_t dd_mul(dd_t a, dd_t b) {
  dd_t p = two_prod(a.hi, b.hi);
  p.lo += a.hi * b.lo + a.lo * b.hi;
  return quick_two_sum(p.hi, p.lo);
}
static dd_t dd_div_d(dd_t a, double b) {
  double q1 = a.hi / b;
  dd_t p = two_prod(q1, b);
  dd_t s = two_sum(a.hi, -p.hi);
  s.lo -= p.lo;
  s.lo += a.lo;
  double q2 = (s.hi + s.lo) / b;
  return quick_two_sum(q1, q2);
}
static double pow2i(int k) {   /* 2^k for -1022 <= k <= 1023, exact */
  uint64_t bits = (uint64_t)(k + 1023) << 52;
  double d;
  memcpy(&d, &bits, sizeof d);
  return d;
}

double ls_te_exp(double x) {
  if (x != x) return x;
  if (x == 0.0) return 1.0;
  if (x > 700.0) x = 700.0;     /* documented domain |x| <= 700 */
  if (x < -700.0) x = -700.0;
  static const double LN2_HI = 0x1.62e42fefa39efp-1, LN2_LO = 0x1.abc9e3b39803fp-56,
                      INV_LN2 = 0x1.71547652b82fep+0;
  double kd = x * INV_LN2;
  int k = (int)(kd >= 0.0 ? kd + 0.5 : kd - 0.5);
  /* r = x - k*ln2 in double-double */
  dd_t kl = two_prod((double)k, LN2_HI);
  kl.lo += (double)k * LN2_LO;
  kl = quick_two_sum(kl.hi, kl.lo);
  dd_t xd = {x, 0.0}, nkl = {-kl.hi, -kl.lo};
  dd_t r = dd_add(xd, nkl);
  /* exp(r), |r| <= 0.35: Taylor series to n = 32 (last term < 1e-50) */
  dd_t one = {1.0, 0.0};
  dd_t sum = dd_add(one, r), term = r;
  for (int n = 2; n <= 32; n++) {
    term = dd_div_d(dd_mul(term, r), (double)n);
    sum = dd_add(sum, term);
  }
  double y = sum.hi + sum.lo;   /* already normalised: == sum.hi */
  /* scale by 2^k in two exact steps (keeps k within the normal exponent range) */
  int k1 = k / 2, k2 = k - k1;
  return (y * pow2i(k1)) * pow2i(k2);
}

/* numpy pairwise_sum for float64 (numpy/_core/src/umath/loops_utils.h.src, PW_BLOCKSIZE 128) */
double ls_te_np_sum(const double *a, size_t n) {
  if (n < 8) {
    double res = 0.0;
    for (size_t i = 0; i < n; i++) res += a[i];
    return res;
  }
  if (n <= 128) {
    double r[8];
    size_t i;
    for (int j = 0; j < 8; j++) r[j] = a[j];
    for (i = 8; i < n - (n % 8); i += 8)
      for (int j = 0; j < 8; j++) r[j] += a[i + (size_t)j];
    double res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    for (; i < n; i++) res += a[i];
    return res;
  }
  size_t n2 = n / 2;
  n2 -= n2 % 8;
  return ls_te_np_sum(a, n2) + ls_te_np_sum(a + n2, n - n2);
}

/* ---------------------------------------------------------------------------------------------- ensembler */
int ls_te_init(ls_te_t *te, double m, int mode) {
  if (!te || m != m || (mode != LS_TE_MODE_TE && mode != LS_TE_MODE_LATEST)) return -1;
  double am = m < 0 ? -m : m;
  if (am * (double)(LS_H - 1) > 700.0) return -1;
  memset(te, 0, sizeof *te);
  te->m = m;
  te->mode = mode;
  double nm = -m;   /* rollout.py: np.exp(-self.m * np.arange(n)) */
  for (int i = 0; i < LS_H; i++) te->w[i] = ls_te_exp(nm * (double)i);
  return 0;
}

void ls_te_reset(ls_te_t *te) { te->n = 0; }

static uint32_t te_add_common(ls_te_t *te, int64_t t) {
  if (te->n && t <= te->base[te->n - 1]) te->n = 0;   /* non-monotonic: start over */
  /* keep chunks with base > t - H (after appending t, which always survives) */
  uint32_t k = 0;
  for (uint32_t i = 0; i < te->n; i++) {
    if (te->base[i] > t - LS_H) {
      if (k != i) {
        te->base[k] = te->base[i];
        memcpy(te->chunk[k], te->chunk[i], sizeof te->chunk[0]);
      }
      k++;
    }
  }
  te->n = k;   /* < LS_H because all held bases are in (t-H, t) */
  te->base[k] = t;
  return k;
}

uint32_t ls_te_add(ls_te_t *te, int64_t t, const float *chunk) {
  uint32_t k = te_add_common(te, t);
  for (int h = 0; h < LS_H; h++)
    for (int j = 0; j < LS_NJ; j++) te->chunk[k][h][j] = (double)chunk[h * LS_NJ + j];
  return ++te->n;
}

uint32_t ls_te_add_d(ls_te_t *te, int64_t t, const double *chunk) {
  uint32_t k = te_add_common(te, t);
  for (int h = 0; h < LS_H; h++)
    for (int j = 0; j < LS_NJ; j++) te->chunk[k][h][j] = chunk[h * LS_NJ + j];
  return ++te->n;
}

/* combine predictions for tau from chunks with base <= upto; buffer is oldest-first (bases increasing) */
static uint32_t combine(const ls_te_t *te, int64_t tau, int64_t upto, double out[LS_NJ]) {
  const double *p[LS_H];
  uint32_t n = 0;
  for (uint32_t i = 0; i < te->n; i++) {
    int64_t d = tau - te->base[i];
    if (te->base[i] <= upto && d >= 0 && d < LS_H) p[n++] = te->chunk[i][d];
  }
  if (!n) return 0;
  if (te->mode == LS_TE_MODE_LATEST) {
    for (int j = 0; j < LS_NJ; j++) out[j] = p[n - 1][j];
    return n;
  }
  double den = ls_te_np_sum(te->w, n);
  for (int j = 0; j < LS_NJ; j++) {
    double s = te->w[0] * p[0][j];
    for (uint32_t i = 1; i < n; i++) s = s + te->w[i] * p[i][j];
    out[j] = s / den;
  }
  return n;
}

uint32_t ls_te_action(const ls_te_t *te, int64_t t, double a[LS_NJ]) { return combine(te, t, INT64_MAX, a); }

uint32_t ls_te_plan(const ls_te_t *te, int64_t t, int64_t upto, double plan[LS_H][LS_NJ], uint8_t have[LS_H]) {
  uint32_t rows = 0;
  for (int k = 0; k < LS_H; k++) {
    have[k] = combine(te, t + k, upto, plan[k]) ? 1u : 0u;
    rows += have[k];
  }
  return rows;
}

size_t ls_te_sizeof(void) { return sizeof(ls_te_t); }

/* ---------------------------------------------------------------------------------------------- help decision */
int ls_help_init(ls_help_t *h, double threshold, uint32_t window, uint32_t refractory) {
  if (!h || window == 0 || window > LS_HELP_MAX_WINDOW) return -1;
  memset(h, 0, sizeof *h);
  h->threshold = threshold;
  h->window = window;
  h->refractory = refractory;
  h->refr_until = -1;   /* rollout.py: refr_until = -1 */
  return 0;
}

void ls_help_reset_scores(ls_help_t *h) { h->n = 0; }

void ls_help_set_refr_until(ls_help_t *h, int64_t refr_until) { h->refr_until = refr_until; }

double ls_help_push(ls_help_t *h, double score) {
  if (h->n == h->window) {
    memmove(h->s, h->s + 1, (h->window - 1) * sizeof h->s[0]);
    h->n--;
  }
  h->s[h->n++] = score;
  /* np.mean(scores[-window:]): pairwise add.reduce, then / count */
  h->last_sw = ls_te_np_sum(h->s, h->n) / (double)h->n;
  return h->last_sw;
}

int ls_help_decide(ls_help_t *h, int64_t t, double sw) {
  double thr = h->threshold;
  if (thr != thr || thr < 0.0) return 0;   /* no calibrated threshold => never ask */
  if (sw > thr && t >= h->refr_until) {
    h->refr_until = t + (int64_t)h->refractory;
    return 1;
  }
  return 0;
}

int ls_help_step_d(ls_help_t *h, int64_t t, double score, double *sw) {
  double m = ls_help_push(h, score);
  if (sw) *sw = m;
  return ls_help_decide(h, t, m);
}

int ls_help_step(ls_help_t *h, int64_t t, float score, double *sw) { return ls_help_step_d(h, t, (double)score, sw); }

size_t ls_help_sizeof(void) { return sizeof(ls_help_t); }
