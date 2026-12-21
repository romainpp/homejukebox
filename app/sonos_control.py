"""Sonos control wrapper around SoCo.

Handles speaker discovery, now-playing, queue management, music library
browsing (NAS share + Sonos playlists/favorites) and playback control.
All communication is local (UPnP/SOAP) — no Sonos cloud account required.

API notes (verified against SoCo source):
- MusicLibrary.get_music_library_information(search_type, ...) -> SearchResult
- MusicLibrary.browse(ml_item, ...) -> SearchResult  (uses ml_item.item_id)
- MusicLibrary.browse_by_idstring(search_type, idstring, ...) -> SearchResult
- SearchResult has .items, .total_matches, .number_returned
- SoCo device: get_queue(), queue_size, add_to_queue(didl_item),
  add_uri_to_queue(uri), remove_from_queue(index), clear_queue(),
  play_from_queue(index), play/pause/stop/next/previous/seek,
  get_current_track_info(), get_current_transport_info(), volume, mute
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Optional

import soco
from soco import SoCo
from soco.data_structures import DidlItem, DidlObject
from soco.data_structures_entry import from_didl_string
from soco.exceptions import SoCoException

log = logging.getLogger("homejukebox.sonos")

# ---------------------------------------------------------------------------
# Browsable top-level categories shown in the UI.
# "soco_type" maps to SoCo's MusicLibrary SEARCH_TRANSLATION keys.
# ---------------------------------------------------------------------------
BROWSE_CATEGORIES = [
    # Quick picks first: streaming content (Apple Music, Qobuz, Tidal, …)
    # reaches guests through Favorites and Sonos playlists.
    {"id": "favorites",       "label": "Favorites",       "soco_type": "sonos_favorites", "icon": "⭐",
     "hint": "Hearted in the Sonos app — Apple Music, Qobuz, Tidal…"},
    {"id": "sonos_playlists", "label": "Sonos playlists", "soco_type": "sonos_playlists", "icon": "📻",
     "hint": "Built in the Sonos app, from any music service"},
    {"id": "artists",         "label": "Artists",            "soco_type": "artists",         "icon": "🎤"},
    {"id": "albums",          "label": "Albums",             "soco_type": "albums",          "icon": "💿"},
    {"id": "tracks",          "label": "All tracks",         "soco_type": "tracks",          "icon": "🎵"},
    {"id": "genres",          "label": "Genres",             "soco_type": "genres",          "icon": "🏷️"},
    {"id": "playlists",       "label": "Imported playlists",  "soco_type": "playlists",       "icon": "📋"},
]

_CATEGORY_MAP = {c["id"]: c for c in BROWSE_CATEGORIES}

# Categories searched when the frontend asks for "all" — quick picks first.
SEARCH_CATEGORIES = ["favorites", "sonos_playlists", "tracks", "albums", "artists"]


def _item_to_dict(item: Any, device_ip: str, queue_index: Optional[int] = None) -> dict:
    """Normalise a SoCo DIDL item into a JSON-friendly dict."""
    # Determine track vs container from the DIDL class, with isinstance fallback.
    item_class = getattr(item, "item_class", "") or ""
    is_container = item_class.startswith("object.container")
    if not item_class:
        is_container = not isinstance(item, DidlItem)
    is_track = not is_container

    d: dict[str, Any] = {
        "title": getattr(item, "title", "Unknown") or "Unknown",
        "item_id": getattr(item, "item_id", "") or "",
        "parent_id": getattr(item, "parent_id", "") or "",
        "is_track": is_track,
        "is_container": is_container,
    }
    creator = getattr(item, "creator", None)
    if creator:
        d["artist"] = creator
    album = getattr(item, "album", None)
    if album:
        d["album"] = album
    # URI: tracks carry it via their first resource; containers may not.
    uri = getattr(item, "uri", None)
    if not uri:
        resources = getattr(item, "resources", None) or []
        if resources:
            uri = getattr(resources[0], "uri", None)
    if uri:
        d["uri"] = uri
    # Album art — make absolute so the browser can load it from the speaker.
    art = getattr(item, "album_art_uri", None)
    if art:
        if art.startswith("http://") or art.startswith("https://"):
            d["album_art"] = art
        else:
            d["album_art"] = f"http://{device_ip}:1400{art}"
    if queue_index is not None:
        d["queue_index"] = queue_index
    return d


class SonosController:
    """Thread-safe wrapper around a single Sonos speaker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._device: Optional[SoCo] = None
        self._room_name: str = os.environ.get("SONOS_ROOM", "").strip()
        self._fixed_ip: str = os.environ.get("SONOS_IP", "").strip()
        self._last_error: Optional[str] = None

    # -- discovery ----------------------------------------------------------

    def discover(self) -> list[dict]:
        """Discover all Sonos speakers on the network."""
        try:
            devices = soco.discover(timeout=5)
            result = []
            for dev in devices or []:
                try:
                    result.append({
                        "name": dev.player_name,
                        "ip": dev.ip_address,
                        "uid": dev.uid,
                        "is_coordinator": dev.is_coordinator,
                    })
                except SoCoException:
                    continue
            return result
        except Exception as exc:  # noqa: BLE001
            self._last_error = str(exc)
            return []

    def connect(self) -> bool:
        """Connect to the configured (or first discovered) speaker."""
        with self._lock:
            try:
                if self._fixed_ip:
                    self._device = SoCo(self._fixed_ip)
                else:
                    devices = soco.discover(timeout=5)
                    if not devices:
                        self._last_error = "No Sonos speaker found on the network."
                        return False
                    devices = list(devices)
                    if self._room_name:
                        for dev in devices:
                            if dev.player_name.lower() == self._room_name.lower():
                                self._device = dev
                                break
                        if self._device is None:
                            self._last_error = (
                                f"Speaker '{self._room_name}' not found. "
                                f"Available: {[d.player_name for d in devices]}"
                            )
                            return False
                    else:
                        # Prefer the coordinator of a group, else first found.
                        self._device = next(
                            (d for d in devices if d.is_coordinator), devices[0]
                        )
                # Sanity check: speak to the device.
                self._device.player_name  # noqa: B018
                self._last_error = None
                return True
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                self._device = None
                return False

    def list_targets(self) -> list[dict]:
        """List controllable targets: one entry per group coordinator.

        A target is a room (single speaker) or a Sonos group. Transport
        commands only work on coordinators, so grouped members are shown as
        part of their coordinator's entry rather than separately.
        """
        try:
            devices = list(soco.discover(timeout=5) or [])
        except Exception as exc:  # noqa: BLE001
            self._last_error = str(exc)
            return []
        targets: dict[str, dict] = {}
        for dev in devices:
            try:
                group = dev.group
                coord = group.coordinator if group is not None else dev
                members = (
                    [m.player_name for m in group.members]
                    if group is not None
                    else [dev.player_name]
                )
                key = coord.ip_address
                if key not in targets:
                    targets[key] = {
                        "ip": coord.ip_address,
                        "uid": coord.uid,
                        "name": coord.player_name,
                        "members": sorted(members),
                    }
                else:
                    merged = set(targets[key]["members"]) | set(members)
                    targets[key]["members"] = sorted(merged)
                targets[key]["is_group"] = len(targets[key]["members"]) > 1
            except Exception:  # noqa: BLE001
                continue
        return list(targets.values())

    def select_target(self, ip: str) -> dict:
        """Switch control to the speaker/group whose coordinator has this IP."""
        with self._lock:
            try:
                dev = SoCo(ip)
                dev.player_name  # noqa: B018 — sanity check: speak to the device
                self._device = dev
                self._fixed_ip = ip  # keep this target across reconnects
                self._last_error = None
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                raise ConnectionError(f"Could not connect to {ip}: {exc}") from exc
        return self.target_status()

    def target_status(self) -> dict:
        """Status of the currently selected target, including group members."""
        if self._device is None:
            return {
                "connected": False,
                "room": None,
                "ip": None,
                "members": [],
                "is_group": False,
                "last_error": self._last_error,
            }
        try:
            dev = self._device
            group = dev.group
            members = (
                sorted(m.player_name for m in group.members)
                if group is not None
                else [dev.player_name]
            )
            return {
                "connected": True,
                "room": dev.player_name,
                "ip": dev.ip_address,
                "members": members,
                "is_group": len(members) > 1,
                "last_error": None,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "connected": False,
                "room": None,
                "ip": None,
                "members": [],
                "is_group": False,
                "last_error": str(exc),
            }

    # -- helpers ------------------------------------------------------------

    @property
    def device(self) -> SoCo:
        if self._device is None:
            if not self.connect():
                raise ConnectionError(
                    self._last_error or "Could not connect to a Sonos speaker."
                )
        assert self._device is not None
        return self._device

    @property
    def connected(self) -> bool:
        return self._device is not None

    @property
    def current_ip(self) -> Optional[str]:
        return self._device.ip_address if self._device is not None else None

    @property
    def room_name(self) -> str:
        try:
            return self.device.player_name
        except Exception:  # noqa: BLE001
            return "Unknown room"

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    def _ip(self) -> str:
        return self.device.ip_address

    def _make_container_ref(self, item_id: str) -> DidlObject:
        """Create a minimal DidlObject that references an item by its ID.

        Used with MusicLibrary.browse() which only reads .item_id to
        drill into a container.
        """
        return DidlObject(
            resources=[],
            title="",
            parent_id="",
            item_id=item_id,
        )

    def _get_item_metadata(self, item_id: str) -> Optional[DidlObject]:
        """Fetch an item's full DIDL metadata via ContentDirectory BrowseMetadata.

        Returns a DidlObject (e.g. a track item) that can be passed directly
        to device.add_to_queue(), preserving all streaming-service metadata.
        """
        response = self.device.contentDirectory.Browse([
            ("ObjectID", item_id),
            ("BrowseFlag", "BrowseMetadata"),
            ("Filter", "*"),
            ("StartingIndex", 0),
            ("RequestedCount", 1),
            ("SortCriteria", ""),
        ])
        result_xml = response.get("Result", "")
        if not result_xml:
            return None
        items = from_didl_string(result_xml)
        return items[0] if items else None

    # -- now playing / transport --------------------------------------------

    def get_now_playing(self) -> dict:
        dev = self.device
        try:
            track = dev.get_current_track_info()
        except SoCoException as exc:
            return {"error": str(exc), "state": "unknown"}

        try:
            transport = dev.get_current_transport_info()
            state = transport.get("current_transport_state", "UNKNOWN")
        except SoCoException:
            state = "UNKNOWN"

        art = track.get("album_art", "")
        if art and not art.startswith("http"):
            art = f"http://{dev.ip_address}:1400{art}"

        return {
            "room": dev.player_name,
            "state": state,  # PLAYING, PAUSED_PLAYBACK, STOPPED, TRANSITIONING
            "title": track.get("title", ""),
            "artist": track.get("artist", ""),
            "album": track.get("album", ""),
            "album_art": art or None,
            "duration": track.get("duration", ""),
            "position": track.get("position", ""),
            "uri": track.get("uri", ""),
        }

    def get_queue(self, start: int = 0, max_items: int = 200) -> dict:
        dev = self.device
        try:
            items = dev.get_queue(start=start, max_items=max_items)
        except SoCoException as exc:
            return {"error": str(exc), "items": [], "total": 0}

        try:
            total = dev.queue_size
        except Exception:  # noqa: BLE001
            total = len(items)

        ip = dev.ip_address
        return {
            "room": dev.player_name,
            "items": [
                _item_to_dict(item, ip, queue_index=start + i)
                for i, item in enumerate(items)
            ],
            "total": total,
            "start": start,
        }

    # -- playback control ----------------------------------------------------

    def play(self) -> dict:
        self.device.play()
        return {"ok": True}

    def pause(self) -> dict:
        self.device.pause()
        return {"ok": True}

    def play_pause(self) -> dict:
        dev = self.device
        state = dev.get_current_transport_info().get("current_transport_state", "")
        if state == "PLAYING":
            dev.pause()
        else:
            dev.play()
        return {"ok": True}

    def next(self) -> dict:
        dev = self.device
        try:
            dev.next()
        except AttributeError:
            dev.avTransport.Next([("InstanceID", 0)])
        return {"ok": True}

    def previous(self) -> dict:
        dev = self.device
        try:
            dev.previous()
        except AttributeError:
            dev.avTransport.Previous([("InstanceID", 0)])
        return {"ok": True}

    def stop(self) -> dict:
        self.device.stop()
        return {"ok": True}

    def set_volume(self, volume: int) -> dict:
        vol = max(0, min(100, int(volume)))
        # Apply to the whole group so no single speaker gets blasted.
        try:
            group = self.device.group
            if group and hasattr(group, "members"):
                for member in group.members:
                    member.volume = vol
            else:
                self.device.volume = vol
        except Exception:  # noqa: BLE001
            self.device.volume = vol
        return {"ok": True, "volume": vol}

    def get_volume(self) -> dict:
        dev = self.device
        return {"volume": dev.volume, "muted": bool(dev.mute)}

    def set_mute(self, muted: bool) -> dict:
        try:
            group = self.device.group
            if group and hasattr(group, "members"):
                for member in group.members:
                    member.mute = muted
            else:
                self.device.mute = muted
        except Exception:  # noqa: BLE001
            self.device.mute = muted
        return {"ok": True, "muted": muted}

    def seek(self, position: str) -> dict:
        """Seek to a position like '0:01:30' (H:MM:SS)."""
        self.device.seek(position)
        return {"ok": True}

    def play_queue_index(self, index: int) -> dict:
        """Jump to a specific track in the queue (0-based)."""
        self.device.play_from_queue(index)
        return {"ok": True}

    # -- queue management ----------------------------------------------------

    def add_item_to_queue(self, item_id: str, is_container: bool = False,
                          play: bool = False) -> dict:
        """Add an item to the queue by its Sonos item_id.

        For tracks: fetches the item's DIDL metadata via BrowseMetadata and
        adds it directly — this preserves streaming-service metadata.
        For containers (albums, playlists): browses into the container and
        adds every track inside.
        With play=True, playback jumps to the first newly added track.
        """
        dev = self.device
        try:
            start_index = dev.queue_size
        except Exception:  # noqa: BLE001
            start_index = 0
        log.info("Queue add: item_id=%r is_container=%s play=%s queue_size=%d",
                 item_id, is_container, play, start_index)

        try:
            if is_container:
                container_ref = self._make_container_ref(item_id)
                result = dev.music_library.browse(
                    container_ref, start=0, max_items=500, full_album_art_uri=True
                )
                children = result.items if hasattr(result, "items") else (result or [])
                count = 0
                for child in children:
                    child_class = getattr(child, "item_class", "") or ""
                    child_is_container = child_class.startswith("object.container")
                    if not child_class:
                        child_is_container = not isinstance(child, DidlItem)
                    if not child_is_container:
                        dev.add_to_queue(child)
                        count += 1
                log.info("Container add: %d children, %d tracks queued",
                         len(children), count)
                if count == 0:
                    return {"ok": False, "error": "No playable tracks found in this item."}
                if play:
                    log.info("Playing from queue index %d", start_index)
                    dev.play_from_queue(start_index)
                return {"ok": True, "added": count}

            # Single track: get its metadata and add it.
            item = self._get_item_metadata(item_id)
            if item is None:
                log.warning("No metadata returned for item_id=%r", item_id)
                return {"ok": False, "error": "Could not retrieve track metadata."}
            resources = getattr(item, "resources", None) or []
            uri = getattr(resources[0], "uri", None) if resources else None
            log.info("Track metadata: title=%r uri=%r resources=%d",
                     getattr(item, "title", None), uri, len(resources))
            if not uri:
                return {
                    "ok": False,
                    "error": "This item has no playable stream URI — it may be "
                             "an unsupported favorite type (e.g. a radio station).",
                }
            dev.add_to_queue(item)
            if play:
                log.info("Playing from queue index %d", start_index)
                dev.play_from_queue(start_index)
            return {"ok": True, "added": 1}

        except ConnectionError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("Queue add failed for item_id=%r", item_id)
            return {"ok": False, "error": str(exc)}

    def clear_queue(self) -> dict:
        self.device.clear_queue()
        return {"ok": True}

    def remove_from_queue(self, index: int) -> dict:
        """Remove a track from the queue by its 0-based index."""
        dev = self.device
        try:
            size = dev.queue_size
        except Exception:  # noqa: BLE001
            size = None
        if size is not None and not (0 <= index < size):
            return {"ok": False, "error": "Index out of range."}
        dev.remove_from_queue(index)
        return {"ok": True}

    # -- library browsing ----------------------------------------------------

    def get_categories(self) -> list[dict]:
        return [
            {
                "id": c["id"],
                "label": c["label"],
                "icon": c["icon"],
                "hint": c.get("hint", ""),
            }
            for c in BROWSE_CATEGORIES
        ]

    def browse(self, category_id: str, parent_id: Optional[str] = None,
               start: int = 0, max_items: int = 100) -> dict:
        """Browse a category, optionally drilling into a container item.

        Top-level: uses get_music_library_information(search_type).
        Drill-down: uses browse() with a DidlObject referencing parent_id —
        this works at any depth because the item_id encodes the full path.
        """
        dev = self.device
        cat = _CATEGORY_MAP.get(category_id)
        if cat is None:
            return {"error": f"Unknown category '{category_id}'", "items": []}

        try:
            if parent_id:
                ref = self._make_container_ref(parent_id)
                result = dev.music_library.browse(
                    ref, start=start, max_items=max_items, full_album_art_uri=True
                )
            else:
                result = dev.music_library.get_music_library_information(
                    cat["soco_type"],
                    start=start,
                    max_items=max_items,
                    full_album_art_uri=True,
                )
        except SoCoException as exc:
            return {"error": str(exc), "items": []}

        items_raw = result.items if hasattr(result, "items") else (result or [])
        total = getattr(result, "total_matches", len(items_raw))
        number_returned = getattr(result, "number_returned", len(items_raw))

        ip = dev.ip_address
        items = [_item_to_dict(item, ip) for item in items_raw]

        return {
            "category": category_id,
            "parent_id": parent_id,
            "items": items,
            "total": total,
            "returned": number_returned,
            "start": start,
        }

    def search(self, query: str, category_id: str = "all",
               max_items: int = 50) -> dict:
        """Search the music library, playlists and favorites with a fuzzy term.

        With category_id="all", several categories are searched and merged;
        per-category failures are collected in `errors` instead of failing
        the whole request.
        """
        dev = self.device
        categories = SEARCH_CATEGORIES if category_id == "all" else [category_id]
        per_category = max(10, max_items // len(categories))

        items: list[dict] = []
        errors: list[str] = []
        seen: set = set()
        ip = dev.ip_address

        for cat_id in categories:
            cat = _CATEGORY_MAP.get(cat_id)
            if cat is None:
                continue
            try:
                result = dev.music_library.get_music_library_information(
                    cat["soco_type"],
                    search_term=query,
                    max_items=per_category,
                    full_album_art_uri=True,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{cat['label']}: {exc}")
                continue
            items_raw = result.items if hasattr(result, "items") else (result or [])
            for item in items_raw:
                d = _item_to_dict(item, ip)
                d["category"] = cat["label"]
                key = (d.get("item_id"), d.get("uri"))
                if key in seen:
                    continue
                seen.add(key)
                items.append(d)

        return {"query": query, "items": items[:max_items], "errors": errors}


# Singleton used by the FastAPI app.
controller = SonosController()
