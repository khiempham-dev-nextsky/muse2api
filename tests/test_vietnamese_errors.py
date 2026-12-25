"""Every Chinese error the server or the admin page can show has a Vietnamese text.

Run: python3 tests/test_vietnamese_errors.py   (needs node)

Collects the messages from the source, so a new Chinese error without a
translation in web/js/i18n-vi.js fails here.
"""
import ast
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HAN = re.compile(r"[\u3400-\u9fff]")
SERVER = ["app.py", "engine.py", "store.py", "proxy.py", "cdp.py", "planner.py"]
FIELDS = {"message", "detail", "error", "note", "last_error"}
NOTE_CALLS = {"mark", "update_account"}
SAMPLE = "42"

# Whole messages as they reach the page, including nested ones.
REAL_MESSAGES = {
    "模型未生成媒体，仅返回文本: 抱歉，视频生成对当前账号所在国家/地区不可用。":
        "Muse từ chối: tính năng này không dùng được ở quốc gia hoặc khu vực của tài khoản.",
    "模型未生成媒体，仅返回文本: 生成中，按图1人物构图。 这次没生成出来，图片生成的安全检查拦截了这个请求，所以没有成品图。":
        "Muse từ chối: bộ kiểm duyệt của Muse đã chặn yêu cầu này. Hãy đổi prompt hoặc ảnh tham chiếu rồi thử lại.",
    "模型未生成媒体，仅返回文本: 视频生成失败：内容违反使用政策。":
        "Muse từ chối: nội dung vi phạm chính sách của Muse. Hãy đổi prompt hoặc ảnh tham chiếu rồi thử lại.",
    "✗ 生成失败": "✗ Tạo thất bại",
    "提交失败: 没有可用的生成账号，请检查账号池":
        "Gửi thất bại: Không có tài khoản nào dùng được để tạo. Hãy kiểm tra danh sách tài khoản.",
    "未能取回生成结果: 未知": "Không lấy được kết quả: Không rõ",
}


def variants(node):
    """Texts an expression can produce; unknown parts become SAMPLE."""
    if isinstance(node, ast.Constant):
        return [node.value if isinstance(node.value, str) else ""]
    if isinstance(node, ast.JoinedStr):
        return ["".join(v.value if isinstance(v, ast.Constant) else SAMPLE for v in node.values)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in variants(node.left) for b in variants(node.right)]
    if isinstance(node, ast.IfExp):
        return variants(node.body) + variants(node.orelse)
    if isinstance(node, (ast.BoolOp, ast.Dict)):
        return [t for v in node.values for t in variants(v)]
    return [SAMPLE]


def texts(node):
    return [t for t in variants(node) if HAN.search(t)]


def server_messages():
    out = {}
    for name in SERVER:
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
            exprs = []
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                exprs = [*node.exc.args, *(k.value for k in node.exc.keywords)]
            elif isinstance(node, ast.Call):
                func = getattr(node.func, "attr", getattr(node.func, "id", ""))
                exprs = [k.value for k in node.keywords if k.arg in FIELDS]
                if func in NOTE_CALLS:
                    exprs += node.args
            elif isinstance(node, ast.Dict):
                exprs = [v for k, v in zip(node.keys, node.values)
                         if isinstance(k, ast.Constant) and k.value in FIELDS]
            elif isinstance(node, ast.Assign):
                names = {getattr(t, "id", getattr(t, "attr", "")) for t in node.targets}
                names |= {t.slice.value for t in node.targets
                          if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)}
                if names & FIELDS:
                    exprs = [node.value]
            for expr in exprs:
                for text in texts(expr):
                    out.setdefault(text, f"{name}:{node.lineno}")
    return out


STRING = r"('(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)"


def page_messages():
    out = {}
    for path in sorted((ROOT / "web/js").glob("*.js")):
        if path.name.startswith("i18n"):
            continue
        source = path.read_text(encoding="utf-8")
        patterns = [
            r"toast\(" + STRING + r"[^;\n]*?,\s*'(?:bad|warn)'",
            r"new Error\(" + STRING,
            r"\b[45]\d\d:\s*" + STRING,
        ]
        if path.name == "canvas.js":
            body = source[source.index("function cvLinkError"):]
            patterns_here = [(p, source) for p in patterns] + [(r"return " + STRING, body[:body.index("\n}")])]
        else:
            patterns_here = [(p, source) for p in patterns]
        for pattern, text in patterns_here:
            for match in re.finditer(pattern, text):
                message = re.sub(r"\$\{(?:[^{}]|\{[^{}]*\})*\}", SAMPLE, match.group(1)[1:-1])
                if HAN.search(message):
                    out.setdefault(message, path.name)
    return out


def translate(messages, lang="vi"):
    """Run the page's own t() on the messages."""
    vi = "\n".join((ROOT / f"web/js/{name}.js").read_text(encoding="utf-8")
                   for name in ("i18n-vi", "i18n-vi-ui"))
    core = (ROOT / "web/js/i18n.js").read_text(encoding="utf-8")
    core = core[:core.index("const MT_PAIR")]
    script = (
        f"globalThis.localStorage = {{ getItem: () => {json.dumps(lang)} }};\n"
        + vi + "\n" + core
        + f"\nprocess.stdout.write(JSON.stringify({json.dumps(messages)}.map(m => t(m))));"
    )
    run = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout)


def main():
    server, page = server_messages(), page_messages()
    assert len(server) > 120 and len(page) > 25, (len(server), len(page))
    sources = {**page, **server}
    messages = list(sources)
    results = dict(zip(messages, translate(messages)))
    missing = [f"{sources[m]}  {m}\n    -> {r}" for m, r in results.items() if HAN.search(r)]
    assert not missing, f"{len(missing)} errors without Vietnamese text:\n" + "\n".join(missing)

    english = dict(zip(messages, translate(messages, "en")))
    same = [f"{sources[m]}  {m}\n    -> {r}" for m, r in results.items() if r == english[m]]
    assert not same, "shown in English instead of Vietnamese:\n" + "\n".join(same)

    for message, expected in REAL_MESSAGES.items():
        got = translate([message])[0]
        assert got == expected, (message, got)
    # English and Chinese modes keep working as before.
    assert translate(["请输入提示词"], "en")[0] != translate(["请输入提示词"])[0]
    assert translate(["请输入提示词"], "zh")[0] == "请输入提示词"
    print(f"OK: {len(server)} server and {len(page)} page messages have Vietnamese text")


if __name__ == "__main__":
    main()
