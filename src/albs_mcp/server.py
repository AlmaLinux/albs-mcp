from __future__ import annotations

import os

from mcp.server import MCPServer

from . import _commands as cmd
from .constants import (
    LOG_LINES_PER_CHUNK,
    LOG_MAX_LINE_CHARS,
    LOG_MAX_RESULT_CHARS,
    LOG_SEARCH_AFTER,
    LOG_SEARCH_BEFORE,
    LOG_SEARCH_MAX_MATCHES,
)

mcp = MCPServer(
    "albs-mcp",
    instructions="""\
MCP server for AlmaLinux Build System (build.almalinux.org).

## When to use
- User asks about ALBS builds, build failures, build logs, package building status.
- User wants to create a new build, sign a build, or investigate why a build failed.
- User wants to restart or cancel the tests of a build or build task.
- User wants to create an AlmaLinux errata / advisory (ALSA-YYYY:Annn) for a CVE \
or RHSA, or look up an existing one.
- User mentions build IDs, package names in context of AlmaLinux/ALBS.

## Investigating build failures (most common workflow)
1. Call get_build_info(build_id) to see all tasks and their statuses.
2. If there are failed tasks, call get_failed_tasks(build_id) — it shows log files \
for each failed task. Logs marked with ★ are the key ones: mock_root, mock_stderr, mock_build.
3. Find the error with search_log(build_id, filename) — it greps the log for the standard \
failure signatures (compiler/link errors, failed patch hunks, unresolved BuildRequires, \
RPM packaging errors, %check failures, OOM/network trouble) and returns every hit with \
its line number and surrounding context. Do this BEFORE reading any tail, and run it on \
mock_build even when mock_root and mock_stderr look clean. It downloads the log \
automatically — there is no need to call download_log first.
4. Do NOT conclude from a tail. `make -j` keeps compiling other objects after the first \
failure, so the real error sits hundreds of lines above the end and the tail shows only \
`make: *** [Makefile:NNNN: all] Error 2` — the symptom. Reporting that line as the root \
cause is a wrong answer: name the file, line, and diagnostic that search_log found.
5. Use read_log_tail (how the build terminated) and read_log_range around a line number \
search_log reported to widen the context. Read mock_root for chroot/dependency issues and \
mock_stderr for segfaults, OOM kills, and toolchain crashes.
6. When the search finds nothing and you have to READ the log, page it bottom-up instead \
of guessing line ranges: call read_log_tail, then copy the `↑ earlier:` call printed at \
the bottom of the result to get the page above it, and repeat. Each page is sized to fit \
the result budget, and the pages join up exactly — a guessed read_log_range window is how \
you miss the error.
7. IMPORTANT: mock_build logs can be very large (100k+ lines) with individual lines \
several KB long. NEVER read the whole file. Reads clip each line to 500 chars by default \
(max_line_chars=0 for a verbatim line) and cap the whole result at 40000 chars; leave both \
on — an unclipped read can exceed the transport's size limit and return nothing at all.

## Creating builds (requires JWT token)
1. ASK the user for: package name(s), platform(s), and how to build (branch/tag/srpm URL).
2. If the user did NOT specify architectures, use the platform defaults (do NOT ask): \
leave arch_list unset — every arch the platform has on ALBS (get_platforms lists them). \
EPEL builds have their own default (x86_64_v2), see below.
3. Call create_build() with the collected parameters. Use platform for a single platform, \
or platforms for multiple (e.g. platforms=["AlmaLinux-8", "AlmaLinux-9"]). \
Both can be combined; duplicates are removed automatically.
4. Platform names and arch_list are validated dynamically against ALBS. \
If you need to show available platforms, call get_platforms(). \
When arch_list is specified with multiple platforms, it is validated against each platform. \
An arch the platform does not have (e.g. riscv64 on AlmaLinux-10 — only \
AlmaLinux-Kitten-10 has it) is refused with the allowed list: tell the user and ask, \
do not drop the arch and build without it on your own.
5. Use skip_tests=True to disable the %check phase in any build. \
This adds --define "__spec_check_template exit 0;" to the mock definitions.
6. For external Git repositories (outside git.almalinux.org/rpms), use the git_urls \
parameter instead of packages. Pass the full .git URL \
(e.g. "https://github.com/user/repo.git"). The branch parameter sets the git ref. \
git_urls can be combined with packages in the same build. \
git_urls cannot be used with from_srpm.
7. One build can take packages from DIFFERENT git refs: branch (or the tags of a \
from_tag build) is the default ref of every package, package_refs gives single \
packages their own branch or tag, e.g. packages=["httpd", "mod_http2"], \
branch="a8-stream-2.4", package_refs=["mod_http2=c8"] — AlmaLinux-patched (a*) \
branches and plain CentOS/RHEL imports (c*) in one build. When every \
package has its own ref, branch can be left out. Each ref is looked up on \
git.almalinux.org (branch or tag, sent with the matching ref_type) and must exist — \
the tool errors out naming the missing ones and creates nothing: report them and ask \
the user for the right ref, do not guess another branch or drop the package. A \
package name not in the build is an error too. Do not split such a request into \
several builds. Not with from_srpm.
8. Use independent_tasks=True when the user wants packages in the build to start \
in parallel within each platform instead of the default sequential chain. \
The flag is applied to every platform entry in the payload.
9. Per-package build overrides from build_configs \
(https://git.almalinux.org/almalinux/build_configs) are checked and applied by \
create_build itself — do NOT look them up or pass them by hand. For each package \
it matches the package's own package_refs ref or else the build's branch \
(branch builds), the branch of an imports/<branch>/… or changed/<branch>/… tag, or almalinux-epel-10 / kitten-epel-10 for EPEL SRPMs, \
and adds the extra flavors, Secure Boot, linked builds and per-task \
mock_options (definitions, module_enable, yum_exclude, with/without, \
target_arch). Packages that need different flavors or Secure Boot are split \
into separate builds (one call can return several build IDs). What the user \
set explicitly wins: nosecureboot drops a config's Secure Boot, a definitions \
key passed by the user is not overridden. Pass use_build_configs=False ONLY \
when the user explicitly asks to build without build_configs. If the configs \
cannot be fetched, no build is created — report it, do not retry with \
use_build_configs=False on your own. Tell the user the "build_configs:" lines \
of the result (what was applied, or that an entry could not be matched).

## Building modules (modular streams, requires JWT token)
A module (e.g. perl-DBI:1.641, nodejs:20 on AlmaLinux-8/9) is built with \
create_module_build(), NOT with create_build(modules=[...]) — that only enables \
modules in mock for a plain package build and produces no module.
1. Branch is the module branch, "c8-stream-<stream>" / "a8-stream-<stream>" \
(e.g. "c8-stream-1.641"); module is the repo in git.almalinux.org/modules.
2. When rebuilding a module, first look at the previous builds of it \
(search_builds(project=<module>) + get_build_info): the "module_enable" of \
their tasks shows which dependency stream each build was for (e.g. perl:5.24, \
perl:5.26, ...). Reproduce them as ONE create_module_build per dependency \
stream with dependency_streams=["perl:5.26"], same platform and arches.
3. A dependency the module template leaves without a stream (`perl: []`) MUST \
get one through dependency_streams — the tool refuses otherwise. A build with \
module_enable "perl:" (no stream) fails in mock with "missing groups or \
modules: perl:". If the streams are unknown, ASK the user.
4. Component branches come from ALBS's preview, which gives the a-branch \
("a8-stream-…") only to components with an autopatch/<name> repo. A package \
whose AlmaLinux changes are committed straight in rpms/<name> (php) comes with \
its c-branch — Red Hat's code. When the user names the branch or tag a \
component must build from (or its a-branch carries the change), pass \
component_refs=["php=a8-stream-7.4"]: the ref replaces the preview's and the \
component is built even when ALBS would reuse it. Check the result's \
"Components" lines show the intended refs.
5. ALBS's preview marks a component to build when it finds no released \
packages of its ref — and EVERY component whose rpm is in the modulemd \
`filter` (never shipped, so never "released"), even when unchanged. When the \
user rebuilds a module for a change in some components only, call \
create_module_build(..., dry_run=True) first: it creates nothing and lists \
each component as [build]/[skip] with the reason. Then build just the changed \
ones with only_components=["perl-HTTP-Date"] (or drop unwanted ones with \
skip_components=[...]) and show the plan to the user when it differs from \
what they asked. Skipped components are not rebuilt; the module takes ALBS's \
released packages of them (none for filtered ones — they are not shipped). \
Component names are the rpms/<name> repos; an unknown name is an error.

## Building EPEL packages (SRPMs from dl.fedoraproject.org/pub/epel/)
Pass the SRPM URLs with from_srpm=True and the platform, and leave flavors, \
arch_list, definitions and add_epel_dist UNSET unless the user asked for \
something else — create_build fills them in itself:
- flavors: AlmaLinux-10 → ["EPEL-10", "EPEL-10_altarch"], \
AlmaLinux-Kitten-10 → ["EPEL-10", "EPEL-Kitten-10_altarch"];
- arch_list=["x86_64_v2"] (do NOT ask the user about arches);
- mock definition epel=10 (merged with the user's definitions);
- add_epel_dist=True: per-task dist=".elN_M.alma_altarch" taken from each \
SRPM's release (".el10_3" from "1.el10_3.1" — the part after the dist is dropped).
Whatever is passed explicitly wins (e.g. add_epel_dist=False when the user \
does not want the altarch dist, or flavors=[...] which REPLACES the EPEL \
flavors — then include the EPEL ones). Build one platform per call (their \
EPEL flavors differ) and do not mix EPEL and non-EPEL SRPMs in one call — \
the tool refuses both. Tell the user the "EPEL build:" line of the result.

## Signing builds (requires JWT token)
1. First call get_build_info(build_id) and present a short summary to the user: \
platform, architectures, package list, and flavors. The user needs this to decide \
which sign key to use.
2. Call get_sign_keys() to show available keys so the user can choose.
3. If the build has EPEL*_altarch flavors and was built only for x86_64_v2, \
this is an EPEL-altarch build. Tell the user that EPEL flavors are present \
and the build targets only x86_64_v2, which indicates it should likely be \
signed with an EPEL key.
4. ASK the user to confirm the sign key before signing.
5. Call sign_build(build_id, sign_key_id) to create a sign task.
6. To check whether signing finished, call get_sign_task_status(build_id) — \
it shows each sign task's status (idle/in_progress/completed/failed).

## Restarting and cancelling tests (requires JWT token)
These tools act on PRODUCTION ALBS: they start or stop real test runs. Call them only when the user asked for it, naming the build (or build task).
1. Check the build first with get_build_info(build_id) — it lists the task IDs.
2. restart_build_tests(build_id) asks ALBS to rerun the tests of the candidate build tasks — those whose latest test revision has a failed test; tasks with passing tests are left alone. Keep the default only_failed=True (completed tests are carried over, only failed/cancelled ones run again) unless the user wants every test of those tasks rerun (only_failed=False).
3. restart_build_task_tests(build_task_id) restarts one build task's tests — also the way to rerun tests that passed (only_failed=False) or that were cancelled.
4. The restart tools read every candidate's tests back after the call and report what ALBS actually did: "Restarted" (build task, arch, the new revision, how many tests run again) and "Not restarted" (no new revision, the failed one is still the latest). ALBS re-applies the alts.yaml skip rules before a restart and writes no revision when nothing is left to run — most likely the failed packages are skipped now. Relay both lists as they are, with no need to re-read the tests; a full restart, restart_build_task_tests(build_task_id, only_failed=False), clears such old failures, but only call it when the user asks.
5. cancel_build_tests(build_id) cancels the queued tests and stops the running ones of a build. Cancelled tests are not failed ones: restart them per task with restart_build_task_tests.
6. A restart adds a new test revision. Component tmt tests run from the HEAD of main in tests/<pkg> at that moment, and ALBS caches alts.yaml for ~300 s — after pushing a test or alts.yaml fix, wait ~5 minutes before restarting. The restart tools refuse while tests are still queued or running.

## Creating release plans (requires JWT token)
This server can CREATE a release plan but NEVER performs the actual release \
(it does not commit/publish). Creating a plan is safe: ALBS records a \
"scheduled" release and computes which packages go to which repositories, \
but nothing is published until the plan is committed — which this server \
intentionally does not do.
1. ASK the user for the build id, the target platform, and the target \
product. Use get_products() to list products (id, name, official/community, \
platforms) so the user can choose. Use get_platforms() for platform names.
2. The build must have completed tasks — only completed build tasks go into \
a plan. If the build failed entirely, there is nothing to release.
3. Call create_release_plan(build_id, platform, product). It collects the \
completed build tasks automatically, resolves the platform/product names to \
ids, and creates the scheduled plan. Platform and product names are \
validated against ALBS — unknown names return an error with the valid list.
4. For a PARTIAL build that was superseded by a 'retry failed' build, pass \
whole_packages_only=True so only packages whose every arch task completed \
are included (half-built packages are dropped).
5. Report the plan: status (scheduled), the source packages and target \
repositories. Make clear to the user that NOTHING has been published — it \
is only a plan.
6. To view an existing plan later, call get_release_plan(release_id).
7. If the user asks to actually release / commit / publish, call \
commit_release — it is intentionally blocked and explains that only plans \
are supported here.

## Creating errata / advisories (requires JWT token)
AlmaLinux-issued advisories are numbered ALSA-YYYY:A001, A002, ... — one counter \
per year shared by all platforms.
The user gives ONLY:
- the package or module name the advisory is for (e.g. "kernel", "nodejs:24") \
and the list of CVEs it fixes (one or more), OR one RHSA;
- one or more ALBS builds (IDs or build URLs). A build may contain other \
packages too — only the named package's RPMs go in.
Everything else is filled automatically — do NOT ask the user for it: the ID, \
the dates (today, unless the user names a date), the title ("<package> security \
update"), the description (the package text from the newest earlier advisory \
for that package + a "Security Fix(es)" list of the CVEs), the CVE information \
(severity, CVSS, CWE, public date from Red Hat), the references (each CVE and \
its bugzilla) and the packages. With an RHSA, the title, description, CVEs and \
severity all come from the RHSA, and the package from its source packages.
1. Call preview_errata(builds, cves=[...], package="...") — or \
preview_errata(builds, rhsa="RHSA-...") — with ALL CVEs and ALL builds in one \
call. It creates nothing. If the user named no package for CVEs, omit package: \
the package is then picked from Red Hat's affected-package data. One advisory is \
made per platform and package: builds of the same package on the same platform \
(a build plus its retry build) merge into one; a build with that package for \
another platform becomes its own advisory.
2. Show the user the preview: the proposed IDs, platform, builds, title, \
severity, dates, module, the source packages included and those left out, the \
package count, where the description came from, references, and every NOTE. \
A NOTE that Red Hat does not tie a CVE to the package usually means a wrong \
CVE ID — ask the user to confirm or fix the CVE list before creating. A NOTE \
that no earlier advisory has package text means the description is only the \
fix list — offer to pass description=... with the package text.
   ALWAYS tell the user about EVERY failed or cancelled build task — the `!!!` \
banner and each `! FAILED` / `! CANCELLED` line, in the preview, in the \
create_errata result and in error messages alike. This holds even when a retry \
build covers the arch or the package is left out of the advisory: never drop, \
merge away or soften a failure. When a failure leaves packages out of an \
advisory ("NOT in the advisory"), ask whether a retry build should be added.
   If the preview reports `!! DUPLICATE` — an existing advisory on the same \
platform already covers these CVEs for the same package (e.g. the ALSA imported \
from the RHSA) — tell the user which one and STOP: a second advisory is almost \
never wanted. create_errata refuses it unless force=True; pass force=True only \
when the user explicitly says to create it anyway after seeing the duplicate. \
NOTE lines about the same CVE in another package's advisory (kernel vs \
kernel-rt, another module stream) are informational.
3. If preview reports that nothing in a build is affected, ask the user which \
package the advisory is for and pass it as package="...". A modular build's \
module stream is set automatically (package "nodejs" or "nodejs:24" on a \
nodejs:24 module build → module "nodejs:24", title "nodejs:24 security update").
4. ASK the user to confirm, then call create_errata with exactly the same \
arguments (plus force=True only in the duplicate case above). Do not pick advisory IDs, dates or severity yourself — create_errata \
renumbers from the latest ALBS ID right before creating.
5. ALBS stores new advisories in the background; create_errata waits until \
each one is stored and only then reports "Created". If it returns \
"Error: ... not confirmed", check with get_errata(advisory_id) a bit later — \
never call create_errata a second time for it, that would make a duplicate \
advisory under the next ID. "Error: ID collision" means another advisory holds \
the ID and ours was most likely dropped: tell the user. Creating an advisory \
does not release it.
6. To look at an existing advisory (e.g. an earlier ALSA-2026:A001 as an \
example), call get_errata(advisory_id).

## Important notes
- Read-only tools work without authentication.
- Build/release/errata creation, signing, test restarts/cancellation and sign \
key listing require a JWT token.
- Product, release and errata viewing (get_products, get_release_plan, get_errata, \
preview_errata) are read-only.
- Build deletion is intentionally blocked for safety.
- Committing/performing a release is intentionally blocked — this server \
only creates release plans, never the actual release.
""",
)


# ═══════════════════════════════════════════════════════════════════════
#  READ-ONLY TOOLS  (no JWT required)
# ═══════════════════════════════════════════════════════════════════════


@mcp.tool()
async def get_platforms() -> str:
    """Get all available platforms and their supported architectures from ALBS.

    Returns the list of platforms with arch_list fetched dynamically
    from the build system.
    """
    return await cmd.get_platforms()


@mcp.tool()
async def get_build_info(build_id: int) -> str:
    """Get build details: tasks, statuses, packages, architectures.

    Returns a summary of the build including each task's status,
    architecture, package name, and whether it has sign tasks. Also lists
    any linked builds (their -br repos are mixed into the buildroot), which
    is needed to accurately reproduce a similar rebuild.
    """
    return await cmd.get_build_info(build_id)


@mcp.tool()
async def get_failed_tasks(build_id: int) -> str:
    """Get failed tasks for a build with their available log files.

    Shows only tasks that failed, along with log file names.
    Key logs for debugging: mock_build, mock_stderr, mock_root.
    """
    return await cmd.get_failed_tasks(build_id)


@mcp.tool()
async def download_log(build_id: int, filename: str) -> str:
    """Download a build log file to local filesystem.

    The file will be saved to $ALBS_LOG_DIR/<build_id>/<filename>
    (default: /tmp/albs-logs/<build_id>/<filename>).
    After downloading, use read_log_tail to read the contents.
    """
    return await cmd.download_log(build_id, filename)


@mcp.tool()
async def search_log(
    build_id: int,
    filename: str,
    pattern: str | None = None,
    before: int = LOG_SEARCH_BEFORE,
    after: int = LOG_SEARCH_AFTER,
    max_matches: int = LOG_SEARCH_MAX_MATCHES,
    max_line_chars: int = LOG_MAX_LINE_CHARS,
    max_chars: int = LOG_MAX_RESULT_CHARS,
) -> str:
    """Find the failure in a build log: grep it and return each hit with context.

    START HERE when investigating a failed build — do not read tails first.
    In a parallel `make -j` log the real compile error sits hundreds of lines
    above the end, so the tail shows only `make: *** Error 2`: the symptom, not
    the cause. This finds the cause in one call.

    `pattern` is a Python regex; omit it to use the built-in build-failure
    signatures (compiler/link errors, failed patch hunks, unresolved
    BuildRequires, RPM packaging errors, %check failures, OOM/network trouble).
    Matched lines are prefixed `>>>` and every line is numbered, so a hit's
    number can be fed straight to read_log_range to see more.

    Only the first `max_matches` hits are reported — the first error is the root
    cause and the rest are cascades — but the header counts all of them. Lines
    are clipped to `max_line_chars` around the match (0 = verbatim, needed when
    quoting an exact multi-KB command line). The log is downloaded
    automatically if not already on disk.
    """
    return await cmd.search_log(
        build_id, filename, pattern, before, after, max_matches,
        max_line_chars, max_chars,
    )


@mcp.tool()
async def read_log_tail(
    build_id: int,
    filename: str,
    lines: int = LOG_LINES_PER_CHUNK,
    max_line_chars: int = LOG_MAX_LINE_CHARS,
    before_line: int | None = None,
    max_chars: int = LOG_MAX_RESULT_CHARS,
) -> str:
    """Read a page of a build log from the end, and page upward from there.

    Good for how the build terminated (`RPM build errors:`, the mock
    exception). To FIND a compile error, use search_log — the end of a
    `make -j` log holds only the wrapper error.

    One call returns as many lines as fit in `max_chars` (~10k tokens), up to
    `lines` lines. That budget is what sizes the page: the same budget is about
    165 lines of a mock_build log or 350 of a mock_root, so a fixed line count
    would be wrong for one of them. The result ends with the exact call for the
    page above it — `before_line=<first line shown>` — so walking a log bottom
    to top needs no arithmetic and skips nothing.

    `before_line=N` reads the page ending at line N-1. Each line is clipped to
    `max_line_chars` (0 = verbatim); keep the clip on, mock_build lines can be
    several KB of gcc flags. The log is downloaded automatically if not already
    on disk — no need to call download_log first.
    """
    return await cmd.read_log_tail(
        build_id, filename, lines, max_line_chars, before_line, max_chars
    )


@mcp.tool()
async def read_log_range(
    build_id: int,
    filename: str,
    start_line: int,
    end_line: int,
    max_line_chars: int = LOG_MAX_LINE_CHARS,
    max_chars: int = LOG_MAX_RESULT_CHARS,
) -> str:
    """Read a specific range of lines from a build log.

    Use this to widen the window around a line number that search_log
    reported, or to inspect an earlier section. Reads forward from
    `start_line`; a range too large for `max_chars` stops early and tells you
    the call to continue with, so nothing is silently lost.

    Each line is clipped to `max_line_chars` (0 = verbatim). The log is
    downloaded automatically if not already on disk — no need to call
    download_log first.
    """
    return await cmd.read_log_range(
        build_id, filename, start_line, end_line, max_line_chars, max_chars
    )


@mcp.tool()
async def list_build_logs(build_id: int) -> str:
    """List all available log files for a build from the server.

    Shows all log and config files stored in Pulp for this build.
    """
    return await cmd.list_build_logs(build_id)


@mcp.tool()
async def search_builds(
    page: int = 1,
    project: str | None = None,
    is_running: bool | None = None,
) -> str:
    """Search builds on ALBS. Returns a page of builds.

    Each build line carries its task count, failed count, and release state,
    then the packages as full NVRs (``mingw-glib2-2.89.2-1.el10``) so a version
    question can be answered without opening the build. When `project` is set,
    the packages that matched it are listed on their own ``match:`` line — the
    remaining ones are summarised and may be truncated.

    Args:
        page: Page number (default 1).
        project: Filter by project/package name.
        is_running: Filter by running status.
    """
    return await cmd.search_builds(page, project, is_running)


@mcp.tool()
async def get_sign_task_status(build_id: int) -> str:
    """Get the status of sign tasks for a build.

    Use this after sign_build to check whether signing completed or failed.
    Returns each sign task's ID, status (idle/in_progress/completed/failed),
    and sign key ID. No authentication required.
    """
    return await cmd.get_sign_task_status(build_id)


@mcp.tool()
async def get_products() -> str:
    """List all products on ALBS. No authentication required.

    Returns each product's id, name, official/community flag, and the
    platforms it covers. Use this to pick the target product when creating
    a release plan with create_release_plan.
    """
    return await cmd.get_products()


@mcp.tool()
async def get_release_plan(release_id: int) -> str:
    """View an existing release plan. No authentication required.

    Returns the release status (scheduled/in_progress/completed/failed/
    reverted), product, platform, the source packages it covers, and the
    target repositories.
    """
    return await cmd.get_release_plan(release_id)


@mcp.tool()
async def get_errata(errata_id: str, platform: str | None = None) -> str:
    """View an existing errata / advisory on ALBS. No authentication required.

    Returns title, severity, release status, issued/updated dates, module,
    references (CVE, bugzilla), package count with source packages and
    builds, and the description — for every platform the ID exists on, or
    only `platform` (e.g. "AlmaLinux-9").

    Use it to confirm an advisory made by create_errata (ALBS stores them in
    the background, so it can take a few seconds to appear) or to look at an
    earlier one as an example, e.g. get_errata("ALSA-2026:A001").
    """
    return await cmd.get_errata(errata_id, platform)


@mcp.tool()
async def preview_errata(
    builds: list[int | str],
    cves: list[str] | None = None,
    rhsa: str | None = None,
    package: str | None = None,
    issued_date: str | None = None,
    updated_date: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> str:
    """Preview the AlmaLinux advisories create_errata would create. Creates nothing.

    Call this first and show the result to the user before create_errata.
    Takes the same arguments as create_errata and runs the same logic, so
    what it shows is what gets created. Input is just the package (or
    module), the CVEs — or one RHSA instead — and the build(s); the rest is
    filled automatically: provisional IDs (ALSA-YYYY:Annn, after the latest
    AlmaLinux advisory of the year), dates (today), title, description
    (package text from the newest earlier advisory for the package + the CVE
    fix list), CVE information and references from Red Hat, the module of a
    modular build, and the binary packages (no src / debuginfo /
    debugsource) of the named package only. One advisory per platform and
    package; a build plus its retry build for the same package merge.

    Every failed or cancelled task of the builds is listed as a `! FAILED` /
    `! CANCELLED` line under a `!!!` banner — also when a retry build covers
    the arch or the package is left out. Report every one of them to the user,
    and every NOTE line.

    Existing advisories on the same platform that already reference the CVEs
    are looked up: for the same package they are flagged `!! DUPLICATE`
    (create_errata will refuse unless force=True); for other packages they
    are NOTE lines.

    Args:
        builds: ALBS build IDs or build URLs
                (e.g. [54743, "https://build.almalinux.org/build/54757"]).
                A build may contain other packages too.
        cves: CVE IDs the advisory fixes (e.g. ["CVE-2026-31431",
              "CVE-2026-43284"]). Pass cves OR rhsa, not both.
        rhsa: One Red Hat advisory (e.g. "RHSA-2026:13566"); its title,
              description, CVEs and severity are used.
        package: Package or module name the advisory is for ("kernel",
                 "nodejs:24" or "nodejs"). Selects that package's RPMs from
                 the builds and names the title. Default: the packages Red
                 Hat lists as affected.
        issued_date: YYYY-MM-DD. Default: today. Its year is the year in
                     the advisory ID.
        updated_date: YYYY-MM-DD. Default: issued_date.
        title: Override the title (without the severity — ALBS prefixes it).
        description: Override the whole description text.
    """
    return await cmd.preview_errata(
        builds=builds,
        cves=cves,
        rhsa=rhsa,
        package=package,
        issued_date=issued_date,
        updated_date=updated_date,
        title=title,
        description=description,
    )


# ═══════════════════════════════════════════════════════════════════════
#  AUTHENTICATED TOOLS  (JWT required)
# ═══════════════════════════════════════════════════════════════════════


@mcp.tool()
async def get_sign_keys() -> str:
    """Get available sign keys from ALBS. Requires JWT token.

    Returns key ID, name, keyid (GPG fingerprint short), and
    associated platform IDs needed for sign_build.
    """
    return await cmd.get_sign_keys()


@mcp.tool()
async def get_flavors() -> str:
    """List all available platform flavors on ALBS.

    Returns flavor names and IDs, useful for verifying correct flavor names
    before creating builds with the flavors parameter.
    """
    return await cmd.get_flavors()


@mcp.tool()
async def create_build(
    platform: str | None = None,
    platforms: list[str] | None = None,
    packages: list[str] | None = None,
    git_urls: list[str] | None = None,
    branch: str | None = None,
    from_tag: bool = False,
    from_srpm: bool = False,
    tags: list[str] | None = None,
    arch_list: list[str] | None = None,
    skip_tests: bool = False,
    add_epel_dist: bool | None = None,
    beta: bool = False,
    secureboot: bool = False,
    nosecureboot: bool = False,
    excludes: str | None = None,
    definitions: dict[str, str] | None = None,
    linked_builds: list[int] | None = None,
    flavors: list[str] | None = None,
    with_opts: list[str] | None = None,
    without_opts: list[str] | None = None,
    modules: list[str] | None = None,
    independent_tasks: bool = False,
    use_build_configs: bool = True,
    package_refs: list[str] | None = None,
) -> str:
    """Create a new build on ALBS. Requires JWT token.

    Applies the per-package overrides of build_configs
    (git.almalinux.org/almalinux/build_configs) automatically: extra flavors,
    Secure Boot, linked builds and per-task mock_options. Packages needing
    different flavors / Secure Boot are split into separate builds.

    Platforms and allowed architectures are fetched dynamically from ALBS.
    Use get_platforms to see available options.

    EPEL builds (from_srpm with SRPM URLs from dl.fedoraproject.org/pub/epel/)
    get, for each of flavors / arch_list / definitions["epel"] /
    add_epel_dist the caller leaves unset: the platform's EPEL flavors
    (AlmaLinux-10: EPEL-10, EPEL-10_altarch; AlmaLinux-Kitten-10: EPEL-10,
    EPEL-Kitten-10_altarch), arch_list ["x86_64_v2"], the build-level mock
    definition epel=10 (merged into definitions) and add_epel_dist=True. A
    value passed explicitly, even an empty one, is kept. It is an error to
    mix EPEL and non-EPEL SRPMs in one build, to pass EPEL URLs without
    from_srpm, to build them on a platform without EPEL defaults (unless
    flavors and definitions {"epel": N} are given) or on platforms whose
    EPEL flavors differ (one build per platform).

    Args:
        platform: Target platform (single). Use get_platforms to see available options.
        platforms: List of target platforms to build on (e.g. ["AlmaLinux-8", "AlmaLinux-9"]).
                   Can be used alone or combined with platform. At least one must be provided.
        packages: List of package names (for git/branch) or SRPM URLs (for from_srpm).
                  For from_tag: use "pkg_name tag_name" format or just "tag_name".
                  At least one of packages or git_urls must be provided.
        git_urls: List of custom Git repository URLs to build from
                  (e.g. ["https://github.com/user/repo.git"]). Use for repos
                  outside git.almalinux.org/rpms. The branch parameter sets the
                  git ref. For from_tag, use "url tag_name" format.
                  Cannot be used with from_srpm.
        branch: Git branch to build from (e.g. "a8", "c9s") — the default ref
                of every package without its own in package_refs.
        from_tag: Build from git tags instead of branch.
        from_srpm: Build from source RPM URLs.
        tags: Explicit tags for each package when from_tag=True
              (must match packages length).
        arch_list: Architectures to build. Default: all for the platform;
                   ["x86_64_v2"] for EPEL builds.
        skip_tests: Disable %check phase by adding
                    --define "__spec_check_template exit 0;" to mock definitions.
        add_epel_dist: Extract the .elN / .elN_M dist from each package
                       name/URL (without what follows it in the release:
                       "1.el10_3.1" → ".el10_3") and set it as a per-task
                       mock definition: dist=".elN_M.alma_altarch". Only
                       works with from_tag or from_srpm. Default: True for
                       EPEL builds, False otherwise; pass False to turn it
                       off for an EPEL build.
        beta: Enable beta flavor.
        secureboot: Enable SecureBoot signing.
        nosecureboot: Override secureboot requirement for SB packages.
        excludes: Space-separated packages to exclude from mock.
        definitions: Dict of mock definitions, e.g. {"dist": ".el9"}. EPEL
                     builds get "epel": "10" added unless it is given.
        linked_builds: Build IDs to link.
        flavors: Additional flavor names. Given for an EPEL build, they
                 replace the EPEL default flavors.
        with_opts: Mock --with options.
        without_opts: Mock --without options.
        modules: Modules to enable in mock, e.g. ["nodejs:18"]. To BUILD a
                 module (stream) use create_module_build instead.
        independent_tasks: When True, disables the per-platform sequential
                           task chain so packages build independently / in
                           parallel within each platform (the default ALBS
                           behavior chains task N's start on task N-1's
                           completion). Applied to every platform entry in
                           the payload. Default: False.
        use_build_configs: Apply build_configs overrides (default True). Set
                           False only when the user explicitly asks to build
                           without them.
        package_refs: Per-package git ref as "package=ref", overriding branch
                      (or the tag of a from_tag build) for that package, e.g.
                      ["mod_http2=c8", "httpd=imports/c8-stream-2.4/httpd-2.4.37-65.el8.13"].
                      package is a name from packages, or a git_urls URL / its
                      repo name. ref is a branch or tag: looked up on
                      git.almalinux.org (must exist, sent as ref_type
                      branch/tag); refs of other hosts are sent unchecked as a
                      branch. If every package has one, branch may be omitted.
                      Not with from_srpm.
    """
    return await cmd.create_build(
        platform=platform,
        platforms=platforms,
        packages=packages,
        git_urls=git_urls,
        branch=branch,
        from_tag=from_tag,
        from_srpm=from_srpm,
        tags=tags,
        arch_list=arch_list,
        skip_tests=skip_tests,
        add_epel_dist=add_epel_dist,
        beta=beta,
        secureboot=secureboot,
        nosecureboot=nosecureboot,
        excludes=excludes,
        definitions=definitions,
        linked_builds=linked_builds,
        flavors=flavors,
        with_opts=with_opts,
        without_opts=without_opts,
        modules=modules,
        independent_tasks=independent_tasks,
        use_build_configs=use_build_configs,
        package_refs=package_refs,
    )


@mcp.tool()
async def create_module_build(
    platform: str,
    module: str,
    branch: str,
    dependency_streams: list[str] | None = None,
    arch_list: list[str] | None = None,
    module_platform_version: str | None = None,
    module_version: str | None = None,
    skip_tests: bool = False,
    beta: bool = False,
    flavors: list[str] | None = None,
    excludes: str | None = None,
    definitions: dict[str, str] | None = None,
    linked_builds: list[int] | None = None,
    independent_tasks: bool = False,
    component_refs: list[str] | None = None,
    only_components: list[str] | None = None,
    skip_components: list[str] | None = None,
    dry_run: bool = False,
) -> str:
    """Create a MODULE build on ALBS (modular stream, e.g. perl-DBI:1.641 on
    AlmaLinux-8). Requires JWT token.

    Does what the web UI does for a module: reads modules.yaml of the module
    branch via ALBS's module preview, builds the components the preview
    marks (or the ones you choose, like the UI's module editor), and lets
    ALBS compute module version, context and the .module_elX... dist.
    One module per build. Do NOT use create_build(modules=[...]) for this —
    that only enables modules in mock for a plain package build.

    The result lists every component as "[build]" or "[skip]" with the git
    ref and why: the ALBS preview (not released yet / already built, or rpm
    in the modulemd filter — ALBS rebuilds those EVERY time) or the user
    parameter that decided. A skipped component is not built; the module
    gets ALBS's released packages of it (none for a filtered one).

    Args:
        platform: Target platform with modularity (AlmaLinux-8, AlmaLinux-9).
        module: Module repo name in git.almalinux.org/modules (e.g. "perl-DBI")
                or a full module git URL.
        branch: Module branch, e.g. "c8-stream-1.641" (stream = part after
                "stream-"). Component branches come from the module preview.
        dependency_streams: "name:stream" per module dependency to build
                against, e.g. ["perl:5.26"]. REQUIRED for every dependency
                the template leaves without a stream (modulemd `perl: []`) —
                one build per stream; the tool errors out listing them.
                Overrides a template stream; a module the template does not
                mention is only enabled in mock.
        arch_list: Architectures. Default: all for the platform.
        module_platform_version: Platform version for the module, e.g. "8.10".
                Default: newest (as the UI does).
        module_version: Explicit module version. Default: generated by ALBS.
        skip_tests: Disable %check (__spec_check_template).
        beta: Enable beta flavor.
        flavors: Additional flavor names.
        excludes: Space-separated packages to exclude from mock.
        definitions: Extra build-level mock definitions.
        linked_builds: Build IDs to link.
        independent_tasks: Build component tasks in parallel, not chained.
        component_refs: "component=git_ref" to build a component from another
                branch or tag than the preview's, and build it even when ALBS
                would reuse its released packages, e.g. ["php=a8-stream-7.4"].
                ALBS's preview gives the a-branch only to components with an
                autopatch/<name> repo; a package patched straight in rpms/
                (php) comes with its c-branch. Each ref must exist in git.
        only_components: Build exactly these components (even ones ALBS would
                reuse) and skip all the others, e.g. ["perl-HTTP-Date"]. Names
                are the component repos (rpms/<name>); unknown ones are an
                error listing the components. component_refs entries are
                built too.
        skip_components: Do not build these components; the others as the
                preview says, e.g. the filtered ["perl-Test-Pod"]. Not with
                only_components or with a component_refs entry.
        dry_run: Show the plan (dependencies, each component's ref,
                [build]/[skip] and why) and create NOTHING. Same validation
                as a real call.
    """
    return await cmd.create_module_build(
        platform=platform,
        module=module,
        branch=branch,
        dependency_streams=dependency_streams,
        arch_list=arch_list,
        module_platform_version=module_platform_version,
        module_version=module_version,
        skip_tests=skip_tests,
        beta=beta,
        flavors=flavors,
        excludes=excludes,
        definitions=definitions,
        linked_builds=linked_builds,
        independent_tasks=independent_tasks,
        component_refs=component_refs,
        only_components=only_components,
        skip_components=skip_components,
        dry_run=dry_run,
    )


@mcp.tool()
async def sign_build(build_id: int, sign_key_id: int = 4) -> str:
    """Sign a build on ALBS. Requires JWT token.

    Use get_sign_keys to see available sign key IDs.

    Args:
        build_id: The build ID to sign.
        sign_key_id: Sign key ID (default: 4). Use get_sign_keys to list.
    """
    return await cmd.sign_build(build_id, sign_key_id)


@mcp.tool()
async def restart_build_tests(build_id: int, only_failed: bool = True) -> str:
    """Restart the failed tests of a build on PRODUCTION ALBS. Requires JWT token.

    This starts real test runs (ALTS) on build.almalinux.org — call it only
    when the user asked for a test restart. The candidates are the build
    tasks whose latest test revision has a failed test; tasks whose tests
    passed are left alone (restart those with restart_build_task_tests).
    Refuses while tests of the candidates are still queued or running.

    After the call it reads every candidate's tests back and reports what
    ALBS did: "Restarted" (task, arch, new revision, tests to run) and "Not
    restarted" (no new revision, the failed one is still the latest). ALBS
    re-applies the alts.yaml skip rules first and writes no revision when
    nothing is left to run — usually the failed packages are skipped now;
    restart_build_task_tests(id, only_failed=False) clears those failures.
    Component tmt tests run from the HEAD of main in tests/<pkg>, and ALBS
    caches alts.yaml for ~300 s, so a fix pushed seconds ago may not apply
    yet.

    Args:
        build_id: The build ID.
        only_failed: True (default) reruns only the failed/cancelled tests of
            those tasks and carries the completed ones over; False reruns
            every test of those tasks.
    """
    return await cmd.restart_build_tests(build_id, only_failed)


@mcp.tool()
async def restart_build_task_tests(
    build_task_id: int, only_failed: bool = True
) -> str:
    """Restart the tests of one build task on PRODUCTION ALBS. Requires JWT token.

    This starts real test runs (ALTS) on build.almalinux.org — call it only
    when the user asked for a test restart (get_build_info lists task IDs).
    Use it to rerun one package/arch, tests that passed (only_failed=False),
    or tests cancelled by cancel_build_tests. Refuses while the task's tests
    are still queued or running.

    After the call it reads the task's tests back and reports "Restarted"
    with the new revision, or "Not restarted" when ALBS wrote none: it
    re-applies the alts.yaml skip rules first, and with only_failed=True the
    failed packages are then usually skipped — only_failed=False clears those
    failures. Component tmt tests run from the HEAD of main in tests/<pkg>,
    and ALBS caches alts.yaml for ~300 s.

    Args:
        build_task_id: The build task ID (task_id in get_build_info).
        only_failed: True (default) reruns only the tests that did not
            complete and carries the completed ones over; False reruns all.
    """
    return await cmd.restart_build_task_tests(build_task_id, only_failed)


@mcp.tool()
async def cancel_build_tests(build_id: int) -> str:
    """Cancel the queued and running tests of a build on PRODUCTION ALBS. Requires JWT token.

    Call it only when the user asked to stop a build's tests. Queued test
    tasks are marked cancelled at once; ALTS is asked to stop the running
    ones. Cancelled tests are not restarted by restart_build_tests — rerun
    them per task with restart_build_task_tests.

    Args:
        build_id: The build ID.
    """
    return await cmd.cancel_build_tests(build_id)


@mcp.tool()
async def create_release_plan(
    build_id: int,
    platform: str,
    product: str,
    build_ids: list[int] | None = None,
    whole_packages_only: bool = False,
) -> str:
    """Create a release PLAN on ALBS. Requires JWT token.

    Creates a "scheduled" release and computes which packages go to which
    repositories. It NEVER performs the actual release — nothing is
    published. Committing the plan (the real release) is intentionally not
    supported here.

    The completed build tasks are collected automatically; the build must
    have completed tasks. Platform and product names are validated against
    ALBS — use get_platforms() and get_products() to see valid names.

    Args:
        build_id: The build to release.
        platform: Target platform name (e.g. "AlmaLinux-9").
        product: Target product name (e.g. "AlmaLinux", "epel-al").
                 Use get_products() to list available products.
        build_ids: Optional additional build ids to include in the same plan.
        whole_packages_only: When True, include only packages whose every
                             architecture task completed (drop half-built
                             packages). Use for a PARTIAL build superseded by
                             a 'retry failed' build. Default: False.
    """
    return await cmd.create_release_plan(
        build_id=build_id,
        platform=platform,
        product=product,
        build_ids=build_ids,
        whole_packages_only=whole_packages_only,
    )


@mcp.tool()
async def create_errata(
    builds: list[int | str],
    cves: list[str] | None = None,
    rhsa: str | None = None,
    package: str | None = None,
    issued_date: str | None = None,
    updated_date: str | None = None,
    title: str | None = None,
    description: str | None = None,
    force: bool = False,
) -> str:
    """Create AlmaLinux errata / advisories (ALSA-YYYY:Annn) on ALBS. Requires JWT token.

    Run preview_errata with the same arguments first and get the user's
    confirmation. IDs are assigned here, right before creating, as the next
    free AlmaLinux numbers of the issue year (one counter for all
    platforms), in platform order. Fails without creating anything if an ID
    is already taken. ALBS stores advisories in the background, so each one
    is polled for until ALBS lists it under its ID (up to 3 minutes) before
    the next is numbered — the call can take a while, and "Created" means
    stored. An `Error: ... not confirmed` or `Error: ID collision` result
    means that advisory may be missing: check it with get_errata and never
    just retry with the same ID. Nothing is released. The result repeats every
    failed / cancelled build task (`! FAILED` lines) — report them to the user.

    Refuses, creating nothing, when an advisory would duplicate an existing
    one (same platform and package already covered for these CVEs — the
    `!! DUPLICATE` lines of preview_errata), unless force=True.

    Args:
        builds: ALBS build IDs or build URLs.
        cves: CVE IDs the advisory fixes. Pass cves OR rhsa, not both.
        rhsa: One Red Hat advisory, e.g. "RHSA-2026:13566".
        package: Package or module name the advisory is for.
                 Default: the packages Red Hat lists as affected.
        issued_date: YYYY-MM-DD. Default: today.
        updated_date: YYYY-MM-DD. Default: issued_date.
        title: Override the title (without the severity prefix).
        description: Override the whole description text.
        force: Create even when preview reported `!! DUPLICATE`. Only when
               the user explicitly asks for it after seeing the duplicate.
    """
    return await cmd.create_errata(
        builds=builds,
        cves=cves,
        rhsa=rhsa,
        package=package,
        issued_date=issued_date,
        updated_date=updated_date,
        title=title,
        description=description,
        force=force,
    )


@mcp.tool()
async def commit_release(release_id: int) -> str:
    """Commit (perform) a release. CURRENTLY BLOCKED.

    This server only creates release plans. Performing the actual release
    (publishing packages) is intentionally disabled.
    """
    return await cmd.commit_release(release_id)


@mcp.tool()
async def delete_build(build_id: int) -> str:
    """Delete a build. CURRENTLY BLOCKED.

    This operation is intentionally disabled for safety.
    """
    return await cmd.delete_build(build_id)


# ═══════════════════════════════════════════════════════════════════════
#  PROMPTS  (user-invoked slash commands)
# ═══════════════════════════════════════════════════════════════════════


@mcp.prompt(
    title="Investigate a failed ALBS build",
    description="Seed the build-failure investigation workflow for a build ID.",
)
def investigate_build(build_id: str) -> str:
    """User-invoked entry point for the build-failure investigation workflow.

    Thin wrapper: it parameterizes the investigation workflow that already
    lives in the server instructions by build_id. The detailed rationale
    (why search before reading, why a tail is not the cause) stays in the
    instructions and is not duplicated here.
    """
    return (
        f"Investigate why ALBS build {build_id} failed.\n\n"
        "Follow the build-failure investigation workflow from the albs-mcp "
        "server instructions:\n"
        f"1. Call get_build_info({build_id}) to see all tasks and statuses.\n"
        f"2. Call get_failed_tasks({build_id}) to list failed tasks and their "
        "log files (★ marks the key logs).\n"
        "3. For each failed task, run search_log on the key logs (it "
        "auto-downloads) to locate the failure — mock_root for "
        "chroot/dependency issues, mock_stderr for crashes, mock_build for the "
        "compile. Then use read_log_tail and read_log_range around the line "
        "numbers it reports. Never read a large mock_build log from line 1.\n"
        "3a. If the search comes up empty, page the log bottom-up: call "
        "read_log_tail, then copy the `↑ earlier:` call it prints to get the "
        "page above, and repeat. Do not guess read_log_range windows.\n"
        "4. Report the root cause of the failure, citing the log evidence: the "
        "file, line, and diagnostic. `make: *** [Makefile:NNNN: all] Error 2` "
        "is a symptom, not a root cause — keep digging until you have the "
        "error that caused it."
    )


@mcp.prompt(
    title="Create an ALBS release plan",
    description="Seed the release-plan workflow for a build ID (never releases).",
)
def release_plan(build_id: str) -> str:
    """User-invoked entry point for the release-plan workflow.

    Thin wrapper: it parameterizes the release-plan workflow that already
    lives in the server instructions by build_id. The detailed rationale
    (only completed tasks, never commit/publish) stays in the instructions
    and is not duplicated here.
    """
    return (
        f"Create a release plan for ALBS build {build_id}. Do NOT perform "
        "the actual release — only create the plan.\n\n"
        "Follow the release-plan workflow from the albs-mcp server "
        "instructions:\n"
        f"1. Call get_build_info({build_id}) to confirm the platform and "
        "that the build has completed tasks.\n"
        "2. Call get_products() and ask me which product to release to "
        "(and confirm the platform).\n"
        f"3. Call create_release_plan({build_id}, platform, product) to "
        "create the scheduled plan.\n"
        "4. Report the plan (status, source packages, target repositories) "
        "and make clear that nothing has been published — it is only a plan. "
        "Never call commit_release."
    )


@mcp.prompt(
    title="Create AlmaLinux errata",
    description="Seed the errata workflow for a CVE/RHSA and ALBS build(s).",
)
def new_errata(advisory: str, builds: str, package: str = "") -> str:
    """User-invoked entry point for the errata-creation workflow.

    Thin wrapper: it parameterizes the errata workflow that already lives in
    the server instructions by the CVE(s)/RHSA, the builds and the package.
    The rules (everything else is automatic, preview first, report every
    failure) stay in the instructions and are not duplicated here.
    """
    subject = f"for {package} " if package else ""
    package_arg = f'package="{package}", ' if package else ""
    return (
        f"Create AlmaLinux errata {subject}fixing {advisory}, from ALBS "
        f"build(s): {builds}.\n\n"
        "Follow the errata workflow from the albs-mcp server instructions:\n"
        f"1. Call preview_errata with all the builds, {package_arg}and "
        "cves=[...] for CVE IDs — or rhsa=\"...\" for a Red Hat advisory "
        "(then everything comes from it). Everything else (ID, dates, title, "
        "description, CVE info, references, packages) is filled "
        "automatically.\n"
        "2. Show me the preview — IDs, platforms, titles, severity, dates, "
        "module, included and left-out source packages, description source, "
        "references, NOTEs — and EVERY failed or cancelled build task it "
        "reports, then wait for my confirmation.\n"
        "3. Call create_errata with the same arguments, then confirm the "
        "result with get_errata."
    )


def main():
    import argparse

    parser = argparse.ArgumentParser(description="ALBS MCP Server")
    parser.add_argument(
        "--token",
        type=str,
        default=None,
        help="ALBS JWT token for authenticated operations",
    )
    parser.add_argument(
        "--log-dir",
        type=str,
        default=None,
        help="Directory for downloaded logs (default: /tmp/albs-logs)",
    )
    args = parser.parse_args()

    if args.token:
        os.environ["ALBS_JWT_TOKEN"] = args.token
    if args.log_dir:
        os.environ["ALBS_LOG_DIR"] = args.log_dir

    mcp.run()


if __name__ == "__main__":
    main()
