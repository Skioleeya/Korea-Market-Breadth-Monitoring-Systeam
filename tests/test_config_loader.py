from __future__ import annotations

from pathlib import Path

import pytest

from app.L1_infra.config_loader import (
    ConfigError,
    load_health_config,
    load_indicators_config,
    load_schedule_config,
    load_server_config,
    load_storage_config,
    load_tiers_config,
    load_upstream_config,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"


def test_all_repository_configs_load_independently() -> None:
    upstream = load_upstream_config(CONFIG_DIR / "upstream.yaml")
    schedule = load_schedule_config(CONFIG_DIR / "schedule.yaml")
    tiers = load_tiers_config(CONFIG_DIR / "tiers.yaml")
    indicators = load_indicators_config(CONFIG_DIR / "indicators.yaml")
    health = load_health_config(CONFIG_DIR / "health.yaml")
    storage = load_storage_config(CONFIG_DIR / "storage.yaml")
    server = load_server_config(CONFIG_DIR / "server.yaml")

    assert upstream.markets == ("KOSPI", "KOSDAQ")
    assert "{market}" in upstream.breadth_url_template
    assert schedule.timezone == "Asia/Seoul"
    assert schedule.base_interval_sec == 15
    assert tiers.allowed_tiers == (15, 30, 60)
    assert tiers.default_tier == 15
    assert all(t % schedule.base_interval_sec == 0 for t in tiers.allowed_tiers)
    assert indicators.delta_window_sec % schedule.base_interval_sec == 0
    assert indicators.bear_threshold < indicators.bull_threshold
    assert health.stale_after_failures >= 1
    assert storage.sqlite_path.endswith(".db")
    assert server.auth_enabled is False


def test_missing_file_fails_fast(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="配置缺失: 文件不存在"):
        load_health_config(tmp_path / "nonexistent.yaml")


def test_missing_required_key_fails_fast_without_default(tmp_path: Path) -> None:
    bad_file = tmp_path / "indicators.yaml"
    bad_file.write_text(
        "bear_threshold: -0.25\ndelta_window_sec: 300\nratio_precision: 4\nad_ratio_precision: 2\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match=r"缺少键 bull_threshold"):
        load_indicators_config(bad_file)


def test_cross_file_reference_directive_rejected(tmp_path: Path) -> None:
    bad_file = tmp_path / "health.yaml"
    bad_file.write_text("include: other.yaml\nstale_after_failures: 2\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="禁止跨文件引用指令"):
        load_health_config(bad_file)


def test_unknown_cross_module_key_rejected(tmp_path: Path) -> None:
    bad_file = tmp_path / "health.yaml"
    bad_file.write_text("stale_after_failures: 2\nport: 8000\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="含未声明或跨模块键"):
        load_health_config(bad_file)


def test_bool_is_not_accepted_as_int(tmp_path: Path) -> None:
    bad_file = tmp_path / "health.yaml"
    bad_file.write_text("stale_after_failures: true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="键 stale_after_failures 必须为 int"):
        load_health_config(bad_file)


def test_invalid_timezone_and_threshold_order_rejected(tmp_path: Path) -> None:
    bad_sched = tmp_path / "schedule.yaml"
    bad_sched.write_text(
        (CONFIG_DIR / "schedule.yaml")
        .read_text(encoding="utf-8")
        .replace("Asia/Seoul", "Invalid/Zone"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="无效时区"):
        load_schedule_config(bad_sched)

    bad_ind = tmp_path / "indicators.yaml"
    bad_ind.write_text(
        "bull_threshold: -0.3\nbear_threshold: 0.3\n"
        "delta_window_sec: 300\nratio_precision: 4\nad_ratio_precision: 2\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="bear_threshold 必须小于 bull_threshold"):
        load_indicators_config(bad_ind)
