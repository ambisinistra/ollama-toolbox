def memory_summary(running_models):
    """Summarizes how much memory the loaded models take in total.

    Receives the raw list from /api/ps and returns (total_bytes, vram_bytes, count).
    Ollama reports `size` as the total resident size and `size_vram` as the portion
    on GPU, so whatever is not VRAM is treated as system RAM.
    """
    total = sum(m.get("size", 0) or 0 for m in running_models)
    vram = sum(m.get("size_vram", 0) or 0 for m in running_models)
    return total, vram, len(running_models)


def human_size(n):
    if not n:
        return "-"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"
