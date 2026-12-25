"""Canvas tab in a real browser against the real API; only the calls to muse.ai are stubbed."""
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
HOME = tempfile.mkdtemp(prefix="muse-canvas-", dir=Path.home())
KEY = "m2a_canvas_fixture"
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


chats = []
planning = threading.Event()


def fake_chat(cookies, prompt, *_, **__):
    chats.append(prompt)
    if "You plan image and video workflows" not in prompt:
        yield "A keeper climbs the stairs."
        return
    assert planning.wait(20)
    yield json.dumps({"name": "Lamp", "nodes": [
        {"id": "photo", "type": "asset", "label": "Lamp <b>photo</b>", "photo": 1},
        {"id": "room", "type": "asset", "label": "Photo of the room"},
        {"id": "notes", "type": "text", "label": "Notes", "from": ["photo"], "text": "Brass lamp"},
        {"id": "main", "type": "image", "label": "Main <img src=x onerror=alert(1)>", "from": ["photo", "notes"], "ratio": "3:4", "prompt": "Photo of @Image1"},
        {"id": "placed", "type": "image", "label": "In the room", "from": ["main", "room"], "ratio": "4:3", "prompt": "Put @Image1 in @Image2"},
        {"id": "clip", "type": "video", "label": "Clip", "from": ["placed"], "ratio": "16:9", "duration": 8, "prompt": "Slow push in on @Image1"}]})


m._run_generation = fake_generation
m.safe_chat_stream = fake_chat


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

    def wait(expr, seconds=8):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if js(f"!!({expr})"):
                return
            time.sleep(.1)
        raise AssertionError("Condition failed: " + expr)

    def clear():
        """Empty the canvas; the removed nodes fade out before they are gone."""
        js("CV_CMDS.clear()")
        wait("!document.querySelector('.cv-node')")

    def shot(name):
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            data = page.send("Page.captureScreenshot", {"format": "png"})["result"]["data"]
            (shots / f"{name}.png").write_bytes(base64.b64decode(data))

    def viewport(width, height=900):
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        time.sleep(.2)

    def mouse(kind, x, y, **extra):
        page.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1, **extra})

    def drag(start, end):
        mouse("mousePressed", *start, buttons=1)
        for i in range(1, 6):
            mouse("mouseMoved", *(a + (b - a) * i / 5 for a, b in zip(start, end)), buttons=1)
        mouse("mouseReleased", *end)

    def click(x, y, button="left"):
        mouse("mousePressed", x, y, button=button)
        mouse("mouseReleased", x, y, button=button)

    def center(selector):
        return js("(()=>{const b=document.querySelector(%s).getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]})()"
                  % json.dumps(selector))

    def node(index, selector=""):
        return f".cv-node[data-id='{js(f'cvDoc.nodes[{index}].id')}'] {selector}".strip()

    def key(name, code, modifiers=0):
        for kind in ("rawKeyDown", "keyUp"):
            page.send("Input.dispatchKeyEvent", {"type": kind, "key": name, "windowsVirtualKeyCode": code, "modifiers": modifiers})

    def menu(label):
        js("[...document.querySelectorAll('#cvMenu button')].find(b=>b.textContent.trim()===%s).click()" % json.dumps(label))

    def field(name, value):
        js("(()=>{const e=document.querySelector('[data-cv-field=%s]');e.value=%s;e.dispatchEvent(new Event('input',{bubbles:true}))})()"
           % (name, json.dumps(value)))

    def add_file(name, mime, data, opts="{}"):
        js("cvAddFiles([new File([Uint8Array.from(atob(%s),c=>c.charCodeAt(0))],%s,{type:%s})],cvCenter(),%s)"
           % (json.dumps(base64.b64encode(data).decode()), json.dumps(name), json.dumps(mime), opts))

    def reload():
        js("cvSave();cvSaveNow()", True)   # wait until it is stored
        js("window.__beforeReload=true")
        page.send("Page.reload")
        wait("!window.__beforeReload && typeof loadCanvas==='function' && authOK===true")
        js("goTab('canvas')")
        wait("cvReady && document.querySelectorAll('.cv-node').length===cvDoc.nodes.length && cvDoc.nodes.length")

    han = "[...$('tab-canvas').querySelectorAll('*')].filter(e=>!e.children.length&&!e.closest('[data-no-i18n]')&&/[\\u4e00-\\u9fff]/.test(e.textContent+(e.placeholder||'')+(e.title||'')+(e.getAttribute('aria-label')||''))).map(e=>e.outerHTML)"
    count = "[cvDoc.nodes.length,cvDoc.edges.length]"

    viewport(1440)
    page.send("Page.navigate", {"url": f"http://127.0.0.1:{port}/admin"})
    wait("typeof loadCanvas==='function' && authOK===true")
    js("goTab('canvas')")
    wait("!$('cvEmpty').hidden && !$('cvNoAccount').hidden")
    assert js(han) == [], js(han)
    # The template list scrolls by itself, and the zoom bar waits until there is something to zoom.
    assert js("document.querySelectorAll('#cvTemplates .tpl-art .done').length") >= js("CV_TEMPLATES.length")
    assert js("getComputedStyle(document.querySelector('.cv-view')).display") == "none"
    viewport(1440, 600)
    page.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 700, "y": 400, "deltaX": 0, "deltaY": 200})
    wait("$('cvEmpty').scrollTop>0")
    assert js("cvView.y") == 0
    js("$('cvEmpty').scrollTop=0")
    viewport(1440)
    shot("empty")

    # Right-click creates a node where the pointer is; dragging moves it and can be undone.
    click(620, 330, "right")
    wait("!$('cvMenu').hidden")
    assert js(han) == [], js(han)
    menu("Generate image")
    wait("cvDoc.nodes.length===1 && !$('cvPanel').hidden")
    assert js(han) == [], js(han)
    js("$('cvPanel').requestSubmit()")
    time.sleep(.3)
    assert not calls, "an empty prompt must not be submitted"
    field("prompt", "a red bicycle")
    before = js("[cvDoc.nodes[0].x,cvDoc.nodes[0].y]")
    x, y = center(node(0, ".cv-body"))
    drag((x, y), (x - 90, y + 40))
    assert js("[cvDoc.nodes[0].x,cvDoc.nodes[0].y]") == [before[0] - 90, before[1] + 40]
    js("document.activeElement.blur()")
    key("z", 90, 4)
    assert js("[cvDoc.nodes[0].x,cvDoc.nodes[0].y,cvDoc.nodes[0].prompt]") == [*before, "a red bicycle"]
    key("z", 90, 12)
    assert js("cvDoc.nodes[0].x") == before[0] - 90

    # Generating shows progress, survives a reload and ends with the image inside the node.
    js("cvSelect('node',cvDoc.nodes[0].id);$('cvPanel').requestSubmit()")
    wait("cvRuns[cvDoc.nodes[0].id].task && document.querySelector('.cv-state')")
    assert calls[0]["kind"] == "image" and calls[0]["mimes"] == []
    reload()
    assert js("!!document.querySelector('.cv-state')")
    release.set()
    wait("document.querySelector('.cv-node .cv-body img')?.naturalWidth>0 && !document.querySelector('.cv-state')")

    # Dragging a wire to an empty spot offers the next step and passes the result on as a reference.
    x, y = center(node(0, ".out"))
    drag((x, y), (x + 120, y + 30))
    wait("!$('cvMenu').hidden")
    shot("connect-menu")
    menu("Generate video")
    wait(count + ".join()==='2,1'")
    assert js("[...document.querySelectorAll('#cvPanel .ref-name')].map(e=>e.textContent)") == ["@Image1"]
    js("document.querySelector('[data-cv-tag]').click()")
    assert js("cvDoc.nodes[1].prompt") == "@Image1 "
    field("prompt", "orbit around @Image1")
    field("ratio", "9:16")
    field("duration", "8")
    shot("panel")
    js("$('cvPanel').requestSubmit()")
    wait("document.querySelectorAll('.cv-node .cv-play').length===1")
    assert calls[1]["kind"] == "video" and calls[1]["mimes"] == ["image/png"], calls[1]
    for part in ("9:16", "8 秒", "orbit around @Image1"):
        assert part in calls[1]["prompt"], part
    js("document.querySelector('.cv-play').click()")
    wait("$('mediaDialog').open && document.querySelector('#mediaPlayer video')")
    js("closeMediaPreview()")

    # A loop, a duplicate wire and unsupported inputs are refused.
    ids = js("cvDoc.nodes.map(n=>n.id)")
    assert js(f"cvLinkError('{ids[1]}','{ids[0]}')") == "不能连成循环"
    assert js(f"cvLinkError('{ids[0]}','{ids[1]}')") == "这两个节点已经连接"

    # Uploads: dropping a wire on a node connects them. A removed reference leaves its tag for the one that replaces it.
    add_file("bottle.png", "image/png", PNG)
    wait("cvDoc.nodes.length===3")
    js("cvFit()")
    drag(center(node(2, ".out")), center(node(1, ".cv-body")))
    wait(count + ".join()==='3,2'")
    assert js("cvSel.id===cvDoc.nodes[1].id && document.querySelectorAll('#cvPanel [data-cv-tag]').length===2")
    field("prompt", "put @Image2 next to @Image1")
    sources = "cvInputs(cvDoc.nodes[1]).refs.map(r=>r.tag+'='+cvDoc.nodes.indexOf(r.src)).join()"
    assert js(sources) == "@Image1=0,@Image2=2"
    js("document.querySelector('[data-cv-cut]').click()")
    assert js("cvDoc.nodes[1].prompt") == "put @Image1 next to @Image2" and js(sources) == "@Image1=2"
    js("$('cvPanel').requestSubmit()")
    time.sleep(.3)
    assert len(calls) == 2, "a tag that waits for a new picture must not be submitted"
    js(f"cvLink('{ids[0]}','{ids[1]}');cvChanged()")
    assert js(sources) == "@Image1=2,@Image2=0"
    js("[...document.querySelectorAll('[data-cv-cut]')].at(-1).click()")
    js("document.querySelector('[data-cv-cut]').click()")
    assert js("cvDoc.nodes[1].prompt") == "put @Image2 next to @Image1" and js(sources) == ""
    js("CV_CMDS.undo()")
    assert js("cvDoc.nodes[1].prompt") == "put @Image1 next to @Image2" and js(sources) == "@Image1=2"
    field("prompt", "use @Image3")
    js("$('cvPanel').requestSubmit()")
    time.sleep(.3)
    assert len(calls) == 2, "a tag without a matching reference must not be submitted"

    # A second run keeps the first result as an earlier version, also after undoing the edits.
    field("prompt", "spin @Image1")
    js("$('cvPanel').requestSubmit()")
    wait("cvRuns[cvDoc.nodes[1].id].versions.length===2 && document.querySelector('.cv-vers')")
    js("document.querySelector('[data-cv-act=prev]').click();CV_CMDS.undo();CV_CMDS.undo()")
    assert js("[cvRuns[cvDoc.nodes[1].id].versions.length,cvRuns[cvDoc.nodes[1].id].cur]") == [2, 0]
    js("cvSelect('node',cvDoc.nodes[1].id)")
    field("prompt", "<img src=x onerror=__errors.push('xss')> FAIL")
    js("$('cvPanel').requestSubmit()")
    wait("document.querySelector('.cv-fail')")
    assert "fixture failure" in js("document.querySelector('.cv-fail').textContent")
    shot("nodes")

    # Everything is still there after a reload, including the uploaded file.
    state = js("JSON.stringify([cvDoc,cvRuns])")
    reload()
    assert js("JSON.stringify([cvDoc,cvRuns])") == state
    wait("[...document.querySelectorAll('.cv-node img')].every(i=>i.complete&&i.naturalWidth)")

    # Undo brings back a deleted node together with its wires.
    before = js(count)
    js("cvSelect('node',cvDoc.nodes[1].id);document.activeElement.blur()")
    key("Backspace", 8)
    assert js(count)[0] == before[0] - 1
    key("z", 90, 4)
    assert js(count) == before

    # Text written by Muse feeds the next node; a template lays out a whole chain.
    clear()
    assert js(count) == [0, 0]
    # Character views: every step refers to the original photo first, and no nodes overlap.
    shot("templates")
    # Every template: tags match the wired references, photos are labelled, nothing overlaps.
    names = js("CV_TEMPLATES.map(x=>x.name)")
    assert len(set(names)) == len(names) >= 14
    for i, name in enumerate(names):
        js("cvDoc={nodes:[],edges:[]};cvChanged()")
        js(f"document.querySelector('[data-cv-template=\"{i}\"]').click()")
        problems = js('''(()=>{const bad=[];
          cvDoc.nodes.forEach((n,i)=>{
            if(n.type==='asset'){if(!n.label)bad.push('label '+i);return}
            const tags=cvInputs(n).refs.map(r=>r.tag);
            if(stMissingTag(n.prompt,tags))bad.push('unknown tag '+i);
            tags.forEach(x=>{if(!n.prompt.includes(x))bad.push('unused '+x+' '+i)});
            if(!ST_RATIOS[n.type]?.includes(n.ratio)&&n.type!=='text')bad.push('ratio '+i);
            if(n.type==='video'&&n.duration!==CV_TEMPLATES[IDX].nodes[i].duration)bad.push('duration '+i);
          });
          // Photo nodes grow to 560px once a tall photo is in.
          const box=cvDoc.nodes.map(n=>({...cvBox(n),...(n.type==='asset'?{h:560}:{})}));
          box.forEach((p,i)=>box.slice(i+1).forEach(q=>{
            if(!(p.x+p.w<=q.x||q.x+q.w<=p.x||p.y+p.h<=q.y||q.y+q.h<=p.y))bad.push('overlap '+i)}));
          return bad})()'''.replace("IDX", str(i)))
        assert problems == [], (name, problems)
    use = lambda name: js(f"document.querySelector('[data-cv-template=\"{names.index(name)}\"]').click()")
    # A library image fills the empty photo node; the dialog opens in the middle of the window.
    use("商品广告")
    js("cvEls.get(cvDoc.nodes.at(-4).id).el.querySelector('[data-cv-act=library]').click()")
    wait("document.querySelector('#stLibGrid .thumb[data-name$=png]')")
    assert abs(js("(()=>{const b=$('stLibDialog').getBoundingClientRect();return b.left+b.width/2-document.documentElement.clientWidth/2})()")) < 2
    js("document.querySelector('#stLibGrid .thumb[data-name$=png]').click()")
    wait("cvDoc.nodes.at(-4).media?.kind==='image'")
    clear()
    use("角色多视角")
    assert js(count) == [6, 9]
    assert js("cvDoc.nodes.slice(1).every(n=>cvInputs(n).refs[0].src===cvDoc.nodes[0]"
              "&&!stMissingTag(n.prompt,cvInputs(n).refs.map(r=>r.tag)))")
    assert js("""cvDoc.nodes.every((a,i)=>cvDoc.nodes.slice(i+1).every(b=>{const p=cvBox(a),q=cvBox(b);
              return p.x+p.w<=q.x||q.x+q.w<=p.x||p.y+p.h<=q.y||q.y+q.h<=p.y}))""")
    shot("character-template")
    # On a canvas in use, the add menu places a template below everything else.
    js("$('cvAdd').click()")
    pick = "[...document.querySelectorAll('#cvMenu button')].find(b=>b.textContent==='%s').click()"
    js(pick % "Use a template")
    shot("template-menu")
    js(pick % "Character turnaround")
    assert js(count) == [12, 18]
    assert js("Math.min(...cvDoc.nodes.slice(6).map(n=>n.y))>Math.max(...cvDoc.nodes.slice(0,6).map(n=>{const b=cvBox(n);return b.y+b.h}))")
    # The view moves to the template that was just added.
    assert js("cvDoc.nodes.slice(6).every(n=>{const b=cvEls.get(n.id).el.getBoundingClientRect(),s=$('cvStage').getBoundingClientRect();"
              "return b.left>=s.left&&b.right<=s.right&&b.top>=s.top&&b.bottom<=s.bottom})")
    shot("character-template-added")
    clear()
    use("故事短片")
    assert js(count) == [3, 3]
    shot("template")
    js("cvSelect('node',cvDoc.nodes[1].id);$('cvPanel').requestSubmit()")
    time.sleep(.3)
    assert len(calls) == 4, "an empty upstream node must block generation"
    m.store.pick_account = lambda **_: {"id": "fixture", "cookies": {}}
    js("cvSelect('node',cvDoc.nodes[0].id);$('cvPanel').requestSubmit()")
    wait("cvDoc.nodes[0].text")
    assert js("document.querySelector('[data-cv-text]').value") == "A keeper climbs the stairs."
    assert "lighthouse keeper" in chats[0]
    js("cvSelect('node',cvDoc.nodes[1].id);$('cvPanel').requestSubmit()")
    wait("cvRuns[cvDoc.nodes[1].id]?.versions.length===1")
    assert "film still" in calls[-1]["prompt"] and "A keeper climbs the stairs." in calls[-1]["prompt"]

    # Library media, zooming at the pointer, the minimap, and a second tab showing the same canvas.
    js("cvPickLibrary(cvCenter())")
    wait("document.querySelector('#stLibGrid .thumb[data-name$=mp4]')")
    js("document.querySelector('#stLibGrid .thumb[data-name$=mp4]').click()")
    wait("cvDoc.nodes.length===4 && cvDoc.nodes[3].media.kind==='video'")
    point = js("cvToWorld(700,400)")
    mouse("mouseWheel", 700, 400, button="none", deltaX=0, deltaY=-30, modifiers=2)
    wait("cvView.z>.5")
    assert all(abs(point[k] - js("cvToWorld(700,400)")[k]) < .01 for k in "xy")
    js("CV_CMDS.map();cvFit()")
    assert js("document.querySelectorAll('#cvMap rect').length") == 5
    assert js("$('cvMap').getBoundingClientRect().width") == 200
    js("CV_CMDS.map()")
    assert js("$('cvMap').getBoundingClientRect().width") == 0
    js("CV_CMDS.map()")
    shot("map")
    # Template prompts saved in another language follow the page language on load; edited ones stay.
    js("(()=>{const p=CV_TEMPLATES.find(x=>x.name==='电影海报').nodes[1].prompt;"
       "cvDoc.nodes[0].prompt=p+'!';cvDoc.nodes[1].prompt=p;cvDoc.nodes[2].prompt=I18N_VI_UI[p];cvSave()})()")
    js("cvSaveNow()")
    other = requests.put(f"http://127.0.0.1:{debug}/json/new?http://127.0.0.1:{port}/admin", timeout=5).json()
    second = CDP(other["webSocketDebuggerUrl"], timeout=15)
    try:
        second.send("Runtime.enable")
        end = time.monotonic() + 15
        while not second.js("typeof loadCanvas==='function' && authOK===true") and time.monotonic() < end:
            time.sleep(.1)
        second.js("goTab('canvas')")
        while second.js("cvDoc.nodes.length") != 4 and time.monotonic() < end:
            time.sleep(.1)
        prompts = second.js("cvDoc.nodes.slice(0,3).map(n=>n.prompt)")
        assert prompts[0].startswith("以 @Image1") and prompts[0].endswith("!")
        assert all(p.startswith("Design a mystery movie poster") for p in prompts[1:])
        second.js("cvMark();cvDoc.nodes[0].text='from the other tab';cvChanged();cvSaveNow()")
        wait("cvDoc.nodes[0].text==='from the other tab'")
    finally:
        second.close()
        requests.get(f"http://127.0.0.1:{debug}/json/close/{other['id']}", timeout=5)

    # The parameter panel does not hide the node that feeds the selected one.
    js("CV_CMDS.clear();cvMake('image',{x:0,y:0});cvMake('image',{x:410,y:0});cvLink(cvDoc.nodes[0].id,cvDoc.nodes[1].id);"
       "cvChanged();cvFit();cvSelect('node',cvDoc.nodes[1].id)")
    assert js("(()=>{const p=$('cvPanel').getBoundingClientRect(),n=cvEls.get(cvDoc.nodes[0].id).el.getBoundingClientRect();"
              "return Math.max(0,Math.min(p.right,n.right)-Math.max(p.left,n.left))*Math.max(0,Math.min(p.bottom,n.bottom)-Math.max(p.top,n.top))/(n.width*n.height)})()") < .35
    assert js("(()=>{const b=cvEls.get(cvSel.id).el.querySelector('[data-cv-act=del]').getBoundingClientRect();"
              "return document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)?.closest('[data-cv-act]')?.dataset.cvAct})()") == "del"
    js("CV_CMDS.undo()")

    # The layout holds at every width and the parameter panel stays inside the canvas.
    for width in (1920, 1440, 1024, 768, 390, 320):
        viewport(width)
        js("cvFit();cvSelect('node',cvDoc.nodes[2].id)")
        assert js("document.documentElement.scrollWidth") <= width, f"page overflows at {width}px"
        assert js("(()=>{const p=$('cvPanel').getBoundingClientRect(),s=cvStageBox();return p.left>=s.left&&p.right<=s.right&&p.top>=s.top&&p.bottom<=s.bottom})()"), f"panel leaves the canvas at {width}px"
        if width == 390:
            shot("mobile")

    # One click on the photo runs every following step in order, and a failed step stops the ones after it.
    viewport(1440)
    def photo_set():
        """A photo, notes about it, and six pictures that use both."""
        js("cvPlace([{type:'asset',want:'image',label:'商品照片'},"
           "{type:'text',from:[0],label:'商品说明',prompt:'Describe @Image1'},"
           "...['主图','细节特写','手持展示','使用中','质地展示','场景图'].map((label,i)=>({type:'image',from:[0,1],"
           "ratio:'3:4',label,col:2+i%3,row:i>2?1:0,prompt:'Picture '+i+' of @Image1'}))])")
    def fill_photo():
        js("cvEls.get(cvDoc.nodes[0].id).el.querySelector('[data-cv-act=library]').click()")
        wait("document.querySelector('#stLibGrid .thumb[data-name$=png]')")
        js("document.querySelector('#stLibGrid .thumb[data-name$=png]').click()")
        wait("cvDoc.nodes[0].media")
    clear()
    photo_set()
    fill_photo()
    before, asked = len(calls), len(chats)
    js("cvFit()")
    shot("photo-set")
    js("document.querySelector('.cv-all').click()")
    assert js("cvQueue.size") == 6 and js("document.querySelectorAll('.cv-state').length") == 7
    assert js("[...document.querySelectorAll('.cv-all')].every(b=>!b.offsetParent)")
    wait("cvDoc.nodes.slice(2).every(n=>cvRuns[n.id]?.versions.length===1)", 40)
    assert len(chats) == asked + 1 and len(calls) == before + 6
    assert all("A keeper climbs the stairs." in c["prompt"] and c["mimes"] == ["image/png"] for c in calls[before:])
    assert js("[...document.querySelectorAll('.cv-all')].every(b=>!b.offsetParent)") and js("cvQueue.size") == 0
    shot("photo-set-done")
    clear()
    use("角色多视角")
    fill_photo()
    js("cvDoc.nodes[1].prompt+=' FAIL';document.querySelector('.cv-all').click()")
    wait("cvRuns[cvDoc.nodes[1].id]?.error", 15)
    time.sleep(.5)
    assert len(calls) == before + 7 and js("cvQueue.size") == 0

    # Every unfinished node has its own button; it does not open the panel, and earlier steps run first when needed.
    clear()
    photo_set()
    fill_photo()
    js("cvFit()")
    before, asked = len(calls), len(chats)
    make = "[...document.querySelectorAll('.cv-make')].filter(b=>b.offsetParent)"
    assert js(make + ".map(b=>b.textContent)") == ["Generate text"] + ["Generate image"] * 6
    click(*center(node(3, ".cv-make")))
    assert js("$('cvPanel').hidden") and js("cvSel") is None
    wait("cvRuns[cvDoc.nodes[3].id]?.versions.length===1", 15)
    assert (len(chats), len(calls)) == (asked + 1, before + 1), "only the notes and this picture"
    assert "A keeper climbs the stairs." in calls[before]["prompt"]
    assert js(make + ".length") == 5
    shot("make-buttons")
    js("cvDoc.nodes[4].prompt+=' FAIL';cvRender()")
    click(*center(node(4, ".cv-make")))
    wait("cvRuns[cvDoc.nodes[4].id]?.error", 15)
    assert js("!!document.querySelector(%s)" % json.dumps(node(4, ".cv-make"))), "a failed step can be tried again"
    js("CV_CMDS.clear();cvAddNode('image',cvCenter());cvNode(cvSel.id).prompt='A';cvChanged()")
    assert js("$('cvAllBar').hidden"), "one node has its own button"
    js("cvAddNode('image',cvCenter());cvNode(cvSel.id).prompt='B';cvChanged()")
    assert js("[$('cvAllBar').hidden,$('cvAllText').textContent]") == [False, "2 nodes ready to generate"], "separate nodes count too"
    js("CV_CMDS.clear();cvAddNode('image',cvCenter());cvDuplicate(cvSel.id);cvDuplicate(cvDoc.nodes[0].id)")
    assert js("cvDoc.nodes.every((a,i)=>cvDoc.nodes.slice(i+1).every(b=>{const p=cvBox(a),q=cvBox(b);"
              "return p.x+p.w<=q.x||q.x+q.w<=p.x||p.y+p.h<q.y||q.y+q.h<p.y}))"), "copies never cover each other"
    clear()
    js("cvAddNode('image',cvCenter())")
    assert js(make + ".length") == 0, "nothing to generate without a prompt"
    field("prompt", "A red door")
    assert js(make + ".length") == 1
    clear()
    js("cvAddNode('text',cvCenter())")
    field("prompt", "Write a line")
    assert js(make + ".length") == 1
    js("(()=>{const e=document.querySelector('[data-cv-text]');e.focus();e.value='My own line';e.dispatchEvent(new Event('input',{bubbles:true}));cvRender()})()")
    assert js(make + ".length") == 0 and js("document.activeElement.matches('[data-cv-text]')")

    # An idea and a photo become connected nodes; nothing is generated until the user asks for it.
    js("cvAddFiles([],cvCenter());CV_CMDS.clear()")
    before, asked = len(calls), len(chats)
    js("document.querySelector('.cv-plan-open').click()")
    wait("$('cvPlanDialog').open && planSettings && $('cvPlanModel').textContent")
    assert js(han) == [], js(han)
    js("$('cvPlanGo').click()")
    wait("$('cvPlanError').textContent==='Describe your idea first'")
    assert len(chats) == asked
    js("$('cvPlanLibrary').click()")
    wait("document.querySelector('#stLibGrid .thumb[data-name$=png]')")
    js("document.querySelector('#stLibGrid .thumb[data-name$=png]').click()")
    js("$('cvPlanIdea').value='A lamp in my room, then a video'")
    js("planAddFiles([new File(['x'],'song.mp3',{type:'audio/mpeg'})])")
    wait("planPhotos.length===1 && $('cvPlanError').textContent.startsWith('Only images')")
    shot("plan-dialog")
    js("$('cvPlanGo').click()")
    wait("!$('cvPlanBusy').hidden && $('cvPlanFields').disabled")
    shot("plan-busy")
    js("$('cvPlanDialog').close()")
    planning.set()
    wait("!planStop")
    time.sleep(.5)
    assert js("cvDoc.nodes.length") == 0, "a cancelled plan must not add nodes"
    assert js("$('cvPlanIdea').value") == "A lamp in my room, then a video" and js("planPhotos.length") == 1
    js("planOpen().then(()=>$('cvPlanGo').click())")
    wait("!$('cvPlanDialog').open && cvDoc.nodes.length===6", 15)
    time.sleep(.3)
    shot("plan-built")
    assert js("cvDoc.edges.length") == 6 and js("planPhotos.length") == 0 and js("$('cvPlanIdea').value") == ""
    assert js("cvDoc.nodes.find(n=>n.label==='Lamp <b>photo</b>').media.kind") == "image"
    assert js("cvDoc.nodes.find(n=>n.type==='text').text") == "Brass lamp"
    assert js("document.querySelectorAll('#cvNodes b, #cvNodes img[src=x]').length") == 1, "labels must be shown as text"
    assert js("$('cvAllText').textContent").startswith("1 photo(s) missing") and js("$('cvAllRun').disabled")
    assert len(calls) == before, "planning must not generate"
    js("cvEls.get(cvDoc.nodes.find(n=>n.label==='Photo of the room').id).el.querySelector('[data-cv-act=library]').click()")
    wait("document.querySelector('#stLibGrid .thumb[data-name$=png]')")
    js("document.querySelector('#stLibGrid .thumb[data-name$=png]').click()")
    wait("$('cvAllText').textContent==='3 nodes ready to generate' && !$('cvAllRun').disabled")
    reload()
    wait("!$('cvAllBar').hidden && $('cvAllText').textContent==='3 nodes ready to generate'")
    shot("generate-all")
    assert js(han) == [], js(han)
    js("$('cvAllRun').click()")
    assert js("$('cvAllBar').hidden")
    wait("cvTodo(cvDoc.nodes.map(n=>n.id)).length===0 && cvQueue.size===0 && !Object.values(cvRuns).some(r=>r.busy)", 40)
    assert js("$('cvAllBar').hidden")
    assert [c["kind"] for c in calls[before:]] == ["image", "image", "video"]
    assert "Brass lamp" in calls[before]["prompt"] and len(calls[before + 1]["mimes"]) == 2
    js("cvStep(cvUndo,cvRedo)")
    for width in (390, 1024):
        viewport(width)
        js("planOpen()")
        wait("$('cvPlanDialog').open")
        assert js("(()=>{const b=$('cvPlanDialog').getBoundingClientRect();return b.left>=0&&b.right<=innerWidth&&b.bottom<=innerHeight})()"), width
        js("$('cvPlanDialog').close()")

    # The planning model is chosen in the settings; its key is never shown again.
    viewport(1440)
    js("goTab('settings')")
    wait("!$('plannerProvider').disabled && $('plannerProvider').value==='muse' && $('plannerFields').hidden")
    js("$('plannerProvider').value='claude';$('plannerProvider').dispatchEvent(new Event('change'))")
    assert js("[$('plannerBase').value,$('plannerModel').value,$('plannerFields').hidden]") == ["https://api.anthropic.com", "claude-opus-5-6", False]
    js("$('plannerBase').value='http://127.0.0.1:9';$('plannerKey').value='sk-canvas-fixture';$('plannerTest').click()")
    wait("$('plannerResult').textContent.startsWith('Could not connect')")
    js("$('plannerForm').requestSubmit()")
    wait("$('plannerKey').value==='' && !$('plannerClear').hidden")
    shot("planner-settings")
    assert "sk-canvas-fixture" not in js("document.documentElement.outerHTML")
    js("goTab('canvas');planOpen()")
    wait("$('cvPlanModel').textContent==='Planned by claude-opus-5-6. Your description and photos are sent to 127.0.0.1:9'")
    js("$('cvPlanIdea').value='x';$('cvPlanGo').click()")
    wait("$('cvPlanError').textContent.startsWith('Could not connect')")
    js("$('cvPlanDialog').close()")

    # A text node can be written by Muse or by a model from the settings.
    asked = []
    m.complete = lambda service, system, text, images: (asked.append((service["provider"], text, len(images))), "Light for the late hours")[1]
    models = "[...document.querySelectorAll('[data-cv-field=model] option')].map(o=>o.textContent)"
    js("cvPlace([{type:'image',label:'Lamp',from:[],ratio:'1:1',prompt:'x',col:0,row:0},"
       "{type:'text',label:'Slogan',from:[0],prompt:'Slogan for @Image1',col:1,row:0}])")
    js("(()=>{const [lamp,slogan]=cvDoc.nodes.slice(-2);cvRun(lamp.id).versions.push(Object.values(cvRuns).flatMap(r=>r.versions).find(v=>v.kind==='image'));"
       "cvChanged();cvSelect('node',slogan.id)})()")
    wait("document.querySelector('[data-cv-field=model]')")
    assert js(models) == ["Muse", "claude-opus-5-6", "Add or change a model…"], js(models)
    assert js("document.querySelector('[data-cv-field=model]').value") == ""
    field("model", "claude")
    shot("text-model")
    assert js(han) == [], js(han)
    js("$('cvPanel').requestSubmit()")
    wait("cvNode(cvSel.id).text==='Light for the late hours'")
    assert asked == [("claude", "Slogan for @Image1", 1)], asked
    reload()
    js("cvSelect('node',cvDoc.nodes.at(-1).id)")
    wait("document.querySelector('[data-cv-field=model]')?.value==='claude'")
    field("model", "setup")
    wait("$('tab-settings').classList.contains('active')")
    js("goTab('canvas')")
    assert js("cvDoc.nodes.at(-1).model") == "claude"
    assert js("__errors") == [], js("__errors")
    print("PASS: canvas creates, connects, generates, undoes and restores nodes")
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
