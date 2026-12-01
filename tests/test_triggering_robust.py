"""Verdict files cut short by a crash, and the probe's skill-name checks."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

TR = Path(__file__).resolve().parent.parent / "evals" / "triggering"
WT = "writing-tests-that-can-fail"
REC1 = {"prompt_id": "wt-s01", "arm": "current", "model": "opus", "rep": 0, "outcome": "hit"}
REC2 = {"prompt_id": "wt-s01", "arm": "current", "model": "opus", "rep": 1, "outcome": "miss"}
INIT = {"type": "system", "subtype": "init", "tools": ["Bash", "Read", "Skill"], "model": "claude-sonnet-5-5"}
PREFIXED = ("- ionden-skills:skill-optimizer\n- ionden-skills:subagent-optimizer\n"
            "- ionden-skills:writing-tests-that-can-fail\n- dataviz\n- code-review\n")
SNIPPET_QUOTE = ('"When you write, change or review tests, including the failing-test step of TDD, '
                 'use the writing-tests-that-can-fail skill and follow it."')


def _loaders(trigger_runner, decide):
    """Both readers of a verdicts file, as path -> records."""
    return {"run_trigger._read": lambda f: trigger_runner._read(f.parent),
            "decide.load_verdicts": decide.load_verdicts}


def _write(tmp_path: Path, text: str) -> Path:
    f = tmp_path / "verdicts.jsonl"
    f.write_text(text, encoding="utf-8")
    return f


def test_runner_skips_a_truncated_last_line(trigger_runner, tmp_path, capsys):
    # bug: the last line is parsed like any other, so a run killed mid-write cannot resume
    f = _write(tmp_path, json.dumps(REC1) + "\n" + json.dumps(REC2) + "\n" + '{"prompt_id": "wt-s0')
    assert trigger_runner._read(f.parent) == [REC1, REC2]
    err = capsys.readouterr().err
    assert "verdicts.jsonl" in err and "line 3" in err


@pytest.mark.parametrize("tail", ['{"prompt_id": "wt-s0', '{"prompt_id": "wt-s0\n'])
def test_decide_raises_on_a_truncated_last_line(decide, tmp_path, tail):
    # bug: a decision quietly drops a cut-off committed record and is computed on one record fewer
    f = _write(tmp_path, json.dumps(REC1) + "\n" + json.dumps(REC2) + "\n" + tail)
    with pytest.raises(json.JSONDecodeError):
        decide.load_verdicts(f)


def test_decide_cli_fails_on_a_truncated_last_line(tmp_path):
    # bug: the command line prints a decision for a file whose last record was cut off
    rec = dict(REC1, skill=WT, half="heldout", kind="should")
    f = _write(tmp_path, json.dumps(rec) + "\n" + '{"prompt_id": "wt-s0')
    r = subprocess.run([sys.executable, str(TR / "decide.py"), str(f)], capture_output=True, text=True)
    assert r.returncode != 0 and r.stdout == ""
    assert "JSONDecodeError" in r.stderr


@pytest.mark.parametrize("loader", ["run_trigger._read", "decide.load_verdicts"])
def test_bad_middle_line_still_raises(trigger_runner, decide, tmp_path, loader):
    # bug: every unparseable line is skipped, so a corrupted record in the middle drops out unnoticed
    f = _write(tmp_path, json.dumps(REC1) + "\n" + '{"prompt_id": "wt-s0\n' + json.dumps(REC2) + "\n")
    with pytest.raises(json.JSONDecodeError):
        _loaders(trigger_runner, decide)[loader](f)


def test_probe_requires_prefixed_names(trigger_runner):
    # bug: the listing check is a bare substring, so the snippet's own mention of the skill counts as a listing
    with_snippet = PREFIXED.replace("- ionden-skills:writing-tests-that-can-fail\n", "") + SNIPPET_QUOTE
    assert trigger_runner.probe_findings(INIT, with_snippet, PREFIXED + "NONE") == [f"skill not listed: {WT}"]


@pytest.mark.parametrize("leak", [f"- {WT}\n", f"- `{WT}`\n", f"Also: dataviz, {WT}, loop.\n", f"1. **{WT}**\n",
                                  f"- {WT}.\n", f"Skills: {WT}\n",
                                  # bug: the entry is cut at the last ": ", so a described item yields its description
                                  f"- {WT}: Use when writing or fixing tests\n",
                                  f"- **{WT}**: Use when writing or fixing tests\n",
                                  # bug: only ": " ends a name, so a dash or a source note stays glued to it
                                  f"- {WT} — Use when writing or fixing tests\n",
                                  f"- {WT} (from user settings)\n"])
@pytest.mark.parametrize("where", ["with", "without"])
def test_probe_flags_an_unprefixed_same_name_skill(trigger_runner, leak, where):
    # bug: no check for a bare same-named skill, so a user-level copy can take the load unseen
    with_snippet, without = PREFIXED + SNIPPET_QUOTE, PREFIXED + "NONE"
    if where == "with":
        with_snippet = leak + with_snippet
    else:
        without = leak + without
    assert trigger_runner.probe_findings(INIT, with_snippet, without) == [f"unprefixed skill visible: {WT}"]


@pytest.mark.parametrize("leak", ["- acme-skills:writing-tests-that-can-fail\n",
                                  "- `acme-skills:writing-tests-that-can-fail`\n",
                                  "Also: dataviz, acme-skills:writing-tests-that-can-fail, loop.\n",
                                  "- acme-skills:writing-tests-that-can-fail: Use when writing tests\n",
                                  "- acme-skills:writing-tests-that-can-fail (from acme)\n"])
@pytest.mark.parametrize("where", ["with", "without"])
def test_probe_flags_a_same_name_skill_from_another_plugin(trigger_runner, leak, where):
    # bug: only bare names are checked, so another plugin's same-named skill can take the load unseen
    with_snippet, without = PREFIXED + SNIPPET_QUOTE, PREFIXED + "NONE"
    if where == "with":
        with_snippet = leak + with_snippet
    else:
        without = leak + without
    assert trigger_runner.probe_findings(INIT, with_snippet, without) == [
        f"other-plugin skill visible: acme-skills:{WT}"]


def _launch(cmd, cwd, stop, timeout):
    """A session that loads nothing and reports a cost, fed to `stop` line by line like the real launcher."""
    out = []
    for msg in ({"type": "system", "subtype": "init", "model": "claude-opus-5-5"},
                {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01}):
        out.append(json.dumps(msg) + "\n")
        if stop(out):
            return out, True
    return out, False


def _run(trigger_runner, out):
    prompts = [{"id": "a", "skill": WT, "kind": "near", "half": "dev", "fixture": "wt-pricing-py",
                "text": "do a", "control": False}]
    trigger_runner.run_phase(1, cap=100, out=out, prompts=prompts, launch_fn=_launch,
                             prices={"opus": 0.01, "sonnet": 0.01}, cli_version="test")


def _parsed(f: Path) -> list[dict]:
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()]


def test_resume_after_a_truncated_line_keeps_the_file_parseable(trigger_runner, tmp_path):
    # bug: the next record is appended onto the fragment, so the following read raises
    _run(trigger_runner, tmp_path)
    f = tmp_path / "verdicts.jsonl"
    full = f.read_text(encoding="utf-8")
    cells = len(_parsed(f))
    kept, last = full[:-1].rsplit("\n", 1)
    fragment = last[:40]
    f.write_text(kept + "\n" + fragment, encoding="utf-8")
    (tmp_path / "verdicts.jsonl.partial").write_text("older fragment\n", encoding="utf-8")
    _run(trigger_runner, tmp_path)
    recs = _parsed(f)
    assert len(recs) == cells
    assert len({(r["model"], r["prompt_id"], r["arm"], r["rep"]) for r in recs}) == cells
    assert (tmp_path / "verdicts.jsonl.partial").read_text(encoding="utf-8") == "older fragment\n" + fragment + "\n"


def test_resume_moves_a_newline_ended_fragment_aside(trigger_runner, tmp_path):
    # bug: only a tail without a newline is repaired, so a bad last line that ends in one stays,
    # the next record lands after it, and the following read raises on a middle line
    _run(trigger_runner, tmp_path)
    f = tmp_path / "verdicts.jsonl"
    cells = len(_parsed(f))
    kept, last = f.read_text(encoding="utf-8")[:-1].rsplit("\n", 1)
    fragment = last[:40]
    f.write_text(kept + "\n" + fragment + "\n", encoding="utf-8")
    _run(trigger_runner, tmp_path)
    recs = _parsed(f)
    assert len(recs) == cells
    assert len({(r["model"], r["prompt_id"], r["arm"], r["rep"]) for r in recs}) == cells
    assert (tmp_path / "verdicts.jsonl.partial").read_text(encoding="utf-8") == fragment + "\n"


def test_resume_keeps_a_complete_last_record_missing_its_newline(trigger_runner, tmp_path):
    # bug: any tail without a newline is treated as a fragment, so a whole record is moved aside and rerun
    _run(trigger_runner, tmp_path)
    f = tmp_path / "verdicts.jsonl"
    before = _parsed(f)
    f.write_text(f.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")
    _run(trigger_runner, tmp_path)
    assert _parsed(f) == before
    assert f.read_text(encoding="utf-8").endswith("\n")
    assert not (tmp_path / "verdicts.jsonl.partial").exists()


def test_recorded_probe_answers_stay_clean(trigger_runner):
    # bug: the unprefixed check matches the bare name anywhere, so the snippet quote itself reads as a leak
    text = (TR / "recorded" / "2026-10-22" / "probe.txt").read_text(encoding="utf-8")
    sections = {}
    for block in text.split("## ")[1:]:
        head, _, body = block.partition("\n")
        sections[head] = body
    with_snippet = sections["probe answer, current+snippet"]
    without = sections["probe answer, current"]
    assert WT in with_snippet.replace(f"ionden-skills:{WT}", "")
    assert trigger_runner.probe_findings(INIT, with_snippet, without) == []
