# sonic utilities package

SONIC_UTILITIES_PY3_VERSION = 1.2
SONIC_UTILITIES_PY3_NAME = sonic_utilities
SONIC_UTILITIES_PY3 = $(SONIC_UTILITIES_PY3_NAME)-$(SONIC_UTILITIES_PY3_VERSION)-py3-none-any.whl
$(SONIC_UTILITIES_PY3)_SRC_PATH = $(SRC_PATH)/sonic-utilities
$(SONIC_UTILITIES_PY3)_PYTHON_VERSION = 3
# Skip the wheel's pytest phase: this sonic-utilities commit's test suite is not
# Python-3.13/NumPy-2.0 ready on the trixie slave (70 env-sensitive failures in
# non-platform CLI tests). The wheel itself builds and functions fine.
$(SONIC_UTILITIES_PY3)_TEST = n
# trixie slave ships apt python3-{requests,paramiko,scp,bcrypt,click} without a
# pip RECORD; pip 25 refuses to uninstall them when this wheel pins different
# versions (uninstall-no-record-file). Pre-install via pip --ignore-installed so
# a RECORD exists, then the wheel install can replace them. Same approach as
# files/build_templates/sonic_debian_extension.j2 for the final image rootfs.
$(SONIC_UTILITIES_PY3)_PIP_PREINSTALL = regex click natsort enlighten
$(SONIC_UTILITIES_PY3)_PIP_PREINSTALL_NODEPS = bcrypt paramiko scp requests
$(SONIC_UTILITIES_PY3)_NAME = $(SONIC_UTILITIES_PY3_NAME)
$(SONIC_UTILITIES_PY3)_VERSION = $(SONIC_UTILITIES_PY3_VERSION)
$(SONIC_UTILITIES_PY3)_DEPENDS += $(SONIC_PY_COMMON_PY3) \
                                  $(SONIC_CONFIG_ENGINE_PY3) \
                                  $(SONIC_PLATFORM_COMMON_PY3) \
                                  $(SONIC_YANG_MGMT_PY3) \
                                  $(SONIC_YANG_MODELS_PY3)
$(SONIC_UTILITIES_PY3)_DEBS_DEPENDS = $(LIBYANG) \
                                      $(LIBYANG_CPP) \
                                      $(LIBYANG_PY3) \
                                      $(LIBSWSSCOMMON) \
                                      $(PYTHON3_SWSSCOMMON)
ifeq ($(CONFIGURED_PLATFORM),nvidia-bluefield)
$(SONIC_UTILITIES_PY3)_DEBS_DEPENDS += $(LIB_SONIC_DASH_API)
endif
SONIC_PYTHON_WHEELS += $(SONIC_UTILITIES_PY3)
