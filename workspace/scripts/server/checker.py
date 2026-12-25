"""Fixed read-only checker for one execution directory and frozen execution SHA."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path


def check(run_path, experiment_id, execution_sha256):
    run = Path(run_path).resolve(strict=True)
    path = run / "execution.json"
    if hashlib.sha256(path.read_bytes()).hexdigest() != execution_sha256:
        raise ValueError("execution identity changed")
    execution = json.loads(path.read_text(encoding="utf-8"))
    if execution.get("experiment_id") != experiment_id:
        raise ValueError("experiment identity mismatch")
    result = {"experiment_id": experiment_id, "backend": execution["backend"],
              "completion_recorded": False, "state": "unknown", "scientific_success": False}
    completion_path = run / "completion.json"
    if completion_path.is_file():
        completion = json.loads(completion_path.read_text(encoding="utf-8"))
        expected = {"experiment_id": experiment_id, "execution_sha256": execution_sha256,
                    "protocol_sha256": execution["protocol_sha256"], "backend": execution["backend"],
                    "identity": execution["identity"]}
        if any(completion.get(key) != value for key, value in expected.items()):
            raise ValueError("completion identity mismatch")
        result.update(completion_recorded=True, exit_code=completion["exit_code"],
                      execution_counts=completion["execution_counts"],
                      state="completed" if completion["exit_code"] == 0 else "failed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_path"); parser.add_argument("experiment_id"); parser.add_argument("execution_sha256")
    args = parser.parse_args()
    print(json.dumps(check(args.run_path, args.experiment_id, args.execution_sha256), ensure_ascii=False))
