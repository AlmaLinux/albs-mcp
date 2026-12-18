"""CLI interface for AlmaLinux Build System.

Alternative to the MCP server — same functionality, invoked via shell commands.
Delegates to _commands.py to avoid duplicating formatting logic.
Does NOT import the MCP stack.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from . import _commands as cmd
from .constants import (
    LOG_MAX_LINE_CHARS,
    LOG_MAX_RESULT_CHARS,
    LOG_SEARCH_AFTER,
    LOG_SEARCH_BEFORE,
    LOG_SEARCH_MAX_MATCHES,
)

_ERROR_PREFIXES = ("Error", "Auth error")


def _run(coro):
    return asyncio.run(coro)


def _init(args: argparse.Namespace) -> None:
    """Apply global options and reset the client."""
    if getattr(args, "token", None):
        os.environ["ALBS_JWT_TOKEN"] = args.token
    if getattr(args, "log_dir", None):
        os.environ["ALBS_LOG_DIR"] = args.log_dir
    cmd.reset_client()


def _exec(coro) -> None:
    """Run an async command, print the result, and exit with proper code."""
    try:
        result = _run(coro)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    print(result)
    if any(result.startswith(p) for p in _ERROR_PREFIXES):
        sys.exit(1)


# ═══════════════════════════════════════════════════════════════════════
#  Subcommand handlers
# ═══════════════════════════════════════════════════════════════════════


def _cmd_platforms(args: argparse.Namespace) -> None:
    _exec(cmd.get_platforms())


def _cmd_build_info(args: argparse.Namespace) -> None:
    _exec(cmd.get_build_info(args.build_id))


def _cmd_failed_tasks(args: argparse.Namespace) -> None:
    _exec(cmd.get_failed_tasks(args.build_id))


def _cmd_build_logs(args: argparse.Namespace) -> None:
    _exec(cmd.list_build_logs(args.build_id))


def _cmd_download_log(args: argparse.Namespace) -> None:
    _exec(cmd.download_log(args.build_id, args.filename))


def _cmd_log_tail(args: argparse.Namespace) -> None:
    _exec(cmd.read_log_tail(
        args.build_id, args.filename, args.lines, args.max_line_chars,
        args.before_line, args.max_chars,
    ))


def _cmd_log_range(args: argparse.Namespace) -> None:
    _exec(cmd.read_log_range(
        args.build_id, args.filename, args.start_line, args.end_line,
        args.max_line_chars, args.max_chars,
    ))


def _cmd_log_search(args: argparse.Namespace) -> None:
    _exec(cmd.search_log(
        args.build_id, args.filename, args.pattern,
        args.before, args.after, args.max_matches, args.max_line_chars,
        args.max_chars,
    ))


def _cmd_search(args: argparse.Namespace) -> None:
    _exec(cmd.search_builds(args.page, args.project, args.running))


def _cmd_sign_keys(args: argparse.Namespace) -> None:
    _exec(cmd.get_sign_keys())


def _cmd_sign_status(args: argparse.Namespace) -> None:
    _exec(cmd.get_sign_task_status(args.build_id))


def _cmd_flavors(args: argparse.Namespace) -> None:
    _exec(cmd.get_flavors())


def _cmd_create_build(args: argparse.Namespace) -> None:
    _exec(cmd.create_build(
        platform=args.platform,
        platforms=args.add_platform or None,
        packages=args.packages or None,
        git_urls=args.git_url or None,
        branch=args.branch,
        from_tag=args.from_tag,
        from_srpm=args.from_srpm,
        tags=args.tag or None,
        arch_list=args.arch or None,
        skip_tests=args.skip_tests,
        add_epel_dist=args.add_epel_dist,
        beta=args.beta,
        secureboot=args.secureboot,
        nosecureboot=args.nosecureboot,
        excludes=args.excludes,
        definitions=args.definitions,
        linked_builds=args.linked_build or None,
        flavors=args.flavor or None,
        with_opts=getattr(args, "with") or None,
        without_opts=args.without or None,
        modules=args.module or None,
        independent_tasks=args.independent_tasks,
        use_build_configs=not args.no_build_configs,
        package_refs=args.package_ref or None,
    ))


def _cmd_create_module_build(args: argparse.Namespace) -> None:
    _exec(cmd.create_module_build(
        platform=args.platform,
        module=args.module,
        branch=args.branch,
        dependency_streams=args.stream or None,
        arch_list=args.arch or None,
        module_platform_version=args.platform_version,
        module_version=args.module_version,
        skip_tests=args.skip_tests,
        beta=args.beta,
        flavors=args.flavor or None,
        excludes=args.excludes,
        definitions=args.definitions,
        linked_builds=args.linked_build or None,
        independent_tasks=args.independent_tasks,
        component_refs=args.component_ref or None,
        only_components=args.only_component or None,
        skip_components=args.skip_component or None,
        dry_run=args.dry_run,
    ))


def _cmd_sign_build(args: argparse.Namespace) -> None:
    _exec(cmd.sign_build(args.build_id, args.key_id))


def _cmd_restart_tests(args: argparse.Namespace) -> None:
    _exec(cmd.restart_build_tests(args.build_id, only_failed=not args.all))


def _cmd_restart_task_tests(args: argparse.Namespace) -> None:
    _exec(cmd.restart_build_task_tests(
        args.build_task_id, only_failed=not args.all,
    ))


def _cmd_cancel_tests(args: argparse.Namespace) -> None:
    _exec(cmd.cancel_build_tests(args.build_id))


def _cmd_products(args: argparse.Namespace) -> None:
    _exec(cmd.get_products())


def _cmd_release_plan(args: argparse.Namespace) -> None:
    _exec(cmd.get_release_plan(args.release_id))


def _cmd_create_release_plan(args: argparse.Namespace) -> None:
    _exec(cmd.create_release_plan(
        build_id=args.build_id,
        platform=args.platform,
        product=args.product,
        build_ids=args.add_build or None,
        whole_packages_only=args.whole_packages_only,
    ))


def _cmd_commit_release(args: argparse.Namespace) -> None:
    _exec(cmd.commit_release(args.release_id))


def _cmd_errata(args: argparse.Namespace) -> None:
    _exec(cmd.get_errata(args.errata_id, args.platform))


def _errata_kwargs(args: argparse.Namespace) -> dict:
    return {
        "builds": args.builds,
        "cves": args.cve or None,
        "rhsa": args.rhsa,
        "package": args.package,
        "issued_date": args.issued_date,
        "updated_date": args.updated_date,
        "title": args.title,
        "description": args.description,
    }


def _cmd_preview_errata(args: argparse.Namespace) -> None:
    _exec(cmd.preview_errata(**_errata_kwargs(args)))


def _cmd_create_errata(args: argparse.Namespace) -> None:
    _exec(cmd.create_errata(
        **_errata_kwargs(args), force=args.force, wait_timeout=args.wait_timeout,
    ))


def _add_errata_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("builds", nargs="+", help="ALBS build IDs or build URLs.")
    p.add_argument(
        "--package", default=None,
        help=(
            'Package or module the advisory is for ("kernel", "nodejs:24"). '
            "Default: the packages Red Hat lists as affected."
        ),
    )
    p.add_argument(
        "--issued-date", default=None,
        help="Issue date, YYYY-MM-DD (default: today).",
    )
    p.add_argument(
        "--updated-date", default=None,
        help="Update date, YYYY-MM-DD (default: the issued date).",
    )
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--cve", action="append", default=[],
        help="CVE the advisory fixes (repeat for multiple).",
    )
    source.add_argument(
        "--rhsa", default=None, help="Red Hat advisory, e.g. RHSA-2026:13566.",
    )
    p.add_argument(
        "--title", default=None,
        help='Title override (default: "<package> security update").',
    )
    p.add_argument("--description", default=None, help="Description override.")


# ═══════════════════════════════════════════════════════════════════════
#  Parser construction
# ═══════════════════════════════════════════════════════════════════════


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="albs",
        description=(
            "CLI for AlmaLinux Build System (build.almalinux.org). "
            "Investigate build failures, create builds, sign packages, "
            "restart tests, create release plans and errata."
        ),
    )
    parser.add_argument(
        "--token", default=None,
        help="ALBS JWT token (or set ALBS_JWT_TOKEN env var).",
    )
    parser.add_argument(
        "--log-dir", dest="log_dir", default=None,
        help="Directory for downloaded logs (default: /tmp/albs-logs).",
    )

    sub = parser.add_subparsers(dest="command")

    # ── platforms ──────────────────────────────────────────────────────
    p = sub.add_parser("platforms", help="List all platforms and architectures.")
    p.set_defaults(func=_cmd_platforms)

    # ── build-info ────────────────────────────────────────────────────
    p = sub.add_parser("build-info", help="Get build details.")
    p.add_argument("build_id", type=int)
    p.set_defaults(func=_cmd_build_info)

    # ── failed-tasks ──────────────────────────────────────────────────
    p = sub.add_parser("failed-tasks", help="Get failed tasks with log files.")
    p.add_argument("build_id", type=int)
    p.set_defaults(func=_cmd_failed_tasks)

    # ── build-logs ────────────────────────────────────────────────────
    p = sub.add_parser("build-logs", help="List log files for a build.")
    p.add_argument("build_id", type=int)
    p.set_defaults(func=_cmd_build_logs)

    # ── download-log ──────────────────────────────────────────────────
    p = sub.add_parser("download-log", help="Download a build log file.")
    p.add_argument("build_id", type=int)
    p.add_argument("filename")
    p.set_defaults(func=_cmd_download_log)

    # ── log-tail ──────────────────────────────────────────────────────
    p = sub.add_parser("log-tail", help="Read last N lines of a downloaded log.")
    p.add_argument("build_id", type=int)
    p.add_argument("filename")
    p.add_argument(
        "-n", "--lines", type=int, default=3000,
        help="Number of lines from the end (default: 3000).",
    )
    p.add_argument(
        "--before-line", type=int, default=None,
        help="Read the page ending just before this line (page upward).",
    )
    p.add_argument(
        "--max-line-chars", type=int, default=LOG_MAX_LINE_CHARS,
        help=f"Clip each line (default: {LOG_MAX_LINE_CHARS}, 0 = verbatim).",
    )
    p.add_argument(
        "--max-chars", type=int, default=LOG_MAX_RESULT_CHARS,
        help=f"Result size budget in chars (default: {LOG_MAX_RESULT_CHARS}, 0 = unlimited).",
    )
    p.set_defaults(func=_cmd_log_tail)

    # ── log-range ─────────────────────────────────────────────────────
    p = sub.add_parser("log-range", help="Read a line range from a downloaded log.")
    p.add_argument("build_id", type=int)
    p.add_argument("filename")
    p.add_argument("start_line", type=int)
    p.add_argument("end_line", type=int)
    p.add_argument(
        "--max-line-chars", type=int, default=LOG_MAX_LINE_CHARS,
        help=f"Clip each line (default: {LOG_MAX_LINE_CHARS}, 0 = verbatim).",
    )
    p.add_argument(
        "--max-chars", type=int, default=LOG_MAX_RESULT_CHARS,
        help=f"Result size budget in chars (default: {LOG_MAX_RESULT_CHARS}, 0 = unlimited).",
    )
    p.set_defaults(func=_cmd_log_range)

    # ── log-search ────────────────────────────────────────────────────
    p = sub.add_parser(
        "log-search",
        help="Grep a build log for the failure and show it with context.",
    )
    p.add_argument("build_id", type=int)
    p.add_argument("filename")
    p.add_argument(
        "-e", "--pattern", default=None,
        help="Regex to search (default: the built-in build-failure signatures).",
    )
    p.add_argument(
        "-B", "--before", type=int, default=LOG_SEARCH_BEFORE,
        help=f"Context lines before a match (default: {LOG_SEARCH_BEFORE}).",
    )
    p.add_argument(
        "-A", "--after", type=int, default=LOG_SEARCH_AFTER,
        help=f"Context lines after a match (default: {LOG_SEARCH_AFTER}).",
    )
    p.add_argument(
        "-m", "--max-matches", type=int, default=LOG_SEARCH_MAX_MATCHES,
        help=f"Matches to report (default: {LOG_SEARCH_MAX_MATCHES}).",
    )
    p.add_argument(
        "--max-line-chars", type=int, default=LOG_MAX_LINE_CHARS,
        help=f"Clip each line (default: {LOG_MAX_LINE_CHARS}, 0 = verbatim).",
    )
    p.add_argument(
        "--max-chars", type=int, default=LOG_MAX_RESULT_CHARS,
        help=f"Result size budget in chars (default: {LOG_MAX_RESULT_CHARS}, 0 = unlimited).",
    )
    p.set_defaults(func=_cmd_log_search)

    # ── search ────────────────────────────────────────────────────────
    p = sub.add_parser("search", help="Search builds on ALBS.")
    p.add_argument("--page", type=int, default=1, help="Page number (default: 1).")
    p.add_argument("--project", default=None, help="Filter by package name.")
    p.add_argument(
        "--running", default=None, action="store_true",
        help="Show only running builds.",
    )
    p.add_argument(
        "--no-running", dest="running", action="store_false",
        help="Show only finished builds.",
    )
    p.set_defaults(func=_cmd_search)

    # ── sign-keys ─────────────────────────────────────────────────────
    p = sub.add_parser("sign-keys", help="List available sign keys (requires JWT).")
    p.set_defaults(func=_cmd_sign_keys)

    # ── sign-status ───────────────────────────────────────────────────
    p = sub.add_parser("sign-status", help="Show sign task status for a build.")
    p.add_argument("build_id", type=int)
    p.set_defaults(func=_cmd_sign_status)

    # ── flavors ───────────────────────────────────────────────────────
    p = sub.add_parser("flavors", help="List all platform flavors.")
    p.set_defaults(func=_cmd_flavors)

    # ── create-build ──────────────────────────────────────────────────
    p = sub.add_parser("create-build", help="Create a new build (requires JWT).")
    p.add_argument("platform", help="Target platform.")
    p.add_argument("packages", nargs="*", default=[], help="Package names or SRPM URLs.")
    p.add_argument(
        "--add-platform", action="append", default=[],
        help="Additional platform to build on (repeat for multiple).",
    )
    p.add_argument(
        "--git-url", action="append", default=[],
        help="Custom Git repo URL (repeat for multiple). Use for repos outside git.almalinux.org.",
    )
    p.add_argument(
        "--branch", default=None,
        help="Git branch (e.g. c9s, c10s): the ref of every package without --package-ref.",
    )
    p.add_argument(
        "--package-ref", action="append", default=[],
        help='Own git branch or tag of one package, "package=ref", e.g. "mod_http2=c8" '
             '(repeat). Checked on git.almalinux.org.',
    )
    p.add_argument("--from-tag", action="store_true", help="Build from git tags.")
    p.add_argument("--from-srpm", action="store_true", help="Build from SRPM URLs.")
    p.add_argument(
        "--tag", action="append", default=[],
        help="Explicit tag per package (repeat for each).",
    )
    p.add_argument(
        "--arch", action="append", default=[],
        help=(
            "Architecture to build (repeat for multiple). Default: every "
            "arch of the platform; x86_64_v2 for EPEL SRPMs."
        ),
    )
    p.add_argument("--skip-tests", action="store_true", help="Disable %%check phase.")
    p.add_argument(
        "--add-epel-dist", action=argparse.BooleanOptionalAction, default=None,
        help=(
            "Set per-task dist=.elN_M.alma_altarch from each package's "
            "release. Default: on for EPEL SRPMs, off otherwise."
        ),
    )
    p.add_argument("--beta", action="store_true", help="Enable beta flavor.")
    p.add_argument("--secureboot", action="store_true", help="Enable SecureBoot.")
    p.add_argument(
        "--nosecureboot", action="store_true",
        help="Override secureboot requirement.",
    )
    p.add_argument("--excludes", default=None, help="Space-separated packages to exclude.")
    p.add_argument(
        "--definitions", default=None,
        help='JSON mock definitions, e.g. \'{"dist": ".el9"}\'.',
    )
    p.add_argument(
        "--linked-build", action="append", type=int, default=[],
        help="Build ID to link (repeat for multiple).",
    )
    p.add_argument(
        "--flavor", action="append", default=[],
        help=(
            "Additional flavor name (repeat for multiple). For EPEL SRPMs "
            "it replaces the platform's default EPEL flavors."
        ),
    )
    p.add_argument(
        "--with", action="append", default=[], dest="with",
        help="Mock --with option (repeat for multiple).",
    )
    p.add_argument(
        "--without", action="append", default=[],
        help="Mock --without option (repeat for multiple).",
    )
    p.add_argument(
        "--module", action="append", default=[],
        help='Module to enable, e.g. "nodejs:18" (repeat).',
    )
    p.add_argument(
        "--independent-tasks", dest="independent_tasks", action="store_true",
        help=(
            "Disable the per-platform sequential task chain so packages build "
            "independently / in parallel within each platform (default: chained)."
        ),
    )
    p.add_argument(
        "--no-build-configs", dest="no_build_configs", action="store_true",
        help=(
            "Do not apply the per-package overrides of "
            "git.almalinux.org/almalinux/build_configs (applied by default)."
        ),
    )
    p.set_defaults(func=_cmd_create_build)

    # ── create-module-build ───────────────────────────────────────────
    p = sub.add_parser(
        "create-module-build",
        help="Create a module (modular stream) build (requires JWT).",
    )
    p.add_argument("platform", help="Target platform (AlmaLinux-8, AlmaLinux-9).")
    p.add_argument("module", help="Module repo in git.almalinux.org/modules or full URL.")
    p.add_argument("branch", help="Module branch, e.g. c8-stream-1.641.")
    p.add_argument(
        "--stream", action="append", default=[],
        help='Dependency stream to build against, e.g. "perl:5.26" (repeat). '
             "Required for template deps without a stream.",
    )
    p.add_argument(
        "--arch", action="append", default=[],
        help="Architecture (repeat). Default: every arch of the platform.",
    )
    p.add_argument(
        "--platform-version", default=None,
        help="Module platform version, e.g. 8.10 (default: newest).",
    )
    p.add_argument("--module-version", default=None, help="Explicit module version.")
    p.add_argument("--skip-tests", action="store_true", help="Disable %%check phase.")
    p.add_argument("--beta", action="store_true", help="Enable beta flavor.")
    p.add_argument(
        "--flavor", action="append", default=[],
        help="Additional flavor name (repeat for multiple).",
    )
    p.add_argument("--excludes", default=None, help="Space-separated packages to exclude.")
    p.add_argument("--definitions", default=None, help="JSON mock definitions.")
    p.add_argument(
        "--linked-build", action="append", type=int, default=[],
        help="Build ID to link (repeat for multiple).",
    )
    p.add_argument(
        "--independent-tasks", dest="independent_tasks", action="store_true",
        help="Build component tasks in parallel instead of chained.",
    )
    p.add_argument(
        "--component-ref", action="append", default=[],
        help='Build a component from this ref and build it even if ALBS would reuse it, '
             'e.g. "php=a8-stream-7.4" (repeat).',
    )
    comp = p.add_mutually_exclusive_group()
    comp.add_argument(
        "--only-component", action="append", default=[],
        help="Build only this component, skip all others (repeat), "
             "e.g. perl-HTTP-Date.",
    )
    comp.add_argument(
        "--skip-component", action="append", default=[],
        help="Do not build this component (repeat); the rest as ALBS's preview says.",
    )
    p.add_argument(
        "--dry-run", action="store_true",
        help="Show the per-component plan ([build]/[skip] and why); create nothing.",
    )
    p.set_defaults(func=_cmd_create_module_build)

    # ── sign-build ────────────────────────────────────────────────────
    p = sub.add_parser("sign-build", help="Sign a build (requires JWT).")
    p.add_argument("build_id", type=int)
    p.add_argument(
        "--key-id", type=int, default=4,
        help="Sign key ID (default: 4; use sign-keys to list).",
    )
    p.set_defaults(func=_cmd_sign_build)

    # ── restart-tests / restart-task-tests / cancel-tests ─────────────
    p = sub.add_parser(
        "restart-tests",
        help="Restart the failed tests of a build on production ALBS (requires JWT).",
        description=(
            "Asks ALBS to restart the tests of every build task whose latest "
            "tests have a failure; tasks whose tests passed are left alone. "
            "Then reads the tests back and lists the tasks that got a new "
            "revision (Restarted) and those that did not (Not restarted: ALBS "
            "re-applies the alts.yaml skip rules and writes no revision when "
            "nothing is left to run). Component tmt tests run from HEAD of "
            "main in tests/<pkg>; ALBS caches alts.yaml for ~300 s."
        ),
    )
    p.add_argument("build_id", type=int)
    p.add_argument(
        "--all", action="store_true",
        help="Rerun every test of those tasks, not only the failed ones.",
    )
    p.set_defaults(func=_cmd_restart_tests)

    p = sub.add_parser(
        "restart-task-tests",
        help="Restart the tests of one build task on production ALBS (requires JWT).",
        description=(
            "Asks ALBS to restart the tests of one build task, then reads "
            "them back and reports whether it got a new test revision. "
            "Without --all ALBS writes none when every failed package is "
            "skipped by the alts.yaml rules now; --all clears such failures."
        ),
    )
    p.add_argument("build_task_id", type=int)
    p.add_argument(
        "--all", action="store_true",
        help="Rerun every test of the task, not only the failed ones.",
    )
    p.set_defaults(func=_cmd_restart_task_tests)

    p = sub.add_parser(
        "cancel-tests",
        help="Cancel the queued and running tests of a build (requires JWT).",
    )
    p.add_argument("build_id", type=int)
    p.set_defaults(func=_cmd_cancel_tests)

    # ── products ──────────────────────────────────────────────────────
    p = sub.add_parser("products", help="List all products (release targets).")
    p.set_defaults(func=_cmd_products)

    # ── release-plan ──────────────────────────────────────────────────
    p = sub.add_parser("release-plan", help="View an existing release plan.")
    p.add_argument("release_id", type=int)
    p.set_defaults(func=_cmd_release_plan)

    # ── create-release-plan ───────────────────────────────────────────
    p = sub.add_parser(
        "create-release-plan",
        help="Create a release plan (requires JWT). Never performs the release.",
    )
    p.add_argument("build_id", type=int)
    p.add_argument("--platform", required=True, help="Target platform name.")
    p.add_argument(
        "--product", required=True,
        help="Target product name (use 'products' to list).",
    )
    p.add_argument(
        "--add-build", action="append", type=int, default=[],
        help="Additional build ID to include in the plan (repeat for multiple).",
    )
    p.add_argument(
        "--whole-packages-only", dest="whole_packages_only",
        action="store_true",
        help=(
            "Include only packages whose every arch task completed "
            "(drop half-built packages). For PARTIAL builds."
        ),
    )
    p.set_defaults(func=_cmd_create_release_plan)

    # ── commit-release ────────────────────────────────────────────────
    p = sub.add_parser(
        "commit-release",
        help="Commit (perform) a release. Blocked — only plans are supported.",
    )
    p.add_argument("release_id", type=int)
    p.set_defaults(func=_cmd_commit_release)

    # ── errata ────────────────────────────────────────────────────────
    p = sub.add_parser("errata", help="View an existing errata / advisory.")
    p.add_argument("errata_id", help="Advisory ID, e.g. ALSA-2026:A001.")
    p.add_argument(
        "--platform", default=None,
        help="Show only this platform's record (e.g. AlmaLinux-9).",
    )
    p.set_defaults(func=_cmd_errata)

    # ── preview-errata ────────────────────────────────────────────────
    p = sub.add_parser(
        "preview-errata",
        help="Preview the AlmaLinux advisories create-errata would create.",
    )
    _add_errata_args(p)
    p.set_defaults(func=_cmd_preview_errata)

    # ── create-errata ─────────────────────────────────────────────────
    p = sub.add_parser(
        "create-errata",
        help="Create AlmaLinux advisories (ALSA-YYYY:Annn) (requires JWT).",
    )
    _add_errata_args(p)
    p.add_argument(
        "--force", action="store_true",
        help=(
            "Create even when an existing advisory on the same platform already "
            "covers these CVEs for the same package (preview: !! DUPLICATE)."
        ),
    )
    p.add_argument(
        "--wait-timeout", type=float, default=None, metavar="SECONDS",
        help=(
            "How long to wait for ALBS to store each advisory before failing "
            "(default: 180). ALBS stores advisories in the background; the "
            "command reports success only once each one is listed."
        ),
    )
    p.set_defaults(func=_cmd_create_errata)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if not hasattr(args, "func"):
        parser.print_help()
        sys.exit(1)

    _init(args)
    args.func(args)


if __name__ == "__main__":
    main()
