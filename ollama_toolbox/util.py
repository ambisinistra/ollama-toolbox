def memory_summary(running_models):
    """Resume cuánta memoria ocupan en total los modelos cargados.

    Recibe la lista cruda de /api/ps y devuelve (total_bytes, vram_bytes, count).
    Ollama informa `size` como el total residente y `size_vram` como la porción que
    está en GPU, así que lo que no es VRAM se considera RAM del sistema.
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
