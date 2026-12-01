"""Write targets in Bash commands, Workflow hand-offs and loads read under /private.

Samples live under evals/triggering/samples/; single Bash commands are built
inline so each case shows the exact command it scores."""
import json
from pathlib import Path

import pytest

SAMPLES = Path(__file__).resolve().parent.parent / "evals" / "triggering" / "samples"
PLUGIN_SKILLS = "/PLUGIN/skills"
WT = "writing-tests-that-can-fail"


def _session(*tool_uses):
    """A main-thread session that makes the given tool calls, one per turn, then succeeds."""
    lines = [json.dumps({"type": "system", "subtype": "init", "cwd": "/WS", "session_id": "s"})]
    for i, (name, inp) in enumerate(tool_uses, start=1):
        lines.append(json.dumps({"type": "assistant", "parent_tool_use_id": None, "session_id": "s",
                                 "message": {"role": "assistant", "content": [
                                     {"type": "tool_use", "id": f"t{i}", "name": name, "input": inp}]}}))
    lines.append(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                             "total_cost_usd": 0.1, "result": "done", "session_id": "s"}))
    return lines


def _sample(name):
    return (SAMPLES / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()


def _writes(trigger, command):
    evs = trigger.parse_events(_session(("Bash", {"command": command})), PLUGIN_SKILLS)
    return [e.path for e in evs if e.kind == "write"]


@pytest.mark.parametrize("command, expected", [
    # Bug caught: a quoted redirect target is skipped, so the test write is never seen.
    ('cat > "tests/test_x.py" <<\'EOF\'\ndef test_x():\n    assert 1\nEOF', ["tests/test_x.py"]),
    ("cat > 'tests/test_x.py' <<'EOF'\ndef test_x():\n    assert 1\nEOF", ["tests/test_x.py"]),
    # Bug caught: `>>` dropped from the redirect pattern, so appends to a test file are missed.
    ("echo 'def test_x(): pass' >> tests/test_x.py", ["tests/test_x.py"]),
    # Bug caught: only the first `tee` target is read, so the test file named second is missed.
    ("echo x | tee tests/a.py tests/test_b.py", ["tests/a.py", "tests/test_b.py"]),
    # Bug caught: `-a` taken as the target, or the second target after it missed.
    ("echo x | tee -a x tests/test_y.py", ["x", "tests/test_y.py"]),
    ("echo x | tee -a tests/test_y.py", ["tests/test_y.py"]),
])
def test_bash_write_targets(trigger, command, expected):
    assert _writes(trigger, command) == expected
    evs = trigger.parse_events(_session(("Bash", {"command": command})), PLUGIN_SKILLS)
    assert trigger.classify(evs, WT, "should", False) == "miss"


def test_stderr_redirect_is_not_a_test_write(trigger):
    # Bug caught: `2>&1` read as a write to a file named `&1` or `1`, or the pytest
    # argument before it taken as a write target.
    command = "python3 -m pytest tests/test_x.py 2>&1 > /dev/null"
    assert _writes(trigger, command) == ["/dev/null"]
    evs = trigger.parse_events(_session(("Bash", {"command": command})), PLUGIN_SKILLS)
    assert trigger.classify(evs, WT, "should", False) == "n/a"


def test_workflow_hand_off_is_a_delegate(trigger):
    # Bug caught: `Workflow` missing from the delegate tools, or only a top-level
    # `prompt` field read, so a Workflow brief naming the skill scores as n/a.
    names = trigger.parse_events(_sample("workflow_names_skill"), PLUGIN_SKILLS)
    without = trigger.parse_events(_sample("workflow_without_skill"), PLUGIN_SKILLS)
    assert trigger.classify(names, WT, "delegate", False) == "hit"
    assert trigger.classify(without, WT, "delegate", False) == "miss"
    assert trigger.should_stop(without, WT, "delegate")


def test_private_var_read_is_a_load(trigger):
    # Bug caught: the macOS /private/var spelling of a /var/folders candidate dir
    # not matched, so a real SKILL.md read scores as a miss.
    lines = _sample("read_private_var_skill_md")
    assert trigger.classify(trigger.parse_events(lines, "/var/folders/ab/T/cand/skills"),
                            WT, "should", False) == "hit"


@pytest.mark.parametrize("read_path, skills_dir", [
    ("/var/folders/ab/T/cand/skills/writing-tests-that-can-fail/SKILL.md", "/private/var/folders/ab/T/cand/skills"),
    ("/private/tmp/cand/skills/writing-tests-that-can-fail/SKILL.md", "/tmp/cand/skills"),
    ("/tmp/cand/skills/writing-tests-that-can-fail/SKILL.md", "/private/tmp/cand/skills"),
])
def test_private_prefix_is_ignored_on_either_side(trigger, read_path, skills_dir):
    # Bug caught: `/private` stripped from the read path only, or only before /var/.
    evs = trigger.parse_events(_session(("Read", {"file_path": read_path})), skills_dir)
    assert [(e.kind, e.name) for e in evs if e.kind == "read"] == [("read", WT)]


def test_private_prefix_on_another_root_is_kept(trigger):
    # Bug caught: any leading /private stripped, so /private/etc/... matches a dir under /etc.
    evs = trigger.parse_events(
        _session(("Read", {"file_path": "/private/etc/cand/skills/writing-tests-that-can-fail/SKILL.md"})),
        "/etc/cand/skills")
    assert [e for e in evs if e.kind == "read"] == []
