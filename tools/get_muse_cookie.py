#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""muse2api Cookie 助手 —— 一键把 muse.ai 的登录 cookie 导入账号池。

为什么需要这个脚本？
    muse.ai 的关键会话 cookie（hatch_sess / hatch_vml）带 httpOnly 标记，
    网页里的 document.cookie 读不到它们。只有从浏览器底层
    （Chrome DevTools Protocol）才能读到。hatch_gw 是可重新签发的路由缓存。
    所以没法用「小书签」或「控制台一行代码」解决，必须让脚本驱动浏览器。

它是怎么工作的？
    1. 用一个独立的临时配置目录启动一个 Chrome 窗口（不影响你日常用的浏览器）
    2. 你在那个窗口里登录 muse.ai
    3. 脚本轮询读取 cookie，一拿到就自动上传到 muse2api
    4. 关掉窗口，完事

用法（macOS / Linux 上把 python 换成 python3）：
    python get_muse_cookie.py --base http://your-server-ip:18610 --key m2a_xxx
    python get_muse_cookie.py --base http://your-server-ip:18610 --key m2a_xxx --label acc-01
    python get_muse_cookie.py --base http://your-server-ip:18610 --key m2a_xxx --many

--many 一次导入多个账号：启动后粘贴代理列表（每行一个账号），或直接输入账号数量。
每个账号一个窗口、一份独立的登录态和各自的代理；登录后代理会和账号一起保存。

也可以先用环境变量，省得每次敲：
    set MUSE2API_BASE=http://your-server-ip:18610     (Windows)
    set MUSE2API_KEY=m2a_xxx
    export MUSE2API_BASE=...                          (macOS / Linux)
    export MUSE2API_KEY=...

只依赖 Python 标准库（Python 3.8+），不需要 pip install 任何东西。
"""

from __future__ import annotations

import argparse
import base64
import html
import ipaddress
import json
import locale
import os
import re
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote, unquote, urlsplit

SITE = "https://muse.ai/"
ESSENTIAL = ("hatch_sess",)
DOMAIN_HINT = "muse.ai"
SETTLE = 5          # 登录后 cookie 会陆续写入，名单稳定这么多秒才取
SETTLE_MAX = 30     # 名单一直在变也不再等
STUCK = 10          # 登录后这么多秒还不能用，就提醒用户窗口里还有步骤没做完
MAX_ACCOUNTS = 50


# ---------------------------------------------------------------- 语言
# 中文是源语言；新增文案时在两张表里都补上译文，{变量} 保持一致。
TEXT = {
    "vi": {
        "muse2api Cookie 助手": "Nhập tài khoản Muse vào muse2api",
        "✗ 缺少参数，需要 --base 和 --key。完整命令可以在管理页「添加账号 → 本机脚本」里复制。":
            "✗ Thiếu --base hoặc --key. Hãy copy lệnh đầy đủ trong app: Thêm tài khoản → Chạy script.",
        "✗ 没找到 Chrome / Edge 浏览器。请先安装 Chrome，或用 --chrome \"完整路径\" 手动指定。":
            "✗ Không tìm thấy Chrome hoặc Edge. Hãy cài Chrome, hoặc chỉ đường dẫn bằng --chrome \"đường dẫn\".",
        "✗ API Key 不对，请在管理页重新复制命令。": "✗ Sai API Key. Hãy copy lại lệnh trong app.",
        "✗ 连不上 {base}：{reason}": "✗ Không kết nối được tới {base}: {reason}",
        "每行粘贴一个代理，一行就是一个账号，例如：": "Dán proxy, mỗi dòng là một tài khoản, ví dụ:",
        "想自己起名就写成：名称 | 代理。不用代理就直接输入账号数量，例如 5。":
            "Muốn tự đặt tên thì viết: tên | proxy. Không dùng proxy thì gõ số tài khoản, ví dụ 5.",
        "粘贴完按一次空回车开始：": "Dán xong bấm Enter thêm một lần ở dòng trống để bắt đầu:",
        "第 {n} 行的代理格式不对，请用 host:port:user:pass 或 socks5://host:port:user:pass。":
            "Proxy ở dòng {n} sai định dạng. Hãy dùng host:port:user:pass hoặc socks5://host:port:user:pass.",
        "没有输入任何账号。": "Chưa nhập tài khoản nào.",
        "一次最多 {max} 个账号。": "Mỗi lần tối đa {max} tài khoản.",
        "共 {n} 个账号，同时打开最多 {m} 个窗口。登录好一个，窗口会自动关闭并打开下一个。":
            "Có {n} tài khoản, mở tối đa {m} cửa sổ cùng lúc. Đăng nhập xong cái nào thì cửa sổ đó tự đóng và mở cái tiếp theo.",
        "请在弹出的窗口里登录 muse.ai，看到聊天界面后等几秒，脚本会自动导入。":
            "Hãy đăng nhập muse.ai trong cửa sổ vừa mở. Vào được khung chat rồi thì đợi vài giây, script sẽ tự nhập vào app.",
        "不要点退出登录，也不要自己关窗口。": "Đừng bấm đăng xuất và đừng tự đóng cửa sổ.",
        "窗口已打开{via}": "Đã mở cửa sổ{via}",
        "，代理 {proxy}": ", proxy {proxy}",
        "代理连不上（{reason}）。如果是 SOCKS5 代理，请在前面加 socks5://":
            "proxy không kết nối được ({reason}). Nếu là proxy SOCKS5, hãy thêm socks5:// ở đầu",
        "代理连不上（{reason}）": "proxy không kết nối được ({reason})",
        "浏览器没能启动（{reason}）": "không mở được trình duyệt ({reason})",
        "已登录，但还不能用。请按窗口里的提示做完剩下的步骤（例如安全验证），之后会自动导入。":
            "Đã đăng nhập nhưng chưa dùng được. Hãy làm nốt các bước hiện trong cửa sổ, ví dụ xác minh bảo mật, rồi app tự nhập.",
        "窗口被关掉了": "cửa sổ đã bị đóng",
        "等待超时，还没登录": "hết thời gian chờ mà chưa đăng nhập",
        "上传失败（{reason}）": "không lưu được vào app ({reason})",
        "已导入，登录有效期到 {until}": "Đã nhập vào app, phiên đăng nhập có hạn đến {until}",
        "注意：{warning}": "Lưu ý: {warning}",
        "Cookie 已经拿到，可以把下面这行粘贴到管理页「添加账号 → 粘贴 Cookie」：":
            "Đã lấy được cookie. Bạn có thể dán dòng dưới vào app: Thêm tài khoản → Dán cookie:",
        "等待登录：{labels}（剩余 {left} 秒）": "Đang chờ đăng nhập: {labels} (còn {left} giây)",
        "完成：成功 {ok}，未成功 {bad}。": "Xong: {ok} tài khoản đã nhập, {bad} chưa được.",
        "打开 {url} 查看账号。": "Mở {url} để xem tài khoản.",
        "已取消。": "Đã hủy.",
        "把 muse.ai 的登录 cookie 一键导入 muse2api 账号池":
            "Đăng nhập muse.ai rồi tự nhập tài khoản vào muse2api",
        "muse2api 地址，如 http://your-server-ip:18610":
            "địa chỉ muse2api, ví dụ http://127.0.0.1:18610",
        "API Key（m2a_ 开头）":
            "API Key (bắt đầu bằng m2a_)",
        "账号标签，如 acc-01；配合 --many 时是编号前缀":
            "tên tài khoản, ví dụ acc-01; dùng với --many thì là phần đầu của tên",
        "一次导入多个账号：启动后粘贴代理列表，或输入账号数量":
            "nhập nhiều tài khoản một lượt: chạy rồi dán danh sách proxy, hoặc gõ số tài khoản",
        "配合 --many：同时打开的窗口数，默认 5":
            "dùng với --many: số cửa sổ mở cùng lúc, mặc định 5",
        "输出语言，默认跟随系统":
            "ngôn ngữ hiển thị, mặc định theo máy",
        "多少秒没有账号登录成功就放弃，默认 600":
            "dừng nếu chừng này giây không có tài khoản nào đăng nhập xong, mặc định 600",
        "上传成功后不关闭浏览器窗口":
            "nhập xong vẫn giữ cửa sổ trình duyệt",
        "调试端口，默认自动选择；不能和 --many 一起用":
            "cổng điều khiển trình duyệt, mặc định tự chọn; không dùng cùng --many",
        "手动指定浏览器可执行文件路径":
            "đường dẫn tới Chrome hoặc Edge nếu không tự tìm thấy",
    },
    "en": {
        "muse2api Cookie 助手": "Import Muse accounts into muse2api",
        "✗ 缺少参数，需要 --base 和 --key。完整命令可以在管理页「添加账号 → 本机脚本」里复制。":
            "✗ --base and --key are required. Copy the full command from the admin page: Add account → Local script.",
        "✗ 没找到 Chrome / Edge 浏览器。请先安装 Chrome，或用 --chrome \"完整路径\" 手动指定。":
            "✗ Chrome or Edge was not found. Install Chrome, or pass its path with --chrome \"path\".",
        "✗ API Key 不对，请在管理页重新复制命令。": "✗ Wrong API key. Copy the command from the admin page again.",
        "✗ 连不上 {base}：{reason}": "✗ Cannot reach {base}: {reason}",
        "每行粘贴一个代理，一行就是一个账号，例如：": "Paste your proxies, one line per account, for example:",
        "想自己起名就写成：名称 | 代理。不用代理就直接输入账号数量，例如 5。":
            "To name an account, write: name | proxy. Without proxies, just type the number of accounts, e.g. 5.",
        "粘贴完按一次空回车开始：": "Then press Enter on an empty line to start:",
        "第 {n} 行的代理格式不对，请用 host:port:user:pass 或 socks5://host:port:user:pass。":
            "The proxy on line {n} is not valid. Use host:port:user:pass or socks5://host:port:user:pass.",
        "没有输入任何账号。": "No accounts were entered.",
        "一次最多 {max} 个账号。": "At most {max} accounts at a time.",
        "共 {n} 个账号，同时打开最多 {m} 个窗口。登录好一个，窗口会自动关闭并打开下一个。":
            "{n} accounts, up to {m} windows at once. When one is signed in, its window closes and the next one opens.",
        "请在弹出的窗口里登录 muse.ai，看到聊天界面后等几秒，脚本会自动导入。":
            "Sign in to muse.ai in the window that opened. Once you see the chat, wait a few seconds and it is imported for you.",
        "不要点退出登录，也不要自己关窗口。": "Do not sign out and do not close the window yourself.",
        "窗口已打开{via}": "Window opened{via}",
        "，代理 {proxy}": ", proxy {proxy}",
        "代理连不上（{reason}）。如果是 SOCKS5 代理，请在前面加 socks5://":
            "the proxy did not connect ({reason}). If it is a SOCKS5 proxy, put socks5:// in front",
        "代理连不上（{reason}）": "the proxy did not connect ({reason})",
        "浏览器没能启动（{reason}）": "the browser did not start ({reason})",
        "已登录，但还不能用。请按窗口里的提示做完剩下的步骤（例如安全验证），之后会自动导入。":
            "Signed in, but not usable yet. Finish the steps shown in the window, such as a security check, and it is imported for you.",
        "窗口被关掉了": "the window was closed",
        "等待超时，还没登录": "timed out before signing in",
        "上传失败（{reason}）": "could not be saved ({reason})",
        "已导入，登录有效期到 {until}": "Imported, session valid until {until}",
        "注意：{warning}": "Note: {warning}",
        "Cookie 已经拿到，可以把下面这行粘贴到管理页「添加账号 → 粘贴 Cookie」：":
            "The cookies were captured. You can paste this line into the admin page: Add account → Paste cookies:",
        "等待登录：{labels}（剩余 {left} 秒）": "Waiting for sign-in: {labels} ({left}s left)",
        "完成：成功 {ok}，未成功 {bad}。": "Done: {ok} imported, {bad} not imported.",
        "打开 {url} 查看账号。": "Open {url} to see the accounts.",
        "已取消。": "Cancelled.",
        "把 muse.ai 的登录 cookie 一键导入 muse2api 账号池":
            "Sign in to muse.ai and import the account into muse2api",
        "muse2api 地址，如 http://your-server-ip:18610":
            "muse2api address, e.g. http://127.0.0.1:18610",
        "API Key（m2a_ 开头）":
            "API key (starts with m2a_)",
        "账号标签，如 acc-01；配合 --many 时是编号前缀":
            "account name, e.g. acc-01; with --many it is the name prefix",
        "一次导入多个账号：启动后粘贴代理列表，或输入账号数量":
            "import many accounts: paste a proxy list after it starts, or type how many",
        "配合 --many：同时打开的窗口数，默认 5":
            "with --many: windows open at once, 5 by default",
        "输出语言，默认跟随系统":
            "output language, follows the system by default",
        "多少秒没有账号登录成功就放弃，默认 600":
            "give up after this many seconds without a sign-in, 600 by default",
        "上传成功后不关闭浏览器窗口":
            "keep the browser window open after the import",
        "调试端口，默认自动选择；不能和 --many 一起用":
            "browser control port, chosen automatically; not for --many",
        "手动指定浏览器可执行文件路径":
            "path to Chrome or Edge if it is not found automatically",
    },
}


def detect_lang() -> str:
    name = (os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.getlocale()[0] or "").lower()
    if name.startswith("vi"):
        return "vi"
    return "zh" if name.startswith(("zh", "chinese")) else "en"


LANG = detect_lang()


def t(text: str, **values) -> str:
    return TEXT.get(LANG, {}).get(text, text).format(**values)


# ---------------------------------------------------------------- 输出
def say(msg=""):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:                     # 老 Windows 控制台
        print(msg.encode("utf-8", "replace").decode("utf-8", "replace"), flush=True)


def init_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")   # Python 3.7+
        except Exception:                          # noqa: BLE001
            pass


# ---------------------------------------------------------------- 极简 WebSocket
class WS:
    """只为 CDP 用的最小 WebSocket 客户端（RFC6455，文本帧）。"""

    def __init__(self, url: str, timeout: float = 15.0):
        assert url.startswith("ws://"), url
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        path = "/" + path
        host, _, port = hostport.partition(":")
        port = int(port or 80)

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\n"
               f"Host: {host}:{port}\r\n"
               "Upgrade: websocket\r\n"
               "Connection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket 握手被断开")
            buf += chunk
        status = buf.split(b"\r\n", 1)[0]
        if b" 101" not in status:
            raise ConnectionError(f"WebSocket 握手失败: {status!r}")
        self._id = 0

    # --- 发送 ---
    def _frame(self, opcode: int, payload: bytes):
        head = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(head) + masked)

    def send_text(self, text: str):
        self._frame(0x1, text.encode("utf-8"))

    # --- 接收 ---
    def _read(self, n: int) -> bytes:
        out = b""
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("连接已关闭")
            out += chunk
        return out

    def recv_text(self) -> str:
        while True:
            h = self._read(2)
            opcode = h[0] & 0x0F
            masked = h[1] & 0x80
            ln = h[1] & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            mk = self._read(4) if masked else None
            data = self._read(ln) if ln else b""
            if mk:
                data = bytes(b ^ mk[i % 4] for i, b in enumerate(data))
            if opcode == 0x1:
                return data.decode("utf-8", "replace")
            if opcode == 0x9:                       # ping -> pong
                self._frame(0xA, data)
            elif opcode == 0x8:
                raise ConnectionError("服务端关闭了连接")
            # 其它（pong / 二进制 / 分片）直接忽略

    def call(self, method: str, params: dict | None = None,
             timeout: float = 20.0) -> dict:
        self._id += 1
        mid = self._id
        self.send_text(json.dumps({"id": mid, "method": method,
                                   "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = json.loads(self.recv_text())
            except socket.timeout:
                continue
            except ConnectionError:
                raise
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(f"CDP {method} 超时")

    def close(self):
        try:
            self.sock.close()
        except Exception:                              # noqa: BLE001
            pass


# ---------------------------------------------------------------- 找浏览器
CHROME_EXES = ("chrome.exe", "msedge.exe", "brave.exe", "chromium.exe")


def _win_registry_paths() -> list[str]:
    """从注册表 App Paths 找浏览器。

    不能靠 %ProgramFiles% 环境变量 —— 它在某些 shell / 精简环境下并不存在
    （本机实测 ProgramFiles 和 PROGRAMFILES 都是 None）。
    """
    out: list[str] = []
    try:
        import winreg
    except ImportError:
        return out
    sub = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for exe in CHROME_EXES:
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(root, sub + "\\" + exe, 0,
                                        winreg.KEY_READ | view) as k:
                        val = winreg.QueryValueEx(k, "")[0]
                        if val:
                            out.append(os.path.expandvars(val))
                except OSError:
                    continue
    return out


def _win_common_paths() -> list[str]:
    roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
             os.environ.get("LOCALAPPDATA"), r"C:\Program Files",
             r"C:\Program Files (x86)"]
    rel = [
        r"Google\Chrome\Application\chrome.exe",
        r"Microsoft\Edge\Application\msedge.exe",
        r"BraveSoftware\Brave-Browser\Application\brave.exe",
    ]
    return [os.path.join(r, p) for r in roots if r for p in rel]


def find_chrome() -> str | None:
    if sys.platform == "win32":
        cands = _win_registry_paths() + _win_common_paths()
    elif sys.platform == "darwin":
        cands = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
    else:
        cands = ["google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "microsoft-edge", "brave-browser"]
    seen = set()
    for c in cands:
        if not c or c in seen:
            continue
        seen.add(c)
        if os.path.isfile(c):
            return c
        if not os.path.isabs(c):
            w = shutil.which(c)
            if w:
                return w
    return None


def wait_cdp(profile: str, proc: subprocess.Popen, port: int = 0, timeout: float = 30.0) -> str:
    """等 DevTools 端口起来，返回浏览器级 WebSocket 地址。

    没指定端口时由浏览器自己挑一个空闲的，并写进配置目录，多个窗口不会抢端口。
    """
    deadline = time.time() + timeout
    last: object = "timeout"
    while time.time() < deadline and proc.poll() is None:
        try:
            found = port
            if not found:
                with open(os.path.join(profile, "DevToolsActivePort"), encoding="ascii") as f:
                    found = int(f.readline())
            with urllib.request.urlopen(f"http://127.0.0.1:{found}/json/version", timeout=2) as r:
                return json.load(r)["webSocketDebuggerUrl"]
        except Exception as exc:                       # noqa: BLE001
            last = exc
            time.sleep(0.3)
    raise RuntimeError(f"exit code {proc.poll()}" if proc.poll() is not None else str(last))


# ---------------------------------------------------------------- 代理
# 卖家给的 host:port:user:pass，也可以带协议；与服务端 proxy.py 接受的写法一致。
_LISTED_PROXY = re.compile(r"(?:([a-z0-9]+)://)?(\[[^\]\s]+\]|[^\s:/@\[\]]+):(\d+)(?::([^\s:]+):(\S+))?", re.I)


def parse_proxy(raw: str) -> dict:
    """不写协议按 HTTP 处理；格式不对抛 ValueError（不带原文，避免打印密码）。"""
    listed = _LISTED_PROXY.fullmatch(raw)
    # 带协议时，结尾是 @host:port 才算标准链接；其余的 @ 属于密码
    if listed and not (listed[1] and re.search(r"@[^@]+:\d+/?$", raw)):
        scheme, host, port, username, password = listed.groups()
        host = host.strip("[]")
    else:
        url = urlsplit(raw if "://" in raw else "http://" + raw)
        scheme, host, port = url.scheme, url.hostname, url.port
        username, password = unquote(url.username or ""), unquote(url.password or "")
        if url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("proxy")
    scheme, port = (scheme or "http").lower(), int(port or 0)
    if scheme not in ("http", "socks5", "socks5h") or not host or not 1 <= port <= 65535:
        raise ValueError("proxy")
    username, password = username or "", password or ""
    (username + password).encode("latin-1")            # UnicodeEncodeError 也是 ValueError
    if scheme != "http" and max(len(username), len(password)) > 255:
        raise ValueError("proxy")
    return {"scheme": scheme, "host": host, "port": port, "username": username, "password": password}


def join_host(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def read_exact(sock: socket.socket, size: int) -> bytes:
    out = b""
    while len(out) < size:
        chunk = sock.recv(size - len(out))
        if not chunk:
            raise ConnectionError("connection closed")
        out += chunk
    return out


def proxy_connect(proxy: dict, host: str, port: int) -> socket.socket:
    """经上游代理连到 host:port，返回已打通的 socket；失败抛 OSError，绝不直连。"""
    user, password = proxy["username"].encode("latin-1"), proxy["password"].encode("latin-1")
    sock = socket.create_connection((proxy["host"], proxy["port"]), timeout=15)
    try:
        if proxy["scheme"] == "http":
            target = join_host(host, port)
            head = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
            if user or password:
                head += f"Proxy-Authorization: Basic {base64.b64encode(user + b':' + password).decode()}\r\n"
            sock.sendall((head + "\r\n").encode("ascii"))
            reply = b""
            while not reply.endswith(b"\r\n\r\n"):    # 逐字节读，不能吞掉隧道里的数据
                reply += read_exact(sock, 1)
                if len(reply) > 65536:
                    raise ConnectionError("bad reply")
            status = reply.split(None, 2)[1].decode("ascii", "replace")
            if not status.startswith("2"):
                raise ConnectionError(f"HTTP {status}")
            return sock
        method = 2 if user or password else 0
        sock.sendall(bytes((5, 1, method)))
        if read_exact(sock, 2) != bytes((5, method)):
            raise ConnectionError("SOCKS5 auth")
        if method:
            sock.sendall(bytes((1, len(user))) + user + bytes((len(password),)) + password)
            if read_exact(sock, 2)[1]:
                raise ConnectionError("SOCKS5 auth")
        try:
            ip = ipaddress.ip_address(host)
            address = bytes((1 if ip.version == 4 else 4,)) + ip.packed
        except ValueError:
            name = host.encode("idna")
            address = bytes((3, len(name))) + name
        sock.sendall(b"\x05\x01\x00" + address + struct.pack(">H", port))
        _, code, _, kind = read_exact(sock, 4)
        if code:
            raise ConnectionError(f"SOCKS5 {code}")
        read_exact(sock, {1: 4, 4: 16}.get(kind) or read_exact(sock, 1)[0])
        read_exact(sock, 2)
        return sock
    except Exception as exc:
        sock.close()
        if isinstance(exc, OSError):
            raise
        raise ConnectionError(type(exc).__name__) from None


def pipe(source: socket.socket, target: socket.socket):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    for sock in (source, target):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class RelayHandler(socketserver.BaseRequestHandler):
    def handle(self):
        client, upstream = self.request, None
        try:
            client.settimeout(15)
            read_exact(client, read_exact(client, 2)[1])
            client.sendall(b"\x05\x00")
            _, command, _, kind = read_exact(client, 4)
            if kind == 3:
                host = read_exact(client, read_exact(client, 1)[0]).decode("ascii")
            else:
                host = str(ipaddress.ip_address(read_exact(client, 4 if kind == 1 else 16)))
            port = struct.unpack(">H", read_exact(client, 2))[0]
            try:
                if command != 1:
                    raise ConnectionError("only CONNECT")
                upstream = proxy_connect(self.server.proxy, host, port)
            except OSError:
                client.sendall(b"\x05\x01\x00\x01" + bytes(6))
                return
            client.sendall(b"\x05\x00\x00\x01" + bytes(6))
            client.settimeout(None)
            upstream.settimeout(None)
            threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()
            pipe(client, upstream)
        except (OSError, ValueError):
            pass
        finally:
            if upstream:
                upstream.close()


class Relay(socketserver.ThreadingTCPServer):
    """本机免密 SOCKS5 入口 → 带密码的上游代理。Chrome 的 --proxy-server 不能填账号密码。"""
    daemon_threads = True
    block_on_close = False

    def __init__(self, proxy: dict):
        self.proxy = proxy
        super().__init__(("127.0.0.1", 0), RelayHandler)
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def handle_error(self, request, client_address):
        pass

    def stop(self):
        self.shutdown()
        self.server_close()


# ---------------------------------------------------------------- 读 cookie
def read_cookies(ws: WS) -> dict[str, dict]:
    """用浏览器级 Storage.getCookies 拿全部 cookie，再筛 muse.ai。

    这是关键：CDP 能读到 httpOnly 的 cookie，网页 JS 读不到。
    """
    res = ws.call("Storage.getCookies", {}, timeout=20)
    out: dict[str, dict] = {}
    for c in res.get("cookies", []):
        domain = (c.get("domain") or "").lstrip(".")
        if DOMAIN_HINT not in domain:
            continue
        name = c.get("name")
        if not name:
            continue
        try:
            exp = int(float(c.get("expires", -1)))
        except (TypeError, ValueError):
            exp = -1
        out[name] = {"value": c.get("value", ""), "expires": exp,
                     "httpOnly": bool(c.get("httpOnly"))}
    return out


# ---------------------------------------------------------------- 登录窗口
def remove_profile(path: str):
    """删掉含登录态的临时目录。浏览器退出后子进程还可能补写文件，所以隔一会儿确认没有再出现。"""
    for _ in range(20):
        shutil.rmtree(path, ignore_errors=True)
        time.sleep(0.3)
        if not os.path.exists(path):
            return


class LoginWindow:
    """一个账号：独立配置目录的浏览器窗口，外加它自己的代理。"""

    def __init__(self, chrome: str, label: str, proxy: dict | None, port: int = 0, slot: int | None = None):
        self.label, self.proxy = label, proxy
        self.relay = self.proc = self.ws = None
        self.names: set[str] = set()
        self.since = self.signed_in = self.asked = self.usable = 0.0
        self.profile = tempfile.mkdtemp(prefix="muse2api-cookie-")
        try:
            args = [
                chrome,
                f"--remote-debugging-port={port}",
                f"--user-data-dir={self.profile}",
                "--no-first-run", "--no-default-browser-check",
                # 受限环境（容器 / 沙箱 / CI）里 Chrome 自带的沙箱会初始化失败：
                #   "sandbox initialization failed: Operation not permitted"
                # → GPU/网络子进程崩掉 → Chrome 直接退出，调试端口从未监听起来，
                #   表现是 WebSocket 一握手就 "连接已关闭 / Broken pipe"。
                # 加下面两个开关可绕过。日常桌面环境无副作用（只是不启用 Chrome 自带沙箱）。
                "--no-sandbox", "--disable-gpu",
            ]
            if proxy:
                self.relay = Relay(proxy)
                args += [f"--proxy-server=socks5://127.0.0.1:{self.relay.server_address[1]}",
                         # 不让浏览器自己的组件更新占用代理流量
                         "--disable-component-update", "--disable-background-networking"]
            if slot is not None:                       # 多个窗口错开，标题栏都看得见
                args += ["--window-size=1100,820", f"--window-position={40 + 60 * slot},{40 + 45 * slot}"]
            self.proc = subprocess.Popen(args + ["--new-window", SITE],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.url = wait_cdp(self.profile, self.proc, port)
            self.ws = WS(self.url)
            if slot is not None:                       # 旁边放一个写着账号名的标签页，方便对号入座
                name = html.escape(label + (f" · {proxy['host']}" if proxy else ""))
                page = f"<title>{name}</title><body style='font:600 40px system-ui;padding:48px'>{name}"
                self.ws.call("Target.createTarget", {
                    "url": "data:text/html;charset=utf-8," + quote(page), "background": True})
        except BaseException:
            self.close()
            raise

    def cookies(self) -> dict[str, dict] | None:
        """账号能用了返回 cookie；还没登录或还差步骤返回 {}；窗口被关掉返回 None。"""
        try:
            # macOS 上关掉窗口后浏览器进程还在，所以看有没有页面
            pages = [x for x in self.ws.call("Target.getTargets")["targetInfos"] if x["type"] == "page"]
            if not pages:
                return None
            got = read_cookies(self.ws)
        except (OSError, ValueError):
            return None if self.proc.poll() is not None else {}
        except (RuntimeError, KeyError):
            return {}
        if not all(got.get(name, {}).get("value") for name in ESSENTIAL):
            return {}
        self.signed_in = self.signed_in or time.time()
        if not self.usable:
            if time.time() - self.asked < 3:
                return {}
            self.asked = time.time()
            if not any(self._has_workspace(x) for x in pages):
                return {}
            self.usable = time.time()
        now = time.time()
        if set(got) != self.names:
            self.names, self.since = set(got), now
        return got if now - self.since >= SETTLE or now - self.usable >= SETTLE_MAX else {}

    def _has_workspace(self, page: dict) -> bool:
        """有登录 cookie 不代表能用：Meta 可能还要求安全验证，那时 Muse 不会分配工作区。"""
        if not page["url"].startswith(SITE):
            return False
        try:
            ws = WS(self.url.rpartition("/devtools/")[0] + "/devtools/page/" + page["targetId"], timeout=5)
        except (OSError, ValueError):
            return False
        try:
            return ws.call("Runtime.evaluate", {
                "expression": "fetch('/api/session').then(r => r.json()).then(s => s.status)",
                "awaitPromise": True, "returnByValue": True}, timeout=5)["result"].get("value") == "assigned"
        except (OSError, RuntimeError, ValueError, KeyError):
            return False
        finally:
            ws.close()

    def stuck(self) -> bool:
        """登录了一会儿还不能用。"""
        return bool(self.signed_in) and not self.usable and time.time() - self.signed_in >= STUCK

    def close(self):
        if self.ws:
            try:
                self.ws.call("Browser.close", timeout=5)
            except (OSError, RuntimeError, ValueError):
                pass
            self.ws.close()
        if self.proc:
            for stop in (lambda: None, self.proc.terminate, self.proc.kill):
                stop()
                try:
                    self.proc.wait(5)
                    break
                except subprocess.TimeoutExpired:
                    pass
        if self.relay:
            self.relay.stop()
        remove_profile(self.profile)


# ---------------------------------------------------------------- 服务端接口
class ApiError(RuntimeError):
    def __init__(self, reason: str, status: int = 0):
        super().__init__(reason)
        self.status = status


def api(base: str, key: str, payload: dict | None = None) -> dict:
    """GET 账号列表；带 payload 就是 POST 导入。"""
    req = urllib.request.Request(
        base.rstrip("/") + "/admin/accounts",
        data=json.dumps(payload).encode("utf-8") if payload else None,
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise ApiError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}", e.code) from None
    except (OSError, ValueError) as e:
        raise ApiError(str(getattr(e, "reason", e))) from None


def account_payload(label: str, cookies: dict[str, dict], proxy: dict | None = None) -> dict:
    """POST /admin/accounts 的内容。"""
    payload = {
        "label": label,
        "cookies": {k: v["value"] for k, v in cookies.items()},
        "expires": {k: v["expires"] for k, v in cookies.items() if v["expires"] > 0},
    }
    if proxy:
        payload["proxy"] = {"server": f"{proxy['scheme']}://{join_host(proxy['host'], proxy['port'])}",
                            "username": proxy["username"], "password": proxy["password"]}
    return payload


# ---------------------------------------------------------------- 账号清单
def read_jobs(stream, prefix: str, used: set[str]) -> list[tuple[str, dict | None]]:
    """读到空行为止：每行「代理」或「名称 | 代理」；只有一个数字就是不带代理的账号数量。
    内容不对时抛 ValueError，文字可以直接给用户看。"""
    lines: list[str] = []
    for line in stream:
        line = line.strip()
        if line:
            lines.append(line)
        elif lines:
            break
    if len(lines) == 1 and re.fullmatch(r"\d{1,6}", lines[0]):
        lines = ["|"] * min(int(lines[0]), MAX_ACCOUNTS + 1)
    if not lines:
        raise ValueError(t("没有输入任何账号。"))
    if len(lines) > MAX_ACCOUNTS:
        raise ValueError(t("一次最多 {max} 个账号。", max=MAX_ACCOUNTS))
    jobs, number = [], 0
    for n, line in enumerate(lines, 1):
        name, sep, raw = line.partition("|")
        name, raw = (name.strip(), raw.strip()) if sep else ("", line)
        try:
            proxy = parse_proxy(raw) if raw else None
        except ValueError:
            raise ValueError(t("第 {n} 行的代理格式不对，请用 host:port:user:pass 或 socks5://host:port:user:pass。",
                               n=n)) from None
        while not name:                                # 接着已有的编号往下排
            number += 1
            candidate = f"{prefix}-{number:02d}"
            name = "" if candidate in used else candidate
        used.add(name)
        jobs.append((name, proxy))
    return jobs


def fmt_ts(ts: int) -> str:
    return time.strftime("%d/%m/%Y %H:%M" if LANG == "vi" else "%Y-%m-%d %H:%M", time.localtime(ts)) if ts > 0 else "?"


def raise_file_limit():
    """macOS 默认每个进程只能打开 256 个文件，几个窗口的代理连接就会用完。"""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = 4096 if hard == resource.RLIM_INFINITY else min(4096, hard)
        if soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (ImportError, OSError, ValueError):
        pass


# ---------------------------------------------------------------- 主流程
def open_window(chrome: str, label: str, proxy: dict | None, port: int, slot: int | None) -> LoginWindow:
    if proxy:
        try:
            proxy_connect(proxy, urlsplit(SITE).hostname, 443).close()
        except OSError as exc:
            raise RuntimeError(t("代理连不上（{reason}）。如果是 SOCKS5 代理，请在前面加 socks5://", reason=exc)
                               if proxy["scheme"] == "http" else t("代理连不上（{reason}）", reason=exc)) from None
    try:
        return LoginWindow(chrome, label, proxy, port, slot)
    except (OSError, RuntimeError, TimeoutError) as exc:
        raise RuntimeError(t("浏览器没能启动（{reason}）", reason=exc)) from None


def run(jobs: list[tuple[str, dict | None]], chrome: str, save, tell, stop: threading.Event, *,
        at_once: int = 5, timeout: int = 600, port: int = 0, keep_open: bool = False, many: bool = True) -> int:
    """最多同时开 at_once 个窗口，登录好一个就导入、关闭并补上下一个。返回未成功的数量。

    save(label, cookies, proxy) 保存账号，返回提醒文字；失败抛 RuntimeError。
    tell(label, state, text) 报告进展：state 是 open / todo（登录了但还差步骤）/ done / warn / failed，
    等待提示是 waiting（label 为空）。
    """
    pending = list(jobs)
    slots: dict[int, LoginWindow] = {}
    reminded: set[LoginWindow] = set()
    closed: list[str] = []
    done = 0
    deadline = time.time() + timeout                   # 每有一点进展就重新计时
    last_note = time.time()
    try:
        while (pending or slots) and not stop.is_set():
            for slot in range(at_once if many else 1):
                while pending and slot not in slots and not stop.is_set():
                    label, proxy = pending.pop(0)
                    try:
                        slots[slot] = open_window(chrome, label, proxy, port, slot if many else None)
                        tell(label, "open", t("窗口已打开{via}", via=t("，代理 {proxy}", proxy=join_host(
                            proxy["host"], proxy["port"])) if proxy else ""))
                    except RuntimeError as exc:
                        tell(label, "failed", str(exc))
                    deadline = time.time() + timeout
            for slot, window in list(slots.items()):
                got = window.cookies()
                if got == {}:
                    if window not in reminded and window.stuck():
                        reminded.add(window)
                        tell(window.label, "todo", t("已登录，但还不能用。请按窗口里的提示做完剩下的步骤（例如安全验证），之后会自动导入。"))
                        deadline = time.time() + timeout
                    continue
                if got is None:
                    tell(window.label, "failed", t("窗口被关掉了"))
                else:
                    try:
                        warning = save(window.label, got, window.proxy)
                        done += 1
                        tell(window.label, "done", t("已导入，登录有效期到 {until}",
                                                     until=fmt_ts(got[ESSENTIAL[0]]["expires"])))
                        if warning:
                            tell(window.label, "warn", t("注意：{warning}", warning=warning))
                    except RuntimeError as exc:
                        tell(window.label, "failed", t("上传失败（{reason}）", reason=exc))
                del slots[slot]
                if not (keep_open and got):
                    window.close()
                    closed.append(window.profile)
                deadline = time.time() + timeout
            if not slots:
                continue
            now = time.time()
            if now >= deadline:
                for label in [w.label for w in slots.values()] + [label for label, _ in pending]:
                    tell(label, "failed", t("等待超时，还没登录"))
                break
            if now - last_note >= 15:
                last_note = now
                tell("", "waiting", t("等待登录：{labels}（剩余 {left} 秒）",
                                      labels=", ".join(w.label for w in slots.values()), left=int(deadline - now)))
            stop.wait(1)
    finally:
        for window in slots.values():
            window.close()
            closed.append(window.profile)
        for path in closed:                            # 收尾再查一遍
            if os.path.exists(path):
                remove_profile(path)
    return len(jobs) - done


def main() -> int:
    global LANG
    init_console()
    languages = {"choices": ("zh", "vi", "en"), "default": LANG}
    first = argparse.ArgumentParser(add_help=False)    # 先确定语言，--help 才能用对语言
    first.add_argument("--lang", **languages)
    LANG = first.parse_known_args()[0].lang
    ap = argparse.ArgumentParser(
        description=t("把 muse.ai 的登录 cookie 一键导入 muse2api 账号池"))
    ap.add_argument("--base", default=os.environ.get("MUSE2API_BASE", ""),
                    help=t("muse2api 地址，如 http://your-server-ip:18610"))
    ap.add_argument("--key", default=os.environ.get("MUSE2API_KEY", ""),
                    help=t("API Key（m2a_ 开头）"))
    ap.add_argument("--label", default="", help=t("账号标签，如 acc-01；配合 --many 时是编号前缀"))
    ap.add_argument("--many", action="store_true",
                    help=t("一次导入多个账号：启动后粘贴代理列表，或输入账号数量"))
    ap.add_argument("--at-once", type=int, default=5, choices=range(1, 11), metavar="1-10",
                    help=t("配合 --many：同时打开的窗口数，默认 5"))
    ap.add_argument("--lang", **languages, help=t("输出语言，默认跟随系统"))
    ap.add_argument("--timeout", type=int, default=600,
                    help=t("多少秒没有账号登录成功就放弃，默认 600"))
    ap.add_argument("--keep-open", action="store_true",
                    help=t("上传成功后不关闭浏览器窗口"))
    ap.add_argument("--port", type=int, default=0,
                    help=t("调试端口，默认自动选择；不能和 --many 一起用"))
    ap.add_argument("--chrome", default="", help=t("手动指定浏览器可执行文件路径"))
    args = ap.parse_args()
    if args.many and args.port:
        ap.error("--port / --many")

    say(t("muse2api Cookie 助手"))
    say()
    if not args.base or not args.key:
        say(t("✗ 缺少参数，需要 --base 和 --key。完整命令可以在管理页「添加账号 → 本机脚本」里复制。"))
        return 2
    chrome = args.chrome or find_chrome()
    if not chrome:
        say(t("✗ 没找到 Chrome / Edge 浏览器。请先安装 Chrome，或用 --chrome \"完整路径\" 手动指定。"))
        return 3
    try:                                               # 先确认地址和密钥，别等登录完才发现填错
        used = {a.get("label") or "" for a in api(args.base, args.key)["accounts"]}
    except ApiError as exc:
        say(t("✗ API Key 不对，请在管理页重新复制命令。") if exc.status == 401
            else t("✗ 连不上 {base}：{reason}", base=args.base, reason=exc))
        return 4

    if args.many:
        raise_file_limit()
        say(t("每行粘贴一个代理，一行就是一个账号，例如："))
        say("    198.51.100.10:8080:user:password")
        say("    acc-02 | socks5://198.51.100.11:1080:user:password")
        say(t("想自己起名就写成：名称 | 代理。不用代理就直接输入账号数量，例如 5。"))
        say(t("粘贴完按一次空回车开始："))
        try:
            jobs = read_jobs(sys.stdin, args.label or "muse", used)
        except ValueError as exc:
            say(f"✗ {exc}")
            return 1
        say()
        say(t("共 {n} 个账号，同时打开最多 {m} 个窗口。登录好一个，窗口会自动关闭并打开下一个。",
              n=len(jobs), m=min(args.at_once, len(jobs))))
    else:
        jobs = [(args.label or "muse-" + time.strftime("%m%d-%H%M"), None)]
    say(t("请在弹出的窗口里登录 muse.ai，看到聊天界面后等几秒，脚本会自动导入。"))
    say(t("不要点退出登录，也不要自己关窗口。"))
    say()

    def save(label, cookies, proxy):
        try:
            return api(args.base, args.key, account_payload(label, cookies, proxy)).get("warning")
        except ApiError:
            say(t("Cookie 已经拿到，可以把下面这行粘贴到管理页「添加账号 → 粘贴 Cookie」："))
            say("; ".join(f"{k}={v['value']}" for k, v in cookies.items()))
            raise

    def tell(label, state, text):
        say((f"[{label}] " if label else "") + {"done": "✓ ", "failed": "✗ ", "todo": "! "}.get(state, "") + text)

    bad = run(jobs, chrome, save, tell, threading.Event(), at_once=args.at_once, timeout=args.timeout,
              port=args.port, keep_open=args.keep_open, many=args.many)
    say()
    say(t("完成：成功 {ok}，未成功 {bad}。", ok=len(jobs) - bad, bad=bad))
    if bad < len(jobs):
        say(t("打开 {url} 查看账号。", url=args.base.rstrip("/") + "/admin"))
    return 5 if bad else 0


if __name__ == "__main__":
    for name in ("SIGTERM", "SIGHUP"):                 # 关掉终端时也像 Ctrl+C 一样先关窗口、清理
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.default_int_handler)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say()
        say(t("已取消。"))
        sys.exit(130)
