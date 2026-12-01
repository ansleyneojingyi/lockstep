// three.js pose replay of an incident: real.f32 (solid bone arm) + ghost.f32 (translucent ice arm).
// Geometry comes from generated/model/scene.json + GLB meshes exported from the MuJoCo plant.
// Poses are applied per body exactly as recorded (CONTRACTS §9) — nothing is simulated here.
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/examples/jsm/libs/meshopt_decoder.module.js";
import { MODEL } from "../data";

export type Mode = "overlay" | "split";

/** Hero / "product shot" options: transparent canvas, a shadow-only floor, a tighter frame, no zoom (page scroll stays free). */
export interface ViewerOpts { transparent?: boolean; frameScale?: number; interactive?: boolean; azimuth?: number }

interface GeomSpec { type: string; pos: number[]; quat: number[]; size: number[]; rgba: number[]; mesh?: string }
interface BodySpec { dynamic: boolean; free: boolean; mocap: boolean; geoms: GeomSpec[] }
interface SceneSpec { bodies: Record<string, BodySpec> }

const C = {
  bone: new THREE.Color("#d9dcd6"),
  servo: new THREE.Color("#24272b"),
  ice: new THREE.Color("#a6e3f7"),
  cube: new THREE.Color("#ff7096"),
  target: new THREE.Color("#e8eff1"),
  floor: new THREE.Color("#15171a"),
  table: new THREE.Color("#23262b"),
  bg: new THREE.Color("#121417"),
  amber: new THREE.Color("#ffb224"),
};

const q = (w: number, x: number, y: number, z: number) => new THREE.Quaternion(x, y, z, w);

function primitive(g: GeomSpec): THREE.BufferGeometry | null {
  const [a, b, c] = g.size;
  switch (g.type) {
    case "box": return new THREE.BoxGeometry(2 * a, 2 * b, 2 * c);
    case "sphere": return new THREE.SphereGeometry(a, 24, 16);
    case "ellipsoid": { const s = new THREE.SphereGeometry(1, 24, 16); s.scale(a, b, c); return s; }
    case "capsule": { const s = new THREE.CapsuleGeometry(a, 2 * b, 8, 16); s.rotateX(Math.PI / 2); return s; }
    case "cylinder": { const s = new THREE.CylinderGeometry(a, a, 2 * b, 32); s.rotateX(Math.PI / 2); return s; }
    case "plane": return new THREE.PlaneGeometry(a > 0 ? 2 * a : 6, b > 0 ? 2 * b : 6);
    default: return null;
  }
}

export class ReplayViewer {
  readonly renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera: THREE.PerspectiveCamera;
  private controls: OrbitControls;
  private realBodies: (THREE.Object3D | null)[] = [];
  private ghostBodies: (THREE.Object3D | null)[] = [];
  private ghostRoot = new THREE.Group();
  private realRoot = new THREE.Group();
  private ghostMats: THREE.MeshStandardMaterial[] = [];
  private armMats: THREE.MeshStandardMaterial[] = [];
  private held = false;
  private fadeRaf = 0;
  private ghostAlpha = 1;
  private wasForked = false;
  reducedMotion = false;
  private cubeIndex = -1;
  private targetIndex = -1;
  private homeCam: { pos: THREE.Vector3; target: THREE.Vector3 } | null = null;
  private camRaf = 0;
  endFramed = false;
  private trailReal: THREE.Line;
  private trailGhost: THREE.Line;
  private helpHalo: THREE.Mesh;
  private forkDot: THREE.Mesh;
  private real!: Float32Array;
  private ghost: Float32Array | null = null;
  private nB = 0;
  nFrames = 0;
  forkFrame: number | null = null;
  helpWindow: [number, number] | null = null;
  private eeIndex = -1;
  mode: Mode = "overlay";
  frame = 0;
  private raf = 0;
  private resizeObs: ResizeObserver;

  constructor(private host: HTMLElement, private opts: ViewerOpts = {}) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: false, alpha: !!opts.transparent });
    const small = Math.min(window.innerWidth, window.innerHeight) < 700;
    this.renderer.setPixelRatio(Math.min(small ? 1.5 : 2, window.devicePixelRatio));
    if (opts.transparent) this.renderer.setClearColor(0x000000, 0);
    else this.renderer.setClearColor(C.bg);
    this.renderer.shadowMap.enabled = true;
    host.appendChild(this.renderer.domElement);
    this.renderer.domElement.setAttribute("aria-label", "3D replay of recorded simulation poses");
    this.renderer.domElement.setAttribute("role", "img");
    this.camera = new THREE.PerspectiveCamera(40, 16 / 9, 0.01, 20);
    this.camera.up.set(0, 0, 1); // MuJoCo is z-up
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    if (opts.transparent) { this.controls.enableZoom = false; this.controls.enablePan = false; }
    if (opts.interactive === false) this.controls.enabled = false;
    this.controls.addEventListener("change", () => this.draw());
    this.scene.add(new THREE.HemisphereLight(0xe8f4f8, 0x1f3d4b, 2.2));
    this.scene.add(new THREE.AmbientLight(0xffffff, 0.6));
    const fill = new THREE.DirectionalLight(0xcfe8f2, 1.2);
    fill.position.set(-1.0, 0.8, 0.9);
    this.scene.add(fill);
    const key = new THREE.DirectionalLight(0xffffff, 2.8);
    key.position.set(0.6, -0.8, 1.6);
    key.castShadow = true;
    key.shadow.mapSize.set(small ? 1024 : 2048, small ? 1024 : 2048);
    Object.assign(key.shadow.camera, { left: -0.8, right: 0.8, top: 0.8, bottom: -0.8 });
    this.scene.add(key);
    this.scene.add(this.realRoot, this.ghostRoot);
    const lineMat = (c: THREE.Color, dashed: boolean) => dashed
      ? new THREE.LineDashedMaterial({ color: c, dashSize: 0.008, gapSize: 0.006, transparent: true, opacity: 0.95 })
      : new THREE.LineBasicMaterial({ color: c, transparent: true, opacity: 0.9 });
    this.trailReal = new THREE.Line(new THREE.BufferGeometry(), lineMat(C.bone, false));
    this.trailGhost = new THREE.Line(new THREE.BufferGeometry(), lineMat(C.ice, true));
    this.realRoot.add(this.trailReal);
    this.ghostRoot.add(this.trailGhost);
    this.helpHalo = new THREE.Mesh(new THREE.SphereGeometry(0.03, 24, 16),
      new THREE.MeshBasicMaterial({ color: C.amber, transparent: true, opacity: 0.4, depthWrite: false }));
    this.forkDot = new THREE.Mesh(new THREE.SphereGeometry(0.011, 16, 12), new THREE.MeshBasicMaterial({ color: C.ice }));
    this.scene.add(this.helpHalo, this.forkDot);
    this.resizeObs = new ResizeObserver(() => this.resize());
    this.resizeObs.observe(host);
  }

  /** Frames in the recorded episode; frames after it hold the real arm's last pose (as render/incident_io.py does). */
  realFrames = 0;

  /**
   * Poses are frames from tick `frame0`. The ghost file starts at `ghostStartFrame` and may run past the end of
   * the real recording: the shared axis is max(real, ghostStart + ghost) frames, so the ghost's own outcome is
   * never cut off. Before the fork the ghost IS the real arm.
   */
  async load(bodyNames: string[], real: Float32Array, ghost: Float32Array | null, ghostStartFrame: number | null,
             helpWindow: [number, number] | null): Promise<void> {
    const spec: SceneSpec = await fetch(`${MODEL}scene.json`).then((r) => {
      if (!r.ok) throw new Error("model/scene.json missing — run npm run prepare-data");
      return r.json();
    });
    this.nB = bodyNames.length;
    const per = this.nB * 7;
    if (real.length % per) throw new Error(`real.f32 length ${real.length} is not a multiple of ${per}`);
    const nReal = real.length / per;
    this.realFrames = nReal;
    const gF = ghost ? ghost.length / per : 0;
    if (ghost && ghost.length % per) throw new Error(`ghost.f32 length ${ghost.length} is not a multiple of ${per}`);
    const start = Math.max(0, ghostStartFrame ?? 0);
    this.nFrames = Math.max(nReal, ghost ? start + gF : 0);
    this.forkFrame = ghost ? start : null;
    this.helpWindow = helpWindow;
    // real arm: hold the last recorded pose after the episode ends
    const r = new Float32Array(this.nFrames * per);
    r.set(real, 0);
    for (let f = nReal; f < this.nFrames; f++) r.set(real.subarray((nReal - 1) * per, nReal * per), f * per);
    this.real = r;
    if (ghost) {
      const g = new Float32Array(this.nFrames * per);
      g.set(r.subarray(0, Math.min(start, this.nFrames) * per), 0);
      for (let f = start; f < this.nFrames; f++) {
        const src = Math.min(f - start, gF - 1);
        g.set(ghost.subarray(src * per, (src + 1) * per), f * per);
      }
      this.ghost = g;
    }
    if (typeof (MeshoptDecoder as any).useWorkers === "function" && typeof Worker !== "undefined") (MeshoptDecoder as any).useWorkers(2); // decode off the main thread
    const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder); // meshes are EXT_meshopt_compression (scripts/compress-meshes.mjs)
    const meshCache = new Map<string, Promise<THREE.BufferGeometry>>();
    const meshGeom = (url: string) => {
      if (!meshCache.has(url)) {
        meshCache.set(url, loader.loadAsync(`${MODEL}${url}`).then((gltf) => {
          let mesh: THREE.Mesh | null = null;
          gltf.scene.updateMatrixWorld(true);
          gltf.scene.traverse((o) => { if ((o as THREE.Mesh).isMesh && !mesh) mesh = o as THREE.Mesh; });
          if (!mesh) throw new Error(`no mesh in ${url}`);
          // quantized meshes carry their dequantization as a node transform: bake it into the geometry
          const g = (mesh as THREE.Mesh).geometry.clone().applyMatrix4((mesh as THREE.Mesh).matrixWorld).toNonIndexed();
          g.deleteAttribute("normal");
          g.computeVertexNormals();
          return g;
        }));
      }
      return meshCache.get(url)!;
    };
    const ghostMat = () => {
      const m = new THREE.MeshStandardMaterial({ color: C.ice, emissive: C.ice, emissiveIntensity: 0.25,
        transparent: true, opacity: 0.38, depthWrite: false, roughness: 0.4 });
      this.ghostMats.push(m);
      return m;
    };
    const build = async (name: string, b: BodySpec, ghostCopy: boolean): Promise<THREE.Group> => {
      const grp = new THREE.Group();
      grp.name = name;
      for (const g of b.geoms) {
        const geo = g.type === "mesh" && g.mesh ? await meshGeom(g.mesh) : primitive(g);
        if (!geo) continue;
        let mat: THREE.Material;
        const dark = (g.rgba[0] + g.rgba[1] + g.rgba[2]) / 3 < 0.25;
        if (ghostCopy && b.free) {
          mat = new THREE.MeshStandardMaterial({ color: C.cube, transparent: true, opacity: 0.45, depthWrite: false });
          this.ghostMats.push(mat as THREE.MeshStandardMaterial);
        } else if (ghostCopy) mat = ghostMat();
        else if (b.free) mat = new THREE.MeshStandardMaterial({ color: C.cube, roughness: 0.5 });
        else if (b.mocap) mat = new THREE.MeshStandardMaterial({ color: C.target, transparent: true, opacity: 0.45 });
        else if (!b.dynamic && name === "world") {
          mat = this.opts.transparent && g.type === "plane"
            ? new THREE.ShadowMaterial({ opacity: 0.45 })
            : new THREE.MeshStandardMaterial({ color: g.type === "plane" ? C.floor : this.opts.transparent ? new THREE.Color("#1b1e23") : C.table, roughness: this.opts.transparent ? 0.6 : 0.9, metalness: this.opts.transparent ? 0.2 : 0 });
        } else {
          const m = new THREE.MeshStandardMaterial({ color: dark ? C.servo : C.bone, roughness: 0.55, metalness: 0.05, emissive: C.amber, emissiveIntensity: 0 });
          this.armMats.push(m);
          mat = m;
        }
        const mesh = new THREE.Mesh(geo, mat);
        mesh.position.set(g.pos[0], g.pos[1], g.pos[2]);
        mesh.quaternion.copy(q(g.quat[0], g.quat[1], g.quat[2], g.quat[3]));
        mesh.castShadow = !ghostCopy && name !== "world";
        mesh.receiveShadow = !ghostCopy;
        grp.add(mesh);
      }
      return grp;
    };
    if (spec.bodies.world) this.scene.add(await build("world", spec.bodies.world, false));
    this.realBodies = [];
    this.ghostBodies = [];
    for (const name of bodyNames) {
      const b = spec.bodies[name];
      if (!b) { this.realBodies.push(null); this.ghostBodies.push(null); continue; }
      const r = await build(name, b, false);
      this.realRoot.add(r);
      this.realBodies.push(r);
      if (this.ghost && b.dynamic && !b.mocap) {
        const g = await build(name, b, true);
        this.ghostRoot.add(g);
        this.ghostBodies.push(g);
      } else this.ghostBodies.push(null);
    }
    this.cubeIndex = bodyNames.indexOf("cube");
    this.targetIndex = bodyNames.indexOf("target");
    this.eeIndex = bodyNames.indexOf("gripper");
    if (this.eeIndex < 0) this.eeIndex = bodyNames.length - 1;
    // faint ring around the target disc so the goal reads at small sizes (pose from the recording, frame 0)
    const ti = bodyNames.indexOf("target");
    const tgeom = spec.bodies.target?.geoms?.[0];
    if (ti >= 0 && tgeom) {
      const rad = tgeom.size[0];
      const ring = new THREE.Mesh(new THREE.RingGeometry(rad * 1.25, rad * 1.25 + 0.003, 64),
        new THREE.MeshBasicMaterial({ color: C.target, transparent: true, opacity: 0.55, depthWrite: false, side: THREE.DoubleSide }));
      const { p } = this.pose(this.real, 0, ti);
      ring.position.set(p[0], p[1], p[2] + 0.002);
      this.scene.add(ring);
    }
    this.frameCamera();
    this.setFrame(0);
  }

  private pose(arr: Float32Array, f: number, b: number) {
    const o = (f * this.nB + b) * 7;
    return { p: [arr[o], arr[o + 1], arr[o + 2]], qq: q(arr[o + 3], arr[o + 4], arr[o + 5], arr[o + 6]) };
  }

  private frameCamera() {
    const box = new THREE.Box3();
    const v = new THREE.Vector3();
    for (let f = 0; f < this.nFrames; f += Math.max(1, Math.floor(this.nFrames / 30))) {
      for (let b = 0; b < this.nB; b++) {
        const { p } = this.pose(this.real, f, b);
        box.expandByPoint(v.set(p[0], p[1], p[2]));
      }
    }
    const c = box.getCenter(new THREE.Vector3());
    const r = Math.max(0.25, box.getSize(new THREE.Vector3()).length()) * (this.opts.frameScale ?? 1);
    this.controls.target.copy(c);
    const az = this.opts.azimuth ?? 0, cx = -1.0, cy = -1.05;
    this.camera.position.set(c.x + r * (cx * Math.cos(az) - cy * Math.sin(az)), c.y + r * (cx * Math.sin(az) + cy * Math.cos(az)), c.z + r * 0.62);
    this.controls.update();
    this.homeCam = { pos: this.camera.position.clone(), target: this.controls.target.clone() };
  }

  private easeCamera(pos: THREE.Vector3, target: THREE.Vector3, ms = 600) {
    cancelAnimationFrame(this.camRaf);
    if (this.reducedMotion) {
      this.camera.position.copy(pos); this.controls.target.copy(target); this.draw(); return;
    }
    const p0 = this.camera.position.clone(), t0 = this.controls.target.clone(), start = performance.now();
    const step = () => {
      const k = Math.min(1, (performance.now() - start) / ms);
      const e = 1 - Math.pow(1 - k, 3);
      this.camera.position.lerpVectors(p0, pos, e);
      this.controls.target.lerpVectors(t0, target, e);
      this.draw();
      if (k < 1) this.camRaf = requestAnimationFrame(step);
    };
    this.camRaf = requestAnimationFrame(step);
  }

  /** At the end of the replay, ease the camera so both cubes (what happened, and the ghost's) and the target are in view. */
  frameEnd() {
    if (this.endFramed || this.cubeIndex < 0) return;
    this.endFramed = true;
    const F = this.nFrames - 1;
    const pts: THREE.Vector3[] = [];
    const add = (arr: Float32Array | null, b: number) => { if (arr && b >= 0) { const { p } = this.pose(arr, F, b); pts.push(new THREE.Vector3(p[0], p[1], p[2])); } };
    add(this.real, this.cubeIndex); add(this.ghost, this.cubeIndex); add(this.real, this.targetIndex); add(this.real, this.eeIndex); add(this.ghost, this.eeIndex);
    const box = new THREE.Box3().setFromPoints(pts);
    const c = box.getCenter(new THREE.Vector3());
    const dir = this.camera.position.clone().sub(this.controls.target).normalize();
    const home = this.homeCam ? this.homeCam.pos.distanceTo(this.homeCam.target) : 0.6;
    const dist = Math.max(home * 0.78, box.getSize(new THREE.Vector3()).length() * 2.6);
    this.easeCamera(c.clone().add(dir.multiplyScalar(dist)), c);
  }

  /** Back to the opening framing (when the playhead leaves the end). */
  frameHome() {
    if (!this.endFramed || !this.homeCam) return;
    this.endFramed = false;
    this.easeCamera(this.homeCam.pos, this.homeCam.target);
  }

  private trail(arr: Float32Array, line: THREE.Line, from: number, to: number) {
    const pts: THREE.Vector3[] = [];
    for (let f = Math.max(0, from); f <= to; f++) {
      const { p } = this.pose(arr, f, this.eeIndex);
      pts.push(new THREE.Vector3(p[0], p[1], p[2]));
    }
    line.geometry.dispose();
    line.geometry = new THREE.BufferGeometry().setFromPoints(pts);
    if ((line.material as THREE.LineDashedMaterial).isLineDashedMaterial) line.computeLineDistances();
    line.visible = pts.length > 1;
  }

  setFrame(f: number) {
    this.frame = Math.max(0, Math.min(this.nFrames - 1, Math.round(f)));
    const F = this.frame;
    for (let b = 0; b < this.nB; b++) {
      const r = this.realBodies[b];
      if (r) { const { p, qq } = this.pose(this.real, F, b); r.position.set(p[0], p[1], p[2]); r.quaternion.copy(qq); }
      const g = this.ghostBodies[b];
      if (g && this.ghost) {
        const { p, qq } = this.pose(this.ghost, F, b);
        g.position.set(p[0], p[1], p[2]);
        g.quaternion.copy(qq);
        const rp = this.pose(this.real, F, b);
        const same = Math.hypot(p[0] - rp.p[0], p[1] - rp.p[1], p[2] - rp.p[2]) < 2e-3 && Math.abs(qq.dot(rp.qq)) > 1 - 1e-5;
        g.visible = !same || this.mode === "split";
      }
    }
    const forked = this.ghost !== null && this.forkFrame !== null && F >= this.forkFrame;
    this.forkFade(forked);
    this.ghostRoot.visible = forked || (this.mode === "split" && this.ghost !== null);
    this.trail(this.real, this.trailReal, F - 60, F);
    if (this.ghost && forked) this.trail(this.ghost, this.trailGhost, Math.max(this.forkFrame!, F - 60), F);
    else this.trailGhost.visible = false;
    const inHelp = !!this.helpWindow && F >= this.helpWindow[0] && F <= this.helpWindow[1];
    this.helpHalo.visible = inHelp;
    if (inHelp) { const { p } = this.pose(this.real, F, this.eeIndex); this.helpHalo.position.set(p[0], p[1], p[2]); }
    this.forkDot.visible = forked;
    if (forked) { const { p } = this.pose(this.real, this.forkFrame!, this.eeIndex); this.forkDot.position.set(p[0], p[1], p[2]); }
    this.draw();
  }

  /** The safety core holds the arm (HOLD or HELP mode): tint the real arm amber. */
  setHeld(on: boolean) {
    if (on === this.held) return;
    this.held = on;
    for (const m of this.armMats) m.emissiveIntensity = on ? 0.1 : 0;
    this.draw();
  }

  private applyGhostAlpha() {
    const base = this.mode === "split" ? 0.9 : 0.38;
    for (const mat of this.ghostMats) mat.opacity = base * this.ghostAlpha;
  }

  /** 300 ms opacity ramp when the playhead crosses the fork going forward (instant with reduced motion). */
  private forkFade(forked: boolean) {
    if (forked === this.wasForked) return;
    this.wasForked = forked;
    cancelAnimationFrame(this.fadeRaf);
    if (!forked || this.reducedMotion) { this.ghostAlpha = 1; this.applyGhostAlpha(); return; }
    const t0 = performance.now();
    const step = () => {
      const k = Math.min(1, (performance.now() - t0) / 300);
      this.ghostAlpha = 1 - Math.pow(1 - k, 3);
      this.applyGhostAlpha();
      this.draw();
      if (k < 1) this.fadeRaf = requestAnimationFrame(step);
    };
    this.ghostAlpha = 0;
    this.applyGhostAlpha();
    this.fadeRaf = requestAnimationFrame(step);
  }

  setMode(m: Mode) {
    this.mode = m;
    for (const mat of this.ghostMats) mat.depthWrite = m === "split";
    this.applyGhostAlpha();
    this.setFrame(this.frame);
  }

  private resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.draw();
  }

  draw() {
    cancelAnimationFrame(this.raf);
    this.raf = requestAnimationFrame(() => this.render());
  }

  private render() {
    this.controls.update();
    const el = this.renderer.domElement;
    const w = el.width / this.renderer.getPixelRatio(), h = el.height / this.renderer.getPixelRatio();
    if (this.mode === "overlay" || !this.ghost) {
      this.renderer.setScissorTest(false);
      this.renderer.setViewport(0, 0, w, h);
      this.camera.aspect = w / h;
      this.camera.fov = 40;
      this.camera.updateProjectionMatrix();
      this.renderer.render(this.scene, this.camera);
      return;
    }
    // split: left = what happened (real only), right = ghost only
    const half = Math.floor(w / 2);
    this.camera.aspect = half / h;
    this.camera.fov = 48; // each pane is half as wide: pull the view back so neither arm is cropped
    this.camera.updateProjectionMatrix();
    this.renderer.setScissorTest(true);
    const ghostVis = this.ghostRoot.visible, forkVis = this.forkDot.visible, haloVis = this.helpHalo.visible;
    this.ghostRoot.visible = false;
    this.renderer.setViewport(0, 0, half, h);
    this.renderer.setScissor(0, 0, half, h);
    this.renderer.render(this.scene, this.camera);
    this.ghostRoot.visible = true;
    const hidden: THREE.Object3D[] = [this.trailReal];
    this.realBodies.forEach((r, i) => { if (r && this.ghostBodies[i]) hidden.push(r); });
    for (const o of hidden) o.visible = false;
    this.helpHalo.visible = false;
    // before the fork the ghost pane shows the shared past: real bodies drawn as ghost
    for (const g of this.ghostBodies) if (g) g.visible = true;
    this.renderer.setViewport(half, 0, w - half, h);
    this.renderer.setScissor(half, 0, w - half, h);
    this.renderer.render(this.scene, this.camera);
    for (const o of hidden) o.visible = true;
    this.trailReal.visible = this.frame > 0;
    this.ghostRoot.visible = ghostVis;
    this.forkDot.visible = forkVis;
    this.helpHalo.visible = haloVis;
    this.renderer.setScissorTest(false);
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    cancelAnimationFrame(this.fadeRaf);
    cancelAnimationFrame(this.camRaf);
    this.resizeObs.disconnect();
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}

export function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}
