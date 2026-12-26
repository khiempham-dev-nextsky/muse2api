"""总览页的数据：剩余额度、账号与代理状态、已生成的数量。

muse.ai 只公布每周额度用了百分之几，从不给出还剩几段视频或几张图，所以剩余数量是估算：
用真实账号的「已用 x%」除以同期生成的数量，得到每段视频、每张图占多少额度。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time

log = logging.getLogger("muse2api")

DAY = 86400
CHART_DAYS = 14
# 占免费套餐每周额度的百分比（2026-12 实测：约 10 秒的视频 4.2–4.8%，图片 0.2–0.3%，向上取整）
COST = {"video": 5.0, "image": 0.3}
# 付费套餐的每周额度是免费套餐的几倍（免费 1 亿、Power 5 亿、Maximum 30 亿 token）
PLAN_SIZE = (("power", 5), ("max", 30))
UNITS = {"": 1, "K": 10**3, "M": 10**6, "B": 10**9, "T": 10**12}


class CreatedLog:
    """每生成一张图或一段视频记一行；清空任务记录或媒体库后，数量仍然准确。"""

    def __init__(self, path: str, tasks=()):
        self.path = path
        self._lock = threading.Lock()
        self._items: list[tuple[int, str, str]] = []
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                        self._items.append((int(row["at"]), str(row["account"]), str(row["kind"])))
                    except (ValueError, KeyError, TypeError):
                        continue                        # 断电时写了一半的行
        except FileNotFoundError:
            # 第一次启动：从已有的任务记录补齐
            for t in tasks:
                if t.get("status") == "completed" and t.get("kind") in COST and t.get("account"):
                    self._items.append((int(t.get("video_completed_at") or t.get("updated_at") or 0),
                                        t["account"], t["kind"]))
            self._items.sort()
            if self._items:
                self._write(self._items)

    def _write(self, items):
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.writelines(json.dumps({"at": at, "account": aid, "kind": kind}) + "\n" for at, aid, kind in items)
        except OSError as exc:                          # 记录失败不能影响已经生成的作品
            log.warning("【总览】生成数量未能写入 %s: %s", os.path.basename(self.path), exc)

    def add(self, aid: str, kind: str):
        item = (int(time.time()), aid, kind)
        with self._lock:
            self._items.append(item)
            self._write([item])

    def items(self) -> list[tuple[int, str, str]]:
        with self._lock:
            return list(self._items)


def token_count(text: str | None) -> int:
    """「31B tokens left」-> 31000000000"""
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*([KMBT]?)\b", text or "", re.I)
    return int(float(m.group(1).replace(",", "")) * UNITS[m.group(2).upper()]) if m else 0


def proxy_state(a: dict) -> dict:
    """代理状态取最近的一次证据：手动测试，或经代理完成的会话检测（检测失败从不改走直连）。"""
    if not a.get("proxy"):
        return {"state": "none"}
    status = a.get("proxy_status") or {}
    tested = status.get("checked_at") or 0
    used = max(a.get("synced_at") or 0, a.get("last_keepalive") or 0) if a.get("ok") is True else 0
    out = {"server": a["proxy"].get("server"), "ip": status.get("exit_ip"), "at": max(tested, used) or None}
    checked = a.get("checked_at") or 0
    if checked > max(tested, used) and "代理" in (a.get("note") or ""):
        return {**out, "state": "dead", "at": checked}
    if used > tested:
        return {**out, "state": "live"}
    return {**out, "state": {True: "live", False: "dead"}.get(status.get("proxy_reachable"), "unknown")}


def _left_pct(quota: dict, reset_at: int, made: list, now: int) -> float | None:
    """本周剩余额度；读取之后又生成的作品按估算扣掉。"""
    if not quota.get("found") or quota.get("weekly_used_pct") is None:
        return None
    used, since, size = float(quota["weekly_used_pct"]), quota.get("checked_at") or 0, _plan_size(quota)
    if reset_at and reset_at <= now:
        used, since = 0.0, reset_at
    used += sum(COST[kind] / size for at, kind in made if at > since)
    return max(0.0, 100 - used)


def _plan_size(quota: dict) -> int:
    plan = str(quota.get("plan") or "").lower()
    return next((size for name, size in PLAN_SIZE if name in plan), 1)


def _row(a: dict, made: list, busy: bool, reset_at: int, now: int) -> dict:
    quota, proxy = a.get("quota") or {}, proxy_state(a)
    state = ("off" if not a.get("enabled", True)
             else "bad" if a.get("ok") is False or not a.get("essential_ok") or proxy["state"] == "dead"
             else "ok" if a.get("ok") else "new")
    left = _left_pct(quota, reset_at, made, now)
    room = (left or 0) * _plan_size(quota)
    return {
        "id": a["id"], "label": a["label"], "state": state, "busy": busy, "proxy": proxy,
        "note": (a.get("note") or "") if state == "bad" and proxy["state"] != "dead" else "",
        "left_pct": left, "reset_at": reset_at if reset_at > now else None, "quota_at": quota.get("checked_at"),
        "plan": quota.get("plan"), "extra_tokens": token_count(quota.get("extra_left")),
        "video_paused_until": a.get("video_cooldown_until"),
        "videos_left": None if left is None else 0 if a.get("video_cooldown_until") else int(room / COST["video"]),
        "images_left": None if left is None else int(room / COST["image"]) // 10 * 10,
        "made": {kind: sum(k == kind for _, k in made) for kind in COST},
    }


def build(accounts: list[dict], items: list[tuple[int, str, str]], busy: set[str], reset_at, now: int | None = None) -> dict:
    """accounts 是 store.list_accounts() 的结果；reset_at(account) 返回每周额度的重置时间。"""
    now = int(now or time.time())
    by_account: dict[str, list] = {}
    for at, aid, kind in items:
        by_account.setdefault(aid, []).append((at, kind))
    rows = [_row(a, by_account.get(a["id"], []), a["id"] in busy, reset_at(a), now) for a in accounts]
    usable = [r for r in rows if r["state"] in ("ok", "new")]
    known = [r for r in usable if r["left_pct"] is not None]
    proxies = [r["proxy"]["state"] for r in rows if r["state"] != "off" and r["proxy"]["state"] != "none"]

    today = dt.date.fromtimestamp(now)
    days = {(today - dt.timedelta(days=i)).isoformat(): dict.fromkeys(COST, 0) for i in reversed(range(CHART_DAYS))}
    for at, _, kind in items:
        day = days.get(dt.date.fromtimestamp(at).isoformat())
        if day:
            day[kind] += 1
    daily = [{"day": day, **counts} for day, counts in days.items()]
    return {
        "accounts": rows,
        "totals": {
            "videos_left": sum(r["videos_left"] for r in known),
            "images_left": sum(r["images_left"] for r in known),
            "left_pct": sum(r["left_pct"] for r in known) / len(known) if known else None,
            "extra_tokens": sum(r["extra_tokens"] for r in known),
            "quota_accounts": len(known), "quota_unknown": len(usable) - len(known),
            "quota_at": min((r["quota_at"] or 0 for r in known), default=0) or None,
            "enabled": sum(r["state"] != "off" for r in rows),
            **{state: sum(r["state"] == state for r in rows) for state in ("ok", "new", "bad")},
            "proxies": len(proxies), "proxies_live": proxies.count("live"), "proxies_dead": proxies.count("dead"),
        },
        "made": {kind: {"today": daily[-1][kind], "week": sum(d[kind] for d in daily[-7:]),
                        "all": sum(k == kind for _, _, k in items)} for kind in COST},
        "days": daily,
        "cost": COST,
    }
