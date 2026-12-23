import json

import pytest

from ollama_toolbox import config


@pytest.fixture
def tmp_config(tmp_path, monkeypatch):
    """Redirects the config to a temporary directory.

    CONFIG_DIR/CONFIG_FILE are resolved at module import time, so they are
    patched as attributes instead of touching XDG_CONFIG_HOME.
    """
    d = tmp_path / "ollama-toolbox"
    monkeypatch.setattr(config, "CONFIG_DIR", d)
    monkeypatch.setattr(config, "CONFIG_FILE", d / "config.json")
    return d / "config.json"


class TestLoadConfig:
    def test_returns_defaults_without_file(self, tmp_config):
        assert config.load_config() == config.DEFAULTS

    def test_file_overrides_only_present_keys(self, tmp_config):
        tmp_config.parent.mkdir(parents=True)
        tmp_config.write_text(json.dumps({"model": "other:1b"}))
        cfg = config.load_config()
        assert cfg["model"] == "other:1b"
        assert cfg["host"] == config.DEFAULTS["host"]

    def test_corrupt_json_falls_back_to_defaults(self, tmp_config):
        # We'd rather start with defaults than not start at all.
        tmp_config.parent.mkdir(parents=True)
        tmp_config.write_text("{ this is not json")
        assert config.load_config() == config.DEFAULTS

    def test_does_not_mutate_the_defaults_dict(self, tmp_config):
        cfg = config.load_config()
        cfg["model"] = "modified"
        assert config.DEFAULTS["model"] != "modified"


class TestSaveConfig:
    def test_creates_directory_if_missing(self, tmp_config):
        config.save_config({"model": "a:7b"})
        assert tmp_config.exists()

    def test_round_trip(self, tmp_config):
        original = dict(config.DEFAULTS, model="roundtrip:7b", keep_alive_seconds=300)
        config.save_config(original)
        assert config.load_config() == original


class TestDefaults:
    def test_default_keep_alive_is_forever(self):
        # -1 preserves the app's historical behavior.
        assert config.DEFAULTS["keep_alive_seconds"] == -1

    def test_default_scope_is_one_of_the_three_valid_ones(self):
        assert config.DEFAULTS["service_scope"] in ("user", "system", "none")
