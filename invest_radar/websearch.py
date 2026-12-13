# -*- coding: utf-8 -*-
"""
网络检索层 —— 基于 fetcher 的会话与新闻接口，提供关键词检索能力。

对外函数：
  - em_news_search(q, days=7, limit=10)  东财快讯/个股新闻 + 巨潮公告全文检索
  - cninfo_fulltext_search(q, days=7, limit=30)  仅巨潮公告全文检索
"""
import re
from datetime import datetime, timedelta

from .fetcher import sess_post, sess_get, em_get, get_news, _log


def _safe_log(msg):
    try:
        _log(msg)
    except Exception:
        try:
            print(msg)
        except Exception:
            pass


def _norm_date(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    s = str(v).strip()
    if not s:
        return ""
    s = s.replace("T", " ").replace("/", "-")
    return s


def _extract_code(q):
    if not q:
        return None
    m = re.search(r"\b(\d{6})\b", str(q))
    if m:
        return m.group(1)
    return None


def _lookup_sec_name(code):
    if not code:
        return ""
    try:
        from . import store
        for attr in ("get_sec_name", "lookup_sec_name", "get_name_by_code"):
            fn = getattr(store, attr, None)
            if callable(fn):
                try:
                    name = fn(code)
                    if name:
                        return str(name)
                except Exception as e:
                    _safe_log(f"[websearch] store.{attr} failed: {e}")
        data = getattr(store, "SEC_NAME_MAP", None) or getattr(store, "sec_name_map", None)
        if isinstance(data, dict) and code in data:
            return str(data[code])
    except Exception as e:
        _safe_log(f"[websearch] lookup_sec_name failed: {e}")
    return ""


def _match_keyword(text, q):
    if not text or not q:
        return False
    t = str(text)
    qs = str(q).strip()
    if not qs:
        return False
    if qs in t:
        return True
    for token in re.split(r"[\s,，;；/|]+", qs):
        token = token.strip()
        if token and token in t:
            return True
    return False


def _to_item(source, title, date, sec_name, url, snippet):
    return {
        "source": source or "",
        "title": title or "",
        "date": _norm_date(date),
        "sec_name": sec_name or "",
        "url": url or "",
        "snippet": snippet or "",
    }


def _news_item_to_item(it, source, default_name=""):
    title = it.get("title") or it.get("digest") or it.get("content") or ""
    snippet = it.get("summary") or it.get("digest") or it.get("content") or ""
    date = it.get("time") or it.get("date") or it.get("showtime") or it.get("ctime") or ""
    url = it.get("url") or it.get("link") or ""
    sec_name = it.get("sec_name") or it.get("stock_name") or it.get("name") or default_name or ""
    return _to_item(source, title, date, sec_name, url, snippet)


def _within_days(date_str, days):
    if not date_str:
        return True
    try:
        s = str(date_str).strip().replace("/", "-").replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y%m%d%H%M%S", "%Y%m%d"):
            try:
                dt = datetime.strptime(s[:len(fmt) + 2].strip(), fmt)
                return dt >= datetime.now() - timedelta(days=days)
            except Exception:
                continue
    except Exception as e:
        _safe_log(f"[websearch] _within_days parse failed: {e}")
    return True


def _dedup(items):
    seen = set()
    out = []
    for it in items:
        key = (it.get("title", ""), it.get("url", ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def _cninfo_fulltext_post(payload, timeout=15):
    """巨潮全文检索 POST 请求（复用 fetcher.sess_post）。"""
    url = "http://www.cninfo.com.cn/new/fulltextSearch/full"
    headers = {
        "Referer": "http://www.cninfo.com.cn/",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        r = sess_post(url, data=payload, headers=headers, timeout=timeout)
        return r.json()
    except Exception as e:
        _safe_log(f"[websearch] cninfo fulltext post failed: {e}")
        raise


def _fetch_cninfo_fulltext(q, days=7, limit=30):
    items = []
    q = (q or "").strip()
    if not q:
        return items
    end = datetime.now()
    start = end - timedelta(days=int(days or 7))
    # 坑（2026-12 实测）：该端点一旦带 sdate/edate，即使 isfulltext=true 也直接
    # 返回 total=0（铜价：带 sdate=0 / 不带 sdate=10460）；seDate 参数被忽略。
    # 所以服务端不传日期，时间窗一律本地过滤。
    payload = {
        "searchkey": q,
        "isfulltext": "true",
        "sortName": "pubdate",
        "sortType": "desc",
        "pageNum": "1",
        "pageSize": str(min(int(limit or 30) * 3, 100)),
    }
    try:
        js = _cninfo_fulltext_post(payload)
    except Exception as e:
        _safe_log(f"[websearch] cninfo fulltext failed: {e}")
        return items
    if not isinstance(js, dict):
        return items
    rows = js.get("announcements") or js.get("data") or js.get("results") or []
    if not isinstance(rows, (list, tuple)):
        return items
    for it in rows:
        if not isinstance(it, dict):
            continue
        title = it.get("announcementTitle") or it.get("title") or ""
        title = re.sub(r"<[^>]+>", "", str(title)).strip()
        if not title:
            continue
        date = it.get("announcementTime") or it.get("pubdate") or it.get("date") or ""
        if isinstance(date, (int, float)):
            try:
                v = float(date)
                if v > 1e12:
                    v = v / 1000.0
                date = datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                date = ""
        # 本地时间窗过滤（服务端不能用 sdate/edate，见上）
        if date:
            try:
                if datetime.strptime(str(date)[:19], "%Y-%m-%d %H:%M:%S") < start:
                    continue
            except Exception:
                pass
        adj = it.get("adjunctUrl") or ""
        url = f"http://static.cninfo.com.cn/{adj}" if adj else (it.get("url") or "")
        sec_name = it.get("secName") or it.get("sec_name") or it.get("stockName") or ""
        snippet = it.get("content") or it.get("summary") or ""
        snippet = re.sub(r"<[^>]+>", "", str(snippet)).strip()
        items.append(_to_item("cninfo_fulltext", title, date, sec_name, url, snippet))
    return items


def cninfo_fulltext_search(q, days=7, limit=30):
    """巨潮公告全文检索（对外接口）。"""
    try:
        return _fetch_cninfo_fulltext(q, days=days, limit=limit)
    except Exception as e:
        _safe_log(f"[websearch] cninfo_fulltext_search failed: {e}")
        return []


def _collect_news(q, code, name, days):
    """
    调用 fetcher.get_news 获取 (stock_news, market_news) 二元组。
    - 若 q 含 6 位代码，则传入该代码同时提取个股新闻；
    - 否则仅取市场快讯（get_news('', name=query)）。
    """
    stock_news = []
    market_news = []

    if code:
        try:
            res = get_news(code, days=days, name=name or None)
            if isinstance(res, (list, tuple)) and len(res) >= 2:
                sn, mn = res[0], res[1]
                if isinstance(sn, (list, tuple)):
                    stock_news = list(sn)
                if isinstance(mn, (list, tuple)):
                    market_news = list(mn)
        except Exception as e:
            _safe_log(f"[websearch] get_news(code={code}) failed: {e}")

    if not market_news:
        try:
            res = get_news("", days=days, name=name or q or None)
            if isinstance(res, (list, tuple)) and len(res) >= 2:
                sn, mn = res[0], res[1]
                if not stock_news and isinstance(sn, (list, tuple)):
                    stock_news = list(sn)
                if isinstance(mn, (list, tuple)):
                    market_news = list(mn)
        except Exception as e:
            _safe_log(f"[websearch] get_news(market) failed: {e}")

    return stock_news, market_news


def em_news_search(q, days=7, limit=10):
    """
    关键词检索：东财快讯 + 个股新闻（若 q 含代码/股票名）+ 巨潮公告全文检索。

    参数：
      q     : 检索关键词（可含 6 位股票代码或股票名）
      days  : 时间窗口（天）
      limit : 返回条数上限
    """
    q = (q or "").strip()
    results = []

    code = _extract_code(q)
    name = ""
    if code:
        name = _lookup_sec_name(code)

    try:
        days = int(days) if days else 7
    except Exception:
        days = 7

    stock_news, market_news = _collect_news(q, code, name, days)

    # 市场快讯：按关键词过滤
    for it in market_news:
        if not isinstance(it, dict):
            continue
        text = " ".join([
            str(it.get("title", "")),
            str(it.get("summary", "")),
            str(it.get("source", "")),
        ])
        if not q or _match_keyword(text, q) or (code and code in text) or (name and name in text):
            results.append(_news_item_to_item(it, "eastmoney_flash", default_name=name))

    # 个股新闻：若 q 含代码/股票名，全部纳入（get_news 已按个股过滤）
    if code or name:
        for it in stock_news:
            if not isinstance(it, dict):
                continue
            text = " ".join([
                str(it.get("title", "")),
                str(it.get("summary", "")),
            ])
            if not q or _match_keyword(text, q) or (code and code in text) or (name and name in text):
                results.append(_news_item_to_item(it, "eastmoney_stock", default_name=name))

    # 巨潮公告全文检索
    if q:
        try:
            cninfo_items = _fetch_cninfo_fulltext(q, days=days, limit=max(limit or 10, 10) * 3)
            results.extend(cninfo_items)
        except Exception as e:
            _safe_log(f"[websearch] cninfo fulltext merge failed: {e}")

    results = [it for it in results if _within_days(it.get("date", ""), days)]
    results = _dedup(results)

    try:
        results.sort(key=lambda it: it.get("date", "") or "", reverse=True)
    except Exception as e:
        _safe_log(f"[websearch] sort failed: {e}")

    if limit is not None and limit >= 0:
        results = results[:limit]

    return results


# ---------------- 兼容层 ----------------
# server/routers/ai.py 与 market.py 仍按旧名 web_search(q, limit) 调用，
# 这里保留同名入口，内部转到 em_news_search，避免 ImportError 拖垮整个后端。

def web_search(q, limit=12):
    """统一检索入口：东财快讯 + 个股资讯 + 巨潮公告全文，按时间倒序去重。

    时间窗取 365 天：巨潮公告是回溯性资料，行业词（铜价/加工费）30 天内常常为 0，
    窗口太窄会让检索看起来"又是空的"。
    """
    try:
        return em_news_search(q, days=365, limit=limit)
    except Exception as e:
        _safe_log(f"[websearch] web_search failed: {e}")
        return []


def cninfo_fulltext(q, days=180, limit=10):
    """旧名兼容：watcher._fulltext_section 仍在用。"""
    return cninfo_fulltext_search(q, days=days, limit=limit)

