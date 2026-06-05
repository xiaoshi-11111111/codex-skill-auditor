from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "codex-skill-auditor" / "scripts" / "audit_skill.py"

spec = importlib.util.spec_from_file_location("audit_skill", SCRIPT)
audit_skill = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules["audit_skill"] = audit_skill
spec.loader.exec_module(audit_skill)


def write_skill(path: Path, body: str | None = None, frontmatter: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if frontmatter is None:
        frontmatter = (
            "---\n"
            f"name: {path.name}\n"
            "description: Use when auditing Codex skill folders before publishing, validating metadata, scripts, references, marketplace metadata, and trigger clarity.\n"
            "---\n"
        )
    (path / "SKILL.md").write_text(frontmatter + "\n" + (body or "# Demo\n"), encoding="utf-8")
    return path


class AuditSkillTests(unittest.TestCase):
    def test_valid_skill_has_no_findings(self) -> None:
        skill_path = ROOT / "skills" / "codex-skill-auditor"
        findings = audit_skill.audit_skill(skill_path)
        self.assertEqual([], findings)

    def test_missing_skill_md_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            findings = audit_skill.audit_skill(Path(temp_dir))
        self.assertTrue(any(item.rule_id == "skill-md-required" and item.severity == "critical" for item in findings))

    def test_placeholder_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill", body="# Demo\n\nTODO: replace this.\n")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "skill-md-placeholders" and item.severity == "critical" for item in findings))

    def test_malformed_yaml_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter="---\nname: [unterminated\n---\n",
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-valid-yaml" and item.severity == "critical" for item in findings))

    def test_multiline_description_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: demo-skill\n"
                    "description: >\n"
                    "  Use when auditing Codex skill folders before publishing, validating metadata,\n"
                    "  scripts, references, marketplace metadata, and trigger clarity for maintainers.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
        self.assertFalse([item for item in findings if item.rule_id.startswith("frontmatter-description")])

    def test_agents_openai_yaml_must_be_valid_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            agents = skill / "agents"
            agents.mkdir()
            (agents / "openai.yaml").write_text("interface: [bad\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "agents-openai-yaml-parseable" and item.severity == "critical" for item in findings))

    def test_repo_docs_inside_skill_are_needs_work(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "repo-docs-outside-skill" and item.severity == "needs-work" for item in findings))

    def test_ignore_rule_from_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            config = Path(temp_dir) / ".skill-auditor.toml"
            config.write_text('[audit]\nignore = ["repo-docs-outside-skill"]\n', encoding="utf-8")
            findings = audit_skill.audit_skill(skill, config_path=config)
        self.assertFalse([item for item in findings if item.rule_id == "repo-docs-outside-skill"])

    def test_exclude_pattern_skips_resource_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            generated = skill / "generated"
            generated.mkdir()
            (generated / "artifact.md").write_text("TODO: generated noise\n", encoding="utf-8")
            config = Path(temp_dir) / ".skill-auditor.toml"
            config.write_text('[audit]\nexclude = ["generated/**"]\n', encoding="utf-8")
            findings = audit_skill.audit_skill(skill, config_path=config)
        self.assertFalse([item for item in findings if item.path == "generated/artifact.md"])

    def test_strict_mode_fails_for_needs_work(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(skill), "--strict"],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
        self.assertEqual(1, result.returncode)
        self.assertIn("repo-docs-outside-skill", result.stdout)

    def test_default_mode_allows_needs_work_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(skill)],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
        self.assertEqual(0, result.returncode)
        self.assertIn("repo-docs-outside-skill", result.stdout)

    def test_body_size_thresholds_are_configurable(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            body = "# Demo\n" + "\n".join(f"Line {i}" for i in range(5))
            skill = write_skill(Path(temp_dir) / "demo-skill", body=body)
            config = Path(temp_dir) / ".skill-auditor.toml"
            config.write_text("[audit]\nbody_polish_lines = 2\nbody_needs_work_lines = 10\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill, config_path=config)
        self.assertTrue(any(item.rule_id == "skill-md-body-size-polish" for item in findings))

    def test_empty_resource_folder_is_polish(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "assets").mkdir()
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "resource-folder-empty" and item.severity == "polish" for item in findings))

    def test_python_syntax_error_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            scripts = skill / "scripts"
            scripts.mkdir()
            (scripts / "bad.py").write_text("def nope(:\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "script-python-syntax" and item.severity == "critical" for item in findings))

    def test_json_output_contains_rule_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(skill), "--format", "json"],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
        self.assertEqual(0, result.returncode)
        self.assertIn('"rule_id": "repo-docs-outside-skill"', result.stdout)

    def test_sarif_output_contains_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(skill), "--format", "sarif"],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
        self.assertEqual(0, result.returncode)
        self.assertIn('"version": "2.1.0"', result.stdout)
        self.assertIn('"ruleId": "repo-docs-outside-skill"', result.stdout)

    def test_config_search_walks_up_to_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / ".git").mkdir()
            (root / ".skill-auditor.toml").write_text('[audit]\nignore = ["repo-docs-outside-skill"]\n', encoding="utf-8")
            skill = write_skill(root / "team" / "nested" / "skills" / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
        self.assertFalse([item for item in findings if item.rule_id == "repo-docs-outside-skill"])

    def test_chinese_placeholder_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill", body="# Demo\n\n请替换这里。\n")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "skill-md-placeholders" for item in findings))

    def test_broken_internal_link_is_needs_work(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill", body="# Demo\n\nUse `references/missing.md`.\n")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "broken-internal-link" and item.severity == "needs-work" for item in findings))

    def test_collection_detects_description_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            write_skill(root / "one-skill")
            write_skill(root / "two-skill")
            findings, _ = audit_skill.audit_collection(root)
        self.assertTrue(any(item.rule_id == "description-conflict" for item in findings))

    def test_explain_rule(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--explain", "frontmatter-description-trigger"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(0, result.returncode)
        self.assertIn("Bad:", result.stdout)
        self.assertIn("Good:", result.stdout)

    def test_version_flag(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--version"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(0, result.returncode)
        self.assertIn("skill-auditor", result.stdout)

    # ------------------------------------------------------------------
    # CSO (Claude Search Optimization) rules
    # ------------------------------------------------------------------

    def test_description_first_person_is_needs_work(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: demo-skill\n"
                    "description: I help you when reviewing Codex skills before publishing them to a marketplace listing.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-description-first-person" for item in findings))

    def test_description_summarizes_workflow_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: demo-skill\n"
                    "description: Use when executing plans; dispatches a subagent per task and produces a review when each task ends correctly.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-description-summarizes-workflow" for item in findings))

    def test_description_workflow_keyword_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: demo-skill\n"
                    "description: Use when running the publishing workflow before sharing a Codex skill with maintainers.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-description-summarizes-workflow" for item in findings))

    def test_description_length_over_limit_is_polish(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            long_desc = "Use when " + ("reviewing skills " * 60)
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: demo-skill\n"
                    f"description: {long_desc.strip()}.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-description-length" for item in findings))

    def test_frontmatter_char_limit_is_needs_work(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            padded = "Use when reviewing Codex skills, " + ("metadata and triggers " * 80)
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: demo-skill\n"
                    f"description: {padded.strip()}.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-char-limit" for item in findings))

    def test_name_noun_style_is_polish(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "pdf-toolkit")
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "frontmatter-name-active-voice" for item in findings))

    def test_name_with_ing_token_passes_active_voice(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "creating-skills")
            findings = audit_skill.audit_skill(skill)
        self.assertFalse([item for item in findings if item.rule_id == "frontmatter-name-active-voice"])

    def test_name_with_known_verb_first_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "audit-skills")
            findings = audit_skill.audit_skill(skill)
        self.assertFalse([item for item in findings if item.rule_id == "frontmatter-name-active-voice"])

    # ------------------------------------------------------------------
    # Anti-pattern / Common Mistakes detection
    # ------------------------------------------------------------------

    def test_anti_patterns_section_missing_for_long_body(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            body = "# Demo\n\n" + "\n".join(f"Line {i}." for i in range(80))
            skill = write_skill(Path(temp_dir) / "demo-skill", body=body)
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.rule_id == "skill-md-anti-patterns" for item in findings))

    def test_anti_patterns_section_present_does_not_warn(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            body = "# Demo\n\n" + "\n".join(f"Line {i}." for i in range(80)) + "\n\n## Common Mistakes\n\n- Pitfall.\n"
            skill = write_skill(Path(temp_dir) / "demo-skill", body=body)
            findings = audit_skill.audit_skill(skill)
        self.assertFalse([item for item in findings if item.rule_id == "skill-md-anti-patterns"])

    def test_anti_patterns_chinese_heading_recognized(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            body = "# Demo\n\n" + "\n".join(f"行 {i}." for i in range(80)) + "\n\n## 常见错误\n\n- 别忘了 X。\n"
            skill = write_skill(Path(temp_dir) / "demo-skill", body=body)
            findings = audit_skill.audit_skill(skill)
        self.assertFalse([item for item in findings if item.rule_id == "skill-md-anti-patterns"])

    # ------------------------------------------------------------------
    # Auto-fix
    # ------------------------------------------------------------------

    def test_fix_rewrites_name_to_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(
                Path(temp_dir) / "demo-skill",
                frontmatter=(
                    "---\n"
                    "name: wrong-name\n"
                    "description: Use when reviewing Codex skill folders before publishing, validating metadata and trigger clarity.\n"
                    "---\n"
                ),
            )
            findings = audit_skill.audit_skill(skill)
            audit_skill.apply_fixes(skill, findings)
            text = (skill / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: demo-skill", text)
        self.assertNotIn("name: wrong-name", text)

    def test_fix_removes_empty_resource_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "assets").mkdir()
            findings = audit_skill.audit_skill(skill)
            audit_skill.apply_fixes(skill, findings)
        self.assertFalse((skill / "assets").exists())

    def test_fix_moves_repo_docs_to_parent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir)
            skill = write_skill(parent / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
            audit_skill.apply_fixes(skill, findings)
            self.assertFalse((skill / "README.md").exists())
            self.assertTrue((parent / "README.md").exists())

    def test_fix_dry_run_does_not_mutate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "assets").mkdir()
            findings = audit_skill.audit_skill(skill)
            results = audit_skill.apply_fixes(skill, findings, dry_run=True)
            self.assertTrue((skill / "assets").exists())
            self.assertTrue(any(r.applied for r in results))

    # ------------------------------------------------------------------
    # Subcommands
    # ------------------------------------------------------------------

    def test_doctor_command_runs(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "doctor"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(0, result.returncode)
        self.assertIn("skill-auditor doctor", result.stdout)
        self.assertIn("Rule inventory", result.stdout)

    def test_rules_command_lists_known_rules(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "rules"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(0, result.returncode)
        self.assertIn("frontmatter-name-folder-match", result.stdout)
        self.assertIn("frontmatter-description-summarizes-workflow", result.stdout)

    def test_rules_command_filters_by_tag(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "rules", "--tag", "cso"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(0, result.returncode)
        self.assertIn("frontmatter-description-summarizes-workflow", result.stdout)
        self.assertNotIn("script-python-syntax", result.stdout)

    def test_init_command_scaffolds_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "demo-skill"
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "init", str(target)],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(0, result.returncode, msg=result.stderr)
            self.assertTrue((target / "SKILL.md").exists())
            self.assertTrue((target / "agents" / "openai.yaml").exists())
            self.assertTrue((target / "references").exists())
            self.assertTrue((target / "scripts").exists())

    def test_init_refuses_non_empty_dir_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "demo-skill"
            target.mkdir()
            (target / "existing.txt").write_text("hi\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "init", str(target)],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
            )
            self.assertIn("already exists", (result.stdout or "") + (result.stderr or ""))

    def test_explain_subcommand(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "explain", "frontmatter-description-summarizes-workflow"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(0, result.returncode)
        self.assertIn("Bad:", result.stdout)
        self.assertIn("Good:", result.stdout)

    # ------------------------------------------------------------------
    # ANSI rendering
    # ------------------------------------------------------------------

    def test_ansi_render_contains_color_codes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
            output = audit_skill.render_ansi(skill, findings, color=True)
        self.assertIn("\033[", output)
        self.assertIn("repo-docs-outside-skill", output)

    def test_ansi_render_no_color_strips_codes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = write_skill(Path(temp_dir) / "demo-skill")
            (skill / "README.md").write_text("# Wrong place\n", encoding="utf-8")
            findings = audit_skill.audit_skill(skill)
            output = audit_skill.render_ansi(skill, findings, color=False)
        self.assertNotIn("\033[", output)
        self.assertIn("repo-docs-outside-skill", output)


if __name__ == "__main__":
    unittest.main()
