# Codex Skill Review Checklist

Use this checklist after running `scripts/audit_skill.py`.

## Triggering

- The `description` explains both capability and trigger conditions.
- Trigger terms include relevant file types, domains, tools, or user intents.
- The skill name is short, specific, and lower hyphen-case.
- Related skills in the same collection have distinct trigger descriptions.

## Loading

- `SKILL.md` is concise enough to load quickly.
- Long reference material is moved into `references/`.
- Every referenced resource path exists.
- No placeholder sections remain.
- Internal markdown links and bundled resource references resolve.

## Execution

- Scripts expose clear CLI arguments.
- Scripts avoid hidden external dependencies when possible.
- Commands in `SKILL.md` can be run from the expected working directory.
- Validation steps are explicit.
- CI uses strict mode for release checks.
- SARIF output is generated when GitHub Code Scanning annotations are desired.

## Publication

- The skill folder contains only files useful to Codex.
- Repository-level docs live outside the skill folder.
- License and README live at repository root when publishing on GitHub.
- Tests or examples demonstrate at least one realistic use case.
- `.skill-auditor.toml` ignores are narrow and documented by rule id.
