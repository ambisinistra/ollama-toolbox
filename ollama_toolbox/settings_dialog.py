from PyQt6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QSpinBox


def open_settings_dialog(parent, cfg):
    """Muestra un diálogo modal para editar cfg in-place. Devuelve True si se guardó."""
    dlg = QDialog(parent)
    dlg.setWindowTitle("Configuración de Ollama Toolbox")
    form = QFormLayout(dlg)

    host_edit = QLineEdit(cfg["host"])
    form.addRow("Host de la API:", host_edit)

    scope_combo = QComboBox()
    scope_combo.addItems(["user", "system", "none"])
    scope_combo.setCurrentText(cfg["service_scope"])
    form.addRow("Gestión del servicio:", scope_combo)

    service_edit = QLineEdit(cfg["service_name"])
    form.addRow("Nombre del servicio:", service_edit)

    terminal_edit = QLineEdit(cfg["terminal_command"])
    form.addRow("Comando de terminal:", terminal_edit)

    poll_spin = QSpinBox()
    poll_spin.setRange(2, 60)
    poll_spin.setValue(int(cfg["poll_interval_seconds"]))
    form.addRow("Intervalo de refresco (s):", poll_spin)

    # -1 se muestra como "para siempre": es el mínimo del rango, así que QSpinBox
    # lo reemplaza por ese texto en vez de mostrar un número negativo sin sentido.
    keep_alive_spin = QSpinBox()
    keep_alive_spin.setRange(-1, 86400)
    keep_alive_spin.setSpecialValueText("para siempre")
    keep_alive_spin.setSuffix(" s")
    keep_alive_spin.setValue(int(cfg.get("keep_alive_seconds", -1)))
    keep_alive_spin.setToolTip(
        "Cuánto mantiene Ollama el modelo en memoria tras encenderlo.\n"
        "'para siempre' lo deja cargado hasta que lo apagues a mano;\n"
        "un valor en segundos lo descarga solo tras ese tiempo sin uso."
    )
    form.addRow("Mantener en memoria:", keep_alive_spin)

    timeout_spin = QSpinBox()
    timeout_spin.setRange(15, 1800)
    timeout_spin.setSuffix(" s")
    timeout_spin.setValue(int(cfg.get("busy_timeout_seconds", 120)))
    timeout_spin.setToolTip(
        "Si encender/apagar no termina en este tiempo, se fuerza una verificación\n"
        "real del estado en vez de quedar congelado (subilo si tenés modelos muy\n"
        "grandes en un disco lento)."
    )
    form.addRow("Límite si se cuelga (s):", timeout_spin)

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    form.addRow(buttons)

    if dlg.exec() == QDialog.DialogCode.Accepted:
        cfg["host"] = host_edit.text().strip() or cfg["host"]
        cfg["service_scope"] = scope_combo.currentText()
        cfg["service_name"] = service_edit.text().strip() or cfg["service_name"]
        cfg["terminal_command"] = terminal_edit.text().strip() or cfg["terminal_command"]
        cfg["poll_interval_seconds"] = poll_spin.value()
        cfg["busy_timeout_seconds"] = timeout_spin.value()
        cfg["keep_alive_seconds"] = keep_alive_spin.value()
        return True
    return False
