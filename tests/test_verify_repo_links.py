from scripts import verify_repo


def test_bare_package_module_resolves_from_package_root(tmp_path, monkeypatch):
    root = tmp_path
    package = root / "mailcpu"
    docs = root / "docs"
    package.mkdir()
    docs.mkdir()
    source = docs / "architecture.md"
    source.write_text("", encoding="utf-8")
    expected = package / "socket_transport.py"
    expected.write_text("", encoding="utf-8")

    monkeypatch.setattr(verify_repo, "ROOT", root)
    monkeypatch.setattr(verify_repo, "PACKAGE", package)
    monkeypatch.setattr(verify_repo, "DOCS", docs)

    assert verify_repo._resolve_reference(source, "socket_transport.py") == expected


def test_bare_test_module_resolves_from_tests_root(tmp_path, monkeypatch):
    root = tmp_path
    package = root / "mailcpu"
    docs = root / "docs"
    tests = root / "tests"
    for directory in (package, docs, tests):
        directory.mkdir()
    source = docs / "checkpoint.md"
    source.write_text("", encoding="utf-8")
    expected = tests / "test_public_surface.py"
    expected.write_text("", encoding="utf-8")

    monkeypatch.setattr(verify_repo, "ROOT", root)
    monkeypatch.setattr(verify_repo, "PACKAGE", package)
    monkeypatch.setattr(verify_repo, "DOCS", docs)

    assert verify_repo._resolve_reference(source, "test_public_surface.py") == expected


def test_bare_workflow_resolves_from_workflows_root(tmp_path, monkeypatch):
    root = tmp_path
    package = root / "mailcpu"
    docs = root / "docs"
    workflows = root / ".github" / "workflows"
    for directory in (package, docs, workflows):
        directory.mkdir(parents=True)
    source = docs / "network.md"
    source.write_text("", encoding="utf-8")
    expected = workflows / "source-fabric-usage.yml"
    expected.write_text("", encoding="utf-8")

    monkeypatch.setattr(verify_repo, "ROOT", root)
    monkeypatch.setattr(verify_repo, "PACKAGE", package)
    monkeypatch.setattr(verify_repo, "DOCS", docs)

    assert verify_repo._resolve_reference(source, "source-fabric-usage.yml") == expected


def test_explicit_relative_path_stays_strict(tmp_path, monkeypatch):
    root = tmp_path
    package = root / "mailcpu"
    docs = root / "docs"
    package.mkdir()
    docs.mkdir()
    source = docs / "architecture.md"
    source.write_text("", encoding="utf-8")
    (package / "socket_transport.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(verify_repo, "ROOT", root)
    monkeypatch.setattr(verify_repo, "PACKAGE", package)
    monkeypatch.setattr(verify_repo, "DOCS", docs)

    missing = verify_repo._resolve_reference(source, "experiments/missing.py")
    assert missing == root / "experiments" / "missing.py"
    assert not missing.exists()
