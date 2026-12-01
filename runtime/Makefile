# runtime/ — rt_core, policy, console_cli (SYS). Called by the top-level Makefile:
#   make -C runtime host     # build $(BUILD_DIR)/{rt_core,policy,console_cli} (+ tests/adversary_policy, test double)
#   make -C runtime test     # host-shim IPC tests (tests/c/test_plat_shim.c), prints LSTEST lines
# Variables honoured (DEVOPS-2): BUILD_DIR, CC, SAN.
# QNX: these same sources are cross-compiled by qnx/build.sh (qcc, -D__QNXNTO__ is predefined, plat_qnx.c).
ROOT      := $(abspath ..)
BUILD_DIR ?= $(ROOT)/build/host
OUT       := $(BUILD_DIR)
CC        ?= cc
SAN       ?=
CFLAGS    ?= -O2 -g
WARN      := -Wall -Wextra -Werror -Wshadow -Wstrict-prototypes -Wmissing-prototypes -Wvla -Wpointer-arith
ifneq ($(strip $(SAN)),)
  CFLAGS  += -fsanitize=$(SAN) -fno-omit-frame-pointer -g
  LDFLAGS += -fsanitize=$(SAN)
endif
CFLAGS    += -std=c11 $(WARN) -ffp-contract=off -I$(ROOT)/core -I$(ROOT)/runtime
# libm explicitly: glibc keeps sin/cos/exp in libm (macOS folds it into libSystem, so -lm is a no-op there)
LDLIBS     += -lm

CORELIB   := $(OUT)/libls_core.a
PLAT_SRC  := plat_posix.c plat_bus.c
PLAT_OBJ  := $(patsubst %.c,$(OUT)/obj/runtime/%.o,$(PLAT_SRC))
HDRS      := $(wildcard *.h) $(wildcard $(ROOT)/core/*.h)
BINS      := $(OUT)/rt_core $(OUT)/policy $(OUT)/console_cli
TESTBINS  := $(OUT)/tests/adversary_policy $(OUT)/tests/test_plat_shim

.PHONY: host test core clean
host: $(BINS) $(TESTBINS)

core:
	$(MAKE) -C $(ROOT)/core BUILD_DIR=$(BUILD_DIR) CC=$(CC) SAN=$(SAN) lib

$(CORELIB): core

$(OUT)/obj/runtime/%.o: %.c $(HDRS)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@

$(OUT)/obj/runtime/sts_link.o: sts_link.c $(HDRS)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@

$(OUT)/rt_core: $(OUT)/obj/runtime/rt_core_main.o $(OUT)/obj/runtime/sts_link.o $(PLAT_OBJ) $(CORELIB)
	$(CC) $^ $(LDFLAGS) -o $@ $(LDLIBS)

$(OUT)/policy: $(OUT)/obj/runtime/policy_main.o $(PLAT_OBJ) $(CORELIB)
	$(CC) $^ $(LDFLAGS) -o $@ $(LDLIBS)

$(OUT)/console_cli: $(OUT)/obj/runtime/console_cli.o $(PLAT_OBJ) $(CORELIB)
	$(CC) $^ $(LDFLAGS) -o $@ $(LDLIBS)

$(OUT)/tests/adversary_policy: $(ROOT)/tests/c/adversary_policy.c $(PLAT_OBJ) $(CORELIB) $(HDRS)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $< $(PLAT_OBJ) $(CORELIB) $(LDFLAGS) -o $@ $(LDLIBS)

$(OUT)/tests/test_plat_shim: $(ROOT)/tests/c/test_plat_shim.c $(PLAT_OBJ) $(CORELIB) $(HDRS) $(ROOT)/tests/c/ls_test.h
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -I$(ROOT)/tests/c $< $(PLAT_OBJ) $(CORELIB) $(LDFLAGS) -o $@ $(LDLIBS)

test: host
	$(OUT)/tests/test_plat_shim

clean:
	rm -f $(BINS) $(TESTBINS) $(OUT)/obj/runtime/*.o
