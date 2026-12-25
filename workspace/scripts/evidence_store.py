"""Read frozen historical bytes without restoring retired files into the workspace.

Only ``historical`` reads may use a relocation. Admission and launch must use
``active`` reads, which require a regular current file inside the project.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import zipfile


# Current navigation, handoff and operating rules are not historical evidence.
# Paths are workspace-relative: a copy inside a frozen run stays frozen.
CURRENT_DOCUMENT_PATHS = frozenset({
    "README.md", "AGENTS.md",
    ".agents/skills/manage-project-research/SKILL.md",
    "docs/AUTONOMY.md", "docs/PROTOCOL.md", "docs/COMPUTE.md",
    "docs/STORAGE.md", "docs/CLEANUP.md", "docs/TERMINOLOGY.md",
    "docs/SERVER_TROUBLESHOOTING.md", "docs/preallocation/CURRENT_SESSION.md",
    "research/STATE.md", "research/START_HERE.md", "research/IDEA_INDEX.md",
    "research/HYPOTHESES.md", "research/USER_CONTEXT.md",
    "research/WORKFLOW.md", "research/STRATEGY.md",
    "research/history/relocations.json",
})


def is_current_document(relative):
    if not isinstance(relative, str):
        return False
    relative = relative.replace("\\", "/")
    return relative in CURRENT_DOCUMENT_PATHS or bool(re.fullmatch(r"research/ideas/[^/]+\.md", relative))


class EvidenceStoreError(ValueError):
    pass


def is_reparse(path):
    """Refuse Windows reparse entries also on Python 3.11 (no is_junction)."""
    path = Path(path)
    if path.is_symlink():
        return True
    junction = getattr(path, "is_junction", None)
    if callable(junction) and junction():
        return True
    try:
        return bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
    except (FileNotFoundError, NotADirectoryError):
        return False


class EvidenceStore:
    def __init__(self, root, catalog="research/history/relocations.json"):
        self.root = Path(root).resolve()
        self.catalog_path = self._path(catalog)

    def _path(self, relative):
        if not isinstance(relative, str) or not relative.strip():
            raise EvidenceStoreError("nonempty root-relative evidence path required")
        relative = relative.replace("\\", "/")
        path = Path(relative)
        if path.is_absolute() or re.match(r"^[A-Za-z]:", relative) or ".." in path.parts:
            raise EvidenceStoreError("evidence path escapes workspace")
        candidate = self.root / path
        for parent in (candidate, *candidate.parents):
            if parent == self.root:
                break
            if is_reparse(parent):
                raise EvidenceStoreError("evidence refuses symlink/junction paths")
        result = candidate.resolve()
        if result == self.root or not result.is_relative_to(self.root):
            raise EvidenceStoreError("evidence path escapes workspace")
        return result

    def _identity(self, ref):
        if not isinstance(ref, dict):
            raise EvidenceStoreError("frozen reference needs path and sha256")
        path = self._path(ref.get("path"))
        expected = ref.get("sha256")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise EvidenceStoreError("invalid frozen evidence sha256")
        return path, expected

    @staticmethod
    def _json(raw):
        try:
            value = json.loads(raw.decode("utf8"), parse_constant=lambda x: (_ for _ in ()).throw(
                EvidenceStoreError("nonfinite evidence JSON")))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise EvidenceStoreError("cannot read evidence JSON") from exc
        if not isinstance(value, dict):
            raise EvidenceStoreError("evidence JSON object required")
        return value

    def _catalog(self):
        if not self.catalog_path.is_file():
            return {"entries": [], "approved_library_roots": []}
        value = self._json(self.catalog_path.read_bytes())
        if value.get("schema") != "evidence-relocations-v1" or not isinstance(value.get("entries"), list):
            raise EvidenceStoreError("invalid evidence relocation catalog")
        return value

    def resolve(self, ref, *, context="historical"):
        """Return bytes and their verified storage metadata; never extract ZIPs."""
        if context not in {"historical", "active"}:
            raise EvidenceStoreError("evidence context must be historical or active")
        path, expected = self._identity(ref)
        relative = path.relative_to(self.root).as_posix()
        if path.is_file():
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() == expected:
                if "bytes" in ref and ref["bytes"] != len(raw):
                    raise EvidenceStoreError("frozen evidence byte count differs")
                return raw, {"path": relative, "sha256": expected, "bytes": len(raw), "storage": "local"}
        if context == "active":
            raise EvidenceStoreError("active evidence missing or frozen evidence changed (frozen file changed); archive fallback forbidden: " + relative)
        catalog = self._catalog()
        matches = [item for item in catalog["entries"] if item.get("path") == relative and item.get("sha256") == expected]
        if len(matches) != 1:
            raise EvidenceStoreError("frozen file changed or evidence missing: " + relative)
        item = matches[0]
        size = item.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise EvidenceStoreError("invalid relocated evidence byte count")
        if "archive" in item:
            archive = self._path(item["archive"])
            member = "objects/" + expected
            if item.get("member") != member:
                raise EvidenceStoreError("archive member must be objects/SHA256")
            try:
                with zipfile.ZipFile(archive) as package:
                    infos = package.infolist()
                    names = [info.filename for info in infos]
                    if len(names) != len(set(names)) or any(not re.fullmatch(r"objects/[0-9a-f]{64}", name) for name in names):
                        raise EvidenceStoreError("duplicate or unsafe archive members")
                    info = package.getinfo(member)
                    if info.file_size != size:
                        raise EvidenceStoreError("archive evidence byte count differs")
                    raw = package.read(info)
            except (OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
                raise EvidenceStoreError("cannot read historical archive evidence") from exc
            storage = "archived_read_only"
        elif "external_path" in item:
            declared_external = Path(item["external_path"])
            if not declared_external.is_absolute():
                raise EvidenceStoreError("external literature evidence needs an absolute source path")
            external = declared_external.resolve()
            root_values = catalog.get("approved_library_roots", [])
            if not isinstance(root_values, list) or any(not Path(value).is_absolute() for value in root_values):
                raise EvidenceStoreError("approved library roots must be absolute")
            roots = [Path(value).resolve() for value in root_values]
            if not external.is_absolute() or not any(external != base and external.is_relative_to(base) for base in roots):
                raise EvidenceStoreError("external literature evidence outside approved library roots")
            for parent in (declared_external, *declared_external.parents):
                if is_reparse(parent):
                    raise EvidenceStoreError("external literature evidence refuses links")
            try:
                raw = external.read_bytes()
            except OSError as exc:
                raise EvidenceStoreError("external literature evidence unavailable") from exc
            storage = "external_library_read_only"
        else:
            raise EvidenceStoreError("relocation requires archive or approved literature source")
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != expected:
            raise EvidenceStoreError("relocated evidence integrity mismatch")
        if "bytes" in ref and ref["bytes"] != size:
            raise EvidenceStoreError("frozen evidence byte count differs")
        return raw, {"path": relative, "sha256": expected, "bytes": size, "storage": storage,
                     "historical_only": True}

    def read_bytes(self, ref, *, context="historical"):
        return self.resolve(ref, context=context)[0]

    def read_json(self, ref, *, context="historical"):
        return self._json(self.read_bytes(ref, context=context))

    def verify_ref(self, ref, *, context="historical"):
        if context == "historical":
            path, _ = self._identity(ref)
            relative = path.relative_to(self.root).as_posix()
            if is_current_document(relative):
                # Do not claim the old hash is verified or replace it with today's
                # bytes. Explicit reads and active inputs still use strict resolve.
                return {"path": relative, "storage": "current_document",
                        "frozen_identity_verified": False}
        return self.resolve(ref, context=context)[1]
