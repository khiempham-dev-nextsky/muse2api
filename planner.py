"""Turns a described idea into canvas nodes with the model chosen by the user.

The model only writes the plan; pictures and videos are still made by Muse.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from typing import Literal
from urllib.parse import urlsplit

import requests
from pydantic import BaseModel, ConfigDict, Field, SecretStr

DEFAULTS = {
    "openai": {"base_url": "https://api.openai.com/v1", "model": "", "api_key": ""},
    "claude": {"base_url": "https://api.anthropic.com", "model": "claude-opus-5-6", "api_key": ""},
}
TIMEOUT = (10, 240)
MAX_NODES = 24
MAX_REFS = 10
ROWS = 4                       # nodes stacked in one column before the next column starts
RATIOS = {"image": ("1:1", "16:9", "9:16", "4:3", "3:4"),
          "video": ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")}
SOURCES = {"text": ("asset", "image", "text"), "image": ("asset", "image", "text"),
           "video": ("asset", "image", "text", "video")}
TAG = re.compile(r"@(Image|Video|Audio)(\d+)", re.I)

INSTRUCTIONS = """\
You plan image and video workflows for a node canvas. Turn the user's idea into a small graph of nodes. \
Another AI, Muse, makes the pictures and videos later. You only write the plan: do not create any media now.

Reply with one JSON object and nothing else, in this form:
{"name": "Shoe photos", "nodes": [
  {"id": "shoe", "type": "asset", "label": "Shoe photo", "photo": 1},
  {"id": "main", "type": "image", "label": "Main picture", "from": ["shoe"], "ratio": "3:4", "prompt": "... @Image1 ..."},
  {"id": "clip", "type": "video", "label": "Street clip", "from": ["main"], "ratio": "9:16", "duration": 8, "prompt": "... @Image1 ..."}]}

Node types
- asset: a photo from the user. "photo": 2 means the second attached photo. If the idea needs a photo that is not attached, \
leave "photo" out and let the label say which photo to add. An asset has no "from" and no "prompt".
- text: notes that later nodes read. Give either "text", content you have finished, or "prompt", an instruction for Muse, \
which can look at the pictures in "from".
- image: one still picture. Needs "prompt" and "ratio": 1:1, 16:9, 9:16, 4:3 or 3:4.
- video: one clip. Needs "prompt", "ratio" (1:1, 16:9, 9:16, 4:3, 3:4 or 21:9) and "duration" in whole seconds from 4 to 30.

References
- "from" lists the ids of the nodes that this node uses, at most 10 pictures and videos. Only a video may use another video.
- In a prompt, @Image1 is the first picture in that node's own "from", @Image2 the second, and @Video1 the first video. \
Text nodes are not counted; their content is added to the end of the prompt by itself.
- A prompt sees only its own references. Say what each one is for by its tag, and use no tag without a matching reference. \
Write no tags inside "text".

Planning
- Use only the nodes the idea needs, at most 24. If the user names a number of pictures or videos, make exactly that many.
- Use every attached photo.
- When several pictures show the same product, let each of them refer to the original photo.
- When several pictures show the same person, make one front picture first and let the others refer to it as well.
- Let a video refer to the picture it should look like.

Writing
- Write the name, labels, texts and prompts in the language of the user's idea. A label has at most five words.
- Muse reads only the node's own prompt and references, never the idea or the other nodes. Put all it needs into each prompt.
- Decide everything: one place, one pose, one angle. Never leave a choice such as "wood or stone".
- Name what a camera would see: objects, surfaces, clothes, where the light comes from. Words such as beautiful, \
professional, stunning or high quality show nothing.
- Give each reference its job by its tag, such as "the bottle from @Image1 in the hand of the woman from @Image2". Then say in \
one sentence what must stay exactly the same, and name the details that are easily lost: shape, proportions, colours, material, \
logo, printed words, face, hair. Do not describe the rest of a reference; the picture shows it better.
- Put words that must be readable in the picture in “curly quotation marks”, exactly as they should appear.
- Close with one short sentence on the few things most likely to go wrong. Never ask to remove all text from a picture of \
a printed product; ask for no text except what is printed on it.
- Do not invent brands, claims or facts about the product. People you add are adults.

An image prompt has about 500 to 900 characters, in this order:
1. the kind of picture and its one job, then the subject, what it does and its place in the frame;
2. the references and what must stay the same;
3. the place, with three to six concrete things in it. Give the real size of a product by something beside it, such as \
"the packet is as tall as the cat's head", or it will come out far too big;
4. the light, with its source, direction, softness and warmth, and the main colours;
5. one framing, one angle and one lens, and whether the background is sharp or blurred. For a close-up, say which part of \
the subject fills the frame and what is cut off;
6. what to leave out.
Real people have natural skin texture and an unposed expression. One picture per node, not a collage, unless the user asks for one. \
In a set, let each picture show something the others do not: change the framing, angle and place, and keep the light and colours related.

A video prompt has about 700 to 1400 characters, in this order:
1. the length, the frame and the look, such as a phone video or a studio advertisement;
2. who or what is in it and where, with the references. A person in several clips gets the same description, word for word, in each;
3. the action in time parts of two to four seconds that fill the whole length, such as "0-3 s". Each part has one action and \
one camera movement and starts where the last one ended. Say how the clip ends;
4. the sound: noises of the scene, music or no music, and spoken words in “curly quotation marks” with the speaker and the tone;
5. what must not happen. A rule that matters most gets its own sentence.
When a clip starts from a picture, describe the movement and not the looks again.

Two prompts with the right amount of detail. Take the depth from them, not the content:
- Image: "Main shop picture of one hiking boot, standing upright in the centre and turned slightly to the right, filling two thirds \
of the frame. The boot is the one from @Image1: keep its shape, brown suede, red laces, stitching, sole pattern and the logo on \
the ankle exactly the same. It stands on a flat grey stone with a little dry moss and three pine needles beside the sole. \
Behind it a plain warm grey wall. Soft daylight from a large window on the left, a gentle shadow falling to the right, natural \
brown and grey colours. Eye level with the boot, 85mm lens, the whole boot sharp, the wall slightly blurred. No people, no \
second boot, no text except the logo on the boot."
- Video: "8-second vertical phone video, natural colours, light hand movement. The woman from @Image1 is in a small bright \
kitchen in the morning; her face, hair and blue shirt stay the same all the time. 0-3 s: she pours coffee from a glass pot into \
a white cup, the camera at the height of the table moves slowly closer. 3-6 s: she lifts the cup with both hands and smells it, \
steam rises past her face, the camera tilts up with the cup. 6-8 s: she looks out of the window and smiles a little, the camera \
holds still until the end. Sound: coffee pouring, a quiet street outside, no music, no speech. The cup never changes its shape. \
No cuts, no text."
"""
TEXT_INSTRUCTIONS = """\
Write the text the user asks for. Reply with the finished text only: no introduction, no explanation and no Markdown, unless \
the user asks for them. Write in the language of the request, unless it names another one. Attached pictures are numbered in \
order: @Image1 is the first one.
"""


class PlannerError(Exception):
    """A message for the user, with the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class BadPlan(ValueError):
    """What is wrong with a plan, written for the model that made it."""


class PlannerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["muse", "openai", "claude"]
    base_url: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    api_key: SecretStr = Field(default=SecretStr(""), max_length=1000)
    clear_key: bool = False


class PlanRequest(BaseModel):
    idea: str = Field(min_length=1, max_length=4000)
    images: list[str] = Field(default=[], max_length=MAX_REFS)


class TextRequest(BaseModel):
    provider: Literal["openai", "claude"]
    prompt: str = Field(min_length=1, max_length=40000)
    images: list[str] = Field(default=[], max_length=MAX_REFS)


# ------------------------- settings -------------------------
def clean_base_url(provider: str, url: str) -> str:
    """Accept the address with or without the endpoint path."""
    url = url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
    except ValueError:
        valid = False
    if not valid or parts.username or parts.query or parts.fragment or re.search(r"\s", url):
        raise PlannerError("接口地址无效，请填写以 http:// 或 https:// 开头的地址", 400)
    if provider == "claude":
        return re.sub(r"(/v1)?(/messages)?$", "", url)
    url = re.sub(r"/chat/completions$", "", url)
    return url if urlsplit(url).path else url + "/v1"


def _ready(name: str, saved: dict) -> bool:
    """Whether the user has set this service up. A service at another address may need no key."""
    return bool(saved["model"] and (saved["api_key"] or saved["base_url"] != DEFAULTS[name]["base_url"]))


class PlannerStore:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.value = {"provider": "muse", **{k: dict(v) for k, v in DEFAULTS.items()}}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.value.update(json.load(f))

    def public(self) -> dict:
        """Settings for the page. The keys themselves never leave the server."""
        with self.lock:
            return {"provider": self.value["provider"],
                    **{name: {"base_url": self.value[name]["base_url"], "model": self.value[name]["model"],
                              "has_key": bool(self.value[name]["api_key"]), "ready": _ready(name, self.value[name])}
                       for name in DEFAULTS}}

    def current(self) -> dict:
        with self.lock:
            name = self.value["provider"]
            return {"provider": name, **self.value.get(name, {})}

    def service(self, name: str) -> dict:
        """A saved service, whether or not it is the one that plans."""
        with self.lock:
            saved = dict(self.value[name])
        if not _ready(name, saved):
            raise PlannerError("请先在系统设置里填写这个模型的接口地址和 API Key", 400)
        return {"provider": name, **saved}

    def merge(self, req: PlannerSettings) -> dict:
        """The service described by the form. A blank key keeps the saved one only for the same
        address, so a key is never sent to a different server than the one it was entered for."""
        if req.provider == "muse":
            return {"provider": "muse"}
        base_url = clean_base_url(req.provider, req.base_url)
        model, key = req.model.strip(), req.api_key.get_secret_value().strip()
        if not model:
            raise PlannerError("请填写模型名称", 400)
        if not re.fullmatch(r"[!-~]*", key):
            raise PlannerError("API Key 格式不正确，请重新复制", 400)
        with self.lock:
            saved = self.value[req.provider]
            if not key and not req.clear_key and saved["base_url"] == base_url:
                key = saved["api_key"]
        return {"provider": req.provider, "base_url": base_url, "model": model, "api_key": key}

    def save(self, req: PlannerSettings):
        merged = self.merge(req)
        with self.lock:
            value = {**self.value, "provider": merged.pop("provider")}
            if merged:
                value[req.provider] = merged
            folder = os.path.dirname(self.path)
            os.makedirs(folder, exist_ok=True)
            # mkstemp creates a private file before the key is written.
            fd, tmp = tempfile.mkstemp(prefix=".planner-", dir=folder)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(value, f, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self.value = value


# ------------------------- model call -------------------------
def _request(service: dict, system: str, text: str, images: list[str]) -> tuple[str, dict, dict]:
    key = service["api_key"]
    if service["provider"] == "claude":
        photos = []
        for image in images:
            head, data = image.split(",", 1)
            photos.append({"type": "image", "source": {
                "type": "base64", "media_type": head[5:].split(";", 1)[0], "data": data}})
        return (service["base_url"] + "/v1/messages",
                {"anthropic-version": "2023-06-01", **({"x-api-key": key} if key else {})},
                {"model": service["model"], "max_tokens": 32000, "system": system,
                 "messages": [{"role": "user", "content": [*photos, {"type": "text", "text": text}]}]})
    photos = [{"type": "image_url", "image_url": {"url": image}} for image in images]
    return (service["base_url"] + "/chat/completions",
            {"Authorization": f"Bearer {key}"} if key else {},
            {"model": service["model"], "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": [{"type": "text", "text": text}, *photos] if photos else text}]})


def _error_text(response, key: str) -> str:
    try:
        error = response.json().get("error")
        message = error.get("message") if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        message = ""
    message = " ".join(str(message or "").split())[:300]
    return message.replace(key, "***") if key else message


def complete(service: dict, system: str, text: str, images: list[str]) -> str:
    """One answer from the configured service."""
    url, headers, body = _request(service, system, text, images)
    try:
        # A redirect could carry the key to another server.
        r = requests.post(url, headers=headers, json=body, timeout=TIMEOUT, allow_redirects=False)
    except requests.Timeout:
        raise PlannerError("模型服务响应超时，请重试或换一个更快的模型") from None
    except requests.RequestException:
        raise PlannerError("无法连接模型服务，请检查接口地址和网络") from None
    if r.status_code == 401:
        raise PlannerError("模型服务拒绝了 API Key，请检查 Key 是否正确")
    if r.status_code == 429:
        raise PlannerError("模型服务的额度不足或请求过于频繁，请检查余额或稍后重试")
    if r.status_code != 200:
        raise PlannerError(f"模型服务返回错误 (HTTP {r.status_code})：{_error_text(r, service['api_key']) or '—'}")
    try:
        data = r.json()
        if service["provider"] == "claude":
            stop = data["stop_reason"]
            answer = "".join(b["text"] for b in data["content"] if b["type"] == "text")
        else:
            choice = data["choices"][0]
            stop, answer = choice.get("finish_reason"), choice["message"].get("content") or ""
            if choice["message"].get("refusal"):
                stop = "refusal"
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise PlannerError("模型服务返回了无法识别的内容，请检查接口地址和接口类型") from None
    if stop in ("refusal", "content_filter"):
        raise PlannerError("模型拒绝了这个请求，请换一种说法")
    if stop in ("max_tokens", "length"):
        raise PlannerError("模型的回复太长被截断了，请减少想要的内容")
    return answer


# ------------------------- plan -------------------------
def describe(idea: str, photos: int) -> str:
    attached = f"Attached photos: {photos}, numbered in order." if photos else "No photos are attached."
    return f"{attached}\n\nThe user's idea:\n{idea.strip()}"


def correction(request: str, answer: str, problem: str) -> str:
    return (f"{request}\n\nYour previous answer could not be used: {problem}\n"
            f"Send the whole corrected JSON object. The previous answer was:\n{answer[:20000]}")


def _string(node: dict, field: str, limit: int, where: str) -> str:
    value = node.get(field)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise BadPlan(f'{where}: "{field}" must be a string of at most {limit} characters')
    return value.strip()


def _missing_tags(prompt: str, sources: list[dict]) -> str:
    """Lines that say what each reference is when the prompt never mentions it, so Muse need not guess."""
    tagged = {(name.lower(), int(number)) for name, number in TAG.findall(prompt)}
    lines, count = "", {"image": 0, "video": 0}
    for source in sources:
        if source["type"] == "text":
            continue
        name = "video" if source["type"] == "video" else "image"
        count[name] += 1
        label = source.get("label")
        if (name, count[name]) not in tagged and isinstance(label, str) and label.strip():
            lines += f"\n@{name.capitalize()}{count[name]}: {label.strip()}"
    return lines


def read_plan(answer: str, photos: int = 0) -> dict:
    """Check a model's answer and return it in the canvas template format."""
    start, end = answer.find("{"), answer.rfind("}")
    try:
        plan = json.loads(answer[start:end + 1], strict=False)
    except ValueError as exc:
        raise BadPlan(f"it is not valid JSON ({exc})") from None
    raw = plan.get("nodes")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_NODES:
        raise BadPlan(f'"nodes" must be a list of 1 to {MAX_NODES} nodes')

    nodes = {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise BadPlan(f'node {index + 1}: "id" must be a string')
        if item["id"] in nodes:
            raise BadPlan(f'two nodes have the id "{item["id"]}"')
        if item.get("type") not in ("asset", "text", "image", "video"):
            raise BadPlan(f'node "{item["id"]}": unknown type {item.get("type")!r}')
        nodes[item["id"]] = item

    specs, used = {}, set()
    for key, item in nodes.items():
        where, kind = f'node "{key}"', item["type"]
        spec = {"type": kind, "label": _string(item, "label", 80, where)}
        sources = item.get("from") or []
        if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources) or len(set(sources)) != len(sources):
            raise BadPlan(f'{where}: "from" must be a list of different node ids')
        if kind == "asset":
            if sources:
                raise BadPlan(f'{where}: an asset has no "from"')
            photo = item.get("photo")
            if photo is not None:
                if type(photo) is not int or not 1 <= photo <= photos:
                    raise BadPlan(f'{where}: there is no attached photo {photo!r}; {photos} photos are attached')
                used.add(photo)
                spec["photo"] = photo
            elif not spec["label"]:
                raise BadPlan(f"{where}: the label must say which photo to add")
            specs[key] = {**spec, "want": "image", "from": []}
            continue
        for source in sources:
            if source not in nodes:
                raise BadPlan(f'{where}: "from" names an unknown node "{source}"')
            if nodes[source]["type"] not in SOURCES[kind]:
                raise BadPlan(f'{where}: a {kind} node cannot use the {nodes[source]["type"]} node "{source}"')
        counts = {"image": sum(nodes[s]["type"] in ("asset", "image") for s in sources),
                  "video": sum(nodes[s]["type"] == "video" for s in sources), "audio": 0}
        if sum(counts.values()) > MAX_REFS:
            raise BadPlan(f"{where}: more than {MAX_REFS} pictures and videos in \"from\"")
        spec["prompt"] = _string(item, "prompt", 6000, where)
        for name, number in TAG.findall(spec["prompt"]):
            if not 1 <= int(number) <= counts[name.lower()]:
                raise BadPlan(f'{where}: @{name}{number} has no matching reference in "from"')
        if kind == "text":
            spec["text"] = _string(item, "text", 6000, where)
            if TAG.search(spec["text"]):
                raise BadPlan(f'{where}: "text" must not contain @ tags')
            if not spec["text"] and not spec["prompt"]:
                raise BadPlan(f'{where}: needs "text" or "prompt"')
        else:
            if not spec["prompt"]:
                raise BadPlan(f'{where}: needs a "prompt"')
            spec["prompt"] += _missing_tags(spec["prompt"], [nodes[s] for s in sources])
            spec["ratio"] = item.get("ratio")
            if spec["ratio"] not in RATIOS[kind]:
                raise BadPlan(f'{where}: "ratio" must be one of {", ".join(RATIOS[kind])}')
        if kind == "video":
            spec["duration"] = item.get("duration")
            if type(spec["duration"]) is not int or not 4 <= spec["duration"] <= 30:
                raise BadPlan(f'{where}: "duration" must be a whole number from 4 to 30')
        specs[key] = {**spec, "from": sources}

    if not any(s["type"] in RATIOS for s in specs.values()):
        raise BadPlan("the plan makes no picture and no video")
    unused = sorted(set(range(1, photos + 1)) - used)
    if unused:
        raise BadPlan(f"attached photo {unused[0]} is not used by any asset node")
    return {"name": _string(plan, "name", 120, "plan"), "nodes": _arrange(specs)}


def _arrange(specs: dict) -> list[dict]:
    """Order nodes after their sources, give them a place and replace ids with positions."""
    depth: dict[str, int] = {}
    waiting = list(specs)
    while waiting:
        ready = [k for k in waiting if all(s in depth for s in specs[k]["from"])]
        if not ready:
            raise BadPlan(f'the nodes {", ".join(waiting)} refer to each other in a circle')
        for key in ready:
            depth[key] = max((depth[s] + 1 for s in specs[key]["from"]), default=0)
        waiting = [k for k in waiting if k not in depth]
    order = sorted(specs, key=depth.get)
    out, column = [], 0
    for level in range(max(depth.values()) + 1):
        keys = [k for k in order if depth[k] == level]
        # A tall photo grows its node beyond the height of a generated one.
        step = 1.4 if any(specs[k]["type"] == "asset" for k in keys) else 1
        for index, key in enumerate(keys):
            out.append({**specs[key], "from": [order.index(s) for s in specs[key]["from"]],
                        "col": column + index // ROWS, "row": index % ROWS * step})
        column += (len(keys) - 1) // ROWS + 1
    return out
