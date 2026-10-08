// Entry point: 3D view, user controls, and the once-per-second CPU cycle.

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import { Machine, ORGANS, OUTPUTS, RHYTHMS } from "./machine.js";
import { BedsideMonitor } from "./monitor.js";
import { HospitalScene } from "./scene.js";
import { MonitorAudio } from "./audio.js";

const $ = (id) => document.getElementById(id);
const LEVELS = ["Normal", "Mild", "Severe", "Failure"];
const ORGAN_INFO = {
  HEART: ["Heart", "failure = cardiac arrest"],
  LUNG: ["Lungs", "respiratory failure"],
  KIDNEY: ["Kidneys", "renal failure"],
  LIVER: ["Liver", "hepatic failure"],
  BRAIN: ["Brain", "head injury / no breathing drive"],
};
const PRESETS = {
  "Healthy": { levels: {}, vent: false },
  "Heart attack": { levels: { HEART: 2 }, vent: false },
  "Cardiac arrest": { levels: { HEART: 3 }, vent: true },
  "Pneumonia (ARDS)": { levels: { LUNG: 3 }, vent: true },
  "Head injury": { levels: { BRAIN: 3 }, vent: true },
  "Kidney failure": { levels: { KIDNEY: 3 }, vent: false },
  "Sepsis (multi-organ)": { levels: { HEART: 1, LUNG: 2, KIDNEY: 2, LIVER: 2 }, vent: false },
};
const VIEWS = {
  "Room": { pos: [3.3, 3.0, 2.2], target: [-0.25, 0.85, -1.35] },
  "Patient": { pos: [0.75, 1.75, -0.45], target: [0, 0.95, -1.38] },
  "Head": { pos: [0.62, 1.3, -1.75], target: [0, 0.96, -1.88] },
  "Monitor": { pos: [-0.25, 1.5, -1.45], target: [-0.95, 1.43, -2.45] },
  "Ventilator": { pos: [0.4, 1.5, -0.2], target: [-1.0, 0.95, -1.35] },
};

// ------------------------------------------------------------------- state
const state = {
  levels: Object.fromEntries(ORGANS.map((o) => [o, 0])),
  vent: false,
  paused: false,
  xray: false,
  showLabels: false,
};
let machine, monitor, hospital, audio;
let renderer, labelRenderer, camera, controls;
let lastAlarmLevel = 0;
let sampleTimer = 0;
let camAnim = null;

function log(text, cls = "") {
  const el = document.createElement("div");
  el.className = cls;
  const t = monitor ? monitor.clock : 0;
  el.textContent = `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(Math.floor(t % 60)).padStart(2, "0")}  ${text}`;
  const box = $("log");
  box.prepend(el);
  while (box.children.length > 80) box.lastChild.remove();
}

// ------------------------------------------------------------------ setup
function init() {
  machine = new Machine();
  monitor = new BedsideMonitor(document.createElement("canvas"));
  hospital = new HospitalScene(monitor.canvas);
  audio = new MonitorAudio();

  renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  $("view").appendChild(renderer.domElement);
  labelRenderer = new CSS2DRenderer({ element: $("labels") });

  camera = new THREE.PerspectiveCamera(38, 1, 0.05, 100);
  camera.position.set(...VIEWS.Room.pos);
  controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(...VIEWS.Room.target);
  controls.enableDamping = true;
  controls.minDistance = 0.4;
  controls.maxDistance = 12;
  controls.maxPolarAngle = Math.PI * 0.49;
  window.addEventListener("resize", resize);
  resize();

  buildControls();
  setupPicking();
  sample();                               // first CPU run immediately
  log("System start: 8086 vitals program + 8085 alarm program loaded", "ok");
  requestAnimationFrame(frame);
}

function resize() {
  const w = window.innerWidth, h = window.innerHeight;
  renderer.setSize(w, h);
  labelRenderer.setSize(w, h);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}

// --------------------------------------------------------------- controls
function buildControls() {
  const organs = $("organs");
  for (const name of ORGANS) {
    const div = document.createElement("div");
    div.className = "organ";
    div.innerHTML = `<div class="name">${ORGAN_INFO[name][0]} <small>${ORGAN_INFO[name][1]}</small></div>
      <div class="seg">${LEVELS.map((l, i) => `<button class="l${i}" data-o="${name}" data-l="${i}">${l}</button>`).join("")}</div>`;
    organs.appendChild(div);
  }
  organs.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) setLevel(b.dataset.o, +b.dataset.l);
  });
  $("vent").addEventListener("click", () => setVent(!state.vent));

  for (const [name, p] of Object.entries(PRESETS)) {
    const b = document.createElement("button");
    b.className = "btn";
    b.textContent = name;
    b.onclick = () => {
      ORGANS.forEach((o) => setLevel(o, p.levels[o] || 0, true));
      setVent(p.vent, true);
      log(`Scenario: ${name}`);
    };
    $("presets").appendChild(b);
  }
  for (const name of Object.keys(VIEWS)) {
    const b = document.createElement("button");
    b.className = "btn";
    b.textContent = name;
    b.onclick = () => flyTo(name);
    $("views").appendChild(b);
  }
  $("xray").onchange = (e) => { state.xray = e.target.checked; };
  $("labelsChk").onchange = (e) => { state.showLabels = e.target.checked; };
  $("bigMon").onchange = (e) => $("monitorBig").classList.toggle("hidden", !e.target.checked);
  $("pause").onclick = () => {
    state.paused = !state.paused;
    $("pause").textContent = state.paused ? "Resume" : "Pause";
    $("pause").classList.toggle("active", state.paused);
    if (state.paused) audio.stopAll();
  };
  $("sound").onclick = () => {
    audio.enable(!audio.enabled);
    $("sound").textContent = `Sound: ${audio.enabled ? "on" : "off"}`;
    $("sound").classList.toggle("active", audio.enabled);
    if (!audio.enabled) audio.stopAll();
  };
  $("cpuToggle").onclick = () => {
    const c = $("cpu").classList.toggle("collapsed");
    $("cpuToggle").textContent = c ? "show" : "hide";
  };
  refreshButtons();
}

function setLevel(organ, level, quiet = false) {
  if (state.levels[organ] === level) return;
  state.levels[organ] = level;
  refreshButtons();
  if (!quiet) log(`${ORGAN_INFO[organ][0]} set to ${LEVELS[level]}`);
}
function setVent(on, quiet = false) {
  if (state.vent === on) return;
  state.vent = on;
  refreshButtons();
  if (!quiet) log(`Ventilator ${on ? "ON" : "OFF"}`);
}
function refreshButtons() {
  document.querySelectorAll(".seg button").forEach((b) => {
    b.classList.toggle("on", state.levels[b.dataset.o] === +b.dataset.l);
  });
  $("vent").classList.toggle("on", state.vent);
}

function flyTo(name) {
  const v = VIEWS[name];
  camAnim = { t: 0, fromP: camera.position.clone(), fromT: controls.target.clone(),
              toP: new THREE.Vector3(...v.pos), toT: new THREE.Vector3(...v.target) };
}

// ----------------------------------------------------------------- picking
function setupPicking() {
  const ray = new THREE.Raycaster(), mouse = new THREE.Vector2(), tip = $("tip");
  let down = null;
  const pick = (e) => {
    const r = renderer.domElement.getBoundingClientRect();
    mouse.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(mouse, camera);
    const hit = ray.intersectObjects(hospital.pickables, false)[0];
    return hit ? hit.object.userData : null;
  };
  renderer.domElement.addEventListener("pointermove", (e) => {
    const u = pick(e);
    hospital.hovered = u && u.organ;
    if (u && (u.organ || u.monitor)) {
      tip.style.display = "block";
      tip.style.left = `${e.clientX + 14}px`;
      tip.style.top = `${e.clientY + 10}px`;
      tip.textContent = u.organ
        ? `${ORGAN_INFO[u.organ][0]}: ${LEVELS[state.levels[u.organ]]}  (click: worse, shift+click: better)`
        : "Bedside monitor (click to zoom)";
      renderer.domElement.style.cursor = "pointer";
    } else {
      tip.style.display = "none";
      renderer.domElement.style.cursor = "";
    }
  });
  renderer.domElement.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
  renderer.domElement.addEventListener("pointerup", (e) => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5 || e.button !== 0) return;
    const u = pick(e);
    if (u && u.organ) {
      const l = state.levels[u.organ];
      setLevel(u.organ, e.shiftKey ? Math.max(0, l - 1) : (l + 1) % 4);
    } else if (u && u.monitor) flyTo("Monitor");
  });
}

// ---------------------------------------------------- the CPU cycle (1 s)
function sample() {
  const r = machine.sample(state.levels, state.vent);
  monitor.setData(r.vitals, r.alarm, state.vent);
  if (r.alarm.level !== lastAlarmLevel) {
    const names = ["HR", "BP", "SpO2", "RESP", "RHYTHM"].filter((_, i) => r.alarm.bits & (1 << i)).join(", ");
    if (r.alarm.level === 2) log(`8085: CRITICAL alarm (${names})`, "crit");
    else if (r.alarm.level === 1) log(`8085: warning (${names})`, "warn");
    else log("8085: alarm cleared, vitals normal", "ok");
    lastAlarmLevel = r.alarm.level;
  }
  updateCpuPanel(r);
}

function updateCpuPanel(r) {
  const c = machine.cpu86, regs = c.regs(), h = (v, n = 4) => v.toString(16).toUpperCase().padStart(n, "0");
  const v = r.vitals;
  $("t86").innerHTML = [
    ["inputs", ORGANS.map((o) => `${o[0]}${state.levels[o]}`).join(" ") + `  V${state.vent ? 1 : 0}`],
    ["HR / RR", `${v.HR} bpm / ${v.RR} /min`],
    ["BP (MAP)", `${v.SYS}/${v.DIA} (${v.MAP}) mmHg`],
    ["SpO2", `${v.SPO2} %`],
    ["rhythm", `${v.RHYTHM} = ${RHYTHMS[v.RHYTHM]}`],
    ["AX BX CX DX", `${h(regs.AX)} ${h(regs.BX)} ${h(regs.CX)} ${h(regs.DX)}`],
    ["SI DI BP SP", `${h(regs.SI)} ${h(regs.DI)} ${h(regs.BP)} ${h(regs.SP)}`],
    ["CS:IP FLAGS", `${h(regs.CS)}:${h(regs.IP)}  ${h(regs.FLAGS)}`],
    ["instructions", `${r.n86} this run, run #${machine.samples}`],
  ].map(([k, val]) => `<tr><td>${k}</td><td>${val}</td></tr>`).join("");
  const a = machine.cpu85, rr = a.r;
  $("t85").innerHTML = [
    ["mailbox 2000h", OUTPUTS.map((o) => h(v[o], 2)).join(" ")],
    ["ALEVEL 2010h", `${r.alarm.level} = ${["normal", "WARNING", "CRITICAL"][r.alarm.level]}`],
    ["ABITS 2011h", `${r.alarm.bits.toString(2).padStart(8, "0")}b`],
    ["ACOUNT 2012h", `${r.alarm.count} critical runs in a row`],
    ["A B C D E", `${h(rr[7], 2)} ${h(rr[0], 2)} ${h(rr[1], 2)} ${h(rr[2], 2)} ${h(rr[3], 2)}`],
    ["HL SP PC", `${h(a.hl)} ${h(a.sp)} ${h(a.pc)}`],
    ["flags S Z AC P CY", ["S", "Z", "AC", "P", "CY"].map((_, i) => (a.f >> [7, 6, 4, 2, 0][i]) & 1).join(" ")],
    ["T-states", `${r.t85} this run`],
  ].map(([k, val]) => `<tr><td>${k}</td><td>${val}</td></tr>`).join("");
  const block = machine.dataBlock();
  let out = "";
  for (let row = 0; row < 5; row++) {
    const bytes = Array.from(block.slice(row * 16, row * 16 + 16)).map((b) => h(b, 2)).join(" ");
    out += `0F${row}0  ${bytes}\n`;
  }
  $("dump").textContent = out;
}

// --------------------------------------------------------------- frame loop
let prev = performance.now();
function frame(now) {
  const dt = Math.min(0.05, (now - prev) / 1000);
  prev = now;
  tick(dt);
  requestAnimationFrame(frame);
}

function tick(dt, render = true) {
  let beat = false;
  if (!state.paused) {
    sampleTimer += dt;
    if (sampleTimer >= 1) { sampleTimer -= 1; sample(); }
    beat = monitor.update(dt);
    if (beat) audio.beat(monitor.vitals.SPO2);
    audio.update(dt, monitor.alarm.level, monitor.vitals.RHYTHM === 4);
  }
  hospital.update(state.paused ? 0 : dt, sceneState(beat));
  if (camAnim) {
    camAnim.t = Math.min(1, camAnim.t + dt * 1.2);
    const k = camAnim.t * camAnim.t * (3 - 2 * camAnim.t);
    camera.position.lerpVectors(camAnim.fromP, camAnim.toP, k);
    controls.target.lerpVectors(camAnim.fromT, camAnim.toT, k);
    if (camAnim.t >= 1) camAnim = null;
  }
  controls.update();
  if (!render) return;                   // fast-forward (debug hook): skip drawing

  monitor.draw();
  const big = $("monitorBig");
  if (!big.classList.contains("hidden")) {
    if (big.width !== monitor.canvas.width) { big.width = monitor.canvas.width; big.height = monitor.canvas.height; }
    big.getContext("2d").drawImage(monitor.canvas, 0, 0);
  }
  renderer.render(hospital.scene, camera);
  labelRenderer.render(hospital.scene, camera);
}

function sceneState(beat) {
  return { vitals: monitor.vitals, alarm: monitor.alarm, levels: state.levels, vent: state.vent,
           beat, breath: monitor.breathValue, xray: state.xray, showLabels: state.showLabels };
}

// Debug hook: step the simulation by hand (e.g. icu.advance(10) in the console).
window.icu = {
  advance(seconds, fps = 30) {
    const n = Math.round(seconds * fps);
    for (let i = 0; i < n; i++) tick(1 / fps, i === n - 1);
  },
  state,
  get machine() { return machine; },
  setLevel, setVent, flyTo,
};

try {
  init();
} catch (e) {
  $("err").style.display = "grid";
  $("err").textContent = "Failed to start:\n" + (e.stack || e);
  throw e;
}
