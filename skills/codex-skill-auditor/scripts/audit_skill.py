#!/usr/bin/env python3
"""Audit a Codex skill folder for common structural issues."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only in dependency-free environments
    yaml = None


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
DEFAULT_EXCLUDES = ("**/.git/**", "**/__pycache__/**", "**/.pytest_cache/**", "**/.ruff_cache/**")


@dataclass(frozen=True)
class Finding:
    rule_id: str
    severity: str
    path: str
    message: str
    line: int | None = None

    def sort_key(self) -> tuple[int, str, int, str]:
        order = {"critical": 0, "needs-work": 1, "polish": 2}
        return (order.get(self.severity, 9), self.path, self.line or 0, self.rule_id)


@dataclass(frozen=True)
class AuditConfig:
    ignored_rules: frozenset[str]
    exclude: tuple[str, ...]
    strict: bool


@dataclass
class SkillContext:
    skill_path: Path
    config: AuditConfig
    skill_file: Path
    skill_text: str = ""
    frontmatter: dict | None = None
    body: str = ""
    body_start_line: int = 1
    frontmatter_error: str | None = None


@dataclass(frozen=True)
class Rule:
    rule_id: str
    check: Callable[[SkillContext], Iterable[Finding]]


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def line_of(text: str, pattern: re.Pattern[str]) -> int | None:
    for index, line in enumerate(text.splitlines(), start=1):
        if pattern.search(line):
            return index
    return None


def is_excluded(path: Path, root: Path, patterns: tuple[str, ...]) -> bool:
    relative = rel(path, root)
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


def iter_files(ctx: SkillContext) -> Iterable[Path]:
    for path in ctx.skill_path.rglob("*"):
        if path.is_file() and not is_excluded(path, ctx.skill_path, ctx.config.exclude):
            yield path


def parse_frontmatter(text: str) -> tuple[dict | None, str, int, str | None]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, 1, "Missing YAML frontmatter."

    end_index = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_index = index
            break

    if end_index is None:
        return None, text, 1, "YAML frontmatter is not closed."

    raw = "\n".join(lines[1:end_index])
    if yaml is None:
        return None, "\n".join(lines[end_index + 1 :]), end_index + 2, "PyYAML is required to parse frontmatter. Install with: pip install PyYAML."

    try:
        parsed = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        return None, "\n".join(lines[end_index + 1 :]), end_index + 2, f"Invalid YAML frontmatter: {exc}."

    if not isinstance(parsed, dict):
        return None, "\n".join(lines[end_index + 1 :]), end_index + 2, "YAML frontmatter must be a mapping."

    return parsed, "\n".join(lines[end_index + 1 :]), end_index + 2, None


def load_config(skill_path: Path, config_path: Path | None, ignored_rules: list[str], strict: bool) -> AuditConfig:
    data: dict = {}
    resolved_config = config_path or find_config(skill_path)
    if resolved_config and resolved_config.exists():
        data = tomllib.loads(read_text(resolved_config))

    audit_data = data.get("audit", {}) if isinstance(data.get("audit", {}), dict) else {}
    config_ignored = audit_data.get("ignore", [])
    config_exclude = audit_data.get("exclude", [])

    if isinstance(config_ignored, str):
        config_ignored = [config_ignored]
    if isinstance(config_exclude, str):
        config_exclude = [config_exclude]

    return AuditConfig(
        ignored_rules=frozenset([*config_ignored, *ignored_rules]),
        exclude=tuple([*DEFAULT_EXCLUDES, *config_exclude]),
        strict=bool(audit_data.get("strict", False) or strict),
    )


def find_config(skill_path: Path) -> Path | None:
    candidates = [
        skill_path / ".skill-auditor.toml",
        skill_path.parent / ".skill-auditor.toml",
        skill_path.parents[1] / ".skill-auditor.toml" if len(skill_path.parents) > 1 else None,
    ]
    for candidate in candidates:
        if candidate and candidate.exists():
            return candidate
    return None


def finding(rule_id: str, severity: str, ctx: SkillContext, path: Path | str, message: str, line: int | None = None) -> Finding:
    location = rel(path, ctx.skill_path) if isinstance(path, Path) else path
    return Finding(rule_id, severity, location, message, line)


def check_skill_file_exists(ctx: SkillContext) -> Iterable[Finding]:
    if not ctx.skill_path.exists():
        yield Finding("skill-path-exists", "critical", str(ctx.skill_path), "Skill folder does not exist.")
    elif not ctx.skill_path.is_dir():
        yield Finding("skill-path-directory", "critical", str(ctx.skill_path), "Skill path is not a directory.")
    elif not ctx.skill_file.exists():
        yield finding("skill-md-required", "critical", ctx, ctx.skill_file, "Missing required SKILL.md.")


def check_frontmatter(ctx: SkillContext) -> Iterable[Finding]:
    if ctx.frontmatter_error:
        yield finding("frontmatter-valid-yaml", "critical", ctx, ctx.skill_file, ctx.frontmatter_error, 1)
        return

    metadata = ctx.frontmatter or {}
    for key in sorted(set(metadata) - FRONTMATTER_KEYS):
        yield finding("frontmatter-extra-key", "needs-work", ctx, ctx.skill_file, f"Unsupported frontmatter key: {key}.", 1)

    name = metadata.get("name", "")
    if not name:
        yield finding("frontmatter-name-required", "critical", ctx, ctx.skill_file, "Missing frontmatter field: name.", 1)
    elif not isinstance(name, str) or not NAME_RE.match(name):
        yield finding("frontmatter-name-format", "critical", ctx, ctx.skill_file, f"Invalid skill name: {name}.", 1)
    elif name != ctx.skill_path.name:
        yield finding("frontmatter-name-folder-match", "needs-work", ctx, ctx.skill_file, f"Skill name '{name}' does not match folder '{ctx.skill_path.name}'.", 1)

    description = metadata.get("description", "")
    if not description:
        yield finding("frontmatter-description-required", "critical", ctx, ctx.skill_file, "Missing frontmatter field: description.", 1)
    elif not isinstance(description, str):
        yield finding("frontmatter-description-string", "critical", ctx, ctx.skill_file, "Description must be a string.", 2)
    elif len(description.split()) < 18:
        yield finding("frontmatter-description-detail", "needs-work", ctx, ctx.skill_file, "Description is short; include capability and trigger conditions.", 2)
    elif "use when" not in description.lower() and "when" not in description.lower():
        yield finding("frontmatter-description-trigger", "needs-work", ctx, ctx.skill_file, "Description should include when Codex should use the skill.", 2)


def check_placeholders(ctx: SkillContext) -> Iterable[Finding]:
    if PLACEHOLDER_RE.search(ctx.skill_text):
        yield finding("skill-md-placeholders", "critical", ctx, ctx.skill_file, "Generated-template marker remains in SKILL.md.", line_of(ctx.skill_text, PLACEHOLDER_RE))

    for file_path in iter_files(ctx):
        if file_path == ctx.skill_file:
            continue
        try:
            content = read_text(file_path)
        except UnicodeDecodeError:
            continue
        if PLACEHOLDER_RE.search(content):
            yield finding("resource-placeholders", "needs-work", ctx, file_path, "Generated-template marker remains in resource file.", line_of(content, PLACEHOLDER_RE))


def check_body_size(ctx: SkillContext) -> Iterable[Finding]:
    if len(ctx.body.splitlines()) > 500:
        yield finding("skill-md-body-size", "needs-work", ctx, ctx.skill_file, "SKILL.md body is over 500 lines; move details into references.", ctx.body_start_line)


def check_repo_docs_inside_skill(ctx: SkillContext) -> Iterable[Finding]:
    for readme_name in ("README.md", "README.txt", "CHANGELOG.md", "INSTALLATION_GUIDE.md", "QUICK_REFERENCE.md"):
        path = ctx.skill_path / readme_name
        if path.exists():
            yield finding("repo-docs-outside-skill", "needs-work", ctx, path, "Repository-facing documentation should usually live outside the skill folder.")


def check_agents_openai_yaml(ctx: SkillContext) -> Iterable[Finding]:
    agents_file = ctx.skill_path / "agents" / "openai.yaml"
    if not agents_file.exists():
        yield finding("agents-openai-yaml-present", "polish", ctx, "agents/openai.yaml", "Consider adding UI metadata for marketplace-style listings.")
        return

    if yaml is None:
        yield finding("agents-openai-yaml-parseable", "critical", ctx, agents_file, "PyYAML is required to parse agents/openai.yaml.")
        return

    try:
        parsed = yaml.safe_load(read_text(agents_file)) or {}
    except yaml.YAMLError as exc:
        yield finding("agents-openai-yaml-parseable", "critical", ctx, agents_file, f"Invalid YAML: {exc}.", 1)
        return

    if not isinstance(parsed, dict) or not isinstance(parsed.get("interface"), dict):
        yield finding("agents-openai-yaml-interface", "needs-work", ctx, agents_file, "agents/openai.yaml should contain an interface mapping.", 1)
        return

    interface = parsed["interface"]
    for key in sorted(INTERFACE_KEYS - set(interface)):
        yield finding("agents-openai-yaml-interface-key", "polish", ctx, agents_file, f"interface.{key} is missing.")

    for key in INTERFACE_KEYS & set(interface):
        value = interface[key]
        if not isinstance(value, str) or not value.strip():
            yield finding("agents-openai-yaml-interface-value", "needs-work", ctx, agents_file, f"interface.{key} should be non-empty text.")


def check_resource_folders(ctx: SkillContext) -> Iterable[Finding]:
    for folder in ("scripts", "references", "assets"):
        folder_path = ctx.skill_path / folder
        if folder_path.exists() and not any(folder_path.iterdir()):
            yield finding("resource-folder-empty", "polish", ctx, folder_path, f"{folder}/ exists but is empty. Remove it or add useful resources.")


def check_python_scripts(ctx: SkillContext) -> Iterable[Finding]:
    scripts_dir = ctx.skill_path / "scripts"
    if not scripts_dir.exists():
        return

    for script in scripts_dir.rglob("*.py"):
        if is_excluded(script, ctx.skill_path, ctx.config.exclude):
            continue
        try:
            ast.parse(read_text(script), filename=str(script))
        except SyntaxError as exc:
            yield finding("script-python-syntax", "critical", ctx, script, f"Python syntax error: {exc.msg}.", exc.lineno)


RULES = (
    Rule("skill-file-exists", check_skill_file_exists),
    Rule("frontmatter", check_frontmatter),
    Rule("placeholders", check_placeholders),
    Rule("body-size", check_body_size),
    Rule("repo-docs", check_repo_docs_inside_skill),
    Rule("agents-openai-yaml", check_agents_openai_yaml),
    Rule("resource-folders", check_resource_folders),
    Rule("python-scripts", check_python_scripts),
)


def build_context(skill_path: Path, config: AuditConfig) -> SkillContext:
    skill_path = skill_path.resolve()
    skill_file = skill_path / "SKILL.md"
    ctx = SkillContext(skill_path=skill_path, config=config, skill_file=skill_file)

    if skill_file.exists():
        ctx.skill_text = read_text(skill_file)
        ctx.frontmatter, ctx.body, ctx.body_start_line, ctx.frontmatter_error = parse_frontmatter(ctx.skill_text)
    return ctx


def audit_skill(
    skill_path: Path,
    *,
    config_path: Path | None = None,
    ignored_rules: list[str] | None = None,
    strict: bool = False,
) -> list[Finding]:
    config = load_config(skill_path.resolve(), config_path, ignored_rules or [], strict)
    ctx = build_context(skill_path, config)

    findings: list[Finding] = []
    for rule in RULES:
        if rule.rule_id in config.ignored_rules:
            continue
        for item in rule.check(ctx):
            if item.rule_id not in config.ignored_rules:
                findings.append(item)

        if any(item.severity == "critical" and item.rule_id in {"skill-path-exists", "skill-path-directory", "skill-md-required"} for item in findings):
            break

    return sorted(findings, key=Finding.sort_key)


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
            lines.append(f"- `{location}` [{item.rule_id}]: {item.message}")
        lines.append("")
    return "\n".join(lines).rstrip()


def should_fail(findings: list[Finding], strict: bool) -> bool:
    failing = {"critical", "needs-work"} if strict else {"critical"}
    return any(item.severity in failing for item in findings)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a Codex skill folder.")
    parser.add_argument("skill_path", type=Path, help="Path to a skill folder containing SKILL.md")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero for needs-work findings as well as critical findings.")
    parser.add_argument("--ignore", action="append", default=[], metavar="RULE_ID", help="Ignore a rule or finding id. Can be passed more than once.")
    parser.add_argument("--config", type=Path, help="Path to a .skill-auditor.toml config file.")
    args = parser.parse_args()

    findings = audit_skill(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)
    if args.format == "json":
        print(json.dumps([asdict(item) for item in findings], indent=2))
    else:
        print(render_markdown(args.skill_path, findings))
    return 1 if should_fail(findings, load_config(args.skill_path.resolve(), args.config, args.ignore, args.strict).strict) else 0


if __name__ == "__main__":
    raise SystemExit(main())
