/* Canonical JSON + hash chain tests. Golden values computed with Python:
 *   json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
 *   hashlib.sha256(b"LSv1\0" + prev + canon).hexdigest()                                  */
#include "ls_test.h"
#include "chain.h"
#include "sha256.h"

/* REQ-LOG-001 canonical JSON matches Python's canonical form */
TEST(test_chain_canonical_json) {
  ls_jobj_t o; char out[512];
  ls_jobj_init(&o);
  ls_jobj_int(&o, "zeta", -42);
  ls_jobj_str(&o, "a", "q\"\\\n\x01\x7f\t");
  ls_jobj_bool(&o, "B", 1);
  ls_jobj_null(&o, "_n");
  int64_t v[3] = {0, -9223372036854775807LL - 1, 9223372036854775807LL};
  ls_jobj_ints(&o, "arr", v, 3);
  ls_jobj_t e; ls_jobj_init(&e);
  ls_jobj_obj(&o, "empty", &e);
  CHECK(ls_jobj_write(&o, out, sizeof out) > 0);
  CHECK_STR(out, "{\"B\":true,\"_n\":null,\"a\":\"q\\\"\\\\\\n\\u0001\\u007f\\t\",\"arr\":[0,-9223372036854775808,9223372036854775807],\"empty\":{},\"zeta\":-42}");
  /* errors: duplicate key, non-ASCII, bad key, capacity */
  ls_jobj_init(&o); ls_jobj_int(&o, "k", 1); ls_jobj_int(&o, "k", 2);
  CHECK_EQ_INT(ls_jobj_write(&o, out, sizeof out), 0);
  ls_jobj_init(&o); ls_jobj_str(&o, "k", "\xc3\xa9");
  CHECK_EQ_INT(ls_jobj_write(&o, out, sizeof out), 0);
  ls_jobj_init(&o); ls_jobj_int(&o, "bad\"key", 1);
  CHECK_EQ_INT(ls_jobj_write(&o, out, sizeof out), 0);
  ls_jobj_init(&o); ls_jobj_int(&o, "k", 123456);
  CHECK_EQ_INT(ls_jobj_write(&o, out, 8), 0);
  CHECK(ls_jobj_write(&o, out, 13) == 12);
  ls_jobj_init(&o);
  for (int i = 0; i < LS_JOBJ_MAX_MEMBERS + 1; i++) { char k[8]; snprintf(k, sizeof k, "k%02d", i); ls_jobj_int(&o, k, i); }
  CHECK_EQ_INT(ls_jobj_write(&o, out, sizeof out), 0);
}

/* REQ-LOG-001 hash chain golden values and linkage */
TEST(test_chain_golden_and_linkage) {
  ls_chain_t c; ls_chain_init(&c);
  char line[1024];
  size_t n = ls_chain_record(&c, 0, "BOOT", "HOLD", "OK", NULL, NULL, line, sizeof line);
  CHECK(n > 0);
  CHECK_STR(line, "{\"decision\":{},\"h\":\"0a5cd25b2665f58bdb12f37675b3467c81107204be9ed2a9259758107ac47289\",\"inputs\":{},"
                  "\"kind\":\"BOOT\",\"mode\":\"HOLD\",\"prev\":\"0000000000000000000000000000000000000000000000000000000000000000\","
                  "\"reason\":\"OK\",\"seq\":0,\"tick\":0}\n");
  ls_jobj_t in, dec; ls_jobj_init(&in); ls_jobj_init(&dec);
  ls_jobj_int(&in, "score_e6", 1234);
  int64_t q[2] = {-1, 2}; ls_jobj_ints(&in, "q_urad", q, 2);
  ls_jobj_bool(&dec, "held", 1);
  n = ls_chain_record(&c, 7, "HELP", "HELP", "OK", &in, &dec, line, sizeof line);
  CHECK(n > 0);
  CHECK(strstr(line, "\"h\":\"cec704b051f92736cd6bdcb8d05c5d01ee871f4b401384441f947c0f5664b011\"") != NULL);
  CHECK(strstr(line, "\"prev\":\"0a5cd25b2665f58bdb12f37675b3467c81107204be9ed2a9259758107ac47289\"") != NULL);
  CHECK_EQ_INT(c.seq, 2);
  /* determinism: a second chain fed the same records produces identical bytes */
  ls_chain_t c2; ls_chain_init(&c2); char l2[1024];
  ls_chain_record(&c2, 0, "BOOT", "HOLD", "OK", NULL, NULL, l2, sizeof l2);
  ls_chain_record(&c2, 7, "HELP", "HELP", "OK", &in, &dec, l2, sizeof l2);
  CHECK_STR(line, l2);
  CHECK(memcmp(c.prev, c2.prev, 32) == 0);
  /* failure leaves chain untouched */
  ls_chain_t before = c;
  CHECK_EQ_INT(ls_chain_record(&c, 8, "MODE", "HOLD", "OK", NULL, NULL, line, 16), 0);
  CHECK(c.seq == before.seq && memcmp(c.prev, before.prev, 32) == 0);
}

int main(void) {
  RUN(test_chain_canonical_json);
  RUN(test_chain_golden_and_linkage);
  TEST_DONE();
}
