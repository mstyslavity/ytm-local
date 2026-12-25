const EQ_FREQS = [20, 32, 50, 80, 125, 200, 315, 500, 800, 1250, 2000, 3150, 5000, 8000, 12500, 16000];
const EQ_LABELS = ["20", "32", "50", "80", "125", "200", "315", "500", "800", "1.2k", "2k", "3.1k", "5k", "8k", "12.5k", "16k"];
const EQ_FREQS_10 = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const EQ_PRESETS = {
  flat:            [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  pixel_buds_pro_2:       [-2, -1, -1, -1, -0.5, -0.5, -1.5, 1.5, 3, 0.5, 0, 2, -3.5, -4, 2.5, 7],
  pixel_buds_pro_2_dhrme: [3, 2, 2, 1, 1, 0.5, 0, 0.5, 1.5, -3.5, -0.5, 2, -1.5, 0.5, -0.5, -1],
  airpods_4_anc:          [10, 1, -1.5, -1.5, -2, -1.5, -1.5, -1, -0.5, -2.5, -0.5, 5, 5.5, -0.5, -1.5, -2.5],
  cinema:          [5.5, 5, 4, 3, 1.5, 0.5, -0.5, -1, -0.5, 0.5, 1.5, 2.5, 3.5, 4, 3.5, 3],
  bass:            [7.5, 7, 6, 4.5, 3, 1.5, 0.5, 0, 0, 0, 0, 0.5, 1, 1.5, 1, 0.5],
  sub_bass:        [8.5, 7.5, 5, 2.5, 0.5, -0.5, -0.5, 0, 0, 0.5, 0.5, 1, 1, 0.5, 0, 0],
  vocal:           [-2.5, -2, -1.5, -0.5, 0.5, 1.5, 2.5, 3, 3.5, 4, 3.5, 3, 2, 1, 0.5, 0],
  electronic:      [6, 5, 4, 2.5, 1, -0.5, -1.5, -2, -1, 0, 1.5, 2.5, 4, 5, 4.5, 3.5],
  post_punk:       [2.5, 3, 3.5, 2.5, 1, -1, -1.5, -0.5, 1, 2, 3, 3.5, 2.5, 1.5, 1, 0.5],
  metal:           [4.5, 4, 3, 1.5, 0, -2, -3, -1.5, 0, 1.5, 2.5, 3.5, 4, 3.5, 2, 1],
  classical:       [1.5, 1.5, 1, 0.5, 0, -0.5, -0.5, 0, 0, 0.5, 1, 1.5, 2, 2.5, 3, 2.5],
  podcast:         [-6, -5, -3.5, -2, 0, 1.5, 2.5, 3.5, 4, 4, 3, 2, 0.5, -1, -2.5, -4],
  night:           [-4, -2.5, -1, 0.5, 1.5, 2, 2, 1.5, 1.5, 1, 1, 0.5, 0, -1, -2, -3.5],
  harman_oe:       [5.5, 5, 4, 2, 0.5, -0.5, -0.5, 0, 0.5, 1, 2, 2.5, 1.5, 0.5, -0.5, -1],
  harman_iem:      [6, 5.5, 4, 1.5, -0.5, -1.5, -1, 0, 1, 2, 3.5, 3, 1.5, 0, -1, -1.5],
  crinacle_neutral:[2.5, 2, 1, 0, -0.5, -1, -0.5, 0, 0.5, 1, 1.5, 0.5, 0, -0.5, 0.5, 0],
  v_shape:         [6, 5.5, 4, 2, 0, -1.5, -2.5, -2.5, -1.5, 0, 1.5, 3, 4.5, 5, 4, 3],
  warm_tube:       [3, 3.5, 3, 2.5, 2, 1.5, 1, 0.5, 0, -0.5, -1, -1.5, -2, -2.5, -3, -3.5],
  bright_detail:   [-1.5, -1, -0.5, 0, 0, 0, 0.5, 0.5, 1, 1.5, 2.5, 3.5, 4.5, 5, 4.5, 4],
  harsh_tame:      [2, 1.5, 1, 0.5, 0, 0, 0.5, 0.5, 0, -0.5, -1.5, -3, -4, -4.5, -2.5, -1],
};
const EQ_PRESET_PREAMPS = {
  flat: 0,
  pixel_buds_pro_2: -5.5,
  pixel_buds_pro_2_dhrme: -3.0,
  airpods_4_anc: -6.0,
  harman_oe: -3.0,
  harman_iem: -3.5,
};

function resampleGainsTo16(rawGains) {
  if (!Array.isArray(rawGains)) return [...EQ_PRESETS.flat];
  if (rawGains.length === EQ_FREQS.length) {
    return rawGains.map((v) => Math.max(-12, Math.min(12, Math.round((Number(v) || 0) * 2) / 2)));
  }
  if (rawGains.length === EQ_FREQS_10.length) {
    return EQ_FREQS.map((fc) => {
      if (fc <= EQ_FREQS_10[0]) return rawGains[0];
      const lastIdx = EQ_FREQS_10.length - 1;
      if (fc >= EQ_FREQS_10[lastIdx]) return rawGains[lastIdx];
      for (let i = 0; i < lastIdx; i++) {
        if (EQ_FREQS_10[i] <= fc && fc <= EQ_FREQS_10[i + 1]) {
          const t = (Math.log10(fc) - Math.log10(EQ_FREQS_10[i])) / (Math.log10(EQ_FREQS_10[i + 1]) - Math.log10(EQ_FREQS_10[i]));
          const v = (Number(rawGains[i]) || 0) * (1 - t) + (Number(rawGains[i + 1]) || 0) * t;
          return Math.max(-12, Math.min(12, Math.round(v * 2) / 2));
        }
      }
      return 0;
    });
  }
  return EQ_FREQS.map((_, i) => Math.max(-12, Math.min(12, Math.round((Number(rawGains[i]) || 0) * 2) / 2)));
}

const HAS_ANDROID_BRIDGE = typeof window !== "undefined" && Boolean(window.AndroidBridge);
const IS_ANDROID_UA = HAS_ANDROID_BRIDGE || /Android/i.test(navigator.userAgent || "");

const state = {
  isAndroid: IS_ANDROID_UA,
  hasFfmpeg: !IS_ANDROID_UA,
  nativePlay: {
    active: false,
    playing: false,
    currentTime: 0,
    duration: 0,
    crossfadeTriggeredForKey: "",
    trackKey: "",
  },
  audioDevices: [],
  queue: [],
  queueIndex: -1,
  shuffle: false,
  repeat: false,
  radioMode: "off",
  radioFetching: false,
  currentTrack: null,
  currentPlaylist: null,
  navHistory: [{ view: "search", label: "Search" }],
  navIndex: 0,
  _navRestoring: false,
  favoritesFilter: "all",
  artistState: { data: null, category: "all", sort: "desc" },
  lyricsMode: "genius",
  waveform: { trackKey: "", peaks: [], duration: 0, dragging: false },
  timings: { source: "none", items: [], text: "" },
  discoverData: null,
  lyrics: {
    track_key: "",
    lrc_text: "",
    plain_text: "",
    lines: [],
    is_synced: false,
    offset_ms: 0,
    source: "none",
    genius_text: "",
    genius_source: "none",
    genius_url: "",
    annotations: [],
    checked_sources: [],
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
    normalize: false,
    crossfadeSec: 0,
    playbackQuality: "auto",
    playbackFormat: "auto",
    syncDownloadQuality: true,
    sleepHandle: null,
    sleepUntil: 0,
  },
  audioCtx: null,
  dsp: null,
};

let _toastTimer = null;
function showToast(msg) {
  const box = el("toast-msg");
  if (!box) return;
  box.textContent = msg;
  box.classList.remove("hidden");
  if (_toastTimer) clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => box.classList.add("hidden"), 2600);
}

function hasNativePlayer() {
  return Boolean(window.AndroidBridge && typeof window.AndroidBridge.playTrack === "function");
}

function getCurPlaybackTime() {
  if (hasNativePlayer() && state.nativePlay.active) return Number(state.nativePlay.currentTime || 0);
  return Number(audio.currentTime || 0);
}

function getCurPlaybackDuration() {
  if (hasNativePlayer() && state.nativePlay.active) {
    return Number(state.nativePlay.duration || state.currentTrack?.duration_sec || 0);
  }
  return Number(audio.duration || state.currentTrack?.duration_sec || 0);
}

function isPlaybackPaused() {
  if (hasNativePlayer() && state.nativePlay.active) return !state.nativePlay.playing;
  return audio.paused;
}

function seekPlaybackTo(sec) {
  const target = Math.max(0, Number(sec) || 0);
  if (hasNativePlayer() && state.nativePlay.active) {
    state.nativePlay.currentTime = target;
    window.AndroidBridge.seekTo(Math.round(target * 1000));
    const dur = getCurPlaybackDuration();
    if (dur > 0) drawWaveformCanvas(target / dur);
    return;
  }
  audio.currentTime = target;
}

function resumePlaybackAudio() {
  if (hasNativePlayer() && state.nativePlay.active) {
    window.AndroidBridge.resume();
    return;
  }
  audio.play().catch(() => {});
}

function pausePlaybackAudio() {
  if (hasNativePlayer() && state.nativePlay.active) {
    window.AndroidBridge.pause();
    return;
  }
  audio.pause();
}

function canonicalShareUrl(kind, item) {
  if (!item) return "";
  const u = item.source_url || item.url || item.id || "";
  if (typeof u === "string" && /^https?:\/\//i.test(u)) return u;
  const sk = (item.source_kind || "").toLowerCase();
  if (kind === "track") {
    if (item.video_id) return `https://music.youtube.com/watch?v=${item.video_id}`;
    if (sk === "sp" && String(item.id || "").startsWith("sp:")) {
      return `https://open.spotify.com/track/${String(item.id).slice(3)}`;
    }
  } else if (kind === "artist") {
    if (sk === "ytm" && item.id) return `https://music.youtube.com/channel/${item.id}`;
    if (sk === "sp" && item.id && !String(item.id).includes("/")) return `https://open.spotify.com/artist/${item.id}`;
  } else if (kind === "playlist") {
    if (sk === "ytm" && item.id) return `https://music.youtube.com/playlist?list=${item.id}`;
  }
  return "";
}

async function shareEntity({ title, text, url }) {
  const cleanTitle = (title || "YTM Local").trim();
  const cleanText = [text, url].filter(Boolean).join("\n");
  if (window.AndroidBridge && typeof window.AndroidBridge.shareText === "function") {
    window.AndroidBridge.shareText(cleanTitle, text || cleanTitle, url || "");
    return;
  }
  if (navigator.share) {
    try {
      await navigator.share({ title: cleanTitle, text: text || cleanTitle, url: url || undefined });
      return;
    } catch (err) {
      if (err && err.name === "AbortError") return;
    }
  }
  try {
    await navigator.clipboard.writeText(cleanText || cleanTitle);
    showToast(`Copied share link: ${cleanTitle}`);
  } catch {
    window.prompt("Copy share link:", cleanText || cleanTitle);
  }
}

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

function updateNavButtons() {
  const backBtn = el("nav-back-btn");
  const fwdBtn = el("nav-fwd-btn");
  const crumb = el("nav-crumb");
  if (backBtn) backBtn.disabled = state.navIndex <= 0;
  if (fwdBtn) fwdBtn.disabled = state.navIndex >= state.navHistory.length - 1;
  if (crumb) {
    const cur = state.navHistory[state.navIndex];
    crumb.textContent = cur?.label || "Search";
  }
}

function pushNavEntry(entry) {
  if (state._navRestoring) return;
  const cur = state.navHistory[state.navIndex];
  const same =
    cur &&
    cur.view === entry.view &&
    (cur.artistId || "") === (entry.artistId || "") &&
    (cur.playlistId || "") === (entry.playlistId || "") &&
    (cur.savedId || "") === (entry.savedId || "");
  if (same) {
    if (entry.artistData) cur.artistData = entry.artistData;
    if (entry.playlistData) cur.playlistData = entry.playlistData;
    if (entry.label) cur.label = entry.label;
    updateNavButtons();
    return;
  }
  state.navHistory = state.navHistory.slice(0, state.navIndex + 1);
  state.navHistory.push(entry);
  if (state.navHistory.length > 40) {
    state.navHistory.shift();
  }
  state.navIndex = state.navHistory.length - 1;
  updateNavButtons();
}

async function restoreNavEntry(entry) {
  if (!entry) return;
  state._navRestoring = true;
  try {
    if (entry.view === "artist" && entry.artistId) {
      if (entry.artistData) {
        switchView("artist", { skipNav: true });
        renderLoadedArtist(entry.artistData);
      } else {
        await loadArtist(entry.artistId, entry.artistSource || "ytm", { skipNav: true });
      }
    } else if (entry.view === "playlist" && (entry.playlistData || entry.playlistId)) {
      if (entry.playlistData) {
        displayLoadedCollection(entry.playlistData, { skipNav: true });
      } else {
        await loadPlaylist(entry.playlistId, { skipNav: true });
      }
    } else if (entry.view === "saved" && entry.savedId) {
      await openSavedPlaylist(entry.savedId, { skipNav: true });
    } else {
      switchView(entry.view, { skipNav: true });
    }
  } finally {
    state._navRestoring = false;
    updateNavButtons();
  }
}

el("nav-back-btn").onclick = () => {
  if (state.navIndex > 0) {
    state.navIndex -= 1;
    restoreNavEntry(state.navHistory[state.navIndex]);
  }
};
el("nav-fwd-btn").onclick = () => {
  if (state.navIndex < state.navHistory.length - 1) {
    state.navIndex += 1;
    restoreNavEntry(state.navHistory[state.navIndex]);
  }
};
window.addEventListener("keydown", (e) => {
  if (e.altKey && e.key === "ArrowLeft") {
    e.preventDefault();
    el("nav-back-btn").click();
  } else if (e.altKey && e.key === "ArrowRight") {
    e.preventDefault();
    el("nav-fwd-btn").click();
  }
});

function switchView(name, opts = {}) {
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === name);
  });
  document.querySelectorAll(".mob-nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mobAction === `view:${name}`);
  });
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${name}`);
  });
  if (!opts.skipNav && !["artist"].includes(name)) {
    const labelMap = {
      search: "Search",
      playlist: "Playlist / URL",
      saved: "Mixed Playlists",
      favorites: "Favorites",
      "ytm-lib": "My YTM Library",
      "apple-lib": "My Apple Music",
      local: state.isAndroid ? "Local Music" : "Local VLC Library",
      downloads: "Downloads",
      queue: "Queue",
      settings: "Settings & Auth",
    };
    pushNavEntry({ view: name, label: labelMap[name] || name });
  }
  if (name === "favorites") loadFavoritesView();
  if (name === "local") loadLocalLibrary();
  if (name === "downloads") refreshDownloads();
  if (name === "ytm-lib") loadYtmLibrary();
  if (name === "apple-lib") loadAppleLibrary();
  if (name === "saved") loadSavedPlaylists();
  if (name === "queue") renderQueue();
  if (name === "settings") loadSettings();
}

function setMobilePlayerOpen(open) {
  document.body.classList.toggle("mob-player-open", Boolean(open));
  if (open) {
    requestAnimationFrame(() => {
      const pb = document.querySelector(".player-bar");
      if (pb) document.body.style.setProperty("--mob-player-h", `${pb.offsetHeight}px`);
    });
  }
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
el("np-fx-btn").onclick = () => {
  if (document.body.classList.contains("is-mobile") || window.innerWidth <= 820) setMobilePlayerOpen(true);
  switchStudioTab("fx");
};

function trackThumb(t) {
  if (t.thumbnail_url) return t.thumbnail_url;
  if (t.local_path && t.id) return `/api/local/cover/${encodeURIComponent(t.id)}`;
  return "";
}

function sourceLabel(kind) {
  const map = { ytm: "YTM", sc: "SC", bc: "BANDCAMP", sp: "SPOTIFY", am: "APPLE", yt: "YT", local: "LOCAL", lfm: "LAST.FM" };
  return map[kind] || (kind || "AUDIO").toUpperCase();
}

async function runQuickSearch(q, source = "all", filter = "songs") {
  switchView("search");
  el("search-input").value = q;
  el("search-source").value = source;
  el("search-filter").value = filter;
  el("search-form").dispatchEvent(new Event("submit", { cancelable: true }));
}

async function syncFollowButton(btn, profile) {
  if (!btn || !profile || !profile.url) return;
  const sk = profile.source_kind || "ytm";
  btn.classList.remove("hidden");
  btn.disabled = true;
  let favState = false;
  try {
    const chk = await api(`/api/favorites/check?source_kind=${encodeURIComponent(sk)}&url=${encodeURIComponent(profile.url)}`);
    favState = Boolean(chk.favorited);
  } catch {}
  const paint = () => {
    btn.textContent = favState ? "★ Following" : "+ Follow";
    btn.classList.toggle("primary", favState);
  };
  paint();
  btn.disabled = false;
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      if (favState) {
        await api(`/api/favorites?source_kind=${encodeURIComponent(sk)}&url=${encodeURIComponent(profile.url)}`, { method: "DELETE" });
        favState = false;
      } else {
        await api("/api/favorites", { method: "POST", body: JSON.stringify(profile) });
        favState = true;
      }
      paint();
    } finally {
      btn.disabled = false;
    }
  };
}

async function loadFavoritesView(srcFilter = state.favoritesFilter) {
  state.favoritesFilter = srcFilter || "all";
  document.querySelectorAll("#fav-filter-bar button").forEach((b) => {
    b.classList.toggle("active", b.dataset.favSrc === state.favoritesFilter);
  });
  const box = el("fav-list");
  box.innerHTML = `<div class="empty-hint">Loading followed profiles...</div>`;
  try {
    const data = await api(`/api/favorites?source_kind=${encodeURIComponent(state.favoritesFilter)}`);
    const items = data.favorites || [];
    if (!items.length) {
      box.innerHTML = `<div class="empty-hint">No followed artists, labels, or profiles yet. Click <strong>+ Follow</strong> inside any Artist, Label, or Bandcamp/SoundCloud URL view.</div>`;
      return;
    }
    box.innerHTML = "";
    items.forEach((f) => {
      const row = document.createElement("div");
      row.className = "track-row";
      const img = document.createElement("img");
      img.className = "thumb round";
      if (f.thumbnail_url) img.src = f.thumbnail_url;
      img.onerror = () => { img.style.visibility = "hidden"; };

      const main = document.createElement("div");
      main.className = "t-main";
      main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
      main.querySelector(".t-title").textContent = f.name;
      main.querySelector(".t-sub").textContent = [f.subtitle, f.kind ? f.kind.toUpperCase() : ""].filter(Boolean).join(" • ") || f.url;

      const badges = document.createElement("div");
      badges.className = "row-gap";
      const sp = document.createElement("span");
      sp.className = "pill cyan";
      sp.textContent = sourceLabel(f.source_kind);
      badges.appendChild(sp);

      const acts = document.createElement("div");
      acts.className = "row-gap";
      const openBtn = document.createElement("button");
      openBtn.className = "btn small primary";
      openBtn.textContent = "Open";
      openBtn.onclick = () => {
        if (f.kind === "collection" || (f.url.includes("/album/") || f.url.includes("/playlist/") || f.url.includes("/sets/"))) {
          loadPlaylist(f.url);
        } else {
          loadArtist(f.url, f.source_kind || "ytm");
        }
      };
      const rmBtn = document.createElement("button");
      rmBtn.className = "btn small danger";
      rmBtn.textContent = "Unfollow";
      rmBtn.onclick = async () => {
        await api(`/api/favorites?id=${encodeURIComponent(f.id)}`, { method: "DELETE" });
        loadFavoritesView();
      };
      acts.append(openBtn, rmBtn);
      row.append(img, main, badges, acts);
      box.appendChild(row);
    });
  } catch (err) {
    box.innerHTML = `<div class="empty-hint"></div>`;
    box.firstElementChild.textContent = `Error: ${err.message}`;
  }
}
document.querySelectorAll("#fav-filter-bar button").forEach((b) => {
  b.onclick = () => loadFavoritesView(b.dataset.favSrc);
});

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

function makeArtistSpan(artistName, ctx = {}) {
  const sp = document.createElement("span");
  sp.className = "artist-link";
  sp.textContent = artistName || "Unknown Artist";
  sp.title = `Open artist page: ${sp.textContent}`;
  sp.onclick = (e) => {
    e.stopPropagation();
    openArtistFromContext({
      artist: artistName || ctx.artist || "",
      source_kind: ctx.source_kind || "",
      source_url: ctx.source_url || "",
      video_id: ctx.video_id || "",
      artist_id: ctx.artist_id || "",
    });
  };
  return sp;
}

function setArtistSubLine(containerEl, artistName, suffixText, ctx) {
  if (!containerEl) return;
  containerEl.textContent = "";
  const clean = String(artistName || "").trim();
  if (clean && clean.toLowerCase() !== "unknown artist") {
    containerEl.appendChild(makeArtistSpan(clean, ctx));
  } else {
    containerEl.appendChild(document.createTextNode(clean || "Unknown Artist"));
  }
  if (suffixText) {
    containerEl.appendChild(document.createTextNode(suffixText));
  }
}

async function openArtistFromContext(ctx = {}) {
  const artName = String(ctx.artist || "").trim();
  if (!artName && !ctx.artist_id && !ctx.source_url) return;
  if (document.body.classList.contains("mob-player-open")) {
    setMobilePlayerOpen(false);
  }
  if (ctx.artist_id && ctx.source_kind) {
    loadArtist(ctx.artist_id, ctx.source_kind);
    return;
  }
  switchView("artist", { skipNav: true });
  el("artist-hero").innerHTML = `<div class="muted">Resolving artist "${artName || "profile"}"...</div>`;
  el("artist-content").innerHTML = "";
  try {
    const qs = new URLSearchParams({
      artist: artName,
      source_kind: ctx.source_kind || "",
      source_url: ctx.source_url || "",
      video_id: ctx.video_id || "",
      artist_id: ctx.artist_id || "",
    });
    const res = await api(`/api/artist/resolve?${qs.toString()}`);
    await loadArtist(res.id, res.source || ctx.source_kind || "ytm");
  } catch (err) {
    if (artName) {
      runQuickSearch(artName, "all", "artists");
    } else {
      el("artist-hero").innerHTML = `<div class="muted">Artist resolve failed: ${err.message}</div>`;
    }
  }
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
    setArtistSubLine(main.querySelector(".t-sub"), t.artist, t.album ? ` • ${t.album}` : "", t);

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
      dlBtn.textContent = t.local_path ? "Re-save" : (state.isAndroid ? "Save" : "VLC Save");
      dlBtn.onclick = () => queueSingleDownload(t);
      actions.appendChild(dlBtn);
    }

    const shBtn = document.createElement("button");
    shBtn.className = "btn small";
    shBtn.textContent = "Share";
    shBtn.title = "Share track";
    shBtn.onclick = () => shareEntity({
      title: `${t.artist} — ${t.title}`,
      text: `${t.artist} — ${t.title}${t.album ? ` (${t.album})` : ""}`,
      url: canonicalShareUrl("track", t),
    });
    actions.appendChild(shBtn);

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
    img.onerror = () => { img.style.visibility = "hidden"; };
    const main = document.createElement("div");
    main.className = "t-main";
    main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
    main.querySelector(".t-title").textContent = a.name;
    main.querySelector(".t-sub").textContent = a.subtitle || "Artist";

    const badges = document.createElement("div");
    badges.className = "row-gap";
    if (a.source_kind) {
      const sb = document.createElement("span");
      sb.className = "pill";
      sb.textContent = sourceLabel(a.source_kind);
      badges.appendChild(sb);
    }

    const acts = document.createElement("div");
    acts.className = "row-gap";
    const openBtn = document.createElement("button");
    openBtn.className = "btn small primary";
    openBtn.textContent = a.type === "label" ? "View Label" : "View Profile";
    openBtn.onclick = () => {
      if (a.source_kind === "lfm") {
        runQuickSearch(a.name, "all", "artists");
      } else {
        loadArtist(a.id, a.source_kind || "ytm");
      }
    };
    const favBtn = document.createElement("button");
    favBtn.className = "btn small";
    acts.append(openBtn, favBtn);
    syncFollowButton(favBtn, {
      source_kind: a.source_kind || "ytm",
      kind: a.type || "artist",
      name: a.name,
      url: a.id || a.name,
      subtitle: a.subtitle || "",
      thumbnail_url: a.thumbnail_url || "",
    });
    row.append(img, main, badges, acts);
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
    img.onerror = () => { img.style.visibility = "hidden"; };
    const main = document.createElement("div");
    main.className = "t-main";
    main.innerHTML = `<div class="t-title"></div><div class="t-sub"></div>`;
    main.querySelector(".t-title").textContent = c.title;
    const subEl = main.querySelector(".t-sub");
    const extraMeta = [c.year, c.count ? `${c.count} items` : ""].filter(Boolean).join(" • ");
    if (c.author && c.author !== "Playlist" && !/^YouTube$/i.test(c.author)) {
      setArtistSubLine(subEl, c.author, extraMeta ? ` • ${extraMeta}` : "", {
        artist: c.author,
        source_kind: c.source_kind || "",
        source_url: c.id && String(c.id).includes("http") ? c.id : "",
      });
    } else {
      subEl.textContent = [c.author, extraMeta].filter(Boolean).join(" • ");
    }
    const badges = document.createElement("div");
    badges.className = "row-gap";
    if (c.source_kind) {
      const sb = document.createElement("span");
      sb.className = "pill";
      sb.textContent = sourceLabel(c.source_kind);
      badges.appendChild(sb);
    }
    const acts = document.createElement("div");
    acts.className = "row-gap";
    const openBtn = document.createElement("button");
    openBtn.className = "btn small primary";
    openBtn.textContent = "Open";
    openBtn.onclick = () => loadPlaylist(c.id);
    const shBtn = document.createElement("button");
    shBtn.className = "btn small";
    shBtn.textContent = "Share";
    shBtn.onclick = () => shareEntity({
      title: c.title || "Release",
      text: [c.author, c.title, c.year].filter(Boolean).join(" — "),
      url: canonicalShareUrl("playlist", c),
    });
    acts.append(openBtn, shBtn);
    row.append(img, main, badges, acts);
    container.appendChild(row);
  });
}

function renderArtistReleasesSection() {
  const relBox = el("artist-releases-host");
  if (!relBox || !state.artistState.data) return;
  const data = state.artistState.data;
  const allReleases = [
    ...(data.albums || []).map((x) => ({ ...x, category: x.category || "Albums" })),
    ...(data.singles || []).map((x) => ({ ...x, category: x.category || "Singles & EPs" })),
  ];
  relBox.innerHTML = "";
  if (!allReleases.length) return;

  const cats = ["All", "Albums", "Singles & EPs", "Compilations", "Appears On", "Live"];
  const counts = {};
  allReleases.forEach((r) => {
    const c = r.category || "Albums";
    counts[c] = (counts[c] || 0) + 1;
  });

  const bar = document.createElement("div");
  bar.className = "rel-toolbar";

  const titleEl = document.createElement("h2");
  titleEl.textContent = "Releases";
  titleEl.style.margin = "0";
  bar.appendChild(titleEl);

  const tabsWrap = document.createElement("div");
  tabsWrap.className = "row-gap";
  tabsWrap.style.flexWrap = "wrap";
  cats.forEach((cat) => {
    const cnt = cat === "All" ? allReleases.length : (counts[cat] || 0);
    if (cat !== "All" && cnt === 0) return;
    const key = cat === "All" ? "all" : cat;
    const b = document.createElement("button");
    b.className = `btn small${state.artistState.category === key ? " active" : ""}`;
    b.textContent = `${cat} (${cnt})`;
    b.onclick = () => {
      state.artistState.category = key;
      renderArtistReleasesSection();
    };
    tabsWrap.appendChild(b);
  });

  const sortBtn = document.createElement("button");
  sortBtn.className = "btn small";
  sortBtn.textContent = state.artistState.sort === "desc" ? "Year: Latest ↓" : "Year: Oldest ↑";
  sortBtn.onclick = () => {
    state.artistState.sort = state.artistState.sort === "desc" ? "asc" : "desc";
    renderArtistReleasesSection();
  };
  tabsWrap.appendChild(sortBtn);
  bar.appendChild(tabsWrap);
  relBox.appendChild(bar);

  const filtered = state.artistState.category === "all"
    ? [...allReleases]
    : allReleases.filter((r) => (r.category || "Albums") === state.artistState.category);

  filtered.sort((a, b) => {
    const ya = Number.parseInt(a.year || "0", 10) || 0;
    const yb = Number.parseInt(b.year || "0", 10) || 0;
    if (ya === 0 && yb === 0) return 0;
    if (ya === 0) return 1;
    if (yb === 0) return -1;
    return state.artistState.sort === "desc" ? yb - ya : ya - yb;
  });

  const grid = document.createElement("div");
  grid.className = "album-grid";
  filtered.forEach((al) => {
    const card = document.createElement("div");
    card.className = "album-card";
    card.innerHTML = `<img src="" alt="" /><div class="a-title"></div><div class="a-meta"></div>`;
    if (al.thumbnail_url) card.querySelector("img").src = al.thumbnail_url;
    card.querySelector(".a-title").textContent = al.title;
    card.querySelector(".a-meta").textContent = [al.type || al.category, al.year].filter(Boolean).join(" • ");
    card.onclick = () => loadPlaylist(al.id);
    grid.appendChild(card);
  });
  relBox.appendChild(grid);
}

function renderLoadedArtist(data) {
  state.artistState = { data, category: "all", sort: "desc" };
  const hero = el("artist-hero");
  hero.innerHTML = `
    <img src="" alt="" />
    <div style="flex:1;min-width:0">
      <div class="row-gap" style="flex-wrap:wrap">
        <h1 style="margin:0"></h1>
        <span class="pill" id="art-src-pill"></span>
      </div>
      <div class="muted small" id="art-sub"></div>
      <div class="tag-cloud" id="art-tags" style="margin-top:6px"></div>
      <div class="row-gap" style="margin-top:10px;flex-wrap:wrap">
        <button id="art-play-top" class="btn small primary">Play Top Songs</button>
        <button id="art-save-top" class="btn small accent">${state.isAndroid ? "Save Top Songs Offline" : "Save Top Songs for VLC"}</button>
        <button id="art-follow-btn" class="btn small">+ Follow</button>
        <button id="art-share-btn" class="btn small">Share</button>
      </div>
    </div>
  `;
  if (el("art-share-btn")) {
    el("art-share-btn").onclick = () => shareEntity({
      title: data.name || "Artist",
      text: `${data.name} (${sourceLabel(data.source_kind || "ytm")})`,
      url: canonicalShareUrl("artist", data),
    });
  }
  const img = hero.querySelector("img");
  if (data.thumbnail_url) img.src = data.thumbnail_url;
  else img.style.visibility = "hidden";
  hero.querySelector("h1").textContent = data.name;
  hero.querySelector("#art-src-pill").textContent = sourceLabel(data.source_kind || "ytm");
  hero.querySelector("#art-sub").textContent = data.subscribers || "";

  const tagBox = hero.querySelector("#art-tags");
  (data.tags || []).slice(0, 10).forEach((tg) => {
    const b = document.createElement("button");
    b.className = "tag-pill";
    b.style.background = data.source_kind === "bc" ? "#1da0c3" : "#475569";
    b.textContent = tg;
    b.onclick = () => runQuickSearch(tg, "all", "artists");
    tagBox.appendChild(b);
  });

  syncFollowButton(el("art-follow-btn"), {
    source_kind: data.source_kind || "ytm",
    kind: "artist",
    name: data.name,
    url: data.id,
    subtitle: data.subscribers || "",
    thumbnail_url: data.thumbnail_url || "",
  });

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
    h.textContent = "Top Songs / Tracks";
    box.appendChild(h);
    const list = document.createElement("div");
    list.className = "track-list";
    renderTrackList(list, data.top_songs);
    box.appendChild(list);
  }
  const relHost = document.createElement("div");
  relHost.id = "artist-releases-host";
  box.appendChild(relHost);
  renderArtistReleasesSection();
}

async function loadArtist(id, source = "ytm", opts = {}) {
  switchView("artist", { skipNav: true });
  el("artist-hero").innerHTML = `<div class="muted">Loading profile...</div>`;
  el("artist-content").innerHTML = "";
  try {
    const data = await api(`/api/artist?id=${encodeURIComponent(id)}&source=${encodeURIComponent(source)}`);
    renderLoadedArtist(data);
    if (!opts.skipNav) {
      pushNavEntry({
        view: "artist",
        label: `Artist: ${data.name}`,
        artistId: id,
        artistSource: source,
        artistData: data,
      });
    }
  } catch (err) {
    el("artist-hero").innerHTML = `<div class="muted"></div>`;
    el("artist-hero").firstElementChild.textContent = `Error loading artist: ${err.message}`;
  }
}

const IS_ANDROID_WEBVIEW = /Android/i.test(navigator.userAgent || "");

/* Web Audio API + Native Android ExoPlayer DSP Graph, 16-Band EQ, AutoEq, Glue Compressor, Limiter & Spectrum */
function initAudioDsp() {
  if (hasNativePlayer() || IS_ANDROID_WEBVIEW) return;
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
    f.Q.value = idx === 0 || idx === EQ_FREQS.length - 1 ? 0.707 : 2.1;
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
  if (hasNativePlayer()) {
    window.AndroidBridge.setSpeed?.(state.fx.speed);
    window.AndroidBridge.setNormalize?.(Boolean(state.fx.normalize), 900);
    window.AndroidBridge.setCrossfadeSec?.(Number(state.fx.crossfadeSec || 0));
    window.AndroidBridge.setDspConfig?.(JSON.stringify({
      eqOn: Boolean(state.fx.eqOn),
      gains: state.fx.gains,
      preampDb: Number(state.fx.preampDb || 0),
      pan: Number(state.fx.pan || 0),
      compressor: Boolean(state.fx.compressor),
      compThresh: Number(state.fx.compThresh),
      compRatio: Number(state.fx.compRatio),
      compKnee: Number(state.fx.compKnee),
      compAttackMs: Number(state.fx.compAttackMs),
      compReleaseMs: Number(state.fx.compReleaseMs),
      compMakeupDb: Number(state.fx.compMakeupDb),
      limiterOn: Boolean(state.fx.limiterOn),
      limiterCeiling: Number(state.fx.limiterCeiling),
    }));
  }
  drawEqCurve();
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
  if (el("fx-normalize")) el("fx-normalize").checked = Boolean(state.fx.normalize);
  if (el("fx-crossfade")) el("fx-crossfade").value = String(state.fx.crossfadeSec || 0);
  if (el("fx-crossfade-val")) {
    el("fx-crossfade-val").textContent = Number(state.fx.crossfadeSec || 0) > 0 ? `${state.fx.crossfadeSec}s` : "Off";
  }
  if (el("fx-pb-quality")) el("fx-pb-quality").value = state.fx.playbackQuality || "auto";
  if (el("fx-pb-format")) el("fx-pb-format").value = state.fx.playbackFormat || "auto";
}

function buildEqUi() {
  loadCustomSlots();
  const saved = localStorage.getItem("ytm_local_fx");
  if (saved) {
    try {
      const p = JSON.parse(saved);
      Object.assign(state.fx, p);
      state.fx.gains = resampleGainsTo16(state.fx.gains);
    } catch {}
  }

  // Upgrade any old saved custom 10-band slots seamlessly
  let migratedSlots = false;
  Object.keys(state.customSlots || {}).forEach((k) => {
    const sl = state.customSlots[k];
    if (sl && Array.isArray(sl.gains) && sl.gains.length !== EQ_FREQS.length) {
      sl.gains = resampleGainsTo16(sl.gains);
      migratedSlots = true;
    }
  });
  if (migratedSlots) saveCustomSlots();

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
  drawEqCurve();
  drawDynamicsCurve(0);
  applyFxParams();
  startSpectrumLoopOnce();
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
    state.fx.gains = resampleGainsTo16(slot.gains);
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
    if (typeof EQ_PRESET_PREAMPS[name] === "number") {
      state.fx.preampDb = EQ_PRESET_PREAMPS[name];
    }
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

el("fx-flat-btn")?.addEventListener("click", () => {
  state.fx.preset = "flat";
  state.fx.gains = [...EQ_PRESETS.flat];
  state.fx.preampDb = 0;
  syncEqSlidersToState();
  syncFxControlsToState();
  refreshPresetDropdown();
  applyFxParams();
  showToast("EQ & Preamp reset to Flat");
});

function applyImportedEqPreset(parsed, saveSlotPrompt = true) {
  if (!parsed || !Array.isArray(parsed.gains)) return;
  state.fx.gains = resampleGainsTo16(parsed.gains);
  state.fx.preampDb = Math.max(-12, Math.min(12, Number(parsed.preampDb || 0)));
  if (typeof parsed.compressor === "boolean") state.fx.compressor = parsed.compressor;
  if (typeof parsed.compThresh === "number") state.fx.compThresh = parsed.compThresh;
  if (typeof parsed.compRatio === "number") state.fx.compRatio = parsed.compRatio;
  if (typeof parsed.compKnee === "number") state.fx.compKnee = parsed.compKnee;
  if (typeof parsed.compMakeupDb === "number") state.fx.compMakeupDb = parsed.compMakeupDb;
  if (typeof parsed.limiterOn === "boolean") state.fx.limiterOn = parsed.limiterOn;
  if (typeof parsed.limiterCeiling === "number") state.fx.limiterCeiling = parsed.limiterCeiling;
  state.fx.eqOn = true;

  const slotName = (parsed.name || "Imported Preset").trim();
  if (saveSlotPrompt && slotName) {
    state.customSlots[slotName] = {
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
    state.fx.preset = `slot:${slotName}`;
  } else {
    state.fx.preset = "custom";
  }
  syncEqSlidersToState();
  syncFxControlsToState();
  refreshPresetDropdown();
  applyFxParams();
  showToast(`Loaded "${slotName}" (Preamp ${state.fx.preampDb} dB)`);
}

el("fx-import-btn")?.addEventListener("click", () => el("fx-import-file")?.click());
el("fx-import-file")?.addEventListener("change", async (e) => {
  const file = e.target?.files?.[0];
  if (!file) return;
  try {
    const content = await file.text();
    const res = await api("/api/eq/import", {
      method: "POST",
      body: JSON.stringify({ filename: file.name || "preset.txt", content }),
    });
    applyImportedEqPreset(res, true);
  } catch (err) {
    showToast(`Preset import error: ${err.message}`);
  } finally {
    e.target.value = "";
  }
});

el("fx-export-btn")?.addEventListener("click", () => {
  const lines = [`Preamp: ${Number(state.fx.preampDb || 0).toFixed(1)} dB`];
  EQ_FREQS.forEach((fc, i) => {
    const ftype = i === 0 ? "LSC" : i === EQ_FREQS.length - 1 ? "HSC" : "PK";
    const q = i === 0 || i === EQ_FREQS.length - 1 ? 0.71 : 2.1;
    lines.push(`Filter ${i + 1}: ON ${ftype} Fc ${fc} Hz Gain ${Number(state.fx.gains[i] || 0).toFixed(1)} dB Q ${q}`);
  });
  const apoText = lines.join("\n");
  if (hasNativePlayer() && typeof window.AndroidBridge?.shareText === "function") {
    window.AndroidBridge.shareText("EqualizerAPO 16-Band Preset", apoText, "");
    return;
  }
  const blob = new Blob([apoText], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  const pname = String(state.fx.preset || "custom").replace(/^slot:/, "").replace(/[^a-zA-Z0-9_-]+/g, "_");
  a.download = `ytm_${pname}_16band_eq.txt`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  showToast("Exported EqualizerAPO 16-band preset (.txt)");
});

async function runAutoEqSearch() {
  const q = (el("fx-autoeq-q")?.value || "").trim();
  const statusEl = el("fx-autoeq-status");
  const listEl = el("fx-autoeq-results");
  if (!listEl) return;
  if (statusEl) statusEl.textContent = q ? `Searching AutoEq for "${q}"...` : "Loading popular AutoEq models...";
  listEl.innerHTML = "";
  try {
    const data = await api(`/api/eq/autoeq/search?q=${encodeURIComponent(q)}&limit=25`);
    const items = data.items || [];
    if (statusEl) {
      statusEl.textContent = items.length
        ? `${items.length} profile(s) from ${data.total_indexed || items.length} indexed headphones.`
        : `No AutoEq match for "${q}".`;
    }
    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "autoeq-item";
      const meta = document.createElement("div");
      meta.style.minWidth = "0";
      meta.innerHTML = `<div style="font-weight:600; font-size:12px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis"></div><div class="muted" style="font-size:10.5px"></div>`;
      meta.firstElementChild.textContent = item.name;
      meta.lastElementChild.textContent = item.source || "AutoEq";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn small primary";
      btn.textContent = "Apply";
      btn.onclick = async () => {
        btn.disabled = true;
        btn.textContent = "...";
        try {
          const preset = await api("/api/eq/autoeq/fetch", {
            method: "POST",
            body: JSON.stringify({ name: item.name, rel: item.rel || "" }),
          });
          applyImportedEqPreset(preset, true);
        } catch (err) {
          showToast(`AutoEq error: ${err.message}`);
        } finally {
          btn.disabled = false;
          btn.textContent = "Apply";
        }
      };
      row.append(meta, btn);
      listEl.appendChild(row);
    });
  } catch (err) {
    if (statusEl) statusEl.textContent = `AutoEq search error: ${err.message}`;
  }
}

el("fx-autoeq-toggle")?.addEventListener("click", () => {
  const panel = el("fx-autoeq-panel");
  if (!panel) return;
  const opening = panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !opening);
  if (opening && !el("fx-autoeq-results")?.children.length) {
    runAutoEqSearch();
  }
});
let _autoEqTimer = null;
el("fx-autoeq-form")?.addEventListener("submit", (e) => {
  e.preventDefault();
  if (_autoEqTimer) clearTimeout(_autoEqTimer);
  runAutoEqSearch();
});
el("fx-autoeq-search-btn")?.addEventListener("click", () => {
  if (_autoEqTimer) clearTimeout(_autoEqTimer);
  runAutoEqSearch();
});
el("fx-autoeq-q")?.addEventListener("input", () => {
  if (_autoEqTimer) clearTimeout(_autoEqTimer);
  _autoEqTimer = setTimeout(runAutoEqSearch, 240);
});
el("fx-autoeq-q")?.addEventListener("search", () => {
  if (_autoEqTimer) clearTimeout(_autoEqTimer);
  runAutoEqSearch();
});
el("fx-autoeq-q")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    if (_autoEqTimer) clearTimeout(_autoEqTimer);
    runAutoEqSearch();
  }
});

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
      pausePlaybackAudio();
      el("btn-play").textContent = "▶";
      clearInterval(state.fx.sleepHandle);
      state.fx.sleepHandle = null;
      el("fx-sleep").value = "0";
      el("fx-sleep-status").textContent = "Sleep timer paused playback.";
    } else {
      el("fx-sleep-status").textContent = `Pauses in ${fmtTime(rem / 1000)}`;
    }
  }, 1000);
};

function evalBiquadMagDb(fHz, fcHz, gainDb, q, ftype) {
  if (Math.abs(gainDb) < 0.01) return 0;
  const fs = 48000;
  const w = (2 * Math.PI * fHz) / fs;
  const w0 = (2 * Math.PI * Math.min(fcHz, fs * 0.45)) / fs;
  const cw0 = Math.cos(w0);
  const sw0 = Math.sin(w0);
  const A = Math.pow(10, gainDb / 40);
  const alpha = sw0 / (2 * q);
  let b0, b1, b2, a0, a1, a2;
  if (ftype === "lowshelf") {
    const s2 = 2 * Math.sqrt(Math.max(A, 1e-6)) * alpha;
    b0 = A * ((A + 1) - (A - 1) * cw0 + s2);
    b1 = 2 * A * ((A - 1) - (A + 1) * cw0);
    b2 = A * ((A + 1) - (A - 1) * cw0 - s2);
    a0 = (A + 1) + (A - 1) * cw0 + s2;
    a1 = -2 * ((A - 1) + (A + 1) * cw0);
    a2 = (A + 1) + (A - 1) * cw0 - s2;
  } else if (ftype === "highshelf") {
    const s2 = 2 * Math.sqrt(Math.max(A, 1e-6)) * alpha;
    b0 = A * ((A + 1) + (A - 1) * cw0 + s2);
    b1 = -2 * A * ((A - 1) + (A + 1) * cw0);
    b2 = A * ((A + 1) + (A - 1) * cw0 - s2);
    a0 = (A + 1) - (A - 1) * cw0 + s2;
    a1 = 2 * ((A - 1) - (A + 1) * cw0);
    a2 = (A + 1) - (A - 1) * cw0 - s2;
  } else {
    b0 = 1 + alpha * A;
    b1 = -2 * cw0;
    b2 = 1 - alpha * A;
    a0 = 1 + alpha / A;
    a1 = -2 * cw0;
    a2 = 1 - alpha / A;
  }
  b0 /= a0; b1 /= a0; b2 /= a0; a1 /= a0; a2 /= a0;
  const cw = Math.cos(w), c2w = Math.cos(2 * w);
  const sw = Math.sin(w), s2w = Math.sin(2 * w);
  const nr = b0 + b1 * cw + b2 * c2w;
  const ni = -b1 * sw - b2 * s2w;
  const dr = 1 + a1 * cw + a2 * c2w;
  const di = -a1 * sw - a2 * s2w;
  const den = dr * dr + di * di;
  return den > 1e-12 ? 10 * Math.log10(Math.max((nr * nr + ni * ni) / den, 1e-12)) : 0;
}

function drawEqCurve() {
  const canvas = el("fx-eq-curve");
  if (!canvas) return;
  const c2d = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  c2d.clearRect(0, 0, w, h);

  // Subtle horizontal 0 dB center & +/- 6 dB lines
  c2d.strokeStyle = "#1c2436";
  c2d.lineWidth = 1;
  c2d.beginPath();
  c2d.moveTo(0, h / 2); c2d.lineTo(w, h / 2);
  c2d.stroke();

  // Log frequency ticks (20, 100, 1k, 10k)
  [100, 1000, 10000].forEach((fTick) => {
    const x = ((Math.log10(fTick) - Math.log10(16)) / (Math.log10(20000) - Math.log10(16))) * w;
    c2d.beginPath(); c2d.moveTo(x, 0); c2d.lineTo(x, h); c2d.stroke();
  });

  // Composite response curve
  c2d.strokeStyle = state.fx.eqOn ? "#00e5ff" : "#5b657d";
  c2d.lineWidth = 2;
  c2d.beginPath();
  const minLog = Math.log10(16);
  const maxLog = Math.log10(20000);
  for (let px = 0; px <= w; px += 2) {
    const freq = Math.pow(10, minLog + (px / w) * (maxLog - minLog));
    let db = state.fx.preampDb || 0;
    if (state.fx.eqOn) {
      for (let i = 0; i < EQ_FREQS.length; i++) {
        const ftype = i === 0 ? "lowshelf" : i === EQ_FREQS.length - 1 ? "highshelf" : "peaking";
        const q = i === 0 || i === EQ_FREQS.length - 1 ? 0.707 : 2.1;
        db += evalBiquadMagDb(freq, EQ_FREQS[i], state.fx.gains[i] || 0, q, ftype);
      }
    }
    const clamped = Math.max(-14, Math.min(14, db));
    const py = h / 2 - (clamped / 15) * (h / 2);
    if (px === 0) c2d.moveTo(px, py);
    else c2d.lineTo(px, py);
  }
  c2d.stroke();
}

let _spectrumLoopStarted = false;
let _lastAndroidMetricsAt = 0;
function startSpectrumLoopOnce() {
  if (_spectrumLoopStarted) return;
  _spectrumLoopStarted = true;
  drawSpectrumLoop();
}

function drawSpectrumLoop() {
  const canvas = el("fx-spectrum");
  if (!canvas) return;
  const c2d = canvas.getContext("2d");
  const webBins = state.dsp?.analyser ? new Uint8Array(state.dsp.analyser.frequencyBinCount) : null;

  function renderBars(arr, isNormalizedByte, gr) {
    c2d.clearRect(0, 0, canvas.width, canvas.height);
    const bars = 44;
    const gap = 2;
    const bw = (canvas.width - gap * (bars - 1)) / bars;
    for (let i = 0; i < bars; i++) {
      const val = (Number(arr?.[i]) || 0) / (isNormalizedByte ? 255 : 255);
      const h = Math.max(2, val * (canvas.height - 6));
      c2d.fillStyle = `rgba(0, 229, 255, ${0.35 + val * 0.65})`;
      c2d.fillRect(i * (bw + gap), canvas.height - h, bw, h);
    }
    if (el("fx-gr-readout")) {
      el("fx-gr-readout").textContent = `GR: ${Number(gr || 0).toFixed(1)} dB`;
    }
    drawDynamicsCurve(Number(gr || 0));
  }

  function tick(ts) {
    requestAnimationFrame(tick);
    const fxActive = el("ltab-fx")?.classList.contains("active");
    if (!fxActive) return;

    if (hasNativePlayer() && state.nativePlay.active) {
      if (ts - _lastAndroidMetricsAt < 55) return;
      _lastAndroidMetricsAt = ts;
      try {
        const raw = window.AndroidBridge.getDspMetrics?.();
        if (raw) {
          const metrics = JSON.parse(raw);
          renderBars(metrics.bars || [], true, metrics.gr || 0);
        }
      } catch {}
      return;
    }

    const analyser = state.dsp?.analyser;
    if (!analyser) return;
    const bins = webBins || new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(bins);
    const gr = (state.fx.compressor ? (state.dsp.glueComp.reduction || 0) : 0)
      + (state.fx.limiterOn ? (state.dsp.limiter.reduction || 0) : 0);
    renderBars(bins, true, gr);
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
        setArtistSubLine(el("np-artist"), trk.artist, "", trk);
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

async function openSavedPlaylist(pid, opts = {}) {
  switchView("saved", { skipNav: true });
  const pl = await api(`/api/saved_playlists/${encodeURIComponent(pid)}`);
  state.openSavedPlaylist = pl;
  if (!opts.skipNav) {
    pushNavEntry({ view: "saved", label: `Playlist: ${pl.name}`, savedId: pid });
  }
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

async function startTrack(track, seekOnStartSec = 0) {
  const useNative = hasNativePlayer();
  if (!useNative) {
    if (IS_ANDROID_WEBVIEW) {
      audio.removeAttribute("crossorigin");
    } else {
      initAudioDsp();
      if (state.audioCtx && state.audioCtx.state === "suspended") {
        state.audioCtx.resume().catch(() => {});
      }
    }
  }

  state.currentTrack = track;
  state.slicePreviewEnd = null;
  state.nativePlay.crossfadeTriggeredForKey = "";
  const tKey = String(track.id || track.video_id || track.source_url || `${track.artist}-${track.title}`);
  state.nativePlay.trackKey = tKey;
  syncPlayingHighlight();
  el("np-title").textContent = track.title;
  setArtistSubLine(el("np-artist"), track.artist, "", track);
  if (el("np-qual-pill")) el("np-qual-pill").textContent = "Resolving...";

  const art = el("np-art");
  const thumb = trackThumb(track);
  art.src = thumb || "";
  art.style.visibility = thumb ? "visible" : "hidden";

  const modeBadge = el("np-mode-badge");
  modeBadge.classList.remove("hidden");
  if (track.local_path) {
    modeBadge.textContent = (track.format || "LOCAL").toUpperCase();
    modeBadge.className = "pill good";
  } else {
    modeBadge.textContent = sourceLabel(track.source_kind);
    modeBadge.className = "pill cyan";
  }

  const dlBtn = el("np-dl-btn");
  if ((track.video_id || track.source_url || track.source_kind === "sp" || track.source_kind === "am") && !track.local_path) {
    dlBtn.classList.remove("hidden");
    dlBtn.textContent = state.isAndroid ? "Save Offline" : "Save for VLC";
    dlBtn.onclick = () => queueSingleDownload(track);
  } else {
    dlBtn.classList.add("hidden");
  }

  if (el("np-share-btn")) {
    el("np-share-btn").onclick = () => shareEntity({
      title: `${track.artist} — ${track.title}`,
      text: `${track.artist} — ${track.title}${track.album ? ` (${track.album})` : ""}`,
      url: canonicalShareUrl("track", track),
    });
  }

  // Kick off lyrics, artist bio, waveform, timings & Discover in parallel before waiting on audio buffering
  loadLyricsForCurrent(false);
  loadTrackAndArtistInfo();
  loadWaveformForCurrent(track);
  loadTimingsForCurrent(track);
  loadDiscoverForCurrent(track);

  const descQs = new URLSearchParams({
    track_id: track.id || "",
    video_id: track.video_id || "",
    source_url: track.source_url || "",
    source_kind: track.source_kind || "",
    match_query: track.match_query || `${track.artist} - ${track.title}`,
    duration_sec: String(track.duration_sec || 0),
    quality: state.fx.playbackQuality || "auto",
    fmt: state.fx.playbackFormat || "auto",
  });

  try {
    let capText = "";
    if (useNative) {
      setArtistSubLine(el("np-artist"), track.artist, " • Loading stream...", track);
      const desc = await api(`/api/play_descriptor?${descQs.toString()}`);
      if (state.nativePlay.trackKey !== tKey) return;
      capText = [desc.ext?.toUpperCase(), desc.abr ? `${desc.abr}k` : ""].filter(Boolean).join(" ") || "LOCAL";
      if (el("fx-stream-cap-note")) el("fx-stream-cap-note").textContent = desc.capabilities_note ? `${capText} • Fixed` : capText;
      if (el("np-qual-pill")) el("np-qual-pill").textContent = capText;
      setArtistSubLine(el("np-artist"), track.artist, "", track);
      state.nativePlay.active = true;
      state.nativePlay.currentTime = seekOnStartSec || 0;
      state.nativePlay.duration = Number(track.duration_sec || 0);
      window.AndroidBridge.playTrack(JSON.stringify({
        url: desc.url,
        mode: desc.mode || "proxy",
        headers: desc.http_headers || {},
        mimeType: desc.mime_type || "audio/mp4",
        title: track.title || "Track",
        artist: track.artist || "Unknown Artist",
        album: track.album || "",
        artworkUrl: thumb || "",
        durationMs: Math.round(Number(track.duration_sec || 0) * 1000),
        seekMs: Math.round(Math.max(0, seekOnStartSec) * 1000),
        trackKey: tKey,
        crossfadeSec: Number(state.fx.crossfadeSec || 0),
        normalize: Boolean(state.fx.normalize),
        speed: Number(state.fx.speed || 1.0),
      }));
      el("btn-play").textContent = "❚❚";
    } else {
      state.nativePlay.active = false;
      if (track.local_path) {
        audio.src = `/api/local/audio/${encodeURIComponent(track.id)}`;
        capText = (track.format || "LOCAL").toUpperCase();
      } else {
        audio.src = `/api/stream_track?${descQs.toString()}`;
        capText = `${(state.fx.playbackFormat || "auto").toUpperCase()} / ${(state.fx.playbackQuality || "auto").toUpperCase()}`;
      }
      if (el("fx-stream-cap-note")) el("fx-stream-cap-note").textContent = capText;
      if (el("np-qual-pill")) el("np-qual-pill").textContent = capText;
      audio.playbackRate = state.fx.speed;
      audio.load();
      if (seekOnStartSec > 0) {
        const setSeek = () => { audio.currentTime = seekOnStartSec; audio.removeEventListener("loadedmetadata", setSeek); };
        audio.addEventListener("loadedmetadata", setSeek);
      }
      await audio.play();
      el("btn-play").textContent = "❚❚";
    }
  } catch (err) {
    console.warn("Playback start:", err);
    setArtistSubLine(el("np-artist"), track.artist, ` • Playback error: ${err?.message || err}`, track);
    if (el("np-qual-pill")) el("np-qual-pill").textContent = "Error";
  }

  if (!useNative && "mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: track.title,
      artist: track.artist,
      album: track.album || "",
      artwork: thumb ? [{ src: thumb, sizes: "512x512" }] : [],
    });
  }
}

function stopPlayback() {
  state.slicePreviewEnd = null;
  if (hasNativePlayer() && state.nativePlay.active) {
    window.AndroidBridge.stop();
    state.nativePlay.playing = false;
    state.nativePlay.currentTime = 0;
  } else {
    audio.pause();
    audio.currentTime = 0;
  }
  el("btn-play").textContent = "▶";
  el("time-cur").textContent = "0:00";
  el("seek-bar").value = "0";
  drawWaveformCanvas(0);
}

async function triggerRadioAppend(playAfter = false) {
  if (state.radioFetching || !state.currentTrack) return;
  const mode = state.radioMode === "off" ? "similar_1_9" : state.radioMode;
  state.radioFetching = true;
  const seedBtn = el("btn-radio-seed");
  if (seedBtn) seedBtn.disabled = true;
  try {
    const exclude_ids = state.queue.flatMap((t) => [t.id, t.video_id].filter(Boolean));
    const res = await api("/api/radio/next", {
      method: "POST",
      body: JSON.stringify({
        mode,
        seed_track: state.currentTrack,
        exclude_ids,
        count: 10,
      }),
    });
    const nextTracks = res.tracks || [];
    if (nextTracks.length) {
      const startAt = state.queue.length;
      state.queue.push(...nextTracks);
      persistQueue();
      if (playAfter) {
        state.queueIndex = startAt;
        persistQueue();
        startTrack(state.queue[state.queueIndex]);
      }
    }
  } catch (err) {
    console.warn("Radio next error:", err);
  } finally {
    state.radioFetching = false;
    if (seedBtn) seedBtn.disabled = false;
  }
}

function nextTrack() {
  if (!state.queue.length) return;
  if (state.shuffle) {
    state.queueIndex = Math.floor(Math.random() * state.queue.length);
  } else if (state.queueIndex + 1 < state.queue.length) {
    state.queueIndex += 1;
  } else if (state.repeat) {
    state.queueIndex = 0;
  } else if (state.radioMode !== "off" && state.currentTrack) {
    triggerRadioAppend(true);
    return;
  } else {
    return;
  }
  persistQueue();
  startTrack(state.queue[state.queueIndex]);
}

function prevTrack() {
  if (!state.queue.length) return;
  if (getCurPlaybackTime() > 3) {
    seekPlaybackTo(0);
    return;
  }
  state.queueIndex = state.queueIndex > 0 ? state.queueIndex - 1 : 0;
  persistQueue();
  startTrack(state.queue[state.queueIndex]);
}

el("btn-play").onclick = () => {
  if (!hasNativePlayer()) {
    initAudioDsp();
    if (state.audioCtx && state.audioCtx.state === "suspended") state.audioCtx.resume().catch(() => {});
  }
  if (!state.currentTrack || (!state.nativePlay.active && !audio.src)) {
    if (state.queue.length && state.queueIndex >= 0) {
      startTrack(state.queue[state.queueIndex]);
    }
    return;
  }
  if (isPlaybackPaused()) {
    resumePlaybackAudio();
    el("btn-play").textContent = "❚❚";
  } else {
    pausePlaybackAudio();
    el("btn-play").textContent = "▶";
  }
};
el("btn-stop").onclick = stopPlayback;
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
el("radio-mode").onchange = (e) => {
  state.radioMode = e.target.value || "off";
};
el("btn-radio-seed").onclick = () => {
  if (!state.currentTrack) return;
  triggerRadioAppend(false);
};

/* SoundCloud-Style Waveform Envelope Renderer & Scrubbing */
function drawWaveformCanvas(progressRatio = 0) {
  const cvs = el("waveform-canvas");
  if (!cvs) return;
  const ctx = cvs.getContext("2d");
  const w = cvs.width;
  const h = cvs.height;
  ctx.clearRect(0, 0, w, h);

  const peaks = state.waveform.peaks?.length
    ? state.waveform.peaks
    : Array.from({ length: 120 }, (_, i) => 0.16 + 0.1 * Math.sin(i * 0.4));
  const n = peaks.length;
  const barGap = 1;
  const barW = Math.max(1.5, (w - (n - 1) * barGap) / n);
  const splitX = Math.max(0, Math.min(1, progressRatio)) * w;

  for (let i = 0; i < n; i++) {
    const x = i * (barW + barGap);
    const bh = Math.max(2, peaks[i] * (h - 2));
    const y = h - bh;
    ctx.fillStyle = x <= splitX ? "#00e5ff" : "#323c52";
    ctx.fillRect(x, y, barW, bh);
  }
  if (progressRatio > 0 && progressRatio <= 1) {
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(Math.min(w - 1.5, splitX), 0, 1.5, h);
  }
}

async function loadWaveformForCurrent(track) {
  const key = track.id || track.video_id || track.source_url || `${track.artist}-${track.title}`;
  state.waveform = { trackKey: key, peaks: [], duration: track.duration_sec || 0, dragging: false };
  drawWaveformCanvas(0);
  try {
    const qs = new URLSearchParams({
      track_id: track.id || "",
      video_id: track.video_id || "",
      source_url: track.source_url || "",
      source_kind: track.source_kind || "",
      match_query: track.match_query || `${track.artist} - ${track.title}`,
      duration_sec: String(track.duration_sec || 0),
      bars: "160",
    });
    const res = await api(`/api/waveform?${qs.toString()}`);
    if (state.waveform.trackKey === key && Array.isArray(res.peaks) && res.peaks.length) {
      state.waveform.peaks = res.peaks;
      const dur = getCurPlaybackDuration();
      drawWaveformCanvas(dur > 0 ? getCurPlaybackTime() / dur : 0);
    }
  } catch {}
}

function seekWaveformAtEvent(ev) {
  const wrap = el("waveform-wrap");
  if (!wrap) return;
  const rect = wrap.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
  const dur = getCurPlaybackDuration();
  if (dur > 0) {
    seekPlaybackTo(ratio * dur);
    drawWaveformCanvas(ratio);
  }
}
el("waveform-wrap").addEventListener("pointerdown", (e) => {
  state.waveform.dragging = true;
  el("waveform-wrap").setPointerCapture(e.pointerId);
  seekWaveformAtEvent(e);
});
el("waveform-wrap").addEventListener("pointermove", (e) => {
  if (state.waveform.dragging) seekWaveformAtEvent(e);
});
el("waveform-wrap").addEventListener("pointerup", () => {
  state.waveform.dragging = false;
});

function handlePlaybackTimeProgress(curSec, durSec) {
  const dur = durSec || (state.currentTrack ? state.currentTrack.duration_sec : 0) || 0;
  el("time-cur").textContent = fmtTime(curSec);
  el("time-dur").textContent = fmtTime(dur);
  if (dur > 0 && !el("seek-bar").matches(":active")) {
    el("seek-bar").value = String(Math.floor((curSec / dur) * 1000));
  }
  drawWaveformCanvas(dur > 0 ? curSec / dur : 0);
  if (state.slicePreviewEnd !== null && curSec >= state.slicePreviewEnd) {
    pausePlaybackAudio();
    state.slicePreviewEnd = null;
  }
  highlightActiveLyric();

  // Trigger dual-deck crossfade seamlessly just before track end
  const xf = Number(state.fx.crossfadeSec || 0);
  if (
    hasNativePlayer() &&
    state.nativePlay.active &&
    xf > 0 &&
    dur > xf + 4 &&
    curSec >= dur - xf &&
    state.nativePlay.crossfadeTriggeredForKey !== state.nativePlay.trackKey
  ) {
    state.nativePlay.crossfadeTriggeredForKey = state.nativePlay.trackKey;
    if (state.queueIndex + 1 < state.queue.length || state.shuffle || state.repeat || state.radioMode !== "off") {
      nextTrack();
    }
  }
}

window.onAndroidPlayerEvent = function (ev) {
  if (!ev || typeof ev !== "object") return;
  if (ev.type === "timeupdate") {
    state.nativePlay.currentTime = Number(ev.positionMs || 0) / 1000;
    if (ev.durationMs > 0) state.nativePlay.duration = Number(ev.durationMs) / 1000;
    state.nativePlay.playing = Boolean(ev.playing);
    el("btn-play").textContent = state.nativePlay.playing ? "❚❚" : "▶";
    handlePlaybackTimeProgress(state.nativePlay.currentTime, state.nativePlay.duration);
  } else if (ev.type === "state") {
    state.nativePlay.playing = Boolean(ev.playing);
    el("btn-play").textContent = state.nativePlay.playing ? "❚❚" : "▶";
    if (ev.durationMs > 0) state.nativePlay.duration = Number(ev.durationMs) / 1000;
  } else if (ev.type === "ended") {
    if (state.nativePlay.trackKey && ev.trackKey && state.nativePlay.trackKey !== ev.trackKey) return;
    if (state.repeat && state.queue.length <= 1) {
      seekPlaybackTo(0);
      resumePlaybackAudio();
    } else {
      nextTrack();
    }
  } else if (ev.type === "error" && state.currentTrack) {
    el("btn-play").textContent = "▶";
    el("np-artist").textContent = `${state.currentTrack.artist} • Playback error: ${ev.message || "stream failed"}`;
  }
};

audio.addEventListener("ended", () => {
  if (hasNativePlayer() && state.nativePlay.active) return;
  if (state.repeat && state.queue.length <= 1) {
    audio.currentTime = 0;
    audio.play();
  } else {
    nextTrack();
  }
});
audio.addEventListener("play", () => { el("btn-play").textContent = "❚❚"; });
audio.addEventListener("pause", () => { el("btn-play").textContent = "▶"; });
audio.addEventListener("error", () => {
  if (hasNativePlayer() && state.nativePlay.active) return;
  const code = audio.error?.code || 0;
  const msg = audio.error?.message || `MediaError(${code})`;
  if (state.currentTrack) {
    el("np-artist").textContent = `${state.currentTrack.artist} • Audio error: ${msg}`;
  }
});

audio.addEventListener("timeupdate", () => {
  if (hasNativePlayer() && state.nativePlay.active) return;
  handlePlaybackTimeProgress(audio.currentTime || 0, audio.duration || 0);
});

el("seek-bar").addEventListener("input", () => {
  const dur = getCurPlaybackDuration();
  if (dur > 0) {
    const tSec = (Number(el("seek-bar").value) / 1000) * dur;
    seekPlaybackTo(tSec);
    drawWaveformCanvas(tSec / dur);
  }
});
el("vol-bar").addEventListener("input", () => {
  const v = Number(el("vol-bar").value);
  audio.volume = v;
  if (hasNativePlayer()) window.AndroidBridge.setVolume?.(v);
});

if (!hasNativePlayer() && "mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("play", () => audio.play());
  navigator.mediaSession.setActionHandler("pause", () => audio.pause());
  navigator.mediaSession.setActionHandler("nexttrack", nextTrack);
  navigator.mediaSession.setActionHandler("previoustrack", prevTrack);
}

/* Search */
el("search-source").addEventListener("change", () => {
  const src = el("search-source").value;
  const f = el("search-filter");
  if (src === "soundcloud" || src === "youtube") {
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

function displayLoadedCollection(data, opts = {}) {
  switchView("playlist", { skipNav: true });
  state.currentPlaylist = data;
  if (!opts.skipNav) {
    pushNavEntry({
      view: "playlist",
      label: data.title || "Playlist / URL",
      playlistId: data.id || "",
      playlistData: data,
    });
  }
  el("pl-title").textContent = data.title || "Loaded";
  const tCount = (data.tracks || []).length;
  const cCount = (data.collections || []).length;
  el("pl-subtitle").textContent = [tCount ? `${tCount} tracks` : "", cCount ? `${cCount} releases` : ""].filter(Boolean).join(" • ") || "Empty";

  const followBtn = el("pl-follow-btn");
  if (followBtn && data.id) {
    let profileUrl = data.id;
    let pKind = "collection";
    if ((data.source_kind === "bc" || data.id.includes("bandcamp.com")) && data.id.includes("bandcamp.com")) {
      try {
        const u = new URL(data.id);
        profileUrl = `${u.origin}/music`;
        pKind = u.pathname === "/music" || u.pathname === "/" ? "label" : "profile";
      } catch {}
    } else if (data.id.includes("soundcloud.com")) {
      pKind = "profile";
    }
    syncFollowButton(followBtn, {
      source_kind: data.source_kind || "ytm",
      kind: pKind,
      name: data.title || profileUrl,
      url: profileUrl,
      subtitle: `${sourceLabel(data.source_kind || "ytm")} ${pKind}`,
      thumbnail_url: data.thumbnail_url || "",
    });
  } else if (followBtn) {
    followBtn.classList.add("hidden");
  }

  const plShareBtn = el("pl-share-btn");
  if (plShareBtn) {
    if (data.id || tCount || cCount) {
      plShareBtn.classList.remove("hidden");
      plShareBtn.onclick = () => shareEntity({
        title: data.title || "Playlist / Album",
        text: `${data.title || "Release"} (${tCount || cCount} items)`,
        url: canonicalShareUrl("playlist", data),
      });
    } else {
      plShareBtn.classList.add("hidden");
    }
  }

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

async function loadPlaylist(idOrUrl, opts = {}) {
  switchView("playlist", { skipNav: true });
  el("pl-input").value = idOrUrl;
  el("pl-collections").innerHTML = "";
  el("pl-tracks").innerHTML = `<div class="empty-hint">Loading URL / playlist...</div>`;
  el("pl-follow-btn")?.classList.add("hidden");
  el("pl-sync-all").classList.add("hidden");
  el("pl-play-all").classList.add("hidden");
  try {
    const data = await api(`/api/ytm/playlist?id=${encodeURIComponent(idOrUrl)}`);
    displayLoadedCollection(data, opts);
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
  if (el("set-pb-quality")) el("set-pb-quality").value = s.playback_quality || "auto";
  if (el("set-pb-format")) el("set-pb-format").value = s.playback_format || "auto";
  if (el("set-sync-dl")) el("set-sync-dl").checked = s.sync_download_quality !== false;
  el("set-lrc").checked = Boolean(s.write_lrc_sidecar);
  el("set-embed-lyr").checked = Boolean(s.embed_lyrics);
  el("set-loudnorm").checked = Boolean(s.loudnorm_export);
  if (el("set-discogs-token")) el("set-discogs-token").value = s.discogs_token || "";
  if (el("set-lastfm-key")) el("set-lastfm-key").value = s.lastfm_api_key || "";
  state.fx.playbackQuality = s.playback_quality || "auto";
  state.fx.playbackFormat = s.playback_format || "auto";
  state.fx.syncDownloadQuality = s.sync_download_quality !== false;
  state.fx.crossfadeSec = Number(s.crossfade_sec || 0);
  state.fx.normalize = Boolean(s.normalize_playback);
  syncFxControlsToState();
  applyFxParams();
  updateAuthPill(a.authenticated);
  updateAppleAuthPill(Boolean(am?.authenticated));
}

if (el("disc-keys-save-btn")) {
  el("disc-keys-save-btn").onclick = async () => {
    try {
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({
          discogs_token: (el("set-discogs-token")?.value || "").trim(),
          lastfm_api_key: (el("set-lastfm-key")?.value || "").trim(),
        }),
      });
      el("disc-keys-msg").textContent = "Discovery API keys saved.";
    } catch (err) {
      el("disc-keys-msg").textContent = `Error: ${err.message}`;
    }
  };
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
        playback_quality: el("set-pb-quality")?.value || "auto",
        playback_format: el("set-pb-format")?.value || "auto",
        sync_download_quality: el("set-sync-dl") ? Boolean(el("set-sync-dl").checked) : true,
        crossfade_sec: Number(state.fx.crossfadeSec || 0),
        normalize_playback: Boolean(state.fx.normalize),
        write_lrc_sidecar: el("set-lrc").checked,
        embed_lyrics: el("set-embed-lyr").checked,
        loudnorm_export: el("set-loudnorm").checked,
      }),
    });
    state.fx.playbackQuality = el("set-pb-quality")?.value || "auto";
    state.fx.playbackFormat = el("set-pb-format")?.value || "auto";
    state.fx.syncDownloadQuality = el("set-sync-dl") ? Boolean(el("set-sync-dl").checked) : true;
    syncFxControlsToState();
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

/* Genius-First Annotated Lyrics + Synced LRC & Tap-to-Sync Studio */
async function loadLyricsForCurrent(forceRefresh) {
  const t = state.currentTrack;
  if (!t) return;
  const reqKey = state.nativePlay.trackKey;
  el("lyr-track-title").textContent = t.title;
  setArtistSubLine(el("lyr-track-meta"), t.artist, "", t);
  el("lyr-scroll").innerHTML = `<div class="empty-hint">Fetching Genius / Bandcamp / synced lyrics...</div>`;

  const qs = new URLSearchParams({
    title: t.title,
    artist: t.artist,
    album: t.album || "",
    duration_sec: String(t.duration_sec || 0),
    track_id: t.id || "",
    video_id: t.video_id || "",
    source_url: t.source_url || "",
    source_kind: t.source_kind || "",
    force_refresh: String(Boolean(forceRefresh)),
  });
  try {
    const data = await api(`/api/lyrics?${qs.toString()}`);
    if (state.nativePlay.trackKey !== reqKey) return;
    state.lyrics = data;
    renderLyricsPanel();
  } catch (err) {
    if (state.nativePlay.trackKey !== reqKey) return;
    el("lyr-scroll").innerHTML = `<div class="empty-hint"></div>`;
    el("lyr-scroll").firstElementChild.textContent = `Lyrics error: ${err.message}`;
  }
}

el("lyr-refetch-btn").onclick = () => loadLyricsForCurrent(true);
el("lyr-mode-genius").onclick = () => {
  state.lyricsMode = "genius";
  renderLyricsPanel();
};
el("lyr-mode-synced").onclick = () => {
  state.lyricsMode = "synced";
  renderLyricsPanel();
};

function renderLyricsPanel() {
  const lyr = state.lyrics;
  const gMode = state.lyricsMode !== "synced";
  el("lyr-mode-genius").classList.toggle("active", gMode);
  el("lyr-mode-synced").classList.toggle("active", !gMode);
  el("lyr-nudge-bar")?.classList.toggle("hidden", gMode);

  const extLink = el("lyr-ext-link");
  if (extLink) {
    if (lyr.genius_url) {
      extLink.href = lyr.genius_url;
      extLink.classList.remove("hidden");
    } else {
      extLink.classList.add("hidden");
    }
  }

  const activeSrc = gMode ? (lyr.genius_source || lyr.source || "none") : (lyr.source || "none");
  el("lyr-source-badge").textContent = String(activeSrc).toUpperCase();
  el("offset-val").textContent = `${((lyr.offset_ms || 0) / 1000).toFixed(1)}s`;
  el("lyr-editor").value = lyr.lrc_text || lyr.genius_text || lyr.plain_text || "";

  const box = el("lyr-scroll");
  box.innerHTML = "";

  if (gMode) {
    const txt = lyr.genius_text || lyr.plain_text || "";
    const anns = lyr.annotations || [];
    if (!txt) {
      const checked = (lyr.checked_sources || ["Genius", "DuckDuckGo Web", "Bandcamp", "LRCLIB", "YTM"]).join(", ");
      const hint = document.createElement("div");
      hint.className = "empty-hint";
      hint.textContent = `No lyrics found across ${checked}. Paste lyrics in "Tap-Sync" or switch to Synced (LRC).`;
      box.appendChild(hint);
      return;
    }

    if (anns.length) {
      const hdr = document.createElement("div");
      hdr.className = "small muted";
      hdr.textContent = `${anns.length} clickable Genius annotation(s) highlighted below — click a highlighted line to read.`;
      box.appendChild(hdr);
    }

    const lines = txt.split(/\r?\n/);
    lines.forEach((rawLine) => {
      const clean = rawLine.trim();
      if (!clean) {
        const spacer = document.createElement("div");
        spacer.style.height = "6px";
        box.appendChild(spacer);
        return;
      }
      const cLow = clean.toLowerCase();
      const matchedAnn = anns.find((a) => {
        const fLow = String(a.fragment || "").trim().toLowerCase();
        if (!fLow || fLow.length < 6) return false;
        const fFirst = fLow.split(/\r?\n/)[0].trim();
        return cLow.includes(fFirst) || (clean.length >= 8 && fLow.includes(cLow));
      });

      const lineDiv = document.createElement("div");
      lineDiv.className = `lyr-ann-line${matchedAnn ? " has-ann" : ""}`;
      lineDiv.textContent = rawLine;
      if (matchedAnn) {
        const badge = document.createElement("span");
        badge.className = "lyr-ann-badge";
        badge.textContent = "Note";
        lineDiv.appendChild(badge);
        let cardEl = null;
        lineDiv.onclick = () => {
          if (cardEl && cardEl.parentElement) {
            cardEl.remove();
            cardEl = null;
            return;
          }
          cardEl = document.createElement("div");
          cardEl.className = "lyr-ann-card";
          const head = document.createElement("div");
          head.className = "small muted";
          head.style.marginBottom = "4px";
          head.textContent = `Genius Annotation (${matchedAnn.votes >= 0 ? `+${matchedAnn.votes}` : matchedAnn.votes} votes)`;
          const body = document.createElement("div");
          body.textContent = matchedAnn.body;
          cardEl.append(head, body);
          lineDiv.insertAdjacentElement("afterend", cardEl);
        };
      }
      box.appendChild(lineDiv);
    });
    return;
  }

  if (lyr.is_synced && lyr.lines?.length) {
    lyr.lines.forEach((line, idx) => {
      const div = document.createElement("div");
      div.className = "lyr-line";
      div.dataset.idx = String(idx);
      div.textContent = line.text || "♪";
      div.onclick = () => {
        seekPlaybackTo((line.time_ms + lyr.offset_ms) / 1000);
      };
      box.appendChild(div);
    });
    highlightActiveLyric();
  } else if (lyr.plain_text || lyr.genius_text) {
    const div = document.createElement("div");
    div.className = "lyr-plain";
    div.textContent = lyr.plain_text || lyr.genius_text;
    box.appendChild(div);
  } else {
    box.innerHTML = `<div class="empty-hint">No synced lyrics found. Paste lyrics in "Tap-Sync" to timestamp &amp; embed.</div>`;
  }
}

function highlightActiveLyric() {
  const lyr = state.lyrics;
  if (!lyr.is_synced || !lyr.lines?.length || state.lyricsMode !== "synced") return;
  const nowMs = getCurPlaybackTime() * 1000;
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
  const tag = fmtLrcMs(getCurPlaybackTime() * 1000);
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

/* Timings Detection, Split Album Downloader & Discover Hub */
async function loadTimingsForCurrent(track) {
  const box = el("timings-box");
  const listEl = el("timings-list");
  const txtEl = el("split-tracklist");
  const srcEl = el("timings-source");
  if (!box) return;
  box.classList.add("hidden");
  listEl.innerHTML = "";
  txtEl.value = "";
  el("split-status").textContent = "";

  try {
    const qs = new URLSearchParams({
      track_id: track.id || "",
      video_id: track.video_id || "",
      source_url: track.source_url || "",
      source_kind: track.source_kind || "",
      duration_sec: String(track.duration_sec || 0),
    });
    const res = await api(`/api/timings?${qs.toString()}`);
    const items = res.timings || [];
    state.timings = { source: res.source || "none", items, text: res.tracklist_text || "" };
    const isLong = (track.duration_sec || 0) >= 420 || Boolean(track.local_path);
    if (!items.length && !isLong) return;

    box.classList.remove("hidden");
    srcEl.textContent = (res.source || "manual").toUpperCase();
    txtEl.value = res.tracklist_text || "";
    items.forEach((c) => {
      const row = document.createElement("div");
      row.className = "timing-row";
      const ts = document.createElement("span");
      ts.className = "timing-ts";
      ts.textContent = c.start_str;
      const lbl = document.createElement("span");
      lbl.style.flex = "1";
      lbl.style.minWidth = "0";
      lbl.textContent = c.artist ? `${c.artist} — ${c.title}` : c.title;
      row.append(ts, lbl);
      row.onclick = () => {
        seekPlaybackTo(Number(c.start || 0));
        if (isPlaybackPaused()) resumePlaybackAudio();
      };
      listEl.appendChild(row);
    });
  } catch {}
}

if (el("split-export-btn")) {
  el("split-export-btn").onclick = async () => {
    const t = state.currentTrack;
    if (!t) return;
    el("split-status").textContent = "Queuing tracklist split export...";
    try {
      const res = await api("/api/download/split", {
        method: "POST",
        body: JSON.stringify({
          id: t.id || "",
          video_id: t.video_id || "",
          source_url: t.source_url || "",
          source_kind: t.source_kind || "ytm",
          match_query: t.match_query || `${t.artist} - ${t.title}`,
          title: t.title || "Album",
          artist: t.artist || "Unknown Artist",
          album: t.album || t.title || "",
          thumbnail_url: t.thumbnail_url || "",
          tracklist_text: el("split-tracklist").value,
          snap: Boolean(el("split-snap")?.checked),
        }),
      });
      el("split-status").textContent = `Split job queued (${res.job_id}). Check Downloads tab for progress.`;
      refreshDownloads();
    } catch (err) {
      el("split-status").textContent = `Split error: ${err.message}`;
    }
  };
}

async function runDiscoverWeb(preset = "custom", customQuery = "") {
  const t = state.currentTrack;
  const resBox = el("disc-web-results");
  if (!resBox) return;
  resBox.innerHTML = `<div class="muted small">Searching web...</div>`;
  try {
    const qs = new URLSearchParams({
      q: customQuery,
      preset,
      artist: t?.artist || "",
      title: t?.title || "",
      album: t?.album || "",
    });
    const res = await api(`/api/discover/web?${qs.toString()}`);
    if (customQuery === "" && el("disc-web-input")) {
      el("disc-web-input").value = res.query || "";
    }
    const items = res.results || [];
    resBox.innerHTML = "";
    if (!items.length) {
      resBox.innerHTML = `<div class="muted small">No web results found.</div>`;
      return;
    }
    items.slice(0, 8).forEach((item) => {
      const row = document.createElement("div");
      row.className = "mini-row";
      const main = document.createElement("div");
      main.className = "mini-row-main";
      const a = document.createElement("a");
      a.className = "mini-row-title";
      a.style.display = "block";
      a.style.color = "var(--accent)";
      a.style.textDecoration = "none";
      a.href = item.url || "#";
      a.target = "_blank";
      a.rel = "noopener";
      a.textContent = item.title || item.url;
      const sub = document.createElement("div");
      sub.className = "mini-row-sub";
      sub.textContent = item.snippet || item.url || "";
      main.append(a, sub);
      row.appendChild(main);
      resBox.appendChild(row);
    });
  } catch (err) {
    resBox.innerHTML = `<div class="muted small"></div>`;
    resBox.firstElementChild.textContent = `Search error: ${err.message}`;
  }
}

el("disc-web-form")?.addEventListener("submit", (e) => {
  e.preventDefault();
  const q = (el("disc-web-input")?.value || "").trim();
  if (q) runDiscoverWeb("custom", q);
});

async function loadDiscoverForCurrent(track) {
  const body = el("discover-body");
  const chipsBox = el("disc-web-chips");
  const dlBox = el("disc-web-datalist");
  if (!body) return;
  el("disc-web-results").innerHTML = "";
  body.innerHTML = `<div class="muted small">Loading Discogs, tags, Song DNA &amp; recommendations...</div>`;

  try {
    const qs = new URLSearchParams({
      video_id: track.video_id || "",
      source_url: track.source_url || "",
      source_kind: track.source_kind || "",
      artist: track.artist || "",
      title: track.title || "",
      album: track.album || "",
      track_id: track.id || "",
    });
    const data = await api(`/api/discover?${qs.toString()}`);
    if (state.currentTrack?.id !== track.id) return;
    state.discoverData = data;

    if (chipsBox && dlBox) {
      chipsBox.innerHTML = "";
      dlBox.innerHTML = "";
      (data.quick_queries || []).forEach((qq) => {
        const opt = document.createElement("option");
        opt.value = qq.query;
        opt.label = qq.label;
        dlBox.appendChild(opt);

        const ch = document.createElement("button");
        ch.type = "button";
        ch.className = "chip-btn";
        ch.textContent = qq.label;
        ch.onclick = () => {
          el("disc-web-input").value = qq.query;
          runDiscoverWeb(qq.id, "");
        };
        chipsBox.appendChild(ch);
      });
    }

    body.innerHTML = "";

    // 1. Tags / Keywords Cloud (color-coded by source, uniform size, white text)
    if (data.tags?.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "Tags & Keywords (Last.fm • SoundCloud • Bandcamp • Discogs • Apple)";
      const cloud = document.createElement("div");
      cloud.className = "tag-cloud";
      data.tags.forEach((tg) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "tag-pill";
        b.style.background = tg.bg || "#475569";
        b.style.color = tg.fg || "#ffffff";
        b.title = `Source: ${tg.source}`;
        b.textContent = tg.tag;
        b.onclick = () => runQuickSearch(tg.tag, "all", "artists");
        cloud.appendChild(b);
      });
      sec.append(h, cloud);
      body.appendChild(sec);
    }

    // 2. Discogs Profile & Release Disambiguation
    const dg = data.discogs || {};
    if ((dg.artists && dg.artists.length) || dg.selected_artist || dg.release) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = dg.connected ? "Discogs Database (API Connected)" : "Discogs Disambiguation & Links";
      sec.appendChild(h);

      if (dg.artists?.length) {
        const rowWrap = document.createElement("div");
        rowWrap.className = "chip-row";
        dg.artists.slice(0, 6).forEach((da) => {
          const a = document.createElement("a");
          a.className = "chip-btn";
          a.href = da.url || "#";
          a.target = "_blank";
          a.rel = "noopener";
          a.textContent = da.title;
          rowWrap.appendChild(a);
        });
        sec.appendChild(rowWrap);
      }

      if (dg.selected_artist) {
        const sa = dg.selected_artist;
        const p = document.createElement("div");
        p.className = "small";
        p.textContent = sa.profile || (sa.members?.length ? `Members: ${sa.members.join(", ")}` : "");
        if (p.textContent) sec.appendChild(p);
      }

      if (dg.release) {
        const rel = dg.release;
        const rCard = document.createElement("div");
        rCard.className = "mini-row";
        const main = document.createElement("div");
        main.className = "mini-row-main";
        const a = document.createElement("a");
        a.className = "mini-row-title";
        a.style.color = "var(--accent)";
        a.href = rel.url || "#";
        a.target = "_blank";
        a.rel = "noopener";
        a.textContent = rel.title || "Discogs Release";
        const sub = document.createElement("div");
        sub.className = "mini-row-sub";
        sub.textContent = [rel.year, (rel.labels || []).join(", "), (rel.formats || []).join(", "), rel.catno].filter(Boolean).join(" • ") || rel.notes || "";
        main.append(a, sub);
        rCard.appendChild(main);
        sec.appendChild(rCard);
      }
      body.appendChild(sec);
    }

    // 3. Song DNA
    const dnaEntries = Object.entries(data.dna || {});
    if (dnaEntries.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "Song DNA & Audio Profile";
      const grid = document.createElement("div");
      grid.className = "dna-grid";
      const labels = {
        bpm: "BPM",
        release_date: "Release Date",
        gain_db: "ReplayGain (dB)",
        popularity_rank: "Rank",
        codec: "Codec",
        sample_rate: "Sample Rate",
        bitrate: "Bitrate",
        channels: "Channels",
        integrated_lufs: "Loudness",
        dynamic_range: "Dynamic Range",
      };
      dnaEntries.forEach(([k, v]) => {
        const cell = document.createElement("div");
        cell.className = "dna-cell";
        cell.innerHTML = `<div class="dna-label"></div><div class="dna-val"></div>`;
        cell.querySelector(".dna-label").textContent = labels[k] || k;
        cell.querySelector(".dna-val").textContent = String(v);
        grid.appendChild(cell);
      });
      sec.append(h, grid);
      body.appendChild(sec);
    }

    // 4. Upcoming Shows & Venues
    if (data.upcoming_shows?.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "Upcoming Shows & Venues";
      sec.appendChild(h);
      data.upcoming_shows.slice(0, 6).forEach((ev) => {
        const row = document.createElement("div");
        row.className = "mini-row";
        row.innerHTML = `<div class="mini-row-main"><div class="mini-row-title"></div><div class="mini-row-sub"></div></div>`;
        row.querySelector(".mini-row-title").textContent = ev.city ? `${ev.title} — ${ev.city}` : ev.title;
        row.querySelector(".mini-row-sub").textContent = [ev.date, ev.source].filter(Boolean).join(" • ");
        if (ev.url) {
          const btn = document.createElement("a");
          btn.className = "btn small";
          btn.href = ev.url;
          btn.target = "_blank";
          btn.rel = "noopener";
          btn.textContent = "Info";
          row.appendChild(btn);
        }
        sec.appendChild(row);
      });
      body.appendChild(sec);
    }

    const isBandcampTrack = track.source_kind === "bc" || String(track.source_url || "").toLowerCase().includes("bandcamp.com");

    // 5. Similar Artists (suppressed on Bandcamp)
    if (!isBandcampTrack && data.similar_artists?.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "Similar Artists";
      sec.appendChild(h);
      data.similar_artists.slice(0, 10).forEach((sa) => {
        const row = document.createElement("div");
        row.className = "mini-row";
        row.innerHTML = `<div class="mini-row-main"><div class="mini-row-title"></div><div class="mini-row-sub"></div></div>`;
        row.querySelector(".mini-row-title").textContent = sa.name;
        row.querySelector(".mini-row-sub").textContent = [sourceLabel(sa.source_kind), sa.subtitle].filter(Boolean).join(" • ");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn small primary";
        btn.textContent = "Open";
        btn.onclick = () => {
          if (sa.source_kind === "lfm") {
            runQuickSearch(sa.name, "all", "artists");
          } else {
            loadArtist(sa.id, sa.source_kind || "ytm");
          }
        };
        row.appendChild(btn);
        sec.appendChild(row);
      });
      body.appendChild(sec);
    }

    // 6. More Releases from Artist
    if (data.more_releases?.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "More Releases";
      sec.appendChild(h);
      data.more_releases.slice(0, 8).forEach((al) => {
        const row = document.createElement("div");
        row.className = "mini-row";
        row.innerHTML = `<div class="mini-row-main"><div class="mini-row-title"></div><div class="mini-row-sub"></div></div>`;
        row.querySelector(".mini-row-title").textContent = al.title;
        row.querySelector(".mini-row-sub").textContent = [sourceLabel(al.source_kind), al.year, al.type].filter(Boolean).join(" • ");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn small";
        btn.textContent = "Open";
        btn.onclick = () => loadPlaylist(al.id);
        row.appendChild(btn);
        sec.appendChild(row);
      });
      body.appendChild(sec);
    }

    // 7. Similar Tracks (suppressed on Bandcamp)
    if (!isBandcampTrack && data.similar_tracks?.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "Similar Tracks";
      sec.appendChild(h);
      data.similar_tracks.slice(0, 10).forEach((st, idx, arr) => {
        const row = document.createElement("div");
        row.className = "mini-row";
        row.innerHTML = `<div class="mini-row-main"><div class="mini-row-title"></div><div class="mini-row-sub"></div></div>`;
        row.querySelector(".mini-row-title").textContent = st.title;
        setArtistSubLine(row.querySelector(".mini-row-sub"), st.artist, st.source_kind ? ` • ${sourceLabel(st.source_kind)}` : "", st);
        const acts = document.createElement("div");
        acts.className = "row-gap";
        const pb = document.createElement("button");
        pb.type = "button";
        pb.className = "btn small primary";
        pb.textContent = "▶";
        pb.onclick = () => playTrackFromList(arr, idx);
        const qb = document.createElement("button");
        qb.type = "button";
        qb.className = "btn small";
        qb.textContent = "+Q";
        qb.onclick = () => addToQueue(st);
        acts.append(pb, qb);
        row.appendChild(acts);
        sec.appendChild(row);
      });
      body.appendChild(sec);
    }

    // 8. Community / Public Playlists
    if (data.playlists?.length) {
      const sec = document.createElement("div");
      sec.className = "disc-sec";
      const h = document.createElement("div");
      h.className = "disc-sec-title";
      h.textContent = "Public & Suggested Playlists";
      sec.appendChild(h);
      data.playlists.slice(0, 6).forEach((pl) => {
        const row = document.createElement("div");
        row.className = "mini-row";
        row.innerHTML = `<div class="mini-row-main"><div class="mini-row-title"></div><div class="mini-row-sub"></div></div>`;
        row.querySelector(".mini-row-title").textContent = pl.title;
        row.querySelector(".mini-row-sub").textContent = [pl.author, sourceLabel(pl.source_kind)].filter(Boolean).join(" • ");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn small";
        btn.textContent = "Open";
        btn.onclick = () => loadPlaylist(pl.id);
        row.appendChild(btn);
        sec.appendChild(row);
      });
      body.appendChild(sec);
    }
  } catch (err) {
    body.innerHTML = `<div class="muted small"></div>`;
    body.firstElementChild.textContent = `Discover error: ${err.message}`;
  }
}

/* Artist Info, Track / Dataset Notes, Audio Cutter & Local Transcribe */
async function loadTrackAndArtistInfo() {
  const t = state.currentTrack;
  if (!t) return;
  const reqKey = state.nativePlay.trackKey;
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
    if (state.nativePlay.trackKey !== reqKey) return;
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
    setArtistSubLine(el("ai-name"), ai.name || t.artist, "  ↗", { ...t, artist: ai.name || t.artist });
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
let _hfSearchTotal = 0;
let _hfSearchHasMore = false;
let _hfDlPollTimer = null;
let _hfActiveDlKey = "";

function isGuardrailsOn() {
  return Boolean(el("tr-guardrails")?.checked);
}

function getHfSearchLimit() {
  return Math.max(1, Number(el("tr-hf-limit")?.value || 50));
}

function getHfMaxGb() {
  const v = Number(el("tr-hf-max-gb")?.value || 0);
  return Number.isFinite(v) && v > 0 ? v : 0;
}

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
  llama_cpp: {
    listKey: "llama_models",
    placeholder: "Search HF gguf (cohere, qwen3-asr, vibevoice, voxtral) or owner/repo...",
    emptyOption: "No local .gguf model found — search HF or check ~/.lmstudio/models",
    searchLabel: "GGUF Metal (llama.cpp)",
    warning: "",
  },
  whisper_cpp: {
    listKey: "whisper_models",
    placeholder: "Search HF ggml or paste repo (ggerganov/whisper.cpp)...",
    emptyOption: "No local GGML .bin model found — search HF below",
    searchLabel: "GGML .bin",
    warning: "Warning: Legacy .bin GGML models are small and low-accuracy (<40% on complex vocals/music). Prefer llama.cpp (.gguf Metal), mlx-audio, or transformers.",
  },
  mlx_audio: {
    listKey: "mlx_models",
    placeholder: "Search MLX STT or paste repo (mlx-community/whisper-large-v3-turbo)...",
    emptyOption: "No local MLX STT model found — search HF below",
    searchLabel: "MLX STT",
    warning: "",
  },
  transformers: {
    listKey: "transformers_models",
    placeholder: "Search HF ASR or paste repo (CohereLabs/cohere-transcribe-2.0, bosonai/higgs-audio-v3-8b-stt)...",
    emptyOption: "No local HF Transformers audio model found — search HF below",
    searchLabel: "HF Transformers Audio",
    warning: "",
  },
};

function getEngineUi(eng) {
  return ENGINE_UI[eng] || ENGINE_UI.llama_cpp;
}

function updateEngineNote() {
  const noteEl = el("tr-engine-note");
  if (!noteEl) return;
  const eng = el("tr-engine").value;
  const ui = getEngineUi(eng);
  if (ui.warning) {
    noteEl.className = "engine-note small";
    noteEl.textContent = ui.warning;
    return;
  }
  if (eng === "llama_cpp") {
    const srv = _trStatusCache?.llama_server;
    noteEl.className = srv ? "engine-note info small" : "engine-note small";
    noteEl.textContent = srv
      ? `Metal runtime ready: ${srv} (pairs .gguf + mmproj automatically)`
      : "Metal llama-server binary not detected in ~/.ytm_player/bin/llama_metal, LM Studio, or PATH.";
    return;
  }
  noteEl.className = "engine-note small hidden";
  noteEl.textContent = "";
}

function updateHfPlaceholder() {
  el("tr-hf-query").placeholder = getEngineUi(el("tr-engine").value).placeholder;
  updateEngineNote();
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
    const qs = new URLSearchParams({ guardrails: String(isGuardrailsOn()) });
    const st = await api(`/api/transcribe/status?${qs.toString()}`);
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

function updateHfMoreBar() {
  const row = el("tr-hf-more-row");
  const cnt = el("tr-hf-count");
  const btn = el("tr-hf-load-more-btn");
  if (!row || !cnt || !btn) return;
  if (!_hfSearchItems.length) {
    row.classList.add("hidden");
    return;
  }
  row.classList.remove("hidden");
  cnt.textContent = _hfSearchTotal > 0
    ? `Showing ${_hfSearchItems.length} / ${_hfSearchTotal}`
    : `Showing ${_hfSearchItems.length}`;
  if (_hfSearchHasMore) {
    btn.classList.remove("hidden");
    btn.textContent = `Load More (+${getHfSearchLimit()}) ↓`;
  } else {
    btn.classList.add("hidden");
  }
}

el("tr-engine").onchange = () => {
  updateHfPlaceholder();
  renderLocalModelsForEngine();
  _hfSearchItems = [];
  _hfSearchTotal = 0;
  _hfSearchHasMore = false;
  el("tr-hf-results").innerHTML = "";
  updateHfMoreBar();
};

function renderHfResults(items) {
  const box = el("tr-hf-results");
  box.innerHTML = "";
  if (!items.length) {
    box.innerHTML = `<div class="small muted">No matching HuggingFace repos found.</div>`;
    updateHfMoreBar();
    return;
  }
  const st = _trStatusCache;
  const eng = el("tr-engine").value;
  const listKey = getEngineUi(eng).listKey;
  const localItems = st?.[listKey] || [];
  const localIds = new Set(localItems.flatMap((m) => [m.id, m.name, m.repo_id].filter(Boolean)));

  items.forEach((item) => {
    const row = document.createElement("div");
    row.className = item.compatible === false ? "hf-item unverified" : "hf-item";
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

    const installedFiles = new Set([
      ...(item.installed_filenames || []),
      ...localItems.filter((m) => m.repo_id && m.repo_id === item.repo_id && m.filename).map((m) => m.filename),
    ]);

    const btn = document.createElement("button");
    function refreshItemAction() {
      const itemKey = `${item.repo_id}::${item.filename || ""}`;
      const isDownloadingThis = _hfActiveDlKey && _hfActiveDlKey === itemKey;
      const isInstalled = item.variants?.length
        ? installedFiles.has(item.filename)
        : (item.installed || localIds.has(item.repo_id) || localIds.has(item.label));
      if (isDownloadingThis) {
        btn.className = "btn small danger";
        btn.textContent = "Stop";
        btn.onclick = () => stopHfModelDownload();
      } else {
        btn.className = isInstalled ? "btn small" : "btn small primary";
        btn.textContent = isInstalled ? "Installed" : "Download";
        btn.onclick = () => startHfModelDownload(item);
      }
    }

    if (Array.isArray(item.variants) && item.variants.length) {
      const qSel = document.createElement("select");
      qSel.className = "small hf-quant-select";
      item.variants.forEach((v) => {
        const opt = document.createElement("option");
        opt.value = v.filename;
        opt.textContent = v.label || v.filename;
        if (v.filename === item.filename) opt.selected = true;
        qSel.appendChild(opt);
      });
      qSel.onchange = () => {
        item.filename = qSel.value;
        refreshItemAction();
      };
      meta.appendChild(qSel);
    }

    refreshItemAction();
    row.append(meta, btn);
    box.appendChild(row);
  });
  updateHfMoreBar();
}

async function runHfSearch(append = false) {
  const q = el("tr-hf-query").value.trim();
  const engine = el("tr-engine").value;
  const sort = el("tr-hf-sort").value;
  const limit = getHfSearchLimit();
  const offset = append === true ? _hfSearchItems.length : 0;
  const guardrails = isGuardrailsOn();
  const maxGb = getHfMaxGb();
  el("tr-status").textContent = append === true
    ? `Loading more HuggingFace repos (${getEngineUi(engine).searchLabel})...`
    : `Searching HuggingFace (${getEngineUi(engine).searchLabel})...`;
  try {
    const qs = new URLSearchParams({
      q,
      engine,
      sort,
      limit: String(limit),
      offset: String(offset),
      guardrails: String(guardrails),
      max_size_gb: String(maxGb),
    });
    const res = await api(`/api/transcribe/hf_search?${qs.toString()}`);
    const batch = res.items || [];
    if (append === true) {
      const seen = new Set(_hfSearchItems.map((x) => `${x.repo_id}::${x.filename || ""}`));
      for (const it of batch) {
        const k = `${it.repo_id}::${it.filename || ""}`;
        if (!seen.has(k)) {
          seen.add(k);
          _hfSearchItems.push(it);
        }
      }
    } else {
      _hfSearchItems = batch;
    }
    _hfSearchTotal = Number(res.total ?? _hfSearchItems.length);
    _hfSearchHasMore = Boolean(res.has_more);
    renderHfResults(_hfSearchItems);
    el("tr-status").textContent = `Showing ${_hfSearchItems.length} of ${_hfSearchTotal} HuggingFace result(s).`;
  } catch (err) {
    el("tr-status").textContent = `HF search error: ${err.message}`;
  }
}

el("tr-hf-search-btn").onclick = () => runHfSearch(false);
el("tr-hf-sort").onchange = () => runHfSearch(false);
el("tr-hf-limit").onchange = () => {
  if (_hfSearchItems.length) runHfSearch(false);
};
el("tr-hf-max-gb").onchange = () => {
  if (_hfSearchItems.length) runHfSearch(false);
};
el("tr-guardrails").onchange = async () => {
  await loadTranscribeStatus();
  if (_hfSearchItems.length) await runHfSearch(false);
};
el("tr-hf-load-more-btn").onclick = () => runHfSearch(true);
el("tr-hf-expand-height-btn").onclick = () => {
  const box = el("tr-hf-results");
  if (!box) return;
  const expanded = box.classList.toggle("expanded");
  el("tr-hf-expand-height-btn").textContent = expanded ? "↕ Collapse" : "↕ Expand";
};
el("tr-hf-query").onkeydown = (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    runHfSearch(false);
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
      limit: String(Math.max(getHfSearchLimit(), _hfSearchItems.length)),
      offset: "0",
      guardrails: String(isGuardrailsOn()),
      max_size_gb: String(getHfMaxGb()),
    });
    const res = await api(`/api/transcribe/hf_search?${qs.toString()}`);
    _hfSearchItems = res.items || [];
    _hfSearchTotal = Number(res.total ?? _hfSearchItems.length);
    _hfSearchHasMore = Boolean(res.has_more);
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

/* Hardware Output Device, Mobile DSP, Quality/Format Sync & Mobile Navigation Shell */
function refreshAudioDevices() {
  const sel = el("fx-device-select");
  if (!sel) return;
  if (hasNativePlayer() && typeof window.AndroidBridge.getOutputDevices === "function") {
    try {
      const devices = JSON.parse(window.AndroidBridge.getOutputDevices() || "[]");
      state.audioDevices = devices;
      const prev = sel.value;
      sel.innerHTML = `<option value="0">System Auto Output</option>`;
      devices.forEach((d) => {
        const opt = document.createElement("option");
        opt.value = String(d.id);
        opt.textContent = d.label || `${d.typeLabel}: ${d.name}`;
        if (d.selected) opt.selected = true;
        sel.appendChild(opt);
      });
      if (!devices.some((d) => d.selected) && prev && sel.querySelector(`option[value="${prev}"]`)) {
        sel.value = prev;
      }
      const chosen = devices.find((d) => String(d.id) === sel.value) || devices[0];
      const lbl = chosen ? (chosen.shortLabel || chosen.name || "Output") : "Audio Output";
      if (el("np-device-btn")) el("np-device-btn").textContent = `Out: ${lbl}`;
      if (el("np-device-btn-top")) el("np-device-btn-top").textContent = lbl;
    } catch {}
    return;
  }
  if (navigator.mediaDevices && typeof navigator.mediaDevices.enumerateDevices === "function") {
    navigator.mediaDevices.enumerateDevices().then((devs) => {
      const outs = devs.filter((d) => d.kind === "audiooutput");
      if (!outs.length) return;
      sel.innerHTML = `<option value="">System Default Output</option>`;
      outs.forEach((d) => {
        const opt = document.createElement("option");
        opt.value = d.deviceId;
        opt.textContent = d.label || `Audio Output (${d.deviceId.slice(0, 6)})`;
        sel.appendChild(opt);
      });
    }).catch(() => {});
  }
}

window.onAndroidAudioDevicesChanged = function () {
  refreshAudioDevices();
};

if (el("fx-device-select")) {
  el("fx-device-select").onchange = async (e) => {
    const val = e.target.value;
    if (hasNativePlayer() && typeof window.AndroidBridge.setOutputDevice === "function") {
      window.AndroidBridge.setOutputDevice(Number(val || 0));
      refreshAudioDevices();
      showToast("Switched audio output device");
    } else if (typeof audio.setSinkId === "function") {
      try {
        await audio.setSinkId(val);
        showToast("Switched browser output device");
      } catch (err) {
        showToast(`Output switch error: ${err.message}`);
      }
    }
  };
}
if (el("fx-device-refresh")) el("fx-device-refresh").onclick = () => refreshAudioDevices();
if (el("fx-bt-settings-btn")) {
  el("fx-bt-settings-btn").onclick = () => {
    if (hasNativePlayer() && typeof window.AndroidBridge.openBluetoothSettings === "function") {
      window.AndroidBridge.openBluetoothSettings();
    } else {
      showToast("Use OS Bluetooth/Sound settings to switch desktop audio devices.");
    }
  };
}
[el("np-device-btn"), el("np-device-btn-top")].forEach((btn) => {
  if (!btn) return;
  btn.onclick = () => {
    if (document.body.classList.contains("is-mobile") || window.innerWidth <= 820) setMobilePlayerOpen(true);
    switchStudioTab("fx");
    refreshAudioDevices();
  };
});

async function persistMobileDspAndQuality(reloadTrack = false) {
  try {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        playback_quality: state.fx.playbackQuality || "auto",
        playback_format: state.fx.playbackFormat || "auto",
        crossfade_sec: Number(state.fx.crossfadeSec || 0),
        normalize_playback: Boolean(state.fx.normalize),
      }),
    });
    if (el("set-pb-quality")) el("set-pb-quality").value = state.fx.playbackQuality || "auto";
    if (el("set-pb-format")) el("set-pb-format").value = state.fx.playbackFormat || "auto";
    if (state.fx.syncDownloadQuality) {
      if (el("set-format") && state.fx.playbackFormat !== "auto") el("set-format").value = state.fx.playbackFormat;
      if (el("set-quality") && state.fx.playbackQuality !== "auto") el("set-quality").value = state.fx.playbackQuality;
    }
  } catch {}
  if (reloadTrack && state.currentTrack && !state.currentTrack.local_path) {
    const pos = getCurPlaybackTime();
    startTrack(state.currentTrack, pos);
  }
}

if (el("fx-normalize")) {
  el("fx-normalize").onchange = (e) => {
    state.fx.normalize = Boolean(e.target.checked);
    applyFxParams();
    persistMobileDspAndQuality(false);
  };
}
if (el("fx-crossfade")) {
  el("fx-crossfade").oninput = (e) => {
    state.fx.crossfadeSec = Number(e.target.value || 0);
    if (el("fx-crossfade-val")) {
      el("fx-crossfade-val").textContent = state.fx.crossfadeSec > 0 ? `${state.fx.crossfadeSec}s` : "Off";
    }
    applyFxParams();
  };
  el("fx-crossfade").onchange = () => persistMobileDspAndQuality(false);
}
if (el("fx-pb-quality")) {
  el("fx-pb-quality").onchange = (e) => {
    state.fx.playbackQuality = e.target.value || "auto";
    persistMobileDspAndQuality(true);
  };
}
if (el("fx-pb-format")) {
  el("fx-pb-format").onchange = (e) => {
    state.fx.playbackFormat = e.target.value || "auto";
    persistMobileDspAndQuality(true);
  };
}

function syncMobilePlayerHeight() {
  if (document.body.classList.contains("mob-player-open")) {
    const pb = document.querySelector(".player-bar");
    if (pb) document.body.style.setProperty("--mob-player-h", `${pb.offsetHeight}px`);
  }
}
if (typeof ResizeObserver !== "undefined" && document.querySelector(".player-bar")) {
  new ResizeObserver(syncMobilePlayerHeight).observe(document.querySelector(".player-bar"));
}
el("mob-expand-btn")?.addEventListener("click", () => setMobilePlayerOpen(true));
el("mob-player-collapse")?.addEventListener("click", () => setMobilePlayerOpen(false));
el("mob-player-toggle")?.addEventListener("click", () => setMobilePlayerOpen(!document.body.classList.contains("mob-player-open")));
document.querySelector(".player-bar .now-playing")?.addEventListener("click", (e) => {
  if (e.target.closest("button")) return;
  if ((document.body.classList.contains("is-mobile") || window.innerWidth <= 820) && !document.body.classList.contains("mob-player-open")) {
    setMobilePlayerOpen(true);
  }
});

document.querySelectorAll(".mob-nav-btn").forEach((btn) => {
  btn.onclick = () => {
    const act = btn.dataset.mobAction || "";
    if (act === "drawer:library") {
      el("mob-lib-drawer")?.classList.remove("hidden");
      return;
    }
    if (act === "tab:fx") {
      setMobilePlayerOpen(true);
      switchStudioTab("fx");
      refreshAudioDevices();
      return;
    }
    if (act.startsWith("view:")) {
      setMobilePlayerOpen(false);
      switchView(act.slice(5));
    }
  };
});
el("mob-lib-close")?.addEventListener("click", () => el("mob-lib-drawer")?.classList.add("hidden"));
el("mob-lib-drawer")?.addEventListener("click", (e) => {
  if (e.target === el("mob-lib-drawer")) el("mob-lib-drawer").classList.add("hidden");
});
document.querySelectorAll("#mob-lib-drawer [data-drawer-view]").forEach((btn) => {
  btn.onclick = () => {
    el("mob-lib-drawer")?.classList.add("hidden");
    setMobilePlayerOpen(false);
    switchView(btn.dataset.drawerView);
  };
});

async function initPlatformEnvironment() {
  let h = { is_android: IS_ANDROID_UA, has_ffmpeg: !IS_ANDROID_UA };
  try {
    h = await api("/api/health");
  } catch {}
  state.isAndroid = Boolean(h.is_android || IS_ANDROID_UA);
  state.hasFfmpeg = Boolean(h.has_ffmpeg);
  const mobileViewport = state.isAndroid || window.innerWidth <= 820;
  document.body.classList.toggle("is-android", state.isAndroid);
  document.body.classList.toggle("is-mobile", mobileViewport);
  document.body.classList.toggle("no-ffmpeg", !state.hasFfmpeg);

  if (state.isAndroid) {
    const trackTabBtn = document.querySelector('[data-ltab="track"]');
    if (trackTabBtn) trackTabBtn.textContent = "Track Info";
    const localBtn = document.querySelector('[data-view="local"]');
    if (localBtn) localBtn.textContent = "Local Music (AIMP)";
    if (el("pl-sync-all")) el("pl-sync-all").textContent = "Save Playlist (.m3u8)";
    refreshAudioDevices();
  } else {
    loadTranscribeStatus();
  }
}

/* Initial Load */
buildEqUi();
restoreQueue();
loadSettings().catch(() => {});
initPlatformEnvironment().catch(() => {});
refreshDownloads().catch(() => {});
updateNavButtons();
drawWaveformCanvas(0);
