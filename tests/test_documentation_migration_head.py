"""Documentation references to the current migration head match the code source of truth."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from app.core.database_policy import SCHEMA_REVISION

ROOT = Path(__file__).resolve().parents[1]
REVISION = r"\d{4}_[a-z0-9_]+"
HEAD_PATTERNS = (
    re.compile(rf"(?i)(?<![a-z])head\s*[:=]?\s*`?(?P<rev>{REVISION})`?"),
    re.compile(rf"(?i)(?:миграци\w*\s+до|до)\s+`?(?P<rev>{REVISION})`?"),
    re.compile(rf"(?i)миграции текущей реализации\s*:\s*[^\n]*?(?P<rev>{REVISION})"),
)
HISTORICAL_WORDS = re.compile(r"истори|history|архив", re.IGNORECASE)
DOCUMENTS = (
    "README.md",
    "docs/operations.md",
    "docs/02-program-description.md",
    "docs/data-model.md",
    "docs/releases.md",
    "docs/migration.md",
)


class Section:
    def __init__(self, level: int, title: str, historical: bool) -> None:
        self.level = level
        self.title = title
        self.historical = historical
        self.lines: list[str] = []


def markdown_sections(text: str) -> Iterator[Section]:
    """Yield sections preserving nested heading ancestry and historical markers."""
    stack: list[Section] = []
    for line in text.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not heading:
            if stack:
                stack[-1].lines.append(line)
            continue
        level = len(heading.group(1))
        title = heading.group(2).strip()
        yield from _completed_sections(stack, level)
        inherited = any(section.historical for section in stack)
        stack.append(Section(level, title, inherited or bool(HISTORICAL_WORDS.search(title))))
    yield from _completed_sections(stack, 0)


def _completed_sections(stack: list[Section], level: int) -> Iterator[Section]:
    while stack and stack[-1].level >= level:
        finished = stack.pop()
        finished.historical = finished.historical or _marked_historical(finished.lines)
        yield finished


def _marked_historical(lines: list[str]) -> bool:
    leading = "\n".join(line for line in lines[:6] if line.strip())
    return bool(HISTORICAL_WORDS.search(leading))


def _line_problems(relative: str, heading: str, line: str) -> list[str]:
    if HISTORICAL_WORDS.search(line):
        return []
    problems: list[str] = []
    for pattern in HEAD_PATTERNS:
        for match in pattern.finditer(line):
            revision = match.group("rev")
            if revision != SCHEMA_REVISION:
                problems.append(
                    f"{relative} [{heading}]: {revision} != {SCHEMA_REVISION}: {line.strip()}"
                )
    return problems


def _active_text(relative: str) -> str:
    sections = markdown_sections((ROOT / relative).read_text(encoding="utf-8"))
    return "\n".join(
        line for section in sections if not section.historical for line in section.lines
    )


def test_current_migration_head_is_the_alembic_head():
    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
    assert ScriptDirectory.from_config(cfg).get_heads() == [SCHEMA_REVISION]


@pytest.mark.parametrize("relative", DOCUMENTS)
def test_active_documentation_matches_the_current_head(relative):
    text = (ROOT / relative).read_text(encoding="utf-8")
    problems = [
        problem
        for section in markdown_sections(text)
        if not section.historical
        for line in section.lines
        for problem in _line_problems(relative, section.title, line)
    ]
    assert problems == []


@pytest.mark.parametrize("relative", ("README.md", "docs/operations.md", "docs/migration.md"))
def test_active_documentation_keeps_upgrade_head_as_primary_command(relative):
    assert "alembic upgrade head" in _active_text(relative)
