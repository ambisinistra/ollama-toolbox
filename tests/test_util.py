from ollama_toolbox.util import human_size, memory_summary


class TestHumanSize:
    def test_cero_y_none_se_muestran_como_guion(self):
        assert human_size(0) == "-"
        assert human_size(None) == "-"

    def test_bytes_sin_decimales(self):
        assert human_size(512) == "512 B"

    def test_escala_a_la_unidad_adecuada(self):
        assert human_size(1024) == "1.0 KB"
        assert human_size(1536) == "1.5 KB"
        assert human_size(5 * 1024**3) == "5.0 GB"

    def test_no_pasa_de_TB(self):
        # El bucle corta en TB aunque el número siga creciendo.
        assert human_size(2 * 1024**5).endswith("TB")


class TestMemorySummary:
    def test_sin_modelos_cargados(self):
        assert memory_summary([]) == (0, 0, 0)

    def test_suma_total_y_vram_por_separado(self):
        running = [
            {"name": "a", "size": 1000, "size_vram": 1000},
            {"name": "b", "size": 500, "size_vram": 0},
        ]
        total, vram, count = memory_summary(running)
        assert (total, vram, count) == (1500, 1000, 2)

    def test_tolera_campos_ausentes_o_nulos(self):
        # /api/ps no siempre trae size_vram (p. ej. modelo puramente en CPU).
        running = [{"name": "a"}, {"name": "b", "size": 10, "size_vram": None}]
        assert memory_summary(running) == (10, 0, 2)
