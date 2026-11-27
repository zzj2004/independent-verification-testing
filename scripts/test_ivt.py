#!/usr/bin/env python3
"""IVT 创建者测试。所有临时仓库与数据均为 TEST DATA ONLY，不进入生产路径。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ivt_evidence as evidence  # noqa: E402
import ivt_gate as gate  # noqa: E402


class IVTTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ivt-test-data-only-")
        self.root = Path(self.temporary.name)
        self.project = self.root / "project"
        self.tests = self.project / "tests"
        self.source = self.project / "src"
        self.tests.mkdir(parents=True)
        self.source.mkdir()
        (self.source / "calculator.py").write_text("# TEST DATA ONLY\ndef add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.project / "requirements.md").write_text("# TEST DATA ONLY\nREQ-001: add returns exact sum\n", encoding="utf-8")
        (self.tests / "test_sample.py").write_text(
            "# TEST DATA ONLY\nimport sys\nimport unittest\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))\n"
            "from calculator import add\n\n"
            "class CalculatorTest(unittest.TestCase):\n"
            "    def test_add_exact_and_negative(self):\n"
            "        self.assertEqual(add(2, 2), 4)\n"
            "        self.assertNotEqual(add(2, 2), 5)\n\n"
            "if __name__ == '__main__':\n    unittest.main()\n",
            encoding="utf-8",
        )
        previous_run = self.root / "previous-run"
        evidence.init_run(
            previous_run, self.project, "light", "low", "PREVIOUS-TEST-DATA-ONLY",
            source_paths=["src"], input_paths=["requirements.md"], revision="PREVIOUS-TEST-COMMIT",
        )
        previous_manifest = evidence.seal_run(previous_run)
        self.previous = previous_run / "gate-report.json"
        self.previous.write_text(json.dumps({
            "run_id": "PREVIOUS-TEST-DATA-ONLY", "verdict": "PASS",
            "manifest_sha256": evidence.sha256_file(previous_run / "manifest.json"),
            "metrics": {"strong_assertion_ratio": 0.9, "mutation_score": 0.8, "effective_coverage": 0.8},
        }), encoding="utf-8")
        self.previous_threshold = previous_run / "quality-thresholds.json"
        self.assertTrue(previous_manifest["files"])
        self.run = self.root / "run"
        self.init(self.run, "light", "low", "RUN-TEST")
        evidence.freeze_baseline(self.run, ["tests"])

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def init(self, run: Path, mode: str, risk: str, run_id: str) -> None:
        evidence.init_run(
            run, self.project, mode, risk, run_id,
            source_paths=["src"], input_paths=["requirements.md"], revision="TEST-COMMIT-ONLY",
            metric_baseline=self.previous, threshold_baseline=self.previous_threshold,
        )

    def execute(self, identifier: str = "RUN-001", command: list[str] | None = None, run: Path | None = None) -> dict:
        return evidence.execute_command(
            run or self.run, identifier,
            command or [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            sandbox_confirmed=True, test_ids=["CASE-001"], requirement_ids=["REQ-001"], risk_ids=["RISK-001"],
            timeout_seconds=10,
        )

    def attach_standard_artifacts(self, run: Path, identifier: str) -> None:
        audit = self.root / f"{identifier}-audit.json"
        audit.write_text(json.dumps({
            "schema_version": "1.0", "kind": "audit",
            "assertions": {"total": 2, "strong": 2}, "tests": {"total": 1, "invalid": 0},
            "test_ids": ["CASE-001"],
        }), encoding="utf-8")
        evidence.register_artifact(run, identifier, "audit", audit, actor="audit-agent")
        flaky = self.root / f"{identifier}-flaky.json"
        flaky.write_text(json.dumps({
            "schema_version": "1.0", "kind": "flaky", "executions": 2, "flaky": 0, "evidence_ids": [identifier],
        }), encoding="utf-8")
        evidence.register_artifact(run, identifier, "flaky", flaky)

    def assessment(self, identifier: str = "RUN-001") -> dict:
        return {
            "schema_version": "1.0", "analyst_role": "independent-audit-agent",
            "roles": {
                "design_agent": "designer-independent", "execution_agent": "executor-independent",
                "audit_agent": "auditor-independent", "red_team_agent": "redteam-independent",
                "adjudicator_agent": "judge-independent", "separate_contexts": True,
            },
            "verification_run_ids": [identifier],
            "requirements": [{"id": "REQ-001", "risk_level": "low", "test_ids": ["CASE-001"], "evidence_ids": [identifier]}],
            "risks": [{"id": "RISK-001", "level": "low", "status": "covered", "test_ids": ["CASE-001"], "evidence_ids": [identifier], "statement": "TEST DATA ONLY"}],
            "assertions": {"total": 2, "strong": 2, "evidence_ids": [identifier], "artifact_ids": [f"ART-{identifier}-1"]},
            "mutation": {"applicable": False, "killed": 0, "survived": 0, "evidence_ids": [], "artifact_ids": []},
            "coverage": {"applicable": False, "effective": None, "evidence_ids": [], "artifact_ids": []},
            "flaky": {"executions": 2, "flaky": 0, "evidence_ids": [identifier], "artifact_ids": [f"ART-{identifier}-2"]},
            "tests": {"total": 1, "invalid": 0, "evidence_ids": [identifier], "artifact_ids": [f"ART-{identifier}-1"]},
            "defects": [], "self_deception_signals": [], "run_dispositions": [], "baseline_reviews": [], "residual_risks": [],
            "threshold_changes": [], "human_review": {"required": False, "reasons": []},
            "conditional_conditions": [], "notes": "TEST DATA ONLY",
        }

    def evaluate(self, assessment: dict, attach: bool = True) -> dict:
        if attach:
            self.attach_standard_artifacts(self.run, assessment["verification_run_ids"][0])
        path = self.run / "assessment.json"
        path.write_text(json.dumps(assessment), encoding="utf-8")
        evidence.seal_run(self.run)
        return gate.evaluate_gate(self.run, path, self.run / "quality-thresholds.json")

    def test_light_mode_passes_real_unittest_with_bound_artifacts(self) -> None:
        result = self.execute()
        self.assertEqual(result["test_status"], "passed")
        self.assertIn("OK", (self.run / "runs" / "RUN-001.log").read_text(encoding="utf-8"))
        report = self.evaluate(self.assessment())
        self.assertEqual(report["verdict"], "PASS", report)
        self.assertEqual(report["metrics"]["requirement_traceability"], 1.0)
        self.assertTrue(report["source_binding"]["valid"])

    def test_failed_verification_run_blocks(self) -> None:
        self.execute(command=[sys.executable, "-c", "raise SystemExit(3)"])
        report = self.evaluate(self.assessment())
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("未通过" in item for item in report["blockers"]))

    def test_expected_nonzero_negative_control_records_passed_run(self) -> None:
        result = evidence.execute_command(
            self.run, "RUN-NEGATIVE", [sys.executable, "-c", "raise SystemExit(7)"],
            sandbox_confirmed=True, expected_exit_code=7,
            negative_case_id="CASE-NEGATIVE", negative_reason="TEST DATA ONLY 负向对照",
            negative_oracle="已知坏实现必须以 7 退出", negative_approved_by="independent-reviewer",
        )
        self.assertEqual(result["test_status"], "passed")

    def test_unsealed_evidence_blocks(self) -> None:
        self.execute()
        self.attach_standard_artifacts(self.run, "RUN-001")
        path = self.run / "assessment.json"
        path.write_text(json.dumps(self.assessment()), encoding="utf-8")
        report = gate.evaluate_gate(self.run, path, self.run / "quality-thresholds.json")
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("完整性" in item for item in report["blockers"]))

    def test_unapproved_test_deletion_blocks(self) -> None:
        self.execute()
        (self.tests / "test_sample.py").unlink()
        report = self.evaluate(self.assessment())
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("基线变更未审查" in item for item in report["blockers"]))

    def test_weak_assertion_ratio_and_regression_block(self) -> None:
        self.execute()
        assessment = self.assessment()
        assessment["assertions"]["strong"] = 1
        report = self.evaluate(assessment)
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("强断言比例" in item for item in report["blockers"]))

    def test_full_mode_without_effectiveness_checks_requires_human(self) -> None:
        full_run = self.root / "full-run"
        self.init(full_run, "full", "high", "RUN-FULL")
        evidence.freeze_baseline(full_run, ["tests"])
        self.execute("RUN-FULL-001", run=full_run)
        self.attach_standard_artifacts(full_run, "RUN-FULL-001")
        assessment = self.assessment("RUN-FULL-001")
        assessment["flaky"] = {"executions": 0, "flaky": 0, "evidence_ids": [], "artifact_ids": []}
        path = full_run / "assessment.json"
        path.write_text(json.dumps(assessment), encoding="utf-8")
        evidence.seal_run(full_run)
        report = gate.evaluate_gate(full_run, path, full_run / "quality-thresholds.json")
        self.assertEqual(report["verdict"], "HUMAN_REVIEW", report)
        self.assertEqual(len(report["human_review_reasons"]), 3)

    def test_full_mode_passes_with_two_runs_and_bound_raw_reports(self) -> None:
        full_run = self.root / "full-pass-run"
        self.init(full_run, "full", "high", "RUN-FULL-PASS")
        evidence.freeze_baseline(full_run, ["tests"])
        self.execute("RUN-FULL-A", run=full_run)
        self.execute("RUN-FULL-B", run=full_run)
        audit = self.root / "full-audit.json"
        audit.write_text(json.dumps({
            "schema_version": "1.0", "kind": "audit", "assertions": {"total": 2, "strong": 2},
            "tests": {"total": 1, "invalid": 0}, "test_ids": ["CASE-001"],
        }), encoding="utf-8")
        evidence.register_artifact(full_run, "RUN-FULL-A", "audit", audit)  # ART-RUN-FULL-A-1
        raw_coverage = self.root / "raw-coverage.json"
        raw_coverage.write_text(json.dumps({
            "meta": {"version": "TEST-DATA-COVERAGEPY-SCHEMA"},
            "totals": {"percent_covered": 90.0},
        }), encoding="utf-8")
        evidence.register_artifact(full_run, "RUN-FULL-A", "coverage", raw_coverage)  # ART-RUN-FULL-A-2
        normalized_coverage = self.root / "normalized-coverage.json"
        normalized_coverage.write_text(json.dumps({
            "schema_version": "1.0", "kind": "coverage", "effective": 0.9,
            "source_artifact_ids": ["ART-RUN-FULL-A-2"],
            "adapter": {"name": "ivt.coveragepy-json-v1", "version": "1.0"},
        }), encoding="utf-8")
        evidence.register_artifact(full_run, "RUN-FULL-A", "coverage", normalized_coverage)  # ART-RUN-FULL-A-3
        raw_mutation = self.root / "raw-mutation.json"
        raw_mutation.write_text(json.dumps({
            "schema_version": "1.0", "tool": "TEST DATA ONLY", "tool_version": "1.0",
            "mutants": ([{"id": f"K{index}", "status": "killed"} for index in range(9)] + [{"id": "S1", "status": "survived"}]),
        }), encoding="utf-8")
        evidence.register_artifact(full_run, "RUN-FULL-A", "mutation", raw_mutation)  # ART-RUN-FULL-A-4
        normalized_mutation = self.root / "normalized-mutation.json"
        normalized_mutation.write_text(json.dumps({
            "schema_version": "1.0", "kind": "mutation", "killed": 9, "survived": 1,
            "source_artifact_ids": ["ART-RUN-FULL-A-4"],
            "adapter": {"name": "ivt.mutation-ledger-v1", "version": "1.0"},
        }), encoding="utf-8")
        evidence.register_artifact(full_run, "RUN-FULL-A", "mutation", normalized_mutation)  # ART-RUN-FULL-A-5
        flaky = self.root / "full-flaky.json"
        flaky.write_text(json.dumps({
            "schema_version": "1.0", "kind": "flaky", "executions": 2, "flaky": 0,
            "evidence_ids": ["RUN-FULL-A", "RUN-FULL-B"],
        }), encoding="utf-8")
        evidence.register_artifact(full_run, "RUN-FULL-A", "flaky", flaky)  # ART-RUN-FULL-A-6

        assessment = self.assessment("RUN-FULL-A")
        assessment["verification_run_ids"] = ["RUN-FULL-A", "RUN-FULL-B"]
        assessment["requirements"][0]["risk_level"] = "high"
        assessment["risks"][0]["level"] = "high"
        assessment["mutation"] = {
            "applicable": True, "killed": 9, "survived": 1,
            "evidence_ids": ["RUN-FULL-A"], "artifact_ids": ["ART-RUN-FULL-A-5"],
        }
        assessment["coverage"] = {
            "applicable": True, "effective": 0.9,
            "evidence_ids": ["RUN-FULL-A"], "artifact_ids": ["ART-RUN-FULL-A-3"],
        }
        assessment["flaky"] = {
            "executions": 2, "flaky": 0, "evidence_ids": ["RUN-FULL-A", "RUN-FULL-B"],
            "artifact_ids": ["ART-RUN-FULL-A-6"],
        }
        path = full_run / "assessment.json"
        path.write_text(json.dumps(assessment), encoding="utf-8")
        evidence.seal_run(full_run)
        report = gate.evaluate_gate(full_run, path, full_run / "quality-thresholds.json")
        self.assertEqual(report["verdict"], "PASS", report)
        self.assertEqual(report["metrics"]["mutation_score"], 0.9)

    def test_tampered_log_invalidates_manifest(self) -> None:
        self.execute()
        self.attach_standard_artifacts(self.run, "RUN-001")
        path = self.run / "assessment.json"
        path.write_text(json.dumps(self.assessment()), encoding="utf-8")
        evidence.seal_run(self.run)
        with (self.run / "runs" / "RUN-001.log").open("a", encoding="utf-8") as stream:
            stream.write("tampered")
        self.assertFalse(evidence.verify_manifest(self.run)["valid"])
        report = gate.evaluate_gate(self.run, path, self.run / "quality-thresholds.json")
        self.assertEqual(report["verdict"], "BLOCK")

    def test_artifact_is_copied_hashed_and_content_checked(self) -> None:
        self.execute()
        artifact = evidence.register_artifact(self.run, "RUN-001", "other", self.previous)
        stored = self.run / artifact["path"]
        self.assertEqual(evidence.sha256_file(stored), artifact["sha256"])
        assessment = self.assessment()
        # 不登记 audit/flaky 规范化产物时，不能靠自填数字通过。
        report = self.evaluate(assessment, attach=False)
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("产物" in item for item in report["blockers"]))

    def test_timeout_is_recorded_and_process_group_is_stopped(self) -> None:
        timeout_run = self.root / "timeout-run"
        self.init(timeout_run, "light", "low", "RUN-TIMEOUT-ROOT")
        timed = evidence.execute_command(
            timeout_run, "RUN-TIMEOUT", [sys.executable, "-c", "import time; time.sleep(10)"],
            True, timeout_seconds=0.05,
        )
        self.assertEqual(timed["test_status"], "timeout")
        self.assertIn("process group terminated", (timeout_run / "runs" / "RUN-TIMEOUT.log").read_text(encoding="utf-8"))

    def test_cli_works_from_different_cwd_and_rejects_overwrite(self) -> None:
        destination = self.root / "cli-run"
        command = [
            sys.executable, str(SCRIPT_DIR / "ivt_evidence.py"), "init",
            "--project-root", str(self.project), "--run-dir", str(destination),
            "--mode", "light", "--risk-level", "low", "--source-path", "src", "--input-path", "requirements.md",
            "--metric-baseline", str(self.previous), "--threshold-baseline", str(self.previous_threshold),
        ]
        completed = subprocess.run(command, cwd=self.root, capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue((destination / "source-baseline.json").is_file())
        repeated = subprocess.run(command, cwd=self.root, capture_output=True, text=True, check=False)
        self.assertNotEqual(repeated.returncode, 0)

    def test_unknown_evidence_and_zero_tests_block(self) -> None:
        self.execute()
        assessment = self.assessment()
        assessment["tests"] = {"total": 0, "invalid": 0, "evidence_ids": ["RUN-MISSING"], "artifact_ids": ["ART-RUN-001-1"]}
        report = self.evaluate(assessment)
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("不存在的证据" in item for item in report["blockers"]))

    def test_high_risk_cannot_use_light_mode(self) -> None:
        with self.assertRaisesRegex(evidence.IVTError, "高风险"):
            self.init(self.root / "invalid-high", "light", "high", "RUN-INVALID")

    def test_product_source_drift_after_seal_blocks(self) -> None:
        self.execute()
        self.attach_standard_artifacts(self.run, "RUN-001")
        path = self.run / "assessment.json"
        path.write_text(json.dumps(self.assessment()), encoding="utf-8")
        evidence.seal_run(self.run)
        (self.source / "calculator.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8")
        report = gate.evaluate_gate(self.run, path, self.run / "quality-thresholds.json")
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("源码/输入版本漂移" in item for item in report["blockers"]))

    def test_external_assessment_is_rejected(self) -> None:
        self.execute()
        self.attach_standard_artifacts(self.run, "RUN-001")
        internal = self.run / "assessment.json"
        internal.write_text(json.dumps(self.assessment()), encoding="utf-8")
        evidence.seal_run(self.run)
        external = self.root / "external-assessment.json"
        external.write_text(internal.read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaisesRegex(evidence.IVTError, "拒绝外部"):
            gate.evaluate_gate(self.run, external, self.run / "quality-thresholds.json")

    def test_actual_threshold_relaxation_is_detected(self) -> None:
        self.execute()
        thresholds_path = self.run / "quality-thresholds.json"
        thresholds = json.loads(thresholds_path.read_text(encoding="utf-8"))
        thresholds["min_strong_assertion_ratio"] = 0.5
        thresholds_path.write_text(json.dumps(thresholds), encoding="utf-8")
        report = self.evaluate(self.assessment())
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertIn("min_strong_assertion_ratio", report["detected_threshold_changes"])

    def test_missing_run_trace_id_blocks(self) -> None:
        evidence.execute_command(
            self.run, "RUN-001", [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            True, test_ids=["CASE-001"], requirement_ids=[], risk_ids=[],
        )
        report = self.evaluate(self.assessment())
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("未绑定需求" in item for item in report["blockers"]))
        self.assertTrue(any("未绑定风险" in item for item in report["blockers"]))

    def test_excluded_failed_rerun_cannot_disappear(self) -> None:
        self.execute("RUN-FAIL", [sys.executable, "-c", "raise SystemExit(1)"])
        self.execute("RUN-001")
        report = self.evaluate(self.assessment())
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertTrue(any("被排除但未对账" in item for item in report["blockers"]))
        self.assertEqual(report["excluded_runs"][0]["run_id"], "RUN-FAIL")

    def test_risk_escalation_to_high_forces_full_mode(self) -> None:
        self.execute()
        assessment = self.assessment()
        assessment["requirements"][0]["risk_level"] = "high"
        assessment["risks"][0]["level"] = "high"
        report = self.evaluate(assessment)
        self.assertEqual(report["verdict"], "BLOCK")
        self.assertEqual(report["effective_risk"], "high")
        self.assertTrue(any("不是 full 模式" in item for item in report["blockers"]))

    def test_nonzero_negative_control_requires_human_at_gate(self) -> None:
        evidence.execute_command(
            self.run, "RUN-NEGATIVE", [sys.executable, "-c", "raise SystemExit(7)"], True,
            expected_exit_code=7, test_ids=["CASE-001"], requirement_ids=["REQ-001"], risk_ids=["RISK-001"],
            negative_case_id="CASE-NEGATIVE", negative_reason="TEST DATA ONLY 负向对照",
            negative_oracle="已知坏实现必须以 7 退出", negative_approved_by="independent-reviewer",
        )
        report = self.evaluate(self.assessment("RUN-NEGATIVE"))
        self.assertEqual(report["verdict"], "HUMAN_REVIEW", report)
        self.assertTrue(any("非零退出" in item for item in report["human_review_reasons"]))

    def test_untrusted_history_cannot_lower_safety_floor(self) -> None:
        untrusted = self.root / "untrusted"
        untrusted.mkdir()
        fake_report = untrusted / "gate-report.json"
        fake_report.write_text(json.dumps({
            "run_id": "FAKE-TEST-DATA", "verdict": "PASS", "manifest_sha256": "fake",
            "metrics": {"strong_assertion_ratio": 0.1, "mutation_score": 0.1, "effective_coverage": 0.1},
        }), encoding="utf-8")
        fake_thresholds = untrusted / "quality-thresholds.json"
        fake = json.loads(self.previous_threshold.read_text(encoding="utf-8"))
        fake["min_strong_assertion_ratio"] = 0.1
        fake_thresholds.write_text(json.dumps(fake), encoding="utf-8")
        target = self.root / "untrusted-target"
        config = evidence.init_run(
            target, self.project, "light", "low", "RUN-UNTRUSTED",
            source_paths=["src"], input_paths=["requirements.md"],
            metric_baseline=fake_report, threshold_baseline=fake_thresholds,
        )
        self.assertFalse(config["metric_baseline_trusted"])
        self.assertFalse(config["threshold_baseline_trusted"])
        current = json.loads((target / "quality-thresholds.json").read_text(encoding="utf-8"))
        self.assertEqual(current["min_strong_assertion_ratio"], 0.9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
