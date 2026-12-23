from ollama_toolbox.util import human_size, memory_summary


class TestHumanSize:
    def test_zero_and_none_are_shown_as_a_dash(self):
        assert human_size(0) == "-"
        assert human_size(None) == "-"

    def test_bytes_without_decimals(self):
        assert human_size(512) == "512 B"

    def test_scales_to_the_appropriate_unit(self):
        assert human_size(1024) == "1.0 KB"
        assert human_size(1536) == "1.5 KB"
        assert human_size(5 * 1024**3) == "5.0 GB"

    def test_never_goes_beyond_TB(self):
        # The loop stops at TB even if the number keeps growing.
        assert human_size(2 * 1024**5).endswith("TB")


class TestMemorySummary:
    def test_with_no_models_loaded(self):
        assert memory_summary([]) == (0, 0, 0)

    def test_sums_total_and_vram_separately(self):
        running = [
            {"name": "a", "size": 1000, "size_vram": 1000},
            {"name": "b", "size": 500, "size_vram": 0},
        ]
        total, vram, count = memory_summary(running)
        assert (total, vram, count) == (1500, 1000, 2)

    def test_tolerates_missing_or_null_fields(self):
        # /api/ps does not always include size_vram (e.g. a purely CPU model).
        running = [{"name": "a"}, {"name": "b", "size": 10, "size_vram": None}]
        assert memory_summary(running) == (10, 0, 2)
