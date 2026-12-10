"""Tests for the developer helper tools under tools/ (validate, translations check, attachment fetch)."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


# Intent: import a tools/*.py script as a module without making tools a package.
# Why: the tools are standalone scripts that tests exercise through their pure helper functions.
def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"dev_tool_{name}", ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


# Intent: a fixable repair with both a description and a fix_flow is flagged, as hassfest does.
# Why: v1.10.5 shipped such a translation and only CI hassfest caught it.
def test_translation_check_flags_description_with_fix_flow() -> None:
    tool = load_tool("check_translations")
    data = {"issues": {"x": {"title": "t", "description": "d", "fix_flow": {"step": {}}}}}

    problems = tool.issue_problems(data)

    assert len(problems) == 1 and "fixable" in problems[0]


# Intent: a fix_flow-only issue and a description-only issue are both accepted; a bare title is not.
# Why: either form is valid for hassfest, but one of them is required.
def test_translation_check_accepts_either_form_and_requires_one() -> None:
    tool = load_tool("check_translations")

    assert (
        tool.issue_problems({"issues": {"a": {"title": "t", "fix_flow": {}}, "b": {"title": "t", "description": "d"}}})
        == []
    )
    assert tool.issue_problems({"issues": {"c": {"title": "t"}}}) != []


# Intent: the shipped translation files satisfy the rules.
# Why: CI should fail before hassfest does.
def test_shipped_translations_pass_the_hassfest_rules() -> None:
    tool = load_tool("check_translations")

    for path in tool.translation_files():
        assert tool.issue_problems(json.loads(path.read_text(encoding="utf-8"))) == [], path.name


# Intent: the baseline matcher separates known environment failures from new ones by prefix.
# Why: only new failures should fail a local validation run on Windows.
def test_validate_classifies_known_and_new_failures() -> None:
    tool = load_tool("validate")
    baseline = ["tests/test_search_upstream.py::", "tests/test_x.py::test_known"]
    failures = ["tests/test_search_upstream.py::test_a", "tests/test_x.py::test_known[1]", "tests/test_y.py::test_new"]

    known, new = tool.classify_failures(failures, baseline)

    assert known == failures[:2]
    assert new == ["tests/test_y.py::test_new"]


# Intent: failing node ids are read from pytest's short summary.
# Why: the baseline comparison needs ids, not the raw log.
def test_validate_parses_pytest_failures() -> None:
    tool = load_tool("validate")
    output = "FAILED tests/a.py::test_one - boom\nERROR tests/b.py::test_two\n1 failed"

    assert tool.parse_failures(output) == ["tests/a.py::test_one", "tests/b.py::test_two"]


# Intent: the baseline file lists reasons and prefixes only, with comments and blanks ignored.
# Why: the file is documentation as well as data.
def test_validate_baseline_file_is_loadable() -> None:
    tool = load_tool("validate")

    baseline = tool.load_baseline()

    assert isinstance(baseline, list)
    assert all(not item.startswith("#") for item in baseline)


# Intent: check project YAML while excluding research and environment trees.
# Why: CI checks source and fixtures, but ignored local captures must not dominate validation.
def test_yaml_check_covers_project_files_and_skips_scratch(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    tool = load_tool("check_yaml")
    (tmp_path / "tests").mkdir()
    (tmp_path / ".research-scratch").mkdir()
    (tmp_path / ".venv").mkdir()
    (tmp_path / "tests" / "fixture.yaml").write_text("value: [", encoding="utf-8")
    (tmp_path / ".research-scratch" / "capture.yaml").write_text("value: [", encoding="utf-8")
    (tmp_path / ".venv" / "environment.yml").write_text("value: [", encoding="utf-8")

    assert tool.main(tmp_path) == 1
    output = capsys.readouterr().out
    assert "fixture.yaml" in output
    assert "capture.yaml" not in output
    assert "environment.yml" not in output
    (tmp_path / "tests" / "fixture.yaml").write_text("value: valid", encoding="utf-8")
    assert tool.main(tmp_path) == 0


# Intent: surface failures to read or enumerate YAML files to validation.
# Why: an incomplete scan must not look like a successful CI check.
@pytest.mark.parametrize("failure", ["read", "walk"])
def test_yaml_check_reports_io_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, failure: str
) -> None:
    tool = load_tool("check_yaml")
    (tmp_path / "fixture.yaml").write_text("ok: true", encoding="utf-8")
    if failure == "read":
        # Intent: simulate a file the YAML checker cannot read.
        # Why: a failed read must fail validation.
        def fail_read(*args, **kwargs):
            raise PermissionError("test read denied")

        monkeypatch.setattr(tool.Path, "read_text", fail_read)
    else:
        # Intent: simulate a directory the YAML checker cannot enumerate.
        # Why: an incomplete traversal must fail validation.
        def fail_walk(*args, **kwargs):
            raise PermissionError("test walk denied")

        monkeypatch.setattr(tool.os, "walk", fail_walk)

    assert tool.main(tmp_path) == 1
    assert "denied" in capsys.readouterr().out


# Intent: use the portable safe YAML loader if the C extension is unavailable.
# Why: local validation must continue to detect invalid YAML without a binary PyYAML wheel.
def test_yaml_check_falls_back_to_safe_loader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = load_tool("check_yaml")
    monkeypatch.delattr(tool.yaml, "CSafeLoader", raising=False)
    (tmp_path / "bad.yaml").write_text("broken: [", encoding="utf-8")
    assert tool.main(tmp_path) == 1


# Intent: run one YAML check implementation from local validation and the CI workflow.
# Why: their syntax checks must not silently drift apart.
def test_yaml_check_is_shared_by_validate_and_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = load_tool("validate")
    commands: list[list[str]] = []
    monkeypatch.setattr(tool, "run_step", lambda name, command, results: commands.append(command))
    tool.check_yaml("python", {})
    assert commands == [["python", "tools/check_yaml.py"]]
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert "python tools/check_yaml.py" in workflow


# Intent: attachment URLs are found in text, de-duplicated, and CRLF-insensitive digests match.
# Why: downloads must not duplicate fixtures that only differ by line endings.
def test_fetch_attachments_helpers() -> None:
    tool = load_tool("fetch_attachments")
    text = "[a](https://github.com/user-attachments/files/123/dump_1.yaml) https://github.com/user-attachments/files/123/dump_1.yaml"

    assert tool.extract_attachment_urls(text) == ["https://github.com/user-attachments/files/123/dump_1.yaml"]
    assert tool.normalized_digest(b"a\r\nb\r\n") == tool.normalized_digest(b"a\nb\n")
    assert tool.inside_fixtures(tool.FIXTURES / "x.yaml") is True
    assert tool.inside_fixtures(ROOT / "docs") is False


# Intent: attachments with the same basename remain separate across repeated downloads.
# Why: discussion #31 has different captures named discovery_dump.txt that otherwise overwrite each other.
def test_fetch_attachments_preserves_same_named_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = load_tool("fetch_attachments")
    urls = [
        "https://github.com/user-attachments/files/123/discovery_dump.txt",
        "https://github.com/user-attachments/files/456/discovery_dump.txt",
    ]
    contents = {urls[0]: b"first capture", urls[1]: b"second capture"}
    monkeypatch.setattr(sys, "argv", ["fetch_attachments.py", "31", "--discussion", "--out", str(tmp_path)])
    monkeypatch.setattr(tool, "collect_text", lambda *_args: " ".join(urls))
    monkeypatch.setattr(tool, "fixture_digests", lambda: {})
    monkeypatch.setattr(tool.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(contents[url]))

    for _ in range(2):
        assert tool.main() == 0
        assert (tmp_path / "123_discovery_dump.txt").read_bytes() == b"first capture"
        assert (tmp_path / "456_discovery_dump.txt").read_bytes() == b"second capture"
        assert len(list(tmp_path.iterdir())) == 2


# Intent: an accepted SSH host key is written to the user's known_hosts so the next deploy verifies it.
# Why: AutoAddPolicy alone keeps the key in memory only, so each run asked for trust again (deploy of 1.11.1).
def test_deploy_persists_accepted_host_key_to_known_hosts(tmp_path: Path, monkeypatch) -> None:
    tool = load_tool("deploy_ha")
    monkeypatch.setattr(tool.Path, "home", classmethod(lambda cls: tmp_path))
    saved: list[str] = []

    class FakeClient:
        def save_host_keys(self, path: str) -> None:
            saved.append(path)

    written = tool.persist_accepted_host_key(FakeClient())

    assert written == tmp_path / ".ssh" / "known_hosts"
    assert saved == [str(tmp_path / ".ssh" / "known_hosts")]
    assert written.parent.is_dir()


# Intent: the release gate passes only when hassfest and HACS finished green, fails on red, waits on missing.
# Why: 1.10.5 published a release before hassfest finished; the gate must make that impossible.
def test_release_gate_states_and_timeout() -> None:
    gate = load_tool("release_gate")
    ok = {"status": "completed", "conclusion": "success"}
    red = {"status": "completed", "conclusion": "failure"}
    running = {"status": "in_progress", "conclusion": None}

    assert gate.evaluate([{"name": "validate", **ok}, {"name": "validate-hacs", **ok}])[0] == "pass"
    assert gate.evaluate([{"name": "validate", **red}, {"name": "validate-hacs", **ok}])[0] == "fail"
    assert gate.evaluate([{"name": "validate", **running}, {"name": "validate-hacs", **ok}])[0] == "pending"
    assert gate.evaluate([{"name": "validate", **ok}])[0] == "pending"

    now = [0.0]
    passed, detail = gate.wait_for_gate(
        lambda: [{"name": "validate", **running}],
        timeout=30,
        interval=20,
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        clock=lambda: now[0],
    )
    assert not passed and detail.startswith("timeout")


# Intent: the hardware matrix lists a variant per scanned device and flags one no test references.
# Why: community-only hardware paths must stay visible so a fixture is never silently orphaned.
def test_hardware_matrix_renders_and_flags_untested_variants() -> None:
    tool = load_tool("hardware_matrix")

    rendered = tool.render({"HMUX0 SW0406/HW0504": {"a.yaml": 2}, "VWZIO SW0500/HW0504": {"b.yaml": 0}})

    assert "| HMUX0 SW0406/HW0504 | 1 | 1 | ok |" in rendered
    assert "| VWZIO SW0500/HW0504 | 1 | 0 | NO TEST REFERENCE |" in rendered
    assert "HMUX0 SW0406/HW0504" in tool.build_matrix()


# Intent: the mutation tool finds condition mutants and produces valid, different source for each.
# Why: a tool that silently yields identical or broken mutants would report false confidence.
def test_mutation_tool_generates_distinct_valid_mutants() -> None:
    import ast

    tool = load_tool("mutation_check")
    source = "def f(a, b):\n    if a == b and not a:\n        return a\n    return 0\n"
    tree = ast.parse(source)

    mutants = tool.find_mutants(tree)
    mutated = {tool.apply_mutant(tree, mutant) for mutant in mutants}

    assert {m.kind for m in mutants} == {"compare", "boolop", "not", "return"}
    assert len(mutated) == len(mutants)
    assert all(ast.parse(text) for text in mutated)
    assert ast.unparse(tree) not in mutated


# Intent: every gh call of fetch_attachments decodes its output as UTF-8, for issues and discussions alike.
# Why: on Windows text=True alone decodes with cp1252 and crashed on the emoji and umlauts in issue comments.
@pytest.mark.parametrize("discussion", [False, True])
def test_fetch_attachments_decodes_gh_output_as_utf8(discussion: bool, monkeypatch) -> None:
    tool = load_tool("fetch_attachments")
    calls: list[dict] = []

    # Intent: record the keyword arguments of every gh call and return a canned answer.
    # Why: the test asserts on how gh is called, not on a real gh process.
    def fake_run(command, **kwargs):
        calls.append(kwargs)
        stdout = '{"owner": {"login": "o"}, "name": "n"}' if command[:3] == ["gh", "repo", "view"] else "ok"
        return subprocess.CompletedProcess(command, 0, stdout=stdout)

    monkeypatch.setattr(tool.subprocess, "run", fake_run)

    tool.collect_text(1, discussion)

    assert calls and all(call.get("encoding") == "utf-8" for call in calls)


# Intent: the smoke-test check passes a zero-second and a continued dump, records skipped_active as a deviation, and
#         fails on a missing section or a missing zero-second dump.
# Why: every release since 1.11 checked the two dumps by hand with a scratch script; the tool must judge them the way
#      docs/release-process.md does.
def test_smoke_test_judges_the_two_dumps() -> None:
    smoke = load_tool("smoke_test")
    sections = {"raw_find_lines": [], "before_registers": {}, "registers": {}}
    zero = {**sections, "metadata": {"grab_duration": 0, "grab_status": "not_requested", "grab_captured_duration": 0}}
    positive = {**sections, "metadata": {"grab_duration": 1, "grab_status": "continued", "grab_captured_duration": 1.2}}
    skipped = {**sections, "metadata": {"grab_duration": 1, "grab_status": "skipped_active", "grab_error": "limit"}}

    assert smoke.check_dumps({"a": zero, "b": positive}) == ([], [])
    failures, deviations = smoke.check_dumps({"a": zero, "b": skipped})
    assert failures == [] and len(deviations) == 1
    failures, _ = smoke.check_dumps({"b": {k: v for k, v in positive.items() if k != "registers"}})
    assert any("missing section registers" in line for line in failures)
    assert any("no zero-second dump" in line for line in failures)
    assert smoke.check_grab("12 False") == [] and smoke.check_grab("3 True") != []


# Intent: the inbox marks unknown threads new, changed threads updated, and the owner's own last word quiet; a reply
#         inside a discussion thread counts as its last activity.
# Why: each inbox pass used to rewrite this comparison as a scratch script, and a wrong verdict hides a user's question.
def test_gh_inbox_classifies_against_the_state() -> None:
    inbox = load_tool("gh_inbox")
    owner = "MarkBovee"
    user_comment = {"author": {"login": "reporter"}, "createdAt": "2026-11-25T08:00:00Z"}
    issue = inbox.item_from_issue(
        {"number": 7, "title": "t", "updatedAt": "2026-11-25T08:00:00Z", "state": "OPEN", "comments": [user_comment]},
        "issue",
    )
    seen = {"last_activity_at": "2026-11-24T08:00:00Z", "last_comment_count": 0}

    assert inbox.classify(issue, {}, owner) == "new"
    assert inbox.classify(issue, {"issue-7": seen}, owner) == "updated"
    assert (
        inbox.classify(
            issue, {"issue-7": {**seen, "last_activity_at": "2026-11-25T09:00:00Z", "last_comment_count": 1}}, owner
        )
        == "quiet"
    )
    owner_reply = {"author": {"login": owner}, "createdAt": "2026-11-25T09:00:00Z"}
    discussion = inbox.item_from_discussion(
        {
            "number": 3,
            "title": "d",
            "updatedAt": "x",
            "comments": {"totalCount": 1, "nodes": [{**user_comment, "replies": {"nodes": [owner_reply]}}]},
        }
    )
    assert discussion.last_activity_by == owner and inbox.classify(discussion, {}, owner) == "quiet"


# Intent: a reply batch is refused as a whole when one line is malformed, a file is missing or a discussion gets a
#         label.
# Why: a half-posted batch is hard to repair; every reply must be checked before the first one goes out.
def test_gh_reply_batch_is_checked_before_posting(tmp_path: Path) -> None:
    reply = load_tool("gh_reply")
    (tmp_path / "a.md").write_text("Thanks.\n", encoding="utf-8")
    batch = tmp_path / "replies.txt"
    batch.write_text(
        '# approved\nissue 205 a.md "status: waiting for user verification"\ndiscussion 31 a.md\n', "utf-8"
    )

    replies, problems = reply.parse_batch(batch)
    assert problems == [] and reply.check_replies(replies) == []
    assert replies[0].label == "status: waiting for user verification" and replies[1].body_file == tmp_path / "a.md"

    batch.write_text("issue 1 missing.md\ndiscussion 2 a.md label\nissue x a.md\n", encoding="utf-8")
    replies, problems = reply.parse_batch(batch)
    problems += reply.check_replies(replies)
    assert len(problems) == 3
    assert reply.main(["--batch", str(batch)]) == 2


# Intent: a bump adds an empty dated heading on top of the changelog once, and leaves an existing heading alone.
# Why: three releases failed their first version check because the heading was forgotten after the bump.
def test_version_bump_adds_the_changelog_heading_once(tmp_path: Path, monkeypatch) -> None:
    version = load_tool("version")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## 1.0.0 - 2026-01-01\n\nOld notes.\n", encoding="utf-8")
    monkeypatch.setattr(version, "CHANGELOG", changelog)
    import datetime

    assert version.ensure_changelog_heading("1.1.0", datetime.date(2026, 11, 25)) is True
    assert version.ensure_changelog_heading("1.1.0", datetime.date(2026, 11, 26)) is False
    assert changelog.read_text(encoding="utf-8") == (
        "# Changelog\n\n## 1.1.0 - 2026-11-25\n\n## 1.0.0 - 2026-01-01\n\nOld notes.\n"
    )


# Intent: the differential export writes a git ref into a plain folder, without a worktree.
# Why: the forced removal of a temporary worktree is blocked by the git guard, which stalled several sessions.
def test_differential_exports_a_ref_without_a_worktree(tmp_path: Path) -> None:
    differential = load_tool("differential")
    differential.export_ref("HEAD", tmp_path)

    assert (tmp_path / "tools" / "differential.py").is_file()
    assert not (tmp_path / ".git").exists()
