/* STS / SCS packet codec tests. Golden vectors are the worked examples of the Dynamixel Protocol 1.0
 * e-manual (identical framing/checksum to Feetech SCS/STS) plus the Lockstep tick-protocol frames. */
#include "ls_test.h"
#include "sts_proto.h"
#include "ls_math.h"

static int eqb(const uint8_t *a, const uint8_t *b, size_t n) { return memcmp(a, b, n) == 0; }

/* REQ-STS-001 golden vectors */
TEST(test_sts_golden_vectors) {
  uint8_t out[300];
  size_t n;
  /* PING id 1: FF FF 01 02 01 FB */
  static const uint8_t ping[] = {0xFF, 0xFF, 0x01, 0x02, 0x01, 0xFB};
  n = ls_sts_encode(out, sizeof out, 1, LS_STS_PING, NULL, 0);
  CHECK_EQ_INT(n, 6); CHECK(eqb(out, ping, 6));
  /* READ id1 addr 0x2B len 1: FF FF 01 04 02 2B 01 CC */
  static const uint8_t rd[] = {0xFF, 0xFF, 0x01, 0x04, 0x02, 0x2B, 0x01, 0xCC};
  n = ls_sts_encode_read(out, sizeof out, 1, 0x2B, 1);
  CHECK_EQ_INT(n, 8); CHECK(eqb(out, rd, 8));
  /* WRITE broadcast addr 3 = 1: FF FF FE 04 03 03 01 F6 */
  static const uint8_t wr[] = {0xFF, 0xFF, 0xFE, 0x04, 0x03, 0x03, 0x01, 0xF6};
  uint8_t pw[2] = {0x03, 0x01};
  n = ls_sts_encode(out, sizeof out, 0xFE, LS_STS_WRITE, pw, 2);
  CHECK_EQ_INT(n, 8); CHECK(eqb(out, wr, 8));
  /* status id1 err0 data 0x20: FF FF 01 03 00 20 DB */
  static const uint8_t st[] = {0xFF, 0xFF, 0x01, 0x03, 0x00, 0x20, 0xDB};
  uint8_t ps = 0x20;
  n = ls_sts_encode_status(out, sizeof out, 1, 0, &ps, 1);
  CHECK_EQ_INT(n, 7); CHECK(eqb(out, st, 7));
  /* SYNC_WRITE e-manual example: addr 0x1E len 4, ids 0..3 */
  static const uint8_t sw[] = {0xFF, 0xFF, 0xFE, 0x18, 0x83, 0x1E, 0x04, 0x00, 0x10, 0x00, 0x50, 0x01, 0x01, 0x20,
                               0x02, 0x60, 0x03, 0x02, 0x30, 0x00, 0x70, 0x01, 0x03, 0x20, 0x02, 0x80, 0x03, 0x12};
  static const uint8_t ids4[] = {0, 1, 2, 3};
  static const uint8_t d4[] = {0x10, 0x00, 0x50, 0x01, 0x20, 0x02, 0x60, 0x03, 0x30, 0x00, 0x70, 0x01, 0x20, 0x02, 0x80, 0x03};
  n = ls_sts_encode_sync_write(out, sizeof out, 0x1E, 4, ids4, d4, 4);
  CHECK_EQ_INT(n, sizeof sw); CHECK(eqb(out, sw, sizeof sw));
  /* SYNC_READ addr 0x38 len 8 ids 1,2: FF FF FE 06 82 38 08 01 02 36 */
  static const uint8_t sr2[] = {0xFF, 0xFF, 0xFE, 0x06, 0x82, 0x38, 0x08, 0x01, 0x02, 0x36};
  static const uint8_t ids2[] = {1, 2};
  n = ls_sts_encode_sync_read(out, sizeof out, 0x38, 8, ids2, 2);
  CHECK_EQ_INT(n, sizeof sr2); CHECK(eqb(out, sr2, sizeof sr2));
  /* Lockstep tick SYNC_READ(0x38, 6, ids 1..6): sum = FE+0A+82+38+06+(1+..+6=0x15) = 0x1DD -> ~DD = 22 */
  static const uint8_t ids6[] = {1, 2, 3, 4, 5, 6};
  static const uint8_t srt[] = {0xFF, 0xFF, 0xFE, 0x0A, 0x82, 0x38, 0x06, 1, 2, 3, 4, 5, 6, 0x22};
  n = ls_sts_encode_sync_read(out, sizeof out, LS_REG_PRESENT_POSITION, 6, ids6, 6);
  CHECK_EQ_INT(n, sizeof srt); CHECK(eqb(out, srt, sizeof srt));
  /* tracker READ id 0x20 addr 0 len 22: 20+04+02+00+16 = 0x3C -> C3 */
  static const uint8_t rtr[] = {0xFF, 0xFF, 0x20, 0x04, 0x02, 0x00, 0x16, 0xC3};
  n = ls_sts_encode_read(out, sizeof out, LS_ID_TRACKER, 0, LS_TRACKER_LEN);
  CHECK_EQ_INT(n, 8); CHECK(eqb(out, rtr, 8));
  /* goals all 2048 (0x0800): LEN = 2+6*3+2 = 22 (0x16); sum = FE+16+83+2A+02+(1..6=21)+6*8=0x30 -> */
  uint16_t g[6] = {2048, 2048, 2048, 2048, 2048, 2048};
  n = ls_sts_encode_goals(out, sizeof out, g);
  CHECK_EQ_INT(n, 26);
  { unsigned s = 0xFE + 0x16 + 0x83 + 0x2A + 0x02 + 21 + 6 * 0x08; CHECK_EQ_INT(out[25], (uint8_t)~s); }
  CHECK_EQ_INT(out[7], 1); CHECK_EQ_INT(out[8], 0x00); CHECK_EQ_INT(out[9], 0x08);

}

/* REQ-STS-001 REQ-STS-002 decoder roundtrip, resync, checksum/length errors, bounds */
TEST(test_sts_decoder) {
  uint8_t out[300];
  static const uint8_t st[] = {0xFF, 0xFF, 0x01, 0x03, 0x00, 0x20, 0xDB};
  static const uint8_t ids4[] = {0, 1, 2, 3};
  static const uint8_t d4[] = {0x10, 0x00, 0x50, 0x01, 0x20, 0x02, 0x60, 0x03, 0x30, 0x00, 0x70, 0x01, 0x20, 0x02, 0x80, 0x03};
  uint8_t sw[64]; size_t swn = ls_sts_encode_sync_write(sw, sizeof sw, 0x1E, 4, ids4, d4, 4);
  ls_sts_pkt_t pk; size_t used;
  CHECK_EQ_INT(ls_sts_decode(sw, swn, &pk, &used), LS_STS_PACKET);
  CHECK_EQ_INT(used, swn); CHECK_EQ_INT(pk.id, 0xFE); CHECK_EQ_INT(pk.instr_or_err, 0x83); CHECK_EQ_INT(pk.n, 22);
  uint8_t noisy[64] = {0x00, 0xFF, 0x13, 0xFF, 0xFF, 0xFF};
  memcpy(noisy + 6, st + 2, sizeof st - 2);           /* FF FF FF 01 03 00 20 DB after junk */
  CHECK_EQ_INT(ls_sts_decode(noisy, 6 + sizeof st - 2, &pk, &used), LS_STS_PACKET);
  CHECK_EQ_INT(pk.id, 1); CHECK_EQ_INT(pk.n, 1); CHECK_EQ_INT(pk.p[0], 0x20);
  uint8_t bad[7]; memcpy(bad, st, 7); bad[6] ^= 0x01;
  CHECK_EQ_INT(ls_sts_decode(bad, 7, &pk, &used), LS_STS_E_CHECKSUM);
  uint8_t badlen[] = {0xFF, 0xFF, 0x01, 0x01, 0x00};
  CHECK_EQ_INT(ls_sts_decode(badlen, sizeof badlen, &pk, &used), LS_STS_E_LEN);
  CHECK_EQ_INT(ls_sts_decode(st, 5, &pk, &used), LS_STS_NEED_MORE);
  ls_sts_parser_t P; ls_sts_parser_init(&P);
  int got = 0;
  for (int rep = 0; rep < 3; rep++)
    for (size_t i = 0; i < swn; i++) if (ls_sts_feed(&P, sw[i], &pk) == LS_STS_PACKET) got++;
  CHECK_EQ_INT(got, 3);
  /* every single-bit corruption of a status packet body is detected (or resyncs, never a wrong packet) */
  int wrong = 0;
  for (size_t byte = 2; byte < sizeof st; byte++)
    for (int bit = 0; bit < 8; bit++) {
      uint8_t c[7]; memcpy(c, st, 7); c[byte] ^= (uint8_t)(1u << bit);
      if (ls_sts_decode(c, 7, &pk, &used) == LS_STS_PACKET && (pk.id != 1 || pk.p[0] != 0x20)) wrong++;
      if (ls_sts_decode(c, 7, &pk, &used) == LS_STS_PACKET && pk.id == 1 && pk.n == 1 && pk.p[0] == 0x20) wrong++;
    }
  CHECK_EQ_INT(wrong, 0);
  /* encoder bounds */
  CHECK_EQ_INT(ls_sts_encode(out, 5, 1, LS_STS_PING, NULL, 0), 0);
  CHECK_EQ_INT(ls_sts_encode(out, sizeof out, 0xFF, LS_STS_PING, NULL, 0), 0);
  uint8_t big[254] = {0};
  CHECK_EQ_INT(ls_sts_encode(out, sizeof out, 1, LS_STS_WRITE, big, 254), 0);
  CHECK_EQ_INT(ls_sts_encode(out, sizeof out, 1, LS_STS_WRITE, big, 253), 259);
  CHECK_EQ_INT(ls_sts_decode(out, 259, &pk, &used), LS_STS_PACKET); CHECK_EQ_INT(pk.n, 253);

}

/* REQ-STS-001 units, sign-magnitude registers, sensor frames */
TEST(test_sts_units_and_frames) {
  CHECK_EQ_INT(ls_rad_to_ticks(0.0), 2048);
  CHECK_EQ_INT(ls_rad_to_ticks(3.14159265358979), 4095);   /* 4096 clamps */
  CHECK_EQ_INT(ls_rad_to_ticks(-3.14159265358979), 0);
  CHECK_EQ_INT(ls_rad_to_ticks(1.0), 2700);                 /* 2048 + 651.898.. = 2699.9 -> 2700 */
  CHECK_EQ_INT(ls_rad_to_ticks(-1.0), 1396);                /* 1396.1 -> 1396 */
  CHECK_EQ_INT(ls_rad_to_ticks(0.5 / LS_TICKS_PER_RAD), 2048 + (ls_rint(0.5 / LS_TICKS_PER_RAD * LS_TICKS_PER_RAD) != 0.0));
  CHECK(ls_rint(0.5) == 0.0 && ls_rint(1.5) == 2.0 && ls_rint(2.5) == 2.0 && ls_rint(-0.5) == 0.0 && ls_rint(-1.5) == -2.0);
  CHECK(ls_rint(2.4999) == 2.0 && ls_rint(-2.6) == -3.0 && ls_rint(7.0) == 7.0);
  for (int t = 0; t < 4096; t++) CHECK_EQ_INT(ls_rad_to_ticks(ls_ticks_to_rad((uint16_t)t)), t);
  /* sign-magnitude */
  CHECK_EQ_INT(ls_sm_decode(0x8005, 15), -5); CHECK_EQ_INT(ls_sm_decode(0x0005, 15), 5);
  CHECK_EQ_INT(ls_sm_decode(0x0405, 10), -5); CHECK_EQ_INT(ls_sm_encode(-5, 10), 0x0405);
  CHECK_EQ_INT(ls_sm_encode(-5000, 10), 0x07FF);
  for (int v = -1023; v <= 1023; v++) CHECK_EQ_INT(ls_sm_decode(ls_sm_encode(v, 10), 10), v);
  /* tracker roundtrip */
  ls_tracker_t tr, tr2;
  memset(&tr, 0, sizeof tr); memset(&tr2, 0, sizeof tr2);
  tr.x_um = -123456; tr.y_um = 7; tr.z_um = 2000000; tr.qw = 32767; tr.qx = -1; tr.qy = -32767; tr.qz = 5;
  tr.valid = 1; tr.seq = 200;
  uint8_t tb[22];
  CHECK_EQ_INT(ls_tracker_encode(tb, sizeof tb, &tr), 22);
  CHECK_EQ_INT(ls_tracker_decode(tb, 22, &tr2), 0);
  CHECK(memcmp(&tr, &tr2, sizeof tr) == 0);
  CHECK_EQ_INT(tb[0], 0xC0); CHECK_EQ_INT(tb[1], 0x1D); CHECK_EQ_INT(tb[2], 0xFE); CHECK_EQ_INT(tb[3], 0xFF);
  CHECK_EQ_INT(ls_tracker_decode(tb, 21, &tr2), -1);
  ls_present_t pr = {3000, -120, -300}, pr2; uint8_t pb[6];
  ls_present_encode(pb, 6, &pr); CHECK_EQ_INT(ls_present_decode(pb, 6, &pr2), 0);
  CHECK(pr2.pos == 3000 && pr2.speed == -120 && pr2.load == -300);
  CHECK_EQ_INT(pb[3], 0x80);
}

int main(void) {
  RUN(test_sts_golden_vectors);
  RUN(test_sts_decoder);
  RUN(test_sts_units_and_frames);
  TEST_DONE();
}
