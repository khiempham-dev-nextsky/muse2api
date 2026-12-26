"""Overview page: estimates, account and proxy states, the count of finished work, and the page itself; no muse.ai access."""
import datetime as dt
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
HOME = tempfile.mkdtemp(prefix="muse-overview-", dir=Path.home())
KEY = "m2a_overview_fixture"
os.environ.update(MUSE2API_HOME=HOME, MUSE2API_KEY=KEY,
                  MUSE2API_PROFILE_ROOT=os.path.join(HOME, "profiles"), MUSE2API_PUBLIC_BASE="")

import requests  # noqa: E402
import uvicorn  # noqa: E402

import app as m  # noqa: E402
import overview  # noqa: E402
from cdp import CDP  # noqa: E402

NOW = int(time.time())
HOUR, DAY = 3600, 86400


async def no_background_renewal():
    return None


m._keepalive_loop = no_background_renewal
m.can_show_windows = lambda: False


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def add(label, used=None, **fields):
    aid = m.store.add_account({"hatch_sess": "fixture"}, label)["id"]
    quota = None if used is None else {"found": True, "plan": "Free plan", "weekly_used_pct": used, "checked_at": NOW - HOUR,
                                       "weekly_reset_at": NOW + 3 * DAY + HOUR, "extra_left": "1B tokens left"}
    m.store.get_account(aid).update({"ok": True, "checked_at": NOW - HOUR, "quota": quota, **fields})
    return aid


def report():
    return m.admin_overview()


def rows():
    return {a["label"]: a for a in report()["accounts"]}


def test_created_log():
    path = os.path.join(HOME, "log.jsonl")
    done = {"kind": "image", "status": "completed", "account": "a", "updated_at": NOW - DAY}
    tasks = [done, {**done, "kind": "video", "video_completed_at": NOW - 2 * DAY},
             {**done, "status": "failed"}, {**done, "account": None}]
    log = overview.CreatedLog(path, tasks)
    assert log.items() == [(NOW - 2 * DAY, "a", "video"), (NOW - DAY, "a", "image")]
    log.add("b", "image")
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"at": 17')                             # the machine lost power while writing
    again = overview.CreatedLog(path, tasks).items()     # existing work is not counted twice
    assert [item[1:] for item in again] == [("a", "video"), ("a", "image"), ("b", "image")], again

    # Every finished generation is counted for the account that made it; a failed one is not.
    aid = add("maker")
    m.engine.start = lambda *_, **__: None
    m._renew_and_persist = lambda *_, **__: None
    m._sync_cookies = lambda *_: True
    m.engine.generate = lambda *_, **__: {"kind": "image", "url": "/v1/media/x.webp"}
    before = len(m.CREATED.items())
    for kind in ("image", "video"):
        m._run_generation("fixture", kind, 30)

    def refuse(*_, **__):
        raise m.MuseModelRefusalError("fixture refusal")

    m.engine.generate = refuse
    try:
        m._run_generation("fixture", "image", 30)
        raise SystemExit("refusal not raised")
    except m.MuseModelRefusalError:
        pass
    assert [item[1:] for item in m.CREATED.items()[before:]] == [(aid, "image"), (aid, "video")]
    m.store.create_task("image", "fixture")
    m.store.clear_tasks()
    assert report()["made"]["image"] == {"today": 1, "week": 1, "all": 1}, "clearing the task list changed the report"
    m.store.delete_account(aid)
    m.CREATED._items.clear()
    print("PASS: finished work is counted once per account and survives a restart and a cleared task list")


def test_estimates():
    assert [overview.token_count(x) for x in ("31B tokens left", "1.5M tokens left", "2,500 tokens left", "", None)] \
        == [31 * 10**9, 1_500_000, 2500, 0, 0]
    aid = add("one", 41)
    row = rows()["one"]
    assert (row["left_pct"], row["videos_left"], row["images_left"]) == (59, 11, 190), row
    # Work finished after the reading is taken off; earlier work is already part of it.
    m.CREATED._items[:] = [(NOW - 2 * HOUR, aid, "video"), (NOW - 60, aid, "video"), (NOW - 50, aid, "image")]
    row = rows()["one"]
    assert abs(row["left_pct"] - 53.7) < .01 and row["videos_left"] == 10 and row["made"] == {"video": 2, "image": 1}, row
    # Once the week has been renewed the old percentage no longer counts.
    m.store.get_account(aid)["quota"]["weekly_reset_at"] = NOW - 2 * 60
    row = rows()["one"]
    assert abs(row["left_pct"] - 94.7) < .01 and row["reset_at"] is None, row
    m.store.get_account(aid)["quota"].update(weekly_reset_at=NOW + DAY, plan="Power plan", weekly_used_pct=50)
    assert rows()["one"]["videos_left"] == 48, "a paid plan has a larger weekly allowance"

    # Muse shows a bare date in the reader's own order; that day may only be renewed at its end.
    day = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=3)
    for text in (f"{day.day} {day:%b}", f"{day:%b} {day.day}"):
        assert m.store.weekly_reset_at({"quota": {"weekly_reset": text}}) == int(day.timestamp()) + DAY, text
    assert m.store.weekly_reset_at({}) == 0

    m.CREATED._items.clear()
    m.store.accounts.clear()
    add("ready", 0)
    add("paused", 50, video_cooldown_until=NOW + HOUR)
    add("signed-out", 0, ok=False, note="会话认证失败")
    add("off", 0, enabled=False)
    add("unread")
    data = report()
    totals = data["totals"]
    assert (totals["videos_left"], totals["images_left"], totals["left_pct"]) == (20, 490, 75), totals
    assert (totals["ok"], totals["bad"], totals["enabled"], totals["quota_accounts"], totals["quota_unknown"]) == (3, 1, 4, 2, 1)
    assert totals["extra_tokens"] == 2 * 10**9
    assert len(data["days"]) == 14 and data["days"][-1]["day"] == dt.date.today().isoformat()
    m.store.accounts.clear()
    print("PASS: the remaining videos and images follow the weekly allowance, later work, resets and paused accounts")


def test_proxy_states():
    def state(**fields):
        return overview.proxy_state({"proxy": {"server": "http://proxy.example.com:8080"}, "ok": True, **fields})["state"]

    assert overview.proxy_state({}) == {"state": "none"}
    assert state() == "unknown"
    assert state(proxy_status={"checked_at": NOW, "proxy_reachable": True}) == "live"
    assert state(proxy_status={"checked_at": NOW, "proxy_reachable": False}, synced_at=NOW - 9) == "dead"
    # A later session check went through the proxy, so the proxy works; after a new proxy is saved that proof is gone.
    assert state(proxy_status={"checked_at": NOW - 9, "proxy_reachable": False}, synced_at=NOW) == "live"
    assert state(ok=None, synced_at=NOW) == "unknown"
    assert state(synced_at=NOW - 9, checked_at=NOW, note="代理异常: 账号代理请求失败") == "dead"
    assert state(synced_at=NOW - 9, checked_at=NOW, note="保活未确认（保留账号状态）: 超时") == "live"
    print("PASS: a proxy's state follows the latest proof")


def test_page():
    checks = []

    def proxy_test(aid):
        label = m.store.get_account(aid)["label"]
        checks.append(("proxy", label))
        reachable = label != "dead-proxy"
        m.store.update_account(aid, proxy_status={"checked_at": int(time.time()), "proxy_reachable": reachable, "exit_ip": "198.51.100.9"})
        return {"ok": reachable, "proxy_reachable": reachable}

    def account_test(aid):
        account = m.store.get_account(aid)
        checks.append(("account", account["label"]))
        assert release.wait(15)
        m.store.update_account(aid, quota={**(account.get("quota") or {}), "found": True, "weekly_used_pct": 20, "checked_at": int(time.time())})
        m.store.mark(aid, True, "会话有效")
        return {"ok": True, "message": "ok"}

    release = threading.Event()
    replace = {"/admin/accounts/{aid}/proxy/test": proxy_test, "/admin/accounts/{aid}/test": account_test}
    m.app.router.routes[:] = [r for r in m.app.router.routes if getattr(r, "path", "") not in replace]
    for path, handler in replace.items():
        m.app.post(path)(handler)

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
        assert requests.get(f"http://127.0.0.1:{port}/admin/overview", timeout=5).status_code == 401

        page.send("Page.enable")
        page.send("Runtime.enable")
        page.send("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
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

        def open_page():
            page.send("Page.navigate", {"url": f"http://127.0.0.1:{port}/admin"})
            wait("typeof goTab==='function' && authOK===true && accountsReady")
            js("goTab('overview')")
            wait("overview")

        def row(label):
            return js(f"[...document.querySelectorAll('#ovRows tr')].find(r=>r.querySelector('button').textContent==='{label}')?.innerText") or ""

        # Without accounts the page explains the first step.
        open_page()
        assert js("$('ovEmpty').checkVisibility() && !$('ovPool').checkVisibility() && !$('ovCheck').checkVisibility()")
        js("document.querySelector('#ovEmpty button').click()")
        assert js("$('accDialog').open")
        js("$('accDialog').close()")

        proxy = {"server": "http://proxy.example.com:8080", "username": "u", "password": "fixture-secret"}
        first = add("ready", 40, proxy=proxy)
        add("dead-proxy", 0, proxy=proxy)
        add("direct", 0)
        add("off", 0, enabled=False)
        m.CREATED._items[:] = [(NOW - DAY, first, "image")] * 5 + [(NOW, first, "image")] * 2 + [(NOW - 40 * DAY, first, "video")]
        js("loadOverview()")
        wait("$('ovRows').children.length===4")
        assert js("[$('ovVideos').textContent,$('ovImages').textContent]") == ["51", "850"]
        assert js("$('ovCells').children.length") == 3, "a disabled account has no cell"
        assert "3 days" not in row("ready") and "Resets in 3 d" in row("ready") and "Not tested yet" in row("ready"), row("ready")
        assert js("[...document.querySelectorAll('.ov-kind dd')].map(e=>e.textContent)") == ["2", "7", "7", "0", "0", "1"]
        assert js("[...document.querySelectorAll('.ov-kind')].map(k=>k.querySelectorAll('.ov-chart>span').length)") == [14, 14]
        assert "fixture-secret" not in js("document.documentElement.outerHTML")

        # Pointing at a day shows its number.
        spot = js("(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})"
                  "(document.querySelectorAll('.ov-chart>span')[12])")
        page.send("Input.dispatchMouseEvent", {"type": "mouseMoved", **spot})
        wait("$('ovTip').checkVisibility() && $('ovTip').innerText.includes('5 images')")

        # Check all: every enabled account at once, no login check through a dead proxy, results appear by themselves.
        js("$('ovCheck').click()")
        wait("$('ovCheck').disabled && $('ovCheck').textContent.startsWith('Checking')")
        wait("document.querySelector('#ovRows .spin')")
        release.set()
        wait("!$('ovCheck').disabled && document.querySelector('.toast')")
        assert sorted(checks) == [("account", "direct"), ("account", "ready"), ("proxy", "dead-proxy"), ("proxy", "ready")], checks
        assert "2 of 3" in js("document.querySelector('.toast').textContent")
        assert "Unreachable" in row("dead-proxy") and "Error" in row("dead-proxy"), row("dead-proxy")
        assert "80% left" in row("ready") and "Connected" in row("ready"), row("ready")
        assert js("$('ovVideos').textContent") == "32"

        # An account's name opens it on the accounts page.
        js("document.querySelector('#ovRows button').click()")
        wait(f"$('tab-pool').classList.contains('active') && document.querySelector('#poolBody [data-st-task=\"{first}\"]').classList.contains('is-open')")

        # Vietnamese, on a phone: nothing is left in Chinese and nothing runs off the screen.
        js("localStorage.setItem('muse2api_lang','vi')")
        page.send("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True})
        open_page()
        wait("$('ovRows').children.length===4 && $('ovCost').textContent.includes('0,3%')")
        assert js("$('tab-overview').innerText.match(/[\\u4e00-\\u9fff]+/g)") in (None, {"type": "object", "subtype": "null", "value": None})
        assert js("document.documentElement.scrollWidth") == 390
        assert js("__errors") == []
        print("PASS: the page shows the estimates, checks every account and works in Vietnamese on a phone")
    finally:
        if page:
            try:
                page.send("Browser.close")
            except Exception:  # noqa: BLE001
                pass
        try:
            chrome.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(chrome.pid, signal.SIGKILL)
            chrome.wait(5)
        server.should_exit = True


if __name__ == "__main__":
    code = 1
    try:
        test_created_log()
        test_estimates()
        test_proxy_states()
        test_page()
        code = 0
    except BaseException:  # noqa: BLE001
        import traceback
        traceback.print_exc()
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
