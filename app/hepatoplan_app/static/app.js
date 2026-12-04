import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { TransformControls } from "three/addons/controls/TransformControls.js";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const api = async (url, opts = {}) => {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* */ }
    throw new Error(msg);
  }
  return r;
};
const postJSON = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(r => r.json());
const fmt = (x, d = 0) => (x === null || x === undefined || Number.isNaN(x)) ? "—" : Number(x).toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });

function toast(msg, err = false, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : "");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}

// =========================================================================== état
const S = {
  info: null, result: null, meshes: {}, riskMeshes: [], flip: false,
  planeNormal: new THREE.Vector3(1, 0, 0), planePoint: new THREE.Vector3(),
  resSign: 1, analyzing: false, pending: false, candidates: [], activeCand: -1,
};

// =========================================================================== 3D
const viewport = $("#viewport");
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(window.devicePixelRatio);
renderer.localClippingEnabled = true;
viewport.appendChild(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(35, 1, 1, 5000);
camera.up.set(0, 0, 1);
const orbit = new OrbitControls(camera, renderer.domElement);
orbit.enableDamping = true; orbit.dampingFactor = 0.12;
scene.add(new THREE.HemisphereLight(0xdfe9ff, 0x1a1f2b, 1.25));
const key = new THREE.DirectionalLight(0xffffff, 1.6); key.position.set(300, 400, 500); scene.add(key);
const rim = new THREE.DirectionalLight(0x88bbff, 0.7); rim.position.set(-400, -300, -200); scene.add(rim);
camera.add(new THREE.PointLight(0xffffff, 0.35, 0, 0)); scene.add(camera);

const world = new THREE.Group(); scene.add(world);
const clipRes = new THREE.Plane(); const clipRem = new THREE.Plane();

// plan de coupe
const planeObj = new THREE.Group(); scene.add(planeObj);
let planeQuad, planeEdge;
const tcontrols = new TransformControls(camera, renderer.domElement);
tcontrols.setSize(0.85);
const tcHelper = tcontrols.getHelper ? tcontrols.getHelper() : tcontrols;
scene.add(tcHelper);
tcontrols.addEventListener("dragging-changed", e => { orbit.enabled = !e.value; });
tcontrols.addEventListener("objectChange", () => { readPlaneFromObject(); scheduleAnalyze(); });

function buildPlane(size) {
  if (planeQuad) { planeObj.remove(planeQuad); planeObj.remove(planeEdge); }
  const g = new THREE.PlaneGeometry(size, size);
  planeQuad = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color: 0xf5d547, transparent: true, opacity: 0.16, side: THREE.DoubleSide, depthWrite: false }));
  planeEdge = new THREE.LineSegments(new THREE.EdgesGeometry(g), new THREE.LineBasicMaterial({ color: 0xf5d547, transparent: true, opacity: 0.8 }));
  planeObj.add(planeQuad, planeEdge);
  tcontrols.attach(planeObj);
}

function setPlane(point, normal) {
  S.planePoint.fromArray(point);
  S.planeNormal.fromArray(normal).normalize();
  planeObj.position.copy(S.planePoint);
  planeObj.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), S.planeNormal);
  updateClipping();
}

function readPlaneFromObject() {
  S.planePoint.copy(planeObj.position);
  S.planeNormal.set(0, 0, 1).applyQuaternion(planeObj.quaternion).normalize();
  updateClipping();
  drawAllSliceOverlays();
}

function updateClipping() {
  const n = S.planeNormal.clone().multiplyScalar(S.resSign);
  clipRes.setFromNormalAndCoplanarPoint(n, S.planePoint);
  clipRem.copy(clipRes).negate();
}

function resize() {
  const w = viewport.clientWidth, h = viewport.clientHeight;
  renderer.setSize(w, h); camera.aspect = w / Math.max(h, 1); camera.updateProjectionMatrix();
  $$(".slice").forEach(s => drawSlice(s.dataset.axis));
}
new ResizeObserver(resize).observe(viewport);

(function loop() {
  requestAnimationFrame(loop);
  orbit.update();
  renderer.render(scene, camera);
})();

function parseMesh(buf) {
  const dv = new DataView(buf);
  const nv = dv.getUint32(0, true), nf = dv.getUint32(4, true);
  const pos = new Float32Array(buf, 8, nv * 3);
  const idx = new Uint32Array(buf, 8 + nv * 12, nf * 3);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.setIndex(new THREE.BufferAttribute(idx, 1));
  g.computeVertexNormals();
  return g;
}

async function fetchMesh(key) {
  const r = await api(`/api/mesh/${key}`);
  if (r.status === 204) return null;
  return parseMesh(await r.arrayBuffer());
}

function material(color, opacity, extra = {}) {
  const transparent = opacity < 0.99;
  return new THREE.MeshStandardMaterial({
    color, roughness: 0.55, metalness: 0.05, transparent, opacity,
    depthWrite: !transparent, side: transparent ? THREE.DoubleSide : THREE.FrontSide, ...extra,
  });
}

function clearWorld() {
  world.clear(); S.meshes = {}; S.riskMeshes = [];
}

async function loadMeshes(info) {
  clearWorld();
  const jobs = info.structures.map(async st => {
    const g = await fetchMesh(st.key);
    if (!g) return;
    const entry = { st, meshes: [] , visible: !st.key.startsWith("seg") };
    if (st.key === "liver") {
      const base = new THREE.Mesh(g, material(st.color, st.opacity));
      const rem = new THREE.Mesh(g, material(0x52c878, st.opacity + 0.04, { clippingPlanes: [clipRem] }));
      const res = new THREE.Mesh(g, material(0xe65a5a, st.opacity * 0.75, { clippingPlanes: [clipRes] }));
      [base, rem, res].forEach(m => { m.renderOrder = 10; world.add(m); });
      entry.meshes = [base, rem, res]; entry.liver = { base, rem, res };
    } else {
      const m = new THREE.Mesh(g, material(st.color, st.opacity));
      m.renderOrder = st.opacity < 1 ? 5 : 0;
      world.add(m); entry.meshes = [m];
    }
    S.meshes[st.key] = entry;
  });
  await Promise.all(jobs);
  applyVisibility();
}

function applyVisibility() {
  const split = $("#chkSplitColor").checked;
  const segs = $("#chkSegments").checked;
  for (const [k, e] of Object.entries(S.meshes)) {
    const on = k.startsWith("seg") ? segs && e.visible !== false : e.visible;
    if (e.liver) {
      const showLiver = on && !(segs);
      e.liver.base.visible = showLiver && !split;
      e.liver.rem.visible = showLiver && split;
      e.liver.res.visible = showLiver && split;
    } else e.meshes.forEach(m => { m.visible = on; });
  }
  S.riskMeshes.forEach(m => { m.visible = true; });
  renderLegend();
}

function setOpacity(key, op) {
  const e = S.meshes[key]; if (!e) return;
  e.meshes.forEach((m, i) => {
    const o = e.liver && i === 2 ? op * 0.75 : op;
    m.material.opacity = o; m.material.transparent = o < 0.99; m.material.depthWrite = o >= 0.99;
    m.material.side = o < 0.99 ? THREE.DoubleSide : THREE.FrontSide; m.material.needsUpdate = true;
  });
}

async function refreshRiskMeshes(keys) {
  S.riskMeshes.forEach(m => { world.remove(m); m.geometry.dispose(); });
  S.riskMeshes = [];
  for (const k of keys) {
    const g = await fetchMesh(k);
    if (!g) continue;
    const congest = k === "risk_4";
    const m = new THREE.Mesh(g, material(congest ? 0x9b5cf0 : 0xff9a1f, 0.85));
    m.renderOrder = 8; world.add(m); S.riskMeshes.push(m);
  }
  renderLegend();
}

function renderLegend() {
  const items = [];
  if ($("#chkSplitColor").checked && !$("#chkSegments").checked) items.push(["#52c878", "Foie restant"], ["#e65a5a", "Réséqué"]);
  for (const [k, e] of Object.entries(S.meshes)) {
    if (k === "liver" || (k.startsWith("seg") && !$("#chkSegments").checked) || !e.visible) continue;
    items.push([e.st.color, e.st.name]);
  }
  if (S.riskMeshes.length) items.push(["#ff9a1f", "Territoire à risque"]);
  $("#legend").innerHTML = items.map(([c, n]) => `<span><i style="background:${c}"></i>${n}</span>`).join("");
}

function frameCamera(view = "anterior") {
  const box = new THREE.Box3();
  world.children.forEach(m => box.expandByObject(m));
  if (box.isEmpty()) return;
  const c = box.getCenter(new THREE.Vector3());
  const r = box.getSize(new THREE.Vector3()).length() * 0.5;
  const d = r / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)) * 0.95;
  const dirs = { anterior: [0, 1, 0.25], right: [1, 0.15, 0.2], superior: [0.001, 0.2, 1], inferior: [0.001, 0.4, -1] };
  const v = new THREE.Vector3(...dirs[view]).normalize();
  camera.up.set(0, 0, 1);
  if (view === "superior" || view === "inferior") camera.up.set(0, 1, 0);
  camera.position.copy(c).addScaledVector(v, d);
  orbit.target.copy(c); camera.near = d / 50; camera.far = d * 10; camera.updateProjectionMatrix();
  return r;
}

// =========================================================================== coupes 2D
const SL = {};
function setupSlices(info) {
  const g = info.slices;
  for (const axis of ["axial", "coronal", "sagittal"]) {
    const el = $(`.slice[data-axis=${axis}]`);
    const range = $("input", el);
    const ga = g[axis];
    range.min = 0; range.max = ga.depth - 1;
    SL[axis] = { el, canvas: $("canvas", el), g: ga, index: Math.floor(ga.depth / 2), ct: null, ov: null, token: 0 };
    range.value = SL[axis].index;
    range.oninput = () => { SL[axis].index = +range.value; loadSlice(axis); };
    SL[axis].canvas.onwheel = e => {
      e.preventDefault();
      SL[axis].index = Math.max(0, Math.min(ga.depth - 1, SL[axis].index + (e.deltaY > 0 ? 1 : -1)));
      range.value = SL[axis].index; loadSlice(axis);
    };
    SL[axis].canvas.onclick = e => clickSlice(axis, e);
  }
  // centrer les coupes sur la tumeur / le plan
  const ijk = rasToIjk(S.planePoint.toArray());
  if (ijk) { setIndex("axial", ijk[2]); setIndex("coronal", ijk[1]); setIndex("sagittal", ijk[0]); }
  ["axial", "coronal", "sagittal"].forEach(loadSlice);
}

function setIndex(axis, v) {
  const s = SL[axis]; s.index = Math.max(0, Math.min(s.g.depth - 1, Math.round(v))); $("input", s.el).value = s.index;
}

function rasToIjk(p) {
  const M = new THREE.Matrix4().fromArray(S.info.slices.ijk_to_ras.flat()).transpose();
  const inv = M.clone().invert();
  const v = new THREE.Vector3(...p).applyMatrix4(inv);
  return [v.x, v.y, v.z];
}

function pixToIjk(axis, c, r) {
  const s = SL[axis], g = s.g;
  const cc = g.flip_cols ? g.width - 1 - c : c;
  const rr = g.flip_rows ? g.height - 1 - r : r;
  if (axis === "axial") return [cc, rr, s.index];
  if (axis === "coronal") return [cc, s.index, rr];
  return [s.index, cc, rr];
}

function ijkToRas(ijk) {
  const M = S.info.slices.ijk_to_ras;
  return [0, 1, 2].map(r => M[r][0] * ijk[0] + M[r][1] * ijk[1] + M[r][2] * ijk[2] + M[r][3]);
}

function loadSlice(axis) {
  const s = SL[axis]; if (!s) return;
  const tok = ++s.token;
  const ct = new Image(), ov = new Image();
  let n = 0;
  const done = () => { if (++n === 2 && tok === s.token) { s.ct = ct; s.ov = ov; drawSlice(axis); } };
  ct.onload = done; ov.onload = done;
  ct.src = `/api/slice/${axis}/${s.index}?kind=ct&t=${tok}`;
  ov.src = `/api/slice/${axis}/${s.index}?kind=overlay&t=${tok}_${S.resultStamp || 0}`;
  $(".slice-label span", s.el).textContent = `${s.index + 1}/${s.g.depth}`;
}

function drawSlice(axis) {
  const s = SL[axis]; if (!s || !s.ct) return;
  const cv = s.canvas, dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  if (!W || !H) return;
  cv.width = W * dpr; cv.height = H * dpr;
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H);
  const pw = s.g.width * s.g.pixel_w, ph = s.g.height * s.g.pixel_h;
  const scale = Math.min(W / pw, H / ph);
  const dw = pw * scale, dh = ph * scale, ox = (W - dw) / 2, oy = (H - dh) / 2;
  s.view = { ox, oy, sx: dw / s.g.width, sy: dh / s.g.height };
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(s.ct, ox, oy, dw, dh);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(s.ov, ox, oy, dw, dh);
  drawPlaneLine(axis, ctx);
}

function drawPlaneLine(axis, ctx) {
  const s = SL[axis], g = s.g, v = s.view;
  const n = S.planeNormal, p = S.planePoint;
  const f = (c, r) => { const w = ijkToRas(pixToIjk(axis, c, r)); return n.x * (w[0] - p.x) + n.y * (w[1] - p.y) + n.z * (w[2] - p.z); };
  const corners = [[0, 0], [g.width - 1, 0], [g.width - 1, g.height - 1], [0, g.height - 1]];
  const vals = corners.map(([c, r]) => f(c, r));
  const pts = [];
  for (let i = 0; i < 4; i++) {
    const a = vals[i], b = vals[(i + 1) % 4];
    if ((a <= 0 && b > 0) || (a > 0 && b <= 0)) {
      const t = a / (a - b), A = corners[i], B = corners[(i + 1) % 4];
      pts.push([A[0] + t * (B[0] - A[0]), A[1] + t * (B[1] - A[1])]);
    }
  }
  if (pts.length < 2) return;
  ctx.strokeStyle = "#f5d547"; ctx.lineWidth = 2; ctx.setLineDash([7, 5]);
  ctx.beginPath();
  ctx.moveTo(v.ox + (pts[0][0] + 0.5) * v.sx, v.oy + (pts[0][1] + 0.5) * v.sy);
  ctx.lineTo(v.ox + (pts[1][0] + 0.5) * v.sx, v.oy + (pts[1][1] + 0.5) * v.sy);
  ctx.stroke(); ctx.setLineDash([]);
}

function drawAllSliceOverlays() { Object.keys(SL).forEach(drawSlice); }

function clickSlice(axis, e) {
  const s = SL[axis]; if (!s.view) return;
  const rect = s.canvas.getBoundingClientRect();
  const c = (e.clientX - rect.left - s.view.ox) / s.view.sx, r = (e.clientY - rect.top - s.view.oy) / s.view.sy;
  if (c < 0 || r < 0 || c >= s.g.width || r >= s.g.height) return;
  const ijk = pixToIjk(axis, Math.floor(c), Math.floor(r));
  if (axis !== "axial") { setIndex("axial", ijk[2]); loadSlice("axial"); }
  if (axis !== "coronal") { setIndex("coronal", ijk[1]); loadSlice("coronal"); }
  if (axis !== "sagittal") { setIndex("sagittal", ijk[0]); loadSlice("sagittal"); }
}

// =========================================================================== analyse
function patient() {
  return { quality: $("#selQuality").value, weight: +$("#inWeight").value || null, height: +$("#inHeight").value || null };
}

let analyzeTimer = null;
function scheduleAnalyze(delay = 350) {
  clearTimeout(analyzeTimer);
  analyzeTimer = setTimeout(analyze, delay);
}

async function analyze() {
  if (!S.info) return;
  if (S.analyzing) { S.pending = true; return; }
  S.analyzing = true; busy(true, "Analyse…");
  try {
    const res = await postJSON("/api/analyze", {
      point: S.planePoint.toArray(), normal: S.planeNormal.toArray(), patient: patient(),
      margin: +$("#inMargin").value, flip: S.flip,
    });
    S.result = res; S.resultStamp = Date.now();
    S.resSign = new THREE.Vector3(...res.resected_normal_ras).dot(S.planeNormal) >= 0 ? 1 : -1;
    updateClipping();
    renderResults(res);
    refreshRiskMeshes(res.risk_meshes);
    Object.keys(SL).forEach(loadSlice);
    $("#btnReport").disabled = false;
  } catch (e) { toast("Analyse impossible : " + e.message, true); }
  finally {
    S.analyzing = false; busy(false);
    if (S.pending) { S.pending = false; analyze(); }
  }
}

function busy(on, text) { $("#busy").classList.toggle("hidden", !on); if (text) $("#busyText").textContent = text; }

const VESSEL_COLORS = { "Veine porte": "#3f6fe8", "Veines sus-hépatiques": "#6ec3f2", "Artère hépatique": "#e8463f", "Voies biliaires": "#3fbf5a" };
const CONSEQ = { "Veine porte": "dévascularisé (portal)", "Artère hépatique": "dévascularisé (artériel)", "Veines sus-hépatiques": "congestif", "Voies biliaires": "mal drainé (biliaire)" };

function renderResults(r) {
  const C = 2 * Math.PI * 50 / 100;
  $("#gVal").style.strokeDasharray = `${Math.max(0, r.flr_functional_pct) * C} 400`;
  $("#gFunc").style.strokeDasharray = `${Math.max(0, r.flr_pct) * C} 400`;
  $("#gThr").style.transform = `rotate(${r.flr_threshold_pct * 3.6}deg)`;
  const below = r.flr_functional_pct < r.flr_threshold_pct;
  $("#gVal").style.stroke = below ? "var(--bad)" : (r.flr_functional_pct < r.flr_threshold_pct + 5 ? "var(--warn)" : "var(--remnant)");
  $("#flrPct").textContent = fmt(r.flr_pct, 1) + " %";
  $("#kFunc").textContent = fmt(r.flr_functional_pct, 1) + " %";
  $("#kThr").textContent = fmt(r.flr_threshold_pct) + " %";
  $("#kSflr").textContent = r.sflr_pct == null ? "—" : fmt(r.sflr_pct, 1) + " %";

  const margin = +$("#inMargin").value;
  const crossed = r.tumors.some(t => t.margin_mm < 0);
  let cls = "ok", msg = "Résection compatible avec les seuils : foie restant suffisant et marges respectées.";
  if (crossed) { cls = "bad"; msg = "La tumeur est traversée par le plan (résection R1/R2)."; }
  else if (r.flr_pct < r.flr_threshold_pct) { cls = "bad"; msg = `Foie restant insuffisant (< ${r.flr_threshold_pct} %) : risque d'insuffisance hépatique. Discuter embolisation portale, ALPPS ou résection en deux temps.`; }
  else if (below) { cls = "warn"; msg = "Le FLR passe sous le seuil une fois retirés les territoires dévascularisés ou congestifs."; }
  else if (r.min_margin_mm !== null && r.min_margin_mm < margin - 0.5) { cls = "warn"; msg = `Marge ${fmt(r.min_margin_mm, 1)} mm inférieure à la cible de ${margin} mm.`; }
  $("#verdict").className = "verdict " + cls; $("#verdict").textContent = msg;

  const tot = r.total_liver_ml, risk = Math.max(0, r.remnant_ml - r.flr_functional_ml);
  const pct = x => `${Math.max(0, 100 * x / tot)}%`;
  $(".vb-rem").style.width = pct(r.flr_functional_ml); $(".vb-risk").style.width = pct(risk); $(".vb-res").style.width = pct(r.resected_ml);
  $("#volStats").innerHTML = `
    <dt>Foie total</dt><dd>${fmt(tot)} mL</dd>
    <dt><i style="background:var(--resected)"></i>Volume réséqué</dt><dd>${fmt(r.resected_ml)} mL</dd>
    <dt><i style="background:var(--remnant)"></i>Foie restant</dt><dd>${fmt(r.remnant_ml)} mL</dd>
    <dt><i style="background:var(--risk)"></i>dont territoires à risque</dt><dd>${fmt(risk)} mL</dd>
    <dt>Tumeur(s)</dt><dd>${fmt(r.tumor_ml, 1)} mL</dd>`;

  $("#margins").innerHTML = r.tumors.length ? r.tumors.map(t => {
    const p = t.margin_mm < 0 ? ["bad", "traversée"] : t.margin_mm < margin - 0.5 ? ["warn", fmt(t.margin_mm, 1) + " mm"] : ["ok", fmt(t.margin_mm, 1) + " mm"];
    return `<div class="row"><div class="row-head"><span class="t"><i style="background:#f2d43a"></i>Tumeur ${t.index}</span><span class="pill ${p[0]}">${p[1]}</span></div>
      <div class="sub">${fmt(t.volume_ml, 1)} mL${t.in_remnant_pct > 0 ? ` · ${fmt(t.in_remnant_pct)} % dans le foie restant` : ""}</div></div>`;
  }).join("") : `<div class="empty">Aucune tumeur segmentée.</div>`;

  const vs = Object.entries(r.vessels);
  $("#vessels").innerHTML = vs.length ? vs.map(([name, v]) => {
    const p = v.at_risk_pct_of_flr >= 15 ? "bad" : v.at_risk_pct_of_flr >= 5 ? "warn" : v.n_major_sections ? "info" : "ok";
    const lbl = v.at_risk_ml >= 1 ? `${fmt(v.at_risk_ml)} mL ${CONSEQ[name] || "à risque"}` : `${v.n_sections} section${v.n_sections > 1 ? "s" : ""}`;
    const diam = v.section_diameters_mm.slice(0, 5).map(d => fmt(d, 1)).join(" · ");
    return `<div class="row"><div class="row-head"><span class="t"><i style="background:${VESSEL_COLORS[name] || "#999"}"></i>${name}</span><span class="pill ${p}">${lbl}</span></div>
      <div class="sub">${v.n_sections ? `${v.n_sections} section(s), dont ${v.n_major_sections} ≥ 5 mm — Ø ${diam} mm` : "Aucune section"}${v.at_risk_ml >= 1 ? `<br>${fmt(v.at_risk_pct_of_flr, 1)} % du foie restant` : ""}${v.warning ? `<br>⚠ ${v.warning}` : ""}</div></div>`;
  }).join("") : `<div class="empty">Aucun réseau vasculaire segmenté.</div>`;

  const segs = Object.entries(r.segments);
  $("#segCard").classList.toggle("hidden", !segs.length);
  $("#segments").innerHTML = segs.map(([n, s]) => `<div class="segbar"><div class="lbl"><b>${n.replace("Segment ", "S")}</b><span>${fmt(s.resected_pct)} % · ${fmt(s.volume_ml)} mL</span></div><div class="bar"><div style="width:${s.resected_pct}%"></div></div></div>`).join("");

  $("#alerts").innerHTML = r.alerts.length ? r.alerts.map(a => `<div class="alert ${a.level}">${a.message}</div>`).join("") : `<div class="empty">Aucune alerte.</div>`;
}

// =========================================================================== optimisation
async function optimize() {
  if (!S.info) return;
  const btn = $("#btnOptimize"); btn.disabled = true; busy(true, "Recherche du meilleur plan…");
  try {
    const job = await postJSON("/api/optimize", { patient: patient(), margin: +$("#inMargin").value });
    const res = await pollJob(job.id, j => busy(true, `Recherche du meilleur plan… ${Math.round(j.progress * 100)} %`));
    S.candidates = res;
    renderCandidates();
    applyCandidate(0);
  } catch (e) { toast("Optimisation impossible : " + e.message, true); }
  finally { btn.disabled = false; busy(false); }
}

function renderCandidates() {
  $("#candidates").innerHTML = S.candidates.slice(0, 5).map((c, i) => `
    <div class="cand ${i === S.activeCand ? "on" : ""}" data-i="${i}"><span class="rank">${i + 1}</span>
      <span>FLR ${fmt(c.flr_pct, 1)} % <span class="sub">· fonct. ${fmt(c.flr_functional_pct, 1)} %</span><br><span class="sub">marge ${fmt(c.min_margin_mm, 1)} mm · ${c.major_sections} gros pédicule(s)</span></span>
      <span class="sub">${fmt(c.score, 1)}</span></div>`).join("");
  $$(".cand").forEach(el => el.onclick = () => applyCandidate(+el.dataset.i));
}

function applyCandidate(i) {
  const c = S.candidates[i]; if (!c) return;
  S.activeCand = i; S.flip = false;
  setPlane(c.point, c.normal); S.resSign = 1; updateClipping();
  renderCandidates(); drawAllSliceOverlays(); analyze();
}

async function pollJob(id, onTick) {
  for (;;) {
    const j = await (await api(`/api/jobs/${id}`)).json();
    onTick && onTick(j);
    if (j.status === "done") return j.result;
    if (j.status === "error") throw new Error(j.error);
    await new Promise(r => setTimeout(r, 600));
  }
}

// =========================================================================== ouverture
function showWorkspace() { $("#welcome").classList.add("hidden"); $("#workspace").classList.remove("hidden"); resize(); }

async function loadCase(info) {
  S.info = info; S.result = null; S.flip = false; S.candidates = []; S.activeCand = -1; S.resSign = 1;
  $("#candidates").innerHTML = "";
  $("#caseName").innerHTML = `<b>${info.name}</b> · ${info.shape[2]}×${info.shape[1]}×${info.shape[0]} · ${info.spacing.map(s => s.toFixed(2)).join(" × ")} mm`;
  showWorkspace(); busy(true, "Reconstruction 3D…");
  await loadMeshes(info);
  buildStructureList(info);
  const r = frameCamera("anterior") || 150;
  buildPlane(r * 1.5);
  S.defaultPlane = info.default_plane;
  setPlane(info.default_plane.point, info.default_plane.normal);
  setupSlices(info);
  busy(false);
  analyze();
}

function buildStructureList(info) {
  $("#structureList").innerHTML = info.structures.filter(s => !s.key.startsWith("seg")).map(s => `
    <div class="struct" data-key="${s.key}"><span class="dot" style="background:${s.color}"></span><span class="name">${s.name}</span>
    <input type="range" min="0.05" max="1" step="0.05" value="${s.opacity}"></div>`).join("");
  $$(".struct").forEach(el => {
    const k = el.dataset.key;
    const toggle = () => { const e = S.meshes[k]; if (!e) return; e.visible = !e.visible; el.classList.toggle("off", !e.visible); applyVisibility(); };
    $(".dot", el).onclick = toggle; $(".name", el).onclick = toggle;
    $("input", el).oninput = ev => setOpacity(k, +ev.target.value);
  });
  $("#chkSegments").parentElement.classList.toggle("hidden", !info.structures.some(s => s.key.startsWith("seg")));
}

async function openDemo() {
  busy(true, "Chargement…");
  try { await loadCase(await (await api("/api/case/demo", { method: "POST" })).json()); }
  catch (e) { toast(e.message, true); busy(false); }
}

async function uploadCase(ctFiles, labelFile, name) {
  const fd = new FormData();
  for (const f of ctFiles) fd.append("ct", f, f.webkitRelativePath || f.name);
  if (labelFile) fd.append("labels", labelFile, labelFile.name);
  fd.append("name", name || "Patient");
  toast("Import en cours…", false, 60000);
  const info = await (await api("/api/case/upload", { method: "POST", body: fd })).json();
  $("#toast").classList.add("hidden");
  if (info.needs_segmentation) return runSegmentation();
  await loadCase(info);
}

async function runSegmentation() {
  const dlg = $("#dlgJob");
  $("#jobTitle").textContent = "Segmentation automatique";
  $("#jobLog").textContent = ""; $("#jobBar").style.width = "0";
  $("#jobActions").innerHTML = `<button class="btn ghost" id="jobClose">Fermer</button>`;
  $("#jobClose").onclick = () => dlg.close();
  dlg.showModal();
  const av = await (await api("/api/segmentation/available")).json();
  if (!av.available) {
    $("#jobInfo").innerHTML = "Aucune segmentation fournie et <b>TotalSegmentator</b> n'est pas installé sur cet ordinateur.<br>Installez-le (<code>pip install TotalSegmentator</code>) ou ouvrez le scanner avec un fichier de segmentation.";
    return;
  }
  $("#jobInfo").textContent = "TotalSegmentator segmente le foie, les vaisseaux, la tumeur et les segments. Sans carte graphique, comptez 10 à 30 minutes.";
  const fd = new FormData(); fd.append("fast", "true");
  try {
    const job = await (await api("/api/segmentation/start", { method: "POST", body: fd })).json();
    const info = await pollJob(job.id, j => { $("#jobBar").style.width = `${Math.round(j.progress * 100)}%`; $("#jobLog").textContent = j.log.join("\n"); });
    dlg.close(); await loadCase(info);
  } catch (e) { $("#jobInfo").textContent = "Échec : " + e.message; }
}

// =========================================================================== rapport
function openReport() {
  const r = S.result; if (!r) return;
  tcHelper.visible = false; renderer.render(scene, camera);
  const img = renderer.domElement.toDataURL("image/png");
  tcHelper.visible = true;
  const p = patient();
  const rows = (arr) => arr.map(c => `<tr>${c.map(x => `<td>${x}</td>`).join("")}</tr>`).join("");
  const html = `<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Rapport HepatoPlan — ${S.info.name}</title>
  <style>body{font-family:Inter,-apple-system,Segoe UI,Roboto,sans-serif;color:#1b2333;max-width:860px;margin:30px auto;padding:0 24px;line-height:1.45}
  h1{font-size:24px;margin:0}h2{font-size:15px;text-transform:uppercase;letter-spacing:1px;color:#4b5a78;border-bottom:1px solid #dde3ee;padding-bottom:4px;margin-top:26px}
  .sub{color:#66738f}.disc{background:#fff5e0;border:1px solid #f0d9a0;padding:8px 12px;border-radius:8px;font-size:12.5px;margin:14px 0}
  table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #eef1f6;padding:6px 8px;text-align:left}th{color:#66738f;font-weight:600}
  .kpis{display:flex;gap:12px}.kpi{flex:1;border:1px solid #dde3ee;border-radius:10px;padding:10px;text-align:center}.kpi b{font-size:22px;display:block}
  img{width:100%;border-radius:10px;background:#0a0f1a}.lvl{font-weight:600}@media print{button{display:none}}</style></head><body>
  <button onclick="print()" style="float:right;padding:8px 14px">Imprimer / PDF</button>
  <h1>Planification d'hépatectomie</h1><div class="sub">${S.info.name} — ${new Date().toLocaleDateString("fr-FR")} — parenchyme : ${$("#selQuality").selectedOptions[0].text}${p.weight ? ` — ${p.weight} kg` : ""}${p.height ? `, ${p.height} cm` : ""}</div>
  <div class="disc">Outil de recherche — non certifié dispositif médical. Les résultats ne doivent pas guider seuls une décision chirurgicale.</div>
  <div class="kpis"><div class="kpi"><span>Foie restant</span><b>${fmt(r.flr_pct, 1)} %</b>${fmt(r.remnant_ml)} mL</div>
  <div class="kpi"><span>FLR fonctionnel</span><b>${fmt(r.flr_functional_pct, 1)} %</b>seuil ${r.flr_threshold_pct} %</div>
  <div class="kpi"><span>Marge minimale</span><b>${fmt(r.min_margin_mm, 1)} mm</b>cible ${$("#inMargin").value} mm</div>
  <div class="kpi"><span>Volume réséqué</span><b>${fmt(r.resected_ml)} mL</b>sur ${fmt(r.total_liver_ml)} mL</div></div>
  <h2>Vue 3D</h2><img src="${img}">
  <h2>Pédicules et territoires</h2><table><tr><th>Réseau</th><th>Sections</th><th>≥ 5 mm</th><th>Diamètres (mm)</th><th>Territoire à risque</th></tr>
  ${rows(Object.entries(r.vessels).map(([n, v]) => [n, v.n_sections, v.n_major_sections, v.section_diameters_mm.slice(0, 6).map(d => fmt(d, 1)).join(", ") || "—", `${fmt(v.at_risk_ml)} mL (${fmt(v.at_risk_pct_of_flr, 1)} %)`]))}</table>
  <h2>Marges</h2><table><tr><th>Tumeur</th><th>Volume</th><th>Marge</th></tr>${rows(r.tumors.map(t => [t.index, fmt(t.volume_ml, 1) + " mL", t.margin_mm < 0 ? "traversée" : fmt(t.margin_mm, 1) + " mm"]))}</table>
  ${Object.keys(r.segments).length ? `<h2>Segments de Couinaud</h2><table><tr><th>Segment</th><th>Volume</th><th>Réséqué</th></tr>${rows(Object.entries(r.segments).map(([n, s]) => [n, fmt(s.volume_ml) + " mL", fmt(s.resected_pct) + " %"]))}</table>` : ""}
  <h2>Alertes</h2>${r.alerts.length ? "<ul>" + r.alerts.map(a => `<li><span class="lvl">${a.level}</span> — ${a.message}</li>`).join("") + "</ul>" : "<p>Aucune alerte.</p>"}
  <h2>Plan de coupe</h2><p class="sub">Point (RAS, mm) : ${S.planePoint.toArray().map(x => x.toFixed(1)).join(", ")} — normale : ${S.planeNormal.toArray().map(x => x.toFixed(3)).join(", ")}</p>
  </body></html>`;
  postJSON("/api/report", { html }).then(r => {
    if (!r.opened) window.open(r.url, "_blank");
    toast("Rapport ouvert dans le navigateur — utilisez « Imprimer / PDF » pour l'enregistrer.");
  }).catch(e => toast("Rapport impossible : " + e.message, true));
}

// =========================================================================== événements
$("#btnDemo").onclick = openDemo; $("#btnDemo2").onclick = openDemo;
const openDlg = () => $("#dlgOpen").showModal();
$("#btnOpen").onclick = openDlg; $("#btnOpen2").onclick = openDlg; $("#dropZone").onclick = openDlg;
$("#formOpen").addEventListener("submit", async e => {
  if (e.submitter && e.submitter.value !== "ok") return;
  const files = [...$("#fileCT").files, ...$("#dirCT").files];
  if (!files.length) { toast("Choisir un scanner.", true); e.preventDefault(); return; }
  try { await uploadCase(files, $("#fileLabels").files[0], $("#caseNameIn").value); }
  catch (err) { toast(err.message, true); }
});
const dz = $("#dropZone");
["dragenter", "dragover"].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); dz.classList.add("over"); }));
["dragleave", "drop"].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); if (ev === "drop" || e.target === dz) dz.classList.remove("over"); }));
document.addEventListener("drop", async e => {
  const files = [...e.dataTransfer.files];
  if (!files.length) return;
  const lab = files.find(f => /seg|label|masque|mask/i.test(f.name));
  const ct = files.filter(f => f !== lab);
  try { await uploadCase(ct, lab, ct[0].name.replace(/\..*$/, "")); } catch (err) { toast(err.message, true); }
});

$$("#modeCtl button").forEach(b => b.onclick = () => {
  $$("#modeCtl button").forEach(x => x.classList.toggle("on", x === b)); tcontrols.setMode(b.dataset.mode);
});
$("#btnOptimize").onclick = optimize;
$("#btnFlip").onclick = () => { S.flip = !S.flip; analyze(); };
$("#btnReset").onclick = () => { if (S.defaultPlane) { S.flip = false; S.activeCand = -1; renderCandidates(); setPlane(S.defaultPlane.point, S.defaultPlane.normal); drawAllSliceOverlays(); analyze(); } };
$("#btnReport").onclick = openReport;
$("#chkSplitColor").onchange = applyVisibility;
$("#chkSegments").onchange = applyVisibility;
$("#inMargin").oninput = () => { $("#marginVal").textContent = $("#inMargin").value + " mm"; scheduleAnalyze(500); };
["#selQuality", "#inWeight", "#inHeight"].forEach(s => $(s).addEventListener("change", () => scheduleAnalyze(100)));
$$(".view-tools button").forEach(b => b.onclick = () => frameCamera(b.dataset.view));
window.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
  if (e.key === "t") $("#modeCtl button[data-mode=translate]").click();
  if (e.key === "r") $("#modeCtl button[data-mode=rotate]").click();
});

// cas déjà ouvert (rechargement de la page)
api("/api/case").then(r => r.status === 200 ? r.json().then(loadCase) : null).catch(() => {});
window.__hp = { S, analyze, openDemo, frameCamera };
