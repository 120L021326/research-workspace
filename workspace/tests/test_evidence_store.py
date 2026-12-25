"""Historical relocation must never relax executable input checks."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evidence_store import CURRENT_DOCUMENT_PATHS, EvidenceStore, EvidenceStoreError


def archived(root, raw=b"old frozen workflow", relative="docs/frozen-baseline.md"):
    digest = hashlib.sha256(raw).hexdigest()
    folder = root / "research/history"
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(folder / "evidence.zip", "w") as package:
        package.writestr("objects/" + digest, raw)
    ref = {"path": relative, "sha256": digest, "bytes": len(raw)}
    entry = dict(ref, archive="research/history/evidence.zip", member="objects/" + digest)
    (folder / "relocations.json").write_text(json.dumps({"schema": "evidence-relocations-v1",
        "entries": [entry], "approved_library_roots": []}), encoding="utf8")
    return ref


def test_same_path_old_bytes_are_historical_only(tmp_path):
    ref = archived(tmp_path)
    (tmp_path / ref["path"]).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / ref["path"]).write_text("current changed workflow", encoding="utf8")
    store = EvidenceStore(tmp_path)
    assert store.read_bytes(ref) == b"old frozen workflow"
    assert store.verify_ref(ref)["storage"] == "archived_read_only"
    with pytest.raises(EvidenceStoreError, match="fallback forbidden"):
        store.read_bytes(ref, context="active")


def test_missing_active_input_cannot_be_resurrected_from_archive(tmp_path):
    ref = archived(tmp_path, relative="data/frozen-input.json")
    assert EvidenceStore(tmp_path).read_bytes(ref) == b"old frozen workflow"
    with pytest.raises(EvidenceStoreError, match="fallback forbidden"):
        EvidenceStore(tmp_path).read_bytes(ref, context="active")


@pytest.mark.parametrize("corruption", ["bytes", "member", "duplicate", "missing"])
def test_archive_corruption_is_rejected(tmp_path, corruption):
    ref = archived(tmp_path)
    archive = tmp_path / "research/history/evidence.zip"
    catalog = tmp_path / "research/history/relocations.json"
    if corruption == "member":
        value = json.loads(catalog.read_text())
        value["entries"][0]["member"] = "../outside"
        catalog.write_text(json.dumps(value))
    elif corruption == "missing":
        archive.unlink()
    else:
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("objects/" + ref["sha256"], b"tampered" if corruption == "bytes" else b"old frozen workflow")
            if corruption == "duplicate":
                package.writestr("objects/" + ref["sha256"], b"old frozen workflow")
    with pytest.raises(EvidenceStoreError):
        EvidenceStore(tmp_path).read_bytes(ref)


def test_frozen_json_is_read_without_extraction(tmp_path):
    ref = archived(tmp_path, b'{"schema":"old-json"}', "old/receipt.json")
    assert EvidenceStore(tmp_path).read_json(ref)["schema"] == "old-json"
    assert not (tmp_path / "old").exists()


def test_external_literature_requires_explicit_root_and_is_not_active(tmp_path):
    project, library = tmp_path / "project", tmp_path / "library"
    library.mkdir()
    source = library / "paper.pdf"
    source.write_bytes(b"paper identity")
    ref = archived(project, b"paper identity", "literature/papers/paper.pdf")
    catalog_path = project / "research/history/relocations.json"
    entry = dict(ref, external_path=str(source))
    catalog_path.write_text(json.dumps({"schema": "evidence-relocations-v1", "entries": [entry],
                                      "approved_library_roots": []}))
    with pytest.raises(EvidenceStoreError, match="approved"):
        EvidenceStore(project).read_bytes(ref)
    value = json.loads(catalog_path.read_text())
    value["approved_library_roots"] = [str(library)]
    catalog_path.write_text(json.dumps(value))
    assert EvidenceStore(project).verify_ref(ref)["storage"] == "external_library_read_only"
    with pytest.raises(EvidenceStoreError, match="fallback forbidden"):
        EvidenceStore(project).read_bytes(ref, context="active")
    source.write_bytes(b"altered paper identity")
    with pytest.raises(EvidenceStoreError, match="integrity"):
        EvidenceStore(project).read_bytes(ref)


def test_current_runtime_manifest_is_distinct_from_historical_migration(tmp_path):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    spec = importlib.util.spec_from_file_location("research_history_runtime_test", scripts / "research.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ref = archived(tmp_path, b"old executable", "scripts/tool.py")
    runtime_source = tmp_path / "scripts/tool.py"
    runtime_source.parent.mkdir()
    runtime_source.write_bytes(b"current executable")
    provenance = tmp_path / "research/provenance/workflow-core.json"
    provenance.parent.mkdir()
    provenance.write_text(json.dumps({"schema": "research-core-migration-v1", "files": [
        {"destination_path": ref["path"], "destination_sha256": ref["sha256"]}]}))
    runtime = tmp_path / "research/runtime-manifest.json"
    runtime.write_text(json.dumps({"schema": "research-runtime-v1", "files": [
        {"path": ref["path"], "sha256": hashlib.sha256(runtime_source.read_bytes()).hexdigest()}]}))
    assert module.make_index(tmp_path)["counts"]["research_report"] == 0
    runtime_source.write_bytes(b"unregistered change")
    with pytest.raises(module.EvidenceError, match="fallback forbidden"):
        module.make_index(tmp_path)


def test_index_tracks_all_immutable_stage_archives(tmp_path):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    spec = importlib.util.spec_from_file_location("research_multiple_archives_test", scripts / "research.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    history = tmp_path / "research/history"
    history.mkdir(parents=True)
    entries = []
    archive_paths = []
    for number in (1, 2):
        raw = ("frozen stage " + str(number)).encode()
        digest = hashlib.sha256(raw).hexdigest()
        relative = "research/history/stage-" + str(number) + "-evidence.zip"
        archive_paths.append(relative)
        with zipfile.ZipFile(tmp_path / relative, "x") as package:
            package.writestr("objects/" + digest, raw)
        entries.append({"path": "retired/stage-" + str(number) + ".txt", "sha256": digest,
                        "bytes": len(raw), "archive": relative, "member": "objects/" + digest})
    (history / "relocations.json").write_text(json.dumps({"schema": "evidence-relocations-v1",
        "entries": entries, "approved_library_roots": []}), encoding="utf8")
    index = module.make_index(tmp_path)
    sources = {item["path"]: item for item in index["sources"]}
    for relative in archive_paths:
        assert sources[relative]["sha256"] == hashlib.sha256((tmp_path / relative).read_bytes()).hexdigest()
    assert module.rebuild(tmp_path)["ok"]
    assert module.rebuild(tmp_path, check=True)["ok"]
    (tmp_path / archive_paths[1]).write_bytes(b"invalid second archive")
    with pytest.raises(module.EvidenceError):
        module.make_index(tmp_path)


def test_referenced_archive_must_exist_even_when_original_is_still_local(tmp_path):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    spec = importlib.util.spec_from_file_location("research_missing_archive_test", scripts / "research.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ref = archived(tmp_path, relative="retired/current.txt")
    original = tmp_path / ref["path"]
    original.parent.mkdir()
    original.write_bytes(b"old frozen workflow")
    (tmp_path / "research/history/evidence.zip").unlink()
    assert EvidenceStore(tmp_path).read_bytes(ref) == original.read_bytes()
    with pytest.raises(module.EvidenceError):
        module.make_index(tmp_path)


def test_local_storage_guard_blocks_new_assets_and_keeps_existing_evidence(tmp_path):
    import research_flow
    folder = tmp_path / "configs"
    folder.mkdir()
    (folder / "local-storage.json").write_text(json.dumps({"schema": "local-storage-policy-v1", "budget_bytes": 2000}))
    proof = tmp_path / "result.json"
    proof.write_bytes(b"necessary unit evidence")
    assert research_flow.local_storage_check(tmp_path, 100)["automatic_deletion"] is False
    with pytest.raises(research_flow.FlowError, match="daily storage budget"):
        research_flow.local_storage_check(tmp_path, 2000)
    assert proof.read_bytes() == b"necessary unit evidence"


def test_transfer_budget_excludes_workspace_and_counts_partial_duplicates(tmp_path):
    import research_flow
    config = tmp_path / "configs"
    config.mkdir()
    (config / "local-storage.json").write_text(json.dumps({
        "schema": "local-storage-policy-v1", "scope": "transfer",
        "directory": "tmp/transfers", "budget_bytes": 2000}))
    evidence = tmp_path / "results.json"
    evidence.write_bytes(b"x" * 3000)
    assert research_flow.local_storage_check(tmp_path, 5000) is None
    empty = research_flow.local_storage_check(tmp_path, 2000, scope="transfer")
    assert empty["local_transfer_bytes"] == 0
    staging = tmp_path / "tmp/transfers"
    staging.mkdir(parents=True)
    (staging / "asset.partial").write_bytes(b"x" * 800)
    (staging / "asset.copy").write_bytes(b"x" * 700)
    result = research_flow.local_storage_check(tmp_path, 500, scope="transfer")
    assert result["local_transfer_bytes"] == 1500
    assert result["local_transfer_projected_bytes"] == 2000
    assert result["automatic_deletion"] is False
    with pytest.raises(research_flow.FlowError, match="transfer storage budget"):
        research_flow.local_storage_check(tmp_path, 501, scope="transfer")
    assert evidence.stat().st_size == 3000


@pytest.mark.parametrize("directory", [".", "../outside"])
def test_transfer_scope_cannot_be_workspace_or_escape(tmp_path, directory):
    import research_flow
    config = tmp_path / "configs"
    config.mkdir()
    (config / "local-storage.json").write_text(json.dumps({
        "schema": "local-storage-policy-v1", "scope": "transfer",
        "directory": directory, "budget_bytes": 2000}))
    with pytest.raises(research_flow.FlowError, match="inside the workspace"):
        research_flow.local_storage_check(tmp_path, 0, scope="transfer")


@pytest.mark.parametrize("relative", sorted(CURRENT_DOCUMENT_PATHS) + ["research/ideas/new-mechanism.md"])
def test_current_document_changes_do_not_require_historical_bytes(tmp_path, relative):
    ref = {"path": relative, "sha256": hashlib.sha256(b"old navigation").hexdigest()}
    store = EvidenceStore(tmp_path)
    path = tmp_path / relative
    for missing in (True, False):
        if not missing:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"current navigation")
        assert store.verify_ref(ref) == {"path": relative, "storage": "current_document",
                                         "frozen_identity_verified": False}
        with pytest.raises(EvidenceStoreError):
            store.verify_ref(ref, context="active")
        with pytest.raises(EvidenceStoreError):
            store.read_bytes(ref)
    assert not (tmp_path / "research/history/evidence.zip").exists()


@pytest.mark.parametrize("relative", [
    "runs/one/source/research/STATE.md", "research/reports/one/REPORT.md",
    "research/decisions/one.md", "docs/preallocation/plan.md",
    "research/authorization.json", "research/workflow.json",
    "docs/protocol.json", "results/metrics.json",
])
def test_scientific_records_and_source_snapshots_remain_strict(tmp_path, relative):
    ref = {"path": relative, "sha256": hashlib.sha256(b"original").hexdigest()}
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_bytes(b"changed")
    with pytest.raises(EvidenceStoreError, match="frozen file changed"):
        EvidenceStore(tmp_path).verify_ref(ref)


def test_current_document_only_archive_is_not_required_by_index(tmp_path):
    import research
    archived(tmp_path, relative="research/STATE.md")
    (tmp_path / "research/history/evidence.zip").unlink()
    index = research.make_index(tmp_path)
    assert {item["path"] for item in index["sources"]} == {"research/history/relocations.json"}
    research.rebuild(tmp_path)
    assert research.rebuild(tmp_path, check=True)["ok"]
