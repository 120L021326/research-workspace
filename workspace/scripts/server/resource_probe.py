"""Bounded read-only Linux probe; emits no credentials or model-quality claims."""
from __future__ import annotations
import hashlib
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time


def available(device, processes):
    """Default exclusive policy: no compute jobs, little memory use, low load."""
    return (not any(item["gpu_uuid"] == device["uuid"] for item in processes)
            and isinstance(device.get("memory_used_mib"), int)
            and isinstance(device.get("utilization_percent"), int)
            and device["memory_used_mib"] <= 512 and device["utilization_percent"] <= 5)


def integer_or_unknown(value):
    try:
        number = int(value.strip())
        return number if number >= 0 else None
    except ValueError:
        return None


def gpu_snapshot():
    result = subprocess.run(["nvidia-smi", "--query-gpu=uuid,name,memory.total,memory.used,utilization.gpu",
                             "--format=csv,noheader,nounits"], check=True, capture_output=True, text=True, timeout=10)
    devices = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) != 5:
            raise ValueError("GPU query schema changed")
        devices.append({"uuid": row[0].strip(), "name": row[1].strip(),
                        "memory_total_mib": integer_or_unknown(row[2]),
                        "memory_used_mib": integer_or_unknown(row[3]),
                        "utilization_percent": integer_or_unknown(row[4])})
    result = subprocess.run(["nvidia-smi", "--query-compute-apps=gpu_uuid,pid,used_gpu_memory",
                             "--format=csv,noheader,nounits"], check=True, capture_output=True, text=True, timeout=10)
    processes = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) != 3:
            raise ValueError("GPU process query schema changed")
        processes.append({"gpu_uuid": row[0].strip(), "pid": integer_or_unknown(row[1]),
                          "memory_used_mib": integer_or_unknown(row[2])})
    for device in devices:
        device["exclusive_usable"] = available(device, processes)
    return devices, processes


def storage_inventory(scope, project, max_seconds=120):
    root = Path(scope).resolve(strict=True)
    if not root.is_dir() or root == Path("/"):
        raise ValueError("existing bounded storage scope required")
    project = Path(project).resolve()
    total = 0
    allocated = 0
    project_total = 0
    project_allocated = 0
    seen = set()
    project_seen = set()
    issues = []
    children = {}
    began = time.monotonic()
    bounded_out = False
    def issue(error):
        if len(issues) < 20:
            issues.append(str(error))
    def is_link(path):
        return path.is_symlink() or getattr(path, "is_junction", lambda: False)()
    def count(path):
        nonlocal total, allocated, project_total, project_allocated
        stat = path.lstat()  # Count the link inode itself, never its target.
        inode = (stat.st_dev, stat.st_ino)
        blocks = getattr(stat, "st_blocks", (stat.st_size + 511) // 512) * 512
        if path.is_relative_to(project) and inode not in project_seen:
            project_seen.add(inode)
            project_total += stat.st_size
            project_allocated += blocks
        if inode in seen:
            return
        seen.add(inode)
        total += stat.st_size
        allocated += blocks
        if path != root:
            top = path.relative_to(root).parts[0]
            children[top] = children.get(top, 0) + stat.st_size
    for directory, directories, files in os.walk(root, onerror=issue, followlinks=False):
        if time.monotonic() - began >= max_seconds:
            bounded_out = True
            break
        try:
            count(Path(directory))
        except OSError as exc:
            issue(type(exc).__name__ + ": directory metadata unavailable")
        for name in directories + files:
            path = Path(directory) / name
            if not is_link(path) and not path.resolve().is_relative_to(root):
                issue("unfollowed link: " + str(path.relative_to(root)))
        for name in list(directories):
            path = Path(directory) / name
            if is_link(path):
                directories.remove(name)
                try:
                    count(path)
                except OSError as exc:
                    issue(type(exc).__name__ + ": " + str(path.relative_to(root)))
            elif os.path.ismount(path):
                issue("unscanned child mount: " + str((Path(directory) / name).relative_to(root)))
                directories.remove(name)
        for name in files:
            if time.monotonic() - began >= max_seconds:
                bounded_out = True
                break
            path = Path(directory) / name
            try:
                count(path)
            except OSError as exc:
                issue(type(exc).__name__ + ": " + str(path.relative_to(root)))
        if bounded_out:
            break
    if bounded_out:
        issue("scan exceeded its bounded time; bytes are a lower bound, not a quota")
    return {"storage_scope": str(root), "storage_scope_bytes": max(total, allocated),
            "storage_scope_apparent_bytes": total, "storage_scope_allocated_bytes": allocated,
            "project_bytes": max(project_total, project_allocated) if project.is_relative_to(root) else None,
            "project_apparent_bytes": project_total if project.is_relative_to(root) else None,
            "project_allocated_bytes": project_allocated if project.is_relative_to(root) else None,
            "project_within_storage_scope": project.is_relative_to(root),
            "project_exists": project.is_dir(), "accounting_complete": not issues,
            "accounting_partial": bool(issues), "scan_elapsed_seconds": time.monotonic() - began,
            "scan_max_seconds": max_seconds, "quota_verified": False,
            "accounting_method": "account and project separately max(apparent,allocated) unique inodes including directories; link inode bytes counted, targets/child mounts not followed",
            "accounting_issues": issues,
            "top_level_bytes": [{"name": key, "bytes": value, "ownership": "unclassified"}
                                for key, value in sorted(children.items(), key=lambda x: (-x[1], x[0]))[:40]],
            "free_disk_bytes": shutil.disk_usage(root).free,
            "filesystem_used_bytes": shutil.disk_usage(root).used}


def storage_mount_inventory(scope):
    """Identify the measured mount, without treating shared filesystem df as a quota."""
    try:
        result = subprocess.run(["findmnt", "--json", "--submounts", "--target", str(scope),
                                 "--output", "TARGET,SOURCE"], check=True, capture_output=True,
                                text=True, timeout=10)
        mounts = []
        def flatten(rows):
            for row in rows:
                source = row["source"]
                if not isinstance(source, str) or "@" in source or "://" in source:
                    source = "withheld"
                mounts.append({"target": row["target"], "source": source})
                flatten(row.get("children", []))
        flatten(json.loads(result.stdout)["filesystems"])
        scope = str(Path(scope).resolve())
        own = [row for row in mounts if row["target"] == scope]
        nested = [row for row in mounts if row["target"].startswith(scope.rstrip("/") + "/")]
        return {"scope_mount_source": own[0]["source"] if len(own) == 1 else None,
                "scope_is_mount_root": len(own) == 1, "nested_mounts": nested,
                "mount_inventory_complete": True}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return {"scope_mount_source": None, "scope_is_mount_root": False,
                "nested_mounts": None, "mount_inventory_complete": False}


def inspect(project_root, storage_scope=None, max_seconds=120):
    if isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)) or not 0 < max_seconds <= 300:
        raise ValueError("storage scan must be bounded to positive seconds at most 300")
    project = Path(project_root).resolve()
    storage = storage_inventory(storage_scope or project, project, max_seconds)
    mounts = storage_mount_inventory(storage["storage_scope"])
    if not mounts["mount_inventory_complete"] or mounts["nested_mounts"]:
        storage["accounting_complete"] = False
        storage["accounting_partial"] = True
        storage["accounting_issues"].append("mount inventory incomplete or child mounts unscanned")
    gpu_error = None
    try:
        gpus, processes = gpu_snapshot()
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        gpus, processes = [], []
        gpu_error = type(exc).__name__
    machine_file = Path("/etc/machine-id")
    machine = machine_file.read_text().strip() if machine_file.is_file() else socket.gethostname()
    identity = socket.gethostname() + ":" + hashlib.sha256(machine.encode()).hexdigest()[:16]
    return {"schema": "compute-inspection-v1", "checked_at_utc": datetime.now(timezone.utc).isoformat(),
                      "identity": identity, "project_root": str(project),
                      "workspace_bytes": storage["storage_scope_bytes"],
                      "workspace_bytes_scope": "storage_scope_for_inspection; admission receipt uses project_bytes",
                      **storage, **mounts,
                      "gpu_probe_error": gpu_error, "python_version": sys.version.split()[0],
                      "python_executable": sys.executable,
                      "gpu_available": bool(gpus) and all(item["exclusive_usable"] for item in gpus),
                      "gpu_count": len(gpus), "gpu_devices": gpus, "gpu_processes": processes,
                      "availability_policy": "exclusive; no compute process; memory used <=512MiB; utilization <=5%; unknown rejects",
                      "authorization_granted": False, "admission_eligible": False,
                      "platform_deadline": "unknown"}


def main():
    project = sys.argv[1]
    scope = sys.argv[2] if len(sys.argv) > 2 else None
    maximum = float(sys.argv[3]) if len(sys.argv) > 3 else 120
    print(json.dumps(inspect(project, scope, maximum)))


if __name__ == "__main__":
    main()
