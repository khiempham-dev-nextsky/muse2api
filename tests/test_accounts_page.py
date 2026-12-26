"""Accounts tab and the add-account window in a real browser against the real API; no muse.ai access."""
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOME = tempfile.mkdtemp(prefix="muse-accounts-", dir=Path.home())
KEY = "m2a_accounts_fixture"
os.environ.update(MUSE2API_HOME=HOME, MUSE2API_KEY=KEY,
                  MUSE2API_PROFILE_ROOT=os.path.join(HOME, "profiles"), MUSE2API_PUBLIC_BASE="")

import requests  # noqa: E402
import uvicorn  # noqa: E402

import app as m  # noqa: E402
from cdp import CDP  # noqa: E402

NOW = int(time.time())
DAY = 86400
QUOTA = {"found": True, "plan": "Free plan", "weekly_used_pct": 85, "weekly_reset": "Jan 2",
         "extra_left": "1B tokens left", "extra_used_pct": 3}
release = threading.Event()                 # holds the fake browser check until the page showed its progress
renewed = []


def fake_renew(aid, *_):
    renewed.append(aid)
    return {"ok": True}


async def no_background_renewal():
    return None


def slow_refresh(*_, **__):
    assert release.wait(15)


m._keepalive_loop = no_background_renewal
m.can_show_windows = lambda: False          # as on a server; test_login_windows.py covers this computer
m._probe_account_sync = fake_renew
m._sync_cookies = lambda aid: True
m.engine.start = lambda *_, **__: None
m.engine.refresh = slow_refresh
m.engine.quota = lambda *_, **__: dict(QUOTA)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def add(label, **fields):
    aid = m.store.add_account({"hatch_sess": "fixture"}, label)["id"]
    expires = fields.pop("cookies_exp", {"hatch_sess": NOW + 20 * DAY + 60, "hatch_vml": NOW + 2 * DAY})
    m.store.get_account(aid).update({"ok": True, "cookies_exp": expires, **fields})
    return aid


port, debug = free_port(), free_port()
server = uvicorn.Server(uvicorn.Config(m.app, host="127.0.0.1", port=port, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
chrome = subprocess.Popen(
    [m.CFG.chromium, "--headless=new", "--no-sandbox", "--no-first-run", "--remote-allow-origins=*",
     f"--remote-debugging-port={debug}", f"--user-data-dir={HOME}/browser", "about:blank"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
page = None
try:
    for _ in range(150):
        try:
            tabs = requests.get(f"http://127.0.0.1:{debug}/json/list", timeout=1).json()
            page = CDP(next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"], timeout=15)
            break
        except (requests.RequestException, StopIteration):
            time.sleep(.1)
    assert page, "browser did not start"
    while not server.started:
        time.sleep(.05)

    page.send("Page.enable")
    page.send("Runtime.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source":
              f"localStorage.setItem('muse2api_key','{KEY}');"
              "localStorage.getItem('muse2api_lang')||localStorage.setItem('muse2api_lang','en');"
              "window.__errors=[];addEventListener('error',e=>e.message&&__errors.push(e.message));"})
    js = page.js

    def wait(expr, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if js(f"!!({expr})"):
                return
            time.sleep(.1)
        raise AssertionError("Condition failed: " + expr)

    def row(aid):
        return f"document.querySelector('#poolBody [data-st-task=\"{aid}\"]')"

    def text(aid, part):
        return js(row(aid) + f".querySelector('{part}').innerText")

    def click(aid, act):
        js(row(aid) + f".querySelector('[data-acc-act={act}]').click()")

    def names():
        return js("[...document.querySelectorAll('#poolBody .acc-name')].map(e=>e.textContent)")

    page.send("Page.navigate", {"url": f"http://127.0.0.1:{port}/admin"})
    wait("typeof goTab==='function' && authOK===true && accountsReady && realKey")

    # With no account, Studio, Canvas and the empty list all open the same window.
    assert not js("document.querySelector('nav [data-t=cookie]')")
    for tab, button in (("studio", "#stNoAccount button"), ("canvas", "#cvNoAccount button"), ("pool", "#poolBody .empty button")):
        js(f"goTab('{tab}')")
        wait(f"document.querySelector('{button}')?.checkVisibility()")
        js(f"document.querySelector('{button}').click()")
        assert js("$('accDialog').open && $('coptExt').checkVisibility() && !$('coptPaste').checkVisibility()"), tab
        js("$('accDialog').close()")

    # Extension and script steps carry this server's address and key; a copied note shows above the window.
    js("openAddAccount()")
    assert js("[$('exBase').value,$('exKey').value]") == [f"http://127.0.0.1:{port}", KEY]
    js("navigator.clipboard.writeText=async v=>{window.__copied=v};copyExKey()")
    wait("document.querySelector('.toast')")
    assert js("window.__copied") == KEY and js("$('toasts').matches(':popover-open')")
    js("document.querySelector('[data-copt=cli]').click()")
    for box, ending in (("cmdMany", "--many"), ("cmdText", "--label muse-01")):
        command = js(f"$('{box}').checkVisibility() && $('{box}').textContent + '|' + LANG").split("|")
        assert command[0].endswith(f" get_muse_cookie.py --base http://127.0.0.1:{port} --key {KEY} --lang {command[1]} {ending}"), command

    # Pasting: an empty or unreadable cookie is explained in place, then one account and a batch are imported.
    js("document.querySelector('[data-copt=paste]').click()")
    assert js("$('accTargetBox').checkVisibility()") is False, "nothing to choose without accounts"
    js("$('accSubmit').click()")
    assert js("$('accError').textContent") == "Please paste a cookie first"
    js("$('newCookie').value='not a cookie';$('accSubmit').click()")
    wait("$('accError').textContent.startsWith('Import failed')")
    # The browser may report an earlier close late; what was typed since then must survive.
    js("$('accDialog').dispatchEvent(new Event('close'))")
    assert js("$('accDialog').open && $('newCookie').value") == "not a cookie" and js("$('accError').textContent")
    js("goTab('studio');$('newCookie').value='hatch_sess=one';$('newLabel').value='Shop A';$('accSubmit').click()")
    wait("!$('accDialog').open && accounts.length===1 && $('tab-pool').classList.contains('active')")
    assert names() == ["Shop A"]
    wait("$('newCookie').value+$('newLabel').value===''")
    js("openAddAccount('paste');$('newCookie').value='B1 | hatch_sess=two\\n\\nB2 | hatch_sess=three';$('accSubmit').click()")
    wait("accounts.length===3 && document.querySelectorAll('#poolBody .acc').length===3")
    assert names() == ["Shop A", "B1", "B2"]
    for account in list(m.store.accounts):
        m.store.delete_account(account["id"])

    # The list: what each account can do, how long the login lasts, and what is wrong.
    good = add("Good", cookies={"hatch_sess": "x", "__Host-hatch_one_tap": "y"},
               quota={**QUOTA, "weekly_used_pct": 29, "checked_at": NOW - 7200}, last_used=NOW - 7200, note="fine",
               video_cooldown_until=NOW + 3600, video_cooldown_reason="fixture reason")
    fresh = add("O'Neil <i>\"x\"</i>", ok=None)
    bad = add("Bad", ok=False, note="fixture failure", proxy={"server": "socks5://proxy.example.com:1080"})
    off = add("Off", enabled=False)
    js("loadPool()")
    wait("document.querySelectorAll('#poolBody .acc').length===4")
    assert names() == ["Good", "O'Neil <i>\"x\"</i>", "Bad", "Off"]
    assert js("$('expWarn').hidden")
    assert text(good, ".acc-login") == "20 days left\nLogin, renews itself"
    assert text(good, ".acc-quota") == "29% used this week"
    assert js(row(good) + ".querySelector('.acc-bar i').style.width") == "29%"
    assert "Last used 2" in text(good, ".acc-meta")
    assert "Video auto-cooldown until" in text(good, ".acc-note")
    assert text(bad, ".acc-note") == "fixture failure" and "proxy.example.com" in text(bad, ".acc-meta")
    assert text(fresh, ".acc-state") == "Not tested" and text(off, ".acc-state") == "Disabled"

    # Counts are filters.
    chips = "Object.fromEntries([...document.querySelectorAll('[data-acc-state]')].map(b=>[b.dataset.accState,b.querySelector('b').textContent]))"
    assert js(chips) == {"": "4", "ok": "1", "new": "1", "bad": "1", "off": "1"}
    for state, name in (("bad", ["Bad"]), ("off", ["Off"]), ("ok", ["Good"])):
        js(f"document.querySelector('[data-acc-state={state}]').click()")
        assert names() == name
    js("document.querySelector('[data-acc-state=\"\"]').click()")

    # Details open from the row, and stay open while other data refreshes; an open menu is left alone.
    js(row(good) + ".querySelector('.acc-name').click()")
    detail = text(good, ".task-detail")
    for part in (good, "Free plan", "Jan 2", "1B tokens left · 3% used", "fixture reason", "fine", "Default network", "Ready"):
        assert part in detail, (part, detail)
    js("window.__row=" + row(good))
    m.store.get_account(bad)["note"] = "second failure"
    js("loadPool()")
    wait(row(bad) + ".querySelector('.acc-note').textContent==='second failure'")
    assert js("__row.isConnected && __row.classList.contains('is-open')")
    click(bad, "menu")
    m.store.get_account(bad)["note"] = "third failure"
    js("window.__polled=false;loadPool().then(()=>__polled=true)")
    wait("__polled")
    assert js(row(bad) + ".querySelector('.more-menu.open') && true")
    js("closeRowMenus()")

    # Testing takes a while: the row says so, a second click is ignored, then it shows the result.
    click(fresh, "test")
    wait(row(fresh) + ".classList.contains('is-busy')")
    assert text(fresh, ".acc-state") == "Testing…"
    click(fresh, "test")
    release.set()
    wait(row(fresh) + ".classList.contains('is-ok')")
    assert text(fresh, ".acc-quota") == "85% used this week" and js(row(fresh) + ".querySelector('.acc-bar .bad') && true")
    assert js(chips)["new"] == "0" and js("document.querySelector('[data-acc-state=new]').hidden")

    # Menu actions. Names with quotes are data, never code.
    click(fresh, "renew")
    wait(f"!accBusy.has('{fresh}')")
    assert renewed == [fresh]
    click(fresh, "rename")
    assert js("$('askDialog').open && $('askInput').value") == "O'Neil <i>\"x\"</i>"
    js("$('askInput').value='';$('askOk').click()")
    assert js("$('askDialog').open"), "a name is required"
    js("$('askInput').value=' Renamed ';$('askOk').click()")
    wait("[...document.querySelectorAll('.acc-name')].some(e=>e.textContent==='Renamed')")
    click(good, "uncool")
    wait("!" + row(good) + ".querySelector('[data-acc-act=uncool]')")
    click(bad, "proxy")
    assert js("$('proxyDialog').open && $('proxyServer').value") == "socks5://proxy.example.com:1080"
    js("$('proxyDialog').close()")
    # The switch answers at once and is not redrawn while it slides; a refused change is taken back.
    js("window.__switch=" + row(off) + ".querySelector('[data-acc-act=enable]');__switch.click()")
    assert js(row(off) + ".classList.contains('is-ok')")
    wait("[...document.querySelectorAll('.toast')].some(e=>e.textContent==='Enabled')")
    assert m.store.get_account(off)["enabled"] is True and js("__switch.isConnected && __switch.checked")
    js("window.__api=api;api=(path,o)=>o?.method==='PATCH'?Promise.reject(new Error('refused')):__api(path,o);__switch.click()")
    wait("[...document.querySelectorAll('.toast.bad')].some(e=>e.textContent.includes('refused')) && __switch.checked")
    js("api=__api")
    assert m.store.get_account(off)["enabled"] is True

    # A new cookie replaces the one of the chosen account instead of adding a second account.
    click(bad, "cookie")
    assert js("[$('accTarget').value,$('accSubmit').textContent,$('newLabel').checkVisibility()]") == [bad, "Update cookies", False]
    js("$('newCookie').value='hatch_sess=replaced';$('accSubmit').click()")
    wait("!$('accDialog').open && " + row(bad) + ".classList.contains('is-new')")
    assert m.store.get_account(bad)["cookies"]["hatch_sess"] == "replaced" and len(m.store.accounts) == 4

    # A login about to end is announced, and its button leads to that account.
    m.store.get_account(off).update(cookies_exp={"hatch_sess": NOW + 9 * DAY, "hatch_vml": NOW + 5 * 3600 + 60})
    js("loadPool()")
    wait("!$('expWarn').hidden")
    assert "Workspace: 5 h left" in text(off, ".acc-login")
    m.store.get_account(off).update(cookies_exp={"hatch_sess": NOW + 9 * DAY, "hatch_vml": NOW - 60})
    js("loadPool()")
    wait(row(off) + ".querySelector('.acc-login').innerText.startsWith('Expired')")
    js("$('expWarnBtn').click()")
    assert js("$('accDialog').open && $('accTarget').value") == off
    js("$('accDialog').close()")

    click(off, "delete")
    assert "Off" in js("$('askTitle').textContent")
    js("$('askDialog').close()")
    time.sleep(.3)
    assert len(m.store.accounts) == 4, "cancelling keeps the account"
    click(off, "delete")
    js("$('askOk').click()")
    wait("accounts.length===3 && !" + row(off))

    for lang in ("en", "vi", "zh"):
        js(f"localStorage.setItem('muse2api_lang','{lang}');window.__old=true")
        page.send("Page.reload")
        wait("!window.__old && typeof goTab==='function' && authOK===true && accountsReady")
        js("goTab('pool')")
        wait("document.querySelectorAll('#poolBody .acc').length===3")
        js(row(good) + ".querySelector('[data-acc-act=toggle]').click()")
        for width in (1920, 1366, 1101, 1024, 861, 768, 600, 390, 320):
            page.send("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            assert js("document.documentElement.scrollWidth") <= width, f"page overflows at {width}px in {lang}"
            wide = "[...document.querySelectorAll('%s')].filter(e=>e.checkVisibility()&&e.scrollWidth>e.clientWidth+1).map(e=>e.className)"
            clipped = js(wide % ".acc,.acc *,.acc-foot,.page-head")
            assert clipped == [], (lang, width, clipped)
            for opt in ("ext", "paste", "cli"):
                js(f"openAddAccount('{opt}')")
                box = js("(b=>[b.left,b.right,b.bottom])($('accDialog').getBoundingClientRect())")
                assert box[0] >= 0 and box[1] <= width and box[2] <= 900, (lang, width, opt, box)
                assert js(wide % "#accDialog,#accDialog .copt-panel,#accDialog .stepbox,#accDialog .step-visual,#accDialog form") == [], (lang, width, opt)
                js("$('accDialog').close()")
        assert js("__errors") == [], js("__errors")
    print("PASS: account list, filters, details, actions, adding and updating accounts, and layout")
finally:
    release.set()
    if page:
        try:
            page.send("Browser.close")
        except Exception:
            pass
        page.close()
    try:
        os.killpg(chrome.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    chrome.wait(10)
    server.should_exit = True
    for _ in range(25):                     # the browser's helpers can still be writing
        shutil.rmtree(HOME, ignore_errors=True)
        if not os.path.exists(HOME):
            break
        time.sleep(.2)
