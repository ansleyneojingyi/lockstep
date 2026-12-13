#include "ls_api.h"
#include "chain.h"
#include "gate.h"
#include "mlp.h"
#include "so101_kin.h"

#include <string.h>

int ls_api_version(void) { return LS_CORE_API_VERSION; }

size_t ls_sizeof(const char *t) {
  static const struct { const char *n; size_t s; } tab[] = {
    {"obs", sizeof(ls_obs_t)}, {"act", sizeof(ls_act_msg_t)}, {"help", sizeof(ls_help_msg_t)},
    {"reply", sizeof(ls_reply_t)}, {"takeover", sizeof(ls_takeover_msg_t)}, {"gate", sizeof(ls_gate_t)},
    {"gate_cfg", sizeof(ls_gate_cfg_t)}, {"gate_ev", sizeof(ls_gate_ev_t)}, {"gate_out", sizeof(ls_gate_out_t)},
    {"mlp", sizeof(ls_mlp_t)}, {"chain", sizeof(ls_chain_t)}, {"jobj", sizeof(ls_jobj_t)}};
  for (size_t i = 0; i < sizeof tab / sizeof tab[0]; i++)
    if (t && strcmp(t, tab[i].n) == 0) return tab[i].s;
  return 0;
}

const char *ls_kin_source_sha256(void) { return LS_KIN_SOURCE_SHA256; }
