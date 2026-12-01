# core/ — pure C11 library + unit tests (SYS). Called by the top-level Makefile:
#   make -C core            # build build/host/libls_core.a + shared lib (dylib/so)
#   make -C core test       # build and run all C unit tests (tests/c)
#   make -C core test-asan  # same under ASan+UBSan (build/host-san); or pass SAN=address,undefined
#   Variables honoured (DEVOPS-2): BUILD_DIR, CC, SAN
#   make -C core kin        # regenerate so101_kin.h from the Menagerie MJCF
#   make -C core kin-check  # verify committed so101_kin.h matches the MJCF
#   make -C core limits     # regenerate so101_limits.h (workspace box, chunk limits) from ml/data/*.npz
#   make -C core limits-check
ROOT   := $(abspath ..)
BUILD_DIR ?= $(ROOT)/build/host
OUT    := $(BUILD_DIR)
CC     ?= cc
CSTD   := -std=c11
WARN   := -Wall -Wextra -Werror -Wshadow -Wstrict-prototypes -Wmissing-prototypes -Wvla -Wpointer-arith -Wcast-qual
CFLAGS ?= -O2 -g
SAN    ?=
ifneq ($(strip $(SAN)),)
  CFLAGS += -fsanitize=$(SAN) -fno-omit-frame-pointer -g
  LDFLAGS += -fsanitize=$(SAN)
endif
CFLAGS += $(CSTD) $(WARN) -ffp-contract=off -fPIC -I$(ROOT)/core
# libm explicitly: glibc keeps sin/cos/exp in libm (macOS folds it into libSystem, so -lm is a no-op there)
LDLIBS    += -lm
UNAME  := $(shell uname -s)
ifeq ($(UNAME),Darwin)
  SHLIB := libls_core.dylib
  SHFLAGS := -dynamiclib -install_name @rpath/libls_core.dylib
else
  SHLIB := libls_core.so
  SHFLAGS := -shared
endif

SRCS := sts_proto.c sha256.c chain.c mlp.c gate.c ls_api.c temporal_ens.c help_head.c
OBJS := $(patsubst %.c,$(OUT)/obj/core/%.o,$(SRCS))
HDRS := $(wildcard *.h)
TESTS := test_math test_sts test_sha256 test_chain test_mlp test_gate test_gate_enum test_temporal_ens test_help_head
TBIN := $(patsubst %,$(OUT)/tests/%,$(TESTS))

.PHONY: all lib test test-asan kin kin-check limits limits-check clean
all: lib
lib: $(OUT)/libls_core.a $(OUT)/$(SHLIB)

$(OUT)/obj/core/%.o: %.c $(HDRS)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@

$(OUT)/libls_core.a: $(OBJS)
	@rm -f $@
	ar rcs $@ $^

$(OUT)/$(SHLIB): $(OBJS)
	$(CC) $(SHFLAGS) $(LDFLAGS) -o $@ $^ $(LDLIBS)

$(OUT)/tests/%: $(ROOT)/tests/c/%.c $(OUT)/libls_core.a $(ROOT)/tests/c/ls_test.h $(ROOT)/tests/c/gate_helpers.h
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -I$(ROOT)/tests/c $< $(OUT)/libls_core.a $(LDFLAGS) -o $@ $(LDLIBS)

FUZZBIN := $(OUT)/tests/fuzz_sts_standalone
$(FUZZBIN): $(ROOT)/fuzz/fuzz_sts.c sts_proto.c sts_proto.h
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -DLS_FUZZ_STANDALONE $(ROOT)/fuzz/fuzz_sts.c sts_proto.c $(LDFLAGS) -o $@ $(LDLIBS)

test: lib $(TBIN) $(FUZZBIN)
	@rc=0; for t in $(TBIN); do echo "== $$(basename $$t)"; $$t || rc=1; done; \
	echo "== fuzz_sts_standalone"; $(FUZZBIN) $(wildcard $(ROOT)/fuzz/corpus/*) || rc=1; \
	if [ $$rc = 0 ]; then echo "ALL CORE TESTS PASSED"; else echo "CORE TESTS FAILED"; fi; exit $$rc

test-asan:
	$(MAKE) test BUILD_DIR=$(ROOT)/build/host-san SAN=address,undefined

kin:
	cd $(ROOT) && PYTHONPATH=. $(ROOT)/.venv/bin/python -m core.gen_kin
kin-check:
	cd $(ROOT) && PYTHONPATH=. $(ROOT)/.venv/bin/python -m core.gen_kin --check
limits:
	cd $(ROOT) && PYTHONPATH=. $(ROOT)/.venv/bin/python -m core.gen_limits
limits-check:
	cd $(ROOT) && PYTHONPATH=. $(ROOT)/.venv/bin/python -m core.gen_limits --check

clean:
	rm -f $(OBJS) $(OUT)/libls_core.a $(OUT)/$(SHLIB) $(TBIN)
