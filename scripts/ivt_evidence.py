#!/usr/bin/env python3
"""IVT 证据链工具：源码绑定、基线冻结、执行、产物登记、封存和校验。

需要 Python 3.10+，仅使用标准库。脚本不创建沙箱；调用方必须在外部干净沙箱中运行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "1.0"
SKILL_ROOT = Path(__file__).resolve().parent.parent
ASSETS = SKILL_ROOT / "assets"
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
EXCLUDED_FROM_MANIFEST = {"manifest.json", "gate-report.json", "gate-report.md"}
MAX_BASELINE_FILES = 50000
MAX_ARTIFACT_BYTES = 100 * 1024 * 1024
MAX_TOTAL_ARTIFACT_BYTES = 500 * 1024 * 1024
MAX_ARTIFACTS_PER_RUN = 100
MAX_LOG_BYTES = 100 * 1024 * 1024


class IVTError(Exception):
    """可向调用者报告的输入、状态或完整性错误。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise IVTError(f"文件不存在: {path}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise IVTError(f"无法读取 JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise IVTError(f"JSON 顶层必须是对象: {path}")
    return value


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise IVTError(f"无法写入 JSON {path}: {exc}") from exc


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise IVTError(f"无法计算文件哈希 {path}: {exc}") from exc
    return digest.hexdigest()


def _project_root(value: str | Path) -> Path:
    root = Path(value).expanduser().resolve()
    if not root.is_dir():
        raise IVTError(f"项目根目录不存在: {root}")
    return root


def _run_config(run_dir: str | Path) -> tuple[Path, dict[str, Any]]:
    directory = Path(run_dir).expanduser().resolve()
    config = read_json(directory / "run-config.json")
    if config.get("schema_version") != SCHEMA_VERSION:
        raise IVTError("不支持的 run-config schema_version")
    return directory, config


def _assert_unsealed(run_dir: Path) -> None:
    if (run_dir / "manifest.json").exists():
        raise IVTError("证据已封存；请创建新运行目录，不得改写旧证据")


def _validate_id(value: str, label: str = "ID") -> str:
    if not ID_PATTERN.fullmatch(value):
        raise IVTError(f"{label} 只能含字母、数字、点、下划线和连字符，最长 128 字符")
    return value


def _within(path: Path, root: Path) -> None:
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise IVTError(f"路径必须位于项目根目录内: {path}") from exc


def _collect_files(root: Path, selected: Iterable[str], allow_missing: bool = False) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for item in selected:
        if Path(item).is_absolute():
            raise IVTError(f"快照路径必须相对项目根目录: {item}")
        candidate = (root / item).resolve()
        _within(candidate, root)
        if not candidate.exists():
            if allow_missing:
                continue
            raise IVTError(f"快照路径不存在: {item}")
        candidates = [candidate] if candidate.is_file() else sorted(candidate.rglob("*"))
        for path in candidates:
            ignored_parts = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
            if path.is_symlink() or not path.is_file() or ignored_parts.intersection(path.parts) or path.suffix == ".pyc":
                continue
            resolved = path.resolve()
            _within(resolved, root)
            files[resolved.relative_to(root).as_posix()] = resolved
            if len(files) > MAX_BASELINE_FILES:
                raise IVTError(f"单次快照最多支持 {MAX_BASELINE_FILES} 个文件，请拆分运行或缩小明确范围")
    return files


def _snapshot(root: Path, paths: list[str]) -> dict[str, Any]:
    files = _collect_files(root, paths)
    if not files:
        raise IVTError("快照路径中没有文件")
    entries = {
        name: {"sha256": sha256_file(path), "size": path.stat().st_size}
        for name, path in sorted(files.items())
    }
    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"paths": paths, "files": entries, "digest": hashlib.sha256(canonical).hexdigest()}


def _trusted_historical_file(path: Path, expected_name: str) -> tuple[dict[str, Any], bool, str]:
    """验证历史文件所在运行的内部完整性；外部 CI 仍负责信任该历史运行身份。"""
    document = read_json(path)
    if path.name != expected_name:
        return document, False, f"历史文件名必须为 {expected_name}"
    try:
        integrity = verify_manifest(path.parent)
        manifest = read_json(path.parent / "manifest.json")
        record = manifest.get("files", {}).get(expected_name)
        trusted = (
            integrity["valid"]
            and record is not None
            and record.get("sha256") == sha256_file(path)
        )
        return document, trusted, "历史运行 manifest 与文件哈希一致" if trusted else "历史文件未通过 manifest 完整性校验"
    except IVTError as exc:
        return document, False, str(exc)


def _trusted_previous_gate(path: Path) -> tuple[dict[str, Any], bool, str]:
    document = read_json(path)
    try:
        integrity = verify_manifest(path.parent)
        actual_hash = sha256_file(path.parent / "manifest.json")
        trusted = (
            integrity["valid"]
            and document.get("verdict") == "PASS"
            and document.get("manifest_sha256") == actual_hash
            and isinstance(document.get("metrics"), dict)
            and isinstance(document.get("run_id"), str)
        )
        return document, trusted, "上一轮 PASS、manifest 和指标结构一致" if trusted else "上一轮报告必须是 PASS，且 manifest 哈希和完整性一致"
    except IVTError as exc:
        return document, False, str(exc)


def init_run(
    run_dir: str | Path,
    project_root: str | Path,
    mode: str,
    risk_level: str,
    run_id: str | None = None,
    source_paths: list[str] | None = None,
    input_paths: list[str] | None = None,
    revision: str | None = None,
    metric_baseline: str | Path | None = None,
    threshold_baseline: str | Path | None = None,
) -> dict[str, Any]:
    root = _project_root(project_root)
    directory = Path(run_dir).expanduser().resolve()
    if directory.exists():
        raise IVTError(f"运行目录已存在，拒绝覆盖: {directory}")
    if mode not in {"light", "full"}:
        raise IVTError("mode 必须为 light 或 full")
    if risk_level not in {"low", "medium", "high"}:
        raise IVTError("risk_level 必须为 low、medium 或 high")
    if risk_level == "high" and mode != "full":
        raise IVTError("高风险变更必须使用 full 模式")
    if not source_paths or not input_paths:
        raise IVTError("必须显式提供 source_paths 和 input_paths，绑定产品代码与需求/契约版本")
    identifier = run_id or f"ivt-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{os.getpid()}"
    _validate_id(identifier, "run_id")
    source_snapshot = _snapshot(root, source_paths)
    input_snapshot = _snapshot(root, input_paths)
    try:
        directory.mkdir(parents=True)
        for name in ("runs", "artifacts", "reports"):
            (directory / name).mkdir()
    except OSError as exc:
        raise IVTError(f"无法创建运行目录 {directory}: {exc}") from exc

    config = {
        "schema_version": SCHEMA_VERSION,
        "run_id": identifier,
        "mode": mode,
        "risk_level": risk_level,
        "project_root": str(root),
        "revision": revision,
        "created_at": utc_now(),
        "sandbox": "external-only",
    }
    write_json(directory / "run-config.json", config)
    write_json(
        directory / "source-baseline.json",
        {
            "schema_version": SCHEMA_VERSION,
            "run_id": identifier,
            "created_at": utc_now(),
            "revision": revision,
            "sources": source_snapshot,
            "inputs": input_snapshot,
        },
    )

    default_thresholds = read_json(ASSETS / "quality-thresholds.json")
    historical_thresholds = default_thresholds
    threshold_trusted = False
    threshold_reason = "未提供历史阈值；使用内置安全阈值"
    if threshold_baseline:
        historical_thresholds, threshold_trusted, threshold_reason = _trusted_historical_file(
            Path(threshold_baseline).expanduser().resolve(), "quality-thresholds.json"
        )
        if historical_thresholds.get("schema_version") != SCHEMA_VERSION:
            raise IVTError("历史阈值 schema_version 不受支持")
    # 历史输入只能提高安全要求，绝不能覆盖内置最低安全阈值。
    current_thresholds = dict(default_thresholds)
    for name, default_value in default_thresholds.items():
        historical_value = historical_thresholds.get(name, default_value)
        if name.startswith("min_") and isinstance(default_value, (int, float)) and isinstance(historical_value, (int, float)):
            current_thresholds[name] = max(default_value, historical_value)
        elif name.startswith("max_") and isinstance(default_value, (int, float)) and isinstance(historical_value, (int, float)):
            current_thresholds[name] = min(default_value, historical_value)
        elif isinstance(default_value, bool):
            current_thresholds[name] = default_value or historical_value is True
    write_json(directory / "threshold-baseline.json", historical_thresholds)
    write_json(directory / "quality-thresholds.json", current_thresholds)
    config["threshold_baseline_trusted"] = threshold_trusted
    config["threshold_baseline_reason"] = threshold_reason
    write_json(directory / "run-config.json", config)

    if metric_baseline:
        previous, metric_trusted, metric_reason = _trusted_previous_gate(Path(metric_baseline).expanduser().resolve())
        previous_metrics = previous.get("metrics", {})
        metric_document = {
            "schema_version": SCHEMA_VERSION,
            "available": metric_trusted,
            "trusted": metric_trusted,
            "reason": metric_reason,
            "source_run_id": previous.get("run_id"),
            "source_manifest_sha256": previous.get("manifest_sha256"),
            "metrics": {
                key: previous_metrics.get(key)
                for key in ("strong_assertion_ratio", "mutation_score", "effective_coverage")
            } if metric_trusted else {},
        }
    else:
        metric_document = {
            "schema_version": SCHEMA_VERSION,
            "available": False,
            "trusted": False,
            "reason": "未提供历史 gate-report.json；无法证明非退化，必须人工复核",
            "metrics": {},
        }
    config["metric_baseline_trusted"] = metric_document["available"]
    write_json(directory / "run-config.json", config)
    write_json(directory / "metric-baseline.json", metric_document)

    copies = {
        "assessment-template.json": "assessment.template.json",
        "audit-artifact.json": "audit-artifact.template.json",
        "coverage-artifact.json": "coverage-artifact.template.json",
        "mutation-artifact.json": "mutation-artifact.template.json",
        "flaky-artifact.json": "flaky-artifact.template.json",
        "risk-matrix.md": "risk-matrix.md",
        "test-strategy.md": "test-strategy.md",
        "test-case.json": "test-case.template.json",
        "defect-report.md": "defect-report.md",
        "uncovered-risks.md": "uncovered-risks.md",
        "gate-report.md": "gate-report.template.md",
    }
    for source, destination in copies.items():
        source_path = ASSETS / source
        if not source_path.is_file():
            raise IVTError(f"Skill 资源缺失: {source_path}")
        shutil.copyfile(source_path, directory / destination)
    return config


def verify_source_binding(run_dir: str | Path) -> dict[str, Any]:
    directory, config = _run_config(run_dir)
    baseline = read_json(directory / "source-baseline.json")
    root = _project_root(config["project_root"])
    problems: list[str] = []
    current: dict[str, Any] = {}
    for name in ("sources", "inputs"):
        original = baseline.get(name, {})
        paths = original.get("paths", [])
        if not isinstance(paths, list):
            raise IVTError(f"source-baseline {name}.paths 非法")
        snapshot = _snapshot(root, paths) if _collect_files(root, paths, allow_missing=True) else {"digest": None, "files": {}, "paths": paths}
        current[name] = {"digest": snapshot["digest"], "file_count": len(snapshot["files"])}
        if snapshot["digest"] != original.get("digest"):
            problems.append(f"{name} 内容已漂移: expected={original.get('digest')} actual={snapshot['digest']}")
    return {"valid": not problems, "problems": problems, "current": current}


def freeze_baseline(run_dir: str | Path, paths: list[str], actor: str = "execution-agent") -> dict[str, Any]:
    directory, config = _run_config(run_dir)
    _assert_unsealed(directory)
    if not paths:
        raise IVTError("至少提供一个 --path")
    baseline_path = directory / "baseline.json"
    if baseline_path.exists():
        raise IVTError("测试基线已冻结，拒绝覆盖")
    root = _project_root(config["project_root"])
    snapshot = _snapshot(root, paths)
    baseline = {
        "schema_version": SCHEMA_VERSION,
        "run_id": config["run_id"],
        "created_at": utc_now(),
        "actor": actor,
        "algorithm": "sha256",
        "paths": paths,
        "files": snapshot["files"],
        "digest": snapshot["digest"],
    }
    write_json(baseline_path, baseline)
    return baseline


def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass
    finally:
        process.wait()


def execute_command(
    run_dir: str | Path,
    evidence_id: str,
    command: list[str],
    sandbox_confirmed: bool,
    expected_exit_code: int = 0,
    timeout_seconds: float = 1800,
    actor: str = "execution-agent",
    test_ids: list[str] | None = None,
    requirement_ids: list[str] | None = None,
    risk_ids: list[str] | None = None,
    negative_case_id: str | None = None,
    negative_reason: str | None = None,
    negative_oracle: str | None = None,
    negative_approved_by: str | None = None,
) -> dict[str, Any]:
    directory, config = _run_config(run_dir)
    _assert_unsealed(directory)
    _validate_id(evidence_id, "evidence_id")
    if not sandbox_confirmed:
        raise IVTError("必须先在外部干净沙箱中运行并显式设置 --sandbox-confirmed")
    if not command:
        raise IVTError("测试命令不能为空")
    if timeout_seconds <= 0:
        raise IVTError("timeout 必须大于 0")
    negative_values = [negative_case_id, negative_reason, negative_oracle, negative_approved_by]
    if expected_exit_code != 0 and not all(value and value.strip() for value in negative_values):
        raise IVTError("预期非零退出必须提供 negative_case_id、reason、oracle 和独立审批人")
    before_binding = verify_source_binding(directory)
    if not before_binding["valid"]:
        raise IVTError("执行前源码/需求已漂移: " + "; ".join(before_binding["problems"]))
    evidence_path = directory / "runs" / f"{evidence_id}.json"
    log_path = directory / "runs" / f"{evidence_id}.log"
    if evidence_path.exists() or log_path.exists():
        raise IVTError(f"证据 ID 已存在: {evidence_id}")

    started_at = utc_now()
    started = time.monotonic()
    exit_code: int | None = None
    status = "failed"
    try:
        with log_path.open("wb") as log:
            process: subprocess.Popen[bytes] | None = None
            try:
                options: dict[str, Any] = {}
                if os.name == "posix":
                    options["start_new_session"] = True
                elif os.name == "nt":
                    options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
                process = subprocess.Popen(
                    command,
                    cwd=_project_root(config["project_root"]),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    shell=False,
                    **options,
                )
                deadline = time.monotonic() + timeout_seconds
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status = "timeout"
                        _terminate_process_group(process)
                        log.write(f"\n[IVT] TIMEOUT after {timeout_seconds} seconds; process group terminated\n".encode("utf-8"))
                        break
                    try:
                        exit_code = process.wait(timeout=min(0.1, remaining))
                        status = "passed" if exit_code == expected_exit_code else "failed"
                        break
                    except subprocess.TimeoutExpired:
                        log.flush()
                        if log_path.stat().st_size > MAX_LOG_BYTES:
                            status = "failed"
                            _terminate_process_group(process)
                            log.write(f"\n[IVT] LOG LIMIT {MAX_LOG_BYTES} bytes exceeded; process group terminated\n".encode("utf-8"))
                            break
            except OSError as exc:
                exit_code = 127
                log.write(f"\n[IVT] COMMAND START ERROR: {exc}\n".encode("utf-8"))
    except OSError as exc:
        raise IVTError(f"无法写入执行日志 {log_path}: {exc}") from exc

    after_binding = verify_source_binding(directory)
    if not after_binding["valid"]:
        status = "failed"
    evidence = {
        "schema_version": SCHEMA_VERSION,
        "evidence_id": evidence_id,
        "run_id": config["run_id"],
        "actor": actor,
        "command": command,
        "cwd": config["project_root"],
        "revision": config.get("revision"),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "machine": platform.machine(),
        },
        "started_at": started_at,
        "finished_at": utc_now(),
        "duration_seconds": round(time.monotonic() - started, 6),
        "expected_exit_code": expected_exit_code,
        "exit_code": exit_code,
        "test_status": status,
        "test_ids": test_ids or [],
        "requirement_ids": requirement_ids or [],
        "risk_ids": risk_ids or [],
        "negative_control": {
            "case_id": negative_case_id,
            "reason": negative_reason,
            "oracle": negative_oracle,
            "approved_by": negative_approved_by,
        } if expected_exit_code != 0 else None,
        "source_consistent": after_binding["valid"],
        "source_binding": after_binding,
        "log": {
            "path": log_path.relative_to(directory).as_posix(),
            "sha256": sha256_file(log_path),
            "size": log_path.stat().st_size,
        },
        "artifacts": [],
        "sandbox_confirmation": "caller-confirmed-external-sandbox",
    }
    write_json(evidence_path, evidence)
    return evidence


def register_artifact(
    run_dir: str | Path,
    evidence_id: str,
    kind: str,
    source: str | Path,
    actor: str = "execution-agent",
) -> dict[str, Any]:
    directory, _ = _run_config(run_dir)
    _assert_unsealed(directory)
    _validate_id(evidence_id, "evidence_id")
    evidence_path = directory / "runs" / f"{evidence_id}.json"
    evidence = read_json(evidence_path)
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_file():
        raise IVTError(f"产物不存在或不是文件: {source_path}")
    if source_path.stat().st_size > MAX_ARTIFACT_BYTES:
        raise IVTError(f"单个产物超过 {MAX_ARTIFACT_BYTES} 字节限制；请保留外部受控存储引用")
    existing_artifacts = evidence.get("artifacts", [])
    if len(existing_artifacts) >= MAX_ARTIFACTS_PER_RUN:
        raise IVTError(f"单次运行最多登记 {MAX_ARTIFACTS_PER_RUN} 个产物")
    total_size = sum(int(item.get("size", 0)) for item in existing_artifacts) + source_path.stat().st_size
    if total_size > MAX_TOTAL_ARTIFACT_BYTES:
        raise IVTError(f"单次运行产物总量超过 {MAX_TOTAL_ARTIFACT_BYTES} 字节限制")
    artifact_id = f"ART-{evidence_id}-{len(existing_artifacts) + 1}"
    destination = directory / "artifacts" / evidence_id / f"{artifact_id}-{source_path.name}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise IVTError(f"产物目标已存在: {destination}")
    try:
        shutil.copyfile(source_path, destination)
    except OSError as exc:
        raise IVTError(f"无法复制产物: {exc}") from exc
    artifact = {
        "artifact_id": artifact_id,
        "kind": kind,
        "source_name": source_path.name,
        "path": destination.relative_to(directory).as_posix(),
        "sha256": sha256_file(destination),
        "size": destination.stat().st_size,
        "registered_at": utc_now(),
        "actor": actor,
    }
    evidence.setdefault("artifacts", []).append(artifact)
    write_json(evidence_path, evidence)
    return artifact


def get_baseline_changes(run_dir: str | Path) -> list[dict[str, Any]]:
    directory, config = _run_config(run_dir)
    baseline = read_json(directory / "baseline.json")
    root = _project_root(config["project_root"])
    original = baseline.get("files", {})
    paths = baseline.get("paths", [])
    if not isinstance(original, dict) or not isinstance(paths, list):
        raise IVTError("baseline.json 结构非法")
    current_files = _collect_files(root, paths, allow_missing=True)
    current = {
        name: {"sha256": sha256_file(path), "size": path.stat().st_size}
        for name, path in current_files.items()
    }
    changes: list[dict[str, Any]] = []
    for name in sorted(set(original) | set(current)):
        old = original.get(name)
        new = current.get(name)
        if old is None:
            changes.append({"path": name, "change_type": "added", "current_sha256": new["sha256"]})
        elif new is None:
            changes.append({"path": name, "change_type": "deleted", "previous_sha256": old["sha256"]})
        elif old["sha256"] != new["sha256"]:
            changes.append({
                "path": name,
                "change_type": "modified",
                "previous_sha256": old["sha256"],
                "current_sha256": new["sha256"],
            })
    return changes


def _manifest_files(run_dir: Path) -> list[Path]:
    files = []
    for path in run_dir.rglob("*"):
        if path.is_symlink():
            raise IVTError(f"证据目录不允许符号链接: {path}")
        if path.is_file() and path.relative_to(run_dir).as_posix() not in EXCLUDED_FROM_MANIFEST:
            files.append(path)
    return sorted(files)


def seal_run(run_dir: str | Path, actor: str = "audit-agent") -> dict[str, Any]:
    directory, config = _run_config(run_dir)
    _assert_unsealed(directory)
    binding = verify_source_binding(directory)
    if not binding["valid"]:
        raise IVTError("源码/需求漂移，拒绝封存: " + "; ".join(binding["problems"]))
    entries = {
        path.relative_to(directory).as_posix(): {"sha256": sha256_file(path), "size": path.stat().st_size}
        for path in _manifest_files(directory)
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "run_id": config["run_id"],
        "sealed_at": utc_now(),
        "actor": actor,
        "algorithm": "sha256",
        "files": entries,
    }
    write_json(directory / "manifest.json", manifest)
    return manifest


def verify_manifest(run_dir: str | Path) -> dict[str, Any]:
    directory = Path(run_dir).expanduser().resolve()
    try:
        manifest = read_json(directory / "manifest.json")
        expected = manifest.get("files", {})
        if not isinstance(expected, dict):
            raise IVTError("manifest files 字段必须是对象")
        actual_paths = {path.relative_to(directory).as_posix(): path for path in _manifest_files(directory)}
        problems = []
        for name in sorted(set(expected) | set(actual_paths)):
            if name not in expected:
                problems.append(f"未封存新增文件: {name}")
                continue
            if name not in actual_paths:
                problems.append(f"封存文件缺失: {name}")
                continue
            if sha256_file(actual_paths[name]) != expected[name].get("sha256"):
                problems.append(f"哈希不匹配: {name}")
        return {"valid": not problems, "problems": problems, "checked_files": len(expected)}
    except IVTError as exc:
        return {"valid": False, "problems": [str(exc)], "checked_files": 0}


def _cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    return init_run(
        args.run_dir, args.project_root, args.mode, args.risk_level, args.run_id,
        args.source_path, args.input_path, args.revision, args.metric_baseline, args.threshold_baseline,
    )


def _cmd_freeze(args: argparse.Namespace) -> dict[str, Any]:
    baseline = freeze_baseline(args.run_dir, args.path, args.actor)
    return {"status": "frozen", "file_count": len(baseline["files"])}


def _cmd_run(args: argparse.Namespace) -> dict[str, Any]:
    result = execute_command(
        args.run_dir, args.evidence_id, args.command, args.sandbox_confirmed,
        args.expect_exit, args.timeout, args.actor, args.test_id, args.requirement_id, args.risk_id,
        args.negative_case_id, args.negative_reason, args.negative_oracle, args.negative_approved_by,
    )
    return {
        "status": "recorded",
        "evidence_id": result["evidence_id"],
        "test_status": result["test_status"],
        "exit_code": result["exit_code"],
        "source_consistent": result["source_consistent"],
    }


def _cmd_register(args: argparse.Namespace) -> dict[str, Any]:
    return register_artifact(args.run_dir, args.evidence_id, args.kind, args.path, args.actor)


def _cmd_baseline(args: argparse.Namespace) -> dict[str, Any]:
    directory, _ = _run_config(args.run_dir)
    _assert_unsealed(directory)
    changes = get_baseline_changes(directory)
    report = {"status": "compared", "change_count": len(changes), "changes": changes}
    write_json(directory / "reports" / "baseline-changes.json", report)
    return report


def _cmd_seal(args: argparse.Namespace) -> dict[str, Any]:
    manifest = seal_run(args.run_dir, args.actor)
    return {"status": "sealed", "file_count": len(manifest["files"])}


def _cmd_verify(args: argparse.Namespace) -> dict[str, Any]:
    return verify_manifest(args.run_dir)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    init = subparsers.add_parser("init", help="创建新证据目录并绑定源码/输入快照")
    init.add_argument("--project-root", required=True)
    init.add_argument("--run-dir", required=True)
    init.add_argument("--mode", choices=("light", "full"), required=True)
    init.add_argument("--risk-level", choices=("low", "medium", "high"), required=True)
    init.add_argument("--source-path", action="append", required=True, help="产品代码相对路径，可重复")
    init.add_argument("--input-path", action="append", required=True, help="需求/契约相对路径，可重复")
    init.add_argument("--run-id")
    init.add_argument("--revision", help="提交 ID 或其他不可变版本标识")
    init.add_argument("--metric-baseline", help="上一轮可信 gate-report.json")
    init.add_argument("--threshold-baseline", help="上一轮可信 quality-thresholds.json")
    init.set_defaults(func=_cmd_init)

    freeze = subparsers.add_parser("freeze", help="冻结测试文件 SHA-256 基线")
    freeze.add_argument("--run-dir", required=True)
    freeze.add_argument("--path", action="append", required=True)
    freeze.add_argument("--actor", default="execution-agent")
    freeze.set_defaults(func=_cmd_freeze)

    run = subparsers.add_parser("run", help="执行真实测试命令并记录证据")
    run.add_argument("--run-dir", required=True)
    run.add_argument("--evidence-id", required=True)
    run.add_argument("--actor", default="execution-agent")
    run.add_argument("--test-id", action="append", default=[])
    run.add_argument("--requirement-id", action="append", default=[])
    run.add_argument("--risk-id", action="append", default=[])
    run.add_argument("--sandbox-confirmed", action="store_true")
    run.add_argument("--expect-exit", type=int, default=0)
    run.add_argument("--negative-case-id", help="预期非零退出的负向用例 ID")
    run.add_argument("--negative-reason", help="为什么该非零退出代表负向测试成功")
    run.add_argument("--negative-oracle", help="可检查的预期失败 oracle")
    run.add_argument("--negative-approved-by", help="独立审批人")
    run.add_argument("--timeout", type=float, default=1800)
    run.add_argument("--command", nargs=argparse.REMAINDER, required=True)
    run.set_defaults(func=_cmd_run)

    register = subparsers.add_parser("register", help="复制并登记真实工具或规范化审计产物")
    register.add_argument("--run-dir", required=True)
    register.add_argument("--evidence-id", required=True)
    register.add_argument(
        "--kind",
        choices=("audit", "coverage", "mutation", "flaky", "static-analysis", "failure-reproduction", "environment", "other"),
        required=True,
    )
    register.add_argument("--path", required=True)
    register.add_argument("--actor", default="execution-agent")
    register.set_defaults(func=_cmd_register)

    baseline = subparsers.add_parser("baseline", help="比较当前测试与冻结基线")
    baseline.add_argument("--run-dir", required=True)
    baseline.set_defaults(func=_cmd_baseline)
    seal = subparsers.add_parser("seal", help="确认源码未漂移并封存证据目录")
    seal.add_argument("--run-dir", required=True)
    seal.add_argument("--actor", default="audit-agent")
    seal.set_defaults(func=_cmd_seal)
    verify = subparsers.add_parser("verify", help="验证封存完整性")
    verify.add_argument("--run-dir", required=True)
    verify.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
        print(json.dumps(result, ensure_ascii=False))
        if args.subcommand == "verify" and not result.get("valid", False):
            return 2
        return 0
    except IVTError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
