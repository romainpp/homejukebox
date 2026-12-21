"""HomeJukebox — FastAPI application.

Serves a mobile-first web UI and a JSON REST API that wraps a Sonos
speaker on the local network. Guests open the page in a browser, browse
the music library / Sonos playlists / favorites, add tracks to the queue
and control playback.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .sonos_control import controller

STATIC_DIR = Path(__file__).parent / "static"

# Short commit SHA injected at image build time (see Dockerfile / Actions).
GIT_SHA = os.environ.get("GIT_SHA", "dev")[:7]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class QueueAddRequest(BaseModel):
    """Add an item to the queue by its Sonos item_id.

    `item_id` is the DIDL item ID returned by the browse/search endpoints
    (e.g. "A:TRACKS/...", "A:ALBUM/...", "FV:2/...").
    Set `is_container` for albums/playlists/artists to add all their tracks.
    """

    item_id: str
    is_container: bool = False
    play: bool = False


class VolumeRequest(BaseModel):
    volume: int


class MuteRequest(BaseModel):
    muted: bool


class SeekRequest(BaseModel):
    position: str  # e.g. "0:01:30"


class PlayQueueIndexRequest(BaseModel):
    index: int


class RemoveFromQueueRequest(BaseModel):
    index: int


class SelectTargetRequest(BaseModel):
    ip: str


# ---------------------------------------------------------------------------
# App lifecycle
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Try to connect on startup, but don't crash if no speaker is found —
    # the UI will show a reconnect button.
    controller.connect()
    yield


app = FastAPI(title="HomeJukebox", lifespan=lifespan)


@app.middleware("http")
async def no_cache_frontend(request, call_next):
    """Revalidate the frontend on every load so updates need no hard refresh."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---------------------------------------------------------------------------
# Exception helper
# ---------------------------------------------------------------------------

def _handle(func, *args, **kwargs):
    """Run a controller method and translate failures into HTTP errors."""
    try:
        result = func(*args, **kwargs)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if isinstance(result, dict) and result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])
    if isinstance(result, dict) and result.get("ok") is False:
        raise HTTPException(
            status_code=502, detail=result.get("error", "Operation failed")
        )
    return result


# ---------------------------------------------------------------------------
# Status / discovery
# ---------------------------------------------------------------------------

@app.get("/api/status")
def status():
    return {
        **controller.target_status(),
        "version": __version__,
        "git_sha": GIT_SHA,
    }


@app.get("/api/speakers")
def speakers():
    """List controllable targets (rooms/groups) and the current selection."""
    return {
        "targets": controller.list_targets(),
        "current_ip": controller.current_ip,
    }


@app.post("/api/speakers/select")
def select_speaker(req: SelectTargetRequest):
    """Switch control to another speaker or group (coordinator IP)."""
    return _handle(controller.select_target, req.ip)


@app.post("/api/reconnect")
def reconnect():
    ok = controller.connect()
    if not ok:
        raise HTTPException(
            status_code=503,
            detail=controller.last_error or "Connection failed",
        )
    return {"ok": True, "room": controller.room_name}


# ---------------------------------------------------------------------------
# Now playing / queue
# ---------------------------------------------------------------------------

@app.get("/api/now-playing")
def now_playing():
    return _handle(controller.get_now_playing)


@app.get("/api/queue")
def queue(start: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
    return _handle(controller.get_queue, start=start, max_items=limit)


@app.get("/api/volume")
def volume():
    return _handle(controller.get_volume)


# ---------------------------------------------------------------------------
# Playback control
# ---------------------------------------------------------------------------

@app.post("/api/control/play")
def play():
    return _handle(controller.play)


@app.post("/api/control/pause")
def pause():
    return _handle(controller.pause)


@app.post("/api/control/play-pause")
def play_pause():
    return _handle(controller.play_pause)


@app.post("/api/control/next")
def next_track():
    return _handle(controller.next)


@app.post("/api/control/previous")
def previous_track():
    return _handle(controller.previous)


@app.post("/api/control/stop")
def stop():
    return _handle(controller.stop)


@app.post("/api/control/volume")
def set_volume(req: VolumeRequest):
    return _handle(controller.set_volume, req.volume)


@app.post("/api/control/mute")
def set_mute(req: MuteRequest):
    return _handle(controller.set_mute, req.muted)


@app.post("/api/control/seek")
def seek(req: SeekRequest):
    return _handle(controller.seek, req.position)


@app.post("/api/control/play-queue-index")
def play_queue_index(req: PlayQueueIndexRequest):
    return _handle(controller.play_queue_index, req.index)


# ---------------------------------------------------------------------------
# Queue management
# ---------------------------------------------------------------------------

@app.post("/api/queue/add")
def queue_add(req: QueueAddRequest):
    return _handle(
        controller.add_item_to_queue, req.item_id,
        is_container=req.is_container, play=req.play,
    )


@app.post("/api/queue/clear")
def queue_clear():
    return _handle(controller.clear_queue)


@app.post("/api/queue/remove")
def queue_remove(req: RemoveFromQueueRequest):
    return _handle(controller.remove_from_queue, req.index)


# ---------------------------------------------------------------------------
# Library browsing
# ---------------------------------------------------------------------------

@app.get("/api/categories")
def categories():
    return {"categories": controller.get_categories()}


@app.get("/api/browse/{category_id}")
def browse(
    category_id: str,
    parent_id: Optional[str] = Query(None),
    start: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    return _handle(
        controller.browse,
        category_id,
        parent_id=parent_id,
        start=start,
        max_items=limit,
    )


@app.get("/api/search")
def search(
    q: str = Query(..., min_length=1),
    category: str = Query("all"),
    limit: int = Query(50, ge=1, le=200),
):
    return _handle(controller.search, q, category_id=category, max_items=limit)


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
def health():
    return {"status": "ok"}
