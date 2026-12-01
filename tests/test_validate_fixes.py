"""Validator fixes: icon viewBox parsing, a null marketplace plugin list and fence stripping in the
listing word count; plus a pin of existing behaviour, an unreadable manifest reported as a failure.
Each test names the one-line bug that turns it red."""
import importlib.util
import json
from pathlib import Path

import pytest

VALIDATOR = Path(__file__).resolve().parent.parent / "scripts" / "validate_skills.py"
PLUGIN = "plugins/ionden-skills"
ICON_PATH = f"{PLUGIN}/.claude-plugin/icon.svg"
SVG_NS = 'xmlns="http://www.w3.org/2000/svg"'
LISTING = " ".join(["word"] * 45)


@pytest.fixture(scope="module")
def validate():
    spec = importlib.util.spec_from_file_location("validate_skills_fixes", VALIDATOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_plugin(root: Path, *, icon: str | None = None, readme: str = LISTING) -> Path:
    """A plugin at PLUGIN that passes every packaging check, with one skill."""
    skill = root / PLUGIN / "skills" / "a-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: a-skill\ndescription: Use when x\n---\nbody\n")
    pr = root / PLUGIN
    for folder in (".claude-plugin", ".codex-plugin"):
        (pr / folder).mkdir()
    (pr / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "p", "version": "0.8.0", "description": "Skills."}))
    (pr / ".codex-plugin" / "plugin.json").write_text(
        json.dumps({"name": "p", "version": "0.8.0", "description": "Skills.", "skills": "./skills/"}))
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "m", "plugins": [{"name": "p", "source": f"./{PLUGIN}"}]}))
    (pr / "README.md").write_text(readme)
    (pr / "LICENSE").write_text("MIT")
    (pr / ".claude-plugin" / "icon.svg").write_text(
        icon if icon is not None else f'<svg {SVG_NS} viewBox="0 0 128 128"></svg>')
    return root


def icon_problems(validate, root: Path) -> list[str]:
    return [p for p in validate.check_plugin(root) if p.startswith(ICON_PATH)]


def test_helper_plugin_is_valid(validate, tmp_path):
    # Bug caught: a helper that already fails, so every test below would pass for the wrong reason.
    assert validate.check_plugin(make_plugin(tmp_path)) == []


NO_VIEWBOX = (f"{ICON_PATH}: no readable viewBox on the root <svg>, so its size can't be checked")


def test_icon_viewbox_inf_is_rejected(validate, tmp_path):
    # Bug caught: float() accepts "inf", so an infinite square passes as "at least 128 px".
    root = make_plugin(tmp_path, icon=f'<svg {SVG_NS} viewBox="0 0 inf inf"></svg>')
    assert icon_problems(validate, root) == [NO_VIEWBOX]


def test_icon_viewbox_1e400_is_rejected(validate, tmp_path):
    # Bug caught: "1e400" overflows to inf in float(), so an unreadable size passes the 128 px check.
    root = make_plugin(tmp_path, icon=f'<svg {SVG_NS} viewBox="0 0 1e400 1e400"></svg>')
    assert icon_problems(validate, root) == [NO_VIEWBOX]


def test_icon_commented_svg_before_root_is_ignored(validate, tmp_path):
    # Bug caught: a regex takes the first "<svg" text, so a commented-out 512 tag vouches for a 16 px icon.
    icon = f'<!-- <svg viewBox="0 0 512 512"> --><svg {SVG_NS} viewBox="0 0 16 16"></svg>'
    root = make_plugin(tmp_path, icon=icon)
    assert icon_problems(validate, root) == [
        f"{ICON_PATH}: viewBox is 16x16; the listing icon must be square and at least 128 px"]


def test_icon_data_viewbox_attribute_is_ignored(validate, tmp_path):
    # Bug caught: \bviewBox also matches inside "data-viewBox", so that attribute sets the size.
    icon = f'<svg {SVG_NS} data-viewBox="0 0 512 512" viewBox="0 0 16 16"></svg>'
    root = make_plugin(tmp_path, icon=icon)
    assert icon_problems(validate, root) == [
        f"{ICON_PATH}: viewBox is 16x16; the listing icon must be square and at least 128 px"]


def test_icon_gt_in_attribute_before_viewbox_still_reads(validate, tmp_path):
    # Bug caught: the tag regex stops at the first ">", even inside a quoted value, and loses the viewBox.
    icon = f'<svg {SVG_NS} aria-label="a > b" viewBox="0 0 128 128"></svg>'
    root = make_plugin(tmp_path, icon=icon)
    assert icon_problems(validate, root) == []


def test_icon_that_is_not_xml_is_unreadable(validate, tmp_path):
    # Bug caught: a parse error escaping as a traceback instead of a FAIL line.
    root = make_plugin(tmp_path, icon=f'<svg {SVG_NS} viewBox="0 0 128 128">')
    assert icon_problems(validate, root) == [NO_VIEWBOX]


def test_icon_root_must_be_svg(validate, tmp_path):
    # Bug caught: reading viewBox off whatever the root element is, so a non-SVG file passes.
    root = make_plugin(tmp_path, icon='<html viewBox="0 0 128 128"></html>')
    assert icon_problems(validate, root) == [NO_VIEWBOX]


def test_marketplace_plugins_null_is_a_fail_not_a_crash(validate, tmp_path):
    # Bug caught: market.get("plugins", []) returns None for an explicit null and the loop raises TypeError.
    root = make_plugin(tmp_path)
    (root / ".claude-plugin" / "marketplace.json").write_text(json.dumps({"name": "m", "plugins": None}))
    assert validate.check_plugin(root) == [".claude-plugin/marketplace.json: plugins must be a list, not None"]


def readme_problems(validate, root: Path) -> list[str]:
    return [p for p in validate.check_plugin(root) if p.startswith(f"{PLUGIN}/README.md:")]


def words_message(n: int) -> str:
    return f"{PLUGIN}/README.md: {n} words outside code blocks (the listing needs at least 40)"


CODE = " ".join(["code"] * 50)


def test_fence_tilde_unclosed_and_indented_are_stripped(validate, tmp_path):
    # Bug caught: a fence pattern that knows only ``` at column 0 with a closer, so tilde, indented and
    # unclosed fences count their code as listing prose. Prose here: "one two three" + "four five" = 5.
    readme = (f"one two three\n\n~~~text\n{CODE}\n~~~\n\nfour five\n\n"
              f"  ```python\n{CODE}\n  ```\n\n```\n{CODE}\n")
    root = make_plugin(tmp_path, readme=readme)
    assert readme_problems(validate, root) == [words_message(5)]


@pytest.mark.parametrize("fence", ["~~~", "  ```", "```"], ids=["tilde", "indented", "unclosed"])
def test_each_fence_kind_is_stripped_on_its_own(validate, tmp_path, fence):
    # Bug caught: dropping any one of the three fence kinds; the combined test would still see a count.
    closer = "" if fence == "```" else f"\n{fence}"
    readme = f"one two three\n\n{fence}\n{CODE}{closer}\n"
    root = make_plugin(tmp_path, readme=readme)
    assert readme_problems(validate, root) == [words_message(3)]


def test_two_fence_readme_word_count(validate, tmp_path):
    # Bug caught: a greedy match (or a fence that never closes) strips from the first opener to the
    # last closer and loses the prose between two code blocks. Prose: a b c, d e f, g h = 8 words.
    readme = "a b c\n\n```\nx y\n```\n\nd e f\n\n```sh\nz\n```\n\ng h\n"
    root = make_plugin(tmp_path, readme=readme)
    assert readme_problems(validate, root) == [words_message(8)]


def test_shorter_or_other_closer_does_not_end_a_fence(validate, tmp_path):
    # Bug caught: closing a ```` fence on ``` or a ~~~ fence on ```, so the rest of the code counts as prose.
    readme = f"one two\n\n````\n```\n{CODE}\n````\n\n~~~\n```\n{CODE}\n~~~\n\nthree\n"
    root = make_plugin(tmp_path, readme=readme)
    assert readme_problems(validate, root) == [words_message(3)]


def test_inline_triple_backticks_do_not_open_a_fence(validate, tmp_path):
    # Bug caught: treating "```x```" at the start of a line as a fence opener, which swallows the rest
    # of the README. Words: "```x```", "one", "two", "three" = 4.
    readme = "```x``` one two\n\nthree\n"
    root = make_plugin(tmp_path, readme=readme)
    assert readme_problems(validate, root) == [words_message(4)]


def test_manifest_that_is_not_utf8_is_a_fail_not_a_crash(validate, tmp_path):
    # Bug caught: catching only OSError around the read, so a manifest saved in another encoding
    # raises UnicodeDecodeError instead of a FAIL line.
    root = make_plugin(tmp_path)
    (root / PLUGIN / ".codex-plugin" / "plugin.json").write_bytes(b'{"name": "p\xff"}')
    assert f"{PLUGIN}/.codex-plugin/plugin.json: cannot be read (UnicodeDecodeError)" in validate.check_plugin(root)
