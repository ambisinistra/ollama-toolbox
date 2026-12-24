from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
)


def open_settings_dialog(parent, cfg):
    """Shows a modal dialog to edit cfg in place. Returns True if saved."""
    dlg = QDialog(parent)
    dlg.setWindowTitle("Ollama Toolbox Settings")
    form = QFormLayout(dlg)

    host_edit = QLineEdit(cfg["host"])
    form.addRow("API host:", host_edit)

    scope_combo = QComboBox()
    scope_combo.addItems(["user", "system", "none"])
    scope_combo.setCurrentText(cfg["service_scope"])
    form.addRow("Service management:", scope_combo)

    service_edit = QLineEdit(cfg["service_name"])
    form.addRow("Service name:", service_edit)

    terminal_edit = QLineEdit(cfg["terminal_command"])
    form.addRow("Terminal command:", terminal_edit)

    poll_spin = QSpinBox()
    poll_spin.setRange(2, 60)
    poll_spin.setValue(int(cfg["poll_interval_seconds"]))
    form.addRow("Refresh interval (s):", poll_spin)

    # -1 is shown as "forever": it is the bottom of the range, so QSpinBox
    # replaces it with that text instead of showing a meaningless negative number.
    keep_alive_spin = QSpinBox()
    keep_alive_spin.setRange(-1, 86400)
    keep_alive_spin.setSpecialValueText("forever")
    keep_alive_spin.setSuffix(" s")
    keep_alive_spin.setValue(int(cfg.get("keep_alive_seconds", -1)))
    keep_alive_spin.setToolTip(
        "How long Ollama keeps the model in memory after turning it on.\n"
        "'forever' leaves it loaded until you turn it off by hand;\n"
        "a value in seconds unloads it automatically after that much idle time."
    )
    form.addRow("Keep in memory:", keep_alive_spin)

    timeout_spin = QSpinBox()
    timeout_spin.setRange(15, 1800)
    timeout_spin.setSuffix(" s")
    timeout_spin.setValue(int(cfg.get("busy_timeout_seconds", 120)))
    timeout_spin.setToolTip(
        "If turning on/off does not finish within this time, a real state check is\n"
        "forced instead of staying frozen (raise it if you have very large models\n"
        "on a slow disk)."
    )
    form.addRow("Stall timeout (s):", timeout_spin)

    agentmemory_check = QCheckBox("Show the compression queue")
    agentmemory_check.setChecked(bool(cfg.get("agentmemory_enabled", True)))
    agentmemory_check.setToolTip(
        "Reports in the panel how many agentmemory observations are waiting to be\n"
        "compressed, how many failed and how many completed since Ollama started."
    )
    form.addRow("Agentmemory:", agentmemory_check)

    agentmemory_edit = QLineEdit(str(cfg.get("agentmemory_url") or ""))
    agentmemory_edit.setPlaceholderText("http://127.0.0.1:3111")
    agentmemory_edit.setToolTip("Address of the agentmemory REST API (its token is read from disk).")
    form.addRow("Agentmemory API:", agentmemory_edit)

    agentmemory_secret_edit = QLineEdit(str(cfg.get("agentmemory_secret_file") or ""))
    agentmemory_secret_edit.setPlaceholderText("~/.agentmemory/secret")
    agentmemory_secret_edit.setToolTip(
        "File holding the agentmemory bearer token; leave empty to use\n"
        "~/.agentmemory/secret. Only the path is stored, never the token."
    )
    form.addRow("Agentmemory token file:", agentmemory_secret_edit)

    agentmemory_spin = QSpinBox()
    agentmemory_spin.setRange(5, 600)
    agentmemory_spin.setSuffix(" s")
    agentmemory_spin.setValue(int(cfg.get("agentmemory_refresh_seconds", 15)))
    agentmemory_spin.setToolTip(
        "How often the panel asks agentmemory. The queue moves at the pace of the\n"
        "local model, so checking it more often than every few seconds is wasted work."
    )
    form.addRow("Queue refresh (s):", agentmemory_spin)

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
        cfg["agentmemory_enabled"] = agentmemory_check.isChecked()
        cfg["agentmemory_url"] = agentmemory_edit.text().strip() or "http://127.0.0.1:3111"
        cfg["agentmemory_secret_file"] = agentmemory_secret_edit.text().strip()
        cfg["agentmemory_refresh_seconds"] = agentmemory_spin.value()
        return True
    return False
