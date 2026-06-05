#!/usr/bin/env python3
"""Audit a Codex skill folder for common structural issues."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import re
import itertools
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only in dependency-free environments
    yaml = None

__version__ = "0.2.0"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
PLACEHOLDER_TERMS = (
    "TODO",  # skill-auditor: ignore-line
    "FIXME",  # skill-auditor: ignore-line
    r"\[TODO",  # skill-auditor: ignore-line
    r"\[" + "replace",  # skill-auditor: ignore-line
    "replace" + " this",  # skill-auditor: ignore-line
    "sample" + " text" + " here",  # skill-auditor: ignore-line
    "待办",  # skill-auditor: ignore-line
    "请替换",  # skill-auditor: ignore-line
    "示例文本",  # skill-auditor: ignore-line
    "样例内容",  # skill-auditor: ignore-line
)
PLACEHOLDER_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:" + "|".join(PLACEHOLDER_TERMS) + r")(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
FRONTMATTER_KEYS = {"name", "description"}
INTERFACE_KEYS = {"display_name", "short_description", "default_prompt"}
DEFAULT_EXCLUDES = ("**/.git/**", "**/__pycache__/**", "**/.pytest_cache/**", "**/.ruff_cache/**")
DEFAULT_BODY_POLISH_LINES = 200
DEFAULT_BODY_NEEDS_WORK_LINES = 500
DEFAULT_DESCRIPTION_CONFLICT_THRESHOLD = 0.6
INTERNAL_LINK_RE = re.compile(r"\[[^\]]+\]\((?!https?://|mailto:|#)([^)]+)\)")
RESOURCE_REF_RE = re.compile(r"`((?:scripts|references|assets|agents)/[^`]+)`")
FATAL_RULE_IDS = {"skill-path-exists", "skill-path-directory", "skill-md-required"}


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
    body_polish_lines: int
    body_needs_work_lines: int
    description_conflict_threshold: float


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
    files: tuple[Path, ...] = ()


@dataclass(frozen=True)
class Rule:
    rule_id: str
    check: Callable[[SkillContext], Iterable[Finding]]


RULE_DOCS = {
    "frontmatter-description-trigger": (
        "The skill description should explain when Codex should use the skill, not only what it is.",
        "description: Validate files.",
        "description: Validate Codex or Claude skill folders. Use when reviewing SKILL.md, scripts, references, assets, or marketplace metadata before publishing.",
    ),
    "frontmatter-name-folder-match": (
        "The skill name in SKILL.md should match the folder name so installation and triggering stay predictable.",
        "Folder: pdf-auditor; frontmatter name: document-auditor",
        "Folder: pdf-auditor; frontmatter name: pdf-auditor",
    ),
    "repo-docs-outside-skill": (
        "Repository-facing docs add noise inside a skill folder. Put README and changelog files at repository root.",
        "skill-name/README.md",
        "README.md at repo root, skill-name/SKILL.md inside the skill folder",
    ),
    "broken-internal-link": (
        "References from SKILL.md to bundled scripts, references, assets, or relative markdown links should point to files that exist.",
        "Use `references/schema.md` when that file is absent.",
        "Use `references/review-checklist.md` and include that file in the skill folder.",
    ),
    "description-conflict": (
        "Two skills in the same collection have very similar trigger descriptions, which can make tool selection ambiguous.",
        "Two skills both say: Use when reviewing documents, files, and metadata.",
        "Make each description mention distinct file types, domains, or user intents.",
    ),
    "agents-openai-yaml-interface-key": (
        "OpenAI UI metadata should include display_name, short_description, and default_prompt.",
        "interface: { display_name: My Skill }",
        "interface: { display_name: My Skill, short_description: Audit skill folders, default_prompt: Audit this skill folder. }",
    ),
}


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def line_of(text: str, pattern: re.Pattern[str]) -> int | None:
    for index, line in enumerate(text.splitlines(), start=1):
        if "skill-auditor: ignore-line" in line:
            continue
        if pattern.search(line):
            return index
    return None


def has_match(text: str, pattern: re.Pattern[str]) -> bool:
    return line_of(text, pattern) is not None


def is_excluded(path: Path, root: Path, patterns: tuple[str, ...]) -> bool:
    relative = rel(path, root)
    return any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)


def iter_files(ctx: SkillContext) -> Iterable[Path]:
    return iter(ctx.files)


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
    body_polish_lines = int(audit_data.get("body_polish_lines", DEFAULT_BODY_POLISH_LINES))
    body_needs_work_lines = int(audit_data.get("body_needs_work_lines", DEFAULT_BODY_NEEDS_WORK_LINES))
    description_conflict_threshold = float(audit_data.get("description_conflict_threshold", DEFAULT_DESCRIPTION_CONFLICT_THRESHOLD))

    if isinstance(config_ignored, str):
        config_ignored = [config_ignored]
    if isinstance(config_exclude, str):
        config_exclude = [config_exclude]

    return AuditConfig(
        ignored_rules=frozenset([*config_ignored, *ignored_rules]),
        exclude=tuple([*DEFAULT_EXCLUDES, *config_exclude]),
        strict=bool(audit_data.get("strict", False) or strict),
        body_polish_lines=body_polish_lines,
        body_needs_work_lines=body_needs_work_lines,
        description_conflict_threshold=description_conflict_threshold,
    )


def find_config(skill_path: Path) -> Path | None:
    current = skill_path.resolve()
    if current.is_file():
        current = current.parent

    for directory in itertools.chain([current], current.parents):
        candidate = directory / ".skill-auditor.toml"
        if candidate.exists():
            return candidate
        if (directory / ".git").exists():
            break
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
    if has_match(ctx.skill_text, PLACEHOLDER_RE):
        yield finding("skill-md-placeholders", "critical", ctx, ctx.skill_file, "Generated-template marker remains in SKILL.md.", line_of(ctx.skill_text, PLACEHOLDER_RE))

    for file_path in iter_files(ctx):
        if file_path == ctx.skill_file:
            continue
        try:
            content = read_text(file_path)
        except UnicodeDecodeError:
            continue
        if has_match(content, PLACEHOLDER_RE):
            yield finding("resource-placeholders", "needs-work", ctx, file_path, "Generated-template marker remains in resource file.", line_of(content, PLACEHOLDER_RE))


def check_body_size(ctx: SkillContext) -> Iterable[Finding]:
    line_count = len(ctx.body.splitlines())
    if line_count > ctx.config.body_needs_work_lines:
        yield finding("skill-md-body-size", "needs-work", ctx, ctx.skill_file, f"SKILL.md body is over {ctx.config.body_needs_work_lines} lines; move details into references.", ctx.body_start_line)
    elif line_count > ctx.config.body_polish_lines:
        yield finding("skill-md-body-size-polish", "polish", ctx, ctx.skill_file, f"SKILL.md body is over {ctx.config.body_polish_lines} lines; consider moving detailed material into references.", ctx.body_start_line)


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

    short_description = interface.get("short_description")
    if isinstance(short_description, str) and len(short_description) > 80:
        yield finding("agents-openai-yaml-short-description-length", "polish", ctx, agents_file, "interface.short_description should stay concise, ideally 80 characters or fewer.")

    default_prompt = interface.get("default_prompt")
    if isinstance(default_prompt, str) and len(default_prompt.split()) < 5:
        yield finding("agents-openai-yaml-default-prompt-detail", "polish", ctx, agents_file, "interface.default_prompt is very short; include a concrete user-style task.")

    display_name = interface.get("display_name")
    skill_name = (ctx.frontmatter or {}).get("name", ctx.skill_path.name)
    if isinstance(display_name, str) and isinstance(skill_name, str):
        normalized_display = re.sub(r"[^a-z0-9]+", "-", display_name.lower()).strip("-")
        if normalized_display and skill_name not in normalized_display and normalized_display not in skill_name:
            yield finding("agents-openai-yaml-display-name-match", "polish", ctx, agents_file, "interface.display_name should be recognizably related to the skill name.")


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


def check_internal_links(ctx: SkillContext) -> Iterable[Finding]:
    if not ctx.skill_text:
        return

    candidates: list[tuple[str, int | None]] = []
    for match in INTERNAL_LINK_RE.finditer(ctx.skill_text):
        candidates.append((match.group(1).split("#", 1)[0], line_number_for_offset(ctx.skill_text, match.start(1))))
    for match in RESOURCE_REF_RE.finditer(ctx.skill_text):
        candidates.append((match.group(1).split("#", 1)[0], line_number_for_offset(ctx.skill_text, match.start(1))))

    for target, line in candidates:
        if not target or target.startswith(("./", "../")) and ".." in Path(target).parts:
            continue
        if target.startswith("path/to/") or target.endswith("/"):
            continue
        if not (ctx.skill_path / target).exists():
            yield finding("broken-internal-link", "needs-work", ctx, ctx.skill_file, f"Referenced bundled path does not exist: {target}.", line)


def line_number_for_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


RULES = (
    Rule("skill-file-exists", check_skill_file_exists),
    Rule("frontmatter", check_frontmatter),
    Rule("placeholders", check_placeholders),
    Rule("body-size", check_body_size),
    Rule("repo-docs", check_repo_docs_inside_skill),
    Rule("agents-openai-yaml", check_agents_openai_yaml),
    Rule("resource-folders", check_resource_folders),
    Rule("python-scripts", check_python_scripts),
    Rule("internal-links", check_internal_links),
)


def build_context(skill_path: Path, config: AuditConfig) -> SkillContext:
    skill_path = skill_path.resolve()
    skill_file = skill_path / "SKILL.md"
    ctx = SkillContext(skill_path=skill_path, config=config, skill_file=skill_file)

    if skill_path.exists() and skill_path.is_dir():
        ctx.files = tuple(path for path in skill_path.rglob("*") if path.is_file() and not is_excluded(path, skill_path, config.exclude))

    if skill_file.exists():
        ctx.skill_text = read_text(skill_file)
        ctx.frontmatter, ctx.body, ctx.body_start_line, ctx.frontmatter_error = parse_frontmatter(ctx.skill_text)
    return ctx


def audit_skill_with_config(
    skill_path: Path,
    *,
    config_path: Path | None = None,
    ignored_rules: list[str] | None = None,
    strict: bool = False,
) -> tuple[list[Finding], AuditConfig]:
    config = load_config(skill_path.resolve(), config_path, ignored_rules or [], strict)
    return audit_skill_with_resolved_config(skill_path, config), config


def audit_skill_with_resolved_config(skill_path: Path, config: AuditConfig) -> list[Finding]:
    ctx = build_context(skill_path, config)

    initial_findings = list(check_skill_file_exists(ctx))
    if any(item.rule_id in FATAL_RULE_IDS for item in initial_findings):
        return sorted(initial_findings, key=Finding.sort_key)

    findings: list[Finding] = initial_findings
    for rule in RULES:
        if rule.rule_id == "skill-file-exists" or rule.rule_id in config.ignored_rules:
            continue
        for item in rule.check(ctx):
            if item.rule_id not in config.ignored_rules:
                findings.append(item)

    return sorted(findings, key=Finding.sort_key)


def audit_skill(
    skill_path: Path,
    *,
    config_path: Path | None = None,
    ignored_rules: list[str] | None = None,
    strict: bool = False,
) -> list[Finding]:
    findings, _ = audit_skill_with_config(skill_path, config_path=config_path, ignored_rules=ignored_rules, strict=strict)
    return findings


def discover_skill_dirs(collection_path: Path) -> list[Path]:
    return sorted(path for path in collection_path.iterdir() if path.is_dir() and (path / "SKILL.md").exists())


def audit_collection(
    collection_path: Path,
    *,
    config_path: Path | None = None,
    ignored_rules: list[str] | None = None,
    strict: bool = False,
) -> tuple[list[Finding], AuditConfig]:
    config = load_config(collection_path.resolve(), config_path, ignored_rules or [], strict)
    findings: list[Finding] = []
    descriptions: list[tuple[Path, str]] = []

    for skill_dir in discover_skill_dirs(collection_path):
        skill_findings = audit_skill_with_resolved_config(skill_dir, config)
        for item in skill_findings:
            prefixed_path = f"{skill_dir.name}/{item.path}" if not Path(item.path).is_absolute() else item.path
            findings.append(Finding(item.rule_id, item.severity, prefixed_path, item.message, item.line))

        ctx = build_context(skill_dir, config)
        description = (ctx.frontmatter or {}).get("description")
        if isinstance(description, str):
            descriptions.append((skill_dir, description))

    for left, right in itertools.combinations(descriptions, 2):
        score = description_similarity(left[1], right[1])
        if score >= config.description_conflict_threshold:
            findings.append(
                Finding(
                    "description-conflict",
                    "needs-work",
                    f"{left[0].name}/SKILL.md",
                    f"Description overlaps with {right[0].name}/SKILL.md (similarity {score:.2f}); make trigger conditions more distinct.",
                    2,
                )
            )

    return sorted(findings, key=Finding.sort_key), config


def description_similarity(left: str, right: str) -> float:
    left_tokens = set(re.findall(r"[a-z0-9][a-z0-9_-]+", left.lower()))
    right_tokens = set(re.findall(r"[a-z0-9][a-z0-9_-]+", right.lower()))
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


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


def render_sarif(findings: list[Finding]) -> str:
    rules = {}
    for item in findings:
        rules.setdefault(
            item.rule_id,
            {
                "id": item.rule_id,
                "name": item.rule_id,
                "shortDescription": {"text": item.rule_id},
                "help": {"text": RULE_DOCS.get(item.rule_id, (item.message, "", ""))[0]},
            },
        )

    level_by_severity = {"critical": "error", "needs-work": "warning", "polish": "note"}
    sarif = {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "skill-auditor",
                        "informationUri": "https://github.com/xiaoshi-11111111/codex-skill-auditor",
                        "semanticVersion": __version__,
                        "rules": list(rules.values()),
                    }
                },
                "results": [
                    {
                        "ruleId": item.rule_id,
                        "level": level_by_severity.get(item.severity, "warning"),
                        "message": {"text": item.message},
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": item.path},
                                    "region": {"startLine": item.line or 1},
                                }
                            }
                        ],
                    }
                    for item in findings
                ],
            }
        ],
    }
    return json.dumps(sarif, indent=2)


def explain_rule(rule_id: str) -> str:
    doc = RULE_DOCS.get(rule_id)
    if not doc:
        known = ", ".join(sorted(RULE_DOCS))
        return f"Unknown rule id: {rule_id}\nKnown explainable rules: {known}"
    explanation, bad, good = doc
    return f"# {rule_id}\n\n{explanation}\n\nBad:\n{bad}\n\nGood:\n{good}"


def should_fail(findings: list[Finding], strict: bool) -> bool:
    failing = {"critical", "needs-work"} if strict else {"critical"}
    return any(item.severity in failing for item in findings)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a Codex skill folder.")
    parser.add_argument("skill_path", nargs="?", type=Path, help="Path to a skill folder containing SKILL.md")
    parser.add_argument("--format", choices=("markdown", "json", "sarif"), default="markdown")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero for needs-work findings as well as critical findings.")
    parser.add_argument("--ignore", action="append", default=[], metavar="RULE_ID", help="Ignore a rule or finding id. Can be passed more than once.")
    parser.add_argument("--config", type=Path, help="Path to a .skill-auditor.toml config file.")
    parser.add_argument("--collection", action="store_true", help="Treat skill_path as a directory containing multiple skill folders and check trigger conflicts.")
    parser.add_argument("--version", action="version", version=f"skill-auditor {__version__}")
    parser.add_argument("--explain", metavar="RULE_ID", help="Explain a rule id with bad and good examples, then exit.")
    args = parser.parse_args()

    if args.explain:
        print(explain_rule(args.explain))
        return 0 if args.explain in RULE_DOCS else 1

    if args.skill_path is None:
        parser.error("skill_path is required unless --explain is used")

    if yaml is None:
        print("PyYAML is required. Install it with: python -m pip install PyYAML", file=sys.stderr)
        return 2

    if args.collection:
        findings, config = audit_collection(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)
    else:
        findings, config = audit_skill_with_config(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)

    if args.format == "json":
        print(json.dumps([asdict(item) for item in findings], indent=2))
    elif args.format == "sarif":
        print(render_sarif(findings))
    else:
        print(render_markdown(args.skill_path, findings))
    return 1 if should_fail(findings, config.strict) else 0


if __name__ == "__main__":
    raise SystemExit(main())
