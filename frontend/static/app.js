// Serveur IA (tx2) — page de configuration des caméras et lignes de comptage.
// Plain JS, no build step: served as-is by tx2 (FastAPI) on the Jetson.

const INSTANCES_POLL_MS = 2000;
const TRAIN_POLL_MS = 1000;
const MAX_ZONE_POINTS = 12;

const $ = (id) => document.getElementById(id);

// --- Which Jetson is this? ------------------------------------------------------

async function loadIdentity() {
  try {
    const res = await fetch("/api/system");
    if (!res.ok) return;
    const s = await res.json();
    const pageHost = window.location.hostname;
    // The address typed in the browser is the most useful one; the others
    // (other interfaces) go in the tooltip.
    const ips = s.ips || [];
    const shownIp = ips.includes(pageHost) ? pageHost : (ips[0] || pageHost);
    $("id-train").textContent = s.train_id || "non défini";
    $("id-host").textContent = s.hostname || "—";
    $("id-ip").textContent = shownIp;
    $("id-ip").parentElement.title = ips.length ? `Toutes les adresses : ${ips.join(", ")}` : "";
    $("id-version").textContent = s.version || "dev";
    if (!s.train_id) $("id-train").parentElement.classList.add("warn");
    document.title = `${s.train_id || s.hostname || "Jetson"} — Serveur IA`;
  } catch (err) {
    console.error("identity", err);
  }
}

// --- Train state -------------------------------------------------------------------

function fmt(value, digits = 4) {
  return value === null || value === undefined ? "—" : Number(value).toFixed(digits);
}

function yesNo(v) {
  return v == null ? "—" : (v ? "oui" : "non");
}

async function refreshTrainState() {
  const badge = $("train-badge");
  try {
    const res = await fetch("/api/train-state");
    if (res.status === 404) {
      badge.textContent = "État du train : pas encore reçu";
      badge.className = "badge badge-unknown";
      return;
    }
    const s = await res.json();
    $("tf-station").textContent = s.station_label ?? "—";
    $("tf-destination").textContent = s.destination_label ?? "—";
    $("tf-trip").textContent = s.trip_id ?? "—";
    $("tf-speed").textContent = s.speed_kmh != null ? `${fmt(s.speed_kmh, 1)} km/h` : "—";
    $("tf-cab").textContent = s.cab_active ? `oui (${s.active_cab_id || "?"})` : yesNo(s.cab_active);
    $("tf-pos").textContent = s.lat != null ? `${fmt(s.lat)}, ${fmt(s.lon)}` : "—";
    $("tf-in-station").textContent = yesNo(s.in_station);
    $("tf-updated").textContent = new Date(s.timestamp).toLocaleTimeString("fr-FR");

    const active = Boolean(s.in_station) && Boolean(s.cab_active);
    badge.textContent = active ? "Comptage : ACTIF" : "Comptage : en pause";
    badge.className = `badge ${active ? "badge-active" : "badge-inactive"}`;
  } catch (err) {
    badge.textContent = "État du train : injoignable";
    badge.className = "badge badge-unknown";
  }
}

// --- Camera list -----------------------------------------------------------------------
// Cards are created once per camera and then only their text is updated, so
// the live video (MJPEG) is not reopened on every refresh.

const STATUS_LABELS = {
  starting: ["Démarrage…", "st-starting"],
  running: ["En marche", "st-running"],
  stopped: ["Arrêtée", "st-stopped"],
  error: ["Erreur", "st-error"],
};

const cards = new Map(); // instance id -> { el, refs }
let lastInstances = [];

function maskRtsp(uri) {
  // rtsp://user:password@host -> rtsp://user:••••@host
  return String(uri).replace(/^(\w+:\/\/[^:/@]+:)[^@]*@/, "$1••••@");
}

function sourceLabel(inst) {
  return inst.source.type === "file" ? `Vidéo de test (${inst.source.uri})` : maskRtsp(inst.source.uri);
}

function createCard(inst) {
  const el = document.createElement("div");
  el.className = "cam";
  el.innerHTML = `
    <div class="cam-video"><img alt="" title="Cliquer pour agrandir" /></div>
    <div class="cam-body">
      <div class="cam-title">
        <strong data-ref="name"></strong>
        <span class="status" data-ref="status"></span>
      </div>
      <div class="cam-src" data-ref="src"></div>
      <div class="cam-err" data-ref="err"></div>
      <div class="cam-counts">
        <div><span>Entrées</span><b data-ref="in"></b></div>
        <div><span>Sorties</span><b data-ref="out"></b></div>
        <div><span>Présents</span><b data-ref="current"></b></div>
        <div><span>Comptage</span><b data-ref="counting"></b></div>
      </div>
      <div class="cam-actions">
        <button type="button" class="secondary" data-act="edit">Modifier</button>
        <button type="button" class="secondary" data-act="toggle" data-ref="toggle"
          title="Test manuel : l'état est remis automatiquement selon l'état du train"></button>
        <button type="button" class="danger" data-act="delete">Supprimer</button>
      </div>
    </div>`;
  const refs = {};
  el.querySelectorAll("[data-ref]").forEach((n) => { refs[n.dataset.ref] = n; });
  const img = el.querySelector("img");
  img.src = `/api/instances/${inst.id}/stream`;
  img.addEventListener("click", () => openStreamModal(img.src));
  el.querySelector('[data-act="edit"]').addEventListener("click", () => {
    const current = lastInstances.find((i) => i.id === inst.id);
    if (current) openEditor(current);
  });
  el.querySelector('[data-act="toggle"]').addEventListener("click", async () => {
    const current = lastInstances.find((i) => i.id === inst.id);
    await fetch(`/api/instances/${inst.id}/${current && current.counting ? "stop" : "start"}`, { method: "POST" });
    refreshInstances();
  });
  el.querySelector('[data-act="delete"]').addEventListener("click", async () => {
    const current = lastInstances.find((i) => i.id === inst.id);
    const name = current ? current.name : inst.name;
    if (!confirm(`Supprimer la caméra « ${name} » ?\nSa ligne de comptage sera aussi supprimée.`)) return;
    await fetch(`/api/instances/${inst.id}`, { method: "DELETE" });
    refreshInstances();
  });
  return { el, refs };
}

function updateCard(card, inst) {
  const { refs } = card;
  const [label, cls] = STATUS_LABELS[inst.status] || [inst.status, ""];
  refs.name.textContent = inst.name;
  refs.status.textContent = label;
  refs.status.className = `status ${cls}`;
  refs.src.textContent = sourceLabel(inst);
  refs.err.textContent = inst.error_message ? translateError(inst.error_message) : "";
  refs.in.textContent = inst.counts.in_count;
  refs.out.textContent = inst.counts.out_count;
  refs.current.textContent = inst.counts.current;
  refs.counting.textContent = inst.counting ? "actif" : "pause";
  refs.counting.className = inst.counting ? "on" : "";
  refs.toggle.textContent = inst.counting ? "Arrêter (test)" : "Démarrer (test)";
}

function translateError(msg) {
  if (msg.startsWith("failed to open source")) return "Caméra injoignable, nouvel essai toutes les 10 s.";
  return msg;
}

function renderInstances(instances) {
  lastInstances = instances;
  const container = $("cameras");
  const seen = new Set();
  for (const inst of instances) {
    seen.add(inst.id);
    let card = cards.get(inst.id);
    if (!card) {
      card = createCard(inst);
      cards.set(inst.id, card);
      container.appendChild(card.el);
    }
    updateCard(card, inst);
  }
  for (const [id, card] of cards) {
    if (!seen.has(id)) {
      card.el.querySelector("img").src = ""; // closes the video stream
      card.el.remove();
      cards.delete(id);
    }
  }
  $("cam-count").textContent = instances.length ? `(${instances.length})` : "";
  $("cameras-empty").style.display = instances.length ? "none" : "block";
}

async function refreshInstances() {
  try {
    const res = await fetch("/api/instances");
    if (res.ok) renderInstances(await res.json());
  } catch (err) {
    console.error("instances", err);
  }
}

// --- Enlarged live video -----------------------------------------------------------------

function openStreamModal(src) {
  $("stream-modal-img").src = src;
  $("stream-modal").style.display = "flex";
}

$("stream-modal").addEventListener("click", () => {
  $("stream-modal").style.display = "none";
  $("stream-modal-img").src = "";
});

// --- Add / edit dialog ---------------------------------------------------------------------

const form = $("editor-form");
const canvas = $("preview-canvas");
const ctx = canvas.getContext("2d");
const previewImg = new Image();

const editor = {
  id: null,            // null = new camera
  sourceType: "rtsp",  // "rtsp" | "file"
  fileId: null,
  frameWidth: null,
  frameHeight: null,
  previewReady: false,
  points: [],          // in source-frame pixels
};

function configType() {
  return form.config_type.value;
}

function isLineType(type) {
  return type === "line_crossing" || type === "vehicle_counting";
}

function pointsComplete() {
  return isLineType(configType()) ? editor.points.length === 2 : editor.points.length >= 3;
}

function currentSource() {
  if (editor.sourceType === "file") return editor.fileId ? { type: "file", uri: editor.fileId } : null;
  const uri = form.rtsp.value.trim();
  return uri ? { type: "rtsp", uri } : null;
}

function openEditor(inst) {
  form.reset();
  editor.id = inst ? inst.id : null;
  editor.sourceType = "rtsp";
  editor.fileId = null;
  editor.previewReady = false;
  editor.points = [];
  editor.frameWidth = null;
  editor.frameHeight = null;
  $("upload-hint").textContent = "";
  $("preview-hint").textContent = "";
  $("save-hint").textContent = "";
  $("advanced-source").open = false;
  canvas.style.display = "none";
  $("canvas-placeholder").style.display = "flex";

  $("editor-title").textContent = inst ? `Modifier « ${inst.name} »` : "Ajouter une caméra";

  if (inst) {
    form.cam_name.value = inst.name;
    if (inst.source.type === "file") {
      editor.sourceType = "file";
      editor.fileId = inst.source.uri;
      $("advanced-source").open = true;
      $("upload-hint").textContent = `Vidéo actuelle : ${inst.source.uri}`;
    } else {
      form.rtsp.value = inst.source.uri;
    }
    const c = inst.config;
    form.config_type.value = c.type;
    editor.frameWidth = c.frame_width;
    editor.frameHeight = c.frame_height;
    editor.points = c.type === "zone_occupancy" ? c.points.map((p) => ({ ...p })) : [{ ...c.p1 }, { ...c.p2 }];
  }

  $("editor").style.display = "flex";
  updateEditorState();
  if (inst) loadPreview();
  else form.cam_name.focus();
}

function closeEditor() {
  $("editor").style.display = "none";
}

$("add-btn").addEventListener("click", () => openEditor(null));
$("editor-close").addEventListener("click", closeEditor);
$("cancel-btn").addEventListener("click", closeEditor);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("editor").style.display !== "none") closeEditor();
});

form.rtsp.addEventListener("input", () => {
  editor.sourceType = "rtsp";
  editor.previewReady = false;
  updateEditorState();
});

$("upload-btn").addEventListener("click", async () => {
  const input = $("file-input");
  const hint = $("upload-hint");
  if (!input.files.length) {
    hint.textContent = "Choisissez d'abord un fichier.";
    return;
  }
  const body = new FormData();
  body.append("file", input.files[0]);
  hint.textContent = "Envoi…";
  try {
    const res = await fetch("/api/sources/upload", { method: "POST", body });
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    editor.sourceType = "file";
    editor.fileId = data.file_id;
    form.rtsp.value = "";
    hint.textContent = `Vidéo envoyée : ${data.filename}`;
    loadPreview();
  } catch (err) {
    hint.textContent = `Échec de l'envoi : ${err.message}`;
  }
});

$("preview-btn").addEventListener("click", loadPreview);

async function loadPreview() {
  const source = currentSource();
  const hint = $("preview-hint");
  if (!source) {
    hint.textContent = "Saisissez d'abord l'adresse RTSP.";
    return;
  }
  hint.textContent = "Connexion à la caméra…";
  $("preview-btn").disabled = true;
  try {
    const res = await fetch("/api/sources/snapshot", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(source),
    });
    if (!res.ok) throw new Error(res.status === 400 ? "caméra injoignable ou adresse incorrecte" : await res.text());
    const data = await res.json();
    previewImg.onload = () => {
      // Keep an existing line when the image size changed (other stream profile).
      if (editor.frameWidth && editor.frameHeight &&
          (editor.frameWidth !== data.width || editor.frameHeight !== data.height)) {
        const sx = data.width / editor.frameWidth;
        const sy = data.height / editor.frameHeight;
        editor.points = editor.points.map((p) => ({ x: p.x * sx, y: p.y * sy }));
      }
      editor.frameWidth = data.width;
      editor.frameHeight = data.height;
      canvas.width = data.width;
      canvas.height = data.height;
      canvas.style.display = "block";
      $("canvas-placeholder").style.display = "none";
      editor.previewReady = true;
      hint.textContent = `Caméra OK (${data.width}×${data.height}).`;
      updateEditorState();
    };
    previewImg.src = `data:image/jpeg;base64,${data.image_base64}`;
  } catch (err) {
    hint.textContent = `Échec : ${err.message}`;
    editor.previewReady = false;
    updateEditorState();
  } finally {
    $("preview-btn").disabled = false;
  }
}

// Matches tracker.py's _side()/_crossing_direction(): a point with
// _side(point, p1, p2) < 0 is classified "in" when crossed into. The arrow
// points toward that "in" half-plane.
function drawDirectionArrow(p1, p2) {
  const dx = p2.x - p1.x;
  const dy = p2.y - p1.y;
  const len = Math.hypot(dx, dy) || 1;
  const nx = dy / len;
  const ny = -dx / len;
  const arrowLen = Math.max(28, canvas.width / 12);
  const mx = (p1.x + p2.x) / 2;
  const my = (p1.y + p2.y) / 2;
  const tipX = mx + nx * arrowLen;
  const tipY = my + ny * arrowLen;

  ctx.save();
  ctx.strokeStyle = "#2fd35a";
  ctx.fillStyle = "#2fd35a";
  ctx.lineWidth = Math.max(3, canvas.width / 240);
  ctx.beginPath();
  ctx.moveTo(mx, my);
  ctx.lineTo(tipX, tipY);
  ctx.stroke();
  const headLen = arrowLen * 0.35;
  const angle = Math.atan2(tipY - my, tipX - mx);
  ctx.beginPath();
  ctx.moveTo(tipX, tipY);
  ctx.lineTo(tipX - headLen * Math.cos(angle - Math.PI / 6), tipY - headLen * Math.sin(angle - Math.PI / 6));
  ctx.lineTo(tipX - headLen * Math.cos(angle + Math.PI / 6), tipY - headLen * Math.sin(angle + Math.PI / 6));
  ctx.closePath();
  ctx.fill();
  ctx.font = `bold ${Math.max(14, canvas.width / 36)}px sans-serif`;
  ctx.lineWidth = 4;
  ctx.strokeStyle = "rgba(0,0,0,0.7)";
  const lx = tipX + nx * 10;
  const ly = tipY + ny * 10;
  ctx.strokeText("ENTRÉE", lx, ly);
  ctx.fillText("ENTRÉE", lx, ly);
  ctx.restore();
}

function redraw() {
  if (!editor.previewReady) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(previewImg, 0, 0, canvas.width, canvas.height);
  const pts = editor.points;
  const closeLoop = configType() === "zone_occupancy" && pts.length >= 3;

  ctx.strokeStyle = "#ff3b47";
  ctx.fillStyle = "#ff3b47";
  ctx.lineWidth = Math.max(3, canvas.width / 260);
  if (pts.length > 1) {
    ctx.beginPath();
    ctx.moveTo(pts[0].x, pts[0].y);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
    if (closeLoop) ctx.lineTo(pts[0].x, pts[0].y);
    ctx.stroke();
  }
  const r = Math.max(5, canvas.width / 140);
  pts.forEach((p) => {
    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
    ctx.fill();
  });
  if (isLineType(configType()) && pts.length === 2) drawDirectionArrow(pts[0], pts[1]);
}

function updateEditorState() {
  const type = configType();
  const hint = $("points-hint");
  const n = editor.points.length;
  if (!editor.previewReady) {
    hint.textContent = n && pointsComplete() ? "Ligne enregistrée. Testez la caméra pour la voir ou la modifier." : "";
  } else if (type === "zone_occupancy") {
    hint.textContent = n < 3 ? `Cliquez ${3 - n} point(s) de plus pour fermer la zone.` : `Zone de ${n} points.`;
  } else {
    hint.textContent = n < 2
      ? `Cliquez ${n === 0 ? "le premier" : "le second"} point de la ligne.`
      : "Ligne tracée — la flèche verte indique le sens « entrée ».";
  }
  $("clear-points-btn").style.display = n ? "inline-block" : "none";
  $("flip-direction-btn").style.display = isLineType(type) && n === 2 ? "inline-block" : "none";

  const ready = form.cam_name.value.trim() && currentSource() && pointsComplete() && editor.frameWidth;
  $("save-btn").disabled = !ready;
  if (!currentSource()) $("save-hint").textContent = "Il manque l'adresse de la caméra.";
  else if (!editor.frameWidth) $("save-hint").textContent = "Testez la caméra pour tracer la ligne.";
  else if (!pointsComplete()) $("save-hint").textContent = "Tracez la ligne sur l'image.";
  else if (!form.cam_name.value.trim()) $("save-hint").textContent = "Donnez un nom à la caméra.";
  else $("save-hint").textContent = "";
  redraw();
}

form.cam_name.addEventListener("input", updateEditorState);

canvas.addEventListener("click", (e) => {
  if (!editor.previewReady) return;
  const rect = canvas.getBoundingClientRect();
  const x = ((e.clientX - rect.left) / rect.width) * canvas.width;
  const y = ((e.clientY - rect.top) / rect.height) * canvas.height;
  const max = isLineType(configType()) ? 2 : MAX_ZONE_POINTS;
  if (editor.points.length >= max) editor.points = [];
  editor.points.push({ x, y });
  updateEditorState();
});

$("clear-points-btn").addEventListener("click", () => {
  editor.points = [];
  updateEditorState();
});

$("flip-direction-btn").addEventListener("click", () => {
  if (editor.points.length === 2) editor.points = [editor.points[1], editor.points[0]];
  updateEditorState();
});

form.config_type.addEventListener("change", () => {
  editor.points = []; // point count/meaning differs per type
  updateEditorState();
});

function buildConfig() {
  const type = configType();
  const round = (p) => ({ x: Math.round(p.x), y: Math.round(p.y) });
  const base = { type, frame_width: editor.frameWidth, frame_height: editor.frameHeight };
  if (type === "zone_occupancy") return { ...base, points: editor.points.map(round) };
  return { ...base, p1: round(editor.points[0]), p2: round(editor.points[1]) };
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if ($("save-btn").disabled) return;
  const body = { name: form.cam_name.value.trim(), source: currentSource(), config: buildConfig() };
  const isEdit = Boolean(editor.id);
  $("save-btn").disabled = true;
  $("save-hint").textContent = "Enregistrement…";
  try {
    const res = await fetch(isEdit ? `/api/instances/${editor.id}` : "/api/instances", {
      method: isEdit ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await res.text());
    if (isEdit) {
      // Same id, new pipeline: reopen its video so the new line shows.
      const card = cards.get(editor.id);
      if (card) card.el.querySelector("img").src = `/api/instances/${editor.id}/stream?t=${Date.now()}`;
    }
    closeEditor();
    refreshInstances();
  } catch (err) {
    $("save-hint").textContent = `Échec de l'enregistrement : ${err.message}`;
    $("save-btn").disabled = false;
  }
});

// --- Start ---------------------------------------------------------------------------------

loadIdentity();
refreshInstances();
refreshTrainState();
setInterval(refreshInstances, INSTANCES_POLL_MS);
setInterval(refreshTrainState, TRAIN_POLL_MS);
