"""Unit tests for `autocruise.project.config` (`autocruise.toml`) and `autocruise.evidence.store`."""

from __future__ import annotations

from pathlib import Path

import pytest

from autocruise.evidence.store import (
    discover_run_entries,
    list_scenario_files,
    load_review_state,
    safe_resolve,
    save_review_state,
)
from autocruise.project.config import load_config


def test_load_config_from_toml(tmp_path: Path) -> None:
    cfg_file = tmp_path / "autocruise.toml"
    cfg_file.write_text(
        """
[autocruise]
app = "com.example.tasks"
rein_url = "http://127.0.0.1:7201"
weigh_model = "weigh-2b-tasks-v2"
deny_words = ["配信開始", "購入"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.app == "com.example.tasks"
    assert cfg.rein_url == "http://127.0.0.1:7201"
    assert cfg.weigh_model == "weigh-2b-tasks-v2"
    assert cfg.deny_words == ["配信開始", "購入"]


def test_store_safe_resolve_and_review_state(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    ok = safe_resolve(root, "sub/file.yaml")
    assert root.resolve() in ok.parents

    with pytest.raises(ValueError):
        safe_resolve(root, "../escape.yaml")

    assert list_scenario_files(tmp_path / "missing") == []
    assert discover_run_entries(tmp_path / "missing") == []

    runs_dir = tmp_path / "runs"
    assert load_review_state(runs_dir) == {}
    save_review_state(runs_dir, {"run1#2": "approved"})
    assert load_review_state(runs_dir) == {"run1#2": "approved"}
