"""Signing in to several accounts from the admin page: the real page and API, hidden browser windows, no muse.ai login.

Run: python3 tests/test_login_windows.py   (needs chromium on PATH)
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
KEY = "m2a_login_fixture"


def main(home):
    os.environ.update(MUSE2API_HOME=home, MUSE2API_KEY=KEY, MUSE2API_PROFILE_ROOT=home, MUSE2API_PUBLIC_BASE="")
    import requests
    import uvicorn
    import app as m
    import login_windows
    from cdp import CDP
    from test_cookie_helper import SECRET, FakeMuse, ProxyServer, assert_cleaned, hidden_browser, sign_in, window

    async def quiet(): return None
    m._keepalive_loop = quiet
    m.engine.start = lambda *_, **__: None
    muse = FakeMuse(home)
    log, wrapper = hidden_browser(home, m.CFG.chromium, muse)
    login_windows.helper.find_chrome = lambda: str(wrapper)
    login_windows.helper.SETTLE = login_windows.helper.STUCK = 2

    ports = []
    for _ in range(2):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); ports.append(s.getsockname()[1])
    port, debug = ports
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(m.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    chrome = subprocess.Popen(
        [m.CFG.chromium, "--headless=new", "--no-first-run", "--remote-allow-origins=*",
         f"--remote-debugging-port={debug}", f"--user-data-dir={home}/admin-page", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            try:
                tabs = requests.get(f"http://127.0.0.1:{debug}/json/list", timeout=1).json()
                page = CDP(next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"], timeout=15)
                break
            except (requests.RequestException, StopIteration):
                time.sleep(.1)

        # Only a signed-in admin on this very computer may open windows here.
        headers = {"Authorization": f"Bearer {KEY}"}
        assert requests.get(f"{base}/admin/login-windows").status_code == 401
        assert requests.post(f"{base}/admin/login-windows", json={"accounts": "1"}).status_code == 401
        away = {**headers, "X-Forwarded-For": "203.0.113.5"}
        assert requests.get(f"{base}/admin/login-windows", headers=away).json()["available"] is False
        assert requests.post(f"{base}/admin/login-windows", headers=away, json={"accounts": "1"}).status_code == 400
        assert not log.read_text()
        print("PASS: windows open only for the admin on this computer")

        js = page.js
        def wait(expr, seconds=30):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if js(f"!!({expr})"): return
                time.sleep(.1)
            raise AssertionError(f"{expr}\n{js('JSON.stringify(logins)')}\n{js('$(`accDialog`).innerText')}")
        page.send("Page.enable"); page.send("Runtime.enable")
        page.send("Page.addScriptToEvaluateOnNewDocument", {"source":
                  f"localStorage.setItem('muse2api_key','{KEY}');localStorage.setItem('muse2api_lang','vi');"
                  "window.__errors=[];addEventListener('error',e=>e.message&&__errors.push(e.message));"})
        page.send("Page.navigate", {"url": f"{base}/admin"})
        wait("typeof goTab==='function' && accountsReady && realKey && logins.available")

        # The window opens on this way of adding accounts; the terminal script is not offered.
        js("openAddAccount();0")
        assert js("$('loginProxies').checkVisibility() && !$('coptTabCli').checkVisibility() && !$('loginProgress').checkVisibility()")
        def fill(text):
            js(f"$('loginProxies').value={text!r};$('loginProxies').dispatchEvent(new Event('input'));0")
            time.sleep(.1)
            return js("$('loginStart').textContent")
        assert [fill(x) for x in ("", "4", "a:1:u:p\n\nb:2:u:p")] == [f"Đăng nhập {n} tài khoản" for n in (1, 4, 2)]
        fill("127.0.0.1:80:u:p\nnot a proxy")
        js("$('loginStart').click();0"); wait("$('loginError').textContent")
        assert js("$('loginError').textContent").startswith("Proxy ở dòng 2 sai định dạng")

        http, socks = ProxyServer("http", target=muse.port), ProxyServer("socks5", target=muse.port)
        good = [f"127.0.0.1:{http.port}:user:{SECRET}", f"shop | socks5://127.0.0.1:{socks.port}:user:{SECRET}"]
        bad = f"127.0.0.1:{http.port}:user:wrong-{SECRET}"
        assert fill("\n".join([good[0], bad, "", good[1]])) == "Đăng nhập 3 tài khoản"
        js("$('loginStart').click();0")
        wait("logins.accounts.map(a=>a.state).join()==='open,failed,open'")
        assert not js("$('loginForm').checkVisibility()") and js("$('loginStop').checkVisibility()")
        shown = js("$('loginProgress').innerText")
        assert all(x in shown for x in ("muse-01", "shop", f"127.0.0.1:{socks.port}", "Chờ đăng nhập", "Chưa được", "HTTP 407")), shown
        assert SECRET not in shown + requests.get(f"{base}/admin/login-windows", headers=headers).text
        assert not re.search(r"[\u4e00-\u9fff]", shown), shown
        again = requests.post(f"{base}/admin/login-windows", headers=headers, json={"accounts": "1"})
        assert again.status_code == 409, again.text

        first, ws1 = window(log, 1); second, ws2 = window(log, 2)
        sign_in(ws2, "cookie-shop")
        wait("logins.accounts[2].state==='done' && accounts.length===1")
        # A reload keeps following the windows that are still open.
        page.send("Page.navigate", {"url": f"{base}/admin"}); time.sleep(.5)
        wait("typeof goTab==='function' && accountsReady && logins.running")
        js("openAddAccount();0")
        assert js("$('loginProgress').checkVisibility()")
        sign_in(ws1, "cookie-1")
        wait("!logins.running && accounts.length===2")
        assert js("$('accDialog').open && $('loginForm').checkVisibility() && $('loginProxies').value") == "1"
        assert js("$('loginNote').textContent") == "Đã nhập 2 tài khoản, 1 chưa được"
        saved = {a["label"]: (a["cookies"]["hatch_sess"], a["proxy"]["server"], a["proxy"]["password"]) for a in m.store.accounts}
        assert saved == {"muse-01": ("cookie-1", f"http://127.0.0.1:{http.port}", SECRET),
                         "shop": ("cookie-shop", f"socks5://127.0.0.1:{socks.port}", SECRET)}, saved
        assert_cleaned((first, second))
        print("PASS: pasted proxies open their own windows, and signed-in accounts are saved with them")

        # What failed stays in the box; once everything worked, the page returns to the account list.
        fill(f"{bad}\nlast | {good[0]}"); js("$('loginStart').click();0")
        wait("logins.accounts.map(a=>a.state).join()==='failed,open'")
        third, ws3 = window(log, 3); sign_in(ws3, "cookie-last"); wait("!logins.running")
        assert js("$('loginProxies').value") == bad
        fill(f"again | {good[0]}"); js("$('loginStart').click();0")
        fourth, ws4 = window(log, 4); sign_in(ws4, "cookie-again")
        wait("!logins.running && !$('accDialog').open && $('tab-pool').classList.contains('active') && accounts.length===4")
        js("openAddAccount();0")
        assert js("$('loginProxies').value") == "" and not js("$('loginProgress').checkVisibility()")
        print("PASS: failed lines stay for another try, a finished batch returns to the accounts")

        # A login that still has to pass a security check stays open and is saved only once it works.
        muse.blocked.add("cookie-check")
        fill(f"checked | {good[0]}"); js("$('loginStart').click();0")
        held, ws5 = window(log, 5); sign_in(ws5, "cookie-check")
        wait("logins.accounts[0].state==='todo'")
        time.sleep(4)
        assert js("logins.running && accounts.length===4"), js("JSON.stringify(logins)")
        shown = js("$('loginList').innerText")
        assert "Còn một bước" in shown and "xác minh bảo mật" in shown, shown
        muse.blocked.clear()
        wait("!logins.running && accounts.length===5")
        assert_cleaned((held,))
        print("PASS: the window stays open until the account is usable")

        # Stop closes every window; so does shutting the app down.
        js("openAddAccount();0"); fill("2"); js("$('loginStart').click();0")
        wait("logins.accounts.map(a=>a.state).join()==='open,open'")
        fifth, _ = window(log, 6); sixth, _ = window(log, 7)
        js("$('loginStop').click();0"); wait("!logins.running")
        assert js("logins.accounts.map(a=>a.state).join()") == "stopped,stopped"
        fill("1"); js("$('loginStart').click();0"); wait("logins.accounts[0].state==='open'")
        seventh, _ = window(log, 8)
        assert js("__errors") == [], js("__errors")
        server.should_exit = True
        for _ in range(150):
            if not m.login_windows.running: break
            time.sleep(.1)
        assert_cleaned((third, fourth, fifth, sixth, seventh))
        assert len(m.store.accounts) == 5
        print("PASS: Stop and closing the app close every sign-in window")
    finally:
        m.login_windows.stop(wait=10)
        chrome.terminate(); chrome.wait(10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        main(folder)
    sys.stdout.flush()
    os._exit(0)
