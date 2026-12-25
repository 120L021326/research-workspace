"""Bounded compute integration checks: all workspaces and processes are synthetic."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

PROJECT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("project_compute", PROJECT / "scripts/compute.py")
compute = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compute)
PROBE_SPEC = importlib.util.spec_from_file_location("project_probe", PROJECT / "scripts/server/resource_probe.py")
resource_probe = importlib.util.module_from_spec(PROBE_SPEC)
PROBE_SPEC.loader.exec_module(resource_probe)
CHECKER_SPEC = importlib.util.spec_from_file_location("project_checker", PROJECT / "scripts/server/checker.py")
checker = importlib.util.module_from_spec(CHECKER_SPEC)
CHECKER_SPEC.loader.exec_module(checker)
RUNNER_SPEC = importlib.util.spec_from_file_location("project_runner", PROJECT / "scripts/server/runner.py")
runner = importlib.util.module_from_spec(RUNNER_SPEC)
RUNNER_SPEC.loader.exec_module(runner)


def artifact(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) if isinstance(value, dict) else value, encoding="utf-8")
    return compute.reference(root, path)


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path.resolve()
    (root / "scripts").mkdir()
    shutil.copyfile(PROJECT / "scripts/research_flow.py", root / "scripts/research_flow.py")
    artifact(root, "configs/compute/local-cpu.json", {"schema": "compute-profile-v1", "backend": "local",
                                                    "enabled": True, "gpu_count": 0})
    auth = artifact(root, "research/authorization.json", {
        "schema": "research-authorization-v1", "authorized": True,
        "allowed_backends": ["local"], "allowed_mechanisms": ["engineering-smoke"],
        "max_gpus_per_experiment": 1,
        "max_experiment_seconds": 600, "max_total_gpu_seconds": 1,
        "expires_at_utc": compute.stamp(datetime.now(timezone.utc) + timedelta(hours=1))})
    artifact(root, "research/workflow.json", {"schema": "research-workflow-v1", "lifecycle": "active",
                                             "authorization": auth, "max_concurrent": 1,
                                             "receipt_max_age_seconds": 3600,
                                             "storage_limits": {"hard_limit_bytes": 200_000_000_000,
                                                                "write_pause_bytes": 180 * 1024**3,
                                                                "reserve_bytes": 1_000_000_000}})
    return root


def plan(root, script, *, purpose="engineering_smoke", estimate=30):
    source = artifact(root, "scripts/task.py", script)
    protocol = artifact(root, "docs/task.json", {"schema": "compute-protocol-v1", "purpose": purpose,
                                                "launch": {"script": source["path"], "script_sha256": source["sha256"],
                                                           "args": [], "counts_file": "execution-counts.json"}})
    prior = artifact(root, "results/prior/REPORT.md", "Synthetic prior engineering check; no science claim.")
    result = {"protocol": protocol, "study": {"mechanism": "engineering-smoke", "question": "Does the bounded chain work?",
                                            "intervention": "guarded CPU process", "control": "declared script SHA",
                                            "data": "synthetic arithmetic", "model": "none",
                                            "evaluation": "exit, actual arithmetic counts and trace identity"},
            "history_review": [{**prior, "new_information": "Checks this isolated chain.",
                                "stop_branch": "Fix engineering if the chain fails."}],
            "outcome_branches": {"support": "Ready for bounded science preparation.", "refute": "Repair the chain.",
                                 "inconclusive": "Check operational evidence."},
            "duplicate": {"kind": "novel"},
            "budget": {"time": {"estimated_seconds": estimate, "reserve_fraction": .25},
                       "storage": {"workspace_bytes": 0, "additional_bytes": 10_000_000,
                                   "reserve_bytes": 1_000_000_000, "hard_limit_bytes": 200_000_000_000,
                                   "write_pause_bytes": 180 * 1024**3}}, "receipt": None}
    if purpose == "research":
        value = compute.load(compute.verify_reference(root, protocol))
        science = compute.load(PROJECT / "research/templates/scientific-protocol.json")["scientific"]
        helper = artifact(root, "src/helper.cpp", "// Synthetic frozen helper; never executed.\n")
        config = artifact(root, "src/settings.json", {"synthetic": True})
        source_manifest = artifact(root, "docs/source-manifest.json", {
            "schema": "research-source-manifest-v1", "files": [source, helper, config]})
        data = artifact(root, "data/synthetic.txt", "synthetic-data")
        data_manifest = artifact(root, "docs/data-manifest.json", {"schema": "research-data-manifest-v1", "unit": "fixture",
            "units": [{"id": str(i), "partition": "diagnostic", "statistical_unit": "fixture", "inputs": [data]} for i in range(3)]})
        environment = artifact(root, "docs/environment.json", {"runtime": "stdlib", "synthetic": True})
        science.update(study=result["study"], decision_branches=result["outcome_branches"], claim_scope="engineering_diagnostic",
                       frozen_evidence=[{"role": role, **ref} for role, ref in (
                           ("source_manifest", source_manifest), ("data_manifest", data_manifest), ("environment", environment), ("baseline", prior))])
        science["denominator"].update(unit="fixture", expected_count=3, statistical_unit="fixture")
        science["expected_execution_counts"] = {"planned_units": 3, "attempted_units": 3, "completed_units": 3,
                                                "failed_units": 0, "skipped_units": 0}
        science["primary_metric"].update(name="synthetic_error", unit="count")
        science["quality_gates"] = [{"metric": "synthetic_error", "unit": "count", "direction": "max", "threshold": 0,
                                     "comparison": "synthetic check", "source": "declared fixture"}]
        science["persistence"]["output_paths"] = ["execution-counts.json"]
        value["scientific"] = science
        result["protocol"] = artifact(root, "docs/task.json", value)
    return result


def capacity(root, profile, *, kind="verified_no_quota"):
    original = artifact(root, "runs/capacity-source.json", {"quota": kind})
    value = {"schema": "compute-capacity-v1", "backend": profile["backend"], "identity": profile["expected_identity"],
             "storage_scope": profile.get("storage_scope", profile["project_root"]), "quota_kind": kind,
             "recorded_at_utc": compute.stamp(), "source": "platform_api", "source_evidence": original}
    return artifact(root, "runs/capacity.json", value)


def control_bound(root, *, backend, identity, bound, source):
    evidence = artifact(root, "runs/deadline-source.json", {"source": source, "bound": bound})
    value = {"schema": "compute-deadline-v1", "backend": backend, "identity": identity,
             "deadline_utc": bound, "source": source, "recorded_at_utc": compute.stamp()}
    if source == "duration_derived":
        value.update(requested_before_utc=compute.stamp(compute.utc(bound) - timedelta(hours=24)),
                     requested_hours=48, confirmed_hours=24, source_evidence=evidence)
    elif source == "user_declared":
        value.update(declared_deadline=compute.utc(bound).astimezone(timezone(timedelta(hours=8))).isoformat(),
                     declared_timezone="Asia/Singapore", source_evidence=evidence)
    else:
        value["platform_evidence"] = evidence
    return artifact(root, "runs/deadline.json", value), evidence


def test_probe_scans_hidden_and_nested_files_and_receipt_matches(workspace):
    root = workspace
    artifact(root, ".hidden/nested.txt", "12345")
    baseline = compute.whole_tree_bytes(root)
    receipt, saved = compute.probe(root, "local-cpu", compute.stamp(datetime.now(timezone.utc) + timedelta(minutes=5)))
    assert receipt["workspace_bytes"] == baseline
    assert receipt["gpu_count"] == 0 and receipt["gpu_available"] is False
    assert compute.flow_module(root)._receipt(root, receipt) == receipt
    assert compute.load(compute.verify_reference(root, saved)) == receipt


def test_disabled_remote_does_not_attempt_network(workspace, monkeypatch):
    artifact(workspace, "configs/compute/5090.json", {"schema": "compute-profile-v1", "backend": "5090", "enabled": False})
    monkeypatch.setattr(compute, "run_command", lambda *a, **k: pytest.fail("network was attempted"))
    with pytest.raises(compute.ComputeError, match="unconfigured"):
        compute.probe(workspace, "5090")


def test_profile_cannot_store_credentials_or_claim_local_gpu(workspace):
    for extra in ({"password": "synthetic-secret"}, {"gpu_count": 1}):
        artifact(workspace, "configs/compute/local-cpu.json", {"schema": "compute-profile-v1", "backend": "local",
                                                              "enabled": True, "gpu_count": 0, **extra})
        with pytest.raises(compute.ComputeError):
            compute.profile(workspace, "local-cpu")


def test_discovery_sanitizes_experiment_credentials(monkeypatch):
    monkeypatch.setattr(compute, "run_command", lambda command, **kw:
                        json.dumps([{"container_id": "1", "lab_name": "synthetic", "status": "Running",
                                     "password": "DO-NOT-RETURN"}]) if command[-1] == "--json" else "catalog")
    result = compute.discover_haios()
    assert "DO-NOT-RETURN" not in json.dumps(result)
    assert result["created_workloads"] == 0
    summary = compute.discovery_summary(result)
    assert "nodes" not in summary and "images" not in summary
    assert not summary["resource_availability_guaranteed"]


def test_remote_presence_is_not_usable_gpu():
    device = {"uuid": "gpu-one", "memory_used_mib": 0, "utilization_percent": 0}
    assert resource_probe.available(device, [])
    assert not resource_probe.available(device, [{"gpu_uuid": "gpu-one", "pid": 1}])
    assert not resource_probe.available({**device, "memory_used_mib": 513}, [])
    assert not resource_probe.available({**device, "utilization_percent": None}, [])


def test_remote_profile_needs_platform_deadline_evidence(workspace):
    profile = {"schema": "compute-profile-v1", "backend": "5090", "enabled": True, "gpu_count": 1,
               "ssh_alias": "new-instance", "project_root": "/workspace/new-study", "python_bin": "/usr/bin/python3",
               "expected_identity": "synthetic-host:abc", "deadline_source": "platform",
               "deadline_utc": compute.stamp(datetime.now(timezone.utc) + timedelta(hours=1))}
    artifact(workspace, "configs/compute/5090.json", profile)
    with pytest.raises(compute.ComputeError, match="evidence reference"):
        compute.profile(workspace, "5090")
    platform = artifact(workspace, "runs/platform.json", {"deadline": profile["deadline_utc"]})
    profile["deadline_evidence"] = artifact(workspace, "runs/deadline.json", {
        "schema": "compute-deadline-v1", "backend": "5090", "identity": profile["expected_identity"],
        "deadline_utc": profile["deadline_utc"], "recorded_at_utc": compute.stamp(), "source": "platform_api",
        "platform_evidence": platform})
    profile["capacity_evidence"] = capacity(workspace, profile)
    artifact(workspace, "configs/compute/5090.json", profile)
    assert compute.profile(workspace, "5090")["deadline_evidence"] == profile["deadline_evidence"]
    artifact(workspace, "runs/platform.json", {"deadline": "changed"})
    with pytest.raises(compute.ComputeError, match="frozen evidence"):
        compute.profile(workspace, "5090")


@pytest.mark.parametrize("source", ["user_declared", "duration_derived"])
def test_recorded_control_bound_rejects_incorrect_conversion_or_duration(workspace, source):
    bound = compute.stamp(datetime.now(timezone.utc) + timedelta(hours=1))
    ref, _ = control_bound(workspace, backend="5090", identity="synthetic", bound=bound, source=source)
    value = compute.load(compute.verify_reference(workspace, ref))
    if source == "user_declared":
        value["declared_deadline"] = compute.stamp(compute.utc(bound) + timedelta(hours=8))
    else:
        value["confirmed_hours"] = 48
    with pytest.raises(compute.ComputeError, match="conversion|calculation"):
        compute.deadline_source_evidence(value, backend="5090", identity="synthetic", bound=bound)


def test_protocol_rejects_changed_launch_script(workspace):
    value = plan(workspace, "print('original')")
    artifact(workspace, "scripts/task.py", "print('changed')")
    with pytest.raises(compute.ComputeError, match="frozen protocol"):
        compute.launch_protocol(workspace, value)


def test_local_real_process_records_actual_counts_and_trace(workspace):
    script = "import os,json\nfrom pathlib import Path\nassert os.environ['CUDA_VISIBLE_DEVICES']=='-1'\n" \
             "values=[i*i for i in range(3)]\nPath(os.environ['RESEARCH_RUN_DIR']).joinpath('execution-counts.json').write_text(json.dumps({'calculations':len(values)}))\n"
    flow = compute.flow_module(workspace)
    flow.register(workspace, "smoke", plan(workspace, script))
    result = compute.run_local(workspace, "smoke")
    assert result["state"] == "completed" and result["scientific_success"] is False
    record = compute.flow_module(workspace)._record(workspace, "smoke")
    completion = compute.load(compute.verify_reference(workspace, record["completion"]))
    assert completion["execution_counts"] == {"calculations": 3}
    assert completion["execution_sha256"] == record["execution"]["sha256"]
    assert record["state"] != "verified"
    checked = checker.check(workspace / result["run_path"], "smoke", record["execution"]["sha256"])
    assert checked["completion_recorded"] and checked["scientific_success"] is False
    with pytest.raises(compute.ComputeError, match="new planned"):
        compute.run_local(workspace, "smoke")


def set_execution_policy(root, policy):
    workflow = compute.load(root / "research/workflow.json")
    workflow["scientific_execution"] = policy
    artifact(root, "research/workflow.json", workflow)


@pytest.mark.parametrize("purpose", ["research", "disguised_research"])
def test_server_only_rejects_local_science_before_probe_or_record_mutation(workspace, monkeypatch, purpose):
    set_execution_policy(workspace, "server_only")
    value = plan(workspace, "raise RuntimeError('scientific driver must never launch')", purpose="research")
    if purpose == "disguised_research":
        protocol = compute.load(compute.verify_reference(workspace, value["protocol"]))
        protocol["purpose"] = "engineering_smoke"
        value["protocol"] = artifact(workspace, "docs/task.json", protocol)
    flow = compute.flow_module(workspace)
    record = flow.register(workspace, "blocked-science", value)
    record_path = workspace / "research/experiments/blocked-science.json"
    before = record_path.read_bytes()
    monkeypatch.setattr(compute, "probe", lambda *a, **kw: pytest.fail("probe was attempted"))
    monkeypatch.setattr(compute.subprocess, "Popen", lambda *a, **kw: pytest.fail("process was attempted"))
    with pytest.raises(compute.ComputeError, match="server_only"):
        compute.run_local(workspace, record["id"])
    assert record_path.read_bytes() == before
    assert not (workspace / "runs").exists()


def test_server_only_preserves_local_engineering_smoke(workspace):
    set_execution_policy(workspace, "server_only")
    workflow = compute.load(workspace / "research/workflow.json")
    workflow["server_storage_configured"] = False
    artifact(workspace, "research/workflow.json", workflow)
    value = plan(workspace, "import os,json\nfrom pathlib import Path\n"
                 "Path(os.environ['RESEARCH_RUN_DIR']).joinpath('execution-counts.json').write_text(json.dumps({'checks':1}))\n")
    compute.flow_module(workspace).register(workspace, "engineering-smoke", value)
    result = compute.run_local(workspace, "engineering-smoke")
    assert result["state"] == "completed" and result["scientific_success"] is False


def test_research_cannot_infer_sample_counts(workspace):
    flow = compute.flow_module(workspace)
    flow.register(workspace, "missing-counts", plan(workspace, "print('no counts')", purpose="research"))
    result = compute.run_local(workspace, "missing-counts")
    assert result["state"] == "failed" and result["exit_code"] == 65
    record = compute.flow_module(workspace)._record(workspace, "missing-counts")
    completion = compute.load(compute.verify_reference(workspace, record["completion"]))
    assert completion["process_exit_code"] == 0
    assert completion["counts_error"] and "sample" in completion["counts_error"]


def test_timeout_records_failed_without_claiming_science(workspace):
    flow = compute.flow_module(workspace)
    flow.register(workspace, "timeout", plan(workspace, "import time\ntime.sleep(20)\n", estimate=1))
    result = compute.run_local(workspace, "timeout")
    assert result["state"] == "failed" and result["exit_code"] == 124
    assert compute.flow_module(workspace).check(workspace)["ok"]


def test_checker_rejects_old_completion(workspace):
    directory = workspace / "runs/check"
    execution = artifact(workspace, "runs/check/execution.json", {"experiment_id": "new", "backend": "local",
                                                               "identity": "cpu", "protocol_sha256": "a" * 64})
    artifact(workspace, "runs/check/completion.json", {"experiment_id": "old", "backend": "local", "identity": "cpu",
                                                     "protocol_sha256": "a" * 64, "execution_sha256": execution["sha256"],
                                                     "exit_code": 0, "execution_counts": {"process_count": 1}})
    with pytest.raises(ValueError, match="completion identity"):
        checker.check(directory, "new", execution["sha256"])


def test_inspection_bootstraps_without_identity_deadline_or_admission(workspace, monkeypatch):
    value = {"schema": "compute-profile-v1", "backend": "5090", "enabled": False, "gpu_count": 1,
             "ssh_alias": "synthetic-instance", "project_root": "/workspace/new-project", "storage_scope": "/workspace",
             "python_bin": "/usr/bin/python3"}
    artifact(workspace, "configs/compute/5090.json", value)
    observed = {"schema": "compute-inspection-v1", "identity": "synthetic-host:abc", "checked_at_utc": compute.stamp(),
                "project_root": value["project_root"], "storage_scope": value["storage_scope"], "project_exists": False,
                "accounting_complete": False, "gpu_count": 1, "gpu_devices": [
                    {"uuid": "synthetic-gpu", "name": "synthetic GPU", "memory_total_mib": 32}]}
    monkeypatch.setattr(compute, "ssh_measure", lambda value, **kw: dict(observed))
    measured = compute.inspect_backend(workspace, "5090")
    assert measured["admission_eligible"] is False and measured["platform_deadline"] == "unknown"
    inspected = artifact(workspace, "runs/inspection.json", measured)
    result = compute.bind_profile(workspace, "5090", inspected)
    saved = compute.load(workspace / "configs/compute/5090.json")
    assert result["identity_bound"] and saved["enabled"] is False and saved["inspection_only"] is True
    assert saved["expected_gpu_devices"][0]["uuid"] == "synthetic-gpu" and "deadline_utc" not in saved
    with pytest.raises(compute.ComputeError, match="disabled"):
        compute.probe(workspace, "5090")


def test_storage_missing_project_and_bounded_partial_are_not_quota(workspace):
    artifact(workspace, "legacy/data.txt", "12345")
    inventory = resource_probe.storage_inventory(workspace, workspace / "new-project")
    assert not inventory["project_exists"] and inventory["project_bytes"] == 0
    assert not inventory["quota_verified"] and inventory["storage_scope_bytes"] > 0
    partial = resource_probe.storage_inventory(workspace, workspace / "new-project", max_seconds=0)
    assert partial["accounting_partial"] and not partial["accounting_complete"] and not partial["quota_verified"]


def test_storage_inventory_counts_account_siblings_and_both_byte_measures(workspace):
    artifact(workspace, "sibling-project/cache.bin", "sibling payload")
    artifact(workspace, "current-project/result.txt", "current result")
    inventory = resource_probe.storage_inventory(workspace, workspace / "current-project")
    assert inventory["storage_scope_apparent_bytes"] > inventory["project_bytes"]
    assert inventory["storage_scope_bytes"] == max(inventory["storage_scope_apparent_bytes"],
                                                   inventory["storage_scope_allocated_bytes"])
    assert {row["name"] for row in inventory["top_level_bytes"]} >= {"sibling-project", "current-project"}


def test_project_measurement_counts_hardlinked_file_once_with_compatible_account_units(workspace):
    project = workspace / "project-with-hardlinks"
    project.mkdir()
    target = project / "payload.bin"
    target.write_bytes(b"x" * 1000)
    os.link(target, project / "second-name.bin")
    measured = resource_probe.storage_inventory(workspace, project)
    assert measured["accounting_complete"]
    assert measured["project_apparent_bytes"] == project.lstat().st_size + target.lstat().st_size
    assert measured["project_bytes"] == max(measured["project_apparent_bytes"], measured["project_allocated_bytes"])
    assert measured["storage_scope_bytes"] >= measured["project_bytes"]


def test_storage_inventory_counts_venv_link_inodes_without_following_external_targets(workspace, tmp_path_factory):
    external = tmp_path_factory.mktemp("external-storage")
    large = external / "huge-model.bin"
    with large.open("wb") as stream:
        stream.truncate(5_000_000)  # Sparse synthetic file; no scientific asset.
    link_dir = workspace / "project/.venv/bin"
    link_dir.mkdir(parents=True)
    try:
        (link_dir / "python").symlink_to(large)
        (workspace / "project/external-cache").symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links unavailable on this Windows test host")
    measured = resource_probe.storage_inventory(workspace, workspace / "project")
    assert measured["accounting_complete"]
    assert measured["storage_scope_apparent_bytes"] < 1_000_000
    assert measured["storage_scope_allocated_bytes"] < 1_000_000
    assert "huge-model.bin" not in json.dumps(measured["top_level_bytes"])


def test_mount_inventory_identifies_account_and_does_not_export_uri_credentials(monkeypatch):
    scope = str(Path("/workspace").resolve())
    child = scope.rstrip("/") + "/nested"
    class Result:
        stdout = json.dumps({"filesystems": [{"target": scope, "source": "storage:/accounts/test",
                                               "children": [{"target": child, "source": "secret@host:/path"}]}]})
    monkeypatch.setattr(resource_probe.subprocess, "run", lambda *a, **kw: Result())
    measured = resource_probe.storage_mount_inventory("/workspace")
    assert measured["scope_is_mount_root"] and measured["scope_mount_source"] == "storage:/accounts/test"
    assert measured["nested_mounts"] == [{"target": child, "source": "withheld"}]


@pytest.mark.parametrize("source", ["platform_api", "user_declared", "duration_derived"])
def test_remote_probe_clamps_instance_contract_and_keeps_platform_meaning(workspace, monkeypatch, source):
    workflow = compute.load(workspace / "research/workflow.json")
    authorization = compute.load(compute.verify_reference(workspace, workflow["authorization"]))
    platform_deadline = compute.stamp(datetime.now(timezone.utc) + timedelta(hours=2))
    value = {"schema": "compute-profile-v1", "backend": "5090", "enabled": True, "gpu_count": 1,
             "ssh_alias": "synthetic-instance", "project_root": "/workspace/new-project", "python_bin": "/usr/bin/python3",
             "expected_identity": "synthetic-host:abc", "deadline_source": source, "deadline_utc": platform_deadline}
    value["deadline_evidence"], _ = control_bound(workspace, backend="5090", identity=value["expected_identity"],
                                                 bound=platform_deadline, source=source)
    value["capacity_evidence"] = capacity(workspace, value)
    artifact(workspace, "configs/compute/5090.json", value)
    monkeypatch.setattr(compute, "ssh_probe", lambda value: {"identity": value["expected_identity"],
        "schema": "compute-inspection-v1", "project_root": value["project_root"], "workspace_bytes": 32,
        "storage_scope_bytes": 32, "project_bytes": 32, "storage_scope": value["project_root"],
        "accounting_complete": True, "gpu_count": 1, "gpu_available": True, "quota_verified": True})
    receipt, _ = compute.probe(workspace, "5090")
    measured = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    assert compute.utc(receipt["deadline_utc"]) == compute.utc(authorization["expires_at_utc"])
    assert receipt["instance_bound_utc"] == measured["instance_bound_utc"] == platform_deadline
    expected_platform = platform_deadline if source == "platform_api" else None
    assert receipt["platform_deadline_utc"] == measured["platform_deadline_utc"] == expected_platform
    assert receipt["deadline_evidence"] == measured["deadline_evidence"]
    value["capacity_evidence"] = capacity(workspace, value, kind="unknown")
    artifact(workspace, "configs/compute/5090.json", value)
    with pytest.raises(compute.ComputeError, match="inspection only"):
        compute.profile(workspace, "5090")


def haios_separate_scope_fixture(workspace, monkeypatch, *, free_disk=500_000_000_000):
    workflow = compute.load(workspace / "research/workflow.json")
    auth = compute.load(compute.verify_reference(workspace, workflow["authorization"]))
    auth.update(allowed_backends=["haios"], max_total_gpu_seconds=5000)
    workflow.update(authorization=artifact(workspace, "research/authorization.json", auth),
                    server_storage_configured=True,
                    storage_limits={"hard_limit_bytes": 70_000_000_000,
                                    "write_pause_bytes": 65_000_000_000, "reserve_bytes": 1_000_000_000},
                    storage_lifecycle={"schema": "server-storage-lifecycle-v1", "backend": "haios",
                        "scope_kind": "account_workspace", "storage_scope": "/workspace", "account_id": "synthetic-account",
                        "account_mount_source": "storage:/accounts/synthetic-account", "release_limit_bytes": 250_000_000_000,
                        "observation_max_age_seconds": 300,
                        "source_evidence": artifact(workspace, "runs/policy-source.txt", "Synthetic user release-only threshold.")})
    artifact(workspace, "research/workflow.json", workflow)
    deadline = compute.stamp(datetime.now(timezone.utc) + timedelta(hours=2))
    value = {"schema": "compute-profile-v1", "backend": "haios", "enabled": True, "gpu_count": 1,
             "ssh_alias": "synthetic-instance", "project_root": "/workspace/new-project", "storage_scope": "/workspace",
             "python_bin": "/usr/bin/python3", "expected_identity": "synthetic-host:abc", "deadline_source": "platform_api",
             "deadline_utc": deadline, "workload_id": "synthetic-id", "workload_name": "synthetic-workload"}
    raw = artifact(workspace, "runs/platform.json", {"deadline": deadline})
    value["deadline_evidence"] = artifact(workspace, "runs/deadline.json", {"schema": "compute-deadline-v1",
        "backend": "haios", "identity": value["expected_identity"], "deadline_utc": deadline,
        "source": "platform_api", "recorded_at_utc": compute.stamp(), "platform_evidence": raw})
    value["capacity_evidence"] = capacity(workspace, value)
    artifact(workspace, "configs/compute/haios.json", value)
    measured = {"schema": "compute-inspection-v1", "identity": value["expected_identity"], "project_root": value["project_root"],
                "project_bytes": 1_000_000_000, "workspace_bytes": 220_000_000_000, "storage_scope_bytes": 220_000_000_000,
                "storage_scope": "/workspace", "accounting_complete": True,
                "scope_mount_source": "storage:/accounts/synthetic-account", "scope_is_mount_root": True,
                "mount_inventory_complete": True, "nested_mounts": [], "free_disk_bytes": free_disk,
                "gpu_count": 1, "gpu_available": True, "quota_verified": True}
    monkeypatch.setattr(compute, "ssh_probe", lambda profile: dict(measured))
    return compute.probe(workspace, "haios")[0]


@pytest.mark.parametrize("boundary", ["valid", "project_budget", "physical_space"])
def test_generic_probe_receipt_separates_large_account_from_project_runtime_budget(workspace, monkeypatch, boundary):
    receipt = haios_separate_scope_fixture(workspace, monkeypatch,
        free_disk=20_000_000_000 if boundary == "physical_space" else 500_000_000_000)
    evidence = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    assert receipt["workspace_bytes"] == evidence["project_bytes"] == 1_000_000_000
    assert evidence["mount_bytes"] == 220_000_000_000
    declaration = plan(workspace, "pass")
    declaration["receipt"] = receipt
    declaration["budget"]["storage"].update(workspace_bytes=1_000_000_000,
        additional_bytes=69_000_000_000 if boundary == "project_budget" else 20_000_000_000,
        hard_limit_bytes=70_000_000_000, write_pause_bytes=65_000_000_000)
    flow = compute.flow_module(workspace)
    record = flow.register(workspace, "separate-account-project", declaration)
    result = flow.preflight(workspace, record["id"])
    if boundary == "valid":
        assert result["ok"], result
        assert result["checks"]["projected_workspace_bytes"] == 22_000_000_000
        assert result["checks"]["account_workspace_bytes"] == 220_000_000_000
    else:
        assert not result["ok"]
        assert ("pause/hard limit" if boundary == "project_budget" else "physical free disk") in result["errors"][0]


def test_generic_probe_project_size_cannot_be_relabelled_without_raw_measurement(workspace, monkeypatch):
    receipt = haios_separate_scope_fixture(workspace, monkeypatch)
    evidence = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    receipt["workspace_bytes"] = evidence["workspace_bytes"] = evidence["project_bytes"] = 2_000_000_000
    receipt["evidence"] = artifact(workspace, receipt["evidence"]["path"], evidence)
    flow = compute.flow_module(workspace)
    with pytest.raises(flow.FlowError, match="raw complete project_bytes"):
        flow._receipt(workspace, receipt)


@pytest.mark.parametrize("quota,allowed", [(230_000_000_000, False), (250_000_000_000, True)])
def test_generic_separate_scope_capacity_quota_still_charges_whole_account(workspace, monkeypatch, quota, allowed):
    receipt = haios_separate_scope_fixture(workspace, monkeypatch)
    evidence = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    cap = compute.load(compute.verify_reference(workspace, evidence["capacity_evidence"]))
    cap.update(quota_kind="bounded", quota_bytes=quota)
    cap_ref = artifact(workspace, evidence["capacity_evidence"]["path"], cap)
    receipt["capacity_evidence"] = evidence["capacity_evidence"] = cap_ref
    receipt["evidence"] = artifact(workspace, receipt["evidence"]["path"], evidence)
    declaration = plan(workspace, "pass")
    declaration["receipt"] = receipt
    declaration["budget"]["storage"].update(workspace_bytes=1_000_000_000, additional_bytes=20_000_000_000,
        hard_limit_bytes=70_000_000_000, write_pause_bytes=65_000_000_000)
    record = compute.flow_module(workspace).register(workspace, "account-quota", declaration)
    spec = importlib.util.spec_from_file_location("scope_research", PROJECT / "scripts/research.py")
    research = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(research)
    result = research.preflight(workspace, record["id"])
    assert result["ok"] is allowed, result
    if not allowed:
        assert any("independently verified quota" in error for error in result["errors"])


def test_source_copy_rechecks_frozen_cpp_bytes_after_validation(workspace, monkeypatch):
    value = compute.load(compute.verify_reference(workspace, plan(workspace, "print('never run')", purpose="research")["protocol"]))
    original = compute.verify_reference
    calls = 0
    def mutate_after_verified(root, reference):
        nonlocal calls
        path = original(root, reference)
        if reference.get("path") == "src/helper.cpp":
            calls += 1
            if calls == 2:
                path.write_text("// changed between verification and copy", encoding="utf-8")
        return path
    monkeypatch.setattr(compute, "verify_reference", mutate_after_verified)
    with pytest.raises(compute.ComputeError, match="copy bytes"):
        compute.snapshot_source(workspace, workspace / "runs/source", value)
    assert calls == 2


def test_scientific_expected_counts_gate_and_actual_failures_retained(workspace):
    value = compute.load(compute.verify_reference(workspace, plan(workspace, "pass", purpose="research")["protocol"]))
    compute.validate_scientific_protocol(workspace, value)
    counts = {"planned_units": 3, "attempted_units": 2, "completed_units": 1, "failed_units": 1, "skipped_units": 1}
    artifact(workspace, "runs/counts/execution-counts.json", counts)
    assert compute.execution_counts(workspace / "runs/counts", value, True) == counts
    value["scientific"]["expected_execution_counts"]["failed_units"] = None
    with pytest.raises(compute.ComputeError, match="nonnegative integer"):
        compute.validate_scientific_protocol(workspace, value)
    value["scientific"]["expected_execution_counts"]["failed_units"] = 1
    with pytest.raises(compute.ComputeError, match="reconcile"):
        compute.validate_scientific_protocol(workspace, value)


def test_backslash_source_manifest_snapshot_and_local_run_use_one_path_identity(workspace):
    script = "import os,json\nfrom pathlib import Path\nPath(os.environ['RESEARCH_RUN_DIR']).joinpath('execution-counts.json').write_text(json.dumps({'planned_units':3,'attempted_units':3,'completed_units':3,'failed_units':0,'skipped_units':0}))\n"
    record = plan(workspace, script, purpose="research")
    protocol = compute.load(compute.verify_reference(workspace, record["protocol"]))
    source_ref = next(item for item in protocol["scientific"]["frozen_evidence"] if item["role"] == "source_manifest")
    manifest = compute.load(compute.verify_reference(workspace, source_ref))
    next(item for item in manifest["files"] if item["path"] == "src/helper.cpp")["path"] = "src\\helper.cpp"
    updated = artifact(workspace, source_ref["path"], manifest)
    source_ref.update(updated)
    record["protocol"] = artifact(workspace, record["protocol"]["path"], protocol)
    destination = workspace / "runs/path-snapshot"
    compute.snapshot_source(workspace, destination, protocol)
    copied = compute.load(destination / "source_manifest.json")
    assert "src/helper.cpp" in {item["path"] for item in copied["files"]}
    assert (destination / "src/helper.cpp").read_bytes() == (workspace / "src/helper.cpp").read_bytes()
    flow = compute.flow_module(workspace)
    flow.register(workspace, "path-smoke", record)
    result = compute.run_local(workspace, "path-smoke")
    assert result["state"] == "completed" and not result["scientific_success"]
    assert compute.flow_module(workspace)._record(workspace, "path-smoke")["state"] == "completed"


def remote_job(root, *, purpose="engineering_smoke", deadline_source="platform_api"):
    run = root / "remote-project/run"
    run.mkdir(parents=True)
    src = artifact(run, "source/task.py", "print('synthetic, never launched')")
    files = [{"path": "task.py", "bytes": (run / src["path"]).stat().st_size, "sha256": src["sha256"]}]
    source_sha = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    manifest = artifact(run, "source/source_manifest.json", {"schema": "compute-source-v1", "files": files, "source_sha256": source_sha})
    launch = {"script": "task.py", "script_sha256": src["sha256"], "args": [], "counts_file": "execution-counts.json"}
    protocol = artifact(run, "protocol.json", {"schema": "compute-protocol-v1", "purpose": purpose, "launch": launch})
    bound = {"experiment_id": "synthetic", "backend": "5090", "identity": "synthetic-host:abc", "project_root": str(run.parent),
             "run_path": str(run), "protocol_sha256": protocol["sha256"], "source_sha256": source_sha}
    execution = artifact(run, "execution.json", {"schema": "research-execution-v1", **bound})
    bound["execution_sha256"] = execution["sha256"]
    cutoff = compute.stamp(datetime.now(timezone.utc) + timedelta(hours=1))
    auth = artifact(run, "authorization.json", {"authorized": True, "allowed_backends": ["5090"], "expires_at_utc": cutoff})
    registry = artifact(run, "registry.json", {"id": "synthetic", "revision": 4, "state": "running", "execution": execution,
                                              "study": {"mechanism": "engineering-smoke"}})
    platform, platform_source = control_bound(run, backend="5090", identity=bound["identity"],
                                               bound=cutoff, source=deadline_source)
    cap_source = artifact(run, "capacity-source.json", {"quota": "confirmed none"})
    cap = artifact(run, "capacity.json", {"schema": "compute-capacity-v1", "backend": "5090", "identity": bound["identity"],
                                           "storage_scope": str(run.parent), "quota_kind": "verified_no_quota", "source_evidence": cap_source,
                                           "source": "platform_api", "recorded_at_utc": compute.stamp()})
    job_ref = artifact(run, "job.json", {"schema": "compute-remote-job-v1", **bound, "execution": execution, "protocol": protocol,
        "source_manifest": manifest, "launch": launch, "cpu_only": True, "timeout_seconds": 120})
    permit_ref = artifact(run, "permit.json", {"schema": "compute-launch-permit-v1", **bound, "state": "running", "authorized": True,
        "job_sha256": job_ref["sha256"], "platform_deadline_utc": cutoff, "contract_expiry_utc": cutoff, "effective_deadline_utc": cutoff,
        "expires_at_utc": compute.stamp(datetime.now(timezone.utc) + timedelta(seconds=30)), "authorization": auth,
        "registry": registry, "registry_revision": 4, "platform_deadline_evidence": platform, "platform_source_evidence": platform_source,
        "capacity_evidence": cap, "capacity_source_evidence": cap_source, "storage_scope": str(run.parent), "max_runtime_seconds": 120,
        "reserve_bytes": 10, "additional_bytes": 10, "hard_limit_bytes": 10000, "write_pause_bytes": 9000, "gpu_count": 1})
    if deadline_source != "platform_api":
        permit = compute.load(run / "permit.json")
        permit.update(instance_bound_utc=cutoff, platform_deadline_utc=None,
                      deadline_evidence=permit.pop("platform_deadline_evidence"),
                      source_evidence=permit.pop("platform_source_evidence"))
        permit_ref = artifact(run, "permit.json", permit)
    return run, job_ref, permit_ref, cutoff


@pytest.mark.parametrize("source", ["platform_api", "user_declared", "duration_derived"])
def test_remote_runner_start_ttl_is_distinct_and_replay_rejected(workspace, source):
    run, job, permit, cutoff = remote_job(workspace, deadline_source=source)
    checked = runner.validate(run / "job.json", job["sha256"], run / "permit.json", permit["sha256"])
    assert checked[-1] == compute.utc(cutoff)
    artifact(run, ".runner-started.json", {"execution_sha256": "synthetic-start"})
    with pytest.raises(ValueError, match="only once"):
        runner.validate(run / "job.json", job["sha256"], run / "permit.json", permit["sha256"])


def test_remote_runner_explicitly_rejects_research_without_remote_inputs(workspace):
    run, job, permit, _ = remote_job(workspace, purpose="research")
    with pytest.raises(ValueError, match="remote research launch is unsupported"):
        runner.validate(run / "job.json", job["sha256"], run / "permit.json", permit["sha256"])


def archive_resource_reference(root, ref):
    """Retain a single old identity without putting it back on an active path."""
    import zipfile
    raw = (root / ref["path"]).read_bytes()
    member = "objects/" + ref["sha256"]
    folder = root / "research/history"
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / "evidence.zip", "x") as package:
        package.writestr(member, raw)
    artifact(root, "research/history/relocations.json", {
        "schema": "evidence-relocations-v1", "approved_library_roots": [],
        "entries": [{**ref, "bytes": len(raw), "archive": "research/history/evidence.zip", "member": member}]})


def resource_research_module():
    spec = importlib.util.spec_from_file_location("resource_context_research", PROJECT / "scripts/research.py")
    research = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(research)
    return research


@pytest.mark.parametrize("role", ["capacity", "capacity_source", "deadline", "deadline_platform", "measurement"])
def test_active_admission_cannot_mix_archived_resource_sha_with_current_changed_bytes(workspace, monkeypatch, role):
    receipt = haios_separate_scope_fixture(workspace, monkeypatch)
    probe = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    if role == "capacity":
        ref = probe["capacity_evidence"]
    elif role == "capacity_source":
        ref = compute.load(compute.verify_reference(workspace, probe["capacity_evidence"]))["source_evidence"]
    elif role == "deadline":
        ref = probe["deadline_evidence"]
    elif role == "deadline_platform":
        ref = compute.load(compute.verify_reference(workspace, probe["deadline_evidence"]))["platform_evidence"]
    else:
        ref = probe["measurement_evidence"]
    declaration = plan(workspace, "raise RuntimeError('no execution allowed')")
    declaration["receipt"] = receipt
    declaration["budget"]["storage"].update(workspace_bytes=1_000_000_000,
        additional_bytes=20_000_000_000, hard_limit_bytes=70_000_000_000, write_pause_bytes=65_000_000_000)
    flow = compute.flow_module(workspace)
    record = flow.register(workspace, "resource-context", declaration)
    record_path = workspace / f"research/experiments/{record['id']}.json"
    before = record_path.read_bytes()
    archive_resource_reference(workspace, ref)
    changed = compute.load(workspace / ref["path"])
    changed["post_archive_modification"] = True
    artifact(workspace, ref["path"], changed)
    research = resource_research_module()
    result = research.preflight(workspace, record["id"])
    assert not result["ok"] and any("archive fallback forbidden" in error for error in result["errors"]), result
    with pytest.raises((research.EvidenceError, flow.FlowError), match="archive fallback forbidden"):
        research.transition(workspace, record["id"], "admitted", record["revision"])
    assert record_path.read_bytes() == before


def test_historical_capacity_reads_original_archived_quota_instead_of_changed_current_declaration(workspace, monkeypatch):
    receipt = haios_separate_scope_fixture(workspace, monkeypatch)
    probe = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    capacity_ref = probe["capacity_evidence"]
    value = compute.load(compute.verify_reference(workspace, capacity_ref))
    value.update(quota_kind="bounded", quota_bytes=230_000_000_000)
    capacity_ref = artifact(workspace, capacity_ref["path"], value)
    receipt["capacity_evidence"] = probe["capacity_evidence"] = capacity_ref
    receipt["evidence"] = artifact(workspace, receipt["evidence"]["path"], probe)
    archive_resource_reference(workspace, capacity_ref)
    value["quota_bytes"] = 300_000_000_000
    artifact(workspace, capacity_ref["path"], value)
    research = resource_research_module()
    # Recorded account 220GB + planned project additions/reserve 21GB exceed original 230GB.
    with pytest.raises(research.EvidenceError, match="independently verified quota"):
        research._capacity_sources(workspace, receipt, {}, required=True,
                                   projected_bytes=22_000_000_000, context="historical")


def test_historical_deadline_reads_original_archived_bytes_with_retired_current_file(workspace, monkeypatch):
    receipt = haios_separate_scope_fixture(workspace, monkeypatch)
    probe = compute.load(compute.verify_reference(workspace, receipt["evidence"]))
    ref = probe["deadline_evidence"]
    archive_resource_reference(workspace, ref)
    (workspace / ref["path"]).unlink()
    research = resource_research_module()
    research._deadline_sources(workspace, receipt, {}, required=True, context="historical")
    with pytest.raises(research.EvidenceError, match="archive fallback forbidden"):
        research._deadline_sources(workspace, receipt, {}, required=True, context="active")
