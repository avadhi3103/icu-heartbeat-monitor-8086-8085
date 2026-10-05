"""PySide6 front panel: a THIN visualiser for the simulated hardware.

Everything shown is read from simulated hardware state: 8255 port latches,
DAC latches, chip registers, CPU registers, the 8085 SOD line and the 8086
RAM state block. The GUI makes no control decisions; its buttons only drive
input lines (START/STOP/RESET on 8255-A PC5-7, the E-stop line) and the
fault-injection switches of the simulated plant.

Run:  python -m gui.app      (or `make run`)
"""

import os
import sys
import time
from collections import deque

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QButtonGroup, QCheckBox, QComboBox, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit, QPushButton, QScrollArea,
    QSpinBox, QVBoxLayout, QWidget,
)

from sim.system import EVENTS, MODES, System  # noqa: E402
from tools import build  # noqa: E402

MONO = QFont("Consolas", 9)
MONO.setStyleHint(QFont.Monospace)
CHANNELS = ["0 temperature", "1 pressure", "2 level", "3 flow"]


def b8(v):
    return f"{v:02X}h {v:08b}"


# ============================================================================
# 7-segment display: draws segments a-g straight from the raw 8255-B bits
# ============================================================================
class SevenSegment(QWidget):
    #   a: top, b: top-right, c: bottom-right, d: bottom, e: bottom-left,
    #   f: top-left, g: middle   (bit0 = a ... bit6 = g)
    SEGS = {
        0: [(0.15, 0.05), (0.85, 0.05), (0.75, 0.13), (0.25, 0.13)],
        1: [(0.87, 0.07), (0.87, 0.47), (0.78, 0.43), (0.78, 0.15)],
        2: [(0.87, 0.53), (0.87, 0.93), (0.78, 0.85), (0.78, 0.57)],
        3: [(0.15, 0.95), (0.85, 0.95), (0.75, 0.87), (0.25, 0.87)],
        4: [(0.13, 0.53), (0.13, 0.93), (0.22, 0.85), (0.22, 0.57)],
        5: [(0.13, 0.07), (0.13, 0.47), (0.22, 0.43), (0.22, 0.15)],
        6: [(0.17, 0.50), (0.27, 0.45), (0.73, 0.45), (0.83, 0.50), (0.73, 0.55), (0.27, 0.55)],
    }

    def __init__(self):
        super().__init__()
        self.patterns = [0, 0, 0]
        self.setMinimumSize(210, 110)

    def set_patterns(self, pats):
        if pats != self.patterns:
            self.patterns = list(pats)
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#111"))
        w = (self.width() - 30) / 3
        h = self.height() - 20
        for d, pat in enumerate(self.patterns):
            x0, y0 = 10 + d * (w + 5), 10
            for bit, pts in self.SEGS.items():
                on = bool(pat & (1 << bit))
                p.setBrush(QColor("#ff3030") if on else QColor("#2a0808"))
                p.setPen(Qt.NoPen)
                p.drawPolygon(QPolygonF([QPointF(x0 + x * w, y0 + y * h) for x, y in pts]))
        p.end()


# ============================================================================
# Tank graphic: level from the physical plant, actuators from the port latches
# ============================================================================
class TankView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(380, 360)
        self.state = None

    def set_state(self, **kw):
        self.state = kw
        self.update()

    @staticmethod
    def lamp(p, x, y, on, color, label):
        p.setBrush(QColor(color) if on else QColor("#333"))
        p.setPen(QPen(QColor("#888"), 1))
        p.drawEllipse(QRectF(x, y, 16, 16))
        p.setPen(QColor("#ddd"))
        p.drawText(QPointF(x + 22, y + 13), label)

    def paintEvent(self, _):
        if not self.state:
            return
        s = self.state
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#1d2025"))
        tx, ty, tw, th = 110, 60, 160, 230
        # liquid
        lvl = max(0.0, min(1.0, s["level"] / 100))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(60, 120, 220, 200))
        p.drawRect(QRectF(tx, ty + th * (1 - lvl), tw, th * lvl))
        # trip / warning marks
        for frac, col in ((0.95, "#ff4040"), (0.85, "#ffb030"), (0.60, "#40d040"), (0.20, "#ffb030")):
            p.setPen(QPen(QColor(col), 1, Qt.DashLine))
            yy = ty + th * (1 - frac)
            p.drawLine(QPointF(tx - 8, yy), QPointF(tx + tw + 8, yy))
        # tank outline
        p.setPen(QPen(QColor("#ccc"), 3))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(tx, ty, tw, th))
        # heater coil
        p.setPen(QPen(QColor("#ff5020") if s["heater"] else QColor("#555"), 4))
        for i in range(5):
            x = tx + 25 + i * 25
            p.drawLine(QPointF(x, ty + th - 10), QPointF(x + 12, ty + th - 25))
        # cooling coil
        p.setPen(QPen(QColor("#30d0ff") if s["cooling"] else QColor("#555"), 3))
        p.drawRect(QRectF(tx + 20, ty + 40, tw - 40, 18))
        # inlet pipe (top-left) with valve opening
        p.setPen(QPen(QColor("#aaa"), 6))
        p.drawLine(QPointF(20, ty + 20), QPointF(tx, ty + 20))
        self._valve(p, 60, ty + 20, s["inlet"])
        # outlet pipe (bottom-right) with valve and pump
        p.drawLine(QPointF(tx + tw, ty + th - 15), QPointF(self.width() - 20, ty + th - 15))
        self._valve(p, tx + tw + 30, ty + th - 15, s["outlet"])
        p.setBrush(QColor("#30d030") if s["pump"] else QColor("#444"))
        p.setPen(QPen(QColor("#ccc"), 2))
        p.drawEllipse(QPointF(tx + tw + 75, ty + th - 15), 14, 14)
        p.setPen(QColor("#ddd"))
        p.drawText(QPointF(tx + tw + 60, ty + th + 18), "PUMP")
        # relief valve (top)
        p.setPen(QPen(QColor("#aaa"), 5))
        p.drawLine(QPointF(tx + tw - 30, ty), QPointF(tx + tw - 30, ty - 30))
        p.setBrush(QColor("#ffd020") if s["relief"] else QColor("#444"))
        p.setPen(QPen(QColor("#ccc"), 1))
        p.drawRect(QRectF(tx + tw - 40, ty - 45, 20, 15))
        p.setPen(QColor("#ddd"))
        p.drawText(QPointF(tx + tw - 70, ty - 50), "RELIEF")
        # text
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(QPointF(tx + 5, ty + th + 18), f"level {s['level']:5.1f} %   flow {s['flow']:4.1f} L/min")
        p.drawText(QPointF(tx + 5, ty + th + 34), f"T {s['temp']:5.1f} C   P {s['pres']:4.2f} bar")
        p.drawText(QPointF(14, ty + 5), f"INLET {s['inlet']:3d}")
        p.drawText(QPointF(tx + tw + 12, ty + th - 30), f"OUTLET {s['outlet']:3d}")
        # lamps
        self.lamp(p, 10, 300, s["ready"], "#30e030", "READY")
        self.lamp(p, 10, 322, s["fault"], "#ffb000", "FAULT")
        self.lamp(p, 10, 344, s["alarm"] and (time.time() * 2) % 2 < 1.4, "#ff2020", "ALARM")
        rx = self.width() - 150
        self.lamp(p, rx, 10, s["relay"], "#30e030", "MASTER RELAY")
        self.lamp(p, rx, 32, s["hb"], "#40a0ff", "HEARTBEAT PB7")
        p.setFont(QFont("Segoe UI", 14, QFont.Bold))
        p.setPen(QColor({"RUN": "#40e040", "IDLE": "#c0c0c0", "TRIPPED": "#ffb000",
                         "ESTOP": "#ff3030"}.get(s["mode"], "#fff")))
        p.drawText(QPointF(10, 26), f"MODE: {s['mode']}")
        p.end()

    @staticmethod
    def _valve(p, x, y, value):
        frac = value / 255
        p.setPen(QPen(QColor("#ccc"), 1))
        p.setBrush(QColor.fromHsvF(0.33 * frac, 0.8, 0.9))
        p.drawPolygon(QPolygonF([QPointF(x - 12, y - 9), QPointF(x + 12, y + 9),
                                 QPointF(x + 12, y - 9), QPointF(x - 12, y + 9)]))


# ============================================================================
# Register/latch panels
# ============================================================================
class Panel(QGroupBox):
    def __init__(self, title, rows):
        super().__init__(title)
        grid = QGridLayout(self)
        grid.setVerticalSpacing(1)
        self.values = {}
        for i, name in enumerate(rows):
            k = QLabel(name)
            k.setFont(MONO)
            v = QLabel("-")
            v.setFont(MONO)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(k, i, 0)
            grid.addWidget(v, i, 1)
            self.values[name] = v

    def set(self, name, text):
        lbl = self.values[name]
        if lbl.text() != text:
            lbl.setText(text)


# ============================================================================
# Main window
# ============================================================================
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("8086 Process Control + 8085 Safety Watchdog - simulation")
        self.sys = System()
        self.speed = 1.0
        self.paused = False
        self.debt = 0.0
        self.last = time.perf_counter()
        self.history = deque(maxlen=1200)          # (t s, T, P) every 100 ms
        self.log_seen = 0
        self.rate_window = deque(maxlen=50)
        self._build()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(20)
        self.plot_timer = QTimer(self)
        self.plot_timer.timeout.connect(self.update_plots)
        self.plot_timer.start(500)

    # ------------------------------------------------------------- layout
    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)

        # ---- left: plant, display, operator panel, faults
        left = QVBoxLayout()
        self.tank = TankView()
        left.addWidget(self.tank)
        disp_box = QGroupBox("Temperature display (8255-B segment bits)")
        dl = QVBoxLayout(disp_box)
        self.seg = SevenSegment()
        dl.addWidget(self.seg)
        left.addWidget(disp_box)

        ops = QGroupBox("Operator panel")
        ol = QGridLayout(ops)
        for i, name in enumerate(("START", "STOP", "RESET")):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, n=name: self.sys.press(n))
            ol.addWidget(b, 0, i)
        self.estop_btn = QPushButton("E-STOP")
        self.estop_btn.setCheckable(True)
        self.estop_btn.setStyleSheet(
            "QPushButton{background:#a00;color:white;font-weight:bold;padding:8px}"
            "QPushButton:checked{background:#f22;border:3px solid yellow}")
        self.estop_btn.toggled.connect(lambda on: self.sys.set_estop(on))
        ol.addWidget(self.estop_btn, 1, 0, 1, 3)
        left.addWidget(ops)

        faults = QGroupBox("Fault injection")
        fl = QGridLayout(faults)
        self.f_cool = QCheckBox("Cooling failure / heater runaway")
        self.f_cool.toggled.connect(self._fault_cooling)
        self.f_vent = QCheckBox("Blocked vent (overpressure)")
        self.f_vent.toggled.connect(lambda on: self._fault("vent_blocked", on))
        self.f_outlet = QCheckBox("Outlet stuck closed (overflow)")
        self.f_outlet.toggled.connect(lambda on: self._fault("outlet_stuck", on))
        self.f_open = QCheckBox("Sensor open-circuit")
        self.f_open_ch = QComboBox()
        self.f_open_ch.addItems(CHANNELS)
        self.f_open.toggled.connect(self._fault_open)
        self.f_open_ch.currentIndexChanged.connect(lambda _: self._fault_open(self.f_open.isChecked()))
        self.f_stuck = QCheckBox("Sensor stuck at")
        self.f_stuck_ch = QComboBox()
        self.f_stuck_ch.addItems(CHANNELS)
        self.f_stuck_val = QSpinBox()
        self.f_stuck_val.setRange(0, 255)
        self.f_stuck_val.setValue(119)
        self.f_stuck_val.setSuffix(" counts")
        self.f_stuck.toggled.connect(self._fault_stuck)
        self.f_stuck_ch.currentIndexChanged.connect(lambda _: self._fault_stuck(self.f_stuck.isChecked()))
        self.f_stuck_val.valueChanged.connect(lambda _: self._fault_stuck(self.f_stuck.isChecked()))
        hang = QPushButton("8086 HANG (write EB FE at MAIN_LOOP)")
        hang.clicked.connect(self.sys_hang)
        reboot = QPushButton("Power-cycle both CPUs")
        reboot.clicked.connect(self.reboot)
        fl.addWidget(self.f_cool, 0, 0, 1, 2)
        fl.addWidget(self.f_vent, 1, 0, 1, 2)
        fl.addWidget(self.f_outlet, 2, 0, 1, 2)
        fl.addWidget(self.f_open, 3, 0)
        fl.addWidget(self.f_open_ch, 3, 1)
        fl.addWidget(self.f_stuck, 4, 0)
        fl.addWidget(self.f_stuck_ch, 4, 1)
        fl.addWidget(self.f_stuck_val, 5, 1)
        fl.addWidget(hang, 6, 0, 1, 2)
        fl.addWidget(reboot, 7, 0, 1, 2)
        left.addWidget(faults)

        sim = QGroupBox("Simulation")
        sl = QHBoxLayout(sim)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._pause)
        step = QPushButton("Step 100 ms")
        step.clicked.connect(self.step_tick)
        self.speed_group = QButtonGroup(self)
        sl.addWidget(self.pause_btn)
        sl.addWidget(step)
        for i, (label, val) in enumerate((("1x", 1.0), ("5x", 5.0))):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _=False, v=val: self._set_speed(v))
            self.speed_group.addButton(b)
            sl.addWidget(b)
        self.time_lbl = QLabel()
        self.time_lbl.setFont(MONO)
        sl.addWidget(self.time_lbl)
        left.addWidget(sim)
        left.addStretch(1)
        outer.addLayout(left, 0)

        # ---- middle: plots and event log
        mid = QVBoxLayout()
        self.fig = Figure(figsize=(6.5, 4.6), tight_layout=True)
        self.ax_t = self.fig.add_subplot(211)
        self.ax_p = self.fig.add_subplot(212, sharex=self.ax_t)
        self.canvas = FigureCanvasQTAgg(self.fig)
        mid.addWidget(self.canvas, 3)
        log_box = QGroupBox("Event log (8086 INT 60h ring buffer, 8085, host)")
        ll = QVBoxLayout(log_box)
        self.hide_ticks = QCheckBox("hide routine IRQ4 timer INTA/EOI and button lines")
        self.hide_ticks.setChecked(True)
        ll.addWidget(self.hide_ticks)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(MONO)
        self.log_view.setMaximumBlockCount(3000)
        ll.addWidget(self.log_view)
        mid.addWidget(log_box, 2)
        outer.addLayout(mid, 1)

        # ---- right: hardware panels
        right_w = QWidget()
        right = QVBoxLayout(right_w)
        self.p_ports = Panel("Ports", ["8255-A PA (ADC)", "8255-A PB (out)", "8255-A PC",
                                       "8255-B PA (100s)", "8255-B PB (10s)", "8255-B PC (1s)",
                                       "DAC 90h inlet", "DAC 92h outlet", "Status B0h",
                                       "Relay (8085 SOD)"])
        self.p_pic = Panel("8259 PIC", ["IRR", "ISR", "IMR", "INT line", "in service", "last INTA"])
        self.p_pit = Panel("8254 PIT", ["counter 0", "mode", "OUT0"])
        self.p_86 = Panel("8086 registers", ["AX BX", "CX DX", "SI DI", "BP SP",
                                             "CS DS", "SS ES", "IP", "FLAGS", "ODITSZAPC"])
        self.p_85 = Panel("8085 watchdog", ["A  PSW", "BC DE", "HL SP", "PC", "S Z AC P CY",
                                            "IE  masks", "RST7.5 ff", "TRAP SID SOD",
                                            "WDCNT", "GOODCNT", "state", "T-states"])
        self.p_ram = Panel("8086 RAM state block (debug, DS:0200h)",
                           ["MODE", "RAW T P L F", "TEMP_C", "OUT_IMG", "DAC in/out", "FAULT",
                            "WARN", "FORCE on/off", "TICKS", "log count", "bus errors"])
        for w in (self.p_ports, self.p_pic, self.p_pit, self.p_86, self.p_85, self.p_ram):
            right.addWidget(w)
        right.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(right_w)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(330)
        outer.addWidget(scroll, 0)
        self.resize(1560, 980)
        self.refresh()
        self.update_plots()

    # ------------------------------------------------------------ actions
    def _fault(self, name, on):
        setattr(self.sys.plant.faults, name, on)
        self.sys.log.add("HOST", f"FAULT {name} {'ON' if on else 'off'}")

    def _fault_cooling(self, on):
        self.sys.plant.faults.cooling_failure = on
        self.sys.plant.faults.heater_runaway = on
        self.sys.log.add("HOST", f"FAULT cooling failure / heater runaway {'ON' if on else 'off'}")

    def _fault_open(self, on):
        f = self.sys.plant.faults
        f.sensor_open.clear()
        if on:
            f.sensor_open.add(self.f_open_ch.currentIndex())
        self.sys.log.add("HOST", f"FAULT sensor open-circuit {'ch ' + str(self.f_open_ch.currentIndex()) if on else 'off'}")

    def _fault_stuck(self, on):
        f = self.sys.plant.faults
        f.sensor_stuck.clear()
        if on:
            f.sensor_stuck[self.f_stuck_ch.currentIndex()] = self.f_stuck_val.value()

    def sys_hang(self):
        if not self.sys.hung:
            self.sys.inject_hang()

    def reboot(self):
        self.sys = System()
        self.history.clear()
        self.log_seen = 0
        self.log_view.clear()
        for cb in (self.f_cool, self.f_vent, self.f_outlet, self.f_open, self.f_stuck):
            cb.setChecked(False)
        self.estop_btn.setChecked(False)

    def _pause(self, on):
        self.paused = on
        self.debt = 0

    def _set_speed(self, v):
        self.speed = v
        self.debt = 0

    def step_tick(self):
        self.pause_btn.setChecked(True)
        self._advance(100)
        self.refresh()
        self.update_plots()

    # ---------------------------------------------------------- simulation
    def _advance(self, ms):
        s = self.sys
        for _ in range(ms):
            s.step_ms()
            if s.time_ms % 100 == 0:
                self.history.append((s.time_ms / 1000, s.plant.T, s.plant.P))

    def tick(self):
        now = time.perf_counter()
        dt = now - self.last
        self.last = now
        if not self.paused:
            self.debt += dt * 1000 * self.speed
            n = min(int(self.debt), 250)               # keep the UI responsive
            self._advance(n)
            self.debt -= n
            if self.debt > 1000:                       # host too slow: drop the backlog
                self.debt = 0
            self.rate_window.append((dt, n))
        self.refresh()

    # -------------------------------------------------------------- views
    def refresh(self):
        s = self.sys
        pb = s.port_b
        act = s.actuators()
        self.tank.set_state(
            level=s.plant.L, temp=s.plant.T, pres=s.plant.P, flow=s.plant.flow,
            pump=act.pump, heater=act.heater, cooling=act.cooling, relief=act.relief,
            inlet=act.inlet, outlet=act.outlet, relay=s.relay,
            ready=bool(pb & 0x20), fault=bool(pb & 0x40), alarm=bool(pb & 0x08),
            hb=bool(pb & 0x80), mode=s.mode)
        self.seg.set_patterns([s.ppiB.output_value(i) for i in range(3)])

        tot = sum(n for _, n in self.rate_window)
        real = sum(d for d, _ in self.rate_window) or 1
        self.time_lbl.setText(f"t = {s.time_ms / 1000:8.1f} s   x{tot / real / 1000:4.2f}")

        P = self.p_ports
        P.set("8255-A PA (ADC)", b8(s.ppiA.read(0)))
        P.set("8255-A PB (out)", b8(pb))
        P.set("8255-A PC", b8(s.ppiA.read(2)))
        for i, n in enumerate(("8255-B PA (100s)", "8255-B PB (10s)", "8255-B PC (1s)")):
            P.set(n, b8(s.ppiB.output_value(i)))
        P.set("DAC 90h inlet", b8(s.dac_inlet.value))
        P.set("DAC 92h outlet", b8(s.dac_outlet.value))
        P.set("Status B0h", b8(s.status.read(0)))
        P.set("Relay (8085 SOD)", "ENERGISED" if s.relay else "DROPPED")

        pic = s.pic
        self.p_pic.set("IRR", f"{pic.irr:08b}")
        self.p_pic.set("ISR", f"{pic.isr:08b}")
        self.p_pic.set("IMR", f"{pic.imr:08b}")
        self.p_pic.set("INT line", "1" if pic.int_line else "0")
        svc = next((i for i in range(8) if pic.isr & (1 << i)), None)
        self.p_pic.set("in service", "-" if svc is None else f"IR{svc} type {pic.base | svc:02X}h")
        self.p_pic.set("last INTA", "-" if pic.last_type is None else f"type {pic.last_type:02X}h")

        c0 = s.pit.counters[0]
        self.p_pit.set("counter 0", f"{c0.ce:5d} ({c0.ce:04X}h)")
        self.p_pit.set("mode", f"{c0.mode}  N={c0.n}")
        self.p_pit.set("OUT0", "1" if c0.out else "0")

        r = s.cpu.regs()
        self.p_86.set("AX BX", f"{r['AX']:04X} {r['BX']:04X}")
        self.p_86.set("CX DX", f"{r['CX']:04X} {r['DX']:04X}")
        self.p_86.set("SI DI", f"{r['SI']:04X} {r['DI']:04X}")
        self.p_86.set("BP SP", f"{r['BP']:04X} {r['SP']:04X}")
        self.p_86.set("CS DS", f"{r['CS']:04X} {r['DS']:04X}")
        self.p_86.set("SS ES", f"{r['SS']:04X} {r['ES']:04X}")
        self.p_86.set("IP", f"{r['IP']:04X}")
        fl = r["FLAGS"]
        self.p_86.set("FLAGS", f"{fl:04X}")
        self.p_86.set("ODITSZAPC", "".join(
            "1" if fl & (1 << b) else "0" for b in (11, 10, 9, 8, 7, 6, 4, 2, 0)))

        w = s.wd
        rr = w.r
        self.p_85.set("A  PSW", f"{rr[7]:02X}  {rr[7]:02X}{w.f:02X}")
        self.p_85.set("BC DE", f"{rr[0]:02X}{rr[1]:02X} {rr[2]:02X}{rr[3]:02X}")
        self.p_85.set("HL SP", f"{rr[4]:02X}{rr[5]:02X} {w.sp:04X}")
        self.p_85.set("PC", f"{w.pc:04X}")
        self.p_85.set("S Z AC P CY", " ".join(
            "1" if w.f & m else "0" for m in (0x80, 0x40, 0x10, 0x04, 0x01)))
        self.p_85.set("IE  masks", f"{int(w.ie)}   7.5={int(w.m75)} 6.5={int(w.m65)} 5.5={int(w.m55)}")
        self.p_85.set("RST7.5 ff", str(int(w.rst75_ff)))
        self.p_85.set("TRAP SID SOD", f"{int(w.trap_line)}    {w.sid}   {w.sod}")
        self.p_85.set("WDCNT", f"{s.wd_ram('WDCNT'):3d} x 10 ms")
        self.p_85.set("GOODCNT", f"{s.wd_ram('GOODCNT'):3d}")
        self.p_85.set("state", "LOCKED (relay off)" if s.wd_ram("STATE") else "ARMED")
        self.p_85.set("T-states", f"{w.cycles}")

        R = self.p_ram
        R.set("MODE", MODES.get(s.ram("MODE"), "?"))
        raw = s.ram("RAW", 4)
        R.set("RAW T P L F", " ".join(f"{v:3d}" for v in raw))
        R.set("TEMP_C", f"{s.ram('TEMP_C')} C")
        R.set("OUT_IMG", b8(s.ram("OUT_IMG")))
        R.set("DAC in/out", f"{s.ram('DAC_IN'):02X} / {s.ram('DAC_OUT'):02X}")
        fc = s.ram("FAULT")
        R.set("FAULT", "-" if fc == 0 else f"{fc:02X}h {EVENTS.get(fc, '')}"[:34])
        R.set("WARN", f"{s.ram('WARN'):04b}")
        R.set("FORCE on/off", f"{s.ram('FORCE_ON'):02X} / {s.ram('FORCE_OFF'):02X}")
        R.set("TICKS", str(s.ram_word("TICKS")))
        R.set("log count", str(s.ram_word("LOG_COUNT")))
        R.set("bus errors", str(s.bus.errors))
        self._append_log()

    def _append_log(self):
        log = self.sys.log
        new = log.total - self.log_seen
        if new <= 0:
            return
        entries = list(log.entries)[-min(new, len(log.entries)):]
        self.log_seen = log.total
        hide = self.hide_ticks.isChecked()
        lines = []
        for t, src, text in entries:
            if hide and ("type 54h" in text or "EOI IR4" in text or text.startswith("button")):
                continue
            lines.append(f"{t / 1000:9.3f}s {src:<5} {text}")
        if lines:
            self.log_view.appendPlainText("\n".join(lines))

    def update_plots(self):
        if not self.history:
            return
        ts = [h[0] for h in self.history]
        for ax, idx, ylabel, lines, ylim in (
            (self.ax_t, 1, "temperature (C)", ((70, "#40c040", "set point"), (90, "#ffa000", "warning"),
                                                (100, "#ff3030", "trip")), (0, 150)),
            (self.ax_p, 2, "pressure (bar)", ((5.0, "#ffa000", "warning"), (6.0, "#ff3030", "trip")),
             (0, 10)),
        ):
            ax.clear()
            ax.plot(ts, [h[idx] for h in self.history], color="#1f77b4", lw=1.5)
            for y, col, lab in lines:
                ax.axhline(y, color=col, ls="--", lw=1, label=lab)
            ax.set_ylabel(ylabel)
            ax.set_ylim(*ylim)
            ax.grid(alpha=0.3)
            ax.legend(loc="upper left", fontsize=7)
        self.ax_p.set_xlabel("time (s)")
        self.canvas.draw_idle()


def main():
    build.build_all()                      # always run the freshly assembled binaries
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
