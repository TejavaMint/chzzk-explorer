(() => {
  "use strict";

  const PAGE_CHUNK_SIZE = 60;
  const BOTTOM_SCROLL_THRESHOLD_PX = 80;
  const LOAD_MORE_DELAY_MS = 60;
  const MAX_LIVE_SLOTS = 3;
  const LIVE_AUTO_ASPECT_RATIO = 1.2;

  const state = {
    filters: {
      min_viewers: null,
      max_viewers: null,
      include_tags: [],
      exclude_tags: [],
      include_tag_sets: [],
      exclude_tag_sets: [],
      include_mode: "or",
      talk_only: false,
      category_type: "",
      category_id: "",
      category_value: "",
      follow_filter: "all",
      sort_by: "popular",
      first_broadcast_min_days: null,
      first_broadcast_max_days: null,
      uptime_preset: "",
      uptime_min_minutes: null,
      uptime_max_minutes: null,
      min_followers: null,
      max_followers: null,
      min_total_live_hours: null,
      max_total_live_hours: null,
      auto_refresh_enabled: false,
      auto_refresh_seconds: 60,
      auto_refresh_skip_random: true,
      auto_refresh_pause_on_scroll: true,
    },
    autoRefreshUnit: "min",
    pendingAutoRefresh: false,
    liveMode: "off",
    liveSlots: [null, null, null],
    liveSlotAudioPans: ["stereo", "stereo", "stereo"],
    liveFollowSeq: [0, 0, 0],
    liveLayoutRaf: null,
    liveAutoResizeTimer: null,
    liveDrag: null,
    suppressNextCardClick: false,
    liveTogglePromise: null,
    liveResizeObserver: null,
    categories: [],
    categorySort: "live_count",
    categoriesLoading: false,
    settings: {
      link_open_mode: "existing",
      sidebar_collapsed: false,
      collapsed_filter_sections: [],
      theme: "dark",
      accent_color: "green",
      auto_check_update: false,
      live_layout_mode: "auto",
      live_slot_count: 2,
      live_audio_stereo_split: false,
      live_1080p_mode: "auto",
      latency_correction_mode: "instant",
      latency_smooth_speed: 1.1,
      auto_latency_enabled: false,
      latency_min_buffer_sec: 2.0,
      auto_disable_follow_notification: false,
      hide_chat_ranking: false,
      block_filter_enabled: true,
    },
    appVersion: "v1.12",
    updateInfo: null,
    pollGen: 0,
    settingsSeq: 0,
    settingsSaveChain: Promise.resolve(),
    confirmCallback: null,
    includeTagsExpanded: false,
    excludeTagsExpanded: false,
    tagSetsMeta: {},
    tagsetHoverTimer: null,
    tagsetHideTimer: null,
    searchQuery: "",
    blockedChannels: {},
    followedChannelIds: new Set(),
    followedNotifications: {},
    followPendingChannels: new Set(),
    channelStats: {},
    liveNotifications: { items: [], unread: false },
    notifDropdownOpen: false,
    statsEnrichment: { running: false, done: 0, total: 0, mode: "" },
    statsEnrichTimer: null,
    statsRequeryTimer: null,
    user: { loggedIn: false, nickname: "", profileImageUrl: "" },
    baseFilteredItems: [],
    allFilteredItems: [],
    localRandomSeed: 1,
    renderedCount: 0,
    renderedCardsByChannel: new Map(),
    totalCached: 0,
    lastUpdatedAt: "",
    lastFetchRevision: -1,
    lastPartialRevision: -1,
    queryLivesRpcCount: 0,
    isFetching: false,
    smokeMode: false,
    nextAutoRefreshAt: 0,
    autoRefreshTimer: null,
    dateWatcherTimer: null,
    pollTimer: null,
    loginPollTimer: null,
    debounceTimer: null,
    searchDebounceTimer: null,
    dateDebounceTimer: null,
    uptimeDebounceTimer: null,
    followerDebounceTimer: null,
    totalHoursDebounceTimer: null,
    categorySearchTimer: null,
    blockedSearchTimer: null,
    mainScrollRaf: null,
    observer: null,
    isLoadingMore: false,
    loadMoreTimer: null,
    renderGeneration: 0,
    scrollResizeRaf: null,
    querySeq: 0,
    lastQueryPromise: null,
  };

  const UPTIME_PRESET_MAX = {
    "5m": 5,
    "10m": 10,
    "30m": 30,
    "60m": 60,
    "120m": 120,
    "180m": 180,
    "360m": 360,
    "720m": 720,
    "1440m": 1440,
    "2880m": 2880,
  };

  const UPTIME_MINUTES_TO_PRESET = Object.fromEntries(
    Object.entries(UPTIME_PRESET_MAX).map(([k, v]) => [v, k])
  );

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  function apiCall(method, ...args) {
    if (!window.pywebview || !window.pywebview.api || typeof window.pywebview.api[method] !== "function") {
      return Promise.reject(new Error(`Bridge method unavailable: ${method}`));
    }
    return window.pywebview.api[method](...args);
  }

  function formatNumber(n) {
    return Number(n || 0).toLocaleString("ko-KR");
  }

  function parseOpenTimestampMs(openDateStr) {
    if (!openDateStr) return 0;
    const raw = String(openDateStr).trim();
    if (!raw) return 0;
    let normalized = raw.replace(" ", "T");
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(normalized)) {
      normalized += "+09:00";
    }
    const parsed = new Date(normalized);
    const ms = parsed.getTime();
    return Number.isNaN(ms) ? 0 : ms;
  }

  function formatUptime(openDateStr) {
    const startMs = parseOpenTimestampMs(openDateStr);
    if (startMs <= 0) return "";
    const diffMin = Math.max(0, Math.floor((Date.now() - startMs) / 60000));
    if (diffMin < 60) return `${diffMin}분`;
    const hours = Math.floor(diffMin / 60);
    const mins = diffMin % 60;
    return mins > 0 ? `${hours}시간 ${mins}분` : `${hours}시간`;
  }

  function formatOpenClockTime(openDateStr) {
    const startMs = parseOpenTimestampMs(openDateStr);
    if (startMs > 0) {
      const dt = new Date(startMs);
      const hh = String(dt.getHours()).padStart(2, "0");
      const mm = String(dt.getMinutes()).padStart(2, "0");
      return `${hh}:${mm}`;
    }
    const m = String(openDateStr || "").match(/\b(\d{2}):(\d{2})(?::\d{2})?/);
    return m ? `${m[1]}:${m[2]}` : "";
  }

  function formatFirstBroadcastInfo(dateStr) {
    if (!dateStr) return null;
    const m = String(dateStr).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return null;
    const fullYear = Number(m[1]);
    const shortYear = m[1].slice(-2);
    const month = Number(m[2]);
    const day = Number(m[3]);

    const firstMidnight = new Date(fullYear, month - 1, day);
    const now = new Date();
    const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const diffDays = Math.round((todayMidnight.getTime() - firstMidnight.getTime()) / 86400000);
    const dayCount = Math.max(1, diffDays + 1);

    return {
      daysLabel: `${dayCount}일차`,
      dateLabel: `${shortYear}년 ${month}월 ${day}일`,
    };
  }

  function parseFirstBroadcastDaysInput(val, isMax = false) {
    const trimmed = String(val || "").trim();
    if (!trimmed || trimmed === "무제한") return null;
    const digits = trimmed.replace(/[^\d]/g, "");
    if (!digits) return null;
    const num = Number.parseInt(digits, 10);
    return Number.isNaN(num) || num <= 0 ? null : num;
  }

  function formatFirstBroadcastDaysInput(val, isMax = false) {
    if (val === null || val === undefined) {
      return isMax ? "무제한" : "1일차";
    }
    const n = Math.max(1, Number.parseInt(val, 10) || 1);
    return `${formatNumber(n)}일차`;
  }

  function escapeText(str) {
    const div = document.createElement("div");
    div.textContent = str == null ? "" : String(str);
    return div.innerHTML;
  }

  function showToast(message, actionLabel = null, onAction = null, durationMs = 4500) {
    const container = $("toastContainer");
    const toast = document.createElement("div");
    toast.className = "toast";

    const msgSpan = document.createElement("span");
    msgSpan.textContent = message;
    toast.appendChild(msgSpan);

    if (actionLabel && typeof onAction === "function") {
      const btn = document.createElement("button");
      btn.className = "toast-action";
      btn.textContent = actionLabel;
      btn.addEventListener("click", () => {
        onAction();
        toast.remove();
      });
      toast.appendChild(btn);
    }

    container.appendChild(toast);
    setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, durationMs);
  }

  function syncViewerInputsFromState() {
    const minVal = state.filters.min_viewers ?? 0;
    const maxVal = state.filters.max_viewers;
    $("minViewersInput").value = String(minVal);
    $("maxViewersInput").value = maxVal == null ? "무제한" : String(maxVal);
    syncSectionClearButtons();
  }

  function syncCategoryUi() {
    const hasCategory = Boolean(state.filters.category_id);
    const label = hasCategory
      ? (state.filters.category_value || state.filters.category_id)
      : "미지정";
    const valEl = $("currentCategoryValue");
    if (valEl) {
      valEl.textContent = label;
      valEl.classList.toggle("active", hasCategory);
    }
    const titleEl = $("currentCategoryTitle");
    if (titleEl) {
      titleEl.title = `현재 카테고리 : ${label}`;
    }
    const isTalk =
      hasCategory &&
      String(state.filters.category_id || "").toLowerCase() === "talk" &&
      (!state.filters.category_type || String(state.filters.category_type).toUpperCase() === "ETC");
    const talkBtn = $("talkCategoryBtn");
    if (talkBtn) {
      talkBtn.classList.toggle("active", isTalk);
    }
    syncSectionClearButtons();
  }

  function syncSectionClearButtons() {
    const clearCat = $("clearCategoryBtn");
    if (clearCat) {
      clearCat.classList.toggle("hidden", !state.filters.category_id);
    }

    const minV = state.filters.min_viewers;
    const maxV = state.filters.max_viewers;
    const hasMinV = minV !== null && minV !== undefined && minV > 0;
    const hasMaxV = maxV !== null && maxV !== undefined;
    const clearViewer = $("clearViewerRangeBtn");
    if (clearViewer) clearViewer.classList.toggle("hidden", !hasMinV && !hasMaxV);
    const clearMinV = $("clearMinViewerBtn");
    if (clearMinV) clearMinV.classList.toggle("hidden", !hasMinV);
    const clearMaxV = $("clearMaxViewerBtn");
    if (clearMaxV) clearMaxV.classList.toggle("hidden", !hasMaxV);

    const fMin = state.filters.min_followers;
    const fMax = state.filters.max_followers;
    const hasMinF = fMin !== null && fMin !== undefined && fMin > 0;
    const hasMaxF = fMax !== null && fMax !== undefined;
    const clearFollowers = $("clearFollowersRangeBtn");
    if (clearFollowers) clearFollowers.classList.toggle("hidden", !hasMinF && !hasMaxF);
    const clearMinF = $("clearMinFollowersBtn");
    if (clearMinF) clearMinF.classList.toggle("hidden", !hasMinF);
    const clearMaxF = $("clearMaxFollowersBtn");
    if (clearMaxF) clearMaxF.classList.toggle("hidden", !hasMaxF);

    const dMin = state.filters.first_broadcast_min_days;
    const dMax = state.filters.first_broadcast_max_days;
    const hasDateMin = dMin !== null && dMin !== undefined && dMin >= 1;
    const hasDateMax = dMax !== null && dMax !== undefined && dMax >= 1;
    const clearDate = $("clearFirstBroadcastBtn");
    if (clearDate) clearDate.classList.toggle("hidden", !hasDateMin && !hasDateMax);
    const clearDateMin = $("clearFirstBroadcastMinBtn");
    if (clearDateMin) clearDateMin.classList.toggle("hidden", !hasDateMin);
    const clearDateMax = $("clearFirstBroadcastMaxBtn");
    if (clearDateMax) clearDateMax.classList.toggle("hidden", !hasDateMax);

    const uMin = state.filters.uptime_min_minutes;
    const uMax = state.filters.uptime_max_minutes;
    const hasUptimeMin = uMin !== null && uMin !== undefined && uMin > 0;
    const hasUptimeMax = uMax !== null && uMax !== undefined;
    const clearUptime = $("clearUptimeBtn");
    if (clearUptime) {
      clearUptime.classList.toggle("hidden", !state.filters.uptime_preset && !hasUptimeMin && !hasUptimeMax);
    }
    const clearUptimeMin = $("clearMinUptimeBtn");
    if (clearUptimeMin) clearUptimeMin.classList.toggle("hidden", !hasUptimeMin);
    const clearUptimeMax = $("clearMaxUptimeBtn");
    if (clearUptimeMax) clearUptimeMax.classList.toggle("hidden", !hasUptimeMax);

    const hMin = state.filters.min_total_live_hours;
    const hMax = state.filters.max_total_live_hours;
    const hasHoursMin = hMin !== null && hMin !== undefined && hMin > 0;
    const hasHoursMax = hMax !== null && hMax !== undefined;
    const clearHours = $("clearTotalHoursBtn");
    if (clearHours) clearHours.classList.toggle("hidden", !hasHoursMin && !hasHoursMax);
    const clearMinHours = $("clearMinTotalHoursBtn");
    if (clearMinHours) clearMinHours.classList.toggle("hidden", !hasHoursMin);
    const clearMaxHours = $("clearMaxTotalHoursBtn");
    if (clearMaxHours) clearMaxHours.classList.toggle("hidden", !hasHoursMax);

    const clearInc = $("clearIncludeTagsBtn");
    if (clearInc) {
      clearInc.classList.toggle("hidden", (state.filters.include_tag_sets || []).length === 0);
    }
    const clearExc = $("clearExcludeTagsBtn");
    if (clearExc) {
      clearExc.classList.toggle("hidden", (state.filters.exclude_tag_sets || []).length === 0);
    }
  }

  function syncFollowFilterUi() {
    const section = $("followFilterSection");
    const isLoggedIn = Boolean(state.user && state.user.loggedIn);
    if (!isLoggedIn && state.filters.follow_filter !== "all") {
      state.filters.follow_filter = "all";
    }
    if (section) {
      section.classList.toggle("hidden", !isLoggedIn);
    }
    document.querySelectorAll("#followFilterGroup .category-action-btn").forEach((btn) => {
      btn.classList.toggle("active", isLoggedIn && btn.dataset.followFilter === state.filters.follow_filter);
    });
    syncSectionClearButtons();
  }

  function parseMinFollowerInput(val) {
    const digits = String(val || "").replace(/[^\d]/g, "");
    if (!digits) return 0;
    const num = Number.parseInt(digits, 10);
    return Number.isNaN(num) ? 0 : Math.max(0, num);
  }

  function parseMaxFollowerInput(val) {
    const trimmed = String(val || "").trim();
    if (trimmed === "" || trimmed === "무제한") return null;
    const digits = trimmed.replace(/[^\d]/g, "");
    if (!digits) return null;
    const num = Number.parseInt(digits, 10);
    return Number.isNaN(num) ? null : Math.max(0, num);
  }

  function formatFollowerInput(val, isMax) {
    if (val === null || val === undefined) {
      return isMax ? "무제한" : "0";
    }
    const n = Math.max(0, Number.parseInt(val, 10) || 0);
    if (!isMax && n <= 0) return "0";
    return formatNumber(n);
  }

  function syncFollowerInputs(skipTextInputs = false) {
    const fMin = state.filters.min_followers;
    const fMax = state.filters.max_followers;
    document.querySelectorAll("#minFollowerPresets .preset-btn").forEach((btn) => {
      const target = Number.parseInt(btn.dataset.value, 10);
      btn.classList.toggle("active", fMin !== null && fMin !== undefined && fMin > 0 && target === fMin);
    });
    document.querySelectorAll("#maxFollowerPresets .preset-btn").forEach((btn) => {
      const target = Number.parseInt(btn.dataset.value, 10);
      btn.classList.toggle("active", fMax !== null && fMax !== undefined && target === fMax);
    });
    if (!skipTextInputs) {
      if ($("minFollowersInput")) $("minFollowersInput").value = formatFollowerInput(fMin, false);
      if ($("maxFollowersInput")) $("maxFollowersInput").value = formatFollowerInput(fMax, true);
    }
    syncSectionClearButtons();
  }

  function parseTotalHoursInput(val, isMax) {
    const trimmed = String(val || "").trim();
    if (!trimmed) return isMax ? null : 0;
    if (trimmed === "무제한") return isMax ? null : 0;
    const digits = trimmed.replace(/[^\d]/g, "");
    if (!digits) return isMax ? null : 0;
    const num = Number.parseInt(digits, 10);
    return Number.isNaN(num) ? (isMax ? null : 0) : Math.max(0, num);
  }

  function formatTotalHoursInput(val, isMax) {
    if (val === null || val === undefined) {
      return isMax ? "무제한" : "0시간";
    }
    const n = Math.max(0, Number.parseInt(val, 10) || 0);
    if (!isMax && n <= 0) return "0시간";
    return `${formatNumber(n)}시간`;
  }

  function syncTotalHoursInputs(skipTextInputs = false) {
    const hMin = state.filters.min_total_live_hours;
    const hMax = state.filters.max_total_live_hours;
    document.querySelectorAll("#minTotalHoursPresets .preset-btn").forEach((btn) => {
      const target = Number.parseInt(btn.dataset.hours, 10);
      btn.classList.toggle("active", hMin !== null && hMin !== undefined && hMin > 0 && target === hMin);
    });
    document.querySelectorAll("#maxTotalHoursPresets .preset-btn").forEach((btn) => {
      const target = Number.parseInt(btn.dataset.hours, 10);
      btn.classList.toggle("active", hMax !== null && hMax !== undefined && target === hMax);
    });
    if (!skipTextInputs) {
      if ($("minTotalHoursInput")) $("minTotalHoursInput").value = formatTotalHoursInput(hMin, false);
      if ($("maxTotalHoursInput")) $("maxTotalHoursInput").value = formatTotalHoursInput(hMax, true);
    }
    syncSectionClearButtons();
  }

  function syncCollapsedFilterSectionsUi() {
    const collapsed = new Set(
      Array.isArray(state.settings.collapsed_filter_sections)
        ? state.settings.collapsed_filter_sections
        : []
    );
    document.querySelectorAll(".filter-section[data-filter-section]").forEach((sec) => {
      const key = sec.dataset.filterSection;
      const isCollapsed = collapsed.has(key);
      sec.classList.toggle("section-collapsed", isCollapsed);
      const btn = sec.querySelector(`.section-collapse-btn[data-collapse-section="${key}"]`);
      if (btn) {
        btn.setAttribute("aria-expanded", isCollapsed ? "false" : "true");
      }
    });
  }

  function syncSidebarInputsFromState() {
    syncCategoryUi();
    syncFollowFilterUi();
    syncViewerInputsFromState();
    syncFollowerInputs();

    document.querySelectorAll("#sortTabs .sort-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.sort === state.filters.sort_by);
    });
    $("reshuffleBtn").classList.toggle("hidden", state.filters.sort_by !== "random");

    highlightMatchingPreset();
    syncFirstBroadcastInputs();
    syncUptimeInputs();
    syncTotalHoursInputs();
    syncTagSetInputs();
    syncAutoRefreshUi();
    renderTagChips();
    syncCollapsedFilterSectionsUi();
    syncSectionClearButtons();
  }

  function preferredUnitForSeconds(secs) {
    return secs < 60 || secs % 60 !== 0 ? "sec" : "min";
  }

  function syncAutoRefreshUi() {
    const enabled = Boolean(state.filters.auto_refresh_enabled);
    const secs = Math.max(15, Math.min(86400, Number.parseInt(state.filters.auto_refresh_seconds, 10) || 60));
    state.filters.auto_refresh_seconds = secs;

    document.querySelectorAll("#autoRefreshToggleGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", (btn.dataset.value === "on") === enabled);
    });
    $("autoRefreshOnArea").classList.toggle("hidden", !enabled);
    $("autoRefreshConfigWrap").classList.toggle("hidden", !enabled);

    document.querySelectorAll("#autoRefreshUnitGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.unit === state.autoRefreshUnit);
    });

    const inputEl = $("autoRefreshValueInput");
    if (state.autoRefreshUnit === "sec") {
      inputEl.min = "15";
      inputEl.max = "86400";
      inputEl.value = String(secs);
    } else {
      inputEl.min = "1";
      inputEl.max = "1440";
      inputEl.value = String(Math.max(1, Math.round(secs / 60)));
    }

    document.querySelectorAll("#autoRefreshPresets .preset-btn").forEach((btn) => {
      btn.classList.toggle("active", Number.parseInt(btn.dataset.seconds, 10) === secs);
    });
    $("autoRefreshSkipRandomCheckbox").checked = Boolean(state.filters.auto_refresh_skip_random);
    $("autoRefreshPauseOnScrollCheckbox").checked = Boolean(state.filters.auto_refresh_pause_on_scroll);
  }

  function isMainScrolledDown() {
    const mainArea = $("mainScrollArea");
    return Boolean(mainArea && mainArea.scrollTop > 2);
  }

  function isAutoRefreshPausedByRandom() {
    return Boolean(
      state.filters.auto_refresh_enabled &&
      state.filters.auto_refresh_skip_random &&
      state.filters.sort_by === "random"
    );
  }

  function handleAutoRefreshDue() {
    if (!state.filters.auto_refresh_enabled || isAutoRefreshPausedByRandom()) {
      state.pendingAutoRefresh = false;
      return false;
    }
    if (state.filters.auto_refresh_pause_on_scroll && isMainScrolledDown()) {
      state.pendingAutoRefresh = true;
      $("autoRefreshCountdown").textContent = "스크롤 상단 이동 시 새로고침 대기 중";
      return false;
    }
    state.pendingAutoRefresh = false;
    const secs = Math.max(15, Math.min(86400, Number.parseInt(state.filters.auto_refresh_seconds, 10) || 60));
    state.nextAutoRefreshAt = Date.now() + secs * 1000;
    $("autoRefreshCountdown").textContent = formatCountdown(secs * 1000);
    if (state.smokeMode) {
      window.__smokeTestAutoRefreshFiredCount = (window.__smokeTestAutoRefreshFiredCount || 0) + 1;
      return true;
    }
    if (!state.isFetching) {
      triggerRefresh(
        state.filters.talk_only,
        state.filters.min_viewers,
        state.filters.max_viewers,
        state.filters.uptime_max_minutes,
        state.filters.category_type,
        state.filters.category_id,
        state.filters.category_value,
        true
      );
    }
    return true;
  }

  function formatCountdown(msRemaining) {
    const totalSec = Math.max(0, Math.ceil(msRemaining / 1000));
    const h = Math.floor(totalSec / 3600);
    const m = Math.floor((totalSec % 3600) / 60);
    const s = totalSec % 60;
    if (h > 0) return `다음 새로고침까지 ${h}시간 ${m}분`;
    if (m > 0) return `다음 새로고침까지 ${m}분 ${s}초`;
    return `다음 새로고침까지 ${s}초`;
  }

  function rescheduleAutoRefresh() {
    if (state.autoRefreshTimer) {
      clearInterval(state.autoRefreshTimer);
      state.autoRefreshTimer = null;
    }

    if (!state.filters.auto_refresh_enabled) {
      state.pendingAutoRefresh = false;
      state.nextAutoRefreshAt = 0;
      $("autoRefreshCountdown").textContent = "";
      return;
    }

    if (isAutoRefreshPausedByRandom()) {
      state.pendingAutoRefresh = false;
      state.nextAutoRefreshAt = 0;
      $("autoRefreshCountdown").textContent = "랜덤 정렬 중 자동 새로고침 비활성화됨";
      return;
    }

    if (state.smokeMode) {
      state.nextAutoRefreshAt = 0;
      $("autoRefreshCountdown").textContent = state.pendingAutoRefresh ? "스크롤 상단 이동 시 새로고침 대기 중" : "";
      return;
    }

    const secs = Math.max(15, Math.min(86400, Number.parseInt(state.filters.auto_refresh_seconds, 10) || 60));
    state.nextAutoRefreshAt = Date.now() + secs * 1000;
    $("autoRefreshCountdown").textContent = state.pendingAutoRefresh
      ? "스크롤 상단 이동 시 새로고침 대기 중"
      : formatCountdown(state.nextAutoRefreshAt - Date.now());

    state.autoRefreshTimer = setInterval(() => {
      if (!state.filters.auto_refresh_enabled || state.smokeMode || isAutoRefreshPausedByRandom()) return;
      if (state.pendingAutoRefresh) {
        handleAutoRefreshDue();
        return;
      }
      const remaining = state.nextAutoRefreshAt - Date.now();
      if (remaining <= 0) {
        handleAutoRefreshDue();
        return;
      }
      $("autoRefreshCountdown").textContent = formatCountdown(remaining);
    }, 1000);
  }

  function syncFirstBroadcastInputs(skipTextInputs = false) {
    const dMin = state.filters.first_broadcast_min_days;
    const dMax = state.filters.first_broadcast_max_days;
    document.querySelectorAll("#minFirstBroadcastDaysPresets .preset-btn").forEach((btn) => {
      const target = Number.parseInt(btn.dataset.days, 10);
      btn.classList.toggle("active", dMin !== null && dMin !== undefined && dMin >= 1 && target === dMin);
    });
    document.querySelectorAll("#maxFirstBroadcastDaysPresets .preset-btn").forEach((btn) => {
      const target = Number.parseInt(btn.dataset.days, 10);
      btn.classList.toggle("active", dMax !== null && dMax !== undefined && dMax >= 1 && target === dMax);
    });

    if (!skipTextInputs) {
      if ($("minFirstBroadcastDaysInput")) {
        $("minFirstBroadcastDaysInput").value = formatFirstBroadcastDaysInput(dMin, false);
      }
      if ($("maxFirstBroadcastDaysInput")) {
        $("maxFirstBroadcastDaysInput").value = formatFirstBroadcastDaysInput(dMax, true);
      }
    }
    syncSectionClearButtons();
  }

  function formatUptimeInput(minutes, isMax = false) {
    if (minutes === null || minutes === undefined) {
      return isMax ? "무제한" : "0분";
    }
    const mins = Math.max(0, Number.parseInt(minutes, 10) || 0);
    if (mins === 0) return "0분";
    if (mins % 1440 === 0) return `${mins / 1440}일`;
    if (mins % 60 === 0) return `${mins / 60}시간`;
    if (mins >= 60) {
      const h = Math.floor(mins / 60);
      const m = mins % 60;
      return `${h}시간 ${m}분`;
    }
    return `${mins}분`;
  }

  function parseUptimeText(raw, isMax = false) {
    const trimmed = String(raw || "").trim();
    if (!trimmed) return isMax ? null : 0;
    if (isMax && trimmed === "무제한") return null;

    if (/^\d+$/.test(trimmed)) {
      return Math.max(0, Number.parseInt(trimmed, 10) || 0);
    }

    let total = 0;
    let matched = false;
    const daysM = trimmed.match(/(\d+)\s*일/);
    if (daysM) {
      total += Number.parseInt(daysM[1], 10) * 1440;
      matched = true;
    }
    const hoursM = trimmed.match(/(\d+)\s*시간/);
    if (hoursM) {
      total += Number.parseInt(hoursM[1], 10) * 60;
      matched = true;
    }
    const minsM = trimmed.match(/(\d+)\s*분/);
    if (minsM) {
      total += Number.parseInt(minsM[1], 10);
      matched = true;
    }
    if (matched) return Math.max(0, total);

    const fallback = Number.parseInt(trimmed.replace(/[^\d]/g, ""), 10);
    if (!Number.isNaN(fallback)) return Math.max(0, fallback);
    return isMax ? null : 0;
  }

  function syncUptimeInputs(skipTextInputs = false) {
    const uMin = state.filters.uptime_min_minutes;
    const uMax = state.filters.uptime_max_minutes;

    document.querySelectorAll("#minUptimePresets .preset-btn").forEach((btn) => {
      const targetMin = Number.parseInt(btn.dataset.minutes, 10);
      btn.classList.toggle("active", uMin !== null && uMin !== undefined && uMin > 0 && targetMin === uMin);
    });
    document.querySelectorAll("#maxUptimePresets .preset-btn").forEach((btn) => {
      const targetMin = Number.parseInt(btn.dataset.minutes, 10);
      btn.classList.toggle("active", uMax !== null && uMax !== undefined && targetMin === uMax);
    });

    if (!skipTextInputs) {
      $("minUptimeInput").value = formatUptimeInput(uMin === 0 ? null : uMin, false);
      $("maxUptimeInput").value = formatUptimeInput(uMax, true);
    }
    syncSectionClearButtons();
  }

  function showTagsetPopover(kind, key, anchorEl) {
    const meta = state.tagSetsMeta?.[kind]?.[key];
    const pop = $("tagsetPopover");
    if (!meta || !pop || !anchorEl) return;

    pop.innerHTML = "";
    const header = document.createElement("div");
    header.className = "tagset-popover-header";

    const titleEl = document.createElement("span");
    titleEl.className = "tagset-popover-title";
    titleEl.textContent = meta.title || key;
    header.appendChild(titleEl);

    const tags = key === "custom"
      ? (kind === "exclude" ? (state.filters.exclude_tags || []) : (state.filters.include_tags || []))
      : (Array.isArray(meta.tags) ? meta.tags : []);
    const badge = document.createElement("span");
    badge.className = kind === "exclude" ? "tagset-popover-badge exclude" : "tagset-popover-badge";
    badge.textContent = `${kind === "exclude" ? "제외" : "포함"} · ${tags.length}개`;
    header.appendChild(badge);
    pop.appendChild(header);

    if (meta.description) {
      const descEl = document.createElement("p");
      descEl.className = "tagset-popover-desc";
      descEl.textContent = meta.description;
      pop.appendChild(descEl);
    }

    const tagsWrap = document.createElement("div");
    tagsWrap.className = "tagset-popover-tags";
    if (tags.length === 0 && key === "custom") {
      const emptyEl = document.createElement("span");
      emptyEl.className = "tag-empty-hint";
      emptyEl.textContent = "등록된 커스텀 태그가 없습니다.";
      tagsWrap.appendChild(emptyEl);
    } else {
      for (const tag of tags) {
        const chip = document.createElement("span");
        chip.className = "tagset-popover-chip";
        chip.textContent = `#${tag}`;
        tagsWrap.appendChild(chip);
      }
    }
    pop.appendChild(tagsWrap);

    pop.classList.remove("hidden");

    const rect = anchorEl.getBoundingClientRect();
    const popW = pop.offsetWidth || 320;
    const popH = pop.offsetHeight || 200;
    let left = rect.right + 10;
    if (left + popW > window.innerWidth - 12) {
      left = Math.max(12, rect.left);
    }
    let top = rect.top - 6;
    if (top + popH > window.innerHeight - 12) {
      top = Math.max(12, window.innerHeight - popH - 12);
    }
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function hideTagsetPopover() {
    clearTimeout(state.tagsetHoverTimer);
    clearTimeout(state.tagsetHideTimer);
    state.tagsetHoverTimer = null;
    state.tagsetHideTimer = null;
    const pop = $("tagsetPopover");
    if (pop) pop.classList.add("hidden");
  }

  function bindTagsetHoverPopovers() {
    const bindRow = (selector, kind) => {
      document.querySelectorAll(selector).forEach((tile) => {
        const cb = tile.querySelector("input[data-tagset]");
        if (!cb) return;
        const key = cb.dataset.tagset;
        tile.addEventListener("mouseenter", () => {
          clearTimeout(state.tagsetHideTimer);
          clearTimeout(state.tagsetHoverTimer);
          state.tagsetHoverTimer = setTimeout(() => {
            showTagsetPopover(kind, key, tile);
          }, 450);
        });
        tile.addEventListener("mouseleave", () => {
          clearTimeout(state.tagsetHoverTimer);
          state.tagsetHoverTimer = null;
          clearTimeout(state.tagsetHideTimer);
          state.tagsetHideTimer = setTimeout(() => {
            hideTagsetPopover();
          }, 160);
        });
      });
    };

    bindRow("#includeTagSets .check-tile", "include");
    bindRow("#excludeTagSets .check-tile", "exclude");

    const pop = $("tagsetPopover");
    if (pop) {
      pop.addEventListener("mouseenter", () => {
        clearTimeout(state.tagsetHideTimer);
      });
      pop.addEventListener("mouseleave", () => {
        clearTimeout(state.tagsetHideTimer);
        state.tagsetHideTimer = setTimeout(() => {
          hideTagsetPopover();
        }, 120);
      });
    }

    const sidebarEl = document.querySelector(".sidebar-scroll") || document.querySelector(".sidebar");
    if (sidebarEl) {
      sidebarEl.addEventListener("scroll", hideTagsetPopover, { passive: true });
    }
  }

  function highlightMatchingPreset() {
    const minVal = state.filters.min_viewers ?? 0;
    const maxVal = state.filters.max_viewers;
    document.querySelectorAll("#minViewerPresets .preset-btn").forEach((btn) => {
      btn.classList.toggle("active", minVal > 0 && btn.dataset.value === String(minVal));
    });
    document.querySelectorAll("#maxViewerPresets .preset-btn").forEach((btn) => {
      btn.classList.toggle("active", maxVal != null && btn.dataset.value === String(maxVal));
    });
    syncSectionClearButtons();
  }

  function syncTagSetInputs() {
    const activeInc = new Set(state.filters.include_tag_sets || []);
    document.querySelectorAll("#includeTagSets input[type='checkbox']").forEach((cb) => {
      const checked = activeInc.has(cb.dataset.tagset);
      cb.checked = checked;
      const tile = cb.closest(".check-tile");
      if (tile) tile.classList.toggle("checked", checked);
    });

    const activeExc = new Set(state.filters.exclude_tag_sets || []);
    document.querySelectorAll("#excludeTagSets input[type='checkbox']").forEach((cb) => {
      const checked = activeExc.has(cb.dataset.tagset);
      cb.checked = checked;
      const tile = cb.closest(".check-tile");
      if (tile) tile.classList.toggle("checked", checked);
    });
    syncSectionClearButtons();
  }

  function syncTagVisibility() {
    const incBtn = $("toggleIncludeTagsBtn");
    const incDrawer = $("includeTagsDrawer");
    const incClearCustomBtn = $("clearIncludeCustomTagsBtn");
    const incCount = (state.filters.include_tags || []).length;
    incBtn.querySelector(".tag-toggle-label").textContent = state.includeTagsExpanded ? "▲ 태그 숨기기" : "▼ 커스텀 태그 설정";
    $("includeTagCount").textContent = incCount > 0 ? `(${incCount})` : "";
    incDrawer.classList.toggle("hidden", !state.includeTagsExpanded);
    if (incClearCustomBtn) incClearCustomBtn.classList.toggle("hidden", !state.includeTagsExpanded || incCount === 0);

    const excBtn = $("toggleExcludeTagsBtn");
    const excDrawer = $("excludeTagsDrawer");
    const excClearCustomBtn = $("clearExcludeCustomTagsBtn");
    const excCount = (state.filters.exclude_tags || []).length;
    excBtn.querySelector(".tag-toggle-label").textContent = state.excludeTagsExpanded ? "▲ 태그 숨기기" : "▼ 커스텀 태그 설정";
    $("excludeTagCount").textContent = excCount > 0 ? `(${excCount})` : "";
    excDrawer.classList.toggle("hidden", !state.excludeTagsExpanded);
    if (excClearCustomBtn) excClearCustomBtn.classList.toggle("hidden", !state.excludeTagsExpanded || excCount === 0);
  }

  function renderTagChips() {
    const incRoot = $("includeTagChips");
    incRoot.innerHTML = "";
    if (state.filters.include_tags.length === 0) {
      const empty = document.createElement("span");
      empty.className = "tag-empty-hint";
      empty.textContent = "등록된 태그가 없습니다.";
      incRoot.appendChild(empty);
    } else {
      for (const tag of state.filters.include_tags) {
        incRoot.appendChild(makeTagChip(tag, false));
      }
    }

    const excRoot = $("excludeTagChips");
    excRoot.innerHTML = "";
    if (state.filters.exclude_tags.length === 0) {
      const empty = document.createElement("span");
      empty.className = "tag-empty-hint";
      empty.textContent = "등록된 태그가 없습니다.";
      excRoot.appendChild(empty);
    } else {
      for (const tag of state.filters.exclude_tags) {
        excRoot.appendChild(makeTagChip(tag, true));
      }
    }

    syncTagVisibility();
  }

  function makeTagChip(tag, isExclude) {
    const chip = document.createElement("span");
    chip.className = isExclude ? "tag-chip exclude" : "tag-chip";

    const label = document.createElement("span");
    label.textContent = `#${tag}`;
    chip.appendChild(label);

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.title = "태그 제거";
    removeBtn.textContent = "×";
    removeBtn.addEventListener("click", () => {
      if (isExclude) {
        state.filters.exclude_tags = state.filters.exclude_tags.filter(
          (t) => t.toLowerCase() !== tag.toLowerCase()
        );
        if (state.filters.exclude_tags.length === 0) {
          state.filters.exclude_tag_sets = (state.filters.exclude_tag_sets || []).filter((k) => k !== "custom");
          syncTagSetInputs();
        }
      } else {
        state.filters.include_tags = state.filters.include_tags.filter(
          (t) => t.toLowerCase() !== tag.toLowerCase()
        );
        if (state.filters.include_tags.length === 0) {
          state.filters.include_tag_sets = (state.filters.include_tag_sets || []).filter((k) => k !== "custom");
          syncTagSetInputs();
        }
      }
      renderTagChips();
      runQuery({ skipAutoFetch: true });
    });
    chip.appendChild(removeBtn);
    return chip;
  }

  function addTagToFilter(rawTag, isExclude) {
    const parts = String(rawTag || "")
      .split(",")
      .map((s) => s.trim().replace(/^#+/, ""))
      .filter(Boolean);
    if (!parts.length) return;

    const targetKey = isExclude ? "exclude_tags" : "include_tags";
    const setKey = isExclude ? "exclude_tag_sets" : "include_tag_sets";
    const existingLower = new Set(state.filters[targetKey].map((t) => t.toLowerCase()));
    let changed = false;
    for (const p of parts) {
      if (!existingLower.has(p.toLowerCase())) {
        existingLower.add(p.toLowerCase());
        state.filters[targetKey].push(p);
        changed = true;
      }
    }
    const activeSets = Array.isArray(state.filters[setKey]) ? state.filters[setKey] : [];
    if (!activeSets.includes("custom")) {
      state.filters[setKey] = [...activeSets, "custom"];
      changed = true;
    }
    if (changed) {
      syncTagSetInputs();
      renderTagChips();
      runQuery({ skipAutoFetch: true });
    }
  }

  function renderAuthArea() {
    const root = $("authArea");
    root.innerHTML = "";
    if (state.user && state.user.loggedIn) {
      const pill = document.createElement("div");
      pill.className = "user-pill";

      if (state.user.profileImageUrl) {
        const img = document.createElement("img");
        img.className = "user-avatar";
        img.src = state.user.profileImageUrl;
        img.alt = state.user.nickname || "프로필";
        img.referrerPolicy = "no-referrer";
        pill.appendChild(img);
      }

      const name = document.createElement("span");
      name.className = "user-name";
      name.textContent = state.user.nickname || "로그인됨";
      pill.appendChild(name);

      const logoutBtn = document.createElement("button");
      logoutBtn.type = "button";
      logoutBtn.className = "btn-logout";
      logoutBtn.textContent = "로그아웃";
      logoutBtn.addEventListener("click", async () => {
        const res = await apiCall("logout");
        state.user = res.user;
        setFollowedChannelIds([], {});
        state.filters.follow_filter = "all";
        closeNotifDropdown();
        renderAuthArea();
        renderNotificationsBellAndList();
        syncFollowFilterUi();
        syncCardFollowButtons();
        refreshAllLiveSlotFollows();
        showToast("로그아웃되었습니다.");
        await triggerRefresh(state.filters.talk_only, state.filters.min_viewers, state.filters.max_viewers, state.filters.uptime_max_minutes, state.filters.category_type, state.filters.category_id, state.filters.category_value, true);
      });
      pill.appendChild(logoutBtn);
      root.appendChild(pill);
    } else {
      const btn = document.createElement("button");
      btn.id = "loginOpenBtn";
      btn.type = "button";
      btn.className = "btn btn-primary";
      btn.textContent = "로그인";
      btn.addEventListener("click", openLoginModal);
      root.appendChild(btn);
    }
    renderNotificationsBellAndList();
  }

  function setFollowedChannelIds(ids, notificationMap = null) {
    state.followedChannelIds = new Set(Array.isArray(ids) ? ids.filter(Boolean).map(String) : []);
    if (notificationMap && typeof notificationMap === "object") {
      const nextMap = {};
      for (const [k, v] of Object.entries(notificationMap)) {
        const cid = String(k || "").trim();
        if (cid && state.followedChannelIds.has(cid) && typeof v === "boolean") {
          nextMap[cid] = v;
        }
      }
      state.followedNotifications = nextMap;
    } else {
      const pruned = {};
      for (const cid of state.followedChannelIds) {
        if (typeof state.followedNotifications?.[cid] === "boolean") {
          pruned[cid] = state.followedNotifications[cid];
        }
      }
      state.followedNotifications = pruned;
    }
  }

  function applyFollowedChannelMembership(channelId, isFollowing) {
    if (!channelId) return;
    if (isFollowing) {
      state.followedChannelIds.add(channelId);
    } else {
      state.followedChannelIds.delete(channelId);
      if (state.followedNotifications) {
        delete state.followedNotifications[channelId];
      }
    }
  }

  function syncCardFollowButtons(targetChannelId = null) {
    const isLoggedIn = Boolean(state.user && state.user.loggedIn);
    document.querySelectorAll(".stream-card").forEach((card) => {
      const cid = card.dataset.channelId;
      if (targetChannelId && cid !== targetChannelId) return;
      const btn = card.querySelector(".card-follow-btn");
      if (!btn || !cid) return;
      const isFollowing = isLoggedIn && state.followedChannelIds.has(cid);
      const isBusy = state.followPendingChannels.has(cid);
      btn.classList.toggle("following", isFollowing);
      btn.disabled = isBusy;
      btn.setAttribute("aria-pressed", isFollowing ? "true" : "false");
      btn.title = isFollowing ? "팔로우 취소" : "팔로우하기";
      card.querySelector(".card-follow-pill")?.classList.toggle("is-following", isFollowing);
    });
  }

  function makeHeartIconSvg() {
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svgNS, "path");
    path.setAttribute(
      "d",
      "M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"
    );
    svg.appendChild(path);
    return svg;
  }

  function makeBellIconSvg(enabled) {
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "13");
    svg.setAttribute("height", "13");
    svg.setAttribute("fill", enabled ? "currentColor" : "none");
    svg.setAttribute("fill-opacity", enabled ? "0.22" : "0");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const bell = document.createElementNS(svgNS, "path");
    bell.setAttribute("d", "M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9");
    svg.appendChild(bell);
    const clapper = document.createElementNS(svgNS, "path");
    clapper.setAttribute("d", "M13.73 21a2 2 0 0 1-3.46 0");
    svg.appendChild(clapper);
    if (!enabled) {
      const slash = document.createElementNS(svgNS, "line");
      slash.setAttribute("x1", "2");
      slash.setAttribute("y1", "2");
      slash.setAttribute("x2", "22");
      slash.setAttribute("y2", "22");
      svg.appendChild(slash);
    }
    return svg;
  }

  async function refreshFollowedChannelsFromServer(rerenderIfFiltered = false) {
    if (!state.user || !state.user.loggedIn) {
      setFollowedChannelIds([], {});
      syncFollowFilterUi();
      syncCardFollowButtons();
      return [];
    }
    try {
      const res = await apiCall("refresh_followed_channels");
      if (res && res.loggedIn === false) {
        setFollowedChannelIds([], {});
        syncFollowFilterUi();
        syncCardFollowButtons();
        return [];
      }
      if (res && Array.isArray(res.channelIds)) {
        setFollowedChannelIds(res.channelIds, res.notificationMap || null);
        syncFollowFilterUi();
        syncCardFollowButtons();
        if (rerenderIfFiltered && state.filters.follow_filter !== "all") {
          runQuery({ skipAutoFetch: true, preserveScroll: true });
        }
        return res.channelIds;
      }
    } catch {}
    return [];
  }

  async function executeChannelFollowToggle(channelId, channelName, nextFollow) {
    if (!channelId || state.followPendingChannels.has(channelId)) return;
    state.followPendingChannels.add(channelId);
    syncCardFollowButtons(channelId);
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      if (state.liveSlots[idx]?.channelId === channelId) {
        state.liveSlots[idx].followBusy = true;
        renderLiveSlotUi(idx);
      }
    }

    try {
      const res = await apiCall("set_channel_follow", channelId, nextFollow);
      if (res && res.loggedIn === false) {
        applyFollowedChannelMembership(channelId, false);
        for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
          if (state.liveSlots[idx]?.channelId === channelId) {
            state.liveSlots[idx].followState = "not_following";
          }
        }
        showToast("로그인이 필요합니다.");
        openLoginModal();
        return;
      }
      if (!res || !res.ok) {
        showToast(res?.error || (nextFollow ? "팔로우 요청에 실패했습니다." : "언팔로우 요청에 실패했습니다."));
        return;
      }

      if (Array.isArray(res.followedChannelIds)) {
        setFollowedChannelIds(res.followedChannelIds, res.followedNotifications || null);
      } else {
        applyFollowedChannelMembership(channelId, Boolean(res.following));
      }
      const appliedState = res.following ? "following" : "not_following";
      const nextNotif = res.following ? (typeof res.notification === "boolean" ? res.notification : true) : false;
      if (res.following) {
        state.followedNotifications[channelId] = nextNotif;
      } else {
        delete state.followedNotifications[channelId];
      }
      if (typeof res.followerCount === "number" && typeof window.__onChannelStatsUpdated === "function") {
        window.__onChannelStatsUpdated({ [channelId]: { followerCount: res.followerCount } });
      }
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        if (state.liveSlots[idx] && state.liveSlots[idx].channelId === channelId) {
          state.liveFollowSeq[idx] += 1;
          state.liveSlots[idx].followState = appliedState;
          state.liveSlots[idx].notifyState = nextNotif;
        }
      }
      if (res.following) {
        showToast(
          res.autoNotificationDisabled
            ? `${channelName} 채널을 팔로우했습니다. (알림 자동 해제됨)`
            : `${channelName} 채널을 팔로우했습니다.`
        );
      } else {
        showToast(`${channelName} 채널을 언팔로우했습니다.`);
      }
      if (state.filters.follow_filter !== "all") {
        await runQuery({ skipAutoFetch: true, preserveScroll: true });
      }
    } catch (err) {
      showToast(`팔로우 상태 변경 실패: ${err.message || err}`);
    } finally {
      state.followPendingChannels.delete(channelId);
      syncCardFollowButtons(channelId);
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        if (state.liveSlots[idx] && state.liveSlots[idx].channelId === channelId) {
          state.liveSlots[idx].followBusy = false;
          renderLiveSlotUi(idx);
        } else if (!state.liveSlots[idx]) {
          renderLiveSlotUi(idx);
        }
      }
    }
  }

  function handleCardFollowClick(item) {
    if (!item || !item.channelId || state.followPendingChannels.has(item.channelId)) return;
    if (!state.user || !state.user.loggedIn) {
      showToast("팔로우하려면 네이버 로그인이 필요합니다.");
      openLoginModal();
      return;
    }
    const cid = item.channelId;
    const chName = item.channelName || cid;
    if (state.followedChannelIds.has(cid)) {
      openConfirmModal({
        title: "언팔로우 확인",
        message: `'${chName}' 채널을 언팔로우하시겠습니까?`,
        confirmLabel: "언팔로우",
        onConfirm: async () => {
          closeConfirmModal();
          await executeChannelFollowToggle(cid, chName, false);
        },
      });
      return;
    }
    executeChannelFollowToggle(cid, chName, true);
  }

  function updateBlockedBadge() {
    const count = Object.keys(state.blockedChannels || {}).length;
    $("blockedCountBadge").textContent = String(count);
  }

  function hasActiveStatsFilter() {
    return (
      (state.filters.min_followers != null && state.filters.min_followers > 0) ||
      state.filters.max_followers != null ||
      (state.filters.min_total_live_hours != null && state.filters.min_total_live_hours > 0) ||
      state.filters.max_total_live_hours != null
    );
  }

  const CHANNEL_STATS_TTL_SEC = 3600;

  function channelStatsNeedsRefresh(cachedEntry, item) {
    if (!cachedEntry) return true;
    if (
      typeof cachedEntry.followerCount !== "number" &&
      typeof cachedEntry.totalLiveHours !== "number"
    ) {
      return true;
    }
    const upd = Number(cachedEntry.statsUpdatedAt) || 0;
    if (upd > 0 && Date.now() / 1000 - upd > CHANNEL_STATS_TTL_SEC) {
      return true;
    }
    const sLid = Number(item?.liveId) || 0;
    const cLid = Number(cachedEntry.statsLiveId) || 0;
    if (sLid > 0 && cLid !== sLid) {
      return true;
    }
    return false;
  }

  function resolveChannelStats(item) {
    if (!item || !item.channelId) return { followerCount: null, totalLiveHours: null };
    const cached = state.channelStats?.[item.channelId];
    const followerCount =
      typeof cached?.followerCount === "number"
        ? cached.followerCount
        : typeof item.followerCount === "number"
          ? item.followerCount
          : null;
    const totalLiveHours =
      typeof cached?.totalLiveHours === "number"
        ? cached.totalLiveHours
        : typeof item.totalLiveHours === "number"
          ? item.totalLiveHours
          : null;
    return { followerCount, totalLiveHours };
  }

  function updateCardStatsDom(card, item) {
    if (!card || !item) return;
    const { followerCount, totalLiveHours } = resolveChannelStats(item);
    const fcEl = card.querySelector(".card-follower-count");
    if (fcEl) {
      if (typeof followerCount === "number" && followerCount >= 0) {
        const nextText = `${formatNumber(followerCount)}명`;
        if (fcEl.textContent !== nextText) fcEl.textContent = nextText;
        if (fcEl.classList.contains("hidden")) fcEl.classList.remove("hidden");
      } else {
        if (fcEl.textContent !== "") fcEl.textContent = "";
        if (!fcEl.classList.contains("hidden")) fcEl.classList.add("hidden");
      }
    }
    const thEl = card.querySelector(".badge-total-hours");
    if (thEl) {
      if (typeof totalLiveHours === "number" && totalLiveHours >= 0) {
        const hrsText = formatNumber(totalLiveHours);
        const nextText = `${hrsText}시간`;
        const nextTitle = `누적 총 방송시간: ${hrsText}시간`;
        if (thEl.textContent !== nextText) thEl.textContent = nextText;
        if (thEl.title !== nextTitle) thEl.title = nextTitle;
        if (thEl.classList.contains("hidden")) thEl.classList.remove("hidden");
      } else {
        if (thEl.textContent !== "") thEl.textContent = "";
        if (!thEl.classList.contains("hidden")) thEl.classList.add("hidden");
      }
    }
  }

  function mergeChannelStatsMap(statsMap) {
    if (!statsMap || typeof statsMap !== "object") return false;
    let changed = false;
    for (const [cid, entry] of Object.entries(statsMap)) {
      if (!cid || !entry || typeof entry !== "object") continue;
      const prev = state.channelStats[cid] || {};
      const next = { ...prev };
      if (typeof entry.followerCount === "number" && Number.isFinite(entry.followerCount)) {
        next.followerCount = Math.max(0, Math.trunc(entry.followerCount));
      }
      if (typeof entry.totalLiveHours === "number" && Number.isFinite(entry.totalLiveHours)) {
        next.totalLiveHours = Math.max(0, Math.trunc(entry.totalLiveHours));
      }
      if (typeof entry.statsUpdatedAt === "number" && Number.isFinite(entry.statsUpdatedAt)) {
        next.statsUpdatedAt = entry.statsUpdatedAt;
      } else if (typeof entry.totalLiveHours === "number") {
        next.statsUpdatedAt = Date.now() / 1000;
      }
      if (typeof entry.statsLiveId === "number" && Number.isFinite(entry.statsLiveId)) {
        next.statsLiveId = Math.max(0, Math.trunc(entry.statsLiveId));
      }
      if (
        next.followerCount !== prev.followerCount ||
        next.totalLiveHours !== prev.totalLiveHours ||
        next.statsUpdatedAt !== prev.statsUpdatedAt ||
        next.statsLiveId !== prev.statsLiveId
      ) {
        state.channelStats[cid] = next;
        changed = true;
      }
    }
    return changed;
  }

  function scheduleVisibleStatsEnrichment(items) {
    if (state.smokeMode || !Array.isArray(items) || items.length === 0) return;
    if (state.statsEnrichment?.running && state.statsEnrichment?.mode === "filter") return;
    const missingIds = [];
    const nowSec = Date.now() / 1000;
    for (let i = 0; i < items.length && missingIds.length < 60; i += 1) {
      const it = items[i];
      if (!it || !it.channelId) continue;
      const cachedEntry = state.channelStats?.[it.channelId];
      const itemHasFresh =
        (typeof it.followerCount === "number" || typeof it.totalLiveHours === "number") &&
        Number(it.statsUpdatedAt || 0) > 0 &&
        nowSec - Number(it.statsUpdatedAt) <= CHANNEL_STATS_TTL_SEC &&
        (!(Number(it.liveId) > 0) || Number(it.statsLiveId || 0) === Number(it.liveId));
      if (!itemHasFresh && channelStatsNeedsRefresh(cachedEntry, it)) {
        missingIds.push(it.channelId);
      }
    }
    if (missingIds.length === 0) return;
    clearTimeout(state.statsEnrichTimer);
    state.statsEnrichTimer = setTimeout(async () => {
      try {
        const res = await apiCall("enrich_channel_stats", missingIds);
        if (res && res.cached && typeof window.__onChannelStatsUpdated === "function") {
          window.__onChannelStatsUpdated(res.cached);
        }
      } catch {}
    }, 120);
  }

  window.__onChannelStatsUpdated = (statsMap) => {
    const changed = mergeChannelStatsMap(statsMap);
    if (!changed) return;
    for (const list of [state.baseFilteredItems, state.allFilteredItems]) {
      if (!Array.isArray(list)) continue;
      for (const it of list) {
        if (!it || !it.channelId) continue;
        const st = state.channelStats[it.channelId];
        if (st) {
          if (typeof st.followerCount === "number") it.followerCount = st.followerCount;
          if (typeof st.totalLiveHours === "number") it.totalLiveHours = st.totalLiveHours;
          if (typeof st.statsUpdatedAt === "number") it.statsUpdatedAt = st.statsUpdatedAt;
          if (typeof st.statsLiveId === "number") it.statsLiveId = st.statsLiveId;
        }
      }
    }
    for (const [cid, entry] of Object.entries(statsMap)) {
      if (!cid || !entry) continue;
      const card = state.renderedCardsByChannel?.get(cid);
      if (card) {
        const curItem = card.__streamItem || { channelId: cid };
        const st = state.channelStats[cid] || {};
        if (typeof st.followerCount === "number") curItem.followerCount = st.followerCount;
        if (typeof st.totalLiveHours === "number") curItem.totalLiveHours = st.totalLiveHours;
        if (typeof st.statsUpdatedAt === "number") curItem.statsUpdatedAt = st.statsUpdatedAt;
        if (typeof st.statsLiveId === "number") curItem.statsLiveId = st.statsLiveId;
        updateCardStatsDom(card, curItem);
      }
    }
    if (hasActiveStatsFilter()) {
      clearTimeout(state.statsRequeryTimer);
      state.statsRequeryTimer = setTimeout(() => {
        runQuery({ skipAutoFetch: true, preserveScroll: true });
      }, 1000);
    }
  };

  window.__onStatsEnrichProgress = (info) => {
    if (!info || typeof info !== "object") return;
    const prevRunning = Boolean(state.statsEnrichment?.running);
    state.statsEnrichment = {
      running: Boolean(info.running),
      done: Number(info.done) || 0,
      total: Number(info.total) || 0,
      mode: String(info.mode || ""),
    };
    updateResultSummary(state.allFilteredItems.length, false);
    if (prevRunning && !state.statsEnrichment.running && hasActiveStatsFilter()) {
      clearTimeout(state.statsRequeryTimer);
      state.statsRequeryTimer = setTimeout(() => {
        runQuery({ skipAutoFetch: true, preserveScroll: true });
      }, 150);
    }
  };

  function updateStreamCard(card, item) {
    card.__streamItem = item;
    card.dataset.channelId = item.channelId;

    const thumbWrap = card.querySelector(".thumb-wrap");
    if (thumbWrap) {
      const existingImg = thumbWrap.querySelector("img.thumb-img");
      const existingPlaceholder = thumbWrap.querySelector(".thumb-placeholder");
      if (item.thumbnailUrl) {
        if (existingImg) {
          if (existingImg.src !== item.thumbnailUrl) existingImg.src = item.thumbnailUrl;
          existingImg.alt = item.liveTitle || item.channelName;
        } else {
          const img = document.createElement("img");
          img.className = "thumb-img";
          img.draggable = false;
          img.src = item.thumbnailUrl;
          img.alt = item.liveTitle || item.channelName;
          img.loading = "lazy";
          img.decoding = "async";
          img.referrerPolicy = "no-referrer";
          img.addEventListener("error", () => {
            img.replaceWith(makeThumbPlaceholder(card.__streamItem?.adult));
          });
          if (existingPlaceholder) {
            existingPlaceholder.replaceWith(img);
          } else {
            thumbWrap.prepend(img);
          }
        }
      } else if (existingImg) {
        existingImg.replaceWith(makeThumbPlaceholder(item.adult));
      }
    }

    const viewerBadge = card.querySelector(".badge-viewers");
    if (viewerBadge) {
      viewerBadge.textContent = item.cvExposure === false
        ? "비공개"
        : `${formatNumber(item.concurrentUserCount)}명`;
    }

    const upEl = card.querySelector(".badge-uptime");
    const uptime = formatUptime(item.openDate);
    if (upEl && uptime) {
      upEl.textContent = uptime;
    }

    const titleEl = card.querySelector(".stream-title");
    if (titleEl) {
      titleEl.textContent = item.liveTitle || "(제목 없음)";
      titleEl.title = item.liveTitle || "";
    }
    const chNameEl = card.querySelector(".channel-name");
    if (chNameEl) {
      chNameEl.textContent = item.channelName;
    }

    updateCardStatsDom(card, item);
    syncCardFollowButtons(item.channelId);
    return card;
  }

  function buildStreamCard(item) {
    const card = document.createElement("article");
    card.className = "stream-card";
    card.dataset.channelId = item.channelId;
    card.__streamItem = item;

    // Thumbnail container
    const thumbWrap = document.createElement("div");
    thumbWrap.className = "thumb-wrap";

    if (item.thumbnailUrl) {
      const img = document.createElement("img");
      img.className = "thumb-img";
      img.draggable = false;
      img.src = item.thumbnailUrl;
      img.alt = item.liveTitle || item.channelName;
      img.loading = "lazy";
      img.decoding = "async";
      img.referrerPolicy = "no-referrer";
      img.addEventListener("error", () => {
        img.replaceWith(makeThumbPlaceholder(card.__streamItem?.adult));
      });
      thumbWrap.appendChild(img);
    } else {
      thumbWrap.appendChild(makeThumbPlaceholder(item.adult));
    }

    // Left badges (LIVE badge removed)
    const badgesLeft = document.createElement("div");
    badgesLeft.className = "thumb-badges-left";

    const viewerBadge = document.createElement("span");
    viewerBadge.className = "badge-viewers";
    viewerBadge.textContent = item.cvExposure === false
      ? "비공개"
      : `${formatNumber(item.concurrentUserCount)}명`;
    badgesLeft.appendChild(viewerBadge);

    if (item.adult) {
      const adultBadge = document.createElement("span");
      adultBadge.className = "badge-adult";
      adultBadge.textContent = "19";
      badgesLeft.appendChild(adultBadge);
    }
    thumbWrap.appendChild(badgesLeft);

    // Right top badges (channel first broadcast date + stacked total broadcast hours)
    const badgesRight = document.createElement("div");
    badgesRight.className = "thumb-badges-right";

    const firstBroadcastInfo = formatFirstBroadcastInfo(item.firstBroadcastDate);
    if (firstBroadcastInfo) {
      const fbBadge = document.createElement("span");
      fbBadge.className = "badge-first-broadcast";
      fbBadge.title = `채널 최초 방송일: ${String(item.firstBroadcastDate).slice(0, 10)}`;

      const dateSpan = document.createElement("span");
      dateSpan.className = "fb-date";
      dateSpan.textContent = firstBroadcastInfo.dateLabel;
      fbBadge.appendChild(dateSpan);

      fbBadge.appendChild(document.createTextNode(" "));

      const daysSpan = document.createElement("span");
      daysSpan.className = "fb-days";
      daysSpan.textContent = firstBroadcastInfo.daysLabel;
      fbBadge.appendChild(daysSpan);

      badgesRight.appendChild(fbBadge);
    }

    const thBadge = document.createElement("span");
    thBadge.className = "badge-total-hours hidden";
    badgesRight.appendChild(thBadge);

    thumbWrap.appendChild(badgesRight);

    // Hover block button positioned below left viewer badges
    const blockBtn = document.createElement("button");
    blockBtn.type = "button";
    blockBtn.className = "card-block-btn";
    blockBtn.textContent = "차단";
    blockBtn.title = "이 탐색기에서만 채널 숨기기";
    blockBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await blockChannel(card.__streamItem || item);
    });
    thumbWrap.appendChild(blockBtn);

    // Bottom-left fused follow pill: heart button + exact follower count capsule (0- 형태)
    const isFollowing = Boolean(state.user?.loggedIn) && state.followedChannelIds.has(item.channelId);
    const followPill = document.createElement("div");
    followPill.className = isFollowing ? "card-follow-pill is-following" : "card-follow-pill";

    const followBtn = document.createElement("button");
    followBtn.type = "button";
    followBtn.className = isFollowing ? "card-follow-btn following" : "card-follow-btn";
    followBtn.disabled = state.followPendingChannels.has(item.channelId);
    followBtn.setAttribute("aria-pressed", isFollowing ? "true" : "false");
    followBtn.title = isFollowing ? "팔로우 취소" : "팔로우하기";
    followBtn.appendChild(makeHeartIconSvg());
    followBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      handleCardFollowClick(card.__streamItem || item);
    });
    followPill.appendChild(followBtn);

    const followerCountEl = document.createElement("span");
    followerCountEl.className = "card-follower-count hidden";
    followPill.appendChild(followerCountEl);

    thumbWrap.appendChild(followPill);

    // Uptime badge
    const uptime = formatUptime(item.openDate);
    if (uptime) {
      const upEl = document.createElement("span");
      upEl.className = "badge-uptime";
      upEl.textContent = uptime;
      thumbWrap.appendChild(upEl);
    }

    card.appendChild(thumbWrap);

    // Meta Body
    const body = document.createElement("div");
    body.className = "card-body";

    const avatarBtn = document.createElement("button");
    avatarBtn.type = "button";
    avatarBtn.className = "channel-avatar-btn";
    avatarBtn.title = `${item.channelName} 채널 프로필 열기`;
    avatarBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const cur = card.__streamItem || item;
      apiCall("open_channel", cur.channelId, state.settings.link_open_mode).catch((err) => {
        showToast(`프로필 열기 실패: ${err.message}`);
      });
    });

    if (item.channelImageUrl) {
      const avatar = document.createElement("img");
      avatar.className = "channel-avatar";
      avatar.draggable = false;
      avatar.src = item.channelImageUrl;
      avatar.alt = item.channelName;
      avatar.loading = "lazy";
      avatar.decoding = "async";
      avatar.referrerPolicy = "no-referrer";
      avatar.addEventListener("error", () => {
        avatar.replaceWith(makeAvatarFallback((card.__streamItem || item).channelName));
      });
      avatarBtn.appendChild(avatar);
    } else {
      avatarBtn.appendChild(makeAvatarFallback(item.channelName));
    }
    body.appendChild(avatarBtn);

    const meta = document.createElement("div");
    meta.className = "card-meta";

    const titleEl = document.createElement("div");
    titleEl.className = "stream-title";
    titleEl.textContent = item.liveTitle || "(제목 없음)";
    titleEl.title = item.liveTitle || "";
    meta.appendChild(titleEl);

    const chRow = document.createElement("div");
    chRow.className = "channel-row";
    const chName = document.createElement("span");
    chName.className = "channel-name";
    chName.textContent = item.channelName;
    chRow.appendChild(chName);

    if (item.verifiedMark) {
      const v = document.createElement("span");
      v.className = "verified-mark";
      v.textContent = "✓";
      v.title = item.verifiedMarkType || "인증 채널";
      chRow.appendChild(v);
    }
    meta.appendChild(chRow);

    const tagsRow = document.createElement("div");
    tagsRow.className = "meta-tags-row";
    if (item.liveCategoryValue) {
      const cat = document.createElement("button");
      cat.type = "button";
      cat.className = "cat-badge";
      cat.textContent = item.liveCategoryValue;
      cat.title = `클릭: '${item.liveCategoryValue}' 카테고리로 탐색`;
      cat.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const cur = card.__streamItem || item;
        const catId = cur.liveCategory || cur.liveCategoryValue;
        const catType = cur.categoryType || (String(catId).toLowerCase() === "talk" ? "ETC" : "");
        selectCategory({
          categoryType: catType,
          categoryId: catId,
          categoryValue: cur.liveCategoryValue,
        });
        showToast(`'${cur.liveCategoryValue}' 카테고리로 변경되었습니다.`);
      });
      tagsRow.appendChild(cat);
    }

    const tagsToShow = (item.tags || []).slice(0, 4);
    for (const t of tagsToShow) {
      const tagBtn = document.createElement("button");
      tagBtn.type = "button";
      tagBtn.className = "stream-tag";
      tagBtn.textContent = `#${t}`;
      tagBtn.title = "클릭: 포함 태그 추가 / 우클릭: 제외 태그 추가";
      tagBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        addTagToFilter(t, false);
        showToast(`포함 태그에 #${t} 추가됨`);
      });
      tagBtn.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        addTagToFilter(t, true);
        showToast(`제외 태그에 #${t} 추가됨`);
      });
      tagsRow.appendChild(tagBtn);
    }
    meta.appendChild(tagsRow);

    body.appendChild(meta);
    card.appendChild(body);

    updateCardStatsDom(card, item);

    card.draggable = false;
    card.addEventListener("pointerdown", (ev) => {
      if (state.liveMode === "off" || ev.target.closest("button")) return;
      const pointerType = ev.pointerType || "mouse";
      if (pointerType === "touch" && ev.isPrimary === false) return;
      if (pointerType !== "touch" && ev.button !== 0) return;
      const drag = {
        pointerId: ev.pointerId,
        pointerType,
        startX: ev.clientX,
        startY: ev.clientY,
        lastX: ev.clientX,
        lastY: ev.clientY,
        item: card.__streamItem || item,
        cardEl: card,
        active: false,
        hoverSlot: null,
        longPressTimer: null,
      };
      if (pointerType === "touch") {
        drag.longPressTimer = setTimeout(() => {
          if (state.liveDrag === drag && !drag.active) {
            activateLiveDrag(drag, drag.lastX, drag.lastY);
          }
        }, 220);
      }
      state.liveDrag = drag;
    });
    card.addEventListener("contextmenu", (ev) => {
      if (state.liveDrag && state.liveDrag.pointerType === "touch") {
        ev.preventDefault();
        ev.stopPropagation();
      }
    });

    card.addEventListener("click", () => {
      if (state.suppressNextCardClick) {
        state.suppressNextCardClick = false;
        if (state.smokeMode) {
          window.__smokeTestDragSuppressedClickCount = (window.__smokeTestDragSuppressedClickCount || 0) + 1;
        }
        return;
      }
      const cur = card.__streamItem || item;
      apiCall("open_live", cur.channelId, state.settings.link_open_mode).catch((err) => {
        showToast(`링크 열기 실패: ${err.message}`);
      });
    });

    return card;
  }

  function makeThumbPlaceholder(isAdult) {
    const div = document.createElement("div");
    div.className = isAdult ? "thumb-placeholder adult-lock" : "thumb-placeholder";
    if (isAdult) {
      const circle = document.createElement("div");
      circle.className = "age-circle";
      circle.textContent = "19";
      div.appendChild(circle);

      const txt = document.createElement("span");
      txt.textContent = state.user && state.user.loggedIn
        ? "연령 제한 방송"
        : "로그인 후 19금 썸네일 확인";
      div.appendChild(txt);
    } else {
      div.textContent = "썸네일 준비 중";
    }
    return div;
  }

  function makeAvatarFallback(name) {
    const div = document.createElement("div");
    div.className = "channel-avatar-fallback";
    div.textContent = (name || "?").trim().slice(0, 1).toUpperCase();
    return div;
  }

  function isNearBottom(el, threshold = BOTTOM_SCROLL_THRESHOLD_PX) {
    if (!el || el.clientHeight <= 0) return false;
    return el.scrollTop + el.clientHeight >= el.scrollHeight - threshold;
  }

  function updateScrollSentinelUi() {
    const sentinel = $("scrollSentinel");
    const spinner = $("scrollSentinelSpinner");
    const textEl = $("scrollSentinelText");
    const btn = $("scrollLoadMoreBtn");
    if (!sentinel || !spinner || !textEl || !btn) return;

    const total = state.allFilteredItems.length;
    const rendered = state.renderedCount;
    if (total === 0) {
      sentinel.classList.add("hidden");
      spinner.classList.add("hidden");
      btn.classList.add("hidden");
      textEl.textContent = "";
      return;
    }

    sentinel.classList.remove("hidden");
    if (rendered < total) {
      if (state.isLoadingMore) {
        spinner.classList.remove("hidden");
        btn.classList.add("hidden");
        textEl.textContent = `다음 페이지 불러오는 중... (${formatNumber(rendered)} / ${formatNumber(total)}개)`;
      } else {
        spinner.classList.add("hidden");
        btn.classList.remove("hidden");
        textEl.textContent = `아래로 스크롤하면 다음 페이지를 불러옵니다 (${formatNumber(rendered)} / ${formatNumber(total)}개)`;
      }
    } else {
      spinner.classList.add("hidden");
      btn.classList.add("hidden");
      textEl.textContent = `모든 방송을 표시했습니다 (총 ${formatNumber(total)}개)`;
    }
  }

  function reobserveSentinel() {
    const sentinel = $("scrollSentinel");
    if (!state.observer || !sentinel) return;
    state.observer.unobserve(sentinel);
    state.observer.observe(sentinel);
  }

  function renderMoreCards(chunkSize = PAGE_CHUNK_SIZE) {
    const grid = $("streamGrid");
    const items = state.allFilteredItems;
    if (state.renderedCount >= items.length) {
      updateScrollSentinelUi();
      return;
    }

    const end = Math.min(items.length, state.renderedCount + chunkSize);
    const frag = document.createDocumentFragment();
    for (let i = state.renderedCount; i < end; i++) {
      const it = items[i];
      if (!it || !it.channelId) continue;
      let card = state.renderedCardsByChannel.get(it.channelId);
      if (card) {
        updateStreamCard(card, it);
      } else {
        card = buildStreamCard(it);
        state.renderedCardsByChannel.set(it.channelId, card);
      }
      frag.appendChild(card);
    }
    grid.appendChild(frag);
    state.renderedCount = end;
    updateScrollSentinelUi();
    scheduleVisibleStatsEnrichment(items.slice(0, end));
  }

  function ensureViewportFilled() {
    const mainArea = $("mainScrollArea");
    if (!mainArea || mainArea.clientHeight <= 0 || state.renderedCount >= state.allFilteredItems.length) {
      return;
    }
    if (mainArea.scrollHeight <= mainArea.clientHeight + BOTTOM_SCROLL_THRESHOLD_PX) {
      if (requestLoadMoreCards({ immediate: true })) {
        const gen = state.renderGeneration;
        requestAnimationFrame(() => {
          if (gen === state.renderGeneration) ensureViewportFilled();
        });
      }
    }
  }

  function requestLoadMoreCards(options = {}) {
    if (state.renderedCount >= state.allFilteredItems.length || state.isLoadingMore) {
      return false;
    }
    if (options.immediate) {
      renderMoreCards();
      reobserveSentinel();
      return true;
    }
    state.isLoadingMore = true;
    updateScrollSentinelUi();
    const gen = state.renderGeneration;
    state.loadMoreTimer = setTimeout(() => {
      state.loadMoreTimer = null;
      if (gen !== state.renderGeneration) return;
      state.isLoadingMore = false;
      renderMoreCards();
      reobserveSentinel();
      requestAnimationFrame(() => {
        if (gen === state.renderGeneration) ensureViewportFilled();
      });
    }, LOAD_MORE_DELAY_MS);
    return true;
  }

  function renderStreams(items, options = {}) {
    if (state.loadMoreTimer) {
      clearTimeout(state.loadMoreTimer);
      state.loadMoreTimer = null;
    }
    state.isLoadingMore = false;
    state.renderGeneration += 1;

    const preserveScroll = Boolean(options.preserveScroll);
    const mainArea = $("mainScrollArea");
    const prevScrollTop = mainArea ? mainArea.scrollTop : 0;
    const prevRenderedCount = state.renderedCount;

    state.allFilteredItems = items || [];
    const grid = $("streamGrid");

    const hasHiddenAdult = !state.user?.loggedIn && state.allFilteredItems.some((x) => x.adultThumbnailHidden);
    $("adultNoticeBanner").classList.toggle("hidden", !hasHiddenAdult);

    if (state.allFilteredItems.length === 0) {
      grid.innerHTML = "";
      state.renderedCardsByChannel.clear();
      state.renderedCount = 0;
      if (state.isFetching) {
        $("loadingState").classList.remove("hidden");
        $("emptyState").classList.add("hidden");
      } else {
        $("loadingState").classList.add("hidden");
        $("emptyState").classList.remove("hidden");
      }
      updateScrollSentinelUi();
    } else {
      $("loadingState").classList.add("hidden");
      $("emptyState").classList.add("hidden");
      const targetCount = Math.min(
        state.allFilteredItems.length,
        preserveScroll ? Math.max(PAGE_CHUNK_SIZE, prevRenderedCount) : PAGE_CHUNK_SIZE
      );
      const nextIds = new Set();
      for (let i = 0; i < targetCount; i += 1) {
        const it = state.allFilteredItems[i];
        if (it?.channelId) nextIds.add(it.channelId);
      }
      for (const [cid, oldCard] of state.renderedCardsByChannel.entries()) {
        if (!nextIds.has(cid)) {
          oldCard.remove();
          state.renderedCardsByChannel.delete(cid);
        }
      }
      for (let i = 0; i < targetCount; i += 1) {
        const it = state.allFilteredItems[i];
        if (!it || !it.channelId) continue;
        let card = state.renderedCardsByChannel.get(it.channelId);
        if (card) {
          updateStreamCard(card, it);
        } else {
          card = buildStreamCard(it);
          state.renderedCardsByChannel.set(it.channelId, card);
        }
        const currentAtPos = grid.children[i] || null;
        if (currentAtPos !== card) {
          grid.insertBefore(card, currentAtPos);
        }
      }
      state.renderedCount = targetCount;
      updateScrollSentinelUi();
      scheduleVisibleStatsEnrichment(state.allFilteredItems.slice(0, targetCount));
    }

    if (mainArea) {
      if (preserveScroll) {
        mainArea.scrollTop = Math.min(prevScrollTop, Math.max(0, mainArea.scrollHeight - mainArea.clientHeight));
      } else {
        mainArea.scrollTop = 0;
      }
    }

    reobserveSentinel();
    const gen = state.renderGeneration;
    requestAnimationFrame(() => {
      if (gen === state.renderGeneration) ensureViewportFilled();
    });
  }

  function formatRangeLabel(minV, maxV) {
    const hasMin = minV !== null && minV !== undefined;
    const hasMax = maxV !== null && maxV !== undefined;
    if (hasMin && hasMax) return `시청자 ${formatNumber(minV)}~${formatNumber(maxV)}명`;
    if (hasMin) return `시청자 ${formatNumber(minV)}명 이상`;
    if (hasMax) return `시청자 ${formatNumber(maxV)}명 이하`;
    return "전체";
  }

  function formatUptimeMaxLabel(maxMins) {
    if (maxMins === null || maxMins === undefined || maxMins === "") return "";
    const minsNum = Math.max(0, Number.parseInt(maxMins, 10) || 0);
    if (minsNum < 60) return `방송 ${minsNum}분 이하`;
    const hours = Math.floor(minsNum / 60);
    const mins = minsNum % 60;
    return mins > 0 ? `방송 ${hours}시간 ${mins}분 이하` : `방송 ${hours}시간 이하`;
  }

  function willUseLatestFetch(minV, maxV, maxUp) {
    if (maxUp === null || maxUp === undefined || maxUp === "") return false;
    const upNum = Math.max(0, Number.parseInt(maxUp, 10) || 0);
    if (upNum >= 360) return false;
    if (minV !== null && minV !== undefined && minV >= 100 && upNum > 15) return false;
    if (upNum > 180 && ((minV !== null && minV !== undefined && minV >= 30) || (maxV !== null && maxV !== undefined))) {
      return false;
    }
    return true;
  }

  function mulberry32(seed) {
    let a = (seed >>> 0) || 1;
    return () => {
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function updateResultSummary(totalFiltered, isPartial = false) {
    const summaryEl = $("resultSummary");
    if (!summaryEl) return;
    const enrich = state.statsEnrichment;
    if (isPartial) {
      summaryEl.textContent = `${formatNumber(totalFiltered)}개 방송 표시 (수집 중 · 전체 ${formatNumber(state.totalCached)}개)`;
      return;
    }
    if (enrich && enrich.running && enrich.total > 0) {
      summaryEl.textContent =
        `${formatNumber(totalFiltered)}개 방송 표시 (전체 ${formatNumber(state.totalCached)}개 · 채널 정보 ${formatNumber(enrich.done)}/${formatNumber(enrich.total)})`;
      return;
    }
    const timeLabel = state.lastUpdatedAt ? ` · ${state.lastUpdatedAt} 갱신` : "";
    summaryEl.textContent =
      `${formatNumber(totalFiltered)}개 방송 표시 (전체 ${formatNumber(state.totalCached)}개${timeLabel})`;
  }

  function applyLocalSearchAndSort(options = {}) {
    const source = Array.isArray(state.baseFilteredItems) ? state.baseFilteredItems : [];
    const q = String(state.searchQuery || "").trim().toLowerCase();
    let list = !q
      ? source.slice()
      : source.filter((item) => {
          const chName = String(item.channelName || "").toLowerCase();
          const title = String(item.liveTitle || "").toLowerCase();
          const catVal = String(item.liveCategoryValue || "").toLowerCase();
          const tags = Array.isArray(item.tags) ? item.tags : [];
          return (
            chName.includes(q) ||
            title.includes(q) ||
            catVal.includes(q) ||
            tags.some((t) => String(t || "").toLowerCase().includes(q))
          );
        });

    const sortBy = state.filters.sort_by || "popular";
    if (sortBy === "random") {
      if (options.reroll || !state.localRandomSeed) {
        state.localRandomSeed = ((Date.now() ^ Math.floor(Math.random() * 0x7fffffff)) >>> 0) || 1;
      }
      const rand = mulberry32(state.localRandomSeed);
      for (let i = list.length - 1; i > 0; i -= 1) {
        const j = Math.floor(rand() * (i + 1));
        const tmp = list[i];
        list[i] = list[j];
        list[j] = tmp;
      }
    } else if (sortBy === "viewers_asc") {
      list.sort((a, b) => {
        const va = Number(a.concurrentUserCount) || 0;
        const vb = Number(b.concurrentUserCount) || 0;
        if (va !== vb) return va - vb;
        const ta = parseOpenTimestampMs(a.openDate);
        const tb = parseOpenTimestampMs(b.openDate);
        if (ta !== tb) return tb - ta;
        return (Number(b.liveId) || 0) - (Number(a.liveId) || 0);
      });
    } else if (sortBy === "latest") {
      list.sort((a, b) => {
        const ta = parseOpenTimestampMs(a.openDate);
        const tb = parseOpenTimestampMs(b.openDate);
        if (ta !== tb) return tb - ta;
        return (Number(b.liveId) || 0) - (Number(a.liveId) || 0);
      });
    } else if (sortBy === "oldest") {
      list.sort((a, b) => {
        const ta = parseOpenTimestampMs(a.openDate);
        const tb = parseOpenTimestampMs(b.openDate);
        const aMissing = ta <= 0 ? 1 : 0;
        const bMissing = tb <= 0 ? 1 : 0;
        if (aMissing !== bMissing) return aMissing - bMissing;
        if (ta !== tb) return ta - tb;
        return (Number(a.liveId) || 0) - (Number(b.liveId) || 0);
      });
    } else {
      list.sort((a, b) => {
        const va = Number(a.concurrentUserCount) || 0;
        const vb = Number(b.concurrentUserCount) || 0;
        if (va !== vb) return vb - va;
        const ta = parseOpenTimestampMs(a.openDate);
        const tb = parseOpenTimestampMs(b.openDate);
        if (ta !== tb) return tb - ta;
        return (Number(b.liveId) || 0) - (Number(a.liveId) || 0);
      });
    }

    renderStreams(list, { preserveScroll: Boolean(options.preserveScroll) });
    updateResultSummary(list.length, Boolean(options.isPartial));
    return list;
  }

  function parseMinViewerInput(val) {
    const digits = String(val || "").replace(/[^\d]/g, "");
    if (!digits) return 0;
    const num = Number.parseInt(digits, 10);
    return Number.isNaN(num) ? 0 : Math.max(0, num);
  }

  function parseMaxViewerInput(val) {
    const trimmed = String(val || "").trim();
    if (trimmed === "" || trimmed === "무제한") return null;
    const digits = trimmed.replace(/[^\d]/g, "");
    if (!digits) return null;
    const num = Number.parseInt(digits, 10);
    return Number.isNaN(num) ? null : Math.max(0, num);
  }

  async function runQuery(options = {}) {
    state.filters.min_viewers = parseMinViewerInput($("minViewersInput").value);
    state.filters.max_viewers = parseMaxViewerInput($("maxViewersInput").value);
    highlightMatchingPreset();

    const seq = ++state.querySeq;
    const payload = {
      ...state.filters,
      block_filter_enabled: state.settings.block_filter_enabled !== false,
      search_query: "",
      reroll: Boolean(options.reroll),
    };

    const run = (async () => {
      try {
        state.queryLivesRpcCount += 1;
        const res = await apiCall("query_lives", payload);
        if (seq !== state.querySeq) {
          return res;
        }
        state.totalCached = res.totalCached || 0;
        state.lastUpdatedAt = res.lastUpdatedAt || "";
        if (res.randomSeed) {
          state.localRandomSeed = Number(res.randomSeed) || state.localRandomSeed;
        }
        $("rangeWarning").classList.toggle("hidden", !res.invalidRange);
        $("followerRangeWarning")?.classList.toggle("hidden", !res.invalidFollowerRange);
        $("dateRangeWarning").classList.toggle("hidden", !res.invalidDateRange);
        $("uptimeRangeWarning").classList.toggle("hidden", !res.invalidUptimeRange);
        $("totalHoursRangeWarning")?.classList.toggle("hidden", !res.invalidTotalHoursRange);

        if (Array.isArray(res.followedChannelIds)) {
          setFollowedChannelIds(res.followedChannelIds, res.followedNotifications || null);
        }
        if (res.statsEnrichment && typeof res.statsEnrichment === "object") {
          state.statsEnrichment = {
            running: Boolean(res.statsEnrichment.running),
            done: Number(res.statsEnrichment.done) || 0,
            total: Number(res.statsEnrichment.total) || 0,
            mode: String(res.statsEnrichment.mode || state.statsEnrichment?.mode || ""),
          };
        }
        state.baseFilteredItems = Array.isArray(res.items) ? res.items : [];
        const incomingStats = {};
        for (const it of state.baseFilteredItems) {
          if (it && it.channelId) {
            if (typeof it.followerCount === "number" || typeof it.totalLiveHours === "number") {
              incomingStats[it.channelId] = {
                followerCount: it.followerCount,
                totalLiveHours: it.totalLiveHours,
                statsUpdatedAt: it.statsUpdatedAt,
                statsLiveId: it.statsLiveId,
              };
            } else {
              const st = state.channelStats[it.channelId];
              if (st) {
                if (typeof st.followerCount === "number") it.followerCount = st.followerCount;
                if (typeof st.totalLiveHours === "number") it.totalLiveHours = st.totalLiveHours;
                if (typeof st.statsUpdatedAt === "number") it.statsUpdatedAt = st.statsUpdatedAt;
                if (typeof st.statsLiveId === "number") it.statsLiveId = st.statsLiveId;
              }
            }
          }
        }
        mergeChannelStatsMap(incomingStats);
        applyLocalSearchAndSort({
          preserveScroll: Boolean(options.preserveScroll),
          reroll: Boolean(options.reroll),
          isPartial: Boolean(res.isPartial),
        });

        if (res.needsFetch && !options.skipAutoFetch && !state.isFetching) {
          await triggerRefresh(
            state.filters.talk_only,
            state.filters.min_viewers,
            state.filters.max_viewers,
            state.filters.uptime_max_minutes,
            state.filters.category_type,
            state.filters.category_id,
            state.filters.category_value,
            Boolean(res.staleCache)
          );
        }
        return res;
      } catch (err) {
        if (seq !== state.querySeq) {
          return null;
        }
        $("errorBanner").textContent = `목록 조회 중 오류: ${err.message || err}`;
        $("errorBanner").classList.remove("hidden");
        return null;
      }
    })();

    state.lastQueryPromise = run;
    return run;
  }

  function syncAndForceRefresh() {
    clearTimeout(state.debounceTimer);
    state.filters.min_viewers = parseMinViewerInput($("minViewersInput").value);
    state.filters.max_viewers = parseMaxViewerInput($("maxViewersInput").value);
    highlightMatchingPreset();
    return triggerRefresh(
      state.filters.talk_only,
      state.filters.min_viewers,
      state.filters.max_viewers,
      state.filters.uptime_max_minutes,
      state.filters.category_type,
      state.filters.category_id,
      state.filters.category_value,
      true
    );
  }

  async function triggerRefresh(
    talkOnly,
    minViewers = null,
    maxViewers = null,
    maxUptimeMinutes = state.filters.uptime_max_minutes,
    categoryType = state.filters.category_type,
    categoryId = state.filters.category_id,
    categoryValue = state.filters.category_value,
    forceReplace = false
  ) {
    state.isFetching = true;
    state.pendingAutoRefresh = false;
    if (state.filters.auto_refresh_enabled && !state.smokeMode && !isAutoRefreshPausedByRandom()) {
      const secs = Math.max(15, Math.min(86400, Number.parseInt(state.filters.auto_refresh_seconds, 10) || 60));
      state.nextAutoRefreshAt = Date.now() + secs * 1000;
    }
    $("errorBanner").classList.add("hidden");
    $("refreshIcon").classList.add("spinning");
    $("progressBanner").classList.remove("hidden");

    const minV = minViewers === undefined ? null : minViewers;
    const maxV = maxViewers === undefined ? null : maxViewers;
    const maxUp = maxUptimeMinutes === undefined ? null : maxUptimeMinutes;
    const catType = String(categoryType || "").trim();
    const catId = String(categoryId || "").trim();
    const catLabel = String(categoryValue || catId || (talkOnly ? "talk" : "")).trim();
    const useLatest = willUseLatestFetch(minV, maxV, maxUp);
    const rangeLabel = formatRangeLabel(minV, maxV);
    const upLabel = formatUptimeMaxLabel(maxUp);
    const modePrefix = catLabel ? `${catLabel} ` : "";
    const hasFilterRange = minV !== null || maxV !== null;

    if (useLatest && upLabel) {
      $("progressText").textContent = `${modePrefix}${upLabel} 방송만 빠르게 수집 중...`;
    } else {
      $("progressText").textContent = hasFilterRange
        ? `${modePrefix}${rangeLabel} 방송만 빠르게 수집 중...`
        : `${modePrefix}라이브 목록을 불러오는 중...`;
    }
    $("progressBarFill").style.width = "12%";

    if (state.allFilteredItems.length === 0) {
      $("emptyState").classList.add("hidden");
      $("loadingState").classList.remove("hidden");
      if (useLatest && upLabel) {
        $("loadingTitle").textContent = `${modePrefix}${upLabel} 방송을 불러오는 중...`;
      } else {
        $("loadingTitle").textContent = hasFilterRange
          ? `${modePrefix}${rangeLabel} 방송을 불러오는 중...`
          : `${modePrefix}조건에 맞는 방송을 불러오는 중...`;
      }
    }

    await apiCall(
      "refresh_lives",
      Boolean(talkOnly),
      minV,
      maxV,
      maxUp,
      null,
      catType,
      catId,
      catLabel,
      Boolean(forceReplace)
    );
    startProgressPolling();
  }

  let partialQueryBusy = false;

  async function handleFetchProgressPayload(prog) {
    if (!prog || typeof prog !== "object") return;
    const count = prog.count || 0;
    const pages = prog.pages || 0;
    if (prog.fetching) {
      const isLatest = prog.strategy === "latest";
      const isCat = Boolean(prog.categoryId) || prog.mode === "talk";
      const catPrefix = prog.categoryLabel
        ? `${prog.categoryLabel} `
        : (prog.mode === "talk" ? "talk " : "");
      const maxUp = prog.maxUptimeMinutes;
      const estMax = isLatest
        ? isCat
          ? Math.max(2, Math.ceil(((maxUp || 10) + 3) / 8))
          : Math.max(3, Math.ceil(((maxUp || 10) + 3) / 2))
        : isCat
          ? 8
          : 55;
      const pct = Math.min(92, Math.max(12, Math.round((pages / estMax) * 100)));
      $("progressBarFill").style.width = `${pct}%`;
      if (isLatest) {
        const upLabel = formatUptimeMaxLabel(maxUp);
        const prefix = `${catPrefix}${upLabel ? `${upLabel} ` : ""}`;
        $("progressText").textContent =
          `${prefix}라이브 수집 중... ${formatNumber(count)}개 (${pages}페이지)`;
      } else {
        const rangeLabel = formatRangeLabel(prog.minViewers, prog.maxViewers);
        const hasRange = prog.minViewers !== null || prog.maxViewers !== null;
        const prefix = `${catPrefix}${hasRange ? `${rangeLabel} ` : ""}`;
        $("progressText").textContent =
          `${prefix}라이브 수집 중... ${formatNumber(count)}개 (${pages}페이지)`;
      }
      const partialRev = prog.partialRevision || 0;
      if (!partialQueryBusy && partialRev > 0 && partialRev > state.lastPartialRevision) {
        state.lastPartialRevision = partialRev;
        partialQueryBusy = true;
        runQuery({ skipAutoFetch: true, preserveScroll: state.renderedCount > 0 })
          .catch(() => {})
          .finally(() => {
            partialQueryBusy = false;
          });
      }
      return;
    }

    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    state.isFetching = false;
    $("refreshIcon").classList.remove("spinning");
    $("progressBanner").classList.add("hidden");

    if (prog.error) {
      $("errorBanner").textContent = prog.error;
      $("errorBanner").classList.remove("hidden");
      renderStreams(state.allFilteredItems, { preserveScroll: true });
      return;
    }

    if (prog.revision !== state.lastFetchRevision) {
      state.lastFetchRevision = prog.revision;
      const mainArea = $("mainScrollArea");
      const shouldPreserve = Boolean(mainArea && mainArea.scrollTop > 40 && state.renderedCount > 0);
      await runQuery({ skipAutoFetch: true, preserveScroll: shouldPreserve });
    } else {
      renderStreams(state.allFilteredItems, { preserveScroll: true });
    }
  }

  window.__onFetchProgress = (prog) => {
    handleFetchProgressPayload(prog).catch(() => {});
  };

  function startProgressPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollGen = (state.pollGen || 0) + 1;
    const myGen = state.pollGen;
    state.lastPartialRevision = -1;
    partialQueryBusy = false;
    let pollInFlight = false;
    state.pollTimer = setInterval(async () => {
      if (myGen !== state.pollGen || pollInFlight) return;
      pollInFlight = true;
      try {
        const prog = await apiCall("get_fetch_progress");
        if (myGen !== state.pollGen) return;
        await handleFetchProgressPayload(prog);
      } catch (err) {
        if (myGen !== state.pollGen) return;
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        state.isFetching = false;
        $("refreshIcon").classList.remove("spinning");
        $("progressBanner").classList.add("hidden");
        renderStreams(state.allFilteredItems, { preserveScroll: true });
      } finally {
        pollInFlight = false;
      }
    }, 1000);
  }

  async function blockChannel(item) {
    const res = await apiCall("block_channel", {
      channelId: item.channelId,
      channelName: item.channelName,
      channelImageUrl: item.channelImageUrl || "",
    });
    state.blockedChannels = res.blockedChannels || {};
    updateBlockedBadge();
    await runQuery({ skipAutoFetch: true, preserveScroll: true });
    showToast(`${item.channelName} 채널이 차단되었습니다.`, "실행 취소", async () => {
      const undoRes = await apiCall("unblock_channel", item.channelId);
      state.blockedChannels = undoRes.blockedChannels || {};
      updateBlockedBadge();
      await runQuery({ skipAutoFetch: true, preserveScroll: true });
    });
  }

  function renderBlockedModalList() {
    const container = $("blockedListContainer");
    const q = $("blockedSearchInput").value.trim().toLowerCase();
    const entries = Object.values(state.blockedChannels || {}).filter((ch) => {
      if (!q) return true;
      return (ch.channelName || "").toLowerCase().includes(q) || (ch.channelId || "").toLowerCase().includes(q);
    });

    container.innerHTML = "";
    if (!entries.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.margin = "24px auto";
      empty.innerHTML = "<p>차단된 채널이 없습니다.</p>";
      container.appendChild(empty);
      return;
    }

    for (const ch of entries) {
      const row = document.createElement("div");
      row.className = "blocked-item";

      const left = document.createElement("div");
      left.className = "blocked-item-left";

      if (ch.channelImageUrl) {
        const img = document.createElement("img");
        img.className = "channel-avatar";
        img.src = ch.channelImageUrl;
        img.alt = ch.channelName;
        img.referrerPolicy = "no-referrer";
        left.appendChild(img);
      } else {
        left.appendChild(makeAvatarFallback(ch.channelName));
      }

      const info = document.createElement("div");
      const name = document.createElement("div");
      name.className = "blocked-item-name";
      name.textContent = ch.channelName;
      info.appendChild(name);

      if (ch.blockedAt) {
        const dt = document.createElement("div");
        dt.className = "blocked-item-date";
        dt.textContent = `차단일: ${ch.blockedAt}`;
        info.appendChild(dt);
      }
      left.appendChild(info);
      row.appendChild(left);

      const unblockBtn = document.createElement("button");
      unblockBtn.type = "button";
      unblockBtn.className = "btn btn-secondary";
      unblockBtn.style.height = "30px";
      unblockBtn.textContent = "차단 해제";
      unblockBtn.addEventListener("click", async () => {
        const res = await apiCall("unblock_channel", ch.channelId);
        state.blockedChannels = res.blockedChannels || {};
        updateBlockedBadge();
        renderBlockedModalList();
        await runQuery({ skipAutoFetch: true, preserveScroll: true });
      });
      row.appendChild(unblockBtn);

      container.appendChild(row);
    }
  }

  function openBlockedModal() {
    $("blockedSearchInput").value = "";
    renderBlockedModalList();
    $("blockedModal").classList.remove("hidden");
  }

  function closeBlockedModal() {
    $("blockedModal").classList.add("hidden");
  }

  function openLoginModal() {
    $("loginStatusBox").classList.add("hidden");
    $("loginModal").classList.remove("hidden");
  }

  function closeLoginModal() {
    $("loginModal").classList.add("hidden");
    if (state.loginPollTimer) {
      clearInterval(state.loginPollTimer);
      state.loginPollTimer = null;
    }
  }

  function showAlertModal(title, message) {
    $("alertModalTitle").textContent = title || "설정 불가";
    $("alertModalMessage").textContent = message || "";
    $("alertModal").classList.remove("hidden");
    $("alertModalConfirmBtn").focus();
  }

  function closeAlertModal() {
    $("alertModal").classList.add("hidden");
  }

  function openConfirmModal({ title = "확인", message = "", confirmLabel = "확인", onConfirm = null }) {
    $("confirmModalTitle").textContent = title;
    $("confirmModalMessage").textContent = message;
    $("confirmOkBtn").textContent = confirmLabel;
    state.confirmCallback = typeof onConfirm === "function" ? onConfirm : null;
    $("confirmModal").classList.remove("hidden");
    $("confirmCancelBtn").focus();
  }

  function closeConfirmModal() {
    $("confirmModal").classList.add("hidden");
    state.confirmCallback = null;
  }

  function promptResetAllFilters() {
    openConfirmModal({
      title: "설정 초기화",
      message: "모든 탐색 필터를 기본값으로 초기화하시겠습니까?\n(저장된 커스텀 태그와 화면·링크 설정은 유지됩니다.)",
      confirmLabel: "초기화",
      onConfirm: async () => {
        closeConfirmModal();
        await resetAllFilters();
        showToast("탐색 필터가 초기화되었습니다.");
      },
    });
  }

  function applyThemeAndAccent() {
    const theme = state.settings.theme === "light" ? "light" : "dark";
    const validAccents = ["green", "blue", "violet", "amber", "rose"];
    const accent = validAccents.includes(state.settings.accent_color) ? state.settings.accent_color : "green";
    state.settings.theme = theme;
    state.settings.accent_color = accent;
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.accent = accent;
  }

  function syncSidebarCollapseUi() {
    const collapsed = Boolean(state.settings.sidebar_collapsed);
    const sidebar = $("filterSidebar");
    const toggleBtn = $("toggleSidebarBtn");
    if (sidebar) sidebar.classList.toggle("collapsed", collapsed);
    if (toggleBtn) toggleBtn.title = collapsed ? "탐색 필터 펼치기" : "탐색 필터 접기";
    if (collapsed) hideTagsetPopover();
    if (state.liveMode !== "off") scheduleLiveLayoutSync();
  }

  function getLiveSlotCount() {
    const raw = Number.parseInt(state.settings.live_slot_count, 10);
    return raw === 1 || raw === 2 || raw === 3 ? raw : 2;
  }

  function resolveAutoLiveLayout(width = window.innerWidth, height = window.innerHeight) {
    const w = Number(width) || 0;
    const h = Math.max(1, Number(height) || 1);
    return w / h >= LIVE_AUTO_ASPECT_RATIO ? "horizontal" : "vertical";
  }

  function resolveDesiredLiveLayout(width = window.innerWidth, height = window.innerHeight) {
    const pref = state.settings.live_layout_mode;
    if (pref === "horizontal" || pref === "vertical") return pref;
    return resolveAutoLiveLayout(width, height);
  }

  function getLiveModeIconOrientation() {
    if (state.liveMode === "horizontal" || state.liveMode === "vertical") {
      return state.liveMode;
    }
    return resolveDesiredLiveLayout();
  }

  function renderLiveModeButtonIcons(orientation = getLiveModeIconOrientation()) {
    const ori = orientation === "vertical" ? "vertical" : "horizontal";
    const linesByCount = ori === "vertical"
      ? {
          1: '<rect x="2" y="4" width="20" height="15" rx="2"/><line x1="2" y1="11.5" x2="22" y2="11.5"/>',
          2: '<rect x="2" y="4" width="20" height="15" rx="2"/><line x1="2" y1="11.5" x2="22" y2="11.5"/><line x1="12" y1="11.5" x2="12" y2="19"/>',
          3: '<rect x="2" y="4" width="20" height="15" rx="2"/><line x1="2" y1="11.5" x2="22" y2="11.5"/><line x1="8.7" y1="11.5" x2="8.7" y2="19"/><line x1="15.3" y1="11.5" x2="15.3" y2="19"/>',
        }
      : {
          1: '<rect x="2" y="4" width="20" height="15" rx="2"/><line x1="12" y1="4" x2="12" y2="19"/>',
          2: '<rect x="2" y="4" width="20" height="15" rx="2"/><line x1="12" y1="4" x2="12" y2="19"/><line x1="12" y1="11.5" x2="22" y2="11.5"/>',
          3: '<rect x="2" y="4" width="20" height="15" rx="2"/><line x1="12" y1="4" x2="12" y2="19"/><line x1="12" y1="9" x2="22" y2="9"/><line x1="12" y1="14" x2="22" y2="14"/>',
        };
    [1, 2, 3].forEach((n) => {
      const btn = $(`liveModeSlotBtn${n}`);
      if (!btn) return;
      btn.dataset.iconOrientation = ori;
      const svg = btn.querySelector("svg.sidebar-live-icon");
      if (svg && linesByCount[n]) {
        svg.innerHTML = linesByCount[n];
      }
    });
  }

  function syncLiveModeButtonsUi() {
    const isActive = state.liveMode !== "off";
    const count = getLiveSlotCount();
    renderLiveModeButtonIcons();
    [1, 2, 3].forEach((n) => {
      const btn = $(`liveModeSlotBtn${n}`);
      if (!btn) return;
      const pressed = isActive && count === n;
      btn.classList.toggle("active", pressed);
      btn.setAttribute("aria-pressed", pressed ? "true" : "false");
    });
  }

  function syncLiveSlotCountUi() {
    const count = getLiveSlotCount();
    const stage = $("liveStage");
    if (stage) stage.dataset.slotCount = String(count);
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      const slotEl = $(`liveSlot${idx}`);
      const visible = idx < count;
      if (slotEl) slotEl.classList.toggle("hidden", !visible);
      if (!visible) {
        state.liveFollowSeq[idx] += 1;
        state.liveSlots[idx] = null;
        slotEl?.classList.remove("drop-hover");
      }
      renderLiveSlotUi(idx);
    }
    syncLiveModeButtonsUi();
  }

  function getLiveLayoutPayload() {
    const count = getLiveSlotCount();
    const slots = [];
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      if (idx >= count) {
        slots.push(null);
        continue;
      }
      const rect = $(`liveSlotBody${idx}`)?.getBoundingClientRect();
      slots.push(
        rect ? { left: rect.left, top: rect.top, width: rect.width, height: rect.height } : null
      );
    }
    return {
      viewportWidth: window.innerWidth || 0,
      viewportHeight: window.innerHeight || 0,
      slots,
    };
  }

  function scheduleLiveLayoutSync() {
    if (state.liveMode === "off") return;
    if (state.liveLayoutRaf) return;
    state.liveLayoutRaf = requestAnimationFrame(() => {
      state.liveLayoutRaf = null;
      if (state.liveMode === "off") return;
      apiCall("update_live_layout", getLiveLayoutPayload()).catch(() => {});
    });
  }

  function formatMinBufferSec(sec) {
    const num = Number(sec);
    const safe = Number.isFinite(num) ? Math.max(1.0, Math.min(4.0, Math.round(num * 2) / 2)) : 2.0;
    return `${safe.toFixed(1)}초`;
  }

  function formatLatencySpeed(speed) {
    const num = Number(speed);
    const safe = Number.isFinite(num) ? Math.max(1.05, Math.min(1.5, Math.round(num * 20) / 20)) : 1.1;
    const str = safe.toFixed(2).replace(/0$/, "");
    return `${str}x`;
  }

  function renderLiveSlotLatencyUi(slotIdx) {
    const info = state.liveSlots[slotIdx];
    const latEl = $(`liveSlotLatency${slotIdx}`);
    const catchBtn = $(`liveSlotCatchup${slotIdx}`);
    const active = Boolean(info && info.channelId);

    if (catchBtn) {
      catchBtn.classList.toggle("hidden", !active);
    }
    if (!latEl) return;
    latEl.classList.toggle("hidden", !active);
    latEl.classList.remove("latency-normal", "latency-warn", "latency-danger");
    if (!active) {
      latEl.textContent = "--";
      latEl.title = "실시간 지연시간";
      return;
    }
    const stats = info.latencyStats;
    const latSec = stats && typeof stats.latencySec === "number" ? stats.latencySec : null;
    if (latSec === null || Number.isNaN(latSec)) {
      latEl.textContent = "--";
      latEl.title = "지연시간 측정 중...";
      return;
    }
    const displayText = `${latSec.toFixed(1)}s`;
    latEl.textContent = stats.catchingUp ? `${displayText}(${stats.playbackRate || 1}x)` : displayText;
    if (latSec < 5) {
      latEl.classList.add("latency-normal");
    } else if (latSec < 10) {
      latEl.classList.add("latency-warn");
    } else {
      latEl.classList.add("latency-danger");
    }
    const tipParts = [`지연시간: ${latSec.toFixed(1)}초`];
    if (typeof stats.bufferSec === "number") {
      const safeSuffix =
        typeof stats.safeBufferSec === "number" ? ` (안전 ${stats.safeBufferSec.toFixed(1)}초)` : "";
      tipParts.push(`버퍼: ${stats.bufferSec.toFixed(1)}초${safeSuffix}`);
    }
    if (stats.resolution) tipParts.push(`화질: ${stats.resolution}${stats.fps ? `@${stats.fps}` : ""}`);
    if (typeof stats.bitrate === "number") tipParts.push(`비트레이트: ${formatNumber(stats.bitrate)} Kbps`);
    if (stats.catchingUp) {
      tipParts.push(`따라잡기 중 (${stats.playbackRate || 1}x)`);
    } else if (stats.bufferState === "cushion" || stats.bufferState === "warmup") {
      tipParts.push(`버퍼 안정화 중 (${stats.playbackRate || 1}x)`);
    } else if (stats.bufferState === "cruise") {
      tipParts.push(`미세 지연 보정 중 (${stats.playbackRate || 1}x)`);
    } else if (stats.bufferState === "refresh") {
      tipParts.push("버퍼 재동기화 중");
    }
    latEl.title = tipParts.join(" · ");
  }

  function renderLiveSlotAudioPanUi(slotIdx) {
    const panEl = $(`liveSlotAudioPan${slotIdx}`);
    if (!panEl) return;
    const info = state.liveSlots[slotIdx];
    const active = Boolean(info && info.channelId);
    const pan = active ? String(state.liveSlotAudioPans?.[slotIdx] || "stereo") : "stereo";
    panEl.classList.remove("pan-left", "pan-right");
    if (pan === "left") {
      panEl.textContent = "L";
      panEl.title = "왼쪽 채널로 출력 중";
      panEl.classList.add("pan-left");
      panEl.classList.remove("hidden");
    } else if (pan === "right") {
      panEl.textContent = "R";
      panEl.title = "오른쪽 채널로 출력 중";
      panEl.classList.add("pan-right");
      panEl.classList.remove("hidden");
    } else {
      panEl.textContent = "";
      panEl.title = "";
      panEl.classList.add("hidden");
    }
  }

  function applyLiveAudioPans(pans) {
    if (!Array.isArray(pans)) return;
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      const raw = pans[idx];
      state.liveSlotAudioPans[idx] = raw === "left" || raw === "right" ? raw : "stereo";
      renderLiveSlotAudioPanUi(idx);
    }
  }

  function syncLiveAudioPansFromState(paneState) {
    const slots = paneState && Array.isArray(paneState.slots) ? paneState.slots : null;
    if (!slots) return;
    applyLiveAudioPans(
      [0, 1, 2].map((idx) => (slots[idx] && typeof slots[idx].audioPan === "string" ? slots[idx].audioPan : "stereo"))
    );
  }

  function renderLiveSlotUi(slotIdx) {
    const info = state.liveSlots[slotIdx];
    const slotEl = $(`liveSlot${slotIdx}`);
    const titleEl = $(`liveSlotTitle${slotIdx}`);
    const followBtn = $(`liveSlotFollow${slotIdx}`);
    const notifyBtn = $(`liveSlotNotify${slotIdx}`);
    const reloadBtn = $(`liveSlotReload${slotIdx}`);
    const openBtn = $(`liveSlotOpen${slotIdx}`);
    const closeBtn = $(`liveSlotClose${slotIdx}`);
    const promptTitleEl = $(`liveSlotPromptTitle${slotIdx}`);
    const promptSubEl = $(`liveSlotPromptSub${slotIdx}`);
    const active = Boolean(info && info.channelId);

    if (slotEl) slotEl.classList.toggle("active", active);
    if (titleEl) {
      if (active) {
        const displayName = info.channelName || info.channelId;
        titleEl.textContent = displayName;
        titleEl.title = displayName;
      } else {
        titleEl.textContent = "비어 있음";
        titleEl.title = "";
      }
    }

    renderLiveSlotAudioPanUi(slotIdx);
    renderLiveSlotLatencyUi(slotIdx);

    const loggedIn = Boolean(state.user && state.user.loggedIn);
    const fState = active ? (info.followState || "not_following") : "not_following";
    const isFollowing = active && loggedIn && fState === "following";
    const isFollowBusy = Boolean(active && info.followBusy);

    if (followBtn) {
      followBtn.classList.toggle("hidden", !active);
      if (active) {
        const isLoading = loggedIn && fState === "loading";

        followBtn.classList.toggle("following", isFollowing);
        followBtn.disabled = isLoading || isFollowBusy;
        if (isFollowBusy) {
          followBtn.textContent = isFollowing ? "해제 중..." : "처리 중...";
          followBtn.title = "요청 처리 중";
        } else if (isLoading) {
          followBtn.textContent = "확인 중...";
          followBtn.title = "팔로우 상태 확인 중";
        } else if (isFollowing) {
          followBtn.textContent = "팔로잉";
          followBtn.title = `${info.channelName || info.channelId} 팔로우 취소`;
        } else {
          followBtn.textContent = "팔로우";
          followBtn.title = loggedIn ? `${info.channelName || info.channelId} 팔로우` : "로그인 후 팔로우";
        }
      } else {
        followBtn.classList.remove("following");
        followBtn.disabled = false;
        followBtn.textContent = "팔로우";
        followBtn.title = "채널 팔로우";
      }
    }

    if (notifyBtn) {
      const showNotify = active && isFollowing;
      notifyBtn.classList.toggle("hidden", !showNotify);
      if (showNotify) {
        const isNotifyLoading = info.notifyState === "loading";
        const isNotifyOn = info.notifyState === true;
        const isNotifyBusy = Boolean(info.notifyBusy) || isFollowBusy;
        const iconMode = isNotifyOn ? "on" : "off";
        if (notifyBtn.dataset.iconMode !== iconMode) {
          notifyBtn.dataset.iconMode = iconMode;
          notifyBtn.replaceChildren(makeBellIconSvg(isNotifyOn));
        }
        notifyBtn.classList.toggle("notifying", isNotifyOn);
        notifyBtn.disabled = isNotifyLoading || isNotifyBusy;
        notifyBtn.setAttribute("aria-pressed", isNotifyOn ? "true" : "false");
        if (isNotifyBusy) {
          notifyBtn.title = "알림 설정 변경 중...";
        } else if (isNotifyLoading) {
          notifyBtn.title = "알림 설정 확인 중...";
        } else if (isNotifyOn) {
          notifyBtn.title = "방송 알림 켜짐 (클릭하여 끄기)";
        } else {
          notifyBtn.title = "방송 알림 꺼짐 (클릭하여 켜기)";
        }
      } else {
        notifyBtn.classList.remove("notifying");
        notifyBtn.disabled = false;
        notifyBtn.setAttribute("aria-pressed", "false");
        notifyBtn.title = "방송 알림 설정";
        if (notifyBtn.dataset.iconMode !== "off") {
          notifyBtn.dataset.iconMode = "off";
          notifyBtn.replaceChildren(makeBellIconSvg(false));
        }
      }
    }

    [reloadBtn, openBtn, closeBtn].forEach((btn) => {
      if (btn) btn.classList.toggle("hidden", !active);
    });
    if (promptTitleEl) {
      promptTitleEl.textContent = active
        ? "여기에 놓으면 방송이 교체됩니다"
        : "여기에 방송을 끌어다 놓으세요";
    }
    if (promptSubEl) {
      const sideLabel = state.liveMode === "vertical" ? "위쪽" : "왼쪽";
      promptSubEl.textContent = active
        ? `현재 재생 중: ${info.channelName || info.channelId} (이전 방송은 자동으로 꺼집니다)`
        : `${sideLabel} 방송 카드를 누른 채로 이 창에 놓으면 라이브가 재생됩니다`;
    }
  }

  async function fetchLiveSlotFollowStatus(slotIdx, channelId) {
    const seq = ++state.liveFollowSeq[slotIdx];
    const current = state.liveSlots[slotIdx];
    if (!current || current.channelId !== channelId) return;

    if (!state.user || !state.user.loggedIn) {
      current.followState = "not_following";
      current.notifyState = false;
      renderLiveSlotUi(slotIdx);
      return;
    }

    const knownInSet = state.followedChannelIds.has(channelId);
    const cachedNotif = state.followedNotifications?.[channelId];
    if (knownInSet) {
      current.followState = "following";
      if (typeof cachedNotif === "boolean") {
        current.notifyState = cachedNotif;
      } else if (typeof current.notifyState !== "boolean") {
        current.notifyState = "loading";
      }
    } else if (current.followState !== "following") {
      current.followState = "loading";
      current.notifyState = "loading";
    }
    renderLiveSlotUi(slotIdx);
    try {
      const res = await apiCall("get_channel_follow_status", channelId);
      const latest = state.liveSlots[slotIdx];
      if (!latest || latest.channelId !== channelId || state.liveFollowSeq[slotIdx] !== seq) return;
      if (res && res.loggedIn === false) {
        latest.followState = "not_following";
        latest.notifyState = false;
      } else {
        if (Array.isArray(res?.followedChannelIds)) {
          setFollowedChannelIds(res.followedChannelIds, res.followedNotifications || null);
        }
        if (res && res.ok) {
          if (res.known === true || res.following === true) {
            const isFollowing = Boolean(res.following);
            latest.followState = isFollowing ? "following" : "not_following";
            if (!isFollowing) {
              latest.notifyState = false;
              delete state.followedNotifications[channelId];
            } else if (typeof res.notification === "boolean") {
              latest.notifyState = res.notification;
              state.followedNotifications[channelId] = res.notification;
            } else if (typeof state.followedNotifications?.[channelId] === "boolean") {
              latest.notifyState = state.followedNotifications[channelId];
            } else if (latest.notifyState === "loading") {
              latest.notifyState = false;
            }
            applyFollowedChannelMembership(channelId, isFollowing);
            syncCardFollowButtons(channelId);
          } else {
            const fallbackFollowed = state.followedChannelIds.has(channelId);
            latest.followState = fallbackFollowed ? "following" : "not_following";
            if (!fallbackFollowed) {
              latest.notifyState = false;
            } else if (typeof res.notification === "boolean") {
              latest.notifyState = res.notification;
              state.followedNotifications[channelId] = res.notification;
            } else if (typeof state.followedNotifications?.[channelId] === "boolean") {
              latest.notifyState = state.followedNotifications[channelId];
            } else {
              latest.notifyState = false;
            }
            syncCardFollowButtons(channelId);
          }
        } else {
          const fallbackFollowed = state.followedChannelIds.has(channelId);
          latest.followState = fallbackFollowed ? "following" : "not_following";
          if (!fallbackFollowed) {
            latest.notifyState = false;
          } else if (typeof state.followedNotifications?.[channelId] === "boolean") {
            latest.notifyState = state.followedNotifications[channelId];
          } else if (latest.notifyState === "loading") {
            latest.notifyState = false;
          }
        }
      }
    } catch {
      const latest = state.liveSlots[slotIdx];
      if (!latest || latest.channelId !== channelId || state.liveFollowSeq[slotIdx] !== seq) return;
      const fallbackFollowed = state.followedChannelIds.has(channelId);
      latest.followState = fallbackFollowed ? "following" : "not_following";
      if (!fallbackFollowed) {
        latest.notifyState = false;
      } else if (typeof state.followedNotifications?.[channelId] === "boolean") {
        latest.notifyState = state.followedNotifications[channelId];
      } else if (latest.notifyState === "loading") {
        latest.notifyState = false;
      }
    }
    renderLiveSlotUi(slotIdx);
  }

  window.__onLiveSlotFollowDetected = (slotIdx, channelId, following, notification = null) => {
    if (!channelId || typeof following !== "boolean") return;
    if (!state.user || !state.user.loggedIn) return;
    applyFollowedChannelMembership(channelId, following);
    syncCardFollowButtons(channelId);
    const nextState = following ? "following" : "not_following";
    const resolvedBoolNotif = typeof notification === "boolean" ? notification : null;
    if (!following) {
      delete state.followedNotifications[channelId];
    } else if (resolvedBoolNotif !== null) {
      state.followedNotifications[channelId] = resolvedBoolNotif;
    }
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      const slot = state.liveSlots[idx];
      if (slot && slot.channelId === channelId && !slot.followBusy) {
        if (idx === slotIdx && (!following || resolvedBoolNotif !== null)) {
          state.liveFollowSeq[idx] += 1;
        }
        slot.followState = nextState;
        if (!following) {
          slot.notifyState = false;
        } else if (resolvedBoolNotif !== null && !slot.notifyBusy) {
          slot.notifyState = resolvedBoolNotif;
        } else if (slot.notifyState === "loading" && typeof state.followedNotifications?.[channelId] === "boolean") {
          slot.notifyState = state.followedNotifications[channelId];
        }
        renderLiveSlotUi(idx);
      }
    }
    if (state.filters.follow_filter !== "all") {
      runQuery({ skipAutoFetch: true, preserveScroll: true });
    }
  };

  window.__onLiveSlotNavigated = (slotIdx, channelId, channelName = "", liveTitle = "") => {
    const idx = Number.parseInt(slotIdx, 10);
    const cid = String(channelId || "").trim();
    if (Number.isNaN(idx) || idx < 0 || idx >= MAX_LIVE_SLOTS || !cid) return;
    const slot = state.liveSlots[idx];
    if (!slot) return;
    const changed = slot.channelId !== cid;
    let resolvedName = String(channelName || "").trim();
    let resolvedTitle = String(liveTitle || "").trim();
    if (!resolvedName || !resolvedTitle) {
      const cached =
        (state.baseFilteredItems || []).find((x) => x.channelId === cid) ||
        (state.allFilteredItems || []).find((x) => x.channelId === cid);
      if (cached) {
        if (!resolvedName) resolvedName = String(cached.channelName || "");
        if (!resolvedTitle) resolvedTitle = String(cached.liveTitle || "");
      }
    }
    slot.active = true;
    slot.channelId = cid;
    if (resolvedName) {
      slot.channelName = resolvedName;
    } else if (changed) {
      slot.channelName = "";
    }
    if (resolvedTitle) {
      slot.liveTitle = resolvedTitle;
    } else if (changed) {
      slot.liveTitle = "";
    }
    slot.latencyStats = null;
    if (changed) {
      slot.followState = "not_following";
      slot.notifyState = false;
      fetchLiveSlotFollowStatus(idx, cid);
    }
    renderLiveSlotUi(idx);
  };

  window.__onFollowedListSynced = (channelIds, notificationMap = null) => {
    if (!state.user || !state.user.loggedIn || !Array.isArray(channelIds)) return;
    setFollowedChannelIds(channelIds, notificationMap);
    syncCardFollowButtons();
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      const slot = state.liveSlots[idx];
      if (slot && slot.channelId && !slot.followBusy && state.followedChannelIds.has(slot.channelId)) {
        let changed = false;
        if (slot.followState !== "following") {
          slot.followState = "following";
          changed = true;
        }
        const mappedNotif = notificationMap && typeof notificationMap === "object"
          ? notificationMap[slot.channelId]
          : state.followedNotifications?.[slot.channelId];
        if (typeof mappedNotif === "boolean" && !slot.notifyBusy && slot.notifyState !== mappedNotif) {
          slot.notifyState = mappedNotif;
          changed = true;
        }
        if (changed) renderLiveSlotUi(idx);
      }
    }
    if (state.filters.follow_filter !== "all") {
      runQuery({ skipAutoFetch: true, preserveScroll: true });
    }
  };

  window.__onLiveSlotLatency = (slotIdx, channelId, stats) => {
    const info = state.liveSlots[slotIdx];
    if (!info || info.channelId !== channelId || !stats || typeof stats !== "object") return;
    info.latencyStats = stats;
    renderLiveSlotLatencyUi(slotIdx);
  };

  window.__onLiveAudioPanChanged = (pans) => {
    applyLiveAudioPans(pans);
  };

  function refreshAllLiveSlotFollows() {
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      const slot = state.liveSlots[idx];
      if (slot && slot.channelId) {
        fetchLiveSlotFollowStatus(idx, slot.channelId);
      } else {
        renderLiveSlotUi(idx);
      }
    }
  }

  async function executeLiveSlotFollowToggle(slotIdx, nextFollow) {
    const info = state.liveSlots[slotIdx];
    if (!info || !info.channelId || info.followBusy) return;
    const cid = info.channelId;
    const chName = info.channelName || cid;
    info.followBusy = true;
    state.followPendingChannels.add(cid);
    syncCardFollowButtons(cid);
    renderLiveSlotUi(slotIdx);

    try {
      const res = await apiCall("set_channel_follow", cid, nextFollow);
      if (res && res.loggedIn === false) {
        applyFollowedChannelMembership(cid, false);
        if (state.liveSlots[slotIdx]?.channelId === cid) {
          state.liveSlots[slotIdx].followState = "not_following";
        }
        showToast("로그인이 필요합니다.");
        openLoginModal();
        return;
      }
      if (!res || !res.ok) {
        showToast(res?.error || (nextFollow ? "팔로우 요청에 실패했습니다." : "언팔로우 요청에 실패했습니다."));
        return;
      }

      if (Array.isArray(res.followedChannelIds)) {
        setFollowedChannelIds(res.followedChannelIds, res.followedNotifications || null);
      } else {
        applyFollowedChannelMembership(cid, Boolean(res.following));
      }
      const appliedState = res.following ? "following" : "not_following";
      const nextNotif = res.following ? (typeof res.notification === "boolean" ? res.notification : true) : false;
      if (res.following) {
        state.followedNotifications[cid] = nextNotif;
      } else {
        delete state.followedNotifications[cid];
      }
      if (typeof res.followerCount === "number" && typeof window.__onChannelStatsUpdated === "function") {
        window.__onChannelStatsUpdated({ [cid]: { followerCount: res.followerCount } });
      }
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        if (state.liveSlots[idx] && state.liveSlots[idx].channelId === cid) {
          state.liveFollowSeq[idx] += 1;
          state.liveSlots[idx].followState = appliedState;
          state.liveSlots[idx].notifyState = nextNotif;
          renderLiveSlotUi(idx);
        }
      }
      if (res.following) {
        showToast(
          res.autoNotificationDisabled
            ? `${chName} 채널을 팔로우했습니다. (알림 자동 해제됨)`
            : `${chName} 채널을 팔로우했습니다.`
        );
      } else {
        showToast(`${chName} 채널을 언팔로우했습니다.`);
      }
      if (state.filters.follow_filter !== "all") {
        await runQuery({ skipAutoFetch: true, preserveScroll: true });
      }
    } catch (err) {
      showToast(`팔로우 상태 변경 실패: ${err.message || err}`);
    } finally {
      state.followPendingChannels.delete(cid);
      syncCardFollowButtons(cid);
      if (state.liveSlots[slotIdx] && state.liveSlots[slotIdx].channelId === cid) {
        state.liveSlots[slotIdx].followBusy = false;
        renderLiveSlotUi(slotIdx);
      }
    }
  }

  function handleLiveSlotFollowClick(slotIdx) {
    const info = state.liveSlots[slotIdx];
    if (!info || !info.channelId || info.followBusy) return;
    if (!state.user || !state.user.loggedIn) {
      showToast("팔로우하려면 네이버 로그인이 필요합니다.");
      openLoginModal();
      return;
    }
    if (info.followState === "loading") return;
    if (info.followState === "following") {
      const cid = info.channelId;
      const chName = info.channelName || cid;
      openConfirmModal({
        title: "언팔로우 확인",
        message: `'${chName}' 채널을 언팔로우하시겠습니까?`,
        confirmLabel: "언팔로우",
        onConfirm: async () => {
          closeConfirmModal();
          if (state.liveSlots[slotIdx]?.channelId === cid) {
            await executeLiveSlotFollowToggle(slotIdx, false);
          }
        },
      });
      return;
    }
    executeLiveSlotFollowToggle(slotIdx, true);
  }

  async function handleLiveSlotNotifyClick(slotIdx) {
    const info = state.liveSlots[slotIdx];
    if (!info || !info.channelId || info.followBusy || info.notifyBusy) return;
    if (!state.user || !state.user.loggedIn) {
      showToast("알림 설정을 변경하려면 네이버 로그인이 필요합니다.");
      openLoginModal();
      return;
    }
    if (info.followState !== "following" || info.notifyState === "loading") return;

    const cid = info.channelId;
    const chName = info.channelName || cid;
    const nextNotify = !(info.notifyState === true);
    info.notifyBusy = true;
    renderLiveSlotUi(slotIdx);

    try {
      const res = await apiCall("set_channel_notification", cid, nextNotify);
      if (res && res.loggedIn === false) {
        showToast("로그인이 필요합니다.");
        openLoginModal();
        return;
      }
      if (!res || !res.ok) {
        showToast(res?.error || "알림 설정 변경에 실패했습니다.");
        return;
      }
      const applied = typeof res.notification === "boolean" ? res.notification : nextNotify;
      state.followedNotifications[cid] = applied;
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        if (state.liveSlots[idx] && state.liveSlots[idx].channelId === cid) {
          state.liveSlots[idx].notifyState = applied;
          renderLiveSlotUi(idx);
        }
      }
      showToast(applied ? `${chName} 방송 알림을 켰습니다.` : `${chName} 방송 알림을 껐습니다.`);
    } catch (err) {
      showToast(`알림 설정 변경 실패: ${err.message || err}`);
    } finally {
      if (state.liveSlots[slotIdx] && state.liveSlots[slotIdx].channelId === cid) {
        state.liveSlots[slotIdx].notifyBusy = false;
        renderLiveSlotUi(slotIdx);
      }
    }
  }

  function renderLiveDragGhost(item) {
    const ghost = $("liveDragGhost");
    if (!ghost) return;
    ghost.innerHTML = "";
    if (item.thumbnailUrl) {
      const thumb = document.createElement("img");
      thumb.className = "live-drag-ghost-thumb";
      thumb.src = item.thumbnailUrl;
      thumb.alt = "";
      thumb.referrerPolicy = "no-referrer";
      ghost.appendChild(thumb);
    }
    const meta = document.createElement("div");
    meta.className = "live-drag-ghost-meta";
    const ch = document.createElement("div");
    ch.className = "live-drag-ghost-channel";
    ch.textContent = item.channelName || item.channelId;
    const ti = document.createElement("div");
    ti.className = "live-drag-ghost-title";
    ti.textContent = item.liveTitle || "치지직 라이브";
    meta.appendChild(ch);
    meta.appendChild(ti);
    ghost.appendChild(meta);
  }

  function positionLiveDragGhost(clientX, clientY, isTouch = false) {
    const ghost = $("liveDragGhost");
    if (!ghost) return;
    const x = Math.min(Math.max(8, clientX + (isTouch ? -60 : 14)), Math.max(8, window.innerWidth - 270));
    const y = isTouch
      ? Math.min(Math.max(8, clientY - 52), Math.max(8, window.innerHeight - 60))
      : Math.min(Math.max(8, clientY + 14), Math.max(8, window.innerHeight - 60));
    ghost.style.transform = `translate3d(${x}px, ${y}px, 0)`;
  }

  function updateDragHoverSlot(drag, clientX, clientY) {
    const hover = hitTestLiveSlot(clientX, clientY);
    if (drag.hoverSlot !== hover) {
      drag.hoverSlot = hover;
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        $(`liveSlot${idx}`)?.classList.toggle("drop-hover", hover === idx);
      }
    }
  }

  function normalizeNotificationDateLabel(raw) {
    const text = String(raw || "").trim();
    if (!text) return "";
    if (/^\d{2}\.\d{2}$/.test(text)) return text;
    const d = new Date(text);
    if (!Number.isNaN(d.getTime())) {
      return `${String(d.getMonth() + 1).padStart(2, "0")}.${String(d.getDate()).padStart(2, "0")}`;
    }
    const m = text.match(/(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/);
    if (m) {
      return `${String(m[2]).padStart(2, "0")}.${String(m[3]).padStart(2, "0")}`;
    }
    return text.slice(0, 10);
  }

  function closeNotifDropdown() {
    state.notifDropdownOpen = false;
    $("notifDropdown")?.classList.add("hidden");
    $("notifBellBtn")?.setAttribute("aria-expanded", "false");
  }

  async function openNotifDropdown() {
    if (!state.user || !state.user.loggedIn) return;
    state.notifDropdownOpen = true;
    $("notifDropdown")?.classList.remove("hidden");
    $("notifBellBtn")?.setAttribute("aria-expanded", "true");
    if (state.liveNotifications?.unread) {
      state.liveNotifications.unread = false;
      $("notifUnreadDot")?.classList.add("hidden");
      try {
        const res = await apiCall("mark_live_notifications_read");
        if (res && typeof res === "object") {
          state.liveNotifications = res;
        }
      } catch {}
    }
    renderNotificationsBellAndList();
  }

  async function refreshNotificationsFromServer() {
    try {
      const res = await apiCall("get_live_notifications");
      if (res && typeof res === "object") {
        state.liveNotifications = res;
        renderNotificationsBellAndList();
      }
    } catch {}
  }

  window.__onLiveNotificationsUpdated = (data) => {
    if (!data || typeof data !== "object") return;
    state.liveNotifications = {
      items: Array.isArray(data.items) ? data.items : [],
      unread: state.notifDropdownOpen ? false : Boolean(data.unread),
    };
    if (state.notifDropdownOpen && data.unread) {
      apiCall("mark_live_notifications_read").catch(() => {});
    }
    renderNotificationsBellAndList();
  };

  function renderNotificationsBellAndList() {
    const wrap = $("notifBellWrap");
    if (!wrap) return;
    const isLoggedIn = Boolean(state.user && state.user.loggedIn);
    wrap.classList.toggle("hidden", !isLoggedIn);
    if (!isLoggedIn) {
      closeNotifDropdown();
      return;
    }
    const data = state.liveNotifications || { items: [], unread: false };
    const rawItems = Array.isArray(data.items) ? data.items : [];
    const items = [...rawItems].sort((a, b) => {
      const ta = Number(a?.openTimestamp) || (parseOpenTimestampMs(a?.openDate) / 1000) || 0;
      const tb = Number(b?.openTimestamp) || (parseOpenTimestampMs(b?.openDate) / 1000) || 0;
      if (ta > 0 && tb > 0 && ta !== tb) return tb - ta;
      if ((ta > 0) !== (tb > 0)) return ta > 0 ? -1 : 1;
      const la = Number(a?.liveId) || 0;
      const lb = Number(b?.liveId) || 0;
      if (la !== lb) return lb - la;
      return String(a?.channelName || "").localeCompare(String(b?.channelName || ""), "ko");
    });
    const unread = Boolean(data.unread) && !state.notifDropdownOpen && items.length > 0;
    $("notifUnreadDot")?.classList.toggle("hidden", !unread);

    const listEl = $("notifList");
    const emptyEl = $("notifEmptyState");
    if (!listEl) return;
    listEl.innerHTML = "";
    if (emptyEl) emptyEl.classList.toggle("hidden", items.length > 0);
    if (items.length === 0) return;

    const frag = document.createDocumentFragment();
    for (const item of items) {
      if (!item || !item.channelId) continue;
      const row = document.createElement("div");
      row.className = "notif-item";
      row.dataset.channelId = item.channelId;

      if (item.channelImageUrl) {
        const img = document.createElement("img");
        img.className = "notif-item-avatar";
        img.src = item.channelImageUrl;
        img.alt = item.channelName || "";
        img.draggable = false;
        img.decoding = "async";
        img.referrerPolicy = "no-referrer";
        row.appendChild(img);
      } else {
        const fb = makeAvatarFallback(item.channelName || "?");
        fb.classList.add("notif-item-avatar");
        row.appendChild(fb);
      }

      const body = document.createElement("div");
      body.className = "notif-item-body";

      const sub = document.createElement("div");
      sub.className = "notif-item-sub";
      const liveDot = document.createElement("span");
      liveDot.className = "notif-item-live-dot";
      sub.appendChild(liveDot);
      const subText = document.createElement("span");
      subText.textContent = `${item.channelName || item.channelId}님의 라이브 시작`;
      sub.appendChild(subText);
      body.appendChild(sub);

      const titleEl = document.createElement("div");
      titleEl.className = "notif-item-title";
      titleEl.textContent = item.liveTitle || "(제목 없음)";
      body.appendChild(titleEl);

      const openClockText = formatOpenClockTime(item.openDate);
      if (openClockText) {
        const dateEl = document.createElement("div");
        dateEl.className = "notif-item-date";
        dateEl.textContent = openClockText;
        body.appendChild(dateEl);
      }

      row.appendChild(body);

      const dragItem = {
        channelId: item.channelId,
        channelName: item.channelName || item.channelId,
        liveTitle: item.liveTitle || "",
        channelImageUrl: item.channelImageUrl || "",
        thumbnailUrl: item.thumbnailUrl || item.channelImageUrl || "",
        liveUrl: item.liveUrl || `https://chzzk.naver.com/live/${item.channelId}`,
      };
      row.addEventListener("pointerdown", (ev) => {
        if (state.liveMode === "off") return;
        const pointerType = ev.pointerType || "mouse";
        if (pointerType === "touch" && ev.isPrimary === false) return;
        if (pointerType !== "touch" && ev.button !== 0) return;
        const drag = {
          pointerId: ev.pointerId,
          pointerType,
          startX: ev.clientX,
          startY: ev.clientY,
          lastX: ev.clientX,
          lastY: ev.clientY,
          item: dragItem,
          cardEl: row,
          active: false,
          hoverSlot: null,
          longPressTimer: null,
        };
        if (pointerType === "touch") {
          drag.longPressTimer = setTimeout(() => {
            if (state.liveDrag === drag && !drag.active) {
              activateLiveDrag(drag, drag.lastX, drag.lastY);
            }
          }, 220);
        }
        state.liveDrag = drag;
      });
      row.addEventListener("click", () => {
        if (state.suppressNextCardClick) {
          state.suppressNextCardClick = false;
          return;
        }
        closeNotifDropdown();
        apiCall("open_live", item.channelId, state.settings.link_open_mode).catch((err) => {
          showToast(`링크 열기 실패: ${err.message}`);
        });
      });

      frag.appendChild(row);
    }
    listEl.appendChild(frag);
  }

  function activateLiveDrag(drag, clientX, clientY) {
    if (!drag || drag.active) return;
    if (drag.longPressTimer) {
      clearTimeout(drag.longPressTimer);
      drag.longPressTimer = null;
    }
    drag.active = true;
    closeNotifDropdown();
    drag.cardEl?.classList.add("touch-drag-active");
    try {
      drag.cardEl?.setPointerCapture(drag.pointerId);
    } catch {}
    renderLiveDragGhost(drag.item);
    $("liveDragGhost")?.classList.remove("hidden");
    document.body.classList.add("live-dragging");
    $("liveStage")?.classList.add("live-dragging");
    apiCall("set_live_drag_active", true).catch(() => {});
    positionLiveDragGhost(clientX, clientY, drag.pointerType === "touch");
    updateDragHoverSlot(drag, clientX, clientY);
  }

  function hitTestLiveSlot(clientX, clientY) {
    if (state.liveMode === "off" || $("liveStage")?.classList.contains("hidden")) return null;
    const count = getLiveSlotCount();
    for (let idx = 0; idx < count; idx += 1) {
      const el = $(`liveSlot${idx}`);
      if (!el || el.classList.contains("hidden")) continue;
      const rect = el.getBoundingClientRect();
      if (
        rect.width > 0 &&
        rect.height > 0 &&
        clientX >= rect.left &&
        clientX <= rect.right &&
        clientY >= rect.top &&
        clientY <= rect.bottom
      ) {
        return idx;
      }
    }
    return null;
  }

  function clearDragVisuals() {
    document.body.classList.remove("live-dragging");
    $("liveStage")?.classList.remove("live-dragging");
    document.querySelectorAll(".stream-card.touch-drag-active").forEach((el) => {
      el.classList.remove("touch-drag-active");
    });
    for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
      $(`liveSlot${idx}`)?.classList.remove("drop-hover");
    }
    $("liveDragGhost")?.classList.add("hidden");
  }

  async function setLiveModeLayout(targetMode, options = {}) {
    const next = targetMode === "horizontal" || targetMode === "vertical" ? targetMode : "off";
    if (next === state.liveMode) return;
    const prevMode = state.liveMode;
    if (state.liveDrag?.longPressTimer) {
      clearTimeout(state.liveDrag.longPressTimer);
    }
    state.liveMode = next;
    state.liveDrag = null;
    clearDragVisuals();

    const isActive = next !== "off";
    document.body.classList.toggle("live-mode", isActive);
    document.body.classList.toggle("live-mode-horizontal", next === "horizontal");
    document.body.classList.toggle("live-mode-vertical", next === "vertical");
    const shell = $("appShell");
    if (shell) {
      shell.classList.toggle("live-mode", isActive);
      shell.classList.toggle("live-mode-horizontal", next === "horizontal");
      shell.classList.toggle("live-mode-vertical", next === "vertical");
    }
    $("liveStage")?.classList.toggle("hidden", !isActive);

    syncLiveModeButtonsUi();

    const slotCount = getLiveSlotCount();
    if (!isActive) {
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        state.liveFollowSeq[idx] += 1;
        state.liveSlots[idx] = null;
      }
      applyLiveAudioPans(["stereo", "stereo", "stereo"]);
      syncLiveSlotCountUi();
      const p = apiCall("set_live_mode", false, null, "off", slotCount).catch((err) => {
        showToast(`라이브 모드 종료 실패: ${err.message || err}`);
      });
      state.liveTogglePromise = p;
      await p;
      ensureViewportFilled();
      return;
    }

    syncLiveSlotCountUi();
    const preserveSavedSlots = Boolean(options.preserveSavedSlots);
    const p = new Promise((resolve) => {
      requestAnimationFrame(() => {
        requestAnimationFrame(resolve);
      });
    }).then(() =>
      apiCall("set_live_mode", true, getLiveLayoutPayload(), next, slotCount, preserveSavedSlots).catch((err) => {
        showToast(`라이브 모드 전환 실패: ${err.message || err}`);
      })
    );
    state.liveTogglePromise = p;
    await p;
    if (prevMode === "off" || next !== prevMode) {
      ensureViewportFilled();
    }
  }

  async function toggleLiveMode(forceValue = null) {
    if (typeof forceValue === "string") {
      return setLiveModeLayout(forceValue);
    }
    if (typeof forceValue === "boolean") {
      return setLiveModeLayout(forceValue ? resolveDesiredLiveLayout() : "off");
    }
    return setLiveModeLayout(state.liveMode === "off" ? resolveDesiredLiveLayout() : "off");
  }

  async function handleLiveModeSlotButtonClick(targetCount) {
    const parsed = Number.parseInt(targetCount, 10);
    const count = parsed === 1 || parsed === 2 || parsed === 3 ? parsed : 2;
    if (state.liveMode !== "off" && getLiveSlotCount() === count) {
      await setLiveModeLayout("off");
      return;
    }
    if (state.liveMode !== "off") {
      applyLiveSlotCount(count);
      return;
    }
    state.settings.live_slot_count = count;
    syncLiveSlotCountUi();
    saveSettingsPatch({ live_slot_count: count });
    await setLiveModeLayout(resolveDesiredLiveLayout());
  }

  async function loadStreamIntoLiveSlot(slotIdx, item) {
    if (!item || !item.channelId) return;
    const isLoggedIn = Boolean(state.user && state.user.loggedIn);
    const initialFollowState = isLoggedIn
      ? (state.followedChannelIds.has(item.channelId) ? "following" : "loading")
      : "not_following";
    state.liveSlots[slotIdx] = {
      channelId: item.channelId,
      channelName: item.channelName || item.channelId,
      liveTitle: item.liveTitle || "",
      liveUrl: item.liveUrl || `https://chzzk.naver.com/live/${item.channelId}`,
      followState: initialFollowState,
      followBusy: false,
      notifyState: isLoggedIn ? "loading" : false,
      notifyBusy: false,
      latencyStats: null,
    };
    renderLiveSlotUi(slotIdx);
    fetchLiveSlotFollowStatus(slotIdx, item.channelId);
    const res = await apiCall(
      "load_live_slot",
      slotIdx,
      item.channelId,
      item.channelName || "",
      item.liveTitle || "",
      getLiveLayoutPayload()
    );
    if (!res?.ok) {
      showToast(res?.error || "라이브 화면을 불러오지 못했습니다.");
    } else if (res?.state) {
      syncLiveAudioPansFromState(res.state);
    }
  }

  async function closeLiveSlot(slotIdx) {
    state.liveFollowSeq[slotIdx] += 1;
    state.liveSlots[slotIdx] = null;
    renderLiveSlotUi(slotIdx);
    const res = await apiCall("close_live_slot", slotIdx).catch(() => null);
    if (res?.state) {
      syncLiveAudioPansFromState(res.state);
    }
  }

  async function reloadLiveSlot(slotIdx) {
    const info = state.liveSlots[slotIdx];
    if (info && info.channelId) {
      info.latencyStats = null;
      renderLiveSlotLatencyUi(slotIdx);
      fetchLiveSlotFollowStatus(slotIdx, info.channelId);
    }
    await apiCall("reload_live_slot", slotIdx).catch((err) => {
      showToast(`새로고침 실패: ${err.message || err}`);
    });
  }

  function selectCategory({ categoryType = "", categoryId = "", categoryValue = "" }) {
    const cid = String(categoryId || "").trim();
    const ctype = String(categoryType || "").trim();
    const cval = String(categoryValue || cid).trim();
    state.filters.category_type = cid ? ctype : "";
    state.filters.category_id = cid;
    state.filters.category_value = cid ? cval : "";
    state.filters.talk_only = Boolean(
      cid && cid.toLowerCase() === "talk" && (!ctype || ctype.toUpperCase() === "ETC")
    );
    syncCategoryUi();
    return runQuery();
  }

  function clearCategoryFilter() {
    state.filters.category_type = "";
    state.filters.category_id = "";
    state.filters.category_value = "";
    state.filters.talk_only = false;
    syncCategoryUi();
    return runQuery();
  }

  function renderCategoryModalList() {
    const container = $("categoryListContainer");
    if (!container) return;
    if (state.categoriesLoading) {
      container.innerHTML = `<div class="empty-state" style="margin: 28px auto;"><div class="loading-spinner"></div><p>카테고리 목록을 불러오는 중...</p></div>`;
      return;
    }

    const q = ($("categorySearchInput")?.value || "").trim().toLowerCase();
    const sortBy = state.categorySort === "viewers" ? "viewers" : "live_count";
    const items = (state.categories || [])
      .filter((c) => {
        if (!q) return true;
        return (
          (c.categoryValue || "").toLowerCase().includes(q) ||
          (c.categoryId || "").toLowerCase().includes(q)
        );
      })
      .slice()
      .sort((a, b) => {
        if (sortBy === "viewers") {
          const vDiff = (b.concurrentUserCount || 0) - (a.concurrentUserCount || 0);
          if (vDiff !== 0) return vDiff;
          return (b.openLiveCount || 0) - (a.openLiveCount || 0);
        }
        const lDiff = (b.openLiveCount || 0) - (a.openLiveCount || 0);
        if (lDiff !== 0) return lDiff;
        return (b.concurrentUserCount || 0) - (a.concurrentUserCount || 0);
      });

    container.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.margin = "28px auto";
      empty.innerHTML = "<p>일치하는 라이브 카테고리가 없습니다.</p>";
      container.appendChild(empty);
      return;
    }

    const activeCid = String(state.filters.category_id || "").toLowerCase();
    const frag = document.createDocumentFragment();
    for (const cat of items) {
      const btn = document.createElement("button");
      btn.type = "button";
      const isSelected = Boolean(activeCid && String(cat.categoryId || "").toLowerCase() === activeCid);
      btn.className = isSelected ? "category-item active" : "category-item";
      btn.dataset.categoryId = cat.categoryId;
      btn.dataset.categoryType = cat.categoryType;
      btn.dataset.categoryValue = cat.categoryValue;

      const left = document.createElement("div");
      left.className = "category-item-left";

      if (cat.posterImageUrl) {
        const img = document.createElement("img");
        img.className = "category-poster";
        img.src = cat.posterImageUrl;
        img.alt = cat.categoryValue;
        img.loading = "lazy";
        img.referrerPolicy = "no-referrer";
        img.addEventListener("error", () => {
          const fb = document.createElement("div");
          fb.className = "category-poster-fallback";
          fb.textContent = (cat.categoryValue || "?").slice(0, 1).toUpperCase();
          img.replaceWith(fb);
        });
        left.appendChild(img);
      } else {
        const fb = document.createElement("div");
        fb.className = "category-poster-fallback";
        fb.textContent = (cat.categoryValue || "?").slice(0, 1).toUpperCase();
        left.appendChild(fb);
      }

      const meta = document.createElement("div");
      meta.className = "category-item-meta";

      const nameEl = document.createElement("div");
      nameEl.className = "category-item-name";
      nameEl.textContent = cat.categoryValue || cat.categoryId;
      meta.appendChild(nameEl);

      const statsEl = document.createElement("div");
      statsEl.className = "category-item-stats";
      statsEl.textContent = `방송 ${formatNumber(cat.openLiveCount)}개 · 시청자 ${formatNumber(cat.concurrentUserCount)}명`;
      meta.appendChild(statsEl);

      left.appendChild(meta);
      btn.appendChild(left);

      if (isSelected) {
        const badge = document.createElement("span");
        badge.className = "category-item-badge";
        badge.textContent = "선택됨";
        btn.appendChild(badge);
      }

      btn.addEventListener("click", () => {
        closeCategoryModal();
        selectCategory({
          categoryType: cat.categoryType,
          categoryId: cat.categoryId,
          categoryValue: cat.categoryValue,
        });
      });
      frag.appendChild(btn);
    }
    container.appendChild(frag);
  }

  async function loadCategories(forceRefresh = false) {
    state.categoriesLoading = true;
    renderCategoryModalList();
    try {
      const res = await apiCall("get_live_categories", Boolean(forceRefresh));
      state.categories = Array.isArray(res?.categories) ? res.categories : [];
    } catch (err) {
      state.categories = [];
      showToast(`카테고리 목록 조회 실패: ${err.message || err}`);
    } finally {
      state.categoriesLoading = false;
      renderCategoryModalList();
    }
  }

  function openCategoryModal() {
    $("categorySearchInput").value = "";
    document.querySelectorAll("#categorySortGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.sort === state.categorySort);
    });
    $("categoryModal").classList.remove("hidden");
    loadCategories(false);
  }

  function closeCategoryModal() {
    $("categoryModal").classList.add("hidden");
  }

  function applyLiveSlotCount(count) {
    const parsed = Number.parseInt(count, 10);
    const nextCount = parsed === 1 || parsed === 2 || parsed === 3 ? parsed : 2;
    state.settings.live_slot_count = nextCount;
    syncSettingsUi();
    saveSettingsPatch({ live_slot_count: nextCount });
    if (state.liveMode !== "off") {
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          apiCall("set_live_slot_count", nextCount, getLiveLayoutPayload()).catch(() => {});
        });
      });
    }
    return nextCount;
  }

  function syncSettingsUi() {
    applyThemeAndAccent();
    const mode = state.settings.link_open_mode === "new_window" ? "new_window" : "existing";
    state.settings.link_open_mode = mode;

    const layoutModeRaw = state.settings.live_layout_mode;
    const layoutMode =
      layoutModeRaw === "horizontal" || layoutModeRaw === "vertical" ? layoutModeRaw : "auto";
    state.settings.live_layout_mode = layoutMode;

    const rawCount = Number.parseInt(state.settings.live_slot_count, 10);
    const slotCount = rawCount === 1 || rawCount === 2 || rawCount === 3 ? rawCount : 2;
    state.settings.live_slot_count = slotCount;

    const latencyMode = state.settings.latency_correction_mode === "smooth" ? "smooth" : "instant";
    state.settings.latency_correction_mode = latencyMode;
    const rawSpeed = Number(state.settings.latency_smooth_speed);
    const smoothSpeed = Number.isFinite(rawSpeed)
      ? Math.max(1.05, Math.min(1.5, Math.round(rawSpeed * 20) / 20))
      : 1.1;
    state.settings.latency_smooth_speed = smoothSpeed;
    const autoLatEnabled = Boolean(state.settings.auto_latency_enabled);
    state.settings.auto_latency_enabled = autoLatEnabled;
    const rawMinBuf = Number(state.settings.latency_min_buffer_sec);
    const minBufSec = Number.isFinite(rawMinBuf)
      ? Math.max(1.0, Math.min(4.0, Math.round(rawMinBuf * 2) / 2))
      : 2.0;
    state.settings.latency_min_buffer_sec = minBufSec;

    document.querySelectorAll("#themeModeGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === state.settings.theme);
    });
    document.querySelectorAll("#accentColorGroup .accent-color-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.accent === state.settings.accent_color);
    });
    document.querySelectorAll("#linkOpenModeGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === mode);
    });
    document.querySelectorAll("#liveLayoutModeGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === layoutMode);
    });
    document.querySelectorAll("#latencyCorrectionModeGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === latencyMode);
    });
    $("latencySmoothSpeedRow")?.classList.toggle("hidden", latencyMode !== "smooth");
    const speedInput = $("latencySmoothSpeedInput");
    if (speedInput) speedInput.value = String(smoothSpeed);
    const speedValEl = $("latencySmoothSpeedValue");
    if (speedValEl) speedValEl.textContent = formatLatencySpeed(smoothSpeed);

    const autoLatToggle = $("autoLatencyToggle");
    if (autoLatToggle) autoLatToggle.checked = autoLatEnabled;
    const minBufInput = $("latencyMinBufferInput");
    if (minBufInput) minBufInput.value = minBufSec.toFixed(1);
    const minBufValEl = $("latencyMinBufferValue");
    if (minBufValEl) minBufValEl.textContent = formatMinBufferSec(minBufSec);

    const autoDisableNotify = Boolean(state.settings.auto_disable_follow_notification);
    state.settings.auto_disable_follow_notification = autoDisableNotify;
    const autoDisableNotifyToggle = $("autoDisableNotifyToggle");
    if (autoDisableNotifyToggle) autoDisableNotifyToggle.checked = autoDisableNotify;

    const liveAudioSplit = Boolean(state.settings.live_audio_stereo_split);
    state.settings.live_audio_stereo_split = liveAudioSplit;
    const liveAudioSplitToggle = $("liveAudioStereoSplitToggle");
    if (liveAudioSplitToggle) liveAudioSplitToggle.checked = liveAudioSplit;

    const hideChatRanking = Boolean(state.settings.hide_chat_ranking);
    state.settings.hide_chat_ranking = hideChatRanking;
    const hideChatRankingToggle = $("hideChatRankingToggle");
    if (hideChatRankingToggle) hideChatRankingToggle.checked = hideChatRanking;

    const valid1080pModes = ["auto", "ua_spoof", "m3u8_rewrite", "off"];
    const live1080pMode = valid1080pModes.includes(state.settings.live_1080p_mode)
      ? state.settings.live_1080p_mode
      : "auto";
    state.settings.live_1080p_mode = live1080pMode;
    document.querySelectorAll("#live1080pModeGroup .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === live1080pMode);
    });

    const blockFilterEnabled = state.settings.block_filter_enabled !== false;
    state.settings.block_filter_enabled = blockFilterEnabled;
    const blockFilterToggle = $("blockFilterToggle");
    if (blockFilterToggle) blockFilterToggle.checked = blockFilterEnabled;
    $("blockedControlGroup")?.classList.toggle("is-off", !blockFilterEnabled);

    const autoCheckCb = $("autoCheckUpdateCheckbox");
    if (autoCheckCb) autoCheckCb.checked = Boolean(state.settings.auto_check_update);
    const versionBadge = $("appVersionBadge");
    if (versionBadge) versionBadge.textContent = state.appVersion || "v1.12";
    syncCollapsedFilterSectionsUi();
    syncLiveSlotCountUi();
  }

  function renderUpdateStatusEl(info) {
    const statusEl = $("updateCheckStatus");
    if (!statusEl || !info) return;
    statusEl.innerHTML = "";
    const version = state.appVersion || "v1.12";
    if (info.checking) {
      statusEl.textContent = `업데이트 확인 중... (현재 ${version})`;
      statusEl.classList.remove("hidden");
      return;
    }
    if (info.ok && info.hasUpdate) {
      const msg = document.createElement("span");
      msg.textContent = `새 버전(${info.latestVersion})이 출시되었습니다.`;
      statusEl.appendChild(msg);
      const linkBtn = document.createElement("button");
      linkBtn.type = "button";
      linkBtn.className = "btn-inline-link update-download-link";
      linkBtn.textContent = "다운로드 페이지 열기";
      linkBtn.addEventListener("click", () => {
        apiCall("open_release_page", info.releaseUrl || "", state.settings.link_open_mode).catch((err) => {
          showToast(`링크 열기 실패: ${err.message || err}`);
        });
      });
      statusEl.appendChild(linkBtn);
      statusEl.classList.remove("hidden");
      return;
    }
    if (info.ok) {
      statusEl.textContent = `현재 최신 버전(${version})입니다.`;
      statusEl.classList.remove("hidden");
      return;
    }
    statusEl.textContent = `업데이트 확인 실패: ${info.error || "네트워크 오류"}`;
    statusEl.classList.remove("hidden");
  }

  async function runUpdateCheck({ silent = false } = {}) {
    const version = state.appVersion || "v1.12";
    const btn = $("checkUpdateBtn");
    if (btn) btn.disabled = true;
    renderUpdateStatusEl({ checking: true });
    try {
      const res = await apiCall("check_for_updates");
      state.updateInfo = res || null;
      renderUpdateStatusEl(res);
      if (res && res.ok && res.hasUpdate) {
        showToast(`새 버전(${res.latestVersion})이 출시되었습니다! 설정에서 다운로드할 수 있습니다.`);
      } else if (res && res.ok) {
        if (!silent) showToast(`현재 최신 버전(${version})입니다.`);
      } else if (!silent) {
        showToast(`업데이트 확인 실패: ${res?.error || "네트워크 오류"}`);
      }
      return res;
    } catch (err) {
      const errInfo = { ok: false, error: String(err?.message || err) };
      state.updateInfo = errInfo;
      renderUpdateStatusEl(errInfo);
      if (!silent) showToast(`업데이트 확인 실패: ${errInfo.error}`);
      return errInfo;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function openSettingsModal() {
    const statusEl = $("updateCheckStatus");
    if (statusEl) {
      if (state.updateInfo && state.updateInfo.ok && state.updateInfo.hasUpdate) {
        renderUpdateStatusEl(state.updateInfo);
      } else {
        statusEl.textContent = "";
        statusEl.classList.add("hidden");
      }
    }
    syncSettingsUi();
    $("settingsModal").classList.remove("hidden");
  }

  function closeSettingsModal() {
    $("settingsModal").classList.add("hidden");
  }

  function saveSettingsPatch(patch) {
    state.settings = { ...state.settings, ...patch };
    const seq = ++state.settingsSeq;
    state.settingsSaveChain = state.settingsSaveChain
      .then(() => apiCall("update_settings", patch))
      .then((res) => {
        if (seq === state.settingsSeq && res && res.settings) {
          state.settings = { ...state.settings, ...res.settings };
        }
      })
      .catch(() => {});
  }

  function setLoginStatus(msg, kind = "") {
    const box = $("loginStatusBox");
    box.textContent = msg;
    box.className = `login-status ${kind}`.trim();
    box.classList.remove("hidden");
  }

  async function startNaverLoginFlow() {
    setLoginStatus("네이버 로그인 창을 여는 중입니다...");
    const res = await apiCall("start_naver_login");
    setLoginStatus(res.message || "네이버 로그인 창에서 로그인을 완료해주세요.");

    if (state.loginPollTimer) clearInterval(state.loginPollTimer);
    state.loginPollTimer = setInterval(async () => {
      try {
        const flow = await apiCall("get_login_flow_state");
        if (flow.message) {
          const kind = flow.status === "success" ? "ok" : flow.status === "error" ? "err" : "";
          setLoginStatus(flow.message, kind);
        }
        if (!flow.inProgress) {
          clearInterval(state.loginPollTimer);
          state.loginPollTimer = null;
          if (flow.status === "success" && flow.user?.loggedIn) {
            state.user = flow.user;
            if (Array.isArray(flow.followedChannelIds)) {
              setFollowedChannelIds(flow.followedChannelIds, flow.followedNotifications || null);
            } else {
              refreshFollowedChannelsFromServer().catch(() => {});
            }
            renderAuthArea();
            refreshNotificationsFromServer().catch(() => {});
            syncFollowFilterUi();
            syncCardFollowButtons();
            refreshAllLiveSlotFollows();
            closeLoginModal();
            showToast(`${flow.user.nickname || "네이버 계정"}으로 로그인되었습니다.`);
            await triggerRefresh(state.filters.talk_only, state.filters.min_viewers, state.filters.max_viewers, state.filters.uptime_max_minutes, state.filters.category_type, state.filters.category_id, state.filters.category_value, true);
          }
        }
      } catch (err) {
        clearInterval(state.loginPollTimer);
        state.loginPollTimer = null;
      }
    }, 600);
  }

  async function resetAllFilters() {
    const preservedIncludeTags = Array.isArray(state.filters.include_tags) ? [...state.filters.include_tags] : [];
    const preservedExcludeTags = Array.isArray(state.filters.exclude_tags) ? [...state.filters.exclude_tags] : [];
    state.filters = {
      min_viewers: 0,
      max_viewers: null,
      include_tags: preservedIncludeTags,
      exclude_tags: preservedExcludeTags,
      include_tag_sets: [],
      exclude_tag_sets: [],
      include_mode: "or",
      talk_only: false,
      category_type: "",
      category_id: "",
      category_value: "",
      follow_filter: "all",
      sort_by: "popular",
      first_broadcast_min_days: null,
      first_broadcast_max_days: null,
      uptime_preset: "",
      uptime_min_minutes: null,
      uptime_max_minutes: null,
      min_followers: null,
      max_followers: null,
      min_total_live_hours: null,
      max_total_live_hours: null,
      auto_refresh_enabled: Boolean(state.filters.auto_refresh_enabled),
      auto_refresh_seconds: state.filters.auto_refresh_seconds || 60,
      auto_refresh_skip_random: Boolean(state.filters.auto_refresh_skip_random),
      auto_refresh_pause_on_scroll: Boolean(state.filters.auto_refresh_pause_on_scroll),
    };
    state.searchQuery = "";
    $("searchInput").value = "";
    $("clearSearchBtn").classList.add("hidden");
    syncSidebarInputsFromState();
    rescheduleAutoRefresh();
    await runQuery();
  }

  function setupInfiniteScroll() {
    if (state.observer) state.observer.disconnect();
    state.observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            requestLoadMoreCards();
          }
        }
      },
      { root: $("mainScrollArea"), rootMargin: `0px 0px ${BOTTOM_SCROLL_THRESHOLD_PX}px 0px`, threshold: 0 }
    );
    state.observer.observe($("scrollSentinel"));
  }

  function bindEvents() {
    $("brandHome").addEventListener("click", () => {
      $("mainScrollArea").scrollTo({ top: 0, behavior: "smooth" });
    });

    $("mainScrollArea").addEventListener(
      "scroll",
      () => {
        if (state.pendingAutoRefresh && !isMainScrolledDown()) {
          handleAutoRefreshDue();
        }
        if (state.mainScrollRaf) return;
        state.mainScrollRaf = requestAnimationFrame(() => {
          state.mainScrollRaf = null;
          if (state.renderedCount < state.allFilteredItems.length && isNearBottom($("mainScrollArea"))) {
            requestLoadMoreCards();
          }
        });
      },
      { passive: true }
    );

    $("scrollLoadMoreBtn").addEventListener("click", () => {
      requestLoadMoreCards();
    });

    window.addEventListener("resize", () => {
      if (state.liveMode !== "off") {
        scheduleLiveLayoutSync();
        if (state.settings.live_layout_mode === "auto") {
          clearTimeout(state.liveAutoResizeTimer);
          state.liveAutoResizeTimer = setTimeout(() => {
            if (state.liveMode !== "off" && state.settings.live_layout_mode === "auto") {
              const desired = resolveDesiredLiveLayout();
              if (desired !== state.liveMode) {
                setLiveModeLayout(desired);
              }
            }
          }, 120);
        }
      }
      if (state.scrollResizeRaf) return;
      state.scrollResizeRaf = requestAnimationFrame(() => {
        state.scrollResizeRaf = null;
        renderLiveModeButtonIcons();
        ensureViewportFilled();
      });
    });

    document.querySelectorAll(".section-collapse-btn[data-collapse-section]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = String(btn.dataset.collapseSection || "").trim();
        if (!key) return;
        const nextSet = new Set(
          Array.isArray(state.settings.collapsed_filter_sections)
            ? state.settings.collapsed_filter_sections
            : []
        );
        if (nextSet.has(key)) {
          nextSet.delete(key);
        } else {
          nextSet.add(key);
        }
        const nextArr = Array.from(nextSet);
        state.settings.collapsed_filter_sections = nextArr;
        syncCollapsedFilterSectionsUi();
        saveSettingsPatch({ collapsed_filter_sections: nextArr });
      });
    });

    if (typeof ResizeObserver === "function") {
      const ro = new ResizeObserver(() => {
        if (state.liveMode !== "off") scheduleLiveLayoutSync();
      });
      for (let idx = 0; idx < MAX_LIVE_SLOTS; idx += 1) {
        const bodyEl = $(`liveSlotBody${idx}`);
        if (bodyEl) ro.observe(bodyEl);
      }
      state.liveResizeObserver = ro;
    }

    [1, 2, 3].forEach((n) => {
      $(`liveModeSlotBtn${n}`)?.addEventListener("click", () => {
        handleLiveModeSlotButtonClick(n);
      });
    });

    [0, 1, 2].forEach((idx) => {
      $(`liveSlotCatchup${idx}`)?.addEventListener("click", () => {
        apiCall(
          "catchup_live_slot",
          idx,
          state.settings.latency_correction_mode,
          state.settings.latency_smooth_speed
        )
          .then((res) => {
            if (!res?.ok) {
              showToast(res?.error || "실시간 따라잡기에 실패했습니다.");
            } else if (res.mode === "smooth") {
              showToast(`부드러운 지연 보정 시작 (${formatLatencySpeed(res.smoothSpeed)})`);
            }
          })
          .catch((err) => {
            showToast(`지연 보정 실패: ${err.message || err}`);
          });
      });
      $(`liveSlotFollow${idx}`)?.addEventListener("click", () => {
        handleLiveSlotFollowClick(idx);
      });
      $(`liveSlotNotify${idx}`)?.addEventListener("click", () => {
        handleLiveSlotNotifyClick(idx);
      });
      $(`liveSlotReload${idx}`)?.addEventListener("click", () => {
        reloadLiveSlot(idx);
      });
      $(`liveSlotOpen${idx}`)?.addEventListener("click", () => {
        const info = state.liveSlots[idx];
        if (!info?.channelId) return;
        apiCall("open_live", info.channelId, state.settings.link_open_mode).catch((err) => {
          showToast(`링크 열기 실패: ${err.message}`);
        });
      });
      $(`liveSlotClose${idx}`)?.addEventListener("click", () => {
        closeLiveSlot(idx);
      });
    });

    window.addEventListener("pointermove", (ev) => {
      const drag = state.liveDrag;
      if (!drag || ev.pointerId !== drag.pointerId) return;
      drag.lastX = ev.clientX;
      drag.lastY = ev.clientY;
      if (!drag.active) {
        const dx = ev.clientX - drag.startX;
        const dy = ev.clientY - drag.startY;
        const dist = Math.hypot(dx, dy);
        if (drag.pointerType === "touch") {
          if (dist < 10) return;
          if (drag.longPressTimer) {
            clearTimeout(drag.longPressTimer);
            drag.longPressTimer = null;
          }
          if (state.liveMode === "horizontal" && dx > 0 && Math.abs(dx) >= Math.abs(dy) * 1.15) {
            activateLiveDrag(drag, ev.clientX, ev.clientY);
          } else {
            state.liveDrag = null;
            return;
          }
        } else {
          if (dist < 8) return;
          activateLiveDrag(drag, ev.clientX, ev.clientY);
        }
      }
      if (drag.active) {
        if (drag.pointerType === "touch" && ev.cancelable) {
          ev.preventDefault();
        }
        positionLiveDragGhost(ev.clientX, ev.clientY, drag.pointerType === "touch");
        updateDragHoverSlot(drag, ev.clientX, ev.clientY);
      }
    });

    window.addEventListener(
      "touchmove",
      (ev) => {
        if (state.liveDrag?.active && ev.cancelable) {
          ev.preventDefault();
        }
      },
      { passive: false }
    );

    const finishLiveDrag = async (ev, cancelled) => {
      const drag = state.liveDrag;
      if (!drag || (ev && ev.pointerId !== undefined && ev.pointerId !== drag.pointerId)) return;
      if (drag.longPressTimer) {
        clearTimeout(drag.longPressTimer);
        drag.longPressTimer = null;
      }
      drag.cardEl?.classList.remove("touch-drag-active");
      state.liveDrag = null;
      if (!drag.active) return;

      state.suppressNextCardClick = true;
      setTimeout(() => {
        state.suppressNextCardClick = false;
      }, 160);

      try {
        drag.cardEl.releasePointerCapture(drag.pointerId);
      } catch {}

      const dropSlot = cancelled || !ev ? null : hitTestLiveSlot(ev.clientX, ev.clientY);
      clearDragVisuals();

      if (dropSlot !== null && dropSlot >= 0 && dropSlot < getLiveSlotCount()) {
        await loadStreamIntoLiveSlot(dropSlot, drag.item);
      } else {
        await apiCall("set_live_drag_active", false).catch(() => {});
      }
    };

    window.addEventListener("pointerup", (ev) => {
      finishLiveDrag(ev, false);
    });
    window.addEventListener("pointercancel", (ev) => {
      finishLiveDrag(ev, true);
    });
    window.addEventListener("blur", () => {
      finishLiveDrag(null, true);
    });

    $("refreshBtn").addEventListener("click", () => {
      syncAndForceRefresh();
    });

    $("searchInput").addEventListener("input", (ev) => {
      state.searchQuery = ev.target.value;
      $("clearSearchBtn").classList.toggle("hidden", !state.searchQuery);
      clearTimeout(state.searchDebounceTimer);
      state.searchDebounceTimer = setTimeout(() => {
        applyLocalSearchAndSort({ preserveScroll: false });
      }, 120);
    });

    $("clearSearchBtn").addEventListener("click", () => {
      clearTimeout(state.searchDebounceTimer);
      state.searchQuery = "";
      $("searchInput").value = "";
      $("clearSearchBtn").classList.add("hidden");
      applyLocalSearchAndSort({ preserveScroll: false });
    });

    $("resetAllFiltersBtn").addEventListener("click", promptResetAllFilters);

    $("talkCategoryBtn").addEventListener("click", () => {
      const isTalk =
        String(state.filters.category_id || "").toLowerCase() === "talk" &&
        (!state.filters.category_type || String(state.filters.category_type).toUpperCase() === "ETC");
      if (isTalk) {
        clearCategoryFilter();
      } else {
        selectCategory({ categoryType: "ETC", categoryId: "talk", categoryValue: "talk" });
      }
    });

    $("openCategoryModalBtn").addEventListener("click", openCategoryModal);
    $("clearCategoryBtn").addEventListener("click", clearCategoryFilter);
    document.querySelectorAll("#followFilterGroup .category-action-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!state.user || !state.user.loggedIn) return;
        const target = btn.dataset.followFilter === "not_following" ? "not_following" : "following";
        const nextVal = state.filters.follow_filter === target ? "all" : target;
        state.filters.follow_filter = nextVal;
        syncFollowFilterUi();
        if (nextVal !== "all" && state.followedChannelIds.size === 0) {
          await refreshFollowedChannelsFromServer(false);
        }
        runQuery({ skipAutoFetch: true });
      });
    });
    $("closeCategoryModalBtn").addEventListener("click", closeCategoryModal);
    $("categoryModal").addEventListener("click", (ev) => {
      if (ev.target === $("categoryModal")) closeCategoryModal();
    });
    $("categorySearchInput").addEventListener("input", () => {
      clearTimeout(state.categorySearchTimer);
      state.categorySearchTimer = setTimeout(() => {
        renderCategoryModalList();
      }, 110);
    });
    document.querySelectorAll("#categorySortGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.categorySort = btn.dataset.sort === "viewers" ? "viewers" : "live_count";
        document.querySelectorAll("#categorySortGroup .seg-btn").forEach((b) => {
          b.classList.toggle("active", b.dataset.sort === state.categorySort);
        });
        renderCategoryModalList();
      });
    });
    $("refreshCategoriesBtn").addEventListener("click", () => {
      loadCategories(true);
    });

    $("minViewersInput").addEventListener("focus", () => {
      if ($("minViewersInput").value.trim() === "0") {
        $("minViewersInput").select();
      }
    });
    $("minViewersInput").addEventListener("input", () => {
      const cleaned = $("minViewersInput").value.replace(/[^\d]/g, "");
      if ($("minViewersInput").value !== cleaned) {
        $("minViewersInput").value = cleaned;
      }
      clearTimeout(state.debounceTimer);
      state.debounceTimer = setTimeout(() => runQuery(), 450);
    });
    $("minViewersInput").addEventListener("blur", () => {
      if ($("minViewersInput").value.trim() === "") {
        $("minViewersInput").value = "0";
      }
      clearTimeout(state.debounceTimer);
      runQuery();
    });

    $("maxViewersInput").addEventListener("focus", () => {
      if ($("maxViewersInput").value.trim() === "무제한") {
        $("maxViewersInput").value = "";
      }
    });
    $("maxViewersInput").addEventListener("input", () => {
      const raw = $("maxViewersInput").value;
      if (raw !== "무제한") {
        const cleaned = raw.replace(/[^\d]/g, "");
        if (raw !== cleaned) {
          $("maxViewersInput").value = cleaned;
        }
      }
      clearTimeout(state.debounceTimer);
      state.debounceTimer = setTimeout(() => runQuery(), 450);
    });
    $("maxViewersInput").addEventListener("blur", () => {
      if ($("maxViewersInput").value.trim() === "") {
        $("maxViewersInput").value = "무제한";
      }
      clearTimeout(state.debounceTimer);
      runQuery();
    });

    document.querySelectorAll("#minViewerPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextMin = Number.parseInt(btn.dataset.value, 10) || 0;
        state.filters.min_viewers = nextMin;
        syncViewerInputsFromState();
        runQuery();
      });
    });

    document.querySelectorAll("#maxViewerPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const raw = btn.dataset.value;
        state.filters.max_viewers = raw === "" ? null : Number.parseInt(raw, 10);
        syncViewerInputsFromState();
        runQuery();
      });
    });

    $("clearMinViewerBtn").addEventListener("click", () => {
      state.filters.min_viewers = 0;
      syncViewerInputsFromState();
      highlightMatchingPreset();
      runQuery();
    });

    $("clearMaxViewerBtn").addEventListener("click", () => {
      state.filters.max_viewers = null;
      syncViewerInputsFromState();
      highlightMatchingPreset();
      runQuery();
    });

    $("clearViewerRangeBtn").addEventListener("click", () => {
      state.filters.min_viewers = 0;
      state.filters.max_viewers = null;
      syncViewerInputsFromState();
      highlightMatchingPreset();
      runQuery();
    });

    document.querySelectorAll("#minFirstBroadcastDaysPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const days = Number.parseInt(btn.dataset.days, 10) || 1;
        state.filters.first_broadcast_min_days = Math.max(1, days);
        syncFirstBroadcastInputs();
        runQuery({ skipAutoFetch: true });
      });
    });

    document.querySelectorAll("#maxFirstBroadcastDaysPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const days = Number.parseInt(btn.dataset.days, 10) || 1;
        state.filters.first_broadcast_max_days = Math.max(1, days);
        syncFirstBroadcastInputs();
        runQuery({ skipAutoFetch: true });
      });
    });

    $("clearFirstBroadcastMinBtn").addEventListener("click", () => {
      state.filters.first_broadcast_min_days = null;
      syncFirstBroadcastInputs();
      runQuery({ skipAutoFetch: true });
    });

    $("clearFirstBroadcastMaxBtn").addEventListener("click", () => {
      state.filters.first_broadcast_max_days = null;
      syncFirstBroadcastInputs();
      runQuery({ skipAutoFetch: true });
    });

    $("clearFirstBroadcastBtn").addEventListener("click", () => {
      state.filters.first_broadcast_min_days = null;
      state.filters.first_broadcast_max_days = null;
      syncFirstBroadcastInputs();
      runQuery({ skipAutoFetch: true });
    });

    $("minFirstBroadcastDaysInput")?.addEventListener("focus", () => {
      if ($("minFirstBroadcastDaysInput").value.trim() === "1일차") {
        $("minFirstBroadcastDaysInput").select();
      }
    });
    $("minFirstBroadcastDaysInput")?.addEventListener("input", () => {
      const parsed = parseFirstBroadcastDaysInput($("minFirstBroadcastDaysInput").value, false);
      state.filters.first_broadcast_min_days = parsed;
      syncFirstBroadcastInputs(true);
      clearTimeout(state.dateDebounceTimer);
      state.dateDebounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true }), 350);
    });
    $("minFirstBroadcastDaysInput")?.addEventListener("blur", () => {
      const rawTrim = $("minFirstBroadcastDaysInput").value.trim();
      if (state.filters.first_broadcast_min_days == null && rawTrim === "1일차") {
        return;
      }
      const parsed = parseFirstBroadcastDaysInput(rawTrim, false);
      state.filters.first_broadcast_min_days = parsed;
      syncFirstBroadcastInputs(false);
      clearTimeout(state.dateDebounceTimer);
      runQuery({ skipAutoFetch: true });
    });

    $("maxFirstBroadcastDaysInput")?.addEventListener("focus", () => {
      if ($("maxFirstBroadcastDaysInput").value.trim() === "무제한") {
        $("maxFirstBroadcastDaysInput").value = "";
      }
    });
    $("maxFirstBroadcastDaysInput")?.addEventListener("input", () => {
      const parsed = parseFirstBroadcastDaysInput($("maxFirstBroadcastDaysInput").value, true);
      state.filters.first_broadcast_max_days = parsed;
      syncFirstBroadcastInputs(true);
      clearTimeout(state.dateDebounceTimer);
      state.dateDebounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true }), 350);
    });
    $("maxFirstBroadcastDaysInput")?.addEventListener("blur", () => {
      const parsed = parseFirstBroadcastDaysInput($("maxFirstBroadcastDaysInput").value, true);
      state.filters.first_broadcast_max_days = parsed;
      syncFirstBroadcastInputs(false);
      clearTimeout(state.dateDebounceTimer);
      runQuery({ skipAutoFetch: true });
    });

    document.querySelectorAll("#minUptimePresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mins = Number.parseInt(btn.dataset.minutes, 10) || 0;
        state.filters.uptime_preset = "";
        state.filters.uptime_min_minutes = mins > 0 ? mins : null;
        syncUptimeInputs();
        runQuery();
      });
    });

    document.querySelectorAll("#maxUptimePresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mins = Number.parseInt(btn.dataset.minutes, 10) || 0;
        state.filters.uptime_max_minutes = mins > 0 ? mins : null;
        state.filters.uptime_preset = mins > 0 ? (UPTIME_MINUTES_TO_PRESET[mins] || "") : "";
        syncUptimeInputs();
        runQuery();
      });
    });

    $("clearMinUptimeBtn").addEventListener("click", () => {
      state.filters.uptime_min_minutes = null;
      syncUptimeInputs();
      runQuery();
    });

    $("clearMaxUptimeBtn").addEventListener("click", () => {
      state.filters.uptime_preset = "";
      state.filters.uptime_max_minutes = null;
      syncUptimeInputs();
      runQuery();
    });

    $("clearUptimeBtn").addEventListener("click", () => {
      state.filters.uptime_preset = "";
      state.filters.uptime_min_minutes = null;
      state.filters.uptime_max_minutes = null;
      syncUptimeInputs();
      runQuery();
    });

    $("minUptimeInput").addEventListener("focus", () => {
      if ($("minUptimeInput").value.trim() === "0분") {
        $("minUptimeInput").select();
      }
    });
    $("minUptimeInput").addEventListener("input", () => {
      const parsedMin = parseUptimeText($("minUptimeInput").value, false);
      state.filters.uptime_min_minutes = parsedMin > 0 ? parsedMin : null;
      syncUptimeInputs(true);
      clearTimeout(state.uptimeDebounceTimer);
      state.uptimeDebounceTimer = setTimeout(() => runQuery(), 350);
    });
    $("minUptimeInput").addEventListener("blur", () => {
      const parsedMin = parseUptimeText($("minUptimeInput").value, false);
      state.filters.uptime_min_minutes = parsedMin > 0 ? parsedMin : null;
      syncUptimeInputs(false);
      clearTimeout(state.uptimeDebounceTimer);
      runQuery();
    });

    $("maxUptimeInput").addEventListener("focus", () => {
      if ($("maxUptimeInput").value.trim() === "무제한") {
        $("maxUptimeInput").value = "";
      }
    });
    $("maxUptimeInput").addEventListener("input", () => {
      const parsedMax = parseUptimeText($("maxUptimeInput").value, true);
      state.filters.uptime_max_minutes = parsedMax;
      state.filters.uptime_preset = parsedMax != null ? (UPTIME_MINUTES_TO_PRESET[parsedMax] || "") : "";
      syncUptimeInputs(true);
      clearTimeout(state.uptimeDebounceTimer);
      state.uptimeDebounceTimer = setTimeout(() => runQuery(), 350);
    });
    $("maxUptimeInput").addEventListener("blur", () => {
      const parsedMax = parseUptimeText($("maxUptimeInput").value, true);
      state.filters.uptime_max_minutes = parsedMax;
      state.filters.uptime_preset = parsedMax != null ? (UPTIME_MINUTES_TO_PRESET[parsedMax] || "") : "";
      syncUptimeInputs(false);
      clearTimeout(state.uptimeDebounceTimer);
      runQuery();
    });

    // Follower count filter
    document.querySelectorAll("#minFollowerPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = Number.parseInt(btn.dataset.value, 10) || 0;
        state.filters.min_followers = val > 0 ? val : null;
        syncFollowerInputs();
        runQuery({ skipAutoFetch: true });
      });
    });
    document.querySelectorAll("#maxFollowerPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = Number.parseInt(btn.dataset.value, 10) || 0;
        state.filters.max_followers = val > 0 ? val : null;
        syncFollowerInputs();
        runQuery({ skipAutoFetch: true });
      });
    });
    $("clearMinFollowersBtn")?.addEventListener("click", () => {
      state.filters.min_followers = null;
      syncFollowerInputs();
      runQuery({ skipAutoFetch: true });
    });
    $("clearMaxFollowersBtn")?.addEventListener("click", () => {
      state.filters.max_followers = null;
      syncFollowerInputs();
      runQuery({ skipAutoFetch: true });
    });
    $("clearFollowersRangeBtn")?.addEventListener("click", () => {
      state.filters.min_followers = null;
      state.filters.max_followers = null;
      syncFollowerInputs();
      runQuery({ skipAutoFetch: true });
    });
    $("minFollowersInput")?.addEventListener("focus", () => {
      if ($("minFollowersInput").value.trim() === "0") {
        $("minFollowersInput").select();
      }
    });
    $("minFollowersInput")?.addEventListener("input", () => {
      const parsed = parseMinFollowerInput($("minFollowersInput").value);
      state.filters.min_followers = parsed > 0 ? parsed : null;
      syncFollowerInputs(true);
      clearTimeout(state.followerDebounceTimer);
      state.followerDebounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true }), 350);
    });
    $("minFollowersInput")?.addEventListener("blur", () => {
      const parsed = parseMinFollowerInput($("minFollowersInput").value);
      state.filters.min_followers = parsed > 0 ? parsed : null;
      syncFollowerInputs(false);
      clearTimeout(state.followerDebounceTimer);
      runQuery({ skipAutoFetch: true });
    });
    $("maxFollowersInput")?.addEventListener("focus", () => {
      if ($("maxFollowersInput").value.trim() === "무제한") {
        $("maxFollowersInput").value = "";
      }
    });
    $("maxFollowersInput")?.addEventListener("input", () => {
      const parsed = parseMaxFollowerInput($("maxFollowersInput").value);
      state.filters.max_followers = parsed;
      syncFollowerInputs(true);
      clearTimeout(state.followerDebounceTimer);
      state.followerDebounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true }), 350);
    });
    $("maxFollowersInput")?.addEventListener("blur", () => {
      const parsed = parseMaxFollowerInput($("maxFollowersInput").value);
      state.filters.max_followers = parsed;
      syncFollowerInputs(false);
      clearTimeout(state.followerDebounceTimer);
      runQuery({ skipAutoFetch: true });
    });

    // Total broadcast hours filter
    document.querySelectorAll("#minTotalHoursPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const hrs = Number.parseInt(btn.dataset.hours, 10) || 0;
        state.filters.min_total_live_hours = hrs > 0 ? hrs : null;
        syncTotalHoursInputs();
        runQuery({ skipAutoFetch: true });
      });
    });
    document.querySelectorAll("#maxTotalHoursPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const hrs = Number.parseInt(btn.dataset.hours, 10) || 0;
        state.filters.max_total_live_hours = hrs > 0 ? hrs : null;
        syncTotalHoursInputs();
        runQuery({ skipAutoFetch: true });
      });
    });
    $("clearMinTotalHoursBtn")?.addEventListener("click", () => {
      state.filters.min_total_live_hours = null;
      syncTotalHoursInputs();
      runQuery({ skipAutoFetch: true });
    });
    $("clearMaxTotalHoursBtn")?.addEventListener("click", () => {
      state.filters.max_total_live_hours = null;
      syncTotalHoursInputs();
      runQuery({ skipAutoFetch: true });
    });
    $("clearTotalHoursBtn")?.addEventListener("click", () => {
      state.filters.min_total_live_hours = null;
      state.filters.max_total_live_hours = null;
      syncTotalHoursInputs();
      runQuery({ skipAutoFetch: true });
    });
    $("minTotalHoursInput")?.addEventListener("focus", () => {
      if ($("minTotalHoursInput").value.trim() === "0시간") {
        $("minTotalHoursInput").select();
      }
    });
    $("minTotalHoursInput")?.addEventListener("input", () => {
      const parsed = parseTotalHoursInput($("minTotalHoursInput").value, false);
      state.filters.min_total_live_hours = parsed > 0 ? parsed : null;
      syncTotalHoursInputs(true);
      clearTimeout(state.totalHoursDebounceTimer);
      state.totalHoursDebounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true }), 350);
    });
    $("minTotalHoursInput")?.addEventListener("blur", () => {
      const parsed = parseTotalHoursInput($("minTotalHoursInput").value, false);
      state.filters.min_total_live_hours = parsed > 0 ? parsed : null;
      syncTotalHoursInputs(false);
      clearTimeout(state.totalHoursDebounceTimer);
      runQuery({ skipAutoFetch: true });
    });
    $("maxTotalHoursInput")?.addEventListener("focus", () => {
      if ($("maxTotalHoursInput").value.trim() === "무제한") {
        $("maxTotalHoursInput").value = "";
      }
    });
    $("maxTotalHoursInput")?.addEventListener("input", () => {
      const parsed = parseTotalHoursInput($("maxTotalHoursInput").value, true);
      state.filters.max_total_live_hours = parsed;
      syncTotalHoursInputs(true);
      clearTimeout(state.totalHoursDebounceTimer);
      state.totalHoursDebounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true }), 350);
    });
    $("maxTotalHoursInput")?.addEventListener("blur", () => {
      const parsed = parseTotalHoursInput($("maxTotalHoursInput").value, true);
      state.filters.max_total_live_hours = parsed;
      syncTotalHoursInputs(false);
      clearTimeout(state.totalHoursDebounceTimer);
      runQuery({ skipAutoFetch: true });
    });

    bindTagsetHoverPopovers();

    $("addIncludeTagBtn").addEventListener("click", () => {
      addTagToFilter($("includeTagInput").value, false);
      $("includeTagInput").value = "";
    });
    $("includeTagInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === ",") {
        ev.preventDefault();
        addTagToFilter($("includeTagInput").value, false);
        $("includeTagInput").value = "";
      }
    });

    $("addExcludeTagBtn").addEventListener("click", () => {
      addTagToFilter($("excludeTagInput").value, true);
      $("excludeTagInput").value = "";
    });
    $("excludeTagInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === ",") {
        ev.preventDefault();
        addTagToFilter($("excludeTagInput").value, true);
        $("excludeTagInput").value = "";
      }
    });

    $("toggleIncludeTagsBtn").addEventListener("click", () => {
      state.includeTagsExpanded = !state.includeTagsExpanded;
      syncTagVisibility();
    });

    $("toggleExcludeTagsBtn").addEventListener("click", () => {
      state.excludeTagsExpanded = !state.excludeTagsExpanded;
      syncTagVisibility();
    });

    $("clearIncludeTagsBtn").addEventListener("click", () => {
      state.filters.include_tag_sets = [];
      syncTagSetInputs();
      runQuery({ skipAutoFetch: true });
    });

    $("clearExcludeTagsBtn").addEventListener("click", () => {
      state.filters.exclude_tag_sets = [];
      syncTagSetInputs();
      runQuery({ skipAutoFetch: true });
    });

    $("clearIncludeCustomTagsBtn").addEventListener("click", () => {
      const count = (state.filters.include_tags || []).length;
      if (count === 0) return;
      openConfirmModal({
        title: "포함 커스텀 태그 일괄 삭제",
        message: `등록된 포함 커스텀 태그 ${count}개를 모두 삭제하시겠습니까?`,
        confirmLabel: "삭제",
        onConfirm: () => {
          closeConfirmModal();
          state.filters.include_tags = [];
          state.filters.include_tag_sets = (state.filters.include_tag_sets || []).filter((k) => k !== "custom");
          syncTagSetInputs();
          renderTagChips();
          runQuery({ skipAutoFetch: true });
          showToast("포함 커스텀 태그가 모두 삭제되었습니다.");
        },
      });
    });

    $("clearExcludeCustomTagsBtn").addEventListener("click", () => {
      const count = (state.filters.exclude_tags || []).length;
      if (count === 0) return;
      openConfirmModal({
        title: "제외 커스텀 태그 일괄 삭제",
        message: `등록된 제외 커스텀 태그 ${count}개를 모두 삭제하시겠습니까?`,
        confirmLabel: "삭제",
        onConfirm: () => {
          closeConfirmModal();
          state.filters.exclude_tags = [];
          state.filters.exclude_tag_sets = (state.filters.exclude_tag_sets || []).filter((k) => k !== "custom");
          syncTagSetInputs();
          renderTagChips();
          runQuery({ skipAutoFetch: true });
          showToast("제외 커스텀 태그가 모두 삭제되었습니다.");
        },
      });
    });

    document.querySelectorAll("#includeTagSets input[type='checkbox']").forEach((cb) => {
      cb.addEventListener("change", () => {
        const key = cb.dataset.tagset;
        const current = new Set(state.filters.include_tag_sets || []);
        if (cb.checked) {
          current.add(key);
        } else {
          current.delete(key);
        }
        state.filters.include_tag_sets = Array.from(current);
        syncTagSetInputs();
        runQuery({ skipAutoFetch: true });
      });
    });

    document.querySelectorAll("#excludeTagSets input[type='checkbox']").forEach((cb) => {
      cb.addEventListener("change", () => {
        const key = cb.dataset.tagset;
        const current = new Set(state.filters.exclude_tag_sets || []);
        if (cb.checked) {
          current.add(key);
        } else {
          current.delete(key);
        }
        state.filters.exclude_tag_sets = Array.from(current);
        syncTagSetInputs();
        runQuery({ skipAutoFetch: true });
      });
    });

    document.querySelectorAll("#autoRefreshToggleGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filters.auto_refresh_enabled = btn.dataset.value === "on";
        syncAutoRefreshUi();
        rescheduleAutoRefresh();
        runQuery({ skipAutoFetch: true, preserveScroll: true });
      });
    });

    document.querySelectorAll("#autoRefreshUnitGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextUnit = btn.dataset.unit === "sec" ? "sec" : "min";
        if (nextUnit === state.autoRefreshUnit) return;
        state.autoRefreshUnit = nextUnit;
        const rawVal = Number.parseInt($("autoRefreshValueInput").value, 10);
        if (!Number.isNaN(rawVal) && rawVal >= 1) {
          const secs = nextUnit === "sec" ? rawVal : rawVal * 60;
          state.filters.auto_refresh_seconds = Math.max(15, Math.min(86400, secs));
        }
        syncAutoRefreshUi();
        rescheduleAutoRefresh();
        runQuery({ skipAutoFetch: true, preserveScroll: true });
      });
    });

    $("autoRefreshValueInput").addEventListener("input", () => {
      const parsed = Number.parseInt($("autoRefreshValueInput").value, 10);
      if (Number.isNaN(parsed) || parsed < 1) return;
      const secs = state.autoRefreshUnit === "sec" ? parsed : parsed * 60;
      if (secs < 15) return;
      state.filters.auto_refresh_seconds = Math.min(86400, secs);
      document.querySelectorAll("#autoRefreshPresets .preset-btn").forEach((btn) => {
        btn.classList.toggle("active", Number.parseInt(btn.dataset.seconds, 10) === state.filters.auto_refresh_seconds);
      });
      rescheduleAutoRefresh();
      clearTimeout(state.debounceTimer);
      state.debounceTimer = setTimeout(() => runQuery({ skipAutoFetch: true, preserveScroll: true }), 250);
    });

    $("autoRefreshValueInput").addEventListener("change", () => {
      const parsed = Number.parseInt($("autoRefreshValueInput").value, 10);
      if (Number.isNaN(parsed) || parsed < 1) {
        state.filters.auto_refresh_seconds = state.autoRefreshUnit === "sec" ? 15 : 60;
      } else {
        const secs = state.autoRefreshUnit === "sec" ? parsed : parsed * 60;
        state.filters.auto_refresh_seconds = Math.max(15, Math.min(86400, secs));
      }
      syncAutoRefreshUi();
      rescheduleAutoRefresh();
      runQuery({ skipAutoFetch: true, preserveScroll: true });
    });

    document.querySelectorAll("#autoRefreshPresets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const secs = Number.parseInt(btn.dataset.seconds, 10) || 60;
        state.filters.auto_refresh_seconds = secs;
        state.autoRefreshUnit = preferredUnitForSeconds(secs);
        syncAutoRefreshUi();
        rescheduleAutoRefresh();
        runQuery({ skipAutoFetch: true, preserveScroll: true });
      });
    });

    $("autoRefreshSkipRandomCheckbox").addEventListener("change", (ev) => {
      state.filters.auto_refresh_skip_random = ev.target.checked;
      syncAutoRefreshUi();
      rescheduleAutoRefresh();
      runQuery({ skipAutoFetch: true, preserveScroll: true });
    });

    $("autoRefreshPauseOnScrollCheckbox").addEventListener("change", (ev) => {
      state.filters.auto_refresh_pause_on_scroll = ev.target.checked;
      syncAutoRefreshUi();
      if (!state.filters.auto_refresh_pause_on_scroll && state.pendingAutoRefresh) {
        handleAutoRefreshDue();
      }
      runQuery({ skipAutoFetch: true, preserveScroll: true });
    });

    document.querySelectorAll("#sortTabs .sort-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const selected = btn.dataset.sort;
        const reroll = selected === "random";
        state.filters.sort_by = selected;
        syncSidebarInputsFromState();
        rescheduleAutoRefresh();
        applyLocalSearchAndSort({ preserveScroll: false, reroll });
        apiCall("save_sort_by", selected).catch(() => {});
      });
    });

    $("reshuffleBtn").addEventListener("click", () => {
      applyLocalSearchAndSort({ preserveScroll: false, reroll: true });
    });

    $("emptyResetBtn").addEventListener("click", promptResetAllFilters);

    $("blockedModalBtn").addEventListener("click", openBlockedModal);
    $("blockFilterToggle")?.addEventListener("change", (ev) => {
      const enabled = Boolean(ev.target.checked);
      state.settings.block_filter_enabled = enabled;
      $("blockedControlGroup")?.classList.toggle("is-off", !enabled);
      saveSettingsPatch({ block_filter_enabled: enabled });
      runQuery({ skipAutoFetch: true, preserveScroll: true });
    });
    $("closeBlockedModalBtn").addEventListener("click", closeBlockedModal);
    $("blockedSearchInput").addEventListener("input", () => {
      clearTimeout(state.blockedSearchTimer);
      state.blockedSearchTimer = setTimeout(() => {
        renderBlockedModalList();
      }, 110);
    });

    $("notifBellBtn")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (state.notifDropdownOpen) {
        closeNotifDropdown();
      } else {
        openNotifDropdown();
      }
    });
    $("notifCloseBtn")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      closeNotifDropdown();
    });
    document.addEventListener("click", (ev) => {
      if (state.notifDropdownOpen && !$("notifBellWrap")?.contains(ev.target)) {
        closeNotifDropdown();
      }
    });
    $("clearAllBlockedBtn").addEventListener("click", () => {
      const count = Object.keys(state.blockedChannels || {}).length;
      if (count === 0) return;
      openConfirmModal({
        title: "차단 목록 전체 해제",
        message: `차단된 채널 ${count}개를 모두 해제하시겠습니까?`,
        confirmLabel: "전체 해제",
        onConfirm: async () => {
          closeConfirmModal();
          const res = await apiCall("clear_blocked_channels");
          state.blockedChannels = res.blockedChannels || {};
          updateBlockedBadge();
          renderBlockedModalList();
          await runQuery({ skipAutoFetch: true, preserveScroll: true });
          showToast("차단 채널 목록이 모두 해제되었습니다.");
        },
      });
    });

    $("noticeLoginBtn").addEventListener("click", openLoginModal);
    $("closeLoginModalBtn").addEventListener("click", closeLoginModal);
    $("startNaverLoginBtn").addEventListener("click", startNaverLoginFlow);

    $("submitManualCookieBtn").addEventListener("click", async () => {
      const nidAut = $("manualNidAut").value.trim();
      const nidSes = $("manualNidSes").value.trim();
      setLoginStatus("쿠키를 확인하는 중입니다...");
      const res = await apiCall("submit_manual_cookies", nidAut, nidSes);
      if (res.ok) {
        state.user = res.user;
        if (Array.isArray(res.followedChannelIds)) {
          setFollowedChannelIds(res.followedChannelIds, res.followedNotifications || null);
        } else {
          refreshFollowedChannelsFromServer().catch(() => {});
        }
        renderAuthArea();
        refreshNotificationsFromServer().catch(() => {});
        syncFollowFilterUi();
        syncCardFollowButtons();
        refreshAllLiveSlotFollows();
        closeLoginModal();
        showToast(res.message || "로그인되었습니다.");
        await triggerRefresh(state.filters.talk_only, state.filters.min_viewers, state.filters.max_viewers, state.filters.uptime_max_minutes, state.filters.category_type, state.filters.category_id, state.filters.category_value, true);
      } else {
        setLoginStatus(res.message || "쿠키 로그인 실패", "err");
      }
    });

    // Close modals on backdrop click / buttons / Escape
    $("blockedModal").addEventListener("click", (ev) => {
      if (ev.target === $("blockedModal")) closeBlockedModal();
    });
    $("loginModal").addEventListener("click", (ev) => {
      if (ev.target === $("loginModal")) closeLoginModal();
    });
    $("toggleSidebarBtn").addEventListener("click", () => {
      const nextCollapsed = !state.settings.sidebar_collapsed;
      state.settings.sidebar_collapsed = nextCollapsed;
      syncSidebarCollapseUi();
      saveSettingsPatch({ sidebar_collapsed: nextCollapsed });
    });
    $("settingsModalBtn").addEventListener("click", openSettingsModal);
    $("closeSettingsModalBtn").addEventListener("click", closeSettingsModal);
    $("settingsModal").addEventListener("click", (ev) => {
      if (ev.target === $("settingsModal")) closeSettingsModal();
    });
    document.querySelectorAll("#themeModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTheme = btn.dataset.value === "light" ? "light" : "dark";
        state.settings.theme = nextTheme;
        syncSettingsUi();
        saveSettingsPatch({ theme: nextTheme });
      });
    });
    document.querySelectorAll("#accentColorGroup .accent-color-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextAccent = btn.dataset.accent || "green";
        state.settings.accent_color = nextAccent;
        syncSettingsUi();
        saveSettingsPatch({ accent_color: nextAccent });
      });
    });
    document.querySelectorAll("#linkOpenModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextMode = btn.dataset.value === "new_window" ? "new_window" : "existing";
        state.settings.link_open_mode = nextMode;
        syncSettingsUi();
        saveSettingsPatch({ link_open_mode: nextMode });
      });
    });
    document.querySelectorAll("#liveLayoutModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.value;
        const nextLayoutPref = val === "horizontal" || val === "vertical" ? val : "auto";
        state.settings.live_layout_mode = nextLayoutPref;
        syncSettingsUi();
        saveSettingsPatch({ live_layout_mode: nextLayoutPref });
        if (state.liveMode !== "off") {
          setLiveModeLayout(resolveDesiredLiveLayout());
        }
      });
    });
    document.querySelectorAll("#latencyCorrectionModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextMode = btn.dataset.value === "smooth" ? "smooth" : "instant";
        state.settings.latency_correction_mode = nextMode;
        syncSettingsUi();
        saveSettingsPatch({ latency_correction_mode: nextMode });
      });
    });
    $("latencySmoothSpeedInput")?.addEventListener("input", (ev) => {
      const val = Number(ev.target.value);
      const safe = Number.isFinite(val) ? Math.max(1.05, Math.min(1.5, Math.round(val * 20) / 20)) : 1.1;
      state.settings.latency_smooth_speed = safe;
      const valEl = $("latencySmoothSpeedValue");
      if (valEl) valEl.textContent = formatLatencySpeed(safe);
    });
    $("latencySmoothSpeedInput")?.addEventListener("change", (ev) => {
      const val = Number(ev.target.value);
      const safe = Number.isFinite(val) ? Math.max(1.05, Math.min(1.5, Math.round(val * 20) / 20)) : 1.1;
      state.settings.latency_smooth_speed = safe;
      syncSettingsUi();
      saveSettingsPatch({ latency_smooth_speed: safe });
    });
    $("autoLatencyToggle")?.addEventListener("change", (ev) => {
      const checked = Boolean(ev.target.checked);
      state.settings.auto_latency_enabled = checked;
      syncSettingsUi();
      saveSettingsPatch({ auto_latency_enabled: checked });
    });
    $("autoDisableNotifyToggle")?.addEventListener("change", (ev) => {
      const checked = Boolean(ev.target.checked);
      state.settings.auto_disable_follow_notification = checked;
      syncSettingsUi();
      saveSettingsPatch({ auto_disable_follow_notification: checked });
    });
    $("liveAudioStereoSplitToggle")?.addEventListener("change", (ev) => {
      const checked = Boolean(ev.target.checked);
      state.settings.live_audio_stereo_split = checked;
      syncSettingsUi();
      saveSettingsPatch({ live_audio_stereo_split: checked });
    });
    $("hideChatRankingToggle")?.addEventListener("change", (ev) => {
      const checked = Boolean(ev.target.checked);
      state.settings.hide_chat_ranking = checked;
      syncSettingsUi();
      saveSettingsPatch({ hide_chat_ranking: checked });
    });
    document.querySelectorAll("#live1080pModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.value;
        const nextMode = ["auto", "ua_spoof", "m3u8_rewrite", "off"].includes(val) ? val : "auto";
        state.settings.live_1080p_mode = nextMode;
        syncSettingsUi();
        saveSettingsPatch({ live_1080p_mode: nextMode });
      });
    });
    $("latencyMinBufferInput")?.addEventListener("input", (ev) => {
      const val = Number(ev.target.value);
      const safe = Number.isFinite(val) ? Math.max(1.0, Math.min(4.0, Math.round(val * 2) / 2)) : 2.0;
      state.settings.latency_min_buffer_sec = safe;
      const valEl = $("latencyMinBufferValue");
      if (valEl) valEl.textContent = formatMinBufferSec(safe);
    });
    $("latencyMinBufferInput")?.addEventListener("change", (ev) => {
      const val = Number(ev.target.value);
      const safe = Number.isFinite(val) ? Math.max(1.0, Math.min(4.0, Math.round(val * 2) / 2)) : 2.0;
      state.settings.latency_min_buffer_sec = safe;
      syncSettingsUi();
      saveSettingsPatch({ latency_min_buffer_sec: safe });
    });
    $("autoCheckUpdateCheckbox").addEventListener("change", (ev) => {
      const checked = Boolean(ev.target.checked);
      state.settings.auto_check_update = checked;
      saveSettingsPatch({ auto_check_update: checked });
    });
    $("checkUpdateBtn").addEventListener("click", () => {
      runUpdateCheck({ silent: false });
    });

    $("closeConfirmModalBtn").addEventListener("click", closeConfirmModal);
    $("confirmCancelBtn").addEventListener("click", closeConfirmModal);
    $("confirmModal").addEventListener("click", (ev) => {
      if (ev.target === $("confirmModal")) closeConfirmModal();
    });
    $("confirmOkBtn").addEventListener("click", () => {
      const cb = state.confirmCallback;
      if (cb) {
        cb();
      } else {
        closeConfirmModal();
      }
    });

    $("closeAlertModalBtn").addEventListener("click", closeAlertModal);
    $("alertModalConfirmBtn").addEventListener("click", closeAlertModal);
    $("alertModal").addEventListener("click", (ev) => {
      if (ev.target === $("alertModal")) closeAlertModal();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "F5") {
        ev.preventDefault();
        if (!ev.repeat) {
          if (state.smokeMode) {
            window.__smokeTestF5Triggered = true;
          } else {
            syncAndForceRefresh();
          }
        }
        return;
      }
      if (ev.key === "Escape" && state.notifDropdownOpen) {
        ev.preventDefault();
        closeNotifDropdown();
        return;
      }
      if (ev.key === "Escape" && !$("confirmModal").classList.contains("hidden")) {
        ev.preventDefault();
        closeConfirmModal();
        return;
      }
      if (ev.key === "Escape" && !$("categoryModal").classList.contains("hidden")) {
        ev.preventDefault();
        closeCategoryModal();
        return;
      }
      if (ev.key === "Escape" && !$("settingsModal").classList.contains("hidden")) {
        ev.preventDefault();
        closeSettingsModal();
        return;
      }
      if (!$("alertModal").classList.contains("hidden") && (ev.key === "Escape" || ev.key === "Enter")) {
        ev.preventDefault();
        closeAlertModal();
      }
    });
  }

  async function initApp() {
    bindEvents();
    setupInfiniteScroll();

    const initial = await apiCall("get_initial_state");
    state.smokeMode = Boolean(initial.smokeMode);
    state.appVersion = initial.appVersion || "v1.12";
    state.tagSetsMeta = initial.tagSets || {};
    state.filters = { ...state.filters, ...(initial.filters || {}) };
    state.settings = { ...state.settings, ...(initial.settings || {}) };
    state.liveNotifications =
      initial.liveNotifications && typeof initial.liveNotifications === "object"
        ? initial.liveNotifications
        : { items: [], unread: false };
    state.autoRefreshUnit = preferredUnitForSeconds(
      Number.parseInt(state.filters.auto_refresh_seconds, 10) || 60
    );
    state.blockedChannels = initial.blockedChannels || {};
    state.user = initial.user || { loggedIn: false };
    setFollowedChannelIds(initial.followedChannelIds || [], initial.followedNotifications || null);

    syncSidebarCollapseUi();
    syncSettingsUi();
    syncSidebarInputsFromState();
    updateBlockedBadge();
    renderAuthArea();
    renderNotificationsBellAndList();
    renderLiveModeButtonIcons();
    rescheduleAutoRefresh();

    if (initial.liveSession && initial.liveSession.enabled) {
      const savedSlots = Array.isArray(initial.liveSession.slots) ? initial.liveSession.slots : [];
      await setLiveModeLayout(resolveDesiredLiveLayout(), { preserveSavedSlots: true });
      const activeCount = Math.min(getLiveSlotCount(), savedSlots.length);
      for (let idx = 0; idx < activeCount; idx += 1) {
        const entry = savedSlots[idx];
        if (entry && entry.channelId) {
          await loadStreamIntoLiveSlot(idx, {
            channelId: entry.channelId,
            channelName: entry.channelName || entry.channelId,
            liveTitle: entry.liveTitle || "",
            liveUrl: `https://chzzk.naver.com/live/${entry.channelId}`,
          });
        }
      }
      scheduleLiveLayoutSync();
      setTimeout(() => {
        scheduleLiveLayoutSync();
      }, 350);
    }

    if (!state.smokeMode && !state.dateWatcherTimer) {
      state.dateWatcherTimer = setInterval(() => {
        if (document.hidden) return;
        if (state.renderedCardsByChannel) {
          for (const card of state.renderedCardsByChannel.values()) {
            const item = card.__streamItem;
            if (!item) continue;
            const upEl = card.querySelector(".badge-uptime");
            const uptime = formatUptime(item.openDate);
            if (upEl && uptime && upEl.textContent !== uptime) {
              upEl.textContent = uptime;
            }
          }
        }
        if (state.notifDropdownOpen && state.user?.loggedIn) {
          renderNotificationsBellAndList();
        }
      }, 30000);
    }

    window.__chzzkExplorerReady = true;
    await runQuery({ skipAutoFetch: Boolean(initial.smokeMode) });
    if (!state.smokeMode && state.settings.auto_check_update) {
      setTimeout(() => {
        runUpdateCheck({ silent: true }).catch(() => {});
      }, 2500);
    }
  }

  // Hook for automated --smoke-test-out verification
  window.__smokeTestApplyTalkAndRender = () => {
    window.__smokeTestResult = null;
    state.filters.category_type = "ETC";
    state.filters.category_id = "talk";
    state.filters.category_value = "talk";
    state.filters.talk_only = true;
    syncSidebarInputsFromState();
    runQuery({ skipAutoFetch: true })
      .then((res) => {
        window.__smokeTestResult = {
          done: true,
          totalFiltered: res ? res.totalFiltered : 0,
          totalCached: res ? res.totalCached : 0,
          renderedCards: document.querySelectorAll(".stream-card").length,
        };
      })
      .catch((err) => {
        window.__smokeTestResult = {
          done: true,
          error: String(err),
          renderedCards: 0,
        };
      });
    return true;
  };

  window.__smokeTestInfiniteScroll = () => {
    window.__smokeTestScrollResult = null;
    const waitForLoadMoreDone = async () => {
      for (let i = 0; i < 40; i++) {
        await new Promise((r) => setTimeout(r, 30));
        if (!state.isLoadingMore) break;
      }
      await new Promise((r) => setTimeout(r, 20));
    };
    (async () => {
      if (state.lastQueryPromise) {
        await state.lastQueryPromise.catch(() => {});
      }
      const mainArea = $("mainScrollArea");
      state.filters.category_type = "";
      state.filters.category_id = "";
      state.filters.category_value = "";
      state.filters.talk_only = false;
      state.filters.sort_by = "popular";
      syncSidebarInputsFromState();
      await runQuery({ skipAutoFetch: true });

      const totalItems = state.allFilteredItems.length;
      const initialCards = document.querySelectorAll(".stream-card").length;
      const initialScrollTop = mainArea.scrollTop;
      const sentinelTextInitial = ($("scrollSentinelText")?.textContent || "").trim();
      const loadMoreBtnVisibleInitial = !$("scrollLoadMoreBtn").classList.contains("hidden");

      mainArea.scrollTop = mainArea.scrollHeight;
      mainArea.dispatchEvent(new Event("scroll"));
      await waitForLoadMoreDone();
      const cardsAfterScroll1 = document.querySelectorAll(".stream-card").length;

      mainArea.scrollTop = mainArea.scrollHeight;
      mainArea.dispatchEvent(new Event("scroll"));
      await waitForLoadMoreDone();
      const cardsAfterScroll2 = document.querySelectorAll(".stream-card").length;

      mainArea.scrollTop = 350;
      document.querySelector("#autoRefreshToggleGroup .seg-btn[data-value='on']").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});
      const scrollTopAfterAutoRefreshOn = mainArea.scrollTop;
      document.querySelector("#autoRefreshToggleGroup .seg-btn[data-value='off']").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});

      document.querySelector("#sortTabs .sort-tab[data-sort='latest']").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});
      const scrollTopAfterSort = mainArea.scrollTop;
      const cardsAfterSort = document.querySelectorAll(".stream-card").length;

      document.querySelector("#sortTabs .sort-tab[data-sort='popular']").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});

      window.__smokeTestScrollResult = {
        done: true,
        totalItems,
        initialCards,
        initialScrollTop,
        sentinelTextInitial,
        loadMoreBtnVisibleInitial,
        cardsAfterScroll1,
        cardsAfterScroll2,
        scrollTopAfterAutoRefreshOn,
        scrollTopAfterSort,
        cardsAfterSort,
      };
    })().catch((err) => {
      window.__smokeTestScrollResult = {
        done: true,
        error: String(err),
      };
    });
    return true;
  };

  window.__smokeTestCategoryModal = () => {
    window.__smokeTestCategoryResult = null;
    (async () => {
      const titleBefore = ($("currentCategoryTitle")?.textContent || "").replace(/\s+/g, " ").trim();
      const valueBefore = ($("currentCategoryValue")?.textContent || "").trim();
      const clearHiddenBefore = $("clearCategoryBtn").classList.contains("hidden");
      const talkBtnLabel = ($("talkCategoryBtn")?.textContent || "").trim();
      const findBtnLabel = ($("openCategoryModalBtn")?.textContent || "").trim();

      $("talkCategoryBtn").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});
      const afterTalkClick = {
        categoryId: state.filters.category_id,
        categoryValue: ($("currentCategoryValue")?.textContent || "").trim(),
        clearHidden: $("clearCategoryBtn").classList.contains("hidden"),
        talkBtnActive: $("talkCategoryBtn").classList.contains("active"),
      };

      $("clearCategoryBtn").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});
      const afterClearBeforeModal = {
        categoryId: state.filters.category_id,
        categoryValue: ($("currentCategoryValue")?.textContent || "").trim(),
        clearHidden: $("clearCategoryBtn").classList.contains("hidden"),
      };

      $("openCategoryModalBtn").click();
      const modalOpened = !$("categoryModal").classList.contains("hidden");
      for (let i = 0; i < 80; i++) {
        await new Promise((r) => setTimeout(r, 150));
        if (!state.categoriesLoading && (state.categories || []).length > 0) break;
      }

      const categoryCount = (state.categories || []).length;
      const domItemsCount = document.querySelectorAll("#categoryListContainer .category-item").length;
      const isSortedByLiveCountDesc = (state.categories || []).every((item, idx, arr) => {
        if (idx === 0) return true;
        return (arr[idx - 1].openLiveCount || 0) >= (item.openLiveCount || 0);
      });

      const viewersSortBtn = document.querySelector("#categorySortGroup .seg-btn[data-sort='viewers']");
      const liveSortBtn = document.querySelector("#categorySortGroup .seg-btn[data-sort='live_count']");
      viewersSortBtn.click();
      const sortAfterViewerClick = state.categorySort;
      const domCounts = Array.from(document.querySelectorAll("#categoryListContainer .category-item")).slice(0, 5);
      liveSortBtn.click();
      const sortAfterLiveClick = state.categorySort;

      const targetCat =
        (state.categories || []).find(
          (c) => String(c.categoryId || "").toLowerCase() !== "talk" && Number(c.openLiveCount || 0) > 0
        ) || (state.categories || [])[0];
      const searchInput = $("categorySearchInput");
      searchInput.value = targetCat ? String(targetCat.categoryValue || targetCat.categoryId || "").slice(0, 4) : "";
      searchInput.dispatchEvent(new Event("input"));
      await new Promise((r) => setTimeout(r, 150));
      const filteredDomCount = document.querySelectorAll("#categoryListContainer .category-item").length;

      const itemBtn = targetCat
        ? Array.from(document.querySelectorAll("#categoryListContainer .category-item")).find(
            (el) => el.dataset.categoryId === String(targetCat.categoryId)
          ) || document.querySelector("#categoryListContainer .category-item")
        : null;
      const pickedCategoryId = itemBtn ? itemBtn.dataset.categoryId : "";
      const pickedCategoryValue = itemBtn ? itemBtn.dataset.categoryValue : "";
      if (itemBtn) itemBtn.click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});

      const modalClosedAfterSelect = $("categoryModal").classList.contains("hidden");
      const activeCategoryIdAfterSelect = state.filters.category_id;
      const activeCategoryLabelAfterSelect = ($("currentCategoryValue")?.textContent || "").trim();
      const clearHiddenAfterSelect = $("clearCategoryBtn").classList.contains("hidden");
      const renderedCardsForCat = document.querySelectorAll(".stream-card").length;
      const firstCardAvatarBtnExists = Boolean(document.querySelector(".stream-card .channel-avatar-btn"));
      const catBadgeEl = document.querySelector(".stream-card .cat-badge");
      const catBadgeText = (catBadgeEl?.textContent || "").trim();
      const catBadgeBg = catBadgeEl ? getComputedStyle(catBadgeEl).backgroundColor : "";

      if (catBadgeEl) {
        catBadgeEl.click();
        if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});
      }
      const badgeClickMatchedCat = Boolean(
        catBadgeEl && state.filters.category_id && ($("currentCategoryValue")?.textContent || "").trim()
      );

      $("clearCategoryBtn").click();
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});

      window.__smokeTestCategoryResult = {
        done: true,
        titleBefore,
        valueBefore,
        clearHiddenBefore,
        talkBtnLabel,
        findBtnLabel,
        afterTalkClick,
        afterClearBeforeModal,
        modalOpened,
        categoryCount,
        domItemsCount,
        isSortedByLiveCountDesc,
        sortAfterViewerClick,
        viewerTopCountChecked: domCounts.length > 0,
        sortAfterLiveClick,
        filteredDomCount,
        pickedCategoryId,
        pickedCategoryValue,
        modalClosedAfterSelect,
        activeCategoryIdAfterSelect,
        activeCategoryLabelAfterSelect,
        clearHiddenAfterSelect,
        renderedCardsForCat,
        firstCardAvatarBtnExists,
        catBadgeText,
        catBadgeHasBg: Boolean(catBadgeBg && catBadgeBg !== "rgba(0, 0, 0, 0)" && catBadgeBg !== "transparent"),
        badgeClickMatchedCat,
        restoredCategoryId: state.filters.category_id,
        restoredCategoryLabel: ($("currentCategoryValue")?.textContent || "").trim(),
        restoredClearHidden: $("clearCategoryBtn").classList.contains("hidden"),
      };
    })().catch((err) => {
      window.__smokeTestCategoryResult = {
        done: true,
        error: String(err),
      };
    });
    return true;
  };

  window.__smokeTestLiveMode = () => {
    window.__smokeTestLiveModeResult = null;
    (async () => {
      if (state.lastQueryPromise) await state.lastQueryPromise.catch(() => {});
      const sidebar = $("filterSidebar");
      const toggleSidebarBtn = $("toggleSidebarBtn");
      const settingsBtn = $("settingsModalBtn");
      const liveBtn1 = $("liveModeSlotBtn1");
      const liveBtn2 = $("liveModeSlotBtn2");
      const liveBtn3 = $("liveModeSlotBtn3");

      if (sidebar.classList.contains("collapsed")) {
        toggleSidebarBtn.click();
      }
      const gearExpanded = settingsBtn.getBoundingClientRect();
      const b1Exp = liveBtn1.getBoundingClientRect();
      const b2Exp = liveBtn2.getBoundingClientRect();
      const b3Exp = liveBtn3.getBoundingClientRect();
      const expWidths = [gearExpanded.width, b1Exp.width, b2Exp.width, b3Exp.width];
      const expandedButtonsFourWaySplit = Boolean(
        Math.min(...expWidths) > 20 &&
        Math.max(...expWidths) - Math.min(...expWidths) <= 4 &&
        b1Exp.left >= gearExpanded.right - 2 &&
        b2Exp.left >= b1Exp.right - 2 &&
        b3Exp.left >= b2Exp.right - 2
      );
      const liveBtnTexts = [liveBtn1, liveBtn2, liveBtn3].map((b) => (b?.textContent || "").replace(/\s+/g, "").trim());

      toggleSidebarBtn.click();
      const gearCollapsed = settingsBtn.getBoundingClientRect();
      const b1Col = liveBtn1.getBoundingClientRect();
      const b2Col = liveBtn2.getBoundingClientRect();
      const b3Col = liveBtn3.getBoundingClientRect();
      const collapsedButtonsStacked123Settings = Boolean(
        b1Col.width > 0 &&
        b2Col.width > 0 &&
        b3Col.width > 0 &&
        gearCollapsed.width > 0 &&
        b1Col.bottom <= b2Col.top + 4 &&
        b2Col.bottom <= b3Col.top + 4 &&
        b3Col.bottom <= gearCollapsed.top + 4
      );
      toggleSidebarBtn.click();

      const aspectRatio12Checks = {
        atExact12: resolveAutoLiveLayout(1200, 1000) === "horizontal",
        below12: resolveAutoLiveLayout(1199, 1000) === "vertical",
        wide1360x880: resolveAutoLiveLayout(1360, 880) === "horizontal",
        tall960x1000: resolveAutoLiveLayout(960, 1000) === "vertical",
      };

      liveBtn2.click();
      await new Promise((r) => setTimeout(r, 200));
      const slot2HiddenAtDefaultCount2 = $("liveSlot2").classList.contains("hidden");

      const liveStageVisible = !$("liveStage").classList.contains("hidden");
      const explorerRect = $("explorerPane").getBoundingClientRect();
      const stageRect = $("liveStage").getBoundingClientRect();
      const slot0Rect = $("liveSlot0").getBoundingClientRect();
      const slot1Rect = $("liveSlot1").getBoundingClientRect();

      const cards = Array.from(document.querySelectorAll(".stream-card"));
      const nonAdultAll = cards.filter((c) => !c.querySelector(".badge-adult"));
      const globallyPlayable = nonAdultAll.filter(
        (c) => String(c.__streamItem?.categoryType || "").toUpperCase() !== "SPORTS"
      );
      const nonAdultCards = globallyPlayable.length >= 2 ? globallyPlayable : nonAdultAll;
      const card1 = nonAdultCards[0] || cards[0];
      const card2 = nonAdultCards[1] || cards[1];
      if (!card1 || !card2) {
        throw new Error("Need at least 2 stream cards for live mode smoke test");
      }
      const cid1 = card1.dataset.channelId;
      const cid2 = card2.dataset.channelId;

      // Verify hover block button sits below left viewer badges, LIVE badge removed, & fused heart+follower pill exists bottom-left
      const badgesLeftRect = card1.querySelector(".thumb-badges-left")?.getBoundingClientRect();
      const blockBtnRect = card1.querySelector(".card-block-btn")?.getBoundingClientRect();
      const followPill1 = card1.querySelector(".card-follow-pill");
      const heartBtn1 = card1.querySelector(".card-follow-btn");
      const heartBtnRect = heartBtn1?.getBoundingClientRect();
      const liveBadgeRemoved = !card1.querySelector(".badge-live");
      const cardButtonsLayoutOk = Boolean(
        liveBadgeRemoved &&
        badgesLeftRect &&
        blockBtnRect &&
        followPill1 &&
        heartBtnRect &&
        blockBtnRect.top >= badgesLeftRect.bottom - 1 &&
        Math.abs(blockBtnRect.left - badgesLeftRect.left) <= 4 &&
        heartBtnRect.left < badgesLeftRect.left + 30 &&
        heartBtnRect.bottom > badgesLeftRect.bottom
      );
      let cardHeartAccentBorder = false;
      if (heartBtn1) {
        const hadFollowing = heartBtn1.classList.contains("following");
        const savedRootAccent = document.documentElement.dataset.accent;
        heartBtn1.classList.add("following");
        document.documentElement.dataset.accent = "green";
        const greenStyle = getComputedStyle(heartBtn1);
        const greenBorder = greenStyle.borderColor;
        const greenHeart = greenStyle.color;
        document.documentElement.dataset.accent = "blue";
        const blueStyle = getComputedStyle(heartBtn1);
        const blueBorder = blueStyle.borderColor;
        const blueHeart = blueStyle.color;
        if (savedRootAccent) {
          document.documentElement.dataset.accent = savedRootAccent;
        } else {
          delete document.documentElement.dataset.accent;
        }
        if (!hadFollowing) heartBtn1.classList.remove("following");
        cardHeartAccentBorder = Boolean(
          greenHeart === "rgb(255, 77, 90)" &&
          blueHeart === "rgb(255, 77, 90)" &&
          greenBorder === "rgb(0, 255, 163)" &&
          blueBorder === "rgb(77, 166, 255)"
        );
      }

      const waitForSlotAutoPlayer = async (slotIdx, minAutoCount) => {
        let player = {};
        let completedAtIdx = -1;
        for (let i = 0; i < 240; i++) {
          await new Promise((r) => setTimeout(r, 250));
          const st = await apiCall("get_live_pane_state");
          const slot = st?.slots?.[slotIdx];
          if (slot && (slot.autoSetupCount || 0) >= minAutoCount && slot.ready) {
            player = await apiCall("inspect_live_slot_player", slotIdx);
            if (player?.auto?.stoppedReason === "completed") {
              if (completedAtIdx < 0) completedAtIdx = i;
              const src = player?.latency?.source;
              if (src === "liveInfo" || src === "pdt" || (i - completedAtIdx) >= 16) {
                break;
              }
            }
          }
        }
        return player;
      };

      const dragCardToSlot = async (cardEl, targetSlotIdx, testClickSuppression = false) => {
        const cRect = cardEl.getBoundingClientRect();
        const tRect = $(`liveSlotBody${targetSlotIdx}`).getBoundingClientRect();
        const sx = cRect.left + Math.min(40, cRect.width / 2);
        const sy = cRect.top + Math.min(30, cRect.height / 2);
        const ex = tRect.left + tRect.width / 2;
        const ey = tRect.top + tRect.height / 2;

        cardEl.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, isPrimary: true, button: 0, pointerId: 101, clientX: sx, clientY: sy }));
        window.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, isPrimary: true, pointerId: 101, clientX: sx + 20, clientY: sy }));
        const ghostVisibleDuringDrag = !$("liveDragGhost").classList.contains("hidden");
        window.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, isPrimary: true, pointerId: 101, clientX: ex, clientY: ey }));
        const hoverClassApplied = $(`liveSlot${targetSlotIdx}`).classList.contains("drop-hover");
        window.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, isPrimary: true, pointerId: 101, clientX: ex, clientY: ey }));
        if (testClickSuppression) {
          cardEl.dispatchEvent(new MouseEvent("click", { bubbles: true }));
        }
        await new Promise((r) => setTimeout(r, 450));
        return { ghostVisibleDuringDrag, hoverClassApplied };
      };

      window.__smokeTestDragSuppressedClickCount = 0;
      const drag1 = await dragCardToSlot(card1, 0, true);
      const clickSuppressedAfterDrag = (window.__smokeTestDragSuppressedClickCount || 0) === 1;
      const stateAfterFirstDrop = await apiCall("get_live_pane_state");

      const drag2 = await dragCardToSlot(card2, 0);
      const afterReplacePlayer = await waitForSlotAutoPlayer(0, 1);
      const stateAfterReplaceDrop = await apiCall("get_live_pane_state");
      const autoCountBeforeReload = stateAfterReplaceDrop?.slots?.[0]?.autoSetupCount || 1;

      $("liveSlotReload0").click();
      const afterReloadPlayer = await waitForSlotAutoPlayer(0, autoCountBeforeReload + 1);
      const stateAfterReloadSlot0 = await apiCall("get_live_pane_state");

      await dragCardToSlot(card1, 1);
      const stateAfterBothSlots = await apiCall("get_live_pane_state");

      // Follow & Latency UI checks on slot 0
      const latEl0 = $("liveSlotLatency0");
      const catchBtn0 = $("liveSlotCatchup0");
      const followBtn0 = $("liveSlotFollow0");
      const reloadBtn0 = $("liveSlotReload0");
      const latencyLeftOfCatchup = Boolean(
        latEl0 &&
        catchBtn0 &&
        followBtn0 &&
        !latEl0.classList.contains("hidden") &&
        !catchBtn0.classList.contains("hidden") &&
        latEl0.getBoundingClientRect().right <= catchBtn0.getBoundingClientRect().left + 2 &&
        catchBtn0.getBoundingClientRect().right <= followBtn0.getBoundingClientRect().left + 2
      );
      const latStyleBase = latEl0 ? getComputedStyle(latEl0) : null;
      const latencyNoBoxStyle = Boolean(
        latStyleBase &&
        (latStyleBase.backgroundColor === "rgba(0, 0, 0, 0)" || latStyleBase.backgroundColor === "transparent") &&
        latStyleBase.borderTopWidth === "0px"
      );
      const catchBtnLabel = (catchBtn0?.textContent || "").trim();
      const savedLatStats = state.liveSlots[0]?.latencyStats || null;
      window.__onLiveSlotLatency(0, cid2, { latencySec: 3.3, source: "liveInfo" });
      const latTextAt33 = (latEl0?.textContent || "").trim();
      const latNormalHasClass = Boolean(latEl0?.classList.contains("latency-normal"));
      const colorNormal = latEl0 ? getComputedStyle(latEl0).color : "";
      const catchColorNormal = catchBtn0 ? getComputedStyle(catchBtn0).color : "";
      const catchBorderNormal = catchBtn0 ? getComputedStyle(catchBtn0).borderColor : "";

      window.__onLiveSlotLatency(0, cid2, { latencySec: 7.5, source: "liveInfo" });
      const latWarnHasClass = Boolean(latEl0?.classList.contains("latency-warn"));
      const colorWarn = latEl0 ? getComputedStyle(latEl0).color : "";
      const catchColorWarn = catchBtn0 ? getComputedStyle(catchBtn0).color : "";

      window.__onLiveSlotLatency(0, cid2, { latencySec: 12.8, source: "liveInfo" });
      const latDangerHasClass = Boolean(latEl0?.classList.contains("latency-danger"));
      const colorDanger = latEl0 ? getComputedStyle(latEl0).color : "";
      const catchColorDanger = catchBtn0 ? getComputedStyle(catchBtn0).color : "";
      const catchBorderDanger = catchBtn0 ? getComputedStyle(catchBtn0).borderColor : "";

      const latencyTierColorsDistinct = Boolean(
        colorNormal && colorWarn && colorDanger &&
        colorNormal !== colorWarn && colorWarn !== colorDanger && colorNormal !== colorDanger
      );
      const catchupColorStatic = Boolean(
        catchColorNormal &&
        catchColorNormal === catchColorWarn &&
        catchColorNormal === catchColorDanger &&
        catchBorderNormal === catchBorderDanger
      );
      const smoothCatchupRes = await apiCall("catchup_live_slot", 0, "smooth", 1.3);
      let smoothCatchupActiveOrLive = false;
      for (let i = 0; i < 6; i++) {
        await new Promise((r) => setTimeout(r, 300));
        const smoothPlayer = await apiCall("inspect_live_slot_player", 0);
        const latSec = smoothPlayer?.latency?.latencySec;
        const bufSec = smoothPlayer?.latency?.bufferSec;
        smoothCatchupActiveOrLive = Boolean(
          smoothCatchupRes?.ok &&
          (
            (Number(smoothPlayer?.video?.playbackRate || 1) >= 1.04 && smoothPlayer?.latency?.catchingUp === true) ||
            (typeof latSec === "number" && latSec <= 2.2) ||
            (typeof bufSec === "number" && bufSec <= 2.35 && (typeof latSec !== "number" || latSec < 6.0))
          )
        );
        if (smoothCatchupActiveOrLive) break;
      }
      const catchupApiRes = await apiCall("catchup_live_slot", 0, "instant", 1.1);
      if (state.liveSlots[0]) {
        state.liveSlots[0].latencyStats = savedLatStats;
        renderLiveSlotLatencyUi(0);
      }

      const notifyBtn0 = $("liveSlotNotify0");
      const notifyHiddenAtDefault = Boolean(notifyBtn0 && notifyBtn0.classList.contains("hidden"));
      const followVisibleLeftOfReload = Boolean(
        followBtn0 &&
        reloadBtn0 &&
        !followBtn0.classList.contains("hidden") &&
        followBtn0.getBoundingClientRect().right <= reloadBtn0.getBoundingClientRect().left + 2
      );
      const followLabelDefault = (followBtn0?.textContent || "").trim();
      const savedUser = state.user;
      const savedFollowState = state.liveSlots[0]?.followState;
      const savedNotifyState = state.liveSlots[0]?.notifyState;
      state.user = { ...(savedUser || {}), loggedIn: true };
      if (state.liveSlots[0]) {
        state.liveSlots[0].followState = "following";
        state.liveSlots[0].notifyState = true;
      }
      renderLiveSlotUi(0);
      const followLabelFollowing = (followBtn0?.textContent || "").trim();
      const followHasAccentClass = Boolean(followBtn0?.classList.contains("following"));
      const notifyRightOfFollowLeftOfReload = Boolean(
        followBtn0 &&
        notifyBtn0 &&
        reloadBtn0 &&
        !notifyBtn0.classList.contains("hidden") &&
        followBtn0.getBoundingClientRect().right <= notifyBtn0.getBoundingClientRect().left + 2 &&
        notifyBtn0.getBoundingClientRect().right <= reloadBtn0.getBoundingClientRect().left + 2
      );
      const notifyOnHasClass = Boolean(
        notifyBtn0?.classList.contains("notifying") && notifyBtn0?.getAttribute("aria-pressed") === "true"
      );
      window.__onLiveSlotFollowDetected(0, cid2, true, false);
      const notifyOffClearsClass = Boolean(
        notifyBtn0 &&
        !notifyBtn0.classList.contains("hidden") &&
        !notifyBtn0.classList.contains("notifying") &&
        notifyBtn0.getAttribute("aria-pressed") === "false"
      );
      followBtn0.click();
      const unfollowConfirmOpened = !$("confirmModal").classList.contains("hidden");
      $("confirmCancelBtn").click();
      const unfollowConfirmClosed = $("confirmModal").classList.contains("hidden");
      state.user = savedUser;
      if (state.liveSlots[0]) {
        state.liveSlots[0].followState = savedFollowState || "not_following";
        state.liveSlots[0].notifyState = savedNotifyState ?? false;
      }
      renderLiveSlotUi(0);

      // Streamer-name-only & long name truncation check in live slot header
      const savedChannelName = state.liveSlots[0]?.channelName || "";
      const savedLiveTitle = state.liveSlots[0]?.liveTitle || "";
      if (state.liveSlots[0]) {
        state.liveSlots[0].channelName = savedChannelName || "테스트스트리머";
        state.liveSlots[0].liveTitle = "테스트방제_노출금지";
        renderLiveSlotUi(0);
      }
      const titleEl0 = $("liveSlotTitle0");
      const headerShowsStreamerNameOnly = Boolean(
        titleEl0 &&
        titleEl0.textContent === (state.liveSlots[0]?.channelName || cid2) &&
        !titleEl0.textContent.includes("테스트방제_노출금지") &&
        !titleEl0.textContent.includes("—")
      );
      if (state.liveSlots[0]) {
        state.liveSlots[0].channelName = "아주 긴 스트리머 이름 테스트 ".repeat(14);
        renderLiveSlotUi(0);
      }
      const headerEl0 = $("liveSlot0")?.querySelector(".live-slot-header");
      const actionsEl0 = $("liveSlot0")?.querySelector(".live-slot-actions");
      const titleTruncated = Boolean(titleEl0 && titleEl0.scrollWidth > titleEl0.clientWidth);
      const actionsFitInHeader = Boolean(
        headerEl0 &&
        actionsEl0 &&
        actionsEl0.getBoundingClientRect().right <= headerEl0.getBoundingClientRect().right + 1 &&
        actionsEl0.getBoundingClientRect().width > 0
      );
      if (state.liveSlots[0]) {
        state.liveSlots[0].channelName = savedChannelName;
        state.liveSlots[0].liveTitle = savedLiveTitle;
        renderLiveSlotUi(0);
      }

      // Seamless layout mode switch via Settings (auto/horizontal -> vertical fixed) preserves active slots
      document.querySelector("#liveLayoutModeGroup .seg-btn[data-value='vertical']").click();
      await new Promise((r) => setTimeout(r, 220));
      const explorerVerticalRect = $("explorerPane").getBoundingClientRect();
      const stageVerticalRect = $("liveStage").getBoundingClientRect();
      const slot0VerticalRect = $("liveSlot0").getBoundingClientRect();
      const slot1VerticalRect = $("liveSlot1").getBoundingClientRect();
      const stateAfterSwitchToVertical = await apiCall("get_live_pane_state");
      const verticalPreservedNoReload = Boolean(
        stateAfterSwitchToVertical?.layoutMode === "vertical" &&
        stateAfterSwitchToVertical?.slots?.[0]?.channelId === cid2 &&
        stateAfterSwitchToVertical?.slots?.[1]?.channelId === cid1 &&
        stateAfterSwitchToVertical?.slots?.[0]?.loadCount === stateAfterBothSlots?.slots?.[0]?.loadCount &&
        stateAfterSwitchToVertical?.slots?.[1]?.loadCount === stateAfterBothSlots?.slots?.[1]?.loadCount &&
        stateAfterSwitchToVertical?.slots?.[0]?.createdWebviewCount === stateAfterBothSlots?.slots?.[0]?.createdWebviewCount &&
        stateAfterSwitchToVertical?.slots?.[1]?.createdWebviewCount === stateAfterBothSlots?.slots?.[1]?.createdWebviewCount
      );

      // Switch live slot count 2 -> 3 via split sidebar button [3], load slot 2 without interrupting slots 0 & 1
      liveBtn3.click();
      await new Promise((r) => setTimeout(r, 220));
      const slot2VisibleAtCount3 = !$("liveSlot2").classList.contains("hidden");
      const slot2RectVertical3 = $("liveSlot2").getBoundingClientRect();
      const card3 = nonAdultCards[2] || cards[2] || card1;
      await dragCardToSlot(card3, 2);
      const stateAfterThreeSlots = await apiCall("get_live_pane_state");
      const threeSlotsPreservedExisting = Boolean(
        stateAfterThreeSlots?.slotCount === 3 &&
        stateAfterThreeSlots?.slots?.[0]?.loadCount === stateAfterSwitchToVertical?.slots?.[0]?.loadCount &&
        stateAfterThreeSlots?.slots?.[1]?.loadCount === stateAfterSwitchToVertical?.slots?.[1]?.loadCount &&
        stateAfterThreeSlots?.slots?.[2]?.active === true &&
        stateAfterThreeSlots?.slots?.[2]?.webviewCreated === true
      );

      // Stereo audio split verification across 2 active, mute-1, unmute, 3 active, 1 active, and OFF
      const audioSplitToggleEl = $("liveAudioStereoSplitToggle");
      if (audioSplitToggleEl) {
        audioSplitToggleEl.checked = true;
        audioSplitToggleEl.dispatchEvent(new Event("change"));
      }
      await new Promise((r) => setTimeout(r, 350));
      const stAudioThree = await apiCall("get_live_pane_state");
      const threeActiveRevertsStereo = Boolean(
        stAudioThree?.audioStereoSplit === true &&
        stAudioThree?.slots?.[0]?.audioPan === "stereo" &&
        stAudioThree?.slots?.[1]?.audioPan === "stereo" &&
        stAudioThree?.slots?.[2]?.audioPan === "stereo" &&
        $("liveSlotAudioPan0")?.classList.contains("hidden") &&
        $("liveSlotAudioPan1")?.classList.contains("hidden")
      );
      await closeLiveSlot(2);
      await new Promise((r) => setTimeout(r, 450));
      const stAudioTwo = await apiCall("get_live_pane_state");
      const twoActivePanLeftRight = Boolean(
        stAudioTwo?.slots?.[0]?.audioPan === "left" &&
        stAudioTwo?.slots?.[1]?.audioPan === "right" &&
        stAudioTwo?.slots?.[2]?.audioPan === "stereo"
      );
      const badgesLRVisible = Boolean(
        !$("liveSlotAudioPan0")?.classList.contains("hidden") &&
        $("liveSlotAudioPan0")?.textContent?.trim() === "L" &&
        !$("liveSlotAudioPan1")?.classList.contains("hidden") &&
        $("liveSlotAudioPan1")?.textContent?.trim() === "R" &&
        $("liveSlotAudioPan2")?.classList.contains("hidden")
      );
      const pAudio0 = await apiCall("inspect_live_slot_player", 0);
      const pAudio1 = await apiCall("inspect_live_slot_player", 1);
      const webAudioAttachedRunning = Boolean(
        pAudio0?.audioPan?.mode === "left" &&
        pAudio0?.audioPan?.attached === true &&
        pAudio0?.audioPan?.ctxState === "running" &&
        pAudio0?.audioPan?.gains?.ll === 0.5 &&
        pAudio0?.audioPan?.gains?.rl === 0.5 &&
        pAudio0?.audioPan?.gains?.lr === 0 &&
        pAudio0?.audioPan?.gains?.rr === 0 &&
        pAudio1?.audioPan?.mode === "right" &&
        pAudio1?.audioPan?.attached === true &&
        pAudio1?.audioPan?.ctxState === "running" &&
        pAudio1?.audioPan?.gains?.ll === 0 &&
        pAudio1?.audioPan?.gains?.rl === 0 &&
        pAudio1?.audioPan?.gains?.lr === 0.5 &&
        pAudio1?.audioPan?.gains?.rr === 0.5
      );
      await apiCall("smoke_set_live_slot_muted", 0, true);
      await new Promise((r) => setTimeout(r, 450));
      const stAudioMuted = await apiCall("get_live_pane_state");
      const mutedOneRevertsStereo = Boolean(
        stAudioMuted?.slots?.[0]?.playerMuted === true &&
        stAudioMuted?.slots?.[0]?.audioPan === "stereo" &&
        stAudioMuted?.slots?.[1]?.audioPan === "stereo" &&
        $("liveSlotAudioPan0")?.classList.contains("hidden") &&
        $("liveSlotAudioPan1")?.classList.contains("hidden")
      );
      await apiCall("smoke_set_live_slot_muted", 0, false);
      await new Promise((r) => setTimeout(r, 450));
      const stAudioUnmuted = await apiCall("get_live_pane_state");
      const unmutedRestoresLR = Boolean(
        stAudioUnmuted?.slots?.[0]?.playerMuted === false &&
        stAudioUnmuted?.slots?.[0]?.audioPan === "left" &&
        stAudioUnmuted?.slots?.[1]?.audioPan === "right" &&
        $("liveSlotAudioPan0")?.textContent?.trim() === "L" &&
        $("liveSlotAudioPan1")?.textContent?.trim() === "R"
      );

      // Switch live slot count 3 -> 1 via split sidebar button [1] -> keeps slot 0 playing without reload, closes slots 1 & 2
      liveBtn1.click();
      await new Promise((r) => setTimeout(r, 250));
      const stateAfterOneSlot = await apiCall("get_live_pane_state");
      const oneActiveRevertsStereo = Boolean(
        stateAfterOneSlot?.slots?.[0]?.audioPan === "stereo" &&
        $("liveSlotAudioPan0")?.classList.contains("hidden")
      );
      if (audioSplitToggleEl) {
        audioSplitToggleEl.checked = false;
        audioSplitToggleEl.dispatchEvent(new Event("change"));
      }
      await new Promise((r) => setTimeout(r, 250));
      const stAudioOff = await apiCall("get_live_pane_state");
      const restoredOffStereo = Boolean(
        stAudioOff?.audioStereoSplit === false &&
        stAudioOff?.slots?.[0]?.audioPan === "stereo"
      );
      const audioSplitLiveChecks = {
        threeActiveRevertsStereo,
        twoActivePanLeftRight,
        badgesLRVisible,
        webAudioAttachedRunning,
        mutedOneRevertsStereo,
        unmutedRestoresLR,
        oneActiveRevertsStereo,
        restoredOffStereo,
        pAudio0: pAudio0?.audioPan || null,
        pAudio1: pAudio1?.audioPan || null,
      };
      const oneSlotTrimmedCleanly = Boolean(
        stateAfterOneSlot?.slotCount === 1 &&
        $("liveSlot1").classList.contains("hidden") &&
        $("liveSlot2").classList.contains("hidden") &&
        stateAfterOneSlot?.slots?.[0]?.active === true &&
        stateAfterOneSlot?.slots?.[0]?.loadCount === stateAfterThreeSlots?.slots?.[0]?.loadCount &&
        stateAfterOneSlot?.slots?.[1]?.active === false &&
        stateAfterOneSlot?.slots?.[2]?.active === false
      );

      // Restore default count 2 & auto layout before testing link nav, touch drag, & closing
      liveBtn2.click();
      document.querySelector("#liveLayoutModeGroup .seg-btn[data-value='auto']").click();
      await new Promise((r) => setTimeout(r, 200));

      // Verify WebView2 follow-detect sync updates both live slot button and card heart button
      // AND preserves resolved notification state when DOM scan reports notification: null
      const savedUserLiveSync = state.user;
      const savedFollowedLiveSync = new Set(state.followedChannelIds);
      const savedFollowedNotifLiveSync = { ...(state.followedNotifications || {}) };
      const savedSlot0State = state.liveSlots[0]?.followState;
      const savedSlot0Notify = state.liveSlots[0]?.notifyState;
      state.user = { ...(savedUserLiveSync || {}), loggedIn: true };
      window.__onLiveSlotFollowDetected(0, cid2, true, true);
      window.__onLiveSlotFollowDetected(0, cid2, true, null);
      const liveDetectSyncNotifPreserved = Boolean(
        state.liveSlots[0]?.notifyState === true &&
        $("liveSlotNotify0")?.classList.contains("notifying")
      );
      if (state.liveSlots[0]) state.liveSlots[0].notifyState = false;
      window.__onFollowedListSynced([cid2], { [cid2]: true });
      const followedMapSyncedNotify = Boolean(
        state.liveSlots[0]?.notifyState === true &&
        state.followedNotifications?.[cid2] === true
      );
      const liveDetectSyncSlotFollowing = Boolean(
        $("liveSlotFollow0")?.classList.contains("following") &&
        $("liveSlotFollow0")?.textContent?.trim() === "팔로잉"
      );
      const card2ForSync = document.querySelector(`.stream-card[data-channel-id="${cid2}"]`);
      const liveDetectSyncCardHeartFollowing = Boolean(
        card2ForSync?.querySelector(".card-follow-btn")?.classList.contains("following")
      );
      state.user = savedUserLiveSync;
      state.followedChannelIds = savedFollowedLiveSync;
      state.followedNotifications = savedFollowedNotifLiveSync;
      if (state.liveSlots[0]) {
        state.liveSlots[0].followState = savedSlot0State || "not_following";
        state.liveSlots[0].notifyState = typeof savedSlot0Notify === "boolean" ? savedSlot0Notify : false;
      }
      renderLiveSlotUi(0);
      syncCardFollowButtons(cid2);

      // Verify chat ranking toggle ON/OFF & automatic setup on in-slot live link navigation
      const hideRankingToggleEl = $("hideChatRankingToggle");
      if (hideRankingToggleEl) {
        hideRankingToggleEl.checked = true;
        hideRankingToggleEl.dispatchEvent(new Event("change"));
      }
      await new Promise((r) => setTimeout(r, 350));
      const pRankOn = await apiCall("inspect_live_slot_player", 0);
      const chatRankingLiveChecks = {
        hiddenAttrOn: pRankOn?.hideChatRankingAttr === "1",
        stylePresentOn: Boolean(pRankOn?.hideChatRankingStylePresent),
        rankingHiddenOrAbsentOn: Number(pRankOn?.chatRankingHeight ?? -1) <= 0,
        hiddenAttrClearedAfterOff: false,
      };

      const stBeforeLinkNav = await apiCall("get_live_pane_state");
      const beforeLinkAutoCount = Number(stBeforeLinkNav?.slots?.[0]?.autoSetupCount || 0);
      const navRpcRes = await apiCall("smoke_navigate_live_slot_link", 0, `https://chzzk.naver.com/live/${cid1}`);
      const pAfterLinkNav = await waitForSlotAutoPlayer(0, beforeLinkAutoCount + 1);
      const stAfterLinkNav = await apiCall("get_live_pane_state");
      const liveLinkNavChecks = {
        navRpcOk: Boolean(navRpcRes?.ok),
        channelUpdatedToCid1: stAfterLinkNav?.slots?.[0]?.channelId === cid1,
        jsHeaderUpdatedToCid1: state.liveSlots[0]?.channelId === cid1,
        autoSetupIncremented: Number(stAfterLinkNav?.slots?.[0]?.autoSetupCount || 0) > beforeLinkAutoCount,
        completed: pAfterLinkNav?.auto?.stoppedReason === "completed",
        unmuted: pAfterLinkNav?.video?.muted === false && pAfterLinkNav?.video?.paused === false,
        wide: Boolean(
          pAfterLinkNav?.headerVis === false &&
          pAfterLinkNav?.wideAria &&
          !["넓은 화면", "Wide"].includes(pAfterLinkNav.wideAria)
        ),
        headerHidden: pAfterLinkNav?.headerVis === false,
        cleanbotOff: pAfterLinkNav?.cleanbot === "false",
        rankingStillHidden: pAfterLinkNav?.hideChatRankingAttr === "1" && Number(pAfterLinkNav?.chatRankingHeight ?? -1) <= 0,
        stoppedReason: pAfterLinkNav?.auto?.stoppedReason || "",
        rebroadcastTriggers: Number(pAfterLinkNav?.rebroadcastTriggers || 0),
        vbAria: pAfterLinkNav?.vbAria || "",
        wideAria: pAfterLinkNav?.wideAria || "",
        video: pAfterLinkNav?.video || null,
        url: pAfterLinkNav?.url || "",
      };

      if (hideRankingToggleEl) {
        hideRankingToggleEl.checked = false;
        hideRankingToggleEl.dispatchEvent(new Event("change"));
      }
      await new Promise((r) => setTimeout(r, 350));
      const pRankOff = await apiCall("inspect_live_slot_player", 0);
      chatRankingLiveChecks.hiddenAttrClearedAfterOff = String(pRankOff?.hideChatRankingAttr || "") === "";

      // Touch drag (horizontal swipe on touch pointerType) & liveSession persistence check
      const tCardRect = card2.getBoundingClientRect();
      const tSlotRect = $("liveSlotBody0").getBoundingClientRect();
      const tsx = tCardRect.left + Math.min(40, tCardRect.width / 2);
      const tsy = tCardRect.top + Math.min(30, tCardRect.height / 2);
      const tex = tSlotRect.left + tSlotRect.width / 2;
      const tey = tSlotRect.top + tSlotRect.height / 2;
      card2.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, isPrimary: true, pointerType: "touch", button: 0, pointerId: 202, clientX: tsx, clientY: tsy }));
      window.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, isPrimary: true, pointerType: "touch", pointerId: 202, clientX: tsx + 28, clientY: tsy }));
      const touchDragActivated = !$("liveDragGhost").classList.contains("hidden");
      window.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, isPrimary: true, pointerType: "touch", pointerId: 202, clientX: tex, clientY: tey }));
      window.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, isPrimary: true, pointerType: "touch", pointerId: 202, clientX: tex, clientY: tey }));
      await new Promise((r) => setTimeout(r, 450));
      const stAfterTouch = await apiCall("get_live_pane_state");
      const touchDragLoadedSlot0 = stAfterTouch?.slots?.[0]?.channelId === cid2;
      const initDuringLive = await apiCall("get_initial_state");
      const sessionActiveWithSlots = Boolean(
        initDuringLive?.liveSession?.enabled === true &&
        initDuringLive?.liveSession?.slots?.[0]?.channelId === cid2
      );

      $("liveSlotClose0").click();
      await new Promise((r) => setTimeout(r, 200));
      const stateAfterCloseSlot0 = await apiCall("get_live_pane_state");

      liveBtn2.click();
      await new Promise((r) => setTimeout(r, 200));
      const stateAfterExit = await apiCall("get_live_pane_state");
      const explorerRectAfterExit = $("explorerPane").getBoundingClientRect();
      const initAfterExit = await apiCall("get_initial_state");
      const sessionClearedAfterExit = Boolean(initAfterExit?.liveSession?.enabled === false);

      // Blocked channels bulk clear confirmation popup check
      const blkRes = await apiCall("block_channel", {
        channelId: cid1,
        channelName: "테스트차단",
        channelImageUrl: "",
      });
      state.blockedChannels = blkRes.blockedChannels || state.blockedChannels;
      updateBlockedBadge();

      // v1.08 block filter toggle ON/OFF + persistence check
      await runQuery({ skipAutoFetch: true });
      const blockedHiddenWhenOn =
        !state.allFilteredItems.some((it) => it && it.channelId === cid1) &&
        !document.querySelector(`.stream-card[data-channel-id="${cid1}"]`);
      $("blockFilterToggle")?.click();
      await state.settingsSaveChain;
      await runQuery({ skipAutoFetch: true });
      const shownItemWhenOff = state.allFilteredItems.find((it) => it && it.channelId === cid1);
      const shownCardWhenOff = document.querySelector(`.stream-card[data-channel-id="${cid1}"]`);
      const blockedShownNormalWhenOff = Boolean(shownItemWhenOff);
      const blockedNoExtraBadgeWhenOff = Boolean(
        !shownCardWhenOff ||
        (!shownCardWhenOff.textContent.includes("차단됨") && !shownCardWhenOff.classList.contains("blocked"))
      );
      const initWhenBlockOff = await apiCall("get_initial_state");
      const blockTogglePersistedOff = Boolean(initWhenBlockOff?.settings?.block_filter_enabled === false);
      $("blockFilterToggle")?.click();
      await state.settingsSaveChain;
      await runQuery({ skipAutoFetch: true });
      const blockedHiddenAfterRestoreOn = !state.allFilteredItems.some((it) => it && it.channelId === cid1);

      openBlockedModal();
      $("clearAllBlockedBtn").click();
      const blockedConfirmOpened = !$("confirmModal").classList.contains("hidden");
      $("confirmCancelBtn").click();
      const blockedPreservedOnCancel = Boolean(state.blockedChannels && state.blockedChannels[cid1]);
      $("clearAllBlockedBtn").click();
      $("confirmOkBtn").click();
      await new Promise((r) => setTimeout(r, 150));
      const blockedClearedOnConfirm = Object.keys(state.blockedChannels || {}).length === 0;
      closeBlockedModal();

      window.__smokeTestLiveModeResult = {
        done: true,
        expandedButtonsFourWaySplit,
        collapsedButtonsStacked123Settings,
        liveBtnTexts,
        touchDragChecks: {
          touchDragActivated,
          touchDragLoadedSlot0,
        },
        liveSessionChecks: {
          sessionActiveWithSlots,
          sessionClearedAfterExit,
        },
        aspectRatio12Checks,
        slot2HiddenAtDefaultCount2,
        liveStageVisible,
        explorerWidthRatio: explorerRect.width / (window.innerWidth || 1),
        stageWidthRatio: stageRect.width / (window.innerWidth || 1),
        slotsStackedVertically: slot0Rect.bottom <= slot1Rect.top + 4 && Math.abs(slot0Rect.left - slot1Rect.left) < 4,
        explorerHeightRatioVertical: explorerVerticalRect.height / (window.innerHeight || 1),
        stageHeightRatioVertical: stageVerticalRect.height / (window.innerHeight || 1),
        slotsSideBySideInVertical:
          slot0VerticalRect.right <= slot1VerticalRect.left + 4 &&
          Math.abs(slot0VerticalRect.top - slot1VerticalRect.top) < 4,
        verticalPreservedNoReload,
        slot2VisibleAtCount3,
        slot2WidthInVertical3: slot2RectVertical3.width,
        threeSlotsPreservedExisting,
        oneSlotTrimmedCleanly,
        cardButtonsLayoutOk,
        cardHeartAccentBorder,
        liveFollowDetectSyncChecks: {
          liveDetectSyncSlotFollowing,
          liveDetectSyncCardHeartFollowing,
          liveDetectSyncNotifPreserved,
          followedMapSyncedNotify,
        },
        chatRankingLiveChecks,
        audioSplitLiveChecks,
        liveLinkNavChecks,
        latencyUiChecks: {
          latencyLeftOfCatchup,
          latencyNoBoxStyle,
          catchBtnLabel,
          latTextAt33,
          latNormalHasClass,
          latWarnHasClass,
          latDangerHasClass,
          latencyTierColorsDistinct,
          catchupColorStatic,
          catchupApiOk: Boolean(catchupApiRes && catchupApiRes.ok),
          smoothCatchupActiveOrLive,
        },
        blockedConfirmChecks: {
          blockedConfirmOpened,
          blockedPreservedOnCancel,
          blockedClearedOnConfirm,
        },
        v108BlockFilterChecks: {
          blockedHiddenWhenOn,
          blockedShownNormalWhenOff,
          blockedNoExtraBadgeWhenOff,
          blockTogglePersistedOff,
          blockedHiddenAfterRestoreOn,
        },
        followUiChecks: {
          notifyHiddenAtDefault,
          followVisibleLeftOfReload,
          notifyRightOfFollowLeftOfReload,
          notifyOnHasClass,
          notifyOffClearsClass,
          followLabelDefault,
          followLabelFollowing,
          followHasAccentClass,
          unfollowConfirmOpened,
          unfollowConfirmClosed,
        },
        titleTruncationChecks: {
          titleTruncated,
          headerShowsStreamerNameOnly,
          actionsFitInHeader,
        },
        cid1,
        cid2,
        drag1,
        clickSuppressedAfterDrag,
        drag2,
        stateAfterFirstDrop,
        stateAfterReplaceDrop,
        afterReplacePlayer,
        stateAfterReloadSlot0,
        afterReloadPlayer,
        stateAfterBothSlots,
        stateAfterSwitchToVertical,
        stateAfterThreeSlots,
        stateAfterOneSlot,
        stateAfterCloseSlot0,
        liveStageHiddenAfterExit: $("liveStage").classList.contains("hidden"),
        explorerWidthRatioAfterExit: explorerRectAfterExit.width / (window.innerWidth || 1),
        stateAfterExit,
      };
    })().catch((err) => {
      window.__smokeTestLiveModeResult = {
        done: true,
        error: String(err),
      };
    });
    return true;
  };

  window.__smokeTestDateFilterInteraction = () => {
    const minDateBtns = Array.from(document.querySelectorAll("#minFirstBroadcastDaysPresets .preset-btn"));
    const maxDateBtns = Array.from(document.querySelectorAll("#maxFirstBroadcastDaysPresets .preset-btn"));
    const minPresetLabels = minDateBtns.map((b) => b.textContent.trim());
    const maxPresetLabels = maxDateBtns.map((b) => b.textContent.trim());
    const minDays30Btn = document.querySelector("#minFirstBroadcastDaysPresets .preset-btn[data-days='30']");
    const maxDay1Btn = document.querySelector("#maxFirstBroadcastDaysPresets .preset-btn[data-days='1']");
    const maxDays730Btn = document.querySelector("#maxFirstBroadcastDaysPresets .preset-btn[data-days='730']");
    const startInput = $("minFirstBroadcastDaysInput");
    const endInput = $("maxFirstBroadcastDaysInput");
    const clearDateMinBtn = $("clearFirstBroadcastMinBtn");
    const clearDateMaxBtn = $("clearFirstBroadcastMaxBtn");
    const clearDateBtn = $("clearFirstBroadcastBtn");

    // Measure fixed row heights before any clear buttons become visible
    const viewerSecTitleH0 = $("clearViewerRangeBtn")?.closest(".section-title-row")?.getBoundingClientRect().height || 0;
    const minViewerLabelH0 = $("clearMinViewerBtn")?.closest(".preset-group-label-row")?.getBoundingClientRect().height || 0;
    const dateSecTitleH0 = $("clearFirstBroadcastBtn")?.closest(".section-title-row")?.getBoundingClientRect().height || 0;
    const dateMinLabelH0 = $("clearFirstBroadcastMinBtn")?.closest(".preset-group-label-row")?.getBoundingClientRect().height || 0;

    // 1. Click lower "30일" -> lower active & upper stays unlimited & only min delete visible
    minDays30Btn.click();
    const afterMinPreset = {
      minPresetCount: minDateBtns.length,
      maxPresetCount: maxDateBtns.length,
      minPresetLabels,
      maxPresetLabels,
      days30Active: minDays30Btn.classList.contains("active"),
      minDaysValue: state.filters.first_broadcast_min_days,
      maxDaysValue: state.filters.first_broadcast_max_days,
      startInputText: startInput.value,
      endInputText: endInput.value,
      clearMinVisible: !clearDateMinBtn.classList.contains("hidden"),
      clearMaxHidden: clearDateMaxBtn.classList.contains("hidden"),
    };

    const dateSecTitleH1 = $("clearFirstBroadcastBtn")?.closest(".section-title-row")?.getBoundingClientRect().height || 0;
    const dateMinLabelH1 = $("clearFirstBroadcastMinBtn")?.closest(".preset-group-label-row")?.getBoundingClientRect().height || 0;
    const viewerMinBtnTmp = document.querySelector("#minViewerPresets .preset-btn[data-value='30']");
    viewerMinBtnTmp?.click();
    const viewerSecTitleH1 = $("clearViewerRangeBtn")?.closest(".section-title-row")?.getBoundingClientRect().height || 0;
    const minViewerLabelH1 = $("clearMinViewerBtn")?.closest(".preset-group-label-row")?.getBoundingClientRect().height || 0;
    $("clearViewerRangeBtn")?.click();
    const equalRowHeightsOk =
      Math.abs(viewerSecTitleH0 - viewerSecTitleH1) < 0.5 &&
      Math.abs(minViewerLabelH0 - minViewerLabelH1) < 0.5 &&
      Math.abs(dateSecTitleH0 - dateSecTitleH1) < 0.5 &&
      Math.abs(dateMinLabelH0 - dateMinLabelH1) < 0.5;

    // 2. Click upper "730일" then "1일" -> upper bound works independently + clearDateMaxBtn visible
    maxDays730Btn.click();
    const days730EndText = endInput.value;
    maxDay1Btn.click();
    const afterBothDaysPresets = {
      days730EndText,
      day1Active: maxDay1Btn.classList.contains("active"),
      minStillActive: minDays30Btn.classList.contains("active"),
      maxDaysValue: state.filters.first_broadcast_max_days,
      startInputText: startInput.value,
      endInputText: endInput.value,
      clearMaxVisible: !clearDateMaxBtn.classList.contains("hidden"),
    };

    // 3. Direct days-only typing ("14" -> "14일차", "60일" -> "60일차", "1개월" ignores months and parses 1)
    startInput.value = "14";
    startInput.dispatchEvent(new Event("blur"));
    const minParsedDays = state.filters.first_broadcast_min_days;
    const minDisplayText = startInput.value;
    endInput.value = "60일";
    endInput.dispatchEvent(new Event("blur"));
    const maxParsedDays = state.filters.first_broadcast_max_days;
    const maxDisplayText = endInput.value;
    const daysOnlyUnitIgnoredMonths = parseFirstBroadcastDaysInput("1개월", true);
    clearDateBtn.click();
    const afterDaysTyping = {
      minParsedDays,
      minDisplayText,
      maxParsedDays,
      maxDisplayText,
      daysOnlyUnitIgnoredMonths,
      clearedCleanly:
        state.filters.first_broadcast_min_days === null &&
        state.filters.first_broadcast_max_days === null &&
        startInput.value === "1일차" &&
        endInput.value === "무제한",
    };

    // 4b. Follow filter section visibility + thumbnail card heart follow/unfollow confirm check
    const savedUserForFollow = state.user;
    const savedFollowedForTest = new Set(state.followedChannelIds);
    state.user = { loggedIn: false, nickname: "", profileImageUrl: "" };
    syncFollowFilterUi();
    syncCardFollowButtons();
    const followSection = $("followFilterSection");
    const firstSidebarSection = document.querySelector(".sidebar-scroll > .filter-section");
    const followSectionFirstBeforeCategory = Boolean(
      followSection &&
      firstSidebarSection === followSection &&
      followSection.nextElementSibling === $("categoryFilterSection")
    );
    const followSectionHasNoTitle = Boolean(followSection && !followSection.querySelector("h3"));
    const followSectionClearBtnRemoved = !$("clearFollowFilterBtn");
    const followSectionHiddenLoggedOut = Boolean(followSection && followSection.classList.contains("hidden"));
    const firstCardForHeart = document.querySelector(".stream-card");
    const firstCardCid = firstCardForHeart?.dataset.channelId || "";
    state.user = { loggedIn: true, nickname: "테스터", profileImageUrl: "" };
    setFollowedChannelIds(firstCardCid ? [firstCardCid] : []);
    syncFollowFilterUi();
    syncCardFollowButtons();
    const followSectionVisibleLoggedIn = Boolean(followSection && !followSection.classList.contains("hidden"));
    const followBtnLabels = Array.from(
      document.querySelectorAll("#followFilterGroup .category-action-btn")
    ).map((b) => b.textContent.trim());
    const followBtnInGroup = document.querySelector("#followFilterGroup .category-action-btn[data-follow-filter='following']");
    const cardHeartBtn = firstCardForHeart?.querySelector(".card-follow-btn");
    const cardHeartHasFollowingClass = Boolean(cardHeartBtn?.classList.contains("following"));
    const heartColorStr = cardHeartBtn ? getComputedStyle(cardHeartBtn).color : "";
    const heartColorMatch = heartColorStr.match(/\d+/g);
    const cardHeartRedColor = Boolean(
      heartColorMatch &&
      Number(heartColorMatch[0]) > 200 &&
      Number(heartColorMatch[1]) < 110 &&
      Number(heartColorMatch[2]) < 110
    );
    cardHeartBtn?.click();
    const cardUnfollowConfirmOpened = !$("confirmModal").classList.contains("hidden");
    $("confirmCancelBtn").click();
    const cardUnfollowConfirmClosed = $("confirmModal").classList.contains("hidden");
    state.user = savedUserForFollow;
    state.followedChannelIds = savedFollowedForTest;
    syncFollowFilterUi();
    syncCardFollowButtons();

    // 4c. Zero-IPC local search & instant sort check
    const rpcBeforeLocal = state.queryLivesRpcCount;
    state.searchQuery = "없는검색어_zzz_999";
    applyLocalSearchAndSort({ preserveScroll: false });
    const filteredZeroCount = state.allFilteredItems.length;
    state.searchQuery = "";
    applyLocalSearchAndSort({ preserveScroll: false });
    document.querySelector("#sortTabs .sort-tab[data-sort='viewers_asc']")?.click();
    document.querySelector("#sortTabs .sort-tab[data-sort='popular']")?.click();
    const rpcAfterLocal = state.queryLivesRpcCount;
    const localSearchSortZeroRpcOk = rpcBeforeLocal === rpcAfterLocal && filteredZeroCount === 0 && state.allFilteredItems.length > 0;

    // 5. Auto refresh UI check: lives in #settingsModal between accentColorGroup and linkOpenModeGroup, no collapsed detail toggle
    const arGroup = $("settingsAutoRefreshGroup");
    const accentGroupCard = $("accentColorGroup")?.closest(".setting-group");
    const linkGroupCard = $("linkOpenModeGroup")?.closest(".setting-group");
    const arInsideSettings = Boolean(arGroup && $("settingsModal")?.contains(arGroup));
    const arNotInSidebar = Boolean(arGroup && !$("filterSidebar")?.contains(arGroup));
    const arBetweenAccentAndLink = Boolean(
      arGroup &&
      accentGroupCard &&
      linkGroupCard &&
      accentGroupCard.nextElementSibling === arGroup &&
      arGroup.nextElementSibling === linkGroupCard
    );
    const arDetailBtnRemoved = !$("toggleAutoRefreshDetailBtn");
    const onAreaBeforeOn = !$("autoRefreshOnArea").classList.contains("hidden");
    const onBtn = document.querySelector("#autoRefreshToggleGroup .seg-btn[data-value='on']");
    const offBtn = document.querySelector("#autoRefreshToggleGroup .seg-btn[data-value='off']");
    onBtn.click();
    const onAreaAfterOn = !$("autoRefreshOnArea").classList.contains("hidden");
    const configVisibleImmediately = !$("autoRefreshConfigWrap").classList.contains("hidden");
    const defaultSecondsAtInit = state.filters.auto_refresh_seconds;
    const defaultSkipRandomAtInit = state.filters.auto_refresh_skip_random;
    const arPresets = Array.from(document.querySelectorAll("#autoRefreshPresets .preset-btn")).map((b) =>
      b.textContent.trim()
    );
    document.querySelector("#autoRefreshPresets .preset-btn[data-seconds='15']").click();
    const skipRandomCb = $("autoRefreshSkipRandomCheckbox");
    const skipRandomLabel = skipRandomCb?.closest("label")?.querySelector("span")?.textContent.trim() || "";
    const pauseOnScrollCb = $("autoRefreshPauseOnScrollCheckbox");
    const pauseOnScrollLabel = pauseOnScrollCb?.closest("label")?.querySelector("span")?.textContent.trim() || "";
    const pauseOnScrollDefault = state.filters.auto_refresh_pause_on_scroll;
    const pauseOnScrollChecked = Boolean(pauseOnScrollCb?.checked);

    const scrollAreaForAr = $("mainScrollArea");
    scrollAreaForAr.scrollTop = 300;
    window.__smokeTestAutoRefreshFiredCount = 0;
    const firedWhileScrolled = handleAutoRefreshDue();
    const pendingWhileScrolled = state.pendingAutoRefresh;
    const pendingCountdownText = $("autoRefreshCountdown").textContent.trim();
    const firedCountBeforeScrollTop = window.__smokeTestAutoRefreshFiredCount || 0;
    scrollAreaForAr.scrollTop = 0;
    scrollAreaForAr.dispatchEvent(new Event("scroll"));
    const pendingAfterScrollTop = state.pendingAutoRefresh;
    const firedCountAfterScrollTop = window.__smokeTestAutoRefreshFiredCount || 0;

    document.querySelector("#sortTabs .sort-tab[data-sort='random']").click();
    const pausedOnRandom = isAutoRefreshPausedByRandom();
    const pausedCountdownText = $("autoRefreshCountdown").textContent.trim();
    const timerNullWhenPaused = state.autoRefreshTimer === null;
    document.querySelector("#sortTabs .sort-tab[data-sort='popular']").click();
    const resumedOnPopular = !isAutoRefreshPausedByRandom();
    offBtn.click();
    const onAreaHiddenAfterOff = $("autoRefreshOnArea").classList.contains("hidden");
    const autoRefresh = {
      arInsideSettings,
      arNotInSidebar,
      arBetweenAccentAndLink,
      arDetailBtnRemoved,
      onAreaBeforeOn,
      onAreaAfterOn,
      configVisibleImmediately,
      onAreaHiddenAfterOff,
      defaultSecondsAtInit,
      defaultSkipRandomAtInit,
      enabledAfterOff: state.filters.auto_refresh_enabled,
      presets: arPresets,
      secondsAfterClick: state.filters.auto_refresh_seconds,
      unitAfterClick: state.autoRefreshUnit,
      skipRandomLabel,
      skipRandomChecked: state.filters.auto_refresh_skip_random,
      pauseOnScrollLabel,
      pauseOnScrollDefault,
      pauseOnScrollChecked,
      firedWhileScrolled,
      pendingWhileScrolled,
      pendingCountdownText,
      firedCountBeforeScrollTop,
      pendingAfterScrollTop,
      firedCountAfterScrollTop,
      pausedOnRandom,
      pausedCountdownText,
      timerNullWhenPaused,
      resumedOnPopular,
    };

    // 6. Collapsible custom tag drawers ("▼ 커스텀 태그 설정"), 5 shared tagsets, and non-destructive/bulk delete
    const incBtn = $("toggleIncludeTagsBtn");
    const excBtn = $("toggleExcludeTagsBtn");
    const incDrawer = $("includeTagsDrawer");
    const excDrawer = $("excludeTagsDrawer");
    const clearIncTagsBtn = $("clearIncludeTagsBtn");
    const clearExcTagsBtn = $("clearExcludeTagsBtn");
    const clearIncCustomBtn = $("clearIncludeCustomTagsBtn");
    const clearExcCustomBtn = $("clearExcludeCustomTagsBtn");
    const tagToggleBefore = {
      incHidden: incDrawer.classList.contains("hidden"),
      excHidden: excDrawer.classList.contains("hidden"),
      incLabel: incBtn.querySelector(".tag-toggle-label").textContent.trim(),
      excLabel: excBtn.querySelector(".tag-toggle-label").textContent.trim(),
      incBulkClearHidden: clearIncCustomBtn.classList.contains("hidden"),
      excBulkClearHidden: clearExcCustomBtn.classList.contains("hidden"),
    };
    incBtn.click();
    excBtn.click();
    const tagToggleExpanded = {
      incHidden: incDrawer.classList.contains("hidden"),
      excHidden: excDrawer.classList.contains("hidden"),
      incLabel: incBtn.querySelector(".tag-toggle-label").textContent.trim(),
      excLabel: excBtn.querySelector(".tag-toggle-label").textContent.trim(),
      incBulkClearHidden: clearIncCustomBtn.classList.contains("hidden"),
      excBulkClearHidden: clearExcCustomBtn.classList.contains("hidden"),
    };
    incBtn.click();
    excBtn.click();
    const tagToggleCollapsedAgain = {
      incHidden: incDrawer.classList.contains("hidden"),
      excHidden: excDrawer.classList.contains("hidden"),
      incBulkClearHidden: clearIncCustomBtn.classList.contains("hidden"),
      excBulkClearHidden: clearExcCustomBtn.classList.contains("hidden"),
    };

    const incTagSetWrap = $("includeTagSets");
    const excTagSetWrap = $("excludeTagSets");
    const virtualCb = incTagSetWrap.querySelector("input[data-tagset='virtual']");
    const maleCb = excTagSetWrap.querySelector("input[data-tagset='male']");
    addTagToFilter("버튜버", false);
    addTagToFilter("남자", true);
    virtualCb.checked = true;
    virtualCb.dispatchEvent(new Event("change"));
    maleCb.checked = true;
    maleCb.dispatchEvent(new Event("change"));
    const incSetsWhenOn = [...state.filters.include_tag_sets];
    const excSetsWhenOn = [...state.filters.exclude_tag_sets];
    const manualIncCountWhileOn = state.filters.include_tags.length;
    const manualExcCountWhileOn = state.filters.exclude_tags.length;

    clearIncTagsBtn.click();
    clearExcTagsBtn.click();
    const incSetsAfterSectionClear = [...state.filters.include_tag_sets];
    const excSetsAfterSectionClear = [...state.filters.exclude_tag_sets];
    const manualIncPreservedAfterOff = [...state.filters.include_tags];
    const manualExcPreservedAfterOff = [...state.filters.exclude_tags];

    incBtn.click();
    excBtn.click();
    const incBulkClearVisibleWhenPopulated = !clearIncCustomBtn.classList.contains("hidden");
    const excBulkClearVisibleWhenPopulated = !clearExcCustomBtn.classList.contains("hidden");

    clearIncCustomBtn.click();
    const incBulkConfirmOpened = !$("confirmModal").classList.contains("hidden");
    $("confirmCancelBtn").click();
    const incBulkCancelPreserved = state.filters.include_tags.length === 1;
    clearIncCustomBtn.click();
    $("confirmOkBtn").click();

    clearExcCustomBtn.click();
    const excBulkConfirmOpened = !$("confirmModal").classList.contains("hidden");
    $("confirmCancelBtn").click();
    const excBulkCancelPreserved = state.filters.exclude_tags.length === 1;
    clearExcCustomBtn.click();
    $("confirmOkBtn").click();

    const manualIncAfterBulkDelete = [...state.filters.include_tags];
    const manualExcAfterBulkDelete = [...state.filters.exclude_tags];
    incBtn.click();
    excBtn.click();

    const tagSetChecks = {
      incBulkClearVisibleWhenPopulated,
      excBulkClearVisibleWhenPopulated,
      incBulkConfirmOpened,
      incBulkCancelPreserved,
      excBulkConfirmOpened,
      excBulkCancelPreserved,
      matchModeUiRemoved: !$("tagMatchModeGroup") && !$("includeTagMatchModeGroup") && !$("excludeTagMatchModeGroup"),
      modeAndBadgeRemoved: !$("includeModeGroup") && !document.querySelector(".hint-badge"),
      tagsetLabelRemoved: document.querySelectorAll(".tagset-label").length === 0,
      incHeading: incTagSetWrap.closest(".filter-section")?.querySelector("h3")?.textContent.trim(),
      excHeading: excTagSetWrap.closest(".filter-section")?.querySelector("h3")?.textContent.trim(),
      incTagSetLabels: Array.from(incTagSetWrap.querySelectorAll(".check-tile span")).map((s) => s.textContent.trim()),
      excTagSetLabels: Array.from(excTagSetWrap.querySelectorAll(".check-tile span")).map((s) => s.textContent.trim()),
      tagSetsSingleRow5: [incTagSetWrap, excTagSetWrap].every((wrap) => {
        const tiles = Array.from(wrap.querySelectorAll(".check-tile"));
        if (tiles.length !== 5) return false;
        const wrapRect = wrap.getBoundingClientRect();
        const rects = tiles.map((t) => t.getBoundingClientRect());
        const baseTop = rects[0].top;
        return rects.every(
          (r, i) =>
            r.width > 20 &&
            r.height > 15 &&
            Math.abs(r.top - baseTop) <= 2 &&
            r.left >= wrapRect.left - 1 &&
            r.right <= wrapRect.right + 1 &&
            (i === 0 || rects[i - 1].right <= r.left + 1)
        );
      }),
      incBetweenTitleAndToggle: Boolean(
        incTagSetWrap.closest(".filter-section-body")?.previousElementSibling?.classList.contains("section-title-row") &&
        incTagSetWrap.nextElementSibling?.classList.contains("tag-toggle-row") &&
        incTagSetWrap.nextElementSibling?.contains(incBtn)
      ),
      excBetweenTitleAndToggle: Boolean(
        excTagSetWrap.closest(".filter-section-body")?.previousElementSibling?.classList.contains("section-title-row") &&
        excTagSetWrap.nextElementSibling?.classList.contains("tag-toggle-row") &&
        excTagSetWrap.nextElementSibling?.contains(excBtn)
      ),
      incDrawerOrder: Array.from(incDrawer.children).map((el) => el.className.split(" ")[0]),
      excDrawerOrder: Array.from(excDrawer.children).map((el) => el.className.split(" ")[0]),
      incSetsWhenOn,
      excSetsWhenOn,
      manualIncCountWhileOn,
      manualExcCountWhileOn,
      manualIncPreservedAfterOff,
      manualExcPreservedAfterOff,
      incSetsAfterOff: incSetsAfterSectionClear,
      excSetsAfterOff: excSetsAfterSectionClear,
      manualIncAfterBulkDelete,
      manualExcAfterBulkDelete,
    };

    const firstBadgeEl = document.querySelector(".badge-first-broadcast");
    const sortAndBadgeChecks = {
      sortLabels: Array.from(document.querySelectorAll("#sortTabs .sort-tab")).map((b) => b.textContent.trim()),
      sortValues: Array.from(document.querySelectorAll("#sortTabs .sort-tab")).map((b) => b.dataset.sort),
      firstBadgeChildClasses: firstBadgeEl ? Array.from(firstBadgeEl.children).map((c) => c.className) : [],
    };

    const progressEl = $("progressBanner");
    const mainArea = $("mainScrollArea");
    const layoutChecks = {
      progressAfterMain: Boolean(
        progressEl && mainArea && progressEl.parentElement === mainArea.parentElement &&
        mainArea.nextElementSibling === progressEl
      ),
      includePlaceholder: $("includeTagInput").placeholder,
      talkDescRemoved: !document.querySelector(".toggle-card-desc"),
      sidebarResetBtnRemoved: !$("resetFiltersBtn"),
      allResetBtnText: ($("resetAllFiltersBtn")?.textContent || "").trim(),
      settingsResetRemoved: !$("settingsResetFiltersBtn"),
      settingsDescRemoved:
        document.querySelectorAll("#settingsModal .modal-sub, #settingsModal .setting-item-desc, #settingsModal .hint-text:not(#updateCheckStatus):not(#autoRefreshCountdown)").length === 0,
    };

    // 7. Split 5x2 viewer presets (no 0/무제한), default text ("0", "무제한"), per-bound delete, and inverted preset allowed
    const initialViewerDefaults = {
      minText: $("minViewersInput").value,
      maxText: $("maxViewersInput").value,
      minPresetLabels: Array.from(document.querySelectorAll("#minViewerPresets .preset-btn")).map((b) =>
        b.textContent.trim()
      ),
      maxPresetLabels: Array.from(document.querySelectorAll("#maxViewerPresets .preset-btn")).map((b) =>
        b.textContent.trim()
      ),
    };
    document.querySelector("#minViewerPresets .preset-btn[data-value='30']").click();
    document.querySelector("#maxViewerPresets .preset-btn[data-value='10']").click();
    const clearMinViewerVisible = !$("clearMinViewerBtn").classList.contains("hidden");
    const clearMaxViewerVisible = !$("clearMaxViewerBtn").classList.contains("hidden");
    const invertedPresetCheck = {
      alertHidden: $("alertModal").classList.contains("hidden"),
      minVal: state.filters.min_viewers,
      maxVal: state.filters.max_viewers,
      maxInputText: $("maxViewersInput").value,
      clearMinViewerVisible,
      clearMaxViewerVisible,
    };
    $("clearMinViewerBtn").click();
    $("clearMaxViewerBtn").click();

    // 8. Uptime 5x2 lower/upper presets & formatted inputs & independent clears
    const minUpLabels = Array.from(document.querySelectorAll("#minUptimePresets .preset-btn")).map((b) =>
      b.textContent.trim()
    );
    const maxUpLabels = Array.from(document.querySelectorAll("#maxUptimePresets .preset-btn")).map((b) =>
      b.textContent.trim()
    );
    const defaultMinUptimeText = $("minUptimeInput").value;
    const defaultMaxUptimeText = $("maxUptimeInput").value;
    document.querySelector("#maxUptimePresets .preset-btn[data-minutes='30']").click();
    const maxTextWhen30m = $("maxUptimeInput").value;
    const minWhen30mMax = state.filters.uptime_min_minutes;
    const maxWhen30mMax = state.filters.uptime_max_minutes;
    const clearMaxUpVisibleWhenSet = !$("clearMaxUptimeBtn").classList.contains("hidden");
    const clearMinUpHiddenWhenOnlyMax = $("clearMinUptimeBtn").classList.contains("hidden");

    document.querySelector("#minUptimePresets .preset-btn[data-minutes='1440']").click();
    const minTextWhen1d = $("minUptimeInput").value;
    const minValWhen1d = state.filters.uptime_min_minutes;
    document.querySelector("#maxUptimePresets .preset-btn[data-minutes='2880']").click();
    const maxTextWhen2d = $("maxUptimeInput").value;
    document.querySelector("#maxUptimePresets .preset-btn[data-minutes='720']").click();
    const maxTextWhen12h = $("maxUptimeInput").value;
    $("clearMinUptimeBtn").click();
    const minClearedIndependently = state.filters.uptime_min_minutes == null && state.filters.uptime_max_minutes === 720;
    $("clearMaxUptimeBtn").click();
    const uptimeChecks = {
      minPresetLabels: minUpLabels,
      maxPresetLabels: maxUpLabels,
      defaultMinUptimeText,
      defaultMaxUptimeText,
      maxTextWhen30m,
      minWhen30mMax,
      maxWhen30mMax,
      clearMaxUpVisibleWhenSet,
      clearMinUpHiddenWhenOnlyMax,
      minTextWhen1d,
      minValWhen1d,
      maxTextWhen2d,
      maxTextWhen12h,
      minClearedIndependently,
      minAfterClear: state.filters.uptime_min_minutes,
      maxAfterClear: state.filters.uptime_max_minutes,
    };

    // 9. F5 key refresh interception check
    window.__smokeTestF5Triggered = false;
    const f5Ev = new KeyboardEvent("keydown", { key: "F5", cancelable: true });
    const f5NotCancelled = document.dispatchEvent(f5Ev);
    const f5Check = {
      defaultPrevented: !f5NotCancelled && f5Ev.defaultPrevented,
      triggered: Boolean(window.__smokeTestF5Triggered),
    };

    // 10. Tagset hover popover check (4 presets + dynamic include/exclude custom tagsets)
    state.filters.include_tags = ["테스트포함"];
    state.filters.exclude_tags = ["테스트제외"];
    renderTagChips();
    const popCounts = {};
    const popTitles = {};
    let popHasDesc = false;
    for (const [knd, key] of [
      ["include", "virtual"],
      ["include", "cam"],
      ["exclude", "male"],
      ["exclude", "female"],
      ["include", "custom"],
    ]) {
      const anchor = document.querySelector(`#${knd}TagSets input[data-tagset='${key}']`)?.closest(".check-tile");
      showTagsetPopover(knd, key, anchor);
      popTitles[key] = $("tagsetPopover").querySelector(".tagset-popover-title")?.textContent.trim() || "";
      popCounts[key] = $("tagsetPopover").querySelectorAll(".tagset-popover-chip").length;
      if (($("tagsetPopover").querySelector(".tagset-popover-desc")?.textContent.trim() || "").length > 0) {
        popHasDesc = true;
      }
    }
    const excCustomAnchor = document.querySelector("#excludeTagSets input[data-tagset='custom']")?.closest(".check-tile");
    showTagsetPopover("exclude", "custom", excCustomAnchor);
    const excCustomPopoverTitle = $("tagsetPopover").querySelector(".tagset-popover-title")?.textContent.trim() || "";
    const excCustomPopoverCount = $("tagsetPopover").querySelectorAll(".tagset-popover-chip").length;
    const popVisibleBeforeHide = !$("tagsetPopover").classList.contains("hidden");
    hideTagsetPopover();
    const popHiddenAfterHide = $("tagsetPopover").classList.contains("hidden");
    const popoverCheck = {
      visibleBeforeHide: popVisibleBeforeHide,
      hiddenAfterHide: popHiddenAfterHide,
      hasDesc: popHasDesc,
      titles: popTitles,
      counts: popCounts,
      excCustomPopoverTitle,
      excCustomPopoverCount,
    };

    // 11. Reset via sidebar "전체 삭제" confirmation modal (preserves custom tags & Settings auto-refresh)
    state.filters.auto_refresh_enabled = true;
    state.filters.auto_refresh_seconds = 15;
    state.filters.auto_refresh_skip_random = false;
    state.filters.auto_refresh_pause_on_scroll = false;
    state.filters.include_tag_sets = ["custom"];
    state.filters.category_type = "ETC";
    state.filters.category_id = "talk";
    state.filters.category_value = "talk";
    state.filters.talk_only = true;
    syncCategoryUi();
    state.autoRefreshUnit = "sec";
    syncAutoRefreshUi();

    $("resetAllFiltersBtn").click();
    const confirmOpened = !$("confirmModal").classList.contains("hidden");
    $("confirmCancelBtn").click();
    const confirmClosedOnCancel = $("confirmModal").classList.contains("hidden");
    const talkStillTrueAfterCancel = state.filters.category_id === "talk";
    $("resetAllFiltersBtn").click();
    $("confirmOkBtn").click();
    const confirmClosedOnOk = $("confirmModal").classList.contains("hidden");
    const customTagsPreservedAfterReset =
      state.filters.include_tags.length === 1 && state.filters.exclude_tags.length === 1;
    state.filters.include_tags = [];
    state.filters.exclude_tags = [];
    renderTagChips();

    const resetDefaultsCheck = {
      confirmOpened,
      confirmClosedOnCancel,
      talkStillTrueAfterCancel,
      confirmClosedOnOk,
      customTagsPreservedAfterReset,
      enabledPreserved: state.filters.auto_refresh_enabled,
      secondsPreserved: state.filters.auto_refresh_seconds,
      unitPreserved: state.autoRefreshUnit,
      skipRandomPreserved: state.filters.auto_refresh_skip_random,
      pauseOnScrollPreserved: state.filters.auto_refresh_pause_on_scroll,
      categoryIdAfterReset: state.filters.category_id,
      arValueInput: $("autoRefreshValueInput").value,
      arSkipRandomCb: $("autoRefreshSkipRandomCheckbox").checked,
      arPauseOnScrollCb: $("autoRefreshPauseOnScrollCheckbox").checked,
      incSetsAfterReset: [...state.filters.include_tag_sets],
    };

    // Restore auto-refresh defaults before continuing smoke checks
    state.filters.auto_refresh_enabled = false;
    state.filters.auto_refresh_seconds = 60;
    state.filters.auto_refresh_skip_random = true;
    state.filters.auto_refresh_pause_on_scroll = true;
    state.autoRefreshUnit = "min";
    state.pendingAutoRefresh = false;
    syncAutoRefreshUi();
    rescheduleAutoRefresh();

    // 12. Collapsible filter sidebar & expanded Settings modal check (theme, 5 accents, version, update)
    const sidebar = $("filterSidebar");
    const toggleSidebarBtn = $("toggleSidebarBtn");
    const settingsBtn = $("settingsModalBtn");
    const sidebarInitiallyExpanded = !sidebar.classList.contains("collapsed");
    toggleSidebarBtn.click();
    const collapsedClassApplied = sidebar.classList.contains("collapsed");
    const gearRect = settingsBtn.getBoundingClientRect();
    const gearVisibleWhenCollapsed = gearRect.width > 0 && gearRect.height > 0;
    const footerInBottomLeft = gearRect.left < 60 && gearRect.top > 300;
    settingsBtn.click();
    const settingsOpenedWhileCollapsed = !$("settingsModal").classList.contains("hidden");
    const defaultTheme = state.settings.theme;
    const defaultAccent = state.settings.accent_color;
    const accentCount = document.querySelectorAll("#accentColorGroup .accent-color-btn").length;
    const accentKeys = Array.from(document.querySelectorAll("#accentColorGroup .accent-color-btn")).map(
      (b) => b.dataset.accent
    );
    document.querySelector("#themeModeGroup .seg-btn[data-value='light']").click();
    const lightThemeApplied = document.documentElement.dataset.theme === "light";
    document.querySelector("#accentColorGroup .accent-color-btn[data-accent='blue']").click();
    const blueAccentApplied = document.documentElement.dataset.accent === "blue";
    document.querySelector("#accentColorGroup .accent-color-btn[data-accent='green']").click();
    document.querySelector("#themeModeGroup .seg-btn[data-value='dark']").click();

    const versionText = $("appVersionBadge")?.textContent.trim() || "";
    const updateStatusHiddenBefore = $("updateCheckStatus").classList.contains("hidden");
    $("checkUpdateBtn").click();
    const updateStatusVisibleAfter = !$("updateCheckStatus").classList.contains("hidden");
    const updateStatusText = $("updateCheckStatus").textContent.trim();
    const autoUpdateCb = $("autoCheckUpdateCheckbox");
    const autoUpdateDefault = autoUpdateCb.checked;
    autoUpdateCb.checked = true;
    autoUpdateCb.dispatchEvent(new Event("change"));
    const autoUpdateAfterToggle = state.settings.auto_check_update;
    autoUpdateCb.checked = false;
    autoUpdateCb.dispatchEvent(new Event("change"));

    const linkOpenModeLabels = Array.from(document.querySelectorAll("#linkOpenModeGroup .seg-btn")).map((b) =>
      b.textContent.trim()
    );
    const defaultLinkMode = state.settings.link_open_mode;
    document.querySelector("#linkOpenModeGroup .seg-btn[data-value='new_window']").click();
    const modeAfterNewWindowClick = state.settings.link_open_mode;
    document.querySelector("#linkOpenModeGroup .seg-btn[data-value='existing']").click();
    const modeAfterExistingClick = state.settings.link_open_mode;

    const liveLayoutModeLabels = Array.from(document.querySelectorAll("#liveLayoutModeGroup .seg-btn")).map((b) =>
      b.textContent.trim()
    );
    const defaultLiveLayoutMode = state.settings.live_layout_mode;
    document.querySelector("#liveLayoutModeGroup .seg-btn[data-value='vertical']").click();
    const liveLayoutAfterVerticalClick = state.settings.live_layout_mode;
    document.querySelector("#liveLayoutModeGroup .seg-btn[data-value='auto']").click();

    // Audio split, Chat ranking & Latency correction settings checks (liveSlotCount & contextMenu removed in v1.04)
    const layoutModeCard = $("liveLayoutModeGroup")?.closest(".setting-group");
    const audioSplitGroup = $("settingsLiveAudioGroup");
    const chatRankingGroup = $("settingsChatRankingGroup");
    const latencyGroup = $("settingsLatencyGroup");
    const liveSlotCountSettingRemoved = !$("liveSlotCountGroup");
    const contextMenuRemoved = !$("liveSlotContextMenu");
    const audioSplitAfterLayoutMode = Boolean(layoutModeCard && audioSplitGroup && layoutModeCard.nextElementSibling === audioSplitGroup);
    const chatRankingAfterAudioSplit = Boolean(audioSplitGroup && chatRankingGroup && audioSplitGroup.nextElementSibling === chatRankingGroup);
    const latencyAfterChatRanking = Boolean(chatRankingGroup && latencyGroup && chatRankingGroup.nextElementSibling === latencyGroup);
    const audioSplitEl = $("liveAudioStereoSplitToggle");
    const audioSplitDefaultOff = Boolean(audioSplitEl && !audioSplitEl.checked);
    if (audioSplitEl) {
      audioSplitEl.checked = true;
      audioSplitEl.dispatchEvent(new Event("change"));
    }
    const audioSplitAfterOn = state.settings.live_audio_stereo_split === true;
    if (audioSplitEl) {
      audioSplitEl.checked = false;
      audioSplitEl.dispatchEvent(new Event("change"));
    }
    const audioSplitRestored = state.settings.live_audio_stereo_split === false;
    const hideChatRankingEl = $("hideChatRankingToggle");
    const hideChatRankingDefaultOff = Boolean(hideChatRankingEl && !hideChatRankingEl.checked);
    if (hideChatRankingEl) {
      hideChatRankingEl.checked = true;
      hideChatRankingEl.dispatchEvent(new Event("change"));
    }
    const hideChatRankingAfterOn = Boolean(state.settings.hide_chat_ranking === true && hideChatRankingEl?.checked);
    if (hideChatRankingEl) {
      hideChatRankingEl.checked = false;
      hideChatRankingEl.dispatchEvent(new Event("change"));
    }
    const hideChatRankingRestored = Boolean(state.settings.hide_chat_ranking === false && !hideChatRankingEl?.checked);
    const defaultLatencyMode = state.settings.latency_correction_mode;
    const smoothSpeedHiddenAtDefault = $("latencySmoothSpeedRow")?.classList.contains("hidden");
    document.querySelector("#latencyCorrectionModeGroup .seg-btn[data-value='smooth']")?.click();
    const smoothSpeedVisibleWhenSmooth = !$("latencySmoothSpeedRow")?.classList.contains("hidden");
    const smoothSpeedDefaultText = ($("latencySmoothSpeedValue")?.textContent || "").trim();
    const speedSliderEl = $("latencySmoothSpeedInput");
    const speedSliderBoundsOk = Boolean(speedSliderEl && speedSliderEl.min === "1.05" && speedSliderEl.max === "1.5");
    if (speedSliderEl) {
      speedSliderEl.value = "1.25";
      speedSliderEl.dispatchEvent(new Event("change"));
    }
    const smoothSpeedUpdated = state.settings.latency_smooth_speed === 1.25 && ($("latencySmoothSpeedValue")?.textContent || "").trim() === "1.25x";

    const autoLatRowEl = $("autoLatencyToggleRow");
    const catchupMethodRowEl = $("catchupMethodRow");
    const autoLatencyAboveCatchupMethod = Boolean(
      autoLatRowEl &&
      catchupMethodRowEl &&
      autoLatRowEl.nextElementSibling === catchupMethodRowEl
    );
    const catchupMethodLabel = (catchupMethodRowEl?.querySelector(".setting-sub-label")?.textContent || "").trim();
    const autoThresholdRemoved = !$("autoLatencyThresholdRow");
    const autoLatToggleEl = $("autoLatencyToggle");
    const minBufRowEl = $("latencyMinBufferRow");
    const minBufSliderEl = $("latencyMinBufferInput");
    const autoLatencyDefaultOff = Boolean(autoLatToggleEl && !autoLatToggleEl.checked);
    const minBufferAlwaysVisible = Boolean(minBufRowEl && !minBufRowEl.classList.contains("hidden"));
    const minBufferDefaultText = ($("latencyMinBufferValue")?.textContent || "").trim();
    const minBufferSliderBoundsOk = Boolean(
      minBufSliderEl &&
      minBufSliderEl.min === "1.0" &&
      minBufSliderEl.max === "4.0" &&
      minBufSliderEl.step === "0.5"
    );
    if (autoLatToggleEl) {
      autoLatToggleEl.checked = true;
      autoLatToggleEl.dispatchEvent(new Event("change"));
    }
    if (minBufSliderEl) {
      minBufSliderEl.value = "3.0";
      minBufSliderEl.dispatchEvent(new Event("change"));
    }
    const minBufferUpdated =
      state.settings.latency_min_buffer_sec === 3.0 &&
      ($("latencyMinBufferValue")?.textContent || "").trim() === "3.0초";

    // Toggle knob visibility check when ON (dark and light themes)
    const autoLatSliderEl = autoLatToggleEl?.nextElementSibling;
    const readToggleKnobColors = () => {
      if (!autoLatSliderEl) return null;
      const trackBg = getComputedStyle(autoLatSliderEl).backgroundColor;
      const knobBg = getComputedStyle(autoLatSliderEl, "::before").backgroundColor;
      return {
        trackBg,
        knobBg,
        distinct: Boolean(
          knobBg &&
          knobBg !== "rgba(0, 0, 0, 0)" &&
          knobBg !== "transparent" &&
          knobBg !== trackBg
        ),
      };
    };
    const toggleKnobDark = readToggleKnobColors();
    document.querySelector("#themeModeGroup .seg-btn[data-value='light']")?.click();
    const toggleKnobLight = readToggleKnobColors();
    document.querySelector("#themeModeGroup .seg-btn[data-value='dark']")?.click();
    const toggleKnobVisibleDark = Boolean(toggleKnobDark?.distinct);
    const toggleKnobVisibleLight = Boolean(toggleKnobLight?.distinct);

    // Follow auto-disable notification setting check
    const followGroupEl = $("settingsFollowGroup");
    const followGroupAfterLatency = Boolean(latencyGroup && followGroupEl && latencyGroup.nextElementSibling === followGroupEl);
    const autoDisableNotifyEl = $("autoDisableNotifyToggle");
    const autoDisableNotifyDefaultOff = Boolean(autoDisableNotifyEl && !autoDisableNotifyEl.checked);
    if (autoDisableNotifyEl) {
      autoDisableNotifyEl.checked = true;
      autoDisableNotifyEl.dispatchEvent(new Event("change"));
    }
    const autoDisableNotifyAfterOn = Boolean(
      state.settings.auto_disable_follow_notification === true && autoDisableNotifyEl?.checked
    );
    if (autoDisableNotifyEl) {
      autoDisableNotifyEl.checked = false;
      autoDisableNotifyEl.dispatchEvent(new Event("change"));
    }
    const autoDisableNotifyRestored = state.settings.auto_disable_follow_notification === false;

    // Restore latency defaults cleanly
    document.querySelector("#latencyCorrectionModeGroup .seg-btn[data-value='instant']")?.click();
    if (speedSliderEl) {
      speedSliderEl.value = "1.1";
      speedSliderEl.dispatchEvent(new Event("change"));
    }
    if (autoLatToggleEl) {
      autoLatToggleEl.checked = false;
      autoLatToggleEl.dispatchEvent(new Event("change"));
    }
    if (minBufSliderEl) {
      minBufSliderEl.value = "2.0";
      minBufSliderEl.dispatchEvent(new Event("change"));
    }

    $("closeSettingsModalBtn").click();
    const settingsClosedAfterBtn = $("settingsModal").classList.contains("hidden");
    toggleSidebarBtn.click();
    const expandedBackAfterSecondClick = !sidebar.classList.contains("collapsed");
    const sidebarAndSettingsChecks = {
      sidebarInitiallyExpanded,
      collapsedClassApplied,
      gearVisibleWhenCollapsed,
      footerInBottomLeft,
      settingsOpenedWhileCollapsed,
      defaultTheme,
      defaultAccent,
      accentCount,
      accentKeys,
      lightThemeApplied,
      blueAccentApplied,
      themeRestoredDark: document.documentElement.dataset.theme === "dark",
      accentRestoredGreen: document.documentElement.dataset.accent === "green",
      versionText,
      loginModalSubRemoved: !document.querySelector("#loginModal .modal-sub"),
      updateStatusHiddenBefore,
      updateStatusVisibleAfter,
      updateStatusHasVersion: updateStatusText.includes("v1.12"),
      autoUpdateDefault,
      autoUpdateAfterToggle,
      linkOpenModeLabels,
      defaultLinkMode,
      modeAfterNewWindowClick,
      modeAfterExistingClick,
      liveLayoutModeLabels,
      defaultLiveLayoutMode,
      liveLayoutAfterVerticalClick,
      liveSlotCountSettingRemoved,
      contextMenuRemoved,
      audioSplitAfterLayoutMode,
      chatRankingAfterAudioSplit,
      audioSplitDefaultOff,
      audioSplitAfterOn,
      audioSplitRestored,
      hideChatRankingDefaultOff,
      hideChatRankingAfterOn,
      hideChatRankingRestored,
      latencyAfterChatRanking,
      defaultLatencyMode,
      smoothSpeedHiddenAtDefault,
      smoothSpeedVisibleWhenSmooth,
      smoothSpeedDefaultText,
      speedSliderBoundsOk,
      smoothSpeedUpdated,
      autoLatencyAboveCatchupMethod,
      catchupMethodLabel,
      autoThresholdRemoved,
      autoLatencyDefaultOff,
      minBufferAlwaysVisible,
      minBufferDefaultText,
      minBufferSliderBoundsOk,
      minBufferUpdated,
      toggleKnobVisibleDark,
      toggleKnobVisibleLight,
      followGroupAfterLatency,
      autoDisableNotifyDefaultOff,
      autoDisableNotifyAfterOn,
      autoDisableNotifyRestored,
      settingsClosedAfterBtn,
      expandedBackAfterSecondClick,
    };

    // 13. Section & per-bound clear buttons ("삭제") are hidden when default, red, and clear each section independently
    const clearCatBtn = $("clearCategoryBtn");
    const clearViewerBtn = $("clearViewerRangeBtn");
    const clearMinVBtn = $("clearMinViewerBtn");
    const clearMaxVBtn = $("clearMaxViewerBtn");
    const clearFollowersBtn = $("clearFollowersRangeBtn");
    const clearMinFollowersBtn = $("clearMinFollowersBtn");
    const clearMaxFollowersBtn = $("clearMaxFollowersBtn");
    const clearDateSecBtn = $("clearFirstBroadcastBtn");
    const clearUptimeBtn = $("clearUptimeBtn");
    const clearMinUpBtn = $("clearMinUptimeBtn");
    const clearMaxUpBtn = $("clearMaxUptimeBtn");
    const clearTotalHoursBtn = $("clearTotalHoursBtn");
    const clearMinTotalHoursBtn = $("clearMinTotalHoursBtn");
    const clearMaxTotalHoursBtn = $("clearMaxTotalHoursBtn");
    const resetAllBtn = $("resetAllFiltersBtn");
    syncSectionClearButtons();
    const clearBtnsHiddenAtDefault = [
      clearCatBtn,
      clearViewerBtn,
      clearMinVBtn,
      clearMaxVBtn,
      clearFollowersBtn,
      clearMinFollowersBtn,
      clearMaxFollowersBtn,
      clearDateSecBtn,
      clearDateMinBtn,
      clearDateMaxBtn,
      clearUptimeBtn,
      clearMinUpBtn,
      clearMaxUpBtn,
      clearTotalHoursBtn,
      clearMinTotalHoursBtn,
      clearMaxTotalHoursBtn,
      clearIncTagsBtn,
      clearExcTagsBtn,
    ].every((el) => el && el.classList.contains("hidden"));
    const isRedComputed = (el) => {
      if (!el) return false;
      el.classList.remove("hidden");
      const m = getComputedStyle(el).color.match(/\d+/g);
      if (!m || m.length < 3) return false;
      const [r, g, b] = m.map(Number);
      return r > g + 30 && r > b + 30;
    };
    const clearBtnsAreRed = [
      resetAllBtn,
      clearCatBtn,
      clearViewerBtn,
      clearMinVBtn,
      clearMaxVBtn,
      clearFollowersBtn,
      clearMinFollowersBtn,
      clearMaxFollowersBtn,
      clearDateSecBtn,
      clearDateMinBtn,
      clearDateMaxBtn,
      clearUptimeBtn,
      clearMinUpBtn,
      clearMaxUpBtn,
      clearTotalHoursBtn,
      clearMinTotalHoursBtn,
      clearMaxTotalHoursBtn,
      clearIncTagsBtn,
      clearExcTagsBtn,
      clearIncCustomBtn,
      clearExcCustomBtn,
    ].every(isRedComputed);
    syncSectionClearButtons();
    syncTagVisibility();

    const unitLabelsRemaining = document.querySelectorAll(".sidebar-scroll .unit-label").length;
    document.querySelector("#minViewerPresets .preset-btn[data-value='30']").click();
    document.querySelector("#maxViewerPresets .preset-btn[data-value='100']").click();
    document.querySelector("#minFirstBroadcastDaysPresets .preset-btn[data-days='7']").click();
    document.querySelector("#maxUptimePresets .preset-btn[data-minutes='30']").click();
    const clearBtnsVisibleWhenSet = [
      clearViewerBtn,
      clearMinVBtn,
      clearMaxVBtn,
      clearDateSecBtn,
      clearDateMinBtn,
      clearUptimeBtn,
      clearMaxUpBtn,
    ].every((el) => el && !el.classList.contains("hidden"));

    clearViewerBtn.click();
    const afterClearViewers = {
      minVal: state.filters.min_viewers,
      maxVal: state.filters.max_viewers,
      minInput: $("minViewersInput").value,
      maxInput: $("maxViewersInput").value,
      clearHidden: clearViewerBtn.classList.contains("hidden"),
      dateStillSet: state.filters.first_broadcast_min_days === 7,
      uptimeStillSet: state.filters.uptime_preset === "30m",
    };
    clearDateSecBtn.click();
    const afterClearDate = {
      minDays: state.filters.first_broadcast_min_days,
      maxDays: state.filters.first_broadcast_max_days,
      minInput: $("minFirstBroadcastDaysInput").value,
      maxInput: $("maxFirstBroadcastDaysInput").value,
      clearHidden: clearDateSecBtn.classList.contains("hidden"),
      uptimeStillSet: state.filters.uptime_preset === "30m",
    };
    clearUptimeBtn.click();
    const afterClearUptime = {
      preset: state.filters.uptime_preset,
      minMins: state.filters.uptime_min_minutes,
      maxMins: state.filters.uptime_max_minutes,
      clearHidden: clearUptimeBtn.classList.contains("hidden"),
    };
    const sectionClearChecks = {
      unitLabelsRemaining,
      clearBtnsHiddenAtDefault,
      clearBtnsVisibleWhenSet,
      clearBtnsAreRed,
      clearBtnLabels: [
        clearCatBtn.textContent.trim(),
        clearViewerBtn.textContent.trim(),
        clearDateSecBtn.textContent.trim(),
        clearUptimeBtn.textContent.trim(),
        clearIncTagsBtn.textContent.trim(),
        clearExcTagsBtn.textContent.trim(),
      ],
      afterClearViewers,
      afterClearDate,
      afterClearUptime,
    };

    // 14. v1.05 checks: filter order, 업타임 rename, follower & total-hours presets/inputs, collapsible sections,
    // dynamic 1/2/3 split icons, exact card stats pill + stacked hours, and notification bell/수신함
    const sectionOrder = Array.from(document.querySelectorAll(".filter-section[data-filter-section]")).map(
      (el) => el.dataset.filterSection
    );
    const uptimeHeading = document.querySelector(".filter-section[data-filter-section='uptime'] h3")?.textContent.trim();
    const noBroadcastTimeHeading = Array.from(document.querySelectorAll(".filter-section h3")).every(
      (h) => h.textContent.trim() !== "방송 시간"
    );
    const followerPresetLabels = Array.from(document.querySelectorAll("#minFollowerPresets .preset-btn")).map((b) =>
      b.textContent.trim()
    );
    const totalHoursPresetLabels = Array.from(document.querySelectorAll("#minTotalHoursPresets .preset-btn")).map((b) =>
      b.textContent.trim()
    );

    document.querySelector("#minFollowerPresets .preset-btn[data-value='1000']")?.click();
    const minFollowerInputWhen1k = $("minFollowersInput")?.value;
    const minFollowerStateWhen1k = state.filters.min_followers;
    $("clearMinFollowersBtn")?.click();
    const minFollowerCleared = state.filters.min_followers == null && $("minFollowersInput")?.value === "0";

    document.querySelector("#maxTotalHoursPresets .preset-btn[data-hours='2000']")?.click();
    const maxHoursInputWhen2k = $("maxTotalHoursInput")?.value;
    const maxHoursStateWhen2k = state.filters.max_total_live_hours;
    $("clearMaxTotalHoursBtn")?.click();
    const maxHoursCleared = state.filters.max_total_live_hours == null && $("maxTotalHoursInput")?.value === "무제한";

    const collapseTargetSec = document.querySelector(".filter-section[data-filter-section='followers']");
    const collapseTargetBtn = collapseTargetSec?.querySelector(".section-collapse-btn");
    collapseTargetBtn?.click();
    const collapsedClassOn = Boolean(collapseTargetSec?.classList.contains("section-collapsed"));
    const collapsedBodyHidden = Boolean(
      collapseTargetSec?.querySelector(".filter-section-body")?.getBoundingClientRect().height === 0
    );
    collapseTargetBtn?.click();
    const expandedBackOnSecondClick = Boolean(collapseTargetSec && !collapseTargetSec.classList.contains("section-collapsed"));

    renderLiveModeButtonIcons("horizontal");
    const iconHtmlHorizontal = $("liveModeSlotBtn2")?.querySelector(".sidebar-live-icon")?.innerHTML || "";
    renderLiveModeButtonIcons("vertical");
    const iconHtmlVertical = $("liveModeSlotBtn2")?.querySelector(".sidebar-live-icon")?.innerHTML || "";
    renderLiveModeButtonIcons();

    const sampleCard = document.querySelector(".stream-card");
    const sampleCid = sampleCard?.dataset.channelId || "";
    if (sampleCid) {
      window.__onChannelStatsUpdated({
        [sampleCid]: { followerCount: 174248, totalLiveHours: 1234 },
      });
    }
    const cardFollowerText = sampleCard?.querySelector(".card-follower-count")?.textContent?.trim() || "";
    const cardTotalHoursText = sampleCard?.querySelector(".badge-total-hours")?.textContent?.trim() || "";
    const cardFbRect = sampleCard?.querySelector(".badge-first-broadcast")?.getBoundingClientRect();
    const cardThRect = sampleCard?.querySelector(".badge-total-hours")?.getBoundingClientRect();
    const totalHoursBelowFirstBroadcast = !cardFbRect || Boolean(cardThRect && cardThRect.top >= cardFbRect.bottom - 1);

    const notifWrapEl = $("notifBellWrap");
    const notifBetweenBlockedAndAuth = Boolean(
      notifWrapEl &&
      notifWrapEl.previousElementSibling === $("blockedControlGroup") &&
      notifWrapEl.nextElementSibling === $("authArea")
    );
    const savedV105User = state.user;
    const savedV105Notif = { ...(state.liveNotifications || {}) };
    state.user = { ...(savedV105User || {}), loggedIn: true };
    renderAuthArea();
    const tenMinsAgoIso = new Date(Date.now() - 10 * 60 * 1000).toISOString();
    const twoHoursAgoIso = new Date(Date.now() - 125 * 60 * 1000).toISOString();
    window.__onLiveNotificationsUpdated({
      items: [
        {
          channelId: sampleCid || "test_ch_old",
          liveId: 100,
          channelName: "오래된방송",
          liveTitle: "2시간 전 방송",
          openDate: twoHoursAgoIso,
        },
        {
          channelId: "test_ch_new",
          liveId: 200,
          channelName: "새방송",
          liveTitle: "10분 전 방송",
          openDate: tenMinsAgoIso,
        },
      ],
      unread: true,
    });
    const bellVisibleWhenLoggedIn = Boolean(notifWrapEl && !notifWrapEl.classList.contains("hidden"));
    const redDotVisibleOnUnread = Boolean(!$("notifUnreadDot")?.classList.contains("hidden"));
    const notifRows = Array.from(document.querySelectorAll("#notifList .notif-item"));
    const notifRowCount = notifRows.length;
    const notifOrderShortestFirst = Boolean(
      notifRows.length === 2 &&
      notifRows[0].dataset.channelId === "test_ch_new" &&
      notifRows[1].dataset.channelId === (sampleCid || "test_ch_old")
    );
    const firstNotifDateText = notifRows[0]?.querySelector(".notif-item-date")?.textContent?.trim() || "";
    const notifTimeStartClock = Boolean(
      firstNotifDateText &&
      /^\d{2}:\d{2}$/.test(firstNotifDateText) &&
      !firstNotifDateText.includes("시작")
    );
    $("notifBellBtn")?.click();
    const dropdownEl = $("notifDropdown");
    const dropdownOpenedOnClick = Boolean(dropdownEl && !dropdownEl.classList.contains("hidden"));
    const dropdownBg = dropdownEl ? getComputedStyle(dropdownEl).backgroundColor : "";
    const rgbaM = dropdownBg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([0-9.]+))?\)/);
    const notifDropdownOpaque = Boolean(rgbaM && (rgbaM[4] === undefined || parseFloat(rgbaM[4]) >= 0.99));
    const redDotClearedOnOpen = Boolean($("notifUnreadDot")?.classList.contains("hidden"));
    $("notifCloseBtn")?.click();
    const dropdownClosedOnBtn = Boolean(dropdownEl && dropdownEl.classList.contains("hidden"));
    state.user = savedV105User;
    state.liveNotifications = savedV105Notif;
    renderAuthArea();
    renderNotificationsBellAndList();

    // v1.06 UI checks: red dot on top-left viewer badge, no accent border on follower count pill
    const viewerBadgeEl = sampleCard?.querySelector(".badge-viewers");
    const viewerDotStyle = viewerBadgeEl ? getComputedStyle(viewerBadgeEl, "::before") : null;
    const badgeViewersRedDotPresent = Boolean(
      viewerDotStyle &&
      parseFloat(viewerDotStyle.width) >= 4 &&
      parseFloat(viewerDotStyle.height) >= 4 &&
      viewerDotStyle.backgroundColor &&
      viewerDotStyle.backgroundColor !== "rgba(0, 0, 0, 0)"
    );
    let followerCountNoAccentBorder = false;
    let cardHeartAccentBorderPreserved = false;
    if (sampleCard) {
      const pill = sampleCard.querySelector(".card-follow-pill");
      const btn = sampleCard.querySelector(".card-follow-btn");
      const countEl = sampleCard.querySelector(".card-follower-count");
      if (pill && btn && countEl) {
        const hadPillFollowing = pill.classList.contains("is-following");
        const hadBtnFollowing = btn.classList.contains("following");
        pill.classList.add("is-following");
        btn.classList.add("following");
        const countBorder = getComputedStyle(countEl).borderTopColor;
        const heartBorder = getComputedStyle(btn).borderTopColor;
        followerCountNoAccentBorder = countBorder !== "rgb(0, 255, 163)";
        cardHeartAccentBorderPreserved = heartBorder === "rgb(0, 255, 163)";
        if (!hadPillFollowing) pill.classList.remove("is-following");
        if (!hadBtnFollowing) btn.classList.remove("following");
      }
    }

    const v105Checks = {
      sectionOrder,
      uptimeHeading,
      noBroadcastTimeHeading,
      followerPresetLabels,
      totalHoursPresetLabels,
      minFollowerInputWhen1k,
      minFollowerStateWhen1k,
      minFollowerCleared,
      maxHoursInputWhen2k,
      maxHoursStateWhen2k,
      maxHoursCleared,
      collapsedClassOn,
      collapsedBodyHidden,
      expandedBackOnSecondClick,
      iconHorizontalHasSplit: iconHtmlHorizontal.includes('x1="12" y1="4"') && iconHtmlHorizontal.includes('x1="12" y1="11.5"'),
      iconVerticalHasSplit: iconHtmlVertical.includes('x1="2" y1="11.5"') && iconHtmlVertical.includes('x1="12" y1="11.5"'),
      cardFollowerText,
      cardTotalHoursText,
      totalHoursBelowFirstBroadcast,
      notifBetweenBlockedAndAuth,
      bellVisibleWhenLoggedIn,
      redDotVisibleOnUnread,
      notifRowCount: notifRowCount > 0 ? 1 : 0,
      dropdownOpenedOnClick,
      redDotClearedOnOpen,
      dropdownClosedOnBtn,
    };
    const v106Checks = {
      badgeViewersRedDotPresent,
      followerCountNoAccentBorder,
      cardHeartAccentBorderPreserved,
      notifDropdownOpaque,
      notifOrderShortestFirst,
      notifTimeStartClock,
    };
    const refreshBtnEl = $("refreshBtn");
    const blockedModalBtnEl = $("blockedModalBtn");
    const blockFilterToggleEl = $("blockFilterToggle");
    const v108Checks = {
      refreshIconOnly: Boolean(
        refreshBtnEl &&
        refreshBtnEl.querySelector("svg") &&
        refreshBtnEl.textContent.trim() === ""
      ),
      blockedBtnShortLabel: Boolean(
        blockedModalBtnEl &&
        blockedModalBtnEl.querySelector("span:not(.pill-count)")?.textContent?.trim() === "차단"
      ),
      blockToggleDefaultOn: Boolean(
        blockFilterToggleEl &&
        blockFilterToggleEl.checked === true &&
        state.settings.block_filter_enabled === true
      ),
    };

    const rangeSectionKeys = ["viewers", "followers", "first_broadcast", "uptime", "total_hours"];
    const allRangeFiltersMaxAboveMin = rangeSectionKeys.every((secKey) => {
      const secEl = document.querySelector(`.filter-section[data-filter-section='${secKey}']`);
      const groups = secEl ? Array.from(secEl.querySelectorAll(".viewer-preset-group")) : [];
      if (groups.length !== 2) return false;
      const labels = groups.map((g) => g.querySelector(".preset-group-label")?.textContent?.trim() || "");
      const r0 = groups[0].getBoundingClientRect();
      const r1 = groups[1].getBoundingClientRect();
      return labels[0] === "상한" && labels[1] === "하한" && r0.bottom <= r1.top + 2;
    });
    const allRangeInputsMinLeftMaxRight = rangeSectionKeys.every((secKey) => {
      const secEl = document.querySelector(`.filter-section[data-filter-section='${secKey}']`);
      const inputs = secEl ? Array.from(secEl.querySelectorAll(".range-inputs input")) : [];
      if (inputs.length !== 2) return false;
      const rLeft = inputs[0].getBoundingClientRect();
      const rRight = inputs[1].getBoundingClientRect();
      return (
        (inputs[0].getAttribute("aria-label") || "").includes("하한") &&
        (inputs[1].getAttribute("aria-label") || "").includes("상한") &&
        rLeft.right <= rRight.left + 2
      );
    });
    const v109Checks = {
      firstBroadcastHeading:
        document.querySelector(".filter-section[data-filter-section='first_broadcast'] h3")?.textContent?.trim() || "",
      datePickersRemoved: document.querySelectorAll(".date-picker-btn, .date-picker-native").length === 0,
      defaultMinDayText: startInput?.value || "",
      defaultMaxDayText: endInput?.value || "",
      allRangeFiltersMaxAboveMin,
      allRangeInputsMinLeftMaxRight,
    };

    return {
      afterMinPreset,
      afterBothDaysPresets,
      afterDaysTyping,
      equalRowHeightsOk,
      followUiAndHeartChecks: {
        followSectionFirstBeforeCategory,
        followSectionHasNoTitle,
        followSectionClearBtnRemoved,
        followBtnLabels,
        followSectionHiddenLoggedOut,
        followSectionVisibleLoggedIn,
        hasFollowFilterBtn: Boolean(followBtnInGroup),
        cardHeartHasFollowingClass,
        cardHeartRedColor,
        cardHeartColorValue: heartColorStr,
        cardUnfollowConfirmOpened,
        cardUnfollowConfirmClosed,
      },
      localSearchSortZeroRpcOk,
      autoRefresh,
      tagToggleBefore,
      tagToggleExpanded,
      tagToggleCollapsedAgain,
      tagSetChecks,
      sortAndBadgeChecks,
      layoutChecks,
      initialViewerDefaults,
      invertedPresetCheck,
      uptimeChecks,
      f5Check,
      popoverCheck,
      resetDefaultsCheck,
      sidebarAndSettingsChecks,
      sectionClearChecks,
      v105Checks,
      v106Checks,
      v108Checks,
      v109Checks,
    };
  };

  window.addEventListener("pywebviewready", () => {
    initApp().catch((err) => {
      $("errorBanner").textContent = `초기화 실패: ${err.message || err}`;
      $("errorBanner").classList.remove("hidden");
    });
  });
})();
