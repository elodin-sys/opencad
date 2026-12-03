"""`ARCHITECTURE.md` §11 against the package: every public name, class member and signature
documented, and nothing documented that the package does not have."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import opengrid
from opengrid import cad, intake


ROOT = Path(__file__).parents[1]
ARCHITECTURE = (ROOT / "ARCHITECTURE.md").read_text()
PYTHON_API = "## 11. Python API"
HEADING = re.compile(r"^### `(?P<name>[\w.]+)(?P<signature>\(.*\))?`$")
MEMBER = re.compile(r"^- `\.(?P<name>\w+)(?P<signature>\(.*?\))?`")
MODULES = {"intake": intake, "cad": cad}


def python_api_section() -> list[str]:
    """The lines of the Python API section, up to the next `## ` heading."""
    lines = ARCHITECTURE.splitlines()
    assert PYTHON_API in lines, f"missing section: {PYTHON_API}"
    section: list[str] = []
    for line in lines[lines.index(PYTHON_API) + 1 :]:
        if line.startswith("## "):
            break
        section.append(line)
    return section


def documented() -> dict[str, tuple[str | None, dict[str, str | None]]]:
    """Python headings (`### \\`name(signature)\\``) with their `- \\`.member\\`` lines."""
    entries: dict[str, tuple[str | None, dict[str, str | None]]] = {}
    current: dict[str, str | None] | None = None
    for line in python_api_section():
        if heading := HEADING.match(line):
            current = {}
            assert heading["name"] not in entries, f"documented twice: {heading['name']}"
            entries[heading["name"]] = (heading["signature"], current)
        elif (member := MEMBER.match(line)) and current is not None:
            current[member["name"]] = member["signature"]
    return entries


def public(module) -> dict[str, object]:
    if module is opengrid:
        return {name: getattr(opengrid, name) for name in opengrid.__all__}
    return {
        f"{module.__name__.rsplit('.', 1)[1]}.{name}": value
        for name, value in vars(module).items()
        if not name.startswith("_") and getattr(value, "__module__", None) == module.__name__
    }


def signature(value) -> str | None:
    """The call signature as documented: names, defaults and `*`; no `self`, `/` or annotations."""
    try:
        parameters = inspect.signature(value).parameters.values()
    except (TypeError, ValueError):
        return None
    parts: list[str] = []
    starred = False
    for parameter in parameters:
        if parameter.name == "self":
            continue
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            parts.append(f"*{parameter.name}")
            starred = True
            continue
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            parts.append(f"**{parameter.name}")
            continue
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY and not starred:
            parts.append("*")
            starred = True
        default = "" if parameter.default is inspect.Parameter.empty else f"={parameter.default!r}"
        parts.append(f"{parameter.name}{default}")
    return f"({', '.join(parts)})"


def members(cls: type) -> dict[str, object]:
    return {name: value for name, value in vars(cls).items() if not name.startswith("_")}


def test_every_public_name_is_documented_and_nothing_else() -> None:
    entries = documented()
    names = {**public(opengrid), **public(intake), **public(cad)}
    assert sorted(set(names) - set(entries)) == [], "undocumented: add them to ARCHITECTURE.md §11"
    assert sorted(set(entries) - set(names)) == [], "documented but not public"


def test_documented_signatures_and_members_are_the_codes() -> None:
    entries = documented()
    names = {**public(opengrid), **public(intake), **public(cad)}
    for name, value in names.items():
        documented_signature, documented_members = entries[name]
        if inspect.isclass(value):
            if documented_signature is not None:
                assert documented_signature == signature(value), name
            actual = members(value)
            assert sorted(set(actual) ^ set(documented_members)) == [], name
            for member, member_signature in documented_members.items():
                attribute = getattr(value, member)
                if member_signature is not None:
                    assert member_signature == signature(attribute), f"{name}.{member}"
                else:
                    assert not inspect.isroutine(attribute), f"{name}.{member} needs its signature"
        elif callable(value):
            assert documented_signature == signature(value), name
        else:
            assert documented_signature is None, name


def test_every_schema_is_documented() -> None:
    for path in sorted((ROOT / "schemas").glob("*.json")):
        assert f"`{path.name}`" in "\n".join(python_api_section()), path.name
