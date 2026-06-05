# Changelog

All notable changes to this project are documented here.

## 0.3.0

Focus: trigger-quality rules inspired by Anthropic Superpowers + Claude Search
Optimization (CSO) research, plus autofix and a real subcommand surface.

### Added

- **CSO rules** – the description must describe *when* to trigger, not *what* the
  skill does:
  - `frontmatter-description-summarizes-workflow` flags process nouns
    (`workflow`, `pipeline`), chained workflow verbs
    (`dispatches`/`executes`/`produces`/...), and step connectors
    (`first ... then ...`).
  - `frontmatter-description-first-person` rejects `I`/`we`/`my` – the
    description is system-prompt-injected and must be third person.
  - `frontmatter-description-length` warns when description exceeds 500 chars.
  - `frontmatter-char-limit` enforces the agentskills.io 1024-char frontmatter
    cap.
  - `frontmatter-name-active-voice` flags noun-style names (`skill-creation`)
    and recommends verb-first (`creating-skills`).
- **Content quality** – `skill-md-anti-patterns` recommends a
  *Common Mistakes / Red Flags / When NOT to use* section for long SKILL.md
  bodies (English + Chinese headings recognized).
- **`--fix` / `--fix-dry-run`** – safe mechanical autofixes for
  `frontmatter-name-folder-match`, `resource-folder-empty`, and
  `repo-docs-outside-skill`.
- **Subcommands** – `csa doctor`, `csa rules [--tag=…]`, `csa explain <id>`,
  `csa init <path>`, `csa fix <path>`. Bare `csa <path>` still audits.
- **ANSI output** – default format when stdout is a TTY; honors `NO_COLOR` and
  `--no-color`. Use `--format markdown` for stable text output.
- **Init scaffolding** – `csa init my-skill` generates `SKILL.md` (with a
  When-NOT-to-use section), `agents/openai.yaml`, `references/`, `scripts/`.

### Changed

- `.skill-auditor.toml` now accepts `frontmatter_char_limit` and
  `description_char_limit`.
- CI runs `ruff check` and smoke-tests `csa rules` / `csa doctor` / `csa explain`.
- Self-audit ignores `frontmatter-name-active-voice` because the project keeps
  its historical name.

### Fixed

- `cli.py` and `audit_skill.py` reconfigure stdout/stderr to UTF-8 on Windows
  so the new ✓/✗/↳ glyphs work on cp936 consoles.

## 0.2.0

- `--collection` mode with cross-skill description-conflict detection.
- SARIF output for GitHub Code Scanning.
- `--explain RULE_ID` with BAD/GOOD examples.
- `broken-internal-link` rule.
- Two-tier body-size thresholds (`body_polish_lines` / `body_needs_work_lines`).
- Chinese placeholder terms (待办 / 请替换 / 示例文本 / 样例内容).
- Config search walks up to the git root.
- pyproject.toml + `csa` / `skill-auditor` entry points.
- GitHub Action (`action.yml`) and `.pre-commit-hooks.yaml`.

## 0.1.0

- Initial release with eight structural rules and Markdown/JSON output.
