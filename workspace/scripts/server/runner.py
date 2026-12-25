"""Linux detached worker for a frozen job and a locally issued start permit.

This worker never grants research authorization or creates a server. Both job and
permit SHA must be supplied by the local registry controller. Unknown control bound,
identity, accounting or a queued-only permit refuses execution.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def read(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON object required")
    return value


def hashed(path, expected):
    path = Path(path)
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("frozen artifact SHA mismatch")
    return path


def safe(root, relative):
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("relative artifact path required")
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("artifact must stay in owned job directory")
    output = (root / path).resolve()
    if output == root or not output.is_relative_to(root) or (root / path).is_symlink():
        raise ValueError("artifact escapes owned job directory")
    return output


def ref(root, value):
    if not isinstance(value, dict):
        raise ValueError("frozen reference required")
    return hashed(safe(root, value.get("path")), value.get("sha256"))


def utc(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None or result.utcoffset().total_seconds() != 0:
        raise ValueError("absolute UTC cutoff required")
    return result


def clock():
    return datetime.now(timezone.utc)


def deadline_source_evidence(deadline, *, backend, identity, bound):
    """Check the staged bound without requiring a platform expiry timestamp."""
    if (deadline.get("schema") != "compute-deadline-v1" or deadline.get("backend") != backend
            or deadline.get("identity") != identity or deadline.get("deadline_utc") != bound):
        raise ValueError("instance deadline evidence mismatch")
    recorded = utc(deadline["recorded_at_utc"])
    if recorded > clock():
        raise ValueError("deadline receipt cannot be from the future")
    source = deadline.get("source")
    platform_sources = {"platform_api", "platform_interface", "user_platform_receipt"}
    if source == "duration_derived":
        before = utc(deadline["requested_before_utc"])
        durations = (deadline.get("requested_hours"), deadline.get("confirmed_hours"))
        if any(isinstance(hours, bool) or not isinstance(hours, (int, float))
               or not math.isfinite(hours) or hours <= 0 for hours in durations):
            raise ValueError("deadline requires positive requested and confirmed hours")
        if before > recorded or before + timedelta(hours=min(durations)) != utc(bound):
            raise ValueError("duration-derived deadline differs from the conservative calculation")
    elif source == "user_declared":
        try:
            declared = datetime.fromisoformat(deadline["declared_deadline"].replace("Z", "+00:00"))
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise ValueError("user deadline requires an absolute declared time with timezone") from exc
        if (declared.utcoffset() is None or declared.astimezone(timezone.utc) != utc(bound)
                or not isinstance(deadline.get("declared_timezone"), str) or not deadline["declared_timezone"].strip()):
            raise ValueError("user deadline requires matching UTC conversion and declared timezone")
    elif source not in platform_sources:
        raise ValueError("deadline must identify its platform, user or duration-derived source")
    return deadline.get("source_evidence") or (deadline.get("platform_evidence") if source in platform_sources else None)


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, sort_keys=True, ensure_ascii=False, allow_nan=False)
            stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def validate(job_path, job_sha, permit_path, permit_sha):
    if Path(job_path).is_symlink():
        raise ValueError("job path must not be a symlink")
    job_path = Path(job_path).resolve()
    root = job_path.parent
    job = read(hashed(job_path, job_sha))
    permit = read(hashed(permit_path, permit_sha))
    if job.get("schema") != "compute-remote-job-v1" or permit.get("schema") != "compute-launch-permit-v1":
        raise ValueError("job/start permit schema mismatch")
    if permit.get("state") != "running" or permit.get("authorized") is not True:
        raise ValueError("queued/inspection artifacts are not a start permit")
    for key in ("experiment_id", "backend", "identity", "project_root", "run_path", "protocol_sha256", "source_sha256", "execution_sha256"):
        if permit.get(key) != job.get(key):
            raise ValueError("job/permit identity mismatch: " + key)
    if permit.get("job_sha256") != job_sha:
        raise ValueError("permit belongs to another job bundle")
    project_raw, run_raw = Path(job["project_root"]), Path(job["run_path"])
    project, run = project_raw.resolve(), run_raw.resolve()
    if not project_raw.is_absolute() or not run_raw.is_absolute() or project == Path("/") or run != root or not run.is_relative_to(project):
        raise ValueError("job must be staged in its owned remote project/run directory")
    if job.get("backend") not in {"5090", "haios"} or type(job.get("cpu_only")) is not bool:
        raise ValueError("remote backend and explicit CPU-only policy required")
    if (root / ".runner-started.json").exists() or (root / "completion.json").exists():
        raise ValueError("an execution may start only once; use a new registered run")
    if any(key in job or key in permit for key in ("password", "private_key", "credentials", "api_token")):
        raise ValueError("no credentials in execution evidence")
    instance_bound = permit.get("instance_bound_utc") or permit.get("platform_deadline_utc")
    deadline = min(utc(instance_bound), utc(permit["contract_expiry_utc"]),
                   utc(permit["effective_deadline_utc"]))
    if clock() >= min(deadline, utc(permit["expires_at_utc"])):
        raise ValueError("start permit or absolute deadline expired")
    authorization = read(ref(root, permit["authorization"]))
    allowed = authorization.get("allowed_backends")
    if authorization.get("authorized") is not True or not isinstance(allowed, list) or job["backend"] not in allowed:
        raise ValueError("authorization does not cover this backend")
    if authorization.get("expires_at_utc") != permit["contract_expiry_utc"]:
        raise ValueError("contract expiry differs from frozen authorization")
    registry = read(ref(root, permit["registry"]))
    if (registry.get("state") != "running" or registry.get("id") != job["experiment_id"]
            or registry.get("revision") != permit.get("registry_revision")
            or registry.get("execution", {}).get("sha256") != job["execution_sha256"]):
        raise ValueError("permit is not bound to a current running registry revision")
    recorded_bound = read(ref(root, permit.get("deadline_evidence") or permit.get("platform_deadline_evidence")))
    source_ref = deadline_source_evidence(recorded_bound, backend=job["backend"], identity=job["identity"], bound=instance_bound)
    source_staged = permit.get("source_evidence") or permit.get("platform_source_evidence")
    ref(root, source_staged)
    if not isinstance(source_ref, dict) or source_staged["sha256"] != source_ref.get("sha256"):
        raise ValueError("staged deadline source differs from the source cited by the receipt")
    if (recorded_bound["source"] in {"user_declared", "duration_derived"}
            and permit.get("platform_deadline_utc") is not None):
        raise ValueError("unknown platform deadline must remain null")
    capacity = read(ref(root, permit["capacity_evidence"]))
    if capacity.get("schema") != "compute-capacity-v1" or any(capacity.get(key) != expected for key, expected in (
            ("backend", job["backend"]), ("identity", job["identity"]), ("storage_scope", permit["storage_scope"]))):
        raise ValueError("capacity receipt does not cover this instance/storage scope")
    if capacity.get("quota_kind") not in {"bounded", "verified_no_quota"}:
        raise ValueError("unknown quota permits inspection only")
    if capacity.get("source") not in {"platform_api", "platform_interface", "user_platform_receipt"} or utc(capacity["recorded_at_utc"]) > clock():
        raise ValueError("capacity requires an actual source and a nonfuture receipt")
    if capacity["quota_kind"] == "bounded" and (type(capacity.get("quota_bytes")) is not int or capacity["quota_bytes"] <= 0):
        raise ValueError("positive verified quota required")
    ref(root, permit["capacity_source_evidence"])
    if permit["capacity_source_evidence"]["sha256"] != capacity.get("source_evidence", {}).get("sha256"):
        raise ValueError("staged capacity source differs from its receipt")
    execution = read(ref(root, job["execution"]))
    if job["execution"]["sha256"] != job["execution_sha256"] or job["protocol"]["sha256"] != job["protocol_sha256"] or any(
            execution.get(key) != job.get(key) for key in ("experiment_id", "backend", "identity", "project_root", "run_path", "protocol_sha256", "source_sha256")):
        raise ValueError("execution/protocol binding mismatch")
    protocol = read(ref(root, job["protocol"]))
    if protocol.get("schema") != "compute-protocol-v1" or protocol.get("purpose") not in {"research", "engineering_smoke"}:
        raise ValueError("frozen launch protocol required")
    if protocol["purpose"] == "research":
        raise ValueError("remote research launch is unsupported until staged scientific inputs are independently verified")
    if registry.get("study", {}).get("mechanism") != "engineering-smoke":
        raise ValueError("experimental remote worker is limited to registered engineering-smoke")
    if protocol["launch"] != job["launch"]:
        raise ValueError("job command differs from frozen protocol")
    source = root / "source"
    manifest = read(ref(root, job["source_manifest"]))
    if manifest.get("schema") != "compute-source-v1" or manifest.get("source_sha256") != job["source_sha256"]:
        raise ValueError("source identity mismatch")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("nonempty frozen source manifest required")
    if hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest() != job["source_sha256"]:
        raise ValueError("source manifest digest changed")
    names = set()
    for item in files:
        if item["path"] in names:
            raise ValueError("duplicate source file")
        names.add(item["path"])
        path = ref(source, item)
        if path.stat().st_size != item["bytes"]:
            raise ValueError("source file size changed")
    script = safe(source, protocol["launch"]["script"])
    hashed(script, protocol["launch"]["script_sha256"])
    if protocol["launch"]["script"] not in names or not isinstance(protocol["launch"]["args"], list) or not all(
            isinstance(value, str) for value in protocol["launch"]["args"]):
        raise ValueError("script/args outside frozen manifest")
    safe(root, protocol["launch"]["counts_file"])
    timeout = job.get("timeout_seconds")
    maximum = permit.get("max_runtime_seconds")
    if isinstance(maximum, bool) or not isinstance(maximum, (int, float)) or not math.isfinite(maximum) or maximum <= 0:
        raise ValueError("positive finite reserved runtime required")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0 or timeout > maximum:
        raise ValueError("job timeout exceeds reserved permit")
    for key in ("reserve_bytes", "additional_bytes", "hard_limit_bytes", "write_pause_bytes", "gpu_count"):
        if type(permit.get(key)) is not int or permit[key] < 0:
            raise ValueError("nonnegative integer resource reservation required: " + key)
    if permit["reserve_bytes"] <= 0 or permit["write_pause_bytes"] <= 0 or permit["write_pause_bytes"] > permit["hard_limit_bytes"]:
        raise ValueError("conservative storage limits required")
    return root, job, permit, protocol, script, deadline


def worker(job_path, job_sha, permit_path, permit_sha):
    if sys.platform != "linux":
        raise ValueError("detached remote worker supports Linux only")
    began = time.monotonic()
    root, job, permit, protocol, script, deadline = validate(job_path, job_sha, permit_path, permit_sha)
    # Controller hash is bound independently of the scientific source manifest.
    hashed(__file__, permit["runner_sha256"])
    from resource_probe import inspect
    measured = inspect(job["project_root"], permit["storage_scope"])
    if measured["identity"] != job["identity"] or measured["accounting_complete"] is not True:
        raise ValueError("actual instance/storage identity or accounting is unknown")
    charged = measured["workspace_bytes"] + permit["additional_bytes"] + permit["reserve_bytes"]
    if charged > permit["write_pause_bytes"] or charged > permit["hard_limit_bytes"]:
        raise ValueError("charged storage scope reaches write pause")
    capacity = read(ref(root, permit["capacity_evidence"]))
    if capacity["quota_kind"] == "bounded" and charged > capacity["quota_bytes"]:
        raise ValueError("charged storage scope and reserved additions exceed verified quota")
    if measured["free_disk_bytes"] < permit["reserve_bytes"] + permit["additional_bytes"]:
        raise ValueError("actual disk lacks additions and reserve")
    if not job["cpu_only"]:
        if not measured["gpu_available"] or measured["gpu_count"] != permit["gpu_count"]:
            raise ValueError("exclusive GPU allocation not currently available")
        observed = [{key: item[key] for key in ("uuid", "name", "memory_total_mib")} for item in measured["gpu_devices"]]
        if observed != permit["gpu_devices"]:
            raise ValueError("actual GPU identity differs from admitted device")
    if clock() >= deadline:
        raise ValueError("preparation exhausted absolute cutoff")
    fd = os.open(root / ".runner.lock", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    process = None
    code = 127
    timed_out = False
    try:
        # Keep this one-shot marker permanently. Releasing the live lock must
        # never authorize replay and overwriting the same execution's evidence.
        with (root / ".runner-started.json").open("x", encoding="utf-8") as marker:
            json.dump({"experiment_id": job["experiment_id"], "execution_sha256": job["execution_sha256"],
                       "job_sha256": job_sha, "started_at_utc": clock().isoformat()}, marker)
            marker.flush(); os.fsync(marker.fileno())
        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(root / "source/src"),
                       "RESEARCH_RUN_DIR": str(root), "RESEARCH_WORKSPACE_ROOT": job["project_root"]}
        if job["cpu_only"]:
            environment.update(CUDA_VISIBLE_DEVICES="-1", HIP_VISIBLE_DEVICES="-1", ROCR_VISIBLE_DEVICES="-1")
        else:
            environment["CUDA_VISIBLE_DEVICES"] = ",".join(item["uuid"] for item in permit["gpu_devices"])
        timeout = min(job["timeout_seconds"] - (time.monotonic() - began), (deadline - clock()).total_seconds())
        if timeout <= 0:
            raise ValueError("complete prepare/run budget exhausted")
        with (root / "process.log").open("wb") as output:
            process = subprocess.Popen([sys.executable, "-B", str(script), *protocol["launch"]["args"]],
                                       cwd=root / "source", env=environment, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            write(root / "runner-status.json", {"schema": "compute-runner-status-v1", "experiment_id": job["experiment_id"],
                                                "execution_sha256": job["execution_sha256"], "state": "running",
                                                "pid": process.pid, "supervisor_pid": os.getpid(),
                                                "checked_at_utc": clock().isoformat()})
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(process.pid, signal.SIGKILL); process.wait(); code = 124
            finally:
                # No descendants from this job should survive its terminal receipt.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        process_code = code
        counts_path = safe(root, protocol["launch"]["counts_file"])
        counts_error = None
        try:
            counts = read(counts_path)
            if not counts or any(isinstance(value, bool) or not isinstance(value, (int, float))
                                 or not math.isfinite(value) or value < 0 for value in counts.values()):
                raise ValueError("invalid actual counts")
            if protocol["purpose"] == "research":
                science = protocol["scientific"]
                if any(type(counts.get(key)) is not int or counts[key] < 0 for key in science["required_execution_counts"]):
                    raise ValueError("missing scientific work-unit counts")
                if counts["planned_units"] != science["expected_execution_counts"]["planned_units"] or counts["planned_units"] != counts["attempted_units"] + counts["skipped_units"] or counts["attempted_units"] != counts["completed_units"] + counts["failed_units"]:
                    raise ValueError("scientific denominator does not reconcile")
        except (OSError, ValueError, KeyError) as exc:
            counts = {"process_count": 1}
            counts_error = type(exc).__name__
            if protocol["purpose"] == "research":
                code = code or 65
        completion = {"schema": "research-completion-v1", "experiment_id": job["experiment_id"],
                      "protocol_sha256": job["protocol_sha256"], "execution_sha256": job["execution_sha256"],
                      "backend": job["backend"], "identity": job["identity"], "exit_code": code,
                      "process_exit_code": process_code, "execution_counts": counts, "counts_error": counts_error,
                      "timed_out": timed_out, "finished_at_utc": clock().isoformat(),
                      "whole_elapsed_seconds": time.monotonic() - began, "scientific_success": False}
        write(root / "completion.json", completion)
        write(root / "runner-status.json", {"schema": "compute-runner-status-v1", "experiment_id": job["experiment_id"],
                                            "execution_sha256": job["execution_sha256"],
                                            "state": "completed" if code == 0 else "failed", "exit_code": code,
                                            "checked_at_utc": clock().isoformat()})
        outputs = []
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.name not in {".runner.lock", "export-manifest.json"}:
                outputs.append({"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size,
                                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        write(root / "export-manifest.json", {"schema": "compute-export-v1", "experiment_id": job["experiment_id"],
                                             "execution_sha256": job["execution_sha256"], "files": outputs,
                                             "scientific_success": False, "durability_verified": False})
        return code
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL); process.wait()
        (root / ".runner.lock").unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True); parser.add_argument("--job-sha256", required=True)
    parser.add_argument("--permit", required=True); parser.add_argument("--permit-sha256", required=True)
    parser.add_argument("--detach", action="store_true")
    args = parser.parse_args()
    if args.detach:
        root, _, _, _, _, _ = validate(args.job, args.job_sha256, args.permit, args.permit_sha256)
        if sys.platform != "linux":
            raise ValueError("detached worker supports Linux only")
        with (root / "supervisor.log").open("ab") as output:
            process = subprocess.Popen([sys.executable, "-B", __file__, "--job", args.job,
                                        "--job-sha256", args.job_sha256, "--permit", args.permit,
                                        "--permit-sha256", args.permit_sha256], stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        print(json.dumps({"supervisor_pid": process.pid, "state": "start_pending", "scientific_success": False}))
        return 0
    return worker(args.job, args.job_sha256, args.permit, args.permit_sha256)


if __name__ == "__main__":
    raise SystemExit(main())
