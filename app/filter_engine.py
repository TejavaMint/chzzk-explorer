"""Pure filtering and sorting engine for Chzzk live streams."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import random
from typing import Any, Iterable


KST = timezone(timedelta(hours=9))


INCLUDE_TAG_SETS: dict[str, tuple[str, ...]] = {
    "virtual": (
        "버튜버", "버츄얼", "vtuber", "버미육", "버추얼",
        "퍼리", "vcz", "live2d", "vrchat", "v", "버른살", "인외", "ai버튜버", "남자버츄얼", "버츄버",
        "3d버츄얼", "브이튜버", "vtube", "버튜브", "남버츄얼", "남자버튜버", "여자버츄얼",
        "신입버츄얼", "신입버튜버", "버츄얼스트리머", "버추얼유튜버",
    ),
    "cam": (
        "여캠", "남캠", "캠", "캠방", "캠소수자", "야방", "캠방송", "보이는라디오",
        "캠on", "신입여캠", "서든여캠", "이론상남캠", "여캠호소인", "엽캠", "보라",
    ),
}

EXCLUDE_TAG_SETS: dict[str, tuple[str, ...]] = {
    "male": (
        "남자", "남캠", "아저씨", "아재", "남성", "남자임", "여자아님", "테토남", "수컷",
        "남고딩", "남자버츄얼", "아재게이머", "에겐남", "포테토남",
        "버미육", "보이스체인저", "낭자애", "오토코노코",
        "남스", "남버츄얼", "남자버튜버", "남자스트리머", "남자입니다", "상남자",
        "아조씨", "동네형", "미소년", "느좋남", "목빻남", "옵진남", "멘헤라남",
        "보츄", "변조임", "수컷실격암컷타락",
    ),
    "female": (
        "여캠", "여자", "유부녀", "여고생", "여성", "뉴걸", "미소녀", "여성유저", "여자스트리머", "이모",
        "여스", "여스머", "여자버츄얼", "여성게이머", "신입여캠", "서든여캠", "상여자", "여자라고",
        "누나", "누님", "에겐녀", "돌싱녀", "겜잘녀", "롤대녀", "요조숙녀", "미녀", "여사친",
    ),
}


def _normalize_tag(tag: Any) -> str:
    return str(tag or "").strip().lstrip("#").lower()


def _normalize_tag_list(tags: Iterable[Any] | None) -> list[str]:
    if not tags:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        norm = _normalize_tag(raw)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


_NORM_INCLUDE_TAG_SETS: dict[str, frozenset[str]] = {
    k: frozenset(_normalize_tag_list(v)) for k, v in INCLUDE_TAG_SETS.items()
}
_NORM_EXCLUDE_TAG_SETS: dict[str, frozenset[str]] = {
    k: frozenset(_normalize_tag_list(v)) for k, v in EXCLUDE_TAG_SETS.items()
}

TAG_SET_ORDER: tuple[str, ...] = ("virtual", "cam", "male", "female", "custom")

PRESET_TAG_SETS: dict[str, tuple[str, ...]] = {
    "virtual": INCLUDE_TAG_SETS["virtual"],
    "cam": INCLUDE_TAG_SETS["cam"],
    "male": EXCLUDE_TAG_SETS["male"],
    "female": EXCLUDE_TAG_SETS["female"],
}

_NORM_PRESET_TAG_SETS: dict[str, frozenset[str]] = {
    k: frozenset(_normalize_tag_list(v)) for k, v in PRESET_TAG_SETS.items()
}

TAG_SET_METADATA: dict[str, dict[str, dict[str, Any]]] = {
    "include": {
        "virtual": {
            "title": "버츄얼 태그셋",
            "description": "버츄얼·버튜버·아바타 기반 방송을 모아볼 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하는 방송을 포함합니다.",
            "kind": "include",
            "tags": list(PRESET_TAG_SETS["virtual"]),
        },
        "cam": {
            "title": "캠방 태그셋",
            "description": "실캠·야방·보이는 라디오 등 캠 방송을 모아볼 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하는 방송을 포함합니다.",
            "kind": "include",
            "tags": list(PRESET_TAG_SETS["cam"]),
        },
        "male": {
            "title": "남성 태그셋",
            "description": "남성 스트리머·남캠·버미육 등 남성 관련 태그 방송을 모아볼 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하는 방송을 포함합니다.",
            "kind": "include",
            "tags": list(PRESET_TAG_SETS["male"]),
        },
        "female": {
            "title": "여성 태그셋",
            "description": "여성 스트리머·여캠 등 여성 관련 태그 방송을 모아볼 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하는 방송을 포함합니다.",
            "kind": "include",
            "tags": list(PRESET_TAG_SETS["female"]),
        },
        "custom": {
            "title": "포함 커스텀 태그셋",
            "description": "포함 '커스텀 태그 설정'에 직접 등록한 태그들을 하나로 묶어 적용합니다. 등록된 태그 중 하나라도 정확히 일치하는 방송을 포함합니다.",
            "kind": "include",
            "tags": [],
        },
    },
    "exclude": {
        "virtual": {
            "title": "버츄얼 태그셋",
            "description": "버츄얼·버튜버·아바타 기반 방송을 숨길 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하면 제외합니다.",
            "kind": "exclude",
            "tags": list(PRESET_TAG_SETS["virtual"]),
        },
        "cam": {
            "title": "캠방 태그셋",
            "description": "실캠·야방·보이는 라디오 등 캠 방송을 숨길 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하면 제외합니다.",
            "kind": "exclude",
            "tags": list(PRESET_TAG_SETS["cam"]),
        },
        "male": {
            "title": "남성 태그셋",
            "description": "남성 스트리머·버미육·보이스체인저 등 남성 관련 태그 방송을 숨길 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하면 제외합니다.",
            "kind": "exclude",
            "tags": list(PRESET_TAG_SETS["male"]),
        },
        "female": {
            "title": "여성 태그셋",
            "description": "여성 스트리머·여캠 등 여성 관련 태그 방송을 숨길 때 사용합니다. 아래 태그 중 하나라도 정확히 일치하면 제외합니다.",
            "kind": "exclude",
            "tags": list(PRESET_TAG_SETS["female"]),
        },
        "custom": {
            "title": "제외 커스텀 태그셋",
            "description": "제외 '커스텀 태그 설정'에 직접 등록한 태그들을 하나로 묶어 적용합니다. 등록된 태그 중 하나라도 정확히 일치하면 제외합니다.",
            "kind": "exclude",
            "tags": [],
        },
    },
}


def _is_talk_stream(stream: dict[str, Any]) -> bool:
    cat = str(stream.get("liveCategory") or "").strip().lower()
    cat_val = str(stream.get("liveCategoryValue") or "").strip().lower()
    return cat == "talk" or cat_val == "talk"


def _matches_category_norm(
    stream: dict[str, Any],
    ctype_lower: str,
    cid_lower: str,
    talk_only: bool,
) -> bool:
    if cid_lower:
        stream_cat = str(stream.get("liveCategory") or "").strip().lower()
        if stream_cat != cid_lower:
            return False
        stream_ctype = str(stream.get("categoryType") or "").strip().lower()
        if ctype_lower and stream_ctype and stream_ctype != ctype_lower:
            return False
        return True
    if talk_only:
        return _is_talk_stream(stream)
    return True


def _matches_category(
    stream: dict[str, Any],
    category_type: str,
    category_id: str,
    talk_only: bool,
) -> bool:
    cid = str(category_id or "").strip().lower()
    ctype = str(category_type or "").strip().lower()
    return _matches_category_norm(stream, ctype, cid, talk_only)


@lru_cache(maxsize=8192)
def _parse_open_timestamp(open_date: str) -> float:
    if not open_date:
        return 0.0
    raw = str(open_date).strip()[:19]
    if len(raw) >= 19:
        try:
            return datetime.fromisoformat(raw.replace(" ", "T", 1)).replace(tzinfo=KST).timestamp()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=KST).timestamp()
        except ValueError:
            continue
    return 0.0


def _stream_open_ts(stream: dict[str, Any]) -> float:
    cached = stream.get("openTimestamp")
    if isinstance(cached, (int, float)) and not isinstance(cached, bool) and cached > 0.0:
        return float(cached)
    return _parse_open_timestamp(str(stream.get("openDate") or ""))


@lru_cache(maxsize=8192)
def _parse_ymd_date(ymd: str) -> date | None:
    if len(ymd) != 10:
        return None
    try:
        return date.fromisoformat(ymd)
    except ValueError:
        return None


def apply_filters_and_sort(
    streams: list[dict[str, Any]],
    *,
    talk_only: bool = False,
    category_type: str = "",
    category_id: str = "",
    min_viewers: int | None = None,
    max_viewers: int | None = None,
    min_followers: int | None = None,
    max_followers: int | None = None,
    min_total_live_hours: int | None = None,
    max_total_live_hours: int | None = None,
    first_broadcast_min_days: int | None = None,
    first_broadcast_max_days: int | None = None,
    today_kst: date | None = None,
    uptime_min_minutes: int | None = None,
    uptime_max_minutes: int | None = None,
    now_ts: float | None = None,
    include_tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    include_tag_sets: list[str] | None = None,
    exclude_tag_sets: list[str] | None = None,
    include_mode: str = "or",
    blocked_channel_ids: set[str] | None = None,
    follow_filter: str = "all",
    followed_channel_ids: set[str] | None = None,
    search_query: str = "",
    sort_by: str = "popular",
    random_seed: int = 0,
) -> list[dict[str, Any]]:
    """Filter and sort live stream items according to user preferences."""
    if min_viewers is not None and max_viewers is not None and min_viewers > max_viewers:
        return []
    if min_followers is not None and max_followers is not None and min_followers > max_followers:
        return []
    if (
        min_total_live_hours is not None
        and max_total_live_hours is not None
        and min_total_live_hours > max_total_live_hours
    ):
        return []
    has_follower_filter = min_followers is not None or max_followers is not None
    has_total_hours_filter = min_total_live_hours is not None or max_total_live_hours is not None

    if (
        first_broadcast_min_days is not None
        and first_broadcast_max_days is not None
        and first_broadcast_min_days > first_broadcast_max_days
    ):
        return []
    has_fb_filter = first_broadcast_min_days is not None or first_broadcast_max_days is not None
    ref_today = (
        today_kst
        if today_kst is not None
        else (
            datetime.fromtimestamp(now_ts, tz=KST).date()
            if (has_fb_filter and now_ts is not None)
            else (datetime.now(KST).date() if has_fb_filter else date.today())
        )
    )

    if uptime_min_minutes is not None and uptime_max_minutes is not None and uptime_min_minutes > uptime_max_minutes:
        return []
    has_uptime_filter = uptime_min_minutes is not None or uptime_max_minutes is not None
    ref_now = (
        now_ts
        if (has_uptime_filter and now_ts is not None)
        else (datetime.now(KST).timestamp() if has_uptime_filter else 0.0)
    )

    inc_tags = _normalize_tag_list(include_tags)
    exc_tags = _normalize_tag_list(exclude_tags)
    inc_sets = list(dict.fromkeys(str(x) for x in (include_tag_sets or [])))
    exc_sets = list(dict.fromkeys(str(x) for x in (exclude_tag_sets or [])))

    inc_set_groups: list[frozenset[str]] = []
    for k in inc_sets:
        if k in _NORM_PRESET_TAG_SETS:
            inc_set_groups.append(_NORM_PRESET_TAG_SETS[k])
        elif k == "custom" and inc_tags:
            inc_set_groups.append(frozenset(inc_tags))

    exc_tag_set: set[str] = set()
    for k in exc_sets:
        if k in _NORM_PRESET_TAG_SETS:
            exc_tag_set.update(_NORM_PRESET_TAG_SETS[k])
        elif k == "custom":
            exc_tag_set.update(exc_tags)

    blocked = blocked_channel_ids or set()
    norm_follow_filter = follow_filter if follow_filter in ("following", "not_following") else "all"
    followed_set = followed_channel_ids
    cid_lower = str(category_id or "").strip().lower()
    ctype_lower = str(category_type or "").strip().lower()
    query = str(search_query or "").strip().lower()
    inc_mode = "and" if include_mode == "and" else "or"
    need_tags = bool(exc_tag_set or inc_set_groups or query)

    filtered: list[dict[str, Any]] = []
    for stream in streams:
        cid = str(stream.get("channelId") or "")
        if cid and cid in blocked:
            continue

        if norm_follow_filter == "following" and followed_set is not None:
            if not cid or cid not in followed_set:
                continue
        elif norm_follow_filter == "not_following" and followed_set is not None:
            if cid and cid in followed_set:
                continue

        if not _matches_category_norm(stream, ctype_lower, cid_lower, talk_only):
            continue

        viewers = int(stream.get("concurrentUserCount") or 0)
        if min_viewers is not None and viewers < min_viewers:
            continue
        if max_viewers is not None and viewers > max_viewers:
            continue

        if has_follower_filter:
            f_cnt = stream.get("followerCount")
            if not isinstance(f_cnt, (int, float)) or isinstance(f_cnt, bool):
                continue
            f_val = int(f_cnt)
            if min_followers is not None and f_val < min_followers:
                continue
            if max_followers is not None and f_val > max_followers:
                continue

        if has_total_hours_filter:
            t_hrs = stream.get("totalLiveHours")
            if not isinstance(t_hrs, (int, float)) or isinstance(t_hrs, bool):
                continue
            h_val = int(t_hrs)
            if min_total_live_hours is not None and h_val < min_total_live_hours:
                continue
            if max_total_live_hours is not None and h_val > max_total_live_hours:
                continue

        if has_fb_filter:
            fb_dt = _parse_ymd_date(str(stream.get("firstBroadcastDate") or "").strip()[:10])
            if fb_dt is None:
                continue
            day_count = max(1, (ref_today - fb_dt).days + 1)
            if first_broadcast_min_days is not None and day_count < first_broadcast_min_days:
                continue
            if first_broadcast_max_days is not None and day_count > first_broadcast_max_days:
                continue

        if has_uptime_filter:
            open_ts = _stream_open_ts(stream)
            if open_ts <= 0.0:
                continue
            uptime_mins = max(0, int((ref_now - open_ts) // 60))
            if uptime_min_minutes is not None and uptime_mins < uptime_min_minutes:
                continue
            if uptime_max_minutes is not None and uptime_mins > uptime_max_minutes:
                continue

        if need_tags:
            stream_tags = _normalize_tag_list(stream.get("tags") or [])
            stream_tag_set = set(stream_tags)

            # Exclude tagsets (including exclude custom tagset) take precedence over include tagsets.
            if exc_tag_set and not stream_tag_set.isdisjoint(exc_tag_set):
                continue

            if inc_set_groups:
                if inc_mode == "and":
                    if not all(not stream_tag_set.isdisjoint(group) for group in inc_set_groups):
                        continue
                else:
                    if not any(not stream_tag_set.isdisjoint(group) for group in inc_set_groups):
                        continue

            if query:
                title = str(stream.get("liveTitle") or "").lower()
                cname = str(stream.get("channelName") or "").lower()
                cat_val = str(stream.get("liveCategoryValue") or "").lower()
                if (
                    query not in title
                    and query not in cname
                    and query not in cat_val
                    and not any(query in st for st in stream_tags)
                ):
                    continue

        filtered.append(stream)

    if sort_by == "viewers_asc":
        filtered.sort(
            key=lambda s: (
                int(s.get("concurrentUserCount") or 0),
                -_stream_open_ts(s),
                -int(s.get("liveId") or 0),
            )
        )
    elif sort_by == "latest":
        filtered.sort(
            key=lambda s: (
                -_stream_open_ts(s),
                -int(s.get("liveId") or 0),
            )
        )
    elif sort_by == "oldest":
        def _oldest_key(s: dict[str, Any]) -> tuple[bool, float, int]:
            ts = _stream_open_ts(s)
            return (ts <= 0.0, ts, int(s.get("liveId") or 0))

        filtered.sort(key=_oldest_key)
    elif sort_by == "random":
        rng = random.Random(random_seed)
        rng.shuffle(filtered)
    else:
        # Default: "popular" (viewers descending)
        filtered.sort(
            key=lambda s: (
                -int(s.get("concurrentUserCount") or 0),
                -_stream_open_ts(s),
                -int(s.get("liveId") or 0),
            )
        )

    return filtered
