"""Synthetic lifecycle cases; no server, workload creation, or science execution."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("session_lifecycle", ROOT / "scripts/session_lifecycle.py")
lifecycle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lifecycle)
NOW = datetime(2026, 10, 9, tzinfo=timezone.utc)
BOUND = NOW + timedelta(hours=48)


def item(identity, kind="preparation", **updates):
    return {"id": identity, "kind": kind, "authorized": True, "executable": True, **updates}


def evaluate(**updates):
    values = {"now_utc": NOW, "instance_bound_utc": BOUND, "lifecycle_authorized": True,
              "queue": [item("prepare")]}
    values.update(updates)
    return lifecycle.evaluate_session(**values)


def test_overdue_eta_keeps_progress_and_next_stage_on_same_instance():
    result = evaluate(phase_eta_utc=NOW - timedelta(hours=4), child_running=True)
    assert result["eta_overdue"] and result["action"] == "continue_same_instance"
    assert not result["stop_child"] and not result["exit_required"]
    result = evaluate(queue=[item("reference", "reference"), item("run", "science")], scientific_admitted=True)
    assert result["work_id"] == "reference" and result["retain_instance"]


@pytest.mark.parametrize("failure", [{"ordinary_error": True}, {"command_timeout_reached": True}])
def test_error_stops_only_owned_child_then_repairs_in_place(failure):
    stopped = evaluate(child_running=True, **failure)
    repaired = evaluate(child_running=False, **failure)
    assert stopped["action"] == "stop_child" and not stopped["exit_required"]
    assert repaired["action"] == "repair_same_instance" and repaired["retain_instance"]


def test_science_requires_admission_and_legal_preparation_remains_available():
    queue = [item("science", "science"), item("dependencies")]
    result = evaluate(queue=queue, scientific_admitted=False)
    assert result["work_id"] == "dependencies" and not result["exit_required"]
    assert evaluate(queue=[item("science", "science")], preparation_available=True)["retain_instance"]
    assert evaluate(queue=[item("science", "science")], scientific_admitted=True)["work_id"] == "science"


def test_scientific_run_boundary_retains_instance_for_review():
    queue = [item("science", "science"), item("review", "review")]
    stopped = evaluate(queue=queue, scientific_admitted=True, run_limit_reached=True, child_running=True)
    assert stopped["stop_child"] and not stopped["exit_required"]
    next_step = evaluate(queue=queue, scientific_admitted=True, run_limit_reached=True)
    assert next_step["work_id"] == "review" and next_step["retain_instance"]


@pytest.mark.parametrize("boundary", [
    {"now_utc": BOUND}, {"user_stop": True}, {"resources_safe": False}, {"lifecycle_authorized": False},
])
def test_real_exit_condition_stops_child_and_requires_fresh_storage_gate(boundary):
    active = evaluate(child_running=True, exit_storage_verified=True, **boundary)
    assert active["action"] == "stop_child" and active["exit_required"] and not active["release_ready"]
    quiet = evaluate(**boundary)
    assert quiet["action"] == "request_exit" and not quiet["release_ready"]
    checked = evaluate(exit_storage_verified=True, **boundary)
    assert checked["release_ready"]


@pytest.mark.parametrize("queue", [None, [{"id": "missing-facts"}], [item("same"), item("same")], [item("prepare")]])
@pytest.mark.parametrize("child_running", [True, False])
@pytest.mark.parametrize("boundary, reason", [
    ({"now_utc": BOUND}, "instance_hard_boundary"),
    ({"user_stop": True}, "user_stop"),
    ({"resources_safe": False}, "unrecoverable_resource_condition"),
    ({"lifecycle_authorized": False}, "lifecycle_not_authorized"),
])
def test_hard_stop_precedes_bad_queue_and_completion_conflicts(queue, child_running, boundary, reason):
    result = evaluate(queue=queue, work_completed=True, preparation_available=True,
                      child_running=child_running, exit_storage_verified=True, **boundary)
    assert result["action"] == ("stop_child" if child_running else "request_exit")
    assert result["exit_required"] and result["reason"] == reason
    assert result["release_ready"] is (not child_running)


@pytest.mark.parametrize("boundary", [{"command_timeout_reached": True}, {"run_limit_reached": True}])
def test_current_child_stop_is_not_blocked_by_bad_next_work_metadata(boundary):
    result = evaluate(queue=[{"id": "missing-facts"}], child_running=True, **boundary)
    assert result["action"] == "stop_child" and not result["exit_required"]


def test_complete_or_no_feasible_work_exits_but_does_not_perform_release(monkeypatch):
    # Any accidental CLI or process side effect must fail this mock check.
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("resource side effect"))
    assert evaluate(queue=[], work_completed=True)["action"] == "request_exit"
    assert evaluate(queue=[item("blocked", executable=False)])["exit_required"]
    with pytest.raises(ValueError, match="completion conflicts"):
        evaluate(work_completed=True)


def test_unknown_control_bound_blocks_start_without_fabricating_platform_evidence():
    result = evaluate(instance_bound_utc=None)
    assert result["action"] == "blocked" and result["retain_instance"]
    assert "deadline_utc" not in result and "deadline_evidence" not in result


def test_duration_control_uses_pre_request_time_and_smaller_confirmed_duration():
    assert lifecycle.conservative_duration_boundary(NOW.isoformat(), 48, 48) == BOUND
    assert lifecycle.conservative_duration_boundary(NOW, 48, 24) == NOW + timedelta(hours=24)
    assert lifecycle.conservative_duration_boundary(NOW, 48, 72) == BOUND
    with pytest.raises(ValueError, match="UTC"):
        lifecycle.conservative_duration_boundary(NOW.replace(tzinfo=None), 48, 48)


@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan"), True, "48"])
def test_unknown_or_invalid_duration_is_rejected(value):
    with pytest.raises(ValueError, match="finite positive"):
        lifecycle.conservative_duration_boundary(NOW, 48, value)


def test_queue_is_validated_and_unauthorized_work_cannot_be_selected():
    assert evaluate(queue=[item("unauthorized", authorized=False)])["exit_required"]
    with pytest.raises(ValueError, match="unique"):
        evaluate(queue=[item("same"), item("same")])
    with pytest.raises(ValueError, match="boolean"):
        evaluate(queue=[item("text-permission", authorized="yes")])
    with pytest.raises(ValueError, match="boolean"):
        evaluate(scientific_admitted="false")
