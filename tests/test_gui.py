"""GUI smoke test (offscreen): the window builds, buttons drive input lines,
and the panels show values read from the simulated hardware."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_gui_builds_and_reflects_hardware(app):
    from gui.app import MainWindow
    w = MainWindow()
    w.timer.stop()
    w.plot_timer.stop()
    w._advance(300)
    w.sys.press("START")
    w._advance(500)
    w.refresh()
    w.update_plots()
    assert w.sys.mode == "RUN"
    assert w.p_ram.values["MODE"].text() == "RUN"
    assert w.p_ports.values["8255-A PB (out)"].text().startswith(f"{w.sys.port_b:02X}h")
    assert w.seg.patterns == [w.sys.ppiB.output_value(i) for i in range(3)]
    assert w.p_85.values["state"].text() == "ARMED"
    w.estop_btn.setChecked(True)                 # drives the E-stop line only
    w._advance(10)
    w.refresh()
    assert w.sys.mode == "ESTOP" and not w.sys.relay
    assert "DROPPED" in w.p_ports.values["Relay (8085 SOD)"].text()
    assert "E-STOP" in w.log_view.toPlainText()
    w.step_tick()
    assert w.paused
    w.close()
