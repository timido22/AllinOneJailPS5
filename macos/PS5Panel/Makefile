# File providers in Documents can add Finder metadata to bundles during signing.
APP := $(HOME)/Library/Developer/PS5Panel/PS5 Setup Preview.app
CONTENTS := $(APP)/Contents

.PHONY: build test
build:
	plutil -lint Info.plist
	mkdir -p "$(CONTENTS)/MacOS" "$(CONTENTS)/Resources"
	swiftc -Osize -whole-module-optimization -Xlinker -dead_strip -Xlinker -x \
	    -target $(shell uname -m)-apple-macosx11.0 main.swift -o "$(CONTENTS)/MacOS/PS5Panel"
	cp -X Info.plist "$(CONTENTS)"
	cp -X index.html Panel.icns "$(CONTENTS)/Resources/"
	codesign --force --sign - "$(APP)"
	codesign --verify --strict "$(APP)"

test: build
	swift test.swift "$(CONTENTS)/Resources/index.html"
