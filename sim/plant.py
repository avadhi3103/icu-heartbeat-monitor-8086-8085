"""Physical model of the heated mixing tank (explicit Euler, 1 ms steps).

    dT/dt = (heater*Ph - cooling*Pc - k*(T - Tamb)) / C  + feed mixing
    dL/dt = (qin(inlet DAC) - qout(outlet DAC, pump)) / A
    P     = gas(n, T, headspace) + vapour(T); vent and relief valve remove gas
    flow  = inlet flow, derived from the inlet valve opening

The plant only sees actuators that are POWERED: the system passes it the
8255/DAC outputs gated by the master relay (8085 SOD). With the relay off
everything is de-energised (pump/heater/cooling off, valves closed).
"""

import math
from dataclasses import dataclass, field

# Transmitter full-scale values: counts = round(value / FS * 255)
FULL_SCALE = {0: 150.0, 1: 10.0, 2: 100.0, 3: 50.0}
VREF = 5.0


@dataclass
class Actuators:
    pump: bool = False
    heater: bool = False
    cooling: bool = False
    relief: bool = False
    inlet: int = 0             # DAC code 0..255
    outlet: int = 0
    powered: bool = True       # master relay state


@dataclass
class Faults:
    heater_runaway: bool = False       # heater contactor welded: on whenever powered
    cooling_failure: bool = False      # cooling has no effect
    vent_blocked: bool = False         # normal breather vent blocked
    outlet_stuck: bool = False         # outlet valve stuck closed
    sensor_open: set = field(default_factory=set)      # channels reading open circuit
    sensor_stuck: dict = field(default_factory=dict)   # channel -> stuck counts


class Plant:
    T_AMB = 25.0           # degC
    C = 1.0                # lumped heat capacity (normalised)
    PH = 1.5               # heater, degC/s
    PC = 1.2               # cooling coil, degC/s
    K_LOSS = 0.01          # 1/s, loss to ambient
    V_TANK = 50.0          # L at 100 %
    QIN_MAX = 50.0         # L/min, inlet valve fully open
    QOUT_PUMP = 12.0       # L/min, outlet fully open with the pump running
    QOUT_GRAVITY = 4.0     # L/min, outlet fully open, pump off
    Q_GAS = 0.1            # gas evolution (bar-equivalents/s at reference)
    G_VENT = 0.25          # breather vent conductance
    G_RELIEF = 2.0         # relief valve conductance

    def __init__(self, temperature=25.0, level=45.0):
        self.T = temperature
        self.L = level
        self.faults = Faults()
        h = self._headspace()
        self.n = h * 298.15 / (self.T + 273.15)      # gas inventory: 1.0 bar at start
        self.P = self._pressure()
        self.flow = 0.0
        self.qout = 0.0

    # ---------------------------------------------------------------- physics
    def _headspace(self):
        return max(0.02, 1.0 - self.L / 100.0)

    @staticmethod
    def vapour_pressure(t):
        """Clausius-Clapeyron fit for water, bar."""
        return 1.013 * math.exp(4900.0 * (1.0 / 373.15 - 1.0 / (t + 273.15)))

    def _pressure(self):
        gas = self.n * (self.T + 273.15) / 298.15 / self._headspace()
        return gas + self.vapour_pressure(self.T)

    def step(self, dt, act):
        f = self.faults
        heater = act.heater or (f.heater_runaway and act.powered)
        cooling = act.cooling and not f.cooling_failure

        qin = act.inlet / 255.0 * self.QIN_MAX
        if f.outlet_stuck or self.L <= 0.0:
            qout = 0.0
        else:
            qout = act.outlet / 255.0 * (self.QOUT_PUMP if act.pump else self.QOUT_GRAVITY)
        self.L += (qin - qout) / 60.0 / (self.V_TANK / 100.0) * dt
        self.L = min(100.0, max(0.0, self.L))

        v_liquid = max(1.0, self.L / 100.0 * self.V_TANK)
        dT = (heater * self.PH - cooling * self.PC - self.K_LOSS * (self.T - self.T_AMB)) / self.C
        dT += qin / 60.0 / v_liquid * (self.T_AMB - self.T)   # cold feed mixing
        self.T += dT * dt

        p = self._pressure()
        vent = 0.0 if f.vent_blocked else self.G_VENT * max(0.0, p - 1.0)
        relief = self.G_RELIEF * max(0.0, p - 1.0) if act.relief else 0.0
        self.n = max(0.0, self.n + (self.Q_GAS - vent - relief) * dt)
        self.P = self._pressure()
        self.flow = qin
        self.qout = qout

    # ----------------------------------------------------------- transmitters
    def true_values(self):
        return [self.T, self.P, self.L, self.flow]

    def transmitter_voltages(self):
        """0-5 V per ADC channel, including injected sensor faults."""
        volts = [0.0] * 8
        for ch, value in enumerate(self.true_values()):
            volts[ch] = min(VREF, max(0.0, value / FULL_SCALE[ch] * VREF))
            if ch in self.faults.sensor_stuck:
                volts[ch] = self.faults.sensor_stuck[ch] / 255.0 * VREF
            if ch in self.faults.sensor_open:
                volts[ch] = VREF            # open loop pulls the input to full scale
        return volts
