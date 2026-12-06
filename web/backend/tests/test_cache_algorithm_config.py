"""Cache rebuilds must use the accepted 0/0/1 algorithm switches; no real exports."""

import itertools
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import dotenv
import pytest

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts/cache/dump_stock_caches.py"
FLAGS = (
    "ENABLE_XIANDUAN_REPAIR_LOOP",
    "ENABLE_XIANDUAN_LOCAL_RESEGMENT",
    "ENABLE_XIANDUAN_LEGAL_SPLIT_SEARCH",
)
ACCEPTED = (False, False, True)


ALL_FLAGS = FLAGS + (
    "ENABLE_XIANDUAN_STRICT_FAKE_ROLES",
    "ENABLE_XIANDUAN_EQUAL_EXTREME_SEAMS",
    "ENABLE_XIANDUAN_PREFIX_FIRST",
    "ENABLE_XIANDUAN_ADJACENT_SPLIT_RECOVERY",
)
EXPECTED_DEFAULTS = ACCEPTED + (True, True, True, True)


def test_algorithm_defaults_match_the_shared_env(tmp_path, monkeypatch):
    from CLPainter.web.backend.app.toolbox import datacube

    for name in ALL_FLAGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda **_kwargs: None)
    monkeypatch.chdir(tmp_path)
    config = runpy.run_path(str(BACKEND / "app/_config/settings.py"))["settings"]
    env = dotenv.dotenv_values(BACKEND.parents[1] / ".env", interpolate=False)
    expected = EXPECTED_DEFAULTS
    assert tuple(env[name] for name in ALL_FLAGS) == tuple(str(int(value)) for value in expected)
    assert tuple(getattr(config, name) for name in ALL_FLAGS) == expected
    assert tuple(datacube.settings.__class__.model_fields[name].default for name in ALL_FLAGS) == expected


def test_process_can_override_shared_flags(monkeypatch):
    from CLPainter.web.backend.app._config.settings import Settings

    expected = tuple(not v for v in EXPECTED_DEFAULTS)
    for name, value in zip(ALL_FLAGS, expected):
        monkeypatch.setenv(name, str(int(value)))
    cfg = Settings(_env_file=BACKEND.parents[1] / ".env")
    assert tuple(getattr(cfg, name) for name in ALL_FLAGS) == expected


@pytest.mark.parametrize("flags", list(itertools.product((False, True), repeat=3)))
def test_rebuild_rejects_wrong_switches_before_scanning_or_writing(tmp_path, monkeypatch, caplog, flags):
    module = runpy.run_path(str(SCRIPT), run_name="cache_algorithm_guard_test")
    namespace = module["main"].__globals__
    monkeypatch.setitem(namespace, "settings", SimpleNamespace(**dict(zip(FLAGS, flags))))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--source-dirs", str(tmp_path)])
    collect = Mock(return_value=[])
    pool = Mock(side_effect=AssertionError("No real export workers may be started"))
    monkeypatch.setitem(namespace, "collect_source_files", collect)
    monkeypatch.setitem(namespace, "ProcessPoolExecutor", pool)
    result = module["main"]()
    if flags == ACCEPTED:
        assert result == 0
        collect.assert_called_once_with([tmp_path])
    else:
        assert result == 1
        collect.assert_not_called()
        assert "0/0/1" in caplog.text
    pool.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_help_is_still_available_with_wrong_switches(monkeypatch):
    module = runpy.run_path(str(SCRIPT), run_name="cache_algorithm_guard_test")
    namespace = module["main"].__globals__
    monkeypatch.setitem(namespace, "settings", SimpleNamespace(**dict.fromkeys(FLAGS, False)))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--help"])
    with pytest.raises(SystemExit) as error:
        module["main"]()
    assert error.value.code == 0
