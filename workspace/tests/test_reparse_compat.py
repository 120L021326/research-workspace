"""Python 3.11 must reject Windows reparse entries without Path.is_junction."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
from evidence_store import EvidenceStore, EvidenceStoreError, is_reparse


def no_junction_api(monkeypatch):
    for owner in type(Path()).__mro__:
        if "is_junction" in owner.__dict__:
            monkeypatch.delattr(owner, "is_junction")
    assert not callable(getattr(Path, "is_junction", None))


def flag_as_reparse(monkeypatch, path):
    original = Path.lstat

    class StatWithReparse:
        def __init__(self, observed):
            self.observed = observed
            self.st_file_attributes = getattr(observed, "st_file_attributes", 0) | 0x400

        def __getattr__(self, name):
            return getattr(self.observed, name)

    def lstat(candidate, *args, **kwargs):
        observed = original(candidate, *args, **kwargs)
        return StatWithReparse(observed) if candidate == path else observed

    monkeypatch.setattr(Path, "lstat", lstat)


def module(name):
    spec = importlib.util.spec_from_file_location("compat_" + name, PROJECT / "scripts" / (name + ".py"))
    value = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = value
    spec.loader.exec_module(value)
    return value


def test_active_evidence_rejects_lstat_flag_without_junction_api(tmp_path, monkeypatch):
    no_junction_api(monkeypatch)
    linked = tmp_path / "linked"
    linked.mkdir()
    source = linked / "source.json"
    source.write_bytes(b"immutable source")
    flag_as_reparse(monkeypatch, linked)
    assert is_reparse(linked)
    ref = {"path": "linked/source.json", "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    with pytest.raises(EvidenceStoreError, match="symlink/junction"):
        EvidenceStore(tmp_path).verify_ref(ref, context="active")
    if (PROJECT / "scripts/research_gates.py").is_file():
        gates = module("research_gates")
        with pytest.raises(gates.GateError, match="symlink/junction"):
            gates.relative_path(tmp_path, ref["path"])


def test_external_library_parent_reparse_flag_is_rejected(tmp_path, monkeypatch):
    no_junction_api(monkeypatch)
    root, library = tmp_path / "project", tmp_path / "library"
    history = root / "research/history"
    history.mkdir(parents=True)
    linked = library / "linked"
    linked.mkdir(parents=True)
    source = linked / "paper.pdf"
    source.write_bytes(b"paper")
    ref = {"path": "literature/paper.pdf", "sha256": hashlib.sha256(b"paper").hexdigest(), "bytes": 5}
    (history / "relocations.json").write_text(json.dumps({"schema": "evidence-relocations-v1",
        "approved_library_roots": [str(library)], "entries": [dict(ref, external_path=str(source))]}))
    flag_as_reparse(monkeypatch, linked)
    with pytest.raises(EvidenceStoreError, match="refuses links"):
        EvidenceStore(root).read_bytes(ref)


@pytest.mark.parametrize("name,function", [(name, function) for name, function in (
    ("compute", "whole_tree_bytes"), ("research_flow", "_local_bytes"))
    if (PROJECT / "scripts" / (name + ".py")).is_file()])
def test_tree_accounting_rejects_reparse_flag_without_api(tmp_path, monkeypatch, name, function):
    no_junction_api(monkeypatch)
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "keep.json").write_bytes(b"target evidence")
    flag_as_reparse(monkeypatch, linked)
    implementation = module(name)
    with pytest.raises(ValueError, match="symlink|junction"):
        getattr(implementation, function)(tmp_path)
    assert (linked / "keep.json").read_bytes() == b"target evidence"


def test_actual_same_root_junction_lstat_is_rejected_without_api(tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows FILE_ATTRIBUTE_REPARSE_POINT integration")
    target, link = tmp_path / "real", tmp_path / "linked"
    target.mkdir()
    (target / "source.json").write_bytes(b"same root evidence")
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    subprocess.run(["powershell", "-NoProfile", "-Command",
        "New-Item -ItemType Junction -Path " + quote(link) + " -Target " + quote(target) + " | Out-Null"],
        check=True, capture_output=True, text=True)
    try:
        assert link.lstat().st_file_attributes & 0x400
        no_junction_api(monkeypatch)
        assert is_reparse(link)
        ref = {"path": "linked/source.json", "sha256": hashlib.sha256(b"same root evidence").hexdigest()}
        with pytest.raises(EvidenceStoreError, match="symlink/junction"):
            EvidenceStore(tmp_path).verify_ref(ref, context="active")
        if (PROJECT / "scripts/research_gates.py").is_file():
            gates = module("research_gates")
            with pytest.raises(gates.GateError, match="symlink/junction"):
                gates.relative_path(tmp_path, ref["path"])
    finally:
        # Remove the junction entry only. The target and its evidence survive.
        os.rmdir(link)
    assert (target / "source.json").read_bytes() == b"same root evidence"
