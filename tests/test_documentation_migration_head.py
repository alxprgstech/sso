"""Documentation references to the current migration head match the code source of truth."""

from __future__ import annotations

import re
from pathlib import Path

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


def markdown_sections(text: str):
    """Yield (heading, lines, historical) preserving nested heading ancestry."""
    stack: list[tuple[int, str, bool]] = []
    current: list[str] = []
    current_heading = ""
    current_historical = False

    def flush():
        return current_heading, list(current), current_historical

    sections = []
    for line in text.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            if current_heading or current:
                sections.append(flush())
            level = len(heading.group(1))
            title = heading.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            own_historical = bool(HISTORICAL_WORDS.search(title))
            inherited = any(item[2] for item in stack)
            stack.append((level, title, inherited or own_historical))
            current_heading = title
            current_historical = inherited or own_historical
            current = []
        else:
            current.append(line)
    if current_heading or current:
        sections.append(flush())

    for heading, lines, historical in sections:
        if not historical:
            leading = "\n".join(line for line in lines[:6] if line.strip())
            if HISTORICAL_WORDS.search(leading):
                historical = True
        yield heading, lines, historical


def test_current_migration_head_is_the_alembic_head():
    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
    assert ScriptDirectory.from_config(cfg).get_heads() == [SCHEMA_REVISION]


def test_active_documentation_uses_the_current_head_and_primary_upgrade_command():
    problems: list[str] = []
    for relative in DOCUMENTS:
        text = (ROOT / relative).read_text(encoding="utf-8")
        for heading, lines, historical in markdown_sections(text):
            if historical:
                continue
            for line in lines:
                if HISTORICAL_WORDS.search(line):
                    continue
                for pattern in HEAD_PATTERNS:
                    for match in pattern.finditer(line):
                        revision = match.group("rev")
                        if revision != SCHEMA_REVISION:
                            problems.append(
                                f"{relative} [{heading}]: {revision} != {SCHEMA_REVISION}: "
                                f"{line.strip()}"
                            )
    assert problems == []
    for relative in (
        "README.md",
        "docs/operations.md",
        "docs/migration.md",
    ):
        active = "\n".join(
            line
            for _, lines, historical in markdown_sections(
                (ROOT / relative).read_text(encoding="utf-8")
            )
            if not historical
            for line in lines
        )
        assert "alembic upgrade head" in active
