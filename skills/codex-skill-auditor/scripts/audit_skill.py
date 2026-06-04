#!/usr/bin/env python3
"""Audit a Codex skill folder for common structural issues."""

from __future__ import annotations

import argparse
import ast
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
PLACEHOLDER_TERMS = (
    "TO" + "DO",
    "FIX" + "ME",
    r"\[" + "TO" + "DO",
    r"\[" + "replace",
    "replace" + " this",
    "sample" + " text" + " here",
)
PLACEHOLDER_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:" + "|".join(PLACEHOLDER_TERMS) + r")(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
FRONTMATTER_KEYS = {"name", "description"}
INTERFACE_KEYS = {"display_name", "short_description", "default_prompt"}


@dataclass
class Finding:
    severity: str
    path: str
    message: str
    line: int | None = None

    def sort_key(self) -> tuple[int, str, int]:
        order = {"critical": 0, "needs-work": 1, "polish": 2}
        return (order.get(self.severity, 9), self.path, self.line or 0)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_frontmatter(text: str) -> tuple[dict[str, str], str, int]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, 1

    end_index = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_index = index
            break

    if end_index is None:
        return {}, text, 1

    data: dict[str, str] = {}
    for line in lines[1:end_index]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")

    body = "\n".join(lines[end_index + 1 :])
    return data, body, end_index + 2


def line_of(text: str, pattern: re.Pattern[str]) -> int | None:
    for index, line in enumerate(text.splitlines(), start=1):
        if pattern.search(line):
            return index
    return None


def iter_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            yield path


def audit_skill(skill_path: Path) -> list[Finding]:
    findings: list[Finding] = []
    skill_path = skill_path.resolve()
    skill_file = skill_path / "SKILL.md"

    if not skill_path.exists():
        return [Finding("critical", str(skill_path), "Skill folder does not exist.")]
    if not skill_path.is_dir():
        return [Finding("critical", str(skill_path), "Skill path is not a directory.")]
    if not skill_file.exists():
        return [Finding("critical", str(skill_file), "Missing required SKILL.md.")]

    text = read_text(skill_file)
    metadata, body, body_start_line = parse_frontmatter(text)

    if not metadata:
        findings.append(Finding("critical", rel(skill_file, skill_path), "Missing YAML frontmatter.", 1))
    else:
        for key in sorted(set(metadata) - FRONTMATTER_KEYS):
            findings.append(Finding("needs-work", rel(skill_file, skill_path), f"Unsupported frontmatter key: {key}.", 1))

        name = metadata.get("name", "")
        if not name:
            findings.append(Finding("critical", rel(skill_file, skill_path), "Missing frontmatter field: name.", 1))
        elif not NAME_RE.match(name):
            findings.append(Finding("critical", rel(skill_file, skill_path), f"Invalid skill name: {name}.", 1))
        elif name != skill_path.name:
            findings.append(Finding("needs-work", rel(skill_file, skill_path), f"Skill name '{name}' does not match folder '{skill_path.name}'.", 1))

        description = metadata.get("description", "")
        if not description:
            findings.append(Finding("critical", rel(skill_file, skill_path), "Missing frontmatter field: description.", 1))
        elif len(description.split()) < 18:
            findings.append(Finding("needs-work", rel(skill_file, skill_path), "Description is short; include capability and trigger conditions.", 2))
        elif "use when" not in description.lower() and "when" not in description.lower():
            findings.append(Finding("needs-work", rel(skill_file, skill_path), "Description should include when Codex should use the skill.", 2))

    if PLACEHOLDER_RE.search(text):
        findings.append(Finding("critical", rel(skill_file, skill_path), "Placeholder text remains in SKILL.md.", line_of(text, PLACEHOLDER_RE)))

    body_lines = body.splitlines()
    if len(body_lines) > 500:
        findings.append(Finding("needs-work", rel(skill_file, skill_path), "SKILL.md body is over 500 lines; move details into references.", body_start_line))

    for readme_name in ("README.md", "README.txt", "CHANGELOG.md", "INSTALLATION_GUIDE.md", "QUICK_REFERENCE.md"):
        if (skill_path / readme_name).exists():
            findings.append(Finding("needs-work", readme_name, "Repository-facing documentation should usually live outside the skill folder."))

    agents_file = skill_path / "agents" / "openai.yaml"
    if agents_file.exists():
        agents_text = read_text(agents_file)
        for key in INTERFACE_KEYS:
            if key not in agents_text:
                findings.append(Finding("polish", rel(agents_file, skill_path), f"agents/openai.yaml is missing interface.{key}."))
        if PLACEHOLDER_RE.search(agents_text):
            findings.append(Finding("needs-work", rel(agents_file, skill_path), "Placeholder text remains in agents/openai.yaml.", line_of(agents_text, PLACEHOLDER_RE)))
    else:
        findings.append(Finding("polish", "agents/openai.yaml", "Consider adding UI metadata for marketplace-style listings."))

    for folder in ("scripts", "references", "assets"):
        folder_path = skill_path / folder
        if folder_path.exists() and not any(folder_path.iterdir()):
            findings.append(Finding("polish", folder, f"{folder}/ exists but is empty. Remove it or add useful resources."))

    scripts_dir = skill_path / "scripts"
    if scripts_dir.exists():
        for script in scripts_dir.glob("*.py"):
            try:
                ast.parse(read_text(script), filename=str(script))
            except SyntaxError as exc:
                findings.append(Finding("critical", rel(script, skill_path), f"Python syntax error: {exc.msg}.", exc.lineno))

    for file_path in iter_files(skill_path):
        try:
            content = read_text(file_path)
        except UnicodeDecodeError:
            continue
        if PLACEHOLDER_RE.search(content) and file_path != skill_file:
            findings.append(Finding("needs-work", rel(file_path, skill_path), "Placeholder text remains in resource file.", line_of(content, PLACEHOLDER_RE)))

    return sorted(findings, key=Finding.sort_key)


def rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def render_markdown(skill_path: Path, findings: list[Finding]) -> str:
    lines = [f"# Audit: {skill_path}", ""]
    if not findings:
        lines.append("No issues found.")
        return "\n".join(lines)

    for severity in ("critical", "needs-work", "polish"):
        group = [item for item in findings if item.severity == severity]
        if not group:
            continue
        lines.append(f"## {severity}")
        for item in group:
            location = item.path if item.line is None else f"{item.path}:{item.line}"
            lines.append(f"- `{location}`: {item.message}")
        lines.append("")
    return "\n".join(lines).rstrip()


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a Codex skill folder.")
    parser.add_argument("skill_path", type=Path, help="Path to a skill folder containing SKILL.md")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()

    findings = audit_skill(args.skill_path)
    if args.format == "json":
        print(json.dumps([asdict(item) for item in findings], indent=2))
    else:
        print(render_markdown(args.skill_path, findings))
    return 1 if any(item.severity == "critical" for item in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
