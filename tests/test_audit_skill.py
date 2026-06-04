from __future__ import annotations

import importlib.util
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


class AuditSkillTests(unittest.TestCase):
    def test_valid_skill_has_no_critical_findings(self) -> None:
        skill_path = ROOT / "skills" / "codex-skill-auditor"
        findings = audit_skill.audit_skill(skill_path)
        self.assertFalse([item for item in findings if item.severity == "critical"])

    def test_missing_skill_md_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            findings = audit_skill.audit_skill(Path(temp_dir))
        self.assertTrue(any(item.severity == "critical" and "SKILL.md" in item.message for item in findings))

    def test_placeholder_is_critical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = Path(temp_dir) / "demo-skill"
            skill.mkdir()
            (skill / "SKILL.md").write_text(
                "---\n"
                "name: demo-skill\n"
                "description: Use when auditing a demo skill folder with realistic trigger conditions.\n"
                "---\n\n"
                "# Demo\n\n"
                "TODO: replace this.\n",
                encoding="utf-8",
            )
            findings = audit_skill.audit_skill(skill)
        self.assertTrue(any(item.severity == "critical" and "Placeholder" in item.message for item in findings))


if __name__ == "__main__":
    unittest.main()
