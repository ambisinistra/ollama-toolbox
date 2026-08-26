import json

import pytest

from ollama_toolbox import config


@pytest.fixture
def tmp_config(tmp_path, monkeypatch):
    """Redirige la config a un directorio temporal.

    CONFIG_DIR/CONFIG_FILE se resuelven al importar el módulo, así que se
    parchean como atributos en vez de tocar XDG_CONFIG_HOME.
    """
    d = tmp_path / "ollama-toolbox"
    monkeypatch.setattr(config, "CONFIG_DIR", d)
    monkeypatch.setattr(config, "CONFIG_FILE", d / "config.json")
    return d / "config.json"


class TestLoadConfig:
    def test_sin_archivo_devuelve_los_defaults(self, tmp_config):
        assert config.load_config() == config.DEFAULTS

    def test_el_archivo_pisa_solo_las_claves_presentes(self, tmp_config):
        tmp_config.parent.mkdir(parents=True)
        tmp_config.write_text(json.dumps({"model": "otro:1b"}))
        cfg = config.load_config()
        assert cfg["model"] == "otro:1b"
        assert cfg["host"] == config.DEFAULTS["host"]

    def test_json_corrupto_cae_a_los_defaults(self, tmp_config):
        # Preferimos arrancar con defaults antes que no arrancar.
        tmp_config.parent.mkdir(parents=True)
        tmp_config.write_text("{ esto no es json")
        assert config.load_config() == config.DEFAULTS

    def test_no_muta_el_diccionario_de_defaults(self, tmp_config):
        cfg = config.load_config()
        cfg["model"] = "modificado"
        assert config.DEFAULTS["model"] != "modificado"


class TestSaveConfig:
    def test_crea_el_directorio_si_no_existe(self, tmp_config):
        config.save_config({"model": "a:7b"})
        assert tmp_config.exists()

    def test_ida_y_vuelta(self, tmp_config):
        original = dict(config.DEFAULTS, model="ida:7b", keep_alive_seconds=300)
        config.save_config(original)
        assert config.load_config() == original


class TestDefaults:
    def test_keep_alive_por_defecto_es_para_siempre(self):
        # -1 preserva el comportamiento histórico de la app.
        assert config.DEFAULTS["keep_alive_seconds"] == -1

    def test_el_scope_por_defecto_es_uno_de_los_tres_validos(self):
        assert config.DEFAULTS["service_scope"] in ("user", "system", "none")
