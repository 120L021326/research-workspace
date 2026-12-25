"""Pure next-step decisions for an already allocated, project-owned session.

Callers supply fresh facts and enact decisions in their own controllers. This
module does not contact HAIOS, run commands, prove scientific admission, or release
resources. A duration-derived bound can constrain subsequent admitted work; its
source remains distinct from a platform-reported expiry in the compute receipt.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Mapping, Sequence


WORK_KINDS = frozenset({"preparation", "reference", "science", "review", "repair"})


def _utc(value: datetime | str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.utcoffset() is None or result.utcoffset().total_seconds() != 0:
        raise ValueError("absolute UTC timestamp required")
    return result.astimezone(timezone.utc)


def conservative_duration_boundary(
    requested_before_utc: datetime | str, requested_hours: float, confirmed_hours: float,
) -> datetime:
    """Return an earlier control bound, not a certified platform expiration.

    requested_before_utc must be the UTC observation before issuing create;
    confirmed_hours is the positive duration returned by the platform. Using the
    earlier observation and the smaller duration cannot extend the accepted lease.
    The caller must retain their underlying observations and source identities.
    """
    for value in (requested_hours, confirmed_hours):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("requested and confirmed duration must be finite positive hours")
    return _utc(requested_before_utc) + timedelta(hours=min(requested_hours, confirmed_hours))


def evaluate_session(
    *, now_utc: datetime | str, instance_bound_utc: datetime | str | None,
    queue: Sequence[Mapping] = (), preparation_available: bool = False,
    scientific_admitted: bool = False, ordinary_error: bool = False,
    phase_eta_utc: datetime | str | None = None, command_timeout_reached: bool = False,
    run_limit_reached: bool = False, work_completed: bool = False,
    user_stop: bool = False, resources_safe: bool = True,
    lifecycle_authorized: bool = False, child_running: bool = False,
    exit_storage_verified: bool = False,
) -> dict:
    """Decide the next action without mutations or authorization side effects.

    Each queue item has id, kind, authorized and executable. These are validated
    facts from the caller, not permissions granted here. Science additionally
    requires scientific_admitted. preparation_available means a legal, bounded
    preparation step exists even if it has not yet received a queue ID.

    instance_bound_utc is the earliest real hard limit or a conservatively derived
    control upper bound. phase_eta_utc only annotates overdue estimates. Command
    timeout stops the current child and permits repair on the same instance; a
    frozen run limit stops that run and allows remaining preparation/review. The
    caller must update queue state before re-evaluating a completed or stopped run.
    Hard stop signals take precedence over malformed next-work queue metadata or
    an inconsistent all-work-completed flag, so those errors cannot mask a stop.

    resources_safe=False denotes a safety/identity/permission condition that cannot
    be satisfied in place; recoverable errors use ordinary_error instead.
    exit_storage_verified is a separately checked fresh, complete account scan.
    release_ready is a prerequisite hint, never a platform release command or proof
    of a terminal platform state.
    """
    now = _utc(now_utc)
    bound = _utc(instance_bound_utc) if instance_bound_utc is not None else None
    eta = _utc(phase_eta_utc) if phase_eta_utc is not None else None
    flags = (preparation_available, scientific_admitted, ordinary_error, command_timeout_reached,
             run_limit_reached, work_completed, user_stop, resources_safe, lifecycle_authorized,
             child_running, exit_storage_verified)
    if any(type(value) is not bool for value in flags):
        raise ValueError("session state facts must be boolean")
    result = {"action": None, "work_id": None, "reason": None, "stop_child": False,
              "retain_instance": True, "exit_required": False, "release_ready": False,
              "eta_overdue": eta is not None and now >= eta}

    def decision(action, reason, *, exit_required=False, work_id=None):
        result.update(action=action, reason=reason, work_id=work_id,
                      stop_child=action == "stop_child", exit_required=exit_required,
                      retain_instance=not exit_required,
                      release_ready=exit_required and not child_running and exit_storage_verified)
        return result

    exit_reason = (
        "user_stop" if user_stop else
        "lifecycle_not_authorized" if not lifecycle_authorized else
        "unrecoverable_resource_condition" if not resources_safe else
        "instance_hard_boundary" if bound is not None and now >= bound else None
    )
    if exit_reason:
        return decision("stop_child" if child_running else "request_exit", exit_reason, exit_required=True)
    if bound is None:
        return decision("stop_child" if child_running else "blocked", "instance_control_bound_unknown")
    if command_timeout_reached or ordinary_error:
        return decision("stop_child" if child_running else "repair_same_instance",
                        "command_timeout" if command_timeout_reached else "ordinary_error")
    if run_limit_reached and child_running:
        return decision("stop_child", "scientific_run_boundary")
    ids = set()
    candidates = []
    for item in queue:
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), str) or not item["id"].strip():
            raise ValueError("queue item requires a nonempty ID")
        if item["id"] in ids or item.get("kind") not in WORK_KINDS:
            raise ValueError("queue IDs must be unique and work kinds known")
        ids.add(item["id"])
        if type(item.get("authorized")) is not bool or type(item.get("executable")) is not bool:
            raise ValueError("queue authorization and executable facts must be boolean")
        if item["authorized"] and item["executable"]:
            if item["kind"] != "science" or (scientific_admitted and not run_limit_reached):
                candidates.append(item)
    if work_completed and (candidates or preparation_available):
        raise ValueError("all-work completion conflicts with executable remaining work")
    if work_completed:
        return decision("stop_child" if child_running else "request_exit", "all_authorized_work_completed",
                        exit_required=True)
    if child_running:
        return decision("continue_same_instance", "owned_work_in_progress")
    if candidates:
        return decision("continue_same_instance", "authorized_next_work", work_id=candidates[0]["id"])
    if preparation_available:
        return decision("continue_same_instance", "authorized_bounded_preparation")
    return decision("request_exit", "no_executable_or_bounded_preparation", exit_required=True)
