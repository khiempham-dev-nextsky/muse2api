"""API test, API guide and Settings tabs in a real browser against the real API; no muse.ai access.

The samples in the guide are copied from the page and run as they are.
"""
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
HOME = tempfile.mkdtemp(prefix="muse-api-pages-", dir=Path.home())
KEY = "m2a_api_pages_fixture"
os.environ.update(MUSE2API_HOME=HOME, MUSE2API_KEY=KEY,
                  MUSE2API_PROFILE_ROOT=os.path.join(HOME, "profiles"), MUSE2API_PUBLIC_BASE="")

import requests  # noqa: E402
import uvicorn  # noqa: E402

import app as m  # noqa: E402
from cdp import CDP  # noqa: E402

PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
release = threading.Event()                 # holds a fake generation until the page showed its progress
asked = []


def fake_generation(prompt, kind, timeout, on_acquired=None, on_account=None, **_):
    asked.append((kind, prompt, timeout))
    if on_account:
        on_account("fixture", 1)
    if on_acquired:
        on_acquired()
    assert release.wait(15)
    if "refuse" in prompt:
        raise m.MuseGenerationError("fixture refused this prompt")
    name = f"{kind}_fixture." + ("mp4" if kind == "video" else "png")
    path = Path(m.CFG.media_dir) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PIXEL)
    return {"filename": name, "path": str(path), "size": len(PIXEL), "kind": kind}, "fixture"


async def no_background_renewal():
    return None


m._keepalive_loop = no_background_renewal
m._run_generation = fake_generation
m.engine.start = lambda *_, **__: None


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
    while not server.started:
        time.sleep(.05)

    page.send("Page.enable")
    page.send("Runtime.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source":
              f"localStorage.setItem('muse2api_key','{KEY}');"
              "localStorage.getItem('muse2api_lang')||localStorage.setItem('muse2api_lang','en');"
              "window.__errors=[];addEventListener('error',e=>e.message&&__errors.push(e.message));"
              "window.__copied='';Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{__copied=t}}})"})
    js = page.js

    def wait(expr, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if js(f"!!({expr})"):
                return
            time.sleep(.1)
        raise AssertionError("Condition failed: " + expr)

    base = f"http://127.0.0.1:{port}"
    current = "document.querySelector('.tab.active .toc [aria-current]').hash"
    top = "document.activeElement.getBoundingClientRect().top"

    def copied(section, index=0):
        js(f"__copied='';document.querySelectorAll('#docs-{section} .code')[{index}].querySelector('button').click()")
        wait("__copied")
        return js("__copied")

    page.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
    page.send("Page.navigate", {"url": f"{base}/admin"})
    wait("typeof goTab==='function' && authOK===true && accountsReady && realKey")

    # Contents: a click opens the section, scrolling marks the one being read, another tab starts at its top.
    js("goTab('docs')")
    assert js(current) == "#docs-start"
    js("document.querySelector('.toc a[href=\"#docs-video\"]').click()")
    got = js(f"[document.activeElement.id,{current},Math.round({top})]")
    assert got == ["docs-video", "#docs-video", -8], got
    js("scrollBy(0,-300)")
    wait(current + "==='#docs-image'")
    js("scrollTo(0,0)")
    wait(current + "==='#docs-start'")
    js("scrollTo(0,document.documentElement.scrollHeight)")
    wait(current + "==='#docs-admin'")
    js("goSection('docs-clients')")            # too near the end to reach the top, still the marked one
    time.sleep(.3)
    assert js(current) == "#docs-clients"
    js("document.querySelector('#docs-start a[href=\"#set-connect\"]').click()")
    assert js("$('tab-settings').classList.contains('active')") and js(current) == "#set-connect"
    js("goTab('docs')")
    assert js("scrollY") == 0 and js(current) == "#docs-start"

    # The three values, and samples that hold the address of this server and only the code itself.
    for index, value in enumerate((base + "/v1", KEY, "muse-spark")):
        js(f"__copied='';document.querySelectorAll('#docs-start .ref-list button')[{index}].click()")
        wait("__copied")
        assert js("__copied") == value, index
    release.set()
    env = {**os.environ, "MUSE2API_KEY": KEY, "NO_PROXY": "127.0.0.1"}
    for lang in ("en", "vi", "zh"):
        js(f"localStorage.setItem('muse2api_lang','{lang}');window.__old=true")
        page.send("Page.reload")
        wait("!window.__old && typeof goTab==='function' && authOK===true && realKey")
        js("goTab('docs')")
        image = json.loads(subprocess.run(["bash", "-c", copied("image")], env=env, capture_output=True, text=True, timeout=20).stdout)
        assert image["data"][0]["url"].endswith("/v1/media/image_fixture.png"), image
        script = copied("python", 1).replace("m2a_...", KEY).replace("sleep(5)", "sleep(.1)")
        run = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=20)
        assert run.stdout.strip().endswith("/v1/media/video_fixture.mp4"), run.stdout + run.stderr
        create, query = copied("video", 0), copied("video", 1)
        task = json.loads(subprocess.run(["bash", "-c", create], env=env, capture_output=True, text=True, timeout=20).stdout)
        time.sleep(.3)
        done = json.loads(subprocess.run(["bash", "-c", query.replace("task_xxx", task["id"])], env=env, capture_output=True, text=True, timeout=20).stdout)
        assert done["status"] == "completed" and done["url"], done
        assert copied("chat").startswith(f'curl -X POST "{base}/v1/chat/completions"')
        compile(copied("python"), "sample", "exec")
        prompts = [p for _, p, _ in asked]
        asked.clear()
        assert len(prompts) == 3 and any({"en": "Shiba", "vi": "chó", "zh": "柴犬"}[lang] in p for p in prompts), prompts

    # API test: progress, result with its JSON, a refusal, and a lost connection that ends with the button usable.
    release.clear()
    js("localStorage.setItem('muse2api_lang','en');window.__old=true")
    page.send("Page.reload")
    wait("!window.__old && typeof goTab==='function' && authOK===true && accountsReady")
    js("goTab('play');$('imgSize').value='16:9';$('imgSize').dispatchEvent(new Event('change'));$('imgBtn').click();$('vidBtn').click()")
    assert js("$('imgPrompt').value").startswith("A Shiba Inu")
    assert js("[$('imgBtn').disabled,$('vidBtn').disabled]") == [True, True]
    wait("$('imgRes').innerText.startsWith('Generating') && $('vidRes').innerText.startsWith('Generating')")
    wait("document.body.classList.contains('is-live')")
    release.set()
    wait("$('imgRes').innerText.startsWith('Succeeded') && $('vidRes').innerText.startsWith('Succeeded')")
    wait("$('imgRes').querySelector('img').naturalWidth===1")
    assert js("$('vidRes').querySelector('video').src") == base + "/v1/media/video_fixture.mp4"
    assert js("JSON.parse($('imgRes').querySelector('pre').textContent).data[0].size") == "16:9"
    assert js("[$('imgBtn').disabled,$('vidBtn').disabled]") == [False, False]
    assert sorted(kind for kind, *_ in asked) == ["image", "video"] and len(m.store.tasks) == 8
    js("$('vidPrompt').value='refuse this';$('vidBtn').click()")
    wait("$('vidRes').innerText.startsWith('Failed') && !$('vidBtn').disabled")
    assert "fixture refused this prompt" in js("$('vidRes').innerText")
    js("$('imgPrompt').value=' ';$('imgBtn').click()")
    assert len(asked) == 3
    js("PLAY_ORIG=api;api=async(p,o)=>{if(p.startsWith('/v1/')&&!o)throw new Error('offline');return PLAY_ORIG(p,o)};"
       "setTimeoutOrig=setTimeout;setTimeout=(f,n)=>setTimeoutOrig(f,n===PLAY_WAIT?5:n);$('imgPrompt').value='x';$('imgBtn').click()")
    wait("$('imgRes').innerText.startsWith('Failed') && !$('imgBtn').disabled")
    assert "do not resubmit" in js("$('imgRes').innerText")
    js("api=PLAY_ORIG;setTimeout=setTimeoutOrig")

    # Settings: fields of another provider appear only when it is chosen.
    js("goTab('settings')")
    wait("!$('plannerProvider').disabled")
    assert js("$('inBase').value") == base + "/v1" and js("$('inKey').value") != KEY
    fields = "[$('plannerBase'),$('plannerKey'),$('plannerModel'),$('plannerTest'),$('plannerClear')].map(e=>e.checkVisibility())"
    assert js(fields) == [False] * 5
    js("$('plannerProvider').value='claude';$('plannerProvider').dispatchEvent(new Event('change'))")
    assert js(fields) == [True, True, True, True, False]
    js("$('generationQueueTimeout').value=120;$('generationQueueForm').requestSubmit()")
    wait("!$('generationQueueSave').disabled && [...document.querySelectorAll('.toast')].some(e=>e.textContent==='Queue settings saved')")
    assert m.QUEUE_POLICY.settings()["queue_timeout"] == 120

    for lang in ("en", "vi", "zh"):
        js(f"localStorage.setItem('muse2api_lang','{lang}');window.__old=true")
        page.send("Page.reload")
        wait("!window.__old && typeof goTab==='function' && authOK===true && accountsReady")
        js("goTab('settings')")
        wait("!$('plannerProvider').disabled")
        js("$('plannerProvider').value='openai';plannerShow();goTab('play');['image','video'].forEach(k=>playRun(k))")
        wait("$('imgRes').querySelector('pre') && $('vidRes').querySelector('pre')")
        for width in (1920, 1366, 1101, 1024, 961, 768, 600, 390, 320):
            page.send("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            for tab in ("play", "docs", "settings"):
                js(f"goTab('{tab}')")
                assert js("document.documentElement.scrollWidth") <= width, f"{tab} overflows at {width}px in {lang}"
                clipped = js("[...document.querySelectorAll('.tab.active *')].filter(e=>e.checkVisibility()&&!e.closest('pre,.toc,select')&&!e.matches('.guide,input')"
                             "&&e.scrollWidth>e.clientWidth+1&&getComputedStyle(e).display!=='inline').map(e=>e.tagName+'.'+e.className+' '+e.textContent.slice(0,40))")
                assert clipped == [], (lang, width, tab, clipped)
                covered = js("(()=>{const l=[...document.querySelectorAll('.tab.active .toc a')].at(-1);l.click();"
                             "const h=document.activeElement.querySelector('h2').getBoundingClientRect();"
                             "return document.elementFromPoint(h.left+5,h.top+h.height/2)?.closest('h2')?null:l.textContent})()")
                assert covered is None, (lang, width, tab, covered)
        page.send("Emulation.clearDeviceMetricsOverride")
        assert js("__errors") == [], js("__errors")
    print("PASS: page contents, runnable samples, API test states, settings, and layout")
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
