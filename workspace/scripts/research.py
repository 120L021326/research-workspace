"""Bounded research evidence retrieval and local experiment governance.

This standard-library CLI never launches workloads or contacts a server.  The
index locates reports, declarations, literature and routes; primary files remain
the evidence.  All local references use paths relative to the workspace root.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evidence_store import EvidenceStore, EvidenceStoreError, is_current_document


ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "research/index/experiments.json"
INDEX_SCHEMA = "research-index-v1"


class EvidenceError(ValueError):
    """A source, frozen reference, registry or generated index is inconsistent."""


def flow_module():
    name = "generic_research_flow"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("research_flow.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def compute_module():
    name = "generic_research_compute"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("compute.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf8"),
                           parse_constant=lambda value: (_ for _ in ()).throw(EvidenceError(f"nonfinite JSON: {value}")))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"JSON object required: {path}")
    return value


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def safe_path(root, relative, *, exists=True):
    root = Path(root).resolve()
    if not isinstance(relative, str) or not relative.strip():
        raise EvidenceError("nonempty root-relative path required")
    relative = relative.replace("\\", "/")
    path = Path(relative)
    if path.is_absolute() or re.match(r"^[A-Za-z]:", relative) or ".." in path.parts:
        raise EvidenceError(f"path escapes workspace: {relative}")
    result = (root / path).resolve()
    if result == root or not result.is_relative_to(root):
        raise EvidenceError(f"path escapes workspace: {relative}")
    if exists and not result.is_file():
        raise EvidenceError(f"source file missing: {relative}")
    return result


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise EvidenceError(f"{field} must be nonempty text")
    return value.strip()


def _identifier(value):
    value = _text(value, "id")
    if len(value) > 160 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value) or ".." in value:
        raise EvidenceError(f"invalid evidence id: {value}")
    return value


def _source(root, path, sources):
    relative = path.relative_to(root).as_posix()
    item = {"path": relative, "sha256": sha(path), "bytes": path.stat().st_size}
    if relative in sources and sources[relative] != item:
        raise EvidenceError(f"source changed while indexing: {relative}")
    sources[relative] = item
    return item


def reference(root, value, sources=None, *, context="historical"):
    try:
        item = EvidenceStore(root).verify_ref(value, context=context)
    except EvidenceStoreError as exc:
        raise EvidenceError(str(exc)) from exc
    if sources is not None and item.get("storage") != "current_document":
        # A current path can have several historical identities. The identity key
        # must include SHA; do not silently rebind an old sealed reference.
        sources[item["path"] + "#" + item["sha256"]] = item
    return item


def _references(root, values, sources, *, context="historical"):
    if not isinstance(values, list):
        raise EvidenceError("files must be a list of frozen references")
    result = [reference(root, value, sources, context=context) for value in values]
    if len({value["path"] for value in result}) != len(result):
        raise EvidenceError("duplicate path in frozen files")
    return result


def _protocol(root, record, *, admission=False):
    """Preserve legacy plans, but admit only a launcher-validated frozen protocol."""
    path = safe_path(root, record["protocol"]["path"])
    reference(root, record["protocol"], context="active")
    try:
        value = read(path)
    except EvidenceError:
        if admission or path.suffix.lower() == ".json":
            raise EvidenceError("admission requires a frozen compute-protocol-v1 JSON")
        return None
    if value.get("schema") != "compute-protocol-v1":
        if admission or value.get("purpose") == "research" or "scientific" in value:
            raise EvidenceError("admission requires a frozen compute-protocol-v1 JSON")
        return None
    compute = compute_module()
    try:
        return compute.launch_protocol(root, record)
    except compute.ComputeError as exc:
        raise EvidenceError(str(exc)) from exc


def _reference_json(root, ref, sources, *, context):
    """Read the same frozen bytes that were verified, including historical objects."""
    reference(root, ref, sources, context=context)
    try:
        return EvidenceStore(root).read_json(ref, context=context)
    except EvidenceStoreError as exc:
        raise EvidenceError(str(exc)) from exc


def _deadline_sources(root, receipt, sources, *, required=False, context="historical"):
    if receipt.get("backend") == "local":
        return
    probe = {}
    if receipt.get("evidence"):
        probe = _reference_json(root, receipt["evidence"], sources, context=context)
    ref = probe.get("deadline_evidence") or receipt.get("deadline_evidence")
    if not ref:
        if required:
            raise EvidenceError("remote admission/verification requires recorded instance deadline evidence")
        return
    deadline = _reference_json(root, ref, sources, context=context)
    if receipt.get("deadline_evidence") and probe.get("deadline_evidence") and receipt["deadline_evidence"] != probe["deadline_evidence"]:
        raise EvidenceError("receipt and probe instance deadline references differ")
    for key in ("instance_bound_utc", "platform_deadline_utc", "contract_expiry_utc", "user_stop_utc"):
        if key in receipt and receipt[key] != probe.get(key):
            raise EvidenceError(f"receipt and probe deadline metadata differ: {key}")
    platform = probe.get("platform_deadline_utc")
    bound = probe.get("instance_bound_utc") or platform
    compute = compute_module()
    try:
        source_ref = compute.deadline_source_evidence(deadline, backend=receipt.get("backend"),
                                                     identity=receipt.get("identity"), bound=bound)
        expected_platform = bound if deadline["source"] in compute.PLATFORM_DEADLINE_SOURCES else None
        if platform != expected_platform:
            raise EvidenceError("platform deadline must match its source or remain unknown")
        limits = [compute.utc(bound), compute.utc(probe.get("contract_expiry_utc"))]
        if probe.get("user_stop_utc") is not None:
            limits.append(compute.utc(probe["user_stop_utc"]))
        if compute.utc(receipt.get("deadline_utc")) != min(limits):
            raise EvidenceError("effective deadline must equal the earliest instance/contract/user cutoff")
    except compute.ComputeError as exc:
        raise EvidenceError(str(exc)) from exc
    reference(root, source_ref, sources, context=context)


def _capacity_sources(root, receipt, sources, *, required=False, projected_bytes=None, context="historical"):
    if receipt.get("backend") == "local":
        return
    probe = {}
    if receipt.get("evidence"):
        probe = _reference_json(root, receipt["evidence"], sources, context=context)
    ref = probe.get("capacity_evidence") or receipt.get("capacity_evidence")
    if required and not probe.get("capacity_evidence"):
        raise EvidenceError("remote capacity evidence must be bound by the measured probe SHA")
    if not ref:
        if required:
            raise EvidenceError("remote admission/verification requires independent capacity/quota evidence")
        return
    if receipt.get("capacity_evidence") and probe.get("capacity_evidence") and receipt["capacity_evidence"] != probe["capacity_evidence"]:
        raise EvidenceError("receipt and probe capacity evidence references differ")
    if probe.get("quota_verified") is not True or ("quota_verified" in receipt and receipt["quota_verified"] is not True):
        raise EvidenceError("remote quota verification is missing from the measured probe")
    scope = probe.get("storage_scope")
    if not isinstance(scope, str) or not scope.startswith("/") or scope == "/" or ".." in scope.split("/"):
        raise EvidenceError("capacity proof requires a bounded absolute storage_scope")
    project = receipt.get("project_root", "").rstrip("/")
    if not (project == scope.rstrip("/") or project.startswith(scope.rstrip("/") + "/")):
        raise EvidenceError("project root is outside the charged capacity scope")
    if probe.get("accounting_complete") is not True:
        raise EvidenceError("remote charged storage accounting is incomplete")
    capacity = _reference_json(root, ref, sources, context=context)
    if capacity.get("schema") != "compute-capacity-v1" or any(capacity.get(key) != expected for key, expected in (
            ("backend", receipt["backend"]), ("identity", receipt["identity"]), ("storage_scope", scope))):
        raise EvidenceError("independent capacity evidence differs from the admitted instance/storage scope")
    kind = capacity.get("quota_kind")
    if kind not in {"bounded", "verified_no_quota"}:
        raise EvidenceError("unknown storage quota permits inspection only")
    if kind == "bounded":
        quota = capacity.get("quota_bytes")
        if type(quota) is not int or quota <= 0:
            raise EvidenceError("bounded quota requires a positive integer quota_bytes")
        used = probe.get("mount_bytes", receipt.get("workspace_bytes"))
        if type(used) is not int or used < 0 or used >= quota:
            raise EvidenceError("charged storage reaches the independently verified quota")
        projected_charged = projected_bytes
        if projected_bytes is not None and probe.get("storage_measurement_schema") == "compute-project-account-v1":
            projected_charged += used - receipt["workspace_bytes"]
        if projected_charged is not None and projected_charged >= quota:
            raise EvidenceError("projected additions and reserve reach the independently verified quota")
    if probe.get("storage_measurement_schema") == "compute-project-account-v1":
        reference(root, probe.get("measurement_evidence"), sources, context=context)
    compute = compute_module()
    if capacity.get("source") not in {"platform_api", "platform_interface", "user_platform_receipt"}:
        raise EvidenceError("capacity requires an actual platform/user receipt")
    try:
        if compute.utc(capacity.get("recorded_at_utc")) > compute.now():
            raise EvidenceError("capacity receipt cannot be from the future")
    except compute.ComputeError as exc:
        raise EvidenceError(str(exc)) from exc
    reference(root, capacity.get("source_evidence"), sources, context=context)



def _candidate_storage(record):
    storage = record["budget"]["storage"]
    return max(storage["workspace_bytes"], record["receipt"]["workspace_bytes"]) + storage["additional_bytes"] + storage["reserve_bytes"]


def _run_sources(root, record, sources, warnings, *, require_export=False):
    """Follow portable local evidence; remote metadata alone cannot verify a run."""
    receipt = record.get("receipt")
    if receipt:
        reference(root, receipt["evidence"], sources)
        _deadline_sources(root, receipt, sources, required=require_export or record["state"] == "verified",
                          context="active" if require_export else "historical")
        _capacity_sources(root, receipt, sources, required=require_export or record["state"] == "verified",
                          projected_bytes=_candidate_storage(record) if require_export or record["state"] == "verified" else None,
                          context="active" if require_export else "historical")
    if not record.get("execution"):
        return []
    refs = [reference(root, record["execution"], sources)]
    execution = read(safe_path(root, refs[0]["path"]))
    run_folder = safe_path(root, refs[0]["path"]).parent
    required = require_export or record["state"] == "verified" or execution.get("backend") == "local"
    receipt_ref = execution.get("receipt")
    if receipt_ref:
        refs.append(reference(root, receipt_ref, sources))
        original_receipt = read(safe_path(root, refs[-1]["path"]))
        try:
            flow_module()._receipt(root, original_receipt)
        except flow_module().FlowError as exc:
            raise EvidenceError(str(exc)) from exc
        for key in ("backend", "identity", "gpu_count", "project_root"):
            if original_receipt.get(key) != receipt.get(key):
                raise EvidenceError(f"execution resource receipt differs from admitted identity: {key}")
        reference(root, original_receipt["evidence"], sources)
        _deadline_sources(root, original_receipt, sources, required=require_export or record["state"] == "verified",
                          context="active" if require_export else "historical")
        _capacity_sources(root, original_receipt, sources, required=require_export or record["state"] == "verified",
                          projected_bytes=_candidate_storage(record) if require_export or record["state"] == "verified" else None,
                          context="active" if require_export else "historical")
    elif required:
        raise EvidenceError("verified execution requires a portable resource receipt reference")
    else:
        warnings.append(f"{record['id']}: execution resource receipt was not exported")
    manifest_ref = execution.get("source_manifest")
    legacy_manifest = run_folder / "source/source_manifest.json"
    if manifest_ref:
        refs.append(reference(root, manifest_ref, sources, context="active"))
        manifest_path = safe_path(root, refs[-1]["path"])
    elif legacy_manifest.is_file():
        manifest_path = legacy_manifest
        refs.append(_source(root, manifest_path, sources))
    else:
        if required:
            raise EvidenceError("verified execution requires its exported source manifest and snapshot")
        warnings.append(f"{record['id']}: source snapshot unknown; remote execution remains declared")
        manifest_path = None
    if manifest_path is not None:
        manifest = read(manifest_path)
        files = manifest.get("files")
        if manifest.get("schema") != "compute-source-v1" or not isinstance(files, list) or not files:
            raise EvidenceError("compute-source-v1 requires a nonempty frozen source list")
        digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if digest != manifest.get("source_sha256") or digest != execution.get("source_sha256"):
            raise EvidenceError("source manifest digest differs from frozen execution identity")
        seen = set()
        source_root = manifest_path.parent
        for item in files:
            if not isinstance(item, dict):
                raise EvidenceError("source manifest entries must be objects")
            source_path = safe_path(source_root, item.get("path"))
            relative = source_path.relative_to(root).as_posix()
            if relative in seen:
                raise EvidenceError("duplicate source snapshot path")
            seen.add(relative)
            amount = item.get("bytes")
            if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0 or source_path.stat().st_size != amount:
                raise EvidenceError("source snapshot byte count differs from manifest")
            refs.append(reference(root, {"path": relative, "sha256": item.get("sha256")}, sources, context="active"))
        try:
            protocol = read(safe_path(root, record["protocol"]["path"]))
        except EvidenceError:
            protocol = {}
        if protocol.get("purpose") == "research":
            declared = next(item for item in protocol["scientific"]["frozen_evidence"] if item["role"] == "source_manifest")
            expected = read(safe_path(root, reference(root, declared, sources)["path"]))["files"]
            expected_identity = {safe_path(root, item["path"]).relative_to(root).as_posix(): item["sha256"] for item in expected}
            snapshot_identity = {safe_path(source_root, item["path"]).relative_to(source_root).as_posix(): item["sha256"] for item in files}
            if snapshot_identity != expected_identity:
                raise EvidenceError("executed source snapshot differs from the frozen scientific source manifest")
    if record.get("completion"):
        refs.append(reference(root, record["completion"], sources))
        completion = read(safe_path(root, refs[-1]["path"]))
        counts_ref = completion.get("counts_evidence")
        counts_path = run_folder / "execution-counts.json"
        if counts_ref:
            refs.append(reference(root, counts_ref, sources))
            counts_path = safe_path(root, refs[-1]["path"])
        elif counts_path.is_file():
            refs.append(_source(root, counts_path, sources))
        else:
            counts_path = None
        if counts_path is not None:
            if read(counts_path) != completion.get("execution_counts"):
                raise EvidenceError("actual count evidence differs from declared completion counts")
        elif required and record["state"] in {"completed", "verified"}:
            raise EvidenceError("completed execution requires exported actual count evidence")
        else:
            warnings.append(f"{record['id']}: actual counts file absent; only completion declaration is available")
        output = completion.get("output_evidence", [])
        if not isinstance(output, list):
            raise EvidenceError("completion.output_evidence must be a frozen reference list")
        refs.extend(_references(root, output, sources))
        protocol_path = safe_path(root, record["protocol"]["path"])
        try:
            protocol = read(protocol_path)
        except EvidenceError:
            protocol = {}
        if protocol.get("purpose") == "research":
            if record["state"] in {"completed", "verified"} or require_export:
                if counts_path is None:
                    raise EvidenceError("scientific completion requires exported actual work-unit counts")
                expected_counts = safe_path(run_folder, protocol["launch"]["counts_file"], exists=False)
                if not counts_ref or counts_path != expected_counts:
                    raise EvidenceError("scientific count evidence must be the protocol file under this exported run")
                compute = compute_module()
                try:
                    compute.execution_counts(run_folder, protocol, started=True)
                except compute.ComputeError as exc:
                    raise EvidenceError(str(exc)) from exc
            declared = protocol["scientific"]["persistence"]["output_paths"]
            expected_outputs = {safe_path(run_folder, path, exists=False) for path in declared}
            exported = {safe_path(root, item["path"]) for item in output}
            missing = [path for path in declared if safe_path(run_folder, path, exists=False) not in exported]
            if (record["state"] in {"completed", "verified"} or require_export) and exported != expected_outputs:
                raise EvidenceError("scientific output evidence must match the declared paths under this exported run")
            if missing:
                if require_export or record["state"] == "verified":
                    raise EvidenceError("scientific outputs were not exported with frozen references: " + ", ".join(missing))
                warnings.append(f"{record['id']}: scientific output exports are incomplete: {', '.join(missing)}")
    for key in ("report", "metrics", "independent_audit"):
        ref = record.get("evidence", {}).get(key)
        if ref:
            refs.append(reference(root, ref, sources))
    return refs


def _scientific_sources(root, record, sources):
    path = safe_path(root, record["protocol"]["path"])
    try:
        value = read(path)
    except EvidenceError:
        if path.suffix.lower() == ".json":
            raise
        return []
    if value.get("purpose") != "research":
        return []
    _protocol(root, record, admission=True)
    refs = []
    for declared in value["scientific"]["frozen_evidence"]:
        refs.append(reference(root, declared, sources, context="active"))
        evidence = read(safe_path(root, declared["path"])) if declared["role"] in {"source_manifest", "data_manifest"} else None
        if declared["role"] == "source_manifest":
            refs.extend(_references(root, evidence["files"], sources, context="active"))
        elif declared["role"] == "data_manifest":
            for unit in evidence["units"]:
                refs.extend(_references(root, unit["inputs"], sources, context="active"))
    return refs


def _scientific_audit(root, record, evidence, sources):
    protocol = _protocol(root, record, admission=True)
    if protocol.get("purpose") != "research":
        return []
    ref = reference(root, evidence.get("independent_audit"), sources)
    audit = read(safe_path(root, ref["path"]))
    _text(audit.get("reviewer"), "scientific audit.reviewer")
    scope = audit.get("review_scope")
    if not isinstance(scope, dict):
        raise EvidenceError("scientific audit requires actual review_scope")
    for key in ("claimed", "excluded"):
        values = scope.get(key)
        if not isinstance(values, list) or not values:
            raise EvidenceError(f"scientific audit requires actual review_scope.{key}")
        for value in values:
            _text(value, f"scientific audit.review_scope.{key}")
    _text(scope.get("independent_recompute"), "scientific audit.review_scope.independent_recompute")
    recompute = audit.get("recompute_evidence")
    if not isinstance(recompute, list) or not recompute:
        raise EvidenceError("scientific audit requires frozen recompute_evidence outputs")
    refs = _references(root, recompute, sources)
    bound = {safe_path(root, evidence[key]["path"]).relative_to(root).as_posix()
             for key in ("report", "metrics", "independent_audit")}
    if not any(item["path"] not in bound for item in refs):
        raise EvidenceError("scientific recompute evidence must include a distinct output")
    return refs


def seal_report(root, identifier):
    """Exclusively register a report's current manifest, never replace a seal."""
    root = Path(root).resolve()
    identifier = _identifier(identifier)
    index = make_index(root)
    if f"report:{identifier}" not in {item["id"] for item in index["entries"]}:
        raise EvidenceError(f"report does not exist: {identifier}")
    relative = f"research/reports/{identifier}/record.json"
    record = read(safe_path(root, relative))
    seal = {"schema": "research-report-seal-v1", "id": identifier,
            "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "record": {"path": relative, "sha256": sha(safe_path(root, relative))},
            "files": record["files"]}
    destination = safe_path(root, f"research/report-seals/{identifier}.json", exists=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=destination.parent,
                prefix=".report-seal-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(seal, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, destination)
        except FileExistsError as exc:
            raise EvidenceError(f"report seal already exists; revisions require a new report id: {identifier}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"ok": True, "id": identifier, "seal": _source(root, destination, {}),
            "scientific_outcomes_verified": False}


def register(root, identifier, plan):
    _protocol(root, plan)
    return flow_module().register(root, identifier, plan)


def preflight(root, identifier, now=None):
    result = flow_module().preflight(root, identifier, now=now)
    try:
        record = next(item for item in flow_module().list_records(root) if item["id"] == identifier)
        protocol = _protocol(root, record, admission=True)
        _deadline_sources(root, record.get("receipt") or {}, {}, required=True, context="active")
        _capacity_sources(root, record.get("receipt") or {}, {}, required=True,
                          projected_bytes=result.get("checks", {}).get("projected_workspace_bytes"), context="active")
        result["scientific_protocol_validated"] = protocol.get("purpose") == "research"
        result["scientific_outcomes_verified"] = False
    except (EvidenceError, flow_module().FlowError, StopIteration, KeyError, TypeError, OSError) as exc:
        result["ok"] = False
        result.setdefault("errors", []).append(str(exc))
    return result


def transition(root, identifier, status, expected_revision, receipt=None, evidence=None, now=None):
    flow = flow_module()
    record = next((item for item in flow.list_records(root) if item["id"] == identifier), None)
    if record is None:
        raise EvidenceError(f"experiment missing: {identifier}")
    if status in {"admitted", "queued", "running"}:
        candidate = dict(record)
        if receipt is not None:
            candidate["receipt"] = receipt
        _protocol(root, candidate, admission=True)
        _deadline_sources(root, candidate.get("receipt") or {}, {}, required=True, context="active")
        _capacity_sources(root, candidate.get("receipt") or {}, {}, required=True,
                          projected_bytes=_candidate_storage(candidate), context="active")
    if status == "verified":
        _protocol(root, record, admission=True)
        _run_sources(root, record, {}, [], require_export=True)
        if not isinstance(evidence, dict):
            raise EvidenceError("verified requires report/metrics/audit references")
        _scientific_audit(root, record, evidence, {})
    elif status == "completed":
        protocol = _protocol(root, record)
        if protocol and protocol.get("purpose") == "research":
            if not isinstance(evidence, dict) or not evidence.get("completion"):
                raise EvidenceError("scientific completion requires completion/count evidence")
            candidate = {**record, "state": "completed", "completion": evidence["completion"]}
            _run_sources(root, candidate, {}, [])
    return flow.transition(root, identifier, status, expected_revision, receipt=receipt, evidence=evidence, now=now)


def _entry(namespace, identifier, kind, title, date, source, artifacts, content, **extra):
    return {"id": f"{namespace}:{identifier}", "local_id": identifier, "kind": kind,
            "title": title, "date": date, "source_path": source["path"],
            "source_sha256": source["sha256"], "artifacts": artifacts,
            "routes": extra.pop("routes", []), "search_text": content, **extra}


def make_index(root=None):
    root = Path(ROOT if root is None else root).resolve()
    entries, sources, warnings = [], {}, []
    report_ids, sealed_ids = set(), set()
    report_root = safe_path(root, "research/reports", exists=False)
    if report_root.exists():
        for folder in sorted(report_root.iterdir()):
            if not folder.is_dir():
                raise EvidenceError(f"unexpected file in reports root: {folder.name}")
            record_path = safe_path(root, f"research/reports/{folder.name}/record.json")
            report_path = safe_path(root, f"research/reports/{folder.name}/REPORT.md")
            record = read(record_path)
            if record.get("schema") != "research-report-v1" or record.get("id") != folder.name:
                raise EvidenceError(f"report schema/id does not match its folder: {folder.name}")
            identifier = _identifier(record["id"])
            title, kind = _text(record.get("title"), "report.title"), _text(record.get("kind"), "report.kind")
            date = _text(record.get("date"), "report.date")
            if "verdict" not in record:
                raise EvidenceError("report requires an explicit verdict, including untested/unknown")
            artifacts = _references(root, record.get("files"), sources)
            report_relative = report_path.relative_to(root).as_posix()
            if report_relative not in {value["path"] for value in artifacts}:
                raise EvidenceError(f"report manifest omits REPORT.md: {identifier}")
            record_source = _source(root, record_path, sources)
            source = _source(root, report_path, sources)
            report_ids.add(identifier)
            seal_path = safe_path(root, f"research/report-seals/{identifier}.json", exists=False)
            if seal_path.is_file():
                seal = read(seal_path)
                if seal.get("schema") != "research-report-seal-v1" or seal.get("id") != identifier:
                    raise EvidenceError(f"invalid report seal: {identifier}")
                sealed_record = reference(root, seal.get("record"), sources)
                if sealed_record["path"] != record_source["path"] or seal.get("files") != record["files"]:
                    raise EvidenceError(f"report seal differs from its registered manifest: {identifier}")
                _references(root, seal["files"], sources)
                _source(root, seal_path, sources)
                sealed_ids.add(identifier)
            else:
                warnings.append(f"{identifier}: draft report is unsealed; record and verdict remain editable")
            entries.append(_entry("report", identifier, "research_report", title, date, source,
                [record_source, *artifacts], report_path.read_text(encoding="utf8"),
                report_kind=kind, recorded_verdict=record["verdict"], routes=record.get("routes", []),
                sealed=identifier in sealed_ids))

    seals_folder = safe_path(root, "research/report-seals", exists=False)
    if seals_folder.exists():
        for path in seals_folder.iterdir():
            if path.name.startswith(".report-seal-") and path.suffix == ".tmp":
                continue
            if not path.is_file() or path.suffix != ".json" or path.stem not in report_ids:
                raise EvidenceError(f"report seal without its registered report: {path.name}")

    literature_path = safe_path(root, "literature/catalog.json", exists=False)
    if literature_path.exists():
        catalog = read(literature_path)
        if catalog.get("schema") != "literature-catalog-v1" or not isinstance(catalog.get("items"), list):
            raise EvidenceError("literature-catalog-v1 with items[] required")
        source = _source(root, literature_path, sources)
        for item in catalog["items"]:
            if not isinstance(item, dict):
                raise EvidenceError("literature item must be an object")
            identifier = _identifier(item.get("id"))
            title = _text(item.get("title"), "literature.title")
            artifacts = _references(root, item.get("files", []), sources)
            entries.append(_entry("literature", identifier, "literature", title,
                item.get("date", str(item.get("year", ""))), source, artifacts,
                json.dumps(item, ensure_ascii=False, sort_keys=True), routes=item.get("routes", []),
                url=item.get("url"), item=item))

    routes_path = safe_path(root, "research/routes.json", exists=False)
    if routes_path.exists():
        routes = read(routes_path)
        if not isinstance(routes.get("routes"), list):
            raise EvidenceError("research/routes.json requires routes[]")
        source = _source(root, routes_path, sources)
        for item in routes["routes"]:
            if not isinstance(item, dict):
                raise EvidenceError("route must be an object")
            identifier = _identifier(item.get("id"))
            title = _text(item.get("title", item.get("name")), "route.title")
            anchors = item.get("anchors", [])
            if not isinstance(anchors, list):
                raise EvidenceError("route.anchors must be a list")
            artifacts = []
            for anchor in anchors:
                if isinstance(anchor, dict):
                    artifacts.append(reference(root, anchor, sources))
                else:
                    artifacts.append(_source(root, safe_path(root, anchor), sources))
            entries.append(_entry("route", identifier, "route", title, item.get("date", ""), source,
                artifacts, json.dumps(item, ensure_ascii=False, sort_keys=True), routes=[identifier], item=item))

    flow = flow_module()
    records = flow.list_records(root)
    if records or safe_path(root, "research/workflow.json", exists=False).exists():
        consistency = flow.check(root)
        if not consistency["ok"]:
            raise EvidenceError("registry consistency failed: " + "; ".join(consistency["errors"]))
    for record in records:
        source = _source(root, safe_path(root, f"research/experiments/{record['id']}.json"), sources)
        artifacts = [reference(root, record["protocol"], sources)]
        artifacts.extend(reference(root, item, sources) for item in record["history_review"])
        artifacts.extend(_scientific_sources(root, record, sources))
        artifacts.extend(_run_sources(root, record, sources, warnings))
        if record["state"] == "verified":
            artifacts.extend(_scientific_audit(root, record, record["evidence"], sources))
        entries.append(_entry("planned", record["id"], "registered_experiment", record["study"]["question"],
            record["updated_at_utc"], source, artifacts, json.dumps(record["study"], ensure_ascii=False, sort_keys=True),
            routes=[record["study"]["mechanism"]], recorded_verdict=record.get("evidence", {}).get("verdict"),
            recorded_stages={"registry": record["state"]}))

    provenance_path = safe_path(root, "research/provenance/workflow-core.json", exists=False)
    if provenance_path.exists():
        provenance = read(provenance_path)
        if provenance.get("schema") != "research-core-migration-v1" or not isinstance(provenance.get("files"), list):
            raise EvidenceError("invalid workflow core migration provenance")
        _source(root, provenance_path, sources)
        evolution_path = safe_path(root, "research/provenance/workflow-evolution.json", exists=False)
        evolution = None
        if evolution_path.is_file():
            evolution = read(evolution_path)
            if evolution.get("schema") != "workflow-fixture-evolution-v1" or evolution.get("path") != "tests/test_research_flow.py":
                raise EvidenceError("workflow evolution only permits the migrated CLI integration fixture")
            bound = reference(root, evolution.get("core_provenance"), sources)
            if bound["path"] != provenance_path.relative_to(root).as_posix():
                raise EvidenceError("workflow evolution must bind the original migration provenance")
            if not any(item.get("destination_path") == "tests/test_research_flow.py" for item in provenance["files"]):
                raise EvidenceError("workflow evolution has no corresponding migrated test")
            _source(root, evolution_path, sources)
        for item in provenance["files"]:
            destination = item.get("destination_path")
            if evolution is not None and destination == "tests/test_research_flow.py":
                original = item.get("destination_sha256")
                if evolution.get("original_sha256") != original:
                    raise EvidenceError("fixture evolution differs from the byte-identical migrated test identity")
                archive = reference(root, evolution.get("archive"), sources)
                current = reference(root, evolution.get("current"), sources)
                if archive["sha256"] != original or current["path"] != destination or archive["path"] == destination:
                    raise EvidenceError("fixture evolution must preserve the original bytes separately from the adapted test")
            else:
                reference(root, {"path": destination, "sha256": item.get("destination_sha256")}, sources)
    runtime_path = safe_path(root, "research/runtime-manifest.json", exists=False)
    if runtime_path.is_file():
        runtime = read(runtime_path)
        if runtime.get("schema") != "research-runtime-v1" or not isinstance(runtime.get("files"), list):
            raise EvidenceError("invalid current runtime manifest")
        _source(root, runtime_path, sources)
        _references(root, runtime["files"], sources, context="active")
    history_path = safe_path(root, "research/history/relocations.json", exists=False)
    if history_path.is_file():
        history = read(history_path)
        _source(root, history_path, sources)
        if history.get("schema") != "evidence-relocations-v1" or not isinstance(history.get("entries"), list):
            raise EvidenceError("invalid evidence relocation catalog")
        frozen_entries = [entry for entry in history["entries"]
                          if not is_current_document(entry.get("path"))]
        for entry in frozen_entries:
            reference(root, entry, sources)
        # Each stage may add an immutable package. Index every referenced
        # archive, rather than assuming all historical objects share one ZIP.
        for relative in sorted({entry["archive"] for entry in frozen_entries if "archive" in entry}):
            _source(root, safe_path(root, relative), sources)
    ids = [entry["id"] for entry in entries]
    if len(ids) != len(set(ids)):
        raise EvidenceError("duplicate index ID")
    counts = {kind: sum(entry["kind"] == kind for entry in entries)
              for kind in ("research_report", "registered_experiment", "literature", "route")}
    return {"schema": INDEX_SCHEMA, "entries": sorted(entries, key=lambda item: item["id"]),
            "sources": sorted(sources.values(), key=lambda item: item["path"]), "counts": counts,
            "indexing_verifies_frozen_files": True, "scientific_outcomes_verified": False,
            "semantic_novelty_verified": False, "warnings": warnings,
            "sealed_report_ids": sorted(sealed_ids), "unsealed_report_ids": sorted(report_ids - sealed_ids)}


def _index_path(root):
    return INDEX if Path(root).resolve() == Path(ROOT).resolve() else safe_path(root, "research/index/experiments.json", exists=False)


def rebuild(root=None, check=False):
    root = Path(ROOT if root is None else root).resolve()
    index = make_index(root)
    path = _index_path(root)
    content = json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if check:
        if not path.is_file() or path.read_text(encoding="utf8") != content:
            raise EvidenceError("stale or missing index; run research.py index")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent,
                    prefix=".research-index-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return {"ok": True, "check": check, **index["counts"], "warnings": index["warnings"],
            "sealed_report_ids": index["sealed_report_ids"], "scientific_outcomes_verified": False}


def search(query="", route=None, limit=5, kind=None, root=None):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise EvidenceError("search limit must be 1..20")
    index = make_index(root)
    terms = query.casefold().split()
    matches = []
    for entry in index["entries"]:
        if route and route not in entry["routes"]:
            continue
        if kind and entry["kind"] != kind:
            continue
        text = (entry["title"] + " " + entry["id"] + " " + entry["search_text"]).casefold()
        score = sum(term in text for term in terms)
        if terms and not score:
            continue
        excerpt = entry["search_text"][:1300]
        matches.append((score, {key: entry.get(key) for key in
            ("id", "kind", "title", "date", "source_path", "routes", "recorded_verdict", "recorded_stages")} |
            {"path": entry["source_path"], "excerpt": excerpt,
             "primary_artifact_paths": [item["path"] for item in entry["artifacts"]]}))
    matches.sort(key=lambda value: (-value[0], value[1]["id"]))
    return {"query": query, "total_matches": len(matches), "items": [item for _, item in matches[:limit]],
            "scientific_outcomes_verified": False, "semantic_novelty_verified": False,
            "warnings": index["warnings"]}


def show(identifier, max_chars=6000, offset=0, root=None):
    root = Path(ROOT if root is None else root).resolve()
    if not 100 <= max_chars <= 30000 or offset < 0:
        raise EvidenceError("show requires max_chars 100..30000 and a nonnegative offset")
    matches = [entry for entry in make_index(root)["entries"] if entry["id"] == identifier]
    if len(matches) != 1:
        raise EvidenceError("show requires an exact namespaced index ID")
    entry = matches[0]
    content = json.dumps(entry["item"], ensure_ascii=False, indent=2) if "item" in entry else safe_path(root, entry["source_path"]).read_text(encoding="utf8")
    return {"id": identifier, "source_path": entry["source_path"], "source_sha256": entry["source_sha256"],
            "offset": offset, "total_chars": len(content), "text": content[offset:offset + max_chars],
            "truncated": offset + max_chars < len(content)}


def check(root=None):
    root = Path(ROOT if root is None else root).resolve()
    try:
        rebuild(root, check=True)
        consistency = flow_module().check(root)
        if not consistency["ok"]:
            raise EvidenceError("registry consistency failed: " + "; ".join(consistency["errors"]))
        index = make_index(root)
        return {"ok": True, "counts": index["counts"], "warnings": index["warnings"],
                "sealed_report_ids": index["sealed_report_ids"], "scientific_outcomes_verified": False}
    except (EvidenceError, flow_module().FlowError, OSError, KeyError, TypeError, ValueError) as exc:
        return {"ok": False, "errors": [str(exc)], "scientific_outcomes_verified": False}


def refresh_runtime(root):
    """Record mutable current tool identity, separately from sealed history."""
    root = Path(root).resolve()
    files = []
    for folder in ("scripts", "tests"):
        for path in sorted((root / folder).rglob("*.py")):
            checked = safe_path(root, path.relative_to(root).as_posix())
            files.append({"path": checked.relative_to(root).as_posix(), "sha256": sha(checked),
                          "bytes": checked.stat().st_size})
    if not files:
        raise EvidenceError("current runtime has no Python tools")
    target = safe_path(root, "research/runtime-manifest.json", exists=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"schema": "research-runtime-v1", "files": files,
        "scope": "Current mutable tools; not migration proof, experiment admission or scientific verification."},
        ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf8")
    return {"ok": True, "runtime_files": len(files), "scientific_outcomes_verified": False}


def record_summary(record):
    return {key: record[key] for key in ("id", "state", "revision", "study_signature")} | {
        "protocol": record["protocol"]["path"], "mechanism": record["study"]["mechanism"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="workspace root; defaults to this script's project")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("index", "rebuild", "check", "flow-check", "runtime-refresh"):
        commands.add_parser(name)
    for name, kind in (("reports", "research_report"), ("plans", "registered_experiment"),
                       ("literature", "literature"), ("routes", "route")):
        meaning = ("List registered experiments in all states; planned: is an index namespace, not a state"
                   if name == "plans" else "List indexed " + name)
        sub = commands.add_parser(name, help=meaning, description=meaning)
        sub.add_argument("--limit", type=int, default=5)
        sub.set_defaults(kind=kind)
    sub = commands.add_parser("search")
    sub.add_argument("query"); sub.add_argument("--route"); sub.add_argument("--kind")
    sub.add_argument("--limit", type=int, default=5)
    sub = commands.add_parser("show")
    sub.add_argument("id"); sub.add_argument("--max-chars", type=int, default=6000)
    sub.add_argument("--offset", type=int, default=0)
    evidence_description = "Read exact historical bytes without extracting archives"
    sub = commands.add_parser("evidence", help=evidence_description, description=evidence_description)
    sub.add_argument("path"); sub.add_argument("--sha256", required=True)
    sub.add_argument("--max-chars", type=int, default=6000)
    register_description = "Register a project experiment; does not launch a run or allocate an instance"
    sub = commands.add_parser("register", help=register_description, description=register_description)
    sub.add_argument("id", help="Project experiment registration ID; not a HAIOS instance ID"); sub.add_argument("--plan", type=Path, required=True)
    sub = commands.add_parser("experiments")
    sub.add_argument("--query", default=""); sub.add_argument("--limit", type=int, default=5)
    sub = commands.add_parser("preflight"); sub.add_argument("id")
    sub = commands.add_parser("seal-report"); sub.add_argument("id")
    sub = commands.add_parser("duplicates")
    sub.add_argument("--study", type=Path, required=True); sub.add_argument("--exclude-id")
    transition_description = "Record execution state; completed is execution completion, verified is scoped evidence review"
    sub = commands.add_parser("transition", help=transition_description, description=transition_description)
    sub.add_argument("id", help="Project experiment registration ID"); sub.add_argument("state", help="Registry state; distinct from research stage and HAIOS platform state"); sub.add_argument("--revision", type=int, required=True)
    sub.add_argument("--receipt", type=Path); sub.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    root = Path(args.root or ROOT).resolve()
    flow = flow_module()
    try:
        if args.command in {"index", "rebuild"}:
            result = rebuild(root)
        elif args.command == "check":
            result = check(root)
        elif args.command == "flow-check":
            result = flow.check(root)
        elif args.command == "runtime-refresh":
            result = refresh_runtime(root)
        elif args.command == "evidence":
            if not 100 <= args.max_chars <= 30000:
                raise EvidenceError("evidence max-chars must be 100..30000")
            raw, metadata = EvidenceStore(root).resolve({"path": args.path, "sha256": args.sha256})
            try:
                content = raw.decode("utf8")
                result = dict(metadata, text=content[:args.max_chars], truncated=len(content) > args.max_chars)
            except UnicodeError:
                result = dict(metadata, text=None, binary=True)
        elif args.command in {"reports", "plans", "literature", "routes"}:
            result = search(limit=args.limit, kind=args.kind, root=root)
        elif args.command == "search":
            result = search(args.query, args.route, args.limit, args.kind, root)
        elif args.command == "show":
            result = show(args.id, args.max_chars, args.offset, root)
        elif args.command == "register":
            result = record_summary(register(root, args.id, read(args.plan)))
        elif args.command == "experiments":
            if not 1 <= args.limit <= 20:
                raise EvidenceError("limit must be 1..20")
            terms = args.query.casefold().split()
            records = [item for item in flow.list_records(root) if all(term in
                json.dumps(item["study"], ensure_ascii=False).casefold() or term in item["id"] for term in terms)]
            result = {"total_matches": len(records), "items": [record_summary(item) for item in records[:args.limit]],
                      "states_are_local_declarations": True}
        elif args.command == "preflight":
            result = preflight(root, args.id)
        elif args.command == "seal-report":
            result = seal_report(root, args.id)
        elif args.command == "duplicates":
            value = read(args.study)
            result = flow.duplicates(root, value.get("study", value), args.exclude_id)
        else:
            result = record_summary(transition(root, args.id, args.state, args.revision,
                receipt=read(args.receipt) if args.receipt else None,
                evidence=read(args.evidence) if args.evidence else None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("ok") is False:
            raise SystemExit(2)
    except (EvidenceError, flow.FlowError, OSError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    main()
