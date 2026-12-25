"""Studio tab in a real browser against the real API; only the muse.ai generation call is stubbed."""
import base64
import json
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
HOME = tempfile.mkdtemp(prefix="muse-studio-", dir=Path.home())
KEY = "m2a_studio_fixture"
os.environ.update(MUSE2API_HOME=HOME, MUSE2API_KEY=KEY,
                  MUSE2API_PROFILE_ROOT=os.path.join(HOME, "profiles"), MUSE2API_PUBLIC_BASE="")

import requests  # noqa: E402
import uvicorn  # noqa: E402

import app as m  # noqa: E402
from cdp import CDP  # noqa: E402

shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
clip = Path(HOME) / "clip.mp4"
subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                "testsrc=s=320x180:r=10", "-t", "1", "-pix_fmt", "yuv420p", "-y", str(clip)], check=True)
MP4 = clip.read_bytes()

calls = []
release = threading.Event()


def fake_generation(prompt, kind, timeout, on_progress=None, reference_images=None, on_acquired=None, **_):
    if on_acquired:
        on_acquired()
    calls.append({"prompt": prompt, "kind": kind,
                  "mimes": [r[5:].split(";", 1)[0] for r in reference_images or []],
                  "sizes": [len(r) * 3 // 4 for r in reference_images or []]})
    assert release.wait(20)
    if "FAIL" in prompt:
        raise m.MuseGenerationError("fixture failure")
    name = f"{kind}_{len(calls)}." + ("mp4" if kind == "video" else "png")
    data = MP4 if kind == "video" else PNG
    Path(m.CFG.media_dir, name).write_bytes(data)
    return {"filename": name, "size": len(data), "kind": kind}, "fixture"


m._run_generation = fake_generation


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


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
    page.send("Page.enable")
    page.send("Runtime.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source":
              f"localStorage.setItem('muse2api_key','{KEY}');"
              "localStorage.getItem('muse2api_lang')||localStorage.setItem('muse2api_lang','en');"
              "window.__errors=[];addEventListener('error',e=>__errors.push(e.message))"})
    js = page.js

    def wait(expr, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if js(f"!!({expr})"):
                return
            time.sleep(.1)
        raise AssertionError("Condition failed: " + expr)

    def shot(name):
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            data = page.send("Page.captureScreenshot", {"format": "png"})["result"]["data"]
            (shots / f"{name}.png").write_bytes(base64.b64decode(data))

    def viewport(width, height=900):
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        time.sleep(.2)

    def add_file(name, mime, data):
        js("stAddRefs([new File([Uint8Array.from(atob(%s),c=>c.charCodeAt(0))],%s,{type:%s})])"
           % (json.dumps(base64.b64encode(data).decode()), json.dumps(name), json.dumps(mime)))

    def prompt(text):
        js("$('stPrompt').value=" + json.dumps(text))

    viewport(1440)
    page.send("Page.navigate", {"url": f"http://127.0.0.1:{port}/admin"})
    wait("typeof loadStudio==='function' && authOK===true")
    js("goTab('studio')")
    wait("!$('stNoAccount').hidden")
    han = "[...$('tab-studio').querySelectorAll('*')].filter(e=>!e.children.length&&!e.closest('[data-no-i18n]')&&/[\\u4e00-\\u9fff]/.test(e.textContent+(e.placeholder||'')+(e.title||''))).map(e=>e.outerHTML)"
    assert js(han) == [], js(han)
    shot("empty")

    # Image without references; the task appears as running and then turns into a finished card.
    js("$('stSubmit').click()")
    time.sleep(.3)
    assert not calls, "an empty prompt must not be submitted"
    prompt("a red bicycle")
    js("$('stSubmit').click()")
    wait("document.querySelectorAll('#stQueue .is-wait').length===1 && !$('stSubmit').disabled")
    assert calls[0]["kind"] == "image" and calls[0]["mimes"] == []

    # References are numbered per type; removing one renumbers the tags left in the prompt.
    js("document.querySelector('[data-st-kind=video]').click()")
    add_file("a.png", "image/png", PNG)
    assert "first frame" in js("$('stRefHint').textContent")
    assert js("$('stModeBox').hidden")
    add_file("b.png", "image/png", PNG)
    add_file("dance.mp4", "video/mp4", MP4)
    add_file("notes.txt", "text/plain", b"x")
    assert js("[...document.querySelectorAll('.ref-name')].map(e=>e.textContent)") == ["@Image1", "@Image2", "@Video1"]
    assert not js("$('stModeBox').hidden")
    prompt("put @Image2 next to @Image1 in @Video1")
    js("document.querySelector('[data-st-del=\"0\"]').click()")
    assert js("$('stPrompt').value") == "put @Image1 next to  in @Video1"
    prompt("swap the dancer for")
    js("$('stPrompt').setSelectionRange(99,99);document.querySelector('[data-st-tag=\"0\"]').click()")
    assert js("$('stPrompt').value") == "swap the dancer for @Image1 "
    prompt("use @Image3")
    js("$('stSubmit').click()")
    time.sleep(.3)
    assert len(calls) == 1, "a tag without a matching reference must not be submitted"

    # Video edit: the API receives the files, the mode, ratio and duration chosen in the form.
    prompt("swap the dancer in @Video1 for @Image1")
    js("$('stMode').value='edit';$('stRatio').value='9:16';$('stDur').value='8'")
    shot("video-form")
    js("$('stSubmit').click()")
    wait("document.querySelectorAll('#stQueue .is-wait').length===2 && !$('stSubmit').disabled")
    assert calls[1]["mimes"] == ["video/mp4", "image/png"], calls[1]
    for part in ("do not continue it", "9:16", "8 秒", "swap the dancer in @Video1 for @Image1"):
        assert part in calls[1]["prompt"], part

    prompt("<img src=x onerror=__errors.push('xss')> FAIL")
    js("$('stSubmit').click()")
    wait("document.querySelectorAll('#stQueue .is-wait').length===3")
    assert js("document.body.classList.contains('is-live') && $('navRun').textContent") == "3", "running jobs light up the frame"
    release.set()
    wait("!document.querySelector('#stQueue .is-wait') && document.querySelectorAll('#stGrid .tile').length===2")
    assert js("!document.body.classList.contains('is-live') && $('navRun').hidden")
    # Failed jobs stay in the queue with their reason; finished work goes to the grid.
    assert js("document.querySelectorAll('#stQueue .job').length") == 1
    assert "fixture failure" in js("document.querySelector('#stQueue .is-fail').textContent")
    wait("[...document.querySelectorAll('#stGrid .thumb img')].every(i=>i.complete)")
    shot("results")

    # Results: preview both kinds, reuse a prompt, and feed a result back in as a reference.
    card = "document.querySelector('#stGrid .tile:has(.%s) [data-st-act=%s]').click()"
    js(card % ("play-icon", "open"))
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer video')")
    # Reopening at once must survive the late "close" event of the previous preview.
    js("closeMediaPreview();[...document.querySelectorAll('#stGrid .tile')].find(e=>e.textContent.includes('bicycle')).querySelector('[data-st-act=open]').click()")
    time.sleep(.3)
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer img')?.naturalWidth>0")
    js("closeMediaPreview()")
    js("[...document.querySelectorAll('#stGrid .tile')].find(e=>e.textContent.includes('bicycle')).querySelector('[data-st-act=reuse]').click()")
    assert js("[stKind,$('stPrompt').value]") == ["image", "a red bicycle"]
    before = js("stRefs.length")
    js(card % ("play-icon", "ref"))
    wait(f"stRefs.length==={before + 1}")
    js("$('stLibrary').click()")
    wait("document.querySelectorAll('#stLibGrid .thumb').length===2")
    shot("library")
    js("document.querySelector('#stLibGrid .thumb[data-name$=png]').click()")
    wait(f"stRefs.length==={before + 2} && !$('stLibDialog').open")
    assert js("stRefs.at(-1).kind") == "image"

    # Reference images keep their text and logos unless the switch is turned off.
    js("while(stRefs.length)stRemoveRef(0);document.querySelector('[data-st-kind=image]').click()")
    assert js("$('stKeepBox').hidden")
    add_file("bottle.png", "image/png", PNG)
    assert js("!$('stKeepBox').hidden && $('stKeep').checked")
    shot("keep-logo")
    for keep, rule in ((True, "保留文字与Logo"), (False, "纯净画面要求")):
        count = len(calls)
        js(f"$('stKeep').checked={json.dumps(keep)}")
        prompt("bottle on a table")
        js("$('stSubmit').click()")
        wait(f"document.querySelectorAll('#stGrid .tile').length==={count} && !$('stSubmit').disabled")
        assert rule in calls[-1]["prompt"], calls[-1]
    js("document.querySelector('[data-st-kind=video]').click()")
    assert js("$('stKeepBox').hidden")
    # The edits endpoint forwards the option for uploads and JSON, and strips by default.
    url, auth = f"http://127.0.0.1:{port}/v1/images/edits", {"Authorization": f"Bearer {KEY}"}
    ref = "data:image/png;base64," + base64.b64encode(PNG).decode()
    for request, rule in (
            ({"data": {"prompt": "x", "keep_text_logo": "true"}, "files": {"image": ("a.png", PNG, "image/png")}}, "保留文字与Logo"),
            ({"data": {"prompt": "x"}, "files": {"image": ("a.png", PNG, "image/png")}}, "纯净画面要求"),
            ({"json": {"prompt": "x", "keep_text_logo": True, "images": [ref]}}, "保留文字与Logo")):
        response = requests.post(url, headers=auth, timeout=20, **request)
        assert response.status_code == 200, response.text
        assert rule in calls[-1]["prompt"], (request, calls[-1])

    # A library video above the 40 MB upload limit is accepted and reaches generation compressed.
    big = Path(m.CFG.media_dir, "big.mp4")
    subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "color=gray:s=1280x720:r=24:d=4,noise=alls=60:allf=t", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-b:v", "110M", "-y", str(big)], check=True)
    assert big.stat().st_size > m.MAX_REFERENCE_IMAGE_BYTES
    js("while(stRefs.length)stRemoveRef(0);$('stLibrary').click()")
    wait("document.querySelector('#stLibGrid .thumb[data-name=\"big.mp4\"]')")
    js("document.querySelector('#stLibGrid .thumb[data-name=\"big.mp4\"]').click()")
    wait("stRefs.length===1")
    js("document.querySelector('[data-st-kind=video]').click()")
    prompt("continue @Video1")
    js("$('stSubmit').click()")
    wait("$('stSubmit').textContent.includes('Compressing video')")
    wait("document.querySelectorAll('#stGrid .tile').length===5 && !$('stSubmit').disabled", 40)
    assert calls[-1]["mimes"] == ["video/mp4"] and calls[-1]["sizes"][0] <= m.MAX_REFERENCE_IMAGE_BYTES, calls[-1]

    # A reload keeps the results, and the page never scrolls sideways.
    js("window.__beforeReload=true")
    page.send("Page.reload")
    wait("!window.__beforeReload && typeof loadStudio==='function' && authOK===true")
    js("goTab('studio')")
    wait("document.querySelectorAll('#stGrid .tile').length===5")
    for width in (1920, 1440, 1181, 1024, 768, 390, 320):
        viewport(width)
        assert js("document.documentElement.scrollWidth") <= width, f"page overflows at {width}px"
        if width == 390:
            js("scrollTo(0,0)")
            shot("mobile")
    assert js("__errors") == [], js("__errors")
    print("PASS: studio creates, references, edits, previews and reuses images and videos")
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
    except ProcessLookupError:
        pass
    try:
        chrome.wait(timeout=8)
    except subprocess.TimeoutExpired:
        chrome.kill()
    server.should_exit = True
    time.sleep(.5)
    shutil.rmtree(HOME, ignore_errors=True)
