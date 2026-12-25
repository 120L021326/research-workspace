"""Bounded compute evidence and a protocol-bound local CPU launcher.

Profiles do not grant authorization. Remote workload creation, launch and release
are deliberately separate from this local launcher; no endpoint is inherited.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from evidence_store import is_reparse
import tempfile
import time
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class ComputeError(ValueError):
    pass


def load(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"),
                           parse_constant=lambda x: (_ for _ in ()).throw(ComputeError("nonfinite JSON")))
    except (OSError, ValueError) as exc:
        raise ComputeError(f"cannot read JSON: {path}") from exc
    if not isinstance(value, dict):
        raise ComputeError("JSON object required")
    return value


def relative_path(root, name, *, exists=True):
    if not isinstance(name, str) or not name.strip():
        raise ComputeError("nonempty workspace-relative path required")
    name = name.replace("\\", "/")
    path = Path(name)
    if path.is_absolute() or re.match(r"^[A-Za-z]:", name) or ".." in path.parts:
        raise ComputeError("path must stay inside the workspace")
    result = (root / path).resolve()
    if result == root or not result.is_relative_to(root):
        raise ComputeError("path must stay inside the workspace")
    if exists and not result.is_file():
        raise ComputeError(f"missing workspace file: {name}")
    return result


def utc(value):
    if not isinstance(value, str):
        raise ComputeError("absolute UTC timestamp required")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ComputeError("absolute UTC timestamp required") from exc
    if result.utcoffset() is None or result.utcoffset().total_seconds() != 0:
        raise ComputeError("timestamp must carry UTC timezone")
    return result


def now():
    return datetime.now(timezone.utc)


def stamp(value=None):
    return (value or now()).isoformat().replace("+00:00", "Z")


PLATFORM_DEADLINE_SOURCES = frozenset({"platform_api", "platform_interface", "user_platform_receipt"})


def deadline_source_evidence(deadline, *, backend, identity, bound, observed_at=None):
    """Validate a recorded instance control bound and return its source reference."""
    if (deadline.get("schema") != "compute-deadline-v1" or deadline.get("backend") != backend
            or deadline.get("identity") != identity or utc(deadline.get("deadline_utc")) != utc(bound)):
        raise ComputeError("instance deadline evidence mismatches identity or bound")
    recorded = utc(deadline.get("recorded_at_utc"))
    if recorded > (observed_at or now()):
        raise ComputeError("deadline receipt cannot be from the future")
    source = deadline.get("source")
    if source == "duration_derived":
        before = utc(deadline.get("requested_before_utc"))
        durations = (deadline.get("requested_hours"), deadline.get("confirmed_hours"))
        if any(isinstance(hours, bool) or not isinstance(hours, (int, float))
               or not math.isfinite(hours) or hours <= 0 for hours in durations):
            raise ComputeError("deadline requires positive requested and confirmed hours")
        if before > recorded or before + timedelta(hours=min(durations)) != utc(bound):
            raise ComputeError("duration-derived deadline differs from the conservative calculation")
    elif source == "user_declared":
        try:
            declared = datetime.fromisoformat(deadline["declared_deadline"].replace("Z", "+00:00"))
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise ComputeError("user deadline requires an absolute declared time with timezone") from exc
        if (declared.utcoffset() is None or declared.astimezone(timezone.utc) != utc(bound)
                or not isinstance(deadline.get("declared_timezone"), str) or not deadline["declared_timezone"].strip()):
            raise ComputeError("user deadline requires matching UTC conversion and declared timezone")
    elif source not in PLATFORM_DEADLINE_SOURCES:
        raise ComputeError("deadline must identify its platform, user or duration-derived source")
    return deadline.get("source_evidence") or (deadline.get("platform_evidence")
                                               if source in PLATFORM_DEADLINE_SOURCES else None)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def reference(root, path):
    path = path.resolve()
    if not path.is_relative_to(root):
        raise ComputeError("evidence escapes workspace")
    return {"path": path.relative_to(root).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def verify_reference(root, ref):
    # Launch-time protocol/source/data/resource evidence cannot come from a
    # retired historical object, even if its SHA is known.
    if not isinstance(ref, dict):
        raise ComputeError("path/SHA evidence reference required")
    from evidence_store import EvidenceStore, EvidenceStoreError
    try:
        EvidenceStore(root).verify_ref(ref, context="active")
    except EvidenceStoreError as exc:
        raise ComputeError(str(exc)) from exc
    return relative_path(root, ref["path"])


def whole_tree_bytes(root):
    total = 0
    for directory, directories, files in os.walk(root, followlinks=False):
        for name in directories + files:
            path = Path(directory) / name
            if not path.resolve().is_relative_to(root) or is_reparse(path):
                raise ComputeError("whole-root accounting refuses symlinks/junctions")
        for name in files:
            total += (Path(directory) / name).stat().st_size
    return total


def profile(root, name, *, inspection=False):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name):
        raise ComputeError("invalid profile name")
    value = load(relative_path(root, f"configs/compute/{name}.json"))
    if value.get("schema") != "compute-profile-v1" or value.get("backend") not in {"local", "5090", "haios"}:
        raise ComputeError("unsupported compute profile")
    if value.get("enabled") is not True and not inspection:
        raise ComputeError("profile is unconfigured/disabled; configure a newly verified instance")
    if any(key in value for key in ("password", "private_key", "token", "api_token", "credentials")):
        raise ComputeError("profiles must not contain credentials")
    count = value.get("gpu_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ComputeError("gpu_count must be a nonnegative integer")
    if value["backend"] == "local" and count != 0:
        raise ComputeError("local profile is CPU-only")
    if value["backend"] != "local":
        required = ("ssh_alias", "project_root", "python_bin") if inspection else (
            "ssh_alias", "project_root", "python_bin", "expected_identity", "deadline_utc", "deadline_source")
        for key in required:
            if not isinstance(value.get(key), str) or not value[key].strip():
                raise ComputeError(f"remote profile requires {key}")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value["ssh_alias"]):
            raise ComputeError("use a safe OpenSSH host alias configured outside the repository")
        if count < 1 or not value["project_root"].startswith("/") or ".." in value["project_root"].split("/"):
            raise ComputeError("remote profile requires counted GPUs and an absolute Linux project_root")
        if not value["python_bin"].startswith("/"):
            raise ComputeError("remote python_bin must be absolute")
        scope = value.get("storage_scope", value["project_root"])
        if not isinstance(scope, str) or not scope.startswith("/") or ".." in scope.split("/") or scope == "/":
            raise ComputeError("storage_scope must be a bounded absolute Linux directory")
        if not (value["project_root"].rstrip("/") == scope.rstrip("/")
                or value["project_root"].startswith(scope.rstrip("/") + "/")):
            raise ComputeError("project root must be included in the charged storage scope")
        scan = value.get("storage_scan_max_seconds", 120)
        if isinstance(scan, bool) or not isinstance(scan, (int, float)) or not math.isfinite(scan) or not 0 < scan <= 300:
            raise ComputeError("storage_scan_max_seconds must be positive and at most 300")
        if inspection:
            return value
        deadline = load(verify_reference(root, value.get("deadline_evidence")))
        source_ref = deadline_source_evidence(deadline, backend=value["backend"],
                                             identity=value["expected_identity"], bound=value["deadline_utc"])
        verify_reference(root, source_ref)
        value["verified_deadline"] = deadline
        capacity = load(verify_reference(root, value.get("capacity_evidence")))
        if capacity.get("schema") != "compute-capacity-v1" or any(capacity.get(key) != expected for key, expected in (
                ("backend", value["backend"]), ("identity", value["expected_identity"]), ("storage_scope", scope))):
            raise ComputeError("independent capacity/quota evidence mismatches this instance/storage scope")
        if capacity.get("quota_kind") not in {"bounded", "verified_no_quota"}:
            raise ComputeError("unknown storage quota permits inspection only")
        if capacity["quota_kind"] == "bounded" and (type(capacity.get("quota_bytes")) is not int or capacity["quota_bytes"] <= 0):
            raise ComputeError("bounded quota requires positive integer quota_bytes")
        if capacity.get("source") not in {"platform_api", "platform_interface", "user_platform_receipt"} or utc(capacity.get("recorded_at_utc")) > now():
            raise ComputeError("capacity requires an actual platform/user receipt and recorded time")
        verify_reference(root, capacity.get("source_evidence"))
        value["verified_capacity"] = capacity
        if value["backend"] == "haios":
            for key in ("workload_id", "workload_name"):
                if not isinstance(value.get(key), str) or not value[key].strip():
                    raise ComputeError(f"HAIOS profile requires confirmed {key}")
    return value


def run_command(command, *, timeout=30):
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ComputeError("compute command unavailable or timed out") from exc
    if result.returncode:
        # CLI stderr may contain authentication details: never relay it raw.
        raise ComputeError(f"compute command failed with exit {result.returncode}; inspect it locally")
    return result.stdout


def discover_haios():
    result = {"backend": "haios", "read_only": True, "created_workloads": 0}
    # These catalog commands contain resource descriptions, not SSH passwords.
    result["nodes"] = run_command(["haios", "node", "list"])
    result["images"] = {kind: run_command(["haios", "image", "list", "-t", kind])
                        for kind in ("temp", "user", "public")}
    entries = json.loads(run_command(["haios", "exp", "list", "--json"]))
    if not isinstance(entries, list):
        raise ComputeError("HAIOS list schema changed; inspect installed CLI help")
    result["experiments"] = [{key: row.get(key) for key in ("container_id", "lab_name", "status", "node_name")}
                             for row in entries if isinstance(row, dict)]
    return result


def discovery_summary(result):
    return {"backend": "haios", "read_only": True, "created_workloads": 0,
            "node_catalog_readable": True, "node_catalog_lines": len(result["nodes"].splitlines()),
            "image_catalogs": {kind: {"readable": True, "lines": len(body.splitlines())}
                               for kind, body in result["images"].items()},
            "active_experiment_count": len(result["experiments"]),
            "experiments": result["experiments"][:20], "resource_availability_guaranteed": False}


def ssh_measure(value, *, inspection=False):
    if value["backend"] == "haios":
        entries = json.loads(run_command(["haios", "exp", "list", "--json"]))
        matches = [row for row in entries if str(row.get("container_id")) == value["workload_id"]]
        if len(matches) != 1 or matches[0].get("lab_name") != value["workload_name"] or matches[0].get("status") != "Running":
            raise ComputeError("HAIOS workload id/name/running state does not match the configured instance")
        settings = dict(line.split(" ", 1) for line in run_command(["ssh", "-G", value["ssh_alias"]]).splitlines()
                        if " " in line)
        if settings.get("hostname") != matches[0].get("node_ip") or settings.get("port") != str(matches[0].get("port")):
            raise ComputeError("OpenSSH alias does not match this HAIOS workload's current endpoint")
    code = (Path(__file__).parent / "server/resource_probe.py").read_text(encoding="utf-8")
    encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
    remote = (shlex.quote(value["python_bin"]) + " -c "
              + shlex.quote(f"import base64;exec(base64.b64decode('{encoded}'))")
              + " " + shlex.quote(value["project_root"])
              + " " + shlex.quote(value.get("storage_scope", value["project_root"]))
              + " " + shlex.quote(str(value.get("storage_scan_max_seconds", 120))))
    output = run_command(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                          "-o", "ConnectTimeout=10", value["ssh_alias"], remote],
                         timeout=value.get("storage_scan_max_seconds", 120) + 40)
    try:
        measured = json.loads(output)
    except ValueError as exc:
        raise ComputeError("remote probe did not return one JSON object") from exc
    if not isinstance(measured, dict) or measured.get("schema") != "compute-inspection-v1":
        raise ComputeError("remote inspection schema mismatch")
    if inspection:
        return measured
    if measured.get("identity") != value["expected_identity"]:
        raise ComputeError("remote identity differs from configured new-instance identity")
    if measured.get("gpu_count") != value["gpu_count"]:
        raise ComputeError("visible GPU count differs from profile; isolate the admitted GPU allocation")
    if measured.get("project_root") != value["project_root"].rstrip("/"):
        raise ComputeError("remote project_root differs from profile")
    if measured.get("gpu_available") is not True:
        raise ComputeError("GPU presence was observed, but exclusive usable allocation was not verified")
    if not measured.get("project_exists") or measured.get("accounting_complete") is not True:
        raise ComputeError("admission requires an existing project and complete charged storage accounting")
    capacity = value.get("verified_capacity")
    if not isinstance(capacity, dict) or capacity.get("quota_kind") not in {"bounded", "verified_no_quota"}:
        raise ComputeError("unknown storage quota permits inspection only")
    if capacity["quota_kind"] == "bounded" and measured["workspace_bytes"] >= capacity["quota_bytes"]:
        raise ComputeError("charged storage scope reaches verified quota")
    measured.update(quota_verified=True, verified_quota_kind=capacity["quota_kind"], quota_bytes=capacity.get("quota_bytes"))
    expected_devices = value.get("expected_gpu_devices", value.get("gpu_devices"))
    if not isinstance(expected_devices, list) or not expected_devices:
        raise ComputeError("bind observed GPU UUID/model/total-memory identities before admission")
    keys = ("uuid", "name", "memory_total_mib")
    observed = [{key: item.get(key) for key in keys} for item in measured["gpu_devices"]]
    if observed != [{key: item.get(key) for key in keys} for item in expected_devices]:
        raise ComputeError("GPU model/device identity changed since profile binding")
    return measured


def ssh_probe(value):
    return ssh_measure(value)


def inspect_backend(root, profile_name):
    value = profile(root, profile_name, inspection=True)
    if value["backend"] == "local":
        raise ComputeError("use the local CPU probe; inspect is the non-admitting remote bootstrap")
    measured = ssh_measure(value, inspection=True)
    measured.update(profile=profile_name, backend=value["backend"], admission_eligible=False,
                    authorization_granted=False, transport="strict OpenSSH; read-only", platform_deadline="unknown")
    if value["backend"] == "haios":
        measured.update(workload_id=value["workload_id"], workload_name=value["workload_name"])
    return measured


def bind_profile(root, profile_name, inspection_ref):
    if not isinstance(profile_name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", profile_name):
        raise ComputeError("invalid profile name")
    path = relative_path(root, f"configs/compute/{profile_name}.json")
    value = load(path)
    inspected = load(verify_reference(root, inspection_ref))
    if inspected.get("schema") != "compute-inspection-v1" or inspected.get("backend") != value.get("backend"):
        raise ComputeError("profile binding requires same-backend inspection evidence")
    if utc(inspected["checked_at_utc"]) > now():
        raise ComputeError("inspection timestamp is from the future")
    if value.get("project_root") != inspected.get("project_root"):
        raise ComputeError("inspection project root differs from configured target")
    devices = inspected.get("gpu_devices")
    if not isinstance(devices, list) or not devices:
        raise ComputeError("no observed GPU devices to bind")
    history = root / "runs/profile-history" / profile_name / (hashlib.sha256(path.read_bytes()).hexdigest() + ".json")
    if not history.exists():
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_bytes(path.read_bytes())
    value.update(expected_identity=inspected["identity"],
                 gpu_count=len(devices), expected_gpu_devices=[{key: item[key] for key in ("uuid", "name", "memory_total_mib")} for item in devices],
                 storage_scope=inspected["storage_scope"], inspection_evidence=inspection_ref,
                 project_exists=inspected.get("project_exists", False),
                 enabled=False, inspection_only=True)
    write_json(path, value)
    return {"profile": profile_name, "identity_bound": True, "enabled": False,
            "admission_eligible": False, "platform_deadline": "unknown",
            "profile_evidence": reference(root, path), "before": reference(root, history)}


def probe(root, profile_name, deadline_utc=None):
    root = Path(root).resolve()
    value = profile(root, profile_name)
    if value["backend"] != "local" and deadline_utc is not None and deadline_utc != value["deadline_utc"]:
        raise ComputeError("remote deadline comes from the verified profile; a CLI override cannot extend it")
    deadline = deadline_utc if value["backend"] == "local" else value["deadline_utc"]
    if deadline is None or utc(deadline) <= now():
        raise ComputeError("future absolute instance control bound required")
    if value["backend"] == "local":
        measured = {"identity": "local-cpu:" + socket.gethostname(), "project_root": root.as_posix(),
                    "workspace_bytes": whole_tree_bytes(root), "gpu_count": 0, "gpu_available": False,
                    "free_disk_bytes": shutil.disk_usage(root).free}
    else:
        measured = ssh_probe(value)
        project_bytes = measured.get("project_bytes")
        mount_bytes = measured.get("storage_scope_bytes", measured.get("workspace_bytes"))
        if (type(project_bytes) is not int or project_bytes < 0
                or type(mount_bytes) is not int or mount_bytes < project_bytes):
            raise ComputeError("remote probe requires separate complete project_bytes and account/storage scope bytes")
    instance_bound = deadline if value["backend"] != "local" else None
    platform_deadline = (instance_bound if value["backend"] != "local"
                         and value["verified_deadline"]["source"] in PLATFORM_DEADLINE_SOURCES else None)
    contract_expiry = None
    if value["backend"] != "local":
        workflow = load(root / "research/workflow.json")
        authorization = load(verify_reference(root, workflow["authorization"]))
        contract_expiry = authorization["expires_at_utc"]
        deadlines = [utc(instance_bound), utc(contract_expiry)]
        if value.get("user_stop_utc") is not None:
            deadlines.append(utc(value["user_stop_utc"]))
        deadline = stamp(min(deadlines))
        if utc(deadline) <= now():
            raise ComputeError("effective instance/user/contract cutoff has elapsed")
    receipt = {"source": "live_probe", "backend": value["backend"], "verified": True,
               "verified_at_utc": stamp(), "deadline_utc": deadline,
               "workspace_scope": "whole_project_root",
               **{key: measured[key] for key in ("identity", "project_root", "workspace_bytes", "gpu_count", "gpu_available")}}
    if value["backend"] != "local":
        receipt["workspace_bytes"] = project_bytes
        receipt.update(instance_bound_utc=instance_bound, platform_deadline_utc=platform_deadline, contract_expiry_utc=contract_expiry,
                       user_stop_utc=value.get("user_stop_utc"), deadline_evidence=value["deadline_evidence"],
                       capacity_evidence=value["capacity_evidence"], quota_verified=measured.get("quota_verified", False))
    directory = root / "runs/resources" / (now().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8])
    directory = relative_path(root, directory.relative_to(root).as_posix(), exists=False)
    separated = {}
    if value["backend"] != "local":
        write_json(directory / "measurement.json", measured)
        separated = {"storage_measurement_schema": "compute-project-account-v1", "mount_bytes": mount_bytes,
                     "measurement_evidence": reference(root, directory / "measurement.json")}
    write_json(directory / "probe.json", {**receipt, "profile": profile_name,
                                          **separated,
                                          "free_disk_bytes": measured.get("free_disk_bytes"),
                                          "project_bytes": measured.get("project_bytes", measured["workspace_bytes"]),
                                          "storage_scope": measured.get("storage_scope", measured["project_root"]),
                                          "accounting_complete": measured.get("accounting_complete", True),
                                          "scope_mount_source": measured.get("scope_mount_source"),
                                          "scope_is_mount_root": measured.get("scope_is_mount_root"),
                                          "mount_inventory_complete": measured.get("mount_inventory_complete"),
                                          "nested_mounts": measured.get("nested_mounts"),
                                          "storage_scope_allocated_bytes": measured.get("storage_scope_allocated_bytes"),
                                          "storage_scope_apparent_bytes": measured.get("storage_scope_apparent_bytes"),
                                          "instance_bound_utc": instance_bound,
                                          "platform_deadline_utc": platform_deadline,
                                          "contract_expiry_utc": contract_expiry,
                                          "user_stop_utc": value.get("user_stop_utc"),
                                          "gpu_devices": measured.get("gpu_devices", []),
                                          "gpu_processes": measured.get("gpu_processes", []),
                                          "availability_policy": measured.get("availability_policy", "local CPU only"),
                                          "deadline_source": "local bounded check" if value["backend"] == "local" else value["deadline_source"],
                                          "deadline_evidence": value.get("deadline_evidence")})
    receipt["evidence"] = reference(root, directory / "probe.json")
    write_json(directory / "receipt.json", receipt)
    return receipt, reference(root, directory / "receipt.json")


def flow_module(root):
    path = relative_path(root, "scripts/research_flow.py")
    spec = importlib.util.spec_from_file_location("compute_research_flow", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def launch_protocol(root, record):
    value = load(verify_reference(root, record["protocol"]))
    if value.get("schema") != "compute-protocol-v1" or value.get("purpose") not in {"engineering_smoke", "research"}:
        raise ComputeError("launcher requires a frozen compute-protocol-v1 JSON with an explicit purpose")
    launch = value.get("launch")
    if not isinstance(launch, dict) or set(launch) != {"script", "script_sha256", "args", "counts_file"}:
        raise ComputeError("protocol launch requires script/script_sha256/args/counts_file")
    script = relative_path(root, launch["script"])
    if script.suffix != ".py" or hashlib.sha256(script.read_bytes()).hexdigest() != launch["script_sha256"]:
        raise ComputeError("launch script differs from frozen protocol SHA")
    if not isinstance(launch["args"], list) or not all(isinstance(x, str) for x in launch["args"]):
        raise ComputeError("launch args must be a list of strings")
    relative_path(root, launch["counts_file"], exists=False)
    if value["purpose"] == "research":
        validate_scientific_protocol(root, value, record)
    return value


def validate_scientific_protocol(root, value, record=None):
    """Check frozen declarations and denominator shape, never scientific merit."""
    root = Path(root).resolve()
    if value.get("purpose") != "research":
        return {"scientific": None, "source_files": None, "data_units": None}
    science = value.get("scientific")
    if not isinstance(science, dict) or science.get("schema") != "research-scientific-protocol-v1":
        raise ComputeError("research requires a research-scientific-protocol-v1 protocol")
    if science.get("claim_scope") not in {"engineering_diagnostic", "feasibility", "task_quality", "deployment"}:
        raise ComputeError("invalid scientific claim_scope")
    study = science.get("study")
    if not isinstance(study, dict) or set(study) != {"mechanism", "question", "intervention", "control", "data", "model", "evaluation"}:
        raise ComputeError("scientific study requires exactly the seven registered study fields")
    if any(not isinstance(item, str) or not item.strip() for item in study.values()):
        raise ComputeError("scientific study fields require nonempty descriptions")
    branches = science.get("decision_branches")
    if not isinstance(branches, dict) or set(branches) != {"support", "refute", "inconclusive"} or any(
            not isinstance(item, str) or not item.strip() for item in branches.values()):
        raise ComputeError("scientific decision_branches require explicit three-way decisions")
    if record is not None and (study != record["study"] or branches != record["outcome_branches"]):
        raise ComputeError("registered study/outcome branches differ from the frozen scientific protocol")
    refs = science.get("frozen_evidence")
    if not isinstance(refs, list):
        raise ComputeError("scientific frozen_evidence list required")
    by_role = {}
    for ref in refs:
        if not isinstance(ref, dict) or not isinstance(ref.get("role"), str) or ref["role"] in by_role:
            raise ComputeError("frozen evidence roles must be unique")
        by_role[ref["role"]] = verify_reference(root, ref)
    if not {"source_manifest", "data_manifest", "environment", "baseline"} <= set(by_role):
        raise ComputeError("source/data/environment/baseline frozen evidence required")
    source = load(by_role["source_manifest"])
    files = source.get("files")
    if source.get("schema") != "research-source-manifest-v1" or not isinstance(files, list) or not files:
        raise ComputeError("explicit research source manifest files required")
    paths = set()
    for ref in files:
        path = verify_reference(root, ref)
        if path in paths or is_reparse(path):
            raise ComputeError("source files must be unique and not symlinks")
        raw_path = root / ref["path"]
        if is_reparse(raw_path) or any(part in {".ssh", ".env"} for part in raw_path.parts) or path.suffix in {".pem", ".key"}:
            raise ComputeError("source manifest refuses credentials or symlinks")
        paths.add(path)
    launch = value.get("launch", {})
    if relative_path(root, launch.get("script")) not in paths:
        raise ComputeError("launch driver must belong to the frozen source manifest")
    data = load(by_role["data_manifest"])
    units = data.get("units")
    denominator = science.get("denominator")
    if not isinstance(denominator, dict) or isinstance(denominator.get("expected_count"), bool) or not isinstance(
            denominator.get("expected_count"), int) or denominator["expected_count"] <= 0:
        raise ComputeError("scientific positive integer denominator required")
    for key in ("unit", "statistical_unit", "exclusion_rule"):
        if not isinstance(denominator.get(key), str) or not denominator[key].strip():
            raise ComputeError(f"scientific denominator requires {key}")
    if denominator["unit"] in {"process", "process_count"} or denominator.get("manifest_role") != "data_manifest" or denominator.get("failed_units") != "retain_in_primary_denominator":
        raise ComputeError("scientific work units must retain failures and reference the data manifest")
    if data.get("schema") != "research-data-manifest-v1" or data.get("unit") != denominator["unit"] or not isinstance(units, list) or len(units) != denominator["expected_count"]:
        raise ComputeError("data unit manifest and scientific denominator differ")
    identities = set()
    for unit in units:
        if not isinstance(unit, dict):
            raise ComputeError("data units must be JSON objects")
        for key in ("id", "partition", "statistical_unit"):
            if not isinstance(unit.get(key), str) or not unit[key].strip():
                raise ComputeError(f"data unit requires {key}")
        if unit["id"] in identities:
            raise ComputeError("duplicate data work-unit id")
        identities.add(unit["id"])
        inputs = unit.get("inputs")
        if not isinstance(inputs, list) or not inputs:
            raise ComputeError("data unit requires frozen input references")
        for ref in inputs:
            verify_reference(root, ref)
    required = science.get("required_execution_counts")
    counts = {"planned_units", "attempted_units", "completed_units", "failed_units", "skipped_units"}
    if not isinstance(required, list) or not all(isinstance(x, str) and x.strip() for x in required) or len(required) != len(set(required)) or not counts <= set(required):
        raise ComputeError("scientific counts must include the five denominator counts")
    expected = science.get("expected_execution_counts")
    if not isinstance(expected, dict) or any(type(expected.get(key)) is not int or expected[key] < 0 for key in counts):
        raise ComputeError("expected execution counts require the five nonnegative integer counts")
    if (expected["planned_units"] != denominator["expected_count"] or
            expected["planned_units"] != expected["attempted_units"] + expected["skipped_units"] or
            expected["attempted_units"] != expected["completed_units"] + expected["failed_units"]):
        raise ComputeError("expected execution counts do not reconcile with the frozen denominator")
    primary = science.get("primary_metric")
    if not isinstance(primary, dict) or any(not isinstance(primary.get(key), str) or not primary[key].strip()
                                           for key in ("name", "unit", "aggregation", "timing_boundary")):
        raise ComputeError("primary metric requires units/statistics and an explicit timing boundary")
    gates = science.get("quality_gates")
    if not isinstance(gates, list) or not gates:
        raise ComputeError("predeclared scientific quality gates required")
    for gate in gates:
        if not isinstance(gate, dict) or gate.get("direction") not in {"min", "max"} or any(
                not isinstance(gate.get(key), str) or not gate[key].strip() for key in ("metric", "unit", "comparison", "source")):
            raise ComputeError("quality gate requires metric/unit/direction/comparison/source")
        threshold = gate.get("threshold")
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
            raise ComputeError("quality threshold must be a finite number")
    if primary["name"] not in {gate["metric"] for gate in gates}:
        raise ComputeError("primary metric must bind a predeclared gate")
    if any(gate["unit"] != primary["unit"] for gate in gates if gate["metric"] == primary["name"]):
        raise ComputeError("primary metric and its quality gate must use the same unit")
    persistence = science.get("persistence")
    if not isinstance(persistence, dict) or not isinstance(persistence.get("output_paths"), list) or not persistence["output_paths"]:
        raise ComputeError("scientific output persistence declarations required")
    for path in persistence["output_paths"]:
        relative_path(root, path, exists=False)
    for key in ("checkpoint_policy", "durability_evidence", "export_before_release", "capacity_accounting"):
        if not isinstance(persistence.get(key), str) or not persistence[key].strip():
            raise ComputeError(f"scientific persistence requires {key}")
    review = science.get("review_scope")
    if not isinstance(review, dict) or any(not isinstance(review.get(key), list) or not review[key]
                                         or not all(isinstance(x, str) and x.strip() for x in review[key]) for key in ("claimed", "excluded")):
        raise ComputeError("scientific review requires claimed/excluded scope lists")
    if not isinstance(review.get("independent_recompute"), str) or not review["independent_recompute"].strip():
        raise ComputeError("scientific independent recompute method required")
    layout = science.get("execution_layout")
    if not isinstance(layout, dict) or layout != {"source_manifest_base": "local_workspace_root",
                                                "project_root_binding": "verified_resource_receipt.project_root",
                                                "run_root_binding": "execution.run_path",
                                                "asset_reuse_policy": "read_only_verified_identity_from_asset_lock"}:
        raise ComputeError("scientific execution layout must separate frozen sources, verified project and run roots")
    return {"scientific": science, "source_files": files, "data_units": units}


def snapshot_source(root, destination, protocol=None):
    paths = []
    frozen_sha = {}
    if protocol is not None and protocol.get("purpose") == "research":
        files = validate_scientific_protocol(root, protocol)["source_files"]
        paths = [verify_reference(root, ref) for ref in files]
        frozen_sha = {path.relative_to(root).as_posix(): item["sha256"] for item, path in zip(files, paths)}
    else:
        for base in ("scripts", "src"):
            folder = root / base
            if folder.exists():
                paths.extend(folder.rglob("*.py"))
        if (root / "pyproject.toml").is_file():
            paths.append(root / "pyproject.toml")
    manifest = []
    for candidate in sorted(set(paths)):
        relative = candidate.relative_to(root).as_posix()
        path = relative_path(root, relative)
        if is_reparse(candidate):
            raise ComputeError("source snapshot refuses symlinks")
        raw = path.read_bytes()
        actual_sha = hashlib.sha256(raw).hexdigest()
        if frozen_sha and actual_sha != frozen_sha[relative]:
            raise ComputeError("source copy bytes differ from the frozen scientific source manifest")
        output = relative_path(destination, relative, exists=False)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(raw)
        manifest.append({"path": relative, "bytes": len(raw), "sha256": actual_sha})
    source_sha = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    write_json(destination / "source_manifest.json", {"schema": "compute-source-v1", "source_sha256": source_sha, "files": manifest})
    return source_sha


def execution_counts(run_dir, protocol, started):
    path = relative_path(run_dir, protocol["launch"]["counts_file"], exists=False)
    if path.is_file():
        counts = load(path)
        if not counts or any(isinstance(x, bool) or not isinstance(x, (int, float))
                             or not math.isfinite(x) or x < 0 for x in counts.values()):
            raise ComputeError("execution counts must contain actual finite nonnegative numeric counts")
        if protocol["purpose"] == "research":
            science = protocol["scientific"]
            for key in science["required_execution_counts"]:
                if type(counts.get(key)) is not int or counts[key] < 0:
                    raise ComputeError("scientific required execution counts must be actual nonnegative integers")
            if counts["planned_units"] != science["expected_execution_counts"]["planned_units"] or counts["planned_units"] != counts["attempted_units"] + counts["skipped_units"] or counts["attempted_units"] != counts["completed_units"] + counts["failed_units"]:
                raise ComputeError("scientific execution counts do not reconcile with the frozen denominator")
        return counts
    if protocol["purpose"] == "engineering_smoke":
        return {"process_count": int(started)}
    raise ComputeError("research execution must write actual counts; sample counts are never inferred")


def stop_owned_process_tree(process):
    """Stop only the child tree launched by this invocation."""
    if os.name == "nt":
        result = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                capture_output=True, timeout=15, check=False)
        if result.returncode and process.poll() is None:
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=15)


def run_local(root, experiment_id, profile_name="local-cpu"):
    started_prepare = time.monotonic()
    root = Path(root).resolve()
    flow = flow_module(root)
    record = flow._record(root, experiment_id)
    if record["state"] != "planned":
        raise ComputeError("run-local starts only a new planned run; use a new record for retries")
    value = profile(root, profile_name)
    if value["backend"] != "local":
        raise ComputeError("run-local accepts only a CPU-only local profile")
    try:
        flow.check_execution_location(root, record, "local")
    except flow.FlowError as exc:
        raise ComputeError(str(exc)) from exc
    protocol = launch_protocol(root, record)
    authorization = load(verify_reference(root, load(root / "research/workflow.json")["authorization"]))
    deadline = authorization["expires_at_utc"]
    receipt, receipt_ref = probe(root, profile_name, deadline)
    record = flow.transition(root, record["id"], "planned", record["revision"], receipt=receipt)
    admission = flow.preflight(root, record["id"])
    if not admission["ok"]:
        raise ComputeError("; ".join(admission["errors"]))
    projected_addition = record["budget"]["storage"]["additional_bytes"] + record["budget"]["storage"]["reserve_bytes"]
    if projected_addition > shutil.disk_usage(root).free:
        raise ComputeError("actual local free disk cannot cover additions and reserve")
    record = flow.transition(root, record["id"], "admitted", record["revision"])
    record = flow.transition(root, record["id"], "queued", record["revision"])
    run_dir = relative_path(root, f"runs/executions/{record['id']}/{uuid.uuid4().hex[:12]}", exists=False)
    run_dir.mkdir(parents=True, exist_ok=False)
    source_dir = run_dir / "source"
    try:
        source_sha = snapshot_source(root, source_dir, protocol)
        script = relative_path(source_dir, protocol["launch"]["script"])
        if hashlib.sha256(script.read_bytes()).hexdigest() != protocol["launch"]["script_sha256"]:
            raise ComputeError("script changed while freezing source")
    except (ComputeError, OSError):
        flow.transition(root, record["id"], "failed", record["revision"])
        raise
    command = [sys.executable, "-B", "-X", "utf8", str(script), *protocol["launch"]["args"]]
    execution = {"schema": "research-execution-v1", "experiment_id": record["id"],
                 "protocol_sha256": record["protocol"]["sha256"], "backend": "local",
                 "identity": receipt["identity"], "project_root": root.as_posix(),
                 "run_path": run_dir.as_posix(), "source_sha256": source_sha,
                 "purpose": protocol["purpose"], "script_sha256": protocol["launch"]["script_sha256"],
                 "source_manifest": reference(root, source_dir / "source_manifest.json"),
                 "command": command, "receipt": receipt_ref, "prepared_at_utc": stamp()}
    write_json(run_dir / "execution.json", execution)
    execution_ref = reference(root, run_dir / "execution.json")
    estimate = record["budget"]["time"]["estimated_seconds"]
    timeout = min(estimate - (time.monotonic() - started_prepare), (utc(deadline) - now()).total_seconds())
    if timeout <= 0:
        flow.transition(root, record["id"], "failed", record["revision"])
        raise ComputeError("whole preparation exhausted the frozen time budget")
    record = flow.transition(root, record["id"], "running", record["revision"], evidence={"run": execution_ref})
    environment = {**os.environ, "CUDA_VISIBLE_DEVICES": "-1", "HIP_VISIBLE_DEVICES": "-1",
                   "ROCR_VISIBLE_DEVICES": "-1", "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONPATH": str(source_dir / "src"), "RESEARCH_RUN_DIR": str(run_dir),
                   "RESEARCH_WORKSPACE_ROOT": str(root)}
    process_started = False
    timed_out = False
    interrupted = False
    process_exit = -1
    begin = time.monotonic()
    try:
        with (run_dir / "process.log").open("wb") as output:
            process = subprocess.Popen(command, cwd=source_dir, env=environment, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT,
                                       start_new_session=os.name != "nt",
                                       creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
            process_started = True
            try:
                process_exit = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                stop_owned_process_tree(process)
                process_exit = 124
            except KeyboardInterrupt:
                interrupted = True
                stop_owned_process_tree(process)
                process_exit = 130
    except OSError:
        process_exit = 127
    pipeline_exit = process_exit
    counts_error = None
    try:
        counts = execution_counts(run_dir, protocol, process_started)
    except ComputeError as exc:
        counts = {"process_count": int(process_started)}
        counts_error = str(exc)
        pipeline_exit = pipeline_exit or 65
    completion = {"schema": "research-completion-v1", "experiment_id": record["id"],
                  "protocol_sha256": record["protocol"]["sha256"], "execution_sha256": execution_ref["sha256"],
                  "backend": "local", "identity": receipt["identity"], "exit_code": pipeline_exit,
                  "process_exit_code": process_exit, "execution_counts": counts, "counts_error": counts_error,
                  "timed_out": timed_out, "finished_at_utc": stamp(),
                  "whole_elapsed_seconds": time.monotonic() - started_prepare,
                  "process_elapsed_seconds": time.monotonic() - begin,
                  "purpose": protocol["purpose"], "scientific_success": False}
    counts_path = relative_path(run_dir, protocol["launch"]["counts_file"], exists=False)
    completion["counts_evidence"] = reference(root, counts_path) if counts_path.is_file() else None
    completion["output_evidence"] = []
    for path in protocol.get("scientific", {}).get("persistence", {}).get("output_paths", []):
        output = relative_path(run_dir, path, exists=False)
        if output.is_file():
            completion["output_evidence"].append(reference(root, output))
    write_json(run_dir / "completion.json", completion)
    terminal = "cancelled" if interrupted else ("completed" if pipeline_exit == 0 else "failed")
    record = flow.transition(root, record["id"], terminal,
                             record["revision"], evidence={"completion": reference(root, run_dir / "completion.json")})
    return {"experiment_id": record["id"], "state": record["state"], "revision": record["revision"],
            "run_path": run_dir.relative_to(root).as_posix(), "exit_code": pipeline_exit,
            "purpose": protocol["purpose"], "scientific_success": False}


def bundle(root, experiment_id):
    flow = flow_module(root)
    record = flow._record(root, experiment_id)
    if record["state"] not in {"planned", "admitted", "queued"}:
        raise ComputeError("deployment bundles are only prepared before execution; terminal evidence stays frozen")
    protocol = launch_protocol(root, record)
    result = flow.preflight(root, experiment_id)
    if not result["ok"]:
        raise ComputeError("; ".join(result["errors"]))
    destination = relative_path(root, f"runs/bundles/{experiment_id}-{uuid.uuid4().hex[:12]}", exists=False)
    destination.mkdir(parents=True, exist_ok=False)
    source_sha = snapshot_source(root, destination / "source", protocol)
    shutil.copyfile(verify_reference(root, record["protocol"]), destination / "protocol.json")
    write_json(destination / "bundle.json", {"schema": "compute-bundle-v1", "experiment_id": record["id"],
                                            "protocol_sha256": record["protocol"]["sha256"],
                                            "source_sha256": source_sha, "remote_launch_verified": False,
                                            "preflight": result})
    output = destination.with_suffix(".zip")
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(destination.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(destination).as_posix())
    return {"bundle": reference(root, output), "source_sha256": source_sha,
            "remote_launch_verified": False, "state_unchanged": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="action", required=True)
    p = commands.add_parser("probe"); p.add_argument("--profile", default="local-cpu"); p.add_argument("--deadline-utc")
    p = commands.add_parser("inspect"); p.add_argument("--profile", required=True); p.add_argument("--output", required=True)
    p = commands.add_parser("bind-profile"); p.add_argument("--profile", required=True); p.add_argument("--inspection-ref", required=True, type=Path)
    discover_description = "Discover HAIOS Experiment instances; this adapter does not connect Task or Job"
    p = commands.add_parser("discover-haios", help=discover_description, description=discover_description); p.add_argument("--output", help="Save full sanitized catalogs to a workspace-relative JSON path")
    smoke_description = "Run admitted engineering_smoke only; engineering_diagnostic remains purpose=research"
    p = commands.add_parser("run-local", help=smoke_description, description=smoke_description); p.add_argument("experiment_id", help="Project experiment registration ID; not a HAIOS instance ID"); p.add_argument("--profile", default="local-cpu")
    bundle_description = "Build a deployment bundle; does not prove remote launch"
    p = commands.add_parser("bundle", help=bundle_description, description=bundle_description); p.add_argument("experiment_id", help="Project experiment registration ID")
    storage_description = "Validate recorded account storage; does not release a server"
    p = commands.add_parser("check-release-storage", help=storage_description, description=storage_description)
    p.add_argument("--observation", required=True, help="Workspace-relative compute-storage-observation-v1 JSON")
    args = parser.parse_args()
    try:
        root = args.root.resolve()
        if not root.is_dir():
            raise ComputeError("existing workspace root required")
        if args.action == "probe":
            receipt, ref = probe(root, args.profile, args.deadline_utc)
            result = {"receipt": receipt, "receipt_file": ref, "authorization_granted": False}
        elif args.action == "inspect":
            measured = inspect_backend(root, args.profile)
            output = relative_path(root, args.output, exists=False)
            if output.exists():
                raise ComputeError("inspection output exists; use a fresh evidence filename")
            write_json(output, measured)
            result = {"inspection": reference(root, output), "identity": measured["identity"],
                      "gpu_count": measured["gpu_count"], "project_exists": measured["project_exists"],
                      "accounting_complete": measured["accounting_complete"],
                      "authorization_granted": False, "admission_eligible": False, "platform_deadline": "unknown"}
        elif args.action == "bind-profile":
            result = bind_profile(root, args.profile, load(args.inspection_ref))
        elif args.action == "discover-haios":
            discovered = discover_haios()
            result = discovery_summary(discovered)
            if args.output:
                output = relative_path(root, args.output, exists=False)
                if output.exists():
                    raise ComputeError("discovery output already exists; choose a new evidence filename")
                write_json(output, {"schema": "haios-discovery-v1", "checked_at_utc": stamp(), **discovered})
                result["catalog_evidence"] = reference(root, output)
        elif args.action == "run-local":
            result = run_local(root, args.experiment_id, args.profile)
        elif args.action == "check-release-storage":
            observation = relative_path(root, args.observation)
            result = flow_module(root).release_storage_check(root, reference(root, observation))
        else:
            result = bundle(root, args.experiment_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ComputeError, ValueError, KeyError, TypeError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
