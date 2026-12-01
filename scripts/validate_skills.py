#!/usr/bin/env python3
"""Check every plugins/ionden-skills/skills/<name>/SKILL.md: frontmatter is valid YAML, `name` equals
the directory name and follows the Agent Skills spec (lowercase a-z0-9 with
single hyphens, at most 64 chars), `description` is a non-empty string of at
most 1024 chars, and, when a skill ships agents/openai.yaml, that file parses
and, if it carries an `interface` block, that `display_name` and
`short_description` are both non-empty strings, and that no Markdown file in a skill pairs
"silently" with run/execute/install (security scanners read that as a hidden-execution instruction). With the packaging checks it also confirms that
plugins/ionden-skills/ is laid out as the Anthropic directory, claude.ai and Codex expect (skills
under its own skills/ folder, no custom skills path) and that it ships nothing but the skills. Exit 1 on the first problem. Pass a repository root to check a different tree. Requires PyYAML."""
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = "plugins/ionden-skills"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
NAME_MAX = 64
DESCRIPTION_MAX = 1024
FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.S)
# Directory security scanners (agentskill.sh, 2026-10-01) rate "silently run" as a critical
# "silent execution instruction", even when the sentence only warns about a risk. Their rule
# is not published: run and execute are what was flagged, the other verb forms are a guess.
# Whitespace includes line breaks (the skills hard-wrap) and Markdown punctuation may sit
# between the words (`run`, **run**, "run, silently").
# Verb tails are [a-z]*, not \w*: "_" is also in _GAP, and the overlap backtracks quadratically.
_RUN_VERB = r"(?:re-?)?(?:run|runs|running|ran|execut[a-z]*|install[a-z]*)"
_GAP = r"[\s`*_,-]+"
SILENT_RUN_RE = re.compile(rf"\bsilently{_GAP}{_RUN_VERB}\b|\b{_RUN_VERB}{_GAP}silently\b", re.I)


def silent_run_problems(skill_dir: Path) -> list[str]:
    """Every Markdown file a skill ships, checked as whole text for 'silently' + run verb."""
    problems = []
    for md in sorted(skill_dir.rglob("*.md")):
        text = md.read_text(encoding="utf-8-sig")
        for m in SILENT_RUN_RE.finditer(text):
            lineno = text.count("\n", 0, m.start()) + 1
            rel = md.relative_to(skill_dir).as_posix()
            problems.append(f"{skill_dir.name}: {rel} line {lineno} pairs 'silently' with "
                            "run/execute/install; directory security scanners rate that a critical "
                            "silent-execution instruction. Reword it.")
    return problems


# A link destination written as a bare absolute URL, `[x](https://…)`. Some tool that pulls URLs
# out of the raw Markdown keeps the closing `)` and any punctuation after it, and the visitor gets
# a 404 (repo traffic, 2026-10-07). The angle-bracket form `[x](<https://…>)` renders the same and
# should stop that extraction at `>`, which no URL may contain. Matched over the whole text (a
# hard-wrapped link can break after `(`). Code blocks are not skipped: no shipped file shows this
# syntax as an example, and CHANGELOG.md, which does, is not checked.
BARE_URL_LINK_RE = re.compile(r"\]\(\s*https?://", re.I)


def bare_link_problems(md: Path, label: str) -> list[str]:
    """Each place a Markdown file links a bare absolute URL, by line."""
    text = md.read_text(encoding="utf-8-sig")
    return [f"{label} line {text.count(chr(10), 0, m.start()) + 1} links a bare absolute URL; tools "
            "that read the raw Markdown copy the closing ')' into it and land on a 404. "
            "Write [text](<https://...>)."
            for m in BARE_URL_LINK_RE.finditer(text)]


# A literal `<date>` left in a release line: GitHub renders it as an empty HTML tag. The usage
# form `recorded/<date>` in the eval READMEs names a folder pattern and is not a placeholder.
DATE_PLACEHOLDER_RE = re.compile(r"(?<!recorded/)<date>")


def date_placeholder_problems(root: Path) -> list[str]:
    """Each line of the published Markdown (the READMEs, CHANGELOG.md, docs/, every Markdown
    file under the plugin, the eval READMEs) that holds a literal <date>."""
    files = [root / "README.md", root / "CHANGELOG.md", *sorted((root / "docs").rglob("*.md")),
             *sorted((root / PLUGIN_DIR).rglob("*.md")), *sorted((root / "evals").glob("*/README.md"))]
    problems = []
    for md in files:
        if md.is_file():
            text = md.read_text(encoding="utf-8-sig")
            for m in DATE_PLACEHOLDER_RE.finditer(text):
                problems.append(f"{md.relative_to(root).as_posix()} line {text.count(chr(10), 0, m.start()) + 1} "
                                "has a literal <date> placeholder, which GitHub renders as an empty tag; "
                                "write the release date")
    return problems


def frontmatter(text: str):
    """Return the parsed frontmatter mapping, None if absent, or a str error."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        return f"frontmatter is not valid YAML: {str(exc).splitlines()[0]}"
    return data if isinstance(data, dict) else "frontmatter is not a mapping"


def _nonempty_str(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def check_skill(skill_md: Path) -> list[str]:
    d = skill_md.parent
    problems = []
    text = skill_md.read_text(encoding="utf-8-sig")
    fm = frontmatter(text)
    if fm is None:
        return [f"{d.name}: no frontmatter"]
    if isinstance(fm, str):
        return [f"{d.name}: {fm}"]
    name = fm.get("name")
    if not _nonempty_str(name):
        problems.append(f"{d.name}: name missing")
    elif name != d.name:
        problems.append(f"{d.name}: frontmatter name {name!r} != directory name")
    if not NAME_RE.match(d.name):
        problems.append(f"{d.name}: name must be lowercase a-z0-9 with single hyphens")
    if len(d.name) > NAME_MAX:
        problems.append(f"{d.name}: name longer than {NAME_MAX} chars")
    desc = fm.get("description")
    if not _nonempty_str(desc):
        problems.append(f"{d.name}: description missing or empty")
    elif len(" ".join(desc.split())) > DESCRIPTION_MAX:
        problems.append(f"{d.name}: description is {len(desc)} chars (max {DESCRIPTION_MAX})")
    problems += silent_run_problems(d)
    for md in sorted(d.rglob("*.md")):
        problems += bare_link_problems(md, f"{d.name}: {md.relative_to(d).as_posix()}")
    sidecar = d / "agents" / "openai.yaml"
    if sidecar.exists():
        try:
            meta = yaml.safe_load(sidecar.read_text(encoding="utf-8-sig"))
        except yaml.YAMLError as exc:
            return problems + [f"{d.name}: agents/openai.yaml is not valid YAML: {str(exc).splitlines()[0]}"]
        if not isinstance(meta, dict):
            return problems + [f"{d.name}: agents/openai.yaml is not a mapping"]
        interface = meta.get("interface")
        if interface is None:
            problems.append(f"{d.name}: agents/openai.yaml has no `interface` block "
                            "(display fields must sit under it)")
        elif not isinstance(interface, dict):
            problems.append(f"{d.name}: agents/openai.yaml `interface` is not a mapping")
        else:
            # The interface block is optional; once present, both display fields
            # must be filled (ChatGPT imports reject a half-filled block).
            for field in ("display_name", "short_description"):
                if not _nonempty_str(interface.get(field)):
                    problems.append(f"{d.name}: agents/openai.yaml interface.{field} missing or empty")
    return problems


ALLOWED_SKILL_ENTRIES = {"SKILL.md", "README.md", "LICENSE", "agents", "references", "scripts", "assets"}
LISTING_MIN_WORDS = 40
ICON_MIN_PX = 128


def _icon_size(svg: str):
    """Width and height from the root <svg> element's viewBox, or None when the file is not XML,
    the root is not <svg>, or the viewBox is not four finite numbers. Parsed as XML, so comments,
    lookalike attributes (data-viewBox) and a ">" inside a quoted value don't mislead it."""
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return None
    if root.tag.rsplit("}", 1)[-1] != "svg":
        return None
    parts = (root.get("viewBox") or "").replace(",", " ").split()
    try:
        numbers = [float(x) for x in parts]
    except ValueError:
        return None
    if len(numbers) != 4 or not all(math.isfinite(n) for n in numbers):
        return None
    return numbers[2], numbers[3]


FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")


def _strip_fences(text: str) -> str:
    """The text without its fenced code blocks. A fence opens on ``` or ~~~ at any indent (list
    items indent them) and closes on a line of at least as many of the same character; an unclosed
    fence runs to the end (CommonMark). A backtick opener whose rest holds a backtick is inline code."""
    kept: list[str] = []
    fence = None
    for line in text.splitlines():
        if fence is None:
            m = FENCE_OPEN_RE.match(line)
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
            else:
                kept.append(line)
        elif re.fullmatch(rf"[ \t]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", line):
            fence = None
    return "\n".join(kept)


def _load_json(path: Path, root: Path, problems: list[str]):
    rel = path.relative_to(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        problems.append(f"{rel}: missing")
        return None
    except (OSError, UnicodeDecodeError) as exc:
        problems.append(f"{rel}: cannot be read ({type(exc).__name__})")
        return None
    except json.JSONDecodeError as exc:
        problems.append(f"{rel}: not valid JSON ({exc.msg}, line {exc.lineno})")
        return None
    if not isinstance(data, dict):
        problems.append(f"{rel}: top level must be a JSON object")
        return None
    return data


JUNK = {".DS_Store"}


def _stray(folder: Path, allowed: set[str]) -> list[str]:
    """Names in folder that are neither allowed nor Finder junk. Hidden entries count: a stray
    .mcp.json or .evals/ would ship to every user like any other file."""
    return sorted(e.name for e in folder.iterdir() if e.name not in allowed and e.name not in JUNK)


def check_plugin(root: Path) -> list[str]:
    """Packaging checks: the plugin at PLUGIN_DIR uses the documented layout, and it
    holds only what users need."""
    problems: list[str] = []
    P = PLUGIN_DIR
    pr = root / P
    sk = pr / "skills"
    names = sorted(p.parent.name for p in sk.glob("*/SKILL.md"))
    claude = _load_json(pr / ".claude-plugin" / "plugin.json", root, problems)
    codex = _load_json(pr / ".codex-plugin" / "plugin.json", root, problems)
    market = _load_json(root / ".claude-plugin" / "marketplace.json", root, problems)
    if isinstance(claude, dict) and "skills" in claude:
        problems.append(f"{P}/.claude-plugin/plugin.json: remove the skills key; the directory and claude.ai "
                        "load skills only from skills/<name>/, and custom paths work in Claude Code alone")
    # "./skills/" is the form Codex's plugin docs scaffold; verified 2026-09-26 on Codex CLI 0.147
    # (installed from the branch into a fresh CODEX_HOME, all three skills in the prompt). A bare "./"
    # installs but loads nothing on that version.
    if isinstance(codex, dict) and codex.get("skills") != "./skills/":
        problems.append(f'{P}/.codex-plugin/plugin.json: skills must be "./skills/", not {codex.get("skills")!r}')
    versions = {}
    for rel, manifest in ((f"{P}/.claude-plugin/plugin.json", claude), (f"{P}/.codex-plugin/plugin.json", codex)):
        if isinstance(manifest, dict):
            if _nonempty_str(manifest.get("version")):
                versions[rel] = manifest["version"]
            else:
                problems.append(f"{rel}: version missing or empty")
    if len(set(versions.values())) > 1:
        problems.append(f"plugin version differs: {versions}")
    if isinstance(claude, dict) and isinstance(codex, dict) and claude.get("description") != codex.get("description"):
        problems.append("plugin.json description differs between .claude-plugin and .codex-plugin")
    if isinstance(market, dict):
        plugins = market.get("plugins", [])
        if not isinstance(plugins, list):
            problems.append(f".claude-plugin/marketplace.json: plugins must be a list, not {plugins!r}")
        else:
            sources = [p.get("source") for p in plugins if isinstance(p, dict)]
            if sources != [f"./{P}"]:
                problems.append(f'.claude-plugin/marketplace.json: plugin source {sources} must be ["./{P}"]')
    for stale in (".claude-plugin/plugin.json", ".codex-plugin", "skills"):
        if (root / stale).exists():
            problems.append(f"{stale}: left over from an earlier layout; the plugin lives in {P}/")
    if pr.is_dir():
        stray = _stray(pr, {"README.md", "LICENSE", "skills", ".claude-plugin", ".codex-plugin"})
        if stray:
            problems.append(f"{P}/: ships {stray}; the plugin folder holds only skills/, README.md, LICENSE "
                            "and the two manifest folders")
    for folder, allowed in ((".claude-plugin", {"plugin.json", "icon.svg"}), (".codex-plugin", {"plugin.json"})):
        if (pr / folder).is_dir():
            stray = _stray(pr / folder, allowed)
            if stray:
                problems.append(f"{P}/{folder}/: ships {stray}; it holds only {sorted(allowed)}")
    if sk.is_dir():
        stray = _stray(sk, set(names))
        if stray:
            problems.append(f"{P}/skills/: ships {stray}; it holds only skill folders, each with a SKILL.md")
    for n in names:
        extra = _stray(sk / n, ALLOWED_SKILL_ENTRIES)
        if extra:
            problems.append(f"{n}: ships {extra}; a skill folder holds only "
                            f"{sorted(ALLOWED_SKILL_ENTRIES)} (evals go under evals/{n}/)")
    readme = pr / "README.md"
    if not readme.is_file():
        problems.append(f"{P}/README.md: missing (it is the plugin listing's description)")
    else:
        words = len(_strip_fences(readme.read_text(encoding="utf-8-sig")).split())
        if words < LISTING_MIN_WORDS:
            problems.append(f"{P}/README.md: {words} words outside code blocks "
                            f"(the listing needs at least {LISTING_MIN_WORDS})")
        problems += bare_link_problems(readme, f"{P}/README.md")
    # The repository landing page and the docs it links to: what browsing agents read first.
    for md in [root / "README.md", *sorted((root / "docs").rglob("*.md"))]:
        if md.is_file():
            problems += bare_link_problems(md, md.relative_to(root).as_posix())
    problems += date_placeholder_problems(root)
    if not (pr / "LICENSE").is_file():
        problems.append(f"{P}/LICENSE: missing (the plugin folder must carry its own license)")
    icon = pr / ".claude-plugin" / "icon.svg"
    if not icon.is_file():
        problems.append(f"{P}/.claude-plugin/icon.svg: missing")
    else:
        size = _icon_size(icon.read_text(encoding="utf-8-sig"))
        if size is None:
            problems.append(f"{P}/.claude-plugin/icon.svg: no readable viewBox on the root <svg>, "
                            "so its size can't be checked")
        else:
            w, h = size
            if w != h or w < ICON_MIN_PX:
                problems.append(f"{P}/.claude-plugin/icon.svg: viewBox is {w:g}x{h:g}; "
                                f"the listing icon must be square and at least {ICON_MIN_PX} px")
    return problems


def main(root: Path = ROOT) -> int:
    skills = sorted((root / PLUGIN_DIR / "skills").glob("*/SKILL.md"))
    problems = [p for s in skills for p in check_skill(s)]
    if not skills:
        problems.append(f"no skills found under {root / PLUGIN_DIR / 'skills'}")
    for p in problems:
        print("FAIL", p)
    if not problems:
        print("OK", len(skills), "skill(s) valid")
    return 1 if problems else 0


def validate_all(root: Path = ROOT) -> int:
    code = main(root)
    problems = check_plugin(root)
    for p in problems:
        print("FAIL", p)
    if not problems:
        print("OK plugin packaging")
    return 1 if code or problems else 0


if __name__ == "__main__":
    sys.exit(validate_all(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT))
