"""Research governance invariants, isolated from real experiments and resources."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import threading

import pytest


PROJECT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("research_flow", PROJECT / "scripts/research_flow.py")
flow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(flow)
NOW = datetime(2026, 10, 1, 1, 0, tzinfo=timezone.utc)


def utc(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def artifact(root: Path, relative: str, content: str | dict) -> dict:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(content, ensure_ascii=False, sort_keys=True) if isinstance(content, dict) else content
    path.write_text(text, encoding="utf8")
    return {"path": relative, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def save_receipt(root: Path, receipt: dict, suffix: str = "main") -> dict:
    value = {key: entry for key, entry in receipt.items() if key != "evidence"}
    receipt["evidence"] = artifact(root, f"resource-{suffix}.json", value)
    return receipt


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    original_now = flow._now
    monkeypatch.setattr(flow, "_now", lambda now=None: NOW if now is None else original_now(now))
    auth = artifact(tmp_path, "research/authorization.json", {
        "schema": "research-authorization-v1", "authorized": True,
        "allowed_backends": ["haios", "5090", "local"], "allowed_mechanisms": ["*"],
        "max_experiment_seconds": 3600, "max_total_gpu_seconds": 7200,
        "max_gpus_per_experiment": 1,
        "expires_at_utc": utc(NOW + timedelta(days=1)),
    })
    artifact(tmp_path, "research/workflow.json", {
        "schema": "research-workflow-v1", "lifecycle": "active",
        "max_concurrent": 1, "receipt_max_age_seconds": 3600, "authorization": auth,
        "storage_limits": {"hard_limit_bytes": 200_000_000_000,
                           "write_pause_bytes": 180 * 1024 ** 3, "reserve_bytes": 1_000_000_000},
    })
    history = artifact(tmp_path, "results/prior/REPORT.md", "# Prior result\nMatched control failed.\n")
    receipt = save_receipt(tmp_path, {
        "source": "live_probe", "backend": "5090", "verified": True,
        "workspace_scope": "whole_project_root", "project_root": "/workspace/test-research",
        "verified_at_utc": utc(NOW), "deadline_utc": utc(NOW + timedelta(hours=1)),
        "identity": "isolated-test-server", "workspace_bytes": 10_000_000_000,
        "gpu_available": True, "gpu_count": 1,
    })
    plan = {
        "protocol": artifact(tmp_path, "docs/new-study.md", "# Frozen protocol\nCompare A with B.\n"),
        "study": {
            "mechanism": "decode-memory-traffic", "question": "Does blocked access reduce bytes?",
            "intervention": "blocked cache access", "control": "matched unblocked access",
            "data": "frozen question manifest SHA abc", "model": "frozen model SHA def",
            "evaluation": "matched end-to-end TPOT and bytes at fixed fidelity",
        },
        "history_review": [{**history, "new_information": "Tests a different memory access mechanism.",
                            "stop_branch": "Stop this mechanism if bytes and TPOT fail."}],
        "outcome_branches": {"support": "Validate on held-out workload.",
                             "refute": "Stop blocked access.", "inconclusive": "Inspect measurement uncertainty."},
        "duplicate": {"kind": "novel", "rationale": "New causal memory access comparison."},
        "budget": {"time": {"estimated_seconds": 600, "reserve_fraction": 0.25},
                   "storage": {"workspace_bytes": 10_000_000_000, "additional_bytes": 1_000_000_000,
                               "reserve_bytes": 1_000_000_000, "hard_limit_bytes": 200_000_000_000,
                               "write_pause_bytes": 180 * 1024 ** 3}},
        "receipt": receipt,
    }
    return tmp_path, plan


def configure(root: Path, **updates):
    path = root / "research/workflow.json"
    value = json.loads(path.read_text(encoding="utf8"))
    value.update(updates)
    path.write_text(json.dumps(value), encoding="utf8")


def lifecycle_policy(root):
    return {"schema": "server-storage-lifecycle-v1", "backend": "haios",
            "scope_kind": "account_workspace", "storage_scope": "/workspace", "account_id": "synthetic-account",
            "account_mount_source": "storage:/accounts/synthetic-account",
            "release_limit_bytes": 250_000_000_000, "observation_max_age_seconds": 300,
            "source_evidence": artifact(root, "runs/policy-source.txt", "Synthetic user: NFS quota 250GB, release account mount strictly below it.")}


def release_observation(root, *, allocated=249_999_999_999, apparent=150_000_000_000, age=0, **updates):
    value = {"schema": "compute-storage-observation-v1", "backend": "haios", "scope_kind": "account_workspace",
             "account_id": "synthetic-account", "storage_scope": "/workspace", "identity": "synthetic-host",
             "workload_id": "synthetic-id", "workload_name": "synthetic-workload",
             "scope_mount_source": "storage:/accounts/synthetic-account", "accounting_complete": True,
             "nested_mounts": [], "checked_at_utc": utc(NOW - timedelta(seconds=age)),
             "allocated_bytes": allocated, "apparent_bytes": apparent}
    value.update(updates)
    raw = {"schema": "compute-inspection-v1", "scope_is_mount_root": True, "mount_inventory_complete": True,
           **{key: value[key] for key in ("backend", "storage_scope", "identity", "workload_id", "workload_name",
                                         "scope_mount_source", "accounting_complete", "nested_mounts", "checked_at_utc")},
           "storage_scope_allocated_bytes": value["allocated_bytes"], "storage_scope_apparent_bytes": value["apparent_bytes"]}
    value["source_evidence"] = artifact(root, "runs/storage-measurement.json", raw)
    return artifact(root, "runs/storage-observation.json", value)


def test_haios_running_can_exceed_old_200gb_limit_but_still_enforces_real_storage(workspace):
    root, plan = workspace
    limits = {"hard_limit_bytes": 250_000_000_000, "write_pause_bytes": 245_000_000_000,
              "reserve_bytes": 1_000_000_000}
    configure(root, storage_lifecycle=lifecycle_policy(root), storage_limits=limits, server_storage_configured=True)
    plan["budget"]["storage"].update(limits, workspace_bytes=205_000_000_000)
    plan["receipt"].update(backend="haios", workspace_bytes=205_000_000_000)
    measured = {key: val for key, val in plan["receipt"].items() if key != "evidence"}
    measured.update(storage_scope="/workspace", scope_mount_source="storage:/accounts/synthetic-account",
                    accounting_complete=True, nested_mounts=[], scope_is_mount_root=True,
                    mount_inventory_complete=True, free_disk_bytes=50_000_000_000)
    plan["receipt"]["evidence"] = artifact(root, "runs/running-probe.json", measured)
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert result["ok"] and result["checks"]["projected_workspace_bytes"] == 207_000_000_000
    assert result["checks"]["release_retention_applies_during_run"] is False
    # The same release rule cannot weaken a user's more restrictive running budget.
    configure(root, storage_limits={**limits, "hard_limit_bytes": 200_000_000_000,
                                    "write_pause_bytes": 190_000_000_000})
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]


def test_haios_lifecycle_does_not_override_physical_free_disk(workspace):
    root, plan = workspace
    configure(root, storage_lifecycle=lifecycle_policy(root))
    plan["receipt"]["backend"] = "haios"
    measured = {key: val for key, val in plan["receipt"].items() if key != "evidence"}
    measured.update(storage_scope="/workspace", scope_mount_source="storage:/accounts/synthetic-account",
                    accounting_complete=True, nested_mounts=[], scope_is_mount_root=True,
                    mount_inventory_complete=True, free_disk_bytes=2_000_000_000)
    plan["receipt"]["evidence"] = artifact(root, "runs/physical-probe.json", measured)
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"] and "physical free disk" in result["errors"][0]


def test_release_below_limit_checks_the_fresh_entire_account_and_never_releases(workspace):
    root, _ = workspace
    configure(root, storage_lifecycle=lifecycle_policy(root))
    result = flow.release_storage_check(root, release_observation(root), now=NOW)
    assert result["ok"] and result["account_workspace_bytes"] == 249_999_999_999
    assert result["server_released"] is False and result["automatic_deletion"] is False


@pytest.mark.parametrize("allocated,apparent", [(250_000_000_000, 1), (250_000_000_001, 1),
                                                (1, 250_000_000_000), (1, 250_000_000_001)])
def test_release_rejects_equality_and_either_large_storage_measure(workspace, allocated, apparent):
    root, _ = workspace
    configure(root, storage_lifecycle=lifecycle_policy(root))
    with pytest.raises(flow.FlowError, match="strictly below"):
        flow.release_storage_check(root, release_observation(root, allocated=allocated, apparent=apparent), now=NOW)


@pytest.mark.parametrize("updates", [{"storage_scope": "/workspace/this-project"}, {"account_id": "other-user"},
                                     {"scope_mount_source": "storage:/all-users"}, {"accounting_complete": False},
                                     {"nested_mounts": [{"target": "/workspace/unscanned"}]}, {"age": 301}, {"age": -1}])
def test_release_rejects_wrong_scope_partial_and_stale_observations(workspace, updates):
    root, _ = workspace
    configure(root, storage_lifecycle=lifecycle_policy(root))
    with pytest.raises(flow.FlowError):
        flow.release_storage_check(root, release_observation(root, **updates), now=NOW)


def test_release_cannot_relabel_or_replace_raw_measurement_with_wrapper(workspace):
    root, _ = workspace
    configure(root, storage_lifecycle=lifecycle_policy(root))
    ref = release_observation(root)
    value = json.loads((root / ref["path"]).read_text(encoding="utf8"))
    value["allocated_bytes"] = 1
    ref = artifact(root, ref["path"], value)
    with pytest.raises(flow.FlowError, match="measured source bytes"):
        flow.release_storage_check(root, ref, now=NOW)
    value["allocated_bytes"] = 199_999_999_999
    value.pop("source_evidence")
    ref = artifact(root, ref["path"], value)
    with pytest.raises(flow.FlowError):
        flow.release_storage_check(root, ref, now=NOW)


def authorize(root: Path, **updates):
    value = json.loads((root / "research/authorization.json").read_text(encoding="utf8"))
    value.update(updates)
    configure(root, authorization=artifact(root, "research/authorization.json", value))


def register(root: Path, plan: dict, name: str = "new-study") -> dict:
    return flow.register(root, name, copy.deepcopy(plan))


def move(root: Path, record: dict, state: str, **kwargs) -> dict:
    if "evidence" not in kwargs and state == "running":
        receipt = record["receipt"]
        run = artifact(root, f"executions/{record['id']}/run.json", {
            "schema": "research-execution-v1", "backend": receipt["backend"],
            "experiment_id": record["id"], "protocol_sha256": record["protocol"]["sha256"],
            "identity": receipt["identity"], "project_root": receipt["project_root"],
            "run_path": f"{receipt['project_root'].rstrip('/')}/runs/{record['id']}", "source_sha256": "a" * 64,
        })
        kwargs["evidence"] = {"run": run}
    elif "evidence" not in kwargs and (state == "completed" or
            (state in {"cancelled", "failed"} and record.get("ever_running"))):
        receipt = record["receipt"]
        completion = artifact(root, f"executions/{record['id']}/completion.json", {
            "schema": "research-completion-v1", "backend": receipt["backend"],
            "experiment_id": record["id"], "protocol_sha256": record["protocol"]["sha256"],
            "execution_sha256": record["execution"]["sha256"],
            "identity": receipt["identity"], "exit_code": 0, "execution_counts": {"updates": 10},
        })
        kwargs["evidence"] = {"completion": completion}
    return flow.transition(root, record["id"], state, record["revision"], now=NOW, **kwargs)


def test_shelved_allows_preservation_but_never_admission(workspace):
    root, plan = workspace
    configure(root, lifecycle="shelved")
    record = register(root, plan)
    assert record["state"] == "planned"
    assert flow.preflight(root, record["id"], now=NOW)["ok"] is False
    with pytest.raises(flow.FlowError):
        move(root, record, "admitted")
    assert move(root, record, "cancelled")["state"] == "cancelled"


@pytest.mark.parametrize("missing", ["lifecycle", "authorization"])
def test_missing_lifecycle_or_authorization_fails_closed(workspace, missing):
    root, plan = workspace
    path = root / "research/workflow.json"
    value = json.loads(path.read_text(encoding="utf8"))
    del value[missing]
    path.write_text(json.dumps(value), encoding="utf8")
    try:
        record = register(root, plan)
    except flow.FlowError:
        return
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]
    with pytest.raises(flow.FlowError):
        move(root, record, "admitted")


def test_registration_rejects_name_overwrite_and_operationally_renamed_study(workspace):
    root, plan = workspace
    first = register(root, plan)
    path = root / "research/experiments/new-study.json"
    original = path.read_bytes()
    with pytest.raises(flow.FlowError):
        register(root, plan)
    changed = copy.deepcopy(plan)
    changed["protocol"] = artifact(root, "docs/new-source.md", "# Changed code snapshot and seed\n")
    changed["receipt"]["backend"] = "haios"
    changed["receipt"]["identity"] = "other-server"
    save_receipt(root, changed["receipt"], "other")
    with pytest.raises(flow.FlowError):
        register(root, changed, "new-name")
    assert path.read_bytes() == original
    assert flow.duplicates(root, changed["study"])["matches"]
    assert first["state"] == "planned"


def test_study_operational_keys_are_not_novelty_and_explicit_replication_is_allowed(workspace):
    root, plan = workspace
    register(root, plan)
    invalid = copy.deepcopy(plan)
    invalid["study"]["seed"] = 42
    with pytest.raises(flow.FlowError):
        register(root, invalid, "seed-only")
    replication = copy.deepcopy(plan)
    replication["duplicate"] = {"kind": "replication", "rationale": "Estimate repeatability on an independent run."}
    record = register(root, replication, "intentional-replication")
    assert record["state"] == "planned"
    assert flow.duplicates(root, replication["study"], exclude_id=record["id"])["matches"]


def test_nested_seed_and_code_identity_cannot_create_a_new_mechanism(workspace):
    root, plan = workspace
    plan["study"]["model"] = {"identity": "frozen-model", "seed": 1, "source_sha256": "a" * 64}
    register(root, plan)
    changed = copy.deepcopy(plan)
    changed["study"]["model"].update(seed=7, source_sha256="b" * 64)
    with pytest.raises(flow.FlowError):
        register(root, changed, "different-seed-code")


@pytest.mark.parametrize("which", ["protocol", "history_review"])
def test_changed_frozen_protocol_or_history_evidence_blocks_execution(workspace, which):
    root, plan = workspace
    record = register(root, plan)
    reference = plan["protocol"] if which == "protocol" else plan["history_review"][0]
    (root / reference["path"]).write_text("Changed after registration", encoding="utf8")
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]
    with pytest.raises(flow.FlowError):
        move(root, record, "admitted")


def test_full_workspace_and_one_gb_reserve_count_even_when_plan_claims_less(workspace):
    root, plan = workspace
    plan["budget"]["storage"]["workspace_bytes"] = 0
    plan["receipt"]["workspace_bytes"] = 192_000_000_000
    save_receipt(root, plan["receipt"])
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"]  # Receipt + additional + reserve crosses 180 GiB.


def test_plan_cannot_raise_project_storage_limits(workspace):
    root, plan = workspace
    plan["budget"]["storage"].update(hard_limit_bytes=999_000_000_000,
                                      write_pause_bytes=998_000_000_000)
    plan["receipt"]["workspace_bytes"] = 192_000_000_000
    save_receipt(root, plan["receipt"])
    record = register(root, plan)
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]


def test_whole_local_root_includes_unregistered_cache(workspace):
    root, plan = workspace
    # A tiny declared cap is sufficient; no real large cache or server is needed.
    storage = plan["budget"]["storage"]
    storage.update(workspace_bytes=0, additional_bytes=0, hard_limit_bytes=1_000_020_000,
                   write_pause_bytes=1_000_015_000)
    configure(root, storage_limits={"hard_limit_bytes": 1_000_020_000,
                                   "write_pause_bytes": 1_000_015_000, "reserve_bytes": 1_000_000_000})
    plan["receipt"]["workspace_bytes"] = 0
    plan["receipt"]["backend"] = "local"
    plan["receipt"]["project_root"] = str(root.resolve())
    plan["receipt"]["gpu_count"] = 0
    plan["receipt"]["gpu_available"] = False
    save_receipt(root, plan["receipt"])
    artifact(root, "unregistered/cache.bin", "x" * 25_000)
    record = register(root, plan)
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]


@pytest.mark.parametrize("protocol", [
    "# Frozen but unclassified protocol\n",
    {"schema": "compute-protocol-v1", "purpose": "research", "scientific": {"claim_scope": "engineering_diagnostic"}},
    {"schema": "compute-protocol-v1", "purpose": "engineering_smoke", "scientific": {}},
    {"schema": "unknown", "purpose": "engineering_smoke"},
])
def test_server_only_rejects_local_scientific_or_unclassified_admission_even_with_authorization(workspace, protocol):
    root, plan = workspace
    configure(root, scientific_execution="server_only")
    plan["protocol"] = artifact(root, "docs/location-protocol.json", protocol)
    plan["receipt"].update(backend="local", project_root=root.as_posix(), gpu_count=0, gpu_available=False)
    save_receipt(root, plan["receipt"])
    record = register(root, plan)
    before = (root / f"research/experiments/{record['id']}.json").read_bytes()
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"] and any("server_only" in error for error in result["errors"])
    with pytest.raises(flow.FlowError, match="server_only"):
        move(root, record, "admitted")
    assert (root / f"research/experiments/{record['id']}.json").read_bytes() == before


@pytest.mark.parametrize("policy", [None, "unknown", 1, [], {}])
def test_invalid_execution_policy_is_rejected(workspace, policy):
    root, plan = workspace
    configure(root, scientific_execution=policy)
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"] and any("scientific_execution" in error for error in result["errors"])


def test_remote_admission_requires_explicit_server_storage_and_preserves_real_limits(workspace):
    root, plan = workspace
    configure(root, server_storage_configured=False)
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"] and any("server storage budget not configured" in error for error in result["errors"])
    configure(root, server_storage_configured=True)
    assert flow.preflight(root, record["id"], now=NOW)["ok"]
    configure(root, storage_limits={"hard_limit_bytes": 2_000_000_000,
                                   "write_pause_bytes": 2_000_000_000, "reserve_bytes": 1_000_000_000})
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"] and any("storage budget weakens workflow limits" in error for error in result["errors"])


@pytest.mark.parametrize("value", [None, "false", 0, [], {}])
def test_server_storage_configuration_flag_requires_boolean(workspace, value):
    root, plan = workspace
    configure(root, server_storage_configured=value)
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert not result["ok"] and any("server_storage_configured" in error for error in result["errors"])


@pytest.mark.parametrize("change", ["expired", "relative", "no_reserve", "too_long", "nonfinite"])
def test_time_budget_cannot_bypass_absolute_deadline_and_reserve(workspace, change):
    root, plan = workspace
    if change == "expired":
        plan["receipt"]["deadline_utc"] = utc(NOW - timedelta(seconds=1))
    elif change == "relative":
        plan["receipt"]["deadline_utc"] = "in one hour"
    elif change == "no_reserve":
        plan["budget"]["time"]["reserve_fraction"] = 0.0
    elif change == "too_long":
        plan["budget"]["time"]["estimated_seconds"] = 3000  # 3000 * 1.25 exceeds 3600.
    else:
        plan["budget"]["time"]["estimated_seconds"] = float("nan")
    save_receipt(root, plan["receipt"])
    try:
        record = register(root, plan)
    except flow.FlowError:
        return  # Invalid plans may be rejected at registration or at admission.
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]
    with pytest.raises(flow.FlowError):
        move(root, record, "admitted")


@pytest.mark.parametrize("change", ["unverified", "stale", "forged_evidence", "no_gpu"])
def test_resource_claims_need_current_consistent_verified_inventory(workspace, change):
    root, plan = workspace
    if change == "unverified":
        plan["receipt"]["verified"] = False
    elif change == "stale":
        plan["receipt"]["verified_at_utc"] = utc(NOW - timedelta(hours=2))
    elif change == "no_gpu":
        plan["receipt"]["gpu_available"] = False
    if change != "forged_evidence":
        save_receipt(root, plan["receipt"])
    else:
        # Keep the SHA-valid probe artifact but change the claimed resource identity.
        plan["receipt"]["identity"] = "different-server-from-probe"
    try:
        record = register(root, plan)
    except flow.FlowError:
        return
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]


def test_authorization_revocation_blocks_queued_execution(workspace):
    root, plan = workspace
    record = register(root, plan)
    admitted = move(root, record, "admitted")
    auth_path = root / "research/authorization.json"
    value = json.loads(auth_path.read_text(encoding="utf8"))
    value["authorized"] = False
    artifact(root, "research/authorization.json", value)
    with pytest.raises(flow.FlowError):
        move(root, admitted, "queued")
    assert json.loads((root / "research/experiments/new-study.json").read_text(encoding="utf8"))["state"] == "admitted"


def test_authorization_expiry_is_a_real_execution_deadline(workspace):
    root, plan = workspace
    authorize(root, expires_at_utc=utc(NOW + timedelta(seconds=700)))
    record = register(root, plan)
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]  # 600 + 25% needs 750 seconds.


@pytest.mark.parametrize("scope", ["allowed_backends", "allowed_mechanisms"])
def test_malformed_authorization_scope_cannot_pass_string_membership(workspace, scope):
    root, plan = workspace
    authorize(root, **{scope: "5090" if scope == "allowed_backends" else "*"})
    record = register(root, plan)
    assert not flow.preflight(root, record["id"], now=NOW)["ok"]


@pytest.mark.parametrize("change", ["cpu_backend", "project_root"])
def test_started_run_cannot_refresh_resource_identity_or_release_reservation(workspace, change):
    root, plan = workspace
    record = register(root, plan)
    for state in ("admitted", "queued", "running"):
        record = move(root, record, state)
    before = (root / "research/experiments/new-study.json").read_bytes()
    cpu_receipt = copy.deepcopy(plan["receipt"])
    if change == "cpu_backend":
        cpu_receipt["backend"] = "local"
        cpu_receipt["project_root"] = str(root.resolve())
        cpu_receipt["gpu_count"] = 0
        cpu_receipt["gpu_available"] = False
        cpu_receipt["identity"] = "new-cpu-resource"
    else:
        cpu_receipt["project_root"] = "/workspace/another-project-root"
    save_receipt(root, cpu_receipt, "cpu")
    with pytest.raises(flow.FlowError):
        move(root, record, "running", receipt=cpu_receipt, evidence=None)
    assert (root / "research/experiments/new-study.json").read_bytes() == before


@pytest.mark.parametrize("terminal", ["completed", "cancelled"])
def test_started_runs_keep_gpu_reservation_after_terminal_state(workspace, terminal):
    root, plan = workspace
    authorize(root, max_total_gpu_seconds=1000)
    first = register(root, plan)
    for state in ("admitted", "queued", "running", terminal):
        first = move(root, first, state)
    second_plan = copy.deepcopy(plan)
    second_plan["study"]["mechanism"] = "different-caused-memory-access"
    second = register(root, second_plan, "budget-second")
    assert not flow.preflight(root, second["id"], now=NOW)["ok"]
    with pytest.raises(flow.FlowError):
        move(root, second, "admitted")


def test_gpu_budget_counts_all_allocated_devices(workspace):
    root, plan = workspace
    authorize(root, max_gpus_per_experiment=2, max_total_gpu_seconds=1000)
    plan["receipt"]["gpu_count"] = 2
    save_receipt(root, plan["receipt"])
    record = register(root, plan)
    result = flow.preflight(root, record["id"], now=NOW)
    assert result["checks"]["candidate_gpu_seconds"] == 1500  # 600 * 1.25 * 2.
    assert not result["ok"]
    with pytest.raises(flow.FlowError):
        move(root, record, "admitted")


def test_state_machine_rejects_skips_and_concurrency_limit(workspace):
    root, plan = workspace
    first = register(root, plan)
    with pytest.raises(flow.FlowError):
        move(root, first, "running")
    first = move(root, first, "admitted")
    second_plan = copy.deepcopy(plan)
    second_plan["study"]["mechanism"] = "other-memory-mechanism"
    second = register(root, second_plan, "second-study")
    assert not flow.preflight(root, second["id"], now=NOW)["ok"]
    with pytest.raises(flow.FlowError):
        move(root, second, "admitted")
    first = move(root, first, "cancelled")
    assert move(root, second, "admitted")["state"] == "admitted"


def test_concurrent_runs_on_same_resource_reserve_their_combined_storage(workspace):
    root, plan = workspace
    configure(root, max_concurrent=2)
    # One run projects 193 GB, two project 194 GB; the 180 GiB pause is 193.27 GB.
    plan["receipt"]["workspace_bytes"] = 191_000_000_000
    save_receipt(root, plan["receipt"])
    first = register(root, plan)
    assert flow.preflight(root, first["id"], now=NOW)["ok"]
    move(root, first, "admitted")
    second_plan = copy.deepcopy(plan)
    second_plan["study"]["mechanism"] = "another-memory-mechanism"
    second = register(root, second_plan, "same-instance-second")
    assert not flow.preflight(root, second["id"], now=NOW)["ok"]
    with pytest.raises(flow.FlowError):
        move(root, second, "admitted")


def test_operational_completion_does_not_imply_success_or_independent_verification(workspace):
    root, plan = workspace
    record = register(root, plan)
    for state in ("admitted", "queued", "running", "completed"):
        record = move(root, record, state)
    assert record["state"] == "completed"
    with pytest.raises(flow.FlowError):
        move(root, record, "verified")
    report = artifact(root, "results/new/REPORT.md", "# Valid negative result\n")
    metrics = artifact(root, "results/new/analysis.json", {"quality_delta": -0.2})
    audit = artifact(root, "results/new/independent-audit.json", {
        "schema": "research-independent-audit-v1", "experiment_id": record["id"],
        "protocol_sha256": record["protocol"]["sha256"], "execution_sha256": record["execution"]["sha256"],
        "report_sha256": report["sha256"], "metrics_sha256": metrics["sha256"],
        "verdict": "failed", "counts_recomputed": True,
    })
    with pytest.raises(flow.FlowError):
        move(root, record, "verified", evidence={"report": report, "metrics": metrics,
             "independent_audit": metrics, "verdict": "failed"})
    wrong_audit = json.loads((root / audit["path"]).read_text(encoding="utf8"))
    wrong_audit["experiment_id"] = "another-run"
    wrong_reference = artifact(root, "results/new/other-run-audit.json", wrong_audit)
    with pytest.raises(flow.FlowError):
        move(root, record, "verified", evidence={"report": report, "metrics": metrics,
             "independent_audit": wrong_reference, "verdict": "failed"})
    verified = move(root, record, "verified", evidence={"report": report, "metrics": metrics,
        "independent_audit": audit, "verdict": "failed"})
    assert verified["state"] == "verified"
    # The caller's negative verdict must remain negative after formal verification.
    assert "failed" in json.dumps(verified)
    assert "declared" in json.dumps(verified)


def test_running_and_completed_require_matching_execution_evidence(workspace):
    root, plan = workspace
    record = register(root, plan)
    for state in ("admitted", "queued"):
        record = move(root, record, state)
    with pytest.raises(flow.FlowError):
        move(root, record, "running", evidence=None)
    record = move(root, record, "running")
    with pytest.raises(flow.FlowError):
        move(root, record, "completed", evidence=None)
    bad = artifact(root, "executions/bad-exit.json", {
        "schema": "research-completion-v1", "backend": "5090", "identity": plan["receipt"]["identity"],
        "experiment_id": record["id"], "protocol_sha256": record["protocol"]["sha256"],
        "execution_sha256": record["execution"]["sha256"],
        "exit_code": 1, "execution_counts": {"updates": 10},
    })
    with pytest.raises(flow.FlowError):
        move(root, record, "completed", evidence={"completion": bad})
    other_run = json.loads((root / bad["path"]).read_text(encoding="utf8"))
    other_run.update(exit_code=0, experiment_id="different-run")
    other_reference = artifact(root, "executions/other-run.json", other_run)
    with pytest.raises(flow.FlowError):
        move(root, record, "completed", evidence={"completion": other_reference})


def test_paths_cannot_escape_workspace_at_registration(workspace):
    root, plan = workspace
    valid = copy.deepcopy(plan)
    outside = root.parent / "outside-protocol.md"
    outside.write_text("# Outside evidence", encoding="utf8")
    plan["protocol"] = {"path": "../outside-protocol.md", "sha256": hashlib.sha256(outside.read_bytes()).hexdigest()}
    with pytest.raises(flow.FlowError):
        register(root, plan)
    with pytest.raises(flow.FlowError):
        flow.register(root, "../escaped-id", valid)


def test_exclusive_registration_and_revision_guard_prevent_lost_updates(workspace):
    root, plan = workspace
    barrier = threading.Barrier(2)

    def create():
        barrier.wait(timeout=5)
        try:
            return register(root, plan)
        except flow.FlowError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: create(), range(2)))
    assert sum(value is not None for value in outcomes) == 1
    record = next(value for value in outcomes if value is not None)
    admitted = move(root, record, "admitted")
    current = (root / "research/experiments/new-study.json").read_bytes()
    with pytest.raises(flow.FlowError):
        move(root, record, "cancelled")
    assert (root / "research/experiments/new-study.json").read_bytes() == current
    assert admitted["revision"] == record["revision"] + 1
    assert not (root / "research/.research-flow.lock").exists()


@pytest.mark.parametrize("corruption", ["skip", "last_state", "revision"])
def test_registry_check_rejects_forged_state_history(workspace, corruption):
    root, plan = workspace
    record = register(root, plan)
    path = root / "research/experiments/new-study.json"
    if corruption == "skip":
        record.update(state="running", revision=2, ever_running=True)
        record["history"].append({"state": "running", "at_utc": utc(NOW)})
    elif corruption == "last_state":
        record["state"] = "admitted"
    else:
        record["revision"] = 9
    path.write_text(json.dumps(record), encoding="utf8")
    assert not flow.check(root)["ok"]


def test_failed_atomic_commit_keeps_previous_record(workspace, monkeypatch):
    root, plan = workspace
    record = register(root, plan)
    path = root / "research/experiments/new-study.json"
    original = path.read_bytes()

    def disk_failure(*_args, **_kwargs):
        raise OSError("injected commit failure")

    monkeypatch.setattr(flow.os, "replace", disk_failure)
    with pytest.raises(OSError, match="injected commit failure"):
        move(root, record, "admitted")
    assert path.read_bytes() == original
    assert not list(path.parent.glob(".flow-*.tmp"))
    assert not (root / "research/.research-flow.lock").exists()


def test_cli_registration_is_visible_in_standard_historical_search(workspace, monkeypatch, capsys):
    root, plan = workspace
    # The public CLI now requires a frozen launcher protocol for admission;
    # keep generic-core text protocols in the other tests, and supply the
    # valid CPU engineering contract to this CLI integration fixture.
    plan = copy.deepcopy(plan)
    driver = artifact(root, "scripts/cli_fixture.py", "print('isolated engineering fixture')\n")
    plan["protocol"] = artifact(root, "docs/cli-fixture.json", {
        "schema": "compute-protocol-v1", "purpose": "engineering_smoke",
        "launch": {"script": driver["path"], "script_sha256": driver["sha256"],
                   "args": [], "counts_file": "execution-counts.json"},
    })
    plan["receipt"].update(backend="local", identity="local-cpu:isolated-test",
                           project_root=root.as_posix(), gpu_count=0, gpu_available=False)
    save_receipt(root, plan["receipt"])
    spec = importlib.util.spec_from_file_location("research_flow_cli_test", PROJECT / "scripts/research.py")
    research = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(research)
    monkeypatch.setattr(research, "ROOT", root)
    monkeypatch.setattr(research, "INDEX", root / "research/index/experiments.json")
    monkeypatch.setattr(research, "flow_module", lambda: flow)
    artifact(root, "research/index/experiments.json", {"entries": []})
    artifact(root, "new-plan.json", plan)

    def command(*args):
        monkeypatch.setattr(sys, "argv", ["research.py", *args])
        research.main()
        return json.loads(capsys.readouterr().out)

    assert command("register", "cli-plan", "--plan", str(root / "new-plan.json"))["state"] == "planned"
    assert command("experiments")["items"][0]["id"] == "cli-plan"
    result = command("search", "memory", "--limit", "2")
    assert result["items"][0]["id"] == "planned:cli-plan"
    assert result["items"][0]["kind"] == "registered_experiment"
    assert command("preflight", "cli-plan")["ok"]
