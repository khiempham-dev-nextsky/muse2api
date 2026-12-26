"""管理页「直接登录」：在运行 muse2api 的这台电脑上，每个账号开一个登录窗口。

窗口、代理和取 cookie 的部分与本机脚本共用 tools/get_muse_cookie.py；
这里只负责在后台线程里运行它，并记录每个账号进行到哪一步。
"""
from __future__ import annotations

import importlib.util
import os
import sys
import threading

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "get_muse_cookie.py")
_spec = importlib.util.spec_from_file_location("get_muse_cookie", _SCRIPT)
helper = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helper)
account_payload = helper.account_payload


def can_show_windows() -> bool:
    """这台机器有没有桌面，并且装了浏览器。"""
    desktop = sys.platform in ("darwin", "win32") or bool(
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return desktop and not os.path.exists("/.dockerenv") and bool(helper.find_chrome())


class LoginWindows:
    """同一时间只有一批；save(label, cookies, proxy) 把登录好的账号存进账号池。"""

    def __init__(self, save):
        self._save = save
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._accounts: list[dict] = []

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def state(self) -> dict:
        with self._lock:
            return {"running": self.running, "stopping": self.running and self._stop.is_set(),
                    "accounts": [dict(a) for a in self._accounts]}

    def start(self, text: str, lang: str, used: set[str]) -> bool:
        """已经有一批在进行时返回 False；清单写错时抛 ValueError。"""
        with self._lock:
            if self.running:
                return False
            helper.LANG = lang
            jobs = helper.read_jobs([line for line in text.splitlines() if line.strip()] or ["1"], "muse", used)
            self._accounts = [{"label": label, "state": "queued", "text": "",
                               "proxy": helper.join_host(proxy["host"], proxy["port"]) if proxy else ""}
                              for label, proxy in jobs]
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(jobs, self._accounts, self._stop),
                                            name="login-windows", daemon=True)
            self._thread.start()
            return True

    def stop(self, wait: float = 0) -> None:
        self._stop.set()
        if wait and self._thread:
            self._thread.join(wait)

    def _run(self, jobs, accounts: list[dict], stop: threading.Event) -> None:
        left = list(accounts)                          # 名称可以重复，按先后顺序对应

        def tell(label: str, state: str, text: str) -> None:
            with self._lock:
                account = next((a for a in left if a["label"] == label), None)
                if account and state in ("open", "todo", "done", "failed"):
                    account.update(state=state, text=text)
                    if state in ("done", "failed"):
                        left.remove(account)

        reason = ""
        try:
            helper.raise_file_limit()
            helper.run(jobs, helper.find_chrome(), self._save, tell, stop)
        except Exception as exc:  # noqa: BLE001 - 写进每个账号的状态里
            reason = str(exc)
        with self._lock:
            for account in left:
                account.update(state="failed" if reason else "stopped", text=reason)
