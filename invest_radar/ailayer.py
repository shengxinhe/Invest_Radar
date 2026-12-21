# -*- coding: utf-8 -*-
"""AI 层（第四阶段）：事件聚类 + thesis 评分 + 复盘统计。

全部纯本地算法：不调用 LLM、不依赖付费 embedding、离线可用、可解释。
- 事件聚类：标题归一化 + 字符 bigram Jaccard/包含度相似度 + 并查集，
  同一事件多源报道合并为一簇（视图层，不删原始条目）。
- Thesis 评分：规则 + 情感词典 + 关注关键词相关性，命中词记录在案；
  已有 AI 解读结论（thesis_impact）时融合调整。无 thesis 返回 None。
- 复盘统计：从研究记录/报告/thesis 历史/AI 解读提取带日期判断，
  结合日 K 计算后续 N 个交易日涨跌与命中率；样本不足明确标注。
"""
import hashlib
import re
import time

# ---------------------------------------------------------------- 来源与可信度

_OFFICIAL = ("国务院", "证监会", "上交所", "深交所", "北交所", "巨潮",
             "交易所", "政策", "公告", "互动易", "e互动", "央行", "统计局")
_MAINSTREAM = ("东财", "东方财富", "华尔街见闻", "金十", "新浪", "腾讯",
               "财联社", "证券时报", "上海证券报", "中国证券报", "研报")
_COMMUNITY = ("雪球", "股吧", "社区", "论坛")

_TYPE_SOURCE = {
    "notice": "巨潮公告",
    "qa": "互动易",
    "news": "个股新闻",
    "report": "东财研报",
    "event": "东财事件",
    "market": "快讯",
}

_PREFIX_RE = re.compile(r"^\[([^\]]{1,40})\]\s*")


def source_labels(entry):
    """从词条解析来源列表：标题 [来源] / [政策·来源] / [研报机构] 前缀优先，
    无前缀按 type 推断。返回去重后的来源名列表。"""
    title = entry.get("title") or ""
    m = _PREFIX_RE.match(title)
    if m:
        raw = m.group(1).strip()
        if raw.startswith("政策·"):
            return [raw.split("·", 1)[1] or "政策"]
        parts = [p.strip() for p in raw.split("/") if p.strip()]
        # 研报标题前缀是机构名（如 [中信证券]），也算来源
        if parts:
            return parts
    return [_TYPE_SOURCE.get(entry.get("type"), "其他")]


def credibility_of(labels):
    """来源可信度：官方 3 > 主流媒体 2 > 社区/其他 1。取最高一档。"""
    best = 1
    for lab in labels or []:
        if any(k in lab for k in _OFFICIAL):
            best = max(best, 3)
        elif any(k in lab for k in _MAINSTREAM):
            best = max(best, 2)
        elif any(k in lab for k in _COMMUNITY):
            best = max(best, 1)
    return best


_CRED_LABEL = {3: "high", 2: "medium", 1: "low"}


# ---------------------------------------------------------------- 事件聚类

_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def normalize_title(title):
    """标题归一化：去来源前缀、标点、空白，转小写。"""
    t = _PREFIX_RE.sub("", title or "")
    t = _PUNCT_RE.sub("", t)
    return t.lower()


def _bigrams(s):
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def title_similarity(a, b):
    """字符 bigram Jaccard 与包含度的较大值（0~1）。"""
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ga, gb = _bigrams(na), _bigrams(nb)
    if not ga or not gb:
        return 0.0
    inter = len(ga & gb)
    jaccard = inter / len(ga | gb)
    containment = inter / min(len(ga), len(gb))
    return max(jaccard, containment * 0.9)


def cluster_entries(entries, threshold=0.55, window_hours=72):
    """同一事件多源报道聚类（并查集）。

    约束：只在同一 code 内聚类（MARKET 快讯自成一组）；
    发布时间相差超过 window_hours 不合并，避免把旧闻和新进展粘一起。
    返回簇列表：[{cluster_id, representative_id, entry_ids, size,
    source_count, sources, credibility, credibility_label, latest_at}]
    代表条目 = 可信度最高者（同档取最早发布，保留首发口径）。
    """
    n = len(entries)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    window = window_hours * 3600
    for i in range(n):
        ei = entries[i]
        for j in range(i + 1, n):
            ej = entries[j]
            if ei.get("code") != ej.get("code"):
                continue
            ti, tj = ei.get("published_at") or 0, ej.get("published_at") or 0
            if ti and tj and abs(ti - tj) > window:
                continue
            if title_similarity(ei.get("title"), ej.get("title")) >= threshold:
                union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    clusters = []
    for idxs in groups.values():
        members = [entries[i] for i in idxs]
        sources = []
        for e in members:
            for s in source_labels(e):
                if s not in sources:
                    sources.append(s)
        cred = credibility_of(sources)

        def rep_key(e):
            return (-credibility_of(source_labels(e)),
                    e.get("published_at") or 0,
                    -(len(e.get("content") or "")))

        rep = sorted(members, key=rep_key)[0]
        ids = sorted(e["id"] for e in members)
        cid = hashlib.sha1("|".join(ids).encode("utf-8")).hexdigest()[:16]
        clusters.append({
            "cluster_id": cid,
            "representative_id": rep["id"],
            "entry_ids": ids,
            "size": len(members),
            "source_count": len(sources),
            "sources": sources,
            "credibility": cred,
            "credibility_label": _CRED_LABEL[cred],
            "latest_at": max((e.get("published_at") or 0) for e in members),
        })
    clusters.sort(key=lambda c: -c["latest_at"])
    return clusters


def annotate_clusters(entries, threshold=0.55, window_hours=72):
    """给每条词条附加 cluster 字段（副本，不改原 dict）：
    {cluster_id, cluster_size, source_count, sources, credibility,
     credibility_label, is_representative}"""
    clusters = cluster_entries(entries, threshold, window_hours)
    by_id = {}
    for c in clusters:
        for eid in c["entry_ids"]:
            by_id[eid] = c
    out = []
    for e in entries:
        c = by_id.get(e["id"])
        item = dict(e)
        if c:
            item["cluster"] = {
                "cluster_id": c["cluster_id"],
                "cluster_size": c["size"],
                "source_count": c["source_count"],
                "sources": c["sources"],
                "credibility": c["credibility"],
                "credibility_label": c["credibility_label"],
                "is_representative": e["id"] == c["representative_id"],
            }
        out.append(item)
    return out


# ---------------------------------------------------------------- Thesis 评分

POS_WORDS = ["增持", "回购", "中标", "订单", "涨价", "提价", "扩产", "投产",
             "预增", "扭亏", "分红", "战略合作", "并购", "重组", "供不应求",
             "突破", "增长", "新高", "获批", "批复", "核准", "签订", "重大合同",
             "收购", "业绩快报", "超预期", "上调", "买入", "推荐"]
NEG_WORDS = ["减持", "质押", "问询", "立案", "处罚", "警示函", "诉讼", "仲裁",
             "停产", "事故", "爆炸", "泄漏", "召回", "商誉减值", "计提", "下修",
             "亏损", "预减", "预亏", "退市", "违规", "担保", "债务", "冻结",
             "辞职", "解聘", "终止", "失败", "延期", "不及预期", "下调", "卖出",
             "风险提示", "关注函", "非标", "保留意见"]

# AI 解读 thesis_impact 文本里的方向词（融合用）
_AI_POS = ["支持", "强化", "印证", "利好", "积极", "验证"]
_AI_NEG = ["削弱", "反驳", "利空", "消极", "证伪", "冲击"]


def _hits(text, words):
    return [w for w in words if w in text]


def thesis_score(entry, watch, ai_impact=""):
    """一条信息对该股 thesis 的支持/反驳强度（-100 ~ +100）。

    构成（可解释，全部记录在返回的 explain 里）：
    - 相关性：命中关注关键词/tags/股票名越多，权重越高；
    - 方向：利好/利空词典命中差 + 词条 level（risk/positive）；
    - AI 融合：已有解读 thesis_impact 含方向词时 ±15。
    无 thesis（或无 watch）返回 None，不报错。
    """
    if not watch or not (watch.get("thesis") or "").strip():
        return None
    blob = f"{entry.get('title') or ''} {entry.get('content') or ''}"
    kws = list(dict.fromkeys(
        [k for k in (watch.get("keywords") or []) + (watch.get("tags") or [])
         if k and len(k) >= 2]))
    kw_hits = _hits(blob, kws)
    name_hit = bool(watch.get("name")) and watch["name"] in blob
    relevance = min(1.0, 0.35 * len(kw_hits) + (0.3 if name_hit else 0.0)
                    + (0.2 if entry.get("code") == watch.get("code") else 0.0))

    pos = _hits(blob, POS_WORDS)
    neg = _hits(blob, NEG_WORDS)
    direction = len(pos) - len(neg)
    level = entry.get("level")
    if level == "positive":
        direction += 1
    elif level == "risk":
        direction -= 1

    rules = []
    if kw_hits:
        rules.append(f"命中关注词:{'/'.join(kw_hits)}")
    if name_hit:
        rules.append("命中股票名")
    if pos:
        rules.append(f"利好词:{'/'.join(pos)}")
    if neg:
        rules.append(f"利空词:{'/'.join(neg)}")
    if level in ("positive", "risk"):
        rules.append(f"词条分级:{level}")

    # 方向强度封顶 ±3 档，再乘相关性（相关性为 0 时给弱信号 0.2，避免全零）
    strength = max(-3, min(3, direction)) / 3.0
    score = strength * (0.2 + 0.8 * relevance) * 100

    ai_adj = 0
    if ai_impact:
        if _hits(ai_impact, _AI_POS) and not _hits(ai_impact, _AI_NEG):
            ai_adj = 15
        elif _hits(ai_impact, _AI_NEG) and not _hits(ai_impact, _AI_POS):
            ai_adj = -15
        if ai_adj:
            rules.append(f"AI解读融合:{ai_adj:+d}")
    score = max(-100.0, min(100.0, score + ai_adj))
    score = round(score, 1)

    label = "support" if score >= 20 else ("refute" if score <= -20 else "neutral")
    return {
        "score": score,
        "label": label,
        "relevance": round(relevance, 2),
        "kw_hits": kw_hits,
        "pos_hits": pos,
        "neg_hits": neg,
        "ai_adjust": ai_adj,
        "explain": "；".join(rules) if rules else "无命中，弱信号",
    }


# ---------------------------------------------------------------- 复盘统计

_BULL_WORDS = ["看多", "增持", "买入", "加仓", "支持", "强化", "利好", "积极",
               "低估", "机会", "拐点向上", "超预期", "推荐"]
_BEAR_WORDS = ["看空", "减持", "卖出", "清仓", "削弱", "反驳", "利空", "消极",
               "高估", "风险", "证伪", "不及预期", "回避"]


def judgment_direction(text):
    """判断文本方向：bull / bear / neutral（词典命中差）。"""
    blob = text or ""
    b = len(_hits(blob, _BULL_WORDS))
    s = len(_hits(blob, _BEAR_WORDS))
    if b > s:
        return "bull"
    if s > b:
        return "bear"
    return "neutral"


def _forward_return(bars, ts, horizon):
    """判断时点 ts 后第 horizon 个交易日相对基准收盘的涨跌幅（%）。

    基准 = ts 当日或之前最后一根日 K 收盘；目标 = 基准后第 horizon 根。
    K 线不足返回 None（不编造）。bars 需按 ts 升序。"""
    if not bars:
        return None
    base_idx = None
    for i, b in enumerate(bars):
        if b["ts"] <= ts:
            base_idx = i
        else:
            break
    if base_idx is None:
        return None
    tgt = base_idx + horizon
    if tgt >= len(bars):
        return None
    base, target = bars[base_idx].get("c"), bars[tgt].get("c")
    if not base or not target:
        return None
    return round((target / base - 1) * 100, 2)


def collect_judgments(store, code="", period="", uid=None):
    """从研究记录/报告/thesis 历史/AI 解读提取带日期的判断。

    返回 [{source, code, ts, title, direction}]；period 为 'YYYY-MM' 时
    只取该月。文本正文不外泄到统计结果，只保留标题与方向。"""
    c = store.conn()
    uid = store._uid(uid)
    start_ts = end_ts = None
    if period:
        start_ts, end_ts = store.monthly_window(period)

    def in_window(ts):
        if start_ts is None:
            return True
        return ts is not None and start_ts <= ts < end_ts

    out = []
    # 研究记录
    sql = "SELECT code,title,content,created_at FROM research_record WHERE user_id=?"
    args = [uid]
    if code:
        sql += " AND code=?"
        args.append(code)
    for r in c.execute(sql, args).fetchall():
        if in_window(r["created_at"]):
            out.append({"source": "research", "code": r["code"],
                        "ts": r["created_at"], "title": r["title"],
                        "direction": judgment_direction(
                            f"{r['title']} {r['content'] or ''}")})
    # 研究报告（晨报/辩论/月报等，code 可为空则跳过无标的）
    sql = ("SELECT code,title,content,created_at FROM research_report "
           "WHERE user_id=? AND code!=''")
    args = [uid]
    if code:
        sql += " AND code=?"
        args.append(code)
    for r in c.execute(sql, args).fetchall():
        if in_window(r["created_at"]):
            out.append({"source": "report", "code": r["code"],
                        "ts": r["created_at"], "title": r["title"],
                        "direction": judgment_direction(
                            f"{r['title']} {r['content'] or ''}")})
    # thesis 历史（新 thesis 文本即当时判断）
    sql = ("SELECT code,thesis_new,changed_at FROM thesis_history "
           "WHERE user_id=?")
    args = [uid]
    if code:
        sql += " AND code=?"
        args.append(code)
    for r in c.execute(sql, args).fetchall():
        if in_window(r["changed_at"]):
            out.append({"source": "thesis", "code": r["code"],
                        "ts": r["changed_at"], "title": "thesis 更新",
                        "direction": judgment_direction(r["thesis_new"] or "")})
    # AI 解读（thesis_impact 方向）
    sql = ("""SELECT e.code AS code, e.title AS title, a.thesis_impact AS ti,
                     a.created_at AS created_at
              FROM entry_ai a JOIN entry e ON e.id=a.entry_id
              WHERE a.user_id=? AND e.code!='MARKET'""")
    args = [uid]
    if code:
        sql += " AND e.code=?"
        args.append(code)
    for r in c.execute(sql, args).fetchall():
        if in_window(r["created_at"]):
            out.append({"source": "ai", "code": r["code"],
                        "ts": r["created_at"], "title": r["title"],
                        "direction": judgment_direction(r["ti"] or "")})
    out.sort(key=lambda x: x["ts"] or 0)
    return out


def review_stats(store, code="", period="", horizons=(5, 20), uid=None):
    """复盘统计：当时判断 vs 后续走势。

    命中 = bull 且后续涨 / bear 且后续跌；neutral 不计入命中率但计样本。
    K 线不足的判断在对应 horizon 标 None 并排除出该 horizon 统计。
    返回 {samples, directional, horizons:{h:{n, hits, hit_rate, avg_ret}},
          by_source, judgments:[...含各 horizon 涨跌], note}"""
    judgments = collect_judgments(store, code=code, period=period, uid=uid)
    bars_cache = {}
    for j in judgments:
        if j["code"] not in bars_cache:
            bars_cache[j["code"]] = store.load_kline(j["code"], "day", limit=1000)
        bars = bars_cache[j["code"]]
        j["returns"] = {str(h): _forward_return(bars, j["ts"], h)
                        for h in horizons}
        j["date"] = time.strftime("%Y-%m-%d", time.localtime(j["ts"])) \
            if j["ts"] else ""

    directional = [j for j in judgments if j["direction"] in ("bull", "bear")]
    horizon_stats = {}
    for h in horizons:
        rows = [j for j in directional
                if j["returns"].get(str(h)) is not None]
        hits = sum(1 for j in rows
                   if (j["direction"] == "bull" and j["returns"][str(h)] > 0)
                   or (j["direction"] == "bear" and j["returns"][str(h)] < 0))
        # 平均收益按方向对齐：bear 判断取 -涨跌（判断对了为正）
        aligned = [(j["returns"][str(h)] if j["direction"] == "bull"
                    else -j["returns"][str(h)]) for j in rows]
        horizon_stats[str(h)] = {
            "n": len(rows),
            "hits": hits,
            "hit_rate": round(hits / len(rows) * 100, 1) if rows else None,
            "avg_aligned_ret": round(sum(aligned) / len(aligned), 2)
            if aligned else None,
        }

    by_source = {}
    for j in judgments:
        by_source[j["source"]] = by_source.get(j["source"], 0) + 1

    note = ""
    if not judgments:
        note = "样本为 0：该范围无研究记录/报告/thesis 变更/AI 解读，无法统计。"
    elif not directional:
        note = f"样本 {len(judgments)} 条但无明确方向判断，命中率不计算。"
    elif all(v["n"] == 0 for v in horizon_stats.values()):
        note = "有方向判断但 K 线数据不足以计算后续涨跌，命中率不计算。"

    return {
        "code": code,
        "period": period,
        "samples": len(judgments),
        "directional": len(directional),
        "horizons": horizon_stats,
        "by_source": by_source,
        "judgments": judgments,
        "note": note,
    }
