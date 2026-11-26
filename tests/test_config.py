from dossier_agent import config


def test_source_layout_uses_parent_project(tmp_path, monkeypatch):
    project = tmp_path / "project"
    package = project / "src" / "dossier_agent"
    package.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.setattr(config, "PACKAGE_DIR", package)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DOSSIER_PROJECT_ROOT", raising=False)
    assert config._resolve_project_root() == project


def test_installed_layout_falls_back_to_cwd(tmp_path, monkeypatch):
    venv_lib = tmp_path / "venv" / "Lib"
    package = venv_lib / "site-packages" / "dossier_agent"
    package.mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.setattr(config, "PACKAGE_DIR", package)
    monkeypatch.chdir(project)
    monkeypatch.delenv("DOSSIER_PROJECT_ROOT", raising=False)
    assert config._resolve_project_root() == project


def test_explicit_project_root_override(tmp_path, monkeypatch):
    package = tmp_path / "venv" / "Lib" / "site-packages" / "dossier_agent"
    package.mkdir(parents=True)
    project = tmp_path / "chosen"
    project.mkdir()
    monkeypatch.setattr(config, "PACKAGE_DIR", package)
    monkeypatch.setenv("DOSSIER_PROJECT_ROOT", str(project))
    assert config._resolve_project_root() == project
