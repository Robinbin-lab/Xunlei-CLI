PYTHON ?= python3
CLANG ?= clang
PREFIX ?= $(HOME)/.local

BUILD_DIR := .build
RUNTIME_BIN := $(BUILD_DIR)/thunder-runtime-helper
PREFS_BIN := $(BUILD_DIR)/thunder-prefs-helper

.PHONY: all build install verify-install uninstall clean

all: build

build: $(RUNTIME_BIN) $(PREFS_BIN) $(BUILD_DIR)/thunder-link-helper

$(BUILD_DIR)/thunder-link-helper: native/link-helper.m
	@mkdir -p $(BUILD_DIR)
	$(CLANG) -fobjc-arc -O2 -framework AppKit -framework ApplicationServices -o $@ $<

$(RUNTIME_BIN): native/runtime-helper.m
	@mkdir -p $(BUILD_DIR)
	$(CLANG) -fobjc-arc -O2 -framework Foundation -framework AppKit -framework CoreGraphics -o $@ $<

$(PREFS_BIN): native/prefs-helper.m
	@mkdir -p $(BUILD_DIR)
	$(CLANG) -fobjc-arc -O2 -framework Foundation -o $@ $<

install: build
	"$(PYTHON)" -B scripts/install.py install --prefix "$(PREFIX)"

verify-install:
	"$(PYTHON)" -B scripts/install.py verify --prefix "$(PREFIX)"

uninstall:
	"$(PYTHON)" -B scripts/install.py uninstall --prefix "$(PREFIX)"

clean:
	rm -rf $(BUILD_DIR)
