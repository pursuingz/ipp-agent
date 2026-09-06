"""Keep the published user documentation navigable and aligned across languages."""
from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[1]
READMES = ("README.md", "README_FR.md", "README_CN.md")
GUIDES = ("docs/GUIDE.en.md", "docs/GUIDE.fr.md", "docs/GUIDE.zh-CN.md")
PUBLIC_DOCS = {*READMES, *GUIDES, "AGENTS.md", "docs/reload-after-code-changes.md"}


def _text(name):
    return (ROOT / name).read_text(encoding="utf-8")


def _commands(text):
    commands = []
    for block in re.findall(r"^```(?:bash|powershell)\s*\n(.*?)^```", text, re.M | re.S):
        for line in block.splitlines():
            line = re.split(r"\s+#", line, maxsplit=1)[0].strip()
            if line and not line.startswith("#"):
                commands.append(line)
    return commands


@pytest.mark.parametrize("name", READMES + GUIDES)
def test_user_docs_have_published_links_and_balanced_fences(name):
    text = _text(name)
    assert len(re.findall(r"^```", text, re.M)) % 2 == 0
    assert not re.search(r"README_EN\.md|CLAUDE\.md|ACCEPTANCE-WINDOWS|docs/superpowers", text)
    for target in re.findall(r"\[[^\]\n]+\]\(([^)\n]+)\)", text):
        if "://" in target or target.startswith("#"):
            continue
        destination = ((ROOT / name).parent / target.split("#", 1)[0]).resolve()
        assert destination.is_file(), (name, target)
        assert destination.relative_to(ROOT).as_posix() in PUBLIC_DOCS, (name, target)


@pytest.mark.parametrize("names", [READMES, GUIDES])
def test_languages_have_identical_operational_commands(names):
    expected = _commands(_text(names[0]))
    assert expected
    for name in names[1:]:
        assert _commands(_text(name)) == expected, name


def test_guides_cover_the_same_numbered_sections():
    expected = re.findall(r"^#{2,3} (\d+(?:\.\d+)?)(?:\.|\s)", _text(GUIDES[0]), re.M)
    assert len(re.findall(r"^## \d+\.", _text(GUIDES[0]), re.M)) == 11
    for name in GUIDES[1:]:
        assert re.findall(r"^#{2,3} (\d+(?:\.\d+)?)(?:\.|\s)", _text(name), re.M) == expected


@pytest.mark.parametrize("readme,guide", zip(READMES, GUIDES))
def test_readme_links_to_its_language_guide(readme, guide):
    assert f"]({guide})" in _text(readme)


def test_markdown_allowlist_is_explicit():
    patterns = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "*.md" in patterns
    for name in PUBLIC_DOCS:
        assert f"!/{name}" in patterns
    assert "!/telecom_agent/sjtu_templates/**/*.md" in patterns
