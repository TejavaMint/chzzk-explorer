"""Unit and API smoke tests for ChzzkExplorer."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chzzk_api import (
    KST,
    POPULAR_BELOW_MIN_STOP_COUNT,
    POPULAR_MAX_JUMP_BUFFER,
    UPTIME_FETCH_BUFFER_MINUTES,
    ChzzkApiClient,
    _compute_parallel_buckets,
    _parse_open_timestamp as api_parse_open_timestamp,
    choose_fetch_strategy,
    normalize_live,
)
from app.filter_engine import (
    EXCLUDE_TAG_SETS,
    INCLUDE_TAG_SETS,
    _parse_open_timestamp as filter_parse_open_timestamp,
    apply_filters_and_sort,
)
from app.live_pane_manager import (
    LIVE_AUDIO_PAN_JS,
    LIVE_AUTO_SETUP_JS,
    LIVE_CHAT_POPUP_CSS,
    LIVE_CHAT_RANKING_CSS,
    LIVE_FOLLOW_DETECT_JS,
    LIVE_INIT_DOCUMENT_JS,
    LIVE_LATENCY_MONITOR_JS,
    LivePaneManager,
    build_1080p_config_js,
    build_audio_pan_js,
    build_auto_setup_js,
    build_hide_chat_ranking_js,
    build_macos_ua_override_params,
    compute_physical_bounds,
    compute_slot_audio_pans,
    extract_live_channel_id,
    validate_slot_index,
)
from app.login_manager import NAVER_LOGIN_URL, extract_naver_cookies
from app.main import (
    APP_VERSION,
    GITHUB_RELEASES_PAGE_URL,
    Api,
    CACHE_SOFT_TTL_SECONDS,
    _extract_exe_from_command,
    _find_free_local_port,
    _query_assoc_executable,
    _resolve_windows_default_browser_exe,
    build_new_window_command,
    cache_covers,
    is_newer_version,
    merge_popular_cache_entries,
    parse_version_tuple,
)
from app.storage import AppStorage


def _make_sample_streams() -> list[dict]:
    return [
        {
            "liveId": 101,
            "liveTitle": "아침 저챗 소통방송",
            "concurrentUserCount": 120,
            "openDate": "2026-12-05 10:00:00",
            "adult": False,
            "tags": ["버튜버", "소통", "노래"],
            "liveCategory": "talk",
            "liveCategoryValue": "talk",
            "channelId": "ch_a",
            "channelName": "스트리머A",
            "firstBroadcastDate": "2026-12-05 10:00:00",
        },
        {
            "liveId": 102,
            "liveTitle": "롤 솔랭 달립니다",
            "concurrentUserCount": 1500,
            "openDate": "2026-12-05 12:30:00",
            "adult": False,
            "tags": ["리그오브레전드", "솔랭"],
            "liveCategory": "League_of_Legends",
            "liveCategoryValue": "리그 오브 레전드",
            "channelId": "ch_b",
            "channelName": "스트리머B",
            "firstBroadcastDate": "2024-06-15 18:00:00",
        },
        {
            "liveId": 103,
            "liveTitle": "심야 라디오 토크",
            "concurrentUserCount": 50,
            "openDate": "2026-12-05 14:00:00",
            "adult": True,
            "tags": ["ASMR", "버튜버_신입", "라디오"],
            "liveCategory": "talk",
            "liveCategoryValue": "talk",
            "channelId": "ch_c",
            "channelName": "스트리머C",
            "firstBroadcastDate": "2026-11-20 20:00:00",
        },
        {
            "liveId": 104,
            "liveTitle": "공포게임 도전",
            "concurrentUserCount": 300,
            "openDate": "2026-12-05 11:00:00",
            "adult": False,
            "tags": ["종합게임", "버튜버", "공포"],
            "liveCategory": "various_games",
            "liveCategoryValue": "종합 게임",
            "channelId": "ch_d",
            "channelName": "스트리머D",
            "firstBroadcastDate": "",
        },
    ]


class FilterEngineTests(unittest.TestCase):
    def test_viewer_bounds_inclusive_and_invalid_range(self) -> None:
        streams = _make_sample_streams()
        res = apply_filters_and_sort(streams, min_viewers=50, max_viewers=300)
        self.assertEqual([s["liveId"] for s in res], [104, 101, 103])

        only_min = apply_filters_and_sort(streams, min_viewers=300)
        self.assertEqual([s["liveId"] for s in only_min], [102, 104])

        only_max = apply_filters_and_sort(streams, max_viewers=120)
        self.assertEqual([s["liveId"] for s in only_max], [101, 103])

        invalid = apply_filters_and_sort(streams, min_viewers=500, max_viewers=100)
        self.assertEqual(invalid, [])

    def test_include_and_exclude_tags_modes(self) -> None:
        streams = _make_sample_streams()

        # Saved custom tags are inactive unless "custom" is active in include_tag_sets / exclude_tag_sets
        inactive_saved = apply_filters_and_sort(
            streams,
            include_tags=["버튜버"],
            exclude_tags=["노래"],
        )
        self.assertEqual({s["liveId"] for s in inactive_saved}, {101, 102, 103, 104})

        # Active custom include tagset: strict exact match + hash normalization (does NOT match "버튜버_신입")
        res_exact_custom = apply_filters_and_sort(
            streams,
            include_tags=["#버튜버", "솔랭"],
            include_tag_sets=["custom"],
        )
        self.assertEqual({s["liveId"] for s in res_exact_custom}, {101, 102, 104})

        # Exact match excludes "버튜버_신입"
        res_exact = apply_filters_and_sort(
            streams,
            include_tags=["버튜버"],
            include_tag_sets=["custom"],
        )
        self.assertEqual({s["liveId"] for s in res_exact}, {101, 104})

        # Exclude custom tagset takes precedence over include custom tagset (exact match)
        res_exclude = apply_filters_and_sort(
            streams,
            include_tags=["버튜버"],
            include_tag_sets=["custom"],
            exclude_tags=["노래"],
            exclude_tag_sets=["custom"],
        )
        self.assertEqual([s["liveId"] for s in res_exclude], [104])

        # Exclude exact: excluding "버튜버" leaves "버튜버_신입" untouched
        res_exclude_exact = apply_filters_and_sort(
            streams,
            exclude_tags=["버튜버"],
            exclude_tag_sets=["custom"],
        )
        self.assertEqual({s["liveId"] for s in res_exclude_exact}, {102, 103})

    def test_tag_sets_counts_exclusions_and_filtering(self) -> None:
        self.assertEqual(len(INCLUDE_TAG_SETS["virtual"]), 26)
        self.assertEqual(len(INCLUDE_TAG_SETS["cam"]), 15)
        self.assertEqual(len(EXCLUDE_TAG_SETS["male"]), 34)
        self.assertEqual(len(EXCLUDE_TAG_SETS["female"]), 27)

        for t in ("반버튜버", "캠츄얼", "버캠버"):
            self.assertNotIn(t, INCLUDE_TAG_SETS["virtual"])
        for t in ("반캠", "손캠", "가끔반캠", "캠츄얼", "버캠버"):
            self.assertNotIn(t, INCLUDE_TAG_SETS["cam"])
        for t in ("보첸아님", "ts당함"):
            self.assertNotIn(t, EXCLUDE_TAG_SETS["male"])
        for t in ("여목소리잘냄", "애기여목", "톰보이"):
            self.assertNotIn(t, EXCLUDE_TAG_SETS["female"])

        custom_streams = [
            {"liveId": 1, "concurrentUserCount": 10, "tags": ["버튜버", "공포"]},
            {"liveId": 2, "concurrentUserCount": 10, "tags": ["VTuber", "노래"]},
            {"liveId": 3, "concurrentUserCount": 10, "tags": ["반버튜버", "반캠", "손캠"]},
            {"liveId": 4, "concurrentUserCount": 10, "tags": ["캠방", "보라"]},
            {"liveId": 5, "concurrentUserCount": 10, "tags": ["버미육", "VTuber"]},
            {"liveId": 6, "concurrentUserCount": 10, "tags": ["여캠", "유부녀"]},
            {"liveId": 7, "concurrentUserCount": 10, "tags": ["보첸아님", "ts당함", "톰보이", "여목소리잘냄", "애기여목"]},
        ]

        # Include virtual tagset matches 1, 2, 5 (and NOT 3 because 반버튜버 is excluded)
        res_v = apply_filters_and_sort(custom_streams, include_tag_sets=["virtual"])
        self.assertEqual({s["liveId"] for s in res_v}, {1, 2, 5})

        # Include cam tagset matches 4, 6 (and NOT 3 because 반캠/손캠 are excluded)
        res_c = apply_filters_and_sort(custom_streams, include_tag_sets=["cam"])
        self.assertEqual({s["liveId"] for s in res_c}, {4, 6})

        # All 4 preset tagsets also work in BOTH directions (e.g. include male + exclude virtual)
        res_inc_m = apply_filters_and_sort(custom_streams, include_tag_sets=["male"])
        self.assertEqual([s["liveId"] for s in res_inc_m], [5])
        res_exc_v = apply_filters_and_sort(custom_streams, exclude_tag_sets=["virtual"])
        self.assertEqual({s["liveId"] for s in res_exc_v}, {3, 4, 6, 7})

        # Custom tagset combined with preset tagset (OR semantics across tagsets)
        res_or = apply_filters_and_sort(
            custom_streams,
            include_tag_sets=["virtual", "custom"],
            include_tags=["보라"],
        )
        self.assertEqual({s["liveId"] for s in res_or}, {1, 2, 4, 5})

        # Empty custom tagset active does not block streams
        res_empty_custom = apply_filters_and_sort(custom_streams, include_tag_sets=["custom"], include_tags=[])
        self.assertEqual({s["liveId"] for s in res_empty_custom}, {1, 2, 3, 4, 5, 6, 7})

        # Separate include vs exclude custom tags: exclude custom takes strict precedence
        res_sep = apply_filters_and_sort(
            custom_streams,
            include_tag_sets=["custom"],
            include_tags=["버튜버", "VTuber"],
            exclude_tag_sets=["custom"],
            exclude_tags=["버미육"],
        )
        self.assertEqual({s["liveId"] for s in res_sep}, {1, 2})

        # Exclude male tagset removes 5 (버미육), leaves 7 (보첸아님/ts당함 not in set)
        res_exc_m = apply_filters_and_sort(
            custom_streams,
            include_tag_sets=["virtual"],
            exclude_tag_sets=["male"],
        )
        self.assertEqual({s["liveId"] for s in res_exc_m}, {1, 2})

        # Exclude female tagset removes 6 (여캠/유부녀), leaves 7 (톰보이/여목소리잘냄/애기여목 not in set)
        res_exc_f = apply_filters_and_sort(custom_streams, exclude_tag_sets=["female"])
        self.assertEqual({s["liveId"] for s in res_exc_f}, {1, 2, 3, 4, 5, 7})

    def test_talk_only_and_blocked_channels(self) -> None:
        streams = _make_sample_streams()
        res = apply_filters_and_sort(
            streams,
            talk_only=True,
            blocked_channel_ids={"ch_c"},
        )
        self.assertEqual([s["liveId"] for s in res], [101])

    def test_sort_modes(self) -> None:
        streams = _make_sample_streams()
        pop = apply_filters_and_sort(streams, sort_by="popular")
        self.assertEqual([s["liveId"] for s in pop], [102, 104, 101, 103])

        asc = apply_filters_and_sort(streams, sort_by="viewers_asc")
        self.assertEqual([s["liveId"] for s in asc], [103, 101, 104, 102])

        latest = apply_filters_and_sort(streams, sort_by="latest")
        self.assertEqual([s["liveId"] for s in latest], [103, 102, 104, 101])

        oldest = apply_filters_and_sort(streams, sort_by="oldest")
        self.assertEqual([s["liveId"] for s in oldest], [101, 104, 102, 103])

        streams_with_missing = streams + [
            {
                "liveId": 105,
                "liveTitle": "시작시간 없음",
                "concurrentUserCount": 10,
                "openDate": "",
                "adult": False,
                "tags": [],
                "liveCategory": "talk",
                "liveCategoryValue": "talk",
                "channelId": "ch_e",
                "channelName": "스트리머E",
                "firstBroadcastDate": "",
            }
        ]
        oldest_missing_last = apply_filters_and_sort(streams_with_missing, sort_by="oldest")
        self.assertEqual([s["liveId"] for s in oldest_missing_last], [101, 104, 102, 103, 105])

        r1 = apply_filters_and_sort(streams, sort_by="random", random_seed=42)
        r2 = apply_filters_and_sort(streams, sort_by="random", random_seed=42)
        self.assertEqual([s["liveId"] for s in r1], [s["liveId"] for s in r2])
        self.assertEqual({s["liveId"] for s in r1}, {101, 102, 103, 104})

    def test_first_broadcast_date_filter(self) -> None:
        streams = _make_sample_streams()
        # With today_kst = 2026-12-05:
        # 101 (2026-12-05) -> 1일차
        # 103 (2026-11-20) -> 16일차
        # 102 (2024-06-15) -> 904일차
        # 104 ("") -> excluded when filter active
        ref_today = date(2026, 12, 5)

        min_10 = apply_filters_and_sort(streams, first_broadcast_min_days=10, today_kst=ref_today)
        self.assertEqual({s["liveId"] for s in min_10}, {102, 103})

        max_30 = apply_filters_and_sort(streams, first_broadcast_max_days=30, today_kst=ref_today)
        self.assertEqual({s["liveId"] for s in max_30}, {101, 103})

        day_one = apply_filters_and_sort(
            streams,
            first_broadcast_min_days=1,
            first_broadcast_max_days=1,
            today_kst=ref_today,
        )
        self.assertEqual([s["liveId"] for s in day_one], [101])

        inverted = apply_filters_and_sort(
            streams,
            first_broadcast_min_days=30,
            first_broadcast_max_days=7,
            today_kst=ref_today,
        )
        self.assertEqual(inverted, [])

    def test_uptime_filter(self) -> None:
        from datetime import datetime

        now_ts = datetime(2026, 12, 5, 14, 30, 0, tzinfo=KST).timestamp()
        streams = _make_sample_streams()
        # Uptimes at 14:30:00 -> 103(14:00)=30m, 102(12:30)=120m, 104(11:00)=210m, 101(10:00)=270m
        max_30 = apply_filters_and_sort(streams, uptime_max_minutes=30, now_ts=now_ts)
        self.assertEqual([s["liveId"] for s in max_30], [103])

        windowed = apply_filters_and_sort(
            streams,
            uptime_min_minutes=120,
            uptime_max_minutes=210,
            now_ts=now_ts,
        )
        self.assertEqual({s["liveId"] for s in windowed}, {102, 104})

        inverted = apply_filters_and_sort(
            streams,
            uptime_min_minutes=60,
            uptime_max_minutes=30,
            now_ts=now_ts,
        )
        self.assertEqual(inverted, [])

        missing_open = streams + [
            {
                "liveId": 106,
                "concurrentUserCount": 10,
                "openDate": "",
                "channelId": "ch_f",
            }
        ]
        excluded_missing = apply_filters_and_sort(missing_open, uptime_min_minutes=0, now_ts=now_ts)
        self.assertNotIn(106, {s["liveId"] for s in excluded_missing})


class NormalizeAndStorageTests(unittest.TestCase):
    def test_normalize_live_thumbnails_and_adult(self) -> None:
        adult_item = {
            "liveId": 201,
            "liveTitle": "성인 방송",
            "liveImageUrl": None,
            "defaultThumbnailImageUrl": None,
            "concurrentUserCount": 77,
            "openDate": "2026-12-05 13:00:00",
            "adult": True,
            "tags": ["19"],
            "liveCategory": "talk",
            "liveCategoryValue": "talk",
            "channel": {
                "channelId": "abc123",
                "channelName": "테스트",
                "firstBroadcastDate": "2025-01-27 18:30:28",
            },
        }
        norm_adult = normalize_live(adult_item)
        self.assertTrue(norm_adult["adultThumbnailHidden"])
        self.assertEqual(norm_adult["thumbnailUrl"], "")
        self.assertEqual(norm_adult["firstBroadcastDate"], "2025-01-27 18:30:28")
        self.assertEqual(norm_adult["liveUrl"], "https://chzzk.naver.com/live/abc123")

        normal_item = {
            "liveId": 202,
            "liveTitle": "일반 방송",
            "liveImageUrl": "https://example.com/image_{type}.jpg",
            "defaultThumbnailImageUrl": "https://example.com/default.jpg",
            "concurrentUserCount": 10,
            "adult": False,
            "channel": {"channelId": "xyz789", "channelName": "유저"},
        }
        norm_normal = normalize_live(normal_item)
        self.assertFalse(norm_normal["adultThumbnailHidden"])
        self.assertEqual(norm_normal["thumbnailUrl"], "https://example.com/image_480.jpg")

    def test_storage_persistence_and_dpapi_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            s0 = AppStorage(config_path=cfg)
            self.assertEqual(s0.get_filters()["include_tag_sets"], [])
            self.assertEqual(s0.get_filters()["exclude_tag_sets"], [])
            self.assertEqual(s0.get_filters()["uptime_preset"], "")
            self.assertIsNone(s0.get_filters()["uptime_min_minutes"])
            self.assertIsNone(s0.get_filters()["uptime_max_minutes"])
            self.assertEqual(s0.get_filters()["auto_refresh_seconds"], 60)
            self.assertTrue(s0.get_filters()["auto_refresh_skip_random"])
            self.assertNotIn("tag_match_mode", s0.get_filters())
            self.assertNotIn("include_tag_match_mode", s0.get_filters())
            self.assertNotIn("exclude_tag_match_mode", s0.get_filters())

            s1 = AppStorage(config_path=cfg)
            s1.set_filters(
                {
                    "min_viewers": 10,
                    "max_viewers": 500,
                    "talk_only": True,
                    "include_tags": ["버튜버"],
                    "include_tag_sets": ["virtual", "male", "custom", "invalid_key", "cam", "virtual"],
                    "exclude_tag_sets": ["virtual", "male", "female", "custom", "unknown"],
                    "sort_by": "oldest",
                    "first_broadcast_min_days": 3,
                    "first_broadcast_max_days": 30,
                    "uptime_preset": "30m",
                    "uptime_min_minutes": 0,
                    "uptime_max_minutes": 30,
                    "auto_refresh_enabled": True,
                    "auto_refresh_seconds": 15,
                    "auto_refresh_skip_random": False,
                }
            )
            s1.add_blocked_channel({"channelId": "ch_x", "channelName": "차단채널", "blockedAt": "2026-12-05 14:00"})
            s1.save_auth_cookies("secret_aut_val", "secret_ses_val")

            raw_text = cfg.read_text(encoding="utf-8")
            self.assertNotIn("secret_aut_val", raw_text)
            self.assertNotIn("secret_ses_val", raw_text)

            s2 = AppStorage(config_path=cfg)
            self.assertTrue(s2.get_filters()["talk_only"])
            self.assertEqual(s2.get_filters()["min_viewers"], 10)
            self.assertEqual(s2.get_filters()["include_tag_sets"], ["virtual", "male", "custom", "cam"])
            self.assertEqual(s2.get_filters()["exclude_tag_sets"], ["virtual", "male", "female", "custom"])
            self.assertEqual(s2.get_filters()["sort_by"], "oldest")
            self.assertEqual(s2.get_filters()["first_broadcast_min_days"], 3)
            self.assertEqual(s2.get_filters()["first_broadcast_max_days"], 30)
            self.assertEqual(s2.get_filters()["uptime_preset"], "30m")
            self.assertEqual(s2.get_filters()["uptime_min_minutes"], 0)
            self.assertEqual(s2.get_filters()["uptime_max_minutes"], 30)
            self.assertTrue(s2.get_filters()["auto_refresh_enabled"])
            self.assertEqual(s2.get_filters()["auto_refresh_seconds"], 15)
            self.assertFalse(s2.get_filters()["auto_refresh_skip_random"])

            # Verify legacy auto_refresh_minutes migrates to auto_refresh_seconds
            s2.set_filters({"auto_refresh_minutes": 10})
            self.assertEqual(s2.get_filters()["auto_refresh_seconds"], 600)
            self.assertIn("ch_x", s2.get_blocked_channels())
            self.assertEqual(
                s2.load_auth_cookies(),
                {"NID_AUT": "secret_aut_val", "NID_SES": "secret_ses_val"},
            )

    def test_storage_concurrent_saves_thread_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            storage = AppStorage(config_path=cfg)
            errors: list[Exception] = []
            barrier = threading.Barrier(10)

            def _worker(tid: int) -> None:
                try:
                    barrier.wait(timeout=5)
                    for step in range(20):
                        storage.set_filters(
                            {
                                "min_viewers": tid * 10 + step,
                                "max_viewers": 1000,
                                "talk_only": bool((tid + step) % 2),
                            }
                        )
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            reloaded = AppStorage(config_path=cfg)
            self.assertEqual(reloaded.get_filters()["max_viewers"], 1000)

    def test_first_broadcast_days_upgrade_resets_legacy_date_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            cfg.write_text(
                json.dumps(
                    {
                        "filters": {
                            "min_viewers": 10,
                            "first_broadcast_preset": "month",
                            "first_broadcast_min_preset": "2months",
                            "first_broadcast_max_preset": "today",
                            "first_broadcast_detail": True,
                            "first_broadcast_start": "2026-10-01",
                            "first_broadcast_end": "2026-12-05",
                            "first_broadcast_end_tracks_today": True,
                        }
                    }
                ),
                encoding="utf-8",
            )
            storage = AppStorage(config_path=cfg)
            loaded = storage.get_filters()
            self.assertEqual(loaded["min_viewers"], 10)
            self.assertIsNone(loaded["first_broadcast_min_days"])
            self.assertIsNone(loaded["first_broadcast_max_days"])
            self.assertNotIn("first_broadcast_start", loaded)
            self.assertNotIn("first_broadcast_min_preset", loaded)

    def test_extract_naver_cookies_from_simple_cookie(self) -> None:
        c1 = SimpleCookie()
        c1["NID_AUT"] = "aut_token_123"
        c1["NID_AUT"]["httponly"] = True
        c2 = SimpleCookie()
        c2["NID_SES"] = "ses_token_456"
        c2["NID_SES"]["httponly"] = True
        c3 = SimpleCookie()
        c3["OTHER"] = "ignored"

        extracted = extract_naver_cookies([c1, c2, c3])
        self.assertEqual(extracted, {"NID_AUT": "aut_token_123", "NID_SES": "ses_token_456"})

    def test_cache_covers_ranges(self) -> None:
        self.assertFalse(cache_covers({"fetched": False, "covered_min": None, "covered_max": None}, None, None))

        full = {"fetched": True, "covered_min": None, "covered_max": None}
        self.assertTrue(cache_covers(full, None, None))
        self.assertTrue(cache_covers(full, 3, 10))

        zero_to_fifty = {"fetched": True, "covered_min": 0, "covered_max": 50}
        self.assertTrue(cache_covers(zero_to_fifty, None, 50))
        self.assertTrue(cache_covers(zero_to_fifty, 3, 10))
        self.assertFalse(cache_covers(zero_to_fifty, 3, 100))
        self.assertFalse(cache_covers(zero_to_fifty, 3, None))

        sliced = {"fetched": True, "covered_min": 10, "covered_max": 100}
        self.assertTrue(cache_covers(sliced, 10, 100))
        self.assertTrue(cache_covers(sliced, 20, 50))
        self.assertFalse(cache_covers(sliced, 5, 50))
        self.assertFalse(cache_covers(sliced, None, 50))
        self.assertFalse(cache_covers(sliced, 20, 120))
        self.assertFalse(cache_covers(sliced, 20, None))

        uptime_sliced = {"fetched": True, "covered_min": None, "covered_max": None, "covered_max_uptime": 30}
        self.assertTrue(cache_covers(uptime_sliced, 0, None, 5))
        self.assertTrue(cache_covers(uptime_sliced, 10, 50, 30))
        self.assertFalse(cache_covers(uptime_sliced, 0, None, 60))
        self.assertFalse(cache_covers(uptime_sliced, 0, None, None))
        self.assertTrue(cache_covers(full, 0, None, 30))
        self.assertTrue(cache_covers(full, 0, None, None))

    def test_choose_fetch_strategy_and_latest_uptime_early_stop(self) -> None:
        self.assertEqual(choose_fetch_strategy(None, None, None), "popular")
        self.assertEqual(choose_fetch_strategy(0, None, 30), "latest")
        self.assertEqual(choose_fetch_strategy(50, 100, 15), "latest")
        self.assertEqual(choose_fetch_strategy(100, None, 30), "popular")
        self.assertEqual(choose_fetch_strategy(100, None, 10), "latest")
        self.assertEqual(choose_fetch_strategy(30, None, 240), "popular")
        self.assertEqual(choose_fetch_strategy(0, 50, 240), "popular")
        self.assertEqual(choose_fetch_strategy(0, None, 240), "latest")

        now_dt = datetime(2026, 12, 5, 20, 0, 0, tzinfo=KST)
        now_ts = now_dt.timestamp()

        def _raw_item(lid: int, minutes_ago: int, viewers: int, cat: str = "GAME") -> dict:
            opened = (now_dt - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")
            return {
                "liveId": lid,
                "liveTitle": f"live-{lid}",
                "concurrentUserCount": viewers,
                "openDate": opened,
                "adult": False,
                "tags": [],
                "categoryType": "GAME" if cat != "talk" else "ETC",
                "liveCategory": cat,
                "liveCategoryValue": cat,
                "channel": {"channelId": f"ch_{lid}", "channelName": f"st_{lid}", "firstBroadcastDate": "2026-01-01 00:00:00"},
            }

        pages = {
            None: {
                "code": 200,
                "content": {
                    "data": [
                        _raw_item(1, 2, 5),
                        _raw_item(2, 8, 2000),
                        _raw_item(3, 12, 50),
                    ],
                    "page": {"next": {"liveId": 3, "concurrentUserCount": 50}},
                },
            },
            3: {
                "code": 200,
                "content": {
                    "data": [
                        _raw_item(4, 13, 12),
                        _raw_item(5, 10 + UPTIME_FETCH_BUFFER_MINUTES + 1, 8),
                        _raw_item(6, 10 + UPTIME_FETCH_BUFFER_MINUTES + 2, 9),
                        _raw_item(7, 10 + UPTIME_FETCH_BUFFER_MINUTES + 5, 1),
                    ],
                    "page": {"next": {"liveId": 7, "concurrentUserCount": 1}},
                },
            },
            7: {
                "code": 200,
                "content": {
                    "data": [_raw_item(8, 30, 100)],
                    "page": {"next": None},
                },
            },
        }

        for talk_flag in (False, True):
            client = ChzzkApiClient(timeout=5.0)
            recorded_calls: list[tuple[str, dict]] = []

            def _mock_req(_sess, url, params, _cookies, cancel_event=None):
                recorded_calls.append((url, dict(params)))
                cursor_lid = params.get("liveId")
                return pages[cursor_lid]

            client._request_page_with_retry = _mock_req  # type: ignore[method-assign]
            fetched = client.fetch_lives(
                talk_only=talk_flag,
                min_viewers=10,
                max_viewers=100,
                max_uptime_minutes=10,
                now_ts=now_ts,
            )

            # Stops after page 2 because >=3 items crossed max_uptime + buffer; page 3 is never fetched
            self.assertEqual(len(recorded_calls), 2)
            self.assertEqual(recorded_calls[0][1].get("sortType"), "LATEST")
            self.assertNotIn("liveId", recorded_calls[0][1])
            self.assertEqual(recorded_calls[1][1].get("liveId"), 3)
            # Preserves streams across all viewer counts within the cutoff window (liveId 1..4)
            self.assertEqual([x["liveId"] for x in fetched], [1, 2, 3, 4])

    def test_settings_persistence_and_browser_launch_helpers(self) -> None:
        self.assertEqual(APP_VERSION, "v1.12")
        free_port = _find_free_local_port()
        self.assertTrue(1 <= free_port <= 65535)
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            s = AppStorage(config_path=cfg)
            self.assertEqual(
                s.get_settings(),
                {
                    "link_open_mode": "existing",
                    "sidebar_collapsed": False,
                    "collapsed_filter_sections": [],
                    "theme": "dark",
                    "accent_color": "green",
                    "auto_check_update": False,
                    "live_layout_mode": "auto",
                    "live_slot_count": 2,
                    "live_audio_stereo_split": False,
                    "live_1080p_mode": "auto",
                    "latency_correction_mode": "instant",
                    "latency_smooth_speed": 1.1,
                    "auto_latency_enabled": False,
                    "latency_min_buffer_sec": 2.0,
                    "auto_disable_follow_notification": False,
                    "hide_chat_ranking": False,
                    "block_filter_enabled": True,
                },
            )

            updated = s.set_settings(
                {
                    "link_open_mode": "new_window",
                    "sidebar_collapsed": True,
                    "collapsed_filter_sections": ["uptime"],
                    "theme": "light",
                    "accent_color": "violet",
                    "auto_check_update": True,
                    "live_layout_mode": "vertical",
                    "live_slot_count": 3,
                    "live_audio_stereo_split": True,
                    "live_1080p_mode": "m3u8_rewrite",
                    "latency_correction_mode": "smooth",
                    "latency_smooth_speed": 1.35,
                    "auto_latency_enabled": True,
                    "latency_min_buffer_sec": 3.0,
                    "auto_disable_follow_notification": True,
                    "hide_chat_ranking": True,
                    "block_filter_enabled": False,
                }
            )
            self.assertEqual(
                updated,
                {
                    "link_open_mode": "new_window",
                    "sidebar_collapsed": True,
                    "collapsed_filter_sections": ["uptime"],
                    "theme": "light",
                    "accent_color": "violet",
                    "auto_check_update": True,
                    "live_layout_mode": "vertical",
                    "live_slot_count": 3,
                    "live_audio_stereo_split": True,
                    "live_1080p_mode": "m3u8_rewrite",
                    "latency_correction_mode": "smooth",
                    "latency_smooth_speed": 1.35,
                    "auto_latency_enabled": True,
                    "latency_min_buffer_sec": 3.0,
                    "auto_disable_follow_notification": True,
                    "hide_chat_ranking": True,
                    "block_filter_enabled": False,
                },
            )

            # Partial update normalizes invalid values back to defaults/clamped bounds while preserving other keys
            partial = s.set_settings(
                {
                    "link_open_mode": "invalid_value",
                    "theme": "sepia",
                    "accent_color": "neon",
                    "live_1080p_mode": "invalid_mode",
                    "latency_correction_mode": "turbo",
                    "latency_smooth_speed": 3.0,
                    "latency_min_buffer_sec": 0.2,
                }
            )
            self.assertEqual(
                partial,
                {
                    "link_open_mode": "existing",
                    "sidebar_collapsed": True,
                    "collapsed_filter_sections": ["uptime"],
                    "theme": "dark",
                    "accent_color": "green",
                    "auto_check_update": True,
                    "live_layout_mode": "vertical",
                    "live_slot_count": 3,
                    "live_audio_stereo_split": True,
                    "live_1080p_mode": "auto",
                    "latency_correction_mode": "instant",
                    "latency_smooth_speed": 1.5,
                    "auto_latency_enabled": True,
                    "latency_min_buffer_sec": 1.0,
                    "auto_disable_follow_notification": True,
                    "hide_chat_ranking": True,
                    "block_filter_enabled": False,
                },
            )

            s.set_settings({"link_open_mode": "new_window", "theme": "light", "accent_color": "blue"})
            # Resetting filters must not alter settings
            s.set_filters({"min_viewers": 0})
            s_reloaded = AppStorage(config_path=cfg)
            self.assertEqual(
                s_reloaded.get_settings(),
                {
                    "link_open_mode": "new_window",
                    "sidebar_collapsed": True,
                    "collapsed_filter_sections": ["uptime"],
                    "theme": "light",
                    "accent_color": "blue",
                    "auto_check_update": True,
                    "live_layout_mode": "vertical",
                    "live_slot_count": 3,
                    "live_audio_stereo_split": True,
                    "live_1080p_mode": "auto",
                    "latency_correction_mode": "instant",
                    "latency_smooth_speed": 1.5,
                    "auto_latency_enabled": True,
                    "latency_min_buffer_sec": 1.0,
                    "auto_disable_follow_notification": True,
                    "hide_chat_ranking": True,
                    "block_filter_enabled": False,
                },
            )

        edge_cmd = '"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" --single-argument %1'
        self.assertEqual(
            _extract_exe_from_command(edge_cmd),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        )
        unquoted_cmd = r"C:\Apps\Browser\chrome.exe -- %1"
        self.assertEqual(_extract_exe_from_command(unquoted_cmd), r"C:\Apps\Browser\chrome.exe")
        self.assertIsNone(_extract_exe_from_command(""))

        self.assertEqual(
            build_new_window_command(r"C:\Program Files\Google\Chrome\Application\chrome.exe", "https://example.com"),
            [r"C:\Program Files\Google\Chrome\Application\chrome.exe", "--new-window", "https://example.com"],
        )
        self.assertEqual(
            build_new_window_command(r"C:\Program Files\Mozilla Firefox\firefox.exe", "https://example.com"),
            [r"C:\Program Files\Mozilla Firefox\firefox.exe", "-new-window", "https://example.com"],
        )

        if sys.platform == "win32":
            resolved = _resolve_windows_default_browser_exe()
            self.assertIsNotNone(resolved)
            self.assertTrue(Path(resolved).is_file())
            assoc_https = _query_assoc_executable("https")
            if assoc_https:
                self.assertEqual(Path(resolved), Path(assoc_https))

    def test_category_filter_storage_and_url_encoding(self) -> None:
        streams = [
            {
                "liveId": 1,
                "channelId": "c1",
                "channelName": "스트리머1",
                "liveTitle": "게임 방송",
                "categoryType": "GAME",
                "liveCategory": "GrandChase Classic",
                "liveCategoryValue": "그랜드체이스 클래식",
                "tags": [],
                "concurrentUserCount": 25,
                "openDateTs": 1000,
                "channelCreatedTs": None,
            },
            {
                "liveId": 2,
                "channelId": "c2",
                "channelName": "스트리머2",
                "liveTitle": "수다",
                "categoryType": "ETC",
                "liveCategory": "talk",
                "liveCategoryValue": "talk",
                "tags": [],
                "concurrentUserCount": 50,
                "openDateTs": 2000,
                "channelCreatedTs": None,
            },
            {
                "liveId": 3,
                "channelId": "c3",
                "channelName": "스트리머3",
                "liveTitle": "리썰",
                "categoryType": "GAME",
                "liveCategory": "Lethal_Company",
                "liveCategoryValue": "리썰 컴퍼니",
                "tags": [],
                "concurrentUserCount": 15,
                "openDateTs": 3000,
                "channelCreatedTs": None,
            },
        ]
        gc_only = apply_filters_and_sort(
            streams,
            category_type="GAME",
            category_id="GrandChase Classic",
            sort_by="popular",
        )
        self.assertEqual([s["liveId"] for s in gc_only], [1])

        id_only = apply_filters_and_sort(
            streams,
            category_type="",
            category_id="lethal_company",
            sort_by="popular",
        )
        self.assertEqual([s["liveId"] for s in id_only], [3])

        talk_filtered = apply_filters_and_sort(streams, talk_only=True, sort_by="popular")
        self.assertEqual([s["liveId"] for s in talk_filtered], [2])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            s = AppStorage(config_path=cfg)
            defaults = s.get_filters()
            self.assertEqual(defaults["category_type"], "")
            self.assertEqual(defaults["category_id"], "")
            self.assertEqual(defaults["category_value"], "")
            self.assertIs(defaults["auto_refresh_pause_on_scroll"], True)

            for preset in ("120m", "180m", "360m"):
                saved = s.set_filters(
                    {
                        "category_type": "GAME",
                        "category_id": "Lethal_Company",
                        "category_value": "리썰 컴퍼니",
                        "talk_only": False,
                        "auto_refresh_pause_on_scroll": False,
                        "uptime_preset": preset,
                    }
                )
                self.assertEqual(saved["uptime_preset"], preset)
                self.assertEqual(saved["category_type"], "GAME")
                self.assertEqual(saved["category_id"], "Lethal_Company")
                self.assertEqual(saved["category_value"], "리썰 컴퍼니")
                self.assertIs(saved["auto_refresh_pause_on_scroll"], False)

            legacy_cfg = Path(tmpdir) / "legacy.json"
            legacy_cfg.write_text(
                json.dumps({"filters": {"talk_only": True}}),
                encoding="utf-8",
            )
            migrated = AppStorage(config_path=legacy_cfg).get_filters()
            self.assertTrue(migrated["talk_only"])
            self.assertEqual(migrated["category_type"], "ETC")
            self.assertEqual(migrated["category_id"], "talk")
            self.assertEqual(migrated["category_value"], "talk")

        client = ChzzkApiClient(timeout=5.0)
        recorded_urls: list[str] = []

        def _mock_cat_lives(_sess, url, params, _cookies, cancel_event=None):
            recorded_urls.append(url)
            return {
                "code": 200,
                "content": {
                    "data": [
                        {
                            "liveId": 99,
                            "liveTitle": "그체 방송",
                            "concurrentUserCount": 12,
                            "categoryType": "GAME",
                            "liveCategory": "GrandChase Classic",
                            "liveCategoryValue": "그랜드체이스 클래식",
                            "tags": [],
                            "openDate": "2026-12-05 12:00:00",
                            "channel": {"channelId": "ch_gc", "channelName": "유저"},
                        }
                    ],
                    "page": {"next": None},
                },
            }

        client._request_page_with_retry = _mock_cat_lives  # type: ignore[method-assign]
        res = client.fetch_lives(category_type="GAME", category_id="GrandChase Classic", max_pages=1)
        self.assertEqual(len(res), 1)
        self.assertTrue(recorded_urls[0].endswith("/categories/GAME/GrandChase%20Classic/lives"))

        cat_pages = {
            None: {
                "code": 200,
                "content": {
                    "data": [
                        {
                            "categoryType": "GAME",
                            "categoryId": "CatA",
                            "categoryValue": "게임 A",
                            "posterImageUrl": "https://example.com/a.jpg",
                            "openLiveCount": 5,
                            "concurrentUserCount": 500,
                        },
                        {
                            "categoryType": "ETC",
                            "categoryId": "talk",
                            "categoryValue": "talk",
                            "posterImageUrl": "https://example.com/talk.jpg",
                            "openLiveCount": 200,
                            "concurrentUserCount": 3000,
                        },
                    ],
                    "page": {"next": {"concurrentUserCount": 500, "openLiveCount": 5, "categoryId": "CatA"}},
                },
            },
            "CatA": {
                "code": 200,
                "content": {
                    "data": [
                        {
                            "categoryType": "GAME",
                            "categoryId": "CatB",
                            "categoryValue": "게임 B",
                            "posterImageUrl": "",
                            "openLiveCount": 5,
                            "concurrentUserCount": 900,
                        },
                        {
                            "categoryType": "ETC",
                            "categoryId": "talk",
                            "categoryValue": "talk",
                            "posterImageUrl": "https://example.com/talk.jpg",
                            "openLiveCount": 200,
                            "concurrentUserCount": 3000,
                        },
                    ],
                    "page": {"next": None},
                },
            },
        }

        def _mock_categories(_sess, _url, params, _cookies, cancel_event=None):
            return cat_pages[params.get("categoryId")]

        client._request_page_with_retry = _mock_categories  # type: ignore[method-assign]
        cats = client.fetch_live_categories(max_pages=5)
        self.assertEqual([c["categoryId"] for c in cats], ["talk", "CatB", "CatA"])

    def test_live_pane_manager_bounds_and_state(self) -> None:
        # 100% scale (1200x800 CSS -> 1200x800 physical)
        self.assertEqual(
            compute_physical_bounds({"left": 600, "top": 34, "width": 600, "height": 366}, 1200, 800, 1200, 800),
            (600, 34, 600, 366),
        )
        # 125% DPI scale (1000x700 CSS -> 1250x875 physical)
        self.assertEqual(
            compute_physical_bounds({"left": 500, "top": 34, "width": 500, "height": 316}, 1000, 700, 1250, 875),
            (625, 42, 625, 396),
        )
        # Clamping negative or out-of-bounds rectangles
        self.assertEqual(
            compute_physical_bounds({"left": -10, "top": -5, "width": 1600, "height": 900}, 1000, 700, 1000, 700),
            (0, 0, 1000, 700),
        )
        self.assertEqual(compute_physical_bounds(None, 1000, 700, 1000, 700), (0, 0, 0, 0))

        self.assertEqual(validate_slot_index(0), 0)
        self.assertEqual(validate_slot_index(1), 1)
        self.assertEqual(validate_slot_index(2), 2)
        for bad in (-1, 3, "x", True, False, None):
            with self.assertRaises(ValueError):
                validate_slot_index(bad)

        mgr = LivePaneManager(theme="dark")
        st0 = mgr.set_live_mode(True)
        self.assertTrue(st0["liveMode"])
        self.assertFalse(st0["slots"][0]["active"])
        self.assertFalse(st0["slots"][1]["active"])

        bad_load = mgr.load_slot(0, "bad!")
        self.assertFalse(bad_load["ok"])

        res1 = mgr.load_slot(0, "ch_alpha_01", "스트리머A", "방송제목1")
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["url"], "https://chzzk.naver.com/live/ch_alpha_01")
        self.assertEqual(res1["state"]["slots"][0]["loadCount"], 1)

        # Replace stream in slot 0 in place
        res2 = mgr.load_slot(0, "ch_beta_02", "스트리머B", "방송제목2")
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["state"]["slots"][0]["channelId"], "ch_beta_02")
        self.assertEqual(res2["state"]["slots"][0]["loadCount"], 2)
        self.assertTrue(res2["state"]["slots"][0]["autoSetupPending"])
        self.assertFalse(res2["state"]["slots"][1]["active"])

        # Auto-setup watcher script contains required selectors and safeguards
        for token in (
            "설치없이일반화질시청",
            "pzp-pc-viewmode-button",
            "pzp-pc-volume-button",
            "음소거해제",
            "좁은화면",
            "isTrusted",
            "readyState >= 2",
        ):
            self.assertIn(token, LIVE_AUTO_SETUP_JS)

        # Load slot 1 independently
        res3 = mgr.load_slot(1, "ch_gamma_03", "스트리머C", "방송제목3")
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["state"]["slots"][0]["channelId"], "ch_beta_02")
        self.assertEqual(res3["state"]["slots"][1]["channelId"], "ch_gamma_03")

        # Reload slot 0 queues autoSetupPending again
        reloaded = mgr.reload_slot(0)
        self.assertTrue(reloaded["ok"])
        self.assertTrue(reloaded["state"]["slots"][0]["autoSetupPending"])

        # Close slot 0 keeps slot 1 active and clears autoSetupPending
        closed = mgr.close_slot(0)
        self.assertTrue(closed["ok"])
        self.assertFalse(closed["state"]["slots"][0]["active"])
        self.assertEqual(closed["state"]["slots"][0]["channelId"], "")
        self.assertFalse(closed["state"]["slots"][0]["autoSetupPending"])
        self.assertTrue(closed["state"]["slots"][1]["active"])
        self.assertEqual(closed["state"]["slots"][1]["channelId"], "ch_gamma_03")

        # Exiting live mode clears all slots
        exited = mgr.set_live_mode(False)
        self.assertFalse(exited["liveMode"])
        self.assertFalse(exited["slots"][0]["active"])
        self.assertFalse(exited["slots"][1]["active"])
        self.assertFalse(exited["slots"][1]["autoSetupPending"])

        # Switching horizontal <-> vertical keeps active streams & loadCount without reload
        mgr2 = LivePaneManager(theme="dark")
        st_h = mgr2.set_live_mode(True, mode="horizontal")
        self.assertTrue(st_h["liveMode"])
        self.assertEqual(st_h["layoutMode"], "horizontal")
        mgr2.load_slot(0, "ch_alpha_01", "스트리머A", "방송제목1")
        mgr2.load_slot(1, "ch_beta_02", "스트리머B", "방송제목2")
        st_v = mgr2.set_live_mode(True, mode="vertical")
        self.assertTrue(st_v["liveMode"])
        self.assertEqual(st_v["layoutMode"], "vertical")
        self.assertTrue(st_v["slots"][0]["active"])
        self.assertEqual(st_v["slots"][0]["channelId"], "ch_alpha_01")
        self.assertEqual(st_v["slots"][0]["loadCount"], 1)
        self.assertTrue(st_v["slots"][1]["active"])
        self.assertEqual(st_v["slots"][1]["channelId"], "ch_beta_02")
        self.assertEqual(st_v["slots"][1]["loadCount"], 1)
        st_off = mgr2.set_live_mode(False)
        self.assertEqual(st_off["layoutMode"], "off")

        # Configurable 1..3 live slots: slot 2 blocked at count=2, enabled at count=3, trimmed cleanly at count=1
        mgr3 = LivePaneManager(theme="dark", slot_count=2)
        mgr3.set_live_mode(True, mode="horizontal")
        self.assertFalse(mgr3.load_slot(2, "ch_third_03")["ok"])
        st3 = mgr3.set_slot_count(3)
        self.assertEqual(st3["slotCount"], 3)
        self.assertTrue(mgr3.load_slot(0, "ch_alpha_01", "A", "T1")["ok"])
        self.assertTrue(mgr3.load_slot(1, "ch_beta_02", "B", "T2")["ok"])
        self.assertTrue(mgr3.load_slot(2, "ch_gamma_03", "C", "T3")["ok"])
        st1 = mgr3.set_slot_count(1)
        self.assertEqual(st1["slotCount"], 1)
        self.assertTrue(st1["slots"][0]["active"])
        self.assertEqual(st1["slots"][0]["loadCount"], 1)
        self.assertFalse(st1["slots"][1]["active"])
        self.assertFalse(st1["slots"][2]["active"])

    def test_split_date_presets_uptime_storage_and_channel_follow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg.json"
            storage = AppStorage(config_path=cfg)
            self.assertEqual(storage.get_settings()["live_layout_mode"], "auto")
            self.assertEqual(storage.get_settings()["live_slot_count"], 2)
            s_saved = storage.set_settings({"live_layout_mode": "vertical", "live_slot_count": 3})
            self.assertEqual(s_saved["live_layout_mode"], "vertical")
            self.assertEqual(s_saved["live_slot_count"], 3)
            s_invalid = storage.set_settings({"live_layout_mode": "invalid", "live_slot_count": True})
            self.assertEqual(s_invalid["live_layout_mode"], "auto")
            self.assertEqual(s_invalid["live_slot_count"], 2)
            storage.set_filters(
                {
                    "first_broadcast_min_days": 30,
                    "first_broadcast_max_days": 180,
                    "uptime_preset": "1440m",
                    "uptime_min_minutes": 720,
                    "uptime_max_minutes": 2880,
                }
            )
            loaded = storage.get_filters()
            self.assertEqual(loaded["first_broadcast_min_days"], 30)
            self.assertEqual(loaded["first_broadcast_max_days"], 180)
            self.assertEqual(loaded["uptime_preset"], "1440m")
            self.assertEqual(loaded["uptime_min_minutes"], 720)
            self.assertEqual(loaded["uptime_max_minutes"], 2880)

            bad = storage.set_filters(
                {
                    "first_broadcast_min_days": 0,
                    "first_broadcast_max_days": True,
                }
            )
            self.assertIsNone(bad["first_broadcast_min_days"])
            self.assertIsNone(bad["first_broadcast_max_days"])

        client = ChzzkApiClient(timeout=5.0)
        self.assertFalse(client.get_channel_follow_status("")["ok"])
        unauth = client.set_channel_follow("ch_valid_1", True)
        self.assertFalse(unauth["ok"])
        self.assertFalse(unauth["loggedIn"])

        class _FakeResp:
            def __init__(self, status_code: int, payload: dict) -> None:
                self.status_code = status_code
                self.ok = 200 <= status_code < 300
                self.text = json.dumps(payload)
                self._payload = payload

            def raise_for_status(self) -> None:
                if not self.ok:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        class _FakeSession:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str]] = []

            def get(self, url: str, **_kwargs) -> _FakeResp:
                self.calls.append(("GET", url))
                return _FakeResp(
                    200,
                    {"content": {"channelId": "ch_valid_1", "personalData": {"following": True}}},
                )

            def post(self, url: str, **_kwargs) -> _FakeResp:
                self.calls.append(("POST", url))
                return _FakeResp(200, {"code": 200, "content": {}})

            def delete(self, url: str, **_kwargs) -> _FakeResp:
                self.calls.append(("DELETE", url))
                return _FakeResp(200, {"code": 200, "content": {}})

        fake_sess = _FakeSession()
        client.set_cookies("aut", "ses")
        client.session = fake_sess  # type: ignore[assignment]

        st = client.get_channel_follow_status("ch_valid_1")
        self.assertTrue(st["ok"])
        self.assertTrue(st["loggedIn"])
        self.assertTrue(st["following"])

        followed = client.set_channel_follow("ch_valid_1", True)
        self.assertTrue(followed["ok"])
        self.assertTrue(followed["following"])

        unfollowed = client.set_channel_follow("ch_valid_1", False)
        self.assertTrue(unfollowed["ok"])
        self.assertFalse(unfollowed["following"])
        self.assertEqual([m for m, _u in fake_sess.calls], ["GET", "POST", "DELETE"])

    def test_discovery_algorithm_kst_strategy_buckets_noise_and_cache(self) -> None:
        # 1. Strategy stays "popular" at >= 360m (6h+) while <= 180m uses "latest"
        self.assertEqual(choose_fetch_strategy(None, None, 360), "popular")
        self.assertEqual(choose_fetch_strategy(0, None, 720), "popular")
        self.assertEqual(choose_fetch_strategy(0, None, 180), "latest")
        self.assertEqual(choose_fetch_strategy(0, None, 30), "latest")

        # 2. KST (UTC+9) openDate parsing matches explicit +09:00 across modules
        expected_ts = datetime(2026, 6, 15, 14, 30, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
        self.assertAlmostEqual(api_parse_open_timestamp("2026-06-15 14:30:00"), expected_ts, places=3)
        self.assertAlmostEqual(filter_parse_open_timestamp("2026-06-15 14:30:00"), expected_ts, places=3)
        self.assertEqual(KST, timezone(timedelta(hours=9)))

        # 3. Parallel bucket computation & slicing
        full_buckets = _compute_parallel_buckets(None, None)
        self.assertEqual(len(full_buckets), 4)
        self.assertEqual(full_buckets, [(30, None), (10, 29), (3, 9), (0, 2)])
        sub_buckets = _compute_parallel_buckets(5, 50)
        self.assertEqual(sub_buckets, [(30, 50), (10, 29), (5, 9)])

        # 4. POPULAR upper jump (+2 buffer), single below-min noise tolerance, and 5+ cutoff stop
        client = ChzzkApiClient(timeout=5.0)
        seen_params: list[dict] = []

        def fake_req_noise(_sess, _url, params, _cookies, cancel_event=None):
            seen_params.append(dict(params))
            if len(seen_params) == 1:
                return {
                    "code": 200,
                    "content": {
                        "data": [
                            {"liveId": 1001, "concurrentUserCount": 25, "channel": {"channelId": "c1", "channelName": "A"}},
                            {"liveId": 1002, "concurrentUserCount": 18, "channel": {"channelId": "c2", "channelName": "B"}},
                            {"liveId": 1003, "concurrentUserCount": 21, "channel": {"channelId": "c3", "channelName": "C"}},
                        ],
                        "page": {"next": {"concurrentUserCount": 20, "liveId": 1003}},
                    },
                }
            # Page 2 has 5+ items below min_viewers (20) -> stops cleanly
            return {
                "code": 200,
                "content": {
                    "data": [
                        {"liveId": 1004, "concurrentUserCount": 19, "channel": {"channelId": "c4", "channelName": "D"}},
                        {"liveId": 1005, "concurrentUserCount": 18, "channel": {"channelId": "c5", "channelName": "E"}},
                        {"liveId": 1006, "concurrentUserCount": 17, "channel": {"channelId": "c6", "channelName": "F"}},
                        {"liveId": 1007, "concurrentUserCount": 16, "channel": {"channelId": "c7", "channelName": "G"}},
                        {"liveId": 1008, "concurrentUserCount": 15, "channel": {"channelId": "c8", "channelName": "H"}},
                    ],
                    "page": {"next": {"concurrentUserCount": 15, "liveId": 1008}},
                },
            }

        client._request_page_with_retry = fake_req_noise  # type: ignore[method-assign]
        narrow_items = client.fetch_lives(min_viewers=20, max_viewers=25)
        self.assertEqual(seen_params[0].get("concurrentUserCount"), 25 + POPULAR_MAX_JUMP_BUFFER)
        self.assertEqual([x["channelId"] for x in narrow_items], ["c1", "c3"])
        self.assertEqual(len(seen_params), 2)
        self.assertGreaterEqual(POPULAR_BELOW_MIN_STOP_COUNT, 5)

        # 5. Parallel fetch_lives merges/deduplicates across buckets and invokes partial_cb
        partial_snapshots: list[int] = []

        def fake_req_parallel(_sess, _url, params, _cookies, cancel_event=None):
            top = params.get("concurrentUserCount")
            if top is None:  # bucket (30, None)
                return {
                    "code": 200,
                    "content": {
                        "data": [
                            {"liveId": 201, "concurrentUserCount": 50, "channel": {"channelId": "p1", "channelName": "P1"}},
                            {"liveId": 202, "concurrentUserCount": 30, "channel": {"channelId": "p2", "channelName": "P2"}},
                        ],
                        "page": {},
                    },
                }
            if top == 29 + POPULAR_MAX_JUMP_BUFFER:  # bucket (10, 29)
                return {
                    "code": 200,
                    "content": {
                        "data": [
                            {"liveId": 202, "concurrentUserCount": 30, "channel": {"channelId": "p2", "channelName": "P2"}},
                            {"liveId": 203, "concurrentUserCount": 15, "channel": {"channelId": "p3", "channelName": "P3"}},
                        ],
                        "page": {},
                    },
                }
            return {"code": 200, "content": {"data": [], "page": {}}}

        client._request_page_with_retry = fake_req_parallel  # type: ignore[method-assign]
        merged = client.fetch_lives(partial_cb=lambda snap: partial_snapshots.append(len(snap)))
        self.assertEqual([x["liveId"] for x in merged], [201, 202, 203])
        self.assertTrue(len(partial_snapshots) >= 1)

        # 6. Soft TTL expiry & POPULAR adjacent/overlapping cache merge
        entry = {
            "streams": [{"liveId": 1, "channelId": "a", "concurrentUserCount": 25}],
            "covered_min": 10,
            "covered_max": 30,
            "covered_max_uptime": None,
            "fetched": True,
            "fetched_at": 1000.0,
            "last_updated": "12:00:00",
        }
        self.assertTrue(cache_covers(entry, 10, 30, None, now_ts=1100.0, max_age_seconds=CACHE_SOFT_TTL_SECONDS))
        self.assertFalse(cache_covers(entry, 10, 30, None, now_ts=1200.0, max_age_seconds=CACHE_SOFT_TTL_SECONDS))
        adjacent_merged = merge_popular_cache_entries(
            entry,
            [{"liveId": 2, "channelId": "b", "concurrentUserCount": 40}],
            31,
            100,
            1105.0,
            "12:01:45",
        )
        self.assertEqual(adjacent_merged["covered_min"], 10)
        self.assertEqual(adjacent_merged["covered_max"], 100)
        self.assertEqual([s["liveId"] for s in adjacent_merged["streams"]], [2, 1])

        disjoint_replaced = merge_popular_cache_entries(
            entry,
            [{"liveId": 3, "channelId": "c", "concurrentUserCount": 500}],
            300,
            500,
            1110.0,
            "12:01:50",
        )
        self.assertEqual(disjoint_replaced["covered_min"], 300)
        self.assertEqual(disjoint_replaced["covered_max"], 500)
        self.assertEqual([s["liveId"] for s in disjoint_replaced["streams"]], [3])

        # Overlapping band drops stale entries from [new_min, new_max] while preserving items outside it
        overlap_entry = {
            "streams": [
                {"liveId": 1, "channelId": "a", "concurrentUserCount": 25},
                {"liveId": 9, "channelId": "z", "concurrentUserCount": 80},
            ],
            "covered_min": 10,
            "covered_max": 100,
            "covered_max_uptime": None,
            "fetched": True,
            "fetched_at": 1000.0,
            "last_updated": "12:00:00",
        }
        overlap_merged = merge_popular_cache_entries(
            overlap_entry,
            [{"liveId": 2, "channelId": "b", "concurrentUserCount": 22}],
            10,
            50,
            1120.0,
            "12:02:00",
        )
        self.assertEqual(overlap_merged["covered_min"], 10)
        self.assertEqual(overlap_merged["covered_max"], 100)
        self.assertEqual([s["liveId"] for s in overlap_merged["streams"]], [9, 2])

        # force_replace=True replaces cached streams with fresh viewer counts and evicts stale category caches
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = AppStorage(config_path=Path(tmpdir) / "config.json")
            api = Api(storage=storage, smoke_mode=False)
            api._cache["all"] = {
                "streams": [
                    {"liveId": 101, "channelId": "c1", "concurrentUserCount": 100},
                    {"liveId": 102, "channelId": "c2", "concurrentUserCount": 50},
                ],
                "covered_min": 0,
                "covered_max": None,
                "covered_max_uptime": None,
                "fetched": True,
                "fetched_at": time.time(),
                "last_updated": "12:00:00",
            }
            api._cache["cat:ETC:talk"] = {
                "streams": [{"liveId": 102, "channelId": "c2", "concurrentUserCount": 50}],
                "covered_min": 0,
                "covered_max": None,
                "covered_max_uptime": None,
                "fetched": True,
                "fetched_at": time.time(),
                "last_updated": "12:00:00",
            }
            api._client.fetch_lives = lambda **_kw: [  # type: ignore[method-assign]
                {"liveId": 101, "channelId": "c1", "concurrentUserCount": 250}
            ]
            api.refresh_lives(talk_only=False, force_replace=True)
            for _ in range(100):
                if not api.get_fetch_progress()["fetching"]:
                    break
                time.sleep(0.02)
            self.assertEqual(
                [(s["liveId"], s["concurrentUserCount"]) for s in api._cache["all"]["streams"]],
                [(101, 250)],
            )
            self.assertNotIn("cat:ETC:talk", api._cache)

    def test_followed_channels_filter_and_api_query_persistence(self) -> None:
        # 1. Mocked fetch_followed_channel_ids (paginated + /followings/live union + 401 handling)
        class _Resp:
            def __init__(self, code: int, payload: dict) -> None:
                self.status_code = code
                self.ok = 200 <= code < 300
                self.text = json.dumps(payload)
                self._payload = payload

            def raise_for_status(self) -> None:
                if not self.ok:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        class _FollowSess:
            def __init__(self, unauth: bool = False) -> None:
                self.unauth = unauth

            def get(self, url: str, params=None, **_kwargs) -> _Resp:
                if self.unauth:
                    return _Resp(401, {"code": 401})
                if url.endswith("/followings/live") or "/channels/following-lives" in url:
                    return _Resp(200, {"content": {"followingList": [{"channel": {"channelId": "ch_b"}}, {"channel": {"channelId": "ch_live_only"}}]}})
                return _Resp(
                    200,
                    {
                        "content": {
                            "totalCount": 2,
                            "followingList": [
                                {"channel": {"channelId": "ch_a"}},
                                {"channel": {"channelId": "ch_b"}},
                            ],
                        }
                    },
                )

        client = ChzzkApiClient(timeout=5.0)
        client.set_cookies("aut", "ses")
        client.session = _FollowSess()  # type: ignore[assignment]
        res = client.fetch_followed_channel_ids()
        self.assertTrue(res["ok"])
        self.assertTrue(res["loggedIn"])
        self.assertEqual(res["channelIds"], ["ch_a", "ch_b", "ch_live_only"])

        client.session = _FollowSess(unauth=True)  # type: ignore[assignment]
        res_401 = client.fetch_followed_channel_ids()
        self.assertFalse(res_401["loggedIn"])
        self.assertEqual(res_401["channelIds"], [])

        # 2. apply_filters_and_sort follow_filter filtering
        streams = _make_sample_streams()
        followed_ids = {"ch_a"}
        only_followed = apply_filters_and_sort(
            streams,
            follow_filter="following",
            followed_channel_ids=followed_ids,
        )
        self.assertEqual([s["channelId"] for s in only_followed], ["ch_a"])
        only_unfollowed = apply_filters_and_sort(
            streams,
            follow_filter="not_following",
            followed_channel_ids=followed_ids,
        )
        self.assertNotIn("ch_a", [s["channelId"] for s in only_unfollowed])
        self.assertEqual(len(only_unfollowed), len(streams) - 1)

        # 3. Api.query_lives persists date presets + follow_filter, Api.save_sort_by persists sort_by
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = AppStorage(config_path=Path(tmpdir) / "config.json")
            api = Api(storage=storage, smoke_mode=True)
            api._client.set_cookies("aut", "ses")
            with api._followed_lock:
                api._followed_channel_ids = {"ch_a"}
            with api._cache_lock:
                api._cache["all"] = {
                    "streams": streams,
                    "covered_min": 0,
                    "covered_max": None,
                    "covered_max_uptime": None,
                    "fetched": True,
                    "fetched_at": 9999999999.0,
                    "last_updated": "12:00:00",
                }
            q_res = api.query_lives(
                {
                    "first_broadcast_min_days": 7,
                    "first_broadcast_max_days": 3650,
                    "follow_filter": "following",
                    "sort_by": "popular",
                }
            )
            self.assertEqual([x["channelId"] for x in q_res["items"]], ["ch_a"])
            persisted = storage.get_filters()
            self.assertEqual(persisted["first_broadcast_min_days"], 7)
            self.assertEqual(persisted["first_broadcast_max_days"], 3650)
            self.assertEqual(persisted["follow_filter"], "following")

            sort_res = api.save_sort_by("oldest")
            self.assertTrue(sort_res["ok"])
            self.assertEqual(storage.get_filters()["sort_by"], "oldest")

    def test_follow_pagination_fallback_and_webview_message_sync(self) -> None:
        # 1. Multi-page followings pagination collects all pages (page_size=50, totalCount=75)
        class _Resp:
            def __init__(self, code: int, payload: dict) -> None:
                self.status_code = code
                self.ok = 200 <= code < 300
                self.text = json.dumps(payload)
                self._payload = payload

            def raise_for_status(self) -> None:
                if not self.ok:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        class _PagedFollowSess:
            def __init__(self) -> None:
                self.pages_seen: list[int | None] = []

            def get(self, url: str, params=None, **_kwargs) -> _Resp:
                if url.endswith("/followings/live") or "/channels/following-lives" in url:
                    return _Resp(200, {"content": {"followingList": []}})
                if url.endswith("/channels/ch_follow_01"):
                    return _Resp(200, {"content": {"channelId": "ch_follow_01"}})
                if url.endswith("/channels/ch_follow_01/follow"):
                    return _Resp(405, {"code": 405, "message": "Method Not Allowed"})
                page = (params or {}).get("page", 0)
                self.pages_seen.append(page)
                if page == 0:
                    return _Resp(
                        200,
                        {
                            "content": {
                                "totalCount": 75,
                                "followingList": [
                                    {"channel": {"channelId": f"ch_follow_{i:02d}"}}
                                    for i in range(50)
                                ],
                            }
                        },
                    )
                if page == 1:
                    return _Resp(
                        200,
                        {
                            "content": {
                                "totalCount": 75,
                                "followingList": [
                                    {"channel": {"channelId": f"ch_follow_{i:02d}"}}
                                    for i in range(50, 75)
                                ],
                            }
                        },
                    )
                return _Resp(200, {"content": {"totalCount": 75, "followingList": []}})

        client = ChzzkApiClient(timeout=5.0)
        client.set_cookies("aut", "ses")
        client.session = _PagedFollowSess()  # type: ignore[assignment]
        paged_res = client.fetch_followed_channel_ids()
        self.assertTrue(paged_res["ok"])
        self.assertEqual(len(paged_res["channelIds"]), 75)
        self.assertEqual(client.session.pages_seen, [0, 1])

        # 2. Unknown per-channel follow status (known=False) preserves & resolves via Api._followed_channel_ids
        st = client.get_channel_follow_status("ch_follow_01")
        self.assertTrue(st["ok"])
        self.assertIs(st["known"], False)
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = AppStorage(config_path=Path(tmpdir) / "config.json")
            api = Api(storage=storage, api_client=client, smoke_mode=True)
            api_st = api.get_channel_follow_status("ch_follow_01")
            self.assertTrue(api_st["ok"])
            self.assertTrue(api_st["following"])
            self.assertIn("ch_follow_01", api_st["followedChannelIds"])

        # 3. LivePaneManager._handle_slot_web_message updates active slot & ignores mismatched channels
        received: list[tuple[int, str, bool, bool | None]] = []
        done_ev = threading.Event()

        def _on_follow(slot_idx: int, cid: str, following: bool, notification: bool | None = None) -> None:
            received.append((slot_idx, cid, following, notification))
            done_ev.set()

        mgr = LivePaneManager(on_follow_status=_on_follow)
        with mgr._lock:
            mgr._slots[0]["active"] = True
            mgr._slots[0]["channel_id"] = "ch_valid_1"
        mgr._handle_slot_web_message(0, json.dumps({"type": "chzzk_follow_status", "channelId": "other_ch", "following": False}))
        self.assertIsNone(mgr.get_state()["slots"][0]["detectedFollow"])
        mgr._handle_slot_web_message(
            0,
            json.dumps({"type": "chzzk_follow_status", "channelId": "ch_valid_1", "following": True, "notification": False}),
        )
        self.assertTrue(done_ev.wait(timeout=2.0))
        self.assertEqual(received, [(0, "ch_valid_1", True, False)])
        self.assertIs(mgr.get_state()["slots"][0]["detectedFollow"], True)
        self.assertIs(mgr.get_state()["slots"][0]["detectedNotification"], False)

        # 4. Real nested CHZZK /follow response schema, totalPage + following-lives union, and WebView2 followed-list + cleanbot init
        self.assertIn("cleanbot", LIVE_INIT_DOCUMENT_JS)
        self.assertIn("'false'", LIVE_INIT_DOCUMENT_JS)

        class _RealShapeSess:
            def __init__(self, flag_value: bool) -> None:
                self.flag_value = flag_value

            def get(self, url: str, params=None, **_kwargs) -> _Resp:
                if url.endswith("/follow"):
                    return _Resp(
                        200,
                        {
                            "code": 200,
                            "content": {
                                "channel": {
                                    "channelId": "ch_real_1",
                                    "personalData": {
                                        "following": {
                                            "following": self.flag_value,
                                            "notification": False,
                                        }
                                    },
                                }
                            },
                        },
                    )
                if "/channels/followings/live" in url:
                    return _Resp(200, {"code": 200, "content": {"followingList": []}})
                if "/channels/following-lives" in url:
                    return _Resp(200, {"code": 200, "content": {"followingList": [{"channelId": "ch_from_rec_lives"}]}})
                if "/channels/followings" in url:
                    page = (params or {}).get("page", 0)
                    if page == 0:
                        return _Resp(
                            200,
                            {
                                "code": 200,
                                "content": {
                                    "totalCount": 2,
                                    "totalPage": 2,
                                    "followingList": [{"channelId": "ch_top_1", "channel": {"channelId": "ch_top_1"}}],
                                },
                            },
                        )
                    return _Resp(
                        200,
                        {
                            "code": 200,
                            "content": {
                                "totalCount": 2,
                                "totalPage": 2,
                                "followingList": [{"channel": {"channelId": "ch_top_2"}}],
                            },
                        },
                    )
                return _Resp(404, {})

        real_client = ChzzkApiClient(timeout=5.0)
        self.assertEqual(real_client.session.headers.get("Front-Client-Platform-Type"), "PC")
        self.assertEqual(real_client.session.headers.get("Front-Client-Product-Type"), "web")
        real_client.set_cookies("aut", "ses")
        real_client.session = _RealShapeSess(True)  # type: ignore[assignment]
        st_true = real_client.get_channel_follow_status("ch_real_1")
        self.assertEqual((st_true["ok"], st_true["known"], st_true["following"]), (True, True, True))
        real_client.session = _RealShapeSess(False)  # type: ignore[assignment]
        st_false = real_client.get_channel_follow_status("ch_real_1")
        self.assertEqual((st_false["ok"], st_false["known"], st_false["following"]), (True, True, False))
        list_res = real_client.fetch_followed_channel_ids()
        self.assertEqual(list_res["channelIds"], ["ch_top_1", "ch_top_2", "ch_from_rec_lives"])

        list_ev = threading.Event()
        list_holder: list[list[str]] = []

        def _on_list(ids: list[str]) -> None:
            list_holder.append(ids)
            list_ev.set()

        mgr2 = LivePaneManager(on_followed_list=_on_list)
        mgr2._handle_slot_web_message(
            0,
            json.dumps({"type": "chzzk_followed_list", "channelIds": ["ch_valid_1", "bad!", "ch_valid_2"]}),
        )
        self.assertTrue(list_ev.wait(timeout=2.0))
        self.assertEqual(list_holder[0], ["ch_valid_1", "ch_valid_2"])

        # 5. Live latency monitor 1-2-3 fallback, set_latency_config normalization, and chzzk_latency_stats handling
        self.assertIn("__getLiveInfo", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("__getPlayerPdt", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("buffered.end", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("preservesPitch", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("lat <= 2.0", LIVE_LATENCY_MONITOR_JS)
        self.assertNotIn("lat <= 3.5", LIVE_LATENCY_MONITOR_JS)

        lat_ev = threading.Event()
        lat_holder: list[tuple[int, str, dict]] = []

        def _on_lat(slot_idx: int, cid: str, stats: dict) -> None:
            lat_holder.append((slot_idx, cid, stats))
            lat_ev.set()

        mgr3 = LivePaneManager(
            on_latency_stats=_on_lat,
            latency_config={
                "latency_correction_mode": "smooth",
                "latency_smooth_speed": 1.32,
                "auto_latency_enabled": True,
                "latency_min_buffer_sec": 2.5,
            },
        )
        cfg3 = mgr3.set_latency_config(
            {
                "latency_correction_mode": "smooth",
                "latency_smooth_speed": 2.0,
                "auto_latency_enabled": True,
                "latency_min_buffer_sec": 6.0,
            }
        )
        self.assertEqual(
            cfg3,
            {
                "mode": "smooth",
                "smoothSpeed": 1.5,
                "autoEnabled": True,
                "minBufferSec": 4.0,
                "serverClockOffsetMs": None,
            },
        )
        with mgr3._lock:
            mgr3._slots[0]["active"] = True
            mgr3._slots[0]["channel_id"] = "ch_lat_1"
        mgr3._handle_slot_web_message(
            0,
            json.dumps(
                {
                    "type": "chzzk_latency_stats",
                    "channelId": "ch_lat_1",
                    "latencySec": 3.34,
                    "bufferSec": 1.8,
                    "source": "liveInfo",
                    "resolution": "1080p",
                    "fps": "60.0",
                    "bitrate": 8000,
                    "catchingUp": True,
                    "playbackRate": 1.1,
                }
            ),
        )
        self.assertTrue(lat_ev.wait(timeout=2.0))
        self.assertEqual(lat_holder[0][0], 0)
        self.assertEqual(lat_holder[0][1], "ch_lat_1")
        self.assertEqual(lat_holder[0][2]["latencySec"], 3.34)
        self.assertEqual(lat_holder[0][2]["source"], "liveInfo")
        self.assertEqual(mgr3.get_state()["slots"][0]["latencyStats"]["latencySec"], 3.34)
        deferred_catchup = mgr3.catchup_slot(0, mode="smooth", smooth_speed=1.35)
        self.assertTrue(deferred_catchup["ok"])
        self.assertEqual(deferred_catchup["mode"], "smooth")
        self.assertEqual(deferred_catchup["smoothSpeed"], 1.35)

        # 6. Chat ranking CSS/JS helpers, URL extraction, universal live link auto-setup, and new-window slot routing
        self.assertEqual(extract_live_channel_id("https://chzzk.naver.com/live/ch_abc_12"), "ch_abc_12")
        self.assertEqual(extract_live_channel_id("https://chzzk.naver.com/live/ch_abc_12?from=rec#top"), "ch_abc_12")
        self.assertIsNone(extract_live_channel_id("https://chzzk.naver.com/live/ch_abc_12/chat"))
        self.assertIsNone(extract_live_channel_id("https://chzzk.naver.com/ch_abc_12"))
        self.assertIsNone(extract_live_channel_id("https://chzzk.naver.com/video/12345"))
        self.assertIsNone(extract_live_channel_id("https://naver.com/"))

        self.assertIn("_ranking_button_", LIVE_CHAT_RANKING_CSS)
        self.assertIn("data-chzzk-hide-chat-ranking", LIVE_CHAT_RANKING_CSS)
        self.assertIn("__chzzkSetHideChatRanking(true)", build_hide_chat_ranking_js(True))
        self.assertIn("__chzzkSetHideChatRanking(false)", build_hide_chat_ranking_js(False))
        self.assertIn("window.__chzzkAutoLiveMinRunMs = 2500;", build_auto_setup_js(2500))

        class _FakeCore:
            def __init__(self) -> None:
                self.scripts: list[str] = []
                self.navigated: list[str] = []

            def ExecuteScriptAsync(self, script: str) -> None:
                self.scripts.append(script)

            def Navigate(self, url: str) -> None:
                self.navigated.append(url)

        ext_opened: list[str] = []
        ext_done = threading.Event()
        nav_events: list[tuple[int, str]] = []
        nav_done = threading.Event()

        def _on_ext(u: str) -> None:
            ext_opened.append(u)
            ext_done.set()

        def _on_nav(slot_idx: int, cid: str) -> None:
            nav_events.append((slot_idx, cid))
            nav_done.set()

        mgr4 = LivePaneManager(
            on_open_external_url=_on_ext,
            on_slot_navigated=_on_nav,
            hide_chat_ranking=True,
        )
        self.assertTrue(mgr4.get_state()["hideChatRanking"])
        self.assertFalse(mgr4.set_hide_chat_ranking(False))
        self.assertTrue(mgr4.set_hide_chat_ranking(True))
        with mgr4._lock:
            mgr4._live_mode = True
            mgr4._slots[0]["active"] = True
            mgr4._slots[0]["channel_id"] = "ch_first"
            mgr4._slots[0]["auto_setup_pending"] = False
            mgr4._slots[0]["last_nav_url"] = "https://chzzk.naver.com/live/ch_first"

        core = _FakeCore()
        # Full document reload on same live page still re-runs auto setup (even with auto_setup_pending=False)
        self.assertTrue(mgr4._handle_slot_live_url(core, 0, "https://chzzk.naver.com/live/ch_first", is_spa=False))
        self.assertEqual(mgr4.get_state()["slots"][0]["autoSetupCount"], 1)
        self.assertEqual(len(core.scripts), 5)
        self.assertIn("__chzzkSetHideChatRanking(true)", core.scripts[0])
        self.assertIn("__chzzkSetAudioPan", core.scripts[3])
        self.assertIn("window.__chzzkAutoLiveMinRunMs = 0;", core.scripts[4])
        self.assertEqual(nav_events, [])

        # Same live URL query/hash update in SPA does not restart auto-setup
        self.assertFalse(mgr4._handle_slot_live_url(core, 0, "https://chzzk.naver.com/live/ch_first?tab=chat", is_spa=True))
        self.assertEqual(mgr4.get_state()["slots"][0]["autoSetupCount"], 1)

        # Navigating to non-live channel page updates last_nav_url and returns False; then /live/ch_next triggers SPA setup + nav callback
        self.assertFalse(mgr4._handle_slot_live_url(core, 0, "https://chzzk.naver.com/ch_next", is_spa=True))
        nav_done.clear()
        self.assertTrue(mgr4._handle_slot_live_url(core, 0, "https://chzzk.naver.com/live/ch_next", is_spa=True))
        self.assertTrue(nav_done.wait(timeout=2.0))
        self.assertEqual(nav_events[-1], (0, "ch_next"))
        self.assertEqual(mgr4.get_state()["slots"][0]["channelId"], "ch_next")
        self.assertEqual(mgr4.get_state()["slots"][0]["autoSetupCount"], 2)
        self.assertIn("window.__chzzkAutoLiveMinRunMs = 2500;", core.scripts[-1])

        # NewWindowRequested keeps CHZZK live URLs inside slot and routes external links outward
        nav_done.clear()
        self.assertEqual(mgr4._handle_new_window_request(core, 0, "https://chzzk.naver.com/live/ch_blank?foo=1"), "slot")
        self.assertTrue(nav_done.wait(timeout=2.0))
        self.assertEqual(core.navigated, ["https://chzzk.naver.com/live/ch_blank"])
        self.assertEqual(nav_events[-1], (0, "ch_blank"))
        self.assertTrue(mgr4.get_state()["slots"][0]["autoSetupPending"])

        self.assertEqual(mgr4._handle_new_window_request(core, 0, "https://example.com/notice"), "external")
        self.assertTrue(ext_done.wait(timeout=2.0))
        self.assertEqual(ext_opened, ["https://example.com/notice"])

        # 7. Rebroadcast watcher/video scoping & ghost audio prevention
        self.assertIn("chzzk.naver.com%2Fcategory", NAVER_LOGIN_URL)
        self.assertFalse(NAVER_LOGIN_URL.endswith("chzzk.naver.com%2F"))
        self.assertIn("findMainLiveVideo", LIVE_AUTO_SETUP_JS)
        self.assertIn("#live_player_layout", LIVE_AUTO_SETUP_JS)
        self.assertIn("__chzzkRunAutoLiveSetup", LIVE_AUTO_SETUP_JS)
        self.assertIn("__chzzkRebroadcastWatcherToken", LIVE_AUTO_SETUP_JS)
        self.assertIn("midAdPlayerWrapper", LIVE_AUTO_SETUP_JS)

        class _SilentFakeCore:
            def __init__(self, source: str = "https://chzzk.naver.com/live/ch_ghost") -> None:
                self.Source = source
                self.IsMuted = False
                self.stopped = 0
                self.navigated: list[str] = []
                self.scripts: list[str] = []

            def Stop(self) -> None:
                self.stopped += 1

            def Navigate(self, url: str) -> None:
                self.navigated.append(url)
                self.Source = url

            def ExecuteScriptAsync(self, script: str) -> None:
                self.scripts.append(script)

        mgr5 = LivePaneManager()
        mgr5.set_window(object())
        self.assertTrue(all(slot["muted"] is True for slot in mgr5.get_state()["slots"]))

        load_res = mgr5.load_slot(0, "ch_ghost_ok")
        self.assertTrue(load_res["ok"])
        self.assertFalse(load_res["state"]["slots"][0]["muted"])
        active_core = _SilentFakeCore()
        self.assertFalse(mgr5._handle_navigation_starting(active_core, 0, "https://chzzk.naver.com/live/ch_ghost_ok"))
        self.assertFalse(active_core.IsMuted)

        close_res = mgr5.close_slot(0)
        self.assertTrue(close_res["ok"])
        self.assertTrue(close_res["state"]["slots"][0]["muted"])

        # Inactive slot cancels stray non-blank navigation and hard-silences core WebView2
        self.assertTrue(mgr5._handle_navigation_starting(active_core, 0, "https://chzzk.naver.com/live/ch_ghost"))
        self.assertTrue(active_core.IsMuted)
        self.assertFalse(mgr5._handle_navigation_starting(active_core, 0, "about:blank"))

        stray_core = _SilentFakeCore("https://chzzk.naver.com/live/ch_ghost")
        self.assertFalse(mgr5._handle_slot_live_url(stray_core, 0, "https://chzzk.naver.com/live/ch_ghost"))
        self.assertTrue(stray_core.IsMuted)
        self.assertGreaterEqual(stray_core.stopped, 1)
        self.assertEqual(stray_core.navigated, ["about:blank"])

    def test_channel_notification_api_and_auto_disable_on_follow(self) -> None:
        class _Resp:
            def __init__(self, code: int, payload: dict) -> None:
                self.status_code = code
                self.ok = 200 <= code < 300
                self.text = json.dumps(payload)
                self._payload = payload

            def raise_for_status(self) -> None:
                if not self.ok:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        class _NotifSess:
            def __init__(self, initial_notif: bool = True) -> None:
                self.following = False
                self.notification = initial_notif
                self.calls: list[tuple[str, str]] = []

            def get(self, url: str, **_kwargs) -> _Resp:
                self.calls.append(("GET", url))
                if url.endswith("/follow"):
                    return _Resp(
                        200,
                        {
                            "code": 200,
                            "content": {
                                "channel": {
                                    "personalData": {
                                        "following": {
                                            "following": self.following,
                                            "notification": self.notification,
                                        }
                                    }
                                }
                            },
                        },
                    )
                return _Resp(404, {})

            def post(self, url: str, **_kwargs) -> _Resp:
                self.calls.append(("POST", url))
                self.following = True
                self.notification = True
                return _Resp(
                    200,
                    {
                        "code": 200,
                        "content": {
                            "channel": {
                                "personalData": {
                                    "following": {"following": True, "notification": True}
                                }
                            }
                        },
                    },
                )

            def put(self, url: str, **_kwargs) -> _Resp:
                self.calls.append(("PUT", url))
                if "/notification" in url:
                    self.notification = True
                return _Resp(
                    200,
                    {
                        "code": 200,
                        "content": {
                            "channel": {
                                "personalData": {
                                    "following": {"following": True, "notification": True}
                                }
                            }
                        },
                    },
                )

            def delete(self, url: str, **_kwargs) -> _Resp:
                self.calls.append(("DELETE", url))
                if "/notification" in url:
                    self.notification = False
                    return _Resp(
                        200,
                        {
                            "code": 200,
                            "content": {
                                "channel": {
                                    "personalData": {
                                        "following": {"following": self.following, "notification": False}
                                    }
                                }
                            },
                        },
                    )
                self.following = False
                self.notification = False
                return _Resp(200, {"code": 200, "content": {}})

        client = ChzzkApiClient(timeout=5.0)
        unauth = client.set_channel_notification("ch_notif_1", True)
        self.assertFalse(unauth["ok"])
        self.assertFalse(unauth["loggedIn"])

        sess = _NotifSess(initial_notif=True)
        client.set_cookies("aut", "ses")
        client.session = sess  # type: ignore[assignment]

        # 1. GET /follow parses both following and notification booleans
        sess.following = True
        sess.notification = True
        st_on = client.get_channel_follow_status("ch_notif_1")
        self.assertTrue(st_on["ok"])
        self.assertIs(st_on["following"], True)
        self.assertIs(st_on["notification"], True)

        # 2. DELETE /notification disables and PUT /notification enables
        off_res = client.set_channel_notification("ch_notif_1", False)
        self.assertTrue(off_res["ok"])
        self.assertIs(off_res["notification"], False)
        self.assertEqual(sess.calls[-1][0], "DELETE")
        self.assertTrue(sess.calls[-1][1].endswith("/channels/ch_notif_1/notification"))

        on_res = client.set_channel_notification("ch_notif_1", True)
        self.assertTrue(on_res["ok"])
        self.assertIs(on_res["notification"], True)
        self.assertEqual(sess.calls[-1][0], "PUT")
        self.assertTrue(sess.calls[-1][1].endswith("/channels/ch_notif_1/notification"))

        # 3. 401 expires login state cleanly
        class _AuthExpiredSess:
            def put(self, *_a, **_kw) -> _Resp:
                return _Resp(401, {})

        client_401 = ChzzkApiClient(timeout=5.0)
        client_401.set_cookies("aut", "ses")
        client_401.session = _AuthExpiredSess()  # type: ignore[assignment]
        expired = client_401.set_channel_notification("ch_notif_1", True)
        self.assertFalse(expired["ok"])
        self.assertFalse(expired["loggedIn"])

        # 4. Api.set_channel_follow obeys auto_disable_follow_notification setting
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = AppStorage(config_path=Path(tmpdir) / "config.json")
            api = Api(storage=storage, api_client=client, smoke_mode=True)

            sess.calls.clear()
            res_default = api.set_channel_follow("ch_notif_1", True)
            self.assertTrue(res_default["ok"])
            self.assertIs(res_default["following"], True)
            self.assertIs(res_default["notification"], True)
            self.assertFalse(any(m == "DELETE" and "/notification" in u for m, u in sess.calls))

            storage.set_settings({"auto_disable_follow_notification": True})
            sess.calls.clear()
            res_auto_off = api.set_channel_follow("ch_notif_1", True)
            self.assertTrue(res_auto_off["ok"])
            self.assertIs(res_auto_off["following"], True)
            self.assertIs(res_auto_off["notification"], False)
            self.assertIs(res_auto_off.get("autoNotificationDisabled"), True)
            self.assertTrue(any(m == "DELETE" and u.endswith("/channels/ch_notif_1/notification") for m, u in sess.calls))

    def test_github_update_check_version_comparison_and_api(self) -> None:
        from unittest.mock import patch

        self.assertEqual(parse_version_tuple("v1.00"), (1, 0))
        self.assertEqual(parse_version_tuple("v1.2.3"), (1, 2, 3))
        self.assertTrue(is_newer_version("v1.01", "v1.00"))
        self.assertTrue(is_newer_version("v1.10", "v1.09"))
        self.assertTrue(is_newer_version("v1.11", "v1.10"))
        self.assertTrue(is_newer_version("v1.12", "v1.11"))
        self.assertTrue(is_newer_version("v1.13", "v1.12"))
        self.assertTrue(is_newer_version("v1.0.1", "v1.00"))
        self.assertFalse(is_newer_version("v1.00", "v1.00"))
        self.assertFalse(is_newer_version("v1.0", "v1.00"))

        class _MockResp:
            def __init__(self, code: int, payload: dict) -> None:
                self.status_code = code
                self.text = json.dumps(payload)
                self._payload = payload

            def raise_for_status(self) -> None:
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = AppStorage(config_path=Path(tmpdir) / "config.json")
            api = Api(storage=storage, smoke_mode=False)

            newer_payload = {
                "tag_name": "v1.13",
                "name": "CHZZK Explorer v1.13",
                "html_url": f"{GITHUB_RELEASES_PAGE_URL}/tag/v1.13",
                "assets": [
                    {
                        "name": "ChzzkExplorer.exe",
                        "browser_download_url": f"{GITHUB_RELEASES_PAGE_URL}/download/v1.13/ChzzkExplorer.exe",
                    }
                ],
            }
            with patch("app.main.requests.get", return_value=_MockResp(200, newer_payload)):
                upd = api.check_for_updates()
            self.assertTrue(upd["ok"])
            self.assertTrue(upd["hasUpdate"])
            self.assertEqual(upd["latestVersion"], "v1.13")
            self.assertTrue(upd["downloadUrl"].endswith("/ChzzkExplorer.exe"))

            same_payload = {
                "tag_name": "v1.12",
                "html_url": f"{GITHUB_RELEASES_PAGE_URL}/tag/v1.12",
                "assets": [],
            }
            with patch("app.main.requests.get", return_value=_MockResp(200, same_payload)):
                same = api.check_for_updates()
            self.assertTrue(same["ok"])
            self.assertFalse(same["hasUpdate"])

            with patch("app.main.requests.get", return_value=_MockResp(404, {})):
                no_rel = api.check_for_updates()
            self.assertTrue(no_rel["ok"])
            self.assertFalse(no_rel["hasUpdate"])

            with patch("app.main.requests.get", side_effect=RuntimeError("network down")):
                err_res = api.check_for_updates()
            self.assertFalse(err_res["ok"])
            self.assertFalse(err_res["hasUpdate"])

            opened_urls: list[str] = []
            api._open_external_url = lambda u, mode=None: opened_urls.append(u) or {"ok": True, "url": u}  # type: ignore[method-assign]
            api.open_release_page(f"{GITHUB_RELEASES_PAGE_URL}/tag/v1.05")
            api.open_release_page("https://evil.example.com/phish")
            self.assertEqual(
                opened_urls,
                [f"{GITHUB_RELEASES_PAGE_URL}/tag/v1.05", GITHUB_RELEASES_PAGE_URL],
            )

    def test_chat_popup_css_and_live_session_persistence(self) -> None:
        # 1. Expanded weekly ranking panel selector & pure Method A chat popup sizing CSS rules
        self.assertIn('aside#aside-chatting > div:has(button[aria-label*="랭킹"])', LIVE_CHAT_RANKING_CSS)
        self.assertIn('div[class*="_emoticon_"]', LIVE_CHAT_POPUP_CSS)
        self.assertIn('div[class*="_profile_"]', LIVE_CHAT_POPUP_CSS.replace('[class*="_profile_"]', 'div[class*="_profile_"]'))
        self.assertIn('[class*="_profile_"]', LIVE_CHAT_POPUP_CSS)
        self.assertIn('[role="dialog"] > [role="alertdialog"]', LIVE_CHAT_POPUP_CSS)
        self.assertIn("calc(100vh - 110px)", LIVE_CHAT_POPUP_CSS)
        self.assertIn("calc(100vh - 16px)", LIVE_CHAT_POPUP_CSS)
        # Rolled back other-profile / Method B rules must not remain
        self.assertNotIn("_information_", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("_history_", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("_contents_", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("overflow: visible", LIVE_CHAT_POPUP_CSS)
        self.assertIn("chzzk-explorer-chat-popup-style", LIVE_INIT_DOCUMENT_JS)
        popup_js_off = build_hide_chat_ranking_js(False)
        self.assertIn("chzzk-explorer-chat-popup-style", popup_js_off)
        self.assertIn("__chzzkEnsureChatPopupStyle()", popup_js_off)
        self.assertIn("unmute", LIVE_AUTO_SETUP_JS)
        self.assertIn("ariaLow === 'wide'", LIVE_AUTO_SETUP_JS)
        self.assertIn("pzp-pc-playback-switch", LIVE_AUTO_SETUP_JS)

        # 2. Live session storage normalization, invalid ID filtering, and Api lifecycle persistence
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            storage = AppStorage(config_path=cfg)
            self.assertEqual(storage.get_live_session(), {"enabled": False, "slots": [None, None, None]})

            saved = storage.set_live_session(
                {
                    "enabled": True,
                    "slots": [
                        {"channelId": "ch_valid_a", "channelName": "스트리머A", "liveTitle": "방제A"},
                        {"channelId": "bad!id", "channelName": "Bad", "liveTitle": "Bad"},
                        {"channelId": "ch_valid_c", "channelName": "스트리머C", "liveTitle": ""},
                    ],
                }
            )
            self.assertEqual(
                saved,
                {
                    "enabled": True,
                    "slots": [
                        {"channelId": "ch_valid_a", "channelName": "스트리머A", "liveTitle": "방제A"},
                        None,
                        {"channelId": "ch_valid_c", "channelName": "스트리머C", "liveTitle": ""},
                    ],
                },
            )
            reloaded = AppStorage(config_path=cfg)
            self.assertEqual(reloaded.get_live_session(), saved)

            # Api persistence: preserve_saved_slots keeps saved channels on startup toggle, load/nav/trim update, exit clears
            api = Api(storage=storage, smoke_mode=False)
            self.assertEqual(api.get_initial_state()["liveSession"], saved)
            api.set_live_mode(True, mode="horizontal", slot_count=3, preserve_saved_slots=True)
            self.assertEqual(storage.get_live_session(), saved)

            api.load_live_slot(0, "ch_live_0", "Streamer0", "Title0")
            api.load_live_slot(2, "ch_live_2", "Streamer2", "Title2")
            self.assertEqual(
                storage.get_live_session(),
                {
                    "enabled": True,
                    "slots": [
                        {"channelId": "ch_live_0", "channelName": "Streamer0", "liveTitle": "Title0"},
                        None,
                        {"channelId": "ch_live_2", "channelName": "Streamer2", "liveTitle": "Title2"},
                    ],
                },
            )
            api._on_live_slot_navigated(0, "ch_live_0")
            api._live_panes.update_slot_metadata(0, "ch_live_0", "Updated0", "NewTitle0")
            api._persist_live_session()
            self.assertEqual(storage.get_live_session()["slots"][0]["channelName"], "Updated0")

            api.set_live_slot_count(1)
            self.assertEqual(
                storage.get_live_session(),
                {
                    "enabled": True,
                    "slots": [
                        {"channelId": "ch_live_0", "channelName": "Updated0", "liveTitle": "NewTitle0"},
                        None,
                        None,
                    ],
                },
            )
            api.close_live_slot(0)
            self.assertEqual(storage.get_live_session(), {"enabled": True, "slots": [None, None, None]})
            api.set_live_mode(False, mode="off", slot_count=1)
            self.assertEqual(storage.get_live_session(), {"enabled": False, "slots": [None, None, None]})


class V105FeatureTests(unittest.TestCase):
    def test_opt01_precomputed_open_timestamp_and_stats_filters(self) -> None:
        now = datetime(2026, 5, 10, 12, 0, tzinfo=KST)
        raw = {
            "channel": {"channelId": "c1", "channelName": "스트리머1"},
            "liveId": 101,
            "liveTitle": "테스트 방송",
            "openDate": "2026-05-10 10:00:00",
            "concurrentUserCount": 50,
            "tags": ["버츄얼", "잡담"],
        }
        norm = normalize_live(raw)
        self.assertIsNotNone(norm["openTimestamp"])
        self.assertIsNone(norm["followerCount"])
        self.assertIsNone(norm["totalLiveHours"])

        streams = [
            {
                "channelId": "c1",
                "channelName": "Small",
                "liveTitle": "One",
                "concurrentUserCount": 20,
                "openDate": "2026-05-10 11:00:00",
                "openTimestamp": datetime(2026, 5, 10, 11, 0, tzinfo=KST).timestamp(),
                "followerCount": 500,
                "totalLiveHours": 40,
                "tags": [],
            },
            {
                "channelId": "c2",
                "channelName": "Big",
                "liveTitle": "Two",
                "concurrentUserCount": 300,
                "openDate": "2026-05-10 09:00:00",
                "openTimestamp": datetime(2026, 5, 10, 9, 0, tzinfo=KST).timestamp(),
                "followerCount": 12000,
                "totalLiveHours": 1500,
                "tags": [],
            },
            {
                "channelId": "c3",
                "channelName": "Unknown",
                "liveTitle": "Three",
                "concurrentUserCount": 100,
                "openDate": "2026-05-10 10:00:00",
                "openTimestamp": datetime(2026, 5, 10, 10, 0, tzinfo=KST).timestamp(),
                "followerCount": None,
                "totalLiveHours": None,
                "tags": [],
            },
        ]
        f_res = apply_filters_and_sort(
            streams,
            min_followers=1000,
            max_followers=50000,
            now_ts=now.timestamp(),
        )
        self.assertEqual([s["channelId"] for s in f_res], ["c2"])

        h_res = apply_filters_and_sort(
            streams,
            min_total_live_hours=10,
            max_total_live_hours=100,
            now_ts=now.timestamp(),
        )
        self.assertEqual([s["channelId"] for s in h_res], ["c1"])

    def test_v105_storage_stats_cache_collapsed_sections_and_notifications(self) -> None:
        from app.storage import AppStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            storage = AppStorage(config_path=cfg)

            t0 = time.time()
            storage.upsert_channel_stats(
                {
                    "ch_a": {"followerCount": 174248, "totalLiveHours": 1234},
                },
                now_ts=t0,
            )
            snap_fresh = storage.get_channel_stats_snapshot(now_ts=t0 + 1800.0)
            self.assertEqual(snap_fresh["ch_a"]["followerCount"], 174248)
            self.assertEqual(snap_fresh["ch_a"]["totalLiveHours"], 1234)

            # 1 hour + 1 second later: still retained for SWR (default include_stale=True),
            # while strict fresh-only snapshot (include_stale=False) excludes it
            snap_swr = storage.get_channel_stats_snapshot(now_ts=t0 + 3601.0)
            self.assertEqual(snap_swr["ch_a"]["followerCount"], 174248)
            snap_strict_expired = storage.get_channel_stats_snapshot(now_ts=t0 + 3601.0, include_stale=False)
            self.assertEqual(snap_strict_expired, {})
            # Beyond 30 days: pruned completely
            snap_pruned = storage.get_channel_stats_snapshot(now_ts=t0 + (30 * 24 * 3600) + 1.0)
            self.assertEqual(snap_pruned, {})

            # ±1 follower delta persists cleanly
            inc = storage.adjust_cached_follower_count("ch_a", 1, now_ts=t0 + 10.0)
            self.assertEqual(inc["followerCount"], 174249)
            dec = storage.adjust_cached_follower_count("ch_a", -1, now_ts=t0 + 20.0)
            self.assertEqual(dec["followerCount"], 174248)

            # Reload from disk confirms 6h stats cache persistence
            reloaded = AppStorage(config_path=cfg)
            self.assertEqual(reloaded.get_channel_stats_snapshot(now_ts=t0 + 100.0)["ch_a"]["followerCount"], 174248)

            # Collapsed filter sections normalization
            settings = reloaded.set_settings({"collapsed_filter_sections": ["uptime", "followers", "bad_key", "uptime"]})
            self.assertEqual(settings["collapsed_filter_sections"], ["uptime", "followers"])

            # Live notifications persistence + read mark
            saved_notif = reloaded.set_live_notifications(
                {
                    "items": [{"channelId": "ch_a", "channelName": "테스터", "liveTitle": "시작", "liveId": 99}],
                    "seen_live_ids": [99],
                    "unread": True,
                }
            )
            self.assertTrue(saved_notif["unread"])
            marked = reloaded.mark_live_notifications_read()
            self.assertFalse(marked["unread"])
            self.assertEqual(len(marked["items"]), 1)

    def test_v105_chat_method_b_rollback_and_notif_sync_scripts(self) -> None:
        # Pure Method A CSS only (emoticon, my profile, donation) + rolled back other-profile & flex overrides
        self.assertNotIn("max-height: 560px", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("_contents_", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("_information_", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("_history_", LIVE_CHAT_POPUP_CSS)
        self.assertNotIn("flex-direction: column !important;", LIVE_CHAT_POPUP_CSS)
        self.assertIn("calc(100vh - 110px)", LIVE_CHAT_POPUP_CSS)
        self.assertIn("calc(100vh - 16px)", LIVE_CHAT_POPUP_CSS)

        self.assertIn("window.__chzzkSyncNotifFromApp", LIVE_FOLLOW_DETECT_JS)
        self.assertIn("notificationMap", LIVE_FOLLOW_DETECT_JS)
        self.assertIn("addEventListener('click'", LIVE_FOLLOW_DETECT_JS)

        # v1.06 latency accuracy: server clock sync, direct LLHLS tracks / _getLiveLatency, no fake buffer fallback
        self.assertIn("server-time", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("nmss", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("_getLiveLatency", LIVE_LATENCY_MONITOR_JS)
        self.assertNotIn("source = 'buffer'", LIVE_LATENCY_MONITOR_JS)

    def test_v105_api_following_notif_map_delta_and_notif_poll(self) -> None:
        from app.main import Api
        from app.storage import AppStorage

        # 1. _extract_following_entries extracts notification boolean cleanly
        entries = ChzzkApiClient._extract_following_entries(
            {
                "content": {
                    "followingList": [
                        {"channelId": "c_on", "notification": True},
                        {"channelId": "c_off", "channel": {"channelId": "c_off"}, "notification": False},
                        {"channel": {"channelId": "c_alt"}, "following": {"notification": True}},
                    ]
                }
            }
        )
        self.assertEqual(entries, [("c_on", True), ("c_off", False), ("c_alt", True)])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            storage = AppStorage(config_path=cfg)
            t0 = 1700000000.0
            storage.upsert_channel_stats(
                {"ch1": {"followerCount": 100, "totalLiveHours": 50, "liveId": 9001, "openTimestamp": 1699990000.0}},
                now_ts=t0,
            )
            reloaded_stats = storage.get_cached_channel_stats("ch1", now_ts=t0 + 60.0)
            self.assertIsNotNone(reloaded_stats)
            self.assertEqual(reloaded_stats["liveId"], 9001)

            api = Api(storage=storage, smoke_mode=True)

            # 2. 1h TTL check; restart (liveId change) bypasses 1h TTL (no uptime hour-increment logic)
            self.assertFalse(hasattr(api, "_compute_effective_total_hours"))
            self.assertFalse(api._stats_entry_needs_refresh(reloaded_stats, 9001, now_ts=t0 + 1800.0))
            self.assertTrue(api._stats_entry_needs_refresh(reloaded_stats, 9001, now_ts=t0 + 3601.0))
            self.assertTrue(api._stats_entry_needs_refresh(reloaded_stats, 9002, now_ts=t0 + 60.0))

            # ±1 follower delta updates storage + in-memory cache + preserves liveId
            api._cache["all"] = {
                "streams": [{"channelId": "ch1", "followerCount": 100, "totalLiveHours": 50, "liveId": 9001}],
                "partial": False,
                "fetched_at": 1.0,
                "revision": 1,
            }
            updated = api._adjust_channel_follower_delta("ch1", 1)
            self.assertEqual(updated["followerCount"], 101)
            self.assertEqual(api._cache["all"]["streams"][0]["followerCount"], 101)
            self.assertEqual(storage.get_cached_channel_stats("ch1", now_ts=t0 + 60.0)["liveId"], 9001)

            # 3. v1.06 in-memory live-only notification inbox:
            # - unread=True on startup when live streams exist
            # - sorted shortest uptime first (largest openTimestamp first)
            # - mark_live_notifications_read() clears dot; new live sets unread=True; offline empties inbox & clears dot
            class StubClient:
                def __init__(self) -> None:
                    self.streams = [
                        {
                            "liveId": 501,
                            "channelId": "ch_old",
                            "channelName": "오래된방송",
                            "liveTitle": "먼저 켠 방송",
                            "openDate": "2026-05-10 08:00:00",
                            "openTimestamp": 1778367600.0,
                            "notification": True,
                        },
                        {
                            "liveId": 502,
                            "channelId": "ch_off",
                            "channelName": "알림오프",
                            "liveTitle": "꺼진 알림 방송",
                            "openDate": "2026-05-10 08:30:00",
                            "openTimestamp": 1778369400.0,
                            "notification": False,
                        },
                        {
                            "liveId": 503,
                            "channelId": "ch_short",
                            "channelName": "짧은업타임",
                            "liveTitle": "방금 켠 방송",
                            "openDate": "2026-05-10 09:30:00",
                            "openTimestamp": 1778373000.0,
                            "notification": True,
                        },
                    ]

                def has_cookies(self) -> bool:
                    return True

                def fetch_followed_channel_ids(self) -> dict[str, object]:
                    return {
                        "ok": True,
                        "loggedIn": True,
                        "channelIds": ["ch_old", "ch_off", "ch_short"],
                        "notificationMap": {"ch_old": True, "ch_off": False, "ch_short": True},
                    }

                def fetch_following_live_streams(self) -> dict[str, object]:
                    return {"ok": True, "loggedIn": True, "streams": list(self.streams)}

            stub = StubClient()
            api._client = stub  # type: ignore[assignment]
            first_res = api._poll_live_notifications_once()
            self.assertIsNotNone(first_res)
            self.assertEqual([it["channelId"] for it in first_res["items"]], ["ch_short", "ch_old"])
            self.assertTrue(first_res["unread"])
            # Not persisted to disk storage
            self.assertEqual(storage.get_live_notifications()["items"], [])

            # Mark read -> unread False, still False on repeat poll of same streams
            read_res = api.mark_live_notifications_read()
            self.assertFalse(read_res["unread"])
            repeat_res = api._poll_live_notifications_once()
            self.assertFalse(repeat_res["unread"])

            # New broadcast starts -> unread turns True and sorts to top
            stub.streams.append(
                {
                    "liveId": 504,
                    "channelId": "ch_newest",
                    "channelName": "완전신규",
                    "liveTitle": "지금 막 시작",
                    "openDate": "2026-05-10 10:00:00",
                    "openTimestamp": 1778374800.0,
                    "notification": True,
                }
            )
            new_res = api._poll_live_notifications_once()
            self.assertTrue(new_res["unread"])
            self.assertEqual([it["channelId"] for it in new_res["items"]], ["ch_newest", "ch_short", "ch_old"])

            # Streams go offline -> removed immediately, dot turns off when empty
            stub.streams = []
            off_res = api._poll_live_notifications_once()
            self.assertEqual(off_res["items"], [])
            self.assertFalse(off_res["unread"])

    def test_v107_cpu_stats_enrichment_compact_cache_and_live_optimizations(self) -> None:
        from app.main import Api
        from app.storage import AppStorage

        # 1. CSS scoping & JS CPU optimizations
        self.assertNotIn("\ndiv:has(", LIVE_CHAT_RANKING_CSS)
        self.assertIn("aside#aside-chatting div:has(", LIVE_CHAT_RANKING_CSS)
        self.assertIn("}, 3000);", LIVE_AUTO_SETUP_JS)
        self.assertIn("lastVideoEl.isConnected", LIVE_AUTO_SETUP_JS)
        self.assertIn("cachedVideo", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("track.kind !== 'metadata'", LIVE_LATENCY_MONITOR_JS)

        read_metrics_src = LIVE_LATENCY_MONITOR_JS.split("const readMetrics = () => {", 1)[1].split(
            "const postStats = (metrics) => {", 1
        )[0]
        self.assertLess(read_metrics_src.index("_getLiveLatency"), read_metrics_src.index("readIngestTimestampFromTracks"))
        self.assertLess(read_metrics_src.index("__getPlayerPdt"), read_metrics_src.index("readIngestTimestampFromTracks"))

        # 2. Compact deferred stats persistence (persist=False -> flush_stats_cache)
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            storage = AppStorage(config_path=cfg)
            storage.upsert_channel_stats({"ch_c": {"followerCount": 123, "totalLiveHours": 45, "liveId": 1}}, persist=False)
            self.assertFalse(storage.stats_cache_path.exists())
            storage.flush_stats_cache()
            self.assertTrue(storage.stats_cache_path.exists())
            raw_text = storage.stats_cache_path.read_text(encoding="utf-8")
            self.assertNotIn("\n", raw_text)

            # 3. _start_stats_enrichment non-cancellation + failed channel cooldown
            api = Api(storage=storage, smoke_mode=True)
            gate = threading.Event()
            batch_calls: list[list[str]] = []

            def _blocking_batch(cids, *, max_workers=4, cancel_event=None, batch_cb=None):
                batch_calls.append(list(cids))
                gate.wait(timeout=3.0)
                if cancel_event and cancel_event.is_set():
                    return {}
                if batch_cb:
                    batch_cb(
                        {
                            "ch_ok": {"followerCount": 500, "totalLiveHours": 10},
                            "ch_fail": {"followerCount": None, "totalLiveHours": None},
                        },
                        len(cids),
                        len(cids),
                    )
                return {}

            api._client.fetch_channels_stats_batch = _blocking_batch  # type: ignore[method-assign]
            try:
                r1 = api._start_stats_enrichment(["ch_ok", "ch_fail"], mode="filter")
                self.assertTrue(r1["started"])
                # "visible" and duplicate "filter" subset must NOT cancel active "filter" job
                r_vis = api._start_stats_enrichment(["ch_ok"], mode="visible")
                self.assertFalse(r_vis["started"])
                r_dup = api._start_stats_enrichment(["ch_ok"], mode="filter")
                self.assertFalse(r_dup["started"])
            finally:
                gate.set()

            for _ in range(40):
                if not api._stats_enrich_state.get("running"):
                    break
                time.sleep(0.05)

            self.assertEqual(len(batch_calls), 1)
            self.assertTrue(api._is_stats_failed_cooled_down("ch_fail", time.time()))
            r_retry_fail = api._start_stats_enrichment(["ch_fail"], mode="visible")
            self.assertFalse(r_retry_fail["started"])

        # 4. LivePaneManager coalescing latency dispatcher deduplicates identical signatures
        lat_calls: list[tuple[int, str, float | None]] = []
        lat_done = threading.Event()

        def _on_lat(idx: int, cid: str, st: dict[str, Any]) -> None:
            lat_calls.append((idx, cid, st.get("latencySec")))
            if st.get("latencySec") == 2.5:
                lat_done.set()

        mgr = LivePaneManager(on_latency_stats=_on_lat)
        with mgr._lock:
            mgr._slots[0]["active"] = True
            mgr._slots[0]["channel_id"] = "ch_lat_dedup"
        msg_1a = json.dumps({"type": "chzzk_latency_stats", "channelId": "ch_lat_dedup", "latencySec": 1.21, "source": "liveInfo", "catchingUp": False, "playbackRate": 1.0})
        msg_1b = json.dumps({"type": "chzzk_latency_stats", "channelId": "ch_lat_dedup", "latencySec": 1.24, "source": "liveInfo", "catchingUp": False, "playbackRate": 1.0})
        msg_2 = json.dumps({"type": "chzzk_latency_stats", "channelId": "ch_lat_dedup", "latencySec": 2.50, "source": "liveInfo", "catchingUp": False, "playbackRate": 1.0})
        mgr._handle_slot_web_message(0, msg_1a)
        mgr._handle_slot_web_message(0, msg_1b)
        mgr._handle_slot_web_message(0, msg_2)
        self.assertTrue(lat_done.wait(timeout=2.0))
        self.assertLessEqual(len(lat_calls), 2)
        self.assertEqual(lat_calls[-1], (0, "ch_lat_dedup", 2.5))

    def test_v108_notifications_latency_block_toggle_and_live_autosetup(self) -> None:
        from app.chzzk_api import FOLLOWINGS_LIVE_URL, FOLLOWINGS_LIVES_URL
        from app.main import Api
        from app.storage import CHANNEL_STATS_TTL_SECONDS, AppStorage

        # 1. 1h stats cache constant
        self.assertEqual(CHANNEL_STATS_TTL_SECONDS, 3600)

        # 2. Top-level serverTimestamp parsing & min-RTT selection
        c = ChzzkApiClient(timeout=5.0)
        samples_iter = iter([
            {"serverTimestamp": 1_797_150_879_061},
            {"content": {"serverTimestamp": 1_797_150_879_062}},
            {"serverTimestamp": 1_797_150_879_063},
        ])
        c._get_json = lambda _u: next(samples_iter)  # type: ignore[method-assign]
        off = c.fetch_server_clock_offset_ms()
        self.assertIsInstance(off, float)

        # 3. fetch_following_live_streams prioritizes following-lives?sortType=LATEST & parses liveOpenDate
        class _FakeResp:
            def __init__(self, payload: dict[str, Any]) -> None:
                self.status_code = 200
                self.ok = True
                self.text = "1"
                self._payload = payload

            def json(self) -> dict[str, Any]:
                return self._payload

        seen_calls: list[tuple[str, Any]] = []

        class _FakeSess:
            def get(self, url: str, params: Any = None, **_kw: Any) -> _FakeResp:
                seen_calls.append((url, params))
                if url == FOLLOWINGS_LIVES_URL:
                    return _FakeResp(
                        {
                            "content": {
                                "followingList": [
                                    {
                                        "channel": {"channelId": "c_late", "channelName": "최근방송", "openLive": True},
                                        "liveInfo": {
                                            "liveId": 102,
                                            "liveTitle": "나중에 켠 방송",
                                            "liveOpenDate": "2026-12-13 16:00:00",
                                        },
                                        "notification": True,
                                    },
                                    {
                                        "channel": {"channelId": "c_early", "channelName": "이전방송", "openLive": True},
                                        "liveInfo": {
                                            "liveId": 101,
                                            "liveTitle": "먼저 켠 방송",
                                            "openDate": "2026-12-13 14:00:00",
                                        },
                                        "notification": True,
                                    },
                                ]
                            }
                        }
                    )
                return _FakeResp({"content": {"followingList": []}})

        c.set_cookies("aut", "ses")
        c.session = _FakeSess()  # type: ignore[assignment]
        fl_res = c.fetch_following_live_streams()
        self.assertTrue(fl_res["ok"])
        self.assertEqual(seen_calls[0], (FOLLOWINGS_LIVES_URL, {"sortType": "LATEST"}))
        self.assertNotIn(FOLLOWINGS_LIVE_URL, [u for u, _p in seen_calls])
        self.assertEqual([s["channelId"] for s in fl_res["streams"]], ["c_late", "c_early"])
        self.assertGreater(fl_res["streams"][0]["openTimestamp"], fl_res["streams"][1]["openTimestamp"])

        # 4. _poll_live_notifications_once enriches missing openDate via live-detail fallback and sorts newest first
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            storage = AppStorage(config_path=cfg)
            api = Api(storage=storage, smoke_mode=True)

            class _EnrichStubClient:
                def has_cookies(self) -> bool:
                    return True

                def fetch_followed_channel_ids(self) -> dict[str, Any]:
                    return {"ok": True, "loggedIn": True, "channelIds": ["c_old", "c_new"], "notificationMap": {"c_old": True, "c_new": True}}

                def fetch_following_live_streams(self) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "loggedIn": True,
                        "streams": [
                            {"channelId": "c_old", "channelName": "올드", "liveId": 1, "openDate": "", "openTimestamp": 0.0, "notification": True},
                            {"channelId": "c_new", "channelName": "뉴", "liveId": 2, "openDate": "", "openTimestamp": 0.0, "notification": True},
                        ],
                    }

                def fetch_channel_live_open_info(self, cid: str) -> dict[str, Any]:
                    if cid == "c_new":
                        return {"channelId": cid, "liveId": 2, "openDate": "2026-12-13 17:10:00", "openTimestamp": 1797235800.0}
                    return {"channelId": cid, "liveId": 1, "openDate": "2026-12-13 15:10:00", "openTimestamp": 1797228600.0}

            api._client = _EnrichStubClient()  # type: ignore[assignment]
            poll_out = api._poll_live_notifications_once()
            self.assertIsNotNone(poll_out)
            self.assertEqual([it["channelId"] for it in poll_out["items"]], ["c_new", "c_old"])
            self.assertEqual(poll_out["items"][0]["openDate"], "2026-12-13 17:10:00")

            # 5. block_filter_enabled toggles blocked channels on/off in Api.query_lives()
            api.block_channel({"channelId": "ch_blk", "channelName": "차단대상"})
            api._cache["all"] = {
                "streams": [
                    {"channelId": "ch_blk", "channelName": "차단대상", "liveTitle": "블록됨", "concurrentUserCount": 200, "tags": []},
                    {"channelId": "ch_ok", "channelName": "정상", "liveTitle": "보임", "concurrentUserCount": 100, "tags": []},
                ],
                "covered_min": None,
                "covered_max": None,
                "covered_max_uptime": None,
                "fetched": True,
                "fetched_at": time.time(),
                "last_updated": "17:00:00",
            }
            q_on = api.query_lives({"block_filter_enabled": True})
            self.assertEqual([x["channelId"] for x in q_on["items"]], ["ch_ok"])
            q_off = api.query_lives({"block_filter_enabled": False})
            self.assertEqual([x["channelId"] for x in q_off["items"]], ["ch_blk", "ch_ok"])

        # 6. Auto-setup & latency JS safeguards
        self.assertIn('[class*="_dimmed_"] button', LIVE_AUTO_SETUP_JS)
        self.assertIn('[class*="_layer_"] button', LIVE_AUTO_SETUP_JS)
        self.assertIn("isNormalQualityButtonEl", LIVE_AUTO_SETUP_JS)
        self.assertIn("!isNotWideBtn", LIVE_AUTO_SETUP_JS)
        self.assertIn("d?.serverTimestamp ?? d?.content?.serverTimestamp", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("TextDecoder", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("compensateRawLatency", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("seeked", LIVE_LATENCY_MONITOR_JS)

    def test_v109_first_broadcast_days_swr_cache_and_upgrade_reset(self) -> None:
        from app.main import Api
        from app.storage import _CHANNEL_STATS_PRUNE_SECONDS, AppStorage

        self.assertEqual(_CHANNEL_STATS_PRUNE_SECONDS, 30 * 24 * 3600)

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            # Legacy config with old date filters should upgrade with clean None day bounds
            cfg.write_text(
                json.dumps(
                    {
                        "filters": {
                            "first_broadcast_start": "2026-10-01",
                            "first_broadcast_min_preset": "month",
                            "min_viewers": 5,
                        }
                    }
                ),
                encoding="utf-8",
            )
            storage = AppStorage(config_path=cfg)
            self.assertIsNone(storage.get_filters()["first_broadcast_min_days"])
            self.assertIsNone(storage.get_filters()["first_broadcast_max_days"])

            # Seed 5-day-old stats for ch_old_cache and 31-day-old stats for ch_expired_31d
            now_ts = time.time()
            five_days_ago = now_ts - (5 * 24 * 3600)
            thirtyone_days_ago = now_ts - (31 * 24 * 3600)
            storage.upsert_channel_stats(
                {
                    "ch_swr": {"followerCount": 4200, "totalLiveHours": 310, "liveId": 888},
                },
                now_ts=five_days_ago,
                persist=True,
            )
            storage.upsert_channel_stats(
                {
                    "ch_expired_31d": {"followerCount": 999, "totalLiveHours": 99, "liveId": 777},
                },
                now_ts=thirtyone_days_ago,
                persist=True,
            )

            # Simulate app restart: reload AppStorage from disk
            restarted_storage = AppStorage(config_path=cfg)
            self.assertIsNotNone(restarted_storage.get_cached_channel_stats("ch_swr", now_ts=now_ts))
            self.assertIsNone(restarted_storage.get_cached_channel_stats("ch_expired_31d", now_ts=now_ts))

            api = Api(storage=restarted_storage, smoke_mode=True)
            today_str = datetime.now(KST).strftime("%Y-%m-%d 10:00:00")
            ten_days_ago_str = (datetime.now(KST) - timedelta(days=9)).strftime("%Y-%m-%d 10:00:00")
            api._cache["all"] = {
                "streams": [
                    {
                        "channelId": "ch_swr",
                        "channelName": "캐시채널",
                        "liveId": 888,
                        "concurrentUserCount": 200,
                        "firstBroadcastDate": today_str,
                        "tags": [],
                    },
                    {
                        "channelId": "ch_expired_31d",
                        "channelName": "만료채널",
                        "liveId": 777,
                        "concurrentUserCount": 150,
                        "firstBroadcastDate": ten_days_ago_str,
                        "tags": [],
                    },
                ],
                "covered_min": None,
                "covered_max": None,
                "covered_max_uptime": None,
                "fetched": True,
                "fetched_at": now_ts,
                "last_updated": "19:00:00",
            }

            # query_lives attaches 5-day-old SWR stats immediately for display & filtering
            res_swr = api.query_lives({"min_followers": 1000})
            self.assertEqual([it["channelId"] for it in res_swr["items"]], ["ch_swr"])
            self.assertEqual(res_swr["items"][0]["followerCount"], 4200)
            self.assertEqual(res_swr["items"][0]["totalLiveHours"], 310)

            # Prevent background thread from calling real network during unit test
            api._start_stats_enrichment = lambda *_a, **_kw: {"started": False}  # type: ignore[method-assign]
            enr = api.enrich_channel_stats(["ch_swr"])
            self.assertEqual(enr["cached"]["ch_swr"]["followerCount"], 4200)
            self.assertEqual(enr["cached"]["ch_swr"]["totalLiveHours"], 310)
            # Stale (> 1h) still triggers background refresh
            self.assertEqual(enr["pendingCount"], 1)

            # first_broadcast_min_days / max_days filtering + inverted warning via query_lives
            q_day1 = api.query_lives({"first_broadcast_min_days": 1, "first_broadcast_max_days": 3})
            self.assertEqual([it["channelId"] for it in q_day1["items"]], ["ch_swr"])
            self.assertFalse(q_day1["invalidDateRange"])

            q_day10 = api.query_lives({"first_broadcast_min_days": 5, "first_broadcast_max_days": 30})
            self.assertEqual([it["channelId"] for it in q_day10["items"]], ["ch_expired_31d"])

            q_inv = api.query_lives({"first_broadcast_min_days": 30, "first_broadcast_max_days": 7})
            self.assertTrue(q_inv["invalidDateRange"])
            self.assertEqual(q_inv["items"], [])

    def test_v110_latency_clock_latch_and_stereo_audio_split(self) -> None:
        # 1. Settings default & persistence for live_audio_stereo_split
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            s1 = AppStorage(config_path=cfg)
            self.assertIs(s1.get_settings()["live_audio_stereo_split"], False)
            s1.set_settings({"live_audio_stereo_split": True})
            s2 = AppStorage(config_path=cfg)
            self.assertIs(s2.get_settings()["live_audio_stereo_split"], True)

        # 2. Pure helper compute_slot_audio_pans matrix
        def _slot(active: bool, cid: str = "", muted: bool = False) -> dict:
            return {"active": active, "channel_id": cid, "player_muted": muted}

        self.assertEqual(
            compute_slot_audio_pans(False, True, 2, [_slot(True, "ch_a"), _slot(True, "ch_b")]),
            ["stereo", "stereo", "stereo"],
        )
        self.assertEqual(
            compute_slot_audio_pans(True, False, 2, [_slot(True, "ch_a"), _slot(True, "ch_b")]),
            ["stereo", "stereo", "stereo"],
        )
        self.assertEqual(
            compute_slot_audio_pans(True, True, 2, [_slot(True, "ch_a"), _slot(False)]),
            ["stereo", "stereo", "stereo"],
        )
        self.assertEqual(
            compute_slot_audio_pans(True, True, 2, [_slot(True, "ch_a"), _slot(True, "ch_b")]),
            ["left", "right", "stereo"],
        )
        # 3-slot mode with exactly 2 active slots maps lower index -> left, higher -> right
        self.assertEqual(
            compute_slot_audio_pans(True, True, 3, [_slot(True, "ch_a"), _slot(False), _slot(True, "ch_c")]),
            ["left", "stereo", "right"],
        )
        # 3 active slots reverts all to stereo
        self.assertEqual(
            compute_slot_audio_pans(True, True, 3, [_slot(True, "ch_a"), _slot(True, "ch_b"), _slot(True, "ch_c")]),
            ["stereo", "stereo", "stereo"],
        )
        # Muting either stream reverts both to stereo
        self.assertEqual(
            compute_slot_audio_pans(True, True, 2, [_slot(True, "ch_a", muted=True), _slot(True, "ch_b")]),
            ["stereo", "stereo", "stereo"],
        )
        self.assertEqual(
            compute_slot_audio_pans(True, True, 2, [_slot(True, "ch_a"), _slot(True, "ch_b", muted=True)]),
            ["stereo", "stereo", "stereo"],
        )

        # 3. LivePaneManager transitions + on_audio_pan_changed callback
        pan_events: list[list[str]] = []
        done_event = threading.Event()

        def _on_pans(pans: list[str]) -> None:
            pan_events.append(list(pans))
            done_event.set()

        mgr = LivePaneManager(on_audio_pan_changed=_on_pans, slot_count=3, audio_stereo_split=False)
        mgr._window = None
        mgr.set_live_mode(True, mode="horizontal", slot_count=3)
        mgr.load_slot(0, "ch_alpha", "알파", "제목1")
        mgr.load_slot(1, "ch_beta", "베타", "제목2")
        self.assertEqual([s["audioPan"] for s in mgr.get_state()["slots"]], ["stereo", "stereo", "stereo"])

        done_event.clear()
        st = mgr.set_audio_stereo_split(True)
        self.assertTrue(st["audioStereoSplit"])
        self.assertEqual([s["audioPan"] for s in st["slots"]], ["left", "right", "stereo"])
        self.assertTrue(done_event.wait(2.0))
        self.assertEqual(pan_events[-1], ["left", "right", "stereo"])

        # Mute slot 0 via chzzk_audio_state -> reverts to stereo
        done_event.clear()
        mgr._handle_slot_web_message(0, json.dumps({"type": "chzzk_audio_state", "channelId": "ch_alpha", "muted": True}))
        self.assertEqual([s["audioPan"] for s in mgr.get_state()["slots"]], ["stereo", "stereo", "stereo"])
        self.assertTrue(mgr.get_state()["slots"][0]["playerMuted"])
        self.assertTrue(done_event.wait(2.0))
        self.assertEqual(pan_events[-1], ["stereo", "stereo", "stereo"])

        # Unmute slot 0 -> restores L/R
        done_event.clear()
        mgr._handle_slot_web_message(0, json.dumps({"type": "chzzk_audio_state", "channelId": "ch_alpha", "muted": False}))
        self.assertEqual([s["audioPan"] for s in mgr.get_state()["slots"]], ["left", "right", "stereo"])
        self.assertTrue(done_event.wait(2.0))
        self.assertEqual(pan_events[-1], ["left", "right", "stereo"])

        # Add 3rd active stream -> reverts to stereo
        mgr.load_slot(2, "ch_gamma", "감마", "제목3")
        self.assertEqual([s["audioPan"] for s in mgr.get_state()["slots"]], ["stereo", "stereo", "stereo"])

        # Close middle slot (slot 1) -> slots 0 and 2 split L/R
        mgr.close_slot(1)
        self.assertEqual([s["audioPan"] for s in mgr.get_state()["slots"]], ["left", "stereo", "right"])

        # Trim slot count to 2 -> only slot 0 remains active -> reverts to stereo
        mgr.set_slot_count(2)
        self.assertEqual([s["audioPan"] for s in mgr.get_state()["slots"]], ["stereo", "stereo", "stereo"])

        # 4. JS static & structural verification for latency latch & Web Audio mono-downmix
        self.assertIn("clockModeLocked", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("minDiffComp", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("minDiffRaw", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("pendingJumpSec", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("window.__chzzkLatencyDebug", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("syncTrackedVideo(v);", LIVE_LATENCY_MONITOR_JS)

        self.assertIn("createMediaElementSource", LIVE_AUDIO_PAN_JS)
        self.assertIn("window.__chzzkAudioPanNodes", LIVE_AUDIO_PAN_JS)
        self.assertIn("if (targetMode === 'stereo' && !entry)", LIVE_AUDIO_PAN_JS)
        self.assertIn("if (ctx.state !== 'running')", LIVE_AUDIO_PAN_JS)
        self.assertIn("ll: 0.5, rl: 0.5, lr: 0.0, rr: 0.0", LIVE_AUDIO_PAN_JS)
        self.assertIn("ll: 0.0, rl: 0.0, lr: 0.5, rr: 0.5", LIVE_AUDIO_PAN_JS)
        self.assertIn("ll: 1.0, rl: 0.0, lr: 0.0, rr: 1.0", LIVE_AUDIO_PAN_JS)
        self.assertIn("chzzk_audio_state", LIVE_AUDIO_PAN_JS)
        self.assertIn('"left"', build_audio_pan_js("left"))
        self.assertIn('"stereo"', build_audio_pan_js("invalid"))

        # Optional Node runtime check for clock latch & consecutive jump smoothing
        import shutil
        import subprocess
        if shutil.which("node"):
            js_probe = r"""
const assert = (cond, msg) => { if (!cond) { console.error('FAIL:', msg); process.exit(1); } };
let clockMode = 'compensated', clockModeLocked = false, minDiffComp = Infinity, minDiffRaw = Infinity, clockProbeCount = 0, lastClockOffsetMs = null;
const resetClockLatch = () => { clockMode = 'compensated'; clockModeLocked = false; minDiffComp = Infinity; minDiffRaw = Infinity; clockProbeCount = 0; };
let offMs = -2700, nowMs = 1700000010000;
const getClockOffsetMs = () => offMs;
const getServerNowMs = () => nowMs + getClockOffsetMs();
const compensateRawLatency = (rawMs, pdtMs) => {
  const rawSec = rawMs / 1000, o = getClockOffsetMs(), compSec = (rawMs + o) / 1000;
  if (lastClockOffsetMs !== null && Math.abs(o - lastClockOffsetMs) > 250) resetClockLatch();
  lastClockOffsetMs = o;
  let chosenSec = compSec;
  if (Math.abs(o) > 250) {
    if (!clockModeLocked) {
      if (compSec < -0.5 && rawSec >= 0.5) { clockMode = 'raw'; clockModeLocked = true; }
      else if (typeof pdtMs === 'number' && pdtMs > 1e12) {
        const pdtServerSec = (getServerNowMs() - pdtMs) / 1000;
        minDiffComp = Math.min(minDiffComp, pdtServerSec - compSec);
        minDiffRaw = Math.min(minDiffRaw, pdtServerSec - rawSec);
        clockProbeCount += 1;
        if (clockProbeCount >= 4) {
          clockMode = (Math.abs(minDiffRaw) + 0.35 < Math.abs(minDiffComp)) ? 'raw' : 'compensated';
          clockModeLocked = true;
        }
      }
    }
    chosenSec = clockMode === 'raw' ? rawSec : compSec;
  }
  return chosenSec < 0 ? 0 : chosenSec;
};
// Simulate sawtooth pdtServerSec oscillating 3.6s .. 6.5s while rawMs=6300 & offset=-2700 (true=3.6s)
const pdtDeltas = [3.6, 5.2, 6.4, 3.8, 6.5, 3.7, 6.3, 4.0];
const out = pdtDeltas.map((d) => compensateRawLatency(6300, getServerNowMs() - d * 1000));
assert(clockModeLocked === true && clockMode === 'compensated', 'expected compensated latch');
assert(out.every((v) => Math.abs(v - 3.6) < 0.05), 'unexpected oscillation: ' + JSON.stringify(out));
console.log('NODE_LATCH_OK');
"""
            res = subprocess.run(["node", "-e", js_probe], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, f"node failed: {res.stderr}")
            self.assertIn("NODE_LATCH_OK", res.stdout)

    def test_v111_live_1080p_modes_cdp_and_m3u8_rewrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            s1 = AppStorage(config_path=cfg)
            self.assertEqual(s1.get_settings()["live_1080p_mode"], "auto")
            for mode in ("auto", "ua_spoof", "m3u8_rewrite", "off"):
                self.assertEqual(s1.set_settings({"live_1080p_mode": mode})["live_1080p_mode"], mode)
            self.assertEqual(s1.set_settings({"live_1080p_mode": "bogus"})["live_1080p_mode"], "auto")

        cdp = build_macos_ua_override_params("134.0.3124.93")
        self.assertIn("Macintosh; Intel Mac OS X 10_15_7", cdp["userAgent"])
        self.assertIn("Chrome/134.0.0.0", cdp["userAgent"])
        self.assertEqual(cdp["platform"], "MacIntel")
        self.assertEqual(cdp["userAgentMetadata"]["platform"], "macOS")
        self.assertEqual(cdp["userAgentMetadata"]["mobile"], False)
        self.assertEqual(cdp["userAgentMetadata"]["fullVersionList"][0]["version"], "134.0.3124.93")

        self.assertIn('"rewriteActive": false', build_1080p_config_js("auto", False))
        self.assertIn('"rewriteActive": true', build_1080p_config_js("auto", True))
        self.assertIn('"rewriteActive": true', build_1080p_config_js("m3u8_rewrite", False))
        self.assertIn('"rewriteActive": false', build_1080p_config_js("ua_spoof", True))
        self.assertIn('"rewriteActive": false', build_1080p_config_js("off", True))
        self.assertIn("__chzzkActivate1080pFallback", LIVE_INIT_DOCUMENT_JS)
        self.assertIn("__chzzkActivate1080pFallback", LIVE_AUTO_SETUP_JS)
        self.assertIn("#EXT-X-STREAM-INF", LIVE_INIT_DOCUMENT_JS)

        class _DummyCore:
            def __init__(self) -> None:
                self.scripts: list[str] = []

            def ExecuteScriptAsync(self, script: str) -> None:
                self.scripts.append(script)

        mgr = LivePaneManager(live_1080p_mode="auto")
        mgr.set_live_mode(True)
        mgr.load_slot(0, "ch_1080_a", "스트리머", "제목")
        core = _DummyCore()
        self.assertTrue(mgr._handle_navigation_starting(core, 0, "naverliveconnector://start?token=abc"))
        self.assertTrue(mgr.get_state()["slots"][0]["fallback1080pActive"])
        self.assertEqual(mgr._handle_new_window_request(core, 0, "naverliveconnector://start"), "ignored")

        mgr.reload_slot(0)
        self.assertFalse(mgr.get_state()["slots"][0]["fallback1080pActive"])

        mgr._handle_slot_web_message(
            0,
            json.dumps({"type": "chzzk_1080p_fallback", "channelId": "ch_1080_a", "reason": "normal_quality_prompt"}),
        )
        self.assertTrue(mgr.get_state()["slots"][0]["fallback1080pActive"])

        self.assertEqual(mgr.set_live_1080p_mode("off"), "off")
        self.assertFalse(mgr._handle_navigation_starting(core, 0, "naverliveconnector://start"))

    def test_v112_safe_buffer_catchup_and_smooth_auto_refresh(self) -> None:
        # 1. Storage defaults, 0.5-step clamping, and upgrade ignoring legacy auto_latency_threshold
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Path(tmpdir) / "config.json"
            cfg.write_text(
                json.dumps(
                    {
                        "settings": {
                            "auto_latency_enabled": True,
                            "auto_latency_threshold": 15,
                            "latency_min_buffer_sec": 2.74,
                        }
                    }
                ),
                encoding="utf-8",
            )
            s = AppStorage(config_path=cfg)
            st = s.get_settings()
            self.assertIs(st["auto_latency_enabled"], True)
            self.assertNotIn("auto_latency_threshold", st)
            self.assertEqual(st["latency_min_buffer_sec"], 2.5)
            self.assertEqual(s.set_settings({"latency_min_buffer_sec": 0.1})["latency_min_buffer_sec"], 1.0)
            self.assertEqual(s.set_settings({"latency_min_buffer_sec": 9.9})["latency_min_buffer_sec"], 4.0)
            self.assertEqual(s.set_settings({"latency_min_buffer_sec": 3.26})["latency_min_buffer_sec"], 3.5)

        # 2. LivePaneManager preserves bufferState/safeBufferSec and enforces 45s reload cooldown
        mgr = LivePaneManager()
        with mgr._lock:
            mgr._slots[0]["active"] = True
            mgr._slots[0]["channel_id"] = "ch_buf_1"
        mgr._handle_slot_web_message(
            0,
            json.dumps(
                {
                    "type": "chzzk_latency_stats",
                    "channelId": "ch_buf_1",
                    "latencySec": 4.2,
                    "bufferSec": 1.3,
                    "safeBufferSec": 2.5,
                    "bufferState": "cushion",
                    "source": "liveInfo",
                    "playbackRate": 0.96,
                    "catchingUp": False,
                }
            ),
        )
        lat_st = mgr.get_state()["slots"][0]["latencyStats"]
        self.assertEqual(lat_st["bufferState"], "cushion")
        self.assertEqual(lat_st["safeBufferSec"], 2.5)

        # 3. Structural checks for A+B+C + smooth buffer refresh (no seekable jump, no old threshold trigger)
        self.assertNotIn("v.seekable", LIVE_LATENCY_MONITOR_JS)
        self.assertNotIn("autoThreshold", LIVE_LATENCY_MONITOR_JS)
        self.assertNotIn("metrics.latencySec >= threshold", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("bufEnd - safeBuf", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("trySkipBufferGap", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("triggerInPlayerSoftRefresh", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("bufferBackoffSec", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("setPlaybackRateSafe(v, 0.96)", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("setPlaybackRateSafe(v, 0.95)", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("setPlaybackRateSafe(v, 1.04)", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("addEventListener('waiting'", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("addEventListener('stalled'", LIVE_LATENCY_MONITOR_JS)
        self.assertIn("reloadRequestedAt) >= 45000", LIVE_LATENCY_MONITOR_JS)

        # 4. Optional Node runtime check for safe-buffer seek, gap skip, and stall backoff math
        import shutil
        import subprocess
        if shutil.which("node"):
            js_probe = r"""
const assert = (cond, msg) => { if (!cond) { console.error('FAIL:', msg); process.exit(1); } };
// Safe instant jump uses bufEnd only (never seekEnd > bufEnd)
const safeBuf = 2.0;
const cur = 10.0, bufEnd = 15.0;
const curBuf = Math.max(0, bufEnd - cur);
assert(curBuf > safeBuf + 0.5, 'should jump');
const target = Math.max(cur, bufEnd - safeBuf);
assert(target === 13.0, 'expected 13.0, got ' + target);
assert(bufEnd - target === safeBuf, 'must keep safeBuf remaining');

// Stall backoff +0.5s capped at 4.0s
const baseMin = 2.0;
let backoff = 0;
for (let i = 0; i < 6; i++) {
  const maxBackoff = Math.max(0, 4.0 - baseMin);
  backoff = Math.min(maxBackoff, Number((backoff + 0.5).toFixed(2)));
}
assert(baseMin + backoff === 4.0, 'expected cap 4.0');

// Soft-landing speed taper
const taper = (buf, sb, active) => {
  const excess = buf - sb;
  if (excess <= 0.45) return Math.min(active, 1.05);
  if (excess <= 1.0) return Math.min(active, 1.1);
  return active;
};
assert(taper(4.0, 2.0, 1.4) === 1.4, 'full speed far from floor');
assert(taper(2.8, 2.0, 1.4) === 1.1, 'taper to 1.1 near floor');
assert(taper(2.3, 2.0, 1.4) === 1.05, 'taper to 1.05 right above floor');
console.log('NODE_V112_OK');
"""
            res = subprocess.run(["node", "-e", js_probe], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, f"node failed: {res.stderr}")
            self.assertIn("NODE_V112_OK", res.stdout)


class LiveApiSmokeTests(unittest.TestCase):
    def test_fetch_talk_first_page_and_user_status(self) -> None:
        client = ChzzkApiClient(timeout=10.0)
        status = client.get_user_status()
        self.assertIn("loggedIn", status)
        self.assertFalse(status["loggedIn"])

        items = client.fetch_lives(talk_only=True, max_pages=1)
        self.assertGreater(len(items), 0)
        self.assertTrue(items[0]["channelId"])
        self.assertEqual(items[0]["liveCategory"].lower(), "talk")

    def test_fetch_all_range_jump_and_full_rotation(self) -> None:
        client = ChzzkApiClient(timeout=10.0)

        ranged = client.fetch_lives(talk_only=False, min_viewers=3, max_viewers=10)
        self.assertGreater(len(ranged), 0)
        for item in ranged:
            self.assertGreaterEqual(item["concurrentUserCount"], 3)
            self.assertLessEqual(item["concurrentUserCount"], 10)

        full_items = client.fetch_lives(talk_only=False)
        self.assertGreater(len(full_items), 500)

    def test_fetch_latest_uptime_capped(self) -> None:
        client = ChzzkApiClient(timeout=10.0)

        all_pages: list[int] = []
        recent_all = client.fetch_lives(
            talk_only=False,
            max_uptime_minutes=10,
            progress_cb=lambda p, _c: all_pages.append(p),
        )
        self.assertGreater(len(recent_all), 0)
        self.assertLessEqual(all_pages[-1], 30)

        talk_pages: list[int] = []
        recent_talk = client.fetch_lives(
            talk_only=True,
            max_uptime_minutes=10,
            progress_cb=lambda p, _c: talk_pages.append(p),
        )
        self.assertGreater(len(recent_talk), 0)
        self.assertLessEqual(talk_pages[-1], 10)

    def test_fetch_live_categories_and_category_lives(self) -> None:
        client = ChzzkApiClient(timeout=10.0)
        cats = client.fetch_live_categories(max_pages=2)
        self.assertGreater(len(cats), 10)
        for i in range(1, len(cats)):
            self.assertGreaterEqual(cats[i - 1]["openLiveCount"], cats[i]["openLiveCount"])

        talk_items = client.fetch_lives(category_type="ETC", category_id="talk", max_pages=1)
        self.assertGreater(len(talk_items), 0)
        self.assertEqual(talk_items[0]["liveCategory"].lower(), "talk")


if __name__ == "__main__":
    unittest.main()
