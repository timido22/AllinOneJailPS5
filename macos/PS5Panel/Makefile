# Build outside of Documents (or pass APP=...): Finder metadata breaks codesign, so we clear it.
APP ?= $(HOME)/Library/Developer/PS5Panel/PS5 Setup.app
CONTENTS := $(APP)/Contents
SWIFT := Core.swift Backend.swift BackendStatus.swift BackendOps.swift BackendUpdates.swift BackendRemote.swift main.swift
ARCH ?= $(shell uname -m)

.PHONY: build test
build:
	plutil -lint Info.plist
	mkdir -p "$(CONTENTS)/MacOS" "$(CONTENTS)/Resources"
	swiftc -Osize -whole-module-optimization -Xlinker -dead_strip -Xlinker -x \
	    -target $(ARCH)-apple-macosx11.0 $(SWIFT) -o "$(CONTENTS)/MacOS/PS5Panel"
	cp -X Info.plist "$(CONTENTS)"
	cp -X index.html Panel.icns "$(CONTENTS)/Resources/"
	-chmod -R u+w "$(APP)"
	for i in 1 2 3; do xattr -cr "$(APP)" && codesign --force --sign - "$(APP)" && break; sleep 1; done
	codesign --verify --strict "$(APP)"

# Runs the built app against a throw-away HOME so the real settings are not touched.
# Needs the repository checkout as the project folder (docs/help.html, web/, patches/, components.json).
ROOT := $(abspath ../..)
test: build
	TEST_HOME=$$(mktemp -d /tmp/ps5panel-test-home.XXXXXX) && \
	HOME=$$TEST_HOME PS5_PANEL_PROJECT="$(ROOT)" PS5_PANEL_AUTOTEST="$(abspath selftest.js)" PS5_PANEL_AUTOTEST_TIMEOUT=90 "$(CONTENTS)/MacOS/PS5Panel" | grep AUTOTEST
