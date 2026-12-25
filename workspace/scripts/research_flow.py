"""Local experiment declarations and admission checks; never launches workloads.

Recorded resource probes and independent audits remain declarations.  This module
checks their identity and freshness, not live servers or scientific correctness.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import posixpath
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evidence_store import EvidenceStore, EvidenceStoreError, is_reparse


class FlowError(ValueError):
    """A declaration or state transition failed a local governance check."""


STUDY_KEYS = {"mechanism", "question", "intervention", "control", "data", "model", "evaluation"}
VOLATILE_KEYS = {"seed", "random_seed", "backend", "code_sha", "code_sha256",
                 "source_sha", "source_sha256", "experiment_id", "experiment_name",
                 "created_at", "created_at_utc", "timestamp", "timestamp_utc"}
STATES = {"planned", "admitted", "queued", "running", "completed", "verified", "failed", "cancelled"}
ADVANCE = {"planned": {"admitted", "cancelled"},
           "admitted": {"queued", "failed", "cancelled"},
           "queued": {"running", "failed", "cancelled"},
           "running": {"completed", "failed", "cancelled"},
           "completed": {"verified"}, "verified": set(), "failed": set(), "cancelled": set()}
ACTIVE = {"admitted", "queued", "running"}
RESERVED = ACTIVE | {"completed", "verified", "failed"}
RECEIPT_FIELDS = ("source", "backend", "verified", "verified_at_utc", "deadline_utc",
                  "identity", "project_root", "workspace_scope", "workspace_bytes", "gpu_available", "gpu_count")
FROZEN = ("protocol", "study", "study_signature", "history_review", "outcome_branches", "duplicate", "budget")


def _root(root):
    value = Path(root).resolve()
    if not value.is_dir():
        raise FlowError("workspace root must be an existing directory")
    return value


def _path(root, relative, *, exists=True):
    if not isinstance(relative, str) or not relative.strip():
        raise FlowError("evidence path must be a nonempty relative path")
    relative = relative.replace("\\", "/")
    path = Path(relative)
    if path.is_absolute() or re.match(r"^[A-Za-z]:", relative) or ".." in path.parts:
        raise FlowError("paths must stay inside the workspace root")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise FlowError("paths must stay inside the workspace root")
    if exists and not resolved.is_file():
        raise FlowError(f"evidence file missing: {relative}")
    return resolved


def _load(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"),
                           parse_constant=lambda value: (_ for _ in ()).throw(FlowError(f"nonfinite JSON: {value}")))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FlowError(f"cannot read JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise FlowError(f"JSON object required: {path}")
    return value


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise FlowError(f"{label} must be nonempty text")
    return value.strip()


def _number(value, label, *, positive=False, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FlowError(f"{label} must be a finite number")
    if value < 0 or (positive and value <= 0) or (integer and not isinstance(value, int)):
        raise FlowError(f"invalid {label}")
    return value


def _time(value, label):
    if isinstance(value, datetime):
        result = value
    else:
        text = _text(value, label)
        try:
            result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise FlowError(f"invalid {label}; use an absolute UTC timestamp") from exc
    if result.tzinfo is None or result.utcoffset() is None or result.utcoffset().total_seconds() != 0:
        raise FlowError(f"{label} must carry UTC timezone (Z or +00:00)")
    return result.astimezone(timezone.utc)


def _now(now=None):
    return datetime.now(timezone.utc) if now is None else _time(now, "now")


def _stamp(now):
    return now.isoformat().replace("+00:00", "Z")


def _reference(root, ref, *, context="active"):
    try:
        EvidenceStore(root).verify_ref(ref, context=context)
    except EvidenceStoreError as exc:
        raise FlowError(str(exc)) from exc
    return _path(root, ref["path"], exists=context == "active")


def _normalize(value):
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    if isinstance(value, dict):
        return {str(key): _normalize(item) for key, item in sorted(value.items())
                if str(key).casefold() not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    raise FlowError("study must contain finite JSON values")


def study_signature(study):
    if not isinstance(study, dict) or set(study) != STUDY_KEYS:
        raise FlowError("study must contain exactly mechanism/question/intervention/control/data/model/evaluation")
    for key, value in study.items():
        if value is None or value == "" or value == [] or value == {}:
            raise FlowError(f"study.{key} must describe the experiment")
    _text(study["mechanism"], "study.mechanism")
    _text(study["question"], "study.question")
    return _digest(_normalize(study))


def _budget(budget):
    if not isinstance(budget, dict) or not isinstance(budget.get("time"), dict) or not isinstance(budget.get("storage"), dict):
        raise FlowError("complete time and storage budget required")
    time = budget["time"]
    estimate = _number(time.get("estimated_seconds"), "estimated_seconds", positive=True)
    reserve = _number(time.get("reserve_fraction"), "reserve_fraction")
    if reserve < .25 or reserve >= 1:
        raise FlowError("reserve_fraction must be at least 0.25 and below 1")
    storage = budget["storage"]
    for key in ("workspace_bytes", "additional_bytes", "reserve_bytes", "hard_limit_bytes", "write_pause_bytes"):
        _number(storage.get(key), key, integer=True)
    if storage["reserve_bytes"] < 1_000_000_000:
        raise FlowError("storage must include at least 1GB reserve")
    if not 0 < storage["write_pause_bytes"] <= storage["hard_limit_bytes"]:
        raise FlowError("write_pause_bytes must be positive and at most hard_limit_bytes")
    return _number(estimate * (1 + reserve), "complete time including reserve", positive=True)


def _project_root(value):
    value = _text(value, "project_root").replace("\\", "/")
    if not (value.startswith("/") or re.match(r"^[A-Za-z]:/", value)) or ".." in value.split("/"):
        raise FlowError("project_root must be an absolute project directory")
    normalized = posixpath.normpath(value).rstrip("/")
    if not normalized or re.fullmatch(r"[A-Za-z]:", normalized):
        raise FlowError("project_root must name a project, not the filesystem root")
    return normalized.casefold() if re.match(r"^[A-Za-z]:/", normalized) else normalized


def _receipt(root, receipt):
    if not isinstance(receipt, dict):
        raise FlowError("verified backend resource receipt required")
    if receipt.get("source") != "live_probe" or receipt.get("verified") is not True:
        raise FlowError("resource receipt must declare a verified live_probe")
    if receipt.get("backend") not in {"haios", "5090", "local"}:
        raise FlowError("unsupported backend")
    if receipt.get("workspace_scope") != "whole_project_root":
        raise FlowError("resource probe must cover whole_project_root")
    _text(receipt.get("identity"), "backend identity")
    project = _project_root(receipt.get("project_root"))
    if receipt["backend"] == "local" and _project_root(str(root)) != project:
        raise FlowError("local receipt must measure this workspace root")
    _number(receipt.get("workspace_bytes"), "receipt.workspace_bytes", integer=True)
    if not isinstance(receipt.get("gpu_available"), bool):
        raise FlowError("gpu_available must be a boolean")
    count = _number(receipt.get("gpu_count"), "receipt.gpu_count", integer=True)
    if (receipt["backend"] == "local" and count != 0) or (receipt["backend"] != "local" and count < 1):
        raise FlowError("gpu_count must be zero for local CPU or positive for remote GPU")
    if receipt["backend"] == "local" and receipt["gpu_available"] is not False:
        raise FlowError("local backend is CPU-only; GPU work requires a counted GPU backend")
    _time(receipt.get("verified_at_utc"), "verified_at_utc")
    _time(receipt.get("deadline_utc"), "deadline_utc")
    evidence = _load(_reference(root, receipt.get("evidence")))
    for key in RECEIPT_FIELDS:
        if key not in evidence or type(evidence[key]) is not type(receipt[key]) or evidence[key] != receipt[key]:
            raise FlowError(f"resource receipt differs from probe evidence: {key}")
    if evidence.get("storage_measurement_schema") == "compute-project-account-v1":
        raw = _load(_reference(root, evidence.get("measurement_evidence")))
        if raw.get("schema") != "compute-inspection-v1":
            raise FlowError("separate project/account bytes require compute-inspection-v1 measurement evidence")
        for key in ("identity", "project_root"):
            if raw.get(key) != receipt[key]:
                raise FlowError(f"resource project identity differs from raw measurement: {key}")
        project_bytes = _number(raw.get("project_bytes"), "measured project_bytes", integer=True)
        mount_bytes = _number(raw.get("storage_scope_bytes"), "measured storage_scope_bytes", integer=True)
        if receipt["workspace_bytes"] != project_bytes or evidence.get("project_bytes") != project_bytes:
            raise FlowError("receipt workspace_bytes must match the raw complete project_bytes")
        if evidence.get("mount_bytes") != mount_bytes or mount_bytes < project_bytes:
            raise FlowError("account mount bytes differ from raw complete storage scope measurement")
        for key in ("storage_scope", "scope_mount_source", "accounting_complete", "nested_mounts",
                    "scope_is_mount_root", "mount_inventory_complete", "free_disk_bytes"):
            if evidence.get(key) != raw.get(key):
                raise FlowError(f"resource storage metadata differs from raw measurement: {key}")
    return receipt


def _execution(root, record, ref):
    value = _load(_reference(root, ref))
    if value.get("schema") != "research-execution-v1":
        raise FlowError("running requires a research-execution-v1 run identity")
    if value.get("experiment_id") != record["id"] or value.get("protocol_sha256") != record["protocol"]["sha256"]:
        raise FlowError("run identity must bind this experiment id and frozen protocol")
    for key in ("backend", "identity"):
        if value.get(key) != record["receipt"][key]:
            raise FlowError(f"execution identity differs from resource receipt: {key}")
    project = _project_root(value.get("project_root"))
    if project != _project_root(record["receipt"]["project_root"]):
        raise FlowError("execution project_root differs from resource probe")
    run = _project_root(value.get("run_path"))
    if ".." in run.split("/") or not (run == project or run.startswith(project + "/")):
        raise FlowError("execution run_path must stay below its project_root")
    if not isinstance(value.get("source_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", value["source_sha256"]):
        raise FlowError("execution requires source_sha256 identity")
    if any(key in value for key in ("credentials", "password", "private_key", "api_token")):
        raise FlowError("execution evidence must not include credentials")
    return value


def _completion(root, record, ref, *, successful=False):
    value = _load(_reference(root, ref))
    if value.get("schema") != "research-completion-v1":
        raise FlowError("completion requires research-completion-v1 terminal receipt")
    if value.get("experiment_id") != record["id"] or value.get("protocol_sha256") != record["protocol"]["sha256"] or value.get("execution_sha256") != record.get("execution", {}).get("sha256"):
        raise FlowError("completion must bind this experiment, protocol and execution")
    for key in ("backend", "identity"):
        if value.get(key) != record["receipt"][key]:
            raise FlowError(f"completion identity differs from execution receipt: {key}")
    exit_code = value.get("exit_code")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        raise FlowError("completion requires integer exit_code")
    if successful and exit_code != 0:
        raise FlowError("nonzero exit must be recorded as failed, not completed")
    counts = value.get("execution_counts")
    if not isinstance(counts, dict) or not counts:
        raise FlowError("completion requires actual execution_counts")
    for key, amount in counts.items():
        _text(key, "execution count name")
        _number(amount, "execution count")
    return value


def _verification(root, evidence, record):
    if not isinstance(evidence, dict) or set(evidence) != {"report", "metrics", "independent_audit", "verdict"}:
        raise FlowError("verified requires report/metrics/independent_audit references and declared verdict")
    paths = [_reference(root, evidence[key]) for key in ("report", "metrics", "independent_audit")]
    if len(set(paths)) != 3:
        raise FlowError("report, metrics and independent audit must have distinct evidence paths")
    _text(evidence["verdict"], "declared scientific verdict")
    audit = _load(paths[2])
    if audit.get("schema") != "research-independent-audit-v1":
        raise FlowError("independent audit requires research-independent-audit-v1 identity")
    expected = {"experiment_id": record["id"], "protocol_sha256": record["protocol"]["sha256"],
                "execution_sha256": record["execution"]["sha256"],
                "report_sha256": evidence["report"]["sha256"], "metrics_sha256": evidence["metrics"]["sha256"],
                "verdict": evidence["verdict"]}
    if any(audit.get(key) != value for key, value in expected.items()):
        raise FlowError("independent audit identity differs from declared experiment/report/metrics/verdict")


def _frozen_hash(record):
    return _digest({key: record[key] for key in FROZEN})


def _validate_record(root, record, *, references=True):
    if record.get("schema") != "research-experiment-v1" or record.get("state") not in STATES:
        raise FlowError("invalid experiment schema/state")
    _identifier(record.get("id"))
    _number(record.get("revision"), "revision", positive=True, integer=True)
    if record.get("study_signature") != study_signature(record.get("study")) or record.get("plan_sha256") != _frozen_hash(record):
        raise FlowError("frozen experiment plan changed")
    _budget(record["budget"])
    if not isinstance(record["history_review"], list) or not record["history_review"]:
        raise FlowError("history_review requires real evidence")
    for review in record["history_review"]:
        if not isinstance(review, dict):
            raise FlowError("invalid history review")
        _text(review.get("new_information"), "history_review.new_information")
        _text(review.get("stop_branch"), "history_review.stop_branch")
    if not isinstance(record["outcome_branches"], dict) or set(record["outcome_branches"]) != {"support", "refute", "inconclusive"}:
        raise FlowError("outcome branches require support/refute/inconclusive")
    for value in record["outcome_branches"].values():
        _text(value, "outcome branch")
    if not isinstance(record["duplicate"], dict) or record["duplicate"].get("kind") not in {"novel", "replication", "bugfix", "hardware_transfer"}:
        raise FlowError("invalid duplicate declaration")
    if record["duplicate"]["kind"] != "novel":
        _text(record["duplicate"].get("rationale"), "duplicate rationale")
    history = record.get("history")
    if not isinstance(history, list) or not history or history[0].get("state") != "planned":
        raise FlowError("experiment state history must start at planned")
    previous = "planned"
    for index, event in enumerate(history):
        _time(event.get("at_utc"), "state history timestamp")
        state = event.get("state")
        if index and state != previous and state not in ADVANCE.get(previous, set()):
            raise FlowError("experiment state history contains skipped transition")
        if index and state == previous and (event.get("receipt_refresh") is not True or state not in {"planned", "admitted", "queued", "running"}):
            raise FlowError("same-state history requires explicit receipt refresh")
        previous = state
    if previous != record["state"] or len(history) != record["revision"]:
        raise FlowError("state, revision and history differ")
    started = any(event.get("state") == "running" for event in history)
    if record.get("ever_running") is not started:
        raise FlowError("ever_running differs from state history")
    reservation = _number(record.get("reservation_gpu_seconds"), "reservation_gpu_seconds")
    if record["state"] in RESERVED or (record["state"] == "cancelled" and started):
        receipt = record.get("receipt")
        if not isinstance(receipt, dict):
            raise FlowError("admitted experiment requires resource receipt")
        expected = _budget(record["budget"]) * _number(receipt.get("gpu_count"), "receipt.gpu_count", integer=True)
        if reservation != expected:
            raise FlowError("reservation differs from complete frozen budget")
    elif reservation != 0:
        raise FlowError("unadmitted plan cannot reserve GPU budget")
    if references:
        _reference(root, record["protocol"])
        for review in record["history_review"]:
            _reference(root, review, context="historical")
        if record.get("receipt") is not None:
            _receipt(root, record["receipt"])
        if started:
            _execution(root, record, record.get("execution"))
        if record["state"] in {"completed", "verified"}:
            _completion(root, record, record.get("completion"), successful=True)
        elif started and record["state"] in {"failed", "cancelled"}:
            _completion(root, record, record.get("completion"))
        elif record.get("completion"):
            _completion(root, record, record["completion"])
        if record.get("evidence"):
            for key in ("report", "metrics", "independent_audit"):
                if key in record["evidence"]:
                    _reference(root, record["evidence"][key])
        if record["state"] == "verified":
            _verification(root, record.get("evidence"), record)
    return record


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,95}", value):
        raise FlowError("experiment id must use lowercase letters, digits, '-' or '_' (max 96)")
    return value


def _folder(root):
    return _path(root, "research/experiments", exists=False)


def list_records(root):
    root = _root(root)
    folder = _folder(root)
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        record = _load(_path(root, path.relative_to(root).as_posix()))
        _validate_record(root, record, references=False)
        if path.stem != record["id"]:
            raise FlowError(f"experiment filename and id differ: {path.name}")
        records.append(record)
    return records


def _record(root, experiment_id):
    experiment_id = _identifier(experiment_id)
    record = _load(_path(root, f"research/experiments/{experiment_id}.json"))
    if record.get("id") != experiment_id:
        raise FlowError("experiment filename and id differ")
    return _validate_record(root, record)


def duplicates(root, study, exclude_id=None):
    signature = study_signature(study)
    matches = [{"id": row["id"], "state": row["state"], "protocol": row["protocol"]}
               for row in list_records(root) if row["id"] != exclude_id and row["study_signature"] == signature]
    return {"study_signature": signature, "matches": matches,
            "semantic_novelty_verified": False}


@contextmanager
def _transaction(root):
    lock = _path(root, "research/.research-flow.lock", exists=False)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise FlowError("registry transaction locked; unknown owner is never removed automatically") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"pid": os.getpid(), "created_at_utc": _stamp(_now())}))
            stream.flush()
            os.fsync(stream.fileno())
        yield
    finally:
        lock.unlink()


def _write(path, record, *, create=False):
    raw = json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if create:
        # Hard-link a complete temporary file: creation is exclusive and readers
        # cannot observe a partly-written JSON record.  No fallback overwrites.
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".flow-", suffix=".tmp", delete=False) as stream:
                temp = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temp, path)
        except FileExistsError as exc:
            raise FlowError("experiment id already registered; overwrite refused") from exc
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    else:
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".flow-", suffix=".tmp", delete=False) as stream:
                temp = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


def register(root, experiment_id, plan):
    root = _root(root)
    experiment_id = _identifier(experiment_id)
    allowed = set(FROZEN) - {"study_signature"} | {"receipt"}
    if not isinstance(plan, dict) or set(plan) - allowed or set(FROZEN) - {"study_signature"} - set(plan):
        raise FlowError("plan requires protocol/study/history_review/outcome_branches/duplicate/budget; no internal fields")
    # A JSON roundtrip also isolates the stored object from caller mutations.
    try:
        plan = json.loads(json.dumps(plan, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise FlowError("plan must be finite JSON") from exc
    _reference(root, plan["protocol"])
    signature = study_signature(plan["study"])
    reviews = plan["history_review"]
    if not isinstance(reviews, list) or not reviews:
        raise FlowError("history_review requires at least one real report/baseline/source")
    for review in reviews:
        _reference(root, review, context="historical")
        _text(review.get("new_information"), "history_review.new_information")
        _text(review.get("stop_branch"), "history_review.stop_branch")
    branches = plan["outcome_branches"]
    if not isinstance(branches, dict) or set(branches) != {"support", "refute", "inconclusive"}:
        raise FlowError("outcome_branches requires support/refute/inconclusive")
    for value in branches.values():
        _text(value, "outcome branch")
    duplicate = plan["duplicate"]
    if not isinstance(duplicate, dict) or duplicate.get("kind") not in {"novel", "replication", "bugfix", "hardware_transfer"}:
        raise FlowError("duplicate.kind must be novel/replication/bugfix/hardware_transfer")
    if duplicate["kind"] != "novel":
        _text(duplicate.get("rationale"), "explicit duplicate rationale")
    _budget(plan["budget"])
    if plan.get("receipt") is not None:
        _receipt(root, plan["receipt"])
    now = _stamp(_now())
    record = {**plan, "schema": "research-experiment-v1", "id": experiment_id,
              "revision": 1, "state": "planned", "study_signature": signature,
              "created_at_utc": now, "updated_at_utc": now, "ever_running": False,
              "reservation_gpu_seconds": 0, "receipt": plan.get("receipt"),
              "history": [{"state": "planned", "at_utc": now}], "validation": "declared"}
    record["plan_sha256"] = _frozen_hash(record)
    with _transaction(root):
        path = _path(root, f"research/experiments/{experiment_id}.json", exists=False)
        if path.exists():
            raise FlowError("experiment id already registered; overwrite refused")
        matching = duplicates(root, plan["study"])["matches"]
        if matching and duplicate["kind"] == "novel":
            raise FlowError("exact study duplicate; declare replication/bugfix/hardware_transfer and rationale")
        record["duplicate_matches_at_registration"] = [row["id"] for row in matching]
        _write(path, record, create=True)
    return record


def _workflow(root):
    workflow = _load(_path(root, "research/workflow.json"))
    if workflow.get("schema") != "research-workflow-v1" or workflow.get("lifecycle") not in {"active", "shelved"}:
        raise FlowError("explicit research-workflow-v1 lifecycle active/shelved required")
    if workflow.get("scientific_execution", "local_allowed") not in ("server_only", "local_allowed"):
        raise FlowError("scientific_execution must be server_only or local_allowed")
    if type(workflow.get("server_storage_configured", True)) is not bool:
        raise FlowError("server_storage_configured must be a boolean")
    _number(workflow.get("max_concurrent"), "max_concurrent", positive=True, integer=True)
    _number(workflow.get("receipt_max_age_seconds"), "receipt_max_age_seconds", positive=True)
    limits = workflow.get("storage_limits")
    if not isinstance(limits, dict):
        raise FlowError("workflow storage_limits required")
    for key in ("hard_limit_bytes", "write_pause_bytes", "reserve_bytes"):
        _number(limits.get(key), f"workflow.{key}", positive=True, integer=True)
    if not limits["write_pause_bytes"] <= limits["hard_limit_bytes"] or limits["reserve_bytes"] < 1_000_000_000:
        raise FlowError("invalid workflow storage limits")
    if "storage_lifecycle" in workflow:
        _storage_lifecycle(root, workflow["storage_lifecycle"])
    return workflow


def _storage_lifecycle(root, policy):
    """Optional retention rule; never replaces physical/run storage budgets."""
    if not isinstance(policy, dict) or policy.get("schema") != "server-storage-lifecycle-v1":
        raise FlowError("storage_lifecycle requires server-storage-lifecycle-v1")
    if policy.get("backend") != "haios" or policy.get("scope_kind") != "account_workspace":
        raise FlowError("storage_lifecycle must identify the HAIOS account workspace")
    scope = _project_root(policy.get("storage_scope"))
    if not scope.startswith("/") or policy["storage_scope"] != scope:
        raise FlowError("storage_lifecycle requires a normalized absolute account storage_scope")
    for key in ("account_id", "account_mount_source"):
        _text(policy.get(key), f"storage_lifecycle.{key}")
    if policy["account_mount_source"] in {"withheld", "unknown"}:
        raise FlowError("storage_lifecycle requires an identified account mount source")
    if policy.get("release_limit_bytes") != 250_000_000_000 or type(policy.get("release_limit_bytes")) is not int:
        raise FlowError("HAIOS release_limit_bytes must be exactly 250000000000; equality is rejected")
    age = _number(policy.get("observation_max_age_seconds"), "storage_lifecycle.observation_max_age_seconds", positive=True)
    if age > 300:
        raise FlowError("release observation freshness must be at most 300 seconds")
    _reference(root, policy.get("source_evidence"))
    return policy


def release_storage_check(root, observation_ref, now=None):
    """Validate fresh byte-bound account storage declarations; never stop a server.

    A SHA-bound measurement constrains the observation wrapper. This is a local
    evidence check, not a live remeasurement, ownership audit or release command.
    """
    root = _root(root)
    instant = _now(now)
    workflow = _workflow(root)
    policy = _storage_lifecycle(root, workflow.get("storage_lifecycle"))
    value = _load(_reference(root, observation_ref))
    if value.get("schema") != "compute-storage-observation-v1":
        raise FlowError("release requires compute-storage-observation-v1")
    for key in ("backend", "scope_kind", "storage_scope", "account_id"):
        if value.get(key) != policy[key]:
            raise FlowError(f"release observation differs from the account policy: {key}")
    for key in ("identity", "workload_id", "workload_name"):
        _text(value.get(key), f"release observation.{key}")
    if value.get("scope_mount_source") != policy["account_mount_source"]:
        raise FlowError("release observation does not bind the actual account mount source")
    if value.get("accounting_complete") is not True or value.get("nested_mounts") != []:
        raise FlowError("release requires complete whole-account accounting without unscanned child mounts")
    age = (instant - _time(value.get("checked_at_utc"), "release checked_at_utc")).total_seconds()
    if age < 0 or age > policy["observation_max_age_seconds"]:
        raise FlowError("release storage observation is stale or from the future")
    allocated = _number(value.get("allocated_bytes"), "release allocated_bytes", integer=True)
    apparent = _number(value.get("apparent_bytes"), "release apparent_bytes", integer=True)
    raw = _load(_reference(root, value.get("source_evidence")))
    if raw.get("schema") != "compute-inspection-v1":
        raise FlowError("release source must be a recorded compute-inspection-v1 measurement")
    if raw.get("scope_is_mount_root") is not True or raw.get("mount_inventory_complete") is not True:
        raise FlowError("release source must identify the complete account mount, not only a project directory")
    pairs = {"identity": "identity", "backend": "backend", "workload_id": "workload_id",
             "workload_name": "workload_name", "checked_at_utc": "checked_at_utc",
             "storage_scope": "storage_scope", "scope_mount_source": "scope_mount_source",
             "accounting_complete": "accounting_complete", "nested_mounts": "nested_mounts",
             "allocated_bytes": "storage_scope_allocated_bytes",
             "apparent_bytes": "storage_scope_apparent_bytes"}
    for target, source in pairs.items():
        if type(value.get(target)) is not type(raw.get(source)) or value.get(target) != raw.get(source):
            raise FlowError(f"release observation differs from measured source bytes: {target}")
    measured = max(allocated, apparent)
    if measured >= policy["release_limit_bytes"]:
        raise FlowError("whole account workspace must be strictly below 250000000000 bytes before release")
    return {"ok": True, "phase": "release_retention", "account_workspace_bytes": measured,
            "release_limit_bytes": policy["release_limit_bytes"], "observation_age_seconds": age,
            "observation_evidence": observation_ref, "measurement_evidence": value["source_evidence"],
            "validation_scope": "recorded fresh byte-bound whole-account measurement; no live remeasurement",
            "server_released": False, "automatic_deletion": False}


def check_execution_location(root, record, backend, *, workflow=None):
    """Enforce current launch policy without reclassifying historical records."""
    root = _root(root)
    workflow = _workflow(root) if workflow is None else workflow
    if workflow.get("scientific_execution", "local_allowed") != "server_only" or backend != "local":
        return
    try:
        protocol = _load(_reference(root, record.get("protocol")))
    except FlowError as exc:
        raise FlowError("server_only permits local execution only for a frozen engineering_smoke JSON protocol") from exc
    if (protocol.get("schema") != "compute-protocol-v1" or
            protocol.get("purpose") != "engineering_smoke" or "scientific" in protocol):
        raise FlowError("server_only forbids local scientific or unclassified execution; only engineering_smoke is permitted")


def _local_bytes(root):
    total = 0
    for folder, directories, files in os.walk(root, followlinks=False):
        for name in directories + files:
            path = Path(folder) / name
            if not path.resolve().is_relative_to(root):
                raise FlowError("local workspace has a symlink/junction outside root")
            if is_reparse(path):
                raise FlowError("local workspace probe refuses symlink/junction accounting")
        for name in files:
            total += (Path(folder) / name).stat().st_size
    return total


def local_storage_check(root, additional_bytes=0, *, scope="workspace"):
    """Check only the configured scope; transfer staging is not workspace storage.

    Transfer callers must pass scope="transfer" and include partial/duplicate
    files in the configured staging directory. Legacy policies without a scope
    retain their explicit workspace budget. This check never deletes files.
    """
    root = _root(root)
    policy_path = _path(root, "configs/local-storage.json", exists=False)
    if not policy_path.is_file():
        return None
    policy = _load(policy_path)
    if policy.get("schema") != "local-storage-policy-v1":
        raise FlowError("invalid local storage policy")
    policy_scope = policy.get("scope", "workspace")
    if scope not in {"workspace", "transfer"} or policy_scope not in {"workspace", "transfer"}:
        raise FlowError("invalid local storage scope")
    if scope != policy_scope:
        return None
    limit = _number(policy.get("budget_bytes"), "local storage budget", positive=True, integer=True)
    amount = _number(additional_bytes, "additional local bytes", integer=True)
    if scope == "transfer":
        directory = _path(root, policy.get("directory"), exists=False)
        raw_directory = root / policy["directory"]
        if any(is_reparse(p) for p in (raw_directory, *raw_directory.parents) if p.is_relative_to(root) and p.exists()):
            raise FlowError("transfer directory must not traverse symlinks or junctions")
        if directory == root:
            raise FlowError("transfer directory must be separate from the workspace root")
        if directory.exists() and not directory.is_dir():
            raise FlowError("transfer directory is not a directory")
        measured = _local_bytes(directory) if directory.exists() else 0
        if measured + amount > limit:
            raise FlowError("local transfer storage budget exceeded; keep workspace evidence unchanged")
        return {"local_transfer_bytes": measured, "local_transfer_projected_bytes": measured + amount,
                "local_transfer_budget_bytes": limit, "automatic_deletion": False}
    measured = _local_bytes(root)
    if measured + amount > limit:
        raise FlowError("local daily storage budget exceeded; keep existing evidence and reduce new local assets")
    return {"local_workspace_bytes": measured, "local_projected_bytes": measured + amount,
            "local_budget_bytes": limit, "automatic_deletion": False}


def _preflight(root, record, now):
    checks = {}
    errors = []
    warnings = ["Local declarations do not prove semantic novelty, scientific success, platform billing or current remote availability."]
    try:
        _validate_record(root, record)
        workflow = _workflow(root)
        if workflow["lifecycle"] != "active":
            raise FlowError("research lifecycle is shelved; experiment admission and launch are forbidden")
        auth = _load(_reference(root, workflow.get("authorization")))
        if auth.get("schema") != "research-authorization-v1" or auth.get("authorized") is not True:
            raise FlowError("explicit research authorization required")
        for key in ("allowed_backends", "allowed_mechanisms"):
            values = auth.get(key)
            if not isinstance(values, list) or not values or not all(isinstance(value, str) and value.strip() for value in values):
                raise FlowError(f"authorization {key} must be a nonempty list")
        if not set(auth["allowed_backends"]) <= {"haios", "5090", "local"}:
            raise FlowError("authorization names an unsupported backend")
        expiry = _time(auth.get("expires_at_utc"), "authorization.expires_at_utc")
        if expiry <= now:
            raise FlowError("research authorization expired")
        experiment_limit = _number(auth.get("max_experiment_seconds"), "max_experiment_seconds", positive=True)
        total_limit = _number(auth.get("max_total_gpu_seconds"), "max_total_gpu_seconds", positive=True)
        gpu_limit = _number(auth.get("max_gpus_per_experiment"), "max_gpus_per_experiment", positive=True, integer=True)
        receipt = _receipt(root, record.get("receipt"))
        check_execution_location(root, record, receipt["backend"], workflow=workflow)
        checks["scientific_execution"] = workflow.get("scientific_execution", "local_allowed")
        if receipt["backend"] != "local" and workflow.get("server_storage_configured", True) is False:
            raise FlowError("server storage budget not configured; set actual authorized server limits and plan")
        if receipt["gpu_count"] > gpu_limit:
            raise FlowError("GPU count exceeds per-experiment authorization")
        if receipt["backend"] not in auth.get("allowed_backends", []):
            raise FlowError("backend outside research authorization")
        if record["study"]["mechanism"] not in auth.get("allowed_mechanisms", []) and "*" not in auth.get("allowed_mechanisms", []):
            raise FlowError("mechanism outside research authorization")
        age = (now - _time(receipt["verified_at_utc"], "verified_at_utc")).total_seconds()
        if age < 0 or age > workflow["receipt_max_age_seconds"]:
            raise FlowError("resource probe receipt is stale or from the future")
        if receipt["backend"] != "local" and not receipt["gpu_available"]:
            raise FlowError("resource probe did not verify available GPU")
        deadline = min(expiry, _time(receipt["deadline_utc"], "deadline_utc"))
        conservative = _budget(record["budget"])
        remaining = (deadline - now).total_seconds()
        checks.update(backend=receipt["backend"], resource_probe_age_seconds=age,
                      conservative_seconds=conservative, remaining_seconds=remaining,
                      deadline_utc=_stamp(deadline), resource_verification="recorded_probe_only",
                      authorization=workflow["authorization"], authorization_snapshot=auth,
                      workflow_snapshot=workflow,
                      workflow_sha256=hashlib.sha256((root / "research/workflow.json").read_bytes()).hexdigest(),
                      resource_evidence=receipt["evidence"])
        if conservative > experiment_limit:
            raise FlowError("complete time budget including reserve exceeds authorization per-experiment limit")
        if remaining <= 0 or conservative > remaining:
            raise FlowError("complete time budget plus at least 25% reserve exceeds absolute UTC deadline")
        storage = record["budget"]["storage"]
        limits = workflow["storage_limits"]
        if storage["hard_limit_bytes"] > limits["hard_limit_bytes"] or storage["write_pause_bytes"] > limits["write_pause_bytes"] or storage["reserve_bytes"] < limits["reserve_bytes"]:
            raise FlowError("experiment storage budget weakens workflow limits")
        base = max(storage["workspace_bytes"], receipt["workspace_bytes"])
        if receipt["backend"] == "local":
            base = max(base, _local_bytes(root))
        others = [row for row in list_records(root) if row["id"] != record["id"]]
        shared = [row for row in others if row["state"] in ACTIVE
                  and row.get("receipt", {}).get("backend") == receipt["backend"]
                  and row["receipt"]["identity"] == receipt["identity"]
                  and _project_root(row["receipt"].get("project_root")) == _project_root(receipt["project_root"])]
        shared_additions = sum(row["budget"]["storage"]["additional_bytes"] for row in shared)
        if receipt["backend"] == "local":
            local_check = local_storage_check(root, shared_additions + storage["additional_bytes"])
            if local_check is not None:
                checks.update(local_check)
        base = max([base] + [max(row["budget"]["storage"]["workspace_bytes"], row["receipt"]["workspace_bytes"]) for row in shared])
        reserve = max([storage["reserve_bytes"]] + [row["budget"]["storage"]["reserve_bytes"] for row in shared])
        projected = base + shared_additions + storage["additional_bytes"] + reserve
        checks.update(workspace_bytes=base, projected_workspace_bytes=projected,
                      other_active_additional_bytes=shared_additions)
        if receipt["backend"] == "haios" and "storage_lifecycle" in workflow:
            policy = workflow["storage_lifecycle"]
            measured = _load(_reference(root, receipt["evidence"]))
            if measured.get("storage_scope") != policy["storage_scope"] or measured.get("scope_mount_source") != policy["account_mount_source"]:
                raise FlowError("running storage probe must cover the actual whole account mount")
            if (measured.get("accounting_complete") is not True or measured.get("nested_mounts") != []
                    or measured.get("scope_is_mount_root") is not True or measured.get("mount_inventory_complete") is not True):
                raise FlowError("running storage accounting must cover the complete account mount")
            free = _number(measured.get("free_disk_bytes"), "physical free_disk_bytes", integer=True)
            needed = shared_additions + storage["additional_bytes"] + reserve
            if needed >= free:
                raise FlowError("planned additions and reserve reach physical free disk space")
            account_bytes = measured.get("mount_bytes", measured.get("workspace_bytes"))
            account_bytes = _number(account_bytes, "running account workspace bytes", integer=True)
            if account_bytes < receipt["workspace_bytes"]:
                raise FlowError("whole account bytes cannot be below the project measurement")
            checks.update(storage_phase="running", account_workspace_bytes=account_bytes,
                          release_retention_limit_bytes=policy["release_limit_bytes"],
                          release_retention_applies_during_run=False,
                          physical_free_disk_bytes=free, required_additional_disk_bytes=needed)
        if projected >= min(storage["write_pause_bytes"], limits["write_pause_bytes"]) or projected > min(storage["hard_limit_bytes"], limits["hard_limit_bytes"]):
            raise FlowError("whole workspace plus additions and reserve reaches storage pause/hard limit")
        matching = duplicates(root, record["study"], exclude_id=record["id"])["matches"]
        checks["exact_duplicate_ids"] = [row["id"] for row in matching]
        if matching and record["duplicate"]["kind"] == "novel" and record.get("duplicate_matches_at_registration"):
            raise FlowError("exact study duplicate requires explicit repeat rationale")
        active = [row["id"] for row in others if row["state"] in ACTIVE]
        checks["other_active_ids"] = active
        if len(active) >= workflow["max_concurrent"]:
            raise FlowError("registry concurrency limit reached; claims are not live remote process checks")
        reservation = _number(conservative * receipt["gpu_count"], "GPU reservation")
        reserved = sum(_number(row.get("reservation_gpu_seconds", 0), "registered reservation")
                       for row in others if row["state"] in RESERVED or (row["state"] == "cancelled" and row.get("ever_running")))
        checks.update(candidate_gpu_seconds=reservation, total_reserved_gpu_seconds=reserved + reservation)
        if reserved + reservation > total_limit:
            raise FlowError("cumulative declared GPU reservation exceeds authorization total limit")
    except (FlowError, KeyError, TypeError, OSError) as exc:
        errors.append(str(exc))
    return {"ok": not errors, "errors": errors, "warnings": warnings, "checks": checks}


def preflight(root, experiment_id, now=None):
    try:
        root = _root(root)
        return _preflight(root, _record(root, experiment_id), _now(now))
    except (FlowError, KeyError, TypeError, OSError) as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "checks": {}}


def transition(root, experiment_id, status, expected_revision, receipt=None, evidence=None, now=None):
    root = _root(root)
    now = _now(now)
    _number(expected_revision, "expected_revision", positive=True, integer=True)
    if status not in STATES:
        raise FlowError("unknown experiment status")
    with _transaction(root):
        record = _record(root, experiment_id)
        if record["revision"] != expected_revision:
            raise FlowError("stale revision; reload the current registry record")
        same_state = status == record["state"]
        if same_state:
            if receipt is None or evidence is not None or status not in {"planned", "admitted", "queued", "running"}:
                raise FlowError("same-state updates may only refresh a resource receipt")
        elif status not in ADVANCE[record["state"]]:
            raise FlowError(f"cannot skip transition {record['state']} -> {status}")
        if receipt is not None:
            if record["state"] != "planned" and any(receipt.get(key) != record["receipt"][key] for key in ("backend", "identity", "gpu_count", "project_root")):
                raise FlowError("admitted backend/identity/GPU count/project root are frozen; transfers require a new experiment record")
            record["receipt"] = _receipt(root, receipt)
        if status in ACTIVE:
            admission = _preflight(root, record, now)
            if not admission["ok"]:
                raise FlowError("; ".join(admission["errors"]))
            record["reservation_gpu_seconds"] = admission["checks"]["candidate_gpu_seconds"]
            record["admission"] = {"at_utc": _stamp(now), **admission}
            record.setdefault("admissions", []).append(record["admission"])
        if status == "verified":
            _verification(root, evidence, record)
            record["evidence"] = evidence
            record["validation"] = "declared"
        elif status == "running" and not same_state:
            if not isinstance(evidence, dict) or set(evidence) != {"run"}:
                raise FlowError("queued -> running requires run identity evidence")
            _execution(root, record, evidence["run"])
            record["execution"] = evidence["run"]
        elif status == "completed" or (status in {"failed", "cancelled"} and (record["ever_running"] or evidence is not None)):
            if not isinstance(evidence, dict) or set(evidence) != {"completion"}:
                raise FlowError("terminal execution requires completion evidence")
            _completion(root, record, evidence["completion"], successful=status == "completed")
            record["completion"] = evidence["completion"]
        elif evidence is not None:
            raise FlowError("evidence is accepted only for running/completed/failed/verified transitions")
        if status == "running":
            record["ever_running"] = True
        if status == "completed":
            record["operational_completion"] = "declared"
        if status == "cancelled" and not record["ever_running"]:
            record["reservation_gpu_seconds"] = 0
        record["state"] = status
        record["revision"] += 1
        record["updated_at_utc"] = _stamp(now)
        record["history"].append({"state": status, "at_utc": _stamp(now), "receipt_refresh": same_state})
        _validate_record(root, record)
        _write(_path(root, f"research/experiments/{experiment_id}.json"), record)
        return record


def search(root, query="", limit=5):
    root = _root(root)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 20:
        raise FlowError("search limit must be 1..20")
    terms = _text(query, "query").casefold().split() if query else []
    items = []
    for row in list_records(root):
        body = json.dumps(row["study"], ensure_ascii=False).casefold()
        score = sum(term in body or term in row["id"] for term in terms)
        if terms and not score:
            continue
        items.append((score, {"id": row["id"], "kind": "registered_experiment", "state": row["state"],
                              "path": f"research/experiments/{row['id']}.json", "protocol": row["protocol"],
                              "study_signature": row["study_signature"], "excerpt": body[:1300]}))
    index_path = _path(root, "research/index/experiments.json", exists=False)
    if index_path.is_file():
        for row in _load(index_path).get("entries", []):
            body = (row.get("title", "") + " " + row.get("search_text", "") + " " + row.get("report_path", "")).casefold()
            score = sum(term in body for term in terms)
            if terms and not score:
                continue
            items.append((score, {"id": row["id"], "kind": row.get("kind", "historical_report"),
                                  "path": row["report_path"], "title": row.get("title"),
                                  "recorded_verdict": row.get("recorded_verdict"), "excerpt": body[:1300]}))
    items.sort(key=lambda item: (-item[0], item[1]["id"]))
    return {"query": query, "total_matches": len(items), "items": [item for _, item in items[:limit]],
            "semantic_novelty_verified": False}


def check(root):
    errors = []
    try:
        root = _root(root)
        workflow = _workflow(root)
        records = list_records(root)
        for record in records:
            _validate_record(root, record)
    except (FlowError, KeyError, TypeError, OSError) as exc:
        errors.append(str(exc))
    return {"ok": not errors, "errors": errors, "record_count": len(records) if "records" in locals() else 0,
            "records": [row["id"] for row in records] if "records" in locals() else [],
            "scientific_outcomes_verified": False}
