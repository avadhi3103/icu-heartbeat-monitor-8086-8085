// 3D hospital room, patient with visible organs, ventilator, IV stands and the
// bedside monitor (Three.js). Units are metres, Y is up. The patient lies on
// the bed with the head towards the back wall (-Z); the patient's left side
// is +X.

import * as THREE from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";

const SKIN = new THREE.Color("#e2ae86");
const CYANOSIS = new THREE.Color("#8fa3c4");
const JAUNDICE = new THREE.Color("#e3c56a");
const SICK = new THREE.Color("#3f3540");          // failing organ: dark, grey-purple

// ---------------------------------------------------------------- helpers
function mat(color, opts = {}) {
  return new THREE.MeshStandardMaterial({ color, roughness: 0.65, metalness: 0.0, ...opts });
}
function mesh(geo, material, parent, pos = [0, 0, 0], rot = [0, 0, 0], scale = null, shadow = true) {
  const m = new THREE.Mesh(geo, material);
  m.position.set(...pos);
  m.rotation.set(...rot);
  if (scale) m.scale.set(...scale);
  m.castShadow = shadow;
  m.receiveShadow = true;
  parent.add(m);
  return m;
}
const rbox = (w, h, d, r = 0.02, seg = 3) => new RoundedBoxGeometry(w, h, d, seg, r);
const sphere = (r = 1, w = 32, h = 24) => new THREE.SphereGeometry(r, w, h);
const cyl = (rt, rb, h, seg = 24) => new THREE.CylinderGeometry(rt, rb, h, seg);

function tube(points, radius, material, parent, segs = 64, closed = false) {
  const curve = new THREE.CatmullRomCurve3(points.map((p) => new THREE.Vector3(...p)), closed);
  return mesh(new THREE.TubeGeometry(curve, segs, radius, 12, closed), material, parent);
}
/** Capsule from point a to point b. */
function limb(a, b, radius, material, parent) {
  const va = new THREE.Vector3(...a), vb = new THREE.Vector3(...b);
  const len = va.distanceTo(vb);
  const m = mesh(new THREE.CapsuleGeometry(radius, len, 8, 16), material, parent);
  m.position.copy(va).add(vb).multiplyScalar(0.5);
  m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), vb.clone().sub(va).normalize());
  return m;
}
/** Bumpy sphere (brain folds). */
function bumpySphere(r, amp, freq) {
  const g = new THREE.SphereGeometry(r, 64, 48);
  const p = g.attributes.position, v = new THREE.Vector3();
  for (let i = 0; i < p.count; i++) {
    v.fromBufferAttribute(p, i);
    const n = Math.sin(v.x * freq) * Math.sin(v.y * freq * 1.3) * Math.sin(v.z * freq * 0.9);
    v.multiplyScalar(1 + amp * n);
    p.setXYZ(i, v.x, v.y, v.z);
  }
  g.computeVertexNormals();
  return g;
}
function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

// ============================================================== the scene
export class HospitalScene {
  constructor(monitorCanvas) {
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color("#343a46");
    this.organs = {};            // name -> {group, meshes, base colors}
    this.pickables = [];
    this.time = 0;
    this.beatPulse = 0;
    this.breath = 0;
    this.skinMats = [];

    this.addLights();
    this.addRoom();
    this.addBed();
    this.addPatient();
    this.addOrgans();
    this.addMonitor(monitorCanvas);
    this.addVentilator();
    this.addIVStands();
    this.addFurniture();
  }

  // ---------------------------------------------------------------- lights
  addLights() {
    const s = this.scene;
    s.add(new THREE.HemisphereLight("#ffffff", "#8aa0b8", 1.4));
    const sun = new THREE.DirectionalLight("#ffffff", 2.0);
    sun.position.set(4, 7, 5);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.camera.left = -5;
    sun.shadow.camera.right = 5;
    sun.shadow.camera.top = 5;
    sun.shadow.camera.bottom = -5;
    sun.shadow.bias = -0.0005;
    s.add(sun);
    const fill = new THREE.DirectionalLight("#dfefff", 0.6);
    fill.position.set(-5, 4, 2);
    s.add(fill);
    this.alarmLight = new THREE.PointLight("#ff2020", 0, 3.5);
    this.alarmLight.position.set(-1.05, 1.95, -2.0);
    s.add(this.alarmLight);
  }

  // ------------------------------------------------------------------ room
  addRoom() {
    const s = this.scene;
    const tiles = canvasTexture(256, 256, (g, w, h) => {
      g.fillStyle = "#eef2f6";
      g.fillRect(0, 0, w, h);
      g.strokeStyle = "#9db3c8";
      g.lineWidth = 6;
      g.strokeRect(0, 0, w, h);
      g.fillStyle = "#e3e9ef";
      g.fillRect(12, 12, w - 24, h - 24);
    });
    tiles.wrapS = tiles.wrapT = THREE.RepeatWrapping;
    tiles.repeat.set(9, 9);
    const floor = mesh(rbox(6.0, 0.12, 6.0, 0.03), mat("#ffffff", { map: tiles, roughness: 0.35 }), s,
      [0, -0.06, -0.3], [0, 0, 0], null, false);
    floor.receiveShadow = true;
    mesh(new THREE.BoxGeometry(6.06, 0.08, 6.06), mat("#7f98b8"), s, [0, -0.14, -0.3], [0, 0, 0], null, false);

    const wall = mat("#bfe7d5", { roughness: 0.9 });
    const cap = mat("#e6f7ee", { roughness: 0.9 });
    const H = 2.7, T = 0.14;
    mesh(new THREE.BoxGeometry(6.0, H, T), wall, s, [0, H / 2, -3.3 + T / 2]);        // back wall
    mesh(new THREE.BoxGeometry(6.0, 0.02, T + 0.002), cap, s, [0, H + 0.01, -3.3 + T / 2]);
    // left wall with a door opening (z = -0.9 .. 0.3)
    const lw = (z0, z1, y0 = 0, y1 = H) =>
      mesh(new THREE.BoxGeometry(T, y1 - y0, z1 - z0), wall, s, [-3 + T / 2, (y0 + y1) / 2, (z0 + z1) / 2]);
    lw(-3.3, -0.9);
    lw(0.3, 2.7);
    lw(-0.9, 0.3, 2.25, H);
    mesh(new THREE.BoxGeometry(T + 0.002, 0.02, 6.0), cap, s, [-3 + T / 2, H + 0.01, -0.3]);
    mesh(new THREE.BoxGeometry(6.0, 0.12, 0.02), mat("#9cc9b6"), s, [0, 0.06, -3.3 + T + 0.01]); // skirting
    // glass sliding door
    const frame = mat("#c9d3dc", { metalness: 0.3, roughness: 0.4 });
    mesh(new THREE.BoxGeometry(0.08, 2.25, 0.06), frame, s, [-2.93, 1.125, -0.9]);
    mesh(new THREE.BoxGeometry(0.08, 2.25, 0.06), frame, s, [-2.93, 1.125, 0.3]);
    mesh(new THREE.BoxGeometry(0.08, 0.06, 1.26), frame, s, [-2.93, 2.22, -0.3]);
    const glass = new THREE.MeshPhysicalMaterial({ color: "#cfe8f3", transparent: true, opacity: 0.35,
      roughness: 0.05, metalness: 0.0 });
    mesh(new THREE.BoxGeometry(0.03, 2.1, 1.1), glass, s, [-2.9, 1.1, -0.3], [0, 0, 0], null, false);
    mesh(new THREE.BoxGeometry(0.05, 0.3, 0.04), frame, s, [-2.86, 1.05, 0.15]);   // handle
  }

  // ------------------------------------------------------------------- bed
  addBed() {
    const bed = new THREE.Group();
    this.scene.add(bed);
    const steel = mat("#d3d9df", { metalness: 0.4, roughness: 0.35 });
    const grey = mat("#9aa5b1", { metalness: 0.3, roughness: 0.5 });
    const dark = mat("#3a3f46");
    mesh(rbox(1.0, 0.12, 2.15, 0.04), steel, bed, [0, 0.52, -1.0]);            // frame
    mesh(rbox(0.94, 0.16, 2.05, 0.06), mat("#3f7fc0", { roughness: 0.8 }), bed, [0, 0.66, -1.0]); // mattress
    mesh(rbox(1.04, 0.62, 0.07, 0.03), steel, bed, [0, 0.82, -2.1]);           // head board
    mesh(rbox(1.04, 0.42, 0.07, 0.03), steel, bed, [0, 0.72, 0.1]);            // foot board
    for (const x of [-0.53, 0.53]) {                                           // side rails
      mesh(rbox(0.04, 0.22, 0.9, 0.02), grey, bed, [x, 0.86, -1.5]);
      mesh(rbox(0.04, 0.03, 0.88, 0.015), steel, bed, [x, 0.98, -1.5]);
      for (const z of [-1.85, -1.15]) {
        mesh(rbox(0.05, 0.08, 0.02, 0.005), dark, bed, [x, 0.86, z]);
      }
    }
    for (const x of [-0.4, 0.4]) {                                            // legs + wheels
      for (const z of [-1.95, -0.05]) {
        mesh(cyl(0.025, 0.025, 0.4), grey, bed, [x, 0.27, z]);
        mesh(new THREE.TorusGeometry(0.045, 0.02, 10, 20), dark, bed, [x, 0.06, z], [0, Math.PI / 2, 0]);
      }
    }
    // pillow
    mesh(rbox(0.6, 0.12, 0.34, 0.05, 4), mat("#eaf3fb", { roughness: 0.9 }), bed, [0, 0.79, -1.88]);
  }

  // --------------------------------------------------------------- patient
  addPatient() {
    const p = new THREE.Group();
    this.patient = p;
    this.scene.add(p);
    const skin = mat(SKIN.clone(), { roughness: 0.75 });
    this.skin = skin;
    this.skinMats.push(skin);
    const hairMat = mat("#2b1d16", { roughness: 0.95 });
    const white = mat("#f4f6f8", { roughness: 0.9 });

    // head (face up, crown towards the head board)
    const head = new THREE.Group();
    head.position.set(0, 0.95, -1.88);
    p.add(head);
    this.head = head;
    const R = 0.105;
    this.headMat = skin.clone();
    this.skinMats.push(this.headMat);
    this.headMesh = mesh(sphere(R), this.headMat, head);
    const feature = (dir, dist = R) => new THREE.Vector3(...dir).normalize().multiplyScalar(dist);
    const dark = mat("#2b1d16");
    for (const sx of [-1, 1]) {
      const eye = mesh(new THREE.CapsuleGeometry(0.004, 0.022, 4, 8), dark, head);
      eye.position.copy(feature([sx * 0.38, 1, -0.1], R * 0.99));
      eye.rotation.set(0, 0, Math.PI / 2);
      const brow = mesh(new THREE.CapsuleGeometry(0.005, 0.03, 4, 8), hairMat, head);
      brow.position.copy(feature([sx * 0.4, 1, -0.36], R * 1.0));
      brow.rotation.set(0, 0, Math.PI / 2);
      mesh(sphere(0.022), skin, head, [sx * R * 0.93, -0.005, 0.0], [0, 0, 0], [0.5, 1, 1]);   // ears
    }
    const nose = mesh(sphere(0.018), skin, head, [0, 0, 0], [0, 0, 0], [0.8, 1, 1.4]);
    nose.position.copy(feature([0, 1, 0.15], R * 1.0));
    // beard / moustache (cap towards the chin)
    const beard = mesh(sphere(1, 24, 16), hairMat, head, feature([0, 0.42, 1], R * 0.86).toArray(),
      [0, 0, 0], [0.07, 0.05, 0.045]);                                                   // chin beard
    const moustache = mesh(new THREE.CapsuleGeometry(0.01, 0.035, 4, 8), hairMat, head,
      feature([0, 1, 0.45], R * 1.02).toArray(), [0.4, 0, Math.PI / 2]);
    mesh(new THREE.CapsuleGeometry(0.005, 0.025, 4, 8), mat("#7b3f36"), head,
      feature([0, 0.9, 0.62], R * 1.02).toArray(), [0, 0, Math.PI / 2]);                    // mouth
    // hair (cap at the crown / back of the head)
    const hair = mesh(new THREE.SphereGeometry(R * 1.035, 32, 16, 0, Math.PI * 2, 0, 1.25), hairMat, head);
    this.hairParts = [beard, moustache, hair];
    hair.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), new THREE.Vector3(0, -0.2, -1).normalize());
    // head bandage
    mesh(new THREE.TorusGeometry(0.083, 0.014, 12, 40), white, head, [0, 0.0, -0.068], [0, 0, 0], [1, 1, 1.4]);
    // brain (shown when the head is X-rayed)
    this.brainMat = mat("#f1a7b8", { roughness: 0.5 });
    this.brain = mesh(bumpySphere(0.075, 0.06, 90), this.brainMat, head, [0, 0.01, -0.02], [0, 0, 0], [0.9, 0.85, 1.15]);
    this.brain.visible = false;

    // neck, torso
    limb([0, 0.9, -1.78], [0, 0.88, -1.7], 0.05, skin, p);
    this.torso = mesh(rbox(0.44, 0.2, 0.86, 0.08, 5), skin, p, [0, 0.86, -1.3]);
    // organ window: dark body cavity on the front of the torso
    mesh(rbox(0.36, 0.03, 0.76, 0.03, 3), mat("#4a1414", { roughness: 0.9 }), p, [0, 0.952, -1.3]);
    mesh(rbox(0.38, 0.01, 0.78, 0.035, 3), mat("#c98a6c"), p, [0, 0.948, -1.3]);
    // shoulders, arms, hands
    for (const sx of [-1, 1]) {
      mesh(sphere(0.07), skin, p, [sx * 0.24, 0.86, -1.64]);
      limb([sx * 0.27, 0.84, -1.62], [sx * 0.29, 0.81, -1.32], 0.048, skin, p);
      limb([sx * 0.29, 0.81, -1.32], [sx * 0.27, 0.8, -1.02], 0.042, skin, p);
      mesh(sphere(0.045), skin, p, [sx * 0.26, 0.8, -0.95], [0, 0, 0], [0.8, 0.5, 1.2]);
    }
    // bandage on the left forearm, plaster on the right shoulder
    mesh(cyl(0.05, 0.05, 0.16), white, p, [0.285, 0.805, -1.17], [Math.PI / 2, 0, 0.07]);
    mesh(rbox(0.06, 0.008, 0.04, 0.004), mat("#d9b48a"), p, [-0.23, 0.928, -1.66], [0, 0.4, 0]);
    // ECG electrodes
    for (const [x, y, z] of [[-0.24, 0.925, -1.65], [0.24, 0.925, -1.65], [-0.215, 0.94, -0.95]]) {
      mesh(cyl(0.018, 0.018, 0.006), white, p, [x, y, z]);       // RA, LA, LL electrodes
    }
    // pulse oximeter clip on the right hand (glows with the pulse)
    this.oxLed = mat("#ff3030", { emissive: "#ff0000", emissiveIntensity: 0.4 });
    mesh(rbox(0.04, 0.03, 0.05, 0.01), mat("#2f4c7a"), p, [-0.26, 0.83, -0.92]);
    mesh(sphere(0.008), this.oxLed, p, [-0.26, 0.848, -0.92]);

    // blanket over the legs (two leg ridges + soft folds)
    const g = new THREE.BoxGeometry(0.7, 0.16, 1.12, 36, 2, 48);
    const pos = g.attributes.position;
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
      if (y > 0) {
        const legs = Math.exp(-(((x - 0.1) / 0.09) ** 2)) + Math.exp(-(((x + 0.1) / 0.09) ** 2));
        const edge = 1 - Math.min(1, Math.abs(x) / 0.35) ** 4;
        pos.setY(i, y - 0.06 + 0.06 * legs * edge + 0.006 * Math.sin(z * 30 + x * 9));
      }
    }
    g.computeVertexNormals();
    this.blanket = mesh(g, mat("#cfe6f7", { roughness: 0.95 }), p, [0, 0.8, -0.48]);
    // turned-down sheet edge
    mesh(rbox(0.72, 0.03, 0.1, 0.015), mat("#eaf5fc"), p, [0, 0.86, -1.0]);
    // feet sticking out
    for (const sx of [-1, 1]) {
      mesh(new THREE.CapsuleGeometry(0.04, 0.09, 6, 12), skin, p, [sx * 0.1, 0.84, 0.1], [0.15, 0, 0]);
      for (let k = 0; k < 5; k++) {
        mesh(sphere(0.012), skin, p, [sx * (0.075 + k * 0.012), 0.92 - Math.abs(k - 1) * 0.004, 0.11]);
      }
    }
  }

  // ----------------------------------------------------------------- organs
  addOrgans() {
    const p = this.patient;
    const reg = (name, label, meshes, anchor) => {
      const o = { name, meshes, base: meshes.map((m) => m.material.color.clone()), level: 0 };
      meshes.forEach((m) => { m.userData.organ = name; this.pickables.push(m); });
      const badge = document.createElement("div");
      badge.className = "organ-badge";
      badge.textContent = label;
      o.badge = new CSS2DObject(badge);
      o.badge.position.set(...anchor);
      o.badgeEl = badge;
      p.add(o.badge);
      this.organs[name] = o;
      return o;
    };

    // lungs + trachea
    const lungMat = mat("#ec8f95", { roughness: 0.55 });
    const lungs = new THREE.Group();
    p.add(lungs);
    this.lungs = lungs;
    lungs.position.set(0, 0.985, -1.5);
    const lungMeshes = [];
    for (const sx of [-1, 1]) {
      const lobe = mesh(sphere(1, 32, 24), lungMat.clone(), lungs, [sx * 0.085, 0, -0.03], [0, 0, 0],
        [0.072, 0.035, 0.135]);
      const lower = mesh(sphere(1, 24, 16), lobe.material, lungs, [sx * 0.09, 0, 0.06], [0, 0, 0],
        [0.065, 0.032, 0.08]);
      lungMeshes.push(lobe, lower);
    }
    const trachea = tube([[0, 0.99, -1.73], [0, 0.995, -1.66], [-0.04, 0.995, -1.6]], 0.012,
      mat("#f2c2c2"), p, 20);
    const trachea2 = tube([[0, 0.995, -1.66], [0.04, 0.995, -1.6]], 0.01, trachea.material, p, 10);
    lungMeshes.push(trachea, trachea2);
    reg("LUNG", "Lungs", lungMeshes, [0, 1.07, -1.62]);

    // heart + great vessels
    const heart = new THREE.Group();
    heart.position.set(0.03, 1.015, -1.5);
    heart.rotation.set(0.3, 0.5, -0.4);
    p.add(heart);
    this.heart = heart;
    const red = mat("#c4282c", { roughness: 0.35 });
    const h1 = mesh(sphere(0.034), red, heart, [-0.016, 0.004, -0.01]);
    const h2 = mesh(sphere(0.032), red, heart, [0.018, 0.004, -0.012]);
    const h3 = mesh(new THREE.ConeGeometry(0.043, 0.07, 24), red, heart, [0, 0, 0.035], [Math.PI / 2, 0, 0]);
    const aorta = tube([[0.03, 1.03, -1.53], [0.02, 1.05, -1.6], [-0.02, 1.04, -1.63], [-0.03, 1.01, -1.58]],
      0.011, mat("#d33a2c", { roughness: 0.4 }), p, 30);
    const cava = tube([[0.0, 1.0, -1.72], [0.0, 1.02, -1.56], [-0.01, 1.0, -1.4]], 0.009,
      mat("#3b5fc4", { roughness: 0.4 }), p, 30);
    const pulm = tube([[0.04, 1.03, -1.52], [0.07, 1.035, -1.57], [0.1, 1.0, -1.58]], 0.008,
      cava.material, p, 20);
    reg("HEART", "Heart", [h1, h2, h3, aorta, cava, pulm], [0.05, 1.1, -1.5]);

    // liver (patient's right = -X), stomach
    const liver = mesh(sphere(1, 32, 20), mat("#8a2e2b", { roughness: 0.45 }), p, [-0.06, 0.985, -1.31],
      [0, 0.35, 0.08], [0.115, 0.03, 0.062]);
    const liver2 = mesh(sphere(1, 24, 16), liver.material, p, [0.04, 0.982, -1.33], [0, -0.2, 0],
      [0.06, 0.022, 0.04]);
    reg("LIVER", "Liver", [liver, liver2], [-0.08, 1.06, -1.3]);
    tube([[0.0, 0.99, -1.38], [0.06, 0.995, -1.35], [0.1, 0.99, -1.29], [0.07, 0.99, -1.23], [0.02, 0.985, -1.25]],
      0.026, mat("#e7a19a", { roughness: 0.5 }), p, 40);

    // kidneys (beans at the sides, behind the gut)
    const kMat = mat("#8b3a48", { roughness: 0.45 });
    const k1 = mesh(sphere(1, 24, 16), kMat, p, [-0.15, 0.985, -1.24], [0, 0.25, 0], [0.03, 0.03, 0.058]);
    const k2 = mesh(sphere(1, 24, 16), kMat, p, [0.155, 0.985, -1.24], [0, -0.25, 0], [0.03, 0.03, 0.058]);
    // ureters running down from each kidney
    tube([[-0.14, 0.98, -1.19], [-0.1, 0.975, -1.05], [-0.04, 0.972, -0.94]], 0.004, kMat, p, 20);
    tube([[0.145, 0.98, -1.19], [0.1, 0.975, -1.05], [0.04, 0.972, -0.94]], 0.004, kMat, p, 20);
    reg("KIDNEY", "Kidneys", [k1, k2], [0.0, 1.05, -1.2]);

    // intestines: large intestine frame + coiled small intestine
    tube([[-0.11, 0.985, -0.97], [-0.125, 0.988, -1.07], [-0.115, 0.99, -1.19], [-0.03, 0.995, -1.21],
          [0.05, 0.995, -1.2], [0.12, 0.99, -1.17], [0.125, 0.988, -1.05], [0.1, 0.985, -0.97],
          [0.03, 0.98, -0.95]], 0.021, mat("#d98579", { roughness: 0.55 }), p, 80);
    const pts = [];
    for (let row = 0; row < 6; row++) {
      const z = -1.16 + row * 0.035;
      const xs = row % 2 ? [0.08, -0.08] : [-0.08, 0.08];
      for (let k = 0; k <= 6; k++) {
        const t = k / 6;
        const x = xs[0] + (xs[1] - xs[0]) * t;
        pts.push([x, 0.998 + 0.004 * Math.sin(k * 2.1 + row), z + 0.008 * Math.sin(k * 1.7 + row * 2)]);
      }
    }
    tube(pts, 0.0135, mat("#f2aaa1", { roughness: 0.5 }), p, 400);

    // brain: inside the head (clicking the head selects it)
    this.headMesh.userData.organ = "BRAIN";
    this.brain.userData.organ = "BRAIN";
    this.pickables.push(this.headMesh, this.brain);
    const b = { name: "BRAIN", meshes: [this.brain], base: [this.brain.material.color.clone()], level: 0 };
    const badge = document.createElement("div");
    badge.className = "organ-badge";
    badge.textContent = "Brain";
    b.badge = new CSS2DObject(badge);
    b.badge.position.set(0, 1.13, -1.9);
    b.badgeEl = badge;
    p.add(b.badge);
    this.organs.BRAIN = b;
  }

  // --------------------------------------------------------------- monitor
  addMonitor(canvas) {
    const g = new THREE.Group();
    g.position.set(-0.95, 0, -2.45);
    g.rotation.y = 0.55;
    this.scene.add(g);
    this.monitorGroup = g;
    const grey = mat("#c9d1d9", { metalness: 0.3, roughness: 0.4 });
    const dark = mat("#2d3138", { roughness: 0.6 });
    mesh(cyl(0.025, 0.025, 1.25), grey, g, [0, 0.66, 0]);
    for (let k = 0; k < 5; k++) {
      const a = (k / 5) * Math.PI * 2;
      mesh(rbox(0.32, 0.03, 0.05, 0.012), grey, g, [Math.cos(a) * 0.15, 0.06, Math.sin(a) * 0.15], [0, -a, 0]);
      mesh(sphere(0.03), dark, g, [Math.cos(a) * 0.3, 0.03, Math.sin(a) * 0.3]);
    }
    mesh(rbox(0.7, 0.48, 0.09, 0.03, 4), mat("#e6eaee", { roughness: 0.4 }), g, [0, 1.42, 0]);   // case
    mesh(rbox(0.66, 0.43, 0.01, 0.01), dark, g, [0, 1.43, 0.043]);
    this.monitorTex = new THREE.CanvasTexture(canvas);
    this.monitorTex.colorSpace = THREE.SRGBColorSpace;
    this.monitorTex.anisotropy = 8;
    this.monitorScreen = mesh(new THREE.PlaneGeometry(0.64, 0.4),
      new THREE.MeshBasicMaterial({ map: this.monitorTex, toneMapped: false }), g, [0, 1.43, 0.0495], [0, 0, 0], null, false);
    this.monitorScreen.userData.monitor = true;
    this.pickables.push(this.monitorScreen);
    // alarm lamp on top (driven by the 8085 alarm level)
    this.lampMat = mat("#555", { emissive: "#000000", transparent: true, opacity: 0.9 });
    mesh(new THREE.SphereGeometry(0.035, 20, 12, 0, Math.PI * 2, 0, Math.PI / 2), this.lampMat, g, [0.26, 1.66, 0]);
    // ECG lead wires from the chest electrodes to the monitor
    // (routed round the organ window: LA over the neck, RA and LL along the right side)
    const wire = (pts, color) => tube(pts, 0.004, mat(color), this.scene, 60);
    const toMon = [[-0.55, 1.12, -2.0], [-0.72, 1.05, -2.28], [-0.84, 1.25, -2.35]];
    wire([[-0.24, 0.93, -1.65], [-0.33, 0.97, -1.72], ...toMon], "#f4f4f4");
    wire([[0.24, 0.93, -1.65], [0.31, 0.96, -1.8], [0.22, 1.0, -2.02], [-0.1, 1.04, -2.06],
          [-0.4, 1.1, -2.05], ...toMon.slice(1)], "#e53935");
    wire([[-0.215, 0.945, -0.95], [-0.33, 0.9, -1.0], [-0.36, 0.95, -1.5], [-0.4, 1.02, -1.85], ...toMon], "#43a047");
    tube([[-0.26, 0.84, -0.92], [-0.45, 0.9, -1.2], [-0.62, 1.0, -1.9], [-0.86, 1.2, -2.32]], 0.004,
      mat("#3a6ea8"), this.scene, 40);
  }

  // ------------------------------------------------------------ ventilator
  addVentilator() {
    const g = new THREE.Group();
    g.position.set(-1.05, 0, -1.25);
    g.rotation.y = 0.45;
    this.scene.add(g);
    const body = mat("#eef2f5", { roughness: 0.4 });
    const blue = mat("#3b78b8", { roughness: 0.5 });
    const dark = mat("#2d3138");
    mesh(rbox(0.5, 0.06, 0.45, 0.02), mat("#a7b1bb"), g, [0, 0.14, 0]);
    for (const [x, z] of [[-0.2, -0.18], [0.2, -0.18], [-0.2, 0.18], [0.2, 0.18]]) {
      mesh(sphere(0.035), dark, g, [x, 0.04, z]);
      mesh(cyl(0.015, 0.015, 0.1), mat("#a7b1bb"), g, [x, 0.09, z]);
    }
    mesh(cyl(0.02, 0.02, 0.5), mat("#a7b1bb"), g, [0, 0.42, 0]);
    mesh(rbox(0.48, 0.42, 0.4, 0.04, 4), body, g, [0, 0.88, 0]);
    mesh(rbox(0.48, 0.06, 0.4, 0.02), blue, g, [0, 0.66, 0]);
    // screen
    this.ventCanvas = document.createElement("canvas");
    this.ventCanvas.width = 256;
    this.ventCanvas.height = 160;
    this.ventTex = new THREE.CanvasTexture(this.ventCanvas);
    this.ventTex.colorSpace = THREE.SRGBColorSpace;
    mesh(rbox(0.36, 0.25, 0.02, 0.01), dark, g, [0, 0.93, 0.2]);
    mesh(new THREE.PlaneGeometry(0.33, 0.21), new THREE.MeshBasicMaterial({ map: this.ventTex, toneMapped: false }),
      g, [0, 0.93, 0.212], [0, 0, 0], null, false);
    // bellows in a clear dome on top
    const prof = [];
    for (let i = 0; i <= 12; i++) prof.push(new THREE.Vector2(i % 2 ? 0.07 : 0.085, i * 0.014));
    this.bellows = mesh(new THREE.LatheGeometry(prof, 32), mat("#5f9bd6", { roughness: 0.6 }), g, [0.08, 1.1, -0.05]);
    mesh(cyl(0.1, 0.1, 0.24, 32), new THREE.MeshPhysicalMaterial({ color: "#dff3ff", transparent: true,
      opacity: 0.25, roughness: 0.05 }), g, [0.08, 1.21, -0.05], [0, 0, 0], null, false);
    mesh(rbox(0.07, 0.07, 0.07, 0.015), blue, g, [-0.15, 1.13, -0.05]);
    // breathing circuit to the patient's mouth
    const tubeMat = new THREE.MeshPhysicalMaterial({ color: "#bfe0f5", transparent: true, opacity: 0.75, roughness: 0.3 });
    tube([[-0.82, 1.12, -1.32], [-0.6, 1.3, -1.6], [-0.3, 1.2, -1.85], [-0.08, 1.06, -1.82], [0, 1.03, -1.81]],
      0.022, tubeMat, this.scene, 60);
    tube([[-0.84, 1.08, -1.24], [-0.62, 1.22, -1.5], [-0.32, 1.14, -1.76], [-0.06, 1.04, -1.79]],
      0.02, tubeMat, this.scene, 60);
    mesh(cyl(0.012, 0.012, 0.05), mat("#f0f0f0"), this.scene, [0, 1.04, -1.82], [0.6, 0, 0]);   // airway at the mouth
    this.ventGroup = g;
  }

  // -------------------------------------------------------------- IV stands
  addIVStands() {
    const steel = mat("#cfd6dd", { metalness: 0.5, roughness: 0.3 });
    const dark = mat("#2d3138");
    const bagMat = new THREE.MeshPhysicalMaterial({ color: "#e8f6ff", transparent: true, opacity: 0.55, roughness: 0.1 });
    const fluid = mat("#cfe9ff", { transparent: true, opacity: 0.8 });
    const stand = (x, z, target) => {
      const g = new THREE.Group();
      g.position.set(x, 0, z);
      this.scene.add(g);
      mesh(cyl(0.015, 0.015, 1.9), steel, g, [0, 0.98, 0]);
      for (let k = 0; k < 5; k++) {
        const a = (k / 5) * Math.PI * 2;
        mesh(rbox(0.26, 0.025, 0.04, 0.01), steel, g, [Math.cos(a) * 0.12, 0.05, Math.sin(a) * 0.12], [0, -a, 0]);
        mesh(sphere(0.025), dark, g, [Math.cos(a) * 0.24, 0.025, Math.sin(a) * 0.24]);
      }
      mesh(new THREE.TorusGeometry(0.05, 0.006, 8, 20, Math.PI), steel, g, [0, 1.93, 0]);
      mesh(rbox(0.13, 0.2, 0.04, 0.02), bagMat, g, [0, 1.75, 0]);
      mesh(rbox(0.11, 0.12, 0.03, 0.015), fluid, g, [0, 1.71, 0]);
      mesh(cyl(0.012, 0.012, 0.06), bagMat, g, [0, 1.6, 0]);
      tube([[x, 1.57, z], [x - 0.05, 1.2, z + 0.2], [target[0] + 0.1, 1.0, target[2] - 0.2], target], 0.004,
        mat("#e8f4ff", { transparent: true, opacity: 0.8 }), this.scene, 40);
    };
    stand(0.78, -2.3, [0.29, 0.85, -1.12]);
    stand(1.02, -1.7, [0.28, 0.84, -1.2]);
  }

  // ------------------------------------------------------------- furniture
  addFurniture() {
    const s = this.scene;
    const white = mat("#f3f5f7", { roughness: 0.5 });
    // bedside table with tissue box and water jug
    const t = new THREE.Group();
    t.position.set(1.6, 0, -2.55);
    s.add(t);
    mesh(rbox(0.5, 0.72, 0.45, 0.03), white, t, [0, 0.36, 0]);
    mesh(rbox(0.44, 0.005, 0.01, 0.002), mat("#b8c2cc"), t, [0, 0.5, 0.226]);
    mesh(rbox(0.1, 0.02, 0.02, 0.005), mat("#9aa5b1"), t, [0, 0.58, 0.235]);
    mesh(rbox(0.16, 0.09, 0.11, 0.01), mat("#f2c46b"), t, [-0.1, 0.77, 0]);
    mesh(rbox(0.05, 0.03, 0.04, 0.01), white, t, [-0.1, 0.83, 0]);
    mesh(cyl(0.045, 0.05, 0.16), new THREE.MeshPhysicalMaterial({ color: "#dff1ff", transparent: true, opacity: 0.5,
      roughness: 0.05 }), t, [0.12, 0.8, 0]);
    // curtain on a ceiling rail
    const rail = mat("#c9d1d9", { metalness: 0.5 });
    mesh(cyl(0.012, 0.012, 3.2), rail, s, [2.45, 2.35, -1.2], [Math.PI / 2, 0, 0]);
    const cg = new THREE.PlaneGeometry(2.0, 2.1, 80, 4);
    const cp = cg.attributes.position;
    for (let i = 0; i < cp.count; i++) cp.setZ(i, 0.05 * Math.sin(cp.getX(i) * 22));
    cg.computeVertexNormals();
    const curtain = mesh(cg, mat("#1f9a96", { side: THREE.DoubleSide, roughness: 0.85 }), s,
      [2.45, 1.27, -1.9], [0, Math.PI / 2, 0]);
    curtain.castShadow = true;
    for (let k = 0; k < 14; k++) mesh(new THREE.TorusGeometry(0.02, 0.004, 6, 12), rail, s, [2.45, 2.34, -2.85 + k * 0.14]);
    // plant
    const pl = new THREE.Group();
    pl.position.set(-2.45, 0, 1.7);
    s.add(pl);
    for (const [x, z] of [[-0.12, -0.12], [0.12, -0.12], [-0.12, 0.12], [0.12, 0.12]]) {
      mesh(cyl(0.01, 0.01, 0.35), mat("#c9d1d9"), pl, [x, 0.175, z]);
    }
    mesh(rbox(0.32, 0.02, 0.32, 0.008), mat("#c9d1d9"), pl, [0, 0.35, 0]);
    mesh(cyl(0.16, 0.12, 0.26), mat("#e0892f"), pl, [0, 0.49, 0]);
    mesh(cyl(0.15, 0.15, 0.02), mat("#5b3b25"), pl, [0, 0.61, 0]);
    const leaf = mat("#3fa34d", { side: THREE.DoubleSide });
    for (let k = 0; k < 11; k++) {
      const a = (k / 11) * Math.PI * 2;
      const l = mesh(sphere(1, 16, 8), leaf, pl, [Math.cos(a) * 0.1, 0.85 + (k % 3) * 0.06, Math.sin(a) * 0.1],
        [0, -a, 0.9 + (k % 2) * 0.3], [0.05, 0.25, 0.015]);
      l.rotation.order = "YXZ";
    }
  }

  // ================================================================ update
  /** Called once per frame with the latest CPU outputs. */
  update(dt, st) {
    this.time += dt;
    const v = st.vitals, levels = st.levels;

    // heart: pulse on every R wave reported by the monitor, grey in asystole
    if (st.beat) this.beatPulse = 1;
    this.beatPulse = Math.max(0, this.beatPulse - dt * 6);
    const s = 1 + 0.16 * Math.sin(Math.min(1, this.beatPulse) * Math.PI);
    this.heart.scale.setScalar(s);
    this.oxLed.emissiveIntensity = 0.3 + 2.5 * this.beatPulse * (v.SPO2 > 0 ? 1 : 0);

    // lungs and chest follow the breathing wave
    const b = st.breath;
    const inflate = levels.LUNG >= 3 ? 0.35 : 1;
    this.lungs.scale.set(1 + 0.08 * b * inflate, 1 + 0.25 * b * inflate, 1 + 0.06 * b * inflate);
    this.torso.scale.y = 1 + 0.05 * b;
    this.bellows.scale.y = st.vent ? 1 - 0.55 * b : 1;

    // organ colours: healthy -> dull -> dark; pulsing red glow when severe
    for (const [name, o] of Object.entries(this.organs)) {
      const lvl = levels[name] | 0;
      const glow = lvl >= 2 ? (lvl === 3 ? 0.16 : 0.08) * (1 + Math.sin(this.time * (lvl === 3 ? 7 : 3.5))) : 0;
      o.meshes.forEach((m, i) => {
        m.material.color.copy(o.base[i]).lerp(SICK, [0, 0.35, 0.62, 0.86][lvl]);
        m.material.emissive.setRGB(glow, 0, 0);
        if (this.hovered === name) m.material.emissive.setRGB(0.18 + glow, 0.14, 0.04);
      });
      o.badgeEl.textContent = `${name === "LUNG" ? "Lungs" : name === "KIDNEY" ? "Kidneys" : name[0] + name.slice(1).toLowerCase()}: ${["Normal", "Mild", "Severe", "FAILURE"][lvl]}`;
      o.badgeEl.className = `organ-badge lvl${lvl}${st.showLabels || lvl > 0 || this.hovered === name ? "" : " hidden"}`;
    }

    // X-ray head shows the brain when asked, when hovered or when it is failing
    const xray = st.xray || levels.BRAIN > 0 || this.hovered === "BRAIN";
    if (this.headMat.transparent !== xray) {
      this.brain.visible = xray;
      this.headMat.transparent = xray;
      this.headMat.opacity = xray ? 0.3 : 1;
      this.headMat.depthWrite = !xray;
      this.headMat.needsUpdate = true;          // shader must be rebuilt for transparency
      this.hairParts.forEach((m) => { m.visible = !xray; });
    }

    // skin: blue when SpO2 is low (from the 8086), yellow in liver failure
    const tint = SKIN.clone();
    if (levels.LIVER >= 2) tint.lerp(JAUNDICE, levels.LIVER === 3 ? 0.6 : 0.35);
    if (v.SPO2 > 0 && v.SPO2 < 90) tint.lerp(CYANOSIS, Math.min(0.75, (90 - v.SPO2) / 30));
    if (v.RHYTHM === 4) tint.lerp(new THREE.Color("#a7a9b4"), 0.55);
    this.skinMats.forEach((m) => m.color.lerp(tint, Math.min(1, dt * 2)));

    // alarm lamp + red room light (8085 alarm level)
    const lvl = st.alarm.level;
    const on = lvl === 2 ? Math.sin(this.time * 12) > 0 : lvl === 1;
    this.lampMat.color.set(lvl === 2 ? "#ff2a2a" : lvl === 1 ? "#ffc23a" : "#3ad46a");
    this.lampMat.emissive.set(on || lvl === 0 ? this.lampMat.color : "#000000");
    this.lampMat.emissiveIntensity = lvl === 0 ? 0.5 : 2.2;
    this.alarmLight.color.set(lvl === 2 ? "#ff2020" : "#ffb020");
    this.alarmLight.intensity = lvl > 0 && on ? (lvl === 2 ? 6 : 2) : 0;

    this.monitorTex.needsUpdate = true;
    this.drawVentScreen(st);
  }

  drawVentScreen(st) {
    const g = this.ventCanvas.getContext("2d"), w = 256, h = 160;
    g.fillStyle = "#06121c";
    g.fillRect(0, 0, w, h);
    g.font = "bold 20px Consolas, monospace";
    g.fillStyle = st.vent ? "#39e7ff" : "#777";
    g.fillText(st.vent ? "VENT  ON" : "STANDBY", 10, 26);
    g.font = "16px Consolas, monospace";
    g.fillStyle = "#cfe3ee";
    g.fillText(st.vent ? "VC-AC   RR 14" : "RR  --", 10, 52);
    g.fillText(st.vent ? "Vt 450  FiO2 40%" : "Vt  --", 10, 74);
    g.fillText(st.vent ? "PEEP 5  cmH2O" : "", 10, 96);
    g.strokeStyle = "#39e7ff";
    g.lineWidth = 2;
    g.beginPath();
    for (let x = 0; x < w - 20; x++) {
      const y = 145 - (st.vent ? st.breath * 30 * Math.max(0, Math.sin((x / 40) + this.time * 2.0)) : 0);
      if (x === 0) g.moveTo(10 + x, y); else g.lineTo(10 + x, y);
    }
    g.stroke();
    this.ventTex.needsUpdate = true;
  }
}
