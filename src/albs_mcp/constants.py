ALBS_URL = "https://build.almalinux.org"
ALBS_API = f"{ALBS_URL}/api/v1"
ALBS_LOGS_BASE = f"{ALBS_URL}/pulp/content/build_logs"

# Package git repos: create_build builds packages/<name> from rpms/<name>.git.
RPMS_GIT_BASE = "https://git.almalinux.org/rpms"
# Module git repos (modules.yaml per branch, e.g. c8-stream-1.641) — what the
# ALBS UI lists under /projects/alma/modularity.
MODULES_GIT_BASE = "https://git.almalinux.org/modules"
# Gitea API of git.almalinux.org (public reads: branches, tags).
GIT_HOST = "git.almalinux.org"
GIT_API = f"https://{GIT_HOST}/api/v1"
# ALBS build task ref_type (BuildTaskRefType in albs-web-server).
REF_TYPE_BRANCH = 1
REF_TYPE_TAG = 2
REF_TYPE_SRPM = 3
# /builds/get_module_preview/ queries gitea + beholder per component; slow.
MODULE_PREVIEW_TIMEOUT = 120.0

BUILD_TASK_STATUS = {
    0: "idle",
    1: "started",
    2: "completed",
    3: "failed",
    4: "excluded",
    5: "cancelled",
}

BUILD_TASK_STATUS_BY_NAME = {v: k for k, v in BUILD_TASK_STATUS.items()}

# Build task status that means "built successfully". A release plan may only
# include tasks in this state — half-built packages must never leak into a plan.
BUILD_TASK_COMPLETED = 2

SIGN_TASK_STATUS = {
    1: "idle",
    2: "in_progress",
    3: "completed",
    4: "failed",
}

# Test task status (TestTaskStatus in albs-web-server).
TEST_TASK_STATUS = {
    1: "created",
    2: "started",
    3: "completed",
    4: "failed",
    5: "cancelled",
}
TEST_TASK_CREATED = 1
TEST_TASK_STARTED = 2
TEST_TASK_COMPLETED = 3
TEST_TASK_FAILED = 4
# Queued or running: a restart over these would test the packages twice.
TEST_TASK_ACTIVE = (TEST_TASK_CREATED, TEST_TASK_STARTED)

# What every test restart reply reminds the caller of.
TEST_RESTART_NOTE = (
    "A restart adds a new test revision. Component tmt tests run from the "
    "HEAD of main in tests/<pkg> at that moment; ALBS caches alts.yaml for "
    "~300 s, so an alts.yaml change made just before may not apply yet."
)

# Release lifecycle status. A freshly created release PLAN is "scheduled";
# it only becomes published after a commit (the actual release), which this
# project intentionally does not perform.
RELEASE_STATUS = {
    1: "scheduled",
    2: "in_progress",
    3: "completed",
    4: "failed",
    5: "reverted",
}

SECURE_BOOT_PACKAGES = [
    "kernel",
    "kernel-rt",
    "grub2",
    "shim",
    "kmod",
    "kmod-kvdo",
    "kmod-redhat-oracleasm",
    "fwupd",
    "fwupd-efi",
    "fwupdate",
    "nvidia-open-kmod",
]

KEY_LOG_TYPES = ["mock_build", "mock_stderr", "mock_root"]

LOG_LINES_PER_CHUNK = 3000

# Per-line character cap for every log read. A mock_build log interleaves
# multi-KB gcc/libtool command lines whose bulk carries no diagnostic value,
# so a 150-line tail can weigh 170 KB and exceed the caller's result-size
# limit — the read is rejected and the real error is never seen. Clipping each
# line keeps a read bounded by lines, not by bytes. Pass max_line_chars=0 to
# opt out when a line is needed verbatim.
LOG_MAX_LINE_CHARS = 500

# Characters of lead-in kept before a match when a clipped line is long enough
# that the match itself would fall outside the window.
LOG_CLIP_LEAD_CHARS = 80

# Hard result-size budget for one log read, in characters (~10k tokens). Per-line
# clipping alone is not enough: even fully clipped, a whole mock_build log is
# ~150 KB and a mock_root ~115 KB. This budget is what makes a page: a read
# returns as many lines as fit, bottom-up for a tail, and reports the line it
# stopped at so the caller can continue from exactly there. So the page adapts to
# the log — the same budget is ~165 lines of mock_build or ~350 of mock_root —
# instead of a fixed line count that is too big for one and too small for the
# other. Pass max_chars=0 to lift it.
LOG_MAX_RESULT_CHARS = 40_000

# Matches reported by one search_log call. The first matches are the root
# cause; later ones are cascades, so the cap keeps the head of the list.
LOG_SEARCH_MAX_MATCHES = 40

# Context lines shown around each search_log match by default. A gcc
# diagnostic spans the `In function ...:` line above and the caret/`note:`
# block of several lines below, so the defaults are asymmetric.
LOG_SEARCH_BEFORE = 2
LOG_SEARCH_AFTER = 8

# How far back a `before` context line may come from. The boilerplate filter
# below can leave the last informative line hundreds of lines behind the match
# (a long stretch of compiler invocations); a line that distant belongs to an
# unrelated part of the build and only misleads, so it is dropped.
LOG_SEARCH_BEFORE_SPAN = 25

# Default search_log pattern: the failure signatures worth finding in any mock
# log, so one call locates the root cause without the caller guessing a regex.
# Ordered by failure class (compile, patch, dependency, rpm, %check, infra) and
# deliberately anchored — bare "error" would match every gcc -Werror flag on a
# command line.
LOG_ERROR_PATTERNS = [
    # compile / link
    r"\berror:",
    r"\bfatal error:",
    r"undefined reference to",
    r"collect2: error",
    r"make(\[\d+\])?: \*\*\*",
    # patch application
    r"Hunk #\d+ FAILED",
    r"can't find file to patch",
    r"malformed patch",
    # dependency resolution
    r"No matching package to install",
    r"nothing provides",
    r"cannot install the best candidate",
    r"Failed build dependencies",
    # rpm packaging
    r"RPM build errors",
    r"Bad exit status",
    r"Installed \(but unpackaged\) file",
    r"File not found",
    # build-system configuration
    r"configure: error:",
    r"CMake Error",
    # %check
    r"^FAIL:",
    r"^not ok\b",
    r"Assertion .* failed",
    # infrastructure
    r"Could not resolve host",
    r"Curl error",
    r"Temporary failure in name resolution",
    r"Segmentation fault",
    r"core dumped",
    r"[Oo]ut of memory",
    r"oom.kill",
    r"Killed$",
]

LOG_ERROR_PATTERN = "|".join(LOG_ERROR_PATTERNS)

# Boilerplate that makes up the bulk of a mock_build log and never carries
# diagnostic value: compiler/libtool invocations and recursive-make chatter.
# These are dropped from search_log CONTEXT only — a line that MATCHES the
# search is always reported, and gaps in the printed line numbers show where
# boilerplate was omitted.
LOG_NOISE_PATTERNS = [
    r"^/bin/sh \./libtool ",
    r"^libtool: (compile|link|install):",
    r"^make\[\d+\]: (Entering|Leaving) directory",
    r"^\s*(gcc|g\+\+|cc|c\+\+|clang) -",
    r"^(CC|CXX|LD|AR|GEN|CCLD)\s+\S",
]

LOG_NOISE_PATTERN = "|".join(LOG_NOISE_PATTERNS)

# ── Opt-in architectures ──────────────────────────────────────────────
#
# Arches a platform supports on ALBS but that are NOT built by default: when a
# build gets no arch_list they are left out of the platform's arch set. They
# stay valid in an explicit arch_list and get_platforms still lists them.
# Every entry must exist in that platform's live arch_list (checked by an
# integration test).

OPT_IN_ARCHES: dict[str, list[str]] = {
    "AlmaLinux-10": ["riscv64"],
}

# ── EPEL build defaults ───────────────────────────────────────────────

#
# A create_build of SRPMs whose URL contains EPEL_URL_PATTERN gets, unless the
# caller passes them: the platform's EPEL_PLATFORM_FLAVORS, arch_list
# EPEL_DEFAULT_ARCH, the build-level mock definition epel=<EPEL_PLATFORM_VERSION>
# and add_epel_dist — what almalinux-automation sends for EPEL-altarch builds.
# Flavor names are checked against the live API at build time.

EPEL_URL_PATTERN = "dl.fedoraproject.org/pub/epel"

EPEL_PLATFORM_FLAVORS: dict[str, list[str]] = {
    "AlmaLinux-10": ["EPEL-10", "EPEL-10_altarch"],
    "AlmaLinux-Kitten-10": ["EPEL-10", "EPEL-Kitten-10_altarch"],
}

# Value of the "epel" mock definition (%{epel}) per platform.
EPEL_PLATFORM_VERSION: dict[str, str] = {
    "AlmaLinux-10": "10",
    "AlmaLinux-Kitten-10": "10",
}

EPEL_DEFAULT_ARCH = ["x86_64_v2"]

# ── Per-package build configs ─────────────────────────────────────────
#
# build_configs.json of git.almalinux.org/almalinux/build_configs: per-package
# overrides keyed by source package name, then by an fnmatch pattern of the
# git branch (the most specific pattern wins). Build-level fields:
# platform_flavors, secure_boot, linked_builds; task-level: mock_options
# (definitions, module_enable, yum_exclude, with, without, target_arch).
# releng-monitoring applies it to every build it creates; create_build does
# the same unless the caller turns it off.
BUILD_CONFIGS_REPO = "https://git.almalinux.org/almalinux/build_configs"
BUILD_CONFIGS_URL = f"{BUILD_CONFIGS_REPO}/raw/branch/main/build_configs.json"

# Branch an EPEL SRPM build is matched with, per platform — the
# build_configs_branch of the EPEL products in releng-monitoring.
EPEL_BUILD_CONFIGS_BRANCH: dict[str, str] = {
    "AlmaLinux-10": "almalinux-epel-10",
    "AlmaLinux-Kitten-10": "kitten-epel-10",
}

# ── Beta flavor map ───────────────────────────────────────────────────
#
# Per-platform beta flavor names. Not every platform has a beta flavor
# (e.g. AlmaLinux-Kitten-10 and CentOS are intentionally absent), so the
# mapping is explicit rather than a `<platform>-beta` pattern.
#
# Names MUST still be validated against the live ALBS API at use time:
# see ALBSClient.create_build, which calls get_flavors() and raises
# ValueError if any name here is no longer present on ALBS.
BETA_PLATFORM_FLAVORS: dict[str, list[str]] = {
    "AlmaLinux-8": ["AlmaLinux-8-beta"],
    "AlmaLinux-9": ["AlmaLinux-9-beta"],
    "AlmaLinux-10": ["AlmaLinux-10-beta"],
}

# ── Errata (advisories) ───────────────────────────────────────────────

# Red Hat security data: per-CVE JSON (severity, CVSS, CWE, bugzilla, the
# packages it affects) and per-advisory CSAF documents (RHSA title, details,
# CVE list, source packages). A fresh CVE reaches the per-CVE JSON hours
# after its CSAF VEX document (the data the CVE page on the portal shows),
# so the VEX document is the fallback when the JSON answers 404.
RH_CVE_API = "https://access.redhat.com/hydra/rest/securitydata/cve"
RH_VEX_BASE = "https://security.access.redhat.com/data/csaf/v2/vex"
RH_CSAF_BASE = "https://security.access.redhat.com/data/csaf/v2/advisories"
RH_CVE_PAGE = "https://access.redhat.com/security/cve"
RH_BUGZILLA = "https://bugzilla.redhat.com/show_bug.cgi?id="

CVE_ID_PATTERN = r"CVE-\d{4}-\d{4,}"
RH_ADVISORY_ID_PATTERN = r"RH[SBE]A-(\d{4}):(\d+)"

# AlmaLinux-issued advisory IDs look like ALSA-2026:A001. The number after
# "A" is ONE counter per year shared by every platform and advisory type:
# ALSA-2026:A001 is AlmaLinux-8, A002 AlmaLinux-9, A003 AlmaLinux-10. So the
# next ID is the highest A-number of the year + 1, whatever the platform.
ALMA_ERRATA_ID_PATTERN = r"AL[BES]A-(\d{4}):A(\d{3,4})"

# POST /errata/new/ only queues the advisory for the single "errata" dramatiq
# worker (which also runs errata releases) and answers {"ok": true} at once;
# the server takes the ID from the payload. A second advisory sent with an
# ID that is not stored yet passes every check and is then dropped by the
# worker (primary key id + platform_id) without any error. So create_errata
# waits until each advisory shows up in /errata/query/ before it reports
# success or numbers the next one.
ERRATA_WAIT_TIMEOUT = 180.0  # seconds
ERRATA_POLL_INTERVAL = 2.0  # seconds

# CVE / RHSA input always makes a security advisory.
ALMA_ERRATA_PREFIX = "ALSA"

# Ascending — the advisory takes the highest severity among its CVEs.
ERRATA_SEVERITIES = ["Low", "Moderate", "Important", "Critical"]

# RPMs that never go into an advisory (the ALBS UI applies the same rule
# when it loads packages from a build).
ERRATA_SKIP_RPM_MARKERS = (".src.", "debuginfo", "debugsource")

RH_ADVISORY_TITLE_PREFIX = "Red Hat Security Advisory: "

# Pages of earlier advisories (10 each, newest first) searched per platform
# for a package's description ("The kernel packages contain ...").
ERRATA_INTRO_SEARCH_PAGES = 3

ERRATA_DESCRIPTION_FOOTER = (
    "For more details about the security issue(s), including the impact, "
    "a CVSS score, acknowledgments, and other related information, refer to "
    "the CVE page(s) listed in the References section."
)

# Red Hat branding in RHSA text → AlmaLinux. Mirrors the albs-web-server
# debrand_description_and_title() rules that matter for advisory details.
ERRATA_DEBRAND_PATTERNS = [
    (r"(?is)Red\s?hat(\s+Enterprise(\s+Linux)(\s+\d+(\.\d+)?)?)?", "AlmaLinux"),
    (r"\bRHEL\b", "AlmaLinux"),
]
