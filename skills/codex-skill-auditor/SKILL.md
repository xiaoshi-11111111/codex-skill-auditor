---
name: codex-skill-auditor
description: Audit and improve Codex skill folders. Use when reviewing, publishing, refactoring, or validating a skill repository that contains SKILL.md, agents/openai.yaml, scripts, references, or assets; helps check metadata, trigger descriptions, progressive disclosure, resource hygiene, deterministic scripts, and open-source readiness.
---

# Codex Skill Auditor

## Overview

Use this skill to review a Codex or Claude-style skill folder before publishing, sharing, or installing it. Focus on whether the skill is easy for another AI coding agent to trigger, load, execute, and maintain.

## Quick Start

1. Locate the skill folder that contains `SKILL.md`.
2. Run the bundled auditor:

```bash
python scripts/audit_skill.py path/to/skill --format markdown
```

3. If PyYAML is missing, install it in the active Python environment:

```bash
python -m pip install PyYAML
```

4. Read the auditor output first, then inspect the relevant files manually.
5. Apply focused edits and rerun the auditor until only acceptable polish items remain.

For installed usage, prefer:

```bash
csa path/to/skill --strict
```

## Review Workflow

### 1. Metadata

Check `SKILL.md` frontmatter:

- `name` must match the folder name and use lowercase letters, digits, and hyphens.
- `description` must say what the skill does and when to use it.
- Avoid extra frontmatter keys unless the host platform explicitly supports them.
- Remove generated-template markers and example scaffolding.

### 2. Progressive Disclosure

Keep `SKILL.md` concise and procedural. Move long reference material into `references/` and mention when Codex should read each reference.

Prefer:

- Short workflow steps.
- Concrete command examples.
- Conditional references such as "read `references/review-checklist.md` only when manual review details are needed."

Avoid:

- Large duplicated manuals in `SKILL.md`.
- Deep reference chains.
- User-facing documentation inside the skill folder that is not needed by Codex.

### 3. Resource Hygiene

Inspect optional folders only when they exist:

- `scripts/`: executable helpers should have clear arguments, deterministic behavior, and basic tests where practical.
- `references/`: reference files should be named for the situations in which they are needed.
- `assets/`: assets should be files that Codex copies or uses, not more instructions.
- `agents/openai.yaml`: UI metadata should match the skill's actual behavior.

### 4. Report Format

When reporting issues, lead with actionable findings:

- `Critical`: the skill cannot trigger, load, or run correctly.
- `Needs work`: likely confusion, fragile workflow, or misleading metadata.
- `Polish`: small clarity, naming, or maintainability improvements.

Use file paths and line numbers when available. Keep the summary short and include the validation command that was run.

Use `--strict` for release or CI checks. Use `--ignore RULE_ID` or `.skill-auditor.toml` only when a finding is intentionally accepted and the reason is clear. Use `--explain RULE_ID` when a rule needs examples. Use `--collection` when reviewing a directory of skills for trigger-description conflicts.

## References

- Use `references/review-checklist.md` for a compact manual checklist.
- Use `scripts/audit_skill.py` for automated structure checks.
