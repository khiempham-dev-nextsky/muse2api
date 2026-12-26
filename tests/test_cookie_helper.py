"""tools/get_muse_cookie.py --many: one window and one proxy per account, imported into a real app.

Local fixtures only: a temporary app, headless Chromium and fake HTTP/SOCKS5 proxies; no real login.
"""
import ast, base64, http.server, io, json, os, re, signal, socket, socketserver, ssl, stat, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
sys.dont_write_bytecode = True
import get_muse_cookie as helper

SCRIPT = ROOT / "tools/get_muse_cookie.py"
SECRET = "fix:ture@pw%40"


class Proxy(socketserver.BaseRequestHandler):
    """Fake authenticated proxy; tunnels to `server.echo` and records who asked for what."""
    def handle(self):
        s, srv = self.request, self.server
        try:
            if srv.kind == "http":
                head = b""
                while not head.endswith(b"\r\n\r\n"):
                    head += helper.read_exact(s, 1)
                auth = re.search(rb"Proxy-Authorization: Basic (\S+)", head)
                user = base64.b64decode(auth[1]).decode() if auth else ""
                srv.seen.append((head.split()[1].decode(), user))
                if user != f"user:{SECRET}":
                    return s.sendall(b"HTTP/1.1 407 No\r\nContent-Length: 0\r\n\r\n")
                s.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            else:
                assert helper.read_exact(s, 3) == b"\x05\x01\x02"
                s.sendall(b"\x05\x02")
                assert helper.read_exact(s, 1) == b"\x01"
                user, password = [helper.read_exact(s, helper.read_exact(s, 1)[0]).decode() for _ in range(2)]
                if password != SECRET:
                    return s.sendall(b"\x01\x01")
                s.sendall(b"\x01\x00")
                kind = helper.read_exact(s, 4)[3]
                host = helper.read_exact(s, helper.read_exact(s, 1)[0] if kind == 3 else 4)
                port = int.from_bytes(helper.read_exact(s, 2), "big")
                srv.seen.append((f"{host.decode() if kind == 3 else host}:{port}", f"{user}:{password}"))
                s.sendall(b"\x05\x00\x00\x03\x04host\x00\x50")
            if srv.target:
                upstream = socket.create_connection(("127.0.0.1", srv.target))
                threading.Thread(target=helper.pipe, args=(upstream, s), daemon=True).start()
                helper.pipe(s, upstream)
            if srv.echo:
                while (data := s.recv(65536)):
                    s.sendall(data[::-1])
        except (OSError, AssertionError):
            pass


class ProxyServer(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, kind, echo=False, target=0):
        self.kind, self.echo, self.target, self.seen = kind, echo, target, []
        super().__init__(("127.0.0.1", 0), Proxy)
        self.port = self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()


class FakeMuse(http.server.ThreadingHTTPServer):
    """https://muse.ai for the windows: a signed-in account gets a workspace unless it is in `blocked`."""
    daemon_threads = True

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            account = re.search(r"hatch_sess=([^;]+)", self.headers.get("Cookie", ""))
            body, kind = b"<title>Muse</title>", "text/html"
            if self.path == "/api/session":
                ready = account and account[1] not in self.server.blocked
                body, kind = json.dumps({"status": "assigned" if ready else "unavailable"}).encode(), "application/json"
            self.send_response(200)
            self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)

        def log_message(self, *_): pass

    def __init__(self, home):
        self.blocked = set()
        super().__init__(("127.0.0.1", 0), self.Page)
        self.port = self.server_address[1]
        cert, key = os.path.join(home, "muse.pem"), os.path.join(home, "muse.key")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=muse.ai",
                        "-keyout", key, "-out", cert], check=True, capture_output=True)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(cert, key)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def get_request(self):
        sock, address = super().get_request()
        return self.tls.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address

    def handle_error(self, *_): pass                    # the proxy check connects without speaking TLS


def check_texts():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    used = {node.args[0].value for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t"}
    marks = lambda text: sorted(re.findall(r"\{\w+\}", text))
    for lang, table in helper.TEXT.items():
        assert set(table) == used, (lang, set(table) ^ used)
        assert all(marks(k) == marks(v) for k, v in table.items()), lang
        assert not [v for v in table.values() if re.search(r"[\u4e00-\u9fff]", v)], lang
    print(f"PASS: {len(used)} messages have Vietnamese and English versions")


def check_lists():
    p = helper.parse_proxy
    full = {"host": "198.51.100.10", "port": 6242, "username": "user", "password": "p@ss:w%40rd/#1"}
    assert p("198.51.100.10:6242:user:p@ss:w%40rd/#1") == {"scheme": "http", **full}
    assert p("socks5://198.51.100.10:1080:user:pass")["scheme"] == "socks5"
    assert p("http://us%65r:p%40ss@[::1]:8080") == {"scheme": "http", "host": "::1", "port": 8080, "username": "user", "password": "p@ss"}
    assert p("user:123456@proxy.example:8080")["password"] == "123456"
    assert p("proxy.example:8080") == {"scheme": "http", "host": "proxy.example", "port": 8080, "username": "", "password": ""}
    import app                                          # the app must read every list entry the same way
    for raw in ("198.51.100.10:6242:user:p@ss:w%40rd/#1", "socks5://h.example:1080:u:p@ss", "http://u:12:x@h.example:80", "[::1]:80:u:p", "u:1@h.example:80", "h.example:80"):
        mine = p(raw)
        server = f"{mine['scheme']}://{helper.join_host(mine['host'], mine['port'])}"
        assert app.AccountProxy(server=raw).configuration() == {"server": server, "username": mine["username"], "password": mine["password"]}, raw
    for bad in ("proxy.example", "h:80:user", "h:99999:u:p", "https://h:443:u:p", "vless://x@h:1", "h:80:u:pa ss", "h:80:u:mật"):
        try: p(bad)
        except ValueError as exc: assert bad not in str(exc) or len(bad) < 3
        else: raise AssertionError("accepted " + bad)
    jobs = helper.read_jobs(io.StringIO("\nh:80:u:p\nshop | h:81\nsolo |\nh:82\n\nignored:1\n"), "muse", {"muse-01"})
    assert [(n, x and x["port"]) for n, x in jobs] == [("muse-02", 80), ("shop", 81), ("solo", None), ("muse-03", 82)]
    assert [n for n, _ in helper.read_jobs(io.StringIO("3"), "acc", set())] == ["acc-01", "acc-02", "acc-03"]
    for bad in ("", "0", "51", "99999", "h:80:u:p\nh:80:user:"):
        try: helper.read_jobs(io.StringIO(bad), "muse", set())
        except ValueError as exc: assert "user:\n" not in str(exc)
        else: raise AssertionError("accepted list " + repr(bad))
    print("PASS: proxy lists, own names, plain numbers and numbering after existing accounts")


def check_relay():
    for kind in ("http", "socks5"):
        upstream = ProxyServer(kind, echo=True)
        relay = helper.Relay({"scheme": kind, "host": "127.0.0.1", "port": upstream.port, "username": "user", "password": SECRET})
        plain = {"scheme": "socks5", "host": "127.0.0.1", "port": relay.server_address[1], "username": "", "password": ""}
        s = helper.proxy_connect(plain, "remote.invalid", 443)
        blob = os.urandom(200_000)
        threading.Thread(target=s.sendall, args=(blob,), daemon=True).start()
        assert sorted(helper.read_exact(s, len(blob))) == sorted(blob)
        s.close()
        assert upstream.seen == [("remote.invalid:443", f"user:{SECRET}")]
        relay.proxy = {**relay.proxy, "password": "wrong"}
        try: helper.proxy_connect(plain, "remote.invalid", 443)
        except OSError: pass
        else: raise AssertionError("a rejected proxy must not connect")
        relay.stop(); upstream.shutdown(); upstream.server_close()
    print("PASS: password relay for HTTP and SOCKS5, names resolved by the proxy, never direct")


def hidden_browser(home, chromium, muse):
    """A browser the script can start without showing windows; its command lines go to windows.log."""
    log, wrapper = Path(home, "windows.log"), Path(home, "chromium")
    log.touch()
    # No window may reach the real site: proxies tunnel to the fake one, the others resolve to it.
    wrapper.write_text(f"""#!/bin/bash
printf "%s\\n" "$*" >> "{log}"
[[ "$*" == *--proxy-server=* ]] || set -- --host-resolver-rules="MAP muse.ai 127.0.0.1:{muse.port}, MAP * 127.0.0.1:1" "$@"
exec "{chromium}" --headless=new --ignore-certificate-errors "$@"
""")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    return log, wrapper


def window(log, number):
    """The nth window that was opened: (profile folder, CDP connection)."""
    for _ in range(200):
        opened = re.findall(r"--user-data-dir=(\S+)", log.read_text())
        if len(opened) >= number:
            try:
                port_file = Path(opened[number - 1], "DevToolsActivePort").read_text().split()
                return opened[number - 1], helper.WS(f"ws://127.0.0.1:{port_file[0]}{port_file[1]}")
            except (OSError, IndexError): pass
        time.sleep(.1)
    raise AssertionError(f"window {number} never opened")


def sign_in(ws, value):
    later = time.time() + 86400 * 30
    ws.call("Storage.setCookies", {"cookies": [
        {"name": n, "value": value, "domain": "muse.ai", "path": "/", "secure": True, "httpOnly": True, "expires": later}
        for n in ("hatch_sess", "hatch_vml")]})


def assert_cleaned(profiles):
    assert not [d for d in profiles if os.path.exists(d)], "profiles must be removed"
    left = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout
    assert not [d for d in profiles if d in left], "browsers must be closed"


def check_windows(home):
    import uvicorn
    import app
    async def quiet(): return None
    app._keepalive_loop = quiet
    app.store.add_account({"hatch_sess": "existing"}, "muse-01")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    muse = FakeMuse(home)
    log, wrapper = hidden_browser(home, app.CFG.chromium, muse)
    base = [sys.executable, "-u", str(SCRIPT), "--base", f"http://127.0.0.1:{port}/", "--lang", "vi", "--chrome", str(wrapper)]
    run = lambda *a, text="": subprocess.run([*base, *a], input=text, capture_output=True, text=True, timeout=60)
    for _ in range(100):
        if server.started: break
        time.sleep(.1)
    wrong = run("--key", "wrong", "--many", text="2\n\n")
    assert wrong.returncode == 4 and "Sai API Key" in wrong.stdout and not log.read_text(), wrong

    http, socks = ProxyServer("http", target=muse.port), ProxyServer("socks5", target=muse.port)
    lines = [f"127.0.0.1:{http.port}:user:{SECRET}", f"127.0.0.1:{http.port}:user:wrong-{SECRET}",
             f"shop | socks5://127.0.0.1:{socks.port}:user:{SECRET}", "closed |", "solo |"]
    proc = subprocess.Popen([*base, "--key", "fixture-only", "--many", "--at-once", "2"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    out = []
    threading.Thread(target=lambda: out.extend(iter(proc.stdout.readline, "")), daemon=True).start()
    proc.stdin.write("\n".join(lines) + "\n\n"); proc.stdin.flush()

    def wait(text):
        for _ in range(300):
            if text in "".join(out): return
            time.sleep(.1)
        raise AssertionError("missing %r in:\n%s" % (text, "".join(out)))
    try:
        first, ws1 = window(log, 1); second, ws2 = window(log, 2)
        wait("[shop] Đã mở cửa sổ"); time.sleep(1.5)
        assert len(log.read_text().splitlines()) == 2, "no more than --at-once windows"
        for _ in range(100):                            # the label tab may still be loading
            titles = [x["title"] for x in ws2.call("Target.getTargets")["targetInfos"] if x["url"].startswith("data:")]
            if titles == ["shop · 127.0.0.1"]: break
            time.sleep(.1)
        assert titles == ["shop · 127.0.0.1"], titles
        assert not app.store.get_account("x") and len(app.store.accounts) == 1
        sign_in(ws2, "cookie-shop"); wait("[shop] ✓")
        third, ws3 = window(log, 3); wait("[closed] Đã mở cửa sổ")
        for x in ws3.call("Target.getTargets")["targetInfos"]:
            if x["type"] == "page": ws3.call("Target.closeTarget", {"targetId": x["targetId"]})
        wait("[closed] ✗ cửa sổ đã bị đóng")
        fourth, ws4 = window(log, 4); wait("[solo] Đã mở cửa sổ")
        sign_in(ws1, "cookie-1"); sign_in(ws4, "cookie-solo")
        assert proc.wait(60) == 5
    finally:
        if proc.poll() is None:
            proc.terminate()                            # the script closes its own windows
            proc.wait(30)
    time.sleep(.3)
    text = "".join(out)
    assert "Có 5 tài khoản, mở tối đa 2 cửa sổ" in text and "Xong: 3 tài khoản đã nhập, 2 chưa được." in text, text
    assert "[muse-03] ✗ proxy không kết nối được (HTTP 407)" in text and "socks5:// ở đầu" in text, text
    assert SECRET not in text and "cookie-1" not in text and not re.search(r"[\u4e00-\u9fff]", text), text
    saved = {a["label"]: (a["cookies"]["hatch_sess"], a.get("proxy")) for a in app.store.accounts}
    assert saved == {"muse-01": ("existing", None),
        "muse-02": ("cookie-1", {"server": f"http://127.0.0.1:{http.port}", "username": "user", "password": SECRET}),
        "shop": ("cookie-shop", {"server": f"socks5://127.0.0.1:{socks.port}", "username": "user", "password": SECRET}),
        "solo": ("cookie-solo", None)}, saved
    assert all(a["cookies_exp"].get("hatch_sess") for a in app.store.accounts if a["label"] != "muse-01")
    assert len([x for x in http.seen if x[0] == "muse.ai:443" and x[1] == f"user:{SECRET}"]) >= 2, http.seen
    assert len([x for x in socks.seen if x[0] == "muse.ai:443"]) >= 2, socks.seen
    assert_cleaned((first, second, third, fourth))
    print("PASS: windows with their own proxy, queue, closed window, bad proxy, saved accounts and clean-up")

    late = run("--key", "fixture-only", "--timeout", "3", "--label", "late")
    assert late.returncode == 5 and "[late] ✗ hết thời gian chờ" in late.stdout, late
    print("PASS: single account times out and reports it")

    before = len(re.findall("--user-data-dir=", log.read_text()))
    proc = subprocess.Popen([*base, "--key", "fixture-only", "--many"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    proc.stdin.write("2\n\n"); proc.stdin.flush()
    profiles = [window(log, before + n)[0] for n in (1, 2)]
    proc.send_signal(signal.SIGHUP)                     # what closing the terminal sends
    assert proc.wait(30) == 130
    assert_cleaned(profiles)
    print("PASS: closing the terminal closes the sign-in windows")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(MUSE2API_HOME=home, MUSE2API_PROFILE_ROOT=home, MUSE2API_KEY="fixture-only")
        check_texts()
        check_lists()
        check_relay()
        check_windows(home)
    sys.stdout.flush()
    os._exit(0)
