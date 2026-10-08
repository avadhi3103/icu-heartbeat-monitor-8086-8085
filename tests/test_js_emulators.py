"""The browser's JavaScript 8086/8085 emulators must match the reference ones.

Feeds the same sequence of inputs (every combination of organ levels and
ventilator, then random changes) to web/js/machine.js under Node and to
Unicorn + sim/cpu8085.py, and compares the 8086 data block (inputs, outputs,
internal state) and the 8085 alarm bytes after every simulated second.
"""

import itertools
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from reference import Alarm8085, Vitals8086

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


def sequence():
    steps = []
    for combo in itertools.product(range(4), range(4), range(4), range(4), range(4), range(2)):
        steps += [list(combo)] * 2
    rng = random.Random(8086)
    for _ in range(1000):
        steps.append([rng.randrange(4) for _ in range(5)] + [rng.randrange(2)])
    return steps


@pytest.mark.skipif(NODE is None, reason="Node.js not installed")
def test_js_emulators_match_unicorn_and_python_8085():
    steps = sequence()
    proc = subprocess.run([NODE, str(ROOT / "tests" / "js_runner.mjs")], input=json.dumps(steps),
                          capture_output=True, text=True, cwd=ROOT, timeout=600)
    assert proc.returncode == 0, proc.stderr
    js = json.loads(proc.stdout)

    v, a = Vitals8086(), Alarm8085()
    for i, st in enumerate(steps):
        h, l, k, li, b, vent = st
        out = v.run(heart=h, lung=l, kidney=k, liver=li, brain=b, vent=vent)
        alarm = a.run(out)
        assert js[i]["block"] == list(v.data_block()), f"8086 differs at step {i} inputs {st}"
        assert js[i]["alarm"] == [alarm["LEVEL"], alarm["BITS"], alarm["COUNT"]], \
            f"8085 differs at step {i} inputs {st}"
