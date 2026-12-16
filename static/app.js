const EQ_FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const EQ_LABELS = ["32", "64", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"];
const EQ_PRESETS = {
  flat: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  cinema: [5, 4, 2, 0, -1, 0, 2, 3.5, 4, 3],
  bass: [7, 6, 4.5, 2, 0, 0, 0, 1, 1.5, 1],
  vocal: [-2, -1.5, 0, 1.5, 3, 4, 3.5, 2.5, 1, 0],
  electronic: [5, 4, 1.5, -1, -2, 0, 2, 4, 5, 4],
  night: [-3, -1, 1, 2, 2, 1.5, 1, 0, -1.5, -3],
};

const state = {
  queue: [],
  queueIndex: -1,
  shuffle: false,
  repeat: false,
  currentTrack: null,
  currentPlaylist: null,
  lyrics: {
    track_key: "",
    lrc_text: "",
    plain_text: "",
    lines: [],
    is_synced: false,
    offset_ms: 0,
    source: "none",
  },
  tapSync: {
    active: false,
    lines: [],
    index: 0,
    stamped: [],
  },
  localTracks: [],
  savedPlaylists: [],
  openSavedPlaylist: null,
  pendingPlaylistTrack: null,
  trackInfo: null,
  slicePreviewEnd: null,
  customSlots: {},
  fx: {
    eqOn: true,
    smoothMode: false,
    preset: "flat",
    gains: [...EQ_PRESETS.flat],
    preampDb: 0,
    pan: 0,
    speed: 1.0,
    compressor: false,
    compThresh: -18,
    compRatio: 3,
    compKnee: 12,
    compAttackMs: 10,
    compReleaseMs: 180,
    compMakeupDb: 2,
    limiterOn: true,
    limiterCeiling: -0.5,
    sleepHandle: null,
    sleepUntil: 0,
  },
  audioCtx: null,
  dsp: null,
};

const el = (id) => document.getElementById(id);
const audio = el("audio-el");

function fmtTime(sec) {
  if (!sec || !Number.isFinite(sec)) return "0:00";
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function fmtLrcMs(ms) {
  const csTotal = Math.max(0, Math.round(ms / 10));
  const mm = Math.floor(csTotal / 6000);
  const ss = Math.floor((csTotal % 6000) / 100);
  const cs = csTotal % 100;
  return `[${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}.${String(cs).padStart(2, "0")}]`;
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = body.detail || JSON.stringify(body);
    } catch {}
    throw new Error(msg);
  }
  return res.json();
}

function switchView(name) {
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === name);
  });
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${name}`);
  });
  if (name === "local") loadLocalLibrary();
  if (name === "downloads") refreshDownloads();
  if (name === "ytm-lib") loadYtmLibrary();
  if (name === "apple-lib") loadAppleLibrary();
  if (name === "saved") loadSavedPlaylists();
  if (name === "queue") renderQueue();
  if (name === "settings") loadSettings();
}

function switchStudioTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((t) => t.classList.toggle("active", t.dataset.ltab === tabName));
  document.querySelectorAll(".ltab").forEach((p) => p.classList.toggle("active", p.id === `ltab-${tabName}`));
}

document.querySelectorAll(".nav-btn").forEach((b) => {
  b.addEventListener("click", () => switchView(b.dataset.view));
});
document.querySelectorAll(".tab-btn").forEach((b) => {
  b.addEventListener("click", () => switchStudioTab(b.dataset.ltab));
});
el("np-fx-btn").onclick = () => switchStudioTab("fx");

function trackThumb(t) {
  if (t.thumbnail_url) return t.thumbnail_url;
  if (t.local_path && t.id) return `/api/local/cover/${encodeURIComponent(t.id)}`;
  return "";
}

function sourceLabel(kind) {
  const map = { ytm: "YTM", sc: "SC", bc: "BANDCAMP", sp: "SPOTIFY", am: "APPLE", yt: "YT", local: "LOCAL" };
  return map[kind] || (kind || "AUDIO").toUpperCase();
}

function syncPlayingHighlight() {
  const curId = state.currentTrack ? String(state.currentTrack.id || "") : "";
  document.querySelectorAll(".track-row[data-track-id]").forEach((row) => {
    const inQueue = row.parentElement && row.parentElement.id === "q-list";
    if (inQueue) {
      const idx = Number(row.dataset.queueIdx);
      const isPlaying = Boolean(state.currentTrack && idx === state.queueIndex);
      row.classList.toggle("playing", isPlaying);
    } else {
      const match = Boolean(curId && row.dataset.trackId === curId);
      row.classList.toggle("playing", match);
    }
  });
}

function renderTrackList(container, tracks, opts = {}) {
  container.innerHTML = "";
  if (!tracks || !tracks.length) {
    container.innerHTML = `<div class="empty-hint"></div>`;
    container.firstElementChild.textContent = opts.emptyText || "No tracks found.";
    return;
  }

  tracks.forEach((t, idx) => {
    const row = document.createElement("div");
    row.className = "track-row";
    row.dataset.trackId = String(t.id || "");
    row.dataset.queueIdx = String(idx);

    const img = document.createElement("img");
    img.className = "thumb";
    const src = trackThumb(t);
    if (src) img.src = src;
    img.onerror = () => { img.style.visibility = "hidden"; };

    const main = document.createElement("div");
    main.className = "t-main";
    main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
    main.querySelector(".t-title").textContent = t.title;
    main.querySelector(".t-sub").textContent = [t.artist, t.album].filter(Boolean).join(" • ");

    const badges = document.createElement("div");
    badges.className = "row-gap";
    if (t.source_kind && t.source_kind !== "local") {
      const sb = document.createElement("span");
      sb.className = "pill";
      sb.textContent = sourceLabel(t.source_kind);
      badges.appendChild(sb);
    }
    if (t.local_path) {
      const b = document.createElement("span");
      b.className = "pill good";
      b.textContent = (t.format || "LOCAL").toUpperCase();
      badges.appendChild(b);
    }
    if (t.lrc_path) {
      const b = document.createElement("span");
      b.className = "pill cyan";
      b.textContent = "LRC";
      badges.appendChild(b);
    }
    const durSpan = document.createElement("span");
    durSpan.className = "muted small";
    durSpan.textContent = fmtTime(t.duration_sec);
    badges.appendChild(durSpan);

    const actions = document.createElement("div");
    actions.className = "row-gap";

    const playBtn = document.createElement("button");
    playBtn.className = "btn small primary";
    playBtn.textContent = "Play";
    playBtn.onclick = () => playTrackFromList(tracks, idx);
    actions.appendChild(playBtn);

    const qBtn = document.createElement("button");
    qBtn.className = "btn small";
    qBtn.textContent = "+Q";
    qBtn.title = "Add to Queue";
    qBtn.onclick = () => addToQueue(t);
    actions.appendChild(qBtn);

    const plBtn = document.createElement("button");
    plBtn.className = "btn small";
    plBtn.textContent = "+PL";
    plBtn.title = "Add to Mixed Playlist";
    plBtn.onclick = () => openPlaylistPicker(t);
    actions.appendChild(plBtn);

    if (opts.onMoveUp && idx > 0) {
      const upBtn = document.createElement("button");
      upBtn.className = "btn small";
      upBtn.textContent = "↑";
      upBtn.title = "Move Up";
      upBtn.onclick = () => opts.onMoveUp(idx);
      actions.appendChild(upBtn);
    }
    if (opts.onMoveDown && idx < tracks.length - 1) {
      const dnBtn = document.createElement("button");
      dnBtn.className = "btn small";
      dnBtn.textContent = "↓";
      dnBtn.title = "Move Down";
      dnBtn.onclick = () => opts.onMoveDown(idx);
      actions.appendChild(dnBtn);
    }
    if (opts.onRemove) {
      const rmBtn = document.createElement("button");
      rmBtn.className = "btn small danger";
      rmBtn.textContent = "×";
      rmBtn.title = "Remove";
      rmBtn.onclick = () => opts.onRemove(idx);
      actions.appendChild(rmBtn);
    }

    if (t.video_id || t.source_url || t.source_kind === "sp" || t.source_kind === "am") {
      const dlBtn = document.createElement("button");
      dlBtn.className = "btn small accent";
      dlBtn.textContent = t.local_path ? "Re-save" : "VLC Save";
      dlBtn.onclick = () => queueSingleDownload(t);
      actions.appendChild(dlBtn);
    }

    row.append(img, main, badges, actions);
    container.appendChild(row);
  });
  syncPlayingHighlight();
}

function renderArtistList(container, items) {
  container.innerHTML = "";
  if (!items.length) {
    container.innerHTML = `<div class="empty-hint">No artists found.</div>`;
    return;
  }
  items.forEach((a) => {
    const row = document.createElement("div");
    row.className = "track-row";
    const img = document.createElement("img");
    img.className = "thumb round";
    if (a.thumbnail_url) img.src = a.thumbnail_url;
    const main = document.createElement("div");
    main.className = "t-main";
    main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
    main.querySelector(".t-title").textContent = a.name;
    main.querySelector(".t-sub").textContent = a.subtitle || "Artist";
    const openBtn = document.createElement("button");
    openBtn.className = "btn small primary";
    openBtn.textContent = "View Artist";
    openBtn.onclick = () => loadArtist(a.id, a.source_kind || "ytm");
    row.append(img, main, document.createElement("div"), openBtn);
    container.appendChild(row);
  });
}

function renderCollectionList(container, items) {
  container.innerHTML = "";
  if (!items.length) {
    container.innerHTML = `<div class="empty-hint">Nothing found.</div>`;
    return;
  }
  items.forEach((c) => {
    const row = document.createElement("div");
    row.className = "track-row";
    const img = document.createElement("img");
    img.className = "thumb";
    if (c.thumbnail_url) img.src = c.thumbnail_url;
    const main = document.createElement("div");
    main.className = "t-main";
    main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
    main.querySelector(".t-title").textContent = c.title;
    main.querySelector(".t-sub").textContent = [c.author, c.count ? `${c.count} items` : ""].filter(Boolean).join(" • ");
    const openBtn = document.createElement("button");
    openBtn.className = "btn small primary";
    openBtn.textContent = "Open";
    openBtn.onclick = () => loadPlaylist(c.id);
    row.append(img, main, document.createElement("div"), openBtn);
    container.appendChild(row);
  });
}

async function loadArtist(id, source = "ytm") {
  switchView("artist");
  el("artist-hero").innerHTML = `<div class="muted">Loading artist...</div>`;
  el("artist-content").innerHTML = "";
  try {
    const data = await api(`/api/artist?id=${encodeURIComponent(id)}&source=${encodeURIComponent(source)}`);
    const hero = el("artist-hero");
    hero.innerHTML = `
      <img src="" alt="" />
      <div style="flex:1;min-width:0">
        <h1></h1>
        <div class="muted small" id="art-sub"></div>
        <div class="row-gap" style="margin-top:10px">
          <button id="art-play-top" class="btn small primary">Play Top Songs</button>
          <button id="art-save-top" class="btn small accent">Save Top Songs for VLC</button>
        </div>
      </div>
    `;
    const img = hero.querySelector("img");
    if (data.thumbnail_url) img.src = data.thumbnail_url;
    hero.querySelector("h1").textContent = data.name;
    hero.querySelector("#art-sub").textContent = data.subscribers || "";

    el("art-play-top").onclick = () => {
      if (data.top_songs?.length) playTrackFromList(data.top_songs, 0);
    };
    el("art-save-top").onclick = async () => {
      if (!data.top_songs?.length) return;
      await api("/api/download/playlist", {
        method: "POST",
        body: JSON.stringify({ playlist_name: `${data.name} - Top Songs`, tracks: data.top_songs }),
      });
      switchView("downloads");
    };

    const box = el("artist-content");
    box.innerHTML = "";

    if (data.top_songs?.length) {
      const h = document.createElement("h2");
      h.textContent = "Top Songs";
      box.appendChild(h);
      const list = document.createElement("div");
      list.className = "track-list";
      renderTrackList(list, data.top_songs);
      box.appendChild(list);
    }

    const releases = [...(data.albums || []), ...(data.singles || [])];
    if (releases.length) {
      const h2 = document.createElement("h2");
      h2.textContent = "Albums & Singles";
      box.appendChild(h2);
      const grid = document.createElement("div");
      grid.className = "album-grid";
      releases.forEach((al) => {
        const card = document.createElement("div");
        card.className = "album-card";
        card.innerHTML = `<img src="" alt="" /><div class="a-title"></div><div class="a-meta"></div>`;
        if (al.thumbnail_url) card.querySelector("img").src = al.thumbnail_url;
        card.querySelector(".a-title").textContent = al.title;
        card.querySelector(".a-meta").textContent = [al.type, al.year].filter(Boolean).join(" • ");
        card.onclick = () => loadPlaylist(al.id);
        grid.appendChild(card);
      });
      box.appendChild(grid);
    }
  } catch (err) {
    el("artist-hero").innerHTML = `<div class="muted"></div>`;
    el("artist-hero").firstElementChild.textContent = `Error loading artist: ${err.message}`;
  }
}

/* Web Audio API DSP Graph, EQ Slots, Glue Compressor, Limiter & Spectrum */
function initAudioDsp() {
  if (state.audioCtx) return;
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return;

  const ctx = new AudioCtx();
  const srcNode = ctx.createMediaElementSource(audio);
  const preamp = ctx.createGain();
  const filters = EQ_FREQS.map((freq, idx) => {
    const f = ctx.createBiquadFilter();
    f.type = idx === 0 ? "lowshelf" : idx === EQ_FREQS.length - 1 ? "highshelf" : "peaking";
    f.frequency.value = freq;
    f.Q.value = 1.4;
    f.gain.value = state.fx.eqOn ? state.fx.gains[idx] : 0;
    return f;
  });

  const glueComp = ctx.createDynamicsCompressor();
  const compBypassGain = ctx.createGain();
  const compActiveGain = ctx.createGain();
  const makeupGain = ctx.createGain();

  const limiter = ctx.createDynamicsCompressor();
  limiter.knee.value = 0;
  limiter.ratio.value = 20;
  limiter.attack.value = 0.001;
  limiter.release.value = 0.05;
  const limBypassGain = ctx.createGain();
  const limActiveGain = ctx.createGain();
  const postCompSum = ctx.createGain();

  const panner = ctx.createStereoPanner();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 256;

  srcNode.connect(preamp);
  let node = preamp;
  filters.forEach((f) => {
    node.connect(f);
    node = f;
  });

  // Glue Compressor stage (dry vs wet+makeup)
  node.connect(compBypassGain);
  node.connect(glueComp);
  glueComp.connect(makeupGain);
  makeupGain.connect(compActiveGain);
  compBypassGain.connect(postCompSum);
  compActiveGain.connect(postCompSum);

  // Brickwall Limiter stage (dry vs wet)
  postCompSum.connect(limBypassGain);
  postCompSum.connect(limiter);
  limiter.connect(limActiveGain);
  limBypassGain.connect(panner);
  limActiveGain.connect(panner);

  panner.connect(analyser);
  analyser.connect(ctx.destination);

  state.audioCtx = ctx;
  state.dsp = {
    preamp, filters, glueComp, compBypassGain, compActiveGain, makeupGain,
    limiter, limBypassGain, limActiveGain, panner, analyser,
  };
  applyFxParams();
  drawSpectrumLoop();
}

function applyFxParams() {
  if (state.dsp) {
    const {
      preamp, filters, glueComp, compBypassGain, compActiveGain, makeupGain,
      limiter, limBypassGain, limActiveGain, panner,
    } = state.dsp;
    preamp.gain.value = Math.pow(10, state.fx.preampDb / 20);
    filters.forEach((f, i) => {
      f.gain.value = state.fx.eqOn ? state.fx.gains[i] : 0;
    });
    glueComp.threshold.value = state.fx.compThresh;
    glueComp.ratio.value = state.fx.compRatio;
    glueComp.knee.value = state.fx.compKnee;
    glueComp.attack.value = state.fx.compAttackMs / 1000;
    glueComp.release.value = state.fx.compReleaseMs / 1000;
    makeupGain.gain.value = Math.pow(10, state.fx.compMakeupDb / 20);
    compActiveGain.gain.value = state.fx.compressor ? 1 : 0;
    compBypassGain.gain.value = state.fx.compressor ? 0 : 1;

    limiter.threshold.value = state.fx.limiterCeiling;
    limActiveGain.gain.value = state.fx.limiterOn ? 1 : 0;
    limBypassGain.gain.value = state.fx.limiterOn ? 0 : 1;

    panner.pan.value = state.fx.pan;
  }
  audio.playbackRate = state.fx.speed;
  drawDynamicsCurve(0);
  try {
    localStorage.setItem("ytm_local_fx", JSON.stringify({
      eqOn: state.fx.eqOn,
      smoothMode: state.fx.smoothMode,
      preset: state.fx.preset,
      gains: state.fx.gains,
      preampDb: state.fx.preampDb,
      pan: state.fx.pan,
      speed: state.fx.speed,
      compressor: state.fx.compressor,
      compThresh: state.fx.compThresh,
      compRatio: state.fx.compRatio,
      compKnee: state.fx.compKnee,
      compAttackMs: state.fx.compAttackMs,
      compReleaseMs: state.fx.compReleaseMs,
      compMakeupDb: state.fx.compMakeupDb,
      limiterOn: state.fx.limiterOn,
      limiterCeiling: state.fx.limiterCeiling,
    }));
  } catch {}
}

function loadCustomSlots() {
  try {
    state.customSlots = JSON.parse(localStorage.getItem("ytm_local_eq_slots") || "{}") || {};
  } catch {
    state.customSlots = {};
  }
}

function saveCustomSlots() {
  localStorage.setItem("ytm_local_eq_slots", JSON.stringify(state.customSlots));
}

function refreshPresetDropdown() {
  const grp = el("fx-custom-group");
  grp.innerHTML = "";
  Object.keys(state.customSlots).sort().forEach((name) => {
    const opt = document.createElement("option");
    opt.value = `slot:${name}`;
    opt.textContent = name;
    grp.appendChild(opt);
  });
  el("fx-preset").value = state.fx.preset;
  el("fx-del-preset").classList.toggle("hidden", !String(state.fx.preset).startsWith("slot:"));
}

function syncEqSlidersToState() {
  const sliders = el("fx-eq-bands").querySelectorAll("input[type='range']");
  const labels = el("fx-eq-bands").querySelectorAll(".eq-db");
  sliders.forEach((s, i) => {
    s.value = String(state.fx.gains[i]);
    labels[i].textContent = `${state.fx.gains[i] >= 0 ? "+" : ""}${state.fx.gains[i]}`;
  });
}

function syncFxControlsToState() {
  el("fx-eq-on").checked = state.fx.eqOn;
  el("fx-smooth-btn").textContent = state.fx.smoothMode ? "Mode: Smooth (Bell)" : "Mode: Per-Band";
  el("fx-smooth-btn").classList.toggle("accent", state.fx.smoothMode);
  el("fx-preamp").value = String(state.fx.preampDb);
  el("fx-preamp-val").textContent = `${state.fx.preampDb} dB`;
  el("fx-pan").value = String(state.fx.pan);
  el("fx-pan-val").textContent = Math.abs(state.fx.pan) < 0.01 ? "Center" : state.fx.pan.toFixed(2);
  el("fx-speed").value = String(state.fx.speed);
  el("fx-speed-val").textContent = `${state.fx.speed.toFixed(2)}x`;
  el("fx-comp").checked = state.fx.compressor;
  el("fx-limiter").checked = state.fx.limiterOn;
  el("fx-cthr").value = String(state.fx.compThresh);
  el("fx-cthr-val").textContent = `${state.fx.compThresh} dB`;
  el("fx-crat").value = String(state.fx.compRatio);
  el("fx-crat-val").textContent = `${state.fx.compRatio.toFixed(1)}:1`;
  el("fx-cknee").value = String(state.fx.compKnee);
  el("fx-cknee-val").textContent = `${state.fx.compKnee} dB`;
  el("fx-cmake").value = String(state.fx.compMakeupDb);
  el("fx-cmake-val").textContent = `+${state.fx.compMakeupDb.toFixed(1)} dB`;
  el("fx-catk").value = String(state.fx.compAttackMs);
  el("fx-catk-val").textContent = `${state.fx.compAttackMs} ms`;
  el("fx-crel").value = String(state.fx.compReleaseMs);
  el("fx-crel-val").textContent = `${state.fx.compReleaseMs} ms`;
  el("fx-lceil").value = String(state.fx.limiterCeiling);
  el("fx-lceil-val").textContent = `${state.fx.limiterCeiling.toFixed(1)} dB`;
}

function buildEqUi() {
  loadCustomSlots();
  const saved = localStorage.getItem("ytm_local_fx");
  if (saved) {
    try {
      const p = JSON.parse(saved);
      Object.assign(state.fx, p);
    } catch {}
  }

  const grid = el("fx-eq-bands");
  grid.innerHTML = "";
  EQ_FREQS.forEach((freq, idx) => {
    const wrap = document.createElement("div");
    wrap.className = "eq-band";
    const dbEl = document.createElement("span");
    dbEl.className = "eq-db";
    dbEl.textContent = `${state.fx.gains[idx] >= 0 ? "+" : ""}${state.fx.gains[idx]}`;

    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = "-12";
    slider.max = "12";
    slider.step = "0.5";
    slider.value = String(state.fx.gains[idx]);

    let dragBaseGains = null;
    let dragStartVal = state.fx.gains[idx];
    const captureBase = () => {
      dragBaseGains = [...state.fx.gains];
      dragStartVal = Number(slider.value);
    };
    slider.addEventListener("pointerdown", captureBase);
    slider.addEventListener("keydown", captureBase);
    slider.addEventListener("change", () => { dragBaseGains = null; });

    slider.oninput = () => {
      const newVal = Number(slider.value);
      if (state.fx.smoothMode) {
        const base = dragBaseGains || [...state.fx.gains];
        const origin = dragBaseGains ? dragStartVal : base[idx];
        const delta = newVal - origin;
        for (let k = 0; k < EQ_FREQS.length; k++) {
          const factor = Math.pow(0.5, Math.abs(k - idx));
          const raw = base[k] + delta * factor;
          const clamped = Math.max(-12, Math.min(12, Math.round(raw * 2) / 2));
          state.fx.gains[k] = clamped;
        }
        syncEqSlidersToState();
      } else {
        state.fx.gains[idx] = newVal;
        dbEl.textContent = `${newVal >= 0 ? "+" : ""}${newVal}`;
      }
      state.fx.preset = "custom";
      refreshPresetDropdown();
      applyFxParams();
    };

    const lbl = document.createElement("span");
    lbl.className = "eq-freq";
    lbl.textContent = EQ_LABELS[idx];

    wrap.append(dbEl, slider, lbl);
    grid.appendChild(wrap);
  });

  refreshPresetDropdown();
  syncFxControlsToState();
  drawDynamicsCurve(0);
}

el("fx-smooth-btn").onclick = () => {
  state.fx.smoothMode = !state.fx.smoothMode;
  syncFxControlsToState();
  applyFxParams();
};

el("fx-eq-on").onchange = () => {
  state.fx.eqOn = el("fx-eq-on").checked;
  applyFxParams();
};

el("fx-preset").onchange = () => {
  const name = el("fx-preset").value;
  if (name.startsWith("slot:")) {
    const slotKey = name.slice(5);
    const slot = state.customSlots[slotKey];
    if (!slot) return;
    state.fx.preset = name;
    state.fx.gains = [...slot.gains];
    if (typeof slot.preampDb === "number") state.fx.preampDb = slot.preampDb;
    if (typeof slot.compressor === "boolean") state.fx.compressor = slot.compressor;
    if (typeof slot.compThresh === "number") state.fx.compThresh = slot.compThresh;
    if (typeof slot.compRatio === "number") state.fx.compRatio = slot.compRatio;
    if (typeof slot.compKnee === "number") state.fx.compKnee = slot.compKnee;
    if (typeof slot.compMakeupDb === "number") state.fx.compMakeupDb = slot.compMakeupDb;
    if (typeof slot.limiterOn === "boolean") state.fx.limiterOn = slot.limiterOn;
    if (typeof slot.limiterCeiling === "number") state.fx.limiterCeiling = slot.limiterCeiling;
  } else if (EQ_PRESETS[name]) {
    state.fx.preset = name;
    state.fx.gains = [...EQ_PRESETS[name]];
    if (name === "night") state.fx.compressor = true;
  } else {
    return;
  }
  syncEqSlidersToState();
  syncFxControlsToState();
  refreshPresetDropdown();
  applyFxParams();
};

el("fx-save-preset").onclick = () => {
  const suggested = String(state.fx.preset).startsWith("slot:") ? state.fx.preset.slice(5) : "Punk / Lo-Fi Cut";
  const name = window.prompt("Save EQ & Dynamics settings into custom slot:", suggested);
  if (!name || !name.trim()) return;
  const clean = name.trim();
  state.customSlots[clean] = {
    gains: [...state.fx.gains],
    preampDb: state.fx.preampDb,
    compressor: state.fx.compressor,
    compThresh: state.fx.compThresh,
    compRatio: state.fx.compRatio,
    compKnee: state.fx.compKnee,
    compMakeupDb: state.fx.compMakeupDb,
    limiterOn: state.fx.limiterOn,
    limiterCeiling: state.fx.limiterCeiling,
  };
  saveCustomSlots();
  state.fx.preset = `slot:${clean}`;
  refreshPresetDropdown();
  applyFxParams();
};

el("fx-del-preset").onclick = () => {
  if (!String(state.fx.preset).startsWith("slot:")) return;
  const slotKey = state.fx.preset.slice(5);
  if (!confirm(`Delete preset slot "${slotKey}"?`)) return;
  delete state.customSlots[slotKey];
  saveCustomSlots();
  state.fx.preset = "custom";
  refreshPresetDropdown();
  applyFxParams();
};

el("fx-preamp").oninput = () => {
  state.fx.preampDb = Number(el("fx-preamp").value);
  el("fx-preamp-val").textContent = `${state.fx.preampDb} dB`;
  applyFxParams();
};

el("fx-pan").oninput = () => {
  state.fx.pan = Number(el("fx-pan").value);
  el("fx-pan-val").textContent = Math.abs(state.fx.pan) < 0.01 ? "Center" : state.fx.pan.toFixed(2);
  applyFxParams();
};

el("fx-speed").oninput = () => {
  state.fx.speed = Number(el("fx-speed").value);
  el("fx-speed-val").textContent = `${state.fx.speed.toFixed(2)}x`;
  applyFxParams();
};

el("fx-comp").onchange = () => { state.fx.compressor = el("fx-comp").checked; applyFxParams(); };
el("fx-limiter").onchange = () => { state.fx.limiterOn = el("fx-limiter").checked; applyFxParams(); };
el("fx-cthr").oninput = () => { state.fx.compThresh = Number(el("fx-cthr").value); syncFxControlsToState(); applyFxParams(); };
el("fx-crat").oninput = () => { state.fx.compRatio = Number(el("fx-crat").value); syncFxControlsToState(); applyFxParams(); };
el("fx-cknee").oninput = () => { state.fx.compKnee = Number(el("fx-cknee").value); syncFxControlsToState(); applyFxParams(); };
el("fx-cmake").oninput = () => { state.fx.compMakeupDb = Number(el("fx-cmake").value); syncFxControlsToState(); applyFxParams(); };
el("fx-catk").oninput = () => { state.fx.compAttackMs = Number(el("fx-catk").value); syncFxControlsToState(); applyFxParams(); };
el("fx-crel").oninput = () => { state.fx.compReleaseMs = Number(el("fx-crel").value); syncFxControlsToState(); applyFxParams(); };
el("fx-lceil").oninput = () => { state.fx.limiterCeiling = Number(el("fx-lceil").value); syncFxControlsToState(); applyFxParams(); };

function drawDynamicsCurve(grDb) {
  const canvas = el("fx-comp-canvas");
  if (!canvas) return;
  const c2d = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  const meterW = 24;
  const plotW = w - meterW - 10;

  c2d.clearRect(0, 0, w, h);

  // Grid (-60 to 0 dB)
  c2d.strokeStyle = "#1c2436";
  c2d.lineWidth = 1;
  for (let d = 15; d <= 45; d += 15) {
    const x = (1 - d / 60) * plotW;
    const y = (d / 60) * h;
    c2d.beginPath(); c2d.moveTo(x, 0); c2d.lineTo(x, h); c2d.stroke();
    c2d.beginPath(); c2d.moveTo(0, y); c2d.lineTo(plotW, y); c2d.stroke();
  }

  // 1:1 reference diagonal
  c2d.strokeStyle = "#3b4764";
  c2d.setLineDash([3, 3]);
  c2d.beginPath();
  c2d.moveTo(0, h);
  c2d.lineTo(plotW, 0);
  c2d.stroke();
  c2d.setLineDash([]);

  // Transfer curve
  c2d.strokeStyle = "#00e5ff";
  c2d.lineWidth = 2;
  c2d.beginPath();
  const T = state.fx.compThresh;
  const R = state.fx.compRatio;
  const K = state.fx.compKnee;
  const makeup = state.fx.compressor ? state.fx.compMakeupDb : 0;
  for (let px = 0; px <= plotW; px += 2) {
    const inpDb = -60 + (px / plotW) * 60;
    let outDb = inpDb;
    if (state.fx.compressor) {
      if (K > 0 && 2 * (inpDb - T) > -K && 2 * (inpDb - T) < K) {
        outDb = inpDb + ((1 / R - 1) * Math.pow(inpDb - T + K / 2, 2)) / (2 * K);
      } else if (inpDb > T) {
        outDb = T + (inpDb - T) / R;
      }
      outDb += makeup;
    }
    if (state.fx.limiterOn && outDb > state.fx.limiterCeiling) {
      outDb = state.fx.limiterCeiling;
    }
    outDb = Math.max(-60, Math.min(0, outDb));
    const py = (-outDb / 60) * h;
    if (px === 0) c2d.moveTo(px, py);
    else c2d.lineTo(px, py);
  }
  c2d.stroke();

  // Live GR Meter bar on right
  const mx = plotW + 8;
  c2d.fillStyle = "#161d2e";
  c2d.fillRect(mx, 4, meterW - 4, h - 8);
  const clampedGr = Math.min(20, Math.max(0, Math.abs(grDb)));
  const fillH = (clampedGr / 20) * (h - 8);
  c2d.fillStyle = clampedGr > 8 ? "#f97316" : "#00e5ff";
  c2d.fillRect(mx, 4, meterW - 4, fillH);
  c2d.fillStyle = "#94a3b8";
  c2d.font = "9px sans-serif";
  c2d.fillText("GR", mx + 3, h - 7);
}

el("fx-sleep").onchange = () => {
  if (state.fx.sleepHandle) {
    clearInterval(state.fx.sleepHandle);
    state.fx.sleepHandle = null;
  }
  const mins = Number(el("fx-sleep").value);
  if (!mins) {
    el("fx-sleep-status").textContent = "";
    return;
  }
  state.fx.sleepUntil = Date.now() + mins * 60000;
  state.fx.sleepHandle = setInterval(() => {
    const rem = Math.max(0, state.fx.sleepUntil - Date.now());
    if (rem <= 0) {
      audio.pause();
      clearInterval(state.fx.sleepHandle);
      state.fx.sleepHandle = null;
      el("fx-sleep").value = "0";
      el("fx-sleep-status").textContent = "Sleep timer paused playback.";
    } else {
      el("fx-sleep-status").textContent = `Pauses in ${fmtTime(rem / 1000)}`;
    }
  }, 1000);
};

function drawSpectrumLoop() {
  const canvas = el("fx-spectrum");
  const c2d = canvas.getContext("2d");
  const analyser = state.dsp?.analyser;
  const bins = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;

  function tick() {
    requestAnimationFrame(tick);
    if (!analyser || !bins) return;
    analyser.getByteFrequencyData(bins);
    c2d.clearRect(0, 0, canvas.width, canvas.height);
    const bars = 44;
    const gap = 2;
    const bw = (canvas.width - gap * (bars - 1)) / bars;
    for (let i = 0; i < bars; i++) {
      const val = bins[i] / 255;
      const h = Math.max(2, val * (canvas.height - 6));
      c2d.fillStyle = `rgba(0, 229, 255, ${0.35 + val * 0.65})`;
      c2d.fillRect(i * (bw + gap), canvas.height - h, bw, h);
    }
    if (state.dsp) {
      const gr = (state.fx.compressor ? (state.dsp.glueComp.reduction || 0) : 0)
        + (state.fx.limiterOn ? (state.dsp.limiter.reduction || 0) : 0);
      el("fx-gr-readout").textContent = `GR: ${gr.toFixed(1)} dB`;
      drawDynamicsCurve(gr);
    }
  }
  requestAnimationFrame(tick);
}

/* Playback & Persistent Queue */
function persistQueue() {
  try {
    localStorage.setItem("ytm_local_queue", JSON.stringify({
      queue: state.queue,
      queueIndex: state.queueIndex,
    }));
  } catch {}
}

function restoreQueue() {
  try {
    const raw = localStorage.getItem("ytm_local_queue");
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed.queue) && parsed.queue.length) {
      state.queue = parsed.queue;
      state.queueIndex = Math.min(Math.max(0, Number(parsed.queueIndex) || 0), state.queue.length - 1);
      updateQueueBadge();
      const trk = state.queue[state.queueIndex];
      if (trk) {
        state.currentTrack = trk;
        el("np-title").textContent = trk.title;
        el("np-artist").textContent = trk.artist;
        const thumb = trackThumb(trk);
        if (thumb) {
          el("np-art").src = thumb;
          el("np-art").style.visibility = "visible";
        }
      }
    }
  } catch {}
}

function playTrackFromList(tracks, idx) {
  state.queue = tracks.map((x) => ({ ...x }));
  state.queueIndex = idx;
  persistQueue();
  updateQueueBadge();
  startTrack(state.queue[idx]);
}

function addToQueue(track) {
  state.queue.push({ ...track });
  if (state.queueIndex === -1) {
    state.queueIndex = 0;
    persistQueue();
    startTrack(state.queue[0]);
  } else {
    persistQueue();
  }
  updateQueueBadge();
}

function updateQueueBadge() {
  const b = el("q-badge");
  if (state.queue.length > 0) {
    b.textContent = String(state.queue.length);
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
}

function renderQueue() {
  renderTrackList(el("q-list"), state.queue, {
    emptyText: "Queue is empty.",
    onMoveUp: (i) => {
      [state.queue[i - 1], state.queue[i]] = [state.queue[i], state.queue[i - 1]];
      if (state.queueIndex === i) state.queueIndex = i - 1;
      else if (state.queueIndex === i - 1) state.queueIndex = i;
      persistQueue();
      renderQueue();
    },
    onMoveDown: (i) => {
      [state.queue[i + 1], state.queue[i]] = [state.queue[i], state.queue[i + 1]];
      if (state.queueIndex === i) state.queueIndex = i + 1;
      else if (state.queueIndex === i + 1) state.queueIndex = i;
      persistQueue();
      renderQueue();
    },
    onRemove: (i) => {
      state.queue.splice(i, 1);
      if (i < state.queueIndex) {
        state.queueIndex -= 1;
      } else if (i === state.queueIndex) {
        state.queueIndex = Math.min(state.queueIndex, state.queue.length - 1);
      }
      persistQueue();
      updateQueueBadge();
      renderQueue();
    },
  });
}

el("q-clear-btn").onclick = () => {
  state.queue = [];
  state.queueIndex = -1;
  persistQueue();
  updateQueueBadge();
  renderQueue();
};

el("q-save-pl-btn").onclick = async () => {
  if (!state.queue.length) return alert("Queue is empty.");
  const name = window.prompt("Name for this Saved Mixed Playlist:", "My Mixed Playlist");
  if (!name || !name.trim()) return;
  const pl = await api("/api/saved_playlists", {
    method: "POST",
    body: JSON.stringify({ name: name.trim(), tracks: state.queue }),
  });
  openSavedPlaylist(pl.id);
};

el("q-sync-vlc-btn").onclick = async () => {
  if (!state.queue.length) return alert("Queue is empty.");
  const name = window.prompt("VLC Folder / .m3u8 Playlist Name:", "Mixed Queue");
  if (!name || !name.trim()) return;
  await api("/api/download/playlist", {
    method: "POST",
    body: JSON.stringify({ playlist_name: name.trim(), tracks: state.queue }),
  });
  switchView("downloads");
};

/* Saved Mixed Playlists */
async function loadSavedPlaylists() {
  state.openSavedPlaylist = null;
  el("saved-title").textContent = "Saved Mixed Playlists";
  el("saved-subtitle").textContent = "Cross-source playlists persisted in SQLite — mix YTM, Spotify, SoundCloud, Bandcamp & local tracks.";
  el("saved-actions").innerHTML = `<button id="saved-new-btn" class="btn primary">+ New Playlist</button>`;
  el("saved-new-btn").onclick = async () => {
    const name = window.prompt("New Mixed Playlist name:", "Mixed Tape");
    if (!name || !name.trim()) return;
    const created = await api("/api/saved_playlists", {
      method: "POST",
      body: JSON.stringify({ name: name.trim(), tracks: [] }),
    });
    openSavedPlaylist(created.id);
  };

  const data = await api("/api/saved_playlists");
  state.savedPlaylists = data.playlists || [];
  const box = el("saved-content");
  box.innerHTML = "";
  if (!state.savedPlaylists.length) {
    box.innerHTML = `<div class="empty-hint">No saved mixed playlists yet. Click <strong>+PL</strong> on any track or <strong>Save as Mixed Playlist</strong> in the Queue tab.</div>`;
    return;
  }
  state.savedPlaylists.forEach((pl) => {
    const row = document.createElement("div");
    row.className = "track-row";

    const mosaic = document.createElement("div");
    mosaic.className = "mosaic";
    (pl.thumbs || []).slice(0, 4).forEach((u) => {
      const im = document.createElement("img");
      im.src = u;
      mosaic.appendChild(im);
    });

    const main = document.createElement("div");
    main.className = "t-main";
    main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
    main.querySelector(".t-title").textContent = pl.name;
    main.querySelector(".t-sub").textContent = `${pl.track_count} tracks`;

    const badges = document.createElement("div");
    badges.className = "row-gap";
    (pl.sources || []).forEach((s) => {
      const sp = document.createElement("span");
      sp.className = "pill";
      sp.textContent = sourceLabel(s);
      badges.appendChild(sp);
    });

    const acts = document.createElement("div");
    acts.className = "row-gap";
    const openBtn = document.createElement("button");
    openBtn.className = "btn small primary";
    openBtn.textContent = "Open";
    openBtn.onclick = () => openSavedPlaylist(pl.id);
    const syncBtn = document.createElement("button");
    syncBtn.className = "btn small accent";
    syncBtn.textContent = "Sync VLC";
    syncBtn.onclick = async () => {
      await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}/sync`, { method: "POST" });
      switchView("downloads");
    };
    const delBtn = document.createElement("button");
    delBtn.className = "btn small danger";
    delBtn.textContent = "Delete";
    delBtn.onclick = async () => {
      if (!confirm(`Delete "${pl.name}"?`)) return;
      await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}`, { method: "DELETE" });
      loadSavedPlaylists();
    };
    acts.append(openBtn, syncBtn, delBtn);
    row.append(mosaic, main, badges, acts);
    box.appendChild(row);
  });
}

async function openSavedPlaylist(pid) {
  switchView("saved");
  const pl = await api(`/api/saved_playlists/${encodeURIComponent(pid)}`);
  state.openSavedPlaylist = pl;
  el("saved-title").textContent = pl.name;
  el("saved-subtitle").textContent = `${pl.tracks.length} tracks • Saved cross-source playlist`;

  const acts = el("saved-actions");
  acts.innerHTML = `
    <button id="sv-back" class="btn">← All Playlists</button>
    <button id="sv-play" class="btn primary">Play All</button>
    <button id="sv-queue" class="btn">Load Queue</button>
    <button id="sv-sync" class="btn accent">Sync to VLC (+ .m3u8)</button>
    <button id="sv-rename" class="btn">Rename</button>
  `;
  el("sv-back").onclick = loadSavedPlaylists;
  el("sv-play").onclick = () => {
    if (pl.tracks.length) playTrackFromList(pl.tracks, 0);
  };
  el("sv-queue").onclick = () => {
    state.queue = pl.tracks.map((x) => ({ ...x }));
    state.queueIndex = state.queue.length ? 0 : -1;
    persistQueue();
    updateQueueBadge();
    switchView("queue");
  };
  el("sv-sync").onclick = async () => {
    if (!pl.tracks.length) return;
    await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}/sync`, { method: "POST" });
    switchView("downloads");
  };
  el("sv-rename").onclick = async () => {
    const newName = window.prompt("Rename playlist:", pl.name);
    if (!newName || !newName.trim()) return;
    await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ name: newName.trim() }),
    });
    openSavedPlaylist(pl.id);
  };

  const renderInner = () => {
    renderTrackList(el("saved-content"), pl.tracks, {
      emptyText: "Empty playlist. Click +PL on any track across Search, Artist, or Local Library to add it here.",
      onMoveUp: async (idx) => {
        [pl.tracks[idx - 1], pl.tracks[idx]] = [pl.tracks[idx], pl.tracks[idx - 1]];
        await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ tracks: pl.tracks }),
        });
        renderInner();
      },
      onMoveDown: async (idx) => {
        [pl.tracks[idx + 1], pl.tracks[idx]] = [pl.tracks[idx], pl.tracks[idx + 1]];
        await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ tracks: pl.tracks }),
        });
        renderInner();
      },
      onRemove: async (idx) => {
        const updated = await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}/tracks/${idx}`, { method: "DELETE" });
        pl.tracks = updated.tracks;
        el("saved-subtitle").textContent = `${pl.tracks.length} tracks • Saved cross-source playlist`;
        renderInner();
      },
    });
  };
  renderInner();
}

/* +PL Quick Picker Modal */
async function openPlaylistPicker(track) {
  state.pendingPlaylistTrack = { ...track };
  el("pl-modal-title").textContent = `Add "${track.title}" to Mixed Playlist`;
  el("pl-modal-new-name").value = "";
  el("pl-modal").classList.remove("hidden");

  const list = el("pl-modal-list");
  list.innerHTML = `<div class="muted small">Loading playlists...</div>`;
  const data = await api("/api/saved_playlists");
  const pls = data.playlists || [];
  list.innerHTML = "";
  if (!pls.length) {
    list.innerHTML = `<div class="muted small">No saved playlists yet — create one below.</div>`;
    return;
  }
  pls.forEach((pl) => {
    const btn = document.createElement("button");
    btn.className = "btn";
    btn.style.textAlign = "left";
    btn.textContent = `${pl.name} (${pl.track_count} tracks)`;
    btn.onclick = async () => {
      await api(`/api/saved_playlists/${encodeURIComponent(pl.id)}/tracks`, {
        method: "POST",
        body: JSON.stringify({ tracks: [state.pendingPlaylistTrack] }),
      });
      el("pl-modal").classList.add("hidden");
    };
    list.appendChild(btn);
  });
}

el("pl-modal-close").onclick = () => el("pl-modal").classList.add("hidden");
el("pl-modal").addEventListener("click", (e) => {
  if (e.target === el("pl-modal")) el("pl-modal").classList.add("hidden");
});
el("pl-modal-create").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = el("pl-modal-new-name").value.trim();
  if (!name || !state.pendingPlaylistTrack) return;
  await api("/api/saved_playlists", {
    method: "POST",
    body: JSON.stringify({ name, tracks: [state.pendingPlaylistTrack] }),
  });
  el("pl-modal").classList.add("hidden");
});

async function startTrack(track) {
  initAudioDsp();
  if (state.audioCtx && state.audioCtx.state === "suspended") {
    state.audioCtx.resume().catch(() => {});
  }

  state.currentTrack = track;
  state.slicePreviewEnd = null;
  syncPlayingHighlight();
  el("np-title").textContent = track.title;
  el("np-artist").textContent = track.artist;

  const art = el("np-art");
  const thumb = trackThumb(track);
  art.src = thumb || "";
  art.style.visibility = thumb ? "visible" : "hidden";

  const modeBadge = el("np-mode-badge");
  modeBadge.classList.remove("hidden");
  if (track.local_path) {
    modeBadge.textContent = (track.format || "LOCAL").toUpperCase();
    modeBadge.className = "pill good";
    audio.src = `/api/local/audio/${encodeURIComponent(track.id)}`;
  } else {
    modeBadge.textContent = sourceLabel(track.source_kind);
    modeBadge.className = "pill cyan";
    const qs = new URLSearchParams({
      video_id: track.video_id || "",
      source_url: track.source_url || "",
      source_kind: track.source_kind || "",
      match_query: track.match_query || `${track.artist} - ${track.title}`,
      duration_sec: String(track.duration_sec || 0),
    });
    audio.src = `/api/stream_track?${qs.toString()}`;
  }
  audio.playbackRate = state.fx.speed;

  const dlBtn = el("np-dl-btn");
  if ((track.video_id || track.source_url || track.source_kind === "sp" || track.source_kind === "am") && !track.local_path) {
    dlBtn.classList.remove("hidden");
    dlBtn.onclick = () => queueSingleDownload(track);
  } else {
    dlBtn.classList.add("hidden");
  }

  try {
    await audio.play();
    el("btn-play").textContent = "❚❚";
  } catch (err) {
    console.warn("Playback start:", err);
  }

  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: track.title,
      artist: track.artist,
      album: track.album || "",
      artwork: thumb ? [{ src: thumb, sizes: "512x512" }] : [],
    });
  }

  loadLyricsForCurrent(false);
  loadTrackAndArtistInfo();
}

function nextTrack() {
  if (!state.queue.length) return;
  if (state.shuffle) {
    state.queueIndex = Math.floor(Math.random() * state.queue.length);
  } else if (state.queueIndex + 1 < state.queue.length) {
    state.queueIndex += 1;
  } else if (state.repeat) {
    state.queueIndex = 0;
  } else {
    return;
  }
  persistQueue();
  startTrack(state.queue[state.queueIndex]);
}

function prevTrack() {
  if (!state.queue.length) return;
  if (audio.currentTime > 3) {
    audio.currentTime = 0;
    return;
  }
  state.queueIndex = state.queueIndex > 0 ? state.queueIndex - 1 : 0;
  persistQueue();
  startTrack(state.queue[state.queueIndex]);
}

el("btn-play").onclick = () => {
  initAudioDsp();
  if (state.audioCtx && state.audioCtx.state === "suspended") state.audioCtx.resume().catch(() => {});
  if (!audio.src) {
    if (state.queue.length && state.queueIndex >= 0) {
      startTrack(state.queue[state.queueIndex]);
    }
    return;
  }
  if (audio.paused) {
    audio.play();
    el("btn-play").textContent = "❚❚";
  } else {
    audio.pause();
    el("btn-play").textContent = "▶";
  }
};
el("btn-next").onclick = nextTrack;
el("btn-prev").onclick = prevTrack;
el("btn-shuffle").onclick = () => {
  state.shuffle = !state.shuffle;
  el("btn-shuffle").classList.toggle("on", state.shuffle);
};
el("btn-repeat").onclick = () => {
  state.repeat = !state.repeat;
  el("btn-repeat").classList.toggle("on", state.repeat);
};

audio.addEventListener("ended", () => {
  if (state.repeat && state.queue.length <= 1) {
    audio.currentTime = 0;
    audio.play();
  } else {
    nextTrack();
  }
});
audio.addEventListener("play", () => { el("btn-play").textContent = "❚❚"; });
audio.addEventListener("pause", () => { el("btn-play").textContent = "▶"; });

audio.addEventListener("timeupdate", () => {
  const dur = audio.duration || (state.currentTrack ? state.currentTrack.duration_sec : 0) || 0;
  el("time-cur").textContent = fmtTime(audio.currentTime);
  el("time-dur").textContent = fmtTime(dur);
  if (dur > 0 && !el("seek-bar").matches(":active")) {
    el("seek-bar").value = String(Math.floor((audio.currentTime / dur) * 1000));
  }
  if (state.slicePreviewEnd !== null && audio.currentTime >= state.slicePreviewEnd) {
    audio.pause();
    state.slicePreviewEnd = null;
  }
  highlightActiveLyric();
});

el("seek-bar").addEventListener("input", () => {
  const dur = audio.duration || 0;
  if (dur > 0) audio.currentTime = (Number(el("seek-bar").value) / 1000) * dur;
});
el("vol-bar").addEventListener("input", () => {
  audio.volume = Number(el("vol-bar").value);
});

if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("play", () => audio.play());
  navigator.mediaSession.setActionHandler("pause", () => audio.pause());
  navigator.mediaSession.setActionHandler("nexttrack", nextTrack);
  navigator.mediaSession.setActionHandler("previoustrack", prevTrack);
}

/* Search */
el("search-source").addEventListener("change", () => {
  const src = el("search-source").value;
  const f = el("search-filter");
  if (src === "soundcloud" || src === "youtube" || src === "bandcamp") {
    f.value = "songs";
    f.disabled = true;
  } else {
    f.disabled = false;
  }
});

el("search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = el("search-input").value.trim();
  const source = el("search-source").value;
  const filter = el("search-filter").value;
  if (!q) return;
  const box = el("search-results");
  box.innerHTML = `<div class="empty-hint"></div>`;
  box.firstElementChild.textContent = `Searching "${q}" on ${source}...`;
  try {
    const data = await api(`/api/search?q=${encodeURIComponent(q)}&source=${encodeURIComponent(source)}&filter=${encodeURIComponent(filter)}`);
    if (data.mode === "url_result") {
      displayLoadedCollection(data.loaded);
      return;
    }
    if (filter === "artists") {
      renderArtistList(box, data.items);
    } else if (filter === "songs" || filter === "videos" || source === "soundcloud" || source === "youtube") {
      renderTrackList(box, data.items);
    } else {
      renderCollectionList(box, data.items);
    }
  } catch (err) {
    box.innerHTML = `<div class="empty-hint"></div>`;
    box.firstElementChild.textContent = `Error: ${err.message}`;
  }
});

/* Playlist / URL */
el("pl-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = el("pl-input").value.trim();
  if (v) loadPlaylist(v);
});

function displayLoadedCollection(data) {
  switchView("playlist");
  state.currentPlaylist = data;
  el("pl-title").textContent = data.title || "Loaded";
  const tCount = (data.tracks || []).length;
  const cCount = (data.collections || []).length;
  el("pl-subtitle").textContent = [tCount ? `${tCount} tracks` : "", cCount ? `${cCount} albums` : ""].filter(Boolean).join(" • ") || "Empty";

  if (cCount > 0) {
    renderCollectionList(el("pl-collections"), data.collections);
  } else {
    el("pl-collections").innerHTML = "";
  }
  if (tCount > 0) {
    renderTrackList(el("pl-tracks"), data.tracks);
    el("pl-sync-all").classList.remove("hidden");
    el("pl-play-all").classList.remove("hidden");
  } else {
    el("pl-tracks").innerHTML = cCount ? "" : `<div class="empty-hint">No tracks found.</div>`;
    el("pl-sync-all").classList.add("hidden");
    el("pl-play-all").classList.add("hidden");
  }
}

async function loadPlaylist(idOrUrl) {
  switchView("playlist");
  el("pl-input").value = idOrUrl;
  el("pl-collections").innerHTML = "";
  el("pl-tracks").innerHTML = `<div class="empty-hint">Loading URL / playlist...</div>`;
  el("pl-sync-all").classList.add("hidden");
  el("pl-play-all").classList.add("hidden");
  try {
    const data = await api(`/api/ytm/playlist?id=${encodeURIComponent(idOrUrl)}`);
    displayLoadedCollection(data);
  } catch (err) {
    el("pl-tracks").innerHTML = `<div class="empty-hint"></div>`;
    el("pl-tracks").firstElementChild.textContent = `Failed: ${err.message}`;
  }
}

el("pl-play-all").onclick = () => {
  if (state.currentPlaylist?.tracks?.length) {
    playTrackFromList(state.currentPlaylist.tracks, 0);
  }
};

el("pl-sync-all").onclick = async () => {
  if (!state.currentPlaylist?.tracks?.length) return;
  await api("/api/download/playlist", {
    method: "POST",
    body: JSON.stringify({
      playlist_name: state.currentPlaylist.title || "Playlist",
      tracks: state.currentPlaylist.tracks,
    }),
  });
  switchView("downloads");
};

/* My YTM Library */
async function loadYtmLibrary() {
  const box = el("ytm-lib-content");
  box.innerHTML = `<div class="empty-hint">Loading your YouTube Music library...</div>`;
  try {
    const data = await api("/api/ytm/library");
    if (!data.authenticated) {
      box.innerHTML = `
        <div class="card">
          <h2>Connect your YouTube Music account</h2>
          <p class="muted">Go to <strong>Settings &amp; Auth</strong> and paste your browser headers from <code>music.youtube.com</code> to browse private playlists &amp; Liked Songs, or use <strong>Playlist / URL</strong> for any public Spotify / Bandcamp / SoundCloud / YTM link.</p>
          <div><button class="btn primary" onclick="switchView('settings')">Open Settings &amp; Auth</button></div>
        </div>
      `;
      return;
    }
    box.innerHTML = "";
    const plHeader = document.createElement("h3");
    plHeader.textContent = "Your Playlists";
    box.appendChild(plHeader);
    const plBox = document.createElement("div");
    plBox.className = "track-list";
    renderCollectionList(plBox, data.playlists);
    box.appendChild(plBox);

    const lkHeader = document.createElement("h3");
    lkHeader.textContent = "Liked Songs";
    lkHeader.style.marginTop = "20px";
    box.appendChild(lkHeader);
    const lkBox = document.createElement("div");
    lkBox.className = "track-list";
    renderTrackList(lkBox, data.liked);
    box.appendChild(lkBox);
  } catch (err) {
    box.innerHTML = `<div class="empty-hint"></div>`;
    box.firstElementChild.textContent = `Error: ${err.message}`;
  }
}
el("ytm-lib-refresh").onclick = loadYtmLibrary;

/* My Apple Music Library & Export Importer */
async function loadAppleLibrary() {
  const box = el("apple-lib-content");
  box.innerHTML = `<div class="empty-hint">Checking Apple Music cloud library...</div>`;
  try {
    const data = await api("/api/apple/library");
    if (!data.authenticated) {
      box.innerHTML = `
        <div class="card">
          <h2>Apple Music Cloud Library Not Connected</h2>
          <p class="muted">
            To browse your personal Apple Music cloud playlists &amp; Library Songs live, go to
            <strong>Settings &amp; Auth</strong> and paste headers from <code>amp-api.music.apple.com</code>.
            For <strong>ex-Apple Music users</strong>, import your exported <code>.xml</code> / <code>.txt</code> / <code>.m3u8</code>
            file right above, or paste any public <code>music.apple.com</code> playlist link in <strong>Playlist / URL</strong>.
          </p>
          <div><button class="btn primary" onclick="switchView('settings')">Open Settings &amp; Auth</button></div>
        </div>
      `;
      return;
    }
    box.innerHTML = "";
    const plHeader = document.createElement("h3");
    plHeader.textContent = "Your Apple Music Cloud Playlists";
    box.appendChild(plHeader);
    const plBox = document.createElement("div");
    plBox.className = "track-list";
    renderCollectionList(plBox, data.playlists || []);
    box.appendChild(plBox);

    const lkHeader = document.createElement("h3");
    lkHeader.textContent = "Apple Music Library Songs";
    lkHeader.style.marginTop = "20px";
    box.appendChild(lkHeader);
    const lkBox = document.createElement("div");
    lkBox.className = "track-list";
    renderTrackList(lkBox, data.liked || []);
    box.appendChild(lkBox);
  } catch (err) {
    box.innerHTML = `<div class="empty-hint"></div>`;
    box.firstElementChild.textContent = `Error: ${err.message}`;
  }
}
el("apple-lib-refresh").onclick = loadAppleLibrary;

el("apple-export-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fileInput = el("apple-export-file");
  const msgEl = el("apple-export-msg");
  const resBox = el("apple-import-results");
  const file = fileInput.files?.[0];
  if (!file) {
    msgEl.textContent = "Choose an Apple Music / iTunes .xml, .txt, or .m3u8 export file first.";
    return;
  }
  const saveToMixed = Boolean(el("apple-export-save").checked);
  const btn = el("apple-export-btn");
  btn.disabled = true;
  msgEl.textContent = `Importing ${file.name}...`;
  resBox.innerHTML = "";
  try {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("save_to_mixed", saveToMixed ? "true" : "false");
    const r = await fetch("/api/apple/import_export", { method: "POST", body: fd });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) {
      throw new Error(body.detail || r.statusText || "Import failed");
    }
    msgEl.textContent = `Imported ${body.imported_count} playlist(s) (${body.total_tracks} tracks)${saveToMixed ? " and saved to Mixed Playlists." : "."}`;
    (body.playlists || []).forEach((pl) => {
      const row = document.createElement("div");
      row.className = "track-row";
      const main = document.createElement("div");
      main.className = "t-main";
      const tDiv = document.createElement("div");
      tDiv.className = "t-title";
      tDiv.textContent = pl.name || "Imported Playlist";
      const sDiv = document.createElement("div");
      sDiv.className = "t-sub";
      sDiv.textContent = `${pl.track_count || 0} tracks`;
      main.append(tDiv, sDiv);

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn small primary";
      openBtn.textContent = "Open in Player";
      openBtn.onclick = () => {
        displayLoadedCollection({
          title: pl.name || "Imported Playlist",
          id: pl.id || "",
          source_kind: "am",
          tracks: pl.tracks || [],
          collections: [],
        });
      };

      const act = document.createElement("div");
      act.className = "t-actions";
      act.appendChild(openBtn);
      if (saveToMixed && pl.id && !String(pl.id).startsWith("import:")) {
        const mixedBtn = document.createElement("button");
        mixedBtn.type = "button";
        mixedBtn.className = "btn small";
        mixedBtn.textContent = "Mixed Playlists";
        mixedBtn.onclick = () => switchView("saved");
        act.appendChild(mixedBtn);
      }
      row.append(document.createElement("div"), main, document.createElement("div"), act);
      resBox.appendChild(row);
    });
    fileInput.value = "";
  } catch (err) {
    msgEl.textContent = `Import error: ${err.message}`;
  } finally {
    btn.disabled = false;
  }
});

/* Local Library */
async function loadLocalLibrary() {
  const data = await api("/api/local/tracks");
  state.localTracks = data.tracks || [];
  renderFilteredLocal();
}

function renderFilteredLocal() {
  const q = el("local-filter").value.trim().toLowerCase();
  const filtered = q
    ? state.localTracks.filter((t) => `${t.title} ${t.artist} ${t.album}`.toLowerCase().includes(q))
    : state.localTracks;
  renderTrackList(el("local-tracks"), filtered, {
    emptyText: "No local tracks yet. Download any track or click '+ Add Folder' (e.g. ~/Music/Albums).",
  });
}
el("local-filter").addEventListener("input", renderFilteredLocal);
el("scan-local-btn").onclick = async () => {
  await api("/api/local/scan", { method: "POST" });
  loadLocalLibrary();
};
el("add-folder-btn").onclick = async () => {
  const folder = window.prompt("Enter folder path to include in Local VLC Library:", "~/Music/Albums");
  if (!folder) return;
  try {
    await api("/api/local/folders", { method: "POST", body: JSON.stringify({ path: folder }) });
    loadLocalLibrary();
  } catch (err) {
    alert(err.message);
  }
};

/* Downloads */
async function queueSingleDownload(track) {
  await api("/api/download/track", {
    method: "POST",
    body: JSON.stringify(track),
  });
  refreshDownloads();
}

async function refreshDownloads() {
  const data = await api("/api/downloads");
  const jobs = data.jobs || [];
  const active = jobs.filter((j) => j.status === "queued" || j.status === "downloading" || j.status === "tagging").length;
  const badge = el("dl-badge");
  if (active > 0) {
    badge.textContent = String(active);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  const box = el("dl-list");
  if (!jobs.length) {
    box.innerHTML = `<div class="empty-hint">No downloads yet.</div>`;
    return;
  }
  box.innerHTML = "";
  jobs.forEach((j) => {
    const row = document.createElement("div");
    row.className = "track-row";
    const statusCls = j.status === "done" ? "good" : j.status === "error" ? "" : "cyan";
    row.innerHTML = `
      <span class="pill ${statusCls}">${j.status.toUpperCase()}</span>
      <div class="t-main">
        <div class="t-title"></div>
        <div class="t-sub"></div>
      </div>
      <span class="small muted">${Math.round(j.progress)}%</span>
      <div></div>
    `;
    row.querySelector(".t-title").textContent = `${j.artist} — ${j.title}`;
    row.querySelector(".t-sub").textContent = j.message || j.output_path || "";
    box.appendChild(row);
  });
}
el("dl-refresh-btn").onclick = refreshDownloads;
setInterval(() => {
  refreshDownloads().catch(() => {});
}, 3000);

/* Settings & Auth */
async function loadSettings() {
  const [s, a, am] = await Promise.all([
    api("/api/settings"),
    api("/api/auth/status"),
    api("/api/apple/auth/status").catch(() => ({ authenticated: false })),
  ]);
  el("set-download-dir").value = s.download_dir || "";
  el("set-dataset-dir").value = s.dataset_dir || s.download_dir || "";
  el("set-extra-dirs").value = (s.extra_local_dirs || []).join("\n");
  el("set-format").value = s.audio_format || "m4a";
  el("set-quality").value = s.audio_quality || "256k";
  el("set-lrc").checked = Boolean(s.write_lrc_sidecar);
  el("set-embed-lyr").checked = Boolean(s.embed_lyrics);
  el("set-loudnorm").checked = Boolean(s.loudnorm_export);
  updateAuthPill(a.authenticated);
  updateAppleAuthPill(Boolean(am?.authenticated));
}

function updateAuthPill(ok) {
  const pill = el("auth-pill");
  pill.textContent = ok ? "YTM: Connected" : "YTM: Public Mode";
  pill.className = `status-pill ${ok ? "online" : "offline"}`;
}

function updateAppleAuthPill(ok) {
  const pill = el("apple-auth-pill");
  if (!pill) return;
  pill.textContent = ok ? "Apple: Connected" : "Apple: Public/Import";
  pill.className = `status-pill ${ok ? "online" : "offline"}`;
}

el("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const extra = el("set-extra-dirs").value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  try {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        download_dir: el("set-download-dir").value.trim(),
        dataset_dir: el("set-dataset-dir").value.trim(),
        extra_local_dirs: extra,
        audio_format: el("set-format").value,
        audio_quality: el("set-quality").value,
        write_lrc_sidecar: el("set-lrc").checked,
        embed_lyrics: el("set-embed-lyr").checked,
        loudnorm_export: el("set-loudnorm").checked,
      }),
    });
    el("settings-msg").textContent = "Settings saved.";
  } catch (err) {
    el("settings-msg").textContent = `Error: ${err.message}`;
  }
});

el("auth-save-btn").onclick = async () => {
  el("auth-msg").textContent = "Validating headers...";
  try {
    const res = await api("/api/auth", {
      method: "POST",
      body: JSON.stringify({ headers_raw: el("auth-headers").value }),
    });
    updateAuthPill(true);
    el("auth-msg").textContent = `Connected! Verified ${res.sample_playlists} playlists.`;
  } catch (err) {
    el("auth-msg").textContent = err.message;
  }
};

el("auth-clear-btn").onclick = async () => {
  await api("/api/auth", { method: "DELETE" });
  updateAuthPill(false);
  el("auth-msg").textContent = "Disconnected.";
};

el("apple-auth-save-btn").onclick = async () => {
  el("apple-auth-msg").textContent = "Validating Apple Music headers...";
  try {
    const res = await api("/api/apple/auth", {
      method: "POST",
      body: JSON.stringify({ headers_raw: el("apple-auth-headers").value }),
    });
    updateAppleAuthPill(true);
    el("apple-auth-msg").textContent = `Connected! Verified ${res.sample_playlists ?? 0} cloud playlists.`;
  } catch (err) {
    el("apple-auth-msg").textContent = err.message;
  }
};

el("apple-auth-clear-btn").onclick = async () => {
  await api("/api/apple/auth", { method: "DELETE" });
  updateAppleAuthPill(false);
  el("apple-auth-msg").textContent = "Apple Music disconnected.";
};

/* Synced Lyrics & Tap-to-Sync Studio */
async function loadLyricsForCurrent(forceRefresh) {
  const t = state.currentTrack;
  if (!t) return;
  el("lyr-track-title").textContent = t.title;
  el("lyr-track-meta").textContent = t.artist;
  el("lyr-scroll").innerHTML = `<div class="empty-hint">Fetching lyrics...</div>`;

  const qs = new URLSearchParams({
    title: t.title,
    artist: t.artist,
    album: t.album || "",
    duration_sec: String(t.duration_sec || 0),
    track_id: t.id || "",
    video_id: t.video_id || "",
    force_refresh: String(Boolean(forceRefresh)),
  });
  try {
    const data = await api(`/api/lyrics?${qs.toString()}`);
    state.lyrics = data;
    renderLyricsPanel();
  } catch (err) {
    el("lyr-scroll").innerHTML = `<div class="empty-hint"></div>`;
    el("lyr-scroll").firstElementChild.textContent = `Lyrics error: ${err.message}`;
  }
}

el("lyr-refetch-btn").onclick = () => loadLyricsForCurrent(true);

function renderLyricsPanel() {
  const lyr = state.lyrics;
  el("lyr-source-badge").textContent = (lyr.source || "none").toUpperCase();
  el("offset-val").textContent = `${(lyr.offset_ms / 1000).toFixed(1)}s`;
  el("lyr-editor").value = lyr.lrc_text || lyr.plain_text || "";

  const box = el("lyr-scroll");
  box.innerHTML = "";
  if (lyr.is_synced && lyr.lines?.length) {
    lyr.lines.forEach((line, idx) => {
      const div = document.createElement("div");
      div.className = "lyr-line";
      div.dataset.idx = String(idx);
      div.textContent = line.text || "♪";
      div.onclick = () => {
        audio.currentTime = Math.max(0, (line.time_ms + lyr.offset_ms) / 1000);
      };
      box.appendChild(div);
    });
    highlightActiveLyric();
  } else if (lyr.plain_text) {
    const div = document.createElement("div");
    div.className = "lyr-plain";
    div.textContent = lyr.plain_text;
    box.appendChild(div);
  } else {
    box.innerHTML = `<div class="empty-hint">No lyrics found (instrumental or missing). Paste lyrics in "Tap-Sync" to add &amp; sync your own.</div>`;
  }
}

function highlightActiveLyric() {
  const lyr = state.lyrics;
  if (!lyr.is_synced || !lyr.lines?.length) return;
  const nowMs = audio.currentTime * 1000;
  let activeIdx = -1;
  for (let i = 0; i < lyr.lines.length; i++) {
    if (lyr.lines[i].time_ms + lyr.offset_ms <= nowMs) {
      activeIdx = i;
    } else {
      break;
    }
  }
  const nodes = el("lyr-scroll").querySelectorAll(".lyr-line");
  nodes.forEach((n, idx) => {
    n.classList.toggle("active", idx === activeIdx);
    n.classList.toggle("past", activeIdx >= 0 && idx < activeIdx);
  });
  if (activeIdx >= 0 && nodes[activeIdx]) {
    nodes[activeIdx].scrollIntoView({ block: "center", behavior: "smooth" });
  }
}

document.querySelectorAll(".nudge-btn").forEach((btn) => {
  btn.onclick = () => {
    state.lyrics.offset_ms += Number(btn.dataset.delta);
    el("offset-val").textContent = `${(state.lyrics.offset_ms / 1000).toFixed(1)}s`;
    highlightActiveLyric();
  };
});

async function saveCurrentLyrics(lrcText, plainText, offsetMs, source) {
  if (!state.currentTrack) return;
  const res = await api("/api/lyrics/save", {
    method: "POST",
    body: JSON.stringify({
      track_id: state.currentTrack.id,
      video_id: state.currentTrack.video_id || "",
      title: state.currentTrack.title,
      artist: state.currentTrack.artist,
      lrc_text: lrcText,
      plain_text: plainText,
      offset_ms: offsetMs,
      bake_offset: true,
      source,
    }),
  });
  state.lyrics = res;
  if (res.saved_lrc_path && state.currentTrack) {
    state.currentTrack.lrc_path = res.saved_lrc_path;
  }
  renderLyricsPanel();
  el("lyr-save-msg").textContent = res.saved_lrc_path
    ? `Saved .lrc + embedded tag!`
    : "Saved to cache (save track for VLC to write .lrc file).";
}

el("save-offset-btn").onclick = async () => {
  if (!state.lyrics.lrc_text) return;
  await saveCurrentLyrics(state.lyrics.lrc_text, state.lyrics.plain_text, state.lyrics.offset_ms, state.lyrics.source);
};

el("lyr-save-btn").onclick = async () => {
  const txt = el("lyr-editor").value.trim();
  const isLrc = /\[\d{1,3}:\d{2}(?:\.\d{1,3})?\]/.test(txt);
  await saveCurrentLyrics(isLrc ? txt : "", isLrc ? "" : txt, 0, "manual");
};

/* Tap-to-Sync Studio */
el("tap-start-btn").onclick = () => {
  const raw = el("lyr-editor").value
    .split(/\r?\n/)
    .map((s) => s.replace(/^\s*(\[\d{1,3}:\d{2}(?:\.\d{1,3})?\]\s*)+/, "").trim())
    .filter(Boolean);
  if (!raw.length) {
    el("tap-status").textContent = "Paste lyric lines first.";
    return;
  }
  state.tapSync = { active: true, lines: raw, index: 0, stamped: [] };
  el("tap-start-btn").classList.add("hidden");
  el("tap-stamp-btn").classList.remove("hidden");
  el("tap-stop-btn").classList.remove("hidden");
  el("tap-preview").classList.remove("hidden");
  updateTapPrompt();
};

function updateTapPrompt() {
  const ts = state.tapSync;
  if (ts.index < ts.lines.length) {
    el("tap-cur-line").textContent = ts.lines[ts.index];
    el("tap-status").textContent = `Line ${ts.index + 1}/${ts.lines.length}`;
  } else {
    stopTapSync(true);
  }
}

function stampTapLine() {
  const ts = state.tapSync;
  if (!ts.active || ts.index >= ts.lines.length) return;
  const tag = fmtLrcMs(audio.currentTime * 1000);
  ts.stamped.push(`${tag} ${ts.lines[ts.index]}`);
  ts.index += 1;
  el("lyr-editor").value = ts.stamped.join("\n");
  updateTapPrompt();
}

function stopTapSync(completed = false) {
  state.tapSync.active = false;
  el("tap-start-btn").classList.remove("hidden");
  el("tap-stamp-btn").classList.add("hidden");
  el("tap-stop-btn").classList.add("hidden");
  el("tap-preview").classList.add("hidden");
  el("tap-status").textContent = completed ? "All lines stamped! Click Save & Embed for VLC." : "Stopped.";
}

el("tap-stamp-btn").onclick = stampTapLine;
el("tap-stop-btn").onclick = () => stopTapSync(false);

window.addEventListener("keydown", (e) => {
  if (e.code === "Space" && state.tapSync.active) {
    const tag = document.activeElement?.tagName;
    if (tag !== "INPUT" && tag !== "TEXTAREA") {
      e.preventDefault();
      stampTapLine();
    }
  }
});

/* Artist Info, Track / Dataset Notes, Audio Cutter & Local Transcribe */
async function loadTrackAndArtistInfo() {
  const t = state.currentTrack;
  if (!t) return;
  el("artist-info-body").innerHTML = `<div class="muted small">Fetching artist info...</div>`;
  el("track-info-body").innerHTML = `<div class="muted small">Fetching track/album info...</div>`;

  const dsBox = el("dataset-box");
  if (t.local_path) {
    dsBox.classList.remove("hidden");
    el("cut-start").value = "0.0";
    el("cut-end").value = t.duration_sec ? t.duration_sec.toFixed(1) : "10.0";
    el("ds-status").textContent = "";
  } else {
    dsBox.classList.add("hidden");
  }

  const qs = new URLSearchParams({
    track_id: t.id || "",
    video_id: t.video_id || "",
    source_url: t.source_url || "",
    source_kind: t.source_kind || "",
    title: t.title || "",
    artist: t.artist || "",
    album: t.album || "",
  });

  try {
    const data = await api(`/api/track_info?${qs.toString()}`);
    state.trackInfo = data;
    const ai = data.artist_info || {};
    const ti = data.track_info || {};

    const aBox = el("artist-info-body");
    aBox.innerHTML = `
      <div class="info-hero">
        <img class="round" src="" alt="" />
        <div style="min-width:0">
          <div style="font-weight:700" id="ai-name"></div>
          <div class="small muted" id="ai-sub"></div>
        </div>
      </div>
      <div class="info-text" id="ai-bio"></div>
    `;
    const aImg = aBox.querySelector("img");
    if (ai.photo_url) aImg.src = ai.photo_url;
    else aImg.style.display = "none";
    el("ai-name").textContent = ai.name || t.artist;
    el("ai-sub").textContent = ai.subtitle || sourceLabel(t.source_kind);
    el("ai-bio").textContent = ai.bio || "The source provided no information.";

    const tBox = el("track-info-body");
    tBox.innerHTML = `
      <div class="info-hero">
        <img src="" alt="" />
        <div style="min-width:0">
          <div style="font-weight:700" id="ti-title"></div>
          <div class="small muted" id="ti-sub"></div>
        </div>
      </div>
      <div class="info-text" id="ti-desc"></div>
    `;
    const tImg = tBox.querySelector("img");
    const cov = ti.cover_url || trackThumb(t);
    if (cov) tImg.src = cov;
    else tImg.style.display = "none";
    el("ti-title").textContent = ti.title || t.title;
    el("ti-sub").textContent = [ti.album, ti.release_year].filter(Boolean).join(" • ") || ti.artist || t.artist;
    el("ti-desc").textContent = ti.description || "The source provided no information.";

    if (t.local_path) {
      el("ds-desc").value = ti.description || "";
      el("ds-tags").value = ti.tags || "";
    }
  } catch (err) {
    el("artist-info-body").innerHTML = `<div class="muted small"></div>`;
    el("artist-info-body").firstElementChild.textContent = `Error: ${err.message}`;
  }
}

el("ds-save-btn").onclick = async () => {
  const t = state.currentTrack;
  if (!t || !t.local_path) return;
  el("ds-status").textContent = "Saving dataset note...";
  try {
    const res = await api("/api/dataset/note", {
      method: "POST",
      body: JSON.stringify({
        local_path: t.local_path,
        description: el("ds-desc").value,
        tags: el("ds-tags").value,
        mode: el("ds-mode").value,
        title: t.title,
        artist: t.artist,
        album: t.album || "",
        duration_sec: audio.duration || t.duration_sec || 0,
      }),
    });
    const parts = [res.saved_txt ? ".txt" : "", res.saved_jsonl ? "dataset.jsonl" : ""].filter(Boolean);
    el("ds-status").textContent = `Saved to ${parts.join(" & ")}!`;
  } catch (err) {
    el("ds-status").textContent = `Error: ${err.message}`;
  }
};

el("cut-set-start").onclick = () => {
  el("cut-start").value = (audio.currentTime || 0).toFixed(2);
};
el("cut-set-end").onclick = () => {
  el("cut-end").value = (audio.currentTime || audio.duration || 0).toFixed(2);
};
document.querySelectorAll(".cut-nudge").forEach((b) => {
  b.onclick = () => {
    const inp = b.dataset.target === "start" ? el("cut-start") : el("cut-end");
    const next = Math.max(0, Number(inp.value || 0) + Number(b.dataset.delta));
    inp.value = next.toFixed(2);
  };
});

el("cut-preview-btn").onclick = () => {
  const st = Number(el("cut-start").value || 0);
  const en = Number(el("cut-end").value || 0);
  if (en <= st) {
    el("ds-status").textContent = "End must be greater than Start.";
    return;
  }
  state.slicePreviewEnd = en;
  audio.currentTime = st;
  audio.play().catch(() => {});
};

el("cut-save-btn").onclick = async () => {
  const t = state.currentTrack;
  if (!t || !t.local_path) return;
  el("ds-status").textContent = "Cutting audio clip...";
  try {
    const res = await api("/api/local/cut", {
      method: "POST",
      body: JSON.stringify({
        local_path: t.local_path,
        start_sec: Number(el("cut-start").value || 0),
        end_sec: Number(el("cut-end").value || 0),
        reencode: el("cut-reencode").checked,
        description: el("ds-desc").value,
        tags: el("ds-tags").value,
        note_mode: el("ds-mode").value,
      }),
    });
    el("ds-status").textContent = `Clip saved (${res.duration_sec.toFixed(2)}s): ${res.output_path.split("/").pop()}`;
    loadLocalLibrary();
  } catch (err) {
    el("ds-status").textContent = `Cut failed: ${err.message}`;
  }
};

/* Resizable Right Studio Panel */
(function initRightPanelResizer() {
  const shell = document.querySelector(".app-shell");
  const handle = el("right-resizer");
  if (!shell || !handle) return;
  const saved = Number(localStorage.getItem("ytm_right_w") || 0);
  if (saved >= 310 && saved <= 820) {
    shell.style.setProperty("--right-w", `${saved}px`);
  }
  let dragging = false;
  handle.addEventListener("mousedown", (e) => {
    e.preventDefault();
    dragging = true;
    handle.classList.add("dragging");
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const width = Math.min(820, Math.max(310, Math.round(window.innerWidth - e.clientX)));
    shell.style.setProperty("--right-w", `${width}px`);
    localStorage.setItem("ytm_right_w", String(width));
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove("dragging");
    document.body.style.userSelect = "";
    document.body.style.cursor = "";
  });
})();

/* Local Transcription + VRAM Allocation + HuggingFace Repo Search */
let _trStatusCache = null;
let _hfSearchItems = [];
let _hfDlPollTimer = null;
let _hfActiveDlKey = "";

function setDownloadBar(dlJob) {
  const bar = el("tr-dl-bar");
  const msg = el("tr-dl-bar-msg");
  if (!bar || !msg) return;
  if (dlJob && dlJob.status === "downloading") {
    _hfActiveDlKey = `${dlJob.repo_id}::${dlJob.filename || ""}`;
    bar.classList.remove("hidden");
    msg.textContent = dlJob.message || `Downloading ${dlJob.filename || dlJob.repo_id}...`;
  } else {
    _hfActiveDlKey = "";
    bar.classList.add("hidden");
  }
}

function renderVramInfo(vram) {
  if (!vram || !vram.supported) {
    el("tr-vram-readout").textContent = "macOS only";
    return;
  }
  const gbInput = el("tr-vram-gb");
  if (!gbInput.dataset.touched) {
    gbInput.value = vram.wired_limit_mb > 0 ? Math.round(vram.wired_limit_mb / 1024) : (vram.suggested_gb || 24);
  }
  if (vram.max_safe_gb > 0) gbInput.max = String(vram.max_safe_gb);
  const activeText = vram.wired_limit_mb > 0
    ? `${vram.wired_limit_gb} GB (${vram.wired_limit_mb} MB)`
    : "OS Default (0 MB)";
  el("tr-vram-readout").textContent = `${activeText} / ${vram.total_gb} GB`;
}

const ENGINE_UI = {
  whisper_cpp: {
    listKey: "whisper_models",
    placeholder: "Search HF ggml or paste repo (ggerganov/whisper.cpp)...",
    emptyOption: "No local GGML .bin model found — search HF below",
    searchLabel: "GGML .bin",
  },
  mlx_audio: {
    listKey: "mlx_models",
    placeholder: "Search MLX STT or paste repo (mlx-community/whisper-large-v3-turbo)...",
    emptyOption: "No local MLX STT model found — search HF below",
    searchLabel: "MLX STT",
  },
  transformers: {
    listKey: "transformers_models",
    placeholder: "Search HF ASR or paste repo (bosonai/higgs-audio-v3-8b-stt, openai/whisper-large-v3)...",
    emptyOption: "No local HF Transformers audio model found — search HF below",
    searchLabel: "HF Transformers Audio",
  },
};

function getEngineUi(eng) {
  return ENGINE_UI[eng] || ENGINE_UI.whisper_cpp;
}

function updateHfPlaceholder() {
  el("tr-hf-query").placeholder = getEngineUi(el("tr-engine").value).placeholder;
}

function renderLocalModelsForEngine(preferModelId = "") {
  const st = _trStatusCache;
  const eng = el("tr-engine").value;
  const ui = getEngineUi(eng);
  const sel = el("tr-model-select");
  const prev = preferModelId || sel.value;
  sel.innerHTML = "";
  const list = st?.[ui.listKey] || [];
  if (list.length) {
    list.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = `${m.name} (${m.size})`;
      sel.appendChild(opt);
    });
    if (prev && list.some((m) => m.id === prev)) {
      sel.value = prev;
    }
  } else {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = ui.emptyOption;
    sel.appendChild(opt);
  }
}

async function loadTranscribeStatus(preferModelId = "") {
  try {
    const st = await api("/api/transcribe/status");
    _trStatusCache = st;
    renderVramInfo(st.vram);
    updateHfPlaceholder();
    renderLocalModelsForEngine(preferModelId);
    setDownloadBar(st.download_job);
    if (st.download_job?.status === "downloading") {
      el("tr-status").textContent = st.download_job.message || "Downloading model...";
      startHfDownloadPolling();
    }
    if (_hfSearchItems.length) renderHfResults(_hfSearchItems);
  } catch {}
}

el("tr-vram-gb").oninput = () => {
  el("tr-vram-gb").dataset.touched = "1";
};

async function applyVramAllocation(gb) {
  el("tr-status").textContent = `Applying sysctl iogpu.wired_limit_mb=${Math.round(gb * 1024)} (macOS admin prompt if needed)...`;
  try {
    const res = await api("/api/transcribe/vram", {
      method: "POST",
      body: JSON.stringify({ gb: Number(gb) }),
    });
    el("tr-vram-gb").dataset.touched = "";
    renderVramInfo(res);
    el("tr-status").textContent = res.wired_limit_mb > 0
      ? `Allocated ${res.wired_limit_gb} GB (${res.wired_limit_mb} MB) wired GPU memory.`
      : "Reset iogpu.wired_limit_mb=0 (OS Default).";
  } catch (err) {
    el("tr-status").textContent = `RAM allocation: ${err.message}`;
  }
}

el("tr-vram-btn").onclick = () => {
  const gb = Number(el("tr-vram-gb").value || 0);
  applyVramAllocation(gb);
};

el("tr-vram-reset").onclick = () => {
  el("tr-vram-gb").value = "0";
  applyVramAllocation(0);
};

el("tr-engine").onchange = () => {
  updateHfPlaceholder();
  renderLocalModelsForEngine();
  _hfSearchItems = [];
  el("tr-hf-results").innerHTML = "";
};

function renderHfResults(items) {
  const box = el("tr-hf-results");
  box.innerHTML = "";
  if (!items.length) {
    box.innerHTML = `<div class="small muted">No matching HuggingFace repos found.</div>`;
    return;
  }
  const st = _trStatusCache;
  const eng = el("tr-engine").value;
  const listKey = getEngineUi(eng).listKey;
  const localIds = new Set((st?.[listKey] || []).flatMap((m) => [m.id, m.name]));

  items.forEach((item) => {
    const row = document.createElement("div");
    row.className = "hf-item";
    const meta = document.createElement("div");
    meta.className = "hf-meta";
    const title = document.createElement("div");
    title.className = "hf-title";
    title.textContent = item.label || item.repo_id;
    title.title = `${item.repo_id}${item.filename ? " / " + item.filename : ""}\nSize: ${item.size || "?"}\nCreated: ${item.created_at || "?"} | Updated: ${item.last_modified || "?"}`;
    const sub = document.createElement("div");
    sub.className = "hf-sub";
    sub.textContent = item.subtitle || item.repo_id;
    meta.append(title, sub);

    const itemKey = `${item.repo_id}::${item.filename || ""}`;
    const isDownloadingThis = _hfActiveDlKey && _hfActiveDlKey === itemKey;
    const isInstalled = item.installed || localIds.has(item.repo_id) || localIds.has(item.label);
    const btn = document.createElement("button");
    if (isDownloadingThis) {
      btn.className = "btn small danger";
      btn.textContent = "Stop";
      btn.onclick = () => stopHfModelDownload();
    } else {
      btn.className = isInstalled ? "btn small" : "btn small primary";
      btn.textContent = isInstalled ? "Installed" : "Download";
      btn.onclick = () => startHfModelDownload(item);
    }
    row.append(meta, btn);
    box.appendChild(row);
  });
}

async function runHfSearch() {
  const q = el("tr-hf-query").value.trim();
  const engine = el("tr-engine").value;
  const sort = el("tr-hf-sort").value;
  el("tr-status").textContent = `Searching HuggingFace (${getEngineUi(engine).searchLabel})...`;
  try {
    const qs = new URLSearchParams({ q, engine, sort, limit: "18" });
    const res = await api(`/api/transcribe/hf_search?${qs.toString()}`);
    _hfSearchItems = res.items || [];
    renderHfResults(_hfSearchItems);
    el("tr-status").textContent = `Found ${_hfSearchItems.length} HuggingFace result(s).`;
  } catch (err) {
    el("tr-status").textContent = `HF search error: ${err.message}`;
  }
}

el("tr-hf-search-btn").onclick = runHfSearch;
el("tr-hf-sort").onchange = runHfSearch;
el("tr-hf-query").onkeydown = (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    runHfSearch();
  }
};

function startHfDownloadPolling() {
  if (_hfDlPollTimer) return;
  _hfDlPollTimer = setInterval(async () => {
    try {
      const st = await api("/api/transcribe/download_status");
      el("tr-status").textContent = st.message || st.status;
      setDownloadBar(st);
      if (st.status === "ready") {
        clearInterval(_hfDlPollTimer);
        _hfDlPollTimer = null;
        await loadTranscribeStatus(st.model_id || "");
        await runHfSearchIfPopulated();
      } else if (st.status === "error" || st.status === "canceled") {
        clearInterval(_hfDlPollTimer);
        _hfDlPollTimer = null;
        await loadTranscribeStatus();
        await runHfSearchIfPopulated();
      }
    } catch {
      clearInterval(_hfDlPollTimer);
      _hfDlPollTimer = null;
      setDownloadBar(null);
    }
  }, 1000);
}

async function runHfSearchIfPopulated() {
  if (!_hfSearchItems.length) return;
  try {
    const qs = new URLSearchParams({
      q: el("tr-hf-query").value.trim(),
      engine: el("tr-engine").value,
      sort: el("tr-hf-sort").value,
      limit: "18",
    });
    const res = await api(`/api/transcribe/hf_search?${qs.toString()}`);
    _hfSearchItems = res.items || [];
    renderHfResults(_hfSearchItems);
  } catch {}
}

async function stopHfModelDownload() {
  el("tr-status").textContent = "Stopping download and cleaning partial HF cache...";
  try {
    const res = await api("/api/transcribe/download_cancel", { method: "POST" });
    if (_hfDlPollTimer) {
      clearInterval(_hfDlPollTimer);
      _hfDlPollTimer = null;
    }
    setDownloadBar(res);
    el("tr-status").textContent = res.message || "Download stopped.";
    await loadTranscribeStatus();
    if (_hfSearchItems.length) renderHfResults(_hfSearchItems);
  } catch (err) {
    el("tr-status").textContent = `Stop error: ${err.message}`;
  }
}

el("tr-hf-stop-btn").onclick = stopHfModelDownload;

async function startHfModelDownload(item) {
  el("tr-status").textContent = `Starting HF download: ${item.filename || item.repo_id}...`;
  try {
    const res = await api("/api/transcribe/download_model", {
      method: "POST",
      body: JSON.stringify({
        repo_id: item.repo_id,
        engine: item.engine || el("tr-engine").value,
        filename: item.filename || "",
      }),
    });
    setDownloadBar(res);
    if (_hfSearchItems.length) renderHfResults(_hfSearchItems);
    el("tr-status").textContent = res.message || "Downloading...";
    startHfDownloadPolling();
  } catch (err) {
    el("tr-status").textContent = `Download error: ${err.message}`;
  }
}

el("tr-run-btn").onclick = async () => {
  const t = state.currentTrack;
  if (!t) {
    el("tr-status").textContent = "Play or select a track first.";
    return;
  }
  const modelId = el("tr-model-select").value;
  if (!modelId) {
    el("tr-status").textContent = "Select or download a local model for this backend first.";
    return;
  }
  el("tr-status").textContent = "Transcribing locally (uses RAM/Metal GPU)...";
  try {
    const res = await api("/api/transcribe", {
      method: "POST",
      body: JSON.stringify({
        track_id: t.id || "",
        video_id: t.video_id || "",
        source_url: t.source_url || "",
        source_kind: t.source_kind || "",
        match_query: t.match_query || `${t.artist} - ${t.title}`,
        duration_sec: t.duration_sec || 0,
        engine: el("tr-engine").value,
        model_path_or_id: modelId,
        language: el("tr-lang").value.trim() || "auto",
      }),
    });
    el("tr-output").value = res.lrc_text || res.plain_text || "";
    el("tr-status").textContent = `Done (${res.engine} / ${res.model}).`;
  } catch (err) {
    el("tr-status").textContent = `Transcribe error: ${err.message}`;
  }
};

el("tr-to-lyrics").onclick = () => {
  const txt = el("tr-output").value.trim();
  if (!txt) return;
  el("lyr-editor").value = txt;
  switchStudioTab("edit");
};

el("tr-to-dataset").onclick = () => {
  const txt = el("tr-output").value.trim();
  if (!txt) return;
  el("ds-desc").value = txt;
  switchStudioTab("track");
};

/* Initial Load */
buildEqUi();
restoreQueue();
loadSettings().catch(() => {});
loadTranscribeStatus();
refreshDownloads().catch(() => {});
