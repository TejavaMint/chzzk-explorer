"""Native WinForms child WebView2 manager for ChzzkExplorer Live Mode."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable


CHANNEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
LIVE_URL_RE = re.compile(r"^https?://chzzk\.naver\.com/live/([A-Za-z0-9_-]{4,64})(?:[/?#].*)?$", re.IGNORECASE)
LIVE_CHAT_POPOUT_RE = re.compile(r"^https?://chzzk\.naver\.com/live/[A-Za-z0-9_-]{4,64}/chat(?:[/?#].*)?$", re.IGNORECASE)
MAX_LIVE_SLOTS = 3
LIVE_1080P_MODES = ("auto", "ua_spoof", "m3u8_rewrite", "off")


def _normalize_live_1080p_mode(mode: Any) -> str:
    val = str(mode or "").strip().lower()
    return val if val in LIVE_1080P_MODES else "auto"


def build_macos_ua_override_params(browser_version: str = "") -> dict[str, Any]:
    """Build synchronized macOS Chrome User-Agent & Client Hints CDP override params."""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)\.(\d+)", str(browser_version or ""))
    full_ver = m.group(0) if m else "131.0.0.0"
    major = m.group(1) if m else "131"
    ua = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )
    return {
        "userAgent": ua,
        "acceptLanguage": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        "platform": "MacIntel",
        "userAgentMetadata": {
            "brands": [
                {"brand": "Chromium", "version": major},
                {"brand": "Google Chrome", "version": major},
                {"brand": "Not_A Brand", "version": "24"},
            ],
            "fullVersionList": [
                {"brand": "Chromium", "version": full_ver},
                {"brand": "Google Chrome", "version": full_ver},
                {"brand": "Not_A Brand", "version": "24.0.0.0"},
            ],
            "platform": "macOS",
            "platformVersion": "14.6.1",
            "architecture": "arm",
            "model": "",
            "mobile": False,
            "bitness": "64",
            "wow64": False,
        },
    }


def build_1080p_config_js(mode: str = "auto", fallback_active: bool = False) -> str:
    """Build JS snippet syncing the live-slot 1080p playback mode into the page."""
    norm = _normalize_live_1080p_mode(mode)
    rewrite_active = norm == "m3u8_rewrite" or (norm == "auto" and bool(fallback_active))
    payload = json.dumps({"mode": norm, "rewriteActive": rewrite_active})
    return (
        f"window.__chzzk1080pBoot = {payload};"
        f"if (typeof window.__chzzkSet1080pConfig === 'function') window.__chzzkSet1080pConfig({payload});"
    )


def extract_live_channel_id(url: str) -> str | None:
    """Return channelId when url points to a CHZZK live page (excluding /chat popouts), else None."""
    candidate = str(url or "").strip()
    if not candidate or LIVE_CHAT_POPOUT_RE.match(candidate):
        return None
    m = LIVE_URL_RE.match(candidate)
    if not m:
        return None
    cid = m.group(1)
    return cid if CHANNEL_ID_RE.match(cid) else None


LIVE_CHAT_RANKING_CSS = r"""
html[data-chzzk-hide-chat-ranking="1"] aside > div:has(> button[class*="_ranking_button_"]),
html[data-chzzk-hide-chat-ranking="1"] aside > div:has(> strong[class*="_ranking_"]),
html[data-chzzk-hide-chat-ranking="1"] aside > div:has(> div > button[aria-label*="랭킹"]),
html[data-chzzk-hide-chat-ranking="1"] aside#aside-chatting > div:has(button[aria-label*="랭킹"]),
html[data-chzzk-hide-chat-ranking="1"] aside > div[class*="live_chatting_ranking"],
html[data-chzzk-hide-chat-ranking="1"] aside#aside-chatting div:has(> button[class*="_ranking_button_"]),
html[data-chzzk-hide-chat-ranking="1"] aside#aside-chatting div:has(> strong[class*="_ranking_"]) {
  display: none !important;
}
""".strip()

_RANKING_CSS_JSON = json.dumps(LIVE_CHAT_RANKING_CSS)

LIVE_CHAT_POPUP_CSS = r"""
aside#aside-chatting div[class*="_emoticon_"] {
  max-height: calc(100vh - 110px) !important;
}
aside#aside-chatting [role="alertdialog"]:has([class*="_profile_"] [class*="_thumbnail_"]) {
  max-height: calc(100vh - 110px) !important;
}
aside#aside-chatting [role="dialog"] > [role="alertdialog"] {
  max-height: calc(100vh - 16px) !important;
}
""".strip()

_POPUP_CSS_JSON = json.dumps(LIVE_CHAT_POPUP_CSS)

LIVE_INIT_DOCUMENT_JS = (
    r"""
(() => {
  const rankCss = __RANK_CSS__;
  const popupCss = __POPUP_CSS__;
  const isChzzk = location.hostname === 'chzzk.naver.com' || location.hostname.endsWith('.chzzk.naver.com');
  try {
    if (isChzzk) {
      localStorage.setItem('cleanbot', 'false');
    }
  } catch {}

  const ensureStyleTag = (id, cssText) => {
    try {
      let styleEl = document.getElementById(id);
      if (!styleEl) {
        styleEl = document.createElement('style');
        styleEl.id = id;
        styleEl.textContent = cssText;
      } else if (styleEl.textContent !== cssText) {
        styleEl.textContent = cssText;
      }
      const target = document.head || document.documentElement;
      if (target && styleEl.parentNode !== target) {
        target.appendChild(styleEl);
      }
    } catch {}
  };

  window.__chzzkEnsureChatRankingStyle = () => ensureStyleTag('chzzk-explorer-chat-ranking-style', rankCss);
  window.__chzzkEnsureChatPopupStyle = () => ensureStyleTag('chzzk-explorer-chat-popup-style', popupCss);

  window.__chzzkSetHideChatRanking = (enabled) => {
    window.__chzzkEnsureChatRankingStyle();
    window.__chzzkEnsureChatPopupStyle();
    try {
      const root = document.documentElement;
      if (root) {
        if (enabled) {
          root.dataset.chzzkHideChatRanking = '1';
        } else {
          delete root.dataset.chzzkHideChatRanking;
        }
      }
    } catch {}
    try {
      if (isChzzk) {
        localStorage.setItem('__chzzk_explorer_hide_chat_ranking', enabled ? '1' : '0');
      }
    } catch {}
  };

  if (isChzzk) {
    window.__chzzkEnsureChatPopupStyle();

    // --- 1080p playback config & safe master-aware 480p->1080p .m3u8 rewrite (Option 2-B / Auto Fallback) ---
    const validModes = { auto: 1, ua_spoof: 1, m3u8_rewrite: 1, off: 1 };
    const bootCfg = (window.__chzzk1080pBoot && typeof window.__chzzk1080pBoot === 'object')
      ? window.__chzzk1080pBoot
      : null;
    let storedMode = 'auto';
    try {
      const saved = localStorage.getItem('__chzzk_explorer_1080p_mode');
      if (saved && validModes[saved]) storedMode = saved;
    } catch {}
    const initMode = (bootCfg && validModes[bootCfg.mode]) ? bootCfg.mode : storedMode;
    const initRewrite = initMode === 'm3u8_rewrite' || (initMode === 'auto' && Boolean(bootCfg?.rewriteActive));

    const st1080 = {
      mode: initMode,
      rewriteActive: initRewrite,
      fallbackTriggered: initMode === 'auto' && initRewrite,
      lastChannelPath: String(location.pathname || ''),
      masterSaw1080p: null,
      master1080pUrl: '',
      rewriteDisabledForStream: false,
      rewriteCount: 0,
    };
    window.__chzzk1080pState = st1080;

    const resetStreamCacheIfChannelChanged = () => {
      const curPath = String(location.pathname || '');
      if (curPath !== st1080.lastChannelPath) {
        st1080.lastChannelPath = curPath;
        st1080.masterSaw1080p = null;
        st1080.master1080pUrl = '';
        st1080.rewriteDisabledForStream = false;
        if (st1080.mode === 'auto') {
          st1080.rewriteActive = false;
          st1080.fallbackTriggered = false;
        }
      }
    };

    window.__chzzkSet1080pConfig = (cfg) => {
      if (!cfg || typeof cfg !== 'object') return;
      const nextMode = validModes[cfg.mode] ? cfg.mode : st1080.mode;
      st1080.mode = nextMode;
      st1080.rewriteActive = nextMode === 'm3u8_rewrite' || (nextMode === 'auto' && Boolean(cfg.rewriteActive));
      if (nextMode !== 'auto') {
        st1080.fallbackTriggered = false;
      } else if (cfg.rewriteActive) {
        st1080.fallbackTriggered = true;
      }
      st1080.rewriteDisabledForStream = false;
      try {
        localStorage.setItem('__chzzk_explorer_1080p_mode', nextMode);
      } catch {}
    };

    window.__chzzkActivate1080pFallback = (reason = '') => {
      if (st1080.mode !== 'auto' || st1080.fallbackTriggered) return false;
      st1080.fallbackTriggered = true;
      st1080.rewriteActive = true;
      st1080.rewriteDisabledForStream = false;
      const m = String(location.pathname || '').match(/^\/live\/([A-Za-z0-9_-]{4,64})/);
      try {
        window.chrome?.webview?.postMessage(JSON.stringify({
          type: 'chzzk_1080p_fallback',
          channelId: m ? m[1] : '',
          reason: String(reason || ''),
        }));
      } catch {}
      return true;
    };

    const isChzzkStreamUrl = (rawUrl) => {
      if (typeof rawUrl !== 'string' || !rawUrl) return false;
      try {
        const u = new URL(rawUrl, location.href);
        const host = (u.hostname || '').toLowerCase();
        const cdnHost =
          host.endsWith('.pstatic.net') ||
          host.endsWith('.akamaized.net') ||
          host.endsWith('.gscdn.net') ||
          host.endsWith('.navercdn.com') ||
          host.endsWith('.naver.com');
        return cdnHost && /\.m3u8$/i.test(u.pathname);
      } catch {
        return false;
      }
    };

    const rewrite480pM3u8Url = (rawUrl) => {
      if (!isChzzkStreamUrl(rawUrl)) return null;
      try {
        const u = new URL(rawUrl, location.href);
        const segs = u.pathname.split('/');
        let changed = false;
        const nextSegs = segs.map((seg) => {
          if (seg.includes('=')) return seg;
          const replaced = seg.replace(/(^|[_-])480p(?=[_.-]|$)/gi, '$11080p');
          if (replaced !== seg) changed = true;
          return replaced;
        });
        if (!changed) return null;
        u.pathname = nextSegs.join('/');
        return u.toString();
      } catch {
        return null;
      }
    };

    const inspectMasterPlaylist = (baseUrl, text) => {
      if (typeof text !== 'string' || !text.includes('#EXT-X-STREAM-INF')) return;
      resetStreamCacheIfChannelChanged();
      const lines = text.split(/\r?\n/);
      let found1080 = false;
      let resolved1080 = '';
      for (let i = 0; i < lines.length; i += 1) {
        const line = lines[i].trim();
        if (!line.startsWith('#EXT-X-STREAM-INF:')) continue;
        let uriLine = '';
        for (let j = i + 1; j < lines.length; j += 1) {
          const cand = lines[j].trim();
          if (cand && !cand.startsWith('#')) {
            uriLine = cand;
            break;
          }
        }
        const is1080 = /RESOLUTION=\d+x1080\b/i.test(line) || /(^|[\/_-])1080p(?=[\/_.-]|$)/i.test(uriLine);
        if (is1080) {
          found1080 = true;
          if (uriLine && !resolved1080) {
            try {
              resolved1080 = new URL(uriLine, baseUrl).toString();
            } catch {}
          }
          break;
        }
      }
      st1080.masterSaw1080p = found1080;
      st1080.master1080pUrl = resolved1080;
    };

    const resolve1080pTarget = (rawUrl) => {
      resetStreamCacheIfChannelChanged();
      if (!st1080.rewriteActive || st1080.rewriteDisabledForStream) return null;
      if (st1080.masterSaw1080p === false) return null;
      const rewritten = rewrite480pM3u8Url(rawUrl);
      if (!rewritten) return null;
      return st1080.master1080pUrl || rewritten;
    };

    if (!window.__chzzk1080pHookInstalled) {
      window.__chzzk1080pHookInstalled = true;

      if (typeof window.fetch === 'function') {
        const origFetch = window.fetch.bind(window);
        window.fetch = function(input, init) {
          const isReq = typeof Request === 'function' && input instanceof Request;
          const rawUrl = typeof input === 'string'
            ? input
            : (input instanceof URL ? input.toString() : (isReq ? input.url : ''));
          const method = String((init && init.method) || (isReq && input.method) || 'GET').toUpperCase();
          if (method === 'GET' && isChzzkStreamUrl(rawUrl)) {
            const targetUrl = resolve1080pTarget(rawUrl);
            if (targetUrl) {
              const targetInput = isReq ? new Request(targetUrl, input) : targetUrl;
              return origFetch(targetInput, init).then((resp) => {
                if (resp && (resp.status === 403 || resp.status === 404)) {
                  st1080.rewriteDisabledForStream = true;
                  return origFetch(input, init);
                }
                st1080.rewriteCount += 1;
                return resp;
              }).catch(() => {
                st1080.rewriteDisabledForStream = true;
                return origFetch(input, init);
              });
            }
            if (st1080.mode !== 'off') {
              return origFetch(input, init).then((resp) => {
                try {
                  if (resp && resp.ok) {
                    resp.clone().text().then((txt) => inspectMasterPlaylist(resp.url || rawUrl, txt)).catch(() => {});
                  }
                } catch {}
                return resp;
              });
            }
          }
          return origFetch(input, init);
        };
      }

      if (typeof XMLHttpRequest === 'function' && XMLHttpRequest.prototype) {
        const origOpen = XMLHttpRequest.prototype.open;
        const origSend = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.open = function(method, url, ...rest) {
          this.__chzzkMethod = String(method || 'GET').toUpperCase();
          this.__chzzkUrl = typeof url === 'string' ? url : (url ? String(url) : '');
          this.__chzzkRewritten = false;
          let finalUrl = url;
          if (this.__chzzkMethod === 'GET' && isChzzkStreamUrl(this.__chzzkUrl)) {
            const targetUrl = resolve1080pTarget(this.__chzzkUrl);
            if (targetUrl) {
              finalUrl = targetUrl;
              this.__chzzkRewritten = true;
              st1080.rewriteCount += 1;
            }
          }
          return origOpen.call(this, method, finalUrl, ...rest);
        };
        XMLHttpRequest.prototype.send = function(...args) {
          if (this.__chzzkMethod === 'GET' && isChzzkStreamUrl(this.__chzzkUrl)) {
            this.addEventListener('loadend', () => {
              try {
                if (this.__chzzkRewritten && (this.status === 403 || this.status === 404)) {
                  st1080.rewriteDisabledForStream = true;
                  return;
                }
                if (
                  !this.__chzzkRewritten &&
                  this.status >= 200 &&
                  this.status < 300 &&
                  (this.responseType === '' || this.responseType === 'text') &&
                  typeof this.responseText === 'string'
                ) {
                  inspectMasterPlaylist(this.responseURL || this.__chzzkUrl, this.responseText);
                }
              } catch {}
            }, { once: true });
          }
          return origSend.apply(this, args);
        };
      }
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      if (typeof window.__chzzkEnsureChatRankingStyle === 'function') {
        window.__chzzkEnsureChatRankingStyle();
      }
      if (isChzzk && typeof window.__chzzkEnsureChatPopupStyle === 'function') {
        window.__chzzkEnsureChatPopupStyle();
      }
    }, { once: true });
  }

  try {
    if (isChzzk && localStorage.getItem('__chzzk_explorer_hide_chat_ranking') === '1') {
      window.__chzzkSetHideChatRanking(true);
    }
  } catch {}
})();
""".replace("__RANK_CSS__", _RANKING_CSS_JSON).replace("__POPUP_CSS__", _POPUP_CSS_JSON)
)


def build_hide_chat_ranking_js(enabled: bool) -> str:
    """Build self-contained JS to install/toggle the CHZZK chat ranking hiding rule and popup sizing CSS immediately."""
    flag = "true" if bool(enabled) else "false"
    return (
        """
(() => {
  const rankCss = __RANK_CSS__;
  const popupCss = __POPUP_CSS__;
  const isChzzk = location.hostname === 'chzzk.naver.com' || location.hostname.endsWith('.chzzk.naver.com');
  const ensureStyleTag = (id, cssText) => {
    try {
      let styleEl = document.getElementById(id);
      if (!styleEl) {
        styleEl = document.createElement('style');
        styleEl.id = id;
        styleEl.textContent = cssText;
      } else if (styleEl.textContent !== cssText) {
        styleEl.textContent = cssText;
      }
      const target = document.head || document.documentElement;
      if (target && styleEl.parentNode !== target) {
        target.appendChild(styleEl);
      }
    } catch {}
  };
  if (typeof window.__chzzkEnsureChatRankingStyle !== 'function') {
    window.__chzzkEnsureChatRankingStyle = () => ensureStyleTag('chzzk-explorer-chat-ranking-style', rankCss);
  }
  if (typeof window.__chzzkEnsureChatPopupStyle !== 'function') {
    window.__chzzkEnsureChatPopupStyle = () => ensureStyleTag('chzzk-explorer-chat-popup-style', popupCss);
  }
  if (typeof window.__chzzkSetHideChatRanking !== 'function') {
    window.__chzzkSetHideChatRanking = (flag) => {
      window.__chzzkEnsureChatRankingStyle();
      window.__chzzkEnsureChatPopupStyle();
      try {
        const root = document.documentElement;
        if (root) {
          if (flag) {
            root.dataset.chzzkHideChatRanking = '1';
          } else {
            delete root.dataset.chzzkHideChatRanking;
          }
        }
      } catch {}
      try {
        if (isChzzk) {
          localStorage.setItem('__chzzk_explorer_hide_chat_ranking', flag ? '1' : '0');
        }
      } catch {}
    };
  }
  window.__chzzkEnsureChatPopupStyle();
  window.__chzzkSetHideChatRanking(__FLAG__);
})();
""".replace("__RANK_CSS__", _RANKING_CSS_JSON)
        .replace("__POPUP_CSS__", _POPUP_CSS_JSON)
        .replace("__FLAG__", flag)
    )


def build_auto_setup_js(
    min_run_ms: int = 0,
    live_1080p_mode: str | None = None,
    fallback_active: bool = False,
) -> str:
    """Build LIVE_AUTO_SETUP_JS configured with optional SPA delay and 1080p mode sync."""
    ms = max(0, int(min_run_ms))
    prefix = f"window.__chzzkAutoLiveMinRunMs = {ms};\n"
    if live_1080p_mode is not None:
        prefix += f"{build_1080p_config_js(live_1080p_mode, fallback_active)}\n"
    return f"{prefix}{LIVE_AUTO_SETUP_JS}"

LIVE_AUTO_SETUP_JS = r"""
(() => {
  try { localStorage.setItem('cleanbot', 'false'); } catch {}

  const isVisible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };

  const normText = (el) =>
    ((el.getAttribute('aria-label') || '') + ' ' + (el.innerText || el.textContent || '')).replace(/\s+/g, '');

  const isNormalQualityButtonEl = (el) => {
    const btn = el && typeof el.closest === 'function' ? el.closest('button') : el;
    if (!btn) return false;
    const t = (btn.textContent || '').replace(/\s+/g, '');
    const tLow = t.toLowerCase();
    return Boolean(
      t.includes('설치없이일반화질시청') ||
      (t.includes('설치없이') && t.includes('일반화질')) ||
      (tLow.includes('without') && tLow.includes('install')) ||
      tLow.includes('standardquality') ||
      tLow.includes('normalquality') ||
      tLow.includes('watchinstandard') ||
      tLow.includes('watchinnormal')
    );
  };

  const findNormalQualityBtn = () => {
    const scopeBtns = document.querySelectorAll(
      'main button, [class*="_dimmed_"] button, [class*="_layer_"] button, [class*="_player_"] button, #live_player_layout button, .pzp button, [class*="live_information"] button, [role="dialog"] button'
    );
    for (let i = 0; i < scopeBtns.length; i++) {
      const b = scopeBtns[i];
      if (isNormalQualityButtonEl(b) && isVisible(b)) return b;
    }
    return null;
  };

  const isAdOrPreviewVideo = (v) =>
    Boolean(v.closest('#midAdPlayerWrapper, [id*="AdPlayer"], [class*="preview"], [class*="hover"]'));

  const findMainLiveVideo = () => {
    const quick = document.querySelector('#live_player_layout video, .pzp-pc__video video, .pzp video');
    if (quick && !isAdOrPreviewVideo(quick) && quick.readyState >= 1) {
      return quick;
    }
    const pzpVideos = Array.from(
      document.querySelectorAll('#live_player_layout video, .pzp-pc__video video, .pzp video')
    ).filter((v) => !isAdOrPreviewVideo(v) && isVisible(v));
    if (pzpVideos.length > 0) return pzpVideos[0];
    const largeVideos = Array.from(document.querySelectorAll('video')).filter((v) => {
      if (isAdOrPreviewVideo(v)) return false;
      const r = v.getBoundingClientRect();
      return r.width >= 200 && r.height >= 100;
    });
    return largeVideos[0] || null;
  };

  const prevState = window.__chzzkAutoLiveState || {};
  const existingRebroadcastCount = Number(prevState.rebroadcastTriggers || 0);

  window.__chzzkRunAutoLiveSetup = (opts = {}) => {
    const token = Date.now() + '_' + Math.random();
    window.__chzzkAutoLiveToken = token;
    window.__chzzkAutoLiveState = {
      normalClicked: false,
      normalClicks: 0,
      wideClicks: 0,
      unmuteClicks: 0,
      stoppedReason: '',
      rebroadcastTriggers: Number(window.__chzzkAutoLiveState?.rebroadcastTriggers || existingRebroadcastCount || 0) +
        (opts.isRebroadcast ? 1 : 0),
    };

    let userInteracted = false;
    let stableSince = 0;
    let lastNormalTs = 0;
    let lastWideTs = 0;
    let lastUnmuteTs = 0;
    let lastPlayTs = 0;
    let playAttempts = 0;
    const startedAt = Date.now();
    const minRunMs = Number(opts.minRunMs ?? window.__chzzkAutoLiveMinRunMs ?? 0);
    let timer = null;
    let observer = null;
    let observeTimer = null;

    const stop = (reason) => {
      if (timer) { clearInterval(timer); timer = null; }
      if (observeTimer) { clearTimeout(observeTimer); observeTimer = null; }
      if (observer) { observer.disconnect(); observer = null; }
      document.removeEventListener('pointerdown', onUserInput, true);
      document.removeEventListener('keydown', onUserInput, true);
      if (window.__chzzkAutoLiveState) {
        window.__chzzkAutoLiveState.stoppedReason = reason;
      }
    };

    const onUserInput = (ev) => {
      if (ev && ev.isTrusted) {
        if (Date.now() - startedAt < 250) return;
        if (ev.type === 'pointerdown' && isNormalQualityButtonEl(ev.target)) {
          return;
        }
        userInteracted = true;
        stop('user_interacted');
      }
    };
    document.addEventListener('pointerdown', onUserInput, true);
    document.addEventListener('keydown', onUserInput, true);

    const tick = () => {
      if (window.__chzzkAutoLiveToken !== token) { stop('superseded'); return; }
      if (userInteracted) { stop('user_interacted'); return; }
      const now = Date.now();
      if (now - startedAt > 45000) { stop('timeout'); return; }

      // 1. Click "설치없이 일반 화질 시청" (or English equivalent) if visible (allow bounded retries during React hydration)
      const normalBtn = findNormalQualityBtn();
      const normalPromptVisible = Boolean(normalBtn);
      if (normalBtn && (window.__chzzkAutoLiveState.normalClicks || 0) < 4 && now - lastNormalTs >= 1000) {
        if (typeof window.__chzzkActivate1080pFallback === 'function') {
          window.__chzzkActivate1080pFallback('normal_quality_prompt');
        }
        normalBtn.click();
        window.__chzzkAutoLiveState.normalClicked = true;
        window.__chzzkAutoLiveState.normalClicks = (window.__chzzkAutoLiveState.normalClicks || 0) + 1;
        lastNormalTs = now;
        stableSince = 0;
        return;
      }

      const activeVideo = findMainLiveVideo();

      // 2. Unmute player if muted (either saved muted setting or autoplay fallback)
      const volBtn = document.querySelector('button.pzp-pc-volume-button, button.pzp-volume-button');
      const volLabel = volBtn ? normText(volBtn) : '';
      const volLabelLow = volLabel.toLowerCase();
      const btnSaysUnmute =
        volLabel.includes('음소거해제') ||
        volLabel.includes('소리켜기') ||
        volLabelLow.includes('unmute');
      const isMuted = Boolean(btnSaysUnmute || (activeVideo && activeVideo.muted));

      if (isMuted && now - lastUnmuteTs >= 300 && window.__chzzkAutoLiveState.unmuteClicks < 12) {
        stableSince = 0;
        lastUnmuteTs = now;
        window.__chzzkAutoLiveState.unmuteClicks += 1;
        if (btnSaysUnmute && volBtn) {
          volBtn.click();
        } else if (activeVideo && activeVideo.muted) {
          activeVideo.muted = false;
        }
        if (activeVideo && activeVideo.volume === 0) {
          activeVideo.volume = 0.5;
        }
        if (activeVideo && activeVideo.paused) {
          activeVideo.play().catch(() => {});
        }
        return;
      }

      // 2b. Resume playback if main live video stalled in paused state (e.g. autoplay policy after navigation)
      if (activeVideo && activeVideo.paused && now - lastPlayTs >= 600 && playAttempts < 8) {
        lastPlayTs = now;
        playAttempts += 1;
        stableSince = 0;
        const playBtn = document.querySelector('button.pzp-pc-playback-switch, button.pzp-playback-switch');
        const playLabel = playBtn ? normText(playBtn).toLowerCase() : '';
        if (playBtn && isVisible(playBtn) && (playLabel.includes('재생') || playLabel.includes('play'))) {
          playBtn.click();
        }
        const playPromise = activeVideo.play();
        if (playPromise && typeof playPromise.catch === 'function') {
          playPromise.catch(() => {
            try {
              activeVideo.muted = true;
              activeVideo.play().catch(() => {});
            } catch {}
          });
        }
      }

      // 3. Switch to "넓은 화면" (Wide) mode once video readyState >= 2
      let isWide = false;
      if (activeVideo && activeVideo.readyState >= 2) {
        const headerEl = document.querySelector('header');
        const headerHidden = Boolean(!headerEl || !isVisible(headerEl));
        const wideBtn =
          document.querySelector('button.pzp-pc-viewmode-button, button.pzp-viewmode-button') ||
          Array.from(document.querySelectorAll('button')).find((b) => {
            if (!isVisible(b)) return false;
            const t = normText(b);
            const tLow = t.toLowerCase();
            return (
              t.includes('넓은화면') ||
              t.includes('좁은화면') ||
              tLow.includes('wide') ||
              tLow.includes('narrow') ||
              tLow.includes('defaultview') ||
              tLow.includes('theater')
            );
          });
        if (wideBtn && isVisible(wideBtn)) {
          const label = normText(wideBtn);
          const labelLow = label.toLowerCase();
          const ariaLow = (wideBtn.getAttribute('aria-label') || '').replace(/\s+/g, '').toLowerCase();
          const isNotWideBtn =
            label.includes('넓은화면') ||
            ariaLow === 'wide' ||
            (labelLow.includes('wide') &&
              !labelLow.includes('exitwide') &&
              !labelLow.includes('narrow') &&
              !labelLow.includes('default') &&
              !labelLow.includes('normal')) ||
            labelLow.includes('widescreen') ||
            labelLow.includes('wideview') ||
            labelLow.includes('theater');
          const isWideState =
            !isNotWideBtn &&
            (headerHidden ||
              label.includes('좁은화면') ||
              label.includes('기본화면') ||
              labelLow.includes('narrow') ||
              labelLow.includes('default') ||
              labelLow.includes('normal') ||
              labelLow.includes('exitwide'));
          if (isWideState) {
            isWide = true;
          } else if (isNotWideBtn && now - lastWideTs >= 450 && window.__chzzkAutoLiveState.wideClicks < 6) {
            wideBtn.click();
            window.__chzzkAutoLiveState.wideClicks += 1;
            lastWideTs = now;
            stableSince = 0;
          }
        }
      }

      if (
        !normalPromptVisible &&
        isWide &&
        activeVideo &&
        !activeVideo.muted &&
        !activeVideo.paused &&
        activeVideo.readyState >= 2 &&
        !btnSaysUnmute
      ) {
        if (!stableSince) stableSince = now;
        if (now - startedAt >= minRunMs && now - stableSince >= 1500) {
          stop('completed');
        }
      } else {
        stableSince = 0;
      }
    };

    const scheduleTick = () => {
      if (observeTimer) return;
      observeTimer = setTimeout(() => {
        observeTimer = null;
        tick();
      }, 150);
    };
    observer = new MutationObserver(scheduleTick);
    const autoTarget = document.querySelector('#live_player_layout, main') || document.documentElement;
    if (autoTarget) {
      observer.observe(autoTarget, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ['aria-label', 'class'],
      });
    }
    timer = setInterval(tick, 250);
    tick();
  };

  window.__chzzkRunAutoLiveSetup({ minRunMs: Number(window.__chzzkAutoLiveMinRunMs || 0) });

  // Persistent rebroadcast watcher: re-applies live settings if a stream ends and restarts on the same /live/<id> URL
  const watcherToken = Date.now() + '_' + Math.random();
  window.__chzzkRebroadcastWatcherToken = watcherToken;
  if (window.__chzzkRebroadcastTimer) {
    clearInterval(window.__chzzkRebroadcastTimer);
    window.__chzzkRebroadcastTimer = null;
  }
  let offlineTicks = 0;
  let wasOffline = false;
  let lastVideoEl = findMainLiveVideo();
  let lastTriggeredAt = 0;

  window.__chzzkRebroadcastTimer = setInterval(() => {
    if (window.__chzzkRebroadcastWatcherToken !== watcherToken) {
      if (window.__chzzkRebroadcastTimer) {
        clearInterval(window.__chzzkRebroadcastTimer);
        window.__chzzkRebroadcastTimer = null;
      }
      return;
    }
    if (!/^\/live\/[A-Za-z0-9_-]{4,64}(?:\/)?$/.test(String(window.location.pathname || ''))) {
      return;
    }
    if (document.hidden) {
      return;
    }
    const autoState = window.__chzzkAutoLiveState;
    if (!autoState || !autoState.stoppedReason) {
      return;
    }

    // Fast path during healthy active playback: avoid button DOM queries and reflows
    if (
      lastVideoEl &&
      lastVideoEl.isConnected &&
      !lastVideoEl.ended &&
      lastVideoEl.readyState >= 2 &&
      !lastVideoEl.paused
    ) {
      offlineTicks = 0;
      return;
    }

    const normalBtn = findNormalQualityBtn();
    const mainVideo = findMainLiveVideo();
    if (!normalBtn && (!mainVideo || mainVideo.ended || mainVideo.readyState === 0)) {
      offlineTicks += 1;
      if (offlineTicks >= 2) {
        wasOffline = true;
      }
    } else {
      offlineTicks = 0;
    }

    const replacedVideo = Boolean(lastVideoEl && !lastVideoEl.isConnected && mainVideo && mainVideo !== lastVideoEl);
    if (mainVideo) {
      lastVideoEl = mainVideo;
    } else if (wasOffline) {
      lastVideoEl = null;
    }

    const now = Date.now();
    if (now - lastTriggeredAt < 5000) return;

    const shouldReapply = Boolean(normalBtn) || (wasOffline && Boolean(mainVideo)) || replacedVideo;
    if (!shouldReapply) return;

    wasOffline = false;
    offlineTicks = 0;
    lastTriggeredAt = now;
    try {
      const hideFlag = document.documentElement?.dataset?.chzzkHideChatRanking === '1';
      if (typeof window.__chzzkSetHideChatRanking === 'function') {
        window.__chzzkSetHideChatRanking(hideFlag);
      }
    } catch {}
    window.__chzzkRunAutoLiveSetup({ minRunMs: 0, isRebroadcast: true });
  }, 3000);
})();
"""

_INSPECT_PLAYER_JS = r"""
(() => {
  const videos = Array.from(
    document.querySelectorAll('#live_player_layout video, .pzp-pc__video video, .pzp video, video')
  ).filter((v) => !v.closest('#midAdPlayerWrapper, [id*="AdPlayer"]') && v.getBoundingClientRect().width > 0);
  const v = videos[0] || null;
  const vb = document.querySelector('button.pzp-pc-volume-button, button.pzp-volume-button');
  const wide = document.querySelector('button.pzp-pc-viewmode-button, button.pzp-viewmode-button');
  const header = document.querySelector('header');
  const rBtn = document.querySelector(
    'aside > div > button[class*="_ranking_button_"], aside > div > strong[class*="_ranking_"], div > button[class*="_ranking_button_"], div > strong[class*="_ranking_"]'
  );
  const rBox = rBtn ? rBtn.parentElement : null;
  return JSON.stringify({
    url: String(window.location.href || ''),
    auto: window.__chzzkAutoLiveState || null,
    rebroadcastWatcherActive: Boolean(window.__chzzkRebroadcastWatcherToken),
    rebroadcastTriggers: Number(window.__chzzkAutoLiveState?.rebroadcastTriggers || 0),
    follow: window.__chzzkDetectedFollow || null,
    latency: window.__chzzkLatencyState || null,
    audioPan: window.__chzzkAudioPanState || null,
    playback1080p: window.__chzzk1080pState || null,
    cleanbot: (() => { try { return localStorage.getItem('cleanbot'); } catch { return null; } })(),
    hideChatRankingAttr: String(document.documentElement?.dataset?.chzzkHideChatRanking || ''),
    hideChatRankingStylePresent: Boolean(document.getElementById('chzzk-explorer-chat-ranking-style')),
    chatPopupStylePresent: Boolean(document.getElementById('chzzk-explorer-chat-popup-style')),
    chatRankingHeight: rBox ? Math.round(rBox.getBoundingClientRect().height) : -1,
    video: v ? {
      muted: Boolean(v.muted),
      volume: v.volume,
      paused: Boolean(v.paused),
      readyState: v.readyState,
      playbackRate: Number((v.playbackRate || 1).toFixed(2)),
    } : null,
    vbAria: vb ? (vb.getAttribute('aria-label') || '') : '',
    wideAria: wide ? (wide.getAttribute('aria-label') || '') : '',
    headerVis: Boolean(header && header.getBoundingClientRect().height > 0),
  });
})()
"""

LIVE_FOLLOW_DETECT_JS = r"""
(() => {
  const m = String(window.location.pathname || '').match(/^\/live\/([A-Za-z0-9_-]{4,64})/);
  if (!m) return;
  const channelId = m[1];
  const token = Date.now() + '_' + Math.random();
  window.__chzzkFollowDetectToken = token;
  window.__chzzkDetectedFollow = null;

  let lastReportedFollow = null;
  let lastReportedNotify = null;
  let apiResolved = false;
  let timer = null;
  let observer = null;
  let obsTimer = null;
  let clickSyncTimer = null;
  const startedAt = Date.now();
  const apiHeaders = {
    'Front-Client-Platform-Type': 'PC',
    'Front-Client-Product-Type': 'web',
  };

  const cleanup = () => {
    if (timer) { clearInterval(timer); timer = null; }
    if (obsTimer) { clearTimeout(obsTimer); obsTimer = null; }
    if (clickSyncTimer) { clearTimeout(clickSyncTimer); clickSyncTimer = null; }
    if (observer) { observer.disconnect(); observer = null; }
    document.removeEventListener('click', onDocClick, true);
  };

  const extractFollowingFlag = (val) => {
    if (typeof val === 'boolean') return val;
    if (!val || typeof val !== 'object') return null;
    if (val.following !== undefined) {
      const inner = extractFollowingFlag(val.following);
      if (typeof inner === 'boolean') return inner;
    }
    if (val.personalData && typeof val.personalData === 'object') {
      const inner = extractFollowingFlag(val.personalData.following);
      if (typeof inner === 'boolean') return inner;
    }
    if (val.channel && typeof val.channel === 'object') {
      const inner = extractFollowingFlag(val.channel);
      if (typeof inner === 'boolean') return inner;
    }
    return null;
  };

  const extractNotificationFlag = (val) => {
    if (!val || typeof val !== 'object') return null;
    if (typeof val.notification === 'boolean') return val.notification;
    if (val.following && typeof val.following === 'object') {
      const inner = extractNotificationFlag(val.following);
      if (typeof inner === 'boolean') return inner;
    }
    if (val.personalData && typeof val.personalData === 'object') {
      const inner = extractNotificationFlag(val.personalData);
      if (typeof inner === 'boolean') return inner;
    }
    if (val.channel && typeof val.channel === 'object') {
      const inner = extractNotificationFlag(val.channel);
      if (typeof inner === 'boolean') return inner;
    }
    return null;
  };

  const reportFollow = (following, source, notification = null) => {
    if (window.__chzzkFollowDetectToken !== token) return;
    if (typeof following !== 'boolean') return;
    const isDomSource = source === 'dom';
    const finalNotify = following === false
      ? false
      : (typeof notification === 'boolean'
          ? ((isDomSource && apiResolved && typeof lastReportedNotify === 'boolean') ? lastReportedNotify : notification)
          : lastReportedNotify);
    if (lastReportedFollow === following && lastReportedNotify === finalNotify) return;
    lastReportedFollow = following;
    lastReportedNotify = finalNotify;
    window.__chzzkDetectedFollow = { channelId, following, notification: finalNotify, source };
    try {
      window.chrome?.webview?.postMessage(JSON.stringify({
        type: 'chzzk_follow_status',
        channelId,
        following,
        notification: finalNotify,
        source,
      }));
    } catch {}
  };

  window.__chzzkSyncNotifFromApp = (cid, enabled) => {
    if (window.__chzzkFollowDetectToken !== token) return;
    if (cid === channelId && typeof enabled === 'boolean') {
      lastReportedNotify = enabled;
      if (window.__chzzkDetectedFollow && window.__chzzkDetectedFollow.channelId === cid) {
        window.__chzzkDetectedFollow.notification = enabled;
      }
    }
  };

  const extractEntriesFromPayload = (payload) => {
    const content = payload && payload.content;
    if (!content || typeof content !== 'object') return [];
    const rows = Array.isArray(content.followingList)
      ? content.followingList
      : (Array.isArray(content.data) ? content.data : (Array.isArray(content.list) ? content.list : []));
    const out = [];
    for (const entry of rows) {
      if (!entry || typeof entry !== 'object') continue;
      const nested = entry.channel || entry.streamer || entry;
      const cid = String(entry.channelId || nested.channelId || '').trim();
      if (cid) {
        out.push({ cid, notif: extractNotificationFlag(entry) });
      }
    }
    return out;
  };

  const syncAllFollowedChannelsOnce = async () => {
    if (window.__chzzkFollowListSyncedOnce) return;
    window.__chzzkFollowListSyncedOnce = true;
    const seen = new Set();
    const collected = [];
    const notificationMap = {};
    const addEntries = (entries) => {
      for (const item of entries) {
        if (!item || !item.cid) continue;
        if (typeof item.notif === 'boolean') {
          notificationMap[item.cid] = item.notif;
        }
        if (!seen.has(item.cid)) {
          seen.add(item.cid);
          collected.push(item.cid);
        }
      }
    };
    try {
      for (let page = 0; page < 10; page += 1) {
        const res = await fetch(
          `https://api.chzzk.naver.com/service/v1/channels/followings?page=${page}&size=500&sortType=FOLLOW`,
          { credentials: 'include', headers: apiHeaders }
        );
        if (!res.ok) break;
        const payload = await res.json().catch(() => null);
        const entries = extractEntriesFromPayload(payload);
        const beforeSize = seen.size;
        addEntries(entries);
        const content = payload && payload.content ? payload.content : {};
        const totalCount = typeof content.totalCount === 'number' ? content.totalCount : null;
        const totalPage = typeof content.totalPage === 'number'
          ? content.totalPage
          : (typeof content.totalPages === 'number' ? content.totalPages : null);
        if (
          entries.length === 0 ||
          seen.size === beforeSize ||
          (totalCount !== null && collected.length >= totalCount) ||
          (totalPage !== null && page + 1 >= totalPage && entries.length < 500) ||
          (totalCount === null && totalPage === null && entries.length < 500)
        ) {
          break;
        }
      }
    } catch {}
    for (const url of [
      'https://api.chzzk.naver.com/service/v1/channels/followings/live',
      'https://api.chzzk.naver.com/service/v1/channels/following-lives?sortType=RECOMMEND',
    ]) {
      try {
        const res = await fetch(url, { credentials: 'include', headers: apiHeaders });
        if (res.ok) {
          const payload = await res.json().catch(() => null);
          addEntries(extractEntriesFromPayload(payload));
        }
      } catch {}
    }
    if (collected.length > 0) {
      try {
        window.chrome?.webview?.postMessage(JSON.stringify({
          type: 'chzzk_followed_list',
          channelIds: collected,
          notificationMap,
        }));
      } catch {}
    }
  };

  const fetchFollowStatusFromApi = async () => {
    try {
      const followRes = await fetch(
        `https://api.chzzk.naver.com/service/v1/channels/${encodeURIComponent(channelId)}/follow`,
        { credentials: 'include', headers: apiHeaders }
      );
      if (window.__chzzkFollowDetectToken !== token) return;
      if (followRes.ok) {
        const fPayload = await followRes.json().catch(() => null);
        const flag = extractFollowingFlag(fPayload?.content);
        if (typeof flag === 'boolean') {
          const notif = flag ? extractNotificationFlag(fPayload?.content) : false;
          apiResolved = true;
          reportFollow(flag, 'webview_follow_api', notif);
          syncAllFollowedChannelsOnce().catch(() => {});
          return;
        }
      }
    } catch {}
    try {
      const chRes = await fetch(
        `https://api.chzzk.naver.com/service/v1/channels/${encodeURIComponent(channelId)}`,
        { credentials: 'include', headers: apiHeaders }
      );
      if (window.__chzzkFollowDetectToken !== token) return;
      if (chRes.ok) {
        const cPayload = await chRes.json().catch(() => null);
        const flag = extractFollowingFlag(cPayload?.content);
        if (typeof flag === 'boolean') {
          const notif = flag ? extractNotificationFlag(cPayload?.content) : false;
          apiResolved = true;
          reportFollow(flag, 'webview_channel_api', notif);
          syncAllFollowedChannelsOnce().catch(() => {});
          return;
        }
      }
    } catch {}
    apiResolved = true;
  };

  const extractDomNotification = (followBtn) => {
    const scope =
      followBtn?.closest('[class*="video_information"], [class*="live_information"], [class*="channel_profile"]') ||
      followBtn?.parentElement?.parentElement ||
      followBtn?.parentElement;
    if (!scope) return null;
    const btns = Array.from(scope.querySelectorAll('button'));
    for (const btn of btns) {
      if (btn === followBtn) continue;
      const raw = ((btn.getAttribute('aria-label') || '') + ' ' + (btn.innerText || btn.textContent || '')).replace(/\s+/g, '');
      const low = raw.toLowerCase();
      const cls = String(btn.className || '').toLowerCase();
      if (!raw.includes('알림') && !cls.includes('notification') && !cls.includes('alarm')) continue;
      if (
        raw.includes('알림끄기') ||
        raw.includes('알림해제') ||
        raw.includes('알림취소') ||
        low.includes('notificationoff') ||
        low.includes('alarmoff') ||
        low.includes('turnoffnotification')
      ) return true;
      if (
        raw.includes('알림받기') ||
        raw.includes('알림켜기') ||
        raw.includes('알림설정') ||
        low.includes('notificationon') ||
        low.includes('alarmon') ||
        low.includes('turnonnotification')
      ) return false;
      const pressed = btn.getAttribute('aria-pressed');
      if (pressed === 'true') return true;
      if (pressed === 'false') return false;
    }
    return null;
  };

  const extractDomFollow = () => {
    const infoRoot =
      document.querySelector('[class*="video_information"], [class*="live_information"], [class*="channel_profile"]') ||
      document.querySelector('main') ||
      document.body;
    if (!infoRoot) return null;

    const candidates = Array.from(infoRoot.querySelectorAll('button')).filter((btn) => {
      if (btn.closest('nav, aside, header, [role="dialog"], [class*="chat"], [class*="modal"]')) return false;
      const txt = (btn.innerText || btn.textContent || '').replace(/\s+/g, '').trim();
      const aria = (btn.getAttribute('aria-label') || '').replace(/\s+/g, '').trim();
      return txt === '팔로잉' || txt === '팔로우' || aria === '팔로잉' || aria === '팔로우';
    });
    if (candidates.length === 0) return null;

    let best = candidates[0];
    let bestScore = -1;
    for (const btn of candidates) {
      let score = 0;
      if (btn.closest('[class*="video_information"], [class*="live_information"], [class*="channel_profile"]')) score += 4;
      const parentText = (btn.parentElement?.innerText || btn.parentElement?.textContent || '').replace(/\s+/g, '');
      if (parentText.includes('팔로워') || parentText.includes('구독') || parentText.includes('알림')) score += 3;
      const cls = String(btn.className || '');
      if (cls.includes('follow')) score += 2;
      if (score > bestScore) {
        bestScore = score;
        best = btn;
      }
    }
    const label = ((best.innerText || best.textContent || '').replace(/\s+/g, '').trim()) ||
      (best.getAttribute('aria-label') || '').replace(/\s+/g, '').trim();
    if (label === '팔로잉') return { following: true, notification: extractDomNotification(best) };
    if (label === '팔로우') return { following: false, notification: false };
    return null;
  };

  const scan = () => {
    if (window.__chzzkFollowDetectToken !== token) { cleanup(); return; }
    const domState = extractDomFollow();
    if (domState && domState.following === true) {
      reportFollow(true, 'dom', domState.notification);
    } else if (domState && domState.following === false) {
      if (lastReportedFollow === true || (lastReportedFollow === null && (apiResolved || Date.now() - startedAt > 3500))) {
        reportFollow(false, 'dom', false);
      }
    }
    if (Date.now() - startedAt > 20000) {
      if (timer) { clearInterval(timer); timer = null; }
      if (observer) { observer.disconnect(); observer = null; }
    }
  };

  function onDocClick(ev) {
    const btn = ev?.target?.closest?.('button');
    if (!btn) return;
    const raw = ((btn.getAttribute('aria-label') || '') + ' ' + (btn.innerText || btn.textContent || '')).replace(/\s+/g, '');
    const cls = String(btn.className || '').toLowerCase();
    if (
      raw.includes('팔로우') ||
      raw.includes('팔로잉') ||
      raw.includes('알림') ||
      cls.includes('follow') ||
      cls.includes('alarm') ||
      cls.includes('notification')
    ) {
      if (clickSyncTimer) clearTimeout(clickSyncTimer);
      clickSyncTimer = setTimeout(() => {
        clickSyncTimer = null;
        fetchFollowStatusFromApi().catch(() => {});
      }, 450);
    }
  }
  document.addEventListener('click', onDocClick, true);

  fetchFollowStatusFromApi();
  const scheduleScan = () => {
    if (obsTimer) return;
    obsTimer = setTimeout(() => {
      obsTimer = null;
      scan();
    }, 200);
  };
  observer = new MutationObserver(scheduleScan);
  const obsTarget =
    document.querySelector('[class*="video_information"], [class*="live_information"], [class*="channel_profile"]') ||
    document.querySelector('main') ||
    document.documentElement;
  if (obsTarget) {
    observer.observe(obsTarget, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['aria-label', 'aria-pressed', 'class'],
    });
  }
  timer = setInterval(scan, 500);
  scan();
})();
"""

LIVE_LATENCY_MONITOR_JS = r"""
(() => {
  const m = String(window.location.pathname || '').match(/^\/live\/([A-Za-z0-9_-]{4,64})/);
  if (!m) return;
  const channelId = m[1];
  const token = Date.now() + '_' + Math.random();
  window.__chzzkLatencyToken = token;
  if (!window.__chzzkLatencyConfig || typeof window.__chzzkLatencyConfig !== 'object') {
    window.__chzzkLatencyConfig = {
      mode: 'instant',
      smoothSpeed: 1.1,
      autoEnabled: false,
      minBufferSec: 2.0,
    };
  }
  window.__chzzkLatencyState = null;

  const startedAt = Date.now();
  let sampleTimer = null;
  let smoothTimer = null;
  let catchingUp = false;
  let smoothStartedAt = 0;
  let smoothTargetSpeed = 1.1;
  let reloadRequestedAt = 0;
  let localClockOffsetMs = null;
  let lastTrackedVideo = null;
  let cachedVideo = null;
  let lastPostedSig = '';
  let lastPostedAt = 0;
  let clockMode = 'compensated';
  let clockModeLocked = false;
  let minDiffComp = Infinity;
  let minDiffRaw = Infinity;
  let clockProbeCount = 0;
  let lastClockOffsetMs = null;
  let pendingJumpSec = null;
  let bufferBackoffSec = 0;
  let lastActionAt = 0;
  let lastStallAt = 0;
  let lastBackoffAt = 0;
  let lastStableDecayAt = Date.now();
  let lastSoftRefreshAt = 0;
  let warmupUntil = 0;
  let cushionActive = false;
  let microCruiseActive = false;
  let excessBufConsecutive = 0;
  let edgeStuckConsecutive = 0;
  let lastProgTime = null;
  let lastProgAt = Date.now();
  let bufferState = 'normal';
  const latWindow = [];
  const seekHookedVideos = typeof WeakSet === 'function' ? new WeakSet() : null;
  const id3Decoder = typeof TextDecoder === 'function' ? new TextDecoder('utf-8') : null;

  const getBaseMinBufferSec = () => {
    const raw = Number(window.__chzzkLatencyConfig?.minBufferSec);
    if (!Number.isFinite(raw)) return 2.0;
    const clamped = Math.max(1.0, Math.min(4.0, raw));
    return Math.round(clamped * 2) / 2;
  };

  const getSafeBufferSec = () => {
    return Math.min(4.0, Number((getBaseMinBufferSec() + bufferBackoffSec).toFixed(2)));
  };

  const setPlaybackRateSafe = (v, rate) => {
    if (!v) return;
    if (Math.abs((v.playbackRate || 1) - rate) > 0.005) {
      try { v.preservesPitch = true; } catch {}
      try { v.playbackRate = rate; } catch {}
    }
  };

  const resetBufferControlState = () => {
    bufferBackoffSec = 0;
    lastActionAt = 0;
    lastStallAt = 0;
    lastBackoffAt = 0;
    lastStableDecayAt = Date.now();
    lastSoftRefreshAt = 0;
    warmupUntil = 0;
    cushionActive = false;
    microCruiseActive = false;
    excessBufConsecutive = 0;
    edgeStuckConsecutive = 0;
    lastProgTime = null;
    lastProgAt = Date.now();
    bufferState = 'normal';
  };

  const resetClockLatch = () => {
    clockMode = 'compensated';
    clockModeLocked = false;
    minDiffComp = Infinity;
    minDiffRaw = Infinity;
    clockProbeCount = 0;
  };

  const getClockOffsetMs = () => {
    const cfgOff = Number(window.__chzzkLatencyConfig?.serverClockOffsetMs);
    if (Number.isFinite(cfgOff) && Math.abs(cfgOff) < 86400000) {
      return cfgOff;
    }
    if (typeof localClockOffsetMs === 'number' && Number.isFinite(localClockOffsetMs)) {
      return localClockOffsetMs;
    }
    return 0;
  };

  const getServerNowMs = () => Date.now() + getClockOffsetMs();

  // Fallback client-side clock sync if backend offset was not injected yet
  if (
    window.__chzzkLatencyConfig?.serverClockOffsetMs == null &&
    typeof fetch === 'function'
  ) {
    try {
      const t0 = Date.now();
      fetch('https://api.chzzk.naver.com/service/v1/server-time', { cache: 'no-store' })
        .then((r) => (r && r.ok ? r.json() : null))
        .then((d) => {
          const t1 = Date.now();
          const st = Number(d?.serverTimestamp ?? d?.content?.serverTimestamp);
          if (Number.isFinite(st) && st > 1e12) {
            localClockOffsetMs = st - (t0 + t1) * 0.5;
          }
        })
        .catch(() => {});
    } catch {}
  }

  const getActiveVideo = () => {
    if (
      cachedVideo &&
      cachedVideo.isConnected &&
      !cachedVideo.closest('#midAdPlayerWrapper, [id*="AdPlayer"]') &&
      cachedVideo.readyState >= 2
    ) {
      return cachedVideo;
    }
    const all = Array.from(document.querySelectorAll('video')).filter(
      (v) => !v.closest('#midAdPlayerWrapper, [id*="AdPlayer"]')
    );
    if (!all.length) {
      cachedVideo = null;
      return null;
    }
    const scored = all.map((v) => {
      const r = v.getBoundingClientRect();
      const vis = r.width > 0 && r.height > 0 ? 1 : 0;
      const inPzp = v.closest('#live_player_layout, .pzp-pc__video, .pzp') ? 1 : 0;
      const ready = v.readyState >= 2 ? 1 : 0;
      const playing = !v.paused && ready ? 1 : 0;
      const area = Math.max(0, r.width * r.height);
      return { v, score: (inPzp * 1e10) + (vis * 1e9) + (playing * 1e8) + (ready * 1e7) + area };
    });
    scored.sort((a, b) => b.score - a.score);
    cachedVideo = scored[0].v;
    return cachedVideo;
  };

  const getVideoBufferAhead = (v) => {
    if (!v || v.readyState < 2 || !v.buffered || !v.buffered.length) return null;
    try {
      const end = v.buffered.end(v.buffered.length - 1);
      return Math.max(0, end - v.currentTime);
    } catch {
      return null;
    }
  };

  const decodeCueText = (cue) => {
    if (!cue) return '';
    const valData = cue.value ? cue.value.data : null;
    if (valData) {
      try {
        if (valData instanceof ArrayBuffer && id3Decoder) {
          return id3Decoder.decode(new Uint8Array(valData));
        }
        if (ArrayBuffer.isView(valData) && id3Decoder) {
          return id3Decoder.decode(valData);
        }
      } catch {}
      if (typeof valData === 'string') return valData;
    }
    return String(cue.text || '');
  };

  const readIngestTimestampFromTracks = (v) => {
    if (!v || !v.textTracks) return null;
    try {
      let bestUtcMs = null;
      let matchedCueStart = null;
      for (let i = 0; i < v.textTracks.length; i++) {
        const track = v.textTracks[i];
        if (!track) continue;
        const metaHint = String(track.label || track.id || '').toLowerCase();
        if (track.kind !== 'metadata' && !metaHint.includes('nmss')) {
          continue;
        }
        if (track.mode === 'disabled') {
          try { track.mode = 'hidden'; } catch {}
        }
        const active = track.activeCues;
        if (!active || !active.length) continue;
        for (let j = active.length - 1; j >= 0; j--) {
          const cue = active[j];
          const valInfo = String(cue?.value?.info || '').toLowerCase();
          const rawText = decodeCueText(cue);
          if (!rawText) continue;
          if (
            !rawText.includes('ingest-utc') &&
            !rawText.includes('current-utc') &&
            !metaHint.includes('nmss') &&
            !valInfo.includes('nmss')
          ) {
            continue;
          }
          const m =
            rawText.match(/ingest-utc["']?\s*[:=]\s*["']?([0-9.]{10,16})/i) ||
            rawText.match(/current-utc["']?\s*[:=]\s*["']?([0-9.]{10,16})/i);
          if (m) {
            const num = Number(m[1]);
            if (Number.isFinite(num) && num > 1e9) {
              bestUtcMs = num > 1e12 ? num : num * 1000;
              matchedCueStart = Number(cue?.startTime);
              break;
            }
          }
          const isoM = rawText.match(/ingest-utc["']?\s*[:=]\s*["']([^"']+)["']/i);
          if (isoM) {
            const parsed = Date.parse(isoM[1]);
            if (Number.isFinite(parsed) && parsed > 1e12) {
              bestUtcMs = parsed;
              matchedCueStart = Number(cue?.startTime);
              break;
            }
          }
        }
        if (bestUtcMs !== null) break;
      }
      if (bestUtcMs !== null) {
        const cueElapsedMs = (Number.isFinite(v.currentTime) && Number.isFinite(matchedCueStart))
          ? Math.max(-2000, Math.min(10000, (v.currentTime - matchedCueStart) * 1000))
          : 0;
        const playbackUtcMs = bestUtcMs + cueElapsedMs;
        let diffSec = (getServerNowMs() - playbackUtcMs) / 1000;
        if (Number.isFinite(diffSec) && diffSec >= -1.5 && diffSec < 300) {
          if (diffSec < 0) diffSec = 0;
          return diffSec;
        }
      }
    } catch {}
    return null;
  };

  const syncTrackedVideo = (v) => {
    if (v && seekHookedVideos && !seekHookedVideos.has(v)) {
      seekHookedVideos.add(v);
      try {
        v.addEventListener('seeked', () => {
          latWindow.length = 0;
          pendingJumpSec = null;
          lastProgTime = v.currentTime;
          lastProgAt = Date.now();
        });
      } catch {}
      const onStallOrWait = () => {
        if (window.__chzzkLatencyToken !== token) return;
        const nowMs = Date.now();
        if (v.paused || document.hidden || (nowMs - startedAt) < 6000) return;
        lastStallAt = nowMs;
        excessBufConsecutive = 0;
        microCruiseActive = false;
        if (catchingUp) {
          stopSmooth();
          postStats(readMetrics());
        }
        if (lastActionAt > 0 && (nowMs - lastActionAt) <= 10000 && (nowMs - lastBackoffAt) >= 4000) {
          const maxBackoff = Math.max(0, 4.0 - getBaseMinBufferSec());
          bufferBackoffSec = Math.min(maxBackoff, Number((bufferBackoffSec + 0.5).toFixed(2)));
          lastBackoffAt = nowMs;
        }
        if (window.__chzzkLatencyConfig?.autoEnabled && !catchingUp) {
          cushionActive = true;
          bufferState = 'cushion';
          setPlaybackRateSafe(v, 0.96);
        }
      };
      try { v.addEventListener('waiting', onStallOrWait); } catch {}
      try { v.addEventListener('stalled', onStallOrWait); } catch {}
    }
    if (v !== lastTrackedVideo) {
      lastTrackedVideo = v;
      latWindow.length = 0;
      pendingJumpSec = null;
      resetClockLatch();
      resetBufferControlState();
    }
  };

  const smoothLatencySample = (v, rawSec) => {
    syncTrackedVideo(v);
    if (typeof rawSec !== 'number' || !Number.isFinite(rawSec)) {
      return null;
    }
    if (latWindow.length > 0 && Math.abs(rawSec - latWindow[latWindow.length - 1]) >= 2.5) {
      if (pendingJumpSec !== null && Math.abs(rawSec - pendingJumpSec) < 2.0) {
        latWindow.length = 0;
        latWindow.push(pendingJumpSec, rawSec);
        pendingJumpSec = null;
      } else {
        pendingJumpSec = rawSec;
        const sortedHold = latWindow.slice().sort((a, b) => a - b);
        return sortedHold[Math.floor(sortedHold.length / 2)];
      }
    } else {
      pendingJumpSec = null;
      latWindow.push(rawSec);
    }
    if (latWindow.length > 3) latWindow.shift();
    const sorted = latWindow.slice().sort((a, b) => a - b);
    return sorted[Math.floor(sorted.length / 2)];
  };

  const extractPlayerPdtMs = () => {
    try {
      if (typeof window.__getPlayerPdt !== 'function') return null;
      const pdtObj = window.__getPlayerPdt();
      const rawPdt = typeof pdtObj === 'number'
        ? pdtObj
        : (pdtObj && typeof pdtObj.metadataCurrentUTC === 'number'
            ? pdtObj.metadataCurrentUTC
            : (pdtObj && typeof pdtObj.pdt === 'number' ? pdtObj.pdt : null));
      if (typeof rawPdt === 'number' && Number.isFinite(rawPdt) && rawPdt > 1e9) {
        return rawPdt > 1e12 ? rawPdt : rawPdt * 1000;
      }
    } catch {}
    return null;
  };

  const compensateRawLatency = (rawMs, pdtMs) => {
    if (typeof rawMs !== 'number' || !Number.isFinite(rawMs)) return null;
    const rawSec = rawMs / 1000;
    const offMs = getClockOffsetMs();
    const compSec = (rawMs + offMs) / 1000;
    if (lastClockOffsetMs !== null && Math.abs(offMs - lastClockOffsetMs) > 250) {
      resetClockLatch();
    }
    lastClockOffsetMs = offMs;
    let chosenSec = compSec;
    if (Math.abs(offMs) > 250) {
      if (!clockModeLocked) {
        if (compSec < -0.5 && rawSec >= 0.5) {
          clockMode = 'raw';
          clockModeLocked = true;
        } else if (typeof pdtMs === 'number' && pdtMs > 1e12) {
          const pdtServerSec = (getServerNowMs() - pdtMs) / 1000;
          if (Number.isFinite(pdtServerSec) && pdtServerSec >= -1.5 && pdtServerSec < 300) {
            minDiffComp = Math.min(minDiffComp, pdtServerSec - compSec);
            minDiffRaw = Math.min(minDiffRaw, pdtServerSec - rawSec);
            clockProbeCount += 1;
            if (clockProbeCount >= 4) {
              clockMode = (Math.abs(minDiffRaw) + 0.35 < Math.abs(minDiffComp)) ? 'raw' : 'compensated';
              clockModeLocked = true;
            }
          }
        }
      }
      chosenSec = clockMode === 'raw' ? rawSec : compSec;
      if (clockMode === 'compensated' && chosenSec < -1.5 && rawSec >= 0 && rawSec < 300) {
        chosenSec = rawSec;
      }
    }
    window.__chzzkLatencyDebug = { clockMode, clockModeLocked, offMs, pendingJumpSec, clockProbeCount };
    if (Number.isFinite(chosenSec) && chosenSec >= -1.5 && chosenSec < 300) {
      return chosenSec < 0 ? 0 : chosenSec;
    }
    return null;
  };

  const readMetrics = () => {
    const v = getActiveVideo();
    syncTrackedVideo(v);
    const bufAhead = getVideoBufferAhead(v);
    let latencySec = null;
    let source = '';
    let resolution = '';
    let fps = '';
    let bitrate = null;

    if (!v || v.readyState < 2 || v.seeking) {
      return {
        v,
        latencySec: null,
        bufferSec: typeof bufAhead === 'number' ? Number(bufAhead.toFixed(2)) : null,
        source: '',
        resolution,
        fps,
        bitrate,
      };
    }

    let cachedPdtMs = undefined;
    const getLazyPdtMs = () => {
      if (cachedPdtMs === undefined) {
        cachedPdtMs = extractPlayerPdtMs();
      }
      return cachedPdtMs;
    };

    // 1. Primary: window.__getLiveInfo() compensated with CHZZK server clock offset
    try {
      if (typeof window.__getLiveInfo === 'function') {
        const info = window.__getLiveInfo();
        if (info && typeof info === 'object') {
          resolution = String(info.resolution || '');
          fps = info.fps !== undefined && info.fps !== null ? String(info.fps) : '';
          bitrate = typeof info.bitrate === 'number' && Number.isFinite(info.bitrate) ? info.bitrate : null;
          if (typeof info.latency === 'number' && Number.isFinite(info.latency) && info.latency >= -2000 && info.latency < 300000) {
            const sec = compensateRawLatency(info.latency, Math.abs(getClockOffsetMs()) > 250 ? getLazyPdtMs() : null);
            if (typeof sec === 'number') {
              latencySec = sec;
              source = 'liveInfo';
            }
          }
        }
      }
    } catch {}

    // 2. Direct srcObject._getLiveLatency() (bypasses encodingTrack bug in __getLiveInfo)
    if (latencySec === null) {
      try {
        if (v.srcObject && typeof v.srcObject._getLiveLatency === 'function') {
          const rawLat = v.srcObject._getLiveLatency();
          if (typeof rawLat === 'number' && Number.isFinite(rawLat) && rawLat >= -2) {
            const rawMs = rawLat > 120 ? rawLat : rawLat * 1000;
            const sec = compensateRawLatency(rawMs, Math.abs(getClockOffsetMs()) > 250 ? getLazyPdtMs() : null);
            if (typeof sec === 'number') {
              latencySec = sec;
              source = 'liveInfo';
            }
          }
        }
      } catch {}
    }

    // 3. Millisecond startDate on active corePlayer + server clock
    if (latencySec === null) {
      try {
        const core = v._corePlayer || v.__corePlayer;
        const startDate = core && typeof core.getStartDate === 'function' ? core.getStartDate() : null;
        const startMs = startDate instanceof Date ? startDate.getTime() : Number(startDate);
        if (Number.isFinite(startMs) && startMs > 1e12 && Number.isFinite(v.currentTime)) {
          const playbackMs = startMs + v.currentTime * 1000;
          const diff = (getServerNowMs() - playbackMs) / 1000;
          if (Number.isFinite(diff) && diff >= 0 && diff < 300) {
            latencySec = diff;
            source = 'pdt';
          }
        }
      } catch {}
    }

    // 4. window.__getPlayerPdt() compensated by CHZZK server clock offset
    if (latencySec === null) {
      try {
        if (typeof window.__getPlayerPdt === 'function') {
          const pdtMs = extractPlayerPdtMs();
          if (typeof pdtMs === 'number' && pdtMs > 1e12) {
            let diff = (getServerNowMs() - pdtMs) / 1000;
            if (Number.isFinite(diff) && diff >= -1.5 && diff < 300) {
              if (diff < 0) diff = 0;
              latencySec = diff;
              source = 'pdt';
            }
          }
        }
      } catch {}
    }

    // 5. Last resort: LL-HLS metadata textTracks (com.navercorp.nmss.timestamp / ingest-utc) + server clock
    if (latencySec === null) {
      const trackSec = readIngestTimestampFromTracks(v);
      if (typeof trackSec === 'number') {
        latencySec = trackSec;
        source = 'pdt';
      }
    }

    // Never fall back to <video> bufAhead as fake latency; keep '--' until real latency is measured.
    const smoothed = smoothLatencySample(v, latencySec);

    return {
      v,
      latencySec: typeof smoothed === 'number' ? Number(smoothed.toFixed(2)) : null,
      bufferSec: typeof bufAhead === 'number' ? Number(bufAhead.toFixed(2)) : null,
      source: typeof smoothed === 'number' ? source : '',
      resolution,
      fps,
      bitrate,
    };
  };

  const postStats = (metrics) => {
    if (window.__chzzkLatencyToken !== token) return;
    const rate = metrics.v ? Number((metrics.v.playbackRate || 1).toFixed(2)) : 1;
    const safeBuf = getSafeBufferSec();
    const payload = {
      type: 'chzzk_latency_stats',
      channelId,
      latencySec: metrics.latencySec,
      bufferSec: metrics.bufferSec,
      safeBufferSec: safeBuf,
      bufferState,
      source: metrics.source,
      resolution: metrics.resolution,
      fps: metrics.fps,
      bitrate: metrics.bitrate,
      catchingUp,
      playbackRate: rate,
    };
    window.__chzzkLatencyState = payload;
    const roundedLat = typeof metrics.latencySec === 'number' ? metrics.latencySec.toFixed(1) : '';
    const sig = `${roundedLat}|${metrics.source || ''}|${catchingUp ? 1 : 0}|${rate}|${bufferState}|${safeBuf.toFixed(1)}`;
    const nowMs = Date.now();
    if (sig !== lastPostedSig || catchingUp || (nowMs - lastPostedAt) >= 10000) {
      lastPostedSig = sig;
      lastPostedAt = nowMs;
      try {
        window.chrome?.webview?.postMessage(JSON.stringify(payload));
      } catch {}
    }
  };

  const stopSmooth = () => {
    if (smoothTimer) {
      clearInterval(smoothTimer);
      smoothTimer = null;
    }
    catchingUp = false;
    if (bufferState === 'catchup') {
      bufferState = 'normal';
    }
    latWindow.length = 0;
    pendingJumpSec = null;
    const v = getActiveVideo();
    if (v && !cushionActive && !microCruiseActive && Date.now() >= warmupUntil && v.playbackRate !== 1) {
      try { v.playbackRate = 1.0; } catch {}
    }
  };

  const trySkipBufferGap = (v) => {
    if (!v || !v.buffered || v.buffered.length < 2) return false;
    try {
      const cur = v.currentTime;
      for (let i = 0; i < v.buffered.length; i += 1) {
        const s = v.buffered.start(i);
        const e = v.buffered.end(i);
        if (s > cur + 0.05 && (e - s) >= 0.25) {
          v.currentTime = s + 0.05;
          latWindow.length = 0;
          pendingJumpSec = null;
          lastProgTime = v.currentTime;
          lastProgAt = Date.now();
          lastActionAt = Date.now();
          return true;
        }
      }
    } catch {}
    return false;
  };

  const clickChzzkLiveBtn = () => {
    try {
      const btn =
        document.querySelector('button.live_time_button') ||
        Array.from(document.querySelectorAll('button')).find(
          (b) => (b.innerText || b.textContent || '').replace(/\s+/g, '') === '실시간'
        );
      if (btn) {
        btn.click();
        return true;
      }
    } catch {}
    return false;
  };

  const triggerInPlayerSoftRefresh = (v) => {
    const clicked = clickChzzkLiveBtn();
    const nowMs = Date.now();
    warmupUntil = nowMs + 8000;
    lastSoftRefreshAt = nowMs;
    lastActionAt = nowMs;
    cushionActive = true;
    microCruiseActive = false;
    excessBufConsecutive = 0;
    bufferState = 'refresh';
    if (v && !v.paused) {
      setPlaybackRateSafe(v, 0.95);
    }
    return clicked;
  };

  window.__chzzkTriggerLatencyCatchup = (reqMode, reqSmoothSpeed) => {
    if (window.__chzzkLatencyToken !== token) return { ok: false };
    const cfg = window.__chzzkLatencyConfig || {};
    const mode = (reqMode || cfg.mode) === 'smooth' ? 'smooth' : 'instant';
    const rawSpeed = Number(reqSmoothSpeed ?? cfg.smoothSpeed ?? 1.1);
    const speed = Number.isFinite(rawSpeed) ? Math.max(1.05, Math.min(1.5, Math.round(rawSpeed * 20) / 20)) : 1.1;

    const v = getActiveVideo();
    if (!v) return { ok: false };

    cushionActive = false;
    microCruiseActive = false;
    excessBufConsecutive = 0;
    warmupUntil = 0;
    bufferState = 'normal';

    const safeBuf = getSafeBufferSec();

    if (mode === 'instant') {
      stopSmooth();
      let jumped = false;
      try {
        const bufEnd = v.buffered && v.buffered.length ? v.buffered.end(v.buffered.length - 1) : v.currentTime;
        const curBuf = Math.max(0, bufEnd - v.currentTime);
        if (curBuf > safeBuf + 0.5) {
          v.currentTime = Math.max(v.currentTime, bufEnd - safeBuf);
          latWindow.length = 0;
          pendingJumpSec = null;
          lastActionAt = Date.now();
          jumped = true;
        }
      } catch {}
      if (!jumped) {
        const metricsNow = readMetrics();
        if (!trySkipBufferGap(v) && typeof metricsNow.latencySec === 'number' && metricsNow.latencySec >= 6.0) {
          triggerInPlayerSoftRefresh(v);
        }
      }
      postStats(readMetrics());
      return { ok: true, mode: 'instant', jumped, safeBufferSec: safeBuf };
    }

    // Smooth catch-up via playbackRate with safe-buffer floor & soft landing
    stopSmooth();
    const initialMetrics = readMetrics();
    const initLat = initialMetrics.latencySec;
    const initBuf = initialMetrics.bufferSec;
    if (!initialMetrics.v || initialMetrics.v.paused || initialMetrics.v.readyState < 2) {
      postStats(initialMetrics);
      return { ok: false, mode: 'smooth' };
    }
    const hardFloor = Math.max(1.0, Number((safeBuf - 0.5).toFixed(2)));
    if (initBuf !== null && initBuf <= safeBuf + 0.15 && typeof initLat === 'number' && initLat >= 6.0) {
      if (!trySkipBufferGap(initialMetrics.v)) {
        triggerInPlayerSoftRefresh(initialMetrics.v);
      }
      postStats(readMetrics());
      return { ok: true, mode: 'smooth', speed, softRefreshed: true, safeBufferSec: safeBuf };
    }
    const alreadyAtEdge =
      (typeof initLat === 'number' && initLat <= 2.0) ||
      (initBuf !== null && initBuf <= safeBuf + 0.15 && (initLat === null || initLat < 6.0)) ||
      (initBuf !== null && initBuf <= hardFloor);
    if (alreadyAtEdge) {
      postStats(initialMetrics);
      return { ok: true, mode: 'smooth', speed, alreadyLive: true, safeBufferSec: safeBuf };
    }

    catchingUp = true;
    bufferState = 'catchup';
    smoothStartedAt = Date.now();
    smoothTargetSpeed = speed;
    lastActionAt = smoothStartedAt;

    const startGap = Math.max(2, (typeof initLat === 'number' ? initLat : (initBuf || 5)) - safeBuf);
    const maxDurationMs = Math.min(240000, Math.max(45000, Math.ceil((startGap / Math.max(0.05, speed - 1)) * 1800)));
    let bestLat = typeof initLat === 'number' ? initLat : null;
    let bestBuf = initBuf;
    let lastImprovedAt = smoothStartedAt;

    setPlaybackRateSafe(initialMetrics.v, speed);

    const stepSmooth = () => {
      if (window.__chzzkLatencyToken !== token) {
        stopSmooth();
        return;
      }
      const metrics = readMetrics();
      const vid = metrics.v;
      const nowMs = Date.now();
      if (!vid || vid.paused || nowMs - smoothStartedAt > maxDurationMs) {
        stopSmooth();
        postStats(readMetrics());
        return;
      }
      const activeSpeed = smoothTargetSpeed;
      const buf = metrics.bufferSec;
      const lat = metrics.latencySec;
      const safeBufNow = getSafeBufferSec();
      const hardFloorNow = Math.max(1.0, Number((safeBufNow - 0.5).toFixed(2)));

      if (typeof lat === 'number' && (bestLat === null || lat < bestLat - 0.12)) {
        bestLat = lat;
        lastImprovedAt = nowMs;
      } else if (lat === null && buf !== null && (bestBuf === null || buf < bestBuf - 0.12)) {
        bestBuf = buf;
        lastImprovedAt = nowMs;
      }

      const caughtByLat = typeof lat === 'number' && lat <= 2.0;
      const caughtByBuf = buf !== null && buf <= safeBufNow;
      const bufferTooLow = buf !== null && buf <= hardFloorNow;
      const stalledAtFloor = (nowMs - smoothStartedAt > 4000) && (nowMs - lastImprovedAt > 4500);
      if (caughtByLat || caughtByBuf || bufferTooLow || stalledAtFloor) {
        stopSmooth();
        postStats(readMetrics());
        return;
      }

      // Soft-landing taper as buffer approaches safeBufNow
      const excess = buf !== null ? (buf - safeBufNow) : 2.0;
      let desiredSpeed = activeSpeed;
      if (excess <= 0.45) {
        desiredSpeed = Math.min(activeSpeed, 1.05);
      } else if (excess <= 1.0) {
        desiredSpeed = Math.min(activeSpeed, 1.1);
      }
      setPlaybackRateSafe(vid, desiredSpeed);
    };

    smoothTimer = setInterval(stepSmooth, 250);
    postStats(readMetrics());
    return { ok: true, mode: 'smooth', speed, safeBufferSec: safeBuf };
  };

  sampleTimer = setInterval(() => {
    if (window.__chzzkLatencyToken !== token) {
      if (sampleTimer) { clearInterval(sampleTimer); sampleTimer = null; }
      stopSmooth();
      return;
    }
    if (document.hidden && !catchingUp) {
      return;
    }
    const metrics = readMetrics();
    const v = metrics.v;
    const nowMs = Date.now();
    const cfg = window.__chzzkLatencyConfig || {};
    const autoEnabled = Boolean(cfg.autoEnabled);

    if (!autoEnabled) {
      if (cushionActive || microCruiseActive || warmupUntil > 0 || (bufferState !== 'normal' && !catchingUp)) {
        cushionActive = false;
        microCruiseActive = false;
        excessBufConsecutive = 0;
        edgeStuckConsecutive = 0;
        warmupUntil = 0;
        if (!catchingUp) {
          bufferState = 'normal';
          if (v && Math.abs((v.playbackRate || 1) - 1.0) > 0.005) {
            try { v.playbackRate = 1.0; } catch {}
          }
        }
      }
      postStats(metrics);
      return;
    }

    if (!v || v.paused || catchingUp || (nowMs - startedAt) < 6000) {
      if (!catchingUp && v) {
        lastProgTime = v.currentTime;
        lastProgAt = nowMs;
      }
      postStats(metrics);
      return;
    }

    const curTime = Number(v.currentTime);
    if (lastProgTime === null || Math.abs(curTime - lastProgTime) > 0.05) {
      lastProgTime = curTime;
      lastProgAt = nowMs;
    }
    const frozenMs = nowMs - lastProgAt;
    const safeBuf = getSafeBufferSec();
    const buf = metrics.bufferSec;
    const lat = metrics.latencySec;

    // Method C: gradual backoff decay after 2 minutes of stall-free playback
    if (
      bufferBackoffSec > 0 &&
      (nowMs - lastStallAt) >= 120000 &&
      (nowMs - lastStableDecayAt) >= 120000
    ) {
      bufferBackoffSec = Math.max(0, Number((bufferBackoffSec - 0.25).toFixed(2)));
      lastStableDecayAt = nowMs;
    }

    // Level 3: Smooth Buffer Refresh (MSE gap skip -> in-player live resync -> full reload fallback)
    if (frozenMs >= 3500 && v.readyState >= 1) {
      edgeStuckConsecutive = 0;
      if (trySkipBufferGap(v)) {
        bufferState = 'refresh';
        postStats(readMetrics());
        return;
      }
      if (frozenMs >= 4500 && (nowMs - lastSoftRefreshAt) >= 15000) {
        triggerInPlayerSoftRefresh(v);
        postStats(readMetrics());
        return;
      }
      if (frozenMs >= 10000 && (nowMs - reloadRequestedAt) >= 45000) {
        reloadRequestedAt = nowMs;
        bufferState = 'refresh';
        try {
          window.chrome?.webview?.postMessage(JSON.stringify({ type: 'chzzk_latency_reload_needed', channelId }));
        } catch {}
        postStats(readMetrics());
        return;
      }
    } else if (typeof lat === 'number' && lat >= 12.0 && buf !== null && buf < 1.2) {
      edgeStuckConsecutive += 1;
      if (edgeStuckConsecutive >= 4) {
        if ((nowMs - lastSoftRefreshAt) >= 25000) {
          edgeStuckConsecutive = 0;
          triggerInPlayerSoftRefresh(v);
          postStats(readMetrics());
          return;
        }
        if (lat >= 18.0 && buf < 1.0 && (nowMs - lastSoftRefreshAt) >= 10000 && (nowMs - reloadRequestedAt) >= 45000) {
          edgeStuckConsecutive = 0;
          reloadRequestedAt = nowMs;
          bufferState = 'refresh';
          try {
            window.chrome?.webview?.postMessage(JSON.stringify({ type: 'chzzk_latency_reload_needed', channelId }));
          } catch {}
          postStats(readMetrics());
          return;
        }
      }
    } else {
      edgeStuckConsecutive = 0;
    }

    // Level 0: Low-buffer auto cushion (0.95x warmup / 0.96x cushion)
    if (nowMs < warmupUntil && (buf === null || buf < safeBuf)) {
      cushionActive = true;
      microCruiseActive = false;
      excessBufConsecutive = 0;
      bufferState = 'warmup';
      setPlaybackRateSafe(v, 0.95);
    } else if (buf !== null && (buf < Math.max(0.8, safeBuf - 0.6) || (cushionActive && buf < safeBuf))) {
      cushionActive = true;
      microCruiseActive = false;
      excessBufConsecutive = 0;
      bufferState = 'cushion';
      setPlaybackRateSafe(v, 0.96);
    } else {
      cushionActive = false;
      if (buf !== null && buf >= safeBuf) {
        warmupUntil = 0;
      }
      // Level 1: Imperceptible excess-buffer micro-cruise (1.04x)
      if ((nowMs - lastStallAt) >= 25000 && buf !== null) {
        if (buf > safeBuf + 1.5) {
          excessBufConsecutive += 1;
        } else if (!microCruiseActive || buf <= safeBuf + 0.2) {
          excessBufConsecutive = 0;
        }
        if ((microCruiseActive && buf > safeBuf + 0.2) || excessBufConsecutive >= 3) {
          microCruiseActive = true;
          bufferState = 'cruise';
          setPlaybackRateSafe(v, 1.04);
        } else {
          microCruiseActive = false;
          excessBufConsecutive = 0;
          bufferState = 'normal';
          setPlaybackRateSafe(v, 1.0);
        }
      } else {
        microCruiseActive = false;
        excessBufConsecutive = 0;
        bufferState = 'normal';
        setPlaybackRateSafe(v, 1.0);
      }
    }

    postStats(metrics);
  }, 1500);

  postStats(readMetrics());
})();
"""


LIVE_AUDIO_PAN_JS = r"""
(() => {
  const m = String(window.location.pathname || '').match(/^\/live\/([A-Za-z0-9_-]{4,64})/);
  if (!m) return;
  const channelId = m[1];
  const token = Date.now() + '_' + Math.random();
  window.__chzzkAudioPanToken = token;

  if (!window.__chzzkAudioPanNodes || typeof window.__chzzkAudioPanNodes.get !== 'function') {
    window.__chzzkAudioPanNodes = new WeakMap();
  }
  const nodeMap = window.__chzzkAudioPanNodes;
  const hookedVideos = typeof WeakSet === 'function' ? new WeakSet() : null;
  const startedAt = Date.now();
  let targetMode = (
    window.__chzzkDesiredAudioPan === 'left' || window.__chzzkDesiredAudioPan === 'right'
  ) ? window.__chzzkDesiredAudioPan : 'stereo';
  let cachedVideo = null;
  let wasAudible = false;
  let lastReportedMuted = null;
  let lastError = '';
  let resumeListenersBound = false;
  let checkTimer = null;

  const normalizeMode = (raw) => (raw === 'left' || raw === 'right') ? raw : 'stereo';

  const getActiveVideo = () => {
    if (
      cachedVideo &&
      cachedVideo.isConnected &&
      !cachedVideo.closest('#midAdPlayerWrapper, [id*="AdPlayer"]') &&
      cachedVideo.readyState >= 1
    ) {
      return cachedVideo;
    }
    const all = Array.from(document.querySelectorAll('video')).filter(
      (v) => !v.closest('#midAdPlayerWrapper, [id*="AdPlayer"]')
    );
    if (!all.length) {
      cachedVideo = null;
      return null;
    }
    const scored = all.map((v) => {
      const r = v.getBoundingClientRect();
      const vis = r.width > 0 && r.height > 0 ? 1 : 0;
      const inPzp = v.closest('#live_player_layout, .pzp-pc__video, .pzp') ? 1 : 0;
      const ready = v.readyState >= 2 ? 1 : 0;
      const playing = !v.paused && ready ? 1 : 0;
      const area = Math.max(0, r.width * r.height);
      return { v, score: (inPzp * 1e10) + (vis * 1e9) + (playing * 1e8) + (ready * 1e7) + area };
    });
    scored.sort((a, b) => b.score - a.score);
    cachedVideo = scored[0].v;
    return cachedVideo;
  };

  const getMatrixForMode = (mode) => {
    if (mode === 'left') return { ll: 0.5, rl: 0.5, lr: 0.0, rr: 0.0 };
    if (mode === 'right') return { ll: 0.0, rl: 0.0, lr: 0.5, rr: 0.5 };
    return { ll: 1.0, rl: 0.0, lr: 0.0, rr: 1.0 };
  };

  const ensureAudioContext = () => {
    if (window.__chzzkAudioPanCtx && window.__chzzkAudioPanCtx.state !== 'closed') {
      return window.__chzzkAudioPanCtx;
    }
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (typeof AudioCtx !== 'function') {
      lastError = 'AudioContext unavailable';
      return null;
    }
    try {
      const ctx = new AudioCtx();
      window.__chzzkAudioPanCtx = ctx;
      return ctx;
    } catch (err) {
      lastError = String(err || 'AudioContext create failed');
      return null;
    }
  };

  const bindResumeListeners = () => {
    if (resumeListenersBound) return;
    resumeListenersBound = true;
    const tryResume = () => {
      const ctx = window.__chzzkAudioPanCtx;
      if (ctx && ctx.state === 'suspended') {
        ctx.resume().then(() => applyPan()).catch(() => {});
      }
      if (!ctx || ctx.state === 'running') {
        document.removeEventListener('pointerdown', tryResume, true);
        document.removeEventListener('keydown', tryResume, true);
        resumeListenersBound = false;
      }
    };
    document.addEventListener('pointerdown', tryResume, true);
    document.addEventListener('keydown', tryResume, true);
  };

  const setGainValue = (gainNode, val, ctx) => {
    if (!gainNode || !gainNode.gain) return;
    try {
      if (ctx && typeof ctx.currentTime === 'number' && typeof gainNode.gain.setTargetAtTime === 'function') {
        gainNode.gain.setTargetAtTime(val, ctx.currentTime, 0.012);
        return;
      }
    } catch {}
    try {
      gainNode.gain.value = val;
    } catch {}
  };

  const publishPanState = (v, attached, gains) => {
    const ctx = window.__chzzkAudioPanCtx || null;
    window.__chzzkAudioPanState = {
      mode: targetMode,
      attached: Boolean(attached),
      ctxState: ctx ? String(ctx.state || '') : 'none',
      muted: v ? Boolean(v.muted) : null,
      volume: v ? Number((v.volume ?? 0).toFixed(3)) : null,
      paused: v ? Boolean(v.paused) : null,
      gains,
      error: lastError,
    };
  };

  const reportAudioState = (v) => {
    if (window.__chzzkAudioPanToken !== token) return;
    if (!v) return;
    const silent = Boolean(v.muted || v.volume <= 0.001 || v.paused);
    if (!silent) {
      wasAudible = true;
    } else if (!wasAudible && (Date.now() - startedAt) < 2500) {
      return;
    }
    if (silent !== lastReportedMuted) {
      lastReportedMuted = silent;
      try {
        window.chrome?.webview?.postMessage(JSON.stringify({
          type: 'chzzk_audio_state',
          channelId,
          muted: silent,
        }));
      } catch {}
    }
  };

  const hookVideoEvents = (v) => {
    if (!v || !hookedVideos || hookedVideos.has(v)) return;
    hookedVideos.add(v);
    const onChange = () => {
      if (window.__chzzkAudioPanToken !== token) return;
      reportAudioState(v);
      applyPan();
    };
    ['volumechange', 'play', 'pause', 'playing', 'loadeddata'].forEach((evName) => {
      try { v.addEventListener(evName, onChange); } catch {}
    });
  };

  const applyPan = () => {
    if (window.__chzzkAudioPanToken !== token) return window.__chzzkAudioPanState || null;
    const v = getActiveVideo();
    const desiredGains = getMatrixForMode(targetMode);
    if (!v) {
      publishPanState(null, false, desiredGains);
      return window.__chzzkAudioPanState;
    }
    hookVideoEvents(v);

    let entry = nodeMap.get(v) || null;
    if (targetMode === 'stereo' && !entry) {
      // Never create AudioContext or attach createMediaElementSource while stereo is requested.
      publishPanState(v, false, desiredGains);
      return window.__chzzkAudioPanState;
    }

    const ctx = ensureAudioContext();
    if (!ctx) {
      publishPanState(v, Boolean(entry), desiredGains);
      return window.__chzzkAudioPanState;
    }

    if (ctx.state !== 'running') {
      bindResumeListeners();
      try {
        ctx.resume().then(() => {
          if (window.__chzzkAudioPanToken === token) {
            applyPan();
          }
        }).catch(() => {});
      } catch {}
      if (!entry) {
        // Safety guard: never capture video output while AudioContext is not running.
        publishPanState(v, false, getMatrixForMode('stereo'));
        return window.__chzzkAudioPanState;
      }
    }

    if (!entry && (targetMode === 'left' || targetMode === 'right')) {
      try {
        const src = ctx.createMediaElementSource(v);
        const inGain = ctx.createGain();
        inGain.channelCount = 2;
        inGain.channelCountMode = 'explicit';
        inGain.channelInterpretation = 'speakers';
        const splitter = ctx.createChannelSplitter(2);
        const gLL = ctx.createGain();
        const gRL = ctx.createGain();
        const gLR = ctx.createGain();
        const gRR = ctx.createGain();
        const merger = ctx.createChannelMerger(2);

        src.connect(inGain);
        inGain.connect(splitter);
        splitter.connect(gLL, 0);
        splitter.connect(gRL, 1);
        splitter.connect(gLR, 0);
        splitter.connect(gRR, 1);
        gLL.connect(merger, 0, 0);
        gRL.connect(merger, 0, 0);
        gLR.connect(merger, 0, 1);
        gRR.connect(merger, 0, 1);
        merger.connect(ctx.destination);

        entry = { src, inGain, splitter, gLL, gRL, gLR, gRR, merger };
        nodeMap.set(v, entry);
        lastError = '';
      } catch (err) {
        lastError = String(err || 'createMediaElementSource failed');
        publishPanState(v, false, getMatrixForMode('stereo'));
        return window.__chzzkAudioPanState;
      }
    }

    if (entry) {
      setGainValue(entry.gLL, desiredGains.ll, ctx);
      setGainValue(entry.gRL, desiredGains.rl, ctx);
      setGainValue(entry.gLR, desiredGains.lr, ctx);
      setGainValue(entry.gRR, desiredGains.rr, ctx);
      publishPanState(v, true, desiredGains);
    } else {
      publishPanState(v, false, desiredGains);
    }
    return window.__chzzkAudioPanState;
  };

  window.__chzzkSetAudioPan = (mode) => {
    const next = normalizeMode(mode);
    targetMode = next;
    window.__chzzkDesiredAudioPan = next;
    return applyPan();
  };

  checkTimer = setInterval(() => {
    if (window.__chzzkAudioPanToken !== token) {
      if (checkTimer) { clearInterval(checkTimer); checkTimer = null; }
      return;
    }
    if (document.hidden) return;
    const v = getActiveVideo();
    if (!v) return;
    hookVideoEvents(v);
    reportAudioState(v);
    if ((targetMode === 'left' || targetMode === 'right') && !nodeMap.get(v)) {
      applyPan();
    }
  }, 1000);

  const initialVideo = getActiveVideo();
  if (initialVideo) {
    hookVideoEvents(initialVideo);
    reportAudioState(initialVideo);
  }
  applyPan();
})();
"""


def _normalize_audio_pan_mode(pan_mode: Any) -> str:
    val = str(pan_mode or "").strip().lower()
    return val if val in ("left", "right") else "stereo"


def build_audio_pan_js(pan_mode: str = "stereo") -> str:
    """Build JS that installs the stereo pan controller and applies pan_mode ('stereo'|'left'|'right')."""
    mode = _normalize_audio_pan_mode(pan_mode)
    mode_json = json.dumps(mode)
    return (
        f"window.__chzzkDesiredAudioPan = {mode_json};\n"
        f"{LIVE_AUDIO_PAN_JS}\n"
        f"window.__chzzkSetAudioPan && window.__chzzkSetAudioPan({mode_json});"
    )


def compute_slot_audio_pans(
    enabled: bool,
    live_mode: bool,
    slot_count: int,
    slots: list[dict[str, Any]],
) -> list[str]:
    """Return ['stereo'|'left'|'right'] per slot; splits L/R only when exactly 2 active audible slots exist."""
    pans = ["stereo"] * MAX_LIVE_SLOTS
    if not enabled or not live_mode:
        return pans
    limit = min(_normalize_slot_count(slot_count), len(slots), MAX_LIVE_SLOTS)
    active_indices = [
        i
        for i in range(limit)
        if bool(slots[i].get("active")) and bool(slots[i].get("channel_id"))
    ]
    if len(active_indices) == 2:
        i0, i1 = active_indices
        if not bool(slots[i0].get("player_muted", False)) and not bool(slots[i1].get("player_muted", False)):
            pans[i0] = "left"
            pans[i1] = "right"
    return pans


def _normalize_latency_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    raw = cfg if isinstance(cfg, dict) else {}
    raw_mode = raw.get("latency_correction_mode") if "latency_correction_mode" in raw else raw.get("mode")
    mode = "smooth" if raw_mode == "smooth" else "instant"

    raw_speed = raw.get("latency_smooth_speed") if "latency_smooth_speed" in raw else raw.get("smoothSpeed")
    speed = 1.1
    if not isinstance(raw_speed, bool) and raw_speed is not None:
        try:
            spd = float(raw_speed)
            if spd == spd:
                clamped = max(1.05, min(1.5, spd))
                speed = round(round(clamped * 20) / 20, 2)
        except (TypeError, ValueError):
            pass

    raw_auto = raw.get("auto_latency_enabled") if "auto_latency_enabled" in raw else raw.get("autoEnabled")
    auto_enabled = bool(raw_auto)

    raw_min_buf = raw.get("latency_min_buffer_sec") if "latency_min_buffer_sec" in raw else raw.get("minBufferSec")
    min_buf = 2.0
    if not isinstance(raw_min_buf, bool) and raw_min_buf is not None:
        try:
            mb = float(raw_min_buf)
            if mb == mb:
                clamped_mb = max(1.0, min(4.0, mb))
                min_buf = round(round(clamped_mb * 2.0) / 2.0, 1)
        except (TypeError, ValueError):
            pass

    raw_offset = raw.get("serverClockOffsetMs")
    clock_offset_ms: float | None = None
    if not isinstance(raw_offset, bool) and raw_offset is not None:
        try:
            off_val = float(raw_offset)
            if off_val == off_val and abs(off_val) < 86_400_000:
                clock_offset_ms = round(off_val, 1)
        except (TypeError, ValueError):
            pass

    return {
        "mode": mode,
        "smoothSpeed": speed,
        "autoEnabled": auto_enabled,
        "minBufferSec": min_buf,
        "serverClockOffsetMs": clock_offset_ms,
    }


def _normalize_slot_count(slot_count: Any) -> int:
    """Validate and return configured live slot count (1, 2, or 3)."""
    if isinstance(slot_count, bool):
        return 2
    try:
        cnt = int(slot_count)
    except (TypeError, ValueError):
        return 2
    return cnt if cnt in (1, 2, 3) else 2


def validate_slot_index(slot_idx: Any) -> int:
    """Validate and return a live slot index (0, 1, or 2)."""
    if isinstance(slot_idx, bool):
        raise ValueError(f"Invalid slot index: {slot_idx!r}")
    try:
        idx = int(slot_idx)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid slot index: {slot_idx!r}") from exc
    if idx not in (0, 1, 2):
        raise ValueError(f"Slot index out of range: {idx}")
    return idx


def compute_physical_bounds(
    rect: dict[str, Any] | None,
    viewport_w: float,
    viewport_h: float,
    client_w: int,
    client_h: int,
) -> tuple[int, int, int, int]:
    """Convert CSS viewport bounding rect into clamped WinForms physical bounds."""
    cw = max(0, int(client_w or 0))
    ch = max(0, int(client_h or 0))
    if not rect or cw == 0 or ch == 0:
        return (0, 0, 0, 0)

    vw = float(viewport_w or 0.0)
    vh = float(viewport_h or 0.0)
    scale_x = (cw / vw) if vw > 0 else 1.0
    scale_y = (ch / vh) if vh > 0 else 1.0

    try:
        left = float(rect.get("left") or 0.0)
        top = float(rect.get("top") or 0.0)
        width = max(0.0, float(rect.get("width") or 0.0))
        height = max(0.0, float(rect.get("height") or 0.0))
    except (TypeError, ValueError):
        return (0, 0, 0, 0)

    x1 = max(0, min(cw, round(left * scale_x)))
    y1 = max(0, min(ch, round(top * scale_y)))
    x2 = max(x1, min(cw, round((left + width) * scale_x)))
    y2 = max(y1, min(ch, round((top + height) * scale_y)))
    return (x1, y1, max(0, x2 - x1), max(0, y2 - y1))


def _make_empty_slot(index: int) -> dict[str, Any]:
    return {
        "index": index,
        "active": False,
        "channel_id": "",
        "channel_name": "",
        "live_title": "",
        "url": "",
        "webview": None,
        "ready": False,
        "pending_url": "",
        "webview_created": False,
        "created_webview_count": 0,
        "load_count": 0,
        "last_nav_url": "",
        "auto_setup_pending": False,
        "auto_setup_count": 0,
        "muted": True,
        "player_muted": False,
        "audio_pan": "stereo",
        "detected_follow": None,
        "detected_notification": None,
        "latency_stats": None,
        "_last_dispatched_lat_sig": None,
        "last_latency_reload_at": 0.0,
        "default_user_agent": "",
        "browser_version": "",
        "init_1080p_script_id": "",
        "fallback_1080p_active": False,
    }


def _theme_hex(theme: str) -> tuple[int, int, int]:
    if str(theme or "").lower() == "light":
        return (0xF4, 0xF6, 0xF8)
    return (0x14, 0x15, 0x17)


class LivePaneManager:
    """Manages up to 3 native WebView2 child panes docked over the Live Stage."""

    def __init__(
        self,
        on_open_external_url: Callable[[str], Any] | None = None,
        on_follow_status: Callable[[int, str, bool, bool | None], Any] | None = None,
        on_followed_list: Callable[[list[str]], Any] | None = None,
        on_latency_stats: Callable[[int, str, dict[str, Any]], Any] | None = None,
        on_slot_navigated: Callable[[int, str], Any] | None = None,
        on_audio_pan_changed: Callable[[list[str]], Any] | None = None,
        latency_config: dict[str, Any] | None = None,
        theme: str = "dark",
        slot_count: int = 2,
        hide_chat_ranking: bool = False,
        audio_stereo_split: bool = False,
        live_1080p_mode: str = "auto",
    ) -> None:
        self._lock = threading.Lock()
        self._on_open_external_url = on_open_external_url
        self._on_follow_status = on_follow_status
        self._on_followed_list = on_followed_list
        self._on_latency_stats = on_latency_stats
        self._on_slot_navigated = on_slot_navigated
        self._on_audio_pan_changed = on_audio_pan_changed
        self._latency_config = _normalize_latency_config(latency_config)
        self._hide_chat_ranking = bool(hide_chat_ranking)
        self._audio_stereo_split = bool(audio_stereo_split)
        self._live_1080p_mode = _normalize_live_1080p_mode(live_1080p_mode)
        self._slot_audio_pans: list[str] = ["stereo"] * MAX_LIVE_SLOTS
        self._theme = "light" if str(theme or "").lower() == "light" else "dark"
        self._window: Any = None
        self._form_hooked = False
        self._live_mode = False
        self._layout_mode = "off"
        self._slot_count = _normalize_slot_count(slot_count)
        self._drag_active = False
        self._fullscreen_slot: int | None = None
        self._layout: dict[str, Any] = {
            "viewportWidth": 0.0,
            "viewportHeight": 0.0,
            "slots": [None] * MAX_LIVE_SLOTS,
        }
        self._slots: list[dict[str, Any]] = [_make_empty_slot(i) for i in range(MAX_LIVE_SLOTS)]
        self._event_refs: list[Any] = []
        self._latency_dispatch_pending: dict[int, tuple[str, dict[str, Any]]] = {}
        self._latency_dispatch_event = threading.Event()
        self._latency_dispatch_started = False

    def _ensure_latency_dispatcher_locked(self) -> None:
        if not self._latency_dispatch_started:
            self._latency_dispatch_started = True
            threading.Thread(target=self._latency_dispatch_loop, daemon=True).start()

    def _latency_dispatch_loop(self) -> None:
        while True:
            self._latency_dispatch_event.wait()
            self._latency_dispatch_event.clear()
            while True:
                batch: list[tuple[int, str, dict[str, Any]]] = []
                with self._lock:
                    lat_cb = self._on_latency_stats
                    if not self._latency_dispatch_pending:
                        break
                    for slot_i in sorted(self._latency_dispatch_pending.keys()):
                        cid_i, stats_i = self._latency_dispatch_pending.pop(slot_i)
                        batch.append((slot_i, cid_i, stats_i))
                if lat_cb is None:
                    break
                for slot_i, cid_i, stats_i in batch:
                    try:
                        lat_cb(slot_i, cid_i, stats_i)
                    except Exception:
                        pass

    def set_window(self, window: Any) -> None:
        with self._lock:
            self._window = window
            self._form_hooked = False

    def set_theme(self, theme: str) -> None:
        norm = "light" if str(theme or "").lower() == "light" else "dark"
        with self._lock:
            self._theme = norm

        def _apply() -> None:
            from System.Drawing import Color

            r, g, b = _theme_hex(norm)
            color = Color.FromArgb(255, r, g, b)
            with self._lock:
                webviews = [s["webview"] for s in self._slots if s["webview"] is not None]
            for cw in webviews:
                try:
                    if not cw.IsDisposed:
                        cw.DefaultBackgroundColor = color
                except Exception:
                    pass

        self._invoke_ui(_apply)

    def _invoke_ui(self, fn: Callable[[], None]) -> bool:
        with self._lock:
            win = self._window
        if win is None:
            return False
        form = getattr(win, "native", None)
        if form is None:
            return False
        try:
            if getattr(form, "IsDisposed", True) or not getattr(form, "IsHandleCreated", False):
                return False
            from System import Action

            if form.InvokeRequired:
                form.Invoke(Action(fn))
            else:
                fn()
            return True
        except Exception:
            return False

    def _normalize_layout(self, layout: dict[str, Any] | None) -> dict[str, Any]:
        raw = layout if isinstance(layout, dict) else {}
        slots_in = raw.get("slots") if isinstance(raw.get("slots"), list) else [None] * MAX_LIVE_SLOTS
        norm_slots: list[dict[str, float] | None] = []
        for i in range(MAX_LIVE_SLOTS):
            item = slots_in[i] if i < len(slots_in) else None
            if isinstance(item, dict):
                norm_slots.append(
                    {
                        "left": float(item.get("left") or 0.0),
                        "top": float(item.get("top") or 0.0),
                        "width": float(item.get("width") or 0.0),
                        "height": float(item.get("height") or 0.0),
                    }
                )
            else:
                norm_slots.append(None)
        return {
            "viewportWidth": float(raw.get("viewportWidth") or 0.0),
            "viewportHeight": float(raw.get("viewportHeight") or 0.0),
            "slots": norm_slots,
        }

    def _calc_slot_rect_ui(self, form: Any, slot_idx: int) -> tuple[int, int, int, int]:
        cw = max(0, int(form.ClientSize.Width))
        ch = max(0, int(form.ClientSize.Height))
        with self._lock:
            layout = dict(self._layout)
            layout_mode = self._layout_mode
            count = max(1, min(MAX_LIVE_SLOTS, self._slot_count))
        slot_rects = layout.get("slots") or [None] * MAX_LIVE_SLOTS
        rect = slot_rects[slot_idx] if slot_idx < len(slot_rects) else None
        if isinstance(rect, dict) and float(rect.get("width") or 0) > 0 and float(rect.get("height") or 0) > 0:
            bounds = compute_physical_bounds(
                rect,
                float(layout.get("viewportWidth") or 0.0),
                float(layout.get("viewportHeight") or 0.0),
                cw,
                ch,
            )
            if bounds[2] > 0 and bounds[3] > 0:
                return bounds

        if layout_mode == "vertical":
            half_y = ch // 2
            top_y = half_y + (34 if ch > 68 else 0)
            pane_h = max(0, ch - top_y)
            col_w = cw // count
            left_x = slot_idx * col_w
            w = (cw - left_x) if slot_idx == count - 1 else col_w
            return (left_x, top_y, max(0, w), pane_h)

        # Fallback: split right half equally vertically ("horizontal" mode)
        half_x = cw // 2
        half_w = cw - half_x
        row_h = ch // count
        header_h = 34 if row_h > 68 else 0
        row_top = slot_idx * row_h
        row_bottom = ch if slot_idx == count - 1 else (slot_idx + 1) * row_h
        return (half_x, row_top + header_h, half_w, max(0, row_bottom - row_top - header_h))

    def _ensure_form_hooks_ui(self, form: Any) -> None:
        with self._lock:
            if self._form_hooked:
                return
            self._form_hooked = True

        def _on_resize(_sender: Any, _args: Any) -> None:
            try:
                self._apply_layout_ui(form)
            except Exception:
                pass

        def _on_closing(_sender: Any, _args: Any) -> None:
            self._dispose_all_ui()

        form.Resize += _on_resize
        form.FormClosing += _on_closing
        self._event_refs.extend([_on_resize, _on_closing])

    def _dispose_all_ui(self) -> None:
        with self._lock:
            webviews = [s["webview"] for s in self._slots if s["webview"] is not None]
            for s in self._slots:
                s["webview"] = None
                s["ready"] = False
                s["active"] = False
                s["muted"] = True
                s["pending_url"] = ""
        for cw in webviews:
            try:
                if not cw.IsDisposed:
                    self._silence_webview_ui(cw, force_blank=True)
                    parent = getattr(cw, "Parent", None)
                    if parent is not None:
                        parent.Controls.Remove(cw)
                    cw.Dispose()
            except Exception:
                pass

    @staticmethod
    def _silence_core_ui(core_obj: Any, *, force_blank: bool = True) -> None:
        """Hard-mute, stop loading, kill active HTML5 media, and clear to about:blank on UI thread."""
        if core_obj is None:
            return
        try:
            core_obj.IsMuted = True
        except Exception:
            pass
        try:
            core_obj.Stop()
        except Exception:
            pass
        try:
            core_obj.ExecuteScriptAsync(
                "document.querySelectorAll('video,audio').forEach((m)=>{try{m.muted=true;m.pause();m.removeAttribute('src');}catch{}});"
            )
        except Exception:
            pass
        if force_blank:
            try:
                cur_src = str(getattr(core_obj, "Source", "") or "").strip().lower()
            except Exception:
                cur_src = ""
            if cur_src != "about:blank":
                try:
                    core_obj.Navigate("about:blank")
                except Exception:
                    pass

    @classmethod
    def _silence_webview_ui(cls, cw: Any, *, force_blank: bool = True) -> None:
        if cw is None or getattr(cw, "IsDisposed", True):
            return
        try:
            cls._silence_core_ui(getattr(cw, "CoreWebView2", None), force_blank=force_blank)
        except Exception:
            pass
        try:
            cw.Visible = False
            cw.SendToBack()
        except Exception:
            pass

    def _is_slot_active_locked(self, slot_idx: int) -> bool:
        return bool(
            self._live_mode
            and self._slots[slot_idx]["active"]
            and slot_idx < self._slot_count
        )

    def _register_1080p_init_script_ui(
        self,
        core_obj: Any,
        slot_idx: int,
        mode: str,
        fallback_active: bool = False,
    ) -> None:
        if core_obj is None:
            return
        with self._lock:
            old_id = str(self._slots[slot_idx].get("init_1080p_script_id") or "")
            self._slots[slot_idx]["init_1080p_script_id"] = ""
        if old_id:
            try:
                core_obj.RemoveScriptToExecuteOnDocumentCreated(old_id)
            except Exception:
                pass
        try:
            from System import Action, String
            from System.Threading.Tasks import Task

            task = core_obj.AddScriptToExecuteOnDocumentCreatedAsync(
                build_1080p_config_js(mode, fallback_active)
            )

            def _on_added(t: Any) -> None:
                try:
                    sid = str(t.Result or "")
                    if sid:
                        with self._lock:
                            self._slots[slot_idx]["init_1080p_script_id"] = sid
                except Exception:
                    pass

            cb = Action[Task[String]](_on_added)
            self._event_refs.append(cb)
            task.ContinueWith(cb)
        except Exception:
            try:
                core_obj.AddScriptToExecuteOnDocumentCreatedAsync(
                    build_1080p_config_js(mode, fallback_active)
                )
            except Exception:
                pass

    def _apply_slot_1080p_cdp_ui(
        self,
        form: Any,
        core_obj: Any,
        slot_idx: int,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Apply or clear macOS UA + Client Hints CDP override on a live slot CoreWebView2."""
        if core_obj is None:
            if on_done is not None:
                on_done()
            return

        with self._lock:
            mode = self._live_1080p_mode
            default_ua = str(self._slots[slot_idx].get("default_user_agent") or "")
            browser_ver = str(self._slots[slot_idx].get("browser_version") or "")

        use_ua_spoof = mode in ("auto", "ua_spoof")
        if use_ua_spoof:
            params = build_macos_ua_override_params(browser_ver)
            target_ua = params["userAgent"]
            cdp_payload = json.dumps(params)
        else:
            target_ua = default_ua
            cdp_payload = json.dumps({"userAgent": ""})

        try:
            if target_ua:
                core_obj.Settings.UserAgent = target_ua
        except Exception:
            pass

        def _finish_on_ui() -> None:
            if on_done is None:
                return
            try:
                if form is not None and not getattr(form, "IsDisposed", True):
                    if getattr(form, "InvokeRequired", False):
                        from System import Action

                        act = Action(on_done)
                        self._event_refs.append(act)
                        form.BeginInvoke(act)
                    else:
                        on_done()
            except Exception:
                pass

        try:
            task = core_obj.CallDevToolsProtocolMethodAsync("Emulation.setUserAgentOverride", cdp_payload)
            if on_done is not None:
                from System import Action, String
                from System.Threading.Tasks import Task

                def _on_cdp_done(_t: Any) -> None:
                    _finish_on_ui()

                cb = Action[Task[String]](_on_cdp_done)
                self._event_refs.append(cb)
                task.ContinueWith(cb)
        except Exception:
            _finish_on_ui()

    def set_live_1080p_mode(self, mode: str) -> str:
        """Update live-slot 1080p playback mode ('auto'|'ua_spoof'|'m3u8_rewrite'|'off')."""
        norm = _normalize_live_1080p_mode(mode)
        targets: list[tuple[int, Any, bool, str]] = []
        with self._lock:
            if norm == self._live_1080p_mode:
                return norm
            self._live_1080p_mode = norm
            for idx, slot in enumerate(self._slots):
                slot["fallback_1080p_active"] = False
                if slot["webview"] is not None and slot["ready"]:
                    is_active = self._is_slot_active_locked(idx) and bool(slot["url"])
                    if is_active:
                        slot["auto_setup_pending"] = True
                        slot["latency_stats"] = None
                        slot["_last_dispatched_lat_sig"] = None
                        self._latency_dispatch_pending.pop(idx, None)
                    targets.append((idx, slot["webview"], is_active, str(slot["url"] or "")))

        if targets:
            cfg_js = build_1080p_config_js(norm, False)

            def _apply_ui() -> None:
                form = self._window.native if self._window is not None else None
                for idx, cw, is_active, target_url in targets:
                    try:
                        if getattr(cw, "IsDisposed", True):
                            continue
                        core_obj = getattr(cw, "CoreWebView2", None)
                        if core_obj is None:
                            continue
                        self._register_1080p_init_script_ui(core_obj, idx, norm, False)
                        try:
                            core_obj.ExecuteScriptAsync(cfg_js)
                        except Exception:
                            pass

                        def _after_cdp(
                            _cw: Any = cw,
                            _idx: int = idx,
                            _was_active: bool = is_active,
                            _url: str = target_url,
                        ) -> None:
                            if not _was_active or getattr(_cw, "IsDisposed", True):
                                return
                            core_now = getattr(_cw, "CoreWebView2", None)
                            if core_now is None:
                                return
                            with self._lock:
                                still_active = (
                                    self._is_slot_active_locked(_idx)
                                    and self._slots[_idx]["url"] == _url
                                )
                            if still_active:
                                try:
                                    core_now.Reload()
                                except Exception:
                                    pass

                        self._apply_slot_1080p_cdp_ui(form, core_obj, idx, on_done=_after_cdp)
                    except Exception:
                        pass

            self._invoke_ui(_apply_ui)
        return norm

    def _handle_navigation_starting(self, core_obj: Any, slot_idx: int, uri: str) -> bool:
        """Cancel naverliveconnector external protocol prompts (when 1080p bypass is on) and stale inactive navigations."""
        idx = validate_slot_index(slot_idx)
        target = str(uri or "").strip().lower()
        with self._lock:
            is_active = self._is_slot_active_locked(idx)
            mode = self._live_1080p_mode
            trigger_fallback = False
            if target.startswith("naverliveconnector:") and mode != "off":
                if mode == "auto" and is_active and not self._slots[idx].get("fallback_1080p_active"):
                    self._slots[idx]["fallback_1080p_active"] = True
                    trigger_fallback = True
                block_connector = True
            else:
                block_connector = False

        if block_connector:
            if trigger_fallback and core_obj is not None:
                try:
                    core_obj.ExecuteScriptAsync(
                        "window.__chzzkActivate1080pFallback && window.__chzzkActivate1080pFallback('connector_scheme');"
                    )
                except Exception:
                    pass
            return True

        if not is_active and target != "about:blank":
            if core_obj is not None:
                try:
                    core_obj.IsMuted = True
                except Exception:
                    pass
            return True
        return False

    def _apply_layout_ui(self, form: Any) -> None:
        if form is None or getattr(form, "IsDisposed", True):
            return
        from System.Drawing import Rectangle

        with self._lock:
            live_mode = self._live_mode
            slot_count = self._slot_count
            drag_active = self._drag_active
            fs_slot = self._fullscreen_slot
            snapshot = [
                {
                    "index": s["index"],
                    "active": s["active"],
                    "webview": s["webview"],
                }
                for s in self._slots
            ]

        cw_total = max(0, int(form.ClientSize.Width))
        ch_total = max(0, int(form.ClientSize.Height))

        for entry in snapshot:
            idx = entry["index"]
            cw = entry["webview"]
            if cw is None or getattr(cw, "IsDisposed", True):
                continue

            if not live_mode or not entry["active"] or idx >= slot_count:
                self._silence_webview_ui(cw, force_blank=True)
                continue

            core_obj = getattr(cw, "CoreWebView2", None)
            if core_obj is not None:
                try:
                    core_obj.IsMuted = False
                except Exception:
                    pass

            if fs_slot == idx:
                cw.Bounds = Rectangle(0, 0, cw_total, ch_total)
                cw.Visible = True
                cw.BringToFront()
                continue

            x, y, w, h = self._calc_slot_rect_ui(form, idx)
            cw.Bounds = Rectangle(x, y, w, h)
            if w > 0 and h > 0:
                cw.Visible = True
                if drag_active or (fs_slot is not None and fs_slot != idx):
                    cw.SendToBack()
                else:
                    cw.BringToFront()
            else:
                cw.Visible = False
                cw.SendToBack()

    def _ensure_slot_webview_ui(self, form: Any, slot_idx: int) -> Any:
        with self._lock:
            existing = self._slots[slot_idx]["webview"]
            theme = self._theme
        if existing is not None and not getattr(existing, "IsDisposed", True):
            return existing

        browser = getattr(form, "browser", None)
        main_wv = getattr(browser, "webview", None) if browser is not None else None
        core = getattr(main_wv, "CoreWebView2", None) if main_wv is not None else None
        env = getattr(core, "Environment", None) if core is not None else None
        if env is None:
            return None

        self._ensure_form_hooks_ui(form)

        from Microsoft.Web.WebView2.WinForms import WebView2
        from System.Drawing import Color, Rectangle

        cw = WebView2()
        r, g, b = _theme_hex(theme)
        cw.DefaultBackgroundColor = Color.FromArgb(255, r, g, b)
        x, y, w, h = self._calc_slot_rect_ui(form, slot_idx)
        cw.Bounds = Rectangle(x, y, max(1, w), max(1, h))
        cw.Visible = False

        def _on_init(sender: Any, args: Any) -> None:
            if not getattr(args, "IsSuccess", False):
                return
            try:
                core_obj = sender.CoreWebView2
                try:
                    core_obj.IsMuted = True
                except Exception:
                    pass
                settings = core_obj.Settings
                settings.AreDefaultContextMenusEnabled = True
                settings.IsStatusBarEnabled = False
                settings.IsSwipeNavigationEnabled = False
                settings.AreDevToolsEnabled = False
                settings.IsZoomControlEnabled = True
                settings.IsScriptEnabled = True
                settings.IsWebMessageEnabled = True
                default_ua = ""
                try:
                    default_ua = str(getattr(settings, "UserAgent", "") or "")
                except Exception:
                    default_ua = ""
                browser_ver = ""
                try:
                    browser_ver = str(getattr(env, "BrowserVersionString", "") or "")
                except Exception:
                    browser_ver = ""
                with self._lock:
                    self._slots[slot_idx]["default_user_agent"] = default_ua
                    self._slots[slot_idx]["browser_version"] = browser_ver
                    init_1080p_mode = self._live_1080p_mode
                    init_1080p_fb = bool(self._slots[slot_idx].get("fallback_1080p_active", False))
                self._register_1080p_init_script_ui(core_obj, slot_idx, init_1080p_mode, init_1080p_fb)
                try:
                    core_obj.AddScriptToExecuteOnDocumentCreatedAsync(LIVE_INIT_DOCUMENT_JS)
                except Exception:
                    pass

                def _on_web_message(_s: Any, wm_args: Any) -> None:
                    try:
                        raw_msg = wm_args.TryGetWebMessageAsString()
                    except Exception:
                        raw_msg = getattr(wm_args, "WebMessageAsJson", "")
                    if raw_msg:
                        self._handle_slot_web_message(slot_idx, str(raw_msg))

                def _on_new_window(nw_sender: Any, nw_args: Any) -> None:
                    try:
                        nw_args.set_Handled(True)
                    except Exception:
                        try:
                            nw_args.Handled = True
                        except Exception:
                            pass
                    try:
                        uri = str(nw_args.get_Uri())
                    except Exception:
                        uri = str(getattr(nw_args, "Uri", ""))
                    self._handle_new_window_request(nw_sender, slot_idx, uri)

                def _on_fullscreen_changed(fs_sender: Any, _fs_args: Any) -> None:
                    is_fs = bool(getattr(fs_sender, "ContainsFullScreenElement", False))
                    with self._lock:
                        self._fullscreen_slot = slot_idx if is_fs else None
                    self._apply_layout_ui(form)

                def _on_dom_content_loaded(dom_sender: Any, _dom_args: Any) -> None:
                    try:
                        src = str(dom_sender.Source or "")
                    except Exception:
                        src = ""
                    if not src.startswith("https://chzzk.naver.com/"):
                        return
                    with self._lock:
                        hide_ranking = self._hide_chat_ranking
                    try:
                        dom_sender.ExecuteScriptAsync(build_hide_chat_ranking_js(hide_ranking))
                    except Exception:
                        pass

                def _on_nav_starting(ns_sender: Any, ns_args: Any) -> None:
                    try:
                        uri = str(getattr(ns_args, "Uri", "") or "")
                    except Exception:
                        uri = ""
                    if self._handle_navigation_starting(ns_sender, slot_idx, uri):
                        try:
                            ns_args.set_Cancel(True)
                        except Exception:
                            try:
                                ns_args.Cancel = True
                            except Exception:
                                pass

                def _on_nav_completed(nav_sender: Any, nav_args: Any) -> None:
                    if not getattr(nav_args, "IsSuccess", True):
                        return
                    try:
                        src = str(nav_sender.Source)
                    except Exception:
                        src = ""
                    if not src:
                        return
                    self._handle_slot_live_url(nav_sender, slot_idx, src, is_spa=False)

                def _on_source_changed(src_sender: Any, src_args: Any) -> None:
                    if getattr(src_args, "IsNewDocument", True):
                        return
                    try:
                        src = str(src_sender.Source or "")
                    except Exception:
                        src = ""
                    if not src:
                        return
                    self._handle_slot_live_url(src_sender, slot_idx, src, is_spa=True)

                core_obj.NewWindowRequested += _on_new_window
                core_obj.ContainsFullScreenElementChanged += _on_fullscreen_changed
                core_obj.DOMContentLoaded += _on_dom_content_loaded
                core_obj.NavigationStarting += _on_nav_starting
                core_obj.NavigationCompleted += _on_nav_completed
                core_obj.SourceChanged += _on_source_changed
                core_obj.WebMessageReceived += _on_web_message
                self._event_refs.extend(
                    [
                        _on_new_window,
                        _on_fullscreen_changed,
                        _on_dom_content_loaded,
                        _on_nav_starting,
                        _on_nav_completed,
                        _on_source_changed,
                        _on_web_message,
                    ]
                )
            except Exception:
                return

            with self._lock:
                slot = self._slots[slot_idx]
                slot["ready"] = True
                is_active = self._is_slot_active_locked(slot_idx)
                pending = slot["pending_url"] or (slot["url"] if is_active else "")
                slot["pending_url"] = ""
                slot["muted"] = not (is_active and bool(pending))
                drag_active = self._drag_active

            if is_active and pending:
                def _start_initial_nav() -> None:
                    if getattr(sender, "IsDisposed", True):
                        return
                    core_now = getattr(sender, "CoreWebView2", None)
                    if core_now is None:
                        return
                    with self._lock:
                        still_ok = (
                            self._is_slot_active_locked(slot_idx)
                            and self._slots[slot_idx]["url"] == pending
                        )
                        cur_drag = self._drag_active
                    if not still_ok:
                        self._silence_webview_ui(sender, force_blank=True)
                        return
                    try:
                        core_now.Resume()
                    except Exception:
                        pass
                    try:
                        core_now.IsMuted = False
                    except Exception:
                        pass
                    core_now.Navigate(pending)
                    self._apply_layout_ui(form)
                    if cur_drag:
                        sender.SendToBack()

                self._apply_slot_1080p_cdp_ui(form, sender.CoreWebView2, slot_idx, on_done=_start_initial_nav)
            else:
                self._apply_slot_1080p_cdp_ui(form, sender.CoreWebView2, slot_idx)
                self._silence_webview_ui(sender, force_blank=True)

        cw.CoreWebView2InitializationCompleted += _on_init
        self._event_refs.append(_on_init)

        with self._lock:
            slot = self._slots[slot_idx]
            slot["webview"] = cw
            slot["ready"] = False
            slot["webview_created"] = True
            slot["created_webview_count"] += 1

        form.Controls.Add(cw)
        cw.SendToBack()
        cw.EnsureCoreWebView2Async(env)
        return cw

    @staticmethod
    def _clear_slot_dict(slot: dict[str, Any]) -> None:
        slot["active"] = False
        slot["channel_id"] = ""
        slot["channel_name"] = ""
        slot["live_title"] = ""
        slot["url"] = ""
        slot["pending_url"] = ""
        slot["last_nav_url"] = ""
        slot["auto_setup_pending"] = False
        slot["muted"] = True
        slot["player_muted"] = False
        slot["audio_pan"] = "stereo"
        slot["detected_follow"] = None
        slot["detected_notification"] = None
        slot["latency_stats"] = None
        slot["_last_dispatched_lat_sig"] = None
        slot["last_latency_reload_at"] = 0.0
        slot["fallback_1080p_active"] = False

    def set_slot_count(
        self,
        slot_count: int,
        layout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm_count = _normalize_slot_count(slot_count)
        trimmed: list[tuple[Any, bool]] = []
        with self._lock:
            self._slot_count = norm_count
            if layout is not None:
                self._layout = self._normalize_layout(layout)
            for idx, slot in enumerate(self._slots):
                if idx >= norm_count:
                    self._clear_slot_dict(slot)
                    if self._fullscreen_slot == idx:
                        self._fullscreen_slot = None
                    if slot["webview"] is not None:
                        trimmed.append((slot["webview"], bool(slot["ready"])))

        def _sync_ui() -> None:
            for cw, _ready in trimmed:
                self._silence_webview_ui(cw, force_blank=True)
            self._apply_layout_ui(self._window.native)

        self._invoke_ui(_sync_ui)
        self._sync_audio_pan()
        return self.get_state()

    def set_live_mode(
        self,
        enabled: bool,
        layout: dict[str, Any] | None = None,
        mode: str = "horizontal",
        slot_count: int | None = None,
    ) -> dict[str, Any]:
        flag = bool(enabled)
        norm_mode = ("vertical" if str(mode or "").lower() == "vertical" else "horizontal") if flag else "off"
        cleared_slots: list[tuple[Any, bool]] = []
        with self._lock:
            self._live_mode = flag
            self._layout_mode = norm_mode
            if slot_count is not None:
                self._slot_count = _normalize_slot_count(slot_count)
            if layout is not None:
                self._layout = self._normalize_layout(layout)
            if not flag:
                self._drag_active = False
                self._fullscreen_slot = None
                for slot in self._slots:
                    self._clear_slot_dict(slot)
                    if slot["webview"] is not None:
                        cleared_slots.append((slot["webview"], bool(slot["ready"])))
            else:
                for idx, slot in enumerate(self._slots):
                    if idx >= self._slot_count:
                        self._clear_slot_dict(slot)
                        if self._fullscreen_slot == idx:
                            self._fullscreen_slot = None
                        if slot["webview"] is not None:
                            cleared_slots.append((slot["webview"], bool(slot["ready"])))

        def _sync_ui() -> None:
            form = self._window.native
            for cw, _ready in cleared_slots:
                self._silence_webview_ui(cw, force_blank=True)
            self._apply_layout_ui(form)

        self._invoke_ui(_sync_ui)
        self._sync_audio_pan()
        return self.get_state()

    def update_layout(self, layout: dict[str, Any] | None) -> dict[str, Any]:
        norm = self._normalize_layout(layout)
        with self._lock:
            self._layout = norm

        def _apply() -> None:
            self._apply_layout_ui(self._window.native)

        self._invoke_ui(_apply)
        return self.get_state()

    def set_drag_active(self, active: bool) -> dict[str, Any]:
        flag = bool(active)
        with self._lock:
            self._drag_active = flag

        def _apply() -> None:
            self._apply_layout_ui(self._window.native)

        self._invoke_ui(_apply)
        return self.get_state()

    def load_slot(
        self,
        slot_idx: int,
        channel_id: str,
        channel_name: str = "",
        live_title: str = "",
        layout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        idx = validate_slot_index(slot_idx)
        cid = str(channel_id or "").strip()
        if not CHANNEL_ID_RE.match(cid):
            return {"ok": False, "error": "유효하지 않은 채널 ID입니다.", "state": self.get_state()}

        url = f"https://chzzk.naver.com/live/{cid}"
        out_of_range = False
        with self._lock:
            if idx >= self._slot_count:
                out_of_range = True
            else:
                self._live_mode = True
                if self._layout_mode == "off":
                    self._layout_mode = "horizontal"
                self._drag_active = False
                self._fullscreen_slot = None
                if layout is not None:
                    self._layout = self._normalize_layout(layout)
                slot = self._slots[idx]
                slot["active"] = True
                slot["channel_id"] = cid
                slot["channel_name"] = str(channel_name or "")
                slot["live_title"] = str(live_title or "")
                slot["url"] = url
                slot["pending_url"] = url
                slot["auto_setup_pending"] = True
                slot["muted"] = False
                slot["player_muted"] = False
                slot["detected_follow"] = None
                slot["detected_notification"] = None
                slot["latency_stats"] = None
                slot["_last_dispatched_lat_sig"] = None
                slot["fallback_1080p_active"] = False
                self._latency_dispatch_pending.pop(idx, None)
                slot["load_count"] += 1
        if out_of_range:
            return {
                "ok": False,
                "error": "현재 설정된 라이브 화면 개수 범위를 벗어났습니다.",
                "state": self.get_state(),
            }

        def _load_ui() -> None:
            form = self._window.native
            cw = self._ensure_slot_webview_ui(form, idx)
            if cw is None or getattr(cw, "IsDisposed", True):
                return
            with self._lock:
                slot = self._slots[idx]
                still_active = self._is_slot_active_locked(idx)
                current_url = slot["url"]
                ready = bool(slot["ready"] and getattr(cw, "CoreWebView2", None) is not None)
                if ready and still_active and current_url == url:
                    slot["pending_url"] = ""
                    slot["muted"] = False
            if not still_active:
                self._silence_webview_ui(cw, force_blank=True)
                self._apply_layout_ui(form)
                return
            if current_url != url:
                return
            if ready:
                try:
                    cw.CoreWebView2.Resume()
                except Exception:
                    pass
                try:
                    cw.CoreWebView2.IsMuted = False
                except Exception:
                    pass
                try:
                    cur_src = str(cw.CoreWebView2.Source or "").rstrip("/")
                except Exception:
                    cur_src = ""
                if cur_src == url.rstrip("/"):
                    cw.CoreWebView2.Reload()
                else:
                    cw.CoreWebView2.Navigate(url)
            self._apply_layout_ui(form)

        self._invoke_ui(_load_ui)
        self._sync_audio_pan()
        return {"ok": True, "slot": idx, "url": url, "state": self.get_state()}

    def reload_slot(self, slot_idx: int) -> dict[str, Any]:
        idx = validate_slot_index(slot_idx)
        with self._lock:
            slot = self._slots[idx]
            active = slot["active"]
            url = slot["url"]
            if active and url:
                slot["auto_setup_pending"] = True
                slot["player_muted"] = False
                slot["fallback_1080p_active"] = False
                slot["latency_stats"] = None
                slot["_last_dispatched_lat_sig"] = None
                self._latency_dispatch_pending.pop(idx, None)
        if not active or not url:
            return {"ok": False, "error": "활성화된 방송이 없습니다.", "state": self.get_state()}

        def _reload_ui() -> None:
            with self._lock:
                cw = self._slots[idx]["webview"]
                ready = bool(self._slots[idx]["ready"])
                still_active = self._is_slot_active_locked(idx) and self._slots[idx]["url"] == url
            if cw is None or getattr(cw, "IsDisposed", True):
                return
            if not still_active:
                self._silence_webview_ui(cw, force_blank=True)
                return
            if ready and getattr(cw, "CoreWebView2", None) is not None:
                try:
                    cw.CoreWebView2.IsMuted = False
                except Exception:
                    pass
                try:
                    cur_src = str(cw.CoreWebView2.Source or "").rstrip("/")
                except Exception:
                    cur_src = ""
                if cur_src == url.rstrip("/"):
                    cw.CoreWebView2.Reload()
                else:
                    cw.CoreWebView2.Navigate(url)

        self._invoke_ui(_reload_ui)
        self._sync_audio_pan()
        return {"ok": True, "slot": idx, "state": self.get_state()}

    def close_slot(self, slot_idx: int) -> dict[str, Any]:
        idx = validate_slot_index(slot_idx)
        with self._lock:
            slot = self._slots[idx]
            slot["active"] = False
            slot["channel_id"] = ""
            slot["channel_name"] = ""
            slot["live_title"] = ""
            slot["url"] = ""
            slot["pending_url"] = ""
            slot["last_nav_url"] = ""
            slot["auto_setup_pending"] = False
            slot["muted"] = True
            slot["player_muted"] = False
            slot["audio_pan"] = "stereo"
            slot["detected_follow"] = None
            slot["detected_notification"] = None
            slot["latency_stats"] = None
            slot["_last_dispatched_lat_sig"] = None
            slot["last_latency_reload_at"] = 0.0
            slot["fallback_1080p_active"] = False
            self._latency_dispatch_pending.pop(idx, None)
            if self._fullscreen_slot == idx:
                self._fullscreen_slot = None

        def _close_ui() -> None:
            with self._lock:
                cw = self._slots[idx]["webview"]
            self._silence_webview_ui(cw, force_blank=True)
            self._apply_layout_ui(self._window.native)

        self._invoke_ui(_close_ui)
        self._sync_audio_pan()
        return {"ok": True, "slot": idx, "state": self.get_state()}

    def inspect_slot_player(self, slot_idx: int, timeout: float = 4.0) -> dict[str, Any]:
        idx = validate_slot_index(slot_idx)
        with self._lock:
            cw = self._slots[idx]["webview"]
            ready = bool(self._slots[idx]["ready"])
        if cw is None or not ready:
            return {}

        ev = threading.Event()
        holder: dict[str, Any] = {}

        def _eval_ui() -> None:
            try:
                if getattr(cw, "IsDisposed", True) or getattr(cw, "CoreWebView2", None) is None:
                    ev.set()
                    return
                from System import Action, String
                from System.Threading.Tasks import Task

                def _on_done(task: Any) -> None:
                    try:
                        raw = json.loads(task.Result)
                        parsed = json.loads(raw) if isinstance(raw, str) else raw
                        if isinstance(parsed, dict):
                            holder["data"] = parsed
                    except Exception:
                        pass
                    ev.set()

                cw.CoreWebView2.ExecuteScriptAsync(_INSPECT_PLAYER_JS).ContinueWith(Action[Task[String]](_on_done))
            except Exception:
                ev.set()

        if not self._invoke_ui(_eval_ui):
            return {}
        ev.wait(timeout)
        return holder.get("data", {})

    def _handle_slot_live_url(
        self,
        core_obj: Any,
        slot_idx: int,
        src: str,
        *,
        is_spa: bool = False,
    ) -> bool:
        """Apply live player/chat/follow/latency scripts when a slot enters or reloads any CHZZK live URL."""
        idx = validate_slot_index(slot_idx)
        cid = extract_live_channel_id(src)
        with self._lock:
            slot = self._slots[idx]
            prev_nav_url = str(slot.get("last_nav_url") or "")
            prev_cid = str(slot.get("channel_id") or "")
            slot["last_nav_url"] = src
            if not self._is_slot_active_locked(idx):
                inactive_non_blank = str(src or "").strip().lower() != "about:blank"
            else:
                inactive_non_blank = False
            if inactive_non_blank or not (self._is_slot_active_locked(idx) and cid):
                pass
            else:
                inactive_non_blank = False
        if inactive_non_blank:
            if core_obj is not None:
                self._silence_core_ui(core_obj, force_blank=True)
            return False

        with self._lock:
            slot = self._slots[idx]
            is_slot_active = self._is_slot_active_locked(idx)
            if not (is_slot_active and cid):
                should_suspend = (
                    not is_spa
                    and not is_slot_active
                    and str(src or "").strip().lower() == "about:blank"
                )
            else:
                should_suspend = False
        if should_suspend:
            if core_obj is not None:
                try:
                    core_obj.TrySuspendAsync()
                except Exception:
                    pass
            return False

        with self._lock:
            slot = self._slots[idx]
            if not (self._is_slot_active_locked(idx) and cid):
                return False
            if is_spa:
                prev_live_cid = extract_live_channel_id(prev_nav_url)
                if prev_live_cid == cid and not slot["auto_setup_pending"]:
                    return False

            canonical_url = f"https://chzzk.naver.com/live/{cid}"
            channel_changed = cid != prev_cid
            slot["channel_id"] = cid
            slot["url"] = canonical_url
            slot["auto_setup_pending"] = False
            slot["auto_setup_count"] += 1
            slot["muted"] = False
            if channel_changed:
                slot["channel_name"] = ""
                slot["live_title"] = ""
                slot["player_muted"] = False
                slot["detected_follow"] = None
                slot["detected_notification"] = None
                slot["latency_stats"] = None
                slot["_last_dispatched_lat_sig"] = None
                slot["fallback_1080p_active"] = False
                self._latency_dispatch_pending.pop(idx, None)
            latency_cfg_json = json.dumps(self._latency_config)
            hide_ranking = self._hide_chat_ranking
            mode_1080p = self._live_1080p_mode
            fb_1080p = bool(slot.get("fallback_1080p_active", False))
            nav_cb = self._on_slot_navigated if channel_changed else None

        current_pans = self._sync_audio_pan()
        current_pan = current_pans[idx] if idx < len(current_pans) else "stereo"

        if nav_cb is not None:
            threading.Thread(target=nav_cb, args=(idx, cid), daemon=True).start()

        if core_obj is not None:
            for script in (
                build_hide_chat_ranking_js(hide_ranking),
                LIVE_FOLLOW_DETECT_JS,
                f"window.__chzzkLatencyConfig = {latency_cfg_json};\n{LIVE_LATENCY_MONITOR_JS}",
                build_audio_pan_js(current_pan),
                build_auto_setup_js(2500 if is_spa else 0, mode_1080p, fb_1080p),
            ):
                try:
                    core_obj.ExecuteScriptAsync(script)
                except Exception:
                    pass
        return True

    def _handle_new_window_request(self, core_obj: Any, slot_idx: int, uri: str) -> str:
        """Keep CHZZK live links inside the live slot so settings still apply; route other URLs externally."""
        idx = validate_slot_index(slot_idx)
        target_uri = str(uri or "").strip()
        if target_uri.lower().startswith("naverliveconnector:"):
            with self._lock:
                if self._live_1080p_mode != "off":
                    return "ignored"
        cid = extract_live_channel_id(target_uri)
        if cid:
            nav_cb: Callable[[int, str], Any] | None = None
            canonical_url = f"https://chzzk.naver.com/live/{cid}"
            in_slot = False
            with self._lock:
                slot = self._slots[idx]
                if self._is_slot_active_locked(idx):
                    in_slot = True
                    slot["channel_id"] = cid
                    slot["channel_name"] = ""
                    slot["live_title"] = ""
                    slot["url"] = canonical_url
                    slot["auto_setup_pending"] = True
                    slot["muted"] = False
                    slot["player_muted"] = False
                    slot["detected_follow"] = None
                    slot["detected_notification"] = None
                    slot["latency_stats"] = None
                    slot["_last_dispatched_lat_sig"] = None
                    slot["fallback_1080p_active"] = False
                    self._latency_dispatch_pending.pop(idx, None)
                    nav_cb = self._on_slot_navigated
            if in_slot:
                if core_obj is not None:
                    try:
                        core_obj.Resume()
                    except Exception:
                        pass
                    try:
                        core_obj.Navigate(canonical_url)
                    except Exception:
                        pass
                if nav_cb is not None:
                    threading.Thread(target=nav_cb, args=(idx, cid), daemon=True).start()
                self._sync_audio_pan()
                return "slot"

        if target_uri and self._on_open_external_url is not None:
            threading.Thread(
                target=self._on_open_external_url,
                args=(target_uri,),
                daemon=True,
            ).start()
            return "external"
        return "ignored"

    def set_hide_chat_ranking(self, enabled: bool) -> bool:
        """Toggle CHZZK weekly donation/power chat ranking visibility across all live slots."""
        flag = bool(enabled)
        with self._lock:
            self._hide_chat_ranking = flag
            webviews = [
                s["webview"]
                for s in self._slots
                if s["webview"] is not None and s["ready"]
            ]

        if webviews:
            js = build_hide_chat_ranking_js(flag)

            def _apply_ranking() -> None:
                for cw in webviews:
                    try:
                        if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                            cw.CoreWebView2.ExecuteScriptAsync(js)
                    except Exception:
                        pass

            self._invoke_ui(_apply_ranking)
        return flag

    def set_audio_stereo_split(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable automatic L/R stereo separation when exactly 2 live streams play."""
        flag = bool(enabled)
        with self._lock:
            self._audio_stereo_split = flag
        self._sync_audio_pan()
        return self.get_state()

    def _sync_audio_pan(self, force_slot: int | None = None) -> list[str]:
        to_apply: list[tuple[Any, str]] = []
        notify_cb: Callable[[list[str]], Any] | None = None
        with self._lock:
            new_pans = compute_slot_audio_pans(
                self._audio_stereo_split,
                self._live_mode,
                self._slot_count,
                self._slots,
            )
            prev_pans = list(self._slot_audio_pans)
            self._slot_audio_pans = list(new_pans)
            for i, pan in enumerate(new_pans):
                slot = self._slots[i]
                old_pan = slot.get("audio_pan", "stereo")
                slot["audio_pan"] = pan
                if (
                    (pan != old_pan or force_slot == i)
                    and slot["active"]
                    and slot["webview"] is not None
                    and slot["ready"]
                ):
                    to_apply.append((slot["webview"], pan))
            if new_pans != prev_pans and self._on_audio_pan_changed is not None:
                notify_cb = self._on_audio_pan_changed

        if to_apply:
            def _apply_pan_ui() -> None:
                for cw, pan in to_apply:
                    try:
                        if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                            js = f"window.__chzzkSetAudioPan && window.__chzzkSetAudioPan({json.dumps(pan)});"
                            cw.CoreWebView2.ExecuteScriptAsync(js)
                    except Exception:
                        pass

            self._invoke_ui(_apply_pan_ui)

        if notify_cb is not None:
            pans_copy = list(new_pans)
            threading.Thread(target=notify_cb, args=(pans_copy,), daemon=True).start()
        return list(new_pans)

    def navigate_slot_script(self, slot_idx: int, url: str) -> dict[str, Any]:
        """Navigate an active slot via window.location.assign to exercise real in-slot live link navigation."""
        idx = validate_slot_index(slot_idx)
        target = str(url or "").strip()
        if not target.startswith("https://chzzk.naver.com/"):
            return {"ok": False, "error": "유효하지 않은 CHZZK URL입니다."}
        with self._lock:
            slot = self._slots[idx]
            active = bool(slot["active"])
            cw = slot["webview"]
            ready = bool(slot["ready"])
        if not active or cw is None or not ready:
            return {"ok": False, "error": "활성화된 방송 창이 없습니다."}

        js = f"window.location.assign({json.dumps(target)});"

        def _nav_ui() -> None:
            try:
                if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                    cw.CoreWebView2.ExecuteScriptAsync(js)
            except Exception:
                pass

        self._invoke_ui(_nav_ui)
        return {"ok": True, "slot": idx, "url": target}

    def set_slot_video_muted_script(self, slot_idx: int, muted: bool) -> dict[str, Any]:
        """Set HTML5 video.muted in an active slot for smoke-testing automatic L/R stereo fallback."""
        idx = validate_slot_index(slot_idx)
        flag = bool(muted)
        with self._lock:
            slot = self._slots[idx]
            active = bool(slot["active"])
            cw = slot["webview"]
            ready = bool(slot["ready"])
        if not active or cw is None or not ready:
            return {"ok": False, "error": "활성화된 방송 창이 없습니다."}

        js = (
            "(() => {"
            " const v = Array.from(document.querySelectorAll('video'))"
            "   .find((el) => !el.closest('#midAdPlayerWrapper, [id*=\"AdPlayer\"]'));"
            f" if (v) {{ v.muted = {'true' if flag else 'false'};"
            f"   if (!{'true' if flag else 'false'} && v.volume <= 0.001) v.volume = 0.3;"
            "   v.dispatchEvent(new Event('volumechange')); return true; }"
            " return false;"
            "})();"
        )

        def _mute_ui() -> None:
            try:
                if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                    cw.CoreWebView2.ExecuteScriptAsync(js)
            except Exception:
                pass

        self._invoke_ui(_mute_ui)
        return {"ok": True, "slot": idx, "muted": flag}

    def set_latency_config(self, config: dict[str, Any] | None) -> dict[str, Any]:
        """Update latency monitoring/auto-correction config and push to active WebView2 slots."""
        norm = _normalize_latency_config(config)
        with self._lock:
            if (not isinstance(config, dict) or "serverClockOffsetMs" not in config) and self._latency_config.get("serverClockOffsetMs") is not None:
                norm["serverClockOffsetMs"] = self._latency_config.get("serverClockOffsetMs")
            self._latency_config = norm
            webviews = [
                s["webview"]
                for s in self._slots
                if s["active"] and s["webview"] is not None and s["ready"]
            ]

        if webviews:
            js = f"window.__chzzkLatencyConfig = {json.dumps(norm)};"

            def _apply_cfg() -> None:
                for cw in webviews:
                    try:
                        if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                            cw.CoreWebView2.ExecuteScriptAsync(js)
                    except Exception:
                        pass

            self._invoke_ui(_apply_cfg)
        return dict(norm)

    def catchup_slot(
        self,
        slot_idx: int,
        mode: str | None = None,
        smooth_speed: float | None = None,
    ) -> dict[str, Any]:
        """Trigger immediate or smooth latency catch-up on an active live slot."""
        idx = validate_slot_index(slot_idx)
        with self._lock:
            slot = self._slots[idx]
            active = bool(slot["active"])
            cw = slot["webview"]
            ready = bool(slot["ready"])
            cfg = dict(self._latency_config)

        if not active:
            return {"ok": False, "error": "활성화된 방송이 없습니다."}
        target_mode = "smooth" if (mode or cfg.get("mode")) == "smooth" else "instant"
        try:
            spd = float(smooth_speed if smooth_speed is not None else cfg.get("smoothSpeed", 1.1))
            spd = max(1.05, min(1.5, round(round(spd * 20) / 20, 2)))
        except (TypeError, ValueError):
            spd = 1.1

        if cw is None or not ready:
            return {"ok": True, "deferred": True, "mode": target_mode, "smoothSpeed": spd}

        eff_cfg = dict(cfg)
        eff_cfg["mode"] = target_mode
        eff_cfg["smoothSpeed"] = spd
        init_js = f"window.__chzzkLatencyConfig = {json.dumps(eff_cfg)};\n{LIVE_LATENCY_MONITOR_JS}"
        js = (
            "(() => {\n"
            "  if (typeof window.__chzzkTriggerLatencyCatchup !== 'function') {\n"
            f"{init_js}\n"
            "  }\n"
            "  return typeof window.__chzzkTriggerLatencyCatchup === 'function' "
            f"? window.__chzzkTriggerLatencyCatchup({json.dumps(target_mode)}, {spd}, false) "
            ": { ok: false };\n"
            "})()"
        )

        def _exec_ui() -> None:
            try:
                if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                    cw.CoreWebView2.ExecuteScriptAsync(js)
            except Exception:
                pass

        self._invoke_ui(_exec_ui)
        return {"ok": True, "slot": idx, "mode": target_mode, "smoothSpeed": spd}

    def sync_slot_notification_state(self, channel_id: str, enabled: bool) -> None:
        """Inform active WebView2 slots showing channel_id when notification state is changed in app UI."""
        cid = str(channel_id or "").strip()
        if not cid:
            return
        flag = bool(enabled)
        targets: list[Any] = []
        with self._lock:
            for slot in self._slots:
                if slot["active"] and slot["channel_id"] == cid:
                    slot["detected_notification"] = flag
                    if slot["webview"] is not None and slot["ready"]:
                        targets.append(slot["webview"])
        if not targets:
            return
        js = f"window.__chzzkSyncNotifFromApp && window.__chzzkSyncNotifFromApp({json.dumps(cid)}, {'true' if flag else 'false'});"

        def _exec_ui() -> None:
            for cw in targets:
                try:
                    if not getattr(cw, "IsDisposed", True) and getattr(cw, "CoreWebView2", None) is not None:
                        cw.CoreWebView2.ExecuteScriptAsync(js)
                except Exception:
                    pass

        self._invoke_ui(_exec_ui)

    def _handle_slot_web_message(self, slot_idx: int, raw_msg: str) -> None:
        """Process follow status or followings list messages sent from an embedded live page WebView2."""
        try:
            idx = validate_slot_index(slot_idx)
            parsed = json.loads(raw_msg)
            if isinstance(parsed, str):
                parsed = json.loads(parsed)
        except Exception:
            return
        if not isinstance(parsed, dict):
            return
        msg_type = parsed.get("type")
        if msg_type == "chzzk_follow_status":
            cid = str(parsed.get("channelId") or "").strip()
            following = parsed.get("following")
            if not cid or not isinstance(following, bool):
                return
            raw_notif = parsed.get("notification")
            notif: bool | None = (
                False
                if not following
                else (raw_notif if isinstance(raw_notif, bool) else None)
            )

            with self._lock:
                slot = self._slots[idx]
                if not slot["active"] or slot["channel_id"] != cid:
                    return
                slot["detected_follow"] = following
                if notif is not None:
                    slot["detected_notification"] = notif
                cb = self._on_follow_status

            if cb is not None:
                def _dispatch_follow() -> None:
                    try:
                        cb(idx, cid, following, notif)  # type: ignore[call-arg]
                    except TypeError:
                        cb(idx, cid, following)  # type: ignore[call-arg]

                threading.Thread(target=_dispatch_follow, daemon=True).start()
        elif msg_type == "chzzk_followed_list":
            raw_ids = parsed.get("channelIds")
            if not isinstance(raw_ids, list):
                return
            ids = [
                str(c).strip()
                for c in raw_ids
                if isinstance(c, str) and CHANNEL_ID_RE.match(c.strip())
            ]
            if not ids:
                return
            raw_nmap = parsed.get("notificationMap")
            notif_map: dict[str, bool] = {}
            if isinstance(raw_nmap, dict):
                for k, v in raw_nmap.items():
                    if isinstance(k, str) and CHANNEL_ID_RE.match(k.strip()) and isinstance(v, bool):
                        notif_map[k.strip()] = v
            with self._lock:
                list_cb = self._on_followed_list
            if list_cb is not None:
                def _dispatch_list() -> None:
                    try:
                        list_cb(ids, notif_map)  # type: ignore[call-arg]
                    except TypeError:
                        list_cb(ids)  # type: ignore[call-arg]

                threading.Thread(target=_dispatch_list, daemon=True).start()
        elif msg_type == "chzzk_latency_stats":
            cid = str(parsed.get("channelId") or "").strip()
            if not cid:
                return
            raw_lat = parsed.get("latencySec")
            lat_val: float | None = None
            if isinstance(raw_lat, (int, float)) and not isinstance(raw_lat, bool) and raw_lat == raw_lat:
                lat_val = max(0.0, round(float(raw_lat), 2))
            raw_buf = parsed.get("bufferSec")
            buf_val: float | None = None
            if isinstance(raw_buf, (int, float)) and not isinstance(raw_buf, bool) and raw_buf == raw_buf:
                buf_val = max(0.0, round(float(raw_buf), 2))
            raw_br = parsed.get("bitrate")
            br_val: int | None = None
            if isinstance(raw_br, (int, float)) and not isinstance(raw_br, bool) and raw_br == raw_br:
                br_val = max(0, int(raw_br))
            raw_rate = parsed.get("playbackRate")
            rate_val = 1.0
            if isinstance(raw_rate, (int, float)) and not isinstance(raw_rate, bool) and raw_rate == raw_rate:
                rate_val = max(0.25, round(float(raw_rate), 2))
            raw_safe_buf = parsed.get("safeBufferSec")
            safe_buf_val: float | None = None
            if isinstance(raw_safe_buf, (int, float)) and not isinstance(raw_safe_buf, bool) and raw_safe_buf == raw_safe_buf:
                safe_buf_val = max(0.0, round(float(raw_safe_buf), 1))
            buf_state_val = str(parsed.get("bufferState") or "")
            stats = {
                "latencySec": lat_val,
                "bufferSec": buf_val,
                "safeBufferSec": safe_buf_val,
                "bufferState": buf_state_val,
                "source": str(parsed.get("source") or ""),
                "resolution": str(parsed.get("resolution") or ""),
                "fps": str(parsed.get("fps") or ""),
                "bitrate": br_val,
                "catchingUp": bool(parsed.get("catchingUp", False)),
                "playbackRate": rate_val,
            }
            disp_sig = (
                round(lat_val, 1) if lat_val is not None else None,
                stats["source"],
                stats["catchingUp"],
                stats["playbackRate"],
                stats["bufferState"],
                stats["safeBufferSec"],
            )
            should_dispatch = False
            with self._lock:
                slot = self._slots[idx]
                if not slot["active"] or slot["channel_id"] != cid:
                    return
                slot["latency_stats"] = stats
                if self._on_latency_stats is not None and disp_sig != slot.get("_last_dispatched_lat_sig"):
                    slot["_last_dispatched_lat_sig"] = disp_sig
                    self._latency_dispatch_pending[idx] = (cid, stats)
                    self._ensure_latency_dispatcher_locked()
                    should_dispatch = True
            if should_dispatch:
                self._latency_dispatch_event.set()
        elif msg_type == "chzzk_latency_reload_needed":
            cid = str(parsed.get("channelId") or "").strip()
            if not cid:
                return
            now_ts = time.time()
            should_reload = False
            with self._lock:
                slot = self._slots[idx]
                if (
                    slot["active"]
                    and slot["channel_id"] == cid
                    and (now_ts - float(slot.get("last_latency_reload_at") or 0.0)) >= 45.0
                ):
                    slot["last_latency_reload_at"] = now_ts
                    should_reload = True
            if should_reload:
                threading.Thread(target=self.reload_slot, args=(idx,), daemon=True).start()
        elif msg_type == "chzzk_audio_state":
            cid = str(parsed.get("channelId") or "").strip()
            muted_val = parsed.get("muted")
            if not cid or not isinstance(muted_val, bool):
                return
            changed = False
            with self._lock:
                slot = self._slots[idx]
                if not slot["active"] or slot["channel_id"] != cid:
                    return
                if bool(slot.get("player_muted", False)) != muted_val:
                    slot["player_muted"] = muted_val
                    changed = True
            if changed:
                self._sync_audio_pan()
        elif msg_type == "chzzk_1080p_fallback":
            cid = str(parsed.get("channelId") or "").strip()
            with self._lock:
                slot = self._slots[idx]
                if not slot["active"] or (cid and slot["channel_id"] != cid):
                    return
                if self._live_1080p_mode == "auto":
                    slot["fallback_1080p_active"] = True

    def update_slot_metadata(
        self,
        slot_idx: int,
        channel_id: str,
        channel_name: str = "",
        live_title: str = "",
    ) -> None:
        """Update cached channel name / title metadata for an active slot without triggering a reload."""
        idx = validate_slot_index(slot_idx)
        cid = str(channel_id or "").strip()
        if not cid:
            return
        with self._lock:
            slot = self._slots[idx]
            if slot["active"] and slot["channel_id"] == cid:
                if channel_name:
                    slot["channel_name"] = str(channel_name)
                if live_title:
                    slot["live_title"] = str(live_title)

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            slots_out = [
                {
                    "index": s["index"],
                    "active": s["active"],
                    "channelId": s["channel_id"],
                    "channelName": s["channel_name"],
                    "liveTitle": s["live_title"],
                    "url": s["url"],
                    "webviewCreated": s["webview_created"],
                    "createdWebviewCount": s["created_webview_count"],
                    "ready": s["ready"],
                    "loadCount": s["load_count"],
                    "lastNavUrl": s["last_nav_url"],
                    "autoSetupPending": s["auto_setup_pending"],
                    "autoSetupCount": s["auto_setup_count"],
                    "muted": bool(s.get("muted", True)),
                    "playerMuted": bool(s.get("player_muted", False)),
                    "audioPan": str(s.get("audio_pan") or "stereo"),
                    "detectedFollow": s["detected_follow"],
                    "detectedNotification": s["detected_notification"],
                    "latencyStats": s["latency_stats"],
                    "fallback1080pActive": bool(s.get("fallback_1080p_active", False)),
                }
                for s in self._slots
            ]
            return {
                "liveMode": self._live_mode,
                "layoutMode": self._layout_mode if self._live_mode else "off",
                "slotCount": self._slot_count,
                "dragActive": self._drag_active,
                "fullscreenSlot": self._fullscreen_slot,
                "hideChatRanking": self._hide_chat_ranking,
                "audioStereoSplit": self._audio_stereo_split,
                "live1080pMode": self._live_1080p_mode,
                "slots": slots_out,
            }
