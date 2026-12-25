"""Tasks and library tabs in a real browser against the real API, with sample records and files."""
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOME = tempfile.mkdtemp(prefix="muse-tasks-", dir=Path.home())
KEY = "m2a_tasks_fixture"
os.environ.update(MUSE2API_HOME=HOME, MUSE2API_KEY=KEY,
                  MUSE2API_PROFILE_ROOT=os.path.join(HOME, "profiles"), MUSE2API_PUBLIC_BASE="")

import requests  # noqa: E402
import uvicorn  # noqa: E402

import app as m  # noqa: E402
from cdp import CDP  # noqa: E402



def png(width, height):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\x90" * width) * height)) + chunk(b"IEND", b""))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


NOW = int(time.time())
TODAY = time.strftime("%Y-%m-%d", time.localtime(NOW))


def add_task(tid, kind, prompt, status, age=0, **extra):
    m.store.tasks[tid] = {"id": tid, "object": "task", "kind": kind, "prompt": prompt, "status": status,
                          "created_at": NOW - age, "updated_at": NOW - age, "account": account, "attempt": 1,
                          "result": None, "error": None, **extra}


def result(name):
    url = "http://other-origin.example/v1/media/" + name      # PUBLIC_BASE may point elsewhere
    return {"url": url, "result": {"url": url, "filename": name, "bytes": 2048},
            "queue_elapsed": 2.0, "elapsed": 220.0, "total_elapsed": 222.0}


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
    # Added after start-up, because the app marks unfinished jobs from an earlier run as interrupted.
    account = m.store.add_account({"hatch_sess": "fixture"}, "Shop A")["id"]
    Path(m.CFG.media_dir).mkdir(parents=True, exist_ok=True)
    Path(m.CFG.media_dir, "mug.png").write_bytes(png(90, 160))
    Path(m.CFG.media_dir, "clip.mp4").write_bytes(b"not a real video")
    add_task("run", "image", "still drawing", "processing", 5)
    add_task("done", "image", "<img src=x onerror=__errors.push('xss')> a mug\nsecond line", "completed", 10, size="9:16", **result("mug.png"))
    add_task("clip", "video", "a clip", "completed", 20, **result("clip.mp4"))
    add_task("gone", "image", "file was deleted", "completed", 30, **result("deleted.png"))
    add_task("bad", "video", "refused", "failed", 40, error="fixture failure")
    for i in range(20):
        add_task(f"old{i}", "image", f"old picture {i}", "completed", 3 * 86400 + i, **result("mug.png"))

    page.send("Page.enable")
    page.send("Runtime.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source":
              f"localStorage.setItem('muse2api_key','{KEY}');"
              "localStorage.getItem('muse2api_lang')||localStorage.setItem('muse2api_lang','en');"
              "window.__errors=[];addEventListener('error',e=>e.message&&__errors.push(e.message))"})
    js = page.js

    def wait(expr, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if js(f"!!({expr})"):
                return
            time.sleep(.1)
        raise AssertionError("Condition failed: " + expr)

    def row(tid):
        return f"document.querySelector('#taskBody [data-st-task={tid}]')"

    def ids():
        return js("[...document.querySelectorAll('#taskBody .task')].map(e=>e.dataset.stTask)")

    page.send("Page.navigate", {"url": f"http://127.0.0.1:{port}/admin"})
    wait("typeof goTab==='function' && authOK===true && accounts.length===1")
    js("goTab('tasks')")
    wait("document.querySelectorAll('#taskBody .task').length===20")

    # The picture and prompt come first, the day is a heading, and the time is one line.
    assert ids()[:5] == ["run", "done", "clip", "gone", "bad"], ids()
    assert js("[...document.querySelectorAll('.task-day')].map(e=>e.textContent)")[0] == "Today"
    assert js("document.querySelectorAll('.task-day').length") >= 2
    wait(row("done") + ".querySelector('img')?.naturalWidth>0")
    assert js(row("done") + ".querySelector('.studio-prompt').textContent").startswith("<img src=x")
    assert js(row("done") + ".querySelector('.task-span').textContent") == "3m 42s"
    assert "Image · 9:16 · Shop A" in js(row("done") + ".querySelector('.task-meta').textContent")
    assert "fixture failure" in js(row("bad") + ".querySelector('.task-err').textContent")
    assert js(row("run") + ".querySelector('.job-bar') && " + row("run") + ".querySelector('.task-span').textContent").endswith("s")

    # A picture whose file is gone cannot be opened; a video without a cover still can.
    wait(row("gone") + ".querySelector('.task-thumb').disabled")
    wait("!" + row("clip") + ".querySelector('img')")
    js(row("clip") + ".querySelector('.task-thumb').click()")
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer video')")
    js("closeMediaPreview();" + row("done") + ".querySelector('.task-thumb').click()")
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer img')?.naturalWidth>0")
    js("closeMediaPreview()")

    # Details open from the button or the row, and stay open while the list refreshes.
    js("window.__row=" + row("done") + ";__row.querySelector('[data-task-act=toggle]').click()")
    assert js("__row.querySelector('[data-task-act=toggle]').getAttribute('aria-expanded')") == "true"
    detail = js("__row.querySelector('.task-detail').innerText")
    for part in ("done", f"Shop A ({account}) · #1", "Queue 2.0s", "Generate 220.0s", "Total 222.0s", "2.0 KB"):
        assert part in detail, (part, detail)
    assert js("__row.querySelector('.task-detail a').getAttribute('href')") == "/v1/media/mug.png"
    m.store.tasks["run"].update(status="completed", updated_at=NOW, **result("mug.png"))
    wait(row("run") + ".querySelector('img')", 10)
    assert js("__row.isConnected && __row.classList.contains('is-open')"), "refreshing keeps open rows"
    js("__row.click()")
    assert not js("__row.classList.contains('is-open')")

    # Counts double as filters, and every filter can be combined and reset.
    assert js("['tTotal','tRun','tQueue','tDone','tFail'].map(id=>$(id).textContent)") == ["25", "0", "0", "24", "1"]
    js("document.querySelector('[data-task-status=failed]').click()")
    assert ids() == ["bad"] and js("!$('taskFilterReset').hidden")
    js("$('taskFilterReset').click()")
    assert len(ids()) == 20 and js("$('taskFilterReset').hidden")
    js("$('taskKindFilter').value='video';$('taskKindFilter').onchange()")
    assert ids() == ["clip", "bad"]
    js("$('taskSearch').value='a clip';$('taskSearch').oninput()")
    assert ids() == ["clip"]
    js("$('taskSearch').value='nothing like this';$('taskSearch').oninput()")
    assert ids() == [] and js("$('taskBody').textContent") == "No tasks match the current filters"
    js("resetTaskFilters();$('taskDateFrom').value=$('taskDateTo').value='%s';onTaskFilterChange()" % TODAY)
    assert set(ids()) <= {"run", "done", "clip", "gone", "bad"} and ids()
    js("resetTaskFilters();$('taskSort').value='asc';$('taskSort').onchange()")
    assert ids()[0] == "old19"
    js("$('taskSort').value='desc';$('taskSort').onchange()")

    # Pages, deleting one record and clearing the list.
    js("[...document.querySelectorAll('.pg-btn')].find(b=>b.textContent==='2').click()")
    assert len(ids()) == 5
    # A row that could not be deleted comes back; otherwise it leaves and the others stay the same elements.
    js("goTaskPage(1);window.__api=api;api=(path,o)=>o?.method==='DELETE'?Promise.reject(new Error('refused')):__api(path,o);"
       + row("bad") + ".querySelector('[data-task-act=delete]').click()")
    wait("[...document.querySelectorAll('.toast.bad')].some(e=>e.textContent.includes('refused'))")
    assert not js("document.querySelector('#taskBody .is-leaving')") and "bad" in ids()
    js("api=__api;window.__kept=[...document.querySelectorAll('#taskBody .task')].filter(e=>e.dataset.stTask!=='bad');"
       + row("bad") + ".querySelector('[data-task-act=delete]').click()")
    wait("$('tTotal').textContent==='24' && !" + row("bad"))
    assert "bad" not in m.store.tasks
    assert js("__kept.every(e=>e.isConnected)")

    # Library: whole pictures in their own shape, newest first.
    for i in range(26):
        path = Path(m.CFG.media_dir, f"wide_{i:02d}.png")
        path.write_bytes(png(160, 90))
        os.utime(path, (NOW - 100 - i, NOW - 100 - i))
    js("goTab('media')")
    tiles = "[...document.querySelectorAll('#mediaGrid .tile')]"
    named = tiles + ".find(e=>e.textContent.includes('%s'))"
    wait(tiles + ".length===24")
    counts = "[...document.querySelectorAll('[data-media-kind] b')].map(e=>e.textContent)"
    assert js(counts) == ["28", "27", "1"]
    wait(tiles + ".slice(0,6).every(e=>e.querySelector('.play-icon')||e.querySelector('img').naturalWidth)")
    for name, shape in (("mug.png", 90 / 160), ("wide_00.png", 160 / 90)):
        wait("(b=>Math.abs(b.width/b.height-%s)<.03)(%s.querySelector('.thumb').getBoundingClientRect())" % (shape, named % name))
    js(named % "mug.png" + ".querySelector('.thumb').click()")
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer img')?.naturalWidth>0")
    assert js("$('mediaPreviewTitle').textContent") == "mug.png" and " B · " in js("$('mediaPreviewInfo').textContent")
    js("closeMediaPreview();document.querySelector('[data-media-kind=video]').click()")
    assert js(tiles + ".length") == 1 and js("$('mediaPagerInfo').textContent") == "Showing 1 of 28 files"
    js(tiles + "[0].querySelector('.thumb').click()")
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer video')")
    js("closeMediaPreview();document.querySelector('[data-media-kind]').click()")
    assert js("[...document.querySelectorAll('[data-st-kind].active')].length") == 1, "library filters leave Studio alone"

    # The selection bar appears with the first pick, survives paging, and deletes exactly the picked files.
    assert js("$('mediaSelBar').hidden")
    js(named % "wide_03.png" + ".querySelector('.tile-check').click();goMediaPage(2);" + named % "wide_25.png" + ".querySelector('.tile-check').click()")
    assert js("!$('mediaSelBar').hidden && $('selMediaCount').textContent") == "2 selected"
    js("clearMediaSelection()")
    assert js("$('mediaSelBar').hidden && !document.querySelector('#mediaGrid .selected')")
    js(named % "wide_25.png" + ".querySelector('.tile-check').click();goMediaPage(1);" + named % "wide_03.png" + ".querySelector('.tile-check').click()")
    assert js(tiles + ".filter(e=>e.classList.contains('selected')).length") == 1
    js("$('btnDelSelectedMedia').click()")
    assert js("$('askDialog').open && $('askTitle').textContent") == "Delete the 2 selected file(s)?"
    js("$('askOk').click()")
    wait(counts + "[0]==='26' && $('mediaSelBar').hidden")
    js(named % "wide_04.png" + ".querySelector('[data-media-act=delete]').click()")
    assert "wide_04.png" in js("$('askText').textContent")
    js("$('askDialog').close()")
    time.sleep(.3)
    assert Path(m.CFG.media_dir, "wide_04.png").exists(), "cancelling keeps the file"
    js(named % "wide_04.png" + ".querySelector('[data-media-act=delete]').click();$('askOk').click()")
    wait(counts + "[0]==='25'")
    left = {p.name for p in Path(m.CFG.media_dir).glob("*.*")}
    assert not left & {"wide_03.png", "wide_04.png", "wide_25.png"} and len(left) == 25, left
    js("$('btnSelectAllMedia').click()")
    assert js("$('selMediaCount').textContent") == "25 selected" and js("$('btnSelectAllMedia').textContent") == "Deselect all"
    js("$('btnSelectAllMedia').click()")
    assert js("$('mediaSelBar').hidden")

    for lang in ("en", "vi", "zh"):
        js(f"localStorage.setItem('muse2api_lang','{lang}');window.__old=true")
        page.send("Page.reload")
        wait("!window.__old && typeof goTab==='function' && authOK===true")
        js("goTab('tasks')")
        wait("document.querySelectorAll('#taskBody .task').length===20")
        js(row("done") + ".querySelector('[data-task-act=toggle]').click()")
        for width in (1920, 1366, 1024, 768, 390, 320):
            page.send("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            assert js("document.documentElement.scrollWidth") <= width, f"page overflows at {width}px in {lang}"
            wide = js("[...document.querySelectorAll('.task,.filter-bar,.page-head')].filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>e.className)")
            assert wide == [], (lang, width, wide)
        js("goTab('media')")
        wait(tiles + ".length===24")
        js(tiles + "[0].querySelector('.tile-check').click()")
        for width in (1920, 1024, 768, 390, 320):
            page.send("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            assert js("document.documentElement.scrollWidth") <= width, f"library overflows at {width}px in {lang}"
            bar = js("(b=>[b.left,b.right,b.bottom])($('mediaSelBar').getBoundingClientRect())")
            assert bar[0] >= 0 and bar[1] <= width and bar[2] <= 900, (lang, width, bar)
        assert js("__errors") == [], js("__errors")

    js("clearTasks();$('askOk').click()")
    wait("!document.querySelector('#taskBody .task')")
    assert m.store.tasks == {}
    print("PASS: tasks and library lists, details, filters, pages, selection, live updates and layout")
finally:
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
    shutil.rmtree(HOME, ignore_errors=True)
