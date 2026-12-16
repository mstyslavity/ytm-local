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
  fx: {
    eqOn: true,
    preset: "flat",
    gains: [...EQ_PRESETS.flat],
    preampDb: 0,
    pan: 0,
    speed: 1.0,
    compressor: false,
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
  const map = { ytm: "YTM", sc: "SC", bc: "BANDCAMP", sp: "SPOTIFY", yt: "YT", local: "LOCAL" };
  return map[kind] || (kind || "AUDIO").toUpperCase();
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
    const isPlaying = state.currentTrack && state.currentTrack.id === t.id;
    row.className = `track-row${isPlaying ? " playing" : ""}`;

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

    if (t.video_id || t.source_url || t.source_kind === "sp") {
      const dlBtn = document.createElement("button");
      dlBtn.className = "btn small accent";
      dlBtn.textContent = t.local_path ? "Re-save" : "VLC Save";
      dlBtn.onclick = () => queueSingleDownload(t);
      actions.appendChild(dlBtn);
    }

    row.append(img, main, badges, actions);
    container.appendChild(row);
  });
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

/* Web Audio API DSP Graph & Spectrum */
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

  const compressor = ctx.createDynamicsCompressor();
  compressor.threshold.value = -24;
  compressor.knee.value = 18;
  compressor.ratio.value = 4;
  compressor.attack.value = 0.005;
  compressor.release.value = 0.2;

  const compBypassGain = ctx.createGain();
  const compActiveGain = ctx.createGain();
  const panner = ctx.createStereoPanner();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 256;

  srcNode.connect(preamp);
  let node = preamp;
  filters.forEach((f) => {
    node.connect(f);
    node = f;
  });

  // Parallel dry vs compressed path for zero-click Night Compressor switching
  node.connect(compBypassGain);
  node.connect(compressor);
  compressor.connect(compActiveGain);
  compBypassGain.connect(panner);
  compActiveGain.connect(panner);

  panner.connect(analyser);
  analyser.connect(ctx.destination);

  state.audioCtx = ctx;
  state.dsp = { preamp, filters, compBypassGain, compActiveGain, panner, analyser };
  applyFxParams();
  drawSpectrumLoop();
}

function applyFxParams() {
  if (state.dsp) {
    const { preamp, filters, compBypassGain, compActiveGain, panner } = state.dsp;
    preamp.gain.value = Math.pow(10, state.fx.preampDb / 20);
    filters.forEach((f, i) => {
      f.gain.value = state.fx.eqOn ? state.fx.gains[i] : 0;
    });
    compActiveGain.gain.value = state.fx.compressor ? 1 : 0;
    compBypassGain.gain.value = state.fx.compressor ? 0 : 1;
    panner.pan.value = state.fx.pan;
  }
  audio.playbackRate = state.fx.speed;
  localStorage.setItem("ytm_local_fx", JSON.stringify({
    eqOn: state.fx.eqOn,
    preset: state.fx.preset,
    gains: state.fx.gains,
    preampDb: state.fx.preampDb,
    pan: state.fx.pan,
    speed: state.fx.speed,
    compressor: state.fx.compressor,
  }));
}

function buildEqUi() {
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
    slider.oninput = () => {
      state.fx.gains[idx] = Number(slider.value);
      state.fx.preset = "custom";
      el("fx-preset").value = "custom";
      dbEl.textContent = `${state.fx.gains[idx] >= 0 ? "+" : ""}${state.fx.gains[idx]}`;
      applyFxParams();
    };

    const lbl = document.createElement("span");
    lbl.className = "eq-freq";
    lbl.textContent = EQ_LABELS[idx];

    wrap.append(dbEl, slider, lbl);
    grid.appendChild(wrap);
  });

  el("fx-eq-on").checked = state.fx.eqOn;
  el("fx-preset").value = state.fx.preset;
  el("fx-preamp").value = String(state.fx.preampDb);
  el("fx-preamp-val").textContent = `${state.fx.preampDb} dB`;
  el("fx-pan").value = String(state.fx.pan);
  el("fx-pan-val").textContent = state.fx.pan === 0 ? "Center" : state.fx.pan.toFixed(2);
  el("fx-speed").value = String(state.fx.speed);
  el("fx-speed-val").textContent = `${state.fx.speed.toFixed(2)}x`;
  el("fx-comp").checked = state.fx.compressor;
}

el("fx-eq-on").onchange = () => {
  state.fx.eqOn = el("fx-eq-on").checked;
  applyFxParams();
};

el("fx-preset").onchange = () => {
  const name = el("fx-preset").value;
  if (!EQ_PRESETS[name]) return;
  state.fx.preset = name;
  state.fx.gains = [...EQ_PRESETS[name]];
  if (name === "night") {
    state.fx.compressor = true;
    el("fx-comp").checked = true;
  }
  const sliders = el("fx-eq-bands").querySelectorAll("input[type='range']");
  const labels = el("fx-eq-bands").querySelectorAll(".eq-db");
  sliders.forEach((s, i) => {
    s.value = String(state.fx.gains[i]);
    labels[i].textContent = `${state.fx.gains[i] >= 0 ? "+" : ""}${state.fx.gains[i]}`;
  });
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

el("fx-comp").onchange = () => {
  state.fx.compressor = el("fx-comp").checked;
  applyFxParams();
};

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
      if (state.queueIndex >= state.queue.length) state.queueIndex = state.queue.length - 1;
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
  if ((track.video_id || track.source_url || track.source_kind === "sp") && !track.local_path) {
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
  const [s, a] = await Promise.all([api("/api/settings"), api("/api/auth/status")]);
  el("set-download-dir").value = s.download_dir || "";
  el("set-extra-dirs").value = (s.extra_local_dirs || []).join("\n");
  el("set-format").value = s.audio_format || "m4a";
  el("set-quality").value = s.audio_quality || "256k";
  el("set-lrc").checked = Boolean(s.write_lrc_sidecar);
  el("set-embed-lyr").checked = Boolean(s.embed_lyrics);
  el("set-loudnorm").checked = Boolean(s.loudnorm_export);
  updateAuthPill(a.authenticated);
}

function updateAuthPill(ok) {
  const pill = el("auth-pill");
  pill.textContent = ok ? "YTM: Connected" : "YTM: Public Mode";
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

/* Initial Load */
buildEqUi();
restoreQueue();
loadSettings().catch(() => {});
refreshDownloads().catch(() => {});
