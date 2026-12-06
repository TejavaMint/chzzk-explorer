"""Chzzk HTTP API client and live stream normalization."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, Callable
from urllib.parse import quote
import requests
from requests.adapters import HTTPAdapter


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

LIVES_URL = "https://api.chzzk.naver.com/service/v1/lives"
TALK_LIVES_URL = "https://api.chzzk.naver.com/service/v2/categories/ETC/talk/lives"
CATEGORIES_LIVE_URL = "https://api.chzzk.naver.com/service/v1/categories/live"
CHANNEL_INFO_URL_TMPL = "https://api.chzzk.naver.com/service/v1/channels/{channel_id}"
CHANNEL_FOLLOW_URL_TMPL = "https://api.chzzk.naver.com/service/v1/channels/{channel_id}/follow"
CHANNEL_NOTIFICATION_URL_TMPL = "https://api.chzzk.naver.com/service/v1/channels/{channel_id}/notification"
USER_STATUS_URL = "https://comm-api.game.naver.com/nng_main/v1/user/getUserStatus"
FOLLOWINGS_URL = "https://api.chzzk.naver.com/service/v1/channels/followings"
FOLLOWINGS_LIVE_URL = "https://api.chzzk.naver.com/service/v1/channels/followings/live"
FOLLOWINGS_LIVES_URL = "https://api.chzzk.naver.com/service/v1/channels/following-lives"
KST = timezone(timedelta(hours=9))
UPTIME_FETCH_BUFFER_MINUTES = 3
POPULAR_MAX_JUMP_BUFFER = 2
POPULAR_BELOW_MIN_STOP_COUNT = 5
PARALLEL_VIEWER_BUCKETS: tuple[tuple[int, int | None], ...] = (
    (30, None),
    (10, 29),
    (3, 9),
    (0, 2),
)


def choose_fetch_strategy(
    min_viewers: int | None,
    max_viewers: int | None,
    max_uptime_minutes: int | None,
) -> str:
    """Choose whether to fetch via POPULAR viewer-cursor or LATEST uptime-cutoff."""
    if max_uptime_minutes is None:
        return "popular"
    if max_uptime_minutes >= 360:
        return "popular"
    if min_viewers is not None and min_viewers >= 100 and max_uptime_minutes > 15:
        return "popular"
    if max_uptime_minutes > 180 and (
        (min_viewers is not None and min_viewers >= 30) or max_viewers is not None
    ):
        return "popular"
    return "latest"


def _compute_parallel_buckets(
    min_viewers: int | None,
    max_viewers: int | None,
) -> list[tuple[int | None, int | None]]:
    """Intersect [min_viewers, max_viewers] against standard viewer buckets."""
    req_min = 0 if min_viewers is None else max(0, int(min_viewers))
    req_max = None if max_viewers is None else max(0, int(max_viewers))
    if req_max is not None and req_min > req_max:
        return []
    out: list[tuple[int | None, int | None]] = []
    for b_min, b_max in PARALLEL_VIEWER_BUCKETS:
        lo = max(req_min, b_min)
        if b_max is None:
            hi = req_max
        elif req_max is None:
            hi = b_max
        else:
            hi = min(req_max, b_max)
        if hi is None or lo <= hi:
            out.append((lo, hi))
    return out


def _parse_open_timestamp(open_date: str) -> float | None:
    if not open_date:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(open_date[:19], fmt).replace(tzinfo=KST).timestamp()
        except ValueError:
            continue
    return None


def normalize_live(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a raw Chzzk live item into a UI-ready dictionary."""
    channel = item.get("channel") or {}
    channel_id = str(channel.get("channelId") or "")
    channel_name = str(channel.get("channelName") or "알 수 없는 채널")
    channel_image_url = str(channel.get("channelImageUrl") or "")

    live_img = item.get("liveImageUrl") or ""
    default_thumb = item.get("defaultThumbnailImageUrl") or ""
    if live_img:
        thumbnail_url = str(live_img).replace("{type}", "480")
    elif default_thumb:
        thumbnail_url = str(default_thumb)
    else:
        thumbnail_url = ""

    adult = bool(item.get("adult", False))
    adult_thumbnail_hidden = bool(adult and not thumbnail_url)

    raw_tags = item.get("tags") or []
    tags = [str(t) for t in raw_tags if t is not None and str(t).strip()]

    try:
        viewers = int(item.get("concurrentUserCount") or 0)
    except (TypeError, ValueError):
        viewers = 0

    try:
        live_id = int(item.get("liveId") or 0)
    except (TypeError, ValueError):
        live_id = 0

    return {
        "liveId": live_id,
        "liveTitle": str(item.get("liveTitle") or ""),
        "thumbnailUrl": thumbnail_url,
        "adultThumbnailHidden": adult_thumbnail_hidden,
        "concurrentUserCount": viewers,
        "cvExposure": bool(item.get("cvExposure", True)),
        "openDate": str(item.get("openDate") or ""),
        "adult": adult,
        "tags": tags,
        "categoryType": str(item.get("categoryType") or ""),
        "liveCategory": str(item.get("liveCategory") or ""),
        "liveCategoryValue": str(item.get("liveCategoryValue") or ""),
        "channelId": channel_id,
        "channelName": channel_name,
        "channelImageUrl": channel_image_url,
        "verifiedMark": bool(channel.get("verifiedMark", False)),
        "verifiedMarkType": str(channel.get("verifiedMarkType") or ""),
        "firstBroadcastDate": str(channel.get("firstBroadcastDate") or ""),
        "liveUrl": f"https://chzzk.naver.com/live/{channel_id}" if channel_id else "https://chzzk.naver.com/",
    }


class ChzzkApiClient:
    """Thread-safe Chzzk API client supporting optional Naver auth cookies."""

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout
        self._lock = threading.Lock()
        self._cookies: dict[str, str] = {}
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
        self.session.mount("https://", adapter)
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://chzzk.naver.com",
                "Referer": "https://chzzk.naver.com/",
                "Front-Client-Platform-Type": "PC",
                "Front-Client-Product-Type": "web",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            }
        )

    def set_cookies(self, nid_aut: str | None, nid_ses: str | None) -> None:
        """Apply or clear NID_AUT / NID_SES cookies on the session."""
        with self._lock:
            self.session.cookies.clear()
            if nid_aut and nid_ses:
                self._cookies = {"NID_AUT": nid_aut.strip(), "NID_SES": nid_ses.strip()}
                for name, val in self._cookies.items():
                    self.session.cookies.set(name, val, domain=".naver.com", path="/")
            else:
                self._cookies = {}

    def has_cookies(self) -> bool:
        with self._lock:
            return bool(self._cookies.get("NID_AUT") and self._cookies.get("NID_SES"))

    def _get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            cookie_snapshot = dict(self._cookies)
        # Note: session is shared with cookies already set; requests CookieJar handles reads,
        # and cookie updates only happen in set_cookies().
        resp = self.session.get(
            url,
            params=params,
            cookies=cookie_snapshot if cookie_snapshot else None,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("Unexpected API response format")
        return data

    def get_user_status(self) -> dict[str, Any]:
        """Query current Naver/Chzzk login status using active session cookies."""
        try:
            data = self._get_json(USER_STATUS_URL)
            content = data.get("content") or {}
            logged_in = bool(content.get("loggedIn", False))
            return {
                "loggedIn": logged_in,
                "nickname": str(content.get("nickname") or "") if logged_in else "",
                "profileImageUrl": str(content.get("profileImageUrl") or "") if logged_in else "",
                "userIdHash": str(content.get("userIdHash") or "") if logged_in else "",
            }
        except Exception as exc:
            return {
                "loggedIn": False,
                "nickname": "",
                "profileImageUrl": "",
                "userIdHash": "",
                "error": str(exc),
            }

    def _create_fetch_session(self) -> tuple[requests.Session, dict[str, str]]:
        """Create a dedicated requests.Session with current headers and cookies."""
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=2, pool_maxsize=2)
        sess.mount("https://", adapter)
        sess.headers.update(self.session.headers)
        with self._lock:
            cookie_snapshot = dict(self._cookies)
        if cookie_snapshot:
            for name, val in cookie_snapshot.items():
                sess.cookies.set(name, val, domain=".naver.com", path="/")
        return sess, cookie_snapshot

    @staticmethod
    def _request_page_with_retry(
        sess: requests.Session,
        url: str,
        params: dict[str, Any],
        cookie_snapshot: dict[str, str],
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Request a single API page, rotating connection and retrying on transient timeouts."""
        backoff_delays = (0.25, 0.6)
        last_exc: Exception | None = None
        for attempt in range(len(backoff_delays) + 1):
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Fetch cancelled")
            try:
                resp = sess.get(
                    url,
                    params=params,
                    cookies=cookie_snapshot if cookie_snapshot else None,
                    timeout=(5.0, 8.0),
                )
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    raise ValueError("Unexpected API response format")
                return data
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_exc = exc
                sess.close()
                if attempt < len(backoff_delays):
                    time.sleep(backoff_delays[attempt])
                    continue
                raise
            except Exception as exc:
                last_exc = exc
                raise
        assert last_exc is not None
        raise last_exc

    def fetch_live_categories(self, *, max_pages: int = 25) -> list[dict[str, Any]]:
        """Fetch live Chzzk categories sorted by open live count desc, then viewers desc."""
        categories: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        next_cursor: dict[str, Any] = {}
        pages = 0
        req_on_conn = 0
        fetch_session, cookie_snapshot = self._create_fetch_session()

        try:
            while pages < max_pages:
                if req_on_conn >= 25:
                    fetch_session.close()
                    req_on_conn = 0

                params: dict[str, Any] = {"size": 50}
                params.update(next_cursor)

                try:
                    payload = self._request_page_with_retry(
                        fetch_session,
                        CATEGORIES_LIVE_URL,
                        params,
                        cookie_snapshot,
                    )
                    req_on_conn += 1
                except Exception:
                    if categories:
                        break
                    raise

                if payload.get("code") not in (200, None):
                    raise RuntimeError(f"Chzzk API error {payload.get('code')}: {payload.get('message')}")

                content = payload.get("content") or {}
                batch = content.get("data") or []
                if not batch:
                    break

                new_in_page = 0
                for raw in batch:
                    cat_type = str(raw.get("categoryType") or "").strip()
                    cat_id = str(raw.get("categoryId") or "").strip()
                    if not cat_type or not cat_id:
                        continue
                    key = (cat_type, cat_id)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    new_in_page += 1
                    try:
                        live_count = max(0, int(raw.get("openLiveCount") or 0))
                    except (TypeError, ValueError):
                        live_count = 0
                    try:
                        viewers = max(0, int(raw.get("concurrentUserCount") or 0))
                    except (TypeError, ValueError):
                        viewers = 0
                    categories.append(
                        {
                            "categoryType": cat_type,
                            "categoryId": cat_id,
                            "categoryValue": str(raw.get("categoryValue") or cat_id),
                            "posterImageUrl": str(raw.get("posterImageUrl") or ""),
                            "openLiveCount": live_count,
                            "concurrentUserCount": viewers,
                        }
                    )

                pages += 1
                nxt = (content.get("page") or {}).get("next")
                if not nxt or not isinstance(nxt, dict) or new_in_page == 0:
                    break
                next_cursor = nxt
        finally:
            fetch_session.close()

        categories.sort(
            key=lambda c: (
                -int(c.get("openLiveCount") or 0),
                -int(c.get("concurrentUserCount") or 0),
                str(c.get("categoryValue") or "").lower(),
            )
        )
        return categories

    def _fetch_lives_single_slice(
        self,
        *,
        base_url: str,
        sort_type: str,
        min_viewers: int | None,
        max_viewers: int | None,
        max_uptime_minutes: int | None,
        now_ts: float | None,
        page_limit: int,
        progress_cb: Callable[[int, int], None] | None = None,
        partial_cb: Callable[[list[dict[str, Any]]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        base_params: dict[str, Any] = {"size": 50, "sortType": sort_type}
        items: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        seen_channels: set[str] = set()

        # Jump near max_viewers with a small buffer so live viewer fluctuations don't miss boundary streams.
        next_cursor: dict[str, Any] = {}
        if sort_type == "POPULAR" and max_viewers is not None and max_viewers >= 0:
            next_cursor = {"concurrentUserCount": int(max_viewers) + POPULAR_MAX_JUMP_BUFFER, "liveId": 0}

        ref_now = 0.0
        cutoff_seconds = 0.0
        if sort_type == "LATEST" and max_uptime_minutes is not None:
            ref_now = now_ts if now_ts is not None else time.time()
            cutoff_seconds = (max(0, int(max_uptime_minutes)) + UPTIME_FETCH_BUFFER_MINUTES) * 60

        pages = 0
        req_on_conn = 0
        fetch_session, cookie_snapshot = self._create_fetch_session()

        try:
            while pages < page_limit:
                if cancel_event and cancel_event.is_set():
                    break

                # Rotate TCP/TLS connection every 25 requests to avoid Chzzk proxy ~50-req Keep-Alive hang.
                if req_on_conn >= 25:
                    fetch_session.close()
                    req_on_conn = 0

                params = dict(base_params)
                params.update(next_cursor)

                try:
                    payload = self._request_page_with_retry(
                        fetch_session,
                        base_url,
                        params,
                        cookie_snapshot,
                        cancel_event=cancel_event,
                    )
                    req_on_conn += 1
                except InterruptedError:
                    break
                except Exception:
                    if items:
                        # Return partial results collected so far instead of discarding everything.
                        break
                    raise

                if payload.get("code") not in (200, None):
                    raise RuntimeError(f"Chzzk API error {payload.get('code')}: {payload.get('message')}")

                content = payload.get("content") or {}
                batch = content.get("data") or []
                if not batch:
                    break

                new_in_page = 0
                below_min_count = 0
                older_count_in_page = 0
                for raw in batch:
                    normalized = normalize_live(raw)
                    lid = normalized["liveId"]
                    cid = normalized["channelId"]
                    if lid and lid in seen_ids:
                        continue
                    if cid and cid in seen_channels:
                        continue
                    if lid:
                        seen_ids.add(lid)
                    if cid:
                        seen_channels.add(cid)
                    new_in_page += 1

                    if sort_type == "LATEST":
                        open_ts = _parse_open_timestamp(normalized["openDate"])
                        if open_ts is not None and (ref_now - open_ts) > cutoff_seconds:
                            older_count_in_page += 1
                            continue
                        items.append(normalized)
                    else:
                        viewers = normalized["concurrentUserCount"]
                        if min_viewers is not None and min_viewers > 0 and viewers < min_viewers:
                            below_min_count += 1
                            continue
                        if max_viewers is not None and viewers > max_viewers:
                            continue
                        items.append(normalized)

                pages += 1
                if progress_cb:
                    progress_cb(pages, len(items))
                if partial_cb and (pages == 1 or pages % 2 == 0) and items:
                    partial_cb(list(items))

                if sort_type == "LATEST":
                    if older_count_in_page >= 3 or (new_in_page > 0 and older_count_in_page == new_in_page):
                        break
                elif (
                    min_viewers is not None
                    and min_viewers > 0
                    and (
                        below_min_count >= POPULAR_BELOW_MIN_STOP_COUNT
                        or (new_in_page > 0 and below_min_count == new_in_page)
                    )
                ):
                    break

                nxt = (content.get("page") or {}).get("next")
                if not nxt or not isinstance(nxt, dict) or new_in_page == 0:
                    break
                if sort_type == "POPULAR" and min_viewers is not None and min_viewers > 0:
                    try:
                        if int(nxt.get("concurrentUserCount") or 0) < (min_viewers - 1):
                            break
                    except (TypeError, ValueError):
                        pass
                next_cursor = nxt
        finally:
            fetch_session.close()

        return items

    @staticmethod
    def _merge_stream_batches(batches: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        seen_channels: set[str] = set()
        for batch in batches:
            for item in batch:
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
        merged.sort(
            key=lambda s: (
                -int(s.get("concurrentUserCount") or 0),
                -int(s.get("liveId") or 0),
            )
        )
        return merged

    def fetch_lives(
        self,
        *,
        talk_only: bool = False,
        category_type: str = "",
        category_id: str = "",
        min_viewers: int | None = None,
        max_viewers: int | None = None,
        max_uptime_minutes: int | None = None,
        now_ts: float | None = None,
        max_pages: int | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
        partial_cb: Callable[[list[dict[str, Any]]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch live streams via cursor pagination with Keep-Alive rotation and parallel viewer buckets."""
        if min_viewers is not None and max_viewers is not None and min_viewers > max_viewers:
            return []

        strategy = choose_fetch_strategy(min_viewers, max_viewers, max_uptime_minutes)
        sort_type = "LATEST" if strategy == "latest" else "POPULAR"

        cat_type = str(category_type or "").strip()
        cat_id = str(category_id or "").strip()
        if talk_only and not cat_id:
            cat_type = "ETC"
            cat_id = "talk"

        is_category = bool(cat_type and cat_id)
        if is_category:
            base_url = (
                f"https://api.chzzk.naver.com/service/v2/categories/"
                f"{quote(cat_type, safe='')}/{quote(cat_id, safe='')}/lives"
            )
            page_limit = max_pages or 60
        else:
            base_url = LIVES_URL
            page_limit = max_pages or 120

        span = None if max_viewers is None else (max_viewers - (min_viewers or 0))
        buckets = _compute_parallel_buckets(min_viewers, max_viewers)
        use_parallel = (
            strategy == "popular"
            and not is_category
            and max_pages is None
            and (span is None or span >= 25)
            and len(buckets) >= 2
        )

        if not use_parallel:
            return self._fetch_lives_single_slice(
                base_url=base_url,
                sort_type=sort_type,
                min_viewers=min_viewers,
                max_viewers=max_viewers,
                max_uptime_minutes=max_uptime_minutes,
                now_ts=now_ts,
                page_limit=page_limit,
                progress_cb=progress_cb,
                partial_cb=partial_cb,
                cancel_event=cancel_event,
            )

        agg_lock = threading.Lock()
        bucket_pages = [0] * len(buckets)
        bucket_counts = [0] * len(buckets)
        bucket_snapshots: list[list[dict[str, Any]]] = [[] for _ in buckets]
        last_partial_total_pages = 0

        def _run_bucket(b_idx: int, b_min: int | None, b_max: int | None) -> list[dict[str, Any]]:
            def _b_progress(p: int, c: int) -> None:
                if not progress_cb:
                    return
                with agg_lock:
                    bucket_pages[b_idx] = p
                    bucket_counts[b_idx] = c
                    progress_cb(sum(bucket_pages), sum(bucket_counts))

            def _b_partial(snapshot: list[dict[str, Any]]) -> None:
                nonlocal last_partial_total_pages
                if not partial_cb:
                    return
                merged_snap: list[dict[str, Any]] | None = None
                with agg_lock:
                    bucket_snapshots[b_idx] = snapshot
                    total_p = sum(bucket_pages)
                    if last_partial_total_pages == 0 or total_p - last_partial_total_pages >= 3:
                        last_partial_total_pages = max(1, total_p)
                        merged_snap = self._merge_stream_batches(bucket_snapshots)
                if merged_snap:
                    partial_cb(merged_snap)

            return self._fetch_lives_single_slice(
                base_url=base_url,
                sort_type="POPULAR",
                min_viewers=b_min,
                max_viewers=b_max,
                max_uptime_minutes=None,
                now_ts=now_ts,
                page_limit=page_limit,
                progress_cb=_b_progress,
                partial_cb=_b_partial if partial_cb else None,
                cancel_event=cancel_event,
            )

        results_by_bucket: list[list[dict[str, Any]]] = [[] for _ in buckets]
        first_error: Exception | None = None
        with ThreadPoolExecutor(max_workers=len(buckets)) as pool:
            future_map = {
                pool.submit(_run_bucket, idx, b_min, b_max): idx
                for idx, (b_min, b_max) in enumerate(buckets)
            }
            for fut in as_completed(future_map):
                idx = future_map[fut]
                try:
                    results_by_bucket[idx] = fut.result()
                except Exception as exc:
                    if first_error is None:
                        first_error = exc

        merged = self._merge_stream_batches(results_by_bucket)
        if not merged and first_error is not None and not (cancel_event and cancel_event.is_set()):
            raise first_error
        return merged

    @staticmethod
    def _extract_following_channel_ids(payload: Any) -> list[str]:
        if not isinstance(payload, dict):
            return []
        content = payload.get("content")
        if not isinstance(content, dict):
            return []
        rows = content.get("followingList")
        if not isinstance(rows, list):
            rows = content.get("data")
        if not isinstance(rows, list):
            rows = content.get("list")
        if not isinstance(rows, list):
            return []
        out: list[str] = []
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            ch = (
                entry.get("channel")
                if isinstance(entry.get("channel"), dict)
                else (entry.get("streamer") if isinstance(entry.get("streamer"), dict) else entry)
            )
            cid = str(entry.get("channelId") or (ch or {}).get("channelId") or "").strip()
            if cid:
                out.append(cid)
        return out

    def fetch_followed_channel_ids(self, max_pages: int = 30) -> dict[str, Any]:
        """Fetch all followed channel IDs for the currently logged-in account."""
        if not self.has_cookies():
            return {"ok": True, "loggedIn": False, "channelIds": []}
        with self._lock:
            cookie_snapshot = dict(self._cookies)
        if not cookie_snapshot:
            return {"ok": True, "loggedIn": False, "channelIds": []}

        collected: list[str] = []
        seen: set[str] = set()
        page_size = 500
        use_sort_param = True

        try:
            for page_idx in range(max(1, int(max_pages))):
                params: dict[str, Any] = {"size": page_size, "page": page_idx}
                if use_sort_param:
                    params["sortType"] = "FOLLOW"
                resp = self.session.get(
                    FOLLOWINGS_URL,
                    params=params,
                    cookies=cookie_snapshot,
                    timeout=self.timeout,
                )
                if resp.status_code == 400 and page_idx == 0:
                    for fallback_size, fallback_sort in ((50, True), (500, False), (50, False)):
                        fb_params: dict[str, Any] = {"size": fallback_size, "page": page_idx}
                        if fallback_sort:
                            fb_params["sortType"] = "FOLLOW"
                        resp = self.session.get(
                            FOLLOWINGS_URL,
                            params=fb_params,
                            cookies=cookie_snapshot,
                            timeout=self.timeout,
                        )
                        if resp.status_code != 400:
                            page_size = fallback_size
                            use_sort_param = fallback_sort
                            break
                if resp.status_code == 401:
                    return {"ok": True, "loggedIn": False, "channelIds": []}
                resp.raise_for_status()
                payload = resp.json() if getattr(resp, "text", "1") else {}
                if isinstance(payload, dict) and payload.get("code") == 401:
                    return {"ok": True, "loggedIn": False, "channelIds": []}
                ids = self._extract_following_channel_ids(payload)
                added_on_page = 0
                for cid in ids:
                    if cid not in seen:
                        seen.add(cid)
                        collected.append(cid)
                        added_on_page += 1

                content = payload.get("content") if isinstance(payload, dict) else {}
                total_count = None
                total_pages = None
                if isinstance(content, dict):
                    if content.get("totalCount") is not None:
                        try:
                            total_count = int(content.get("totalCount"))
                        except (TypeError, ValueError):
                            total_count = None
                    raw_tp = content.get("totalPage")
                    if raw_tp is None:
                        raw_tp = content.get("totalPages")
                    if raw_tp is not None:
                        try:
                            total_pages = int(raw_tp)
                        except (TypeError, ValueError):
                            total_pages = None
                if (
                    len(ids) == 0
                    or added_on_page == 0
                    or (total_count is not None and len(collected) >= total_count)
                    or (total_pages is not None and page_idx + 1 >= total_pages and len(ids) < page_size)
                    or (total_count is None and total_pages is None and len(ids) < page_size)
                ):
                    break

            # Union currently live followed channels (both endpoints as safety nets).
            for live_url, live_params in (
                (FOLLOWINGS_LIVE_URL, None),
                (FOLLOWINGS_LIVES_URL, {"sortType": "RECOMMEND"}),
            ):
                try:
                    live_resp = self.session.get(
                        live_url,
                        params=live_params,
                        cookies=cookie_snapshot,
                        timeout=self.timeout,
                    )
                    if live_resp.ok:
                        live_payload = live_resp.json()
                        for cid in self._extract_following_channel_ids(live_payload):
                            if cid not in seen:
                                seen.add(cid)
                                collected.append(cid)
                except Exception:
                    pass

            return {"ok": True, "loggedIn": True, "channelIds": collected}
        except Exception as exc:
            return {"ok": False, "loggedIn": self.has_cookies(), "channelIds": collected, "error": str(exc)}

    @classmethod
    def _extract_following_flag(cls, val: Any) -> bool | None:
        if isinstance(val, bool):
            return val
        if isinstance(val, dict):
            direct = val.get("following")
            if isinstance(direct, (bool, dict)):
                parsed = cls._extract_following_flag(direct)
                if parsed is not None:
                    return parsed
            personal = val.get("personalData")
            if isinstance(personal, dict):
                parsed = cls._extract_following_flag(personal.get("following"))
                if parsed is not None:
                    return parsed
            channel = val.get("channel")
            if isinstance(channel, dict):
                parsed = cls._extract_following_flag(channel)
                if parsed is not None:
                    return parsed
        return None

    @classmethod
    def _extract_notification_flag(cls, val: Any) -> bool | None:
        if isinstance(val, dict):
            direct = val.get("notification")
            if isinstance(direct, bool):
                return direct
            following = val.get("following")
            if isinstance(following, dict):
                parsed = cls._extract_notification_flag(following)
                if parsed is not None:
                    return parsed
            personal = val.get("personalData")
            if isinstance(personal, dict):
                parsed = cls._extract_notification_flag(personal)
                if parsed is not None:
                    return parsed
            channel = val.get("channel")
            if isinstance(channel, dict):
                parsed = cls._extract_notification_flag(channel)
                if parsed is not None:
                    return parsed
        return None

    def get_channel_follow_status(self, channel_id: str) -> dict[str, Any]:
        """Query whether the currently logged-in account follows channel_id."""
        cid = str(channel_id or "").strip()
        if not cid:
            return {"ok": False, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid, "error": "채널 ID가 비어 있습니다."}
        if not self.has_cookies():
            return {"ok": True, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid}

        with self._lock:
            cookie_snapshot = dict(self._cookies)
        if not cookie_snapshot:
            return {"ok": True, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid}

        encoded_cid = quote(cid, safe="")
        try:
            # Query /follow first (CHZZK's primary personalData source: content.channel.personalData.following.following).
            follow_resp = self.session.get(
                CHANNEL_FOLLOW_URL_TMPL.format(channel_id=encoded_cid),
                cookies=cookie_snapshot,
                timeout=self.timeout,
            )
            if follow_resp.status_code == 401:
                return {"ok": True, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid}
            if follow_resp.ok:
                f_payload = follow_resp.json() if getattr(follow_resp, "text", "1") else {}
                if isinstance(f_payload, dict) and f_payload.get("code") == 401:
                    return {"ok": True, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid}
                f_content = f_payload.get("content") if isinstance(f_payload, dict) else None
                flag = self._extract_following_flag(f_content)
                if flag is not None:
                    notif_flag = False if flag is False else self._extract_notification_flag(f_content)
                    return {"ok": True, "loggedIn": True, "following": flag, "known": True, "notification": notif_flag, "channelId": cid}

            resp = self.session.get(
                CHANNEL_INFO_URL_TMPL.format(channel_id=encoded_cid),
                cookies=cookie_snapshot,
                timeout=self.timeout,
            )
            if resp.status_code == 401:
                return {"ok": True, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid}
            if resp.ok:
                payload = resp.json() if getattr(resp, "text", "1") else {}
                if isinstance(payload, dict) and payload.get("code") == 401:
                    return {"ok": True, "loggedIn": False, "following": False, "known": False, "notification": None, "channelId": cid}
                content = payload.get("content") if isinstance(payload, dict) else {}
                flag = self._extract_following_flag(content)
                if flag is not None:
                    notif_flag = False if flag is False else self._extract_notification_flag(content)
                    return {"ok": True, "loggedIn": True, "following": flag, "known": True, "notification": notif_flag, "channelId": cid}
            elif resp.status_code not in (400, 404, 405):
                resp.raise_for_status()
            return {"ok": True, "loggedIn": True, "following": False, "known": False, "notification": None, "channelId": cid}
        except Exception as exc:
            return {"ok": False, "loggedIn": self.has_cookies(), "following": False, "known": False, "notification": None, "channelId": cid, "error": str(exc)}

    def set_channel_follow(self, channel_id: str, follow: bool) -> dict[str, Any]:
        """Follow (POST) or unfollow (DELETE) a channel using current auth cookies."""
        cid = str(channel_id or "").strip()
        want_follow = bool(follow)
        if not cid:
            return {"ok": False, "loggedIn": False, "following": False, "notification": None, "channelId": cid, "error": "채널 ID가 비어 있습니다."}
        if not self.has_cookies():
            return {"ok": False, "loggedIn": False, "following": False, "notification": None, "channelId": cid, "error": "로그인이 필요합니다."}

        with self._lock:
            cookie_snapshot = dict(self._cookies)
        if not cookie_snapshot:
            return {"ok": False, "loggedIn": False, "following": False, "notification": None, "channelId": cid, "error": "로그인이 필요합니다."}

        url = CHANNEL_FOLLOW_URL_TMPL.format(channel_id=quote(cid, safe=""))
        try:
            resp = (self.session.post if want_follow else self.session.delete)(
                url,
                cookies=cookie_snapshot,
                timeout=self.timeout,
            )
            if resp.status_code == 401:
                return {"ok": False, "loggedIn": False, "following": False, "notification": None, "channelId": cid, "error": "로그인이 만료되었거나 필요합니다."}
            resp.raise_for_status()
            notif_flag: bool | None = None if want_follow else False
            if resp.text and resp.text.strip():
                try:
                    data = resp.json()
                    if isinstance(data, dict) and data.get("code") not in (200, None):
                        return {
                            "ok": False,
                            "loggedIn": True,
                            "following": not want_follow,
                            "notification": None,
                            "channelId": cid,
                            "error": str(data.get("message") or f"API 오류 ({data.get('code')})"),
                        }
                    if want_follow and isinstance(data, dict):
                        extracted = self._extract_notification_flag(data.get("content"))
                        if isinstance(extracted, bool):
                            notif_flag = extracted
                except ValueError:
                    pass
            return {"ok": True, "loggedIn": True, "following": want_follow, "notification": notif_flag, "channelId": cid}
        except Exception as exc:
            return {"ok": False, "loggedIn": True, "following": not want_follow, "notification": None, "channelId": cid, "error": str(exc)}

    def set_channel_notification(self, channel_id: str, enabled: bool) -> dict[str, Any]:
        """Enable (PUT) or disable (DELETE) live notifications for a followed channel."""
        cid = str(channel_id or "").strip()
        want_enabled = bool(enabled)
        if not cid:
            return {"ok": False, "loggedIn": False, "notification": False, "channelId": cid, "error": "채널 ID가 비어 있습니다."}
        if not self.has_cookies():
            return {"ok": False, "loggedIn": False, "notification": False, "channelId": cid, "error": "로그인이 필요합니다."}

        with self._lock:
            cookie_snapshot = dict(self._cookies)
        if not cookie_snapshot:
            return {"ok": False, "loggedIn": False, "notification": False, "channelId": cid, "error": "로그인이 필요합니다."}

        url = CHANNEL_NOTIFICATION_URL_TMPL.format(channel_id=quote(cid, safe=""))
        try:
            resp = (self.session.put if want_enabled else self.session.delete)(
                url,
                cookies=cookie_snapshot,
                timeout=self.timeout,
            )
            if resp.status_code == 401:
                return {"ok": False, "loggedIn": False, "notification": False, "channelId": cid, "error": "로그인이 만료되었거나 필요합니다."}
            resp.raise_for_status()
            applied_notif: bool = want_enabled
            if resp.text and resp.text.strip():
                try:
                    data = resp.json()
                    if isinstance(data, dict) and data.get("code") not in (200, None):
                        return {
                            "ok": False,
                            "loggedIn": True,
                            "notification": not want_enabled,
                            "channelId": cid,
                            "error": str(data.get("message") or f"API 오류 ({data.get('code')})"),
                        }
                    if isinstance(data, dict):
                        extracted = self._extract_notification_flag(data.get("content"))
                        if isinstance(extracted, bool):
                            applied_notif = extracted
                except ValueError:
                    pass
            return {"ok": True, "loggedIn": True, "notification": applied_notif, "channelId": cid}
        except Exception as exc:
            return {"ok": False, "loggedIn": True, "notification": not want_enabled, "channelId": cid, "error": str(exc)}
