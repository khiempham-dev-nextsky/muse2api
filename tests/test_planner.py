"""Canvas planning: settings, calls to OpenAI-style and Claude-style services, and checks on plans.

Run: python3 tests/test_planner.py
"""
import base64
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="muse-planner-")
HOME, KEY, SECRET = TEMP.name, "m2a_planner_fixture", "sk-fixture-secret"
os.environ.update(MUSE2API_HOME=HOME, MUSE2API_KEY=KEY, MUSE2API_MANAGED_DEPLOYMENT="1",
                  MUSE2API_PROFILE_ROOT=os.path.join(HOME, "profiles"))

import requests  # noqa: E402
import uvicorn  # noqa: E402

import app as m  # noqa: E402
import planner as p  # noqa: E402

PNG = "data:image/png;base64," + base64.b64encode(base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")).decode()
PLAN = {"name": "Shoes", "nodes": [
    {"id": "clip", "type": "video", "label": "Clip", "from": ["main", "notes"], "ratio": "9:16", "duration": 8, "prompt": "Walk with @Image1"},
    {"id": "shoe", "type": "asset", "label": "Shoe", "photo": 1},
    {"id": "notes", "type": "text", "label": "Notes", "from": ["shoe"], "text": "White leather"},
    {"id": "main", "type": "image", "label": "Main", "from": ["shoe", "notes"], "ratio": "3:4", "prompt": "Photo of @Image1"}]}


def answer(kind, text, stop=None):
    if kind == "claude":
        return {"type": "message", "stop_reason": stop or "end_turn",
                "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]}
    return {"choices": [{"finish_reason": stop or "stop", "message": {"role": "assistant", "content": text}}]}


class Service(BaseHTTPRequestHandler):
    """Stands in for both kinds of model service; replies are queued by each test."""
    seen, replies = [], []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Service.seen.append((self.path, dict(self.headers), body))
        status, data, extra = Service.replies.pop(0)
        payload = data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self.send_response(status)
        for name, value in extra.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


def changed(**changes):
    """PLAN with fields of the main image replaced."""
    return json.dumps({**PLAN, "nodes": [{**n, **changes} if n["id"] == "main" else n for n in PLAN["nodes"]]})


class Plans(unittest.TestCase):
    def test_nodes_are_ordered_placed_and_linked_by_position(self):
        plan = p.read_plan("Here it is:\n```json\n" + json.dumps(PLAN) + "\n```", 1)
        self.assertEqual([n["type"] for n in plan["nodes"]], ["asset", "text", "image", "video"])
        self.assertEqual([n["from"] for n in plan["nodes"]], [[], [0], [0, 1], [2, 1]])
        self.assertEqual([(n["col"], n["row"]) for n in plan["nodes"]], [(0, 0), (1, 0), (2, 0), (3, 0)])
        self.assertEqual(plan["nodes"][0], {"type": "asset", "label": "Shoe", "photo": 1, "want": "image", "from": [], "col": 0, "row": 0})
        self.assertEqual(plan["nodes"][3]["duration"], 8)

    def test_many_nodes_at_one_step_spread_over_columns(self):
        nodes = [{"id": str(i), "type": "image", "ratio": "1:1", "prompt": "x"} for i in range(7)]
        nodes.append({"id": "clip", "type": "video", "from": ["0"], "ratio": "16:9", "duration": 5, "prompt": "x"})
        places = [(n["col"], n["row"]) for n in p.read_plan(json.dumps({"nodes": nodes}))["nodes"]]
        self.assertEqual(places, [(0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1), (1, 2), (2, 0)])

    def test_references_the_prompt_forgot_are_named_by_their_label(self):
        nodes = [{"id": "bag", "type": "asset", "label": "Bag"}, {"id": "notes", "type": "text", "text": "Red"},
                 {"id": "walk", "type": "video", "label": "Walk", "ratio": "9:16", "duration": 5, "prompt": "A street"},
                 {"id": "model", "type": "image", "label": "Model", "ratio": "3:4", "prompt": "A woman"},
                 {"id": "clip", "type": "video", "from": ["bag", "notes", "walk", "model"], "ratio": "9:16", "duration": 5,
                  "prompt": "Carry the bag from @image1"}]
        prompts = {n["label"]: n.get("prompt") for n in p.read_plan(json.dumps({"nodes": nodes}))["nodes"] if n["label"]}
        self.assertEqual(prompts["Model"], "A woman")
        clip = p.read_plan(json.dumps({"nodes": nodes}))["nodes"][-1]
        self.assertEqual(clip["prompt"], "Carry the bag from @image1\n@Video1: Walk\n@Image2: Model")

    def test_unusable_plans_are_explained(self):
        for text, reason in {
            "I cannot do that": "not valid JSON",
            '{"nodes": []}': "1 to 24",
            changed(type="audio"): "unknown type",
            changed(type=["image"]): "unknown type",
            changed(prompt="Use @Image2"): "@Image2 has no matching",
            changed(prompt="Use @Video1"): "@Video1 has no matching",
            changed(prompt=""): 'needs a "prompt"',
            changed(prompt=5): "must be a string",
            changed(ratio="2:1"): "ratio",
            changed(**{"from": ["ghost"]}): "unknown node",
            changed(**{"from": ["shoe", "shoe"]}): "different node ids",
            changed(**{"from": ["clip", "shoe"]}): "cannot use the video",
            changed(**{"from": ["main", "shoe"]}): "circle",
            changed(id="shoe"): "two nodes have the id",
            json.dumps({"nodes": PLAN["nodes"][1:3]}): "no picture and no video",
        }.items():
            with self.subTest(reason), self.assertRaisesRegex(p.BadPlan, reason):
                p.read_plan(text, 1)
        with self.assertRaisesRegex(p.BadPlan, "no attached photo 1"):
            p.read_plan(json.dumps(PLAN), 0)
        with self.assertRaisesRegex(p.BadPlan, "attached photo 2 is not used"):
            p.read_plan(json.dumps(PLAN), 2)
        clip = {**PLAN["nodes"][0], "duration": 60}
        with self.assertRaisesRegex(p.BadPlan, "4 to 30"):
            p.read_plan(json.dumps({"nodes": [clip, *PLAN["nodes"][1:]]}), 1)

    def test_addresses_work_with_or_without_the_endpoint(self):
        for provider, given, wanted in [
            ("openai", "https://api.openai.com", "https://api.openai.com/v1"),
            ("openai", "https://openrouter.ai/api/v1/", "https://openrouter.ai/api/v1"),
            ("openai", "http://localhost:11434/v1/chat/completions", "http://localhost:11434/v1"),
            ("claude", "https://api.anthropic.com/v1/messages", "https://api.anthropic.com"),
            ("claude", "https://api.anthropic.com/v1", "https://api.anthropic.com"),
            ("claude", "https://gateway.example/anthropic", "https://gateway.example/anthropic")]:
            self.assertEqual(p.clean_base_url(provider, given), wanted)
        for bad in ("", "api.openai.com", "file:///etc/passwd", "https://u:p@example.com", "https://a.example/?k=1", "http://[x"):
            with self.subTest(bad), self.assertRaises(p.PlannerError):
                p.clean_base_url("openai", bad)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=cls.service.serve_forever, daemon=True).start()
        cls.upstream = f"http://127.0.0.1:{cls.service.server_port}"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(m.app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=cls.server.run, daemon=True).start()
        cls.base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.service.shutdown()

    def setUp(self):
        Service.seen.clear()
        Service.replies.clear()

    def call(self, method, path, body=None, key=KEY):
        return requests.request(method, self.base + path, json=body, timeout=20,
                                headers={"Authorization": f"Bearer {key}"} if key else {})

    def use(self, provider, **more):
        return self.call("PUT", "/admin/planner", {"provider": provider, "base_url": self.upstream, "model": "model-x",
                                                   "api_key": SECRET, **more})

    def plan(self, images=(PNG,)):
        return self.call("POST", "/admin/canvas/plan", {"idea": "Shoe pictures", "images": list(images)})

    def test_admin_key_is_required(self):
        for method, path in [("GET", "/admin/planner"), ("PUT", "/admin/planner"), ("POST", "/admin/planner/test"), ("POST", "/admin/canvas/plan"), ("POST", "/admin/canvas/text")]:
            self.assertEqual(self.call(method, path, {}, key="").status_code, 401)

    def test_key_is_stored_privately_and_never_returned(self):
        saved = self.use("openai")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["openai"], {"base_url": self.upstream + "/v1", "model": "model-x", "has_key": True, "ready": True})
        for r in (saved, self.call("GET", "/admin/planner")):
            self.assertNotIn(SECRET, r.text)
        path = Path(HOME, "data", "planner.json")
        self.assertIn(SECRET, path.read_text())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(p.PlannerStore(str(path)).current()["api_key"], SECRET)

        self.assertTrue(self.use("openai", api_key="", model="model-y").json()["openai"]["has_key"])
        self.assertTrue(self.call("PUT", "/admin/planner", {"provider": "muse"}).json()["openai"]["has_key"])
        moved = self.use("openai", api_key="", base_url="http://127.0.0.1:9/v1").json()["openai"]
        self.assertFalse(moved["has_key"], "a key must not follow a change of address")
        self.use("openai")
        self.assertFalse(self.use("openai", api_key="", clear_key=True).json()["openai"]["has_key"])
        self.assertEqual(json.loads(path.read_text())["openai"]["api_key"], "")

    def test_bad_settings_are_rejected(self):
        for more in ({"base_url": "ftp://x"}, {"model": " "}, {"api_key": "sk é"}):
            r = self.use("claude", **more)
            self.assertEqual(r.status_code, 400, r.text)
        r = self.use("claude", api_key="s" * 1001)
        self.assertEqual(r.status_code, 422)
        self.assertNotIn("sss", r.text)

    def test_openai_style_request(self):
        self.use("openai")
        Service.replies.append((200, answer("openai", json.dumps(PLAN)), {}))
        r = self.plan()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["nodes"]), 4)
        path, headers, body = Service.seen[0]
        self.assertEqual((path, headers["Authorization"], body["model"]), ("/v1/chat/completions", "Bearer " + SECRET, "model-x"))
        self.assertEqual([x["role"] for x in body["messages"]], ["system", "user"])
        self.assertIn("Shoe pictures", body["messages"][1]["content"][0]["text"])
        self.assertEqual(body["messages"][1]["content"][1], {"type": "image_url", "image_url": {"url": PNG}})

    def test_claude_style_request(self):
        self.use("claude")
        Service.replies.append((200, answer("claude", json.dumps(PLAN)), {}))
        r = self.plan()
        self.assertEqual(r.status_code, 200, r.text)
        path, headers, body = Service.seen[0]
        headers = {k.lower(): v for k, v in headers.items()}
        self.assertEqual((path, headers["x-api-key"], headers["anthropic-version"]), ("/v1/messages", SECRET, "2023-06-01"))
        self.assertNotIn("authorization", headers)
        self.assertEqual(body["messages"][0]["content"][0]["source"],
                         {"type": "base64", "media_type": "image/png", "data": PNG.split(",")[1]})
        self.assertEqual(sorted(body), ["max_tokens", "messages", "model", "system"])

    def test_unusable_plan_is_corrected_once(self):
        self.use("claude")
        bad = changed(prompt="Use @Image9")
        Service.replies += [(200, answer("claude", bad), {}), (200, answer("claude", json.dumps(PLAN)), {})]
        self.assertEqual(self.plan().status_code, 200)
        retry = Service.seen[1][2]["messages"][0]["content"]
        self.assertEqual(retry[0]["type"], "image")
        self.assertIn("@Image9 has no matching reference", retry[1]["text"])
        self.assertIn("Shoe pictures", retry[1]["text"])

        Service.replies += [(200, answer("claude", "no"), {})] * 2
        r = self.plan()
        self.assertEqual((r.status_code, len(Service.seen)), (502, 4))
        self.assertIn("模型没有给出可用的方案", r.json()["detail"])

    def test_service_errors_reach_the_user_without_the_key(self):
        for provider in ("openai", "claude"):
            self.use(provider)
            for reply, text in [
                ((401, {"error": {"message": "bad key"}}, {}), "拒绝了 API Key"),
                ((429, {}, {}), "额度不足"),
                ((400, {"error": {"message": f"no credit for {SECRET}"}}, {}), "(HTTP 400)：no credit for ***"),
                ((404, "<html>", {}), "(HTTP 404)：—"),
                ((307, "", {"Location": self.upstream + "/elsewhere"}), "(HTTP 307)"),
                ((200, "<html>", {}), "无法识别的内容"),
                ((200, [], {}), "无法识别的内容"),
                ((200, answer(provider, "", {"openai": "content_filter", "claude": "refusal"}[provider]), {}), "拒绝了这个请求"),
                ((200, answer(provider, "{", {"openai": "length", "claude": "max_tokens"}[provider]), {}), "被截断"),
            ]:
                with self.subTest(provider=provider, text=text):
                    Service.replies.append(reply)
                    r = self.plan(images=())
                    self.assertEqual(r.status_code, 502)
                    self.assertIn(text, r.json()["detail"])
                    self.assertNotIn(SECRET, r.text)
        self.assertNotIn("/elsewhere", [path for path, *_ in Service.seen])
        self.use("openai", base_url="http://127.0.0.1:9")
        self.assertIn("无法连接", self.plan(images=()).json()["detail"])

    def test_text_node_uses_a_saved_service_even_when_muse_plans(self):
        self.use("openai")
        self.use("claude")
        self.call("PUT", "/admin/planner", {"provider": "muse"})
        for provider in ("openai", "claude"):
            Service.seen.clear()
            Service.replies.append((200, answer(provider, " A slogan\n"), {}))
            r = self.call("POST", "/admin/canvas/text", {"provider": provider, "prompt": "Slogan for @Image1", "images": [PNG]})
            self.assertEqual((r.status_code, r.json()), (200, {"text": "A slogan"}))
            body = json.dumps(Service.seen[0][2])
            self.assertIn("Slogan for @Image1", body)
            self.assertIn(PNG.split(",")[1], body)
            self.assertNotIn("workflows for a node canvas", body)
        Service.replies.append((200, answer("claude", " "), {}))
        r = self.call("POST", "/admin/canvas/text", {"provider": "claude", "prompt": "x"})
        self.assertEqual((r.status_code, r.json()["detail"]), (502, "没有收到回复，请重试"))

    def test_text_node_needs_a_service_that_is_set_up(self):
        store = p.PlannerStore(os.path.join(HOME, "none.json"))
        self.assertEqual([store.public()[name]["ready"] for name in ("openai", "claude")], [False, False])
        with self.assertRaisesRegex(p.PlannerError, "系统设置"):
            store.service("claude")
        self.use("openai", api_key="", clear_key=True)
        self.assertTrue(self.call("GET", "/admin/planner").json()["openai"]["ready"], "a local service may need no key")
        self.assertEqual(self.call("POST", "/admin/canvas/text", {"provider": "muse", "prompt": "x"}).status_code, 422)

    def test_connection_test_uses_the_form_without_saving(self):
        self.call("PUT", "/admin/planner", {"provider": "muse"})
        Service.replies.append((200, answer("openai", "OK"), {}))
        r = self.call("POST", "/admin/planner/test", {"provider": "openai", "base_url": self.upstream, "model": "trial", "api_key": SECRET})
        self.assertTrue(r.json()["ok"], r.text)
        self.assertEqual(Service.seen[0][2]["model"], "trial")
        self.assertEqual(self.call("GET", "/admin/planner").json()["provider"], "muse")

    def test_muse_is_used_without_any_settings(self):
        self.call("PUT", "/admin/planner", {"provider": "muse"})
        r = self.plan()
        self.assertEqual(r.status_code, 400)
        self.assertIn("没有可用账号", r.json()["detail"])
        seen, chat = [], m.safe_chat_stream
        pick, m.store.pick_account = m.store.pick_account, lambda **_: {"id": "a", "cookies": {}}
        m.safe_chat_stream = lambda cookies, prompt, *_, reference_images=None, **__: (
            seen.append((prompt, reference_images)), iter([json.dumps(PLAN)]))[1]
        try:
            r = self.plan()
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("Shoe pictures", seen[0][0])
            self.assertEqual(seen[0][1], [PNG])

            def expired(*_, **__):
                raise m.MuseAuthError("expired")
            m.safe_chat_stream = expired
            self.assertEqual(self.plan().status_code, 502, "401 means the page's own key is wrong")
        finally:
            m.safe_chat_stream, m.store.pick_account = chat, pick
        self.assertEqual(Service.seen, [])


if __name__ == "__main__":
    unittest.main()
