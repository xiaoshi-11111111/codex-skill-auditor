# Codex Skill Auditor

[![CI](https://github.com/xiaoshi-11111111/codex-skill-auditor/actions/workflows/ci.yml/badge.svg)](https://github.com/xiaoshi-11111111/codex-skill-auditor/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Codex Skill Auditor is a small open-source skill and CLI helper for reviewing OpenAI Codex skills and Anthropic Claude-style skill folders before publishing or installing them. It is opinionated about **trigger quality** – the part of a skill that decides whether an agent actually loads and follows it.

The auditor checks the parts that are easy to miss when creating skills:

**Structure**
- required `SKILL.md` frontmatter
- valid YAML frontmatter and `agents/openai.yaml`
- folder/name consistency, leftover placeholders, oversized bodies
- repository docs placed inside the skill folder
- Python syntax in bundled scripts
- broken internal links to bundled resources

**Trigger quality (new in 0.3 — CSO rules inspired by Anthropic Superpowers)**
- description must describe **when** to trigger, not **what** the skill does
- description rejects first-person voice (it is injected into the system prompt)
- description rejects workflow summaries (`dispatches`, `produces`, `pipeline`, `then ... next ...`)
- `agentskills.io` 1024-character frontmatter limit + 500-char description budget
- skill name must be verb-first or contain an `-ing` token

**Quality**
- recommends a *Common Mistakes / When NOT to use* section for long SKILL.md bodies (English + Chinese)
- detects overlapping trigger descriptions across a collection of skills

**Ergonomics**
- `--fix` applies safe mechanical fixes
- color-coded ANSI output on a TTY, plain Markdown for CI
- subcommands: `csa doctor`, `csa rules`, `csa explain`, `csa init`, `csa fix`
- configurable ignores, generated-file excludes, and per-skill TOML overrides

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

## Subcommands

```bash
csa doctor                                # diagnose Python / PyYAML / config / skill inventory
csa rules                                 # list every known rule id
csa rules --tag=cso                       # only CSO trigger-quality rules
csa explain frontmatter-description-summarizes-workflow
                                          # show BAD / GOOD examples for a rule
csa init my-new-skill                     # scaffold a new skill folder
csa fix path/to/skill                     # apply safe mechanical autofixes
csa path/to/skill --fix-dry-run           # preview fixes without writing
```

Bare `csa path/to/skill` still does an audit, so existing CI scripts keep working.

## Autofix

`--fix` (or the `csa fix` subcommand) applies safe, mechanical fixes only:

| Rule | What it does |
|------|--------------|
| `frontmatter-name-folder-match` | Rewrites the `name:` line to match the folder. |
| `resource-folder-empty` | Removes empty `scripts/` / `references/` / `assets/` folders. |
| `repo-docs-outside-skill` | Moves `README.md` / `CHANGELOG.md` / etc. up one level. |

Anything that requires judgment (rewording a description, renaming a skill) is left to the human. Use `--fix-dry-run` to preview without writing.

## ANSI vs Markdown output

When stdout is a TTY the auditor renders color-coded ANSI (red `critical`, yellow `needs-work`, blue `polish`) with inline hints (`↳ csa explain <rule>`). When piped to a file or run in CI it falls back to plain Markdown. Force either explicitly with `--format ansi` / `--format markdown` / `--no-color`.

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
frontmatter_char_limit = 1024     # agentskills.io spec
description_char_limit = 500      # CSO budget for fast loading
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

## Why CSO rules matter

Anthropic's [Superpowers](https://github.com/obra/superpowers) project found empirically that when a skill's `description` summarizes the workflow, agents follow the description and skip the SKILL.md body. The CSO ruleset in 0.3 codifies the patterns they identified:

```yaml
# ❌ Workflow summary — agents will skip SKILL.md body
description: Use when executing plans - dispatches subagent per task with review between tasks.

# ✅ Trigger condition only
description: Use when executing implementation plans with independent tasks in the current session.
```

Run `csa explain frontmatter-description-summarizes-workflow` for more examples, or `csa rules --tag=cso` to see every CSO rule.

## Roadmap

- `--pressure-test`: drive a small LLM to verify the skill triggers (and doesn't over-trigger) on a YAML scenario file. Opt-in, brings its own API cost; nothing else in the auditor talks to the network.
- `--target=marketplace`: extra checks for plugin marketplace listings (`plugin.json`, screenshots, semver).
- TUI mode (`csa tui`) for triaging large finding lists interactively.

## Tests

```bash
python -m pip install -e ".[dev]"
python -m unittest discover -s tests
ruff check skills/codex-skill-auditor/scripts tests
```

## License

MIT
