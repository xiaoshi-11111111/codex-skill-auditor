#!/usr/bin/env python3
"""Audit a Codex skill folder for common structural issues."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import itertools
import json
import os
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only in dependency-free environments
    yaml = None

__version__ = "0.3.0"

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
DEFAULT_FRONTMATTER_CHAR_LIMIT = 1024
DEFAULT_DESCRIPTION_CHAR_LIMIT = 500
INTERNAL_LINK_RE = re.compile(r"\[[^\]]+\]\((?!https?://|mailto:|#)([^)]+)\)")
RESOURCE_REF_RE = re.compile(r"`((?:scripts|references|assets|agents)/[^`]+)`")
FATAL_RULE_IDS = {"skill-path-exists", "skill-path-directory", "skill-md-required"}

# CSO (Claude Search Optimization) — description must describe "when", not "what/how"
# Process nouns that suggest the description is summarizing a workflow rather than a trigger condition.
WORKFLOW_PROCESS_TERMS = (
    "workflow",
    "process",
    "pipeline",
    "phases",
    "stages",
)
# Action verbs that, when used to describe the skill's own behavior, indicate workflow summarization.
WORKFLOW_ACTION_VERBS = (
    "dispatches",
    "executes",
    "produces",
    "generates",
    "orchestrates",
    "coordinates",
    "manages",
)
# Step connectors signal "first do X, then Y" — also a workflow summary signature.
WORKFLOW_STEP_CONNECTORS_RE = re.compile(
    r"\b(then|first|next|finally|afterward|afterwards)\b[, ]",
    re.IGNORECASE,
)
FIRST_PERSON_RE = re.compile(
    r"(?<![A-Za-z])(I|me|my|mine|we|us|our|ours)(?![A-Za-z])"
)
# Verb-first / active-voice naming. A name is acceptable if any token ends with -ing
# (creating-skills, condition-based-waiting) OR the first token is a known verb.
ACTIVE_VOICE_FIRST_VERBS = frozenset(
    {
        "use",
        "audit",
        "review",
        "create",
        "edit",
        "validate",
        "check",
        "build",
        "test",
        "run",
        "find",
        "list",
        "show",
        "make",
        "write",
        "read",
        "fix",
        "convert",
        "compile",
        "parse",
        "lint",
        "format",
        "render",
        "debug",
        "monitor",
        "watch",
        "deploy",
        "publish",
        "search",
        "filter",
        "generate",
        "translate",
        "summarize",
    }
)
# Anti-pattern / "when NOT to use" / common-mistakes headings — both English and Chinese.
ANTIPATTERN_HEADINGS_RE = re.compile(
    r"^#{1,6}\s+(common\s+mistakes|red\s+flags?|pitfalls|anti[-\s]?patterns?|"
    r"when\s+not\s+to\s+use|gotchas|caveats|常见错误|反模式|注意事项|易错点)\b",
    re.IGNORECASE | re.MULTILINE,
)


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
    frontmatter_char_limit: int = DEFAULT_FRONTMATTER_CHAR_LIMIT
    description_char_limit: int = DEFAULT_DESCRIPTION_CHAR_LIMIT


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
    "frontmatter-char-limit": (
        "agentskills.io specifies a 1024-character limit on the YAML frontmatter so it loads cheaply.",
        "name + multi-paragraph description = 1800 chars",
        "name + description compressed to ~600 chars; move detail into the SKILL.md body or references/.",
    ),
    "frontmatter-description-first-person": (
        "Description is injected into the system prompt at session start, so it must be third person.",
        "description: I help review Codex skill folders before publishing.",
        "description: Use when reviewing Codex skill folders before publishing.",
    ),
    "frontmatter-description-summarizes-workflow": (
        "Summarizing the workflow in the description causes agents to follow the description and skip "
        "the SKILL.md body. The description must describe *when* to trigger, not *what* the skill does.",
        "description: Use when executing plans - dispatches subagent per task with code review between tasks.",
        "description: Use when executing implementation plans with independent tasks in the current session.",
    ),
    "frontmatter-description-length": (
        "Keep description under ~500 characters so it loads cheaply into every conversation.",
        "description with 4 sentences and 700 characters listing every trigger.",
        "description with one tight 'Use when ...' sentence under 500 chars.",
    ),
    "frontmatter-name-active-voice": (
        "Verb-first / active-voice names trigger better. Use a known verb or any -ing token.",
        "skill-creation / async-test-helpers / pdf-toolkit",
        "creating-skills / waiting-on-conditions / auditing-pdfs",
    ),
    "skill-md-anti-patterns": (
        "Skills with explicit failure modes (Common Mistakes / Red Flags / When NOT to use) "
        "are measurably less susceptible to agent rationalization.",
        "Body lists only the happy path.",
        "Body includes a 'Common Mistakes' or 'When NOT to use' section near the end.",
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
    frontmatter_char_limit = int(audit_data.get("frontmatter_char_limit", DEFAULT_FRONTMATTER_CHAR_LIMIT))
    description_char_limit = int(audit_data.get("description_char_limit", DEFAULT_DESCRIPTION_CHAR_LIMIT))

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
        frontmatter_char_limit=frontmatter_char_limit,
        description_char_limit=description_char_limit,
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


def check_frontmatter_size(ctx: SkillContext) -> Iterable[Finding]:
    """agentskills.io spec: frontmatter total length should fit within 1024 chars."""
    raw = extract_raw_frontmatter(ctx.skill_text)
    if raw is None:
        return
    limit = ctx.config.frontmatter_char_limit
    if len(raw) > limit:
        yield finding(
            "frontmatter-char-limit",
            "needs-work",
            ctx,
            ctx.skill_file,
            f"Frontmatter is {len(raw)} characters; agentskills.io specifies a {limit}-character limit.",
            1,
        )


def check_description_cso(ctx: SkillContext) -> Iterable[Finding]:
    """Claude Search Optimization: description should describe *when*, not *what/how*.

    Detects three signals that the description is summarizing the skill's workflow,
    which empirically causes agents to follow the description instead of the SKILL.md body.
    """
    description = (ctx.frontmatter or {}).get("description")
    if not isinstance(description, str) or not description.strip():
        return

    lowered = description.lower()

    # Signal 1: first-person voice (description is system-prompt-injected; must be third person).
    if FIRST_PERSON_RE.search(description):
        yield finding(
            "frontmatter-description-first-person",
            "needs-work",
            ctx,
            ctx.skill_file,
            "Description uses first person; rewrite in third person (it is injected into the system prompt).",
            2,
        )

    # Signal 2: process nouns ("workflow", "process", "pipeline") — almost always summarizing.
    process_hits = [term for term in WORKFLOW_PROCESS_TERMS if re.search(rf"\b{term}\b", lowered)]
    if process_hits:
        yield finding(
            "frontmatter-description-summarizes-workflow",
            "needs-work",
            ctx,
            ctx.skill_file,
            (
                f"Description mentions {process_hits[0]!r}; describe trigger conditions, not the workflow. "
                "Agents will follow the description and skip the SKILL.md body."
            ),
            2,
        )
        return

    # Signal 3: two or more workflow action verbs in one description = workflow summary.
    verb_hits = [verb for verb in WORKFLOW_ACTION_VERBS if re.search(rf"\b{verb}\b", lowered)]
    if len(verb_hits) >= 2:
        yield finding(
            "frontmatter-description-summarizes-workflow",
            "needs-work",
            ctx,
            ctx.skill_file,
            (
                f"Description chains workflow verbs ({', '.join(verb_hits[:3])}); describe when to trigger, "
                "not what the skill does step by step."
            ),
            2,
        )
        return

    # Signal 4: step connectors ("then ... next ...") are also workflow signatures.
    if WORKFLOW_STEP_CONNECTORS_RE.search(description):
        yield finding(
            "frontmatter-description-summarizes-workflow",
            "polish",
            ctx,
            ctx.skill_file,
            "Description uses step connectors like 'then' or 'next'; consider replacing with trigger conditions.",
            2,
        )


def check_description_length(ctx: SkillContext) -> Iterable[Finding]:
    """Keep description under the configured character limit so it loads fast."""
    description = (ctx.frontmatter or {}).get("description")
    if not isinstance(description, str):
        return
    limit = ctx.config.description_char_limit
    if len(description) > limit:
        yield finding(
            "frontmatter-description-length",
            "polish",
            ctx,
            ctx.skill_file,
            f"Description is {len(description)} characters; keep under {limit} so agents load it cheaply.",
            2,
        )


def check_name_active_voice(ctx: SkillContext) -> Iterable[Finding]:
    """Verb-first / active-voice naming — Superpowers convention.

    Acceptable: any token ends with `ing`, OR the first token is a known verb.
    Otherwise the name reads as a noun (skill-creation, async-test-helpers) which
    has measurably worse trigger characteristics.
    """
    name = (ctx.frontmatter or {}).get("name")
    if not isinstance(name, str) or not name:
        return
    tokens = name.lower().split("-")
    has_gerund = any(token.endswith("ing") and len(token) > 4 for token in tokens)
    first_is_verb = tokens and tokens[0] in ACTIVE_VOICE_FIRST_VERBS
    if has_gerund or first_is_verb:
        return
    yield finding(
        "frontmatter-name-active-voice",
        "polish",
        ctx,
        ctx.skill_file,
        (
            f"Name '{name}' reads like a noun. Verb-first / -ing names trigger better "
            "(e.g. 'auditing-skills' instead of 'skill-auditor')."
        ),
        1,
    )


def check_anti_patterns_section(ctx: SkillContext) -> Iterable[Finding]:
    """Encourage at least one anti-pattern / red-flag / 'when NOT to use' section.

    Superpowers found that skills with explicit failure modes are less susceptible
    to agent rationalization. Only flag when the body is substantial enough that
    the omission is meaningful.
    """
    if not ctx.body:
        return
    line_count = len(ctx.body.splitlines())
    if line_count < 60:
        return
    if ANTIPATTERN_HEADINGS_RE.search(ctx.body):
        return
    yield finding(
        "skill-md-anti-patterns",
        "polish",
        ctx,
        ctx.skill_file,
        (
            "Consider adding a 'Common Mistakes', 'Red Flags', or 'When NOT to use' section. "
            "Explicit failure modes reduce agent rationalization."
        ),
        ctx.body_start_line,
    )


def extract_raw_frontmatter(text: str) -> str | None:
    """Return the YAML frontmatter body (between the --- fences) or None if absent."""
    if not text:
        return None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[1:index])
    return None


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
    Rule("frontmatter-size", check_frontmatter_size),
    Rule("description-cso", check_description_cso),
    Rule("description-length", check_description_length),
    Rule("name-active-voice", check_name_active_voice),
    Rule("placeholders", check_placeholders),
    Rule("body-size", check_body_size),
    Rule("anti-patterns", check_anti_patterns_section),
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


# ---------------------------------------------------------------------------
# Auto-fix
# ---------------------------------------------------------------------------

FIXABLE_RULE_IDS = frozenset(
    {
        "frontmatter-name-folder-match",
        "resource-folder-empty",
        "repo-docs-outside-skill",
    }
)


@dataclass
class FixResult:
    rule_id: str
    path: str
    action: str
    applied: bool
    detail: str = ""


def apply_fixes(
    skill_path: Path,
    findings: list[Finding],
    *,
    dry_run: bool = False,
) -> list[FixResult]:
    """Apply safe automatic fixes for a subset of rule violations.

    Only edits files that are clearly mechanical to fix. Anything that requires
    interpretation (e.g. rewriting a description) is left to the human.
    """
    results: list[FixResult] = []
    skill_path = skill_path.resolve()

    for item in findings:
        if item.rule_id not in FIXABLE_RULE_IDS:
            continue

        if item.rule_id == "frontmatter-name-folder-match":
            results.append(_fix_name_folder_match(skill_path, dry_run=dry_run))
        elif item.rule_id == "resource-folder-empty":
            results.append(_fix_resource_folder_empty(skill_path, item.path, dry_run=dry_run))
        elif item.rule_id == "repo-docs-outside-skill":
            results.append(_fix_repo_docs_outside_skill(skill_path, item.path, dry_run=dry_run))

    return results


def _fix_name_folder_match(skill_path: Path, *, dry_run: bool) -> FixResult:
    skill_file = skill_path / "SKILL.md"
    if not skill_file.exists():
        return FixResult("frontmatter-name-folder-match", "SKILL.md", "rewrite-name", False, "SKILL.md missing")
    text = skill_file.read_text(encoding="utf-8")
    new_text, n = re.subn(
        r"(?m)^(name:\s*)([^\n#]+)(\s*(?:#.*)?)$",
        lambda m: f"{m.group(1)}{skill_path.name}{m.group(3) or ''}",
        text,
        count=1,
    )
    if n == 0:
        return FixResult("frontmatter-name-folder-match", "SKILL.md", "rewrite-name", False, "name field not found")
    if not dry_run:
        skill_file.write_text(new_text, encoding="utf-8")
    return FixResult(
        "frontmatter-name-folder-match",
        "SKILL.md",
        "rewrite-name",
        True,
        f"name -> {skill_path.name}",
    )


def _fix_resource_folder_empty(skill_path: Path, rel_path: str, *, dry_run: bool) -> FixResult:
    target = skill_path / rel_path
    if not target.exists():
        return FixResult("resource-folder-empty", rel_path, "rmdir", False, "already gone")
    try:
        if not any(target.iterdir()):
            if not dry_run:
                target.rmdir()
            return FixResult("resource-folder-empty", rel_path, "rmdir", True, "")
    except OSError as exc:
        return FixResult("resource-folder-empty", rel_path, "rmdir", False, str(exc))
    return FixResult("resource-folder-empty", rel_path, "rmdir", False, "not empty")


def _fix_repo_docs_outside_skill(skill_path: Path, rel_path: str, *, dry_run: bool) -> FixResult:
    source = skill_path / rel_path
    if not source.exists():
        return FixResult("repo-docs-outside-skill", rel_path, "move", False, "missing")
    parent = skill_path.parent
    destination = parent / source.name
    if destination.exists():
        return FixResult(
            "repo-docs-outside-skill",
            rel_path,
            "move",
            False,
            f"destination {destination.name} already exists at parent",
        )
    if not dry_run:
        shutil.move(str(source), str(destination))
    return FixResult("repo-docs-outside-skill", rel_path, "move", True, f"moved to ../{source.name}")


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

ANSI_COLORS = {
    "critical": "31",  # red
    "needs-work": "33",  # yellow
    "polish": "34",  # blue
    "bold": "1",
    "dim": "2",
    "reset": "0",
}


def color_enabled(force: bool | None) -> bool:
    if force is True:
        return True
    if force is False:
        return False
    if os.environ.get("NO_COLOR"):
        return False
    if not hasattr(sys.stdout, "isatty"):
        return False
    return sys.stdout.isatty()


def _wrap(text: str, code: str, enable: bool) -> str:
    if not enable:
        return text
    return f"\033[{code}m{text}\033[0m"


def render_ansi(skill_path: Path, findings: list[Finding], *, color: bool = True) -> str:
    bold = lambda s: _wrap(s, ANSI_COLORS["bold"], color)
    dim = lambda s: _wrap(s, ANSI_COLORS["dim"], color)
    header = bold(f"# Audit: {skill_path}")
    if not findings:
        return f"{header}\n\n{_wrap('✓ No issues found.', ANSI_COLORS['polish'], color)}"

    counts = {"critical": 0, "needs-work": 0, "polish": 0}
    for item in findings:
        counts[item.severity] = counts.get(item.severity, 0) + 1
    summary_parts = []
    for sev in ("critical", "needs-work", "polish"):
        if counts.get(sev):
            summary_parts.append(_wrap(f"{counts[sev]} {sev}", ANSI_COLORS[sev], color))
    summary = "  ".join(summary_parts)

    lines = [header, "", summary, ""]
    badges = {"critical": "✗", "needs-work": "!", "polish": "·"}
    for severity in ("critical", "needs-work", "polish"):
        group = [f for f in findings if f.severity == severity]
        if not group:
            continue
        lines.append(bold(_wrap(f"## {severity}", ANSI_COLORS[severity], color)))
        for item in group:
            location = item.path if item.line is None else f"{item.path}:{item.line}"
            badge = _wrap(badges.get(severity, "-"), ANSI_COLORS[severity], color)
            rid = dim(f"[{item.rule_id}]")
            lines.append(f"  {badge} {location} {rid}")
            lines.append(f"     {item.message}")
            if item.rule_id in FIXABLE_RULE_IDS:
                lines.append(dim("     💡 csa fix " + str(skill_path) + "  # 可自动修复"))
            if item.rule_id in RULE_DOCS:
                lines.append(dim(f"     ↳ csa explain {item.rule_id}"))
        lines.append("")
    return "\n".join(lines).rstrip()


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
    fixable = " (auto-fixable with --fix)" if rule_id in FIXABLE_RULE_IDS else ""
    return f"# {rule_id}{fixable}\n\n{explanation}\n\nBad:\n{bad}\n\nGood:\n{good}"


# ---------------------------------------------------------------------------
# `csa rules` / `csa doctor` / `csa init`
# ---------------------------------------------------------------------------

RULE_TAGS = {
    "skill-md-required": ("structure", "critical"),
    "skill-path-exists": ("structure", "critical"),
    "skill-path-directory": ("structure", "critical"),
    "frontmatter-valid-yaml": ("frontmatter", "critical"),
    "frontmatter-name-required": ("frontmatter", "critical"),
    "frontmatter-name-format": ("frontmatter", "critical"),
    "frontmatter-name-folder-match": ("frontmatter", "fixable"),
    "frontmatter-extra-key": ("frontmatter",),
    "frontmatter-description-required": ("frontmatter", "critical"),
    "frontmatter-description-string": ("frontmatter", "critical"),
    "frontmatter-description-detail": ("frontmatter",),
    "frontmatter-description-trigger": ("frontmatter", "cso"),
    "frontmatter-description-first-person": ("frontmatter", "cso"),
    "frontmatter-description-summarizes-workflow": ("frontmatter", "cso"),
    "frontmatter-description-length": ("frontmatter", "cso"),
    "frontmatter-name-active-voice": ("frontmatter", "cso"),
    "frontmatter-char-limit": ("frontmatter", "spec"),
    "skill-md-placeholders": ("content", "critical"),
    "resource-placeholders": ("content",),
    "skill-md-body-size": ("content",),
    "skill-md-body-size-polish": ("content",),
    "skill-md-anti-patterns": ("content", "quality"),
    "repo-docs-outside-skill": ("layout", "fixable"),
    "agents-openai-yaml-present": ("openai",),
    "agents-openai-yaml-parseable": ("openai", "critical"),
    "agents-openai-yaml-interface": ("openai",),
    "agents-openai-yaml-interface-key": ("openai",),
    "agents-openai-yaml-interface-value": ("openai",),
    "agents-openai-yaml-short-description-length": ("openai",),
    "agents-openai-yaml-default-prompt-detail": ("openai",),
    "agents-openai-yaml-display-name-match": ("openai",),
    "resource-folder-empty": ("layout", "fixable"),
    "script-python-syntax": ("scripts", "critical"),
    "broken-internal-link": ("content",),
    "description-conflict": ("collection",),
}


def list_rules(tag: str | None = None) -> str:
    """Return a tabular listing of every known rule id grouped by category."""
    rows = []
    for rule_id, tags in sorted(RULE_TAGS.items()):
        if tag and tag not in tags:
            continue
        doc = RULE_DOCS.get(rule_id, ("", "", ""))[0]
        flags = ",".join(t for t in tags if t in {"critical", "fixable", "cso", "spec", "quality"})
        rows.append((rule_id, flags, doc[:80]))
    if not rows:
        return f"No rules match tag {tag!r}."
    rule_w = max(len(r[0]) for r in rows)
    flag_w = max(len(r[1]) for r in rows) if rows else 0
    out = ["{:<{rw}}  {:<{fw}}  {}".format("rule id", "flags", "description", rw=rule_w, fw=flag_w)]
    out.append("-" * (rule_w + flag_w + 50))
    for rule_id, flags, doc in rows:
        out.append("{:<{rw}}  {:<{fw}}  {}".format(rule_id, flags, doc, rw=rule_w, fw=flag_w))
    out.append("")
    out.append(
        f"{len(rows)} rules. Tags: critical, fixable, cso, spec, quality, frontmatter, "
        "content, layout, openai, scripts, collection."
    )
    return "\n".join(out)


def run_doctor() -> str:
    """Diagnose the local environment in one shot — mirrors brew/git/cargo doctor."""
    lines = [f"# skill-auditor doctor (v{__version__})", ""]

    py = sys.version.split()[0]
    py_ok = sys.version_info >= (3, 11)
    lines.append(("✓ " if py_ok else "✗ ") + f"Python {py} (requires >= 3.11)")

    if yaml is not None:
        version = getattr(yaml, "__version__", "?")
        lines.append(f"✓ PyYAML {version}")
    else:
        lines.append("✗ PyYAML missing — install with `pip install PyYAML`")

    cwd = Path.cwd()
    config = find_config(cwd)
    if config:
        lines.append(f"✓ config: {config}")
    else:
        lines.append(f"· no .skill-auditor.toml found above {cwd}")

    skills_root = cwd / "skills"
    if skills_root.exists():
        skill_dirs = discover_skill_dirs(skills_root)
        lines.append(f"✓ skills/ contains {len(skill_dirs)} skill folder(s)")
        for path in skill_dirs:
            lines.append(f"    - {path.name}")
    else:
        lines.append("· no skills/ directory at cwd (that's fine if you audit individual folders)")

    lines.append("")
    lines.append("Rule inventory:")
    lines.append(f"  total:    {len(RULE_TAGS)} rules")
    lines.append(f"  fixable:  {len(FIXABLE_RULE_IDS)} (try --fix)")
    lines.append(f"  cso:      {sum(1 for tags in RULE_TAGS.values() if 'cso' in tags)}")
    lines.append("")
    lines.append("Common commands:")
    lines.append("  csa skills/my-skill              audit one skill")
    lines.append("  csa skills --collection          audit a collection and detect overlaps")
    lines.append("  csa skills/my-skill --fix        apply safe automatic fixes")
    lines.append("  csa rules                        list every rule id")
    lines.append("  csa explain <rule-id>            show BAD/GOOD examples for a rule")
    lines.append("  csa init my-new-skill            scaffold a new skill folder")
    return "\n".join(lines)


SKILL_INIT_TEMPLATE = """\
---
name: {name}
description: Use when [describe the trigger conditions, file types, or user intents that should activate this skill in third person].
---

# {title}

## Overview

One or two sentences: what this skill is for and the core principle behind it.

## When to Use

- Triggering symptom or context
- Another concrete trigger
- When NOT to use (so the agent does not over-trigger)

## Quick Start

```bash
# the simplest possible invocation
```

## Workflow

1. Step one — what to do.
2. Step two — what to verify.
3. Step three — when to stop.

## Common Mistakes

- Pitfall #1 and the fix.
- Pitfall #2 and the fix.

## References

- `references/checklist.md` when a manual checklist is needed.
"""

SKILL_INIT_AGENTS_YAML = """\
interface:
  display_name: {title}
  short_description: {short_description}
  default_prompt: {default_prompt}
"""


def run_init(target: Path, *, force: bool = False) -> str:
    """Scaffold a new skill folder."""
    target = target.resolve()
    if target.exists() and any(target.iterdir()) and not force:
        return f"✗ {target} already exists and is not empty. Pass --force to overwrite."
    target.mkdir(parents=True, exist_ok=True)
    name = target.name
    title = " ".join(part.capitalize() for part in name.replace("_", "-").split("-"))

    skill_md = target / "SKILL.md"
    skill_md.write_text(SKILL_INIT_TEMPLATE.format(name=name, title=title), encoding="utf-8")

    agents_dir = target / "agents"
    agents_dir.mkdir(exist_ok=True)
    (agents_dir / "openai.yaml").write_text(
        SKILL_INIT_AGENTS_YAML.format(
            title=title,
            short_description=f"What {title} does in one short line.",
            default_prompt=f"Help me use {title}.",
        ),
        encoding="utf-8",
    )

    (target / "references").mkdir(exist_ok=True)
    (target / "scripts").mkdir(exist_ok=True)

    return "\n".join(
        [
            f"✓ Scaffolded skill at {target}",
            f"  - {skill_md.relative_to(target.parent)}",
            f"  - {(agents_dir / 'openai.yaml').relative_to(target.parent)}",
            "  - references/  (add .md files here)",
            "  - scripts/     (add executable helpers here)",
            "",
            f"Next: edit {skill_md.name} (replace the description placeholder),",
            f"then run `csa {target}` to validate.",
        ]
    )


def should_fail(findings: list[Finding], strict: bool) -> bool:
    failing = {"critical", "needs-work"} if strict else {"critical"}
    return any(item.severity in failing for item in findings)


SUBCOMMANDS = {"audit", "explain", "doctor", "init", "rules", "fix"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skill-auditor",
        description="Audit Codex / Claude-style skill folders for trigger quality, structure, and metadata hygiene.",
    )
    parser.add_argument("skill_path", nargs="?", type=Path, help="Path to a skill folder containing SKILL.md, or a collection root.")
    parser.add_argument("--format", choices=("markdown", "json", "sarif", "ansi"), default=None,
                        help="Output format. Default: ansi when stdout is a tty, markdown otherwise.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero for needs-work findings as well as critical findings.")
    parser.add_argument("--ignore", action="append", default=[], metavar="RULE_ID", help="Ignore a rule or finding id. Can be passed more than once.")
    parser.add_argument("--config", type=Path, help="Path to a .skill-auditor.toml config file.")
    parser.add_argument("--collection", action="store_true", help="Treat skill_path as a directory containing multiple skill folders and check trigger conflicts.")
    parser.add_argument("--fix", action="store_true", help="Apply safe automatic fixes (mutates files). See `csa rules --tag=fixable`.")
    parser.add_argument("--fix-dry-run", action="store_true", help="Preview fixes without writing.")
    parser.add_argument("--color", dest="color", action="store_true", default=None, help="Force colored ANSI output.")
    parser.add_argument("--no-color", dest="color", action="store_false", help="Disable colored output (honors NO_COLOR env var by default).")
    parser.add_argument("--version", action="version", version=f"skill-auditor {__version__}")
    parser.add_argument("--explain", metavar="RULE_ID", help="Explain a rule id with bad and good examples, then exit.")
    parser.add_argument("--list-rules", action="store_true", help="List every known rule id and exit.")
    parser.add_argument("--tag", metavar="TAG", help="Filter --list-rules by tag (critical, fixable, cso, spec, quality, ...).")
    return parser


def _run_audit(args: argparse.Namespace) -> int:
    if args.skill_path is None:
        print("skill_path is required for audit. Try `csa --help` or `csa doctor`.", file=sys.stderr)
        return 2

    if yaml is None:
        print("PyYAML is required. Install it with: python -m pip install PyYAML", file=sys.stderr)
        return 2

    if args.collection:
        findings, config = audit_collection(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)
    else:
        findings, config = audit_skill_with_config(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)

    if args.fix or args.fix_dry_run:
        if args.collection:
            print("--fix is not supported with --collection (run each skill separately).", file=sys.stderr)
            return 2
        results = apply_fixes(args.skill_path, findings, dry_run=args.fix_dry_run)
        for r in results:
            verb = "would" if args.fix_dry_run else "did"
            status = "✓" if r.applied else "·"
            detail = f" — {r.detail}" if r.detail else ""
            print(f"{status} {verb} {r.action:>13}  {r.path}{detail}")
        if not args.fix_dry_run and any(r.applied for r in results):
            # Re-audit after fixes so the exit code reflects post-fix state.
            if args.collection:
                findings, config = audit_collection(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)
            else:
                findings, config = audit_skill_with_config(args.skill_path, config_path=args.config, ignored_rules=args.ignore, strict=args.strict)
            print()

    fmt = args.format
    if fmt is None:
        fmt = "ansi" if color_enabled(args.color) else "markdown"

    if fmt == "json":
        print(json.dumps([asdict(item) for item in findings], indent=2))
    elif fmt == "sarif":
        print(render_sarif(findings))
    elif fmt == "ansi":
        print(render_ansi(args.skill_path, findings, color=color_enabled(args.color)))
    else:
        print(render_markdown(args.skill_path, findings))
    return 1 if should_fail(findings, config.strict) else 0


def main(argv: list[str] | None = None) -> int:
    # On Windows + cp936 the default stdout cannot encode ✓ ✗ ↳ → reconfigure to utf-8.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # pragma: no cover
                pass
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # Subcommand dispatch: `csa <command> ...`. Bare `csa <path>` still works.
    if raw_argv and raw_argv[0] in SUBCOMMANDS:
        cmd = raw_argv[0]
        rest = raw_argv[1:]
        if cmd == "doctor":
            print(run_doctor())
            return 0
        if cmd == "rules":
            sub = argparse.ArgumentParser(prog="csa rules")
            sub.add_argument("--tag", help="Filter rules by tag.")
            ns = sub.parse_args(rest)
            print(list_rules(ns.tag))
            return 0
        if cmd == "explain":
            if not rest:
                print("Usage: csa explain <rule-id>", file=sys.stderr)
                return 2
            print(explain_rule(rest[0]))
            return 0 if rest[0] in RULE_DOCS else 1
        if cmd == "init":
            sub = argparse.ArgumentParser(prog="csa init")
            sub.add_argument("target", type=Path)
            sub.add_argument("--force", action="store_true")
            ns = sub.parse_args(rest)
            print(run_init(ns.target, force=ns.force))
            return 0
        if cmd == "fix":
            raw_argv = ["audit", *rest, "--fix"]  # fall through to audit with --fix
            raw_argv = raw_argv[1:]
        if cmd == "audit":
            raw_argv = rest

    parser = build_parser()
    args = parser.parse_args(raw_argv)

    if args.list_rules:
        print(list_rules(args.tag))
        return 0
    if args.explain:
        print(explain_rule(args.explain))
        return 0 if args.explain in RULE_DOCS else 1

    return _run_audit(args)


if __name__ == "__main__":
    raise SystemExit(main())
