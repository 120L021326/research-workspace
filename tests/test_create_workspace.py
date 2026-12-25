from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("workspace_generator", HERE / "create_workspace.py")
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    return root


def test_generated_project_has_empty_history_own_identity_and_no_gpu_authority(library, monkeypatch):
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    result = generator.generate("new-study", "新方向", "复核证据并进行有价值的探索", library_root=library)
    root = library.parent / "new-study_workspace"
    assert result["ok"] is True
    assert result["check"]["counts"] == {
        "research_report": 0, "registered_experiment": 0, "literature": 0, "route": 0}
    assert list((root / "research/experiments").iterdir()) == []
    assert list((root / "research/reports").iterdir()) == []
    assert not (root / "research/report-records").exists()
    for relative in ("research/maintenance", "research/history"):
        assert not any(path.is_file() for path in (root / relative).rglob("*")), relative
    assert list((root / "research/ideas").iterdir()) == []
    idea_index = (root / "research/IDEA_INDEX.md").read_text("utf8")
    assert "新方向" in idea_index
    assert "复核证据并进行有价值的探索" in idea_index
    assert "当前还没有交付的 idea 说明" in idea_index
    assert "templates/IDEA.md" in idea_index
    idea_template = (root / "research/templates/IDEA.md").read_text("utf8")
    assert "新方向" in idea_template
    assert "{{PROJECT_" not in idea_index + idea_template
    assert "../IDEA_INDEX.md" in idea_template
    for name, entry in (("README.md", "research/IDEA_INDEX.md"),
                        ("research/START_HERE.md", "IDEA_INDEX.md"),
                        ("AGENTS.md", "research/templates/IDEA.md"),
                        (".agents/skills/manage-project-research/SKILL.md", "../../../research/templates/IDEA.md")):
        assert entry in (root / name).read_text("utf8")
    assert not (root / "research/provenance/workflow-core.json").exists()
    creation = json.loads((root / "research/provenance/creation.json").read_text("utf8"))
    assert creation["name"] == "new-study"
    assert creation["creation_is_not_research_authorization"] is True
    for file in creation["files"]:
        assert hashlib.sha256((root / file["path"]).read_bytes()).hexdigest() == file["sha256"]
    for name in ("README.md", "AGENTS.md", "research/STATE.md"):
        text = (root / name).read_text("utf8")
        assert "{{PROJECT_" not in text
        assert "新方向" in text
    authorization = json.loads((root / "research/authorization.json").read_text("utf8"))
    assert authorization["authorized"] is False
    assert authorization["max_total_gpu_seconds"] == 0
    workflow = json.loads((root / "research/workflow.json").read_text("utf8"))
    assert workflow["scientific_execution"] == "server_only"
    assert workflow["server_storage_configured"] is False
    assert workflow["authorization"]["sha256"] == hashlib.sha256(
        (root / "research/authorization.json").read_bytes()).hexdigest()
    for name in ("haios", "5090"):
        profile = json.loads((root / f"configs/compute/{name}.json").read_text("utf8"))
        assert profile["enabled"] is False
        assert profile["gpu_count"] == 0
        assert profile["ssh_alias"] is None
        assert profile["deadline_utc"] is None
    assert (root / "research/WORKFLOW.md").exists()
    assert not (root / "research/WORKFLOW-v2.md").exists()
    assert (root / "scripts/session_lifecycle.py").exists()
    assert (root / "docs/SERVER_TROUBLESHOOTING.md").exists()
    for name in ("TERMINOLOGY.md", "CLEANUP.md"):
        assert (root / "docs" / name).is_file()
    terminology = (root / "docs/TERMINOLOGY.md").read_text("utf8")
    assert "候选问题发现" in terminology and "正式主线与构建" in terminology
    assert "执行身份" in terminology and "当前进展" in terminology
    assert "不新增权限、工具状态或机器字段" in terminology
    compute_rules = (root / "docs/COMPUTE.md").read_text("utf8")
    assert "建议默认申请 **48 小时**" in compute_rules
    assert "user_declared" in compute_rules and "duration_derived" in compute_rules
    assert "不能填入科学 profile 的 `deadline_utc`" not in compute_rules
    for relative in ("scripts/maintenance/prepare_cleanup_manifest.py",
                     "scripts/maintenance/execute_approved_cleanup.ps1",
                     "tests/test_stage_cleanup.py", "docs/cleanup-decisions.example.json",
                     "research/templates/MAINTENANCE.md"):
        assert not (root / relative).exists(), relative
    assert "其他项目继承 Experiment-only" in compute_rules
    policy = json.loads((root / "configs/local-storage.json").read_text("utf8"))
    assert policy["budget_bytes"] == 2_000_000_000
    assert policy["scope"] == "transfer"
    assert policy["directory"] == "tmp/transfers"
    lifecycle = json.loads((root / "research/templates/storage-lifecycle.json").read_text("utf8"))
    assert lifecycle["release_limit_bytes"] == 250_000_000_000
    assert policy["automatic_deletion"] is False
    assert not list(root.rglob("__pycache__"))


def test_existing_target_remains_unchanged(library):
    target = library.parent / "existing"
    target.mkdir()
    sentinel = target / "user.txt"
    sentinel.write_text("user bytes", encoding="utf8")
    with pytest.raises(ValueError, match="already exists"):
        generator.generate("existing", "Existing", "Keep it", target, library)
    assert sentinel.read_text("utf8") == "user bytes"
    assert list(target.iterdir()) == [sentinel]


def test_generated_project_inherits_current_document_policy_without_history(library):
    generator.generate("current-docs", "Current documents", "Keep useful evidence", library_root=library)
    root = library.parent / "current-docs_workspace"
    source = root / "research/STATE.md"
    old_ref = {"path": "research/STATE.md", "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    report_dir = root / "research/reports/one"
    report_dir.mkdir()
    report = report_dir / "REPORT.md"
    report.write_text("# Fixed scientific result\n", encoding="utf8")
    record = {"schema": "research-report-v1", "id": "one", "title": "Fixed result",
              "date": "2026-10-01", "kind": "review", "verdict": "not_experimentally_evaluated",
              "files": [{"path": "research/reports/one/REPORT.md",
                         "sha256": hashlib.sha256(report.read_bytes()).hexdigest()}, old_ref]}
    record_path = report_dir / "record.json"
    record_path.write_text(json.dumps(record), encoding="utf8")
    command = [sys.executable, "-B", "-X", "utf8", str(root / "scripts/research.py"), "--root", str(root)]
    for args in (["seal-report", "one"], ["rebuild"]):
        passed = subprocess.run(command + args, capture_output=True, text=True)
        assert passed.returncode == 0, passed.stdout + passed.stderr
    seal = root / "research/report-seals/one.json"
    original_record, original_seal = record_path.read_bytes(), seal.read_bytes()
    for relative in ("README.md", "AGENTS.md", "research/STATE.md", "research/START_HERE.md",
                     "research/IDEA_INDEX.md", "research/HYPOTHESES.md", "docs/AUTONOMY.md"):
        path = root / relative
        path.write_text(path.read_text("utf8") + "\nCurrent handoff update.\n", encoding="utf8")
    (root / "research/ideas/new-mechanism.md").write_text("# Current idea\n", encoding="utf8")
    passed = subprocess.run(command + ["check"], capture_output=True, text=True)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert record_path.read_bytes() == original_record
    assert seal.read_bytes() == original_seal
    assert not (root / "research/history").exists()
    assert not list(root.rglob("*.zip"))
    assert not list(root.rglob("__pycache__"))
    report.write_text("# Changed scientific result\n", encoding="utf8")
    failed = subprocess.run(command + ["check"], capture_output=True, text=True)
    assert failed.returncode != 0
    assert "frozen file changed" in failed.stdout


@pytest.mark.parametrize("missing_rule", ["docs/TERMINOLOGY.md", "docs/CLEANUP.md"])
def test_missing_workflow_rule_rejected_before_creating_project(library, monkeypatch, missing_rule):
    available = generator.payload_files()
    monkeypatch.setattr(generator, "payload_files", lambda: [
        source for source in available if source.relative_to(generator.PAYLOAD).as_posix() != missing_rule])
    target = library.parent / "missing-rules_workspace"
    with pytest.raises(ValueError, match="workflow rules are incomplete"):
        generator.generate("missing-rules", "Missing rules", "Keep generated rules complete", target, library)
    assert not target.exists()


@pytest.mark.parametrize("slug", ["../escape", "UpperCase", "con", "lpt1", "a:b", "", "two words"])
def test_unsafe_name_rejected(library, slug):
    with pytest.raises(ValueError, match="safe lowercase slug"):
        generator.generate(slug, "Title", "Objective", library_root=library)


def test_target_inside_library_or_template_rejected(library):
    for target in (library / "nested", HERE / "nested"):
        with pytest.raises(ValueError, match="outside"):
            generator.generate("nested", "Title", "Objective", target, library)
        assert not target.exists()


def test_standalone_checkout_needs_no_external_library(tmp_path, monkeypatch):
    checkout = tmp_path / "独立 模板"
    checkout.mkdir()
    shutil.copyfile(HERE / "LICENSE", checkout / "LICENSE")
    monkeypatch.setattr(generator, "HERE", checkout)
    result = generator.generate("demo", "独立测试", "检查中文与空格")
    root = tmp_path / "demo_workspace"
    assert result["target"] == str(root)
    assert (root / "LICENSE").read_bytes() == (HERE / "LICENSE").read_bytes()
    assert "literature/" in (root / "AGENTS.md").read_text("utf8")
    assert result["research_authorized"] is False


@pytest.mark.parametrize("path,field", [
    ("research/authorization.json", "authorized"),
    ("configs/compute/haios.json", "enabled"),
    ("configs/compute/5090.json", "enabled"),
])
def test_rejects_active_template_before_creating_project(tmp_path, monkeypatch, path, field):
    sample = tmp_path / "sample"
    shutil.copytree(generator.PAYLOAD, sample)
    monkeypatch.setattr(generator, "PAYLOAD", sample)
    config = json.loads((sample / path).read_text("utf8"))
    config[field] = True
    (sample / path).write_text(json.dumps(config), encoding="utf8")
    with pytest.raises(ValueError, match="disabled"):
        generator.generate("demo", "Demo", "Example", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_target_inside_existing_workspace_rejected(library):
    old = library.parent / "older_workspace"
    (old / "research").mkdir(parents=True)
    (old / "research/workflow.json").write_text("{}", encoding="utf8")
    target = old / "new_workspace"
    with pytest.raises(ValueError, match="another research workspace"):
        generator.generate("nested", "Title", "Objective", target, library)
    assert not target.exists()


def test_relative_target_rejected(library):
    with pytest.raises(ValueError, match="absolute directory"):
        generator.generate("relative", "Title", "Objective", Path("relative"), library)


def test_reparse_ancestor_rejected_without_touching_destination(library):
    destination = library.parent / "real-directory"
    destination.mkdir()
    link = library.parent / "linked-directory"
    try:
        link.symlink_to(destination, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        command = f'New-Item -ItemType Junction -Path "{link}" -Target "{destination}" | Out-Null'
        subprocess.run(["powershell", "-NoProfile", "-Command", command], check=True, capture_output=True)
    try:
        with pytest.raises(ValueError, match="directory links"):
            generator.generate("linked", "Title", "Objective", link / "project", library)
        assert list(destination.iterdir()) == []
    finally:
        if link.is_symlink():
            link.unlink()
        else:
            os.rmdir(link)
    assert destination.is_dir()


def test_generated_runtime_changes_require_refresh_and_independent_rebuild(library):
    target = library.parent / "independent"
    generator.generate("independent", "Independent", "Independent checks", target, library)
    source = target / "scripts/research_flow.py"
    source.write_bytes(source.read_bytes() + b"\n# independent runtime evolution\n")
    command = [sys.executable, "-X", "utf8", str(target / "scripts/research.py"), "--root", str(target)]
    failed = subprocess.run(command + ["check"], capture_output=True, text=True)
    assert failed.returncode != 0
    for operation in ("runtime-refresh", "rebuild", "check"):
        passed = subprocess.run(command + [operation], capture_output=True, text=True)
        assert passed.returncode == 0, passed.stdout + passed.stderr
    assert (HERE / "workspace/scripts/research_flow.py").read_bytes() != source.read_bytes()
