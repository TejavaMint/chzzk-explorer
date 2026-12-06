"""Naver login window manager and WebView2 HttpOnly cookie extractor."""

from __future__ import annotations

from http.cookies import SimpleCookie
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse
import webview

from app.chzzk_api import ChzzkApiClient
from app.storage import AppStorage


NAVER_LOGIN_URL = "https://nid.naver.com/nidlogin.login?mode=form&url=https%3A%2F%2Fchzzk.naver.com%2Fcategory"
_PENDING_LOGIN_UI_ACTIONS: list[Any] = []


def _silence_login_window(login_win: Any, *, navigate_blank: bool = False) -> None:
    """Mute the secondary login WebView2 window so redirected CHZZK pages never emit audio."""
    try:
        native_form = getattr(login_win, "native", None)
        if native_form is None or getattr(native_form, "IsDisposed", False):
            return
        if hasattr(native_form, "IsHandleCreated") and not native_form.IsHandleCreated:
            return

        act_holder: list[Any] = []

        def _apply() -> None:
            try:
                if getattr(native_form, "IsDisposed", False):
                    return
                browser = getattr(native_form, "browser", None)
                wv = getattr(browser, "webview", None) if browser is not None else None
                core = getattr(wv, "CoreWebView2", None) if wv is not None else None
                if core is None:
                    return
                core.IsMuted = True
                if navigate_blank:
                    try:
                        core.Stop()
                    except Exception:
                        pass
                    try:
                        core.ExecuteScriptAsync(
                            "document.querySelectorAll('video,audio').forEach((m)=>{try{m.muted=true;m.pause();}catch{}});"
                        )
                    except Exception:
                        pass
                    try:
                        core.Navigate("about:blank")
                    except Exception:
                        pass
            except Exception:
                pass
            finally:
                for item in act_holder:
                    try:
                        _PENDING_LOGIN_UI_ACTIONS.remove(item)
                    except ValueError:
                        pass

        if getattr(native_form, "InvokeRequired", False):
            from System import Action

            act = Action(_apply)
            if navigate_blank:
                native_form.Invoke(act)
            else:
                act_holder.append(act)
                _PENDING_LOGIN_UI_ACTIONS.append(act)
                native_form.BeginInvoke(act)
        else:
            _apply()
    except Exception:
        pass


def extract_naver_cookies(raw_cookies: Any) -> dict[str, str]:
    """Extract NID_AUT and NID_SES from pywebview's get_cookies() return value."""
    found: dict[str, str] = {}
    if not raw_cookies:
        return found

    for entry in raw_cookies:
        if isinstance(entry, SimpleCookie):
            for key, morsel in entry.items():
                if key in ("NID_AUT", "NID_SES") and morsel.value:
                    found[key] = morsel.value
        elif isinstance(entry, dict):
            name = entry.get("name")
            value = entry.get("value")
            if name in ("NID_AUT", "NID_SES") and value:
                found[str(name)] = str(value)
            else:
                for key in ("NID_AUT", "NID_SES"):
                    if entry.get(key):
                        found[key] = str(entry[key])
        else:
            name = getattr(entry, "name", None) or getattr(entry, "Name", None)
            value = getattr(entry, "value", None) or getattr(entry, "Value", None)
            if name in ("NID_AUT", "NID_SES") and value:
                found[str(name)] = str(value)

    return found


def _is_chzzk_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == "chzzk.naver.com" or host.endswith(".chzzk.naver.com")


class LoginManager:
    """Coordinates interactive Naver login via a secondary pywebview window."""

    def __init__(self, api_client: ChzzkApiClient, storage: AppStorage) -> None:
        self.api_client = api_client
        self.storage = storage
        self._lock = threading.Lock()
        self._login_window: webview.Window | None = None
        self._stop_event = threading.Event()
        self._state: dict[str, Any] = {
            "inProgress": False,
            "status": "idle",
            "message": "",
            "user": {"loggedIn": False, "nickname": "", "profileImageUrl": "", "userIdHash": ""},
        }

    def get_flow_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def set_user_state(self, user: dict[str, Any]) -> None:
        with self._lock:
            self._state["user"] = user

    def open_naver_login_window(
        self,
        on_success: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Open a secondary pywebview window for Naver login and watch for cookies."""
        with self._lock:
            if self._login_window is not None:
                return {"started": True, "alreadyOpen": True, "message": "로그인 창이 이미 열려 있습니다."}

            self._stop_event.clear()
            self._state.update(
                {
                    "inProgress": True,
                    "status": "waiting_login",
                    "message": "네이버 로그인 창에서 로그인을 완료해주세요.",
                }
            )

        login_win = webview.create_window(
            "네이버 로그인 - 치지직 탐색기",
            NAVER_LOGIN_URL,
            width=520,
            height=760,
            resizable=True,
        )

        with self._lock:
            self._login_window = login_win

        def _on_closed() -> None:
            self._stop_event.set()
            with self._lock:
                self._login_window = None
                if self._state.get("status") not in ("success", "error"):
                    self._state.update(
                        {
                            "inProgress": False,
                            "status": "cancelled",
                            "message": "로그인이 취소되었습니다.",
                        }
                    )

        login_win.events.loaded += lambda: _silence_login_window(login_win, navigate_blank=False)
        login_win.events.closed += _on_closed

        watcher = threading.Thread(
            target=self._watch_login_cookies,
            args=(login_win, on_success),
            daemon=True,
        )
        watcher.start()
        return {"started": True, "alreadyOpen": False, "message": "네이버 로그인 창을 열었습니다."}

    def _watch_login_cookies(
        self,
        login_win: webview.Window,
        on_success: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        while not self._stop_event.is_set():
            time.sleep(0.8)
            if self._stop_event.is_set():
                break
            try:
                current_url = login_win.get_current_url()
            except Exception:
                continue

            if not _is_chzzk_url(current_url):
                continue

            try:
                raw_cookies = login_win.get_cookies()
            except Exception:
                continue

            cookies = extract_naver_cookies(raw_cookies)
            nid_aut = cookies.get("NID_AUT", "")
            nid_ses = cookies.get("NID_SES", "")
            if not (nid_aut and nid_ses):
                continue

            with self._lock:
                self._state.update(
                    {
                        "status": "verifying",
                        "message": "로그인 세션을 확인하는 중입니다...",
                    }
                )

            self.api_client.set_cookies(nid_aut, nid_ses)
            user_status = self.api_client.get_user_status()
            if user_status.get("loggedIn"):
                self.storage.save_auth_cookies(nid_aut, nid_ses)
                self._stop_event.set()
                with self._lock:
                    self._state.update(
                        {
                            "inProgress": False,
                            "status": "success",
                            "message": f"{user_status.get('nickname') or '네이버 계정'}으로 로그인되었습니다.",
                            "user": user_status,
                        }
                    )
                    self._login_window = None
                _silence_login_window(login_win, navigate_blank=True)
                try:
                    login_win.destroy()
                except Exception:
                    pass
                if on_success:
                    try:
                        on_success(user_status)
                    except Exception:
                        pass
                return
            else:
                self.api_client.set_cookies(None, None)

    def login_with_manual_cookies(self, nid_aut: str, nid_ses: str) -> dict[str, Any]:
        """Validate and persist manually supplied NID_AUT / NID_SES cookies."""
        nid_aut = (nid_aut or "").strip()
        nid_ses = (nid_ses or "").strip()
        if not nid_aut or not nid_ses:
            return {"ok": False, "message": "NID_AUT와 NID_SES 값을 모두 입력해주세요."}

        self.api_client.set_cookies(nid_aut, nid_ses)
        user_status = self.api_client.get_user_status()
        if not user_status.get("loggedIn"):
            # Restore previously saved valid cookies if any
            prev = self.storage.load_auth_cookies()
            self.api_client.set_cookies(prev.get("NID_AUT"), prev.get("NID_SES"))
            return {"ok": False, "message": "유효하지 않은 쿠키입니다. 값을 다시 확인해주세요."}

        self.storage.save_auth_cookies(nid_aut, nid_ses)
        with self._lock:
            self._state.update(
                {
                    "inProgress": False,
                    "status": "success",
                    "message": f"{user_status.get('nickname') or '네이버 계정'}으로 로그인되었습니다.",
                    "user": user_status,
                }
            )
        return {"ok": True, "user": user_status, "message": self._state["message"]}

    def logout(self, main_window: webview.Window | None = None) -> dict[str, Any]:
        """Clear saved cookies, API session, and WebView2 cookies."""
        self.storage.clear_auth_cookies()
        self.api_client.set_cookies(None, None)
        if main_window is not None:
            try:
                main_window.clear_cookies()
            except Exception:
                pass
        empty_user = {"loggedIn": False, "nickname": "", "profileImageUrl": "", "userIdHash": ""}
        with self._lock:
            self._state.update(
                {
                    "inProgress": False,
                    "status": "idle",
                    "message": "로그아웃되었습니다.",
                    "user": empty_user,
                }
            )
        return empty_user
