"""Evidence boundaries and corruption checks for the independent research CLI."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest


PROJECT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("research_index_test", PROJECT / "scripts/research.py")
research = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(research)


def write(root, relative, value):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, dict) else value,
                    encoding="utf8")
    return {"path": relative, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def quota_fixture(root, receipt, probe):
    source = write(root, "evidence/storage-source.json", {
        "schema": "isolated-platform-receipt-v1", "quota_kind": "bounded", "quota_bytes": 10_000_000_000})
    capacity = write(root, "evidence/capacity.json", {"schema": "compute-capacity-v1",
        "backend": receipt["backend"], "identity": receipt["identity"], "storage_scope": "/workspace",
        "quota_kind": "bounded", "quota_bytes": 10_000_000_000, "source": "user_platform_receipt",
        "recorded_at_utc": receipt["verified_at_utc"], "source_evidence": source})
    receipt.update(capacity_evidence=capacity, quota_verified=True)
    probe.update(capacity_evidence=capacity, quota_verified=True, storage_scope="/workspace", accounting_complete=True)


@pytest.fixture
def workspace(tmp_path):
    write(tmp_path, "research/workflow.json", {"schema": "research-workflow-v1", "lifecycle": "shelved",
        "max_concurrent": 1, "receipt_max_age_seconds": 3600,
        "storage_limits": {"hard_limit_bytes": 200_000_000_000, "write_pause_bytes": 180 * 1024 ** 3,
                           "reserve_bytes": 1_000_000_000}})
    report = write(tmp_path, "research/reports/baseline-review/REPORT.md", "# Baseline mapping review\n" + "mapping evidence " * 150)
    write(tmp_path, "research/reports/baseline-review/record.json", {
        "schema": "research-report-v1", "id": "baseline-review", "title": "Mapping baseline review",
        "date": "2026-10-01", "kind": "review", "verdict": "not_experimentally_evaluated", "files": [report]})
    write(tmp_path, "literature/catalog.json", {"schema": "literature-catalog-v1", "items": [{
        "id": "mapping-paper", "title": "A Mapping Paper", "year": 2024,
        "url": "https://example.invalid/paper", "notes": "Primary source remains to be reviewed."}]})
    write(tmp_path, "research/routes.json", {"schema": "research-routes-v1", "routes": [{
        "id": "mapping-baseline", "title": "Mapping baseline", "state": "review",
        "anchors": [report["path"]]}]})
    return tmp_path


def test_index_and_bounded_search_keep_evidence_types_and_untested_verdict_separate(workspace):
    index = research.make_index(workspace)
    assert index["schema"] == "research-index-v1"
    assert index["counts"] == {"research_report": 1, "registered_experiment": 0, "literature": 1, "route": 1}
    assert {item["id"] for item in index["entries"]} == {
        "report:baseline-review", "literature:mapping-paper", "route:mapping-baseline"}
    result = research.search("mapping", limit=2, root=workspace)
    assert len(result["items"]) == 2
    assert all(len(item["excerpt"]) <= 1300 for item in result["items"])
    assert "search_text" not in json.dumps(result)
    assert result["scientific_outcomes_verified"] is False
    shown = research.show("literature:mapping-paper", max_chars=100, root=workspace)
    assert len(shown["text"]) <= 100
    assert shown["truncated"]


def test_modified_frozen_report_is_rejected_without_rewriting_the_source(workspace):
    research.rebuild(workspace)
    path = workspace / "research/reports/baseline-review/REPORT.md"
    path.write_text("# Changed measurement", encoding="utf8")
    observed = path.read_bytes()
    result = research.check(workspace)
    assert not result["ok"]
    assert "frozen file changed" in result["errors"][0]
    assert path.read_bytes() == observed


def test_legitimate_new_catalog_source_makes_index_stale_until_rebuilt(workspace):
    research.rebuild(workspace)
    path = workspace / "literature/catalog.json"
    value = json.loads(path.read_text(encoding="utf8"))
    value["items"][0]["notes"] = "New primary-source review evidence."
    write(workspace, "literature/catalog.json", value)
    assert not research.check(workspace)["ok"]
    assert research.rebuild(workspace)["ok"]
    assert research.check(workspace)["ok"]


def test_duplicate_catalog_ids_are_rejected_even_with_distinct_titles(workspace):
    path = workspace / "literature/catalog.json"
    value = json.loads(path.read_text(encoding="utf8"))
    value["items"].append({"id": "mapping-paper", "title": "Different title"})
    write(workspace, "literature/catalog.json", value)
    with pytest.raises(research.EvidenceError, match="duplicate index ID"):
        research.make_index(workspace)


@pytest.mark.parametrize("corruption", ["manifest_omits_report", "record_wrong_id", "escape"])
def test_report_record_cannot_omit_primary_evidence_or_escape_its_workspace(workspace, corruption):
    relative = "research/reports/baseline-review/record.json"
    value = json.loads((workspace / relative).read_text(encoding="utf8"))
    if corruption == "manifest_omits_report":
        value["files"] = []
    elif corruption == "record_wrong_id":
        value["id"] = "other-report"
    else:
        outside = workspace.parent / "outside.txt"
        outside.write_text("outside", encoding="utf8")
        value["files"].append({"path": "../outside.txt", "sha256": hashlib.sha256(outside.read_bytes()).hexdigest()})
    write(workspace, relative, value)
    with pytest.raises(research.EvidenceError):
        research.make_index(workspace)


def test_workflow_migration_provenance_refuses_changed_destination(workspace):
    core = write(workspace, "scripts/example-core.py", "# Migrated core\n")
    write(workspace, "research/provenance/workflow-core.json", {
        "schema": "research-core-migration-v1", "files": [{"source_path": "original/core.py",
        "source_sha256": core["sha256"], "destination_path": core["path"], "destination_sha256": core["sha256"]}]})
    research.rebuild(workspace)
    (workspace / core["path"]).write_text("# Changed core\n", encoding="utf8")
    assert not research.check(workspace)["ok"]


def test_cli_check_returns_failure_exit_for_stale_index(workspace, monkeypatch, capsys):
    research.rebuild(workspace)
    path = workspace / "research/routes.json"
    value = json.loads(path.read_text(encoding="utf8"))
    value["routes"][0]["state"] = "revised-review"
    write(workspace, "research/routes.json", value)
    monkeypatch.setattr(sys, "argv", ["research.py", "--root", str(workspace), "check"])
    with pytest.raises(SystemExit) as error:
        research.main()
    assert error.value.code == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


@pytest.fixture
def completed_workspace(workspace, monkeypatch):
    """A declared remote run with actual local evidence, without any remote action."""
    flow = research.flow_module()
    instant = datetime(2026, 10, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(flow, "_now", lambda now=None: instant if now is None else now)
    iso = lambda value: value.isoformat().replace("+00:00", "Z")
    auth = write(workspace, "research/authorization.json", {
        "schema": "research-authorization-v1", "authorized": True,
        "allowed_backends": ["5090"], "allowed_mechanisms": ["*"],
        "expires_at_utc": iso(instant + timedelta(days=1)), "max_experiment_seconds": 3600,
        "max_total_gpu_seconds": 7200, "max_gpus_per_experiment": 1})
    write(workspace, "research/workflow.json", {
        "schema": "research-workflow-v1", "lifecycle": "active", "max_concurrent": 1,
        "receipt_max_age_seconds": 3600, "authorization": auth,
        "storage_limits": {"hard_limit_bytes": 200_000_000_000,
                           "write_pause_bytes": 180 * 1024 ** 3, "reserve_bytes": 1_000_000_000}})
    receipt = {"source": "live_probe", "backend": "5090", "verified": True,
        "workspace_scope": "whole_project_root", "project_root": "/workspace/isolated",
        "verified_at_utc": iso(instant), "deadline_utc": iso(instant + timedelta(hours=1)),
        "identity": "isolated-test-only", "workspace_bytes": 10_000,
        "gpu_available": True, "gpu_count": 1}
    receipt["evidence"] = write(workspace, "runs/resources/isolated/probe.json", dict(receipt))
    receipt_ref = write(workspace, "runs/resources/isolated/receipt.json", receipt)
    prior = {"path": "research/reports/baseline-review/REPORT.md",
             "sha256": research.sha(workspace / "research/reports/baseline-review/REPORT.md")}
    record = flow.register(workspace, "isolated-run", {
        "protocol": write(workspace, "docs/isolated-protocol.md", "# Frozen isolated protocol\n"),
        "study": {"mechanism": "layout", "question": "Does layout change bytes?",
            "intervention": "blocked layout", "control": "same unblocked workload",
            "data": "fixed trace", "model": "reference", "evaluation": "bytes and exact parity"},
        "history_review": [{**prior, "new_information": "Different causal layout comparison.",
                            "stop_branch": "Stop if bytes do not change."}],
        "outcome_branches": {"support": "Audit", "refute": "Stop layout", "inconclusive": "Review uncertainty"},
        "duplicate": {"kind": "novel", "rationale": "Isolated test mechanism"},
        "budget": {"time": {"estimated_seconds": 60, "reserve_fraction": 0.25},
            "storage": {"workspace_bytes": 10_000, "additional_bytes": 10_000,
                "reserve_bytes": 1_000_000_000, "hard_limit_bytes": 200_000_000_000,
                "write_pause_bytes": 180 * 1024 ** 3}}, "receipt": receipt})
    for state in ("admitted", "queued"):
        record = flow.transition(workspace, record["id"], state, record["revision"], now=instant)
    relative = "runs/executions/isolated-run/test-run"
    source = write(workspace, f"{relative}/source/scripts/kernel.py", "print('isolated fixture')\n")
    files = [{"path": "scripts/kernel.py", "sha256": source["sha256"],
              "bytes": (workspace / source["path"]).stat().st_size}]
    source_sha = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    manifest = write(workspace, f"{relative}/source/source_manifest.json", {
        "schema": "compute-source-v1", "source_sha256": source_sha, "files": files})
    execution = write(workspace, f"{relative}/execution.json", {
        "schema": "research-execution-v1", "experiment_id": record["id"],
        "protocol_sha256": record["protocol"]["sha256"], "backend": "5090",
        "identity": receipt["identity"], "project_root": receipt["project_root"],
        "run_path": f"{receipt['project_root']}/{relative}", "source_sha256": source_sha,
        "receipt": receipt_ref, "source_manifest": manifest})
    record = flow.transition(workspace, record["id"], "running", record["revision"],
                             evidence={"run": execution}, now=instant)
    counts = write(workspace, f"{relative}/execution-counts.json", {"work_items": 3})
    completion = write(workspace, f"{relative}/completion.json", {
        "schema": "research-completion-v1", "experiment_id": record["id"],
        "protocol_sha256": record["protocol"]["sha256"], "execution_sha256": execution["sha256"],
        "backend": "5090", "identity": receipt["identity"], "exit_code": 0,
        "execution_counts": {"work_items": 3}, "counts_evidence": counts})
    flow.transition(workspace, record["id"], "completed", record["revision"],
                    evidence={"completion": completion}, now=instant)
    return workspace, {"receipt": receipt_ref, "probe": receipt["evidence"],
        "execution": execution, "manifest": manifest, "source": source,
        "completion": completion, "counts": counts}


@pytest.mark.parametrize("which", ["receipt", "manifest", "source", "counts"])
def test_index_checks_run_evidence_closure_not_only_execution_identity(completed_workspace, which):
    root, refs = completed_workspace
    research.make_index(root)
    path = root / refs[which]["path"]
    path.write_text("corrupted after completion", encoding="utf8")
    with pytest.raises(research.EvidenceError):
        research.make_index(root)


def test_index_retains_all_portable_execution_evidence_sources(completed_workspace):
    root, refs = completed_workspace
    paths = {item["path"] for item in research.make_index(root)["sources"]}
    assert {value["path"] for value in refs.values()} <= paths


def test_declared_source_manifest_cannot_escape_snapshot(completed_workspace):
    root, refs = completed_workspace
    value = json.loads((root / refs["manifest"]["path"]).read_text(encoding="utf8"))
    value["files"][0]["path"] = "../outside.py"
    digest = hashlib.sha256(json.dumps(value["files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    value["source_sha256"] = digest
    manifest = write(root, refs["manifest"]["path"], value)
    execution = json.loads((root / refs["execution"]["path"]).read_text(encoding="utf8"))
    execution.update(source_manifest=manifest, source_sha256=digest)
    execution_ref = write(root, refs["execution"]["path"], execution)
    completion = json.loads((root / refs["completion"]["path"]).read_text(encoding="utf8"))
    completion["execution_sha256"] = execution_ref["sha256"]
    completion_ref = write(root, refs["completion"]["path"], completion)
    registry_path = "research/experiments/isolated-run.json"
    record = json.loads((root / registry_path).read_text(encoding="utf8"))
    record.update(execution=execution_ref, completion=completion_ref)
    write(root, registry_path, record)
    # The whole declaration is internally SHA-consistent. The path must still
    # remain inside its exported source snapshot.
    with pytest.raises(research.EvidenceError):
        research.make_index(root)


def test_sealed_report_refuses_synchronized_rewrite_and_resealing(workspace):
    sealed = research.seal_report(workspace, "baseline-review")
    seal_path = workspace / sealed["seal"]["path"]
    original_seal = seal_path.read_bytes()
    assert research.make_index(workspace)["unsealed_report_ids"] == []
    with pytest.raises(research.EvidenceError, match="already exists"):
        research.seal_report(workspace, "baseline-review")
    report_ref = write(workspace, "research/reports/baseline-review/REPORT.md", "# Changed causal conclusion\n")
    record_path = "research/reports/baseline-review/record.json"
    record = json.loads((workspace / record_path).read_text(encoding="utf8"))
    record["files"] = [report_ref]
    write(workspace, record_path, record)
    with pytest.raises(research.EvidenceError, match="frozen file changed"):
        research.rebuild(workspace)
    assert seal_path.read_bytes() == original_seal


def test_unsealed_draft_is_readable_and_explicitly_disclosed(workspace):
    index = research.make_index(workspace)
    assert index["unsealed_report_ids"] == ["baseline-review"]
    assert any("draft report is unsealed" in warning for warning in index["warnings"])


def test_sealed_report_survives_handoff_updates_without_resealing(workspace):
    navigation = write(workspace, "research/STATE.md", "# Previous handoff\n")
    record_path = workspace / "research/reports/baseline-review/record.json"
    record = json.loads(record_path.read_text(encoding="utf8"))
    record["files"].append(navigation)
    write(workspace, record_path.relative_to(workspace).as_posix(), record)
    sealed = research.seal_report(workspace, "baseline-review")
    seal_path = workspace / sealed["seal"]["path"]
    original_record, original_seal = record_path.read_bytes(), seal_path.read_bytes()
    research.rebuild(workspace)
    for contents in ("# Current handoff\n", None):
        path = workspace / navigation["path"]
        if contents is None:
            path.unlink()
        else:
            path.write_text(contents, encoding="utf8")
        assert research.check(workspace)["ok"]
        index = research.make_index(workspace)
        assert navigation["path"] not in {item["path"] for item in index["sources"]}
        artifacts = next(entry for entry in index["entries"] if entry["id"] == "report:baseline-review")["artifacts"]
        assert next(item for item in artifacts if item["path"] == navigation["path"]) == {
            "path": navigation["path"], "storage": "current_document", "frozen_identity_verified": False}
        assert record_path.read_bytes() == original_record
        assert seal_path.read_bytes() == original_seal
    write(workspace, "research/reports/baseline-review/REPORT.md", "# Changed scientific result\n")
    assert not research.check(workspace)["ok"]


def test_report_revision_uses_new_id_and_preserves_the_existing_seal(workspace):
    first = research.seal_report(workspace, "baseline-review")
    original = (workspace / first["seal"]["path"]).read_bytes()
    revised = write(workspace, "research/reports/baseline-review-r2/REPORT.md", "# Corrected baseline review\n")
    write(workspace, "research/reports/baseline-review-r2/record.json", {
        "schema": "research-report-v1", "id": "baseline-review-r2", "title": "Correction",
        "date": "2026-10-01", "kind": "review", "verdict": "inconclusive", "files": [revised],
        "supersedes": "baseline-review"})
    research.seal_report(workspace, "baseline-review-r2")
    assert research.make_index(workspace)["sealed_report_ids"] == ["baseline-review", "baseline-review-r2"]
    assert (workspace / first["seal"]["path"]).read_bytes() == original


@pytest.fixture
def scientific_plan(completed_workspace):
    root, _ = completed_workspace
    previous = json.loads((root / "research/experiments/isolated-run.json").read_text(encoding="utf8"))
    plan = {key: previous[key] for key in research.flow_module().FROZEN if key != "study_signature"}
    plan["receipt"] = previous["receipt"]
    plan["study"] = {**plan["study"], "mechanism": "held-out-layout", "question": "Does held-out layout reduce task latency?"}
    driver = write(root, "scripts/scientific-driver.py", "print('not executed by this test')\n")
    source = write(root, "docs/source-manifest.json", {"schema": "research-source-manifest-v1", "files": [driver]})
    data = write(root, "docs/data-manifest.json", {"schema": "research-data-manifest-v1", "unit": "query",
        "units": [{"id": "query-1", "partition": "held-out", "statistical_unit": "map-1",
                   "inputs": [write(root, "fixtures/query.json", {"coordinate": [0, 1, 2]})]}]})
    science = {"schema": "research-scientific-protocol-v1", "claim_scope": "engineering_diagnostic",
        "execution_layout": {"source_manifest_base": "local_workspace_root",
            "project_root_binding": "verified_resource_receipt.project_root", "run_root_binding": "execution.run_path",
            "asset_reuse_policy": "read_only_verified_identity_from_asset_lock"},
        "study": plan["study"], "decision_branches": plan["outcome_branches"],
        "frozen_evidence": [{**source, "role": "source_manifest"}, {**data, "role": "data_manifest"},
            {**write(root, "docs/environment.json", {"runtime": "isolated fixture"}), "role": "environment"},
            {**write(root, "docs/baseline.md", "# Matched reference and frozen timing scope\n"), "role": "baseline"}],
        "denominator": {"unit": "query", "statistical_unit": "map", "exclusion_rule": "none",
            "expected_count": 1, "manifest_role": "data_manifest", "failed_units": "retain_in_primary_denominator"},
        "required_execution_counts": ["planned_units", "attempted_units", "completed_units", "failed_units", "skipped_units"],
        "expected_execution_counts": {"planned_units": 1, "attempted_units": 1,
            "completed_units": 1, "failed_units": 0, "skipped_units": 0},
        "primary_metric": {"name": "latency", "unit": "ms", "aggregation": "paired mean",
                           "timing_boundary": "input preparation through returned output"},
        "quality_gates": [{"metric": "latency", "unit": "ms", "direction": "max", "threshold": 10,
                           "comparison": "matched reference", "source": "frozen tolerance"}],
        "persistence": {"output_paths": ["metrics.json"], "checkpoint_policy": "one bounded query",
            "durability_evidence": "unknown", "capacity_accounting": "entire project root, shared quota unknown",
            "export_before_release": "hash and retrieve all declared outputs"},
        "review_scope": {"claimed": ["fixture timing schema"], "excluded": ["scientific value"],
                         "independent_recompute": "read all raw work-unit outcomes"}}
    protocol = {"schema": "compute-protocol-v1", "purpose": "research", "scientific": science,
        "launch": {"script": driver["path"], "script_sha256": driver["sha256"], "args": [],
                   "counts_file": "execution-counts.json"}}
    plan["protocol"] = write(root, "docs/scientific-protocol.json", protocol)
    return root, plan, protocol, driver


def test_cli_registration_refuses_missing_scientific_gates_before_any_registry_write(scientific_plan, monkeypatch, capsys):
    root, plan, protocol, _ = scientific_plan
    protocol["scientific"]["quality_gates"] = []
    plan["protocol"] = write(root, "docs/scientific-protocol.json", protocol)
    plan_path = write(root, "plans/invalid-science.json", plan)["path"]
    monkeypatch.setattr(sys, "argv", ["research.py", "--root", str(root), "register", "invalid-science",
                                    "--plan", str(root / plan_path)])
    with pytest.raises(SystemExit) as error:
        research.main()
    assert error.value.code == 2
    assert "quality gates" in json.loads(capsys.readouterr().out)["error"]
    assert not (root / "research/experiments/invalid-science.json").exists()


def test_scientific_registration_requires_the_actual_registered_question_and_branches(scientific_plan):
    root, plan, _, _ = scientific_plan
    plan["outcome_branches"] = {**plan["outcome_branches"], "refute": "Keep tuning anyway"}
    with pytest.raises(research.EvidenceError, match="branches differ"):
        research.register(root, "inconsistent-science", plan)
    assert not (root / "research/experiments/inconsistent-science.json").exists()


def test_server_only_preserves_remote_scientific_admission_and_resource_limits(scientific_completion):
    root, record, _, _, _ = scientific_completion
    workflow = json.loads((root / "research/workflow.json").read_text(encoding="utf8"))
    workflow["scientific_execution"] = "server_only"
    workflow["server_storage_configured"] = True
    write(root, "research/workflow.json", workflow)
    result = research.preflight(root, record["id"])
    assert result["ok"] and result["scientific_protocol_validated"]
    assert result["checks"]["scientific_execution"] == "server_only"
    authorization = json.loads((root / workflow["authorization"]["path"]).read_text(encoding="utf8"))
    authorization["max_experiment_seconds"] = 1
    workflow["authorization"] = write(root, workflow["authorization"]["path"], authorization)
    write(root, "research/workflow.json", workflow)
    result = research.preflight(root, record["id"])
    assert not result["ok"] and any("per-experiment limit" in error for error in result["errors"])


def test_scientific_source_change_and_unknown_instance_bound_block_admission(scientific_plan):
    root, plan, _, driver = scientific_plan
    research.register(root, "valid-science", plan)
    # A synthetic SSH identity and an unsupported timestamp do not establish a control bound.
    result = research.preflight(root, "valid-science")
    assert not result["ok"]
    assert any("instance deadline" in error for error in result["errors"])
    (root / driver["path"]).write_text("print('changed source')\n", encoding="utf8")
    result = research.preflight(root, "valid-science")
    assert not result["ok"]
    assert any("frozen protocol" in error or "frozen file" in error for error in result["errors"])
    with pytest.raises(research.EvidenceError):
        research.make_index(root)


@pytest.mark.parametrize("source", ["user_declared", "duration_derived"])
def test_scientific_admission_accepts_recorded_control_bound_with_unknown_platform_expiry(scientific_plan, source):
    root, plan, _, _ = scientific_plan
    instant = datetime(2026, 10, 1, 1, tzinfo=timezone.utc)
    iso = lambda value: value.isoformat().replace("+00:00", "Z")
    bound = instant + timedelta(hours=10)
    raw = write(root, "evidence/deadline-source.json", {"source": source, "instance": plan["receipt"]["identity"]})
    value = {"schema": "compute-deadline-v1", "backend": "5090", "identity": plan["receipt"]["identity"],
             "deadline_utc": iso(bound), "source": source, "recorded_at_utc": iso(instant), "source_evidence": raw}
    if source == "user_declared":
        value.update(declared_deadline=bound.astimezone(timezone(timedelta(hours=8))).isoformat(),
                     declared_timezone="Asia/Singapore")
    else:
        value.update(requested_before_utc=iso(bound - timedelta(hours=24)), requested_hours=48, confirmed_hours=24)
    deadline = write(root, "evidence/deadline.json", value)
    receipt = {key: val for key, val in plan["receipt"].items() if key != "evidence"}
    receipt.update(deadline_utc=iso(bound), instance_bound_utc=iso(bound), platform_deadline_utc=None,
                   contract_expiry_utc=iso(instant + timedelta(days=1)), user_stop_utc=None, deadline_evidence=deadline)
    probe = dict(receipt)
    quota_fixture(root, receipt, probe)
    receipt["evidence"] = write(root, "runs/resources/control-bound/probe.json", probe)
    plan["receipt"] = receipt
    research.register(root, "control-bound-science", plan)
    assert research.preflight(root, "control-bound-science", now=instant)["ok"]
    assert not research.preflight(root, "control-bound-science", now=bound)["ok"]


@pytest.mark.parametrize("cutoff", ["clamped", "fake_platform", "extended_effective"])
def test_remote_platform_deadline_keeps_absolute_source_distinct_from_effective_cutoff(scientific_plan, cutoff):
    root, plan, _, _ = scientific_plan
    instant = datetime(2026, 10, 1, 1, tzinfo=timezone.utc)
    iso = lambda value: value.isoformat().replace("+00:00", "Z")
    platform = iso(instant + timedelta(hours=10))
    stop = iso(instant + timedelta(minutes=30))
    raw = write(root, "evidence/platform.json", {"schema": "platform-fixture-v1", "expires_at_utc": platform})
    deadline = write(root, "evidence/deadline.json", {"schema": "compute-deadline-v1", "backend": "5090",
        "identity": plan["receipt"]["identity"], "deadline_utc": platform,
        "source": "user_platform_receipt", "recorded_at_utc": iso(instant), "platform_evidence": raw})
    receipt = {**plan["receipt"], "deadline_utc": stop}
    receipt.pop("evidence")
    probe = {**receipt, "deadline_evidence": deadline, "platform_deadline_utc": platform,
             "contract_expiry_utc": iso(instant + timedelta(days=1)), "user_stop_utc": stop}
    quota_fixture(root, receipt, probe)
    if cutoff == "fake_platform":
        probe["platform_deadline_utc"] = iso(instant + timedelta(hours=20))
    elif cutoff == "extended_effective":
        probe["deadline_utc"] = receipt["deadline_utc"] = iso(instant + timedelta(hours=2))
    receipt["evidence"] = write(root, "runs/resources/clamped/probe.json", probe)
    plan["receipt"] = receipt
    research.register(root, "platform-test", plan)
    result = research.preflight(root, "platform-test", now=instant)
    assert result["ok"] is (cutoff == "clamped"), result
    if cutoff != "clamped":
        assert any("deadline" in error for error in result["errors"])


@pytest.fixture
def scientific_completion(scientific_plan):
    root, plan, _, driver = scientific_plan
    instant = datetime(2026, 10, 1, 1, tzinfo=timezone.utc)
    iso = lambda value: value.isoformat().replace("+00:00", "Z")
    platform = iso(instant + timedelta(hours=10))
    raw = write(root, "evidence/platform.json", {"expires_at_utc": platform, "isolated": True})
    deadline = write(root, "evidence/deadline.json", {"schema": "compute-deadline-v1", "backend": "5090",
        "identity": plan["receipt"]["identity"], "deadline_utc": platform, "source": "user_platform_receipt",
        "recorded_at_utc": iso(instant), "platform_evidence": raw})
    receipt = {key: value for key, value in plan["receipt"].items() if key != "evidence"}
    receipt["deadline_utc"] = platform
    probe = {**receipt,
        "platform_deadline_utc": platform, "contract_expiry_utc": iso(instant + timedelta(days=1)),
        "user_stop_utc": None, "deadline_evidence": deadline}
    quota_fixture(root, receipt, probe)
    receipt["evidence"] = write(root, "runs/resources/science/probe.json", probe)
    receipt_ref = write(root, "runs/resources/science/receipt.json", receipt)
    plan["receipt"] = receipt
    record = research.register(root, "science-run", plan)
    for state in ("admitted", "queued"):
        record = research.transition(root, record["id"], state, record["revision"], now=instant)
    relative = "runs/executions/science-run/test-run"
    snapshot = write(root, f"{relative}/source/{driver['path']}", (root / driver["path"]).read_text(encoding="utf8"))
    files = [{"path": driver["path"], "sha256": snapshot["sha256"], "bytes": (root / snapshot["path"]).stat().st_size}]
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    manifest = write(root, f"{relative}/source/source_manifest.json", {
        "schema": "compute-source-v1", "source_sha256": digest, "files": files})
    execution = write(root, f"{relative}/execution.json", {"schema": "research-execution-v1",
        "experiment_id": record["id"], "protocol_sha256": record["protocol"]["sha256"],
        "backend": receipt["backend"], "identity": receipt["identity"], "project_root": receipt["project_root"],
        "run_path": f"{receipt['project_root']}/{relative}", "purpose": "research",
        "source_sha256": digest, "source_manifest": manifest, "receipt": receipt_ref})
    record = research.transition(root, record["id"], "running", record["revision"], evidence={"run": execution}, now=instant)
    counts = {"planned_units": 1, "attempted_units": 1, "completed_units": 1, "failed_units": 0, "skipped_units": 0}
    counts_ref = write(root, f"{relative}/execution-counts.json", counts)
    metrics = write(root, f"{relative}/metrics.json", {"latency_ms": 1, "isolated": True})
    completion = write(root, f"{relative}/completion.json", {"schema": "research-completion-v1",
        "experiment_id": record["id"], "protocol_sha256": record["protocol"]["sha256"],
        "execution_sha256": execution["sha256"], "backend": receipt["backend"], "identity": receipt["identity"],
        "exit_code": 0, "execution_counts": counts, "counts_evidence": counts_ref, "output_evidence": [metrics]})
    record = research.transition(root, record["id"], "completed", record["revision"], evidence={"completion": completion}, now=instant)
    report = write(root, "results/science-run/report.md", "# Isolated schema test; no scientific conclusion\n")
    recompute = write(root, "results/science-run/recompute.json", {"recomputed_latency_ms": 1, "isolated": True})
    audit_value = {"schema": "research-independent-audit-v1", "experiment_id": record["id"],
        "protocol_sha256": record["protocol"]["sha256"], "execution_sha256": execution["sha256"],
        "report_sha256": report["sha256"], "metrics_sha256": metrics["sha256"], "verdict": "inconclusive",
        "reviewer": "isolated-test-reviewer", "review_scope": {"claimed": ["fixture identities"],
            "excluded": ["scientific value"], "independent_recompute": "recompute one fixture row"},
        "recompute_evidence": [recompute]}
    audit = write(root, "results/science-run/audit.json", audit_value)
    evidence = {"report": report, "metrics": metrics, "independent_audit": audit, "verdict": "inconclusive"}
    return root, record, evidence, audit_value, {"snapshot": snapshot, "manifest": manifest,
                                              "execution": execution, "completion": completion}


@pytest.mark.parametrize("omitted", [None, "reviewer", "review_scope", "recompute_evidence"])
def test_scientific_verification_requires_actual_review_and_recompute_outputs(scientific_completion, omitted):
    root, record, evidence, audit_value, _ = scientific_completion
    if omitted:
        del audit_value[omitted]
        evidence["independent_audit"] = write(root, "results/science-run/audit.json", audit_value)
        with pytest.raises(research.EvidenceError):
            research.transition(root, record["id"], "verified", record["revision"], evidence=evidence)
        assert research.flow_module().list_records(root)[-1]["state"] == "completed"
    else:
        verified = research.transition(root, record["id"], "verified", record["revision"], evidence=evidence)
        assert verified["validation"] == "declared"
        paths = {item["path"] for item in research.make_index(root)["sources"]}
        assert audit_value["recompute_evidence"][0]["path"] in paths


def test_consistent_rehashed_generated_snapshot_cannot_replace_frozen_scientific_source(scientific_completion):
    root, record, _, _, refs = scientific_completion
    changed = write(root, refs["snapshot"]["path"], "print('different intervention')\n")
    value = json.loads((root / refs["manifest"]["path"]).read_text(encoding="utf8"))
    value["files"][0].update(sha256=changed["sha256"], bytes=(root / changed["path"]).stat().st_size)
    digest = hashlib.sha256(json.dumps(value["files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    value["source_sha256"] = digest
    manifest = write(root, refs["manifest"]["path"], value)
    execution = json.loads((root / refs["execution"]["path"]).read_text(encoding="utf8"))
    execution.update(source_sha256=digest, source_manifest=manifest)
    execution_ref = write(root, refs["execution"]["path"], execution)
    completion = json.loads((root / refs["completion"]["path"]).read_text(encoding="utf8"))
    completion["execution_sha256"] = execution_ref["sha256"]
    completion_ref = write(root, refs["completion"]["path"], completion)
    record.update(execution=execution_ref, completion=completion_ref)
    write(root, "research/experiments/science-run.json", record)
    with pytest.raises(research.EvidenceError, match="frozen scientific source manifest"):
        research.make_index(root)


@pytest.mark.parametrize("corruption", [None, "archive", "current", "core"])
def test_explicit_cli_fixture_evolution_preserves_both_test_versions_and_cannot_exempt_core(workspace, corruption):
    original = write(workspace, "archive/tests/test_research_flow.py", "# Original migrated CLI fixture\n")
    current = write(workspace, "tests/test_research_flow.py", "# Adapted frozen JSON CLI fixture\n")
    core = write(workspace, "scripts/research_flow.py", "# Byte-identical generic core\n")
    provenance = write(workspace, "research/provenance/workflow-core.json", {
        "schema": "research-core-migration-v1", "files": [
            {"destination_path": core["path"], "destination_sha256": core["sha256"]},
            {"destination_path": current["path"], "destination_sha256": original["sha256"]}]})
    sidecar = write(workspace, "research/provenance/workflow-evolution.json", {
        "schema": "workflow-fixture-evolution-v1", "path": current["path"], "core_provenance": provenance,
        "original_sha256": original["sha256"], "archive": original, "current": current})
    if corruption:
        affected = {"archive": original, "current": current, "core": core}[corruption]
        write(workspace, affected["path"], "# Unregistered change\n")
        with pytest.raises(research.EvidenceError, match="frozen file changed"):
            research.make_index(workspace)
    else:
        sources = {item["path"] for item in research.make_index(workspace)["sources"]}
        assert {original["path"], current["path"], core["path"], sidecar["path"]} <= sources


@pytest.mark.parametrize("counts", [
    {"process_count": 1},
    {"planned_units": 1, "attempted_units": 0, "completed_units": 1, "failed_units": 0, "skipped_units": 1},
])
def test_manual_scientific_metadata_cannot_bypass_actual_denominator_counts(scientific_completion, counts):
    root, record, evidence, _, refs = scientific_completion
    completion = json.loads((root / refs["completion"]["path"]).read_text(encoding="utf8"))
    count_ref = write(root, completion["counts_evidence"]["path"], counts)
    completion.update(execution_counts=counts, counts_evidence=count_ref)
    record["completion"] = write(root, refs["completion"]["path"], completion)
    write(root, "research/experiments/science-run.json", record)
    # File hashes and the generic declaration are internally consistent. A
    # science verdict still requires actual work units, including all failures.
    assert research.flow_module().check(root)["ok"]
    with pytest.raises(research.EvidenceError):
        research.transition(root, record["id"], "verified", record["revision"], evidence=evidence)
    with pytest.raises(research.EvidenceError):
        research.make_index(root)


@pytest.mark.parametrize("borrowed", ["counts", "outputs"])
def test_scientific_terminal_refs_cannot_borrow_same_named_files_from_another_run(scientific_completion, borrowed):
    root, record, evidence, _, refs = scientific_completion
    completion = json.loads((root / refs["completion"]["path"]).read_text(encoding="utf8"))
    if borrowed == "counts":
        original = completion["counts_evidence"]
        completion["counts_evidence"] = write(root, "results/another-run/execution-counts.json",
            json.loads((root / original["path"]).read_text(encoding="utf8")))
    else:
        original = completion["output_evidence"][0]
        completion["output_evidence"] = [write(root, "results/another-run/metrics.json",
            json.loads((root / original["path"]).read_text(encoding="utf8")))]
    record["completion"] = write(root, refs["completion"]["path"], completion)
    write(root, "research/experiments/science-run.json", record)
    assert research.flow_module().check(root)["ok"]
    with pytest.raises(research.EvidenceError, match="under this exported run"):
        research.transition(root, record["id"], "verified", record["revision"], evidence=evidence)
    with pytest.raises(research.EvidenceError):
        research.make_index(root)


@pytest.mark.parametrize("capacity_change", ["valid", "unknown_quota", "wrong_identity", "source_changed", "quota_too_small"])
def test_remote_admission_and_verification_require_real_bound_capacity_evidence(scientific_completion, capacity_change):
    root, record, evidence, _, refs = scientific_completion
    receipt = record["receipt"]
    probe = json.loads((root / receipt["evidence"]["path"]).read_text(encoding="utf8"))
    capacity = json.loads((root / probe["capacity_evidence"]["path"]).read_text(encoding="utf8"))
    if capacity_change == "source_changed":
        write(root, capacity["source_evidence"]["path"], {"quota_kind": "unknown"})
    elif capacity_change != "valid":
        if capacity_change == "unknown_quota":
            capacity["quota_kind"] = "unknown"
        elif capacity_change == "wrong_identity":
            capacity["identity"] = "another-machine"
        else:
            capacity["quota_bytes"] = 50_000  # Current bytes fit; frozen addition/reserve do not.
        capacity_ref = write(root, probe["capacity_evidence"]["path"], capacity)
        receipt["capacity_evidence"] = probe["capacity_evidence"] = capacity_ref
        receipt["evidence"] = write(root, receipt["evidence"]["path"], probe)
        execution = json.loads((root / refs["execution"]["path"]).read_text(encoding="utf8"))
        execution["receipt"] = write(root, execution["receipt"]["path"], receipt)
        record["execution"] = write(root, refs["execution"]["path"], execution)
        completion = json.loads((root / refs["completion"]["path"]).read_text(encoding="utf8"))
        completion["execution_sha256"] = record["execution"]["sha256"]
        record["completion"] = write(root, refs["completion"]["path"], completion)
        audit = json.loads((root / evidence["independent_audit"]["path"]).read_text(encoding="utf8"))
        audit["execution_sha256"] = record["execution"]["sha256"]
        evidence["independent_audit"] = write(root, evidence["independent_audit"]["path"], audit)
        write(root, "research/experiments/science-run.json", record)
    assert research.flow_module().check(root)["ok"]
    admitted = research.preflight(root, record["id"])
    if capacity_change == "valid":
        assert admitted["ok"], admitted
        assert research.transition(root, record["id"], "verified", record["revision"], evidence=evidence)["state"] == "verified"
    else:
        assert not admitted["ok"]
        with pytest.raises(research.EvidenceError):
            research.transition(root, record["id"], "verified", record["revision"], evidence=evidence)


def test_git_portability_keeps_declared_native_sources_but_omits_raw_data(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git is unavailable")
    shutil.copyfile(PROJECT / ".gitignore", tmp_path / ".gitignore")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    retained = ["runs/resources/isolated/probe.json", "runs/resources/isolated/receipt.json",
        "runs/executions/study/run/execution.json", "runs/executions/study/run/completion.json",
        "runs/executions/study/run/execution-counts.json", "runs/executions/study/run/source/source_manifest.json",
        "runs/executions/study/run/source/src/kernel.cu", "runs/executions/study/run/source/src/kernel.cpp",
        "runs/executions/study/run/source/src/data/helper.py",
        "runs/executions/study/run/source/configs/fixed.json", "results/study/metrics.json"]
    omitted = ["runs/executions/study/run/process.log", "runs/executions/study/run/raw/predictions.bin",
        "runs/bundles/study.zip", "checkpoints/model.bin", "cache/temporary.bin"]
    for relative in retained + omitted:
        write(tmp_path, relative, "isolated content")
        result = subprocess.run(["git", "check-ignore", "--no-index", relative], cwd=tmp_path,
                                capture_output=True, text=True)
        assert result.returncode == (0 if relative in omitted else 1), relative
