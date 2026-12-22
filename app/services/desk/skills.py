"""Domain skills: procedures the model loads only when it needs them (ADR 0110).

A skill is a folder in ``app/skills`` in the Agent Skills format: ``SKILL.md``
(frontmatter ``name`` and ``description``, then the procedure) and optional
``references/``. The prompt carries the name and description; ``load_skill``
returns the body, and a resource only when asked for. A skill grants nothing:
which tools exist, and what they accept, stays with ``DeskTools``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
HOME_VISITS = "domicilios"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    version: str
    body: str
    resources: dict[str, str]

    def __hash__(self) -> int:
        return hash((self.name, self.version))

    @property
    def ref(self) -> dict:
        """What the trace records: which procedure, which version."""
        return {"name": self.name, "version": self.version}


def read_skill(folder: Path) -> Skill:
    text = (folder / "SKILL.md").read_text(encoding="utf-8")
    _, header, body = text.split("---\n", 2)
    fields = {}
    for line in header.splitlines():
        key, colon, value = line.partition(":")
        if colon and value.strip():
            fields[key.strip()] = value.strip().strip('"')
    if fields.get("name") != folder.name or not fields.get("description"):
        raise ValueError(f"{folder.name}: SKILL.md needs its folder's name and a description")
    return Skill(
        name=fields["name"],
        description=fields["description"],
        version=fields.get("version", "0"),
        body=body.strip(),
        resources={
            path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8").strip()
            for path in sorted((folder / "references").glob("*.md"))
        },
    )


@cache
def catalog() -> dict[str, Skill]:
    return {path.parent.name: read_skill(path.parent) for path in SKILLS_DIR.glob("*/SKILL.md")}


def available(*, home_visits: bool) -> tuple[Skill, ...]:
    """The skills a laboratory's configuration allows."""
    return (catalog()[HOME_VISITS],) if home_visits else ()
