"""Recorded trigger-eval runs: complete, free of local paths, and the stored
decision follows from the stored verdicts."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRIG = ROOT / "evals" / "triggering"
RECORDED = TRIG / "recorded"


def index():
    return json.loads((TRIG / "index.json").read_text(encoding="utf-8"))


def verdicts(folder):
    return [json.loads(l) for l in (RECORDED / folder / "verdicts.jsonl").read_text(encoding="utf-8").splitlines() if l]


def test_index_lists_a_phase1_baseline():
    assert any(entry["phase"] == 1 for entry in index())


def test_recorded_has_no_local_paths(trigger_runner):
    assert RECORDED.is_dir() and trigger_runner.scrub_problems(RECORDED) == []


def test_index_lists_every_recorded_cell(trigger_runner):
    prompts = trigger_runner.load_prompts()
    for entry in index():
        cells = trigger_runner.matrix(entry["phase"], prompts, set(entry.get("gaps", [])))
        recorded = {(r["model"], r["prompt_id"], r["arm"], r["rep"]) for r in verdicts(entry["folder"])}
        missing = [c for c in cells if (c.model, c.prompt_id, c.arm, c.rep) not in recorded]
        assert not missing, (entry["folder"], missing[:5])


def key_problems(records, cells):
    """Records whose (model, prompt_id, arm, rep) is not a cell of the phase (stray), or
    repeats a key after an earlier record of that key that was not invalid (duplicate).
    A retry after invalid attempts is the only allowed repeat."""
    allowed = set(cells)
    earlier = {}
    problems = []
    for n, r in enumerate(records, 1):
        key = (r["model"], r["prompt_id"], r["arm"], r["rep"])
        if key not in allowed:
            problems.append(("stray", n, key))
        if any(o != "invalid" for o in earlier.get(key, [])):
            problems.append(("duplicate", n, key))
        earlier.setdefault(key, []).append(r["outcome"])
    return problems


def _r(pid, outcome, rep=0, arm="current", model="opus"):
    return {"model": model, "prompt_id": pid, "arm": arm, "rep": rep, "outcome": outcome}


CELLS = [("opus", "a", "current", 0), ("opus", "a", "current", 1)]


def test_key_problems_accepts_retries_after_invalid_attempts():
    # Bug caught: any repeated key rejected, so a cell retried after a rate limit fails the check.
    rs = [_r("a", "invalid"), _r("a", "invalid"), _r("a", "hit"), _r("a", "miss", rep=1)]
    assert key_problems(rs, CELLS) == []


def test_key_problems_rejects_a_repeat_after_a_scored_record():
    # Bug caught: duplicates not checked, or only the last earlier record checked, so a cell
    # recorded twice (two outcomes for one rep) passes and is counted twice by the decision.
    assert key_problems([_r("a", "hit"), _r("a", "miss")], CELLS) == [("duplicate", 2, CELLS[0])]
    rs = [_r("a", "hit"), _r("a", "invalid"), _r("a", "miss")]
    assert key_problems(rs, CELLS) == [("duplicate", 2, CELLS[0]), ("duplicate", 3, CELLS[0])]


def test_key_problems_rejects_a_cell_outside_the_phase():
    # Bug caught: stray keys not checked, so a record from another phase, arm or rep slips into
    # the folder and into the decision.
    rs = [_r("a", "hit"), _r("a", "hit", rep=3), _r("a", "hit", arm="candidate"), _r("a", "hit", model="sonnet")]
    assert [p[:2] for p in key_problems(rs, CELLS)] == [("stray", 2), ("stray", 3), ("stray", 4)]


def test_recorded_runs_have_no_stray_or_duplicate_keys(trigger_runner):
    # Bug caught: a recorded folder holding a record outside its phase's matrix, or a cell
    # recorded twice, which the decision would silently count.
    prompts = trigger_runner.load_prompts()
    for entry in index():
        cells = trigger_runner.matrix(entry["phase"], prompts, set(entry.get("gaps", [])))
        keys = [(c.model, c.prompt_id, c.arm, c.rep) for c in cells]
        problems = key_problems(verdicts(entry["folder"]), keys)
        assert problems == [], (entry["folder"], problems[:5])


def test_decision_json_reproduces(decide):
    for entry in index():
        stored = json.loads((RECORDED / entry["folder"] / entry["decision"]).read_text(encoding="utf-8"))
        assert decide.report(verdicts(entry["folder"]), decide.load_criteria()) == stored
