/* Flat helpers for FFI (py/lockstep_c.py): struct sizes for layout checks + version. */
#ifndef LS_API_H
#define LS_API_H
#include <stddef.h>
#define LS_CORE_API_VERSION 1
int ls_api_version(void);
size_t ls_sizeof(const char *type_name); /* "obs","act","help","reply","takeover","gate","gate_cfg","gate_ev","gate_out","mlp","chain","jobj"; 0 if unknown */
const char *ls_kin_source_sha256(void);
#endif
