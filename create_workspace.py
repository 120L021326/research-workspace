"""Generate an independent research workspace from the bundled sample."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
PAYLOAD = HERE / "workspace"
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
            *(f"lpt{i}" for i in range(1, 10))}
TOKENS = ("{{PROJECT_NAME}}", "{{PROJECT_TITLE}}", "{{PROJECT_OBJECTIVE}}", "{{LIBRARY_ROOT}}")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def is_reparse(path: Path) -> bool:
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        return True
    return bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400) if path.exists() else False


def clean_ancestors(path: Path) -> None:
    for ancestor in (path, *path.parents):
        if ancestor.exists() or ancestor.is_symlink():
            if is_reparse(ancestor):
                raise ValueError(f"directory links are not allowed: {ancestor}")


def within(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def looks_like_workspace(path: Path) -> bool:
    return ((path / "research/workflow.json").is_file()
            or ((path / "AGENTS.md").is_file() and (path / "research").is_dir()
                and (path / "scripts/research.py").is_file()))


def validate_target(target: Path, library_root: Path | None) -> Path:
    if not target.is_absolute():
        raise ValueError("--target must be an absolute directory")
    clean_ancestors(target)
    target = target.resolve()
    if target.exists():
        raise ValueError(f"target already exists: {target}")
    if within(target, HERE) or (library_root and within(target, library_root)):
        raise ValueError(f"target must be outside the library/template: {target}")
    for ancestor in target.parents:
        if looks_like_workspace(ancestor):
            raise ValueError(f"target must be outside another research workspace: {ancestor}")
    return target


def payload_files() -> list[Path]:
    files = []
    for base, dirs, names in os.walk(PAYLOAD, followlinks=False):
        parent = Path(base)
        for name in dirs + names:
            if is_reparse(parent / name):
                raise ValueError(f"sample contains a directory link: {parent / name}")
        dirs[:] = [name for name in dirs if name not in {
            ".git", ".venv", ".haios", "__pycache__", ".pytest_cache", ".test-tmp"}]
        for name in names:
            if name.startswith(".env") or name.endswith((".pyc", ".pyo", ".dpapi", ".pem", ".key")):
                continue
            file = parent / name
            if file.relative_to(PAYLOAD).as_posix() in {
                    "research/index/experiments.json", "research/runtime-manifest.json"}:
                continue
            files.append(file)
    return sorted(files)


def generate(name: str, title: str, objective: str, target: Path | None = None,
             library_root: Path | None = None) -> dict:
    if not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", name) or name.casefold() in RESERVED:
        raise ValueError("--name must be a safe lowercase slug, not a Windows reserved name")
    if not title.strip() or not objective.strip() or any(c in title + objective for c in ("\0", "\r")):
        raise ValueError("title and objective must be nonempty text without control characters")
    if "\n" in title:
        raise ValueError("title must be one line")
    if library_root is not None:
        library_root = Path(library_root)
        if not library_root.is_absolute() or not library_root.is_dir():
            raise ValueError("--library-root must name an existing absolute directory")
        clean_ancestors(library_root)
        library_root = library_root.resolve()
    default_parent = (library_root or HERE).parent
    target = validate_target(Path(target or default_parent / f"{name}_workspace"), library_root)
    library_label = str(library_root) if library_root else "literature/"
    files = payload_files()
    required = {"scripts/research.py", "scripts/research_flow.py", "scripts/compute.py",
                "docs/TERMINOLOGY.md", "docs/CLEANUP.md", ".agents/skills/manage-project-research/SKILL.md",
                "research/authorization.json", "configs/compute/haios.json", "configs/compute/5090.json"}
    available = {f.relative_to(PAYLOAD).as_posix() for f in files}
    if not required <= available:
        raise ValueError("sample runtime or workflow rules are incomplete")
    auth = json.loads((PAYLOAD / "research/authorization.json").read_text("utf8"))
    if auth.get("authorized") is not False or auth.get("max_total_gpu_seconds") != 0:
        raise ValueError("template must have scientific execution disabled and zero GPU budget")
    for profile in ("haios", "5090"):
        config = json.loads((PAYLOAD / f"configs/compute/{profile}.json").read_text("utf8"))
        if config.get("enabled") is not False or config.get("gpu_count") != 0:
            raise ValueError(f"template must have {profile} disabled and zero GPUs")
    mapping = dict(zip(TOKENS, (name, title.strip(), objective.strip(), library_label)))
    generated = []
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir()
    try:
        sources = [(source, source.relative_to(PAYLOAD)) for source in files]
        sources.append((HERE / "LICENSE", Path("LICENSE")))
        for source, relative in sources:
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            data = source.read_bytes()
            template_sha = digest(data)
            if source.suffix in {".md", ".yaml"}:
                text = data.decode("utf8")
                text = re.sub(r"\{\{[A-Z_]+\}\}", lambda m: mapping.get(m[0], m[0]), text)
                data = text.encode("utf8")
            destination.write_bytes(data)
            generated.append({"path": relative.as_posix(), "sha256": digest(data), "bytes": len(data),
                              "template_sha256": template_sha})
        for folder in ("research/ideas", "research/experiments", "research/reports",
                       "research/report-seals", "research/index", "src", "results", "runs"):
            (target / folder).mkdir(parents=True, exist_ok=True)
        workflow_path = target / "research/workflow.json"
        workflow = json.loads(workflow_path.read_text("utf8"))
        workflow["authorization"]["sha256"] = digest((target / "research/authorization.json").read_bytes())
        write_json(workflow_path, workflow)
        for item in generated:
            if item["path"] == "research/workflow.json":
                item["sha256"] = digest(workflow_path.read_bytes())
                item["bytes"] = workflow_path.stat().st_size
        write_json(target / "research/provenance/creation.json", {
            "schema": "workspace-creation-v1", "id": str(uuid.uuid4()),
            "at_utc": datetime.now(timezone.utc).isoformat(), "name": name, "title": title,
            "objective": objective, "library_root": library_label, "target": str(target),
            "creation_is_not_research_authorization": True, "files": generated})
        command = [sys.executable, "-B", "-X", "utf8", str(target / "scripts/research.py"), "--root", str(target)]
        for operation in ("runtime-refresh", "rebuild", "check"):
            verified = subprocess.run([*command, operation], check=True, capture_output=True, encoding="utf8")
        return {"ok": True, "target": str(target), "files": len(generated),
                "check": json.loads(verified.stdout), "research_authorized": False}
    except Exception:
        # This exact directory was created exclusively above. Never remove a pre-existing target.
        clean_ancestors(target)
        if target.is_dir() and target.parent == target.resolve().parent:
            shutil.rmtree(target)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--objective", required=True)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--library-root", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(generate(args.name, args.title, args.objective, args.target, args.library_root),
                         ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        detail = (exc.stderr or exc.stdout or str(exc)) if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        print(json.dumps({"ok": False, "error": str(detail)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
