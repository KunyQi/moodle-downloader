"""Malformed user configuration falls back field by field."""
from __future__ import annotations

from pathlib import Path

import pytest

from moodle_scraper.config import AppConfig


@pytest.mark.parametrize("toml", [
    "download = 24", '[download]\nmax_workers = 0', '[download]\nmax_workers = true',
    '[download]\nmax_workers = "24"', '[filters]\nfile_keywords = "lecture"',
    '[filters]\nfile_extensions = [".pdf", 7]', '[auth]\nlogin_check_interval = 0',
    '[auth]\nlogin_check_interval = nan', '[network]\nrequest_timeout = -1',
    '[browser]\nbrowser = "unknown"',
])
def test_invalid_configuration_fields_use_safe_defaults(tmp_path: Path, toml: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml + '\n[ui]\nlanguage = "en"\n', encoding="utf-8")
    expected = AppConfig(language="en")
    assert AppConfig.load(path) == expected


def test_config_round_trip_preserves_comments_and_unknown_values(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('# user comment\n[custom]\nkeep = "yes"\n', encoding="utf-8")
    config = AppConfig(max_workers=8, language="en", file_keywords=["slides"])
    config.save(path)
    assert AppConfig.load(path) == config
    saved = path.read_text(encoding="utf-8")
    assert "# user comment" in saved and 'keep = "yes"' in saved



def test_saving_defaults_repairs_a_scalar_section(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('download = 24\n# Preserve custom values\n[custom]\nkeep = "yes"\n', encoding="utf-8")
    config = AppConfig.load(path)
    config.save(path)
    assert AppConfig.load(path) == config
    assert 'keep = "yes"' in path.read_text(encoding="utf-8")
