import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock

from diffbot_core.config import BotConfig


ROOT = Path(__file__).resolve().parents[1]


def test_default_entrypoint_runs_official_monitor(monkeypatch):
    monitor = ModuleType('standalone_diffbot')
    monitor.main = AsyncMock()
    monkeypatch.setitem(sys.modules, 'standalone_diffbot', monitor)
    monkeypatch.delenv('DIFFBOT_ROOT', raising=False)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    spec = importlib.util.spec_from_file_location('diffbot_entrypoint', ROOT / 'main.py')
    entrypoint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entrypoint)

    entrypoint.main()

    monitor.main.assert_awaited_once_with()
    assert entrypoint.os.environ['DIFFBOT_ROOT'] == str(ROOT)
    assert sys.path[0] == str(ROOT / 'qq_official')


def test_example_config_initializes_without_real_subscriptions(monkeypatch, tmp_path):
    monkeypatch.setenv('DIFFBOT_DATA_DIR', str(tmp_path))
    config = BotConfig.load(ROOT / 'plugins' / 'diffbot' / 'config.example.yaml')
    assert config.data_dir == tmp_path
    assert config.sites['doors_zh'].enabled
    assert config.subscriptions == []
    assert config.admins == []
