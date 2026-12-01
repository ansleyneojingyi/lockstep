/* console_cli — human / oracle console for rt-core (SYS).
 *
 *   console_cli [--run-dir DIR] [--token-file F | --no-token] take|release|quarantine|status|loghead
 *   console_cli ... cmd q0 q1 q2 q3 q4 q5          (joint targets, rad; only in HUMAN mode)
 *   console_cli ... resolve resume|corrected|abort
 *   console_cli ... --json        JSON lines on stdin, one reply line per request on stdout:
 *        {"op":"take"} {"op":"cmd","q":[...6]} {"op":"release"} {"op":"resolve","res":"resume"}
 *        {"op":"quarantine"} {"op":"status"} {"op":"loghead"}
 * Takeover permission: host-shim presents <run>/takeover.token; QNX: secpol class lockstep{takeover} + ability
 * lockstep/takeover of the console process. Without it every takeover op returns NOT_PERMITTED.
 * Exit code (single command): 0 accepted, 1 rejected, 2 usage, 3 cannot connect. */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "gate.h"
#include "plat.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *run_dir;
static const char *token_file;
static int no_token;
static int tk_h = -1, st_h = -1, tk_auth_rc = -2;

static void usage(void) {
  fprintf(stderr, "usage: console_cli [--run-dir DIR] [--token-file F | --no-token] "
                  "(take|release|quarantine|status|loghead|cmd q0..q5|resolve resume|corrected|abort | --json)\n");
  exit(2);
}

static int ensure_tk(void) {
  if (tk_h >= 0) return 0;
  tk_h = ls_plat_connect(run_dir, LS_SVC_TAKEOVER);
  if (tk_h < 0) return -1;
  tk_auth_rc = no_token ? -1 : ls_plat_auth(tk_h, run_dir, token_file);
  return 0;
}

static int print_reply(const char *op, int rc, int err, const ls_reply_t *r) {
  if (rc != 0) {
    printf("{\"ok\":false,\"op\":\"%s\",\"error\":\"%s\"}\n", op, strerror(err));
    fflush(stdout);
    return 3;
  }
  printf("{\"ok\":%s,\"op\":\"%s\",\"code\":%d,\"reason\":\"%s\",\"resolution\":\"%s\"}\n", r->status == 0 ? "true" : "false",
         op, r->status, ls_reason_name(r->reason), ls_resolution_name(r->resolution));
  fflush(stdout);
  return r->status == 0 ? 0 : 1;
}

static int do_takeover(const char *opname, uint32_t op, uint32_t arg, const float *q) {
  if (ensure_tk() != 0) { int e = errno; ls_reply_t z = {0, 0, 0}; return print_reply(opname, -1, e, &z); }
  ls_takeover_msg_t m;
  memset(&m, 0, sizeof m);
  m.op = op; m.arg = arg;
  if (q) memcpy(m.a, q, sizeof m.a);
  ls_reply_t r = {0, 0, 0};
  size_t rl = 0; int32_t st = 0;
  int rc = ls_plat_send(tk_h, LS_MSG_TAKEOVER, 0, &m, sizeof m, &r, sizeof r, &rl, &st);
  int e = errno;
  if (rc != 0) { ls_plat_close(tk_h); tk_h = -1; }
  return print_reply(opname, rc, e, &r);
}

static int do_status(uint16_t type) {
  if (st_h < 0) st_h = ls_plat_connect(run_dir, LS_SVC_STATUS);
  if (st_h < 0) { printf("{\"ok\":false,\"op\":\"status\",\"error\":\"%s\"}\n", strerror(errno)); fflush(stdout); return 3; }
  char buf[LS_FRAME_MAX + 1];
  size_t rl = 0; int32_t st = 0;
  if (ls_plat_send(st_h, type, 0, NULL, 0, buf, LS_FRAME_MAX, &rl, &st) != 0) {
    printf("{\"ok\":false,\"op\":\"status\",\"error\":\"%s\"}\n", strerror(errno));
    fflush(stdout);
    ls_plat_close(st_h); st_h = -1;
    return 3;
  }
  buf[rl] = '\0';
  fputs(buf, stdout);
  if (rl == 0 || buf[rl - 1] != '\n') fputc('\n', stdout);
  fflush(stdout);
  return 0;
}

static uint32_t res_code(const char *s) {
  if (!s) return 0;
  if (!strcmp(s, "resume") || !strcmp(s, "RESUME")) return LS_RES_RESUME;
  if (!strcmp(s, "corrected") || !strcmp(s, "CORRECTED")) return LS_RES_CORRECTED;
  if (!strcmp(s, "abort") || !strcmp(s, "ABORT")) return LS_RES_ABORT;
  return 0;
}

/* ---- tiny JSON field readers (flat objects only) ---- */
static const char *jfind(const char *line, const char *key) {
  char pat[64];
  snprintf(pat, sizeof pat, "\"%s\"", key);
  const char *k = strstr(line, pat);
  if (!k) return NULL;
  k = strchr(k + strlen(pat), ':');
  if (!k) return NULL;
  k++;
  while (*k == ' ' || *k == '\t') k++;
  return k;
}
static int jstr(const char *line, const char *key, char *out, size_t cap) {
  const char *v = jfind(line, key);
  if (!v || *v != '"') return -1;
  v++;
  size_t n = 0;
  while (*v && *v != '"' && n + 1 < cap) out[n++] = *v++;
  out[n] = '\0';
  return 0;
}
static int jfloats(const char *line, const char *key, float *out, int n) {
  const char *v = jfind(line, key);
  if (!v || *v != '[') return -1;
  v++;
  for (int i = 0; i < n; i++) {
    char *end;
    double d = strtod(v, &end);
    if (end == v) return -1;
    out[i] = (float)d;
    v = end;
    while (*v == ' ' || *v == ',') v++;
  }
  return 0;
}

static int run_op(const char *op, const char *res, const float *q) {
  if (!strcmp(op, "take")) return do_takeover(op, LS_OP_TAKE, 0, NULL);
  if (!strcmp(op, "release")) return do_takeover(op, LS_OP_RELEASE, 0, NULL);
  if (!strcmp(op, "quarantine")) return do_takeover(op, LS_OP_QUARANTINE, 0, NULL);
  if (!strcmp(op, "cmd")) {
    if (!q) { printf("{\"ok\":false,\"op\":\"cmd\",\"error\":\"missing q\"}\n"); fflush(stdout); return 2; }
    return do_takeover(op, LS_OP_CMD, 0, q);
  }
  if (!strcmp(op, "resolve")) {
    uint32_t r = res_code(res);
    if (!r) { printf("{\"ok\":false,\"op\":\"resolve\",\"error\":\"res must be resume|corrected|abort\"}\n"); fflush(stdout); return 2; }
    return do_takeover(op, LS_OP_RESOLVE, r, NULL);
  }
  if (!strcmp(op, "status")) return do_status(LS_MSG_STATUS);
  if (!strcmp(op, "loghead")) return do_status(LS_MSG_LOGHEAD);
  printf("{\"ok\":false,\"op\":\"%s\",\"error\":\"unknown op\"}\n", op);
  fflush(stdout);
  return 2;
}

int main(int argc, char **argv) {
  run_dir = ls_plat_default_run_dir();
  int json = 0, i = 1;
  for (; i < argc; i++) {
    if (!strcmp(argv[i], "--run-dir") && i + 1 < argc) run_dir = argv[++i];
    else if (!strcmp(argv[i], "--token-file") && i + 1 < argc) token_file = argv[++i];
    else if (!strcmp(argv[i], "--no-token")) no_token = 1;
    else if (!strcmp(argv[i], "--json")) json = 1;
    else break;
  }
  if (json) {
    char line[4096];
    int last = 0;
    while (fgets(line, sizeof line, stdin)) {
      char op[32] = "", res[32] = "";
      float q[LS_NJ];
      if (jstr(line, "op", op, sizeof op) != 0) { if (line[0] != '\n') { printf("{\"ok\":false,\"error\":\"missing op\"}\n"); fflush(stdout); } continue; }
      if (jstr(line, "res", res, sizeof res) != 0) jstr(line, "arg", res, sizeof res);
      int hq = jfloats(line, "q", q, LS_NJ) == 0;
      last = run_op(op, res, hq ? q : NULL);
    }
    (void)last;
    return 0;
  }
  if (i >= argc) usage();
  const char *op = argv[i];
  if (!strcmp(op, "cmd")) {
    if (argc - i - 1 != LS_NJ) usage();
    float q[LS_NJ];
    for (int j = 0; j < LS_NJ; j++) q[j] = (float)atof(argv[i + 1 + j]);
    return run_op(op, NULL, q);
  }
  if (!strcmp(op, "resolve")) return run_op(op, i + 1 < argc ? argv[i + 1] : NULL, NULL);
  return run_op(op, NULL, NULL);
}
