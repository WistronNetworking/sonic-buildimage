"""Canonical Wistron SKU groups, paths, and risk classification constants."""

ALL_ARM64_SKUS = (
    "es1227_36ts_p",
    "es1227_54ts",
    "es1227_54ts_p2",
    "es2227_54ts",
    "es2227_54ts_p",
)

POE_SKUS = (
    "es1227_36ts_p",
    "es1227_54ts_p2",
    "es2227_54ts_p",
)

NON_POE_SKUS = (
    "es1227_54ts",
    "es2227_54ts",
)

WATCHDOG_SKUS = (
    "es1227_36ts_p",
    "es1227_54ts_p2",
)

MODULE_SYMVERS_TRACKED_SKUS = (
    "es1227_36ts_p",
    "es1227_54ts_p2",
    "es2227_54ts",
    "es2227_54ts_p",
)

X86_PLATFORMS = (
    "x86_64-wistron_6512_32r-r0",
    "x86_64-wistron_sw_to3200k-r0",
)

PLATFORM_WISTRON_REL = "platform/marvell-prestera/sonic-platform-wistron"
DEVICE_WISTRON_REL = "device/wistron"

PROTECTED_FILES = (
    "src/sonic-config-engine/minigraph.py",
    "files/build_templates/init_cfg.json.j2",
)

BASELINE_DUPLICATE_PATCH_PREFIXES = frozenset({
    ("wistron_patches", "0022"),
    ("ztp_workaround", "0002"),
})
