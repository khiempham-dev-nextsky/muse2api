"""Every Chinese text the admin page can show has a Vietnamese version.

Run: python3 tests/test_vietnamese_ui.py   (needs node)

Collects texts from the page source, so a new Chinese text without an entry
in web/js/i18n-vi-ui.js fails here. Errors: tests/test_vietnamese_errors.py.
"""
import json
import re
import subprocess
from html.parser import HTMLParser

from test_vietnamese_errors import HAN, ROOT, SAMPLE, translate

# Pieces the page joins with + before showing them; checked whole in COMPOSED.
PIECES = {
    "服务返回了无法解析的响应 (HTTP", ")，请稍后重试或查看服务器日志", "你的API_KEY",
    "秒前", "分钟前", "小时前", "天前", "查询 42", "确定从", "更新并重启服务吗？",
    "，额外剩 42", "；额度读取失败：42", "；额度已刷新：42%", "，服务正在重启，就绪后将自动刷新页面…",
    "额度：42，周用量已用 42%42", "当前租约到期：4242", "近24小时滚动视频完成数42", "会话 42d42",
    "（按 hatch_vml 约 2 天寿命推算，未取到精确 expires）", "（VM 租约 / 登录会话实测最早到期时间）",
    "等 42 个", "另有 42 个即将过期（42）", "过期的账号无法生成，请重新登录一次（约 30 秒）。",
    "的有效期不足 12 小时。muse.ai 的会话约 2 天到期且不会因使用而延长，", "建议现在重新登录一次，避免生成时突然失败。",
    "已确认", "未通过", "未确认", "代理连通：", "Muse 会话：",
}
COMPOSED = {
    "服务返回了无法解析的响应 (HTTP 502)，请稍后重试或查看服务器日志": None,
    "查询 5 分钟前": "xem 5 phút trước",
    "3 天前": "3 ngày trước",
    "会话 30d · 免密✓": "Phiên 30 ngày · One-Tap ✓",
    "剩 2.0 天": "Còn 2.0 ngày",
    "确定从 https://github.com/a/b / main 更新并重启服务吗？": None,
    "额度：Free，周用量已用 42%，额外剩 3": None,
    "额度：Free，周用量已用 42%": None,
    "✓ 会话有效，可正常生成；额度读取失败：HTTP 500": None,
    "✓ 会话有效，可正常生成；额度已刷新：42%": None,
    "✓ 已成功更新至最新版本 v2 (abc)，服务正在重启，就绪后将自动刷新页面…": None,
    "✓ 更新完成，服务正在重启，就绪后将自动刷新页面…": None,
    "当前租约到期：1/1（按 hatch_vml 约 2 天寿命推算，未取到精确 expires）\n登录会话 (hatch_sess)：2/1\n免密续签令牌 (One-Tap)：已就绪": None,
    "当前租约到期：1/1（VM 租约 / 登录会话实测最早到期时间）": None,
    "近24小时滚动视频完成数\n最早一条将于 1/1 滚出24h窗口": None,
    "计划：Free\n周限额重置：1/1\n周用量：已用 4%\n额外代币：剩 3（已用 1%）\n查询时间：1/1\n额度数据已超过 1 小时，需重新查询": None,
    "，另有 2 个即将过期（a, b）。过期的账号无法生成，请重新登录一次（约 30 秒）。": None,
    "，a, b。过期的账号无法生成，请重新登录一次（约 30 秒）。": None,
    " 的有效期不足 12 小时。muse.ai 的会话约 2 天到期且不会因使用而延长，建议现在重新登录一次，避免生成时突然失败。": None,
    "代理连通：已确认\nMuse 会话：未确认\n出口 IP：1.2.3.4": None,
    "有更新 · v1 (abc)": "Có bản mới · v1 (abc)",
    " · 已是最新": " · Mới nhất",
    "） · 更新来源：": ") · Nguồn cập nhật: ",
}

# Words Vietnamese users also say in English.
SAME_IN_ENGLISH = {"创作工作室", "创作画布", "视频", "提示词", "代理", "正常"}

# Strings in the page scripts, without comparisons and regular expressions.
SCRIPT_TEXTS = r"""
const fs = require('fs'), acorn = require('internal/deps/acorn/acorn/dist/acorn');
const han = /[\u3400-\u9fff]/, out = [];
const walk = (n, file) => {
  if (!n || typeof n !== 'object') return;
  if (Array.isArray(n)) return n.forEach(x => walk(x, file));
  if (n.type === 'BinaryExpression' && /^[!=]=/.test(n.operator)) return;
  if (n.type === 'Literal' && typeof n.value === 'string' && han.test(n.value)) out.push([file, n.value]);
  if (n.type === 'TemplateLiteral') {
    const s = n.quasis.map(q => q.value.cooked).join('SAMPLE');
    if (han.test(s)) out.push([file, s]);
  }
  for (const k in n) if (k !== 'type') walk(n[k], file);
};
for (const f of fs.readdirSync('web/js')) if (f.endsWith('.js') && !f.startsWith('i18n'))
  walk(acorn.parse(fs.readFileSync('web/js/' + f, 'utf8'), { ecmaVersion: 'latest' }), f);
process.stdout.write(JSON.stringify(out));
""".replace("SAMPLE", SAMPLE)
VOID = {"input", "br", "img", "meta", "link", "hr", "source"}


class Texts(HTMLParser):
    """Text and visible attributes outside blocks that are replaced or excluded."""

    def __init__(self):
        super().__init__()
        self.open, self.found, self.blocks = [], [], set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        skip = bool(self.open and self.open[-1][1]) or "data-no-i18n" in attrs
        if not skip:
            self.found += [attrs[a] for a in ("placeholder", "title", "aria-label", "alt") if attrs.get(a)]
        if attrs.get("data-i18n"):
            self.blocks.add(attrs["data-i18n"])
            skip = True
        if tag not in VOID:
            self.open.append((tag, skip))

    def handle_endtag(self, tag):
        for i in reversed(range(len(self.open))):
            if self.open[i][0] == tag:
                del self.open[i:]
                break

    def handle_data(self, data):
        if not (self.open and self.open[-1][1]):
            self.found.append(data)


def parse(source):
    parser = Texts()
    parser.feed(source)
    parser.close()
    return parser


def page_texts():
    found, blocks = {}, set()
    for path in [ROOT / "web/index.html", *sorted((ROOT / "web/partials").glob("*.html"))]:
        page = parse(path.read_text(encoding="utf-8"))
        blocks |= page.blocks
        for text in page.found:
            found.setdefault(text.strip(), path.name)
    run = subprocess.run(["node", "--expose-internals", "-e", SCRIPT_TEXTS], cwd=ROOT,
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr[-1500:]
    for name, text in json.loads(run.stdout):
        for part in parse(text).found if "<" in text else [text]:
            found.setdefault(part.strip(), name)
    return {k: v for k, v in found.items() if HAN.search(k)}, blocks


def main():
    found, blocks = page_texts()
    assert len(found) > 450, len(found)
    texts = [t for t in found if t not in PIECES] + list(COMPOSED)
    # English mode is the reference for texts that only the server sends.
    english = (ROOT / "web/js/i18n.js").read_text(encoding="utf-8")
    texts += [json.loads(k) for k in re.findall(r'^  ("(?:[^"\\]|\\.)*"): "', english, re.M)
              if HAN.search(k)]
    texts = list(dict.fromkeys(texts))
    result, in_english = translate(texts), translate(texts, "en")
    missing = [f"{found.get(t, '-')}  {t!r}\n    -> {r!r}" for t, r, e in zip(texts, result, in_english)
               if HAN.search(r) or r == e and t not in SAME_IN_ENGLISH]
    assert not missing, f"{len(missing)} texts without Vietnamese:\n" + "\n".join(missing)
    got = dict(zip(texts, result))
    for text, expected in COMPOSED.items():
        assert expected in (None, got[text]), (text, got[text])

    vi = (ROOT / "web/js/i18n-vi-ui.js").read_text(encoding="utf-8")
    vi = vi[vi.index("const I18N_VI_HTML"):vi.index("const I18N_VI_UI_PATTERNS")]
    for key in blocks:
        assert f'"{key}": "' in vi, f"rich text block without Vietnamese: {key}"
    assert not HAN.search(re.sub(r"/\*.*?\*/", "", vi, flags=re.S))
    print(f"OK: {len(texts)} texts and {len(blocks)} rich text blocks have Vietnamese versions")


if __name__ == "__main__":
    main()
