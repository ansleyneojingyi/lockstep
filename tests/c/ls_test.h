/* Minimal test harness for Lockstep C unit tests.
 * Each TEST prints one machine-readable line `LSTEST <name> PASS|FAIL` (DEVOPS-2, tools/run_tests.py). */
#ifndef LS_TEST_H
#define LS_TEST_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int ls_t_fail = 0, ls_t_n = 0;
#define CHECK(cond) do { ls_t_n++; if (!(cond)) { ls_t_fail++; \
  fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); } } while (0)
#define CHECK_EQ_INT(a, b) do { long long _a = (long long)(a), _b = (long long)(b); ls_t_n++; if (_a != _b) { \
  ls_t_fail++; fprintf(stderr, "FAIL %s:%d: %s == %s (%lld vs %lld)\n", __FILE__, __LINE__, #a, #b, _a, _b); } } while (0)
#define CHECK_STR(a, b) do { const char *_a = (a), *_b = (b); ls_t_n++; if (strcmp(_a, _b) != 0) { \
  ls_t_fail++; fprintf(stderr, "FAIL %s:%d: \"%s\" != \"%s\"\n", __FILE__, __LINE__, _a, _b); } } while (0)
#define TEST(name) static void name(void)
#define RUN(name) do { int _f0 = ls_t_fail; fflush(stdout); name(); \
  printf("LSTEST %s %s\n", #name, ls_t_fail == _f0 ? "PASS" : "FAIL"); fflush(stdout); } while (0)
#define TEST_DONE() do { printf("%d checks, %d failed\n", ls_t_n, ls_t_fail); return ls_t_fail ? 1 : 0; } while (0)
#endif
