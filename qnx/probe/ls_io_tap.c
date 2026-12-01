/* ls_io_tap.c — Lockstep QNX lane (QNX-SEC): record the policy's whole message interface, no timing.
 *
 * `policy_io` (built by qnx/build.sh) is runtime/policy_main.c compiled UNCHANGED with -Dls_plat_send=ls_tap_send and
 * linked with this file, so every MsgSend the policy makes goes through ls_tap_send(): it calls the real
 * ls_plat_send() and prints one line to the policy's stdout
 *
 *   IO <n> <type> <subtype> <ret> <errno> <status> <request hex|-> <reply hex|->
 *
 * i.e. the policy's inputs (OBS replies = bus-quantised observations as rt_core published them, ACT/HELP replies)
 * and its outputs (OBS after_tick, ACT chunks, HELP messages) as raw bytes. Nothing time-related is recorded (no
 * clock is read here). qnx/io_agreement.py replays the inputs through the host C build of the same policy_main.c
 * (qnx/probe/ls_io_replay.c) and compares the outputs byte for byte.
 * SPDX-License-Identifier: Apache-2.0 */
#include "plat.h"

#include <errno.h>
#include <stdio.h>

int ls_tap_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                size_t *rlen, int32_t *rstatus);

static unsigned long g_n;

static void hex(const void *p, size_t n) {
  const unsigned char *b = (const unsigned char *)p;
  if (!p || n == 0) { fputc('-', stdout); return; }
  for (size_t i = 0; i < n; i++) printf("%02x", b[i]);
}

int ls_tap_send(int h, uint16_t type, uint16_t subtype, const void *msg, size_t len, void *reply, size_t rcap,
                size_t *rlen, int32_t *rstatus) {
  size_t rl = 0;
  int32_t st = 0;
  int ret = ls_plat_send(h, type, subtype, msg, len, reply, rcap, &rl, &st);
  int e = ret == 0 ? 0 : errno;
  printf("IO %lu %u %u %d %d %d ", ++g_n, (unsigned)type, (unsigned)subtype, ret, e, (int)st);
  hex(msg, len);
  fputc(' ', stdout);
  hex(reply, ret == 0 ? rl : 0);
  fputc('\n', stdout);
  fflush(stdout);
  if (rlen) *rlen = rl;
  if (rstatus) *rstatus = st;
  errno = e;
  return ret;
}
