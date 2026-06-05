# Codex Skill Auditor

[![CI](https://github.com/xiaoshi-11111111/codex-skill-auditor/actions/workflows/ci.yml/badge.svg)](https://github.com/xiaoshi-11111111/codex-skill-auditor/actions/workflows/ci.yml)

Codex Skill Auditor is a small open-source skill and CLI helper for reviewing OpenAI Codex skills and Anthropic Claude-style skill folders before publishing or installing them.

It checks the parts that are easy to miss when creating skills:

- required `SKILL.md` frontmatter
- valid YAML frontmatter and `agents/openai.yaml`
- clear trigger-oriented descriptions
- folder/name consistency
- leftover placeholders
- oversized skill bodies
- repository docs placed inside the skill folder
- `agents/openai.yaml` basics
- Python syntax in bundled scripts
- configurable ignores and generated-file excludes
- broken internal links to bundled resources
- description conflicts across a collection of skills

## Repository Layout

```text
skills/codex-skill-auditor/
  SKILL.md
  agents/openai.yaml
  references/review-checklist.md
  scripts/audit_skill.py
tests/
  test_audit_skill.py
```

## Install

Clone the repository, then install the only runtime dependency:

```bash
python -m pip install -e .
```

After installation you can run either command:

```bash
skill-auditor skills/codex-skill-auditor
csa skills/codex-skill-auditor
```

You can also use `pipx` from a local checkout:

```bash
pipx install .
```

If you copy only `skills/codex-skill-auditor` into a Codex skills directory, install PyYAML in the environment that runs the script:

```bash
python -m pip install PyYAML
```

## Run the Auditor

```bash
python skills/codex-skill-auditor/scripts/audit_skill.py skills/codex-skill-auditor
```

Output is Markdown by default:

```text
# Audit: skills/codex-skill-auditor

No issues found.
```

JSON output is also available:

```bash
python skills/codex-skill-auditor/scripts/audit_skill.py path/to/skill --format json
```

SARIF output can be uploaded to GitHub Code Scanning:

```bash
csa path/to/skill --format sarif > skill-audit.sarif
```

Audit a directory of skills and detect overlapping trigger descriptions:

```bash
csa path/to/skills --collection
```

Explain a rule id:

```bash
csa --explain frontmatter-description-trigger
```

## CI and Strict Mode

By default, the auditor exits non-zero only for `critical` findings. Use `--strict` in CI to also fail on `needs-work` findings:

```bash
python skills/codex-skill-auditor/scripts/audit_skill.py path/to/skill --strict
```

Each finding includes a rule id:

```text
- `README.md` [repo-docs-outside-skill]: Repository-facing documentation should usually live outside the skill folder.
```

Ignore a rule for one run:

```bash
python skills/codex-skill-auditor/scripts/audit_skill.py path/to/skill --ignore repo-docs-outside-skill
```

Or add a `.skill-auditor.toml` file:

```toml
[audit]
strict = true
ignore = ["repo-docs-outside-skill"]
exclude = ["generated/**", "assets/vendor/**"]
body_polish_lines = 200
body_needs_work_lines = 500
description_conflict_threshold = 0.6
```

`exclude` uses Python `fnmatch` patterns, not full gitignore syntax.

## GitHub Action

Use this repository as a composite action:

```yaml
name: Skill Audit
on: [push, pull_request]

jobs:
  audit:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - uses: xiaoshi-11111111/codex-skill-auditor@main
        with:
          path: skills
          collection: "true"
          strict: "true"
```

## Pre-commit

Add this to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/xiaoshi-11111111/codex-skill-auditor
    rev: main
    hooks:
      - id: skill-auditor
```

## Use the Skill

Copy `skills/codex-skill-auditor` into your Codex skills directory, then ask Codex to audit a skill folder or repository. Common locations are:

- macOS/Linux: `~/.codex/skills/codex-skill-auditor`
- Windows: `%USERPROFILE%\.codex\skills\codex-skill-auditor`

The skill tells Codex how to combine automated checks with a concise manual review.

## Tests

```bash
python -m unittest discover -s tests
```

## License

MIT
