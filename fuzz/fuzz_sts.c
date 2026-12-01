/* libFuzzer harness for the STS parser/codec (REQ-STS-003). SYS owns fuzz/ (DEVOPS-2 proposal).
 *   clang -fsanitize=fuzzer,address,undefined -Icore fuzz/fuzz_sts.c core/sts_proto.c -o fuzz_sts
 * Properties checked (abort on violation):
 *   1. streaming parser and one-shot decoder never read out of bounds (ASan) and agree on the first packet;
 *   2. every decoded packet re-encodes to bytes whose checksum verifies and that decode to the same packet;
 *   3. sensor-frame decoders accept any params buffer without UB.
 * Build with -DLS_FUZZ_STANDALONE to replay files without libFuzzer (Apple clang). */
#include "sts_proto.h"

#include <stdlib.h>
#include <string.h>

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
  ls_sts_parser_t ps;
  ls_sts_parser_init(&ps);
  ls_sts_pkt_t pk, first, one;
  int have_first = 0;
  for (size_t i = 0; i < size; i++) {
    int r = ls_sts_feed(&ps, data[i], &pk);
    if (r != LS_STS_PACKET) continue;
    if (!have_first) { first = pk; have_first = 1; }
    uint8_t out[LS_STS_MAX_PKT];
    size_t n = (pk.id == LS_STS_BROADCAST) ? ls_sts_encode(out, sizeof out, pk.id, pk.instr_or_err, pk.p, pk.n)
                                           : ls_sts_encode_status(out, sizeof out, pk.id, pk.instr_or_err, pk.p, pk.n);
    if (n == 0 && pk.id != 0xFF) abort();
    if (n) {
      ls_sts_pkt_t back; size_t used;
      if (ls_sts_decode(out, n, &back, &used) != LS_STS_PACKET || used != n) abort();
      if (back.id != pk.id || back.instr_or_err != pk.instr_or_err || back.n != pk.n || memcmp(back.p, pk.p, pk.n)) abort();
    }
    ls_tracker_t tr; ls_target_t tg; ls_present_t pr;
    (void)ls_tracker_decode(pk.p, pk.n, &tr);
    (void)ls_target_decode(pk.p, pk.n, &tg);
    (void)ls_present_decode(pk.p, pk.n, &pr);
  }
  /* the one-shot decoder must find the same first packet unless an earlier error interrupted it */
  size_t used = 0;
  int r = ls_sts_decode(data, size, &one, &used);
  if (r == LS_STS_PACKET && have_first) {
    if (one.id != first.id || one.n != first.n || memcmp(one.p, first.p, one.n)) abort();
  }
  if (used > size) abort();
  return 0;
}

#ifdef LS_FUZZ_STANDALONE
#include <stdio.h>
int main(int argc, char **argv) {
  static uint8_t buf[1 << 16];
  for (int i = 1; i < argc; i++) {
    FILE *f = fopen(argv[i], "rb");
    if (!f) continue;
    size_t n = fread(buf, 1, sizeof buf, f);
    fclose(f);
    LLVMFuzzerTestOneInput(buf, n);
  }
  /* plus a deterministic pseudo-random sweep */
  uint32_t s = 1;
  for (int it = 0; it < 200000; it++) {
    size_t n = (size_t)(s % 300);
    for (size_t k = 0; k < n; k++) { s = s * 1664525u + 1013904223u; buf[k] = (uint8_t)((s >> 24) | ((s & 7) == 0 ? 0xFF : 0)); }
    s = s * 1664525u + 1013904223u;
    LLVMFuzzerTestOneInput(buf, n);
  }
  printf("LSTEST fuzz_sts_standalone_sweep PASS\n");
  return 0;
}
#endif
