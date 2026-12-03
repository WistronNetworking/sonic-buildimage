# makedumpfile package
#
# ARM64 52-bit VA support for 4K pages (upstream b7587f1) landed after the
# 1.7.9 release, so build a fixed upstream commit instead of the release tag.
# The epoch keeps this package newer than Debian's 1:1.7.x makedumpfile.
MAKEDUMPFILE_VERSION = 1.7.9
MAKEDUMPFILE_COMMIT = cecce00ab4f3bab6b24f437d7a6d19bb8738081f
MAKEDUMPFILE_VERSION_FULL = $(MAKEDUMPFILE_VERSION)+git20260924.cecce00-0~sonic1
export MAKEDUMPFILE_VERSION
export MAKEDUMPFILE_COMMIT
export MAKEDUMPFILE_VERSION_FULL

MAKEDUMPFILE = makedumpfile_$(MAKEDUMPFILE_VERSION_FULL)_$(CONFIGURED_ARCH).deb
$(MAKEDUMPFILE)_SRC_PATH = $(SRC_PATH)/makedumpfile
SONIC_MAKE_DEBS += $(MAKEDUMPFILE)

MAKEDUMPFILE_DBG = makedumpfile-dbgsym_$(MAKEDUMPFILE_VERSION_FULL)_$(CONFIGURED_ARCH).deb
$(eval $(call add_derived_package,$(MAKEDUMPFILE),$(MAKEDUMPFILE_DBG)))

export MAKEDUMPFILE
export MAKEDUMPFILE_DBG
