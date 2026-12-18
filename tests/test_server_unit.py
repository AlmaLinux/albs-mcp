"""Unit tests for MCP server tools with mocked client."""
from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch, MagicMock

import httpx
import pytest

import albs_mcp._commands as commands_module
from albs_mcp.constants import (
    EPEL_DEFAULT_ARCH,
    EPEL_PLATFORM_FLAVORS,
    EPEL_PLATFORM_VERSION,
    LOG_ERROR_PATTERN,
    LOG_MAX_LINE_CHARS,
    LOG_MAX_RESULT_CHARS,
)
from albs_mcp.server import (
    mcp,
    create_module_build,
    get_build_info,
    get_failed_tasks,
    get_platforms,
    get_sign_keys,
    get_sign_task_status,
    list_build_logs,
    download_log,
    read_log_tail,
    read_log_range,
    search_log,
    search_builds,
    create_build,
    sign_build,
    restart_build_tests,
    restart_build_task_tests,
    cancel_build_tests,
    delete_build,
    investigate_build,
    get_products,
    get_release_plan,
    create_release_plan,
    commit_release,
    release_plan,
    get_errata,
    preview_errata,
    create_errata,
    new_errata,
)


def _http_status_error(code: int) -> httpx.HTTPStatusError:
    """Build an httpx.HTTPStatusError for a given status code (for mocks)."""
    request = httpx.Request("GET", "https://build.almalinux.org/api/v1/x/")
    response = httpx.Response(code, request=request)
    return httpx.HTTPStatusError(f"HTTP {code}", request=request, response=response)


SAMPLE_BUILD = {
    "id": 50000,
    "created_at": "2026-03-01T10:00:00",
    "finished_at": "2026-03-01T11:00:00",
    "owner": {"id": 1, "username": "builder", "email": "b@example.com"},
    "released": False,
    "tasks": [
        {
            "id": 300001,
            "status": 2,
            "arch": "x86_64",
            "ref": {
                "url": "https://git.almalinux.org/rpms/glibc.git",
                "git_ref": "c9s",
            },
            "artifacts": [
                {"name": "glibc.rpm", "type": "rpm"},
                {"name": "mock_build.300001.111.log", "type": "build_log"},
            ],
            "platform": {"id": 1, "name": "AlmaLinux-9"},
            "test_tasks": [],
        },
        {
            "id": 300002,
            "status": 3,
            "arch": "aarch64",
            "ref": {
                "url": "https://git.almalinux.org/rpms/glibc.git",
                "git_ref": "c9s",
            },
            "artifacts": [
                {"name": "mock_build.300002.222.log", "type": "build_log"},
                {"name": "mock_stderr.300002.222.log", "type": "build_log"},
                {"name": "mock_root.300002.222.log", "type": "build_log"},
                {"name": "albs.300002.222.log", "type": "build_log"},
                {"name": "mock.300002.222.cfg", "type": "build_log"},
            ],
            "platform": {"id": 1, "name": "AlmaLinux-9"},
            "test_tasks": [],
        },
        {
            "id": 300003,
            "status": 3,
            "arch": "s390x",
            "ref": {
                "url": "https://git.almalinux.org/rpms/glibc.git",
                "git_ref": "c9s",
            },
            "artifacts": [],
            "platform": {"id": 1, "name": "AlmaLinux-9"},
            "test_tasks": [],
        },
    ],
    "sign_tasks": [
        {"id": 777, "status": 3},
    ],
    "linked_builds": [],
    "mock_options": None,
    "platform_flavors": [],
}


@pytest.fixture(autouse=True)
def reset_client():
    """Reset the global client (and the errata numbers handed out) before each test."""
    commands_module._client = None
    commands_module._issued_errata_numbers.clear()
    yield
    commands_module._client = None
    commands_module._issued_errata_numbers.clear()


@pytest.fixture
def mock_client():
    client = MagicMock()
    client.get_build = AsyncMock(return_value=SAMPLE_BUILD)
    client.get_platforms = AsyncMock(return_value=[
        {"name": "AlmaLinux-9", "arch_list": ["x86_64", "aarch64", "s390x"]},
        {"name": "AlmaLinux-10", "arch_list": ["x86_64", "aarch64"]},
    ])
    client.get_platform_arches = AsyncMock(return_value={
        "AlmaLinux-9": ["x86_64", "aarch64", "s390x"],
        "AlmaLinux-10": ["x86_64", "aarch64"],
    })
    client.get_sign_keys = AsyncMock(return_value=[
        {"id": 4, "name": "AL9-key", "keyid": "ABC123", "active": True, "description": "Main key", "platform_ids": [2]},
    ])
    client.list_build_logs = AsyncMock(return_value=[
        "mock_build.300002.222.log",
        "mock_stderr.300002.222.log",
        "mock_root.300002.222.log",
        "albs.300002.222.log",
        "mock.300002.222.cfg",
    ])
    client.search_builds = AsyncMock(return_value={
        "builds": [SAMPLE_BUILD],
        "total_builds": 1,
        "current_page": 1,
    })
    client.download_log = AsyncMock(return_value=Path("/tmp/test/mock_build.log"))
    client.read_log_tail = MagicMock(
        return_value=("error: fail", 5000, 4990, 5000)
    )
    client.read_log_range = MagicMock(
        return_value=("line 100\nline 101", 5000, 102)
    )
    client.search_log = MagicMock(return_value=(
        [[
            (826, "foo.c: In function 'bar':", False),
            (827, "foo.c:12:5: error: boom", True),
        ]],
        1, 936, 3,
    ))
    client.create_build = AsyncMock(return_value={"id": 99999, "created_at": "2026-03-10T00:00:00"})
    client.get_build_configs = AsyncMock(return_value={})
    client.create_module_build = AsyncMock(return_value=(
        {"id": 100700, "created_at": "2026-11-12T00:00:00"},
        {
            "module_name": "perl-DBI",
            "module_stream": "1.641",
            "module_platform_version": "8.10",
            "enabled_modules": {
                "buildtime": ["perl:5.26"], "runtime": ["perl:5.26"],
            },
            "refs": [
                {
                    "url": "https://git.almalinux.org/rpms/perl-DBI.git",
                    "git_ref": "c8-stream-1.641",
                    "enabled": True,
                    "mock_options": {"module_enable": [
                        "perl-DBI:1.641", "perl-DBI-devel:1.641", "perl:5.26",
                    ]},
                },
                {
                    "url": "https://git.almalinux.org/rpms/perl-Foo.git",
                    "git_ref": "c8-stream-1.641",
                    "enabled": False,
                    "mock_options": {},
                },
            ],
        },
        [
            {"component": "perl-DBI", "git_ref": "c8-stream-1.641", "build": True,
             "reason": "ALBS preview: no released build of this ref"},
            {"component": "perl-Foo", "git_ref": "c8-stream-1.641", "build": False,
             "reason": "ALBS preview: already built, reuses 2 released package(s)"},
        ],
    ))
    client.sign_build = AsyncMock(return_value={"id": 888, "status": 1})
    client.get_platform_ids = AsyncMock(return_value={
        "AlmaLinux-9": 2, "AlmaLinux-10": 3,
    })
    client.get_products = AsyncMock(return_value=[
        {"id": 1, "name": "AlmaLinux", "is_community": False,
         "platforms": [{"name": "AlmaLinux-9"}]},
        {"id": 613, "name": "epel-al", "is_community": True,
         "platforms": [{"name": "AlmaLinux-10"}]},
    ])
    client.get_product_ids = AsyncMock(return_value={
        "AlmaLinux": 1, "epel-al": 613,
    })
    client.create_release = AsyncMock(return_value={
        "id": 4242,
        "status": 1,
        "build_ids": [50000],
        "build_task_ids": [300001],
        "plan": {
            "packages": [
                {"package": {"name": "glibc", "version": "2.34",
                             "release": "1.el9", "arch": "src"}},
            ],
            "repositories": [
                {"id": 1, "name": "almalinux-9-baseos", "arch": "src"},
            ],
        },
        "product": {"name": "AlmaLinux"},
        "platform": {"name": "AlmaLinux-9"},
    })
    client.get_release = AsyncMock(return_value={
        "id": 4242,
        "status": 3,
        "build_ids": [50000],
        "build_task_ids": [300001],
        "plan": {
            "packages": [
                {"package": {"name": "glibc", "version": "2.34",
                             "release": "1.el9", "arch": "src"}},
            ],
            "repositories": [
                {"id": 1, "name": "almalinux-9-baseos", "arch": "src"},
            ],
        },
        "product": {"name": "AlmaLinux"},
        "platform": {"name": "AlmaLinux-9"},
    })
    commands_module._client = client
    return client


# ── get_platforms ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_platforms_tool(mock_client):
    result = await get_platforms()
    assert "AlmaLinux-9" in result
    assert "AlmaLinux-10" in result
    assert "x86_64" in result


# ── get_build_info ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_build_info_tool(mock_client):
    result = await get_build_info(50000)
    assert "Build #50000" in result
    assert "builder" in result
    assert "completed" in result
    assert "failed" in result
    assert "glibc" in result
    assert "sign_task_id=777" in result
    assert "Platform:" in result
    assert "AlmaLinux-9" in result
    assert "Architectures:" in result


@pytest.mark.asyncio
async def test_get_build_info_shows_all_tasks(mock_client):
    result = await get_build_info(50000)
    assert "300001" in result
    assert "300002" in result
    assert "300003" in result
    assert "x86_64" in result
    assert "aarch64" in result
    assert "s390x" in result


@pytest.mark.asyncio
async def test_get_build_info_shows_flavors(mock_client):
    build_with_flavors = {
        **SAMPLE_BUILD,
        "platform_flavors": [
            {"name": "EPEL-10"},
            {"name": "EPEL-10_altarch"},
        ],
    }
    mock_client.get_build = AsyncMock(return_value=build_with_flavors)
    result = await get_build_info(50000)
    assert "Flavors:" in result
    assert "EPEL-10" in result
    assert "EPEL-10_altarch" in result


@pytest.mark.asyncio
async def test_get_build_info_shows_linked_builds(mock_client):
    build_with_linked = {
        **SAMPLE_BUILD,
        "linked_builds": [61886, 62250],
    }
    mock_client.get_build = AsyncMock(return_value=build_with_linked)
    result = await get_build_info(50000)
    assert "Linked builds: 61886, 62250" in result


@pytest.mark.asyncio
async def test_get_build_info_no_linked_builds(mock_client):
    result = await get_build_info(50000)
    assert "Linked builds:" not in result


@pytest.mark.asyncio
async def test_get_build_info_secure_boot_disabled(mock_client):
    # SAMPLE_BUILD tasks have no is_secure_boot field → disabled.
    result = await get_build_info(50000)
    assert "Secure Boot: disabled" in result


@pytest.mark.asyncio
async def test_get_build_info_secure_boot_enabled(mock_client):
    sb_build = {
        **SAMPLE_BUILD,
        "tasks": [
            {**t, "is_secure_boot": True} for t in SAMPLE_BUILD["tasks"]
        ],
    }
    mock_client.get_build = AsyncMock(return_value=sb_build)
    result = await get_build_info(50000)
    assert "Secure Boot: enabled" in result
    # Uniform across all tasks → no per-arch qualifier.
    assert "Secure Boot: enabled\n" in result + "\n"


@pytest.mark.asyncio
async def test_get_build_info_secure_boot_mixed(mock_client):
    tasks = [dict(t) for t in SAMPLE_BUILD["tasks"]]
    tasks[0]["is_secure_boot"] = True  # x86_64 only
    mixed_build = {**SAMPLE_BUILD, "tasks": tasks}
    mock_client.get_build = AsyncMock(return_value=mixed_build)
    result = await get_build_info(50000)
    assert "Secure Boot: enabled (x86_64)" in result


@pytest.mark.asyncio
async def test_get_build_info_shows_global_mock_options(mock_client):
    build = {
        **SAMPLE_BUILD,
        "mock_options": {"definitions": {"test": "1"}},
    }
    mock_client.get_build = AsyncMock(return_value=build)
    result = await get_build_info(50000)
    assert "Global Mock Options: definitions: test=1" in result


@pytest.mark.asyncio
async def test_get_build_info_no_global_mock_options(mock_client):
    # SAMPLE_BUILD has mock_options=None → no line at all.
    result = await get_build_info(50000)
    assert "Global Mock Options:" not in result


@pytest.mark.asyncio
async def test_get_build_info_shows_project_mock_options_uniform(mock_client):
    tasks = [
        {**t, "mock_options": {"definitions": {"test222": "22"}}}
        for t in SAMPLE_BUILD["tasks"]
    ]
    build = {**SAMPLE_BUILD, "tasks": tasks}
    mock_client.get_build = AsyncMock(return_value=build)
    result = await get_build_info(50000)
    # Uniform across all tasks → single build-level line, no per-task noise.
    assert "Project Mock Options: definitions: test222=22" in result
    assert "mock=[" not in result


@pytest.mark.asyncio
async def test_get_build_info_project_mock_options_per_task_when_mixed(mock_client):
    tasks = [dict(t) for t in SAMPLE_BUILD["tasks"]]
    tasks[0]["mock_options"] = {"definitions": {"a": "1"}}
    tasks[1]["mock_options"] = {"definitions": {"b": "2"}}
    # tasks[2] has no mock options at all.
    build = {**SAMPLE_BUILD, "tasks": tasks}
    mock_client.get_build = AsyncMock(return_value=build)
    result = await get_build_info(50000)
    # Not uniform → annotate per task, no consolidated build-level line.
    assert "Project Mock Options:" not in result
    assert "mock=[definitions: a=1]" in result
    assert "mock=[definitions: b=2]" in result


@pytest.mark.asyncio
async def test_get_build_info_mock_options_formats_lists(mock_client):
    build = {
        **SAMPLE_BUILD,
        "mock_options": {
            "definitions": {"dist": ".el9"},
            "yum_exclude": ["foo", "bar"],
            "with": ["python3"],
            "module_enable": [],
        },
    }
    mock_client.get_build = AsyncMock(return_value=build)
    result = await get_build_info(50000)
    assert "definitions: dist=.el9" in result
    assert "yum_exclude: foo, bar" in result
    assert "with: python3" in result
    # Empty values are dropped, not shown as "module_enable: ".
    assert "module_enable" not in result


# ── get_failed_tasks ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_failed_tasks_tool(mock_client):
    result = await get_failed_tasks(50000)
    assert "2 failed task(s)" in result
    assert "300002" in result
    assert "300003" in result
    assert "300001" not in result or "completed" not in result.split("300001")[0]


@pytest.mark.asyncio
async def test_get_failed_tasks_marks_key_logs(mock_client):
    result = await get_failed_tasks(50000)
    assert "mock_build.300002.222.log ★" in result
    assert "mock_stderr.300002.222.log ★" in result
    assert "mock_root.300002.222.log ★" in result


@pytest.mark.asyncio
async def test_get_failed_tasks_shows_no_logs(mock_client):
    result = await get_failed_tasks(50000)
    assert "(no logs available)" in result


@pytest.mark.asyncio
async def test_get_failed_tasks_none_failed(mock_client):
    no_fail_build = {**SAMPLE_BUILD, "tasks": [SAMPLE_BUILD["tasks"][0]]}
    mock_client.get_build = AsyncMock(return_value=no_fail_build)
    result = await get_failed_tasks(50000)
    assert "no failed tasks" in result


# ── list_build_logs ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_build_logs_tool(mock_client):
    result = await list_build_logs(50000)
    assert "5 log file(s)" in result
    assert "mock_build.300002.222.log ★" in result
    assert "mock.300002.222.cfg" in result


@pytest.mark.asyncio
async def test_list_build_logs_empty(mock_client):
    mock_client.list_build_logs = AsyncMock(return_value=[])
    result = await list_build_logs(50000)
    assert "No logs found" in result


# ── download_log ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_download_log_tool(mock_client, tmp_path):
    fake_path = tmp_path / "mock_build.log"
    fake_path.write_text("line1\nline2\nline3\n")
    mock_client.download_log = AsyncMock(return_value=fake_path)
    result = await download_log(50000, "mock_build.log")
    assert "Downloaded:" in result
    assert "Total lines:" in result
    assert "read_log_tail" in result


# ── read_log_tail ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_read_log_tail_tool(mock_client):
    result = await read_log_tail(50000, "mock_build.log", 3000)
    assert "lines 4990-5000 of 5,000" in result
    assert "error: fail" in result


@pytest.mark.asyncio
async def test_read_log_tail_default_lines(mock_client):
    await read_log_tail(50000, "mock_build.log")
    mock_client.read_log_tail.assert_called_once_with(
        50000, "mock_build.log", 3000, LOG_MAX_LINE_CHARS, None,
        LOG_MAX_RESULT_CHARS,
    )


# ── read_log_range ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_read_log_range_tool(mock_client):
    result = await read_log_range(50000, "mock_build.log", 100, 102)
    assert "lines 100-102 of 5,000" in result
    assert "line 100" in result


# ── read_log_tail paging footer ───────────────────────────────────────

@pytest.mark.asyncio
async def test_read_log_tail_prints_the_call_for_the_page_above(mock_client):
    """The footer spells out the next call, so paging needs no arithmetic."""
    result = await read_log_tail(50000, "mock_build.log")
    assert (
        '↑ earlier: read_log_tail(50000, "mock_build.log", before_line=4990)'
        in result
    )


@pytest.mark.asyncio
async def test_read_log_tail_footer_uses_the_line_actually_reached(mock_client):
    """A page cut short by the budget resumes where it stopped, not where asked."""
    mock_client.read_log_tail = MagicMock(
        return_value=("cut short", 5000, 4997, 5000)
    )
    result = await read_log_tail(50000, "mock_build.log", 3000)
    assert "before_line=4997" in result


@pytest.mark.asyncio
async def test_read_log_tail_says_when_it_reached_the_top(mock_client):
    mock_client.read_log_tail = MagicMock(return_value=("all of it", 42, 1, 42))
    result = await read_log_tail(50000, "mock_root.log")
    assert "↑ start of log." in result
    assert "before_line" not in result


@pytest.mark.asyncio
async def test_read_log_tail_empty_page_is_explained(mock_client):
    mock_client.read_log_tail = MagicMock(return_value=("", 936, 0, 0))
    result = await read_log_tail(50000, "mock_build.log", before_line=1)
    assert "nothing before line 1" in result
    assert "already the start of the log" in result


@pytest.mark.asyncio
async def test_read_log_range_reports_the_budget_cut(mock_client):
    mock_client.read_log_range = MagicMock(return_value=("a\nb", 936, 510))
    result = await read_log_range(50000, "mock_build.log", 1, 936)
    assert "size budget reached at line 510" in result
    assert 'read_log_range(50000, "mock_build.log", 511, 936)' in result


@pytest.mark.asyncio
async def test_read_log_range_no_cut_no_footer(mock_client):
    mock_client.read_log_range = MagicMock(return_value=("a\nb", 936, 102))
    result = await read_log_range(50000, "mock_build.log", 100, 102)
    assert "size budget" not in result


# ── search_log ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_search_log_tool_marks_matches(mock_client):
    result = await search_log(50000, "mock_build.log")
    assert ">>> 827 | foo.c:12:5: error: boom" in result
    assert "    826 | foo.c: In function 'bar':" in result
    assert "1 match(es)" in result
    assert "936 lines" in result
    assert "3 boilerplate context line(s) omitted" in result


@pytest.mark.asyncio
async def test_search_log_defaults_to_the_failure_signatures(mock_client):
    await search_log(50000, "mock_build.log")
    pattern = mock_client.search_log.call_args.args[2]
    assert pattern == LOG_ERROR_PATTERN
    assert "default build-failure signatures" in await search_log(
        50000, "mock_build.log"
    )


@pytest.mark.asyncio
async def test_search_log_passes_an_explicit_pattern_through(mock_client):
    result = await search_log(50000, "mock_build.log", "Hunk #1 FAILED")
    assert mock_client.search_log.call_args.args[2] == "Hunk #1 FAILED"
    assert "Hunk #1 FAILED" in result.splitlines()[0]


@pytest.mark.asyncio
async def test_search_log_reports_the_cap(mock_client):
    mock_client.search_log = MagicMock(
        return_value=([[(1, "error: a", True)]], 50, 900, 0)
    )
    result = await search_log(50000, "mock_build.log")
    assert "50 match(es), showing the first 1" in result


@pytest.mark.asyncio
async def test_search_log_no_matches_suggests_a_next_step(mock_client):
    mock_client.search_log = MagicMock(return_value=([], 0, 1171, 0))
    result = await search_log(50000, "mock_root.log")
    assert "no matches in 1,171 lines" in result
    assert "read_log_tail" in result


@pytest.mark.asyncio
async def test_search_log_rejects_a_bad_regex(mock_client):
    mock_client.search_log = MagicMock(side_effect=re.error("bad group"))
    result = await search_log(50000, "mock_build.log", "error:[")
    assert result.startswith("Error: invalid regex")
    assert "bad group" in result


@pytest.mark.asyncio
async def test_search_log_error_no_stack_trace(mock_client):
    mock_client.search_log = MagicMock(
        side_effect=ValueError("Invalid log filename: '../x'")
    )
    result = await search_log(50000, "../x")
    assert "Error during searching log ../x" in result
    assert "Traceback" not in result


# ── search_builds ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_search_builds_tool(mock_client):
    result = await search_builds(page=1)
    assert "page 1" in result
    assert "#50000" in result
    assert "glibc" in result


@pytest.mark.asyncio
async def test_search_builds_shows_failed_count(mock_client):
    result = await search_builds()
    assert "2 failed" in result


def _multi_pkg_build() -> dict:
    """A build whose matching package sorts LAST — the truncation trap."""
    def task(pkg: str, nvr: str) -> dict:
        return {
            "id": 1,
            "status": 2,
            "arch": "x86_64",
            "ref": {
                "url": f"https://git.almalinux.org/rpms/{pkg}.git",
                "git_ref": f"imports/c10s/{nvr}",
            },
            "artifacts": [],
            "platform": {"id": 1, "name": "AlmaLinux-Kitten-10"},
            "test_tasks": [],
        }

    return {
        "id": 76538,
        "created_at": "2026-08-18T15:36:03",
        "finished_at": "2026-08-18T18:44:51",
        "owner": {"id": 1, "username": "builder", "email": "b@example.com"},
        "released": True,
        "tasks": [
            task("dovecot", "dovecot-2.3.21-21.el10"),
            task("gnome-control-center", "gnome-control-center-47.7-14.el10"),
            task("grubby", "grubby-8.40-84.el10.alma.1"),
            task("openssh", "openssh-9.9p1-28.el10.alma.1"),
            task("mingw-glib2", "mingw-glib2-2.89.2-1.el10"),
        ],
        "sign_tasks": [],
        "linked_builds": [],
        "mock_options": None,
        "platform_flavors": [],
    }


@pytest.mark.asyncio
async def test_search_builds_shows_package_versions(mock_client):
    mock_client.search_builds = AsyncMock(
        return_value={"builds": [_multi_pkg_build()], "total_builds": 1}
    )
    result = await search_builds()
    assert "dovecot-2.3.21-21.el10" in result
    assert "[released]" in result


@pytest.mark.asyncio
async def test_search_builds_never_hides_the_matched_package(mock_client):
    """The package the filter matched must be shown, not truncated away."""
    mock_client.search_builds = AsyncMock(
        return_value={"builds": [_multi_pkg_build()], "total_builds": 1}
    )
    result = await search_builds(project="mingw-glib2")
    assert "match: mingw-glib2-2.89.2-1.el10" in result
    # …and it is not the one swallowed by the "(+N more)" summary.
    assert "(+1 more)" in result


@pytest.mark.asyncio
async def test_search_builds_branch_ref_has_no_fake_version(mock_client):
    """A plain-branch git_ref (c9s) must not be printed as a version."""
    result = await search_builds()
    assert "glibc" in result
    assert "glibc-c9s" not in result


# ── get_sign_keys ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_sign_keys_tool(mock_client):
    result = await get_sign_keys()
    assert "id=4" in result
    assert "AL9-key" in result
    assert "ABC123" in result
    assert "Main key" in result


@pytest.mark.asyncio
async def test_get_sign_keys_empty(mock_client):
    mock_client.get_sign_keys = AsyncMock(return_value=[])
    result = await get_sign_keys()
    assert "No sign keys available" in result


@pytest.mark.asyncio
async def test_get_sign_keys_auth_error(mock_client):
    mock_client.get_sign_keys = AsyncMock(side_effect=PermissionError("no token"))
    result = await get_sign_keys()
    assert "Auth error" in result


# ── create_build ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_build_tool(mock_client):
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
    )
    assert "Build created successfully" in result
    assert "99999" in result
    assert "build.almalinux.org/build/99999" in result


@pytest.mark.asyncio
async def test_create_build_from_tag_tool(mock_client):
    result = await create_build(
        packages=["bash imports/c9s/bash-5.1-1.el9"],
        platform="AlmaLinux-9",
        from_tag=True,
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["from_tag"] is True
    assert call_args["packages"] == [{"bash": "imports/c9s/bash-5.1-1.el9"}]


@pytest.mark.asyncio
async def test_create_build_auth_error(mock_client):
    mock_client.create_build = AsyncMock(side_effect=PermissionError("no jwt"))
    result = await create_build(packages=["bash"], platform="AlmaLinux-9", branch="c9s")
    assert "Auth error" in result


@pytest.mark.asyncio
async def test_create_build_validation_error(mock_client):
    mock_client.create_build = AsyncMock(side_effect=ValueError("bad arch"))
    result = await create_build(packages=["bash"], platform="AlmaLinux-9", branch="c9s")
    assert result.startswith("Error")
    assert "bad arch" in result


# ── create_build: git_urls ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_build_git_urls(mock_client):
    result = await create_build(
        git_urls=["https://github.com/ykohut/leapp-data.git"],
        platform="AlmaLinux-10",
        branch="devel-ng-0.23.0",
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["packages"] == [{"https://github.com/ykohut/leapp-data.git": "None"}]


@pytest.mark.asyncio
async def test_create_build_git_urls_from_tag(mock_client):
    result = await create_build(
        git_urls=["https://github.com/ykohut/leapp-data.git v0.23.0"],
        platform="AlmaLinux-10",
        from_tag=True,
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["packages"] == [
        {"https://github.com/ykohut/leapp-data.git": "v0.23.0"}
    ]


@pytest.mark.asyncio
async def test_create_build_git_urls_with_packages(mock_client):
    result = await create_build(
        packages=["bash"],
        git_urls=["https://github.com/ykohut/leapp-data.git"],
        platform="AlmaLinux-10",
        branch="c10s",
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    pkgs = call_args["packages"]
    assert {"bash": "None"} in pkgs
    assert {"https://github.com/ykohut/leapp-data.git": "None"} in pkgs


@pytest.mark.asyncio
async def test_create_build_git_urls_no_packages_no_urls():
    result = await create_build(
        platform="AlmaLinux-10",
        branch="c10s",
    )
    assert "Error" in result
    assert "packages or git_urls" in result


@pytest.mark.asyncio
async def test_create_build_git_urls_with_from_srpm():
    result = await create_build(
        git_urls=["https://github.com/ykohut/leapp-data.git"],
        platform="AlmaLinux-10",
        from_srpm=True,
    )
    assert "Error" in result
    assert "from_srpm" in result


@pytest.mark.asyncio
async def test_create_build_git_urls_from_tag_missing_tag():
    result = await create_build(
        git_urls=["https://github.com/ykohut/leapp-data.git"],
        platform="AlmaLinux-10",
        from_tag=True,
    )
    assert "Error" in result
    assert "url tag" in result


# ── create_build: platforms (multi-platform) ──────────────────────────

@pytest.mark.asyncio
async def test_create_build_platforms_list(mock_client):
    """Using platforms= list instead of platform= string."""
    result = await create_build(
        packages=["bash"],
        platforms=["AlmaLinux-9", "AlmaLinux-10"],
        branch="c9s",
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["platforms"] == ["AlmaLinux-9", "AlmaLinux-10"]


@pytest.mark.asyncio
async def test_create_build_platform_and_platforms_merged(mock_client):
    """platform + platforms are merged (deduped) before passing to client."""
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-8",
        platforms=["AlmaLinux-9", "AlmaLinux-8"],
        branch="c9s",
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["platforms"] == ["AlmaLinux-8", "AlmaLinux-9"]


@pytest.mark.asyncio
async def test_create_build_no_platform_no_platforms():
    """Omitting both platform and platforms returns an error."""
    result = await create_build(
        packages=["bash"],
        branch="c9s",
    )
    assert "Error" in result
    assert "platform or platforms" in result


# ── create_build: skip_tests ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_build_skip_tests(mock_client):
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
        skip_tests=True,
    )
    assert "Build created successfully" in result
    assert "__spec_check_template" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["definitions"] == {"__spec_check_template": "exit 0;"}


@pytest.mark.asyncio
async def test_create_build_skip_tests_merges_definitions(mock_client):
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
        skip_tests=True,
        definitions='{"dist": ".el9"}',
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["definitions"] == {
        "dist": ".el9",
        "__spec_check_template": "exit 0;",
    }


@pytest.mark.asyncio
async def test_create_build_definitions_dict(mock_client):
    """MCP path: pass definitions as a dict (no JSON string juggling)."""
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
        definitions={"dist_name": "almalinux"},
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["definitions"] == {"dist_name": "almalinux"}


@pytest.mark.asyncio
async def test_create_build_skip_tests_merges_definitions_dict(mock_client):
    """skip_tests merging works when definitions is supplied as a dict."""
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
        skip_tests=True,
        definitions={"dist": ".el9"},
    )
    assert "Build created successfully" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["definitions"] == {
        "dist": ".el9",
        "__spec_check_template": "exit 0;",
    }


# ── create_build: build_configs ──────────────────────────────────────

BC = {
    "kernel": {"a*": {"secure_boot": True}},
    "nvidia-open-kmod": {"a*": {
        "secure_boot": True,
        "mock_options": {"definitions": {"modsign_os": "almalinux-nvidia-signing"}},
    }},
    "dotnet8.0": {"c*": {"platform_flavors": ["dotnet-build"]}},
    "sssd": {
        "c8": {"mock_options": {"module_enable": ["idm:DL1"]}},
        "a8": {"mock_options": {"module_enable": ["idm:DL1"]}},
    },
    "maven": {"*": {"mock_options": {"target_arch": "noarch"}}},
    "fmt": {"*epel*": {"mock_options": {"definitions": {"epel": "10"}}}},
    "linked": {"*": {"linked_builds": [500]}},
}


@pytest.fixture
def bc_client(mock_client):
    mock_client.get_build_configs = AsyncMock(return_value=BC)
    ids = iter(range(70001, 70100))
    mock_client.create_build = AsyncMock(
        side_effect=lambda **kw: {"id": next(ids), "created_at": "2026-11-19"}
    )
    return mock_client


@pytest.mark.asyncio
async def test_build_configs_secure_boot_from_branch(bc_client):
    result = await create_build(packages=["kernel"], platform="AlmaLinux-9", branch="a9")
    kw = bc_client.create_build.call_args[1]
    assert kw["secureboot"] is True
    assert kw["task_mock_options"] is None
    assert "build_configs: kernel (branch a9, pattern 'a*'): secure_boot" in result


@pytest.mark.asyncio
async def test_build_configs_no_match_for_branch(bc_client):
    result = await create_build(packages=["kernel"], platform="AlmaLinux-9", branch="c9s")
    kw = bc_client.create_build.call_args[1]
    assert kw["secureboot"] is False
    assert "build_configs" not in result


@pytest.mark.asyncio
async def test_build_configs_flavors_appended_to_user_flavors(bc_client):
    await create_build(
        packages=["dotnet8.0"], platform="AlmaLinux-9", branch="c9s",
        flavors=["AlmaLinux-9-beta"],
    )
    kw = bc_client.create_build.call_args[1]
    assert kw["additional_flavors"] == ["AlmaLinux-9-beta", "dotnet-build"]


@pytest.mark.asyncio
async def test_build_configs_task_mock_options_from_tag(bc_client):
    result = await create_build(
        packages=["sssd imports/c8/sssd-2.9.4-5.el8", "bash imports/c8/bash-4.4-1.el8"],
        platform="AlmaLinux-8", from_tag=True,
    )
    kw = bc_client.create_build.call_args[1]
    assert bc_client.create_build.await_count == 1
    assert kw["task_mock_options"] == {"sssd": {"module_enable": ["idm:DL1"]}}
    assert "mock_options module_enable: idm:DL1" in result


@pytest.mark.asyncio
async def test_build_configs_unmatchable_tag_noted(bc_client):
    result = await create_build(
        packages=["sssd v2.9.4"], platform="AlmaLinux-8", from_tag=True,
    )
    assert bc_client.create_build.call_args[1]["task_mock_options"] is None
    assert "sssd has overrides for branches c8, a8" in result
    assert "NOT applied" in result


@pytest.mark.asyncio
async def test_build_configs_split_by_build_level_settings(bc_client):
    result = await create_build(
        packages=["bash", "kernel", "maven"], platform="AlmaLinux-9", branch="a9",
        linked_builds=[1],
    )
    assert bc_client.create_build.await_count == 2
    first, second = (c[1] for c in bc_client.create_build.call_args_list)
    assert first["packages"] == [{"bash": "None"}, {"maven": "None"}]
    assert first["secureboot"] is False
    assert first["task_mock_options"] == {"maven": {"target_arch": "noarch"}}
    assert second["packages"] == [{"kernel": "None"}]
    assert second["secureboot"] is True
    assert first["linked_builds"] == second["linked_builds"] == [1]
    assert result.startswith("2 builds created successfully")
    assert "Build ID: 70001 — bash, maven" in result
    assert "Build ID: 70002 — kernel" in result


@pytest.mark.asyncio
async def test_build_configs_split_partial_failure(bc_client):
    calls = []

    async def create(**kw):
        calls.append(kw)
        if len(calls) == 2:
            raise ValueError("boom")
        return {"id": 70001, "created_at": "x"}

    bc_client.create_build = AsyncMock(side_effect=create)
    result = await create_build(
        packages=["bash", "kernel"], platform="AlmaLinux-9", branch="a9",
    )
    assert result.startswith("Error")
    assert "The build of kernel was NOT created" in result
    assert "Build ID: 70001 — bash" in result


@pytest.mark.asyncio
async def test_build_configs_user_secureboot_does_not_split(bc_client):
    await create_build(
        packages=["bash", "kernel"], platform="AlmaLinux-9", branch="a9",
        secureboot=True,
    )
    assert bc_client.create_build.await_count == 1
    assert bc_client.create_build.call_args[1]["secureboot"] is True


@pytest.mark.asyncio
async def test_build_configs_nosecureboot_wins(bc_client):
    result = await create_build(
        packages=["kernel"], platform="AlmaLinux-9", branch="a9", nosecureboot=True,
    )
    assert bc_client.create_build.call_args[1]["secureboot"] is False
    assert "secure_boot IGNORED (nosecureboot)" in result


@pytest.mark.asyncio
async def test_build_configs_user_definitions_win(bc_client):
    result = await create_build(
        packages=["nvidia-open-kmod"], platform="AlmaLinux-9", branch="a9",
        definitions={"modsign_os": "mine"},
    )
    kw = bc_client.create_build.call_args[1]
    assert kw["definitions"] == {"modsign_os": "mine"}
    assert kw["task_mock_options"] is None
    assert "your definitions kept for modsign_os" in result


@pytest.mark.asyncio
async def test_build_configs_linked_builds_merged(bc_client):
    await create_build(
        packages=["linked"], platform="AlmaLinux-9", branch="a9", linked_builds=[1, 500],
    )
    assert bc_client.create_build.call_args[1]["linked_builds"] == [1, 500]
    await create_build(packages=["linked"], platform="AlmaLinux-9", branch="a9")
    assert bc_client.create_build.call_args[1]["linked_builds"] == [500]


@pytest.mark.asyncio
async def test_build_configs_epel_srpm_branch(bc_client):
    url = "https://dl.fedoraproject.org/pub/epel/10/source/f/fmt-11.1.4-1.el10_1.src.rpm"
    result = await create_build(packages=[url], platform="AlmaLinux-10", from_srpm=True)
    kw = bc_client.create_build.call_args[1]
    assert kw["task_mock_options"] == {url: {"definitions": {"epel": "10"}}}
    assert "fmt (branch almalinux-epel-10, pattern '*epel*')" in result


@pytest.mark.asyncio
async def test_build_configs_epel_detected_by_flavor(bc_client):
    url = "https://mirror.example/fmt-11.1.4-1.el10_1.src.rpm"
    await create_build(
        packages=[url], platform="AlmaLinux-Kitten-10", from_srpm=True,
        flavors=["EPEL-10", "EPEL-Kitten-10_altarch"],
    )
    kw = bc_client.create_build.call_args[1]
    assert kw["task_mock_options"] == {url: {"definitions": {"epel": "10"}}}


@pytest.mark.asyncio
async def test_build_configs_non_epel_srpm_noted(bc_client):
    url = "https://mirror.example/fmt-11.1.4-1.el10_1.src.rpm"
    result = await create_build(packages=[url], platform="AlmaLinux-10", from_srpm=True)
    assert bc_client.create_build.call_args[1]["task_mock_options"] is None
    assert "fmt has overrides" in result


@pytest.mark.asyncio
async def test_build_configs_different_per_platform_refused(bc_client):
    bc_client.get_build_configs = AsyncMock(return_value={
        "fmt": {"almalinux-epel-10": {"mock_options": {"with": ["x"]}}},
    })
    url = "https://dl.fedoraproject.org/pub/epel/10/source/f/fmt-11.1.4-1.el10_1.src.rpm"
    result = await create_build(
        packages=[url], platforms=["AlmaLinux-10", "AlmaLinux-Kitten-10"], from_srpm=True,
    )
    assert result.startswith("Error")
    assert "Create one build per platform" in result
    bc_client.create_build.assert_not_awaited()


@pytest.mark.asyncio
async def test_build_configs_git_url_name(bc_client):
    await create_build(
        git_urls=["https://github.com/x/maven.git"], platform="AlmaLinux-9", branch="main",
    )
    kw = bc_client.create_build.call_args[1]
    assert kw["task_mock_options"] == {
        "https://github.com/x/maven.git": {"target_arch": "noarch"},
    }


@pytest.mark.asyncio
async def test_build_configs_disabled(bc_client):
    result = await create_build(
        packages=["kernel"], platform="AlmaLinux-9", branch="a9",
        secureboot=True, use_build_configs=False,
    )
    bc_client.get_build_configs.assert_not_awaited()
    assert "build_configs" not in result


@pytest.mark.asyncio
async def test_build_configs_fetch_error_creates_nothing(bc_client):
    bc_client.get_build_configs = AsyncMock(side_effect=_http_status_error(503))
    result = await create_build(packages=["bash"], platform="AlmaLinux-9", branch="a9")
    assert result.startswith("Error: could not read build_configs.json")
    assert "HTTP 503" in result
    assert "use_build_configs=False" in result
    bc_client.create_build.assert_not_awaited()


@pytest.mark.asyncio
async def test_build_configs_network_error(bc_client):
    bc_client.get_build_configs = AsyncMock(side_effect=httpx.ConnectError("down"))
    result = await create_build(packages=["bash"], platform="AlmaLinux-9", branch="a9")
    assert "network error" in result
    bc_client.create_build.assert_not_awaited()


# ── create_build: EPEL defaults ──────────────────────────────────────

EPEL_SRPM = "https://dl.fedoraproject.org/pub/epel/10/Everything/source/tree/Packages/p/pkg-1.0-1.el10.src.rpm"
EPEL_SRPM_SUFFIX = "https://dl.fedoraproject.org/pub/epel/10.3/Everything/source/tree/Packages/p/python3.13-3.13.18-1.el10_3.1.src.rpm"
NON_EPEL_SRPM = "https://example.com/srpms/pkg-1.0-1.el10.src.rpm"


@pytest.mark.asyncio
async def test_create_build_epel_defaults_al10(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
    )
    assert "Build created successfully" in result
    kw = mock_client.create_build.call_args[1]
    assert kw["additional_flavors"] == ["EPEL-10", "EPEL-10_altarch"]
    assert kw["arch_list"] == ["x86_64_v2"]
    assert kw["definitions"] == {"epel": "10"}
    assert kw["add_epel_dist"] is True
    assert (
        "EPEL build: flavors EPEL-10, EPEL-10_altarch; arch x86_64_v2; "
        "definition epel=10; add-epel-dist"
    ) in result
    assert "not built by default" not in result


@pytest.mark.asyncio
async def test_create_build_epel_defaults_kitten(mock_client):
    await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-Kitten-10", from_srpm=True,
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["additional_flavors"] == ["EPEL-10", "EPEL-Kitten-10_altarch"]
    assert kw["arch_list"] == ["x86_64_v2"]
    assert kw["definitions"] == {"epel": "10"}
    assert kw["add_epel_dist"] is True


def test_epel_constants_match_automation():
    assert EPEL_PLATFORM_FLAVORS == {
        "AlmaLinux-10": ["EPEL-10", "EPEL-10_altarch"],
        "AlmaLinux-Kitten-10": ["EPEL-10", "EPEL-Kitten-10_altarch"],
    }
    assert EPEL_PLATFORM_VERSION == {"AlmaLinux-10": "10", "AlmaLinux-Kitten-10": "10"}
    assert EPEL_DEFAULT_ARCH == ["x86_64_v2"]


@pytest.mark.asyncio
async def test_create_build_epel_explicit_values_win(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
        flavors=["EPEL-10"], arch_list=["x86_64", "aarch64"],
        definitions={"epel": "9", "foo": "bar"}, add_epel_dist=False,
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["additional_flavors"] == ["EPEL-10"]
    assert kw["arch_list"] == ["x86_64", "aarch64"]
    assert kw["definitions"] == {"epel": "9", "foo": "bar"}
    assert kw["add_epel_dist"] is False
    assert "EPEL build: no defaults applied (as given:" in result
    assert "add-epel-dist off" in result


@pytest.mark.asyncio
async def test_create_build_epel_definitions_merged(mock_client):
    """User definitions are kept and epel=10 is added next to them."""
    await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
        definitions={"foo": "bar"}, skip_tests=True,
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["definitions"] == {
        "epel": "10", "foo": "bar", "__spec_check_template": "exit 0;",
    }


@pytest.mark.asyncio
async def test_create_build_epel_definitions_json_string(mock_client):
    await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
        definitions='{"epel": "10.1"}',
    )
    assert mock_client.create_build.call_args[1]["definitions"] == {"epel": "10.1"}


@pytest.mark.asyncio
async def test_create_build_epel_explicit_empty_flavors_kept(mock_client):
    """An empty flavors list is "given": no EPEL flavors, with a warning."""
    result = await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
        flavors=[],
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["additional_flavors"] is None or kw["additional_flavors"] == []
    assert kw["arch_list"] == ["x86_64_v2"]
    assert "NO EPEL flavor" in result


@pytest.mark.asyncio
async def test_create_build_epel_only_arch_given(mock_client):
    await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
        arch_list=["x86_64"],
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["arch_list"] == ["x86_64"]
    assert kw["additional_flavors"] == ["EPEL-10", "EPEL-10_altarch"]
    assert kw["add_epel_dist"] is True


@pytest.mark.asyncio
async def test_create_build_epel_unknown_platform_error(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-9", from_srpm=True,
    )
    assert result.startswith("Error: No EPEL defaults for platform(s) AlmaLinux-9")
    assert "AlmaLinux-10" in result and "AlmaLinux-Kitten-10" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_epel_platform_case_sensitive(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM], platform="almalinux-10", from_srpm=True,
    )
    assert "No EPEL defaults for platform(s) almalinux-10" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_epel_unknown_platform_all_given(mock_client):
    """With flavors and the epel definition given, no table entry is needed."""
    await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-9", from_srpm=True,
        flavors=["EPEL"], definitions={"epel": "9"},
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["additional_flavors"] == ["EPEL"]
    assert kw["arch_list"] == ["x86_64_v2"]
    assert kw["definitions"] == {"epel": "9"}


@pytest.mark.asyncio
async def test_create_build_epel_two_platforms_different_flavors(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM], platforms=["AlmaLinux-10", "AlmaLinux-Kitten-10"],
        from_srpm=True,
    )
    assert "different EPEL flavors" in result
    assert "one build per platform" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_epel_mixed_with_non_epel_error(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM, NON_EPEL_SRPM], platform="AlmaLinux-10",
        from_srpm=True,
    )
    assert "EPEL and non-EPEL SRPMs cannot be built together" in result
    assert NON_EPEL_SRPM in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_epel_url_requires_from_srpm(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", branch="a10",
    )
    assert "need from_srpm=True" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_non_epel_srpm_untouched(mock_client):
    result = await create_build(
        packages=[NON_EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["arch_list"] is None
    assert kw["additional_flavors"] is None
    assert kw["definitions"] is None
    assert kw["add_epel_dist"] is False
    assert "EPEL build" not in result


@pytest.mark.asyncio
async def test_create_build_non_epel_branch_untouched(mock_client):
    await create_build(packages=["bash"], platform="AlmaLinux-9", branch="c9s")
    kw = mock_client.create_build.call_args[1]
    assert kw["arch_list"] is None
    assert kw["additional_flavors"] is None
    assert kw["definitions"] is None
    assert kw["add_epel_dist"] is False


@pytest.mark.asyncio
async def test_create_build_epel_build_configs_branch(bc_client):
    """Auto EPEL flavors feed the build_configs EPEL branch match."""
    url = "https://dl.fedoraproject.org/pub/epel/10/source/f/fmt-11.1.4-1.el10_1.src.rpm"
    result = await create_build(packages=[url], platform="AlmaLinux-10", from_srpm=True)
    kw = bc_client.create_build.call_args[1]
    assert kw["additional_flavors"] == ["EPEL-10", "EPEL-10_altarch"]
    assert kw["definitions"] == {"epel": "10"}
    assert kw["task_mock_options"] == {url: {"definitions": {"epel": "10"}}}
    assert "build_configs: fmt (branch almalinux-epel-10" in result


@pytest.fixture
def real_client(monkeypatch, tmp_path):
    """A real ALBSClient with its HTTP mocked: create_build builds the payload."""
    from albs_mcp.client import ALBSClient
    monkeypatch.setenv("ALBS_LOG_DIR", str(tmp_path))
    client = ALBSClient(jwt_token="test-token")
    client._platforms_cache = {
        "AlmaLinux-10": ["i686", "x86_64", "x86_64_v2", "aarch64", "ppc64le", "s390x"],
        "AlmaLinux-Kitten-10": ["i686", "x86_64", "x86_64_v2", "aarch64", "ppc64le", "s390x", "riscv64"],
    }
    client.get_flavors = AsyncMock(return_value={
        "EPEL-10": 183, "EPEL-10_altarch": 217, "EPEL-Kitten-10_altarch": 216,
    })
    client.get_build_configs = AsyncMock(return_value={})
    resp = MagicMock()
    resp.json.return_value = {"id": 110100, "created_at": "2026-12-03"}
    resp.raise_for_status = MagicMock()
    client._http.post = AsyncMock(return_value=resp)
    commands_module._client = client
    return client


def _payload(client) -> dict:
    return client._http.post.call_args[1]["json"]


@pytest.mark.asyncio
@pytest.mark.parametrize("platform, flavor_ids", [
    ("AlmaLinux-Kitten-10", [183, 216]),
    ("AlmaLinux-10", [183, 217]),
])
async def test_create_build_epel_payload(real_client, platform, flavor_ids):
    await create_build(packages=[EPEL_SRPM], platform=platform, from_srpm=True)
    data = _payload(real_client)
    assert [p["name"] for p in data["platforms"]] == [platform]
    assert data["platforms"][0]["arch_list"] == ["x86_64_v2"]
    assert data["platform_flavors"] == flavor_ids
    assert data["mock_options"]["definitions"] == {"epel": "10"}
    assert data["tasks"] == [{
        "url": EPEL_SRPM,
        "ref_type": 3,
        "module_platform_version": "null",
        "module_version": "null",
        "mock_options": {"definitions": {"dist": ".el10.alma_altarch"}},
    }]


@pytest.mark.asyncio
async def test_create_build_epel_payload_release_suffix(real_client):
    """1.el10_3.1 → dist .el10_3.alma_altarch, as almalinux-automation sets it."""
    await create_build(
        packages=[EPEL_SRPM_SUFFIX], platform="AlmaLinux-Kitten-10", from_srpm=True,
    )
    task = _payload(real_client)["tasks"][0]
    assert task["mock_options"] == {"definitions": {"dist": ".el10_3.alma_altarch"}}


@pytest.mark.asyncio
async def test_create_build_epel_payload_dist_off(real_client):
    await create_build(
        packages=[EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True,
        add_epel_dist=False,
    )
    assert "mock_options" not in _payload(real_client)["tasks"][0]


@pytest.mark.asyncio
async def test_create_build_non_epel_payload_untouched(real_client):
    await create_build(packages=[NON_EPEL_SRPM], platform="AlmaLinux-10", from_srpm=True)
    data = _payload(real_client)
    assert data["platforms"][0]["arch_list"] == [
        "i686", "x86_64", "x86_64_v2", "aarch64", "ppc64le", "s390x",
    ]
    assert "platform_flavors" not in data
    assert "mock_options" not in data
    assert "mock_options" not in data["tasks"][0]


# ── create_build: add_epel_dist ──────────────────────────────────────

@pytest.mark.asyncio
async def test_create_build_add_epel_dist_from_srpm(mock_client):
    result = await create_build(
        packages=[EPEL_SRPM],
        platform="AlmaLinux-10",
        from_srpm=True,
        add_epel_dist=True,
    )
    assert "add-epel-dist" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["add_epel_dist"] is True


@pytest.mark.asyncio
async def test_create_build_add_epel_dist_from_tag(mock_client):
    result = await create_build(
        packages=["bash imports/c9s/bash-5.1-1.el9"],
        platform="AlmaLinux-9",
        from_tag=True,
        add_epel_dist=True,
    )
    assert "add-epel-dist" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["add_epel_dist"] is True


@pytest.mark.asyncio
async def test_create_build_add_epel_dist_requires_tag_or_srpm(mock_client):
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
        add_epel_dist=True,
    )
    assert "Error" in result
    assert "from_tag or from_srpm" in result
    mock_client.create_build.assert_not_called()


# ── create_build: independent_tasks ──────────────────────────────────

@pytest.mark.asyncio
async def test_create_build_independent_tasks(mock_client):
    """independent_tasks=True is forwarded to the client and noted in output."""
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
        independent_tasks=True,
    )
    assert "Build created successfully" in result
    assert "independent_tasks" in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["independent_tasks"] is True


@pytest.mark.asyncio
async def test_create_build_independent_tasks_default(mock_client):
    """When omitted, independent_tasks defaults to False and is not advertised."""
    result = await create_build(
        packages=["bash"],
        platform="AlmaLinux-9",
        branch="c9s",
    )
    assert "Build created successfully" in result
    assert "independent_tasks" not in result
    call_args = mock_client.create_build.call_args[1]
    assert call_args["independent_tasks"] is False


# ── sign_build ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_sign_build_tool(mock_client):
    result = await sign_build(50000)
    assert "Sign task created" in result
    assert "888" in result


@pytest.mark.asyncio
async def test_sign_build_custom_key(mock_client):
    await sign_build(50000, sign_key_id=7)
    mock_client.sign_build.assert_called_once_with(50000, 7)


@pytest.mark.asyncio
async def test_sign_build_auth_error(mock_client):
    mock_client.sign_build = AsyncMock(side_effect=PermissionError("no jwt"))
    result = await sign_build(50000)
    assert "Auth error" in result


# ── restart / cancel tests ────────────────────────────────────────────

def _test_task(id: int, status: int, revision: int = 1) -> dict:
    return {"id": id, "status": status, "revision": revision, "kind": "package"}


def _tested_build(*task_tests: list[dict]) -> dict:
    """SAMPLE_BUILD whose tasks carry the given test_tasks (in task order)."""
    build = copy.deepcopy(SAMPLE_BUILD)
    for task, tests in zip(build["tasks"], task_tests):
        task["test_tasks"] = tests
    return build


@pytest.fixture
def tests_client(mock_client, monkeypatch):
    monkeypatch.setattr(commands_module, "TEST_RESTART_POLL_DELAYS", (0, 0))
    mock_client.restart_build_tests = AsyncMock(return_value={"ok": True})
    mock_client.restart_build_task_tests = AsyncMock(return_value={"ok": True})
    mock_client.cancel_build_tests = AsyncMock(return_value={"ok": True})
    return mock_client


@pytest.mark.asyncio
async def test_restart_build_tests_restarts_tasks_with_failures(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        # failed in revision 1, passed after the restart — left alone
        [_test_task(1, 4, 1), _test_task(2, 3, 2)],
        # latest revision 2 has one failure of three
        [_test_task(3, 4, 1), _test_task(4, 3, 2), _test_task(5, 4, 2),
         _test_task(6, 3, 2)],
        [],
    ))
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(7, 3, 3), _test_task(8, 1, 3), _test_task(9, 3, 3),
    ])
    result = await restart_build_tests(50000)
    tests_client.restart_build_tests.assert_awaited_once_with(50000, True)
    tests_client.get_latest_test_tasks.assert_awaited_once_with(300002)
    assert "ALBS accepted the test restart (only_failed=True)" in result
    assert "Candidates: 1 build task(s)" in result
    assert "Restarted — a new test revision for 1 build task(s)" in result
    assert "task_id=300002" in result
    assert "revision 2 → 3: 2 completed, 1 created" in result
    assert "1 of 3 tests to run, 2 carried over" in result
    assert "Not restarted" not in result
    assert "task_id=300001" not in result
    assert "1 build task(s) without failed tests keep their results" in result
    assert "HEAD of main in tests/<pkg>" in result
    assert "~300 s" in result


@pytest.mark.asyncio
async def test_restart_build_tests_all(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4), _test_task(2, 3)], [], [],
    ))
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(3, 1, 2), _test_task(4, 1, 2),
    ])
    result = await restart_build_tests(50000, only_failed=False)
    tests_client.restart_build_tests.assert_awaited_once_with(50000, False)
    assert "(only_failed=False)" in result
    assert "2 of 2 tests to run" in result
    assert "carried over" not in result


@pytest.mark.asyncio
async def test_restart_build_tests_all_without_new_revision(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4), _test_task(2, 3)], [], [],
    ))
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 4), _test_task(2, 3),
    ])
    result = await restart_build_tests(50000, only_failed=False)
    assert "Restarted" not in result
    assert "Not restarted" in result
    assert "every package of the task is skipped" in result
    # the advice to restart with only_failed=False is no use here
    assert "restart_build_task_tests(300001" not in result
    # the read was retried before giving up
    assert tests_client.get_latest_test_tasks.await_count == 3


@pytest.mark.asyncio
async def test_restart_build_tests_read_back_fails(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4)], [], [],
    ))
    tests_client.get_latest_test_tasks = AsyncMock(
        side_effect=_http_status_error(502)
    )
    result = await restart_build_tests(50000)
    assert "Unknown — reading the tests back failed for 1 build task(s)" in result
    assert "task_id=300001" in result
    assert "Restarted" not in result


@pytest.mark.asyncio
async def test_restart_build_tests_new_revision_on_second_read(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4)], [], [],
    ))
    tests_client.get_latest_test_tasks = AsyncMock(side_effect=[
        [_test_task(1, 4)], [_test_task(2, 1, 2)],
    ])
    result = await restart_build_tests(50000)
    assert "revision 1 → 2" in result
    assert "Not restarted" not in result


@pytest.mark.asyncio
async def test_restart_build_tests_nothing_failed(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 3)], [_test_task(2, 5)], [],
    ))
    result = await restart_build_tests(50000)
    tests_client.restart_build_tests.assert_not_called()
    assert "no build task has failed tests" in result
    assert "nothing was restarted" in result
    assert "restart_build_task_tests" in result
    assert not result.startswith("Error")


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [1, 2])
async def test_restart_build_tests_refuses_while_running(tests_client, active):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4), _test_task(2, active)], [], [],
    ))
    result = await restart_build_tests(50000)
    tests_client.restart_build_tests.assert_not_called()
    assert result.startswith("Error")
    assert "300001" in result
    assert "cancel_build_tests" in result


@pytest.mark.asyncio
async def test_restart_build_tests_build_not_found(tests_client):
    tests_client.get_build = AsyncMock(side_effect=_http_status_error(404))
    result = await restart_build_tests(1)
    tests_client.restart_build_tests.assert_not_called()
    assert result.startswith("Error")
    assert "not found" in result


@pytest.mark.asyncio
async def test_restart_build_tests_auth_error(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4)], [], [],
    ))
    tests_client.restart_build_tests = AsyncMock(
        side_effect=PermissionError("no jwt")
    )
    result = await restart_build_tests(50000)
    assert result.startswith("Auth error")


@pytest.mark.asyncio
async def test_restart_build_tests_forbidden(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4)], [], [],
    ))
    tests_client.restart_build_tests = AsyncMock(
        side_effect=_http_status_error(403)
    )
    result = await restart_build_tests(50000)
    assert result.startswith("Auth error")
    assert "HTTP 403" in result


@pytest.mark.asyncio
async def test_restart_build_tests_unconfirmed(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 4)], [], [],
    ))
    tests_client.restart_build_tests = AsyncMock(return_value={"ok": False})
    result = await restart_build_tests(50000)
    assert result.startswith("Error: ALBS did not confirm")


@pytest.mark.asyncio
async def test_restart_build_task_tests_tool(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 4, 3), _test_task(2, 3, 3),
    ])
    tests_client.get_latest_test_tasks.side_effect = [
        [_test_task(1, 4, 3), _test_task(2, 3, 3)],
        [_test_task(3, 1, 4), _test_task(4, 3, 4)],
    ]
    result = await restart_build_task_tests(300002)
    tests_client.restart_build_task_tests.assert_awaited_once_with(300002, True)
    assert result.startswith(
        "Restarted: build task #300002 has a new test revision (only_failed=True)"
    )
    assert "revision 3 → 4: 1 completed, 1 created" in result
    assert "1 of 2 tests to run, 1 carried over" in result
    assert "~300 s" in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_passed_only_failed(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 3, 2), _test_task(2, 3, 2),
    ])
    result = await restart_build_task_tests(300002)
    tests_client.restart_build_task_tests.assert_not_called()
    assert "nothing was restarted" in result
    assert "only_failed=False" in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_passed_all(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 3, 2), _test_task(2, 3, 2),
    ])
    tests_client.get_latest_test_tasks.side_effect = [
        [_test_task(1, 3, 2), _test_task(2, 3, 2)],
        [_test_task(3, 1, 3), _test_task(4, 1, 3)],
    ]
    result = await restart_build_task_tests(300002, only_failed=False)
    tests_client.restart_build_task_tests.assert_awaited_once_with(300002, False)
    assert "2 of 2 tests to run" in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_cancelled_rerun(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 5), _test_task(2, 3),
    ])
    tests_client.get_latest_test_tasks.side_effect = [
        [_test_task(1, 5), _test_task(2, 3)],
        [_test_task(3, 1, 2), _test_task(4, 3, 2)],
    ]
    result = await restart_build_task_tests(300002)
    tests_client.restart_build_task_tests.assert_awaited_once_with(300002, True)
    assert "1 of 2 tests to run, 1 carried over" in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_unknown_task(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[])
    result = await restart_build_task_tests(999)
    tests_client.restart_build_task_tests.assert_not_called()
    assert result.startswith("Error")
    assert "no tests" in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_refuses_while_running(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 4), _test_task(2, 2),
    ])
    result = await restart_build_task_tests(300002)
    tests_client.restart_build_task_tests.assert_not_called()
    assert result.startswith("Error")


@pytest.mark.asyncio
async def test_restart_build_task_tests_auth_error(tests_client):
    tests_client.get_latest_test_tasks = AsyncMock(return_value=[
        _test_task(1, 4),
    ])
    tests_client.restart_build_task_tests = AsyncMock(
        side_effect=PermissionError("no jwt")
    )
    result = await restart_build_task_tests(300002)
    assert result.startswith("Auth error")


# ── restart: the report follows what ALBS did (build #109606) ────────

def _alts(bt: int, revision: int, *statuses: int) -> list[dict]:
    """Test tasks of one revision of build task ``bt``, as ALBS lists them."""
    return [
        {"id": bt * 100 + i, "build_task_id": bt, "revision": revision,
         "status": status, "kind": "package", "package_name": f"pkg{i}"}
        for i, status in enumerate(statuses)
    ]


def _bt(bt: int, arch: str, pkg: str, tests: list[dict]) -> dict:
    return {
        "id": bt, "arch": arch, "status": 2,
        "ref": {"url": f"https://git.almalinux.org/rpms/{pkg}.git",
                "git_ref": "c9"},
        "test_tasks": tests,
    }


def _albs_109606() -> tuple[dict, dict[int, list[dict]], list[str]]:
    """Build #109606 on 11.12: failed tests in three build tasks.

    ``restart_build_tests(109606, only_failed=True)`` gave a new revision to
    grep x86_64 only: ALBS re-applied the alts.yaml skip rules, found nothing
    left to rerun in ipa i686 and systemd i686, and wrote no revision there,
    so their failed revision stayed the latest.
    """
    before = {
        492394: _alts(492394, 4, 4, 3, 3, 3),            # grep x86_64
        492379: _alts(492379, 3, 4, 4, *[3] * 15),       # ipa i686
        492386: _alts(492386, 3, 4, *[3] * 24),          # systemd i686
        492403: _alts(492403, 3, *[3] * 42),             # systemd x86_64
    }
    build = {
        "id": 109606,
        "tasks": [
            _bt(492394, "x86_64", "grep",
                _alts(492394, 3, 4, 3, 3, 3) + before[492394]),
            _bt(492379, "i686", "ipa", before[492379]),
            _bt(492386, "i686", "systemd", before[492386]),
            _bt(492403, "x86_64", "systemd", before[492403]),
            _bt(492360, "src", "grep", []),
        ],
    }
    latest = dict(before)
    calls: list[str] = []
    return build, latest, calls


def _albs_transport(build, latest, calls, restarted):
    """ALBS over HTTP: PUT gives ``restarted`` build tasks a new revision."""
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(f"{request.method} {path}")
        if request.method == "GET" and path == f"/api/v1/builds/{build['id']}/":
            return httpx.Response(200, json=build)
        m = re.fullmatch(r"/api/v1/tests/(\d+)/latest", path)
        if request.method == "GET" and m:
            return httpx.Response(200, json=latest.get(int(m.group(1)), []))
        if request.method == "PUT" and path.endswith("/restart"):
            assert request.headers["authorization"] == "Bearer jwt"
            for bt in restarted:
                old = latest[bt]
                revision = old[0]["revision"] + 1
                latest[bt] = [
                    {**t, "id": t["id"] + 1000, "revision": revision,
                     "status": 3 if t["status"] == 3 else 1}
                    for t in old
                ]
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"detail": "Not Found"})
    return httpx.MockTransport(handler)


@pytest.fixture
def albs_http(monkeypatch, tmp_path):
    """The real ALBSClient talking to a mocked ALBS over HTTP."""
    from albs_mcp.client import ALBSClient

    monkeypatch.setenv("ALBS_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(
        commands_module, "TEST_RESTART_POLL_DELAYS", (0, 0)
    )

    def make(build, latest, calls, restarted):
        client = ALBSClient(jwt_token="jwt")
        client._http = httpx.AsyncClient(
            transport=_albs_transport(build, latest, calls, restarted)
        )
        commands_module._client = client
        return client
    return make


@pytest.mark.asyncio
async def test_restart_build_tests_reports_what_albs_restarted(albs_http):
    build, latest, calls = _albs_109606()
    albs_http(build, latest, calls, restarted=[492394])
    result = await restart_build_tests(109606)

    assert "PUT /api/v1/tests/build/109606/restart" in calls
    restarted, _, not_restarted = result.partition("Not restarted")
    # grep got revision 5, only its failed test runs again
    assert "Restarted" in restarted
    assert "task_id=492394" in restarted
    assert "revision 4 → 5" in restarted
    assert "1 of 4 tests to run" in restarted
    assert "492379" not in restarted and "492386" not in restarted
    # ipa and systemd i686 still end in the failed revision 3
    assert "task_id=492379" in not_restarted
    assert "arch=      i686" in not_restarted
    assert "revision 3: 15 completed, 2 failed" in not_restarted
    assert "task_id=492386" in not_restarted
    assert "revision 3: 24 completed, 1 failed" in not_restarted
    assert "task_id=492394" not in not_restarted
    assert "skip rules" in not_restarted
    assert "restart_build_task_tests(492379, only_failed=False)" in not_restarted
    # no promise before the fact
    assert "New test revision for 3" not in result
    # the build task without failures is not a candidate
    assert "492403" not in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_reports_no_new_revision(albs_http):
    build, latest, calls = _albs_109606()
    albs_http(build, latest, calls, restarted=[])
    result = await restart_build_task_tests(492379)

    assert "PUT /api/v1/tests/build_task/492379/restart" in calls
    assert "Tests restarted" not in result
    assert "Not restarted" in result
    assert "revision 3: 15 completed, 2 failed" in result
    assert "restart_build_task_tests(492379, only_failed=False)" in result


@pytest.mark.asyncio
async def test_restart_build_task_tests_reports_new_revision(albs_http):
    build, latest, calls = _albs_109606()
    albs_http(build, latest, calls, restarted=[492394])
    result = await restart_build_task_tests(492394)

    assert result.startswith("Restarted")
    assert "revision 4 → 5" in result
    assert "1 of 4 tests to run" in result
    assert "Not restarted" not in result


@pytest.mark.asyncio
async def test_cancel_build_tests_tool(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 3, 1), _test_task(2, 1, 2), _test_task(3, 2, 2)],
        [_test_task(4, 1)],
        [],
    ))
    result = await cancel_build_tests(50000)
    tests_client.cancel_build_tests.assert_awaited_once_with(50000)
    assert "2 queued test task(s)" in result
    assert "stop 1 running" in result
    assert "restart_build_task_tests" in result


@pytest.mark.asyncio
async def test_cancel_build_tests_nothing_to_cancel(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        # queued in an old revision only — not active any more
        [_test_task(1, 1, 1), _test_task(2, 3, 2)], [], [],
    ))
    result = await cancel_build_tests(50000)
    tests_client.cancel_build_tests.assert_not_called()
    assert "nothing to cancel" in result


@pytest.mark.asyncio
async def test_cancel_build_tests_auth_error(tests_client):
    tests_client.get_build = AsyncMock(return_value=_tested_build(
        [_test_task(1, 2)], [], [],
    ))
    tests_client.cancel_build_tests = AsyncMock(
        side_effect=PermissionError("no jwt")
    )
    result = await cancel_build_tests(50000)
    assert result.startswith("Auth error")


@pytest.mark.asyncio
async def test_test_tools_registered():
    tools = {t.name: t for t in await mcp.list_tools()}
    for name in ("restart_build_tests", "restart_build_task_tests"):
        assert "PRODUCTION" in tools[name].description
        only_failed = tools[name].input_schema["properties"]["only_failed"]
        assert only_failed["default"] is True
    assert "PRODUCTION" in tools["cancel_build_tests"].description
    assert "tests/<pkg>" in tools["restart_build_tests"].description
    assert "300 s" in tools["restart_build_tests"].description


# ── delete_build ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delete_build_blocked(mock_client):
    result = await delete_build(50000)
    assert "blocked" in result.lower()


# ── graceful errors in read-only tools ────────────────────────────────

@pytest.mark.asyncio
async def test_get_build_info_not_found(mock_client):
    mock_client.get_build = AsyncMock(side_effect=_http_status_error(404))
    result = await get_build_info(999999)
    assert result.startswith("Error")
    assert "not found" in result.lower()
    assert "999999" in result


@pytest.mark.asyncio
async def test_get_failed_tasks_not_found(mock_client):
    mock_client.get_build = AsyncMock(side_effect=_http_status_error(404))
    result = await get_failed_tasks(999999)
    assert result.startswith("Error")
    assert "999999" in result


@pytest.mark.asyncio
async def test_list_build_logs_not_found(mock_client):
    mock_client.list_build_logs = AsyncMock(side_effect=_http_status_error(404))
    result = await list_build_logs(999999)
    assert result.startswith("Error")
    assert "999999" in result


@pytest.mark.asyncio
async def test_search_builds_network_error(mock_client):
    mock_client.search_builds = AsyncMock(side_effect=httpx.ConnectError("boom"))
    result = await search_builds()
    assert result.startswith("Error")
    assert "reach ALBS" in result


@pytest.mark.asyncio
async def test_read_log_tail_error_no_stack_trace(mock_client):
    mock_client.read_log_tail = MagicMock(
        side_effect=ValueError("Invalid log filename: '../x'")
    )
    result = await read_log_tail(50000, "../x", 10)
    assert result.startswith("Error")
    mock_client.download_log.assert_not_called()
    # The message must be a single clean line, not a multi-line stack trace.
    assert "Traceback" not in result
    assert "\n" not in result


# ── auto-download in read_log_* ───────────────────────────────────────

@pytest.mark.asyncio
async def test_read_log_tail_auto_downloads(mock_client):
    """When the log is not on disk, read_log_tail downloads it, then reads."""
    mock_client.read_log_tail = MagicMock(side_effect=[
        FileNotFoundError("Log not downloaded yet"),
        ("error: boom", 5000, 4990, 5000),
    ])
    result = await read_log_tail(50000, "mock_build.log", 3000)
    mock_client.download_log.assert_awaited_once_with(50000, "mock_build.log")
    assert "error: boom" in result
    assert "lines 4990-5000 of 5,000" in result


@pytest.mark.asyncio
async def test_read_log_tail_no_download_when_present(mock_client):
    """If the log is already on disk, no download happens."""
    result = await read_log_tail(50000, "mock_build.log", 3000)
    mock_client.download_log.assert_not_called()
    assert "error: fail" in result


@pytest.mark.asyncio
async def test_read_log_range_auto_downloads(mock_client):
    mock_client.read_log_range = MagicMock(side_effect=[
        FileNotFoundError("Log not downloaded yet"),
        ("line 100\nline 101", 5000, 102),
    ])
    result = await read_log_range(50000, "mock_build.log", 100, 102)
    mock_client.download_log.assert_awaited_once_with(50000, "mock_build.log")
    assert "line 100" in result


# ── get_sign_task_status ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_sign_task_status_tool(mock_client):
    mock_client.get_sign_tasks = AsyncMock(return_value=[
        {"id": 1, "build_id": 50000, "status": 3, "sign_key": {"id": 4}},
        {"id": 2, "build_id": 50000, "status": 4, "sign_key_id": 9,
         "error_message": "boom"},
    ])
    result = await get_sign_task_status(50000)
    assert "sign_task_id=1" in result
    assert "completed" in result
    assert "sign_key_id=4" in result
    assert "sign_task_id=2" in result
    assert "failed" in result
    assert "sign_key_id=9" in result
    assert "boom" in result


@pytest.mark.asyncio
async def test_get_sign_task_status_none(mock_client):
    mock_client.get_sign_tasks = AsyncMock(return_value=[])
    result = await get_sign_task_status(50000)
    assert "no sign tasks" in result.lower()


@pytest.mark.asyncio
async def test_get_sign_task_status_error(mock_client):
    mock_client.get_sign_tasks = AsyncMock(side_effect=_http_status_error(404))
    result = await get_sign_task_status(999999)
    assert result.startswith("Error")
    assert "999999" in result


# ── investigate_build (prompt) ────────────────────────────────────────

def test_investigate_build_prompt_content():
    """The prompt interpolates the build id and seeds the investigation order."""
    text = investigate_build("52679")
    assert "52679" in text
    assert "get_build_info(52679)" in text
    assert "get_failed_tasks(52679)" in text
    # Investigation ordering hints must survive in the seeded prompt.
    assert text.index("mock_root") < text.index("mock_stderr") < text.index("mock_build")
    # Search first, then read around what it found.
    assert text.index("search_log") < text.index("read_log_tail")
    # And never accept the make wrapper error as the root cause.
    assert "symptom" in text


@pytest.mark.asyncio
async def test_investigate_build_prompt_registered():
    """The prompt is registered on the MCP server with a build_id argument."""
    prompts = await mcp.list_prompts()
    by_name = {p.name: p for p in prompts}
    assert "investigate_build" in by_name
    arg_names = [a.name for a in (by_name["investigate_build"].arguments or [])]
    assert arg_names == ["build_id"]


@pytest.mark.asyncio
async def test_investigate_build_prompt_renders_via_server():
    """Rendering through get_prompt coerces the string arg into the message."""
    result = await mcp.get_prompt("investigate_build", {"build_id": "12345"})
    assert len(result.messages) == 1
    msg = result.messages[0]
    assert msg.role == "user"
    assert "12345" in msg.content.text


# ── get_products ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_products_tool(mock_client):
    result = await get_products()
    assert "AlmaLinux" in result
    assert "epel-al" in result
    assert "official" in result
    assert "community" in result
    assert "id=1" in result


@pytest.mark.asyncio
async def test_get_products_empty(mock_client):
    mock_client.get_products = AsyncMock(return_value=[])
    result = await get_products()
    assert "No products" in result


@pytest.mark.asyncio
async def test_get_products_error(mock_client):
    mock_client.get_products = AsyncMock(side_effect=_http_status_error(500))
    result = await get_products()
    assert result.startswith("Error")


# ── create_release_plan ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_release_plan_tool(mock_client):
    result = await create_release_plan(50000, "AlmaLinux-9", "AlmaLinux")
    assert "Release plan #4242 created" in result
    assert "scheduled" in result
    assert "glibc-2.34-1.el9" in result
    assert "almalinux-9-baseos" in result
    # The plan must announce that nothing was published.
    assert "only a release PLAN" in result
    # Completed task (status 2) collected, failed ones (status 3) skipped.
    payload = mock_client.create_release.call_args[1]
    assert payload["build_task_ids"] == [300001]
    assert payload["platform_id"] == 2
    assert payload["product_id"] == 1
    assert payload["build_ids"] == [50000]


@pytest.mark.asyncio
async def test_create_release_plan_unknown_platform(mock_client):
    result = await create_release_plan(50000, "Nonexistent", "AlmaLinux")
    assert result.startswith("Error")
    assert "unknown platform" in result
    mock_client.create_release.assert_not_called()


@pytest.mark.asyncio
async def test_create_release_plan_unknown_product(mock_client):
    result = await create_release_plan(50000, "AlmaLinux-9", "no-such-product")
    assert result.startswith("Error")
    assert "unknown product" in result
    mock_client.create_release.assert_not_called()


@pytest.mark.asyncio
async def test_create_release_plan_no_completed_tasks(mock_client):
    # A build where every task failed → nothing to release.
    mock_client.get_build = AsyncMock(return_value={
        "tasks": [{"id": 1, "status": 3, "ref": {"url": "u/x"}}],
    })
    result = await create_release_plan(50000, "AlmaLinux-9", "AlmaLinux")
    assert result.startswith("Error")
    assert "no completed tasks" in result
    mock_client.create_release.assert_not_called()


@pytest.mark.asyncio
async def test_create_release_plan_extra_builds(mock_client):
    await create_release_plan(
        50000, "AlmaLinux-9", "AlmaLinux", build_ids=[50001, 50000]
    )
    payload = mock_client.create_release.call_args[1]
    # primary first, extras de-duplicated (50000 already present)
    assert payload["build_ids"] == [50000, 50001]


@pytest.mark.asyncio
async def test_create_release_plan_auth_error(mock_client):
    mock_client.create_release = AsyncMock(
        side_effect=PermissionError("JWT token required")
    )
    result = await create_release_plan(50000, "AlmaLinux-9", "AlmaLinux")
    assert result.startswith("Auth error")


@pytest.mark.asyncio
async def test_create_release_plan_requires_token_fails_fast(mock_client):
    """No token → immediate auth error, before any API read calls."""
    mock_client.jwt_token = None
    result = await create_release_plan(50000, "AlmaLinux-9", "AlmaLinux")
    assert result.startswith("Auth error")
    assert "JWT token" in result
    # Must not have done any work: no platform/product/build lookups, no POST.
    mock_client.get_platform_ids.assert_not_called()
    mock_client.get_product_ids.assert_not_called()
    mock_client.get_build.assert_not_called()
    mock_client.create_release.assert_not_called()


@pytest.mark.asyncio
async def test_create_release_plan_refetches_when_plan_missing(mock_client):
    """If /new/ returns only an id, the full release is fetched for display."""
    mock_client.create_release = AsyncMock(return_value={"id": 4242})
    result = await create_release_plan(50000, "AlmaLinux-9", "AlmaLinux")
    mock_client.get_release.assert_awaited_once_with(4242)
    assert "glibc-2.34-1.el9" in result


# ── get_release_plan ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_release_plan_tool(mock_client):
    result = await get_release_plan(4242)
    assert "Release plan #4242" in result
    assert "completed" in result
    assert "glibc-2.34-1.el9" in result
    # Viewing an existing plan must NOT show the "created" publish note.
    assert "only a release PLAN" not in result


@pytest.mark.asyncio
async def test_get_release_plan_not_found(mock_client):
    mock_client.get_release = AsyncMock(side_effect=_http_status_error(404))
    result = await get_release_plan(999999)
    assert result.startswith("Error")
    assert "999999" in result


# ── commit_release (blocked) ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_commit_release_blocked(mock_client):
    result = await commit_release(4242)
    assert "blocked" in result.lower()
    assert "only creates release plans" in result


# ── release_plan (prompt) ─────────────────────────────────────────────

def test_release_plan_prompt_content():
    text = release_plan("52679")
    assert "52679" in text
    assert "get_build_info(52679)" in text
    assert "get_products()" in text
    assert "create_release_plan(52679" in text
    # Must steer the agent away from the actual release.
    assert "commit_release" in text
    assert "only create the plan" in text.lower()


@pytest.mark.asyncio
async def test_release_plan_prompt_registered():
    prompts = await mcp.list_prompts()
    by_name = {p.name: p for p in prompts}
    assert "release_plan" in by_name
    arg_names = [a.name for a in (by_name["release_plan"].arguments or [])]
    assert arg_names == ["build_id"]


@pytest.mark.asyncio
async def test_release_plan_prompt_renders_via_server():
    result = await mcp.get_prompt("release_plan", {"build_id": "52679"})
    assert len(result.messages) == 1
    msg = result.messages[0]
    assert msg.role == "user"
    assert "52679" in msg.content.text


# ═══════════════════════════════════════════════════════════════════════
#  Errata
# ═══════════════════════════════════════════════════════════════════════

AL8 = (1, "AlmaLinux-8")
AL9 = (9, "AlmaLinux-9")
AL10 = (50, "AlmaLinux-10")


def _rpm(name, version, release, arch, epoch="0", meta=True):
    return {
        "name": f"{name}-{version}-{release}.{arch}.rpm",
        "type": "rpm",
        "meta": {
            "name": name, "epoch": epoch, "version": version,
            "release": release, "arch": arch,
        } if meta else None,
    }


def _task(task_id, arch, repo, status=2, platform=AL8, artifacts=(),
          modules=(), git_ref="changed/a8/x"):
    return {
        "id": task_id, "arch": arch, "status": status,
        "platform": {"id": platform[0], "name": platform[1]},
        "ref": {
            "url": f"https://git.almalinux.org/rpms/{repo}.git",
            "git_ref": git_ref,
        },
        "rpm_modules": [{"name": n, "stream": s} for n, s in modules],
        "artifacts": list(artifacts),
    }


def _kernel_build(build_id, platform=AL8, arches=("x86_64", "aarch64"),
                  failed=(), with_kmod=True, kmod_status=2):
    """kernel (affected) + kmod-foo (not affected) for one platform.

    kernel-doc is noarch: built on every arch, metadata on the first copy
    only — the way ALBS reports it.
    """
    tasks = []
    for i, arch in enumerate(arches):
        status = 3 if arch in failed else 2
        artifacts = [] if status == 3 else [
            {"name": "kernel-5.14.0-1.el8.src.rpm", "type": "rpm", "meta": None},
            _rpm("kernel", "5.14.0", "1.el8", arch),
            _rpm("kernel-core", "5.14.0", "1.el8", arch),
            _rpm("kernel-debuginfo", "5.14.0", "1.el8", arch),
            _rpm("kernel-debugsource", "5.14.0", "1.el8", arch),
            _rpm("kernel-doc", "5.14.0", "1.el8", "noarch", meta=(i == 0)),
            {"name": "mock_build.1.log", "type": "build_log", "meta": None},
        ]
        tasks.append(
            _task(build_id * 10 + i, arch, "kernel", status, platform, artifacts)
        )
    if with_kmod:
        tasks.append(_task(build_id * 10 + 9, "x86_64", "kmod-foo", kmod_status,
                           platform, [
            {"name": "kmod-foo-1.0-1.el8.src.rpm", "type": "rpm", "meta": None},
            _rpm("kmod-foo", "1.0", "1.el8", "x86_64"),
        ] if kmod_status == 2 else []))
    return {"id": build_id, "tasks": tasks}


def _nodejs_module_build(build_id):
    modules = [("nodejs", "24"), ("nodejs-devel", "24")]
    release = "1.module_el8.10.0+4325+63556250.alma.1"
    return {"id": build_id, "tasks": [
        _task(build_id * 10, "src", "nodejs", 2, AL8, [
            {"name": f"nodejs-24.21.0-{release}.src.rpm", "type": "rpm",
             "meta": None},
        ], git_ref="a8-stream-24"),
        _task(build_id * 10 + 1, "x86_64", "nodejs", 2, AL8, [
            _rpm("nodejs", "24.21.0", release, "x86_64", epoch="1"),
            _rpm("nodejs-devel", "24.21.0", release, "x86_64", epoch="1"),
            _rpm("v8-13.6-devel", "13.6.233.17", release, "x86_64", epoch="3"),
        ], modules=modules, git_ref="a8-stream-24"),
        _task(build_id * 10 + 2, "i686", "nodejs", 4, AL8, [],
              modules=modules, git_ref="a8-stream-24"),
    ]}


ERRATA_BUILDS = {
    60001: _kernel_build(60001, AL8),
    60002: _kernel_build(60002, AL10, arches=("x86_64", "aarch64"),
                         failed=("aarch64",), with_kmod=False),
    60003: _kernel_build(60003, AL10, arches=("aarch64",), with_kmod=False),
    60004: _kernel_build(60004, AL9),
    60005: _nodejs_module_build(60005),
    60006: {"id": 60006, "tasks": [
        _task(600061, "x86_64", "kernel", 1, AL8),
    ]},
    60008: _kernel_build(60008, AL8, kmod_status=3),
    60009: _kernel_build(60009, AL8, arches=("x86_64",), failed=("x86_64",),
                         with_kmod=False),
    60010: _kernel_build(60010, AL9, kmod_status=5),
    60007: {"id": 60007, "tasks": [
        _task(600071, "x86_64", "kernel", 2, AL8, [
            _rpm("kernel", "5.14.0", "1.el8", "x86_64"),
            _rpm("kernel-doc", "5.14.0", "1.el8", "noarch", meta=False),
        ]),
    ]},
}

RH_CVE_KERNEL = {
    "name": "CVE-2026-31431",
    "threat_severity": "Important",
    "public_date": "2026-04-22T00:00:00Z",
    "bugzilla": {
        "description": "kernel: crypto: algif_aead - Revert to operating out-of-place",
        "id": "2460538",
        "url": "https://bugzilla.redhat.com/show_bug.cgi?id=2460538",
    },
    "cvss3": {
        "cvss3_scoring_vector": "CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H",
    },
    "cwe": "CWE-1288",
    "package_state": [
        {"package_name": "kernel-rt"},
        {"package_name": "rhel9/some-container"},
    ],
    "affected_release": [{"package": "kernel-0:6.12.0-124.55.1.el10_1"}],
}

RH_CVE_LOW = {
    "name": "CVE-2026-11111",
    "threat_severity": "Low",
    "public_date": "2026-01-01T00:00:00Z",
    "bugzilla": {"description": "kernel: minor thing", "id": "2000001",
                 "url": "https://bugzilla.redhat.com/show_bug.cgi?id=2000001"},
    "package_state": [{"package_name": "kernel"}],
}

RH_CVE_NODEJS = {
    "name": "CVE-2026-19534",
    "threat_severity": "Important",
    "public_date": "2026-09-04T17:10:05Z",
    "bugzilla": {"description": "undici: Denial of Service", "id": "2528759",
                 "url": "https://bugzilla.redhat.com/show_bug.cgi?id=2528759"},
    "package_state": [{"package_name": "nodejs:26/nodejs"}],
    "affected_release": [
        {"package": "nodejs:24-8100020260921144227.6d880403"},
    ],
}

RH_CSAF_KERNEL = {
    "document": {
        "tracking": {"id": "RHSA-2026:13566"},
        "title": "Red Hat Security Advisory: kernel security and bug fix update",
        "aggregate_severity": {"text": "Important"},
        "notes": [
            {"category": "summary",
             "text": "An update for kernel is now available."},
            {"category": "general",
             "text": "The kernel packages contain the Linux kernel.\n\n"
                     "Security Fix(es):\n\n"
                     "* kernel: nfsd: fix heap overflow on Red Hat Enterprise "
                     "Linux 10 (CVE-2026-31402)"},
        ],
    },
    "product_tree": {"branches": [{"branches": [
        {"product": {"product_identification_helper": {
            "purl": "pkg:rpm/redhat/kernel@6.12.0-124.55.1.el10_1?arch=src"}}},
        {"product": {"product_identification_helper": {
            "purl": "pkg:rpm/redhat/kernel@6.12.0-124.55.1.el10_1?arch=x86_64"}}},
    ]}]},
    "vulnerabilities": [
        {
            "cve": "CVE-2026-31402",
            "cwe": {"id": "CWE-787"},
            "release_date": "2026-04-03T00:00:00+00:00",
            "title": "kernel: nfsd: fix heap overflow",
            "ids": [{"system_name": "Red Hat Bugzilla ID", "text": "2454844"}],
            "references": [{
                "summary": "RHBZ#2454844",
                "url": "https://bugzilla.redhat.com/show_bug.cgi?id=2454844",
            }],
            "scores": [{"cvss_v3": {"vectorString": "CVSS:3.1/AV:L/AC:L"}}],
            "threats": [{"category": "impact", "details": "Important"}],
        },
        {
            "cve": "CVE-2026-23270",
            "release_date": "2026-03-18T00:00:00+00:00",
            "title": "kernel: act_ct use-after-free",
            "threats": [{"category": "impact", "details": "Moderate"}],
        },
    ],
}

def _earlier(errata_id, platform_id, title, description):
    return {"id": errata_id, "platform_id": platform_id,
            "original_title": title, "title": None, "description": None,
            "original_description": description}


# Newest first, as /errata/query/ returns them.
EARLIER_ADVISORIES = [
    # Bug fix advisory: no "Security Fix(es):" list, so no package text.
    _earlier("ALBA-2026:9001", 1, "Moderate: kernel bug fix update",
             "For detailed information see the AlmaLinux Release Notes."),
    # kernel-rt contains "kernel" but is a different package.
    _earlier("ALSA-2026:9000", 1, "Important: kernel-rt security update",
             "The kernel-rt packages provide the Real Time Linux Kernel.\n\n"
             "Security Fix(es):\n\n* kernel: x (CVE-2026-1)"),
    _earlier("ALSA-2026:8999", 1,
             "Important: kernel security, bug fix, and enhancement update",
             "The kernel packages contain the Linux kernel.  \n\n"
             "Security Fix(es):\n\n* kernel: y (CVE-2026-2)"),
    _earlier("ALSA-2026:8998", 9, "Important: kernel security update",
             "The AL9 kernel packages.\n\nSecurity Fix(es):\n\n* z"),
    # Another stream of the nodejs module.
    _earlier("ALSA-2026:8997", 1, "Important: nodejs:22 security update",
             "Node.js is a software development platform.\n\n"
             "Security Fix(es):\n\n* undici: z (CVE-2026-3)"),
]

ERRATA_RECORD = {
    "id": "ALSA-2026:A001",
    "platform_id": 1,
    "issued_date": "2026-05-01T00:00:00",
    "updated_date": "2026-05-01T00:00:00",
    "title": None,
    "original_title": "Important: kernel security update",
    "description": None,
    "original_description": "Security Fix(es):\n\n* kernel: thing (CVE-2026-31431)",
    "module": "",
    "severity": "Important",
    "release_status": "released",
    "references": [
        {"ref_type": "ErrataReferenceType.cve", "ref_id": "CVE-2026-31431"},
        {"ref_type": "ErrataReferenceType.bugzilla", "ref_id": "2460538"},
        {"ref_type": "ErrataReferenceType.self_ref", "ref_id": "ALSA-2026:A001"},
    ],
    "packages": [
        {"name": "kernel", "source_srpm": "kernel",
         "albs_packages": [{"build_id": 54743}]},
        {"name": "kernel-core", "source_srpm": "kernel",
         "albs_packages": [{"build_id": 54743}]},
    ],
}


# A fresh CVE: only its CSAF VEX document exists, the per-CVE JSON is 404.
RH_VEX_KERNEL = {
    "document": {
        "aggregate_severity": {"text": "Critical"},
        "tracking": {"id": "CVE-2026-50001"},
    },
    "product_tree": {
        "branches": [{"branches": [
            {"product": {
                "product_id": "kernel.src",
                "product_identification_helper": {"purl": "pkg:rpm/redhat/kernel?arch=src"},
            }},
            {"product": {
                "product_id": "nodejs::nodejs:24",
                "product_identification_helper": {"purl": "pkg:rpm/redhat/nodejs?rpmmod=nodejs:24"},
            }},
            {"product": {
                "product_id": "kmod-foo.src",
                "product_identification_helper": {"purl": "pkg:rpm/redhat/kmod-foo?arch=src"},
            }},
        ]}],
        "relationships": [
            {"full_product_name": {"product_id": "red_hat_enterprise_linux_8:kernel.src"},
             "product_reference": "kernel.src"},
            {"full_product_name": {"product_id": "red_hat_enterprise_linux_9:nodejs::nodejs:24"},
             "product_reference": "nodejs::nodejs:24"},
            {"full_product_name": {"product_id": "red_hat_enterprise_linux_8:kmod-foo.src"},
             "product_reference": "kmod-foo.src"},
        ],
    },
    "vulnerabilities": [{
        "cve": "CVE-2026-50001",
        "cwe": {"id": "CWE-787", "name": "Out-of-bounds Write"},
        "ids": [{"system_name": "Red Hat Bugzilla ID", "text": "2575895"}],
        "notes": [
            {"category": "description", "text": "A flaw was found in the kernel."},
            {"category": "summary", "text": "kernel: heap overflow in foo"},
        ],
        "references": [
            {"category": "self", "summary": "Canonical URL",
             "url": "https://access.redhat.com/security/cve/CVE-2026-50001"},
            {"category": "external", "summary": "RHBZ#2575895",
             "url": "https://bugzilla.redhat.com/show_bug.cgi?id=2575895"},
        ],
        "release_date": "2026-11-18T15:23:29.008000+00:00",
        "product_status": {
            "known_affected": [
                "red_hat_enterprise_linux_8:kernel.src",
                "red_hat_enterprise_linux_9:nodejs::nodejs:24",
            ],
            "known_not_affected": ["red_hat_enterprise_linux_8:kmod-foo.src"],
        },
        "scores": [{"cvss_v3": {
            "vectorString": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H",
        }}],
        "threats": [{"category": "impact", "details": "Critical"}],
    }],
}


@pytest.fixture
def errata_client(mock_client):
    cves = {
        d["name"]: d for d in (RH_CVE_KERNEL, RH_CVE_LOW, RH_CVE_NODEJS)
    }

    async def get_rh_cve(cve_id):
        if cve_id not in cves:
            raise _http_status_error(404)
        return cves[cve_id]

    mock_client.jwt_token = "token"
    mock_client.get_build = AsyncMock(side_effect=lambda b: ERRATA_BUILDS[b])
    mock_client.get_rh_cve = AsyncMock(side_effect=get_rh_cve)
    mock_client.get_rh_cve_vex = AsyncMock(side_effect=_http_status_error(404))
    mock_client.get_rh_advisory = AsyncMock(return_value=RH_CSAF_KERNEL)
    mock_client.list_alma_errata_ids = AsyncMock(return_value=[
        f"ALSA-2026:A{i:03d}" for i in range(1, 11)
    ] + ["ALBA-2026:A004", "ALSA-2025:A042"])
    existing = []  # advisories already on ALBS, for the duplicate check

    async def query_errata(errata_id=None, errata_ids=None, platform_id=None,
                           page=1, title=None, cve_id=None):
        if errata_ids:
            # What ALBS has stored: every advisory posted so far (the
            # background worker is instant here) plus `stored` extras.
            found = [
                r for r in [*map(_stored_record, _posted(mock_client)),
                            *mock_client.stored_advisories]
                if r["id"] in errata_ids
                and platform_id in (None, r["platform_id"])
            ]
            return {"records": found, "total_records": len(found)}
        if cve_id:
            # Substring match, like the server's SQL LIKE.
            found = [
                r for r in existing
                if any(cve_id.lower() in ref["ref_id"].lower()
                       for ref in r["references"])
                and platform_id in (None, r["platform_id"])
            ]
            return {"records": found[(page - 1) * 10:page * 10],
                    "total_records": len(found)}
        if not title:
            return {"records": [], "total_records": 0}
        found = [
            r for r in EARLIER_ADVISORIES
            if title in r["original_title"]
            and platform_id in (None, r["platform_id"])
        ]
        return {"records": found[(page - 1) * 10:page * 10],
                "total_records": len(found)}

    mock_client.query_errata = AsyncMock(side_effect=query_errata)
    mock_client.existing_advisories = existing
    mock_client.stored_advisories = []
    mock_client.create_errata = AsyncMock(return_value={"ok": True})
    mock_client.get_platform_ids = AsyncMock(return_value={
        "AlmaLinux-8": 1, "AlmaLinux-9": 9, "AlmaLinux-10": 50,
    })
    return mock_client


def _posted(client) -> list[dict]:
    return [c.args[0] for c in client.create_errata.call_args_list]


def _stored_record(payload: dict) -> dict:
    """The /errata/query/ record ALBS makes from a POST /errata/new/ payload."""
    return {
        "id": payload["id"],
        "platform_id": payload["platform_id"],
        "title": None,
        "original_title": f"{payload['severity']}: {payload['title']}",
        "references": payload["references"],
        "packages": [
            {
                **{k: v for k, v in pkg.items() if k != "build_id"},
                "albs_packages": [{"build_id": pkg["build_id"]}],
            }
            for pkg in payload["packages"]
        ],
    }


# ── preview_errata ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_preview_errata_cve(errata_client):
    result = await preview_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    assert "NOTHING has been created" in result
    # Next free number of the year, shared by every platform and type.
    assert "ALSA-2026:A011  AlmaLinux-8  build #60001" in result
    assert "Title: kernel security update" in result
    assert '"Important: kernel security update"' in result
    assert "Module: none" in result
    assert "Source packages: kernel" in result
    assert "Left out (not affected): kmod-foo" in result
    # kernel + kernel-core on 2 arches + one noarch kernel-doc; no
    # src/debuginfo/debugsource, nothing from kmod-foo.
    assert "Packages: 5 RPM(s) (aarch64, noarch, x86_64)" in result
    assert "kmod-foo," not in result
    assert "CVE-2026-31431  Important  CVSS:3.1/AV:L" in result
    assert "CWE-1288" in result
    assert "bugzilla 2460538" in result
    assert (
        "* kernel: crypto: algif_aead - Revert to operating out-of-place "
        "(CVE-2026-31431)" in result
    )
    errata_client.create_errata.assert_not_called()
    errata_client.list_alma_errata_ids.assert_awaited_once_with(2026)


@pytest.mark.asyncio
async def test_preview_errata_orders_platforms_and_numbers_sequentially(
    errata_client,
):
    result = await preview_errata(
        [60004, "https://build.almalinux.org/build/60001/"], issued_date="2026-10-23", cves=["CVE-2026-31431"],
    )
    # AlmaLinux-8 first, like ALSA-2026:A001 (8) / A002 (9) / A003 (10).
    assert result.index("ALSA-2026:A011  AlmaLinux-8") < result.index(
        "ALSA-2026:A012  AlmaLinux-9"
    )


@pytest.mark.asyncio
async def test_preview_errata_merges_retry_build(errata_client):
    """A build with a failed arch plus its retry build → ONE advisory."""
    result = await preview_errata(
        [60002, 60003], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    assert "ALSA-2026:A011  AlmaLinux-10  builds #60002, #60003" in result
    assert "ALSA-2026:A012" not in result
    assert "Packages: 5 RPM(s) (aarch64, noarch, x86_64)" in result
    # The failure is still reported even though the retry build covers it.
    assert "!!! 1 build task(s) FAILED or were CANCELLED" in result
    assert (
        "! FAILED: build #60002 kernel aarch64 (task 600021) — rebuilt in "
        "build #60003; packages taken from there" in result
    )


@pytest.mark.asyncio
async def test_preview_errata_warns_about_failed_arch(errata_client):
    result = await preview_errata([60002], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert "!!! 1 build task(s) FAILED or were CANCELLED" in result
    assert (
        "! FAILED: build #60002 kernel aarch64 (task 600021) — its packages "
        "are NOT in the advisory (add the retry build to include them)"
        in result
    )
    assert "Packages: 3 RPM(s) (noarch, x86_64)" in result


@pytest.mark.asyncio
async def test_preview_errata_reports_failure_of_left_out_package(errata_client):
    """A failed task is reported even when its package is not in the advisory."""
    result = await preview_errata([60008], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert "Left out (not affected): kmod-foo" in result
    assert "!!! 1 build task(s) FAILED or were CANCELLED" in result
    assert (
        "! FAILED: build #60008 kmod-foo x86_64 (task 600089) — not affected, "
        "left out of the advisory anyway" in result
    )


@pytest.mark.asyncio
async def test_preview_errata_reports_cancelled_task(errata_client):
    result = await preview_errata([60010], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert "! CANCELLED: build #60010 kmod-foo x86_64 (task 600109)" in result


@pytest.mark.asyncio
async def test_preview_errata_no_failures_no_banner(errata_client):
    result = await preview_errata([60001], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert "!!!" not in result
    assert "FAILED" not in result


@pytest.mark.asyncio
async def test_preview_errata_all_failed_names_the_failures(errata_client):
    result = await preview_errata([60009], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error")
    assert "produced no completed binary packages" in result
    assert "build #60009 kernel x86_64 (task 600090, failed)" in result


@pytest.mark.asyncio
async def test_preview_errata_error_still_names_failures(errata_client):
    """Even when nothing is affected, the failed tasks are reported."""
    result = await preview_errata([60008], issued_date="2026-10-23", cves=["CVE-2026-19534"])
    assert result.startswith("Error")
    assert "none of its source packages" in result
    assert "build #60008 kmod-foo x86_64 (task 600089, failed)" in result


@pytest.mark.asyncio
async def test_preview_errata_modular_build(errata_client):
    result = await preview_errata([60005], issued_date="2026-10-23", cves=["CVE-2026-19534"])
    assert "Module: nodejs:24" in result
    assert "Title: nodejs:24 security update" in result
    # Every package built for the module, including v8 with its own epoch.
    assert "Packages: 3 RPM(s) (x86_64)" in result
    assert "v8-13.6-devel" in result


@pytest.mark.asyncio
async def test_preview_errata_highest_cve_severity_wins(errata_client):
    result = await preview_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-11111", "CVE-2026-31431"]
    )
    assert "Severity: Important" in result
    assert "CVE-2026-11111  Low" in result


@pytest.mark.asyncio
async def test_preview_errata_rhsa(errata_client):
    result = await preview_errata([60001], issued_date="2026-10-23", rhsa="rhsa-2026:13566")
    errata_client.get_rh_advisory.assert_awaited_once_with("RHSA-2026:13566")
    assert "Source: RHSA-2026:13566" in result
    # Everything comes from the RHSA — the title too.
    assert "Title: kernel security and bug fix update" in result
    assert "Description: details text of RHSA-2026:13566" in result
    assert not any(
        c.kwargs.get("title") for c in errata_client.query_errata.await_args_list
    )
    assert "Severity: Important" in result
    # Description is the RHSA details note, debranded.
    assert "The kernel packages contain the Linux kernel." in result
    assert "on AlmaLinux (CVE-2026-31402)" in result
    assert "Red Hat Enterprise Linux" not in result
    assert "CVE-2026-31402  Important  CVSS:3.1/AV:L/AC:L  CWE-787" in result
    assert "public 2026-04-03T00:00:00Z" in result
    assert "CVE-2026-23270  Moderate" in result
    assert "bugzilla 2454844" in result


@pytest.mark.asyncio
async def test_preview_errata_nothing_affected(errata_client):
    result = await preview_errata([60005], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error")
    assert "none of its source packages ['nodejs:24']" in result
    assert "package=" in result


@pytest.mark.asyncio
async def test_preview_errata_package_selects_and_names(errata_client):
    """The named package picks its RPMs out of a build with other packages."""
    result = await preview_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"],
        package="kmod-foo",
    )
    assert "Source packages: kmod-foo" in result
    assert "Left out (not affected): kernel" in result
    assert "Title: kmod-foo security update" in result


@pytest.mark.asyncio
async def test_preview_errata_unknown_package(errata_client):
    result = await preview_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"],
        package="no-such-pkg",
    )
    assert result.startswith("Error")
    assert "is package 'no-such-pkg'" in result
    assert "kmod-foo" in result  # lists what the build does have


@pytest.mark.asyncio
async def test_preview_errata_overrides_title_and_description(errata_client):
    result = await preview_errata(
        [60001], issued_date="2026-10-23", updated_date="2026-10-24", cves=["CVE-2026-31431"],
        title="kernel security and bug fix update", description="Custom text.",
    )
    assert "Title: kernel security and bug fix update" in result
    assert "  Custom text." in result
    assert "Issued: 2026-10-23  Updated: 2026-10-24" in result


@pytest.mark.asyncio
async def test_preview_errata_running_build(errata_client):
    result = await preview_errata([60006], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error")
    assert "still running" in result


@pytest.mark.asyncio
async def test_preview_errata_package_without_metadata(errata_client):
    result = await preview_errata([60007], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error")
    assert "kernel-doc-5.14.0-1.el8.noarch.rpm" in result


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs, needle", [
    ({}, "exactly one"),
    ({"cves": ["CVE-2026-31431"], "rhsa": "RHSA-2026:13566"}, "exactly one"),
    ({"cves": ["CVE-26-1"]}, "invalid CVE"),
    ({"rhsa": "RHSA-2026"}, "invalid Red Hat advisory"),
])
async def test_preview_errata_bad_source(errata_client, kwargs, needle):
    result = await preview_errata([60001], issued_date="2026-10-23", **kwargs)
    assert result.startswith("Error")
    assert needle in result
    errata_client.get_build.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("issued, updated, needle", [
    ("23/10/2026", None, "YYYY-MM-DD"),
    ("2026-10-23", "2026-10-22", "before issued_date"),
])
async def test_preview_errata_bad_dates(errata_client, issued, updated, needle):
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], issued_date=issued,
        updated_date=updated,
    )
    assert result.startswith("Error")
    assert needle in result


@pytest.mark.asyncio
async def test_preview_errata_bad_build_ref(errata_client):
    result = await preview_errata(
        ["https://example.com/x"], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    assert result.startswith("Error")
    assert "not a build ID" in result


@pytest.mark.asyncio
async def test_preview_errata_unknown_cve(errata_client):
    result = await preview_errata([60001], issued_date="2026-10-23", cves=["CVE-2099-99999"])
    assert result.startswith("Error")
    assert "CVE-2099-99999" in result
    assert "404" in result


@pytest.mark.asyncio
async def test_preview_errata_id_year_follows_issued_date(errata_client):
    errata_client.list_alma_errata_ids = AsyncMock(return_value=[])
    result = await preview_errata([60001], issued_date="2027-01-05", cves=["CVE-2026-31431"])
    errata_client.list_alma_errata_ids.assert_awaited_once_with(2027)
    assert "ALSA-2027:A001" in result


# ── create_errata ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_errata_payload(errata_client):
    result = await create_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    assert result.startswith("Created 1 advisory")
    assert "ALSA-2026:A011  AlmaLinux-8  build #60001" in result
    assert (
        "https://build.almalinux.org/errata?id=ALSA-2026:A011&platform_id=1"
        in result
    )
    assert 'get_errata("ALSA-2026:A011")' in result
    # The IDs are checked for clashes right before creating.
    errata_client.query_errata.assert_any_await(errata_ids=["ALSA-2026:A011"])
    [payload] = _posted(errata_client)
    assert payload["id"] == "ALSA-2026:A011"
    assert payload["platform_id"] == 1
    assert payload["issued_date"] == "2026-10-23"
    assert payload["updated_date"] == "2026-10-23"
    assert payload["title"] == "kernel security update"
    assert payload["severity"] == "Important"
    assert payload["module"] == ""
    assert payload["devel_module"] is False
    assert payload["description"] == (
        "The kernel packages contain the Linux kernel.\n\n"
        "Security Fix(es):\n\n"
        "  * kernel: crypto: algif_aead - Revert to operating out-of-place "
        "(CVE-2026-31431)\n\n"
        "For more details about the security issue(s), including the impact, "
        "a CVSS score, acknowledgments, and other related information, refer "
        "to the CVE page(s) listed in the References section."
    )
    assert payload["references"] == [
        {
            "href": "https://access.redhat.com/security/cve/CVE-2026-31431",
            "ref_id": "CVE-2026-31431",
            "ref_type": "cve",
            "title": "CVE-2026-31431",
            "cve": {
                "id": "CVE-2026-31431",
                "cvss3": "CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H",
                "cwe": "CWE-1288",
                "impact": "Important",
                "public": "2026-04-22T00:00:00Z",
            },
        },
        {
            "href": "https://bugzilla.redhat.com/show_bug.cgi?id=2460538",
            "ref_id": "2460538",
            "ref_type": "bugzilla",
        },
    ]
    names = sorted((p["name"], p["arch"]) for p in payload["packages"])
    assert names == [
        ("kernel", "aarch64"), ("kernel", "x86_64"),
        ("kernel-core", "aarch64"), ("kernel-core", "x86_64"),
        ("kernel-doc", "noarch"),
    ]
    assert payload["packages"][0] == {
        "name": "kernel", "epoch": 0, "version": "5.14.0", "release": "1.el8",
        "arch": "aarch64", "reboot_suggested": False, "build_id": 60001,
    }


@pytest.mark.asyncio
async def test_create_errata_modular_payload(errata_client):
    await create_errata([60005], issued_date="2026-10-23", cves=["CVE-2026-19534"])
    [payload] = _posted(errata_client)
    assert payload["module"] == "nodejs:24"
    assert payload["title"] == "nodejs:24 security update"
    epochs = {p["name"]: p["epoch"] for p in payload["packages"]}
    assert epochs == {"nodejs": 1, "nodejs-devel": 1, "v8-13.6-devel": 3}


@pytest.mark.asyncio
async def test_create_errata_several_builds(errata_client):
    result = await create_errata(
        [60001, 60004, 60002, 60003], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    posted = _posted(errata_client)
    assert [(p["id"], p["platform_id"]) for p in posted] == [
        ("ALSA-2026:A011", 1), ("ALSA-2026:A012", 9), ("ALSA-2026:A013", 50),
    ]
    assert {p["build_id"] for p in posted[2]["packages"]} == {60002, 60003}
    assert "Created 3 advisory" in result
    # The covered aarch64 failure of 60002 is still in the creation report.
    assert "!!! 1 build task(s) FAILED or were CANCELLED" in result
    assert (
        "    ! FAILED: build #60002 kernel aarch64 (task 600021) — rebuilt in "
        "build #60003" in result
    )


@pytest.mark.asyncio
async def test_create_errata_requires_token_fails_fast(errata_client):
    errata_client.jwt_token = None
    result = await create_errata([60001], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Auth error")
    errata_client.get_rh_cve.assert_not_called()
    errata_client.get_build.assert_not_called()
    errata_client.create_errata.assert_not_called()


@pytest.mark.asyncio
async def test_create_errata_id_taken(errata_client):
    search = errata_client.query_errata.side_effect

    async def query_errata(**kw):
        if kw.get("errata_ids"):
            return {"records": [{"id": "ALSA-2026:A011"}], "total_records": 1}
        return await search(**kw)

    errata_client.query_errata = AsyncMock(side_effect=query_errata)
    result = await create_errata([60001], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error")
    assert "ALSA-2026:A011" in result
    assert "Nothing was created" in result
    errata_client.create_errata.assert_not_called()


@pytest.mark.asyncio
async def test_create_errata_partial_failure(errata_client):
    errata_client.create_errata = AsyncMock(side_effect=[
        {"ok": True}, _http_status_error(500), {"ok": True},
    ])
    result = await create_errata(
        [60001, 60004, 60002], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    assert result.startswith("Error: creating ALSA-2026:A012 failed")
    assert "HTTP 500" in result
    assert "Already created: ALSA-2026:A011 (AlmaLinux-8, build #60001)" in result
    assert "Not attempted: ALSA-2026:A013 (AlmaLinux-10, build #60002)" in result
    assert errata_client.create_errata.await_count == 2
    assert (
        "  ! ALSA-2026:A013: FAILED: build #60002 kernel aarch64 (task 600021)"
        in result
    )


@pytest.mark.asyncio
async def test_create_errata_not_ok(errata_client):
    errata_client.create_errata = AsyncMock(
        return_value={"ok": False, "error": "bad module"}
    )
    result = await create_errata([60001], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error: creating ALSA-2026:A011 failed: bad module")


@pytest.mark.asyncio
async def test_create_errata_auth_error(errata_client):
    errata_client.create_errata = AsyncMock(side_effect=_http_status_error(403))
    result = await create_errata([60001], issued_date="2026-10-23", cves=["CVE-2026-31431"])
    assert result.startswith("Error: creating ALSA-2026:A011 failed")
    assert "not authorized" in result


def _delay_storage(client, polls: int) -> list[list[str]]:
    """ALBS lists a posted advisory only after `polls` empty ID lookups.

    Also keeps list_alma_errata_ids stale, as it is while the worker has not
    stored the advisory yet. Returns the ID lookups made after each post.
    """
    query = client.query_errata.side_effect
    post = client.create_errata.side_effect
    lookups: list[list[str]] = []

    async def create_errata(payload):
        lookups.append([])
        return {"ok": True}

    async def query_errata(**kw):
        if kw.get("errata_ids") and lookups:
            lookups[-1].append(kw["errata_ids"])
            if len(lookups[-1]) <= polls:
                return {"records": [], "total_records": 0}
        return await query(**kw)

    assert post is None
    client.create_errata = AsyncMock(side_effect=create_errata)
    client.query_errata = AsyncMock(side_effect=query_errata)
    return lookups


@pytest.mark.asyncio
async def test_create_errata_twice_in_a_row_gets_new_id(errata_client, monkeypatch):
    # The 2026-11-18 race: nginx:1.14 and nginx:1.16 created one after the
    # other both got ALSA-2026:A015 because ALBS had not stored the first
    # yet, and ALBS dropped the second. Here ALBS stays stale (the advisory
    # list never shows A011) and stores each advisory only after 2 polls.
    monkeypatch.setattr(commands_module, "ERRATA_POLL_INTERVAL", 0.001)
    lookups = _delay_storage(errata_client, polls=2)
    first = await create_errata(  # the MCP tool, default timeouts
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"],
    )
    second = await create_errata(
        [60005], issued_date="2026-10-23", cves=["CVE-2026-19534"],
    )
    assert first.startswith("Created 1 advisory"), first
    assert second.startswith("Created 1 advisory"), second
    assert [p["id"] for p in _posted(errata_client)] == [
        "ALSA-2026:A011", "ALSA-2026:A012",
    ]
    # Each create waited until ALBS listed its advisory (the 4th A011-round
    # lookup is the second call's "is A012 taken?" check).
    assert lookups == [
        [["ALSA-2026:A011"]] * 3 + [["ALSA-2026:A012"]],
        [["ALSA-2026:A012"]] * 3,
    ]
    # preview_errata numbers after what this process created, too.
    preview = await preview_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"]
    )
    assert "ALSA-2026:A013  AlmaLinux-8" in preview


@pytest.mark.asyncio
async def test_create_errata_concurrent_calls_get_distinct_ids(errata_client):
    import asyncio

    _delay_storage(errata_client, polls=3)
    results = await asyncio.gather(*(
        commands_module.create_errata(
            [build], issued_date="2026-10-23", cves=[cve], poll_interval=0.001,
        )
        for build, cve in [
            (60001, "CVE-2026-31431"), (60005, "CVE-2026-19534"),
        ]
    ))
    assert all(r.startswith("Created 1 advisory") for r in results), results
    ids = [p["id"] for p in _posted(errata_client)]
    assert sorted(ids) == ["ALSA-2026:A011", "ALSA-2026:A012"]


@pytest.mark.asyncio
async def test_create_errata_not_stored_in_time(errata_client):
    query = errata_client.query_errata.side_effect

    async def query_errata(**kw):
        if kw.get("errata_ids") and errata_client.create_errata.await_count:
            return {"records": [], "total_records": 0}  # never stored
        return await query(**kw)

    errata_client.query_errata = AsyncMock(side_effect=query_errata)
    result = await commands_module.create_errata(
        [60001, 60004], issued_date="2026-10-23", cves=["CVE-2026-31431"],
        wait_timeout=0.05, poll_interval=0.01,
    )
    assert result.startswith(
        "Error: ALSA-2026:A011 not confirmed — ALBS accepted it but it did "
        "not show up within 0.05 s"
    ), result
    assert 'get_errata("ALSA-2026:A011")' in result
    assert "Created" not in result
    assert "Not attempted: ALSA-2026:A012 (AlmaLinux-9, build #60004)" in result
    assert errata_client.create_errata.await_count == 1
    # The unconfirmed number stays reserved: the next create skips it even
    # though ALBS still does not list it.
    errata_client.query_errata = AsyncMock(side_effect=query)
    again = await create_errata(
        [60005], issued_date="2026-10-23", cves=["CVE-2026-19534"],
    )
    assert again.startswith("Created 1 advisory"), again
    assert _posted(errata_client)[-1]["id"] == "ALSA-2026:A012"


@pytest.mark.asyncio
async def test_create_errata_id_collision_after_post(errata_client):
    # Another advisory (created elsewhere, e.g. the web UI) took A011 while
    # ours was queued: ALBS lists theirs and silently drops ours.
    foreign = {
        "id": "ALSA-2026:A011", "platform_id": 1, "title": None,
        "original_title": "Moderate: nginx:1.14 security update",
        "references": [],
        "packages": [{"name": "nginx", "epoch": 1, "version": "1.14.1",
                      "release": "9.module_el8", "arch": "x86_64",
                      "albs_packages": [{"build_id": 102975}]}],
    }
    query = errata_client.query_errata.side_effect

    async def query_errata(**kw):
        if kw.get("errata_ids"):
            posted = errata_client.create_errata.await_count
            return {"records": [foreign] if posted else [],
                    "total_records": 1 if posted else 0}
        return await query(**kw)

    errata_client.query_errata = AsyncMock(side_effect=query_errata)
    result = await commands_module.create_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"],
        poll_interval=0.001,
    )
    assert result.startswith(
        "Error: ID collision — ALSA-2026:A011 on ALBS is another advisory: "
        "ALSA-2026:A011 (platform 1, builds #102975): Moderate: nginx:1.14 "
        "security update"
    ), result
    assert "build #60001 was most likely NOT stored" in result
    assert "Created" not in result


@pytest.mark.asyncio
async def test_create_errata_record_without_build_links_is_ours(errata_client):
    # ALBS could not link the RPMs to builds: the RPM list identifies it.
    async def create(payload):
        record = _stored_record(payload)
        for pkg in record["packages"]:
            pkg["albs_packages"] = []
        errata_client.stored_advisories.append(record)
        return {"ok": True}

    query = errata_client.query_errata.side_effect

    async def query_errata(**kw):
        if kw.get("errata_ids"):
            found = [r for r in errata_client.stored_advisories
                     if r["id"] in kw["errata_ids"]]
            return {"records": found, "total_records": len(found)}
        return await query(**kw)

    errata_client.create_errata = AsyncMock(side_effect=create)
    errata_client.query_errata = AsyncMock(side_effect=query_errata)
    result = await create_errata(
        [60001], issued_date="2026-10-23", cves=["CVE-2026-31431"],
    )
    assert result.startswith("Created 1 advisory"), result


# ── get_errata ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_errata_tool(errata_client):
    errata_client.query_errata = AsyncMock(return_value={
        "records": [ERRATA_RECORD], "total_records": 1,
    })
    result = await get_errata("alsa-2026:a001")
    errata_client.query_errata.assert_awaited_once_with(
        errata_ids=["ALSA-2026:A001"], platform_id=None
    )
    assert "Advisory ALSA-2026:A001 — AlmaLinux-8" in result
    assert "Title: Important: kernel security update" in result
    assert "Release status: released" in result
    assert "Issued: 2026-05-01" in result
    assert (
        "References: CVE-2026-31431, bugzilla 2460538, self_ref ALSA-2026:A001"
        in result
    )
    assert "Packages: 2 (source: kernel), builds: #54743" in result
    assert "* kernel: thing (CVE-2026-31431)" in result


@pytest.mark.asyncio
async def test_get_errata_platform_filter(errata_client):
    errata_client.query_errata = AsyncMock(return_value={
        "records": [ERRATA_RECORD], "total_records": 1,
    })
    await get_errata("ALSA-2026:A001", "AlmaLinux-8")
    errata_client.query_errata.assert_awaited_once_with(
        errata_ids=["ALSA-2026:A001"], platform_id=1
    )


@pytest.mark.asyncio
async def test_get_errata_unknown_platform(errata_client):
    result = await get_errata("ALSA-2026:A001", "AlmaLinux-99")
    assert result.startswith("Error")
    assert "unknown platform" in result
    errata_client.query_errata.assert_not_called()


@pytest.mark.asyncio
async def test_get_errata_not_found(errata_client):
    result = await get_errata("ALSA-2026:A099")
    assert result.startswith("Error")
    assert "not found" in result
    assert "retry in a few seconds" in result


# ── helpers ───────────────────────────────────────────────────────────

def test_rh_affected_parses_package_forms():
    names, modules = commands_module._rh_affected(
        ["kernel", "nodejs:26/nodejs", "rhel9/postgresql-15", None],
        [
            "kernel-rt-0:6.12.0-124.55.1.el10_1",
            "nodejs:22-8100020260928121333.6d880403",
            "rhdh/rhdh-hub-rhel9:1789554285",
            "grafana12-4-main-12.4.10-0.2.hum1",
            None,
        ],
    )
    assert names == {"kernel", "nodejs", "kernel-rt"}
    assert modules == {"nodejs:26", "nodejs:22"}


def test_next_errata_number_counts_only_this_years_alma_ids():
    ids = ["ALSA-2026:A009", "ALBA-2026:A012", "ALSA-2026:1234",
           "ALSA-2025:A099"]
    assert commands_module._next_errata_number(ids, 2026) == 13
    assert commands_module._next_errata_number([], 2026) == 1


def test_parse_build_ref():
    parse = commands_module._parse_build_ref
    assert parse(54743) == 54743
    assert parse("54743") == 54743
    assert parse("https://build.almalinux.org/build/54743") == 54743
    assert parse("https://build.almalinux.org/build/54743/") == 54743
    with pytest.raises(ValueError):
        parse("build 54743")


# ── new_errata (prompt) ───────────────────────────────────────────────

def test_new_errata_prompt_content():
    text = new_errata("CVE-2026-31431 CVE-2026-43284", "54743 54757", "kernel")
    assert "for kernel fixing CVE-2026-31431 CVE-2026-43284" in text
    assert "54743 54757" in text
    assert 'package="kernel"' in text
    assert "filled automatically" in text
    assert "preview_errata" in text
    assert "create_errata" in text
    assert "get_errata" in text
    assert "EVERY failed or cancelled build task" in text


@pytest.mark.asyncio
async def test_new_errata_prompt_registered():
    prompts = await mcp.list_prompts()
    by_name = {p.name: p for p in prompts}
    assert "new_errata" in by_name
    arg_names = [a.name for a in (by_name["new_errata"].arguments or [])]
    assert arg_names == ["advisory", "builds", "package"]
    required = {a.name: a.required for a in by_name["new_errata"].arguments}
    assert required == {"advisory": True, "builds": True, "package": False}


def test_new_errata_prompt_rhsa_without_package():
    text = new_errata("RHSA-2026:13566", "54740 54757")
    assert "package=" not in text
    assert "RHSA-2026:13566" in text


@pytest.mark.asyncio
async def test_new_errata_prompt_renders_via_server():
    result = await mcp.get_prompt(
        "new_errata", {"advisory": "RHSA-2026:13566", "builds": "54740"}
    )
    assert len(result.messages) == 1
    assert "RHSA-2026:13566" in result.messages[0].content.text


# ── errata: automatic fields ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_preview_errata_dates_default_to_today(errata_client):
    import datetime as dt

    today = dt.date.today()
    errata_client.list_alma_errata_ids = AsyncMock(return_value=[])
    result = await preview_errata([60001], cves=["CVE-2026-31431"])
    assert f"Issued: {today}  Updated: {today}" in result
    assert f"ALSA-{today.year}:A001" in result
    errata_client.list_alma_errata_ids.assert_awaited_once_with(today.year)


@pytest.mark.asyncio
async def test_preview_errata_package_text_from_earlier_advisory(errata_client):
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], package="kernel",
        issued_date="2026-10-23",
    )
    # Same platform, exact package; the newer bug fix advisory (no fix list)
    # and kernel-rt are skipped.
    assert "Description: package text from ALSA-2026:8999 + CVE fix list" in result
    assert (
        "  The kernel packages contain the Linux kernel.\n\n"
        "  Security Fix(es):\n\n"
        "    * kernel: crypto: algif_aead" in result
    )
    assert "Real Time" not in result


@pytest.mark.asyncio
async def test_preview_errata_package_text_prefers_same_platform(errata_client):
    result = await preview_errata(
        [60004], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "package text from ALSA-2026:8998" in result
    assert "The AL9 kernel packages." in result


@pytest.mark.asyncio
async def test_preview_errata_package_text_any_platform_fallback(errata_client):
    # No earlier AlmaLinux-10 kernel advisory → the newest one anywhere.
    result = await preview_errata(
        [60003], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "package text from ALSA-2026:8999" in result


@pytest.mark.asyncio
async def test_preview_errata_package_text_other_module_stream(errata_client):
    result = await preview_errata(
        [60005], cves=["CVE-2026-19534"], package="nodejs",
        issued_date="2026-10-23",
    )
    # "nodejs" selects the nodejs:24 module; the title names the stream.
    assert "Module: nodejs:24" in result
    assert "Title: nodejs:24 security update" in result
    assert "package text from ALSA-2026:8997" in result
    assert "Node.js is a software development platform." in result


@pytest.mark.asyncio
async def test_preview_errata_no_earlier_advisory_note(errata_client):
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], package="kmod-foo",
        issued_date="2026-10-23",
    )
    assert (
        "NOTE: no earlier security advisory found for kmod-foo, so there is "
        "no package text — pass description=... to add it" in result
    )
    assert "Description:\n  Security Fix(es):" in result


@pytest.mark.asyncio
async def test_preview_errata_several_cves_one_advisory(errata_client):
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431", "CVE-2026-11111"], package="kernel",
        issued_date="2026-10-23",
    )
    assert "Errata preview: 1 advisory(ies)" in result
    # One fix per line, two-space indent, no blank line between them
    # (the preview indents the whole description by two more spaces).
    assert (
        "    * kernel: crypto: algif_aead - Revert to operating out-of-place "
        "(CVE-2026-31431)\n"
        "    * kernel: minor thing (CVE-2026-11111)\n\n"
        "  For more details" in result
    )
    assert "bugzilla 2460538" in result
    assert "bugzilla 2000001" in result


@pytest.mark.asyncio
async def test_preview_errata_notes_cve_not_tied_to_package(errata_client):
    result = await preview_errata(
        [60005], cves=["CVE-2026-19534", "CVE-2026-31431"], package="nodejs:24",
        issued_date="2026-10-23",
    )
    assert (
        "NOTE: Red Hat does not list nodejs:24 as affected by CVE-2026-31431"
        in result
    )
    assert "affected by CVE-2026-19534" not in result


def test_cve_from_rh_ignores_not_affected_states():
    info = commands_module._cve_from_rh({
        **RH_CVE_LOW,
        "package_state": [
            {"package_name": "kernel", "fix_state": "Not affected"},
            {"package_name": "kernel-rt", "fix_state": "Affected"},
        ],
    })
    assert info["packages"] == {"kernel-rt"}


@pytest.mark.asyncio
async def test_preview_errata_falls_back_to_vex(errata_client):
    """A CVE not in the per-CVE JSON yet (404) is read from its VEX document."""
    errata_client.get_rh_cve_vex = AsyncMock(return_value=RH_VEX_KERNEL)
    result = await preview_errata(
        [60001], issued_date="2026-11-18", cves=["CVE-2026-50001"]
    )
    assert not result.startswith("Error"), result
    errata_client.get_rh_cve.assert_awaited_once_with("CVE-2026-50001")
    errata_client.get_rh_cve_vex.assert_awaited_once_with("CVE-2026-50001")
    assert '"Critical: kernel security update"' in result
    assert "Source packages: kernel" in result
    # known_not_affected kmod-foo stays out.
    assert "Left out (not affected): kmod-foo" in result
    assert "CVE-2026-50001  Critical  CVSS:3.1/AV:N/AC:H" in result
    assert "CWE-787" in result
    assert "public 2026-11-18T15:23:29Z" in result
    assert "bugzilla 2575895" in result
    assert "* kernel: heap overflow in foo (CVE-2026-50001)" in result


@pytest.mark.asyncio
async def test_preview_errata_cve_unknown_to_red_hat(errata_client):
    result = await preview_errata(
        [60001], issued_date="2026-11-18", cves=["CVE-2026-50001"]
    )
    assert result.startswith("Error")
    assert "VEX" in result and "CVE-2026-50001" in result
    errata_client.get_build.assert_not_called()


@pytest.mark.asyncio
async def test_preview_errata_no_vex_fallback_on_server_error(errata_client):
    """Only a 404 means "not published yet"; other errors are reported."""
    errata_client.get_rh_cve = AsyncMock(side_effect=_http_status_error(503))
    result = await preview_errata(
        [60001], issued_date="2026-11-18", cves=["CVE-2026-31431"]
    )
    assert result.startswith("Error")
    errata_client.get_rh_cve_vex.assert_not_called()


def test_cve_from_vex():
    info = commands_module._cve_from_vex(RH_VEX_KERNEL)
    assert info == {
        "id": "CVE-2026-50001",
        "impact": "Critical",
        "public": "2026-11-18T15:23:29Z",
        "cvss3": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H",
        "cwe": "CWE-787",
        "summary": "kernel: heap overflow in foo",
        "bugzilla_id": "2575895",
        "bugzilla_url": "https://bugzilla.redhat.com/show_bug.cgi?id=2575895",
        "packages": {"kernel", "nodejs"},
        "modules": {"nodejs:24"},
    }


def test_cve_from_vex_without_bugzilla_or_threats():
    """No bugzilla yet; severity then comes from the document's aggregate."""
    vuln = {
        k: v for k, v in RH_VEX_KERNEL["vulnerabilities"][0].items()
        if k not in ("ids", "threats")
    }
    info = commands_module._cve_from_vex({**RH_VEX_KERNEL, "vulnerabilities": [vuln]})
    assert info["impact"] == "Critical"
    assert info["bugzilla_id"] is None and info["bugzilla_url"] is None


def test_title_subjects():
    subjects = commands_module._title_subjects
    assert subjects("Important: kernel security update") == ["kernel"]
    assert subjects(
        "Important: nodejs:24 security, bug fix, and enhancement update"
    ) == ["nodejs:24"]
    assert subjects("Moderate: python3.11 and python3.12 security update") == [
        "python3.11", "python3.12",
    ]
    assert subjects("Low: a, b, and c bug fix update") == ["a", "b", "c"]


def test_description_intro():
    intro = commands_module._description_intro
    assert intro(
        "The kernel packages contain the Linux kernel.  \n\n"
        "Security Fix(es):\n\n* x"
    ) == "The kernel packages contain the Linux kernel."
    assert intro("For detailed information see the Release Notes.") is None
    assert intro("Security Fix(es):\n\n* x") is None
    assert intro(None) is None


# ── errata: duplicate check ───────────────────────────────────────────

def _existing(errata_id, platform_id, title, cves, source="kernel", module=""):
    return {
        "id": errata_id, "platform_id": platform_id, "original_title": title,
        "title": None, "module": module,
        "references": [
            {"ref_type": "ErrataReferenceType.cve", "ref_id": c} for c in cves
        ],
        "packages": [{"name": source, "source_srpm": source}],
    }


@pytest.mark.asyncio
async def test_preview_errata_flags_duplicate(errata_client):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:16195", 1, "Important: kernel security update",
        ["cve-2026-31431"],  # stored lower-case — still the same CVE
    ))
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "!! DUPLICATE: 1 advisory(ies) here would repeat existing ones" in result
    assert (
        '  !! DUPLICATE: ALSA-2026:16195 "Important: kernel security update" '
        "already covers CVE-2026-31431 for kernel on AlmaLinux-8" in result
    )
    errata_client.query_errata.assert_any_await(
        cve_id="CVE-2026-31431", platform_id=1, page=1
    )


@pytest.mark.asyncio
async def test_preview_errata_same_cve_other_package_is_a_note(errata_client):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:16196", 1, "Important: kernel-rt security update",
        ["CVE-2026-31431"], source="kernel-rt",
    ))
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "DUPLICATE" not in result
    assert (
        '  NOTE: CVE-2026-31431 also in ALSA-2026:16196 "Important: kernel-rt '
        'security update" (another package on AlmaLinux-8)' in result
    )


@pytest.mark.asyncio
async def test_preview_errata_other_module_stream_is_not_duplicate(errata_client):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:87080", 1, "Important: nodejs:22 security update",
        ["CVE-2026-19534"], source="nodejs", module="nodejs:22",
    ))
    result = await preview_errata(
        [60005], cves=["CVE-2026-19534"], issued_date="2026-10-23"
    )
    assert "DUPLICATE" not in result
    assert "also in ALSA-2026:87080" in result


@pytest.mark.asyncio
async def test_preview_errata_same_module_stream_is_duplicate(errata_client):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:87081", 1, "Important: nodejs:24 security update",
        ["CVE-2026-19534"], source="nodejs", module="nodejs:24",
    ))
    result = await preview_errata(
        [60005], cves=["CVE-2026-19534"], issued_date="2026-10-23"
    )
    assert (
        '  !! DUPLICATE: ALSA-2026:87081 "Important: nodejs:24 security '
        'update" already covers CVE-2026-19534 for nodejs:24 on AlmaLinux-8'
        in result
    )


@pytest.mark.asyncio
async def test_preview_errata_base_package_vs_module_streams(errata_client):
    # The nginx case: the non-modular package and its module streams carry
    # the same CVEs and source RPM, yet none covers another.
    errata_client.existing_advisories.extend([
        _existing(f"ALSA-2026:A02{n}", 1,
                  f"Critical: kernel:{s} security update", ["CVE-2026-31431"],
                  module=f"kernel:{s}")
        for n, s in ((1, "1.22"), (2, "1.24"), (3, "1.26"))
    ])
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "DUPLICATE" not in result
    for n in (1, 2, 3):
        assert f"also in ALSA-2026:A02{n}" in result
    # ... while a non-modular advisory of the package is still a duplicate.
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:A025", 1, "Critical: kernel security update",
        ["CVE-2026-31431"],
    ))
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "!! DUPLICATE: 1 advisory(ies)" in result
    assert "  !! DUPLICATE: ALSA-2026:A025 " in result
    assert "DUPLICATE: ALSA-2026:A021" not in result


@pytest.mark.asyncio
async def test_preview_errata_module_vs_base_package_is_not_duplicate(
    errata_client,
):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:87082", 1, "Important: nodejs security update",
        ["CVE-2026-19534"], source="nodejs",
    ))
    result = await preview_errata(
        [60005], cves=["CVE-2026-19534"], issued_date="2026-10-23"
    )
    assert "DUPLICATE" not in result
    assert "also in ALSA-2026:87082" in result


def test_same_package_module_stream():
    same = commands_module._same_package
    rec = lambda module, src="nginx": {  # noqa: E731
        "module": module, "title": None,
        "original_title": f"Critical: {module or src} security update",
        "packages": [{"source_srpm": src}],
    }
    assert same(rec(""), "nginx", None)
    assert not same(rec("nginx:1.22"), "nginx", None)
    assert not same(rec(""), "nginx", "nginx:1.22")
    assert not same(rec("nginx:1.24"), "nginx", "nginx:1.22")
    assert same(rec("nginx:1.22"), "nginx", "nginx:1.22")
    assert not same(rec("", src="nginx-mod"), "nginx", None)


@pytest.mark.asyncio
async def test_preview_errata_duplicate_ignores_cve_substring_and_platform(
    errata_client,
):
    errata_client.existing_advisories.extend([
        # CVE-2026-314310 contains CVE-2026-31431 but is another CVE.
        _existing("ALSA-2026:1", 1, "Important: kernel security update",
                  ["CVE-2026-314310"]),
        # Same CVE and package, but AlmaLinux-9.
        _existing("ALSA-2026:2", 9, "Important: kernel security update",
                  ["CVE-2026-31431"]),
    ])
    result = await preview_errata(
        [60001], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert "DUPLICATE" not in result
    assert "ALSA-2026:1 " not in result
    assert "ALSA-2026:2 " not in result


@pytest.mark.asyncio
async def test_create_errata_refuses_duplicate(errata_client):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:16195", 1, "Important: kernel security update",
        ["CVE-2026-31431"],
    ))
    result = await create_errata(
        [60001, 60002], cves=["CVE-2026-31431"], issued_date="2026-10-23"
    )
    assert result.startswith(
        "Error: nothing was created — these advisories would duplicate"
    )
    assert "ALSA-2026:A011 (AlmaLinux-8, build #60001):" in result
    assert "ALSA-2026:16195" in result
    assert "force=True" in result
    # The failed build task of 60002 is reported in the error as well.
    assert "! ALSA-2026:A012: FAILED: build #60002 kernel aarch64" in result
    errata_client.create_errata.assert_not_called()


@pytest.mark.asyncio
async def test_create_errata_force_creates_duplicate(errata_client):
    errata_client.existing_advisories.append(_existing(
        "ALSA-2026:16195", 1, "Important: kernel security update",
        ["CVE-2026-31431"],
    ))
    result = await create_errata(
        [60001], cves=["CVE-2026-31431"], issued_date="2026-10-23", force=True
    )
    assert result.startswith("Created 1 advisory")
    assert (
        "!! created despite (force=True): DUPLICATE: ALSA-2026:16195" in result
    )
    errata_client.create_errata.assert_awaited_once()


def test_normalize_fix_lists():
    norm = commands_module._normalize_fix_lists
    assert norm(
        "Intro.\n\nSecurity Fix(es):\n\n* a (CVE-1)\n\n* b (CVE-2)\n\n"
        "For more details."
    ) == (
        "Intro.\n\nSecurity Fix(es):\n\n  * a (CVE-1)\n  * b (CVE-2)\n\n"
        "For more details."
    )
    # Two lists stay separate paragraphs; already-indented items are kept.
    assert norm(
        "Security Fix(es):\n\n  * a\n\nBug Fix(es):\n\n* b\n\n* c"
    ) == "Security Fix(es):\n\n  * a\n\nBug Fix(es):\n\n  * b\n  * c"


@pytest.mark.asyncio
async def test_preview_errata_rhsa_details_one_fix_per_line(errata_client):
    csaf = {**RH_CSAF_KERNEL, "document": {**RH_CSAF_KERNEL["document"]}}
    csaf["document"]["notes"] = [{
        "category": "general",
        "text": "The kernel packages.\n\nSecurity Fix(es):\n\n"
                "* kernel: a (CVE-2026-31402)\n\n* kernel: b (CVE-2026-23270)"
                "\n\nFor more details.",
    }]
    errata_client.get_rh_advisory = AsyncMock(return_value=csaf)
    await create_errata([60001], rhsa="RHSA-2026:13566", issued_date="2026-10-23")
    [payload] = _posted(errata_client)
    assert payload["description"] == (
        "The kernel packages.\n\nSecurity Fix(es):\n\n"
        "  * kernel: a (CVE-2026-31402)\n  * kernel: b (CVE-2026-23270)\n\n"
        "For more details."
    )



# ── create_module_build ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_module_build_tool(mock_client):
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-DBI", branch="c8-stream-1.641",
        dependency_streams=["perl:5.26"],
    )
    assert "Module build created successfully" in result
    assert "build.almalinux.org/build/100700" in result
    assert "Module: perl-DBI:1.641 (platform version 8.10)" in result
    assert "Buildrequires: perl:5.26" in result
    assert "perl-DBI:1.641, perl-DBI-devel:1.641, perl:5.26" in result
    assert "Components (1/2 to build)" in result
    assert ("perl-DBI c8-stream-1.641  [build] ALBS preview: no released build "
            "of this ref") in result
    assert ("perl-Foo c8-stream-1.641  [skip] ALBS preview: already built, "
            "reuses 2 released package(s)") in result
    kw = mock_client.create_module_build.call_args[1]
    assert kw["module_url"] == "https://git.almalinux.org/modules/perl-DBI.git"
    assert kw["branch"] == "c8-stream-1.641"
    assert kw["platform"] == "AlmaLinux-8"
    assert kw["dependency_streams"] == ["perl:5.26"]
    assert kw["definitions"] is None


@pytest.mark.asyncio
async def test_create_module_build_tool_full_url_and_skip_tests(mock_client):
    url = "https://git.almalinux.org/modules/nodejs.git"
    result = await create_module_build(
        platform="AlmaLinux-8", module=url, branch="c8-stream-20",
        skip_tests=True, excludes="foo bar",
    )
    assert "Tests disabled" in result
    kw = mock_client.create_module_build.call_args[1]
    assert kw["module_url"] == url
    assert kw["definitions"] == {"__spec_check_template": "exit 0;"}
    assert kw["excludes"] == ["foo", "bar"]


@pytest.mark.asyncio
async def test_create_module_build_tool_component_refs(mock_client):
    await create_module_build(
        platform="AlmaLinux-8", module="php", branch="c8-stream-7.4",
        component_refs=["php=a8-stream-7.4", " php-pecl-apcu = a8-stream-7.4 "],
    )
    assert mock_client.create_module_build.call_args[1]["component_refs"] == {
        "php": "a8-stream-7.4", "php-pecl-apcu": "a8-stream-7.4",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["php", "php=", "=a8-stream-7.4"])
async def test_create_module_build_tool_malformed_component_ref(mock_client, bad):
    result = await create_module_build(
        platform="AlmaLinux-8", module="php", branch="c8-stream-7.4", component_refs=[bad],
    )
    assert result.startswith("Error:") and "name=ref" in result
    mock_client.create_module_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_module_build_tool_validation_error(mock_client):
    mock_client.create_module_build = AsyncMock(side_effect=ValueError(
        "Module perl-DBI:1.641 depends on ['perl'] without a stream"
    ))
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-DBI", branch="c8-stream-1.641",
    )
    assert result.startswith("Error:")
    assert "without a stream" in result


@pytest.mark.asyncio
async def test_create_module_build_tool_auth_error(mock_client):
    mock_client.create_module_build = AsyncMock(side_effect=PermissionError("no jwt"))
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-DBI", branch="c8-stream-1.641",
        dependency_streams=["perl:5.26"],
    )
    assert "Auth error" in result


@pytest.mark.asyncio
async def test_create_module_build_tool_registered():
    tools = {t.name: t for t in await mcp.list_tools()}
    assert "create_module_build" in tools
    props = tools["create_module_build"].input_schema["properties"]
    assert "dependency_streams" in props
    assert {"only_components", "skip_components", "dry_run"} <= set(props)


@pytest.mark.asyncio
async def test_create_module_build_tool_passes_component_choice(mock_client):
    await create_module_build(
        platform="AlmaLinux-8", module="perl-libwww-perl", branch="c8-stream-6.34",
        dependency_streams=["perl:5.26"], only_components=[" perl-HTTP-Date ", ""],
    )
    kw = mock_client.create_module_build.call_args[1]
    assert kw["only_components"] == ["perl-HTTP-Date"]
    assert kw["skip_components"] is None
    await create_module_build(
        platform="AlmaLinux-8", module="perl-libwww-perl", branch="c8-stream-6.34",
        dependency_streams=["perl:5.26"], skip_components=["perl-Test-Pod"],
    )
    kw = mock_client.create_module_build.call_args[1]
    assert kw["skip_components"] == ["perl-Test-Pod"]
    assert kw["only_components"] is None


@pytest.mark.asyncio
async def test_create_module_build_tool_dry_run_creates_nothing(mock_client):
    _, task, plan = mock_client.create_module_build.return_value
    mock_client.plan_module_build = AsyncMock(return_value=(
        {"platforms": [{"name": "AlmaLinux-8", "arch_list": ["x86_64", "i686"]}],
         "tasks": [task]},
        plan,
    ))
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-DBI", branch="c8-stream-1.641",
        dependency_streams=["perl:5.26"], dry_run=True,
    )
    mock_client.create_module_build.assert_not_called()
    kw = mock_client.plan_module_build.call_args[1]
    assert kw["module_url"] == "https://git.almalinux.org/modules/perl-DBI.git"
    assert kw["dependency_streams"] == ["perl:5.26"]
    assert result.startswith("Module build plan (dry run) — NOTHING was created.")
    assert "Platform: AlmaLinux-8 (x86_64, i686)" in result
    assert "Build ID" not in result
    assert "Components (1/2 to build)" in result
    assert "perl-Foo c8-stream-1.641  [skip] ALBS preview: already built" in result
    assert result.endswith("To create it, repeat the same request without dry run.")


@pytest.mark.asyncio
async def test_create_module_build_tool_dry_run_error(mock_client):
    mock_client.plan_module_build = AsyncMock(side_effect=ValueError(
        "Not a component of perl-libwww-perl:6.34: perl-HTTP-Dates."
    ))
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-libwww-perl", branch="c8-stream-6.34",
        only_components=["perl-HTTP-Dates"], dry_run=True,
    )
    assert result == "Error: Not a component of perl-libwww-perl:6.34: perl-HTTP-Dates."


def _lwp_albs_client(tmp_path, monkeypatch, build_id=None):
    """A real ALBSClient answering the perl-libwww-perl:6.34 preview."""
    from albs_mcp.client import ALBSClient
    from tests.test_client_unit import AL8_PLATFORM, LWP_PREVIEW, _mock_response

    monkeypatch.setenv("ALBS_LOG_DIR", str(tmp_path))
    client = ALBSClient(jwt_token="t")
    client._platforms_cache = {"AlmaLinux-8": AL8_PLATFORM["arch_list"]}
    client.get_platforms = AsyncMock(return_value=[AL8_PLATFORM])
    answers = [_mock_response(LWP_PREVIEW)]
    if build_id:
        answers.append(_mock_response({"id": build_id, "created_at": "2026-12-18T00:00:00"}))
    client._http.post = AsyncMock(side_effect=answers)
    commands_module._client = client
    return client


@pytest.mark.asyncio
async def test_create_module_build_perl_libwww_perl_dry_run(tmp_path, monkeypatch):
    """The 2026-12-18 rebuild: the preview alone would build 5 filtered components too."""
    client = _lwp_albs_client(tmp_path, monkeypatch)
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-libwww-perl", branch="c8-stream-6.34",
        dependency_streams=["perl:5.26", "perl-IO-Socket-SSL:2.066"], dry_run=True,
    )
    assert client._http.post.await_count == 1
    assert "Components (6/8 to build)" in result
    assert ("perl-Test-Pod c8-stream-6.34  [build] ALBS preview: rpm is in the "
            "modulemd filter, never released, so ALBS always rebuilds it") in result
    assert "perl-HTTP-Date c8-stream-6.34  [build] ALBS preview: no released build" in result


@pytest.mark.asyncio
async def test_create_module_build_perl_libwww_perl_only_changed_component(tmp_path, monkeypatch):
    client = _lwp_albs_client(tmp_path, monkeypatch, build_id=116579)
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-libwww-perl", branch="c8-stream-6.34",
        dependency_streams=["perl:5.26", "perl-IO-Socket-SSL:2.066"],
        only_components=["perl-HTTP-Date"],
    )
    assert "Build ID: 116579" in result
    assert "Components (1/8 to build)" in result
    assert "perl-HTTP-Date c8-stream-6.34  [build] user: only_components" in result
    assert ("perl-HTTP-Daemon c8-stream-6.34  [skip] user: not in only_components; "
            "ALBS would build it — the module gets no rpms of it (filtered, never shipped)") in result
    assert ("perl-Data-Dump c8-stream-6.34  [skip] user: not in only_components; "
            "reuses 2 released package(s)") in result
    refs = client._http.post.call_args_list[1][1]["json"]["tasks"][0]["refs"]
    assert [r["url"].rsplit("/", 1)[1] for r in refs if r["enabled"]] == ["perl-HTTP-Date.git"]


@pytest.mark.asyncio
async def test_create_module_build_perl_libwww_perl_unknown_component(tmp_path, monkeypatch):
    client = _lwp_albs_client(tmp_path, monkeypatch, build_id=1)
    result = await create_module_build(
        platform="AlmaLinux-8", module="perl-libwww-perl", branch="c8-stream-6.34",
        dependency_streams=["perl:5.26", "perl-IO-Socket-SSL:2.066"],
        skip_components=["perl-Test-Pods"],
    )
    assert result.startswith("Error: Not a component of perl-libwww-perl:6.34: perl-Test-Pods.")
    assert client._http.post.await_count == 1  # no build posted


# ── create_build: per-package git refs ────────────────────────────────

def _resolving(client, refs: dict[str, tuple[str, int]] | None = None):
    """resolve_package_refs answering *refs*, or every ref as a branch."""
    async def resolve(raw):
        return refs if refs is not None else {k: (v, 1) for k, v in raw.items()}
    client.resolve_package_refs = AsyncMock(side_effect=resolve)
    return client


@pytest.mark.asyncio
async def test_create_build_package_refs_mixed_a8_c8(mock_client):
    _resolving(mock_client)
    result = await create_build(
        packages=["httpd", "mod_http2", "apr"], platform="AlmaLinux-8",
        branch="a8", package_refs=["httpd=c8", "apr = c8"],
    )
    assert "Build created successfully" in result
    mock_client.resolve_package_refs.assert_awaited_once_with(
        {"httpd": "c8", "apr": "c8"}
    )
    kw = mock_client.create_build.call_args[1]
    assert kw["branch"] == "a8"
    assert kw["package_refs"] == {"httpd": ("c8", 1), "apr": ("c8", 1)}
    assert (
        "Per-package git refs: httpd → c8 (branch), apr → c8 (branch); "
        "other packages: branch a8" in result
    )


@pytest.mark.asyncio
async def test_create_build_package_refs_tag_noted(mock_client):
    tag = "imports/c8/httpd-2.4.37-65.el8"
    _resolving(mock_client, {"httpd": (tag, 2)})
    result = await create_build(
        packages=["httpd", "mod_http2"], platform="AlmaLinux-8",
        branch="a8", package_refs=[f"httpd={tag}"],
    )
    assert f"httpd → {tag} (tag)" in result
    assert mock_client.create_build.call_args[1]["package_refs"] == {"httpd": (tag, 2)}


@pytest.mark.asyncio
async def test_create_build_without_package_refs_unchanged(mock_client):
    """Backward compatible: no package_refs — no lookup, none passed on."""
    mock_client.resolve_package_refs = AsyncMock()
    result = await create_build(packages=["bash"], platform="AlmaLinux-9", branch="c9s")
    assert "Build created successfully" in result
    assert "Per-package" not in result
    mock_client.resolve_package_refs.assert_not_called()
    kw = mock_client.create_build.call_args[1]
    assert kw["package_refs"] is None
    assert kw["branch"] == "c9s"


@pytest.mark.asyncio
async def test_create_build_package_refs_all_packages_no_branch(mock_client):
    _resolving(mock_client)
    result = await create_build(
        packages=["httpd", "mod_http2"], platform="AlmaLinux-8",
        package_refs=["httpd=c8", "mod_http2=a8"],
    )
    assert "Build created successfully" in result
    assert "other packages" not in result
    kw = mock_client.create_build.call_args[1]
    assert kw["branch"] is None
    assert kw["package_refs"] == {"httpd": ("c8", 1), "mod_http2": ("a8", 1)}


@pytest.mark.asyncio
async def test_create_build_package_refs_partial_no_branch(mock_client):
    _resolving(mock_client)
    result = await create_build(
        packages=["httpd", "mod_http2"], platform="AlmaLinux-8",
        package_refs=["httpd=c8"],
    )
    assert result.startswith("Error")
    assert "No git ref for: mod_http2" in result
    mock_client.resolve_package_refs.assert_not_called()
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_no_branch_no_refs_fails_before_any_call(mock_client):
    result = await create_build(packages=["bash"], platform="AlmaLinux-9")
    assert result == "Error: At least one of branch, from_tag, or from_srpm must be set"
    mock_client.get_build_configs.assert_not_called()
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_package_refs_unknown_package(mock_client):
    _resolving(mock_client)
    result = await create_build(
        packages=["httpd"], platform="AlmaLinux-8", branch="a8",
        package_refs=["nginx=c8"],
    )
    assert result.startswith("Error")
    assert "not in this build: nginx. Packages: httpd" in result
    mock_client.resolve_package_refs.assert_not_called()
    mock_client.create_build.assert_not_called()


@pytest.mark.parametrize("spec", ["httpd", "httpd=", "=c8", " = "])
@pytest.mark.asyncio
async def test_create_build_package_refs_malformed(mock_client, spec):
    _resolving(mock_client)
    result = await create_build(
        packages=["httpd"], platform="AlmaLinux-8", branch="a8",
        package_refs=[spec],
    )
    assert result.startswith("Error: Package ref")
    assert "'package=ref' form" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_package_refs_conflicting(mock_client):
    _resolving(mock_client)
    result = await create_build(
        packages=["httpd"], platform="AlmaLinux-8", branch="a8",
        package_refs=["httpd=c8", "httpd=a8"],
    )
    assert "Two refs given for package 'httpd': c8 and a8" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_package_refs_not_with_srpm(mock_client):
    _resolving(mock_client)
    srpm = "https://example.com/httpd-2.4.37-65.el8.src.rpm"
    result = await create_build(
        packages=[srpm], platform="AlmaLinux-8", from_srpm=True,
        package_refs=[f"{srpm}=c8"],
    )
    assert "cannot be used with from_srpm" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_package_refs_missing_in_git(mock_client):
    mock_client.resolve_package_refs = AsyncMock(side_effect=ValueError(
        "Git ref does not exist on git.almalinux.org (no such branch or tag): "
        "https://git.almalinux.org/rpms/httpd.git c8-typo."
    ))
    result = await create_build(
        packages=["httpd"], platform="AlmaLinux-8", branch="a8",
        package_refs=["httpd=c8-typo"],
    )
    assert result.startswith("Error: Git ref does not exist")
    assert "httpd.git c8-typo" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_package_refs_lookup_network_error(mock_client):
    mock_client.resolve_package_refs = AsyncMock(
        side_effect=httpx.ConnectError("boom")
    )
    result = await create_build(
        packages=["httpd"], platform="AlmaLinux-8", branch="a8",
        package_refs=["httpd=c8"],
    )
    assert result == (
        "Error: could not reach ALBS during checking package git refs (network error)."
    )
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_create_build_package_refs_git_url_by_repo_name(mock_client):
    _resolving(mock_client)
    url = "https://github.com/u/leapp-data.git"
    await create_build(
        git_urls=[url], packages=["bash"], platform="AlmaLinux-10",
        branch="a10s", package_refs=["leapp-data=devel"],
    )
    mock_client.resolve_package_refs.assert_awaited_once_with({url: "devel"})
    assert mock_client.create_build.call_args[1]["package_refs"] == {url: ("devel", 1)}


@pytest.mark.asyncio
async def test_create_build_package_refs_ambiguous_repo_name(mock_client):
    _resolving(mock_client)
    result = await create_build(
        git_urls=["https://github.com/a/tool.git", "https://github.com/b/tool.git"],
        platform="AlmaLinux-10", branch="main", package_refs=["tool=dev"],
    )
    assert "matches several git_urls" in result
    mock_client.create_build.assert_not_called()


@pytest.mark.asyncio
async def test_build_configs_matched_by_package_ref(bc_client):
    """build_configs see each package's own branch; refs follow its build."""
    _resolving(bc_client)
    result = await create_build(
        packages=["bash", "kernel"], platform="AlmaLinux-9", branch="c9s",
        package_refs=["kernel=a9"],
    )
    assert bc_client.create_build.await_count == 2
    first, second = (c[1] for c in bc_client.create_build.call_args_list)
    assert first["packages"] == [{"bash": "None"}]
    assert first["package_refs"] is None
    assert first["secureboot"] is False
    assert second["packages"] == [{"kernel": "None"}]
    assert second["package_refs"] == {"kernel": ("a9", 1)}
    assert second["secureboot"] is True
    assert "build_configs: kernel (branch a9, pattern 'a*'): secure_boot" in result


@pytest.mark.asyncio
async def test_build_configs_matched_by_package_tag_ref(bc_client):
    tag = "imports/c8/sssd-2.9.4-5.el8"
    _resolving(bc_client, {"sssd": (tag, 2)})
    result = await create_build(
        packages=["sssd", "bash"], platform="AlmaLinux-8", branch="a8-beta",
        package_refs=[f"sssd={tag}"],
    )
    kw = bc_client.create_build.call_args[1]
    assert kw["task_mock_options"] == {"sssd": {"module_enable": ["idm:DL1"]}}
    assert "build_configs: sssd (branch c8, pattern 'c8')" in result


@pytest.mark.asyncio
async def test_create_build_tool_schema_has_package_refs():
    tools = {t.name: t for t in await mcp.list_tools()}
    props = tools["create_build"].input_schema["properties"]
    assert "package_refs" in props
    assert "mod_http2=c8" in tools["create_build"].description
