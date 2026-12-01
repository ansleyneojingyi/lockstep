/* SHA-256 FIPS 180-4 / NIST CAVS example vectors. */
#include "ls_test.h"
#include "sha256.h"

static void hx(const void *d, size_t n, char *o) { uint8_t h[32]; ls_sha256(d, n, h); ls_hex(h, 32, o); }

/* REQ-LOG-001 hash primitive: NIST example vectors */
TEST(test_sha256_nist_vectors) {
  char o[65];
  hx("", 0, o); CHECK_STR(o, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  hx("abc", 3, o); CHECK_STR(o, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  const char *m2 = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
  hx(m2, strlen(m2), o); CHECK_STR(o, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
  const char *m3 = "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";
  hx(m3, strlen(m3), o); CHECK_STR(o, "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1");
  /* one million 'a', fed in uneven pieces */
  ls_sha256_t c; ls_sha256_init(&c);
  static char a[1000]; memset(a, 'a', sizeof a);
  size_t left = 1000000, step = 1;
  while (left) { size_t k = step < left ? step : left; if (k > sizeof a) k = sizeof a; ls_sha256_update(&c, a, k); left -= k; step = step * 3 + 1; if (step > 997) step = 1; }
  uint8_t h[32]; ls_sha256_final(&c, h); ls_hex(h, 32, o);
  CHECK_STR(o, "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0");
  uint8_t back[32]; CHECK_EQ_INT(ls_unhex(o, back, 32), 0); CHECK(memcmp(back, h, 32) == 0);
  CHECK_EQ_INT(ls_unhex("zz", back, 1), -1);
}

int main(void) {
  RUN(test_sha256_nist_vectors);
  TEST_DONE();
}
