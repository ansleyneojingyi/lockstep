/* Lockstep core types and constants (CONTRACTS §1). Pure C11, no OS calls. */
#ifndef LS_TYPES_H
#define LS_TYPES_H

#include <stddef.h>
#include <stdint.h>

#define LS_NJ 6               /* joints: shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, gripper */
#define LS_H 10               /* action chunk horizon (ticks) */
#define LS_TICK_HZ 20u        /* logical control rate */
#define LS_DT_CTRL 0.05       /* seconds per logical tick (simulation time, never measured) */
#define LS_PI 3.14159265358979323846
#define LS_TICKS_PER_RAD (4096.0 / (2.0 * LS_PI))
#define LS_TICK_ZERO 2048
#define LS_IN_DIM 25          /* policy input: q6 qd6 cube_pos3 cube_rot6d6 target3 cube_valid1 */
#define LS_OUT_DIM (LS_H * LS_NJ)

#define LS_ARRAY_LEN(a) (sizeof(a) / sizeof((a)[0]))

#endif /* LS_TYPES_H */
