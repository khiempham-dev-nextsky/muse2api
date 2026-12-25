"""Muse's own Chinese replies are translated in a real page; only Chrome's Translator is stubbed."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOME = tempfile.mkdtemp(prefix="muse-vi-", dir=Path.home())
os.environ["MUSE2API_HOME"] = HOME

import requests  # noqa: E402

from cdp import CDP  # noqa: E402
from config import CFG  # noqa: E402

REPLY = "模型未生成媒体，仅返回文本: 抱歉，我需要更多信息"
STUB = """
localStorage.setItem('muse2api_lang', 'vi');
window.__state = 'downloadable'; window.__made = 0; window.__tried = 0; window.__fail = true;
window.Translator = {
  availability: async () => __state,
  create: async () => {
    __tried++;
    if (__fail) throw new Error('no network');
    __made++; __state = 'available';
    return { translate: async s => '[vi:' + s.length + ']' };
  },
};
"""

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    debug = sock.getsockname()[1]
chrome = subprocess.Popen(
    [CFG.chromium, "--headless=new", "--no-sandbox", "--no-first-run", "--remote-allow-origins=*",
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
    js = page.js

    def wait(expr, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if js(f"!!({expr})"):
                return
            time.sleep(.05)
        raise AssertionError(f"Condition failed: {expr}\n{js('document.getElementById(`probe`)?.innerHTML')}")

    page.send("Page.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source": STUB})
    page.send("Page.navigate", {"url": (ROOT / "admin.html").as_uri()})
    wait("document.readyState === 'complete' && typeof mtApply === 'function'")
    assert js("$('langSel').value") == "vi"
    # No Chinese is left anywhere on the page, including hidden tabs and tooltips.
    left = js("""(() => {
      const han = /[\\u3400-\\u9fff]/, skip = '[data-no-i18n],script,style', out = [];
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) if (han.test(w.currentNode.nodeValue) && !w.currentNode.parentElement.closest(skip)) out.push(w.currentNode.nodeValue.trim());
      for (const el of document.body.querySelectorAll('*')) if (!el.closest(skip))
        for (const a of ['placeholder', 'title', 'aria-label', 'alt']) if (han.test(el.getAttribute(a) || '')) out.push(a + ': ' + el.getAttribute(a));
      return JSON.stringify(out);
    })()""")
    assert left == "[]", left
    assert js("document.documentElement.lang") == "vi"
    assert js("document.querySelector('nav [data-t=canvas]').textContent.trim()") == "Canvas"
    assert js("document.querySelector('nav [data-t=media]').textContent.trim()") == "Thư viện"

    js("document.body.insertAdjacentHTML('beforeend', `<div id=probe>"
       "<div id=a data-mt></div><div id=b data-mt title=x></div><div id=c data-mt></div><div id=d></div></div>`)")
    reply = json.dumps(REPLY)
    js(f"for (const id of ['a','b','d']) $(id).textContent = {reply}")
    js(f"$('b').title = '第一行：甲\\n' + {reply}")
    js("$('c').textContent = '模型未生成媒体，仅返回文本: 视频生成对当前账号所在国家/地区不可用'")
    prefix = "Muse không tạo file mà chỉ trả lời: "
    done = f"{prefix}[vi:{len('抱歉，我需要更多信息')}]"

    def press():  # a real click: Chrome only downloads its language pack after one
        for kind in ("mousePressed", "mouseReleased"):
            page.send("Input.dispatchMouseEvent",
                      {"type": kind, "x": 5, "y": 5, "button": "left", "clickCount": 1})

    # Known refusals and the fixed part are Vietnamese before any click.
    wait("$('c').textContent.startsWith('Muse từ chối')")
    wait(f"$('a').textContent.startsWith({json.dumps(prefix)})")
    assert js("__made") == 0
    press()  # the download fails: the reply stays readable and the next click retries
    wait("__tried === 1 && !mtOpening")
    assert js("$('a').textContent") == prefix + "抱歉，我需要更多信息"
    js("__fail = false")
    press()
    for box in "ab":
        wait(f"$('{box}').textContent === {json.dumps(done)}")
    wait(f"$('b').title.endsWith({json.dumps(done)}) && !/[\\u3400-\\u9fff]/.test($('b').title)")
    assert js("$('d').textContent") == prefix + "抱歉，我需要更多信息", "unmarked text is left alone"
    # Later replies need no click, and replaced text is translated again.
    js("$('a').textContent = '另一个回复'")
    wait("$('a').textContent === '[vi:5]'")
    js(f"toast('提交失败：' + {reply}, 'bad')")
    wait(f"document.querySelector('.toast').textContent === {json.dumps('Gửi thất bại: ' + done)}")
    press()
    assert js("__made") == 1

    # A long task error stays readable in the task list.
    js("allTasks = [{id:'t1', kind:'video', status:'failed', created: 1, "
       f"error: {reply}}}]; renderTasks()")
    wait(f"document.querySelector('.task-err')?.textContent === {json.dumps(done)}")
    print("PASS: Muse replies are translated without a button, after the first click anywhere")
finally:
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
    time.sleep(.3)
    shutil.rmtree(HOME, ignore_errors=True)
