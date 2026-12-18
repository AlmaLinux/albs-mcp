---
name: albs-cli
description: >-
  Use the `albs` CLI to work with AlmaLinux Build System (build.almalinux.org).
  Investigate build failures, create builds, sign packages, restart tests, create release plans
  and AlmaLinux errata (advisories) via shell commands. Use whenever the user
  asks about ALBS builds, build failures, build logs, package building status,
  or wants to create/sign builds, create a release plan, or create errata for a
  CVE/RHSA. Also use when the user says "albs", "build failed", "why did the
  build fail", "build a package", "sign a build", "release plan", "errata",
  "advisory", "ALSA", or mentions build IDs in the context of AlmaLinux.
---

# ALBS CLI

CLI for AlmaLinux Build System. Use `albs` commands via Shell when the ALBS MCP server is not enabled.

## Commands

```
albs platforms                              # list platforms and architectures
albs build-info BUILD_ID                    # build details, tasks, statuses
albs failed-tasks BUILD_ID                  # failed tasks with log files
albs build-logs BUILD_ID                    # list all log files on server
albs download-log BUILD_ID FILENAME         # download a log file
albs log-search BUILD_ID FILENAME [-e RE]   # grep a log for the failure, with context
albs log-tail BUILD_ID FILENAME             # a page from the end; --before-line N pages up
albs log-range BUILD_ID FILENAME START END  # specific line range
albs search [--project NAME] [--page N]     # search builds
albs sign-keys                              # list sign keys (requires JWT)
albs flavors                                # list platform flavors
albs create-build PLATFORM PKG [PKG...]     # create build (requires JWT)
albs create-module-build PLATFORM MODULE BRANCH --stream DEP:STREAM  # module build (requires JWT)
albs sign-build BUILD_ID [--key-id N]       # sign build (requires JWT)
albs restart-tests BUILD_ID [--all]         # restart failed tests of a build (requires JWT, production)
albs restart-task-tests TASK_ID [--all]     # restart one build task's tests (requires JWT, production)
albs cancel-tests BUILD_ID                  # cancel queued/running tests (requires JWT, production)
albs products                               # list products (release targets)
albs release-plan RELEASE_ID                # view an existing release plan
albs create-release-plan BUILD_ID \         # create a release plan (requires JWT)
  --platform NAME --product NAME            #   (never performs the actual release)
albs errata ERRATA_ID [--platform NAME]     # view an advisory
albs preview-errata BUILD [BUILD...] \      # preview AlmaLinux advisories (creates nothing)
  --package NAME --cve CVE [--cve CVE...]   #   (or --rhsa RHSA-...)
albs create-errata BUILD [BUILD...] \       # create them (requires JWT)
  --package NAME --cve CVE [--cve CVE...]   #   (--force: despite !! DUPLICATE)
```

Authentication: `--token TOKEN` flag or `ALBS_JWT_TOKEN` env var.

## Investigating build failures (most common workflow)

Follow this exact order:

1. `albs build-info BUILD_ID` — see all tasks and statuses.
2. `albs failed-tasks BUILD_ID` — see failed tasks with log file names. Logs marked with ★ are key: mock_root, mock_stderr, mock_build.
3. `albs log-search BUILD_ID FILENAME` — grep the log for the standard failure signatures (compiler errors, failed patch hunks, unresolved BuildRequires, RPM errors, %check failures, OOM/network trouble) and get each hit with its line number and context. It auto-downloads, so `download-log` is optional. Run it on mock_root, mock_stderr, AND mock_build.
4. `albs log-tail BUILD_ID FILENAME` — see how the build terminated. Do NOT stop here: `make -j` keeps compiling after the first failure, so the tail of a mock_build log shows only `make: *** [Makefile:NNNN: all] Error 2` — the symptom. Reporting that as the root cause is a wrong answer.
5. `albs log-range BUILD_ID FILENAME START END` — widen the context around a line number log-search reported.
6. When the search finds nothing and you must READ the log, page it bottom-up: run `albs log-tail`, then copy the `↑ earlier:` command printed at the bottom of the output, and repeat. Pages are sized to the result budget and join up exactly — guessing a `log-range` window is how you miss the error.
7. Report the failing file, line, and diagnostic — not the make wrapper error.

IMPORTANT: mock_build logs can be 100k+ lines with single lines several KB long. NEVER read the whole file. Lines are clipped to 500 chars and each result to 40000 chars (`--max-line-chars 0` / `--max-chars 0` to lift); leave both on for broad reads and page instead.

## Creating builds

ASK the user for: package name(s), platform, and build method (branch/tag/SRPM). If architectures are not specified, do NOT ask — use platform defaults.

```bash
# From branch
albs create-build AlmaLinux-9 bash --branch c9s

# From tag (format: "pkg_name tag_name" in quotes)
albs create-build AlmaLinux-9 "bash imports/c9s/bash-5.1-1.el9" --from-tag

# From SRPM URL
albs create-build AlmaLinux-10 https://example.com/pkg.src.rpm --from-srpm

# Multiple packages
albs create-build AlmaLinux-9 bash glibc openssl --branch c9s

# Mixed git refs in one build: --branch is the default, --package-ref gives one
# package its own branch or tag (must exist on git.almalinux.org)
albs create-build AlmaLinux-8 httpd mod_http2 --branch a8-stream-2.4 --package-ref mod_http2=c8

# Skip tests
albs create-build AlmaLinux-9 bash --branch c9s --skip-tests

# Independent tasks (packages build in parallel within the platform,
# instead of the default sequential per-platform chain)
albs create-build AlmaLinux-9 bash glibc openssl --branch c9s --independent-tasks

# build_configs (git.almalinux.org/almalinux/build_configs) are applied
# automatically: extra flavors, Secure Boot, linked builds, per-task mock
# options. Packages needing different flavors / Secure Boot become separate
# builds. Turn it off only when the user explicitly asks:
albs create-build AlmaLinux-9 kernel --branch a9 --secureboot --no-build-configs
```

## Building modules

A module stream (e.g. `perl-DBI:1.641` on AlmaLinux-8) is built with
`create-module-build`, NOT `create-build --module` (that only enables modules
in mock). One build per dependency stream — take the streams from the
previous builds' `module_enable` (`albs search --project perl-DBI`,
`albs build-info ID`), or ask the user:

```bash
albs create-module-build AlmaLinux-8 perl-DBI c8-stream-1.641 --stream perl:5.26
```

A dependency the template leaves without a stream (`perl: []`) must get one via
`--stream`; the command refuses otherwise (mock would fail with
`missing groups or modules: perl:`).

ALBS's preview rebuilds every component it finds no released packages for —
including, every time, components whose rpm is in the modulemd `filter`. When
only some components changed, look at the plan first (`--dry-run` creates
nothing and prints each component as `[build]`/`[skip]` with the reason), then
build just those with `--only-component` (or leave some out with
`--skip-component`; not both). Component names are the `rpms/<name>` repos.

```bash
albs create-module-build AlmaLinux-8 perl-libwww-perl c8-stream-6.34 \
    --stream perl:5.26 --stream perl-IO-Socket-SSL:2.066 --dry-run
albs create-module-build AlmaLinux-8 perl-libwww-perl c8-stream-6.34 \
    --stream perl:5.26 --stream perl-IO-Socket-SSL:2.066 --only-component perl-HTTP-Date
```

## Building EPEL packages

When building from EPEL SRPMs (dl.fedoraproject.org/pub/epel/), pass the URLs
with `--from-srpm` and the platform; leave `--flavor`, `--arch`, `--definitions`
and `--add-epel-dist` out unless the user asked for something else — the command
fills them in itself:

- flavors: AlmaLinux-10 → `EPEL-10`, `EPEL-10_altarch`; AlmaLinux-Kitten-10 → `EPEL-10`, `EPEL-Kitten-10_altarch`;
- arch `x86_64_v2` (do not ask about arches);
- mock definition `epel=10` (merged with `--definitions`);
- add-epel-dist on: per-task `dist=.elN_M.alma_altarch` from each SRPM's release (`1.el10_3.1` → `.el10_3`).

What is passed explicitly wins (`--no-add-epel-dist`; `--flavor` REPLACES the EPEL
flavors, so include them). One platform per command, no EPEL and non-EPEL SRPMs
together — the command refuses both.

```bash
albs create-build AlmaLinux-10 https://dl.fedoraproject.org/.../pkg.src.rpm --from-srpm
```

## Signing builds

1. `albs build-info BUILD_ID` — present summary to user: platform, arches, packages, flavors.
2. `albs sign-keys` — show available keys.
3. If the build has EPEL*_altarch flavors and only x86_64_v2 — tell the user this is an EPEL-altarch build, suggest EPEL key.
4. ASK user to confirm key before signing.
5. `albs sign-build BUILD_ID --key-id N`

## Restarting tests

These commands start or stop real test runs on production ALBS — run them only when the user asked for it.

1. `albs build-info BUILD_ID` — task IDs and statuses.
2. `albs restart-tests BUILD_ID` — restarts the tests of the build tasks whose latest tests have a failure (the candidates); tasks whose tests passed are left alone. By default only the failed/cancelled tests run again (completed ones are carried over); `--all` reruns every test of those tasks.
3. `albs restart-task-tests TASK_ID [--all]` — one build task; also the way to rerun tests that passed (`--all`) or were cancelled.
4. Both read the tests back after the call and print what ALBS actually did: `Restarted` (task, arch, the new revision, how many tests run again) and `Not restarted` (no new revision, the failed one is still the latest). ALBS re-applies the `alts.yaml` skip rules before a restart and writes no revision when nothing is left to run — most likely the failed packages are skipped now. Report both lists as printed, no need to re-read the tests; `albs restart-task-tests TASK_ID --all` clears such old failures, but only run it when the user asks.
5. `albs cancel-tests BUILD_ID` — cancels queued tests and stops running ones. Cancelled tests are not failed ones: `restart-tests` skips them, use `restart-task-tests`.
6. Component tmt tests run from the HEAD of `main` in `tests/<pkg>`, and ALBS caches `alts.yaml` for ~300 s — after pushing a test or alts.yaml fix, wait ~5 minutes before restarting. The restarts refuse while tests are still queued or running.

## Creating release plans

This CLI can CREATE a release plan but NEVER performs the actual release (it does not commit/publish). Creating a plan is safe — ALBS records a "scheduled" release and computes which packages go where, but nothing is published.

1. `albs build-info BUILD_ID` — confirm the platform and that the build has completed tasks.
2. `albs products` — list products (release targets) so the user can pick one. ASK the user for the target platform and product.
3. `albs create-release-plan BUILD_ID --platform NAME --product NAME` — collects the completed build tasks automatically and creates the scheduled plan.
4. For a PARTIAL build superseded by a 'retry failed' build, add `--whole-packages-only` so only packages whose every arch task completed are included.
5. Report the plan (status, source packages, target repositories). Make clear that NOTHING was published — it is only a plan.
6. `albs release-plan RELEASE_ID` — view an existing plan later.

```bash
albs products
albs create-release-plan 62316 --platform AlmaLinux-8 --product AlmaLinux
```

The actual release (`albs commit-release`) is intentionally blocked — only plans are supported.

## Creating errata (advisories)

AlmaLinux-issued advisories are `ALSA-YYYY:A001`, `A002`, … — one counter per year for all platforms.

The user gives ONLY: the package or module name (`kernel`, `nodejs:24`) and its CVE(s) — or one RHSA — plus ALBS build IDs or build URLs (a build may contain other packages too). Everything else is automatic — do NOT ask for it: ID, dates (today unless the user names one), title (`<package> security update`), description (package text from the newest earlier advisory for the package + the CVE fix list), CVE information and references (CVE + bugzilla) from Red Hat, module, packages. With `--rhsa`, title, description, CVEs and severity all come from the RHSA.

1. `albs preview-errata BUILD... --package NAME --cve CVE [--cve CVE...]` (or `--rhsa RHSA-...`) — all CVEs and builds in one command; creates nothing. One advisory per platform and package — a build and its retry build merge into one.
2. Show the preview to the user: IDs, dates, platform, builds, title, severity, module, included and left-out source packages, packages, description source, references, every `NOTE` (a CVE Red Hat does not tie to the package, no earlier advisory to take the package text from). ALWAYS report EVERY failed or cancelled build task (`!!!` banner, `! FAILED` / `! CANCELLED` lines — also printed by `create-errata` and in errors), even when a retry build covers it or the package is left out; when packages are missing from an advisory, ask about a retry build.
3. If the preview says nothing in a build is affected, ask the user which package it is for and pass `--package NAME`. If it shows `!! DUPLICATE` (an existing advisory on the same platform already covers these CVEs for the same package — e.g. the ALSA imported from the RHSA), tell the user and STOP: `create-errata` refuses it; add `--force` only when the user explicitly wants a second advisory anyway. `NOTE`s about the same CVE in another package's advisory are informational.
4. ASK the user to confirm, then `albs create-errata` with the same arguments. IDs are re-assigned right before creating — never pick them yourself.
5. `create-errata` waits until ALBS has stored each advisory (it does so in the background) and prints `Created` only then. On `Error: ... not confirmed` check with `albs errata ALSA-YYYY:Annn` a bit later — never re-create it. `Error: ID collision` means another advisory holds the ID and ours was most likely dropped: tell the user. Creating an advisory does not release it.

```bash
albs preview-errata 54743 54740 54757 --package kernel --cve CVE-2026-31431
albs create-errata 54743 54740 54757 --package kernel --cve CVE-2026-31431
albs preview-errata 54740 54757 --rhsa RHSA-2026:13566
albs errata ALSA-2026:A011
```

## Important

- Read-only commands work without authentication.
- Build/release-plan/errata creation, signing, test restarts/cancellation, and sign key listing require a JWT token.
- `products`, `release-plan`, `errata`, `preview-errata` are read-only.
- Build deletion is intentionally blocked.
- Performing/committing a release is intentionally blocked — only release plans are created, never the actual release.
- Platform names are case-sensitive (e.g. `AlmaLinux-Kitten-10`). Use `albs platforms` to verify.
