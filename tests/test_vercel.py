"""Checks for the Vercel deployment of the API."""

import re
import tomllib
from pathlib import Path

from config.settings import BASE_DIR, Settings


def test_pyproject_dependencies_match_requirements():
    requirements = (BASE_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
    pinned = {line.split("#")[0].strip() for line in requirements} - {""}
    expected = {line for line in pinned if not re.match(r"(streamlit|plotly)==", line)}
    project = tomllib.loads((BASE_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert set(project["dependencies"]) == expected


def test_vercel_writes_only_to_tmp(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    for name in ("RAW_DIR", "PROCESSED_DIR", "LOG_DIR"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    for folder in (settings.raw_dir, settings.processed_dir, settings.log_dir):
        assert Path("/tmp/pipeline") in folder.parents


def test_an_explicit_folder_wins_on_vercel(monkeypatch, tmp_path):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("RAW_DIR", str(tmp_path))
    assert Settings(_env_file=None).raw_dir == tmp_path
