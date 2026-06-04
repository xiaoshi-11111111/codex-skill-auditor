# Codex Skill Auditor

Codex Skill Auditor is a small open-source skill and CLI helper for reviewing Codex skill folders before publishing or installing them.

It checks the parts that are easy to miss when creating skills:

- required `SKILL.md` frontmatter
- clear trigger-oriented descriptions
- folder/name consistency
- leftover placeholders
- oversized skill bodies
- repository docs placed inside the skill folder
- `agents/openai.yaml` basics
- Python syntax in bundled scripts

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

## Use the Skill

Copy `skills/codex-skill-auditor` into your Codex skills directory, then ask Codex to audit a skill folder or repository. The skill tells Codex how to combine the automated checks with a concise manual review.

## Tests

```bash
python -m unittest discover -s tests
```

## License

MIT
