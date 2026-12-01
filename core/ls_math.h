/* Deterministic, libm-free sin/cos for FK in the gate (bit-identical on every IEEE-754 platform when
 * built with -ffp-contract=off). Accuracy ~1e-15 abs for |x| < 1e6; inputs outside +-1e6 return 0. */
#ifndef LS_MATH_H
#define LS_MATH_H

static inline long long ls_round_ll(double x) { return (long long)(x < 0.0 ? x - 0.5 : x + 0.5); }

/* Round half to even (== numpy.rint / IEEE default rounding) for |x| < 2^52. */
static inline double ls_rint(double x) {
  long long ti = (long long)x;            /* truncation toward zero */
  double t = (double)ti, f = x - t;       /* exact for |x| < 2^52 */
  if (f > 0.5 || (f == 0.5 && (ti & 1))) t += 1.0;
  else if (f < -0.5 || (f == -0.5 && (ti & 1))) t -= 1.0;
  return t;
}

/* sin & cos on [-pi/4, pi/4] via Taylor series (terms to x^17 / x^16) */
static inline void ls__sincos_kernel(double r, double *s, double *c) {
  double r2 = r * r;
  double ps = 1.0 / 355687428096000.0;          /* 1/17! */
  ps = ps * r2 - 1.0 / 1307674368000.0;         /* 1/15! */
  ps = ps * r2 + 1.0 / 6227020800.0;            /* 1/13! */
  ps = ps * r2 - 1.0 / 39916800.0;              /* 1/11! */
  ps = ps * r2 + 1.0 / 362880.0;                /* 1/9! */
  ps = ps * r2 - 1.0 / 5040.0;
  ps = ps * r2 + 1.0 / 120.0;
  ps = ps * r2 - 1.0 / 6.0;
  *s = r + r * r2 * ps;
  double pc = 1.0 / 20922789888000.0;           /* 1/16! */
  pc = pc * r2 - 1.0 / 87178291200.0;           /* 1/14! */
  pc = pc * r2 + 1.0 / 479001600.0;             /* 1/12! */
  pc = pc * r2 - 1.0 / 3628800.0;               /* 1/10! */
  pc = pc * r2 + 1.0 / 40320.0;
  pc = pc * r2 - 1.0 / 720.0;
  pc = pc * r2 + 1.0 / 24.0;
  pc = pc * r2 - 0.5;
  *c = 1.0 + r2 * pc;
}

static inline void ls_sincos(double x, double *s, double *c) {
  if (!(x > -1e6 && x < 1e6)) { *s = 0.0; *c = 1.0; return; } /* also catches NaN */
  /* reduce by multiples of pi/2 (Cody-Waite, 3-part pi/2) */
  const double inv_pio2 = 6.36619772367581382433e-01;
  const double p1 = 1.57079632673412561417e+00, p2 = 6.07710050650619224932e-11,
               p3 = 2.02226624879595063154e-21;
  long long k = ls_round_ll(x * inv_pio2);
  double kd = (double)k;
  double r = ((x - kd * p1) - kd * p2) - kd * p3;
  double sr, cr;
  ls__sincos_kernel(r, &sr, &cr);
  switch ((int)(k & 3)) {
    case 0: *s = sr; *c = cr; break;
    case 1: *s = cr; *c = -sr; break;
    case 2: *s = -sr; *c = -cr; break;
    default: *s = -cr; *c = sr; break;
  }
}

#endif /* LS_MATH_H */
