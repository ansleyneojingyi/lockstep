<!--
Video script for the SECOND entry (sts-resmgr, Low-level Software). Rendered by `make devpost`; film from
devpost/rendered/sts_resmgr_video.md. Every command below already exists in the repo (the codelab's src/, its step-8
QEMU line, qnx/mkimage_codelab.sh, qnx/docker_build.sh, qnx/codelab_lane.py). Every expected output is quoted from a
real run: [HOST] from `./check.sh`, [QNX] from evidence/qnx/codelab-x86_64/transcript.json. This shot list has not
been filmed yet; the commands were run end to end by qnx/codelab_lane.py, not as a film take.
-->

# sts-resmgr demo video: 90-second shot list

Rules (same as the Lockstep video): **under 1:35**, no music, no third-party logos, **no QNX timing or performance
figures** (no `pidin times`, no time columns, no tracelogger, no ms/µs). Every QNX shot carries the top-left label
**[QNX 8.0 · QEMU x86_64]**, every host shot **[HOST]**, and every shot the bottom-right badge **EMULATED BUS**
(there is no real servo). Pace ≤ 150 words/min; a spoken number counts as its spoken words.
Never say safe, certified, compliant or "production-ready".

## Setup (off camera, once)

Terminals: **E** = emulator, **H** = host shell, **Q** = QNX console. All in the repo folder.

```bash
bash qnx/mkimage_codelab.sh          # QNX image + qcc-built sts-rm, stsctl, servo_wave (needs your QNX SDP 8.0)
cd devpost/codelab/qnx-servo-bus-driver/src && make && cd -    # host build for shot 2
```

QNX boot (the codelab's step-8 line, with the reconnecting serial option of step 12 so that shot 5 can restart the
emulator). E first, then QEMU in H, then attach Q:

```bash
# E:
python3 devpost/codelab/qnx-servo-bus-driver/src/sts_emu.py -v --port 5555
# H (QEMU waits for the console to attach):
IMG=build/qnx-image-codelab-x86_64/output
qemu-system-x86_64 -accel tcg -cpu max -smp 2 -m 1G \
  -drive file=$IMG/disk-qemu.vmdk,if=ide,id=drv0 -kernel $IMG/ifs.bin \
  -device virtio-rng-pci,rng=rng0 -object rng-random,filename=/dev/urandom,id=rng0 \
  -nographic -monitor none -snapshot \
  -chardev socket,id=con,host=127.0.0.1,port=4444,server=on,wait=on -serial chardev:con \
  -chardev socket,id=sts,host=127.0.0.1,port=5555,reconnect-ms=1000 -serial chardev:sts
# Q:
nc 127.0.0.1 4444        # wait for "Startup complete", press Enter, log in if asked
```

On the target, before filming: `cd /tmp && cp /proc/boot/stsctl /proc/boot/sts-rm /proc/boot/servo_wave /tmp/`,
then `Cmd-K`. (`-snapshot` keeps the disk image unchanged; QEMU runs in software emulation, so cut the waits.)

## Shot list (total 1:30)

| # | Time | Terminal | Picture: type this → you will see | Voice-over | words | Label / caption |
|---|---|---|---|---|---|---|
| 1 | 0:00–0:09 | E | The emulator already running: `sts-emu listening on 127.0.0.1:5555 servos=[1, 2, 3, 4, 5, 6]` and `client connected` | "Six servos on one serial wire move most low-cost robot arms. QNX had no driver for them." | 19 | Title **sts-resmgr** · [HOST] · caption "byte-level emulator of six Feetech STS servos" |
| 2 | 0:09–0:20 | H (in `src/`) | `./check.sh` → 14 `PASS` lines, then `ALL CHECKS PASSED` | "So we wrote one. First on a laptop: the protocol code against our emulator, including corrupted, noisy and silent servos. Fourteen checks pass." | 23 | [HOST] · caption "check.sh: 14/14" |
| 3 | 0:20–0:30 | H | `bash qnx/docker_build.sh run -- "make -C devpost/codelab/qnx-servo-bus-driver/src qnx QNX_ARCH=x86_64"` → the three `qcc -Vgcc_ntox86_64 -O2 -Wall -Wextra -Werror …` lines, no warnings | "The same C builds with q-c-c, warnings as errors, for x86 and for ARM." | 16 | [QNX] build · caption "qcc -Wall -Wextra -Werror" |
| 4 | 0:30–0:58 | Q | `./stsctl -b /dev/ser2 scan 8` → `6 servo(s) answered`; `./sts-rm -b /dev/ser2 > /tmp/sts-rm.out 2>&1 &`; `ls /dev/sts` → `bus servo1 … servo6`; `cat /dev/sts/servo1` → `id=1 pos=2048 speed=0 load=0 err=0x00`; `echo goal 2600 > /dev/sts/servo1`; `cat /dev/sts/servo1` → `id=1 pos=2088 speed=800 load=552 err=0x00` | "On QNX 8, the emulator sits behind a real serial port. Our resource manager scans the bus and turns each servo into a file. Cat reads a servo. Echo moves it. Any program, even a shell, can now drive the arm." | 43 | [QNX 8.0 · QEMU x86_64] · caption "/dev/sts/servoN: read = state, write = goal" |
| 5 | 0:58–1:12 | E, then Q | E: `Ctrl-C`, `python3 …/sts_emu.py -v --port 5555 --silent 3` (QEMU reconnects by itself). Q: `cat /dev/sts/servo3` → `cat: /dev/sts/servo3: Connection timed out`; `cat /dev/sts/bus` → `… timeouts=3 retries=… ` | "Now unplug servo three. The client gets a clean error and its prompt back, not a hang, and the driver counts every timeout and retry." | 25 | [QNX 8.0 · QEMU x86_64] · caption "silent servo → ETIMEDOUT to the client" |
| 6 | 1:12–1:24 | Q | `./servo_wave /dev/sts/servo1 > /tmp/wave.out 2>&1 & slay sts-rm; sleep 2; cat /tmp/wave.out` → `servo_wave: GET_STATE: No such process`; `pidin -p sts-rm \| tail -n +2 \| wc -l; echo target still answering` → `0`, `target still answering` | "Kill the driver under a running client: the client gets an error, and the rest of the system carries on. That is a user-space driver on a microkernel." | 28 | [QNX 8.0 · QEMU x86_64] · caption "driver dies, client survives" |
| 7 | 1:24–1:30 | browser | The codelab (rendered with `claat`, or the markdown on GitHub), scrolling past the step list; end card with the repo URL | "It's all a codelab you can follow, with no robot at all." | 12 | End card: `https://github.com/ansleyneojingyi/sts-resmgr` · "Apache-2.0 · emulated bus, no hardware" |

Pace check (words ÷ seconds × 60, "QNX" and "q-c-c" counted as three spoken words each): 127, 125, 96, 92, 107,
140, 120 words/min. All ≤ 150.

The exact numbers in shot 5's `cat /dev/sts/bus` line depend on how many requests ran before it; read them off the
screen, do not caption a value you did not film. Shot 4's second `cat` may show a different `pos` than quoted (the
servo moves one step per bus packet); caption only what is on screen.

### Full VO text
1. Six servos on one serial wire move most low-cost robot arms. QNX had no driver for them.
2. So we wrote one. First on a laptop: the protocol code against our emulator, including corrupted, noisy and silent servos. Fourteen checks pass.
3. The same C builds with q-c-c, warnings as errors, for x86 and for ARM.
4. On QNX 8, the emulator sits behind a real serial port. Our resource manager scans the bus and turns each servo into a file. Cat reads a servo. Echo moves it. Any program, even a shell, can now drive the arm.
5. Now unplug servo three. The client gets a clean error and its prompt back, not a hang, and the driver counts every timeout and retry.
6. Kill the driver under a running client: the client gets an error, and the rest of the system carries on. That is a user-space driver on a microkernel.
7. It's all a codelab you can follow, with no robot at all.

### Fallbacks
- QEMU will not boot, or the console does not attach: run `PYTHONPATH=. .venv/bin/python -m qnx.codelab_lane`
  (boots the same image twice and types every codelab command), then film `evidence/qnx/codelab-x86_64/transcript.json`
  in a text viewer, labelled **[QNX] recorded run**. Never film a host run as if it were QNX.
- No QNX SDP at hand for shot 3: show the `qcc_build_output` field of the same transcript, labelled **[QNX] recorded build**.
- Shot 5 shows `Connection timed out` for *every* servo: QEMU was started with the plain `-serial tcp:` option, which does
  not reconnect (the codelab explains this). Restart QEMU with the `-chardev …,reconnect-ms=1000` line above.

### Assembly and upload
Same as the Lockstep video (`devpost/RECORDING.md` §6–§8): one VO file per shot normalised to −16 LUFS, trim each
clip to its shot length, burn in the captions, check `ffprobe` duration < 95 s, upload Public, test logged out, paste
the URL in the sts-resmgr Devpost entry's video field.
