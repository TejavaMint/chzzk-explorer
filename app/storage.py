"""Persistent local configuration, blocked channels, and DPAPI-encrypted auth cookie storage."""

from __future__ import annotations

import base64
import calendar
import copy
import ctypes
from ctypes import wintypes
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from typing import Any


APP_DIR_NAME = "ChzzkExplorer"
CHANNEL_STATS_TTL_SECONDS = 3600
_CHANNEL_STATS_PRUNE_SECONDS = 24 * 3600
_CHANNEL_STATS_MAX_ENTRIES = 25000

DEFAULT_FILTERS: dict[str, Any] = {
    "min_viewers": None,
    "max_viewers": None,
    "min_followers": None,
    "max_followers": None,
    "min_total_live_hours": None,
    "max_total_live_hours": None,
    "include_tags": [],
    "exclude_tags": [],
    "include_tag_sets": [],
    "exclude_tag_sets": [],
    "include_mode": "or",
    "talk_only": False,
    "category_type": "",
    "category_id": "",
    "category_value": "",
    "sort_by": "popular",
    "first_broadcast_preset": "",
    "first_broadcast_min_preset": "",
    "first_broadcast_max_preset": "",
    "first_broadcast_detail": False,
    "first_broadcast_start": "",
    "first_broadcast_end": "",
    "first_broadcast_end_tracks_today": False,
    "uptime_preset": "",
    "uptime_min_minutes": None,
    "uptime_max_minutes": None,
    "auto_refresh_enabled": False,
    "auto_refresh_seconds": 60,
    "auto_refresh_skip_random": True,
    "auto_refresh_pause_on_scroll": True,
    "follow_filter": "all",
}

_DATE_YMD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_DATE_PRESETS = ("today", "3days", "week", "2weeks", "month", "2months", "3months", "6months", "year", "2years")
_VALID_UPTIME_PRESETS = ("5m", "10m", "30m", "60m", "120m", "180m", "360m", "720m", "1440m", "2880m")
_VALID_INCLUDE_TAG_SETS = ("virtual", "cam", "male", "female", "custom")
_VALID_EXCLUDE_TAG_SETS = ("virtual", "cam", "male", "female", "custom")
_VALID_FOLLOW_FILTERS = ("all", "following", "not_following")
_VALID_THEMES = ("dark", "light")
_VALID_ACCENT_COLORS = ("green", "blue", "violet", "amber", "rose")
_VALID_LIVE_LAYOUT_MODES = ("auto", "horizontal", "vertical")
_VALID_LIVE_SLOT_COUNTS = (1, 2, 3)
_VALID_LATENCY_MODES = ("instant", "smooth")
_VALID_COLLAPSED_SECTIONS = (
    "category",
    "viewers",
    "followers",
    "first_broadcast",
    "uptime",
    "total_hours",
    "include_tags",
    "exclude_tags",
)


def _subtract_months_clamped(base_date: date, months_back: int) -> date:
    total_months = (base_date.year * 12 + (base_date.month - 1)) - months_back
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base_date.day, max_day))


def compute_preset_date(preset: str, today: date | None = None) -> str:
    """Compute YYYY-MM-DD date string for a single date bound preset."""
    ref = today or date.today()
    if preset == "today":
        return ref.isoformat()
    if preset == "3days":
        return (ref - timedelta(days=3)).isoformat()
    if preset == "week":
        return (ref - timedelta(days=7)).isoformat()
    if preset == "2weeks":
        return (ref - timedelta(days=14)).isoformat()
    if preset == "month":
        return _subtract_months_clamped(ref, 1).isoformat()
    if preset == "2months":
        return _subtract_months_clamped(ref, 2).isoformat()
    if preset == "3months":
        return _subtract_months_clamped(ref, 3).isoformat()
    if preset == "6months":
        return _subtract_months_clamped(ref, 6).isoformat()
    if preset == "year":
        return _subtract_months_clamped(ref, 12).isoformat()
    if preset == "2years":
        return _subtract_months_clamped(ref, 24).isoformat()
    return ""


def compute_preset_date_range(preset: str, today: date | None = None) -> tuple[str, str]:
    """Compute inclusive YYYY-MM-DD (start, end) range for a date preset."""
    ref = today or date.today()
    start_str = compute_preset_date(preset, ref)
    if not start_str:
        return "", ""
    return start_str, ref.isoformat()


def rollover_first_broadcast_filters(
    filters: dict[str, Any],
    today: date | None = None,
    prev_today: date | None = None,
) -> tuple[dict[str, Any], bool]:
    """Advance date-filter bounds when the calendar day changes."""
    ref = today or date.today()
    today_str = ref.isoformat()
    prev_str = prev_today.isoformat() if prev_today is not None else None

    updated = copy.deepcopy(filters)
    changed = False
    min_preset = str(updated.get("first_broadcast_min_preset") or "")
    max_preset = str(updated.get("first_broadcast_max_preset") or "")
    legacy_preset = str(updated.get("first_broadcast_preset") or "")

    if min_preset in _VALID_DATE_PRESETS or max_preset in _VALID_DATE_PRESETS:
        if min_preset in _VALID_DATE_PRESETS:
            new_start = compute_preset_date(min_preset, ref)
            if updated.get("first_broadcast_start") != new_start:
                updated["first_broadcast_start"] = new_start
                changed = True
        if max_preset in _VALID_DATE_PRESETS:
            new_end = compute_preset_date(max_preset, ref)
            tracks_today = max_preset == "today"
            if (
                updated.get("first_broadcast_end") != new_end
                or bool(updated.get("first_broadcast_end_tracks_today")) != tracks_today
            ):
                updated["first_broadcast_end"] = new_end
                updated["first_broadcast_end_tracks_today"] = tracks_today
                changed = True
        else:
            end_val = str(updated.get("first_broadcast_end") or "")
            tracks_today = bool(updated.get("first_broadcast_end_tracks_today"))
            if end_val and (tracks_today or (prev_str is not None and end_val == prev_str)):
                if end_val != today_str or not tracks_today:
                    updated["first_broadcast_end"] = today_str
                    updated["first_broadcast_end_tracks_today"] = True
                    changed = True
        return updated, changed

    if legacy_preset in _VALID_DATE_PRESETS:
        new_start, new_end = compute_preset_date_range(legacy_preset, ref)
        if (
            updated.get("first_broadcast_start") != new_start
            or updated.get("first_broadcast_end") != new_end
            or not updated.get("first_broadcast_end_tracks_today")
        ):
            updated["first_broadcast_start"] = new_start
            updated["first_broadcast_end"] = new_end
            updated["first_broadcast_end_tracks_today"] = True
            changed = True
    else:
        end_val = str(updated.get("first_broadcast_end") or "")
        tracks_today = bool(updated.get("first_broadcast_end_tracks_today"))
        if end_val and (tracks_today or (prev_str is not None and end_val == prev_str)):
            if end_val != today_str or not tracks_today:
                updated["first_broadcast_end"] = today_str
                updated["first_broadcast_end_tracks_today"] = True
                changed = True

    return updated, changed


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_protect(raw_bytes: bytes) -> bytes:
    """Encrypt bytes using Windows DPAPI (CryptProtectData) for the current user."""
    if sys.platform != "win32":
        return raw_bytes
    if not raw_bytes:
        return b""

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    buf = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
    in_blob = _DATA_BLOB(len(raw_bytes), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()

    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "ChzzkExplorerAuth",
        None,
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData failed with error {ctypes.GetLastError()}")

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(enc_bytes: bytes) -> bytes:
    """Decrypt bytes using Windows DPAPI (CryptUnprotectData)."""
    if sys.platform != "win32":
        return enc_bytes
    if not enc_bytes:
        return b""

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    buf = ctypes.create_string_buffer(enc_bytes, len(enc_bytes))
    in_blob = _DATA_BLOB(len(enc_bytes), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed with error {ctypes.GetLastError()}")

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def get_app_data_dir() -> Path:
    """Return the persistent AppData directory for ChzzkExplorer."""
    base = os.environ.get("APPDATA") or str(Path.home())
    path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_webview_storage_dir() -> Path:
    """Return the persistent WebView2 user-data directory."""
    path = get_app_data_dir() / "webview_data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _normalize_filters(raw: Any) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_FILTERS)
    if not isinstance(raw, dict):
        return out

    for key in (
        "min_viewers",
        "max_viewers",
        "min_followers",
        "max_followers",
        "min_total_live_hours",
        "max_total_live_hours",
        "uptime_min_minutes",
        "uptime_max_minutes",
    ):
        val = raw.get(key)
        if val is None or val == "" or isinstance(val, bool):
            out[key] = None
        else:
            try:
                parsed = int(val)
                out[key] = max(0, parsed)
            except (TypeError, ValueError):
                out[key] = None

    for key in ("include_tags", "exclude_tags"):
        vals = raw.get(key)
        if isinstance(vals, list):
            cleaned: list[str] = []
            seen: set[str] = set()
            for item in vals:
                s = str(item).strip().lstrip("#")
                low = s.lower()
                if s and low not in seen:
                    seen.add(low)
                    cleaned.append(s)
            out[key] = cleaned

    for key, allowed in (
        ("include_tag_sets", _VALID_INCLUDE_TAG_SETS),
        ("exclude_tag_sets", _VALID_EXCLUDE_TAG_SETS),
    ):
        vals = raw.get(key)
        if isinstance(vals, list):
            cleaned_sets: list[str] = []
            for item in vals:
                s = str(item).strip()
                if s in allowed and s not in cleaned_sets:
                    cleaned_sets.append(s)
            out[key] = cleaned_sets

    if raw.get("include_mode") in ("or", "and"):
        out["include_mode"] = raw["include_mode"]

    cat_type = str(raw.get("category_type") or "").strip()
    cat_id = str(raw.get("category_id") or "").strip()
    cat_val = str(raw.get("category_value") or "").strip()
    legacy_talk = bool(raw.get("talk_only", False))
    if cat_id:
        out["category_type"] = cat_type
        out["category_id"] = cat_id
        out["category_value"] = cat_val or cat_id
        out["talk_only"] = cat_id.lower() == "talk" and (not cat_type or cat_type.upper() == "ETC")
    elif legacy_talk:
        out["category_type"] = "ETC"
        out["category_id"] = "talk"
        out["category_value"] = "talk"
        out["talk_only"] = True
    else:
        out["category_type"] = ""
        out["category_id"] = ""
        out["category_value"] = ""
        out["talk_only"] = False

    if raw.get("sort_by") in ("popular", "viewers_asc", "latest", "oldest", "random"):
        out["sort_by"] = raw["sort_by"]
    if raw.get("follow_filter") in _VALID_FOLLOW_FILTERS:
        out["follow_filter"] = raw["follow_filter"]

    preset = raw.get("first_broadcast_preset")
    if preset == "" or preset in _VALID_DATE_PRESETS:
        out["first_broadcast_preset"] = preset
    min_preset = raw.get("first_broadcast_min_preset")
    if min_preset == "" or min_preset in _VALID_DATE_PRESETS:
        out["first_broadcast_min_preset"] = min_preset
    max_preset = raw.get("first_broadcast_max_preset")
    if max_preset == "" or max_preset in _VALID_DATE_PRESETS:
        out["first_broadcast_max_preset"] = max_preset
    if (
        out["first_broadcast_preset"] in _VALID_DATE_PRESETS
        and not out["first_broadcast_min_preset"]
        and not out["first_broadcast_max_preset"]
        and "first_broadcast_min_preset" not in raw
    ):
        out["first_broadcast_min_preset"] = out["first_broadcast_preset"]
    out["first_broadcast_detail"] = bool(raw.get("first_broadcast_detail", False))

    for key in ("first_broadcast_start", "first_broadcast_end"):
        val = str(raw.get(key) or "").strip()[:10]
        out[key] = val if _DATE_YMD_RE.match(val) else ""

    out["first_broadcast_end_tracks_today"] = bool(raw.get("first_broadcast_end_tracks_today", False))
    u_preset = raw.get("uptime_preset")
    if u_preset == "" or u_preset in _VALID_UPTIME_PRESETS:
        out["uptime_preset"] = u_preset
    out["auto_refresh_enabled"] = bool(raw.get("auto_refresh_enabled", False))
    out["auto_refresh_skip_random"] = bool(raw.get("auto_refresh_skip_random", True))
    out["auto_refresh_pause_on_scroll"] = bool(raw.get("auto_refresh_pause_on_scroll", True))
    if raw.get("auto_refresh_seconds") is not None:
        try:
            secs = int(raw.get("auto_refresh_seconds"))
            out["auto_refresh_seconds"] = max(15, min(86400, secs))
        except (TypeError, ValueError):
            out["auto_refresh_seconds"] = 60
    elif raw.get("auto_refresh_minutes") is not None:
        try:
            mins = int(raw.get("auto_refresh_minutes"))
            out["auto_refresh_seconds"] = max(15, min(86400, mins * 60))
        except (TypeError, ValueError):
            out["auto_refresh_seconds"] = 60
    else:
        out["auto_refresh_seconds"] = 60

    return out


DEFAULT_SETTINGS: dict[str, Any] = {
    "link_open_mode": "existing",
    "sidebar_collapsed": False,
    "theme": "dark",
    "accent_color": "green",
    "auto_check_update": False,
    "live_layout_mode": "auto",
    "live_slot_count": 2,
    "latency_correction_mode": "instant",
    "latency_smooth_speed": 1.1,
    "auto_latency_enabled": False,
    "auto_latency_threshold": 10,
    "auto_disable_follow_notification": False,
    "hide_chat_ranking": False,
    "block_filter_enabled": True,
    "collapsed_filter_sections": [],
}

DEFAULT_LIVE_SESSION: dict[str, Any] = {
    "enabled": False,
    "slots": [None, None, None],
}

DEFAULT_LIVE_NOTIFICATIONS: dict[str, Any] = {
    "items": [],
    "seen_live_ids": [],
    "unread": False,
}

_CHANNEL_ID_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def _normalize_live_notifications(raw: Any) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_LIVE_NOTIFICATIONS)
    if not isinstance(raw, dict):
        return out
    out["unread"] = bool(raw.get("unread", False))
    items_in = raw.get("items")
    clean_items: list[dict[str, Any]] = []
    seen_item_keys: set[tuple[str, int]] = set()
    if isinstance(items_in, list):
        for entry in items_in:
            if not isinstance(entry, dict):
                continue
            cid = str(entry.get("channelId") or "").strip()
            if not _CHANNEL_ID_SESSION_RE.match(cid):
                continue
            try:
                live_id = max(0, int(entry.get("liveId") or 0))
            except (TypeError, ValueError):
                live_id = 0
            dedup_key = (cid, live_id)
            if dedup_key in seen_item_keys:
                continue
            seen_item_keys.add(dedup_key)
            clean_items.append(
                {
                    "liveId": live_id,
                    "channelId": cid,
                    "channelName": str(entry.get("channelName") or cid),
                    "channelImageUrl": str(entry.get("channelImageUrl") or ""),
                    "liveTitle": str(entry.get("liveTitle") or ""),
                    "openDate": str(entry.get("openDate") or ""),
                    "liveCategoryValue": str(entry.get("liveCategoryValue") or ""),
                    "detectedAt": str(entry.get("detectedAt") or ""),
                    "liveUrl": str(entry.get("liveUrl") or f"https://chzzk.naver.com/live/{cid}"),
                }
            )
            if len(clean_items) >= 50:
                break
    out["items"] = clean_items

    seen_ids_in = raw.get("seen_live_ids")
    clean_seen: list[int] = []
    seen_set: set[int] = set()
    if isinstance(seen_ids_in, list):
        for val in seen_ids_in:
            if isinstance(val, bool):
                continue
            try:
                lid = int(val)
            except (TypeError, ValueError):
                continue
            if lid > 0 and lid not in seen_set:
                seen_set.add(lid)
                clean_seen.append(lid)
                if len(clean_seen) >= 200:
                    break
    out["seen_live_ids"] = clean_seen
    return out


def _normalize_live_session(raw: Any) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_LIVE_SESSION)
    if not isinstance(raw, dict):
        return out
    enabled = bool(raw.get("enabled", False))
    out["enabled"] = enabled
    if not enabled:
        return out
    raw_slots = raw.get("slots")
    if isinstance(raw_slots, list):
        norm_slots: list[dict[str, str] | None] = []
        for idx in range(3):
            entry = raw_slots[idx] if idx < len(raw_slots) else None
            if isinstance(entry, dict):
                cid = str(entry.get("channelId") or "").strip()
                if _CHANNEL_ID_SESSION_RE.match(cid):
                    norm_slots.append(
                        {
                            "channelId": cid,
                            "channelName": str(entry.get("channelName") or ""),
                            "liveTitle": str(entry.get("liveTitle") or ""),
                        }
                    )
                    continue
            norm_slots.append(None)
        out["slots"] = norm_slots
    return out


def _normalize_settings(raw: Any) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return out
    if raw.get("link_open_mode") in ("existing", "new_window"):
        out["link_open_mode"] = raw["link_open_mode"]
    out["sidebar_collapsed"] = bool(raw.get("sidebar_collapsed", False))
    if raw.get("theme") in _VALID_THEMES:
        out["theme"] = raw["theme"]
    if raw.get("accent_color") in _VALID_ACCENT_COLORS:
        out["accent_color"] = raw["accent_color"]
    out["auto_check_update"] = bool(raw.get("auto_check_update", False))
    if raw.get("live_layout_mode") in _VALID_LIVE_LAYOUT_MODES:
        out["live_layout_mode"] = raw["live_layout_mode"]
    raw_count = raw.get("live_slot_count")
    if not isinstance(raw_count, bool) and raw_count is not None:
        try:
            cnt = int(raw_count)
            if cnt in _VALID_LIVE_SLOT_COUNTS:
                out["live_slot_count"] = cnt
        except (TypeError, ValueError):
            pass
    if raw.get("latency_correction_mode") in _VALID_LATENCY_MODES:
        out["latency_correction_mode"] = raw["latency_correction_mode"]
    raw_speed = raw.get("latency_smooth_speed")
    if not isinstance(raw_speed, bool) and raw_speed is not None:
        try:
            spd = float(raw_speed)
            if spd == spd:
                clamped = max(1.05, min(1.5, spd))
                out["latency_smooth_speed"] = round(round(clamped * 20) / 20, 2)
        except (TypeError, ValueError):
            pass
    out["auto_latency_enabled"] = bool(raw.get("auto_latency_enabled", False))
    raw_thresh = raw.get("auto_latency_threshold")
    if not isinstance(raw_thresh, bool) and raw_thresh is not None:
        try:
            th = int(raw_thresh)
            out["auto_latency_threshold"] = max(5, min(20, th))
        except (TypeError, ValueError):
            pass
    out["auto_disable_follow_notification"] = bool(raw.get("auto_disable_follow_notification", False))
    out["hide_chat_ranking"] = bool(raw.get("hide_chat_ranking", False))
    out["block_filter_enabled"] = bool(raw.get("block_filter_enabled", True))
    raw_collapsed = raw.get("collapsed_filter_sections")
    if isinstance(raw_collapsed, list):
        clean_collapsed: list[str] = []
        for item in raw_collapsed:
            sec = str(item or "").strip()
            if sec in _VALID_COLLAPSED_SECTIONS and sec not in clean_collapsed:
                clean_collapsed.append(sec)
        out["collapsed_filter_sections"] = clean_collapsed
    return out


class AppStorage:
    """Manages reading/writing config.json atomically with DPAPI cookie protection."""

    def __init__(self, config_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self.config_path = config_path or (get_app_data_dir() / "config.json")
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.stats_cache_path = self.config_path.parent / "channel_stats_cache.json"
        self._data: dict[str, Any] = {
            "filters": copy.deepcopy(DEFAULT_FILTERS),
            "settings": copy.deepcopy(DEFAULT_SETTINGS),
            "live_session": copy.deepcopy(DEFAULT_LIVE_SESSION),
            "live_notifications": copy.deepcopy(DEFAULT_LIVE_NOTIFICATIONS),
            "blocked_channels": {},
            "auth_encrypted": "",
        }
        self._stats_cache: dict[str, dict[str, Any]] = {}
        self._stats_dirty: bool = False
        self.load()
        self._load_stats_cache()

    def load(self) -> None:
        with self._lock:
            if not self.config_path.exists():
                return
            try:
                with self.config_path.open("r", encoding="utf-8") as fh:
                    raw = json.load(fh)
            except Exception:
                return

            if not isinstance(raw, dict):
                return

            self._data["filters"] = _normalize_filters(raw.get("filters"))
            self._data["settings"] = _normalize_settings(raw.get("settings"))
            self._data["live_session"] = _normalize_live_session(raw.get("live_session"))
            self._data["live_notifications"] = _normalize_live_notifications(raw.get("live_notifications"))

            blocked_raw = raw.get("blocked_channels")
            blocked_clean: dict[str, dict[str, str]] = {}
            if isinstance(blocked_raw, dict):
                for cid, info in blocked_raw.items():
                    if not isinstance(cid, str) or not cid.strip():
                        continue
                    if isinstance(info, dict):
                        blocked_clean[cid] = {
                            "channelId": cid,
                            "channelName": str(info.get("channelName") or cid),
                            "channelImageUrl": str(info.get("channelImageUrl") or ""),
                            "blockedAt": str(info.get("blockedAt") or ""),
                        }
            self._data["blocked_channels"] = blocked_clean

            enc = raw.get("auth_encrypted")
            self._data["auth_encrypted"] = enc if isinstance(enc, str) else ""

    def _atomic_write_json(
        self,
        target_path: Path,
        payload_obj: Any,
        prefix: str,
        *,
        compact: bool = False,
    ) -> None:
        with self._lock:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = (
                json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":"))
                if compact
                else json.dumps(payload_obj, ensure_ascii=False, indent=2)
            )
            fd, tmp_path = tempfile.mkstemp(
                prefix=prefix,
                suffix=".tmp",
                dir=str(target_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)

                retry_delays = (0.02, 0.04, 0.08, 0.12, 0.2, 0.3)
                last_exc: OSError | None = None
                for delay in retry_delays:
                    try:
                        os.replace(tmp_path, target_path)
                        last_exc = None
                        break
                    except PermissionError as exc:
                        last_exc = exc
                        time.sleep(delay)
                    except OSError as exc:
                        last_exc = exc
                        time.sleep(delay)

                if last_exc is not None:
                    # One final os.replace attempt, then direct write fallback if target is locked against rename.
                    try:
                        os.replace(tmp_path, target_path)
                    except PermissionError:
                        target_path.write_text(serialized, encoding="utf-8")
                        try:
                            if os.path.exists(tmp_path):
                                os.unlink(tmp_path)
                        except OSError:
                            pass
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except OSError:
                    pass
                raise

    def save(self) -> None:
        self._atomic_write_json(self.config_path, self._data, "config_")

    def _load_stats_cache(self) -> None:
        with self._lock:
            if not self.stats_cache_path.exists():
                self._stats_cache = {}
                return
            try:
                with self.stats_cache_path.open("r", encoding="utf-8") as fh:
                    raw = json.load(fh)
            except Exception:
                self._stats_cache = {}
                return
            if not isinstance(raw, dict):
                self._stats_cache = {}
                return
            now = time.time()
            clean: dict[str, dict[str, Any]] = {}
            for cid, entry in raw.items():
                if not isinstance(cid, str) or not cid.strip() or not isinstance(entry, dict):
                    continue
                try:
                    updated_at = float(entry.get("updatedAt") or 0.0)
                except (TypeError, ValueError):
                    updated_at = 0.0
                if updated_at <= 0.0 or (now - updated_at) > _CHANNEL_STATS_PRUNE_SECONDS:
                    continue
                f_raw = entry.get("followerCount")
                h_raw = entry.get("totalLiveHours")
                l_raw = entry.get("liveId")
                o_raw = entry.get("openTimestamp")
                f_val = None if (f_raw is None or isinstance(f_raw, bool)) else max(0, int(f_raw))
                h_val = None if (h_raw is None or isinstance(h_raw, bool)) else max(0, int(h_raw))
                l_val = 0 if (l_raw is None or isinstance(l_raw, bool)) else max(0, int(l_raw))
                o_val = 0.0 if (o_raw is None or isinstance(o_raw, bool)) else max(0.0, float(o_raw))
                if f_val is None and h_val is None:
                    continue
                clean[cid] = {
                    "followerCount": f_val,
                    "totalLiveHours": h_val,
                    "liveId": l_val,
                    "openTimestamp": o_val,
                    "updatedAt": updated_at,
                }
            self._stats_cache = clean

    def _save_stats_cache(self) -> None:
        self._atomic_write_json(self.stats_cache_path, self._stats_cache, "stats_", compact=True)
        self._stats_dirty = False

    def flush_stats_cache(self) -> None:
        """Persist pending channel stats cache updates to disk if dirty."""
        with self._lock:
            if self._stats_dirty:
                self._save_stats_cache()

    def get_channel_stats_snapshot(self, now_ts: float | None = None) -> dict[str, dict[str, Any]]:
        """Return all non-expired (<= 6h TTL) channel follower/hours entries."""
        ref_now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            out: dict[str, dict[str, Any]] = {}
            for cid, entry in self._stats_cache.items():
                if (ref_now - float(entry.get("updatedAt") or 0.0)) <= CHANNEL_STATS_TTL_SECONDS:
                    out[cid] = {
                        "followerCount": entry.get("followerCount"),
                        "totalLiveHours": entry.get("totalLiveHours"),
                        "liveId": int(entry.get("liveId") or 0),
                        "openTimestamp": float(entry.get("openTimestamp") or 0.0),
                        "updatedAt": float(entry.get("updatedAt") or 0.0),
                    }
            return out

    def get_cached_channel_stats(self, channel_id: str, now_ts: float | None = None) -> dict[str, Any] | None:
        cid = str(channel_id or "").strip()
        if not cid:
            return None
        ref_now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            entry = self._stats_cache.get(cid)
            if not entry:
                return None
            if (ref_now - float(entry.get("updatedAt") or 0.0)) > CHANNEL_STATS_TTL_SECONDS:
                return None
            return {
                "followerCount": entry.get("followerCount"),
                "totalLiveHours": entry.get("totalLiveHours"),
                "liveId": int(entry.get("liveId") or 0),
                "openTimestamp": float(entry.get("openTimestamp") or 0.0),
                "updatedAt": float(entry.get("updatedAt") or 0.0),
            }

    def upsert_channel_stats(
        self,
        updates: dict[str, dict[str, Any]],
        now_ts: float | None = None,
        *,
        persist: bool = True,
    ) -> dict[str, dict[str, Any]]:
        """Merge channel follower/total hours updates into the 6h persistent cache."""
        if not isinstance(updates, dict) or not updates:
            return {}
        ref_now = time.time() if now_ts is None else float(now_ts)
        written: dict[str, dict[str, Any]] = {}
        with self._lock:
            changed = False
            for raw_cid, raw_entry in updates.items():
                cid = str(raw_cid or "").strip()
                if not cid or not isinstance(raw_entry, dict):
                    continue
                prev = self._stats_cache.get(cid) or {}
                f_in = raw_entry.get("followerCount")
                h_in = raw_entry.get("totalLiveHours")
                l_in = raw_entry.get("liveId")
                o_in = raw_entry.get("openTimestamp")
                f_val = (
                    max(0, int(f_in))
                    if isinstance(f_in, (int, float)) and not isinstance(f_in, bool)
                    else prev.get("followerCount")
                )
                h_val = (
                    max(0, int(h_in))
                    if isinstance(h_in, (int, float)) and not isinstance(h_in, bool)
                    else prev.get("totalLiveHours")
                )
                l_val = (
                    max(0, int(l_in))
                    if isinstance(l_in, (int, float)) and not isinstance(l_in, bool)
                    else int(prev.get("liveId") or 0)
                )
                o_val = (
                    max(0.0, float(o_in))
                    if isinstance(o_in, (int, float)) and not isinstance(o_in, bool)
                    else float(prev.get("openTimestamp") or 0.0)
                )
                if f_val is None and h_val is None:
                    continue
                new_entry = {
                    "followerCount": f_val,
                    "totalLiveHours": h_val,
                    "liveId": l_val,
                    "openTimestamp": o_val,
                    "updatedAt": ref_now,
                }
                self._stats_cache[cid] = new_entry
                written[cid] = dict(new_entry)
                changed = True

            if changed:
                self._stats_dirty = True
                if len(self._stats_cache) > _CHANNEL_STATS_MAX_ENTRIES:
                    sorted_items = sorted(
                        (
                            (k, v)
                            for k, v in self._stats_cache.items()
                            if (ref_now - float(v.get("updatedAt") or 0.0)) <= _CHANNEL_STATS_PRUNE_SECONDS
                        ),
                        key=lambda kv: float(kv[1].get("updatedAt") or 0.0),
                        reverse=True,
                    )[:_CHANNEL_STATS_MAX_ENTRIES]
                    self._stats_cache = dict(sorted_items)
                if persist:
                    self._save_stats_cache()
        return written

    def adjust_cached_follower_count(
        self,
        channel_id: str,
        delta: int,
        now_ts: float | None = None,
    ) -> dict[str, Any] | None:
        """Adjust cached followerCount by delta (+1/-1) when user follows or unfollows."""
        cid = str(channel_id or "").strip()
        if not cid or delta == 0:
            return None
        with self._lock:
            entry = self._stats_cache.get(cid)
            if not entry:
                return None
            cur = entry.get("followerCount")
            if not isinstance(cur, (int, float)) or isinstance(cur, bool):
                return None
            next_val = max(0, int(cur) + int(delta))
            updated = {
                "followerCount": next_val,
                "totalLiveHours": entry.get("totalLiveHours"),
                "liveId": int(entry.get("liveId") or 0),
                "openTimestamp": float(entry.get("openTimestamp") or 0.0),
                "updatedAt": float(now_ts) if now_ts is not None else float(entry.get("updatedAt") or time.time()),
            }
            self._stats_cache[cid] = updated
            self._save_stats_cache()
            return dict(updated)

    def get_filters(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["filters"])

    def set_filters(self, filters: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            normalized = _normalize_filters(filters)
            if normalized != self._data["filters"]:
                self._data["filters"] = normalized
                self.save()
            return copy.deepcopy(normalized)

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["settings"])

    def set_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            merged = dict(self._data["settings"])
            if isinstance(settings, dict):
                merged.update(settings)
            normalized = _normalize_settings(merged)
            if normalized != self._data["settings"]:
                self._data["settings"] = normalized
                self.save()
            return copy.deepcopy(normalized)

    def get_live_session(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["live_session"])

    def set_live_session(self, session: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            normalized = _normalize_live_session(session)
            if normalized != self._data["live_session"]:
                self._data["live_session"] = normalized
                self.save()
            return copy.deepcopy(normalized)

    def get_live_notifications(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["live_notifications"])

    def set_live_notifications(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            normalized = _normalize_live_notifications(data)
            if normalized != self._data["live_notifications"]:
                self._data["live_notifications"] = normalized
                self.save()
            return copy.deepcopy(normalized)

    def mark_live_notifications_read(self) -> dict[str, Any]:
        with self._lock:
            cur = copy.deepcopy(self._data["live_notifications"])
            if cur.get("unread"):
                cur["unread"] = False
                self._data["live_notifications"] = cur
                self.save()
            return copy.deepcopy(cur)

    def get_blocked_channels(self) -> dict[str, dict[str, str]]:
        with self._lock:
            return copy.deepcopy(self._data["blocked_channels"])

    def add_blocked_channel(self, channel_info: dict[str, Any]) -> dict[str, dict[str, str]]:
        with self._lock:
            cid = str(channel_info.get("channelId") or "").strip()
            if not cid:
                return self.get_blocked_channels()
            self._data["blocked_channels"][cid] = {
                "channelId": cid,
                "channelName": str(channel_info.get("channelName") or cid),
                "channelImageUrl": str(channel_info.get("channelImageUrl") or ""),
                "blockedAt": str(channel_info.get("blockedAt") or ""),
            }
            self.save()
            return self.get_blocked_channels()

    def remove_blocked_channel(self, channel_id: str) -> dict[str, dict[str, str]]:
        with self._lock:
            cid = str(channel_id or "").strip()
            if cid in self._data["blocked_channels"]:
                del self._data["blocked_channels"][cid]
                self.save()
            return self.get_blocked_channels()

    def clear_blocked_channels(self) -> dict[str, dict[str, str]]:
        with self._lock:
            if self._data["blocked_channels"]:
                self._data["blocked_channels"] = {}
                self.save()
            return {}

    def save_auth_cookies(self, nid_aut: str, nid_ses: str) -> None:
        with self._lock:
            nid_aut = (nid_aut or "").strip()
            nid_ses = (nid_ses or "").strip()
            if not nid_aut or not nid_ses:
                self.clear_auth_cookies()
                return
            payload = json.dumps({"NID_AUT": nid_aut, "NID_SES": nid_ses}, ensure_ascii=False).encode("utf-8")
            encrypted = _dpapi_protect(payload)
            self._data["auth_encrypted"] = base64.b64encode(encrypted).decode("ascii")
            self.save()

    def load_auth_cookies(self) -> dict[str, str]:
        with self._lock:
            enc_b64 = self._data.get("auth_encrypted") or ""
            if not enc_b64:
                return {}
            try:
                enc_bytes = base64.b64decode(enc_b64.encode("ascii"))
                raw_bytes = _dpapi_unprotect(enc_bytes)
                parsed = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(parsed, dict):
                    nid_aut = str(parsed.get("NID_AUT") or "").strip()
                    nid_ses = str(parsed.get("NID_SES") or "").strip()
                    if nid_aut and nid_ses:
                        return {"NID_AUT": nid_aut, "NID_SES": nid_ses}
            except Exception:
                return {}
            return {}

    def clear_auth_cookies(self) -> None:
        with self._lock:
            if self._data.get("auth_encrypted"):
                self._data["auth_encrypted"] = ""
                self.save()
