// Runs web/js/machine.js under Node for the equivalence test.
// stdin: JSON list of [heart, lung, kidney, liver, brain, vent] per second
// stdout: JSON list of {block: [80 bytes], alarm: [level, bits, count]}
import { Machine, ORGANS } from "../web/js/machine.js";

let input = "";
process.stdin.on("data", (d) => { input += d; });
process.stdin.on("end", () => {
  const steps = JSON.parse(input);
  const m = new Machine();
  const out = steps.map((st) => {
    const levels = {};
    ORGANS.forEach((n, i) => { levels[n] = st[i]; });
    const r = m.sample(levels, st[5]);
    return { block: Array.from(m.dataBlock()), alarm: [r.alarm.level, r.alarm.bits, r.alarm.count] };
  });
  process.stdout.write(JSON.stringify(out));
});
