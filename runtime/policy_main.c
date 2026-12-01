/* policy — learned policy process (SYS; temporal ensembling + windowed help by RT-ML, ML-1 items 2 & 6).
 * Plain-C MLP ensemble (core/mlp.c) over ls_obs_t from rt-core, executed exactly like ml/rollout.py:
 *
 *   policy --weights F.lsw [--calib calib.json | --threshold X] [--run-dir DIR] [--mode policy|ghost]
 *          [--te-m M] [--te-mode te|latest] [--window N] [--no-help] [--help-cooldown N] [--max-ticks N]
 *          [--no-confine]
 *
 * Per observed tick t: mean chunk A_t = ls_mlp_forward(obs) (absolute rad, ML-1 item 1) -> ACT temporal ensembling
 *   over the chunks covering t..t+H-1 (core/temporal_ens.c, w_i = exp(-m*i), i = 0 oldest; m from --te-m, else
 *   calib.json "te_m", else -0.5) -> the ensembled plan for t..t+H-1 is sent as the action chunk (base_tick t; row 0
 *   is the executed a_t, later rows are the fallback if a tick is missed). Each sent target is saturated to the
 *   MJCF joint range (LS_KIN_QMIN/QMAX) — the same saturation the plant applies to ctrl in sim/env.py, which is
 *   what ML's in-process numbers include; the policy's gripper "squeeze" targets lie up to ~0.1 rad below the
 *   gripper range and rt-core's gate hard-rejects targets > 0.05 rad outside it. --no-range-clip sends the raw
 *   ensembled targets (rt-core's gate checks every row either way).
 * Help (calib.json "threshold", "window", "refractory"): sw = mean of the last `window` per-tick §5 scores; ask
 *   when sw > threshold, rt-core is in POLICY and t >= refractory end. After a HELP is resolved, or after rt-core
 *   was in HUMAN/HELP, the ensembler and the score window are cleared (rollout.py: empty buffer after takeover)
 *   and the refractory period restarts at the first tick the policy acts again.
 *
 * mode policy: connects to <run>/cmd (QNX /dev/lockstep/cmd), sends one action chunk per observed tick; when the
 *   windowed help score exceeds the calibrated threshold it sends a HELP message (score field = windowed score)
 *   and stays REPLY-blocked until the console resolves it (held reply).
 * Learned help head (HELP-IQ, core/help_head.c): with --help-head F.lsh, or by default when a help_head.lsh sits next
 *   to --calib, the ask decision is `logit > threshold` (threshold stored in the .lsh) of a tiny MLP over
 *   [normalised policy input x, task tick / 400, sw/(1+sw)], where task tick = ticks since the task target
 *   appeared (a new target = a new task); same refractory rule. --no-help-head keeps the ensemble rule. The HELP
 *   score field then carries the head logit. Bit-exact with ml/help_head.py (tests/py/test_helpiq_parity.py).
 *   An LSHELP02 head also carries a deadline D (hybrid "deadline OR head", EVAL-2): it also asks, once per task, at
 *   the first eligible tick with task tick >= D (evalx/shadow.py applies the identical rule).
 *   An LSHELP03 head in AND mode ("deadline AND recoverable", evalx/preregistration_v2.yaml) asks only at an eligible
 *   tick with task tick in [D, D + window] and logit > threshold, at most once per task ("trigger":"deadline_gate");
 *   if the window passes without an ask while the task is still running it prints one
 *   {"event":"needs_reset",...} line instead (no HELP message, the policy keeps control; the predicted verdict is
 *   TOO_LATE: a takeover is not expected to rescue this task).
 * mode ghost: connects only to <run>/ghost; proposals are checked and counted by rt-core, never actuated.
 * After connecting, the process confines itself (no new connections: bus, takeover, network).
 * stdout: one JSON line per notable event ({"event":"ready"...}, {"event":"help"...}, {"event":"exit"...}). */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "help_head.h"
#include "mlp.h"
#include "plat.h"
#include "so101_kin.h"
#include "temporal_ens.h"

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void usage(void) {
  fprintf(stderr, "usage: policy --weights F.lsw [--calib calib.json | --threshold X] [--run-dir DIR]\n"
                  "              [--mode policy|ghost] [--te-m M] [--te-mode te|latest] [--window N] [--no-range-clip]\n"
                  "              [--no-help] [--help-cooldown N] [--max-ticks N] [--no-confine]\n"
                  "              [--help-head F.lsh | --no-help-head]\n");
  exit(2);
}

static void *read_file(const char *path, size_t *len) {
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
  long n = ftell(f);
  if (n < 0 || fseek(f, 0, SEEK_SET) != 0) { fclose(f); return NULL; }
  void *b = malloc((size_t)n + 1u);   /* malloc is suitably aligned for float */
  if (b && fread(b, 1, (size_t)n, f) != (size_t)n) { free(b); b = NULL; }
  fclose(f);
  if (b) { ((char *)b)[n] = '\0'; *len = (size_t)n; }
  return b;
}

/* minimal extraction of the first top-level "<key>": <number> from calib.json (CONTRACTS §5, ML-1 item 6).
 * ml/calibrate.py writes the scalar keys threshold, window, refractory, te_m before any nested object. */
static int json_number(const char *text, const char *key, double *out) {
  char pat[64];
  int pl = snprintf(pat, sizeof pat, "\"%s\"", key);
  if (pl <= 0 || (size_t)pl >= sizeof pat) return -1;
  const char *k = strstr(text, pat);
  if (!k) return -1;
  k = strchr(k + pl, ':');
  if (!k) return -1;
  char *end;
  double v = strtod(k + 1, &end);   /* correctly rounded, same double as Python's float() */
  if (end == k + 1) return -1;
  *out = v;
  return 0;
}

int main(int argc, char **argv) {
  const char *help_head = NULL;
  int use_head = 1, thr_cli = 0;   /* an explicit --threshold keeps the ensemble rule unless --help-head is given */
  const char *weights = NULL, *calib = NULL, *run_dir = ls_plat_default_run_dir(), *mode = "policy";
  double thr = -1.0, te_m = -0.5, v;
  int help_enabled = 1, confine = 1, range_clip = 1, te_mode = LS_TE_MODE_TE, have_te_m = 0, have_cooldown = 0, have_window = 0;
  uint32_t cooldown_ticks = 20, max_ticks = 0, window = 3;
  const char *te_m_src = "default";
  for (int i = 1; i < argc; i++) {
    const char *a = argv[i];
#define NEXT() (i + 1 < argc ? argv[++i] : (usage(), ""))
    if (!strcmp(a, "--weights")) weights = NEXT();
    else if (!strcmp(a, "--calib")) calib = NEXT();
    else if (!strcmp(a, "--threshold")) { thr = atof(NEXT()); thr_cli = 1; }
    else if (!strcmp(a, "--run-dir")) run_dir = NEXT();
    else if (!strcmp(a, "--mode")) mode = NEXT();
    else if (!strcmp(a, "--no-help")) help_enabled = 0;
    else if (!strcmp(a, "--help-cooldown")) { cooldown_ticks = (uint32_t)atoi(NEXT()); have_cooldown = 1; }
    else if (!strcmp(a, "--te-m")) { te_m = strtod(NEXT(), NULL); have_te_m = 1; te_m_src = "cli"; }
    else if (!strcmp(a, "--te-mode")) {
      const char *tm = NEXT();
      if (!strcmp(tm, "te")) te_mode = LS_TE_MODE_TE;
      else if (!strcmp(tm, "latest")) te_mode = LS_TE_MODE_LATEST;
      else usage();
    }
    else if (!strcmp(a, "--window")) { window = (uint32_t)atoi(NEXT()); have_window = 1; }
    else if (!strcmp(a, "--max-ticks")) max_ticks = (uint32_t)atoi(NEXT());
    else if (!strcmp(a, "--no-confine")) confine = 0;
    else if (!strcmp(a, "--no-range-clip")) range_clip = 0;
    else if (!strcmp(a, "--help-head")) help_head = NEXT();
    else if (!strcmp(a, "--no-help-head")) use_head = 0;
    else usage();
#undef NEXT
  }
  int ghost = !strcmp(mode, "ghost");
  if (!weights || (strcmp(mode, "policy") && !ghost)) usage();
  if (calib) {
    size_t cl;
    char *ct = read_file(calib, &cl);
    if (!ct || json_number(ct, "threshold", &thr) != 0) {
      fprintf(stderr, "policy: cannot read threshold from %s\n", calib);
      free(ct);
      return 2;
    }
    if (!have_window && json_number(ct, "window", &v) == 0) window = (uint32_t)v;
    if (!have_cooldown && json_number(ct, "refractory", &v) == 0) cooldown_ticks = (uint32_t)v;
    if (!have_te_m && json_number(ct, "te_m", &v) == 0) { te_m = v; te_m_src = "calib"; }
    free(ct);
  }
  /* learned help head: explicit path, else <dir of calib>/help_head.lsh if present */
  static char head_path[1024];
  if (use_head && !help_head && calib && !thr_cli) {
    const char *sl = strrchr(calib, '/');
    int dl = sl ? (int)(sl - calib) + 1 : 0;
    if (snprintf(head_path, sizeof head_path, "%.*shelp_head.lsh", dl, calib) < (int)sizeof head_path) {
      FILE *hf = fopen(head_path, "rb");
      if (hf) { fclose(hf); help_head = head_path; }
    }
  }
  ls_hh_t hh;
  ls_hh_task_t task;
  ls_hh_task_reset(&task);
  int64_t dl_fired_start = -1;   /* LSHELP02 deadline: task (by start tick) whose deadline already fired */
  int64_t gate_task_start = -1;  /* LSHELP03 AND mode: task whose per-task gate state is in gate_done/gate_max */
  int gate_done = 0;
  float gate_max = 0.0f;
  uint32_t n_reset = 0;
  void *hh_buf = NULL;
  if (use_head && help_head) {
    size_t hl = 0;
    hh_buf = read_file(help_head, &hl);
    int hrc = hh_buf ? ls_hh_load(&hh, hh_buf, hl) : LS_HH_E_SHORT;
    if (hrc != LS_HH_OK) {
      fprintf(stderr, "policy: bad help head %s: %s\n", help_head, ls_hh_strerror(hrc));
      return 2;
    }
  } else {
    use_head = 0;
  }
  if (use_head) thr = hh.threshold;
  if (!use_head && thr < 0) help_enabled = 0;   /* no calibrated threshold => never ask (reported in the ready line) */
  ls_te_t te;
  ls_help_t hdec;
  if (ls_te_init(&te, te_m, te_mode) != 0 || ls_help_init(&hdec, (help_enabled && !use_head) ? thr : -1.0, window, cooldown_ticks) != 0) {
    fprintf(stderr, "policy: bad ensembling/help parameters (te_m %g, window %u)\n", te_m, window);
    return 2;
  }
  signal(SIGPIPE, SIG_IGN);

  int h = ls_plat_connect(run_dir, ghost ? LS_SVC_GHOST : LS_SVC_CMD);
  if (h < 0) { fprintf(stderr, "policy: connect %s/%s: %s\n", run_dir, ghost ? "ghost" : "cmd", strerror(errno)); return 3; }

  /* weights: QNX sealed shared memory handle from rt-core if offered, else the file */
  const void *wbuf = NULL; size_t wlen = 0; const char *wsrc = "file";
  {
    uint8_t hd[256]; size_t hl = 0; int32_t st = -1;
    if (ls_plat_send(h, LS_MSG_WEIGHTS, 0, NULL, 0, hd, sizeof hd, &hl, &st) == 0 && st == 0 &&
        ls_plat_weights_map(hd, hl, &wbuf, &wlen) == 0)
      wsrc = "shm";   /* QNX-EVIDENCE:F09 policy maps the sealed, read-only weights handle */
  }
  if (!wbuf) {
    wbuf = read_file(weights, &wlen);
    if (!wbuf) { fprintf(stderr, "policy: read %s: %s\n", weights, strerror(errno)); return 2; }
  }
  ls_mlp_t m;
  int rc = ls_mlp_load(&m, wbuf, wlen);
  if (rc != 0 || ls_mlp_check_contract(&m) != 0) {
    fprintf(stderr, "policy: bad weights %s: %s\n", weights, ls_mlp_strerror(rc ? rc : LS_MLP_E_SHAPE));
    return 2;
  }
  if (confine && ls_plat_confine(ghost ? LS_ROLE_GHOST : LS_ROLE_POLICY, run_dir) != 0) {
    fprintf(stderr, "policy: confine failed: %s\n", strerror(errno));
    return 4;
  }
  printf("READY\n");   /* DEVOPS-2: supervisors wait for this line */
  printf("{\"event\":\"ready\",\"mode\":\"%s\",\"members\":%u,\"help\":%s,\"threshold\":%.17g,\"window\":%u,"
         "\"refractory\":%u,\"te_mode\":\"%s\",\"te_m\":%.17g,\"te_m_src\":\"%s\",\"range_clip\":%s,\"weights\":\"%s\",\"confined\":%s,\"detector\":\"%s\",\"deadline_ticks\":%.17g,"
         "\"gate_mode\":\"%s\",\"gate_window_ticks\":%u}\n",
         mode, m.n_members, help_enabled ? "true" : "false", thr, window, cooldown_ticks,
         te_mode == LS_TE_MODE_TE ? "te" : "latest", te_m, te_m_src, range_clip ? "true" : "false", wsrc, confine ? "true" : "false",
         use_head ? "help_head" : "ensemble", use_head ? hh.deadline : -1.0,
         (use_head && hh.mode == LS_HH_MODE_AND) ? "and" : "or", use_head ? hh.window : 0u);
  fflush(stdout);

  uint32_t seq = 0, last_tick = 0, n_ticks = 0, n_act = 0, n_rej = 0, n_help = 0;
  int first = 1, restart = 0;
  int64_t head_refr_until = 0;   /* refractory for the head rule (ls_help_decide semantics, any-sign threshold) */   /* restart: clear ensembler/score window and restart refractory at next acting tick */
  for (;;) {
    ls_obs_t obs;
    size_t rl = 0; int32_t st = 0;
    uint32_t after = first ? 0 : last_tick;
    if (ls_plat_send(h, LS_MSG_OBS, first ? 0 : 1, &after, sizeof after, &obs, sizeof obs, &rl, &st) != 0 ||
        rl != sizeof obs) {
      printf("{\"event\":\"exit\",\"why\":\"rt_core_gone\",\"ticks\":%u,\"acts\":%u,\"rejected\":%u,\"helps\":%u}\n",
             n_ticks, n_act, n_rej, n_help);
      return 3;
    }
    first = 0;
    last_tick = obs.tick;
    n_ticks++;
    if (max_ticks && n_ticks > max_ticks) break;
    const int64_t task_t = ls_hh_task_tick(&task, (int64_t)obs.tick, obs.target);   /* every observed tick */
    if (!ghost && (obs.mode == LS_MODE_HUMAN || obs.mode == LS_MODE_HELP || obs.mode == LS_MODE_BOOT)) {
      if (obs.mode != LS_MODE_BOOT) restart = 1;   /* someone else drove: old chunks / scores are stale */
      continue;
    }
    int64_t t = (int64_t)obs.tick;
    if (restart) {
      ls_te_reset(&te);
      ls_help_reset_scores(&hdec);
      ls_help_set_refr_until(&hdec, t + (int64_t)cooldown_ticks);
      head_refr_until = t + (int64_t)cooldown_ticks;
      restart = 0;
    }
    float in[LS_IN_DIM], mean[LS_OUT_DIM], score = 0.0f;
    ls_mlp_obs_to_input(&obs, in);
    ls_mlp_forward(&m, in, NULL, mean, &score);
    ls_te_add(&te, t, mean);                                   /* rollout.py: te.add(t, mean64) */
    double plan[LS_H][LS_NJ];
    uint8_t have[LS_H];
    ls_te_plan(&te, t, INT64_MAX, plan, have);                 /* row 0 == te.action(t) */
    double sw = ls_help_push(&hdec, (double)score);              /* rollout.py: mean(scores[-window:]) */
    ls_reply_t r;
    int ask = 0, by_deadline = 0;
    double ask_score = sw;
    if (use_head && hh.mode == LS_HH_MODE_AND) {             /* LSHELP03 gate: deadline AND recoverable */
      float logit = ls_hh_score(&hh, in, task_t, sw);           /* evalx/shadow.py: Model.head (same rule) */
      ask_score = (double)logit;
      if (task.start != gate_task_start) { gate_task_start = task.start; gate_done = 0; gate_max = -3.0e38f; }
      if (!ghost && help_enabled && obs.mode == LS_MODE_POLICY && t >= head_refr_until) {
        if (ls_hh_gate_state(&hh, task_t) == LS_HH_GATE_OPEN && logit > gate_max) gate_max = logit;
        const int act = ls_hh_and_decide(&hh, task_t, logit, &gate_done);
        if (act == LS_HH_ACT_ASK) {
          head_refr_until = t + (int64_t)cooldown_ticks;
          ask = 1;
          by_deadline = 2;
        } else if (act == LS_HH_ACT_NEEDS_RESET) {
          n_reset++;
          printf("{\"event\":\"needs_reset\",\"tick\":%u,\"task_tick\":%lld,\"detector_score\":%.9g,\"window_max_score\":%.9g,"
                 "\"threshold\":%.17g,\"deadline_ticks\":%.17g,\"window_ticks\":%u,\"predicted_verdict\":\"TOO_LATE\"}\n",
                 obs.tick, (long long)task_t, (double)logit, (double)gate_max, thr, hh.deadline, hh.window);
          fflush(stdout);
        }
      }
    } else if (use_head) {
      float logit = ls_hh_score(&hh, in, task_t, sw);           /* evalx/shadow.py: Model.head */
      ask_score = (double)logit;
      const int dl = ls_hh_deadline_due(&hh, task_t) && dl_fired_start != task.start;   /* hybrid: once per task */
      if (!ghost && help_enabled && obs.mode == LS_MODE_POLICY && (ask_score > thr || dl) && t >= head_refr_until) {
        head_refr_until = t + (int64_t)cooldown_ticks;
        ask = 1;
        by_deadline = !(ask_score > thr);
        if (dl) dl_fired_start = task.start;
      }
    } else {
      ask = !ghost && help_enabled && obs.mode == LS_MODE_POLICY && ls_help_decide(&hdec, t, sw);
    }
    if (ask) {
      ls_help_msg_t hm = {obs.epoch, ++seq, obs.tick, (float)ask_score, (float)thr};
      n_help++;
      printf("{\"event\":\"help\",\"tick\":%u,\"seq\":%u,\"score\":%.9g,\"score_w\":%.17g,\"threshold\":%.17g,"
             "\"task_tick\":%lld,\"detector_score\":%.9g,\"trigger\":\"%s\"}\n",
             obs.tick, hm.seq, (double)score, sw, thr, (long long)task_t, ask_score,
             !use_head ? "ensemble" : by_deadline == 2 ? "deadline_gate" : by_deadline ? "deadline" : "head");
      fflush(stdout);
      /* REPLY-blocked here until a human resolves (or the request is released on supersede/quarantine) */
      if (ls_plat_send(h, LS_MSG_HELP, 0, &hm, sizeof hm, &r, sizeof r, &rl, &st) != 0) {
        printf("{\"event\":\"exit\",\"why\":\"help_send_failed\",\"errno\":%d}\n", errno);
        return 3;
      }
      printf("{\"event\":\"resolved\",\"tick\":%u,\"status\":%d,\"reason\":%u,\"resolution\":%u}\n", obs.tick, r.status,
             r.reason, r.resolution);
      fflush(stdout);
      restart = 1;   /* the helper drove in between (rollout.py: fresh ensembler + scores after takeover) */
      if (r.status != 0 && r.reason == LS_R_NOT_PERMITTED) break;   /* quarantined */
      continue;
    }
    ls_act_msg_t a;
    memset(&a, 0, sizeof a);
    a.epoch = obs.epoch; a.seq = ++seq; a.base_tick = obs.tick;
    uint16_t nrow = 0;
    while (nrow < LS_H && have[nrow]) {                        /* all H rows: the newest chunk covers t..t+H-1 */
      for (int j = 0; j < LS_NJ; j++) {
        double g = plan[nrow][j];
        if (range_clip) g = g < LS_KIN_QMIN[j] ? LS_KIN_QMIN[j] : (g > LS_KIN_QMAX[j] ? LS_KIN_QMAX[j] : g);
        a.a[nrow][j] = (float)g;
      }
      nrow++;
    }
    a.n = nrow;
    if (ls_plat_send(h, ghost ? LS_MSG_GHOST_ACT : LS_MSG_ACT, 0, &a, sizeof a, &r, sizeof r, &rl, &st) != 0) {
      printf("{\"event\":\"exit\",\"why\":\"act_send_failed\",\"errno\":%d}\n", errno);
      return 3;
    }
    n_act++;
    if (r.status != 0) n_rej++;
  }
  printf("{\"event\":\"exit\",\"why\":\"done\",\"ticks\":%u,\"acts\":%u,\"rejected\":%u,\"helps\":%u,\"needs_reset\":%u}\n", n_ticks,
         n_act, n_rej, n_help, n_reset);
  ls_plat_close(h);
  free(hh_buf);
  return 0;
}
