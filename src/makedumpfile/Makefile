.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -e

MAIN_TARGET = $(MAKEDUMPFILE)
DERIVED_TARGETS = $(MAKEDUMPFILE_DBG)

$(addprefix $(DEST)/, $(MAIN_TARGET)): $(DEST)/% :
	# Remove any stale files from previous builds
	rm -rf ./makedumpfile-build
	rm -f makedumpfile_*.deb makedumpfile-dbgsym_*.deb makedumpfile_*.buildinfo makedumpfile_*.changes

	# Build a fixed upstream commit so every build uses the same source
	git clone https://github.com/makedumpfile/makedumpfile.git makedumpfile-build
	pushd ./makedumpfile-build
	git -c advice.detachedHead=false checkout $(MAKEDUMPFILE_COMMIT)
	test "$$(git rev-parse HEAD)" = "$(MAKEDUMPFILE_COMMIT)"

	# Copy debian packaging structure into source tree
	cp -r ../debian ./debian

	# Build debian package
ifeq ($(CROSS_BUILD_ENVIRON), y)
	dpkg-buildpackage -rfakeroot -d -b -us -uc \
		-a$(CONFIGURED_ARCH) \
		-Pcross,nocheck \
		-j$(SONIC_CONFIG_MAKE_JOBS) \
		--admindir $(SONIC_DPKG_ADMINDIR)
else
	dpkg-buildpackage -rfakeroot -d -b -us -uc \
		-j$(SONIC_CONFIG_MAKE_JOBS) \
		--admindir $(SONIC_DPKG_ADMINDIR)
endif

	popd

	# Move the newly-built .deb packages to the destination directory
	mv $(DERIVED_TARGETS) $* $(DEST)/

$(addprefix $(DEST)/, $(DERIVED_TARGETS)): $(DEST)/% : $(DEST)/$(MAIN_TARGET)
