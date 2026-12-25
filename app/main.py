"""FastAPI server for Multi-Source Audio Player, VLC exporter, and synced lyrics studio."""

from __future__ import annotations

import concurrent.futures
import mimetypes
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (
    apple_music_service,
    config,
    db,
    discover_service,
    eq_service,
    info_dataset_service,
    lyrics_service,
    media_tags,
    sources_service,
    split_service,
    ytm_service,
)

try:
    from . import transcribe_service
except Exception:
    transcribe_service = None  # type: ignore[assignment]

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_DOWNLOAD_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2)
_POOL_LOCK = threading.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI):
    config.ensure_dirs()
    db.init_db()
    yield


app = FastAPI(title="YTM Local Player", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def no_cache_ui_headers(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


class SettingsPatch(BaseModel):
    download_dir: str | None = None
    dataset_dir: str | None = None
    extra_local_dirs: list[str] | None = None
    audio_format: str | None = None
    audio_quality: str | None = None
    playback_quality: str | None = None
    playback_format: str | None = None
    sync_download_quality: bool | None = None
    crossfade_sec: float | None = None
    normalize_playback: bool | None = None
    write_lrc_sidecar: bool | None = None
    embed_lyrics: bool | None = None
    loudnorm_export: bool | None = None
    discogs_token: str | None = None
    lastfm_api_key: str | None = None
    spotify_sp_dc: str | None = None


class EqImportRequest(BaseModel):
    filename: str = ""
    content: str = ""


class AutoEqFetchRequest(BaseModel):
    name: str = ""
    rel: str = ""


class FavoriteRequest(BaseModel):
    id: str = ""
    source_kind: str = "ytm"
    kind: str = "artist"
    name: str
    url: str
    subtitle: str = ""
    thumbnail_url: str = ""
    note: str = ""


class RadioRequest(BaseModel):
    mode: str = "similar_1_9"
    seed_track: dict[str, Any]
    exclude_ids: list[str] = []
    count: int = 10


class SplitDownloadRequest(BaseModel):
    id: str = ""
    video_id: str = ""
    source_url: str = ""
    source_kind: str = "ytm"
    match_query: str = ""
    title: str = "Album"
    artist: str = "Unknown Artist"
    album: str = ""
    thumbnail_url: str = ""
    tracklist_text: str = ""
    snap: bool = True
    split_artist: str = ""


class AuthPayload(BaseModel):
    headers_raw: str


class DownloadTrackRequest(BaseModel):
    id: str = ""
    video_id: str = ""
    source_url: str = ""
    source_kind: str = "ytm"
    match_query: str = ""
    title: str
    artist: str
    album: str = ""
    duration_sec: float = 0.0
    thumbnail_url: str = ""
    playlist_name: str = ""
    track_num: int | None = None
    total_tracks: int | None = None


class DownloadPlaylistRequest(BaseModel):
    playlist_name: str
    tracks: list[DownloadTrackRequest]


class SaveLyricsRequest(BaseModel):
    track_id: str | None = None
    video_id: str | None = None
    title: str
    artist: str
    lrc_text: str = ""
    plain_text: str = ""
    offset_ms: int = 0
    bake_offset: bool = True
    source: str = "manual"


class AddFolderRequest(BaseModel):
    path: str


class CreatePlaylistRequest(BaseModel):
    name: str
    description: str = ""
    tracks: list[dict[str, Any]] = []


class UpdatePlaylistRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    tracks: list[dict[str, Any]] | None = None


class AppendPlaylistTracksRequest(BaseModel):
    tracks: list[dict[str, Any]]


class DatasetNoteRequest(BaseModel):
    local_path: str
    description: str
    tags: str = ""
    mode: str = "both"
    output_dir: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    duration_sec: float = 0.0


class AudioCutRequest(BaseModel):
    local_path: str
    start_sec: float
    end_sec: float
    output_dir: str = ""
    reencode: bool = False
    description: str = ""
    tags: str = ""
    note_mode: str = "both"


class TranscribeVramRequest(BaseModel):
    gb: float


class TranscribeModelDownloadRequest(BaseModel):
    repo_id: str = ""
    engine: str = "whisper_cpp"
    filename: str = ""
    model_key: str = ""


class TranscribeRequest(BaseModel):
    track_id: str = ""
    video_id: str = ""
    source_url: str = ""
    source_kind: str = ""
    match_query: str = ""
    duration_sec: float = 0.0
    engine: str = "whisper_cpp"
    model_path_or_id: str = ""
    language: str = "auto"


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "authenticated": ytm_service.is_authenticated(),
        "is_android": bool(os.environ.get("YTM_ANDROID")),
        "has_ffmpeg": ytm_service._detect_ffmpeg() is not None,
    }


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return config.load_settings()


def _dump_model(model: BaseModel) -> dict[str, Any]:
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()


@app.post("/api/settings")
def update_settings(patch: SettingsPatch) -> dict[str, Any]:
    data = {k: v for k, v in _dump_model(patch).items() if v is not None}
    try:
        return config.save_settings(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/auth/status")
def auth_status() -> dict[str, bool]:
    return {"authenticated": ytm_service.is_authenticated()}


@app.post("/api/auth")
def set_auth(payload: AuthPayload) -> dict[str, Any]:
    if not payload.headers_raw.strip():
        raise HTTPException(status_code=400, detail="Paste raw HTTP request headers from music.youtube.com.")
    try:
        return ytm_service.save_auth_headers(payload.headers_raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Auth setup failed: {exc}") from exc


@app.delete("/api/auth")
def remove_auth() -> dict[str, bool]:
    ytm_service.clear_auth()
    return {"authenticated": False}


@app.get("/api/search")
def search(
    q: str = Query(..., min_length=1),
    source: str = Query("ytm", pattern="^(all|ytm|soundcloud|spotify|apple_music|youtube|bandcamp)$"),
    filter: str = Query("songs", pattern="^(songs|videos|albums|playlists|artists)$"),
    limit: int = Query(25, ge=1, le=50),
) -> dict[str, Any]:
    try:
        return ytm_service.search_multi(q, source=source, filter_type=filter, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Search failed: {exc}") from exc


@app.get("/api/artist")
def get_artist(
    id: str = Query(..., min_length=1),
    source: str = Query("ytm", pattern="^(ytm|sp|spotify|am|apple_music|bc|bandcamp|sc|soundcloud)$"),
) -> dict[str, Any]:
    try:
        if source in {"sp", "spotify"}:
            return sources_service.get_spotify_artist(id)
        if source in {"am", "apple_music"}:
            return apple_music_service.get_apple_music_artist(id)
        if source in {"bc", "bandcamp"}:
            return sources_service.get_bandcamp_artist(id)
        if source in {"sc", "soundcloud"}:
            return sources_service.get_soundcloud_artist(id)
        return ytm_service.get_ytm_artist(id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load artist: {exc}") from exc


@app.get("/api/artist/resolve")
def resolve_artist(
    artist: str = Query(""),
    source_kind: str = Query(""),
    source_url: str = Query(""),
    video_id: str = Query(""),
    artist_id: str = Query(""),
) -> dict[str, str]:
    try:
        return info_dataset_service.resolve_artist_profile(
            artist=artist,
            source_kind=source_kind,
            source_url=source_url,
            video_id=video_id,
            artist_id=artist_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to resolve artist: {exc}") from exc


@app.get("/api/apple/auth/status")
def apple_auth_status() -> dict[str, bool]:
    return {"authenticated": apple_music_service.is_apple_authenticated()}


@app.post("/api/apple/auth")
def set_apple_auth(payload: AuthPayload) -> dict[str, Any]:
    if not payload.headers_raw.strip():
        raise HTTPException(status_code=400, detail="Paste raw HTTP request headers from music.apple.com.")
    try:
        return apple_music_service.save_apple_auth_headers(payload.headers_raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Apple Music auth setup failed: {exc}") from exc


@app.delete("/api/apple/auth")
def remove_apple_auth() -> dict[str, bool]:
    apple_music_service.clear_apple_auth()
    return {"authenticated": False}


@app.get("/api/apple/library")
def apple_library() -> dict[str, Any]:
    try:
        return apple_music_service.get_apple_library()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch Apple Music library: {exc}") from exc


@app.get("/api/apple/playlist")
def apple_playlist(id: str = Query(..., min_length=1)) -> dict[str, Any]:
    try:
        s = id.strip()
        low = s.lower()
        if low.startswith(("http://", "https://", "music:", "itmss:", "pl.")) or "music.apple.com" in low or "itunes.apple.com" in low:
            return apple_music_service.load_apple_music_url(s)
        return apple_music_service.load_apple_library_playlist(s)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load Apple Music playlist: {exc}") from exc


@app.post("/api/apple/import_export")
async def apple_import_export(
    file: UploadFile = File(...),
    save_to_mixed: bool = Form(True),
) -> dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(raw_bytes) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Export file exceeds 25 MB limit.")
    try:
        return apple_music_service.import_apple_export(
            filename=file.filename or "playlist.xml",
            raw_bytes=raw_bytes,
            save_to_mixed=save_to_mixed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to import Apple Music file: {exc}") from exc


@app.get("/api/ytm/library")
def ytm_library() -> dict[str, Any]:
    try:
        return ytm_service.get_ytm_library()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch YTM library: {exc}") from exc


@app.get("/api/ytm/playlist")
def ytm_playlist(id: str = Query(..., min_length=1)) -> dict[str, Any]:
    try:
        return ytm_service.load_any_url_or_id(id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load playlist/URL: {exc}") from exc


async def _proxy_stream_response(
    request: Request,
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    match_query: str = "",
    duration_sec: float = 0.0,
    quality: str = "",
    fmt: str = "",
) -> Response:
    local = db.find_local_by_video_id(video_id) if video_id else None
    if local is None and source_url:
        local = db.find_local_by_source_url(source_url)
    if local and Path(local["local_path"]).is_file():
        lp = Path(local["local_path"])
        mime = mimetypes.guess_type(str(lp))[0] or "audio/mp4"
        return FileResponse(lp, media_type=mime)

    range_hdr = request.headers.get("range")
    last_err: Exception | None = None

    for force_refresh in (False, True):
        try:
            stream_info = ytm_service.resolve_stream_target(
                video_id=video_id,
                source_url=source_url,
                source_kind=source_kind,
                match_query=match_query,
                duration_sec=duration_sec,
                force_refresh=force_refresh,
                quality=quality,
                pref_format=fmt,
            )
        except Exception as exc:
            last_err = exc
            continue

        if stream_info.get("kind") == "file":
            return FileResponse(Path(stream_info["path"]), media_type=stream_info["mime_type"])
        if stream_info.get("kind") == "hls":
            raise HTTPException(
                status_code=415,
                detail="HLS stream requires native ExoPlayer / /api/play_descriptor playback.",
            )

        req_headers = dict(stream_info["http_headers"])
        if range_hdr:
            req_headers["Range"] = range_hdr

        client = httpx.AsyncClient(timeout=httpx.Timeout(5.0, read=120.0), follow_redirects=True)
        try:
            req = client.build_request(request.method, stream_info["url"], headers=req_headers)
            resp = await client.send(req, stream=True)
            if resp.status_code in (401, 403) and not force_refresh:
                ytm_service.mark_stream_host_dead(stream_info["url"])
                await resp.aclose()
                await client.aclose()
                continue

            out_headers: dict[str, str] = {
                "Accept-Ranges": "bytes",
                "Access-Control-Allow-Origin": "*",
            }
            for h in ("content-length", "content-range"):
                if h in resp.headers:
                    out_headers[h.title()] = resp.headers[h]
            content_type = resp.headers.get("content-type") or stream_info["mime_type"]

            if request.method == "HEAD":
                status = resp.status_code
                await resp.aclose()
                await client.aclose()
                return Response(status_code=status, headers=out_headers, media_type=content_type)

            async def chunk_gen():
                try:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        yield chunk
                finally:
                    await resp.aclose()
                    await client.aclose()

            return StreamingResponse(
                chunk_gen(),
                status_code=resp.status_code,
                headers=out_headers,
                media_type=content_type,
            )
        except Exception as exc:
            ytm_service.mark_stream_host_dead(stream_info["url"])
            await client.aclose()
            last_err = exc

    err_msg = f"{type(last_err).__name__}: {last_err}" if last_err else "Unknown failure"
    raise HTTPException(status_code=502, detail=f"Stream error: {err_msg}")


@app.api_route("/api/stream/{video_id}", methods=["GET", "HEAD"])
async def stream_audio(video_id: str, request: Request) -> Response:
    return await _proxy_stream_response(request, video_id=video_id)


@app.api_route("/api/stream_track", methods=["GET", "HEAD"])
async def stream_any_track(
    request: Request,
    video_id: str = Query(""),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    match_query: str = Query(""),
    duration_sec: float = Query(0.0),
    quality: str = Query(""),
    fmt: str = Query(""),
) -> Response:
    return await _proxy_stream_response(
        request,
        video_id=video_id,
        source_url=source_url,
        source_kind=source_kind,
        match_query=match_query,
        duration_sec=duration_sec,
        quality=quality,
        fmt=fmt,
    )


@app.get("/api/play_descriptor")
def play_descriptor(
    request: Request,
    track_id: str = Query(""),
    video_id: str = Query(""),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    match_query: str = Query(""),
    duration_sec: float = Query(0.0),
    quality: str = Query(""),
    fmt: str = Query(""),
) -> dict[str, Any]:
    base_url = str(request.base_url).rstrip("/")
    try:
        return ytm_service.get_play_descriptor(
            track_id=track_id,
            video_id=video_id,
            source_url=source_url,
            source_kind=source_kind,
            match_query=match_query,
            duration_sec=duration_sec,
            quality=quality,
            pref_format=fmt,
            base_url=base_url,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Stream resolve failed: {exc}") from exc


@app.get("/api/local/tracks")
def local_tracks() -> dict[str, Any]:
    tracks = ytm_service.scan_local_library()
    return {"tracks": tracks}


@app.post("/api/local/scan")
def local_scan() -> dict[str, Any]:
    tracks = ytm_service.scan_local_library()
    return {"tracks": tracks, "count": len(tracks)}


@app.post("/api/local/folders")
def add_local_folder(req: AddFolderRequest) -> dict[str, Any]:
    folder = Path(req.path).expanduser()
    if not folder.is_dir():
        raise HTTPException(status_code=400, detail=f"Directory not found: {folder}")
    settings = config.load_settings()
    dirs = list(settings.get("extra_local_dirs", []))
    resolved = str(folder.resolve())
    if resolved not in dirs and resolved != str(Path(settings["download_dir"]).resolve()):
        dirs.append(resolved)
    updated = config.save_settings({"extra_local_dirs": dirs})
    tracks = ytm_service.scan_local_library()
    return {"settings": updated, "count": len(tracks)}


@app.get("/api/local/audio/{track_id}")
def local_audio(track_id: str) -> FileResponse:
    trk = db.get_track(track_id)
    if not trk or not trk.get("local_path") or not Path(trk["local_path"]).is_file():
        raise HTTPException(status_code=404, detail="Local track file not found.")
    lp = Path(trk["local_path"])
    mime_map = {
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".opus": "audio/ogg",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
        ".wav": "audio/wav",
        ".aac": "audio/aac",
    }
    mime = mime_map.get(lp.suffix.lower()) or mimetypes.guess_type(str(lp))[0] or "application/octet-stream"
    return FileResponse(lp, media_type=mime)


@app.get("/api/local/cover/{track_id}")
def local_cover(track_id: str) -> Response:
    trk = db.get_track(track_id)
    if not trk or not trk.get("local_path"):
        raise HTTPException(status_code=404, detail="Track not found.")
    extracted = media_tags.extract_cover_bytes(Path(trk["local_path"]))
    if not extracted:
        raise HTTPException(status_code=404, detail="No embedded cover art.")
    data, mime = extracted
    return Response(content=data, media_type=mime)


def _enqueue_download(req: DownloadTrackRequest) -> tuple[str, concurrent.futures.Future]:
    job_id = ytm_service.create_job_id()
    db.upsert_job(
        {
            "job_id": job_id,
            "video_id": req.video_id,
            "source_url": req.source_url,
            "title": req.title,
            "artist": req.artist,
            "status": "queued",
            "progress": 0.0,
            "message": "Queued",
            "created_at": time.time(),
        }
    )
    with _POOL_LOCK:
        fut = _DOWNLOAD_POOL.submit(
            ytm_service.download_track_job,
            job_id,
            req.video_id,
            req.title,
            req.artist,
            req.album,
            req.duration_sec,
            req.thumbnail_url,
            req.playlist_name,
            req.track_num,
            req.total_tracks,
            req.source_url,
            req.source_kind,
            req.match_query,
            req.id,
        )
    return job_id, fut


def _sync_playlist_batch(playlist_name: str, raw_tracks: list[dict[str, Any]], skip_existing: bool = True) -> dict[str, Any]:
    """Export remote tracks in a playlist/queue and generate a VLC .m3u8 file once complete."""
    total = len(raw_tracks)
    job_ids: list[str] = []
    pending_futs: list[tuple[int, concurrent.futures.Future]] = []
    resolved_tracks = [dict(t) for t in raw_tracks]

    for idx, t in enumerate(resolved_tracks):
        lp = t.get("local_path") or ""
        if skip_existing and lp and Path(lp).is_file():
            continue
        req = DownloadTrackRequest(
            id=str(t.get("id") or ""),
            video_id=str(t.get("video_id") or ""),
            source_url=str(t.get("source_url") or ""),
            source_kind=str(t.get("source_kind") or t.get("source") or "ytm"),
            match_query=str(t.get("match_query") or ""),
            title=str(t.get("title") or "Untitled"),
            artist=str(t.get("artist") or "Unknown Artist"),
            album=str(t.get("album") or ""),
            duration_sec=float(t.get("duration_sec") or 0),
            thumbnail_url=str(t.get("thumbnail_url") or ""),
            playlist_name=playlist_name,
            track_num=idx + 1,
            total_tracks=total,
        )
        jid, fut = _enqueue_download(req)
        job_ids.append(jid)
        pending_futs.append((idx, fut))

    m3u_job_id = ytm_service.create_job_id()
    db.upsert_job(
        {
            "job_id": m3u_job_id,
            "video_id": "",
            "source_url": "",
            "title": f"{playlist_name}.m3u8",
            "artist": "M3U8 Playlist",
            "status": "queued" if pending_futs else "tagging",
            "progress": 10.0 if pending_futs else 80.0,
            "message": f"Waiting for {len(pending_futs)} tracks..." if pending_futs else "Writing .m3u8 playlist...",
            "created_at": time.time(),
        }
    )

    def _finalize_m3u8() -> None:
        for idx, fut in pending_futs:
            try:
                rec = fut.result()
                resolved_tracks[idx]["local_path"] = rec.get("local_path", "")
                if rec.get("duration_sec"):
                    resolved_tracks[idx]["duration_sec"] = rec["duration_sec"]
            except Exception:
                pass
        try:
            m3u_path = ytm_service.write_playlist_m3u8(playlist_name, resolved_tracks)
            db.upsert_job(
                {
                    "job_id": m3u_job_id,
                    "video_id": "",
                    "source_url": "",
                    "title": f"{playlist_name}.m3u8",
                    "artist": "M3U8 Playlist",
                    "status": "done",
                    "progress": 100.0,
                    "message": f"Saved {m3u_path.name} ({sum(1 for t in resolved_tracks if t.get('local_path'))}/{total} tracks)",
                    "output_path": str(m3u_path),
                }
            )
        except Exception as exc:
            db.upsert_job(
                {
                    "job_id": m3u_job_id,
                    "video_id": "",
                    "source_url": "",
                    "title": f"{playlist_name}.m3u8",
                    "artist": "M3U8 Playlist",
                    "status": "error",
                    "progress": 0.0,
                    "message": str(exc),
                }
            )

    if pending_futs:
        threading.Thread(target=_finalize_m3u8, daemon=True).start()
    else:
        _finalize_m3u8()

    return {"queued": len(job_ids), "skipped_local": total - len(job_ids), "job_ids": job_ids, "m3u_job_id": m3u_job_id}


@app.post("/api/download/track")
def download_track(req: DownloadTrackRequest) -> dict[str, Any]:
    job_id, _ = _enqueue_download(req)
    return {"job_id": job_id, "status": "queued"}


@app.post("/api/download/playlist")
def download_playlist(req: DownloadPlaylistRequest) -> dict[str, Any]:
    return _sync_playlist_batch(
        req.playlist_name,
        [_dump_model(t) for t in req.tracks],
        skip_existing=True,
    )


@app.get("/api/saved_playlists")
def list_saved_playlists() -> dict[str, Any]:
    return {"playlists": db.list_saved_playlists()}


@app.post("/api/saved_playlists")
def create_saved_playlist(req: CreatePlaylistRequest) -> dict[str, Any]:
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="Playlist name is required.")
    return db.create_saved_playlist(req.name, req.tracks, req.description)


@app.get("/api/saved_playlists/{playlist_id}")
def get_saved_playlist(playlist_id: str) -> dict[str, Any]:
    pl = db.get_saved_playlist(playlist_id)
    if not pl:
        raise HTTPException(status_code=404, detail="Saved playlist not found.")
    return pl


@app.patch("/api/saved_playlists/{playlist_id}")
def update_saved_playlist(playlist_id: str, req: UpdatePlaylistRequest) -> dict[str, Any]:
    pl = db.update_saved_playlist(playlist_id, name=req.name, description=req.description, tracks=req.tracks)
    if not pl:
        raise HTTPException(status_code=404, detail="Saved playlist not found.")
    return pl


@app.post("/api/saved_playlists/{playlist_id}/tracks")
def append_saved_playlist_tracks(playlist_id: str, req: AppendPlaylistTracksRequest) -> dict[str, Any]:
    if not req.tracks:
        raise HTTPException(status_code=400, detail="No tracks provided.")
    pl = db.append_to_saved_playlist(playlist_id, req.tracks)
    if not pl:
        raise HTTPException(status_code=404, detail="Saved playlist not found.")
    return pl


@app.delete("/api/saved_playlists/{playlist_id}/tracks/{position}")
def remove_saved_playlist_track(playlist_id: str, position: int) -> dict[str, Any]:
    pl = db.remove_from_saved_playlist(playlist_id, position)
    if not pl:
        raise HTTPException(status_code=404, detail="Saved playlist not found.")
    return pl


@app.delete("/api/saved_playlists/{playlist_id}")
def delete_saved_playlist(playlist_id: str) -> dict[str, bool]:
    ok = db.delete_saved_playlist(playlist_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Saved playlist not found.")
    return {"deleted": True}


@app.post("/api/saved_playlists/{playlist_id}/sync")
def sync_saved_playlist(playlist_id: str) -> dict[str, Any]:
    pl = db.get_saved_playlist(playlist_id)
    if not pl:
        raise HTTPException(status_code=404, detail="Saved playlist not found.")
    if not pl["tracks"]:
        raise HTTPException(status_code=400, detail="Playlist has no tracks to sync.")
    return _sync_playlist_batch(pl["name"], pl["tracks"], skip_existing=True)


@app.get("/api/downloads")
def list_downloads() -> dict[str, Any]:
    return {"jobs": db.list_jobs(60)}


@app.get("/api/lyrics")
def get_lyrics(
    title: str = Query(..., min_length=1),
    artist: str = Query("Unknown Artist"),
    album: str = Query(""),
    duration_sec: float = Query(0.0),
    track_id: str | None = Query(None),
    video_id: str | None = Query(None),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    force_refresh: bool = Query(False),
) -> dict[str, Any]:
    local_path: str | None = None
    if track_id:
        trk = db.get_track(track_id)
        if trk and trk.get("local_path"):
            local_path = trk["local_path"]
    if not local_path and video_id:
        loc = db.find_local_by_video_id(video_id)
        if loc:
            local_path = loc["local_path"]

    return lyrics_service.fetch_lyrics_cascade(
        track_id=track_id,
        title=title,
        artist=artist,
        album=album,
        duration_sec=duration_sec,
        video_id=video_id,
        local_path=local_path,
        ytm_client=ytm_service.get_ytm_client(),
        force_refresh=force_refresh,
        source_url=source_url,
        source_kind=source_kind,
    )


@app.post("/api/lyrics/save")
def save_lyrics(req: SaveLyricsRequest) -> dict[str, Any]:
    lrc_text = req.lrc_text.strip()
    offset_ms = req.offset_ms
    if lrc_text and req.bake_offset and offset_ms != 0:
        lrc_text = lyrics_service.shift_lrc_timestamps(lrc_text, offset_ms)
        offset_ms = 0

    lines, _ = lyrics_service.parse_lrc(lrc_text) if lrc_text else ([], 0)
    is_synced = bool(lines)
    plain_text = req.plain_text.strip() or (media_tags.lrc_to_plain(lrc_text) if lrc_text else "")

    tkey = lyrics_service.make_track_key(req.track_id, req.video_id, req.artist, req.title)
    db.upsert_cached_lyrics(tkey, lrc_text, plain_text, is_synced, offset_ms, req.source)

    trk = db.get_track(req.track_id) if req.track_id else None
    if trk is None and req.video_id:
        trk = db.find_local_by_video_id(req.video_id)

    saved_lrc_path = ""
    if trk and trk.get("local_path") and Path(trk["local_path"]).is_file():
        settings = config.load_settings()
        audio_path = Path(trk["local_path"])
        lrc_p = media_tags.write_tags_and_lyrics(
            audio_path=audio_path,
            lrc_text=lrc_text,
            plain_text=plain_text,
            embed_lyrics=bool(settings["embed_lyrics"]),
            write_lrc_sidecar=bool(settings["write_lrc_sidecar"]),
        )
        if lrc_p:
            saved_lrc_path = str(lrc_p)
            trk["lrc_path"] = saved_lrc_path
            db.upsert_track(trk)

    return {
        "track_key": tkey,
        "lrc_text": lrc_text,
        "plain_text": plain_text,
        "lines": lines,
        "is_synced": is_synced,
        "offset_ms": offset_ms,
        "source": req.source,
        "saved_lrc_path": saved_lrc_path,
    }


@app.get("/api/track_info")
def track_info(
    track_id: str = Query(""),
    video_id: str = Query(""),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    title: str = Query(""),
    artist: str = Query(""),
    album: str = Query(""),
) -> dict[str, Any]:
    return info_dataset_service.fetch_track_and_artist_info(
        track_id=track_id,
        video_id=video_id,
        source_url=source_url,
        source_kind=source_kind,
        title=title,
        artist=artist,
        album=album,
    )


@app.post("/api/dataset/note")
def save_dataset_note(req: DatasetNoteRequest) -> dict[str, Any]:
    try:
        return info_dataset_service.save_dataset_note(
            local_path=req.local_path,
            description=req.description,
            tags=req.tags,
            mode=req.mode,
            output_dir=req.output_dir,
            title=req.title,
            artist=req.artist,
            album=req.album,
            duration_sec=req.duration_sec,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/local/cut")
def cut_local_audio(req: AudioCutRequest) -> dict[str, Any]:
    try:
        return info_dataset_service.cut_audio_clip(
            local_path=req.local_path,
            start_sec=req.start_sec,
            end_sec=req.end_sec,
            output_dir=req.output_dir,
            reencode=req.reencode,
            description=req.description,
            tags=req.tags,
            note_mode=req.note_mode,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/transcribe/status")
def transcribe_status(guardrails: bool = Query(False)) -> dict[str, Any]:
    if transcribe_service is None:
        return {"available": False, "detail": "Transcription disabled on mobile build."}
    return transcribe_service.get_transcribe_status(guardrails=guardrails)


@app.get("/api/transcribe/vram")
def transcribe_vram_status() -> dict[str, Any]:
    if transcribe_service is None:
        return {"supported": False}
    return transcribe_service.get_vram_info()


@app.post("/api/transcribe/vram")
def transcribe_vram_allocate(req: TranscribeVramRequest) -> dict[str, Any]:
    if transcribe_service is None:
        raise HTTPException(status_code=503, detail="Transcription unavailable on mobile.")
    try:
        return transcribe_service.allocate_vram_gb(req.gb)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/transcribe/hf_search")
def transcribe_hf_search(
    q: str = Query(""),
    engine: str = Query("whisper_cpp"),
    sort: str = Query("relevance"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    guardrails: bool = Query(False),
    max_size_gb: float = Query(0.0, ge=0.0),
) -> dict[str, Any]:
    if transcribe_service is None:
        raise HTTPException(status_code=503, detail="Transcription unavailable on mobile.")
    try:
        return transcribe_service.search_hf_models_paged(
            query=q,
            engine=engine,
            sort_by=sort,
            limit=limit,
            offset=offset,
            guardrails=guardrails,
            max_size_gb=max_size_gb,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"HuggingFace search failed: {exc}") from exc


@app.get("/api/transcribe/download_status")
def transcribe_download_status() -> dict[str, Any]:
    if transcribe_service is None:
        return {"status": "idle"}
    return transcribe_service.get_download_status()


@app.post("/api/transcribe/download_cancel")
def transcribe_download_cancel() -> dict[str, Any]:
    if transcribe_service is None:
        return {"status": "idle"}
    return transcribe_service.cancel_model_download()


@app.post("/api/transcribe/download_model")
def transcribe_download_model(req: TranscribeModelDownloadRequest) -> dict[str, Any]:
    if transcribe_service is None:
        raise HTTPException(status_code=503, detail="Transcription unavailable on mobile.")
    repo_id = req.repo_id.strip()
    filename = req.filename.strip()
    engine = req.engine.strip() or "whisper_cpp"
    if not repo_id and req.model_key.strip():
        repo_id = "ggerganov/whisper.cpp"
        filename = f"ggml-{req.model_key.strip()}.bin"
        engine = "whisper_cpp"
    if engine not in {"whisper_cpp", "llama_cpp", "mlx_audio", "transformers"}:
        raise HTTPException(status_code=400, detail=f"Unsupported engine: {engine}")
    try:
        return transcribe_service.start_model_download(repo_id=repo_id, engine=engine, filename=filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Model download failed: {exc}") from exc


@app.post("/api/transcribe")
def transcribe_track(req: TranscribeRequest) -> dict[str, Any]:
    if transcribe_service is None:
        raise HTTPException(status_code=503, detail="Transcription unavailable on mobile.")
    try:
        return transcribe_service.transcribe_audio(
            track_id=req.track_id,
            video_id=req.video_id,
            source_url=req.source_url,
            source_kind=req.source_kind,
            match_query=req.match_query,
            duration_sec=req.duration_sec,
            engine=req.engine,
            model_path_or_id=req.model_path_or_id,
            language=req.language,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/favorites")
def list_favorites(source_kind: str = Query("")) -> dict[str, Any]:
    return {"favorites": db.list_favorites(source_kind)}


@app.get("/api/favorites/check")
def check_favorite(source_kind: str = Query(""), url: str = Query(...)) -> dict[str, Any]:
    fav = db.is_favorite(source_kind=source_kind, url_or_id=url)
    return {"favorited": fav is not None, "favorite": fav}


@app.post("/api/favorites")
def add_favorite(req: FavoriteRequest) -> dict[str, Any]:
    try:
        fav = db.upsert_favorite(
            {
                "id": req.id,
                "source_kind": req.source_kind,
                "kind": req.kind,
                "name": req.name,
                "url": req.url,
                "subtitle": req.subtitle,
                "thumbnail_url": req.thumbnail_url,
                "note": req.note,
            }
        )
        return {"favorited": True, "favorite": fav}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/favorites")
def remove_favorite(id: str = Query(""), source_kind: str = Query(""), url: str = Query("")) -> dict[str, Any]:
    ok = db.delete_favorite(fav_id=id, source_kind=source_kind, url_or_id=url)
    return {"deleted": ok, "favorited": False}


@app.get("/api/discover")
def discover_hub(
    video_id: str = Query(""),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    artist: str = Query(""),
    title: str = Query(""),
    album: str = Query(""),
    track_id: str = Query(""),
) -> dict[str, Any]:
    local_path = ""
    if track_id:
        trk = db.get_track(track_id)
        if trk and trk.get("local_path"):
            local_path = trk["local_path"]
    try:
        return discover_service.fetch_discover_hub(
            video_id=video_id,
            source_url=source_url,
            source_kind=source_kind,
            artist=artist,
            title=title,
            album=album,
            local_path=local_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Discover failed: {exc}") from exc


@app.get("/api/discover/web")
def discover_web(
    q: str = Query(""),
    artist: str = Query(""),
    title: str = Query(""),
    album: str = Query(""),
    preset: str = Query("custom"),
) -> dict[str, Any]:
    try:
        return discover_service.web_search_explore(
            query=q,
            artist=artist,
            title=title,
            album=album,
            preset=preset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Web search failed: {exc}") from exc


@app.post("/api/radio/next")
def radio_next(req: RadioRequest) -> dict[str, Any]:
    try:
        tracks = discover_service.generate_radio_tracks(
            mode=req.mode,
            seed_track=req.seed_track,
            exclude_ids=req.exclude_ids,
            count=max(1, min(req.count, 25)),
        )
        return {"tracks": tracks, "mode": req.mode}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Radio generation failed: {exc}") from exc


@app.get("/api/waveform")
def track_waveform(
    track_id: str = Query(""),
    video_id: str = Query(""),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    match_query: str = Query(""),
    duration_sec: float = Query(0.0),
    bars: int = Query(160, ge=40, le=320),
) -> dict[str, Any]:
    return split_service.compute_waveform(
        track_id=track_id,
        video_id=video_id,
        source_url=source_url,
        source_kind=source_kind,
        match_query=match_query,
        duration_sec=duration_sec,
        bars=bars,
    )


@app.get("/api/timings")
def track_timings(
    track_id: str = Query(""),
    video_id: str = Query(""),
    source_url: str = Query(""),
    source_kind: str = Query(""),
    description: str = Query(""),
    duration_sec: float = Query(0.0),
) -> dict[str, Any]:
    local_path = ""
    if track_id:
        trk = db.get_track(track_id)
        if trk and trk.get("local_path"):
            local_path = trk["local_path"]
    if not local_path and video_id:
        loc = db.find_local_by_video_id(video_id)
        if loc:
            local_path = loc["local_path"]
    return split_service.extract_timings(
        video_id=video_id,
        source_url=source_url,
        source_kind=source_kind,
        local_path=local_path,
        description=description,
        duration_sec=duration_sec,
    )


@app.post("/api/download/split")
def download_split(req: SplitDownloadRequest) -> dict[str, Any]:
    job_id = ytm_service.create_job_id()
    db.upsert_job(
        {
            "job_id": job_id,
            "video_id": req.video_id,
            "source_url": req.source_url,
            "title": f"Split: {req.album or req.title}",
            "artist": req.artist,
            "status": "queued",
            "progress": 0.0,
            "message": "Queued split export",
            "created_at": time.time(),
        }
    )
    with _POOL_LOCK:
        _DOWNLOAD_POOL.submit(
            split_service.split_download_job,
            job_id,
            req.video_id,
            req.source_url,
            req.source_kind,
            req.match_query,
            req.title,
            req.artist,
            req.album,
            req.thumbnail_url,
            req.tracklist_text,
            req.snap,
            req.split_artist,
            req.id,
        )
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/eq/autoeq/search")
def autoeq_search(q: str = Query(""), limit: int = Query(30, ge=1, le=100)) -> dict[str, Any]:
    return eq_service.search_autoeq_profiles(query=q, limit=limit)


@app.post("/api/eq/autoeq/fetch")
def autoeq_fetch(req: AutoEqFetchRequest) -> dict[str, Any]:
    try:
        return eq_service.fetch_autoeq_preset(name=req.name, rel=req.rel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/eq/import")
def import_eq_preset(req: EqImportRequest) -> dict[str, Any]:
    try:
        return eq_service.parse_preset_text(req.content, filename=req.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/eq/upload")
async def upload_eq_preset(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await file.read()
    text = raw_bytes.decode("utf-8", errors="replace")
    try:
        return eq_service.parse_preset_text(text, filename=file.filename or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/")
def index() -> FileResponse:
    return FileResponse(_STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
