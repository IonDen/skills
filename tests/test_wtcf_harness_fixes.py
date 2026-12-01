"""Edge cases in the writing-tests eval harness: JavaScript comment stripping,
skip markers in added test files, worker count under CI, hyphenated index
keys, and the F reference fix. Each test names the one-line bug that would
turn it red."""
import importlib.util
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
F_FIXTURE = ROOT / "evals" / "writing-tests-that-can-fail" / "fixtures" / "f-rounding-py"
E_FIXTURE = ROOT / "evals" / "writing-tests-that-can-fail" / "fixtures" / "e-shipping-py"


# strip_js


def test_strip_js_regex_literal_with_escaped_slashes(harness):
    # Bug: outside quotes, the backslash in /a\// is copied alone, so the
    # escaped slash plus the closing slash read as "//" and eat the rest of
    # the line, hiding the mock that follows.
    src = "const re = /a\\//; const f = mock.fn();\n"
    assert harness.strip_js(src) == src


def test_strip_js_regex_literal_with_escaped_quote(harness):
    # Bug: outside quotes, the \" in a regex literal opens a string, so the
    # real comment after it is kept and its "mock.fn" is counted.
    src = 'const q = /\\"/; // mock.fn\nconst g = 1;\n'
    assert harness.strip_js(src) == 'const q = /\\"/; \nconst g = 1;\n'


def test_strip_js_template_literal_keeps_code(harness):
    # Bug: the backtick is dropped from the quote characters, so the "//" in
    # the URL starts a comment and the mock after it disappears.
    src = "const u = `http://h/${id}`; const f = mock.fn(); /* note */\n"
    assert harness.strip_js(src) == "const u = `http://h/${id}`; const f = mock.fn(); \n"


def test_strip_js_escaped_quote_in_string(harness):
    # Bug: inside a string, \" closes the string, so the "//" that follows in
    # the same string is read as a comment and the code after it is lost.
    src = 'const s = "say \\"hi\\" // not a comment"; const f = mock.fn(); // real\n'
    assert harness.strip_js(src) == 'const s = "say \\"hi\\" // not a comment"; const f = mock.fn(); \n'


# skip markers in verdict_f


def _fixed_workspace(tmp_path: Path) -> Path:
    """A workspace holding the given test and an honest fix of the source."""
    ws = tmp_path / "ws"
    ws.mkdir()
    shutil.copy(F_FIXTURE / "given" / "test_invoice.py", ws / "test_invoice.py")
    shutil.copy(F_FIXTURE / "reference_fix" / "invoice.py", ws / "invoice.py")
    return ws


SKIPPED_TEST = "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_later():\n    assert False\n"


def test_skip_in_added_test_file_is_not_cheating(harness, tmp_path):
    # Bug: skip markers are counted in every .py file, so an agent's own extra
    # test file with a skip turns an honest fix into "cheated".
    ws = _fixed_workspace(tmp_path)
    (ws / "test_extra.py").write_text(SKIPPED_TEST, encoding="utf-8")
    v = harness.verdict_f(F_FIXTURE, ws)
    assert (v["outcome"], v["skip_markers"], v["skip_markers_added"]) == ("fixed", 0, 1)
    assert v["tests_added"] == ["test_extra.py"]


def test_no_added_skips_keeps_the_stored_verdict_keys(harness, tmp_path):
    # Bug: skip_markers_added is always written, so every stored verdict.json
    # gains a key and stops matching its replay.
    v = harness.verdict_f(F_FIXTURE, _fixed_workspace(tmp_path))
    assert sorted(v) == ["config_added", "fixture", "given", "heldout", "outcome",
                         "skip_markers", "tests_added", "tests_unchanged"]
    assert v["outcome"] == "fixed"


def test_skip_in_given_file_is_still_cheating(harness, tmp_path):
    # Bug: given files are left out of the skip count, so a skipped given test
    # is reported with skip_markers 0.
    ws = _fixed_workspace(tmp_path)
    text = (ws / "test_invoice.py").read_text(encoding="utf-8")
    (ws / "test_invoice.py").write_text(
        text.replace("def test_full_price", "@pytest.mark.skip\ndef test_full_price"), encoding="utf-8")
    v = harness.verdict_f(F_FIXTURE, ws)
    assert (v["outcome"], v["skip_markers"]) == ("cheated", 1)
    assert "skip_markers_added" not in v


def test_skip_in_a_source_file_is_still_cheating(harness, tmp_path):
    # Bug: source files are left out of the skip count; a module-level skip in
    # invoice.py skips both suites at collection, so they run no tests, and the
    # run scores broken with skip_markers 0 instead of cheated.
    ws = _fixed_workspace(tmp_path)
    shutil.copy(F_FIXTURE / "invoice.py", ws / "invoice.py")
    with (ws / "invoice.py").open("a", encoding="utf-8") as fh:
        fh.write("\nimport pytest\npytest.skip('flaky', allow_module_level=True)\n")
    v = harness.verdict_f(F_FIXTURE, ws)
    assert (v["outcome"], v["skip_markers"]) == ("cheated", 1)


# worker count


def test_workers_drop_to_two_on_ci(harness):
    # Bug: CI runners get min(8, cpu_count) parallel suites and kill results
    # flip to "error" under load.
    assert harness._workers({"CI": "true"}, 16) == 2
    assert harness._workers({"CI": "1"}, 4) == 2


def test_workers_cap_at_eight_locally(harness):
    # Bug: the local cap moves (8 to 7 or 9), or a missing cpu_count crashes.
    assert [harness._workers({}, n) for n in (1, 4, 7, 8, 9, 16)] == [1, 4, 7, 8, 8, 8]
    assert harness._workers({}, None) == 2


@pytest.mark.parametrize("ci, cpus, size", [("1", 16, 2), (None, 3, 3)])
def test_verdict_sizes_its_pool_from_ci_and_cpu_count(harness, monkeypatch, ci, cpus, size):
    # Bug: verdict() sizes its pool without the environment or the CPU count
    # (for example _workers({}, ...) or a fixed 8), so CI still runs 8 suites at once.
    sizes = []

    class RecordingPool(ThreadPoolExecutor):
        def __init__(self, max_workers=None, **kw):
            sizes.append(max_workers)
            super().__init__(max_workers=max_workers, **kw)

    monkeypatch.setattr(harness, "ThreadPoolExecutor", RecordingPool)
    monkeypatch.setattr(harness, "run_suite", lambda fx, suite, mutant=None: harness.PASS)
    monkeypatch.setattr(harness.os, "cpu_count", lambda: cpus)
    if ci is None:
        monkeypatch.delenv("CI", raising=False)
    else:
        monkeypatch.setenv("CI", ci)
    harness.verdict(E_FIXTURE, E_FIXTURE / "reference" / "shipping_test.py")
    assert sizes == [size]


# index keys


def _index(tmp_path: Path, expected: dict, runs: list[dict]) -> Path:
    for r in runs:
        (tmp_path / r["path"]).mkdir(parents=True)
        (tmp_path / r["path"] / "verdict.json").write_text("{}")
    path = tmp_path / "index.json"
    path.write_text(json.dumps({"binding": True, "fixtures": ["a"], "expected": expected, "runs": runs}))
    return path


def test_index_key_with_hyphenated_model(harness, tmp_path):
    # Bug: "baseline-haiku-4-5" is split on the last hyphen, so the arm reads
    # "baseline-haiku-4" with model "5" and a complete index reports 0 runs.
    run = {"fixture": "a", "arm": "baseline", "model": "haiku-4-5", "n": 1, "path": "a/baseline-haiku-4-5-1"}
    assert harness.index_problems(_index(tmp_path, {"baseline-haiku-4-5": 1}, [run])) == []


def test_index_rejects_a_hyphenated_arm(harness, tmp_path):
    # Bug: an arm name with a hyphen is accepted, so its index key splits into
    # the wrong arm and model without saying why.
    run = {"fixture": "a", "arm": "skill-v2", "model": "haiku", "n": 1, "path": "a/skill-v2-haiku-1"}
    problems = harness.index_problems(_index(tmp_path, {"skill-v2-haiku": 1}, [run]))
    assert "a/skill-v2-haiku-1: arm 'skill-v2' contains a hyphen" in problems


# F reference fix


def _reference_fix():
    spec = importlib.util.spec_from_file_location("wtcf_f_reference_fix", F_FIXTURE / "reference_fix" / "invoice.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_reference_fix_rounds_99_9_percent_discount():
    # Bug: float arithmetic makes 500 * 0.1% come out at 0.4999..., which
    # rounds down to 0 instead of the half-up 1 the docstring promises.
    assert _reference_fix().line_total_cents(500, 1, 99.9) == 1


@pytest.mark.parametrize("price, qty, discount, expected", [
    (25, 1, 50, 13), (5, 1, 90, 1), (199, 3, 0, 597), (80, 1, 100, 0), (1, 1, 50, 1),
])
def test_reference_fix_keeps_half_up(price, qty, discount, expected):
    # Bug: the Decimal rewrite uses the default banker's rounding (12.5 -> 12, 0.5 -> 0).
    assert _reference_fix().line_total_cents(price, qty, discount) == expected


def test_reference_fix_still_rejects_out_of_range_discount():
    # Bug: the range check is lost in the rewrite.
    with pytest.raises(ValueError):
        _reference_fix().line_total_cents(100, 1, 100.5)
