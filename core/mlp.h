/* MLP ensemble inference for .lsw weights (CONTRACTS §5). Pure C11, no libm, no allocation, ReLU only.
 *
 * Exact float32 operation order (Python reference in py/lockstep_c.py::mlp_forward_ref must match):
 *   xn[i]   = (x[i] - in_mean[i]) / in_std[i]
 *   layer:  y[o] = b[o]; for i in 0..in-1: y[o] = y[o] + W[o][i] * h[i]      (no FMA: -ffp-contract=off)
 *           hidden: h[o] = (y[o] > 0) ? y[o] : +0.0f ; last layer linear
 *   a_m[k]  = yn[k] * out_std[k] + out_mean[k]                      (k = h*LS_NJ + j)
 *   mean[k] = (sum_{m=0..M-1} a_m[k]) / M                           (sequential sum over m)
 *   var[k]  = (sum_m (a_m[k] - mean[k]) * (a_m[k] - mean[k])) / M   (population variance)
 *   score   = (sum_{k=0..K-1} var[k] / (out_std[k] * out_std[k])) / K
 */
#ifndef LS_MLP_H
#define LS_MLP_H

#include "ls_msgs.h"

#define LS_MLP_MAX_MEMBERS 16
#define LS_MLP_MAX_LAYERS 8
#define LS_MLP_MAX_DIM 1024

enum { LS_MLP_OK = 0, LS_MLP_E_SHORT = -1, LS_MLP_E_MAGIC = -2, LS_MLP_E_SHAPE = -3, LS_MLP_E_ALIGN = -4,
       LS_MLP_E_NONFINITE = -5, LS_MLP_E_STD = -6, LS_MLP_E_TRAILING = -7, LS_MLP_E_ENDIAN = -8 };

typedef struct {
  uint32_t n_members, n_layers, in_dim, out_dim;
  uint32_t dims[LS_MLP_MAX_LAYERS + 1];
  const float *in_mean, *in_std, *out_mean, *out_std;
  const float *W[LS_MLP_MAX_MEMBERS][LS_MLP_MAX_LAYERS];
  const float *b[LS_MLP_MAX_MEMBERS][LS_MLP_MAX_LAYERS];
} ls_mlp_t;

/* Parses an in-memory .lsw image. buf must be 4-byte aligned and outlive the model (weights are not copied,
 * so a sealed / read-only mapping can be used directly). */
int ls_mlp_load(ls_mlp_t *m, const void *buf, size_t len);
/* Checks contract shape (in_dim == LS_IN_DIM, out_dim == LS_OUT_DIM). 0 ok. */
int ls_mlp_check_contract(const ls_mlp_t *m);
/* x: in_dim floats. members: n_members*out_dim (may be NULL). mean: out_dim (may be NULL). score may be NULL. */
int ls_mlp_forward(const ls_mlp_t *m, const float *x, float *members, float *mean, float *score);
/* Builds the 25-d input vector from an observation (CONTRACTS §5):
 * q[6], qd[6], cube_pos[3], cube_rot6d[6] = [R[:,0], R[:,1]] (column 0 then column 1), target[3], cube_valid.
 * R from quaternion cube[3..6] = (w,x,y,z) used as given (not renormalised). */
void ls_mlp_obs_to_input(const ls_obs_t *o, float in[LS_IN_DIM]);
const char *ls_mlp_strerror(int e);

#endif /* LS_MLP_H */
