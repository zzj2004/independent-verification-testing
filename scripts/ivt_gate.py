#!/usr/bin/env python3
"""校验封存的 IVT 证据、规范化产物和独立评估，计算指标并输出门禁报告。Python 3.10+。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ivt_evidence import (  # noqa: E402
    IVTError,
    get_baseline_changes,
    read_json,
    sha256_file,
    utc_now,
    verify_manifest,
    verify_source_binding,
    write_json,
)

SCHEMA_VERSION = "1.0"


def _list(data: dict[str, Any], key: str, errors: list[str]) -> list[Any]:
    value = data.get(key, [])
    if not isinstance(value, list):
        errors.append(f"{key} 必须是数组")
        return []
    return value


def _dict(data: dict[str, Any], key: str, errors: list[str]) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        errors.append(f"{key} 必须是对象")
        return {}
    return value


def _integer(value: Any, label: str, errors: list[str]) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        errors.append(f"{label} 必须是非负整数")
        return 0
    return value


def _number(value: Any, label: str, errors: list[str], nullable: bool = False) -> float | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{label} 必须是数字")
        return None
    return float(value)


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _ids(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _all_evidence_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"evidence_ids", "verification_run_ids"} and isinstance(item, list):
                found.update(entry for entry in item if isinstance(entry, str))
            else:
                found.update(_all_evidence_ids(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_all_evidence_ids(item))
    return found


def _same_number(left: Any, right: Any) -> bool:
    return isinstance(left, (int, float)) and not isinstance(left, bool) and isinstance(right, (int, float)) and not isinstance(right, bool) and math.isclose(float(left), float(right), rel_tol=0, abs_tol=1e-9)


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# IVT 门禁结论", "",
        f"- 运行 ID：{report['run_id']}",
        f"- 结论：{report['verdict']}",
        f"- 总分：{report['score']} / 100",
        f"- 裁决时间：{report['generated_at']}",
        f"- Manifest SHA-256：{report.get('manifest_sha256') or '不可用'}", "",
        "## 指标", "", "| 指标 | 当前值 | 阈值 | 历史基线 | 证据 ID | 产物 ID |", "|---|---:|---:|---:|---|---|",
    ]
    for detail in report["metric_details"]:
        lines.append(
            f"| {detail['name']} | {detail['value']} | {detail.get('threshold')} | {detail.get('baseline')} | "
            f"{', '.join(detail.get('evidence_ids', [])) or '无'} | {', '.join(detail.get('artifact_ids', [])) or '无'} |"
        )
    for title, key in (("阻断原因", "blockers"), ("人工复核", "human_review_reasons"), ("后续条件", "conditions"), ("结构错误", "errors")):
        lines.extend(["", f"## {title}", ""])
        lines.extend([f"- {item}" for item in report.get(key, [])] or ["- 无"])
    lines.extend(["", "## 未覆盖与已接受风险", ""])
    lines.extend([f"- {json.dumps(item, ensure_ascii=False)}" for item in report["residual_risks"]] or ["- 无"])
    lines.extend(["", "## 缺陷", ""])
    lines.extend([f"- {json.dumps(item, ensure_ascii=False)}" for item in report["defects"]] or ["- 无"])
    lines.extend(["", "## 修复反馈", ""])
    lines.extend([f"- {item}" for item in report["repair_recommendations"]] or ["- 无"])
    lines.append("")
    return "\n".join(lines)


def evaluate_gate(run_dir: str | Path, assessment_path: Path, thresholds_path: Path) -> dict[str, Any]:
    directory = Path(run_dir).expanduser().resolve()
    expected_assessment = (directory / "assessment.json").resolve()
    expected_thresholds = (directory / "quality-thresholds.json").resolve()
    if assessment_path.resolve() != expected_assessment or thresholds_path.resolve() != expected_thresholds:
        raise IVTError("assessment 和 thresholds 必须使用证据目录内的封存文件，拒绝外部裁决输入")
    config = read_json(directory / "run-config.json")
    assessment = read_json(expected_assessment)
    thresholds = read_json(expected_thresholds)
    errors: list[str] = []
    blockers: list[str] = []
    human: list[str] = []
    conditions = [str(item) for item in _list(assessment, "conditional_conditions", errors)]
    if assessment.get("schema_version") != SCHEMA_VERSION:
        errors.append("assessment schema_version 不受支持")
    if thresholds.get("schema_version") != SCHEMA_VERSION:
        errors.append("quality-thresholds schema_version 不受支持")

    integrity = verify_manifest(directory)
    if not integrity["valid"]:
        blockers.extend(f"证据完整性失败: {problem}" for problem in integrity["problems"])
    manifest = read_json(directory / "manifest.json") if (directory / "manifest.json").is_file() else {"files": {}}
    for name in ("assessment.json", "quality-thresholds.json", "source-baseline.json", "metric-baseline.json", "threshold-baseline.json"):
        if name not in manifest.get("files", {}):
            blockers.append(f"裁决输入未纳入封存: {name}")
    try:
        binding = verify_source_binding(directory)
        if not binding["valid"]:
            blockers.extend(f"源码/输入版本漂移: {problem}" for problem in binding["problems"])
    except IVTError as exc:
        blockers.append(f"无法确认源码/输入版本: {exc}")

    runs: dict[str, dict[str, Any]] = {}
    artifacts: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for path in sorted((directory / "runs").glob("*.json")):
        try:
            record = read_json(path)
            identifier = record.get("evidence_id")
            if not isinstance(identifier, str) or identifier in runs:
                errors.append(f"运行证据 ID 缺失或重复: {path.name}")
                continue
            runs[identifier] = record
            for artifact in record.get("artifacts", []):
                if isinstance(artifact, dict) and isinstance(artifact.get("artifact_id"), str):
                    artifacts[artifact["artifact_id"]] = (record, artifact)
        except IVTError as exc:
            errors.append(str(exc))

    verification_ids = _ids(assessment.get("verification_run_ids"))
    if not verification_ids:
        blockers.append("裁决运行集合为空")
    for identifier in verification_ids:
        record = runs.get(identifier)
        if record is None:
            blockers.append(f"裁决运行不存在: {identifier}")
        elif record.get("test_status") != "passed" or record.get("source_consistent") is not True:
            blockers.append(f"裁决运行未通过或源码不一致: {identifier} ({record.get('test_status')})")
    for identifier in sorted(_all_evidence_ids(assessment) - set(runs)):
        blockers.append(f"引用了不存在的证据: {identifier}")
    excluded_runs = sorted(set(runs) - set(verification_ids))
    for identifier in verification_ids:
        record = runs.get(identifier, {})
        if record.get("expected_exit_code", 0) != 0:
            control = record.get("negative_control")
            if not isinstance(control, dict) or not all(str(control.get(key, "")).strip() for key in ("case_id", "reason", "oracle", "approved_by")):
                blockers.append(f"预期非零退出缺少结构化负向 oracle 或审批: {identifier}")
            human.append(f"预期非零退出仅作为负向证据，需人工复核: {identifier}")

    def positive_evidence(ids: list[str], context: str) -> None:
        if not ids:
            blockers.append(f"{context} 缺少证据 ID")
            return
        for identifier in ids:
            record = runs.get(identifier)
            if identifier not in verification_ids:
                blockers.append(f"{context} 的证据不在裁决运行集合: {identifier}")
            if record is not None and (record.get("test_status") != "passed" or record.get("source_consistent") is not True):
                blockers.append(f"{context} 引用了未通过或源码不一致运行: {identifier}")

    def normalized_artifact(container: dict[str, Any], kind: str, context: str) -> dict[str, Any]:
        artifact_ids = _ids(container.get("artifact_ids"))
        if len(artifact_ids) != 1:
            blockers.append(f"{context} 必须引用一个规范化 {kind} 产物")
            return {}
        entry = artifacts.get(artifact_ids[0])
        if entry is None:
            blockers.append(f"{context} 产物不存在: {artifact_ids[0]}")
            return {}
        run, artifact = entry
        positive_evidence([run["evidence_id"]], f"{context} 产物")
        if artifact.get("kind") != kind:
            blockers.append(f"{context} 产物类型应为 {kind}: {artifact_ids[0]}")
            return {}
        try:
            document = read_json(directory / artifact["path"])
        except IVTError as exc:
            blockers.append(f"{context} 产物不可读: {exc}")
            return {}
        if document.get("schema_version") != SCHEMA_VERSION or document.get("kind") != kind:
            blockers.append(f"{context} 产物 schema/kind 不符合 ivt-metric-v1")
            return {}
        if kind in {"coverage", "mutation"}:
            source_ids = _ids(document.get("source_artifact_ids"))
            if not source_ids:
                blockers.append(f"{context} 规范化产物未引用原始工具报告 source_artifact_ids")
            for source_id in source_ids:
                source_entry = artifacts.get(source_id)
                if source_id == artifact_ids[0] or source_entry is None:
                    blockers.append(f"{context} 原始工具报告不存在或自引用: {source_id}")
                else:
                    positive_evidence([source_entry[0]["evidence_id"]], f"{context} 原始报告")
                    if source_entry[1].get("kind") != kind:
                        blockers.append(f"{context} 原始报告 kind 必须为 {kind}: {source_id}")
        return document

    def validate_adapter(document: dict[str, Any], kind: str, context: str) -> None:
        adapter = document.get("adapter")
        if not isinstance(adapter, dict) or not str(adapter.get("name", "")).strip() or not str(adapter.get("version", "")).strip():
            blockers.append(f"{context} 缺少适配器名称和版本")
            return
        adapter_name = adapter["name"]
        expected_adapter = "ivt.coveragepy-json-v1" if kind == "coverage" else "ivt.mutation-ledger-v1"
        if adapter_name != expected_adapter:
            human.append(f"{context} 使用非内置适配器 {adapter_name}，需人工验证其信任链")
            return
        source_ids = _ids(document.get("source_artifact_ids"))
        if len(source_ids) != 1:
            blockers.append(f"{context} 内置适配器要求一个原始报告")
            return
        entry = artifacts.get(source_ids[0])
        if entry is None:
            return
        try:
            raw = read_json(directory / entry[1]["path"])
        except IVTError as exc:
            blockers.append(f"{context} 原始报告不可读: {exc}")
            return
        if kind == "coverage":
            totals = raw.get("totals", {})
            percent = totals.get("percent_covered") if isinstance(totals, dict) else None
            if not isinstance(raw.get("meta"), dict) or not raw["meta"].get("version") or not isinstance(percent, (int, float)):
                blockers.append(f"{context} 原始报告不符合 coverage.py JSON schema")
            elif not isinstance(document.get("effective"), (int, float)) or document["effective"] > percent / 100 + 1e-9:
                blockers.append(f"{context} 有效覆盖率不能高于原始报告总覆盖率")
        else:
            mutants = raw.get("mutants")
            if raw.get("schema_version") != SCHEMA_VERSION or not raw.get("tool") or not raw.get("tool_version") or not isinstance(mutants, list):
                blockers.append(f"{context} 原始报告不符合 ivt-mutation-ledger-v1")
                return
            statuses = [item.get("status") for item in mutants if isinstance(item, dict)]
            if any(status not in {"killed", "survived", "equivalent"} for status in statuses):
                blockers.append(f"{context} 变异 ledger 含未知状态")
                return
            if statuses.count("killed") != document.get("killed") or statuses.count("survived") != document.get("survived"):
                blockers.append(f"{context} killed/survived 不能从原始变异 ledger 重算")

    roles = _dict(assessment, "roles", errors)
    role_names = [str(roles.get(key, "")).strip() for key in ("design_agent", "execution_agent", "audit_agent", "adjudicator_agent")]
    if roles.get("separate_contexts") is not True or any(not name for name in role_names) or len(set(role_names)) != 4:
        human.append("设计、执行、审计、裁决未证明使用独立身份和独立上下文")
    if config.get("mode") == "full":
        red_team = str(roles.get("red_team_agent", "")).strip()
        if not red_team or red_team in role_names:
            human.append("完整模式红队角色未独立")

    requirements = _list(assessment, "requirements", errors)
    traced = 0
    all_test_ids: set[str] = set()
    for index, item in enumerate(requirements):
        if not isinstance(item, dict):
            errors.append(f"requirements[{index}] 必须是对象")
            continue
        identifier = str(item.get("id", f"index-{index}"))
        test_ids = set(_ids(item.get("test_ids")))
        evidence_ids = _ids(item.get("evidence_ids"))
        all_test_ids.update(test_ids)
        if test_ids and evidence_ids:
            traced += 1
            positive_evidence(evidence_ids, f"需求 {identifier}")
            observed_tests: set[str] = set()
            for run_id in evidence_ids:
                record = runs.get(run_id, {})
                if identifier not in _ids(record.get("requirement_ids")):
                    blockers.append(f"运行 {run_id} 未绑定需求 {identifier}")
                observed_tests.update(_ids(record.get("test_ids")))
            if not test_ids.issubset(observed_tests):
                blockers.append(f"需求 {identifier} 的用例未由引用运行覆盖: {sorted(test_ids - observed_tests)}")
        else:
            blockers.append(f"需求未完整追溯: {identifier}")
    requirement_ratio = _ratio(traced, len(requirements))

    risks = _list(assessment, "risks", errors)
    covered = 0
    residual = _list(assessment, "residual_risks", errors)
    residual_ids = {str(item.get("risk_id")) for item in residual if isinstance(item, dict)}
    accepted_non_high = False
    for index, item in enumerate(risks):
        if not isinstance(item, dict):
            errors.append(f"risks[{index}] 必须是对象")
            continue
        identifier = str(item.get("id", f"index-{index}"))
        level = item.get("level")
        status = item.get("status")
        statement = str(item.get("statement", "")).strip()
        if level not in {"low", "medium", "high"}:
            errors.append(f"风险 {identifier} 的 level 非法")
        if status == "covered":
            covered += 1
            evidence_ids = _ids(item.get("evidence_ids"))
            test_ids = set(_ids(item.get("test_ids")))
            all_test_ids.update(test_ids)
            positive_evidence(evidence_ids, f"风险 {identifier}")
            if not test_ids:
                blockers.append(f"已覆盖风险缺少用例: {identifier}")
            observed_tests: set[str] = set()
            for run_id in evidence_ids:
                record = runs.get(run_id, {})
                if identifier not in _ids(record.get("risk_ids")):
                    blockers.append(f"运行 {run_id} 未绑定风险 {identifier}")
                observed_tests.update(_ids(record.get("test_ids")))
            if not test_ids.issubset(observed_tests):
                blockers.append(f"风险 {identifier} 的用例未由引用运行覆盖")
        elif status == "uncovered":
            if not statement:
                blockers.append(f"未覆盖风险未声明: {identifier}")
            if level == "high":
                blockers.append(f"存在未覆盖高风险: {identifier}")
            elif statement:
                conditions.append(f"未覆盖{level}风险 {identifier}: {statement}")
        elif status == "accepted":
            if not statement or identifier not in residual_ids:
                blockers.append(f"接受风险缺少残余风险声明: {identifier}")
            if level == "high":
                human.append(f"高风险已接受，需人工复核: {identifier}")
            else:
                accepted_non_high = True
                conditions.append(f"已接受{level}风险 {identifier}: {statement}")
        else:
            errors.append(f"风险 {identifier} 的 status 非法")
    risk_ratio = _ratio(covered, len(risks))
    risk_rank = {"low": 0, "medium": 1, "high": 2}
    assessed_levels = [config.get("risk_level", "low")]
    assessed_levels.extend(item.get("risk_level", "low") for item in requirements if isinstance(item, dict))
    assessed_levels.extend(item.get("level", "low") for item in risks if isinstance(item, dict))
    valid_levels = [level for level in assessed_levels if level in risk_rank]
    effective_risk = max(valid_levels, key=lambda level: risk_rank[level], default="low")
    if effective_risk == "high" and config.get("mode") != "full":
        blockers.append("审计识别出高风险，但当前不是 full 模式")
    if effective_risk != config.get("risk_level"):
        human.append(f"风险建模等级 {effective_risk} 与初始配置 {config.get('risk_level')} 不一致")

    assertions = _dict(assessment, "assertions", errors)
    assertion_total = _integer(assertions.get("total"), "assertions.total", errors)
    assertion_strong = _integer(assertions.get("strong"), "assertions.strong", errors)
    if assertion_strong > assertion_total:
        errors.append("strong 断言数不能大于总断言数")
    assertion_ratio = _ratio(assertion_strong, assertion_total)
    positive_evidence(_ids(assertions.get("evidence_ids")), "断言审计")
    audit_document = normalized_artifact(assertions, "audit", "断言/测试审计")
    audit_assertions = audit_document.get("assertions", {}) if audit_document else {}
    if audit_document and (
        audit_assertions.get("total") != assertion_total
        or audit_assertions.get("strong") != assertion_strong
        or not all_test_ids.issubset(set(_ids(audit_document.get("test_ids"))))
    ):
        blockers.append("assessment 断言数或审计用例与规范化 audit 产物不一致")

    mutation = _dict(assessment, "mutation", errors)
    mutation_applicable = mutation.get("applicable") is True
    killed = _integer(mutation.get("killed"), "mutation.killed", errors)
    survived = _integer(mutation.get("survived"), "mutation.survived", errors)
    mutation_score = _ratio(killed, killed + survived) if mutation_applicable else None
    if mutation_applicable:
        positive_evidence(_ids(mutation.get("evidence_ids")), "变异测试")
        document = normalized_artifact(mutation, "mutation", "变异测试")
        if document and (document.get("killed") != killed or document.get("survived") != survived):
            blockers.append("变异分数输入与规范化 mutation 产物不一致")
        if document:
            validate_adapter(document, "mutation", "变异测试")
        if mutation_score is None:
            blockers.append("变异测试适用但没有变异总数")
    elif config.get("mode") == "full" and thresholds.get("require_mutation_in_full_mode", True):
        human.append("完整模式未提供变异测试或等效有效性证据")

    coverage = _dict(assessment, "coverage", errors)
    coverage_applicable = coverage.get("applicable") is True
    effective_coverage = _number(coverage.get("effective"), "coverage.effective", errors, nullable=True) if coverage_applicable else None
    if effective_coverage is not None and not 0 <= effective_coverage <= 1:
        errors.append("有效覆盖率必须位于 0..1")
    if coverage_applicable:
        positive_evidence(_ids(coverage.get("evidence_ids")), "有效覆盖率")
        document = normalized_artifact(coverage, "coverage", "有效覆盖率")
        if document and not _same_number(document.get("effective"), effective_coverage):
            blockers.append("有效覆盖率与规范化 coverage 产物不一致")
        if document:
            validate_adapter(document, "coverage", "有效覆盖率")
    elif config.get("mode") == "full" and thresholds.get("require_coverage_in_full_mode", True):
        human.append("完整模式未提供有效覆盖率")

    flaky = _dict(assessment, "flaky", errors)
    executions = _integer(flaky.get("executions"), "flaky.executions", errors)
    flaky_count = _integer(flaky.get("flaky"), "flaky.flaky", errors)
    if flaky_count > executions:
        errors.append("flaky 数不能大于重复执行数")
    flaky_rate = _ratio(flaky_count, executions)
    flaky_evidence = _ids(flaky.get("evidence_ids"))
    if executions:
        positive_evidence(flaky_evidence, "flaky 检测")
        document = normalized_artifact(flaky, "flaky", "flaky 检测")
        if document and (
            document.get("executions") != executions
            or document.get("flaky") != flaky_count
            or set(_ids(document.get("evidence_ids"))) != set(flaky_evidence)
        ):
            blockers.append("flaky 次数或运行集合与规范化 flaky 产物不一致")
        if config.get("mode") == "full" and (executions < 2 or len(set(flaky_evidence)) < 2):
            blockers.append("完整模式 flaky 检测至少需要两个不同运行证据和两次执行")
    elif config.get("mode") == "full" and thresholds.get("require_flaky_check_in_full_mode", True):
        human.append("完整模式未执行至少两次 flaky 重复检测")

    tests = _dict(assessment, "tests", errors)
    test_total = _integer(tests.get("total"), "tests.total", errors)
    invalid = _integer(tests.get("invalid"), "tests.invalid", errors)
    if invalid > test_total:
        errors.append("无效测试数不能大于测试总数")
    invalid_rate = _ratio(invalid, test_total)
    if test_total == 0:
        blockers.append("没有可验证测试")
    positive_evidence(_ids(tests.get("evidence_ids")), "测试有效性审计")
    tests_audit = normalized_artifact(tests, "audit", "测试有效性审计")
    if tests_audit and tests_audit.get("tests", {}) != {"total": test_total, "invalid": invalid}:
        blockers.append("测试总数/无效数与规范化 audit 产物不一致")

    defects = _list(assessment, "defects", errors)
    open_defects = []
    reproduced = 0
    for index, item in enumerate(defects):
        if not isinstance(item, dict):
            errors.append(f"defects[{index}] 必须是对象")
            continue
        identifier = str(item.get("id", f"index-{index}"))
        if item.get("reproduced") is True:
            reproduced += 1
        if item.get("status") == "open":
            open_defects.append(identifier)
            blockers.append(f"开放缺陷: {identifier}")
        elif item.get("status") != "fixed":
            errors.append(f"缺陷 {identifier} 的 status 非法")
        positive_evidence(_ids(item.get("evidence_ids")), f"缺陷 {identifier}")
    defect_reproduction = _ratio(reproduced, len(defects))

    signals = _list(assessment, "self_deception_signals", errors)
    open_signals = {"critical": 0, "major": 0, "minor": 0}
    for index, item in enumerate(signals):
        if not isinstance(item, dict):
            errors.append(f"self_deception_signals[{index}] 必须是对象")
            continue
        severity = item.get("severity")
        if severity not in open_signals:
            errors.append(f"自我欺瞒信号 {item.get('id', index)} 的 severity 非法")
            continue
        if item.get("status") == "open":
            open_signals[severity] += 1
            identifier = item.get("id", index)
            if severity in {"critical", "major"}:
                blockers.append(f"开放 {severity} 自我欺瞒信号: {identifier}")
            else:
                conditions.append(f"开放 minor 自我欺瞒信号: {identifier}")
        elif item.get("status") != "resolved":
            errors.append(f"自我欺瞒信号 {item.get('id', index)} 的 status 非法")

    dispositions = [item for item in _list(assessment, "run_dispositions", errors) if isinstance(item, dict)]
    disposition_by_run = {str(item.get("run_id")): item for item in dispositions}
    defect_states = {str(item.get("id")): item.get("status") for item in defects if isinstance(item, dict)}
    signal_ids = {str(item.get("id")) for item in signals if isinstance(item, dict)}
    for identifier in excluded_runs:
        record = runs[identifier]
        if record.get("test_status") == "passed" and record.get("source_consistent") is True:
            continue
        disposition = disposition_by_run.get(identifier)
        if disposition is None or not str(disposition.get("reason", "")).strip():
            blockers.append(f"失败/漂移运行被排除但未对账: {identifier}")
            continue
        category = disposition.get("category")
        linked_id = str(disposition.get("linked_id", ""))
        if category == "fixed_defect":
            superseded_by = disposition.get("superseded_by")
            if defect_states.get(linked_id) != "fixed" or superseded_by not in verification_ids or runs.get(superseded_by, {}).get("test_status") != "passed":
                blockers.append(f"失败运行的修复闭环无效: {identifier}")
        elif category == "self_deception":
            if linked_id not in signal_ids:
                blockers.append(f"失败运行未关联有效自我欺瞒信号: {identifier}")
        elif category == "human_review":
            human.append(f"排除失败运行需人工复核: {identifier}: {disposition['reason']}")
        else:
            blockers.append(f"失败运行的排除类别非法: {identifier}")

    try:
        changes = get_baseline_changes(directory)
    except IVTError as exc:
        changes = []
        blockers.append(f"无法校验测试基线: {exc}")
    reviews = [item for item in _list(assessment, "baseline_reviews", errors) if isinstance(item, dict)]
    review_by_path = {str(item.get("path")): item for item in reviews}
    unapproved_baseline = 0
    for change in changes:
        path = change["path"]
        kind = change["change_type"]
        if kind == "added":
            continue
        review = review_by_path.get(path)
        if review is None:
            unapproved_baseline += 1
            blockers.append(f"基线变更未审查: {path} ({kind})")
            continue
        needs_approval = kind == "deleted" or review.get("classification") in {"assertion_weakened", "skip_added", "test_deleted"}
        if needs_approval and not (review.get("approved") is True and str(review.get("approver", "")).strip() and str(review.get("reason", "")).strip()):
            unapproved_baseline += 1
            blockers.append(f"测试删除/跳过/弱化未审批: {path}")

    threshold_baseline = read_json(directory / "threshold-baseline.json")
    if threshold_baseline.get("schema_version") != SCHEMA_VERSION:
        errors.append("threshold-baseline schema_version 不受支持")
    declared_changes = [item for item in _list(assessment, "threshold_changes", errors) if isinstance(item, dict)]
    detected_threshold_changes: list[str] = []
    for name, old in threshold_baseline.items():
        if name == "schema_version" or name not in thresholds:
            continue
        new = thresholds[name]
        numeric_pair = isinstance(old, (int, float)) and not isinstance(old, bool) and isinstance(new, (int, float)) and not isinstance(new, bool)
        lowered = numeric_pair and ((name.startswith("min_") and new < old) or (name.startswith("max_") and new > old))
        changed_bool = isinstance(old, bool) and new != old
        if lowered or changed_bool:
            detected_threshold_changes.append(name)
    for name in detected_threshold_changes:
        declarations = [item for item in declared_changes if item.get("name") == name]
        approved = any(item.get("approved") is True and str(item.get("approver", "")).strip() and str(item.get("reason", "")).strip() for item in declarations)
        if approved:
            human.append(f"阈值放宽已审批，需人工复核: {name}")
        else:
            blockers.append(f"检测到未审批阈值放宽: {name}")

    metric_baseline_doc = read_json(directory / "metric-baseline.json")
    baseline_metrics = metric_baseline_doc.get("metrics", {}) if metric_baseline_doc.get("available") is True else {}
    if metric_baseline_doc.get("available") is not True or config.get("metric_baseline_trusted") is not True:
        human.append("缺少可信历史质量基线，无法自动证明强断言/覆盖/变异非退化")
    if config.get("threshold_baseline_trusted") is not True:
        human.append("历史阈值来源未通过可信上一轮 manifest 校验；本次仍应用内置安全下限")
    for label, name, current in (("强断言比例", "strong_assertion_ratio", assertion_ratio), ("变异分数", "mutation_score", mutation_score), ("有效覆盖率", "effective_coverage", effective_coverage)):
        old = baseline_metrics.get(name)
        if old is not None and current is not None and (not isinstance(old, (int, float)) or current < old):
            blockers.append(f"{label} 低于历史基线: {old}")

    def minimum(name: str, value: float | None, threshold_name: str) -> None:
        threshold = _number(thresholds.get(threshold_name), threshold_name, errors)
        if threshold is not None and (value is None or value < threshold):
            blockers.append(f"{name} 未达阈值 {threshold}: {value}")

    def maximum(name: str, value: float | None, threshold_name: str) -> None:
        threshold = _number(thresholds.get(threshold_name), threshold_name, errors)
        if threshold is not None and (value is None or value > threshold):
            blockers.append(f"{name} 超过阈值 {threshold}: {value}")

    minimum("需求追溯覆盖率", requirement_ratio, "min_requirement_traceability")
    minimum("风险覆盖率", risk_ratio, "min_risk_coverage")
    minimum("强断言比例", assertion_ratio, "min_strong_assertion_ratio")
    if mutation_applicable:
        minimum("变异分数", mutation_score, "min_mutation_score")
    if coverage_applicable:
        minimum("有效覆盖率", effective_coverage, "min_effective_coverage")
    if executions:
        maximum("flaky 率", flaky_rate, "max_flaky_rate")
    maximum("无效测试率", invalid_rate, "max_invalid_test_rate")

    human_request = _dict(assessment, "human_review", errors)
    if human_request.get("required") is True:
        reasons = human_request.get("reasons", [])
        if isinstance(reasons, list) and reasons:
            human.extend(str(item) for item in reasons)
        else:
            human.append("审计请求人工复核")
    if accepted_non_high:
        conditions.append("已接受中低风险必须按声明跟踪")

    components = [
        ("requirement_traceability", requirement_ratio, 20), ("risk_coverage", risk_ratio, 20),
        ("strong_assertion_ratio", assertion_ratio, 15), ("mutation_score", mutation_score, 15),
        ("effective_coverage", effective_coverage, 15),
        ("stability", None if flaky_rate is None else max(0.0, 1 - flaky_rate), 5),
        ("test_validity", None if invalid_rate is None else max(0.0, 1 - invalid_rate), 10),
    ]
    available = [(name, value, weight) for name, value, weight in components if value is not None]
    weight_total = sum(weight for _, _, weight in available)
    raw_score = sum(max(0.0, min(1.0, value)) * weight for _, value, weight in available) / weight_total * 100 if weight_total else 0
    penalties = open_signals["critical"] * 30 + open_signals["major"] * 10 + open_signals["minor"] * 3 + len(open_defects) * 20 + unapproved_baseline * 20
    score = round(max(0.0, min(100.0, raw_score - penalties)), 2)
    min_score = _number(thresholds.get("min_score"), "min_score", errors) or 0
    if score < min_score:
        blockers.append(f"综合评分低于 {min_score}: {score}")

    errors = list(dict.fromkeys(errors))
    blockers = list(dict.fromkeys(blockers))
    human = list(dict.fromkeys(human))
    conditions = list(dict.fromkeys(conditions))
    verdict = "BLOCK" if blockers or errors else "HUMAN_REVIEW" if human else "CONDITIONAL_PASS" if conditions else "PASS"

    repair = []
    for blocker in blockers:
        if "缺陷" in blocker:
            repair.append("由编码 Agent 修复开放缺陷，在新运行目录重放失败复现和相关回归")
        elif "基线" in blocker or "删除/跳过/弱化" in blocker:
            repair.append("恢复基线或提交独立审批；不得通过删测试、跳过或弱化断言放行")
        elif "完整性" in blocker or "封存" in blocker:
            repair.append("从可信来源重新采集并封存证据，不得直接修补哈希")
        elif any(word in blocker for word in ("断言", "覆盖率", "变异", "flaky", "产物", "追溯", "用例")):
            repair.append(f"针对“{blocker}”补充真实测试/规范化产物，并重新独立审计")
    repair = list(dict.fromkeys(repair))

    metrics = {
        "requirement_traceability": requirement_ratio, "risk_coverage": risk_ratio,
        "strong_assertion_ratio": assertion_ratio, "mutation_score": mutation_score,
        "effective_coverage": effective_coverage, "flaky_rate": flaky_rate,
        "invalid_test_rate": invalid_rate, "defect_reproduction_rate": defect_reproduction,
        "open_self_deception_signals": sum(open_signals.values()),
        "uncovered_high_risks": sum(1 for item in risks if isinstance(item, dict) and item.get("level") == "high" and item.get("status") == "uncovered"),
    }
    metric_details = [
        {"name": "requirement_traceability", "value": requirement_ratio, "threshold": thresholds.get("min_requirement_traceability"), "baseline": None, "evidence_ids": sorted({e for item in requirements if isinstance(item, dict) for e in _ids(item.get("evidence_ids"))}), "artifact_ids": []},
        {"name": "risk_coverage", "value": risk_ratio, "threshold": thresholds.get("min_risk_coverage"), "baseline": None, "evidence_ids": sorted({e for item in risks if isinstance(item, dict) for e in _ids(item.get("evidence_ids"))}), "artifact_ids": []},
        {"name": "strong_assertion_ratio", "value": assertion_ratio, "threshold": thresholds.get("min_strong_assertion_ratio"), "baseline": baseline_metrics.get("strong_assertion_ratio"), "evidence_ids": _ids(assertions.get("evidence_ids")), "artifact_ids": _ids(assertions.get("artifact_ids"))},
        {"name": "mutation_score", "value": mutation_score, "threshold": thresholds.get("min_mutation_score") if mutation_applicable else None, "baseline": baseline_metrics.get("mutation_score"), "evidence_ids": _ids(mutation.get("evidence_ids")), "artifact_ids": _ids(mutation.get("artifact_ids"))},
        {"name": "effective_coverage", "value": effective_coverage, "threshold": thresholds.get("min_effective_coverage") if coverage_applicable else None, "baseline": baseline_metrics.get("effective_coverage"), "evidence_ids": _ids(coverage.get("evidence_ids")), "artifact_ids": _ids(coverage.get("artifact_ids"))},
        {"name": "flaky_rate", "value": flaky_rate, "threshold": thresholds.get("max_flaky_rate"), "baseline": None, "evidence_ids": flaky_evidence, "artifact_ids": _ids(flaky.get("artifact_ids"))},
        {"name": "invalid_test_rate", "value": invalid_rate, "threshold": thresholds.get("max_invalid_test_rate"), "baseline": None, "evidence_ids": _ids(tests.get("evidence_ids")), "artifact_ids": _ids(tests.get("artifact_ids"))},
    ]
    return {
        "schema_version": SCHEMA_VERSION, "run_id": config.get("run_id"), "verdict": verdict,
        "score": score, "generated_at": utc_now(),
        "manifest_sha256": sha256_file(directory / "manifest.json") if (directory / "manifest.json").is_file() else None,
        "source_binding": binding if "binding" in locals() else {"valid": False},
        "effective_risk": effective_risk,
        "snapshot_scope": {
            "sources": read_json(directory / "source-baseline.json").get("sources", {}).get("paths", []),
            "inputs": read_json(directory / "source-baseline.json").get("inputs", {}).get("paths", []),
            "limitation": "仅覆盖显式路径；需由 VCS/人工对账 diff 和全部既有测试范围",
        },
        "excluded_runs": [{"run_id": identifier, "disposition": disposition_by_run.get(identifier)} for identifier in excluded_runs],
        "metrics": metrics, "metric_details": metric_details,
        "score_components": [{"name": name, "value": value, "weight": weight} for name, value, weight in components],
        "penalty_points": penalties, "baseline_changes": changes,
        "blockers": blockers, "human_review_reasons": human, "conditions": conditions,
        "errors": errors, "residual_risks": residual, "defects": defects,
        "detected_threshold_changes": detected_threshold_changes,
        "repair_recommendations": repair,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--assessment", help="若提供，必须仍是 <run-dir>/assessment.json")
    parser.add_argument("--thresholds", help="若提供，必须仍是 <run-dir>/quality-thresholds.json")
    args = parser.parse_args(argv)
    directory = Path(args.run_dir).expanduser().resolve()
    assessment = Path(args.assessment).expanduser().resolve() if args.assessment else directory / "assessment.json"
    thresholds = Path(args.thresholds).expanduser().resolve() if args.thresholds else directory / "quality-thresholds.json"
    try:
        report = evaluate_gate(directory, assessment, thresholds)
        write_json(directory / "gate-report.json", report)
        (directory / "gate-report.md").write_text(_markdown(report), encoding="utf-8")
        print(json.dumps({"verdict": report["verdict"], "score": report["score"], "report": str(directory / "gate-report.json")}, ensure_ascii=False))
        return {"PASS": 0, "CONDITIONAL_PASS": 0, "BLOCK": 2, "HUMAN_REVIEW": 3}[report["verdict"]]
    except (IVTError, OSError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
