# -*- coding: utf-8 -*-
"""
M5 · 三级通知分级与去重
  一级 P1：重要风险（停产/事故/立案/退市/业绩预亏等）→ 立即推送
  二级 P2：值得研究的变化（担保/解禁/大额减持/事务所变更等）→ 定时汇总
  三级 P3：普通资讯 → 仅入库，不推送
"""

from datetime import datetime

from . import config, store

QUEUE = config.DATA_DIR / "alerts_queue.json"

# P1 关键词（真·重大风险）
P1_KEYWORDS = (
    "停产", "事故", "立案", "调查", "退市", "暂停上市", "亏损", "预亏",
    "违约", "债务", "爆雷", "被查封", "冻结", "重大诉讼", "仲裁",
    "终止", "失败", "下调", "减值", "非标意见", "无法表示意见",
    "控制权变更", "实际控制人变更", "董事长", "总经理辞职",
)
# P2 关键词（值得关注但不必立刻打扰）
P2_KEYWORDS = (
    "担保", "解禁", "减持", "增持", "回购", "股权激励", "定增",
    "重大合同", "中标", "投产", "产能", "涨价", "提价",
    "会计师事务所", "审计机构", "分红", "业绩预告", "业绩快报",
)
# P3 降噪（名称类，仅入库）
P3_KEYWORDS = (
    "证券简称", "简称变更", "LOGO", "办公地址", "迁址", "投资者关系活动记录表",
    "聘任", "离任", "选举",
)


def classify(title: str, level: str = "neutral") -> str:
    """返回 p1 / p2 / p3"""
    t = title or ""
    if any(k in t for k in P1_KEYWORDS):
        return "p1"
    if any(k in t for k in P2_KEYWORDS):
        return "p2"
    if any(k in t for k in P3_KEYWORDS):
        return "p3"
    # 词条 level 兜底：risk 至少 p2
    if level == "risk":
        return "p2"
    if level == "positive":
        return "p2"
    return "p3"


def dedup_key(code: str, title: str) -> str:
    """去重键：同公司 + 标题（去掉空白与标点差异）"""
    import re
    t = re.sub(r"[\s:：，,。.、（）()【】\-—]", "", title or "")
    return f"{code}:{t[:60]}"


def already_notified(code: str, title: str, within_hours: int = 72) -> bool:
    """72h 内是否推过同一条（防重复打扰）"""
    import time
    k = dedup_key(code, title)
    c = store.conn()
    rows = c.execute("""
        SELECT title FROM notification_log
        WHERE code=? AND created_at > ?
    """, (code, int(time.time()) - within_hours * 3600)).fetchall()
    return any(dedup_key(code, r["title"]) == k for r in rows)


def log_notification(level, code, title, entry_id="", status="queued", channel="wechat"):
    import time
    c = store.conn()
    c.execute("""INSERT INTO notification_log
                 (level,code,title,entry_id,channel,status,created_at)
                 VALUES(?,?,?,?,?,?,?)""",
              (level, code, title, entry_id, channel, status, int(time.time())))
    c.commit()
    return c.execute("SELECT last_insert_rowid() id").fetchone()["id"]


def mark_sent(nid: int):
    import time
    c = store.conn()
    c.execute("UPDATE notification_log SET status='sent', sent_at=? WHERE id=?",
              (int(time.time()), nid))
    c.commit()


def mark_failed(nid: int):
    c = store.conn()
    c.execute("UPDATE notification_log SET status='failed' WHERE id=?", (nid,))
    c.commit()


def daily_quota_ok(limit_p1=10, limit_p2=5) -> tuple[bool, str]:
    """每日推送量控制"""
    import time
    c = store.conn()
    day_start = int(datetime.now().replace(hour=0, minute=0, second=0,
                                           microsecond=0).timestamp())
    # 配额按今日已发送计：queued 还没打扰用户，不应占额度（P1 闭环修正）
    p1 = c.execute("""SELECT COUNT(*) n FROM notification_log
                      WHERE level='p1' AND status='sent' AND sent_at>=?""",
                   (day_start,)).fetchone()["n"]
    p2 = c.execute("""SELECT COUNT(*) n FROM notification_log
                      WHERE level='p2' AND status='sent' AND sent_at>=?""",
                   (day_start,)).fetchone()["n"]
    if p1 >= limit_p1:
        return False, f"P1 今日已达上限（{p1}/{limit_p1}）"
    if p2 >= limit_p2:
        return False, f"P2 今日已达上限（{p2}/{limit_p2}）"
    return True, ""


def pending_by_level(level: str, limit: int = 20) -> list[dict]:
    """取待推送的通知"""
    c = store.conn()
    rows = c.execute("""SELECT * FROM notification_log
                        WHERE level=? AND status='queued'
                        ORDER BY created_at DESC LIMIT ?""",
                     (level, limit)).fetchall()
    return [dict(r) for r in rows]


def stats():
    c = store.conn()
    rows = c.execute("""SELECT level, status, COUNT(*) n FROM notification_log
                        GROUP BY level, status""").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["level"], {})[r["status"]] = r["n"]
    return out


# ---------------------------------------------------------------- 投递闭环（P1）
# 发送器可注入：deliver_pending(notifier=callable) 时 callable(text, level, items)
# 返回 True=成功；抛异常/返回 False=失败。默认走 webhook（企业微信/飞书/Telegram），
# 配置为空时安全跳过、通知保持 queued，不报错、不标 failed。

def channels_from_config(cfg=None):
    """从配置读已启用的推送渠道。密钥只在这里用，绝不进日志/返回值。"""
    cfg = cfg or config
    out = []
    if getattr(cfg, "WECHAT_WEBHOOK", ""):
        out.append({"type": "wechat", "url": cfg.WECHAT_WEBHOOK})
    if getattr(cfg, "FEISHU_WEBHOOK", ""):
        out.append({"type": "feishu", "url": cfg.FEISHU_WEBHOOK})
    tg = getattr(cfg, "TELEGRAM", ("", "")) or ("", "")
    if len(tg) >= 2 and tg[0] and tg[1]:
        out.append({"type": "telegram", "token": tg[0], "chat_id": tg[1]})
    return out


def _payload(channel_type, text, chat_id=None):
    if channel_type == "wechat":
        return {"msgtype": "text", "text": {"content": text}}
    if channel_type == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if channel_type == "telegram":
        return {"chat_id": chat_id, "text": text}
    return {"text": text}


def _channel_url(ch):
    if ch["type"] == "telegram":
        return f"https://api.telegram.org/bot{ch['token']}/sendMessage"
    return ch["url"]


def send_text(text, channels=None, http_post=None, timeout=10):
    """
    向所有已配置渠道发一条文本。返回 [{channel, ok, error}]；
    无渠道返回 []（调用方据此保持 queued）。
    http_post(url, json=..., timeout=...) 可注入（测试 mock），
    需返回带 status_code 的对象或直接抛异常。
    """
    chans = channels if channels is not None else channels_from_config()
    if not chans:
        return []
    if http_post is None:
        import requests
        http_post = requests.post
    results = []
    for ch in chans:
        try:
            r = http_post(_channel_url(ch),
                          json=_payload(ch["type"], text, ch.get("chat_id")),
                          timeout=timeout)
            code = getattr(r, "status_code", 200)
            ok = 200 <= int(code) < 300
            results.append({"channel": ch["type"], "ok": ok,
                            "error": "" if ok else f"HTTP {code}"})
        except Exception as e:  # noqa: BLE001 单渠道失败不影响其他渠道
            results.append({"channel": ch["type"], "ok": False,
                            "error": str(e)[:200]})
    return results


def enqueue(level, code, title, entry_id=""):
    """
    入队（72h 去重）。p3 只记 skipped 不推送；重复返回 None。
    返回 notification_log id。
    """
    if already_notified(code, title):
        return None
    status = "queued" if level in ("p1", "p2") else "skipped"
    return log_notification(level, code, title, entry_id, status=status)


def _fmt_item(n):
    return f"[{n.get('code', '')}] {n.get('title', '')}"


def deliver_pending(notifier=None, channels=None, http_post=None,
                    limit_p1=10, limit_p2=5):
    """
    投递闭环：P1 逐条立即发，P2 合并一条汇总发，P3 永不发。
    配额按今日已发送计（daily_quota_ok）；超限的保持 queued 等明天。
    无渠道且未注入 notifier：全部保持 queued，返回 skipped_no_channel。
    返回 {sent, failed, skipped_no_channel, quota_blocked, detail}
    """
    chans = channels if channels is not None else channels_from_config()
    if notifier is None and not chans:
        pending = len(pending_by_level("p1")) + len(pending_by_level("p2"))
        return {"sent": 0, "failed": 0, "skipped_no_channel": pending,
                "quota_blocked": 0, "detail": "未配置推送渠道，保持 queued"}

    def _send(text, level, items):
        if notifier is not None:
            return bool(notifier(text, level, items))
        res = send_text(text, channels=chans, http_post=http_post)
        return bool(res) and all(r["ok"] for r in res)

    sent = failed = quota_blocked = 0
    # P1 逐条
    for n in pending_by_level("p1", limit=100):
        ok_quota, _ = daily_quota_ok(limit_p1, limit_p2)
        if not ok_quota:
            quota_blocked += 1
            continue
        try:
            ok = _send(f"🚨[P1] {_fmt_item(n)}", "p1", [n])
        except Exception:
            ok = False
        if ok:
            mark_sent(n["id"])
            sent += 1
        else:
            mark_failed(n["id"])
            failed += 1
    # P2 汇总一条
    p2 = pending_by_level("p2", limit=100)
    if p2:
        ok_quota, _ = daily_quota_ok(limit_p1, limit_p2)
        if not ok_quota:
            quota_blocked += len(p2)
        else:
            text = "📌[P2 汇总]\n" + "\n".join(_fmt_item(n) for n in p2)
            try:
                ok = _send(text, "p2", p2)
            except Exception:
                ok = False
            for n in p2:
                if ok:
                    mark_sent(n["id"])
                    sent += 1
                else:
                    mark_failed(n["id"])
                    failed += 1
    return {"sent": sent, "failed": failed, "skipped_no_channel": 0,
            "quota_blocked": quota_blocked, "detail": ""}
