"""Main entry point and JS-Python bridge for ChzzkExplorer."""

from __future__ import annotations

import argparse
import atexit
from datetime import datetime
import json
from pathlib import Path
import random
import re
import socket
import subprocess
import sys
import threading
import time
from typing import Any
import webbrowser
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    import winreg

import requests
import webview

# Ensure project root is importable when executed as `python app/main.py`
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chzzk_api import KST, ChzzkApiClient, _parse_open_timestamp, choose_fetch_strategy
from app.filter_engine import TAG_SET_METADATA, apply_filters_and_sort
from app.live_pane_manager import LivePaneManager
from app.login_manager import LoginManager
from app.storage import (
    CHANNEL_STATS_TTL_SECONDS,
    AppStorage,
    _normalize_filters,
    _normalize_settings,
    get_webview_storage_dir,
)


APP_VERSION = "v1.12"
GITHUB_REPO = "TejavaMint/chzzk-explorer"
GITHUB_RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"
CHANNEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_FIREFOX_FAMILY_EXES = {"firefox.exe", "zen.exe", "waterfox.exe", "floorp.exe", "librewolf.exe"}


def parse_version_tuple(tag: str) -> tuple[int, ...]:
    """Parse a release tag such as v1.00 or v1.2.3 into comparable integers."""
    cleaned = str(tag or "").strip().lstrip("vV")
    nums = [int(part) for part in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest_tag: str, current_tag: str = APP_VERSION) -> bool:
    """Return True if latest_tag represents a strictly newer version than current_tag."""
    latest = parse_version_tuple(latest_tag)
    current = parse_version_tuple(current_tag)
    max_len = max(len(latest), len(current))
    latest_padded = latest + (0,) * (max_len - len(latest))
    current_padded = current + (0,) * (max_len - len(current))
    return latest_padded > current_padded


def _extract_exe_from_command(command: str) -> str | None:
    """Extract executable path from a Windows shell open command string."""
    cmd = str(command or "").strip()
    if not cmd:
        return None
    if cmd.startswith('"'):
        end_idx = cmd.find('"', 1)
        if end_idx > 1:
            return cmd[1:end_idx]
        return None
    lower_cmd = cmd.lower()
    exe_idx = lower_cmd.find(".exe")
    if exe_idx != -1:
        return cmd[: exe_idx + 4].strip()
    return cmd.split()[0]


def build_new_window_command(exe_path: str, url: str) -> list[str]:
    """Build browser command arguments that force opening url in a new window."""
    exe_name = Path(exe_path).name.lower()
    flag = "-new-window" if exe_name in _FIREFOX_FAMILY_EXES else "--new-window"
    return [exe_path, flag, url]


def _query_assoc_executable(scheme: str) -> str | None:
    """Query the Windows Shell API (AssocQueryStringW) for the default executable of a URL scheme."""
    if sys.platform != "win32":
        return None
    try:
        shlwapi = ctypes.windll.shlwapi
        assoc_fn = shlwapi.AssocQueryStringW
        assoc_fn.argtypes = [
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        assoc_fn.restype = ctypes.c_long
        # ASSOCSTR_EXECUTABLE = 2
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        hr = assoc_fn(0, 2, scheme, "open", buf, ctypes.byref(size))
        if hr == 0:
            candidate = buf.value.strip().strip('"')
            if candidate and Path(candidate).is_file():
                return candidate
    except Exception:
        return None
    return None


def _resolve_windows_default_browser_exe() -> str | None:
    """Resolve the current Windows default HTTPS/HTTP browser executable path."""
    if sys.platform != "win32":
        return None

    # Prefer official Windows Shell API (handles Windows 11 24H2 UserChoiceLatest cleanly).
    for scheme in ("https", "http"):
        exe = _query_assoc_executable(scheme)
        if exe:
            return exe

    # Registry fallback checking UserChoiceLatest\ProgId before legacy UserChoice.
    prog_id = ""
    for assoc_subkey in (
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoiceLatest\ProgId",
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoiceLatest\ProgId",
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice",
    ):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, assoc_subkey) as key:
                val, _ = winreg.QueryValueEx(key, "ProgId")
                if val:
                    prog_id = str(val)
                    break
        except OSError:
            continue

    cmd_candidates: list[str] = []
    if prog_id:
        cmd_candidates.append(rf"{prog_id}\shell\open\command")
    cmd_candidates.extend([r"https\shell\open\command", r"http\shell\open\command"])

    for subkey in cmd_candidates:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, subkey) as key:
                raw_cmd, _ = winreg.QueryValueEx(key, "")
                exe_path = _extract_exe_from_command(str(raw_cmd or ""))
                if exe_path and Path(exe_path).is_file():
                    return exe_path
        except OSError:
            continue
    return None


CACHE_SOFT_TTL_SECONDS = 180.0


def _empty_cache_entry() -> dict[str, Any]:
    return {
        "streams": [],
        "covered_min": None,
        "covered_max": None,
        "covered_max_uptime": None,
        "fetched": False,
        "fetched_at": 0.0,
        "last_updated": "",
    }


def _parse_optional_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return None


def cache_covers(
    entry: dict[str, Any],
    req_min: int | None,
    req_max: int | None,
    req_max_uptime: int | None = None,
    *,
    now_ts: float | None = None,
    max_age_seconds: float | None = None,
) -> bool:
    """Return True if a cached stream slice completely covers [req_min, req_max] and req_max_uptime."""
    if not entry.get("fetched"):
        return False

    if max_age_seconds is not None:
        fetched_at = float(entry.get("fetched_at") or 0.0)
        ref_now = time.time() if now_ts is None else float(now_ts)
        if fetched_at <= 0.0 or (ref_now - fetched_at) > max_age_seconds:
            return False

    c_min = entry.get("covered_min")
    if c_min is None or c_min == 0:
        min_ok = True
    else:
        min_ok = req_min is not None and req_min >= c_min

    c_max = entry.get("covered_max")
    if c_max is None:
        max_ok = True
    else:
        max_ok = req_max is not None and req_max <= c_max

    c_max_uptime = entry.get("covered_max_uptime")
    if c_max_uptime is None:
        uptime_ok = True
    else:
        uptime_ok = req_max_uptime is not None and req_max_uptime <= c_max_uptime

    return min_ok and max_ok and uptime_ok


def merge_popular_cache_entries(
    old_entry: dict[str, Any] | None,
    new_streams: list[dict[str, Any]],
    new_min: int | None,
    new_max: int | None,
    now_ts: float,
    now_str: str,
    ttl_seconds: float = CACHE_SOFT_TTL_SECONDS,
) -> dict[str, Any]:
    """Merge an adjacent/overlapping fresh POPULAR fetch slice into the existing cache entry."""
    fresh_entry = {
        "streams": list(new_streams),
        "covered_min": new_min,
        "covered_max": new_max,
        "covered_max_uptime": None,
        "fetched": True,
        "fetched_at": now_ts,
        "last_updated": now_str,
    }
    if not old_entry or not old_entry.get("fetched"):
        return fresh_entry
    if old_entry.get("covered_max_uptime") is not None:
        return fresh_entry
    old_fetched_at = float(old_entry.get("fetched_at") or 0.0)
    if old_fetched_at <= 0.0 or (now_ts - old_fetched_at) > ttl_seconds:
        return fresh_entry

    old_lo = 0 if old_entry.get("covered_min") is None else max(0, int(old_entry["covered_min"]))
    old_hi = None if old_entry.get("covered_max") is None else max(0, int(old_entry["covered_max"]))
    new_lo = 0 if new_min is None else max(0, int(new_min))
    new_hi = None if new_max is None else max(0, int(new_max))

    overlaps_or_touches = (old_hi is None or new_lo <= old_hi + 1) and (new_hi is None or old_lo <= new_hi + 1)
    if not overlaps_or_touches:
        return fresh_entry

    merged: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    seen_channels: set[str] = set()
    for item in list(new_streams):
        lid = int(item.get("liveId") or 0)
        cid = str(item.get("channelId") or "")
        if lid and lid in seen_ids:
            continue
        if cid and cid in seen_channels:
            continue
        if lid:
            seen_ids.add(lid)
        if cid:
            seen_channels.add(cid)
        merged.append(item)

    # Drop stale old entries that fell inside the freshly fetched viewer band [new_lo, new_hi]
    for item in list(old_entry.get("streams") or []):
        lid = int(item.get("liveId") or 0)
        cid = str(item.get("channelId") or "")
        if lid and lid in seen_ids:
            continue
        if cid and cid in seen_channels:
            continue
        old_count = int(item.get("concurrentUserCount") or 0)
        if old_count >= new_lo and (new_hi is None or old_count <= new_hi):
            continue
        if lid:
            seen_ids.add(lid)
        if cid:
            seen_channels.add(cid)
        merged.append(item)

    merged.sort(
        key=lambda s: (
            -int(s.get("concurrentUserCount") or 0),
            -int(s.get("liveId") or 0),
        )
    )
    merged_lo = min(old_lo, new_lo)
    merged_min: int | None = None if merged_lo == 0 and (old_entry.get("covered_min") is None or new_min is None) else merged_lo
    merged_max: int | None = None if (old_hi is None or new_hi is None) else max(old_hi, new_hi)
    return {
        "streams": merged,
        "covered_min": merged_min,
        "covered_max": merged_max,
        "covered_max_uptime": None,
        "fetched": True,
        "fetched_at": now_ts,
        "last_updated": now_str,
    }


def _category_cache_key(cat_type: str, cat_id: str) -> str:
    ct = str(cat_type or "").strip()
    cid = str(cat_id or "").strip()
    if cid:
        return f"cat:{ct.upper()}:{cid.lower()}"
    return "all"


def get_resource_path(relative_path: str) -> Path:
    """Resolve resource path both in source mode and PyInstaller --onefile mode."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative_path


def _find_free_local_port() -> int:
    """Return an available ephemeral localhost port so multiple instances do not collide on pywebview's default port 42001."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Api:
    """Public JS-Python bridge exposed via pywebview js_api."""

    def __init__(
        self,
        storage: AppStorage | None = None,
        api_client: ChzzkApiClient | None = None,
        smoke_mode: bool = False,
    ) -> None:
        self._storage = storage or AppStorage()
        self._client = api_client or ChzzkApiClient()
        self._smoke_mode = smoke_mode
        self._login_manager = LoginManager(self._client, self._storage)
        self._window: webview.Window | None = None
        self._live_panes = LivePaneManager(
            on_open_external_url=lambda u: self._open_external_url(u),
            on_follow_status=self._on_live_slot_follow_detected,
            on_followed_list=self._on_live_followed_list_detected,
            on_latency_stats=self._on_live_slot_latency_stats,
            on_slot_navigated=self._on_live_slot_navigated,
            on_audio_pan_changed=self._on_live_audio_pan_changed,
            latency_config=self._storage.get_settings(),
            theme=self._storage.get_settings().get("theme", "dark"),
            slot_count=int(self._storage.get_settings().get("live_slot_count") or 2),
            hide_chat_ranking=bool(self._storage.get_settings().get("hide_chat_ranking", False)),
            audio_stereo_split=bool(self._storage.get_settings().get("live_audio_stereo_split", False)),
            live_1080p_mode=str(self._storage.get_settings().get("live_1080p_mode") or "auto"),
        )

        self._cache_lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {
            "all": _empty_cache_entry(),
        }
        self._partial_streams: dict[str, list[dict[str, Any]]] = {}
        self._followed_lock = threading.Lock()
        self._followed_channel_ids: set[str] = set()
        self._followed_notifications: dict[str, bool] = {}
        self._followed_loaded: bool = False
        self._followed_fetched_at: float = 0.0
        self._stats_enrich_lock = threading.Lock()
        self._stats_enrich_cancel: threading.Event | None = None
        self._stats_enrich_job_id = 0
        self._stats_enrich_targets: set[str] = set()
        self._stats_failed_until: dict[str, float] = {}
        self._stats_enrich_state: dict[str, Any] = {
            "running": False,
            "done": 0,
            "total": 0,
            "mode": "",
        }
        self._notif_lock = threading.Lock()
        self._live_notifications: dict[str, Any] = {"items": [], "unread": False}
        self._notif_read_keys: set[str] = set()
        self._notif_open_meta_cache: dict[str, dict[str, Any]] = {}
        self._notif_stop_event = threading.Event()
        self._server_clock_lock = threading.Lock()
        self._server_clock_offset_ms: float | None = None
        self._server_clock_fetched_at: float = 0.0
        self._categories_lock = threading.Lock()
        self._categories_cache: list[dict[str, Any]] = []
        self._categories_fetched_at: float = 0.0
        self._categories_updated_str: str = ""
        self._fetch_lock = threading.Lock()
        self._cancel_event: threading.Event | None = None
        self._fetch_job_id = 0
        self._fetch_state: dict[str, Any] = {
            "fetching": False,
            "mode": "all",
            "categoryType": "",
            "categoryId": "",
            "categoryLabel": "",
            "minViewers": None,
            "maxViewers": None,
            "maxUptimeMinutes": None,
            "strategy": "popular",
            "pages": 0,
            "count": 0,
            "error": "",
            "revision": 0,
            "partialRevision": 0,
            "lastUpdatedAt": "",
        }

        self._random_seed = random.SystemRandom().randint(1, 2_000_000_000)

        # Load saved encrypted cookies if present
        saved_cookies = self._storage.load_auth_cookies()
        if saved_cookies:
            self._client.set_cookies(saved_cookies.get("NID_AUT"), saved_cookies.get("NID_SES"))

        if not self._smoke_mode:
            t_notif = threading.Thread(target=self._notification_poll_loop, daemon=True)
            t_notif.start()

    def _sync_server_clock_offset_async(self, force: bool = False) -> None:
        now_ts = time.time()
        with self._server_clock_lock:
            if (
                not force
                and self._server_clock_offset_ms is not None
                and (now_ts - self._server_clock_fetched_at) < 600.0
            ):
                return

        def _worker() -> None:
            offset_ms = self._client.fetch_server_clock_offset_ms()
            if offset_ms is None:
                return
            with self._server_clock_lock:
                self._server_clock_offset_ms = offset_ms
                self._server_clock_fetched_at = time.time()
            try:
                cfg = dict(self._storage.get_settings())
                cfg["serverClockOffsetMs"] = offset_ms
                self._live_panes.set_latency_config(cfg)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _set_window(self, window: webview.Window) -> None:
        self._window = window
        self._live_panes.set_window(window)

    def _push_js_event(self, fn_name: str, payload: Any) -> None:
        win = self._window
        if win is None:
            return
        try:
            js = f"window.{fn_name} && window.{fn_name}({json.dumps(payload, ensure_ascii=False)})"
            win.evaluate_js(js)
        except Exception:
            pass

    def _verify_saved_user(self) -> dict[str, Any]:
        if not self._client.has_cookies():
            user = {"loggedIn": False, "nickname": "", "profileImageUrl": "", "userIdHash": ""}
            self._login_manager.set_user_state(user)
            return user
        user = self._client.get_user_status()
        if not user.get("loggedIn") and not user.get("error"):
            # Saved cookies expired or invalid
            self._storage.clear_auth_cookies()
            self._client.set_cookies(None, None)
        self._login_manager.set_user_state(user)
        return user

    def get_initial_state(self) -> dict[str, Any]:
        filters = self._storage.get_filters()
        blocked = self._storage.get_blocked_channels()
        user = self._verify_saved_user()
        if user.get("loggedIn"):
            self.refresh_followed_channels()
        with self._followed_lock:
            followed_ids = sorted(self._followed_channel_ids)
            followed_notifications = dict(self._followed_notifications)
        with self._cache_lock:
            talk_entry = self._cache.get(_category_cache_key("ETC", "talk"), _empty_cache_entry())
            cache_counts = {
                "all": len(self._cache["all"]["streams"]),
                "talk": len(talk_entry["streams"]),
            }
            last_updated = {
                "all": self._cache["all"]["last_updated"],
                "talk": talk_entry["last_updated"],
            }
        self._sync_server_clock_offset_async()
        return {
            "filters": filters,
            "settings": self._storage.get_settings(),
            "liveSession": self._storage.get_live_session(),
            "liveNotifications": self.get_live_notifications(),
            "blockedChannels": blocked,
            "followedChannelIds": followed_ids,
            "followedNotifications": followed_notifications,
            "user": user,
            "cacheCounts": cache_counts,
            "lastUpdated": last_updated,
            "randomSeed": self._random_seed,
            "smokeMode": self._smoke_mode,
            "tagSets": TAG_SET_METADATA,
            "appVersion": APP_VERSION,
        }

    def refresh_followed_channels(self) -> dict[str, Any]:
        res = self._client.fetch_followed_channel_ids()
        if res.get("loggedIn") is False:
            with self._followed_lock:
                self._followed_channel_ids = set()
                self._followed_notifications = {}
                self._followed_loaded = False
                self._followed_fetched_at = 0.0
        elif res.get("ok"):
            raw_nmap = res.get("notificationMap") if isinstance(res.get("notificationMap"), dict) else {}
            with self._followed_lock:
                self._followed_channel_ids = {
                    str(c).strip() for c in (res.get("channelIds") or []) if str(c).strip()
                }
                for cid, val in raw_nmap.items():
                    if isinstance(val, bool) and cid:
                        self._followed_notifications[str(cid)] = val
                self._followed_loaded = True
                self._followed_fetched_at = time.time()
        with self._followed_lock:
            res["channelIds"] = sorted(self._followed_channel_ids)
            res["followedNotifications"] = dict(self._followed_notifications)
        return res

    def save_sort_by(self, sort_by: str) -> dict[str, Any]:
        if sort_by not in ("popular", "viewers_asc", "latest", "oldest", "random"):
            return {"ok": False}
        filters = self._storage.get_filters()
        if filters.get("sort_by") != sort_by:
            filters["sort_by"] = sort_by
            try:
                self._storage.set_filters(filters)
            except OSError:
                pass
        return {"ok": True, "sort_by": sort_by}

    def refresh_lives(
        self,
        talk_only: bool | None = None,
        min_viewers: int | None = None,
        max_viewers: int | None = None,
        max_uptime_minutes: int | None = None,
        max_pages: int | None = None,
        category_type: str = "",
        category_id: str = "",
        category_value: str = "",
        force_replace: bool = False,
    ) -> dict[str, Any]:
        cat_type = str(category_type or "").strip()
        cat_id = str(category_id or "").strip()
        cat_val = str(category_value or "").strip()

        if not cat_id:
            if talk_only is True:
                cat_type = "ETC"
                cat_id = "talk"
                cat_val = "talk"
            elif talk_only is None:
                saved = self._storage.get_filters()
                cat_type = str(saved.get("category_type") or "").strip()
                cat_id = str(saved.get("category_id") or "").strip()
                cat_val = str(saved.get("category_value") or "").strip()
                if not cat_id and saved.get("talk_only"):
                    cat_type = "ETC"
                    cat_id = "talk"
                    cat_val = "talk"

        if cat_id and not cat_type and cat_id.lower() == "talk":
            cat_type = "ETC"
        if cat_id and not cat_val:
            cat_val = cat_id

        is_talk = bool(cat_id.lower() == "talk" and (not cat_type or cat_type.upper() == "ETC"))
        mode = "talk" if is_talk else ("category" if cat_id else "all")
        cache_key = _category_cache_key(cat_type, cat_id)
        min_v = _parse_optional_int(min_viewers)
        max_v = _parse_optional_int(max_viewers)
        max_up = _parse_optional_int(max_uptime_minutes)
        strategy = choose_fetch_strategy(min_v, max_v, max_up)

        if force_replace:
            with self._stats_enrich_lock:
                self._stats_failed_until.clear()

        with self._fetch_lock:
            if self._cancel_event is not None:
                self._cancel_event.set()
            cancel_ev = threading.Event()
            self._cancel_event = cancel_ev
            self._fetch_job_id += 1
            job_id = self._fetch_job_id
            self._fetch_state.update(
                {
                    "fetching": True,
                    "mode": mode,
                    "categoryType": cat_type,
                    "categoryId": cat_id,
                    "categoryLabel": cat_val,
                    "minViewers": min_v,
                    "maxViewers": max_v,
                    "maxUptimeMinutes": max_up,
                    "strategy": strategy,
                    "pages": 0,
                    "count": 0,
                    "error": "",
                }
            )
        with self._cache_lock:
            self._partial_streams.pop(cache_key, None)

        last_progress_push_ts = 0.0

        def _progress(pages: int, count: int) -> None:
            nonlocal last_progress_push_ts
            snapshot: dict[str, Any] | None = None
            now_mono = time.monotonic()
            with self._fetch_lock:
                if job_id != self._fetch_job_id:
                    return
                self._fetch_state["pages"] = pages
                self._fetch_state["count"] = count
                if (now_mono - last_progress_push_ts) >= 0.15:
                    last_progress_push_ts = now_mono
                    snapshot = dict(self._fetch_state)
            if snapshot is not None:
                self._push_js_event("__onFetchProgress", snapshot)

        def _partial(streams_snapshot: list[dict[str, Any]]) -> None:
            snap: dict[str, Any] | None = None
            with self._fetch_lock:
                if job_id != self._fetch_job_id:
                    return
                self._fetch_state["partialRevision"] = int(self._fetch_state.get("partialRevision") or 0) + 1
                snap = dict(self._fetch_state)
            with self._cache_lock:
                self._partial_streams[cache_key] = streams_snapshot
            if snap is not None:
                self._push_js_event("__onFetchProgress", snap)

        def _worker() -> None:
            try:
                if self._client.has_cookies():
                    with self._followed_lock:
                        should_refresh_followed = (
                            not self._followed_channel_ids
                            or (time.time() - self._followed_fetched_at) >= 20.0
                        )
                    if should_refresh_followed:
                        threading.Thread(target=self.refresh_followed_channels, daemon=True).start()
                streams = self._client.fetch_lives(
                    talk_only=is_talk,
                    category_type=cat_type,
                    category_id=cat_id,
                    min_viewers=min_v,
                    max_viewers=max_v,
                    max_uptime_minutes=max_up,
                    max_pages=max_pages,
                    progress_cb=_progress,
                    partial_cb=_partial,
                    cancel_event=cancel_ev,
                )
                if cancel_ev.is_set():
                    return
                now_ts = time.time()
                now_str = datetime.now().strftime("%H:%M:%S")
                with self._cache_lock:
                    self._partial_streams.pop(cache_key, None)
                    if cache_key != "all" and cache_key not in self._cache and len(self._cache) >= 25:
                        for old_key in list(self._cache.keys()):
                            if old_key != "all":
                                del self._cache[old_key]
                                break
                    fresh_entry = {
                        "streams": streams,
                        "covered_min": None if strategy == "latest" else min_v,
                        "covered_max": None if strategy == "latest" else max_v,
                        "covered_max_uptime": max_up if strategy == "latest" else None,
                        "fetched": True,
                        "fetched_at": now_ts,
                        "last_updated": now_str,
                    }
                    if cache_key == "all" and bool(force_replace):
                        for stale_key in [k for k in self._cache.keys() if k != "all"]:
                            del self._cache[stale_key]
                    if strategy == "latest" or bool(force_replace):
                        self._cache[cache_key] = fresh_entry
                    else:
                        self._cache[cache_key] = merge_popular_cache_entries(
                            self._cache.get(cache_key),
                            streams,
                            min_v,
                            max_v,
                            now_ts,
                            now_str,
                        )
                final_snap: dict[str, Any] | None = None
                with self._fetch_lock:
                    if job_id == self._fetch_job_id:
                        self._fetch_state.update(
                            {
                                "fetching": False,
                                "count": len(streams),
                                "error": "",
                                "revision": self._fetch_state["revision"] + 1,
                                "lastUpdatedAt": now_str,
                            }
                        )
                        final_snap = dict(self._fetch_state)
                if final_snap is not None:
                    self._push_js_event("__onFetchProgress", final_snap)
            except Exception as exc:
                if cancel_ev.is_set():
                    return
                err_snap: dict[str, Any] | None = None
                with self._fetch_lock:
                    if job_id == self._fetch_job_id:
                        self._fetch_state.update(
                            {
                                "fetching": False,
                                "error": f"방송 목록을 불러오지 못했습니다: {exc}",
                            }
                        )
                        err_snap = dict(self._fetch_state)
                if err_snap is not None:
                    self._push_js_event("__onFetchProgress", err_snap)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        return self.get_fetch_progress()

    def get_fetch_progress(self) -> dict[str, Any]:
        with self._fetch_lock:
            return dict(self._fetch_state)

    def reroll_random_seed(self) -> int:
        self._random_seed = random.SystemRandom().randint(1, 2_000_000_000)
        return self._random_seed

    def query_lives(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = params or {}
        if params.get("reroll"):
            self._random_seed = random.SystemRandom().randint(1, 2_000_000_000)

        raw_filters = {
            "min_viewers": params.get("min_viewers"),
            "max_viewers": params.get("max_viewers"),
            "min_followers": params.get("min_followers"),
            "max_followers": params.get("max_followers"),
            "min_total_live_hours": params.get("min_total_live_hours"),
            "max_total_live_hours": params.get("max_total_live_hours"),
            "include_tags": params.get("include_tags", []),
            "exclude_tags": params.get("exclude_tags", []),
            "include_tag_sets": params.get("include_tag_sets", []),
            "exclude_tag_sets": params.get("exclude_tag_sets", []),
            "include_mode": params.get("include_mode", "or"),
            "talk_only": bool(params.get("talk_only", False)),
            "category_type": params.get("category_type", ""),
            "category_id": params.get("category_id", ""),
            "category_value": params.get("category_value", ""),
            "sort_by": params.get("sort_by", "popular"),
            "follow_filter": params.get("follow_filter", "all"),
            "first_broadcast_min_days": params.get("first_broadcast_min_days"),
            "first_broadcast_max_days": params.get("first_broadcast_max_days"),
            "uptime_preset": params.get("uptime_preset", ""),
            "uptime_min_minutes": params.get("uptime_min_minutes"),
            "uptime_max_minutes": params.get("uptime_max_minutes"),
            "auto_refresh_enabled": bool(params.get("auto_refresh_enabled", False)),
            "auto_refresh_seconds": params.get("auto_refresh_seconds", 60),
            "auto_refresh_skip_random": bool(params.get("auto_refresh_skip_random", True)),
            "auto_refresh_pause_on_scroll": bool(params.get("auto_refresh_pause_on_scroll", True)),
        }
        try:
            saved_filters = self._storage.set_filters(raw_filters)
        except OSError:
            saved_filters = _normalize_filters(raw_filters)

        talk_only = saved_filters["talk_only"]
        cat_type = saved_filters["category_type"]
        cat_id = saved_filters["category_id"]
        cache_key = _category_cache_key(cat_type, cat_id)
        req_min = saved_filters["min_viewers"]
        req_max = saved_filters["max_viewers"]
        invalid_range = (
            req_min is not None
            and req_max is not None
            and req_min > req_max
        )
        f_min = saved_filters["min_followers"]
        f_max = saved_filters["max_followers"]
        invalid_follower_range = f_min is not None and f_max is not None and f_min > f_max
        h_min = saved_filters["min_total_live_hours"]
        h_max = saved_filters["max_total_live_hours"]
        invalid_total_hours_range = h_min is not None and h_max is not None and h_min > h_max
        u_min = saved_filters["uptime_min_minutes"]
        u_max = saved_filters["uptime_max_minutes"]
        invalid_uptime_range = u_min is not None and u_max is not None and u_min > u_max

        ttl_limit = None if self._smoke_mode else CACHE_SOFT_TTL_SECONDS
        now_ts = time.time()
        is_partial = False
        stale_cache = False
        with self._fetch_lock:
            currently_fetching = bool(self._fetch_state.get("fetching"))

        with self._cache_lock:
            all_entry = self._cache["all"]
            cat_entry = self._cache.get(cache_key)
            partial_list = self._partial_streams.get(cache_key) if currently_fetching else None
            if invalid_range or invalid_uptime_range or invalid_follower_range or invalid_total_hours_range:
                source = []
                last_updated = ""
                needs_fetch = False
            elif cat_id:
                if cat_entry and cache_covers(cat_entry, req_min, req_max, u_max, now_ts=now_ts, max_age_seconds=ttl_limit):
                    source = list(cat_entry["streams"])
                    last_updated = cat_entry["last_updated"]
                    needs_fetch = False
                elif cache_covers(all_entry, req_min, req_max, u_max, now_ts=now_ts, max_age_seconds=ttl_limit):
                    source = list(all_entry["streams"])
                    last_updated = all_entry["last_updated"]
                    needs_fetch = False
                elif cat_entry and cache_covers(cat_entry, req_min, req_max, u_max):
                    source = list(cat_entry["streams"])
                    last_updated = cat_entry["last_updated"]
                    needs_fetch = True
                    stale_cache = True
                elif cache_covers(all_entry, req_min, req_max, u_max):
                    source = list(all_entry["streams"])
                    last_updated = all_entry["last_updated"]
                    needs_fetch = True
                    stale_cache = True
                elif partial_list:
                    source = list(partial_list)
                    last_updated = ""
                    needs_fetch = False
                    is_partial = True
                else:
                    source = []
                    last_updated = ""
                    needs_fetch = True
            else:
                if cache_covers(all_entry, req_min, req_max, u_max, now_ts=now_ts, max_age_seconds=ttl_limit):
                    source = list(all_entry["streams"])
                    last_updated = all_entry["last_updated"]
                    needs_fetch = False
                elif cache_covers(all_entry, req_min, req_max, u_max):
                    source = list(all_entry["streams"])
                    last_updated = all_entry["last_updated"]
                    needs_fetch = True
                    stale_cache = True
                elif partial_list:
                    source = list(partial_list)
                    last_updated = ""
                    needs_fetch = False
                    is_partial = True
                else:
                    source = []
                    last_updated = ""
                    needs_fetch = True

        blocked = self._storage.get_blocked_channels()
        block_enabled = (
            bool(params["block_filter_enabled"])
            if "block_filter_enabled" in params
            else bool(self._storage.get_settings().get("block_filter_enabled", True))
        )
        blocked_ids = set(blocked.keys()) if block_enabled else set()
        logged_in = self._client.has_cookies()
        active_follow_filter = saved_filters["follow_filter"] if logged_in else "all"
        with self._followed_lock:
            followed_snapshot = set(self._followed_channel_ids) if logged_in else None

        fb_min = saved_filters["first_broadcast_min_days"]
        fb_max = saved_filters["first_broadcast_max_days"]
        invalid_date_range = bool(fb_min is not None and fb_max is not None and fb_min > fb_max)
        search_q = str(params.get("search_query") or "")

        stats_snapshot = self._storage.get_channel_stats_snapshot(now_ts=now_ts)
        enriched_source = self._attach_channel_stats_to_items(source, stats_snapshot, now_ts=now_ts)

        has_stats_filter = (
            f_min is not None
            or f_max is not None
            or h_min is not None
            or h_max is not None
        )
        missing_stats_cids: list[str] = []
        if has_stats_filter and enriched_source and not invalid_date_range:
            stage1 = apply_filters_and_sort(
                enriched_source,
                talk_only=talk_only,
                category_type=cat_type,
                category_id=cat_id,
                min_viewers=saved_filters["min_viewers"],
                max_viewers=saved_filters["max_viewers"],
                first_broadcast_min_days=fb_min,
                first_broadcast_max_days=fb_max,
                uptime_min_minutes=u_min,
                uptime_max_minutes=u_max,
                include_tags=saved_filters["include_tags"],
                exclude_tags=saved_filters["exclude_tags"],
                include_tag_sets=saved_filters["include_tag_sets"],
                exclude_tag_sets=saved_filters["exclude_tag_sets"],
                include_mode=saved_filters["include_mode"],
                blocked_channel_ids=blocked_ids,
                follow_filter=active_follow_filter,
                followed_channel_ids=followed_snapshot,
                search_query=search_q,
                sort_by="popular",
            )
            seen_missing: set[str] = set()
            for item in stage1:
                cid = str(item.get("channelId") or "").strip()
                if not cid or cid in seen_missing:
                    continue
                if self._is_stats_failed_cooled_down(cid, now_ts):
                    continue
                if self._stats_entry_needs_refresh(stats_snapshot.get(cid), item.get("liveId"), now_ts=now_ts):
                    seen_missing.add(cid)
                    missing_stats_cids.append(cid)
            if missing_stats_cids and not is_partial:
                self._start_stats_enrichment(missing_stats_cids, mode="filter")

        results = apply_filters_and_sort(
            enriched_source,
            talk_only=talk_only,
            category_type=cat_type,
            category_id=cat_id,
            min_viewers=saved_filters["min_viewers"],
            max_viewers=saved_filters["max_viewers"],
            min_followers=f_min,
            max_followers=f_max,
            min_total_live_hours=h_min,
            max_total_live_hours=h_max,
            first_broadcast_min_days=fb_min,
            first_broadcast_max_days=fb_max,
            uptime_min_minutes=u_min,
            uptime_max_minutes=u_max,
            include_tags=saved_filters["include_tags"],
            exclude_tags=saved_filters["exclude_tags"],
            include_tag_sets=saved_filters["include_tag_sets"],
            exclude_tag_sets=saved_filters["exclude_tag_sets"],
            include_mode=saved_filters["include_mode"],
            blocked_channel_ids=blocked_ids,
            follow_filter=active_follow_filter,
            followed_channel_ids=followed_snapshot,
            search_query=search_q,
            sort_by=saved_filters["sort_by"],
            random_seed=self._random_seed,
        )

        with self._stats_enrich_lock:
            enrich_info = dict(self._stats_enrich_state)
        enrich_info["missingCount"] = len(missing_stats_cids)

        ret_payload: dict[str, Any] = {
            "items": results,
            "totalFiltered": len(results),
            "totalCached": len(source),
            "needsFetch": needs_fetch,
            "isPartial": is_partial,
            "staleCache": stale_cache,
            "invalidRange": invalid_range,
            "invalidFollowerRange": invalid_follower_range,
            "invalidTotalHoursRange": invalid_total_hours_range,
            "invalidDateRange": invalid_date_range,
            "invalidUptimeRange": invalid_uptime_range,
            "lastUpdatedAt": last_updated,
            "filters": saved_filters,
            "randomSeed": self._random_seed,
            "statsEnrichment": enrich_info,
        }
        if logged_in:
            ret_payload["followedChannelIds"] = sorted(followed_snapshot or set())
            with self._followed_lock:
                ret_payload["followedNotifications"] = dict(self._followed_notifications)
        return ret_payload

    @staticmethod
    def _stats_entry_needs_refresh(
        entry: dict[str, Any] | None,
        stream_live_id: Any = 0,
        now_ts: float | None = None,
        ttl_seconds: float = CHANNEL_STATS_TTL_SECONDS,
    ) -> bool:
        if not isinstance(entry, dict):
            return True
        if entry.get("followerCount") is None and entry.get("totalLiveHours") is None:
            return True
        ref_now = time.time() if now_ts is None else float(now_ts)
        updated_at = float(entry.get("updatedAt") or 0.0)
        if (ref_now - updated_at) > ttl_seconds:
            return True
        try:
            s_lid = int(stream_live_id or 0)
        except (TypeError, ValueError):
            s_lid = 0
        try:
            c_lid = int(entry.get("liveId") or 0)
        except (TypeError, ValueError):
            c_lid = 0
        if s_lid > 0 and c_lid != s_lid:
            return True
        return False

    def _is_stats_failed_cooled_down(self, cid: str, now_ts: float) -> bool:
        with self._stats_enrich_lock:
            return float(self._stats_failed_until.get(cid, 0.0)) > now_ts

    def _find_stream_stats_meta(self, channel_ids: list[str] | set[str]) -> dict[str, dict[str, Any]]:
        wanted = {str(c or "").strip() for c in channel_ids if c}
        meta: dict[str, dict[str, Any]] = {}
        if not wanted:
            return meta
        with self._cache_lock:
            sources = [entry.get("streams") or [] for entry in self._cache.values()]
            sources.extend(self._partial_streams.values())
            for slist in sources:
                for item in slist:
                    cid = str(item.get("channelId") or "").strip()
                    if cid not in wanted or cid in meta:
                        continue
                    try:
                        lid = int(item.get("liveId") or 0)
                    except (TypeError, ValueError):
                        lid = 0
                    raw_ots = item.get("openTimestamp")
                    if isinstance(raw_ots, (int, float)) and not isinstance(raw_ots, bool) and raw_ots > 0:
                        open_ts = float(raw_ots)
                    else:
                        open_ts = float(_parse_open_timestamp(str(item.get("openDate") or "")) or 0.0)
                    meta[cid] = {"liveId": max(0, lid), "openTimestamp": open_ts}
                    if len(meta) >= len(wanted):
                        return meta
        return meta

    @classmethod
    def _attach_channel_stats_to_items(
        cls,
        items: list[dict[str, Any]],
        stats_snapshot: dict[str, dict[str, Any]],
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        if not items or not stats_snapshot:
            return list(items)
        ref_now = time.time() if now_ts is None else float(now_ts)
        out: list[dict[str, Any]] = []
        for item in items:
            cid = str(item.get("channelId") or "")
            cached = stats_snapshot.get(cid)
            if cached:
                copied = dict(item)
                upd_at = float(cached.get("updatedAt") or 0.0)
                c_lid = int(cached.get("liveId") or 0)
                copied["statsUpdatedAt"] = upd_at
                copied["statsLiveId"] = c_lid
                if copied.get("followerCount") is None and cached.get("followerCount") is not None:
                    copied["followerCount"] = cached["followerCount"]
                if copied.get("totalLiveHours") is None and cached.get("totalLiveHours") is not None:
                    copied["totalLiveHours"] = max(0, int(cached["totalLiveHours"]))
                out.append(copied)
            else:
                out.append(item)
        return out

    def _apply_stats_updates_to_memory(self, updates: dict[str, dict[str, Any]]) -> None:
        if not updates:
            return
        with self._cache_lock:
            for entry in self._cache.values():
                for item in entry.get("streams") or []:
                    cid = str(item.get("channelId") or "")
                    st = updates.get(cid)
                    if st:
                        if st.get("followerCount") is not None:
                            item["followerCount"] = st["followerCount"]
                        if st.get("totalLiveHours") is not None:
                            item["totalLiveHours"] = st["totalLiveHours"]
                        if st.get("statsUpdatedAt") is not None:
                            item["statsUpdatedAt"] = st["statsUpdatedAt"]
                        if st.get("statsLiveId") is not None:
                            item["statsLiveId"] = st["statsLiveId"]
            for plist in self._partial_streams.values():
                for item in plist:
                    cid = str(item.get("channelId") or "")
                    st = updates.get(cid)
                    if st:
                        if st.get("followerCount") is not None:
                            item["followerCount"] = st["followerCount"]
                        if st.get("totalLiveHours") is not None:
                            item["totalLiveHours"] = st["totalLiveHours"]
                        if st.get("statsUpdatedAt") is not None:
                            item["statsUpdatedAt"] = st["statsUpdatedAt"]
                        if st.get("statsLiveId") is not None:
                            item["statsLiveId"] = st["statsLiveId"]

    def _adjust_channel_follower_delta(self, channel_id: str, delta: int) -> dict[str, Any] | None:
        cid = str(channel_id or "").strip()
        if not cid or delta == 0:
            return None
        updated = self._storage.adjust_cached_follower_count(cid, delta)
        if updated is None:
            # If disk cache has no entry yet but live cache does, seed and adjust from memory.
            found_count: int | None = None
            found_hours: int | None = None
            with self._cache_lock:
                for entry in self._cache.values():
                    for item in entry.get("streams") or []:
                        if str(item.get("channelId") or "") == cid:
                            fc = item.get("followerCount")
                            if isinstance(fc, (int, float)) and not isinstance(fc, bool):
                                found_count = max(0, int(fc) + int(delta))
                                found_hours = item.get("totalLiveHours")
                                break
                    if found_count is not None:
                        break
            if found_count is not None:
                s_meta = (self._find_stream_stats_meta([cid]).get(cid) or {})
                written = self._storage.upsert_channel_stats(
                    {
                        cid: {
                            "followerCount": found_count,
                            "totalLiveHours": found_hours,
                            "liveId": int(s_meta.get("liveId") or 0),
                            "openTimestamp": float(s_meta.get("openTimestamp") or 0.0),
                        }
                    }
                )
                updated = written.get(cid) or {
                    "followerCount": found_count,
                    "totalLiveHours": found_hours,
                    "liveId": int(s_meta.get("liveId") or 0),
                    "updatedAt": time.time(),
                }
        if updated is not None:
            upd_at = float(updated.get("updatedAt") or 0.0)
            c_lid = int(updated.get("liveId") or 0)
            payload = {
                cid: {
                    "followerCount": updated.get("followerCount"),
                    "totalLiveHours": updated.get("totalLiveHours"),
                    "statsUpdatedAt": upd_at,
                    "statsLiveId": c_lid,
                }
            }
            self._apply_stats_updates_to_memory(payload)
            self._push_js_event("__onChannelStatsUpdated", payload)
            return payload[cid]
        return None

    def _start_stats_enrichment(self, channel_ids: list[str], mode: str = "visible") -> dict[str, Any]:
        raw_unique_cids = list(
            dict.fromkeys(str(c or "").strip() for c in channel_ids if CHANNEL_ID_RE.match(str(c or "").strip()))
        )
        if not raw_unique_cids:
            return {"started": False, "running": False, "done": 0, "total": 0}
        now_ts = time.time()
        with self._stats_enrich_lock:
            unique_cids = [c for c in raw_unique_cids if float(self._stats_failed_until.get(c, 0.0)) <= now_ts]
            if not unique_cids:
                return {"started": False, **dict(self._stats_enrich_state)}
            if self._stats_enrich_state.get("running"):
                active_mode = str(self._stats_enrich_state.get("mode") or "")
                if mode == "visible" and active_mode == "filter":
                    return {"started": False, **dict(self._stats_enrich_state)}
                if active_mode == mode and set(unique_cids).issubset(self._stats_enrich_targets):
                    return {"started": False, **dict(self._stats_enrich_state)}
            if self._stats_enrich_cancel is not None:
                self._stats_enrich_cancel.set()
            cancel_ev = threading.Event()
            self._stats_enrich_cancel = cancel_ev
            self._stats_enrich_job_id += 1
            job_id = self._stats_enrich_job_id
            self._stats_enrich_targets = set(unique_cids)
            self._stats_enrich_state = {
                "running": True,
                "done": 0,
                "total": len(unique_cids),
                "mode": mode,
            }
        self._push_js_event("__onStatsEnrichProgress", dict(self._stats_enrich_state))

        def _worker() -> None:
            last_disk_flush_mono = time.monotonic()

            def _on_batch(batch_map: dict[str, dict[str, Any]], done: int, total: int) -> None:
                nonlocal last_disk_flush_mono
                if cancel_ev.is_set():
                    return
                batch_now = time.time()
                stream_meta = self._find_stream_stats_meta(list(batch_map.keys()))
                persist_map: dict[str, dict[str, Any]] = {}
                ui_updates: dict[str, dict[str, Any]] = {}
                failed_cids: list[str] = []
                succeeded_cids: list[str] = []
                for raw_cid, raw_st in batch_map.items():
                    cid_s = str(raw_cid or "").strip()
                    if not cid_s or not isinstance(raw_st, dict):
                        continue
                    f_val = raw_st.get("followerCount")
                    base_h = raw_st.get("totalLiveHours")
                    if f_val is None and base_h is None:
                        failed_cids.append(cid_s)
                        continue
                    succeeded_cids.append(cid_s)
                    s_meta = stream_meta.get(cid_s) or {}
                    s_lid = int(s_meta.get("liveId") or 0)
                    s_ots = float(s_meta.get("openTimestamp") or 0.0)
                    persist_map[cid_s] = {
                        "followerCount": f_val,
                        "totalLiveHours": base_h,
                        "liveId": s_lid,
                        "openTimestamp": s_ots,
                    }
                    ui_updates[cid_s] = {
                        "followerCount": f_val,
                        "totalLiveHours": base_h,
                        "statsUpdatedAt": batch_now,
                        "statsLiveId": s_lid,
                    }
                if failed_cids or succeeded_cids:
                    with self._stats_enrich_lock:
                        for fcid in failed_cids:
                            self._stats_failed_until[fcid] = batch_now + 300.0
                        for scid in succeeded_cids:
                            self._stats_failed_until.pop(scid, None)
                if persist_map:
                    try:
                        self._storage.upsert_channel_stats(persist_map, now_ts=batch_now, persist=False)
                        now_mono = time.monotonic()
                        if (now_mono - last_disk_flush_mono) >= 5.0:
                            self._storage.flush_stats_cache()
                            last_disk_flush_mono = now_mono
                    except OSError:
                        pass
                if ui_updates:
                    self._apply_stats_updates_to_memory(ui_updates)
                    self._push_js_event("__onChannelStatsUpdated", ui_updates)
                prog_snap: dict[str, Any] | None = None
                with self._stats_enrich_lock:
                    if job_id == self._stats_enrich_job_id:
                        self._stats_enrich_state["done"] = done
                        self._stats_enrich_state["total"] = total
                        prog_snap = dict(self._stats_enrich_state)
                if prog_snap is not None:
                    self._push_js_event("__onStatsEnrichProgress", prog_snap)

            try:
                self._client.fetch_channels_stats_batch(
                    unique_cids,
                    max_workers=4,
                    cancel_event=cancel_ev,
                    batch_cb=_on_batch,
                )
            except Exception:
                pass
            finally:
                try:
                    self._storage.flush_stats_cache()
                except OSError:
                    pass
                fin_snap: dict[str, Any] | None = None
                with self._stats_enrich_lock:
                    if job_id == self._stats_enrich_job_id:
                        self._stats_enrich_state["running"] = False
                        self._stats_enrich_targets.clear()
                        fin_snap = dict(self._stats_enrich_state)
                if fin_snap is not None:
                    self._push_js_event("__onStatsEnrichProgress", fin_snap)

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True, "running": True, "done": 0, "total": len(unique_cids), "mode": mode}

    def enrich_channel_stats(self, channel_ids: list[str] | None = None) -> dict[str, Any]:
        """Return cached stats immediately and fetch missing, stale, or restarted-live channels."""
        cids = list(dict.fromkeys(str(c or "").strip() for c in (channel_ids or []) if CHANNEL_ID_RE.match(str(c or "").strip())))
        if not cids:
            return {"cached": {}, "pendingCount": 0}
        now_ts = time.time()
        snap = self._storage.get_channel_stats_snapshot(now_ts=now_ts)
        stream_meta = self._find_stream_stats_meta(cids)
        cached_hit: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        for cid in cids:
            entry = snap.get(cid)
            s_lid = int((stream_meta.get(cid) or {}).get("liveId") or 0)
            if entry and (entry.get("followerCount") is not None or entry.get("totalLiveHours") is not None):
                upd_at = float(entry.get("updatedAt") or 0.0)
                c_lid = int(entry.get("liveId") or 0)
                cached_hit[cid] = {
                    "followerCount": entry.get("followerCount"),
                    "totalLiveHours": entry.get("totalLiveHours"),
                    "statsUpdatedAt": upd_at,
                    "statsLiveId": c_lid,
                }
            if (
                not self._is_stats_failed_cooled_down(cid, now_ts)
                and self._stats_entry_needs_refresh(entry, s_lid, now_ts=now_ts)
            ):
                missing.append(cid)
        if missing:
            self._start_stats_enrichment(missing, mode="visible")
        return {"cached": cached_hit, "pendingCount": len(missing)}

    def get_live_categories(self, force_refresh: bool = False) -> dict[str, Any]:
        with self._categories_lock:
            now_ts = time.time()
            if (
                not force_refresh
                and self._categories_cache
                and (now_ts - self._categories_fetched_at) < 30.0
            ):
                return {
                    "categories": list(self._categories_cache),
                    "total": len(self._categories_cache),
                    "updatedAt": self._categories_updated_str,
                }
        cats = self._client.fetch_live_categories()
        now_str = datetime.now().strftime("%H:%M:%S")
        with self._categories_lock:
            self._categories_cache = list(cats)
            self._categories_fetched_at = time.time()
            self._categories_updated_str = now_str
        return {
            "categories": cats,
            "total": len(cats),
            "updatedAt": now_str,
        }

    def update_settings(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = params or {}
        try:
            saved = self._storage.set_settings(params)
        except OSError:
            merged = dict(self._storage.get_settings())
            merged.update(params)
            saved = _normalize_settings(merged)
        self._live_panes.set_theme(str(saved.get("theme") or "dark"))
        self._live_panes.set_slot_count(int(saved.get("live_slot_count") or 2))
        with self._server_clock_lock:
            offset_ms = self._server_clock_offset_ms
        lat_cfg = dict(saved)
        if offset_ms is not None:
            lat_cfg["serverClockOffsetMs"] = offset_ms
        self._live_panes.set_latency_config(lat_cfg)
        self._live_panes.set_hide_chat_ranking(bool(saved.get("hide_chat_ranking", False)))
        self._live_panes.set_audio_stereo_split(bool(saved.get("live_audio_stereo_split", False)))
        self._live_panes.set_live_1080p_mode(str(saved.get("live_1080p_mode") or "auto"))
        return {"settings": saved}

    def _persist_live_session(self, *, preserve_saved_slots: bool = False) -> None:
        st = self._live_panes.get_state()
        enabled = bool(st.get("liveMode"))
        slot_count = int(st.get("slotCount") or 2)
        if not enabled:
            payload: dict[str, Any] = {"enabled": False, "slots": [None, None, None]}
        else:
            slots_out: list[dict[str, str] | None] = [None, None, None]
            has_live_slot = False
            for idx, slot in enumerate((st.get("slots") or [])[:3]):
                if idx >= slot_count or not isinstance(slot, dict):
                    continue
                cid = str(slot.get("channelId") or "").strip()
                if slot.get("active") and cid:
                    slots_out[idx] = {
                        "channelId": cid,
                        "channelName": str(slot.get("channelName") or ""),
                        "liveTitle": str(slot.get("liveTitle") or ""),
                    }
                    has_live_slot = True
            if preserve_saved_slots and not has_live_slot:
                prev = self._storage.get_live_session()
                prev_slots = prev.get("slots") if isinstance(prev.get("slots"), list) else []
                for idx in range(min(3, slot_count)):
                    if idx < len(prev_slots) and isinstance(prev_slots[idx], dict):
                        slots_out[idx] = dict(prev_slots[idx])
            payload = {"enabled": True, "slots": slots_out}
        try:
            self._storage.set_live_session(payload)
        except OSError:
            pass

    def set_live_mode(
        self,
        enabled: bool,
        layout: dict[str, Any] | None = None,
        mode: str = "horizontal",
        slot_count: int | None = None,
        preserve_saved_slots: bool = False,
    ) -> dict[str, Any]:
        if enabled:
            self._sync_server_clock_offset_async()
        res = {
            "state": self._live_panes.set_live_mode(
                bool(enabled),
                layout=layout,
                mode=mode,
                slot_count=slot_count,
            )
        }
        self._persist_live_session(preserve_saved_slots=bool(preserve_saved_slots))
        return res

    def set_live_slot_count(
        self,
        slot_count: int,
        layout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        res = {"state": self._live_panes.set_slot_count(slot_count, layout=layout)}
        self._persist_live_session()
        return res

    def update_live_layout(self, layout: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"state": self._live_panes.update_layout(layout)}

    def set_live_drag_active(self, active: bool) -> dict[str, Any]:
        return {"state": self._live_panes.set_drag_active(bool(active))}

    def load_live_slot(
        self,
        slot_idx: int,
        channel_id: str,
        channel_name: str = "",
        live_title: str = "",
        layout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._sync_server_clock_offset_async()
        res = self._live_panes.load_slot(
            slot_idx=slot_idx,
            channel_id=channel_id,
            channel_name=channel_name,
            live_title=live_title,
            layout=layout,
        )
        if res.get("ok"):
            self._persist_live_session()
        return res

    def reload_live_slot(self, slot_idx: int) -> dict[str, Any]:
        return self._live_panes.reload_slot(slot_idx)

    def close_live_slot(self, slot_idx: int) -> dict[str, Any]:
        res = self._live_panes.close_slot(slot_idx)
        self._persist_live_session()
        return res

    def catchup_live_slot(
        self,
        slot_idx: int,
        mode: str | None = None,
        smooth_speed: float | None = None,
    ) -> dict[str, Any]:
        return self._live_panes.catchup_slot(slot_idx, mode=mode, smooth_speed=smooth_speed)

    def get_live_pane_state(self) -> dict[str, Any]:
        return self._live_panes.get_state()

    def inspect_live_slot_player(self, slot_idx: int) -> dict[str, Any]:
        return self._live_panes.inspect_slot_player(slot_idx)

    def smoke_navigate_live_slot_link(self, slot_idx: int, url: str) -> dict[str, Any]:
        if not self._smoke_mode:
            return {"ok": False}
        return self._live_panes.navigate_slot_script(slot_idx, url)

    def smoke_set_live_slot_muted(self, slot_idx: int, muted: bool) -> dict[str, Any]:
        if not self._smoke_mode:
            return {"ok": False}
        return self._live_panes.set_slot_video_muted_script(slot_idx, bool(muted))

    def _on_live_audio_pan_changed(self, pans: list[str]) -> None:
        self._push_js_event("__onLiveAudioPanChanged", list(pans))

    def _on_live_slot_follow_detected(
        self,
        slot_idx: int,
        channel_id: str,
        following: bool,
        notification: bool | None = None,
    ) -> None:
        delta = 0
        if self._client.has_cookies():
            with self._followed_lock:
                was_followed = channel_id in self._followed_channel_ids
                loaded = self._followed_loaded
                if following:
                    self._followed_channel_ids.add(channel_id)
                    if isinstance(notification, bool):
                        self._followed_notifications[channel_id] = notification
                    if loaded and not was_followed:
                        delta = 1
                else:
                    self._followed_channel_ids.discard(channel_id)
                    self._followed_notifications[channel_id] = False
                    if loaded and was_followed:
                        delta = -1
        if delta != 0:
            self._adjust_channel_follower_delta(channel_id, delta)
        if self._window is not None:
            try:
                notif_js = "null" if notification is None else ("true" if notification else "false")
                js = (
                    "window.__onLiveSlotFollowDetected && "
                    f"window.__onLiveSlotFollowDetected({int(slot_idx)}, {json.dumps(channel_id)}, "
                    f"{'true' if following else 'false'}, {notif_js})"
                )
                self._window.evaluate_js(js)
            except Exception:
                pass

    def _on_live_followed_list_detected(
        self,
        channel_ids: list[str],
        notification_map: dict[str, bool] | None = None,
    ) -> None:
        if not self._client.has_cookies():
            return
        cleaned = [str(c).strip() for c in channel_ids if str(c).strip()]
        if not cleaned:
            return
        with self._followed_lock:
            self._followed_channel_ids.update(cleaned)
            if isinstance(notification_map, dict):
                for cid, val in notification_map.items():
                    if isinstance(val, bool) and cid:
                        self._followed_notifications[str(cid)] = val
            self._followed_loaded = True
            self._followed_fetched_at = time.time()
            merged = sorted(self._followed_channel_ids)
            notif_copy = dict(self._followed_notifications)
        if self._window is not None:
            try:
                js = (
                    "window.__onFollowedListSynced && "
                    f"window.__onFollowedListSynced({json.dumps(merged)}, {json.dumps(notif_copy)})"
                )
                self._window.evaluate_js(js)
            except Exception:
                pass

    def _on_live_slot_latency_stats(self, slot_idx: int, channel_id: str, stats: dict[str, Any]) -> None:
        if self._window is not None:
            try:
                js = (
                    "window.__onLiveSlotLatency && "
                    f"window.__onLiveSlotLatency({int(slot_idx)}, {json.dumps(channel_id)}, {json.dumps(stats)})"
                )
                self._window.evaluate_js(js)
            except Exception:
                pass

    def _on_live_slot_navigated(self, slot_idx: int, channel_id: str) -> None:
        ch_name = ""
        live_title = ""
        with self._cache_lock:
            for entry in self._cache.values():
                for item in entry.get("streams") or []:
                    if str(item.get("channelId") or "") == channel_id:
                        ch_name = str(item.get("channelName") or "")
                        live_title = str(item.get("liveTitle") or "")
                        break
                if ch_name or live_title:
                    break
        self._live_panes.update_slot_metadata(slot_idx, channel_id, ch_name, live_title)
        self._persist_live_session()
        if self._window is not None:
            try:
                js = (
                    "window.__onLiveSlotNavigated && "
                    f"window.__onLiveSlotNavigated({int(slot_idx)}, {json.dumps(channel_id)}, "
                    f"{json.dumps(ch_name)}, {json.dumps(live_title)})"
                )
                self._window.evaluate_js(js)
            except Exception:
                pass

    def get_channel_follow_status(self, channel_id: str) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if not CHANNEL_ID_RE.match(cid):
            return {"ok": False, "loggedIn": False, "following": False, "known": False, "channelId": cid, "error": "유효하지 않은 채널 ID입니다."}
        res = self._client.get_channel_follow_status(cid)
        if res.get("ok") and res.get("loggedIn"):
            if res.get("known") is True:
                with self._followed_lock:
                    if res.get("following"):
                        self._followed_channel_ids.add(cid)
                        if isinstance(res.get("notification"), bool):
                            self._followed_notifications[cid] = bool(res["notification"])
                        elif cid in self._followed_notifications:
                            res["notification"] = self._followed_notifications[cid]
                    else:
                        self._followed_channel_ids.discard(cid)
                        self._followed_notifications[cid] = False
                    res["followedChannelIds"] = sorted(self._followed_channel_ids)
                    res["followedNotifications"] = dict(self._followed_notifications)
            else:
                with self._followed_lock:
                    needs_refresh = not self._followed_loaded
                if needs_refresh:
                    self.refresh_followed_channels()
                with self._followed_lock:
                    in_set = cid in self._followed_channel_ids
                    res["following"] = in_set
                    res["known"] = bool(in_set)
                    if in_set and not isinstance(res.get("notification"), bool):
                        res["notification"] = self._followed_notifications.get(cid)
                    res["followedChannelIds"] = sorted(self._followed_channel_ids)
                    res["followedNotifications"] = dict(self._followed_notifications)
        return res

    def set_channel_follow(self, channel_id: str, follow: bool) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if not CHANNEL_ID_RE.match(cid):
            return {"ok": False, "loggedIn": False, "following": False, "notification": None, "channelId": cid, "error": "유효하지 않은 채널 ID입니다."}
        with self._followed_lock:
            was_followed = cid in self._followed_channel_ids
        res = self._client.set_channel_follow(cid, bool(follow))
        if res.get("ok"):
            is_now_following = bool(res.get("following"))
            with self._followed_lock:
                if is_now_following:
                    self._followed_channel_ids.add(cid)
                    if isinstance(res.get("notification"), bool):
                        self._followed_notifications[cid] = bool(res["notification"])
                else:
                    self._followed_channel_ids.discard(cid)
                    self._followed_notifications[cid] = False
                res["followedChannelIds"] = sorted(self._followed_channel_ids)
            if is_now_following is True and bool(self._storage.get_settings().get("auto_disable_follow_notification")):
                notif_res = self._client.set_channel_notification(cid, False)
                if notif_res.get("ok"):
                    res["notification"] = False
                    res["autoNotificationDisabled"] = True
                    with self._followed_lock:
                        self._followed_notifications[cid] = False
                else:
                    res["autoNotificationDisabled"] = False
                    res["autoNotificationError"] = str(notif_res.get("error") or "")
            elif is_now_following is False:
                res["notification"] = False
                self._remove_channel_from_live_notifications(cid)
            delta = (1 if is_now_following and not was_followed else (-1 if not is_now_following and was_followed else 0))
            if delta != 0:
                self._adjust_channel_follower_delta(cid, delta)
        return res

    def set_channel_notification(self, channel_id: str, enabled: bool) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if not CHANNEL_ID_RE.match(cid):
            return {"ok": False, "loggedIn": False, "notification": False, "channelId": cid, "error": "유효하지 않은 채널 ID입니다."}
        res = self._client.set_channel_notification(cid, bool(enabled))
        if res.get("ok"):
            applied = bool(res.get("notification"))
            with self._followed_lock:
                self._followed_notifications[cid] = applied
            self._live_panes.sync_slot_notification_state(cid, applied)
            if not applied:
                self._remove_channel_from_live_notifications(cid)
        return res

    @staticmethod
    def _notif_item_key(cid: str, lid: int, open_date: str) -> str:
        if lid > 0:
            return f"{cid}:{lid}"
        return f"{cid}:{open_date}"

    def _remove_channel_from_live_notifications(self, cid: str) -> None:
        target = str(cid or "").strip()
        if not target:
            return
        updated: dict[str, Any] | None = None
        with self._notif_lock:
            cur_items = list(self._live_notifications.get("items") or [])
            next_items = [it for it in cur_items if str(it.get("channelId") or "") != target]
            if len(next_items) != len(cur_items):
                active_keys = {
                    str(it.get("notifKey") or self._notif_item_key(str(it.get("channelId") or ""), int(it.get("liveId") or 0), str(it.get("openDate") or "")))
                    for it in next_items
                }
                self._notif_read_keys &= active_keys
                next_unread = any(k not in self._notif_read_keys for k in active_keys)
                self._live_notifications = {"items": next_items, "unread": next_unread}
                updated = {"items": list(next_items), "unread": next_unread}
        if updated is not None:
            self._push_js_event("__onLiveNotificationsUpdated", updated)

    def get_live_notifications(self) -> dict[str, Any]:
        with self._notif_lock:
            return {
                "items": [dict(it) for it in (self._live_notifications.get("items") or [])],
                "unread": bool(self._live_notifications.get("unread", False)),
            }

    def mark_live_notifications_read(self) -> dict[str, Any]:
        with self._notif_lock:
            items = [dict(it) for it in (self._live_notifications.get("items") or [])]
            for it in items:
                key = str(it.get("notifKey") or self._notif_item_key(str(it.get("channelId") or ""), int(it.get("liveId") or 0), str(it.get("openDate") or "")))
                if key:
                    self._notif_read_keys.add(key)
            self._live_notifications = {"items": items, "unread": False}
            return {"items": list(items), "unread": False}

    def _find_cached_live_open_info(self, channel_id: str) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if not cid:
            return {}
        with self._cache_lock:
            sources = [entry.get("streams") or [] for entry in self._cache.values()]
            sources.extend(self._partial_streams.values())
            for slist in sources:
                for item in slist:
                    if str(item.get("channelId") or "").strip() != cid:
                        continue
                    open_date = str(item.get("openDate") or "").strip()
                    raw_ots = item.get("openTimestamp")
                    open_ts = (
                        float(raw_ots)
                        if isinstance(raw_ots, (int, float)) and not isinstance(raw_ots, bool)
                        else float(_parse_open_timestamp(open_date) or 0.0)
                    )
                    try:
                        lid = int(item.get("liveId") or 0)
                    except (TypeError, ValueError):
                        lid = 0
                    if open_ts > 0.0 or open_date:
                        return {"openDate": open_date, "openTimestamp": open_ts, "liveId": max(0, lid)}
        return {}

    def _poll_live_notifications_once(self) -> dict[str, Any] | None:
        if not self._client.has_cookies():
            return None
        with self._followed_lock:
            need_follow_refresh = not self._followed_loaded or (time.time() - self._followed_fetched_at) >= 300.0
        if need_follow_refresh:
            self.refresh_followed_channels()

        live_res = self._client.fetch_following_live_streams()
        if live_res.get("loggedIn") is False or not live_res.get("ok"):
            return None

        streams = live_res.get("streams") or []
        with self._followed_lock:
            notif_map = dict(self._followed_notifications)

        live_items: list[dict[str, Any]] = []
        active_keys: set[str] = set()
        seen_cids: set[str] = set()
        now_ts = time.time()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

        for st in streams:
            cid = str(st.get("channelId") or "").strip()
            if not cid or cid in seen_cids:
                continue
            inline_notif = st.get("notification")
            is_noti = inline_notif if isinstance(inline_notif, bool) else notif_map.get(cid)
            if is_noti is not True:
                continue
            seen_cids.add(cid)
            lid = int(st.get("liveId") or 0)
            open_date = str(st.get("openDate") or "").strip()
            raw_ots = st.get("openTimestamp")
            open_ts = (
                float(raw_ots)
                if isinstance(raw_ots, (int, float)) and not isinstance(raw_ots, bool)
                else float(_parse_open_timestamp(open_date) or 0.0)
            )
            if open_ts <= 0.0 or not open_date:
                cached_meta = self._find_cached_live_open_info(cid)
                if cached_meta:
                    if not open_date and cached_meta.get("openDate"):
                        open_date = str(cached_meta["openDate"])
                    if open_ts <= 0.0 and float(cached_meta.get("openTimestamp") or 0.0) > 0.0:
                        open_ts = float(cached_meta["openTimestamp"])
                    if lid <= 0 and int(cached_meta.get("liveId") or 0) > 0:
                        lid = int(cached_meta["liveId"])
            if open_ts <= 0.0 or not open_date:
                with self._notif_lock:
                    notif_meta = dict(self._notif_open_meta_cache.get(cid) or {})
                meta_lid = int(notif_meta.get("liveId") or 0)
                meta_fetched_at = float(notif_meta.get("fetchedAt") or 0.0)
                cache_valid = (
                    bool(notif_meta)
                    and (now_ts - meta_fetched_at) < 300.0
                    and (lid <= 0 or meta_lid in (0, lid))
                )
                if cache_valid:
                    if not open_date and notif_meta.get("openDate"):
                        open_date = str(notif_meta["openDate"])
                    if open_ts <= 0.0 and float(notif_meta.get("openTimestamp") or 0.0) > 0.0:
                        open_ts = float(notif_meta["openTimestamp"])
                    if lid <= 0 and meta_lid > 0:
                        lid = meta_lid
                elif hasattr(self._client, "fetch_channel_live_open_info"):
                    fetched_meta = self._client.fetch_channel_live_open_info(cid)
                    if isinstance(fetched_meta, dict) and (fetched_meta.get("openDate") or fetched_meta.get("openTimestamp") or fetched_meta.get("liveId")):
                        if not open_date and fetched_meta.get("openDate"):
                            open_date = str(fetched_meta["openDate"])
                        if open_ts <= 0.0 and float(fetched_meta.get("openTimestamp") or 0.0) > 0.0:
                            open_ts = float(fetched_meta["openTimestamp"])
                        if lid <= 0 and int(fetched_meta.get("liveId") or 0) > 0:
                            lid = int(fetched_meta["liveId"])
                        with self._notif_lock:
                            self._notif_open_meta_cache[cid] = {
                                "openDate": open_date,
                                "openTimestamp": open_ts,
                                "liveId": lid,
                                "fetchedAt": now_ts,
                            }
            if open_ts > 0.0 and not open_date:
                open_date = datetime.fromtimestamp(open_ts, tz=KST).strftime("%Y-%m-%d %H:%M:%S")
            key = self._notif_item_key(cid, lid, open_date)
            active_keys.add(key)
            live_items.append(
                {
                    "notifKey": key,
                    "liveId": lid,
                    "channelId": cid,
                    "channelName": str(st.get("channelName") or cid),
                    "channelImageUrl": str(st.get("channelImageUrl") or ""),
                    "liveTitle": str(st.get("liveTitle") or ""),
                    "openDate": open_date,
                    "openTimestamp": open_ts,
                    "liveCategoryValue": str(st.get("liveCategoryValue") or ""),
                    "detectedAt": now_str,
                    "liveUrl": str(st.get("liveUrl") or f"https://chzzk.naver.com/live/{cid}"),
                }
            )

        with self._notif_lock:
            for stale_cid in [k for k in self._notif_open_meta_cache.keys() if k not in seen_cids]:
                del self._notif_open_meta_cache[stale_cid]

        # Shortest uptime first -> largest openTimestamp first; missing/0 timestamps last
        live_items.sort(
            key=lambda it: (
                0 if float(it.get("openTimestamp") or 0.0) > 0 else 1,
                -float(it.get("openTimestamp") or 0.0),
                -int(it.get("liveId") or 0),
                str(it.get("channelName") or ""),
            )
        )
        live_items = live_items[:50]
        active_keys = {str(it["notifKey"]) for it in live_items}

        with self._notif_lock:
            prev_payload = {
                "items": [dict(it) for it in (self._live_notifications.get("items") or [])],
                "unread": bool(self._live_notifications.get("unread", False)),
            }
            self._notif_read_keys &= active_keys
            next_unread = any(str(it["notifKey"]) not in self._notif_read_keys for it in live_items)
            next_payload = {
                "items": live_items,
                "unread": next_unread,
            }
            changed = (
                [str(it.get("notifKey") or "") for it in prev_payload["items"]]
                != [str(it.get("notifKey") or "") for it in live_items]
                or [
                    (it.get("liveTitle"), it.get("liveCategoryValue"), it.get("channelName"))
                    for it in prev_payload["items"]
                ]
                != [
                    (it.get("liveTitle"), it.get("liveCategoryValue"), it.get("channelName"))
                    for it in live_items
                ]
                or prev_payload["unread"] != next_unread
            )
            self._live_notifications = next_payload

        if changed:
            self._push_js_event("__onLiveNotificationsUpdated", next_payload)
        return {
            "items": [dict(it) for it in live_items],
            "unread": next_unread,
        }

    def _notification_poll_loop(self) -> None:
        # Short initial delay so UI finishes startup before optional notification push
        if self._notif_stop_event.wait(2.5):
            return
        while not self._notif_stop_event.is_set():
            try:
                if self._client.has_cookies():
                    self._poll_live_notifications_once()
            except Exception:
                pass
            if self._notif_stop_event.wait(25.0):
                break

    def _open_external_url(self, url: str, mode: str | None = None) -> dict[str, Any]:
        open_mode = (
            mode
            if mode in ("existing", "new_window")
            else str(self._storage.get_settings().get("link_open_mode") or "existing")
        )
        if open_mode == "new_window":
            exe_path = _resolve_windows_default_browser_exe() if sys.platform == "win32" else None
            if exe_path:
                try:
                    subprocess.Popen(build_new_window_command(exe_path, url), close_fds=True)
                    return {"ok": True, "url": url, "mode": open_mode}
                except OSError:
                    pass
            opened = webbrowser.open_new(url)
            return {"ok": bool(opened), "url": url, "mode": open_mode}

        opened = webbrowser.open(url)
        return {"ok": bool(opened), "url": url, "mode": open_mode}

    def open_live(self, channel_id: str, mode: str | None = None) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if not CHANNEL_ID_RE.match(cid):
            return {"ok": False, "error": "유효하지 않은 채널 ID입니다."}
        return self._open_external_url(f"https://chzzk.naver.com/live/{cid}", mode=mode)

    def open_channel(self, channel_id: str, mode: str | None = None) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if not CHANNEL_ID_RE.match(cid):
            return {"ok": False, "error": "유효하지 않은 채널 ID입니다."}
        return self._open_external_url(f"https://chzzk.naver.com/{cid}", mode=mode)

    def check_for_updates(self) -> dict[str, Any]:
        """Check GitHub Releases latest tag and return update availability."""
        if self._smoke_mode:
            return {
                "ok": True,
                "currentVersion": APP_VERSION,
                "latestVersion": APP_VERSION,
                "hasUpdate": False,
                "releaseUrl": GITHUB_RELEASES_PAGE_URL,
                "downloadUrl": "",
                "releaseName": f"CHZZK Explorer {APP_VERSION}",
            }
        try:
            resp = requests.get(
                GITHUB_RELEASES_API_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": f"ChzzkExplorer/{APP_VERSION}",
                },
                timeout=6.0,
            )
            if resp.status_code == 404:
                return {
                    "ok": True,
                    "currentVersion": APP_VERSION,
                    "latestVersion": APP_VERSION,
                    "hasUpdate": False,
                    "releaseUrl": GITHUB_RELEASES_PAGE_URL,
                    "downloadUrl": "",
                    "releaseName": "",
                }
            resp.raise_for_status()
            data = resp.json() if getattr(resp, "text", "1") else {}
            latest_tag = str((data or {}).get("tag_name") or "").strip() or APP_VERSION
            release_url = str((data or {}).get("html_url") or GITHUB_RELEASES_PAGE_URL).strip()
            if not release_url.startswith(GITHUB_RELEASES_PAGE_URL):
                release_url = GITHUB_RELEASES_PAGE_URL
            download_url = ""
            assets = (data or {}).get("assets")
            if isinstance(assets, list):
                for asset in assets:
                    if not isinstance(asset, dict):
                        continue
                    name = str(asset.get("name") or "").lower()
                    dl = str(asset.get("browser_download_url") or "").strip()
                    if name.endswith(".exe") and dl.startswith(GITHUB_RELEASES_PAGE_URL):
                        download_url = dl
                        break
            return {
                "ok": True,
                "currentVersion": APP_VERSION,
                "latestVersion": latest_tag,
                "hasUpdate": is_newer_version(latest_tag, APP_VERSION),
                "releaseUrl": release_url,
                "downloadUrl": download_url,
                "releaseName": str((data or {}).get("name") or latest_tag),
            }
        except Exception as exc:
            return {
                "ok": False,
                "currentVersion": APP_VERSION,
                "latestVersion": "",
                "hasUpdate": False,
                "releaseUrl": GITHUB_RELEASES_PAGE_URL,
                "downloadUrl": "",
                "error": str(exc),
            }

    def open_release_page(self, url: str = "", mode: str | None = None) -> dict[str, Any]:
        """Open the project's GitHub Releases page in the user's browser."""
        candidate = str(url or "").strip()
        target = candidate if candidate.startswith(GITHUB_RELEASES_PAGE_URL) else GITHUB_RELEASES_PAGE_URL
        return self._open_external_url(target, mode=mode)

    def block_channel(self, channel_info: dict[str, Any]) -> dict[str, Any]:
        info = dict(channel_info or {})
        if not info.get("blockedAt"):
            info["blockedAt"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        blocked = self._storage.add_blocked_channel(info)
        return {"blockedChannels": blocked}

    def unblock_channel(self, channel_id: str) -> dict[str, Any]:
        blocked = self._storage.remove_blocked_channel(channel_id)
        return {"blockedChannels": blocked}

    def clear_blocked_channels(self) -> dict[str, Any]:
        blocked = self._storage.clear_blocked_channels()
        return {"blockedChannels": blocked}

    def get_blocked_channels(self) -> dict[str, Any]:
        return {"blockedChannels": self._storage.get_blocked_channels()}

    def _clear_caches(self) -> None:
        with self._cache_lock:
            self._cache = {"all": _empty_cache_entry()}
            self._partial_streams.clear()

    def start_naver_login(self) -> dict[str, Any]:
        def _on_login_success(_user: dict[str, Any]) -> None:
            # Clear cached streams so 19+ thumbnails and restricted info refresh with cookies
            self._clear_caches()
            self.refresh_followed_channels()
            with self._notif_lock:
                self._notif_read_keys.clear()
                self._live_notifications = {"items": [], "unread": False}
            if not self._smoke_mode:
                threading.Thread(target=self._poll_live_notifications_once, daemon=True).start()

        return self._login_manager.open_naver_login_window(on_success=_on_login_success)

    def get_login_flow_state(self) -> dict[str, Any]:
        flow = self._login_manager.get_flow_state()
        if flow.get("status") == "success":
            with self._followed_lock:
                flow["followedChannelIds"] = sorted(self._followed_channel_ids)
                flow["followedNotifications"] = dict(self._followed_notifications)
        return flow

    def submit_manual_cookies(self, nid_aut: str, nid_ses: str) -> dict[str, Any]:
        res = self._login_manager.login_with_manual_cookies(nid_aut, nid_ses)
        if res.get("ok"):
            self._clear_caches()
            self.refresh_followed_channels()
            with self._notif_lock:
                self._notif_read_keys.clear()
                self._live_notifications = {"items": [], "unread": False}
            if not self._smoke_mode:
                threading.Thread(target=self._poll_live_notifications_once, daemon=True).start()
            with self._followed_lock:
                res["followedChannelIds"] = sorted(self._followed_channel_ids)
                res["followedNotifications"] = dict(self._followed_notifications)
        return res

    def logout(self) -> dict[str, Any]:
        user = self._login_manager.logout(self._window)
        self._clear_caches()
        with self._followed_lock:
            self._followed_channel_ids = set()
            self._followed_notifications = {}
            self._followed_loaded = False
        with self._notif_lock:
            self._notif_read_keys.clear()
            self._live_notifications = {"items": [], "unread": False}
        self._push_js_event("__onLiveNotificationsUpdated", {"items": [], "unread": False})
        return {"user": user}


def _run_smoke_test(window: webview.Window, api: Api, out_path: Path) -> None:
    """Automated GUI + API + WebView2 runtime verification for --smoke-test-out."""
    report: dict[str, Any] = {"status": "error", "steps": {}}
    try:
        # Wait for pywebview JS bridge readiness
        ready = False
        for _ in range(50):
            try:
                ready = bool(window.evaluate_js("Boolean(window.pywebview && window.pywebview.api && window.__chzzkExplorerReady)"))
                if ready:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        report["steps"]["ui_ready"] = ready

        # Verify get_cookies() works without crashing under EdgeChromium
        cookies = window.get_cookies()
        report["steps"]["cookies_ok"] = isinstance(cookies, list)

        # 1. Verify range-jump fetch on all-lives (viewers 3..10) finishes fast without timeout
        api.refresh_lives(talk_only=False, min_viewers=3, max_viewers=10)
        for _ in range(90):
            prog = api.get_fetch_progress()
            if not prog.get("fetching"):
                break
            time.sleep(0.2)
        range_prog = api.get_fetch_progress()
        report["steps"]["range_jump_progress"] = range_prog

        # 1b. Verify LATEST uptime-capped fetch (<= 10m) finishes quickly
        api.refresh_lives(talk_only=False, min_viewers=None, max_viewers=None, max_uptime_minutes=10)
        for _ in range(60):
            prog = api.get_fetch_progress()
            if not prog.get("fetching"):
                break
            time.sleep(0.2)
        uptime_prog = api.get_fetch_progress()
        report["steps"]["uptime_latest_progress"] = uptime_prog

        # 2. Verify full all-lives fetch (50+ pages) finishes without Keep-Alive timeout
        api.refresh_lives(talk_only=False, min_viewers=None, max_viewers=None)
        for _ in range(120):
            prog = api.get_fetch_progress()
            if not prog.get("fetching"):
                break
            time.sleep(0.2)
        full_prog = api.get_fetch_progress()
        report["steps"]["full_all_progress"] = full_prog

        # 3. Trigger UI query and verify cards rendered in DOM
        window.evaluate_js("window.__smokeTestApplyTalkAndRender()")
        js_res = None
        for _ in range(40):
            js_res = window.evaluate_js("window.__smokeTestResult")
            if isinstance(js_res, dict) and js_res.get("done"):
                break
            time.sleep(0.2)
        rendered_count = window.evaluate_js("document.querySelectorAll('.stream-card').length")
        fb_badges = window.evaluate_js("document.querySelectorAll('.badge-first-broadcast').length")
        date_ui = window.evaluate_js("window.__smokeTestDateFilterInteraction()")
        date_filter_ok = (
            isinstance(date_ui, dict)
            and (date_ui.get("afterMinPreset") or {}).get("minPresetCount") == 10
            and (date_ui.get("afterMinPreset") or {}).get("maxPresetCount") == 10
            and (date_ui.get("afterMinPreset") or {}).get("minPresetLabels")
            == ["1일", "3일", "7일", "14일", "30일", "60일", "90일", "180일", "365일", "730일"]
            and (date_ui.get("afterMinPreset") or {}).get("maxPresetLabels")
            == ["1일", "3일", "7일", "14일", "30일", "60일", "90일", "180일", "365일", "730일"]
            and (date_ui.get("afterMinPreset") or {}).get("days30Active") is True
            and (date_ui.get("afterMinPreset") or {}).get("minDaysValue") == 30
            and (date_ui.get("afterMinPreset") or {}).get("maxDaysValue") is None
            and (date_ui.get("afterMinPreset") or {}).get("startInputText") == "30일차"
            and (date_ui.get("afterMinPreset") or {}).get("endInputText") == "무제한"
            and (date_ui.get("afterMinPreset") or {}).get("clearMinVisible") is True
            and (date_ui.get("afterMinPreset") or {}).get("clearMaxHidden") is True
            and (date_ui.get("afterBothDaysPresets") or {}).get("days730EndText") == "730일차"
            and (date_ui.get("afterBothDaysPresets") or {}).get("day1Active") is True
            and (date_ui.get("afterBothDaysPresets") or {}).get("minStillActive") is True
            and (date_ui.get("afterBothDaysPresets") or {}).get("maxDaysValue") == 1
            and (date_ui.get("afterBothDaysPresets") or {}).get("endInputText") == "1일차"
            and (date_ui.get("afterBothDaysPresets") or {}).get("clearMaxVisible") is True
            and (date_ui.get("afterDaysTyping") or {}).get("minParsedDays") == 14
            and (date_ui.get("afterDaysTyping") or {}).get("minDisplayText") == "14일차"
            and (date_ui.get("afterDaysTyping") or {}).get("maxParsedDays") == 60
            and (date_ui.get("afterDaysTyping") or {}).get("maxDisplayText") == "60일차"
            and (date_ui.get("afterDaysTyping") or {}).get("daysOnlyUnitIgnoredMonths") == 1
            and (date_ui.get("afterDaysTyping") or {}).get("clearedCleanly") is True
            and date_ui.get("equalRowHeightsOk") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("followSectionFirstBeforeCategory") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("followSectionHasNoTitle") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("followSectionClearBtnRemoved") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("followBtnLabels") == ["팔로우만", "미팔로우만"]
            and (date_ui.get("followUiAndHeartChecks") or {}).get("followSectionHiddenLoggedOut") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("followSectionVisibleLoggedIn") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("hasFollowFilterBtn") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("cardHeartHasFollowingClass") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("cardHeartRedColor") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("cardUnfollowConfirmOpened") is True
            and (date_ui.get("followUiAndHeartChecks") or {}).get("cardUnfollowConfirmClosed") is True
            and date_ui.get("localSearchSortZeroRpcOk") is True
            and (date_ui.get("autoRefresh") or {}).get("arInsideSettings") is True
            and (date_ui.get("autoRefresh") or {}).get("arNotInSidebar") is True
            and (date_ui.get("autoRefresh") or {}).get("arBetweenAccentAndLink") is True
            and (date_ui.get("autoRefresh") or {}).get("arDetailBtnRemoved") is True
            and (date_ui.get("autoRefresh") or {}).get("onAreaBeforeOn") is False
            and (date_ui.get("autoRefresh") or {}).get("onAreaAfterOn") is True
            and (date_ui.get("autoRefresh") or {}).get("configVisibleImmediately") is True
            and (date_ui.get("autoRefresh") or {}).get("onAreaHiddenAfterOff") is True
            and (date_ui.get("autoRefresh") or {}).get("defaultSecondsAtInit") == 60
            and (date_ui.get("autoRefresh") or {}).get("defaultSkipRandomAtInit") is True
            and (date_ui.get("autoRefresh") or {}).get("enabledAfterOff") is False
            and (date_ui.get("autoRefresh") or {}).get("presets") == ["15초", "30초", "1분", "5분", "10분"]
            and (date_ui.get("autoRefresh") or {}).get("secondsAfterClick") == 15
            and (date_ui.get("autoRefresh") or {}).get("unitAfterClick") == "sec"
            and (date_ui.get("autoRefresh") or {}).get("skipRandomLabel") == "랜덤 정렬시 자동 새로고침 비활성화"
            and (date_ui.get("autoRefresh") or {}).get("skipRandomChecked") is True
            and (date_ui.get("autoRefresh") or {}).get("pauseOnScrollLabel") == "스크롤 내릴시 자동 새로고침 보류"
            and (date_ui.get("autoRefresh") or {}).get("pauseOnScrollDefault") is True
            and (date_ui.get("autoRefresh") or {}).get("pauseOnScrollChecked") is True
            and (date_ui.get("autoRefresh") or {}).get("firedWhileScrolled") is False
            and (date_ui.get("autoRefresh") or {}).get("pendingWhileScrolled") is True
            and (date_ui.get("autoRefresh") or {}).get("pendingCountdownText") == "스크롤 상단 이동 시 새로고침 대기 중"
            and (date_ui.get("autoRefresh") or {}).get("firedCountBeforeScrollTop") == 0
            and (date_ui.get("autoRefresh") or {}).get("pendingAfterScrollTop") is False
            and (date_ui.get("autoRefresh") or {}).get("firedCountAfterScrollTop") == 1
            and (date_ui.get("autoRefresh") or {}).get("pausedOnRandom") is True
            and (date_ui.get("autoRefresh") or {}).get("pausedCountdownText")
            == "랜덤 정렬 중 자동 새로고침 비활성화됨"
            and (date_ui.get("autoRefresh") or {}).get("timerNullWhenPaused") is True
            and (date_ui.get("autoRefresh") or {}).get("resumedOnPopular") is True
            and (date_ui.get("tagToggleBefore") or {}).get("incHidden") is True
            and (date_ui.get("tagToggleBefore") or {}).get("excHidden") is True
            and (date_ui.get("tagToggleBefore") or {}).get("incLabel") == "▼ 커스텀 태그 설정"
            and (date_ui.get("tagToggleBefore") or {}).get("excLabel") == "▼ 커스텀 태그 설정"
            and (date_ui.get("tagToggleBefore") or {}).get("incBulkClearHidden") is True
            and (date_ui.get("tagToggleBefore") or {}).get("excBulkClearHidden") is True
            and (date_ui.get("tagToggleExpanded") or {}).get("incHidden") is False
            and (date_ui.get("tagToggleExpanded") or {}).get("excHidden") is False
            and (date_ui.get("tagToggleExpanded") or {}).get("incLabel") == "▲ 태그 숨기기"
            and (date_ui.get("tagToggleExpanded") or {}).get("excLabel") == "▲ 태그 숨기기"
            and (date_ui.get("tagToggleExpanded") or {}).get("incBulkClearHidden") is True
            and (date_ui.get("tagToggleExpanded") or {}).get("excBulkClearHidden") is True
            and (date_ui.get("tagToggleCollapsedAgain") or {}).get("incHidden") is True
            and (date_ui.get("tagToggleCollapsedAgain") or {}).get("excHidden") is True
            and (date_ui.get("tagToggleCollapsedAgain") or {}).get("incBulkClearHidden") is True
            and (date_ui.get("tagToggleCollapsedAgain") or {}).get("excBulkClearHidden") is True
            and (date_ui.get("tagSetChecks") or {}).get("incBulkClearVisibleWhenPopulated") is True
            and (date_ui.get("tagSetChecks") or {}).get("excBulkClearVisibleWhenPopulated") is True
            and (date_ui.get("tagSetChecks") or {}).get("incBulkConfirmOpened") is True
            and (date_ui.get("tagSetChecks") or {}).get("incBulkCancelPreserved") is True
            and (date_ui.get("tagSetChecks") or {}).get("excBulkConfirmOpened") is True
            and (date_ui.get("tagSetChecks") or {}).get("excBulkCancelPreserved") is True
            and (date_ui.get("tagSetChecks") or {}).get("matchModeUiRemoved") is True
            and (date_ui.get("tagSetChecks") or {}).get("modeAndBadgeRemoved") is True
            and (date_ui.get("tagSetChecks") or {}).get("tagsetLabelRemoved") is True
            and (date_ui.get("tagSetChecks") or {}).get("incHeading") == "포함 태그셋"
            and (date_ui.get("tagSetChecks") or {}).get("excHeading") == "제외 태그셋"
            and (date_ui.get("tagSetChecks") or {}).get("incTagSetLabels")
            == ["버츄얼", "캠방", "남성", "여성", "커스텀"]
            and (date_ui.get("tagSetChecks") or {}).get("excTagSetLabels")
            == ["버츄얼", "캠방", "남성", "여성", "커스텀"]
            and (date_ui.get("tagSetChecks") or {}).get("tagSetsSingleRow5") is True
            and (date_ui.get("tagSetChecks") or {}).get("incBetweenTitleAndToggle") is True
            and (date_ui.get("tagSetChecks") or {}).get("excBetweenTitleAndToggle") is True
            and (date_ui.get("tagSetChecks") or {}).get("incDrawerOrder")
            == ["hint-text", "tag-input-wrap", "chip-list"]
            and (date_ui.get("tagSetChecks") or {}).get("excDrawerOrder")
            == ["hint-text", "tag-input-wrap", "chip-list"]
            and (date_ui.get("tagSetChecks") or {}).get("incSetsWhenOn") == ["custom", "virtual"]
            and (date_ui.get("tagSetChecks") or {}).get("excSetsWhenOn") == ["custom", "male"]
            and (date_ui.get("tagSetChecks") or {}).get("manualIncCountWhileOn") == 1
            and (date_ui.get("tagSetChecks") or {}).get("manualExcCountWhileOn") == 1
            and (date_ui.get("tagSetChecks") or {}).get("manualIncPreservedAfterOff") == ["버튜버"]
            and (date_ui.get("tagSetChecks") or {}).get("manualExcPreservedAfterOff") == ["남자"]
            and (date_ui.get("tagSetChecks") or {}).get("incSetsAfterOff") == []
            and (date_ui.get("tagSetChecks") or {}).get("excSetsAfterOff") == []
            and (date_ui.get("tagSetChecks") or {}).get("manualIncAfterBulkDelete") == []
            and (date_ui.get("tagSetChecks") or {}).get("manualExcAfterBulkDelete") == []
            and (date_ui.get("sortAndBadgeChecks") or {}).get("sortLabels")
            == ["시청자순", "시청자역순", "최신순", "오래된순", "랜덤"]
            and (date_ui.get("sortAndBadgeChecks") or {}).get("sortValues")
            == ["popular", "viewers_asc", "latest", "oldest", "random"]
            and (date_ui.get("sortAndBadgeChecks") or {}).get("firstBadgeChildClasses")
            == ["fb-date", "fb-days"]
            and (date_ui.get("layoutChecks") or {}).get("progressAfterMain") is True
            and (date_ui.get("layoutChecks") or {}).get("includePlaceholder") == "포함 커스텀 태그 입력 후 Enter"
            and (date_ui.get("layoutChecks") or {}).get("talkDescRemoved") is True
            and (date_ui.get("layoutChecks") or {}).get("sidebarResetBtnRemoved") is True
            and (date_ui.get("layoutChecks") or {}).get("allResetBtnText") == "전체 삭제"
            and (date_ui.get("layoutChecks") or {}).get("settingsResetRemoved") is True
            and (date_ui.get("layoutChecks") or {}).get("settingsDescRemoved") is True
            and (date_ui.get("initialViewerDefaults") or {}).get("minText") == "0"
            and (date_ui.get("initialViewerDefaults") or {}).get("maxText") == "무제한"
            and (date_ui.get("initialViewerDefaults") or {}).get("minPresetLabels")
            == ["1", "3", "5", "10", "20", "30", "50", "100", "300", "1000"]
            and (date_ui.get("initialViewerDefaults") or {}).get("maxPresetLabels")
            == ["1", "3", "5", "10", "20", "30", "50", "100", "300", "1000"]
            and (date_ui.get("invertedPresetCheck") or {}).get("alertHidden") is True
            and (date_ui.get("invertedPresetCheck") or {}).get("minVal") == 30
            and (date_ui.get("invertedPresetCheck") or {}).get("maxVal") == 10
            and (date_ui.get("invertedPresetCheck") or {}).get("maxInputText") == "10"
            and (date_ui.get("invertedPresetCheck") or {}).get("clearMinViewerVisible") is True
            and (date_ui.get("invertedPresetCheck") or {}).get("clearMaxViewerVisible") is True
            and (date_ui.get("uptimeChecks") or {}).get("minPresetLabels")
            == ["5분", "10분", "30분", "1시간", "2시간", "3시간", "6시간", "12시간", "1일", "2일"]
            and (date_ui.get("uptimeChecks") or {}).get("maxPresetLabels")
            == ["5분", "10분", "30분", "1시간", "2시간", "3시간", "6시간", "12시간", "1일", "2일"]
            and (date_ui.get("uptimeChecks") or {}).get("defaultMinUptimeText") == "0분"
            and (date_ui.get("uptimeChecks") or {}).get("defaultMaxUptimeText") == "무제한"
            and (date_ui.get("uptimeChecks") or {}).get("maxTextWhen30m") == "30분"
            and (date_ui.get("uptimeChecks") or {}).get("minWhen30mMax") is None
            and (date_ui.get("uptimeChecks") or {}).get("maxWhen30mMax") == 30
            and (date_ui.get("uptimeChecks") or {}).get("clearMaxUpVisibleWhenSet") is True
            and (date_ui.get("uptimeChecks") or {}).get("clearMinUpHiddenWhenOnlyMax") is True
            and (date_ui.get("uptimeChecks") or {}).get("minTextWhen1d") == "1일"
            and (date_ui.get("uptimeChecks") or {}).get("minValWhen1d") == 1440
            and (date_ui.get("uptimeChecks") or {}).get("maxTextWhen2d") == "2일"
            and (date_ui.get("uptimeChecks") or {}).get("maxTextWhen12h") == "12시간"
            and (date_ui.get("uptimeChecks") or {}).get("minClearedIndependently") is True
            and (date_ui.get("uptimeChecks") or {}).get("minAfterClear") is None
            and (date_ui.get("uptimeChecks") or {}).get("maxAfterClear") is None
            and (date_ui.get("f5Check") or {}).get("defaultPrevented") is True
            and (date_ui.get("f5Check") or {}).get("triggered") is True
            and (date_ui.get("popoverCheck") or {}).get("visibleBeforeHide") is True
            and (date_ui.get("popoverCheck") or {}).get("hiddenAfterHide") is True
            and (date_ui.get("popoverCheck") or {}).get("hasDesc") is True
            and (date_ui.get("popoverCheck") or {}).get("counts")
            == {"virtual": 26, "cam": 15, "male": 34, "female": 27, "custom": 1}
            and (date_ui.get("popoverCheck") or {}).get("excCustomPopoverTitle") == "제외 커스텀 태그셋"
            and (date_ui.get("popoverCheck") or {}).get("excCustomPopoverCount") == 1
            and (date_ui.get("resetDefaultsCheck") or {}).get("confirmOpened") is True
            and (date_ui.get("resetDefaultsCheck") or {}).get("confirmClosedOnCancel") is True
            and (date_ui.get("resetDefaultsCheck") or {}).get("talkStillTrueAfterCancel") is True
            and (date_ui.get("resetDefaultsCheck") or {}).get("confirmClosedOnOk") is True
            and (date_ui.get("resetDefaultsCheck") or {}).get("customTagsPreservedAfterReset") is True
            and (date_ui.get("resetDefaultsCheck") or {}).get("enabledPreserved") is True
            and (date_ui.get("resetDefaultsCheck") or {}).get("secondsPreserved") == 15
            and (date_ui.get("resetDefaultsCheck") or {}).get("unitPreserved") == "sec"
            and (date_ui.get("resetDefaultsCheck") or {}).get("skipRandomPreserved") is False
            and (date_ui.get("resetDefaultsCheck") or {}).get("pauseOnScrollPreserved") is False
            and (date_ui.get("resetDefaultsCheck") or {}).get("categoryIdAfterReset") == ""
            and (date_ui.get("resetDefaultsCheck") or {}).get("arValueInput") == "15"
            and (date_ui.get("resetDefaultsCheck") or {}).get("arSkipRandomCb") is False
            and (date_ui.get("resetDefaultsCheck") or {}).get("arPauseOnScrollCb") is False
            and (date_ui.get("resetDefaultsCheck") or {}).get("incSetsAfterReset") == []
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("sidebarInitiallyExpanded") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("collapsedClassApplied") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("gearVisibleWhenCollapsed") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("footerInBottomLeft") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("settingsOpenedWhileCollapsed") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("defaultTheme") == "dark"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("defaultAccent") == "green"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("accentCount") == 5
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("accentKeys")
            == ["green", "blue", "violet", "amber", "rose"]
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("lightThemeApplied") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("blueAccentApplied") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("themeRestoredDark") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("accentRestoredGreen") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("versionText") == "v1.12"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("loginModalSubRemoved") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("updateStatusHiddenBefore") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("updateStatusVisibleAfter") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("updateStatusHasVersion") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoUpdateDefault") is False
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoUpdateAfterToggle") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("linkOpenModeLabels")
            == ["기본 (새 탭)", "새 창"]
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("defaultLinkMode") == "existing"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("modeAfterNewWindowClick") == "new_window"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("modeAfterExistingClick") == "existing"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("liveLayoutModeLabels")
            == ["자동", "좌우 고정", "상하 고정"]
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("defaultLiveLayoutMode") == "auto"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("liveLayoutAfterVerticalClick") == "vertical"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("liveSlotCountSettingRemoved") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("contextMenuRemoved") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("audioSplitAfterLayoutMode") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("chatRankingAfterAudioSplit") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("audioSplitDefaultOff") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("audioSplitAfterOn") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("audioSplitRestored") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("hideChatRankingDefaultOff") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("hideChatRankingAfterOn") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("hideChatRankingRestored") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("latencyAfterChatRanking") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("defaultLatencyMode") == "instant"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("smoothSpeedHiddenAtDefault") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("smoothSpeedVisibleWhenSmooth") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("smoothSpeedDefaultText") == "1.1x"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("speedSliderBoundsOk") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("smoothSpeedUpdated") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoLatencyAboveCatchupMethod") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("catchupMethodLabel") == "따라잡기 방법"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoThresholdRemoved") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoLatencyDefaultOff") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("minBufferAlwaysVisible") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("minBufferDefaultText") == "2.0초"
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("minBufferSliderBoundsOk") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("minBufferUpdated") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("toggleKnobVisibleDark") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("toggleKnobVisibleLight") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("followGroupAfterLatency") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoDisableNotifyDefaultOff") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoDisableNotifyAfterOn") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("autoDisableNotifyRestored") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("settingsClosedAfterBtn") is True
            and (date_ui.get("sidebarAndSettingsChecks") or {}).get("expandedBackAfterSecondClick") is True
            and (date_ui.get("sectionClearChecks") or {}).get("unitLabelsRemaining") == 0
            and (date_ui.get("sectionClearChecks") or {}).get("clearBtnsHiddenAtDefault") is True
            and (date_ui.get("sectionClearChecks") or {}).get("clearBtnsVisibleWhenSet") is True
            and (date_ui.get("sectionClearChecks") or {}).get("clearBtnsAreRed") is True
            and (date_ui.get("sectionClearChecks") or {}).get("clearBtnLabels")
            == ["삭제", "삭제", "삭제", "삭제", "삭제", "삭제"]
            and (date_ui.get("sectionClearChecks") or {}).get("afterClearViewers")
            == {
                "minVal": 0,
                "maxVal": None,
                "minInput": "0",
                "maxInput": "무제한",
                "clearHidden": True,
                "dateStillSet": True,
                "uptimeStillSet": True,
            }
            and (date_ui.get("sectionClearChecks") or {}).get("afterClearDate")
            == {
                "minDays": None,
                "maxDays": None,
                "minInput": "1일차",
                "maxInput": "무제한",
                "clearHidden": True,
                "uptimeStillSet": True,
            }
            and (date_ui.get("sectionClearChecks") or {}).get("afterClearUptime")
            == {"preset": "", "minMins": None, "maxMins": None, "clearHidden": True}
            and (date_ui.get("v105Checks") or {}).get("sectionOrder")
            == ["category", "viewers", "followers", "first_broadcast", "uptime", "total_hours", "include_tags", "exclude_tags"]
            and (date_ui.get("v105Checks") or {}).get("uptimeHeading") == "업타임"
            and (date_ui.get("v105Checks") or {}).get("noBroadcastTimeHeading") is True
            and (date_ui.get("v105Checks") or {}).get("followerPresetLabels")
            == ["10", "50", "150", "300", "500", "1,000", "3,000", "5,000", "1만", "5만"]
            and (date_ui.get("v105Checks") or {}).get("totalHoursPresetLabels")
            == ["5", "10", "20", "50", "100", "200", "500", "1,000", "2,000", "5,000"]
            and (date_ui.get("v105Checks") or {}).get("minFollowerInputWhen1k") == "1,000"
            and (date_ui.get("v105Checks") or {}).get("minFollowerStateWhen1k") == 1000
            and (date_ui.get("v105Checks") or {}).get("minFollowerCleared") is True
            and (date_ui.get("v105Checks") or {}).get("maxHoursInputWhen2k") == "2,000시간"
            and (date_ui.get("v105Checks") or {}).get("maxHoursStateWhen2k") == 2000
            and (date_ui.get("v105Checks") or {}).get("maxHoursCleared") is True
            and (date_ui.get("v105Checks") or {}).get("collapsedClassOn") is True
            and (date_ui.get("v105Checks") or {}).get("collapsedBodyHidden") is True
            and (date_ui.get("v105Checks") or {}).get("expandedBackOnSecondClick") is True
            and (date_ui.get("v105Checks") or {}).get("iconHorizontalHasSplit") is True
            and (date_ui.get("v105Checks") or {}).get("iconVerticalHasSplit") is True
            and (date_ui.get("v105Checks") or {}).get("cardFollowerText") == "174,248명"
            and (date_ui.get("v105Checks") or {}).get("cardTotalHoursText") == "1,234시간"
            and (date_ui.get("v105Checks") or {}).get("totalHoursBelowFirstBroadcast") is True
            and (date_ui.get("v105Checks") or {}).get("notifBetweenBlockedAndAuth") is True
            and (date_ui.get("v105Checks") or {}).get("bellVisibleWhenLoggedIn") is True
            and (date_ui.get("v105Checks") or {}).get("redDotVisibleOnUnread") is True
            and (date_ui.get("v105Checks") or {}).get("notifRowCount") == 1
            and (date_ui.get("v105Checks") or {}).get("dropdownOpenedOnClick") is True
            and (date_ui.get("v105Checks") or {}).get("redDotClearedOnOpen") is True
            and (date_ui.get("v105Checks") or {}).get("dropdownClosedOnBtn") is True
            and (date_ui.get("v106Checks") or {}).get("badgeViewersRedDotPresent") is True
            and (date_ui.get("v106Checks") or {}).get("followerCountNoAccentBorder") is True
            and (date_ui.get("v106Checks") or {}).get("cardHeartAccentBorderPreserved") is True
            and (date_ui.get("v106Checks") or {}).get("notifDropdownOpaque") is True
            and (date_ui.get("v106Checks") or {}).get("notifOrderShortestFirst") is True
            and (date_ui.get("v106Checks") or {}).get("notifTimeStartClock") is True
            and (date_ui.get("v108Checks") or {}).get("refreshIconOnly") is True
            and (date_ui.get("v108Checks") or {}).get("blockedBtnShortLabel") is True
            and (date_ui.get("v108Checks") or {}).get("blockToggleDefaultOn") is True
            and (date_ui.get("v109Checks") or {}).get("firstBroadcastHeading") == "방송 일차"
            and (date_ui.get("v109Checks") or {}).get("datePickersRemoved") is True
            and (date_ui.get("v109Checks") or {}).get("defaultMinDayText") == "1일차"
            and (date_ui.get("v109Checks") or {}).get("defaultMaxDayText") == "무제한"
            and (date_ui.get("v109Checks") or {}).get("allRangeFiltersMaxAboveMin") is True
            and (date_ui.get("v109Checks") or {}).get("allRangeInputsMinLeftMaxRight") is True
        )
        report["steps"]["js_query"] = js_res
        report["steps"]["rendered_cards"] = int(rendered_count or 0)
        report["steps"]["first_broadcast_badges"] = int(fb_badges or 0)
        report["steps"]["date_filter_ui"] = date_ui
        report["steps"]["date_filter_ok"] = date_filter_ok

        window.evaluate_js("window.__smokeTestCategoryModal()")
        cat_res = None
        for _ in range(80):
            cat_res = window.evaluate_js("window.__smokeTestCategoryResult")
            if isinstance(cat_res, dict) and cat_res.get("done"):
                break
            time.sleep(0.2)
        invalid_channel_res = api.open_channel("bad!", "existing")
        category_modal_ok = (
            isinstance(cat_res, dict)
            and cat_res.get("done") is True
            and not cat_res.get("error")
            and "현재 카테고리" in (cat_res.get("titleBefore") or "")
            and cat_res.get("valueBefore") == "미지정"
            and cat_res.get("clearHiddenBefore") is True
            and cat_res.get("talkBtnLabel") == "talk 방송만 보기"
            and cat_res.get("findBtnLabel") == "찾기"
            and (cat_res.get("afterTalkClick") or {}).get("categoryId") == "talk"
            and (cat_res.get("afterTalkClick") or {}).get("clearHidden") is False
            and (cat_res.get("afterTalkClick") or {}).get("talkBtnActive") is True
            and (cat_res.get("afterClearBeforeModal") or {}).get("categoryId") == ""
            and (cat_res.get("afterClearBeforeModal") or {}).get("categoryValue") == "미지정"
            and (cat_res.get("afterClearBeforeModal") or {}).get("clearHidden") is True
            and cat_res.get("modalOpened") is True
            and int(cat_res.get("categoryCount") or 0) > 10
            and cat_res.get("domItemsCount") == cat_res.get("categoryCount")
            and cat_res.get("isSortedByLiveCountDesc") is True
            and cat_res.get("sortAfterViewerClick") == "viewers"
            and cat_res.get("viewerTopCountChecked") is True
            and cat_res.get("sortAfterLiveClick") == "live_count"
            and 0 < int(cat_res.get("filteredDomCount") or 0) < int(cat_res.get("categoryCount") or 0)
            and cat_res.get("modalClosedAfterSelect") is True
            and cat_res.get("activeCategoryIdAfterSelect") == cat_res.get("pickedCategoryId")
            and cat_res.get("clearHiddenAfterSelect") is False
            and int(cat_res.get("renderedCardsForCat") or 0) > 0
            and cat_res.get("firstCardAvatarBtnExists") is True
            and cat_res.get("catBadgeHasBg") is True
            and cat_res.get("badgeClickMatchedCat") is True
            and cat_res.get("restoredCategoryId") == ""
            and cat_res.get("restoredCategoryLabel") == "미지정"
            and cat_res.get("restoredClearHidden") is True
            and invalid_channel_res.get("ok") is False
        )
        report["steps"]["category_modal"] = cat_res
        report["steps"]["category_modal_ok"] = category_modal_ok

        window.evaluate_js("window.__smokeTestLiveMode()")
        live_res = None
        for _ in range(900):
            live_res = window.evaluate_js("window.__smokeTestLiveModeResult")
            if isinstance(live_res, dict) and live_res.get("done"):
                break
            time.sleep(0.2)
        invalid_live_slot_res = api.load_live_slot(0, "bad!")
        invalid_follow_res = api.get_channel_follow_status("bad!")
        unauth_follow_res = api.set_channel_follow((live_res or {}).get("cid1") or "bad!", True)
        invalid_notif_res = api.set_channel_notification("bad!", True)
        unauth_notif_res = api.set_channel_notification((live_res or {}).get("cid1") or "bad!", False)
        s_first = ((live_res or {}).get("stateAfterFirstDrop") or {}).get("slots") or [{}, {}, {}]
        s_replace = ((live_res or {}).get("stateAfterReplaceDrop") or {}).get("slots") or [{}, {}, {}]
        s_reload = ((live_res or {}).get("stateAfterReloadSlot0") or {}).get("slots") or [{}, {}, {}]
        s_both = ((live_res or {}).get("stateAfterBothSlots") or {}).get("slots") or [{}, {}, {}]
        s_vertical = (live_res or {}).get("stateAfterSwitchToVertical") or {}
        s_three = (live_res or {}).get("stateAfterThreeSlots") or {}
        s_one = (live_res or {}).get("stateAfterOneSlot") or {}
        s_closed = ((live_res or {}).get("stateAfterCloseSlot0") or {}).get("slots") or [{}, {}, {}]
        s_exit = (live_res or {}).get("stateAfterExit") or {}
        s_exit_slots = s_exit.get("slots") or [{}, {}, {}]
        p_replace = (live_res or {}).get("afterReplacePlayer") or {}
        p_reload = (live_res or {}).get("afterReloadPlayer") or {}
        f_ui = (live_res or {}).get("followUiChecks") or {}
        t_trunc = (live_res or {}).get("titleTruncationChecks") or {}
        ar_12 = (live_res or {}).get("aspectRatio12Checks") or {}
        b_conf = (live_res or {}).get("blockedConfirmChecks") or {}
        b_filt = (live_res or {}).get("v108BlockFilterChecks") or {}
        touch_drag = (live_res or {}).get("touchDragChecks") or {}
        live_sess = (live_res or {}).get("liveSessionChecks") or {}
        f_sync = (live_res or {}).get("liveFollowDetectSyncChecks") or {}
        l_ui = (live_res or {}).get("latencyUiChecks") or {}
        rank_ui = (live_res or {}).get("chatRankingLiveChecks") or {}
        a_split = (live_res or {}).get("audioSplitLiveChecks") or {}
        link_nav = (live_res or {}).get("liveLinkNavChecks") or {}
        real_lat = (p_replace or {}).get("latency") or {}
        live_mode_ok = (
            isinstance(live_res, dict)
            and live_res.get("done") is True
            and not live_res.get("error")
            and live_res.get("cardButtonsLayoutOk") is True
            and live_res.get("expandedButtonsFourWaySplit") is True
            and live_res.get("collapsedButtonsStacked123Settings") is True
            and live_res.get("liveBtnTexts") == ["1", "2", "3"]
            and touch_drag.get("touchDragActivated") is True
            and touch_drag.get("touchDragLoadedSlot0") is True
            and live_sess.get("sessionActiveWithSlots") is True
            and live_sess.get("sessionClearedAfterExit") is True
            and f_sync.get("liveDetectSyncSlotFollowing") is True
            and f_sync.get("liveDetectSyncCardHeartFollowing") is True
            and f_sync.get("liveDetectSyncNotifPreserved") is True
            and f_sync.get("followedMapSyncedNotify") is True
            and l_ui.get("latencyLeftOfCatchup") is True
            and l_ui.get("latencyNoBoxStyle") is True
            and l_ui.get("catchBtnLabel") == "따라잡기"
            and l_ui.get("latTextAt33") == "3.3s"
            and l_ui.get("latNormalHasClass") is True
            and l_ui.get("latWarnHasClass") is True
            and l_ui.get("latDangerHasClass") is True
            and l_ui.get("latencyTierColorsDistinct") is True
            and l_ui.get("catchupColorStatic") is True
            and l_ui.get("catchupApiOk") is True
            and l_ui.get("smoothCatchupActiveOrLive") is True
            and isinstance(real_lat.get("latencySec"), (int, float))
            and float(real_lat.get("latencySec")) >= 0
            and real_lat.get("source") in ("liveInfo", "pdt")
            and ar_12.get("atExact12") is True
            and ar_12.get("below12") is True
            and ar_12.get("wide1360x880") is True
            and ar_12.get("tall960x1000") is True
            and live_res.get("slot2HiddenAtDefaultCount2") is True
            and live_res.get("liveStageVisible") is True
            and 0.45 <= float(live_res.get("explorerWidthRatio") or 0) <= 0.55
            and 0.45 <= float(live_res.get("stageWidthRatio") or 0) <= 0.55
            and live_res.get("slotsStackedVertically") is True
            and 0.45 <= float(live_res.get("explorerHeightRatioVertical") or 0) <= 0.55
            and 0.45 <= float(live_res.get("stageHeightRatioVertical") or 0) <= 0.55
            and live_res.get("slotsSideBySideInVertical") is True
            and live_res.get("verticalPreservedNoReload") is True
            and s_vertical.get("layoutMode") == "vertical"
            and live_res.get("slot2VisibleAtCount3") is True
            and float(live_res.get("slot2WidthInVertical3") or 0) > 100
            and live_res.get("threeSlotsPreservedExisting") is True
            and s_three.get("slotCount") == 3
            and live_res.get("oneSlotTrimmedCleanly") is True
            and s_one.get("slotCount") == 1
            and b_conf.get("blockedConfirmOpened") is True
            and b_conf.get("blockedPreservedOnCancel") is True
            and b_conf.get("blockedClearedOnConfirm") is True
            and b_filt.get("blockedHiddenWhenOn") is True
            and b_filt.get("blockedShownNormalWhenOff") is True
            and b_filt.get("blockedNoExtraBadgeWhenOff") is True
            and b_filt.get("blockTogglePersistedOff") is True
            and b_filt.get("blockedHiddenAfterRestoreOn") is True
            and f_ui.get("notifyHiddenAtDefault") is True
            and f_ui.get("followVisibleLeftOfReload") is True
            and f_ui.get("notifyRightOfFollowLeftOfReload") is True
            and f_ui.get("notifyOnHasClass") is True
            and f_ui.get("notifyOffClearsClass") is True
            and f_ui.get("followLabelDefault") == "팔로우"
            and f_ui.get("followLabelFollowing") == "팔로잉"
            and f_ui.get("followHasAccentClass") is True
            and f_ui.get("unfollowConfirmOpened") is True
            and f_ui.get("unfollowConfirmClosed") is True
            and t_trunc.get("titleTruncated") is True
            and t_trunc.get("headerShowsStreamerNameOnly") is True
            and t_trunc.get("actionsFitInHeader") is True
            and invalid_follow_res.get("ok") is False
            and unauth_follow_res.get("loggedIn") is False
            and invalid_notif_res.get("ok") is False
            and unauth_notif_res.get("loggedIn") is False
            and (live_res.get("liveFollowDetectSyncChecks") or {}).get("liveDetectSyncSlotFollowing") is True
            and (live_res.get("liveFollowDetectSyncChecks") or {}).get("liveDetectSyncCardHeartFollowing") is True
            and rank_ui.get("hiddenAttrOn") is True
            and rank_ui.get("stylePresentOn") is True
            and rank_ui.get("rankingHiddenOrAbsentOn") is True
            and rank_ui.get("hiddenAttrClearedAfterOff") is True
            and a_split.get("twoActivePanLeftRight") is True
            and a_split.get("badgesLRVisible") is True
            and a_split.get("webAudioAttachedRunning") is True
            and a_split.get("mutedOneRevertsStereo") is True
            and a_split.get("unmutedRestoresLR") is True
            and a_split.get("threeActiveRevertsStereo") is True
            and a_split.get("oneActiveRevertsStereo") is True
            and a_split.get("restoredOffStereo") is True
            and link_nav.get("navRpcOk") is True
            and link_nav.get("channelUpdatedToCid1") is True
            and link_nav.get("jsHeaderUpdatedToCid1") is True
            and link_nav.get("autoSetupIncremented") is True
            and link_nav.get("completed") is True
            and link_nav.get("unmuted") is True
            and link_nav.get("wide") is True
            and link_nav.get("headerHidden") is True
            and link_nav.get("cleanbotOff") is True
            and link_nav.get("rankingStillHidden") is True
            and live_res.get("cardButtonsLayoutOk") is True
            and live_res.get("cardHeartAccentBorder") is True
            and (live_res.get("drag1") or {}).get("ghostVisibleDuringDrag") is True
            and (live_res.get("drag1") or {}).get("hoverClassApplied") is True
            and live_res.get("clickSuppressedAfterDrag") is True
            and (live_res.get("drag2") or {}).get("hoverClassApplied") is True
            and s_first[0].get("active") is True
            and s_first[0].get("channelId") == live_res.get("cid1")
            and s_first[0].get("webviewCreated") is True
            and s_first[0].get("createdWebviewCount") == 1
            and s_first[0].get("loadCount") == 1
            and s_replace[0].get("active") is True
            and s_replace[0].get("channelId") == live_res.get("cid2")
            and s_replace[0].get("webviewCreated") is True
            and s_replace[0].get("createdWebviewCount") == 1
            and s_replace[0].get("loadCount") == 2
            and int(s_replace[0].get("autoSetupCount") or 0) >= 1
            and s_replace[0].get("muted") is False
            and p_replace.get("rebroadcastWatcherActive") is True
            and p_replace.get("chatPopupStylePresent") is True
            and (p_replace.get("auto") or {}).get("stoppedReason") == "completed"
            and (p_replace.get("video") or {}).get("muted") is False
            and (p_replace.get("video") or {}).get("paused") is False
            and int((p_replace.get("video") or {}).get("readyState") or 0) >= 2
            and p_replace.get("vbAria") in ("음소거", "Mute")
            and bool(p_replace.get("wideAria"))
            and p_replace.get("wideAria") not in ("넓은 화면", "Wide")
            and p_replace.get("headerVis") is False
            and p_replace.get("cleanbot") == "false"
            and int(s_reload[0].get("autoSetupCount") or 0) > int(s_replace[0].get("autoSetupCount") or 0)
            and (p_reload.get("auto") or {}).get("stoppedReason") == "completed"
            and (p_reload.get("video") or {}).get("muted") is False
            and (p_reload.get("video") or {}).get("paused") is False
            and int((p_reload.get("video") or {}).get("readyState") or 0) >= 2
            and p_reload.get("vbAria") in ("음소거", "Mute")
            and bool(p_reload.get("wideAria"))
            and p_reload.get("wideAria") not in ("넓은 화면", "Wide")
            and p_reload.get("headerVis") is False
            and p_reload.get("cleanbot") == "false"
            and s_both[0].get("channelId") == live_res.get("cid2")
            and s_both[1].get("active") is True
            and s_both[1].get("channelId") == live_res.get("cid1")
            and s_both[1].get("createdWebviewCount") == 1
            and s_closed[0].get("active") is False
            and s_closed[0].get("muted") is True
            and s_closed[1].get("active") is False
            and live_res.get("liveStageHiddenAfterExit") is True
            and float(live_res.get("explorerWidthRatioAfterExit") or 0) >= 0.95
            and s_exit.get("liveMode") is False
            and s_exit.get("layoutMode") == "off"
            and s_exit_slots[0].get("active") is False
            and s_exit_slots[0].get("muted") is True
            and s_exit_slots[1].get("active") is False
            and s_exit_slots[2].get("active") is False
            and invalid_live_slot_res.get("ok") is False
        )
        report["steps"]["live_mode"] = live_res
        report["steps"]["live_mode_ok"] = live_mode_ok

        window.evaluate_js("window.__smokeTestInfiniteScroll()")
        scroll_res = None
        for _ in range(40):
            scroll_res = window.evaluate_js("window.__smokeTestScrollResult")
            if isinstance(scroll_res, dict) and scroll_res.get("done"):
                break
            time.sleep(0.2)
        infinite_scroll_ok = (
            isinstance(scroll_res, dict)
            and scroll_res.get("done") is True
            and int(scroll_res.get("totalItems") or 0) >= 180
            and scroll_res.get("initialCards") == 60
            and scroll_res.get("initialScrollTop") == 0
            and scroll_res.get("loadMoreBtnVisibleInitial") is True
            and "60 /" in (scroll_res.get("sentinelTextInitial") or "")
            and scroll_res.get("cardsAfterScroll1") == 120
            and scroll_res.get("cardsAfterScroll2") == 180
            and int(scroll_res.get("scrollTopAfterAutoRefreshOn") or 0) >= 300
            and scroll_res.get("scrollTopAfterSort") == 0
            and scroll_res.get("cardsAfterSort") == 60
        )
        report["steps"]["infinite_scroll"] = scroll_res
        report["steps"]["infinite_scroll_ok"] = infinite_scroll_ok

        ok = (
            ready
            and report["steps"]["cookies_ok"]
            and not range_prog.get("error")
            and int(range_prog.get("count") or 0) > 0
            and not uptime_prog.get("error")
            and uptime_prog.get("strategy") == "latest"
            and int(uptime_prog.get("count") or 0) > 0
            and 1 <= int(uptime_prog.get("pages") or 0) <= 30
            and not full_prog.get("error")
            and int(full_prog.get("pages") or 0) >= 10
            and int(full_prog.get("count") or 0) > 500
            and report["steps"]["rendered_cards"] > 0
            and report["steps"]["first_broadcast_badges"] > 0
            and date_filter_ok
            and category_modal_ok
            and live_mode_ok
            and infinite_scroll_ok
        )
        report["status"] = "ok" if ok else "failed"
    except Exception as exc:
        report["status"] = "error"
        report["error"] = str(exc)
    finally:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            window.destroy()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="ChzzkExplorer GUI")
    parser.add_argument("--smoke-test-out", type=str, default="", help="Run automated smoke test and write JSON report")
    args, _ = parser.parse_known_args()

    if args.smoke_test_out:
        import tempfile
        smoke_cfg = Path(tempfile.gettempdir()) / "chzzk_explorer_smoke_config.json"
        if smoke_cfg.exists():
            smoke_cfg.unlink()
        smoke_stats = smoke_cfg.parent / "channel_stats_cache.json"
        if smoke_stats.exists():
            smoke_stats.unlink()
        api = Api(storage=AppStorage(config_path=smoke_cfg), smoke_mode=True)
        storage_dir = Path(tempfile.gettempdir()) / "chzzk_explorer_smoke_webview"
        storage_dir.mkdir(parents=True, exist_ok=True)
    else:
        api = Api()
        storage_dir = get_webview_storage_dir()
    index_html = get_resource_path("app/web/index.html")
    icon_path = get_resource_path("assets/app_icon.ico")
    saved_theme = api._storage.get_settings().get("theme", "dark")

    window = webview.create_window(
        "치지직 탐색기 (CHZZK Explorer)",
        url=str(index_html),
        js_api=api,
        width=1360,
        height=880,
        min_size=(960, 640),
        background_color="#f4f6f8" if saved_theme == "light" else "#141517",
    )
    api._set_window(window)

    _pending_ui_actions: list[Any] = []

    def _mute_explorer_window() -> None:
        try:
            form = getattr(window, "native", None)
            if form is None or getattr(form, "IsDisposed", True) or not getattr(form, "IsHandleCreated", False):
                return

            act_holder: list[Any] = []

            def _apply() -> None:
                try:
                    if getattr(form, "IsDisposed", True):
                        return
                    browser = getattr(form, "browser", None)
                    wv = getattr(browser, "webview", None) if browser is not None else None
                    core = getattr(wv, "CoreWebView2", None) if wv is not None else None
                    if core is not None:
                        core.IsMuted = True
                except Exception:
                    pass
                finally:
                    for item in act_holder:
                        try:
                            _pending_ui_actions.remove(item)
                        except ValueError:
                            pass

            if getattr(form, "InvokeRequired", False):
                from System import Action

                act = Action(_apply)
                act_holder.append(act)
                _pending_ui_actions.append(act)
                form.BeginInvoke(act)
            else:
                _apply()
        except Exception:
            pass

    def _flush_stats_on_close() -> None:
        try:
            api._storage.flush_stats_cache()
        except OSError:
            pass

    atexit.register(_flush_stats_on_close)
    window.events.loaded += _mute_explorer_window
    try:
        window.events.closing += _flush_stats_on_close
    except Exception:
        pass

    start_kwargs: dict[str, Any] = {
        "gui": "edgechromium",
        "private_mode": False,
        "storage_path": str(storage_dir),
        "http_server": True,
        "http_port": _find_free_local_port(),
    }
    if icon_path.exists():
        start_kwargs["icon"] = str(icon_path)

    if args.smoke_test_out:
        out_path = Path(args.smoke_test_out).resolve()
        webview.start(
            _run_smoke_test,
            (window, api, out_path),
            **start_kwargs,
        )
    else:
        webview.start(**start_kwargs)


if __name__ == "__main__":
    main()
