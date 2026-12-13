/* ls_sincos vs libm (test only uses libm as the reference) + FK sanity. */
#include "ls_test.h"
#include "ls_math.h"
#include "gate.h"
#include <math.h>

/* REQ-GATE-013 deterministic libm-free trig used by the gate FK */
TEST(test_math_sincos_vs_libm) {
  double maxe = 0;
  for (int i = -200000; i <= 200000; i++) {
    double x = i * 1e-4 * 3.7;  /* +-74 rad */
    double s, c;
    ls_sincos(x, &s, &c);
    double es = fabs(s - sin(x)), ec = fabs(c - cos(x));
    if (es > maxe) maxe = es;
    if (ec > maxe) maxe = ec;
  }
  printf("max |err| sincos over +-74 rad: %.3e\n", maxe);
  CHECK(maxe < 1e-13);
  double s, c;
  ls_sincos(NAN, &s, &c); CHECK(s == 0.0 && c == 1.0);
  ls_sincos(0.0, &s, &c); CHECK(s == 0.0 && c == 1.0);
}

/* REQ-GATE-008 FK used by the workspace check matches MuJoCo */
TEST(test_math_fk_matches_mujoco) {
  /* FK at q=0 equals MuJoCo site_xpos of gripperframe (MuJoCo 4.0.1, Menagerie so101.xml, meshes stripped):
   * [0.3913615, -0.00097947, 0.24634518] (printed to 8 significant digits) */
  double q0[6] = {0}, p[3];
  ls_fk_ee(q0, p);
  printf("FK(q=0) = %.8f %.8f %.8f\n", p[0], p[1], p[2]);
  CHECK(fabs(p[0] - 0.3913615) < 1e-6 && fabs(p[1] + 0.00097947) < 1e-7 && fabs(p[2] - 0.24634518) < 1e-7);
  double q1[6] = {0, -1.0, 1.0, 0.5, 0, 0};
  ls_fk_ee(q1, p);
  printf("FK(q1) = %.8f %.8f %.8f\n", p[0], p[1], p[2]);
  CHECK(fabs(p[0] - 0.27001462) < 1e-7 && fabs(p[1] + 0.00097947) < 1e-7 && fabs(p[2] - 0.14035473) < 1e-7);
}

int main(void) {
  RUN(test_math_sincos_vs_libm);
  RUN(test_math_fk_matches_mujoco);
  TEST_DONE();
}
