# -*- coding: utf-8 -*-
"""数据抓取层：腾讯行情 / 巨潮公告互动易 / 东财新闻研报。单源失败不影响整体。"""
import os
import re
import json
import time
import random
import datetime
import threading
import urllib.request
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

try:
    import pandas as pd
except Exception:
    pd = None

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None

warnings.filterwarnings("ignore")

try:
    from . import config
except Exception:
    config = None


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

_HEADERS = {"User-Agent": UA, "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
_EM_HEADERS = dict(_HEADERS)
_EM_HEADERS["Referer"] = "https://data.eastmoney.com/"
_QQ_HEADERS = dict(_HEADERS)
_QQ_HEADERS["Referer"] = "https://gu.qq.com/"
_CNINFO_HEADERS = dict(_HEADERS)
_CNINFO_HEADERS["Referer"] = "http://www.cninfo.com.cn/"

_LOG_LOCK = threading.Lock()


def _log(msg):
    debug = False
    try:
        debug = bool(getattr(config, "DEBUG", False))
    except Exception:
        debug = False
    if not debug:
        return
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _LOG_LOCK:
        print(f"[{ts}] {msg}")


def _now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _norm_time(val):
    """统一时间格式为 'YYYY-MM-DD HH:MM:SS'。"""
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        try:
            v = float(val)
            if v > 1e12:
                v = v / 1000.0
            if v > 1e9:
                return datetime.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return ""
    s = str(val).strip()
    if not s:
        return ""
    s = s.replace("/", "-").replace("T", " ")
    s = re.sub(r"\s+", " ", s)
    if re.fullmatch(r"\d{10}|\d{13}", s):
        try:
            v = float(s)
            if v > 1e12:
                v = v / 1000.0
            return datetime.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return ""
    patterns = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y-%m-%d %H:%M:%S.%f", "%Y年%m月%d日 %H:%M:%S",
                "%Y年%m月%d日 %H:%M", "%Y年%m月%d日",
                "%m-%d %H:%M:%S", "%m-%d %H:%M", "%H:%M:%S", "%H:%M"]
    for p in patterns:
        try:
            dt = datetime.datetime.strptime(s, p)
            if p.startswith("%m") or p.startswith("%H"):
                now = datetime.datetime.now()
                dt = dt.replace(year=now.year)
                if p.startswith("%H"):
                    dt = dt.replace(month=now.month, day=now.day)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})[ ]?(\d{1,2})?:?(\d{1,2})?:?(\d{1,2})?", s)
    if m:
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            h = int(m.group(4)) if m.group(4) else 0
            mi = int(m.group(5)) if m.group(5) else 0
            se = int(m.group(6)) if m.group(6) else 0
            return datetime.datetime(y, mo, d, h, mi, se).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    return s


def _strip_html(text):
    if not text:
        return ""
    s = str(text)
    if BeautifulSoup is not None:
        try:
            s = BeautifulSoup(s, "html.parser").get_text(" ")
        except Exception:
            s = re.sub(r"<[^>]+>", " ", s)
    else:
        s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _market_prefix(code):
    code = str(code).strip()
    if code.startswith(("6", "9")):
        return "SH"
    if code.startswith("8"):
        return "BJ"
    return "SZ"


def _market_prefix_lower(code):
    return _market_prefix(code).lower()


# 国内数据源走本地代理会 SSL 断连，默认直连；config.USE_PROXY=True 可开启
_BYPASS_PROXY = True
try:
    _BYPASS_PROXY = not getattr(config, "USE_PROXY", False)
except Exception:
    _BYPASS_PROXY = True


def _mk_session():
    s = requests.Session()
    s.headers.update(_HEADERS)
    if _BYPASS_PROXY:
        s.trust_env = False
        s.proxies = {"http": None, "https": None}
    return s


def _strip_proxy_env():
    if not _BYPASS_PROXY:
        return
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
              "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        os.environ.pop(k, None)


_strip_proxy_env()

_EM_LOCK = threading.Lock()
_EM_LAST = [0.0]
_EM_MIN_INTERVAL = 1.2

EM_SESSION = _mk_session()
_PLAIN = _mk_session()


def em_get(url, params=None, headers=None, timeout=15, retries=2, **kw):
    """东财串行限流请求。"""
    h = dict(_EM_HEADERS)
    if headers:
        h.update(headers)
    last_err = None
    for attempt in range(retries + 1):
        with _EM_LOCK:
            wait = _EM_MIN_INTERVAL - (time.time() - _EM_LAST[0])
            if wait > 0:
                time.sleep(wait + random.uniform(0.1, 0.4))
            _EM_LAST[0] = time.time()
        try:
            r = EM_SESSION.get(url, params=params, headers=h, timeout=timeout, **kw)
            r.raise_for_status()
            return r
        except Exception as e:
            last_err = e
            _log(f"em_get 失败({attempt + 1}/{retries + 1}) {url}: {e}")
            time.sleep(0.5 + random.random() * 0.5)
    if last_err:
        raise last_err
    raise RuntimeError("em_get 未知错误")


def sess_get(url, params=None, headers=None, timeout=15, retries=1, **kw):
    """通用直连 GET（忽略系统代理）。"""
    h = dict(_HEADERS)
    if headers:
        h.update(headers)
    if _BYPASS_PROXY:
        kw.setdefault("proxies", {"http": None, "https": None})
    last_err = None
    for attempt in range(retries + 1):
        try:
            r = _PLAIN.get(url, params=params, headers=h, timeout=timeout, **kw)
            r.raise_for_status()
            return r
        except Exception as e:
            last_err = e
            _log(f"sess_get 失败({attempt + 1}/{retries + 1}) {url}: {e}")
            time.sleep(0.4 + random.random() * 0.4)
    if last_err:
        raise last_err
    raise RuntimeError("sess_get 未知错误")


def sess_post(url, data=None, params=None, headers=None, timeout=15, retries=1, **kw):
    """通用直连 POST（忽略系统代理）。"""
    h = dict(_HEADERS)
    if headers:
        h.update(headers)
    if _BYPASS_PROXY:
        kw.setdefault("proxies", {"http": None, "https": None})
    last_err = None
    for attempt in range(retries + 1):
        try:
            r = _PLAIN.post(url, data=data, params=params, headers=h, timeout=timeout, **kw)
            r.raise_for_status()
            return r
        except Exception as e:
            last_err = e
            _log(f"sess_post 失败({attempt + 1}/{retries + 1}) {url}: {e}")
            time.sleep(0.4 + random.random() * 0.4)
    if last_err:
        raise last_err
    raise RuntimeError("sess_post 未知错误")


DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def em_datacenter(report_name, columns="ALL", filter_str="", page_size=50,
                  sort_columns="", sort_types="-1"):
    params = {
        "reportName": report_name, "columns": columns, "filter": filter_str,
        "pageNumber": "1", "pageSize": str(page_size),
        "sortColumns": sort_columns, "sortTypes": sort_types,
        "source": "WEB", "client": "WEB",
    }
    try:
        r = em_get(DATACENTER_URL, params=params)
        d = r.json()
        if d.get("result") and d["result"].get("data"):
            return d["result"]["data"]
    except Exception as e:
        _log(f"em_datacenter 失败 {report_name}: {e}")
    return []


# ---------------- 市场快讯（东财 345 + 347） ----------------

def _fetch_em_news_column(column, page_size=50):
    url = "https://np-listapi.eastmoney.com/comm/web/getNewsByColumns"
    params = {
        "client": "web", "biz": "web_news_col", "column": str(column),
        "order": "1", "needInteractData": "0", "page_index": "1",
        "page_size": str(page_size), "req_trace": str(int(time.time() * 1000)),
        "fields": "code,showTime,title,mediaName,summary,image,url,uniqueUrl",
    }
    r = em_get(url, params=params, headers={"Referer": "https://finance.eastmoney.com/"})
    data = r.json()
    items = []
    if not isinstance(data, dict):
        return items
    payload = data.get("data") or {}
    lst = payload.get("list") if isinstance(payload, dict) else None
    if not lst:
        return items
    for it in lst:
        if not isinstance(it, dict):
            continue
        title = _strip_html(it.get("title") or "")
        if not title:
            continue
        code = it.get("code") or it.get("uniqueUrl") or title
        summary = _strip_html(it.get("summary") or "")
        t = _norm_time(it.get("showTime") or it.get("date") or "")
        u = it.get("url") or it.get("uniqueUrl") or ""
        if u and u.startswith("//"):
            u = "https:" + u
        items.append({
            "title": title, "time": t, "summary": summary,
            "source": it.get("mediaName") or "东财快讯",
            "url": u, "code": str(code),
        })
    return items


def getNewsByColumns(columns=("345", "347"), page_size=50):
    """抓取多个栏目快讯，按 code 去重，时间倒序。"""
    all_items = []
    seen = set()
    for col in columns:
        try:
            items = _fetch_em_news_column(col, page_size=page_size)
        except Exception as e:
            _log(f"getNewsByColumns 栏目 {col} 失败: {e}")
            continue
        for it in items:
            key = it.get("code") or it.get("title")
            if key in seen:
                continue
            seen.add(key)
            all_items.append(it)
    all_items.sort(key=lambda x: x.get("time") or "", reverse=True)
    return all_items


def get_market_news(size=30):
    try:
        return getNewsByColumns(columns=("345", "347"), page_size=size)[:size]
    except Exception as e:
        _log(f"get_market_news 失败: {e}")
        return []


# ---------------- 个股新闻（东财 F10 PageAjax） ----------------

def _fetch_f10_news(code):
    """东财 F10 个股资讯，解析 gszx（兼容 list / dict 包裹列表）。"""
    prefix = _market_prefix(code)
    url = "https://emweb.securities.eastmoney.com/PC_HSF10/NewsBulletin/PageAjax"
    params = {"code": f"{prefix}{code}"}
    r = em_get(url, params=params,
               headers={"Referer": "https://emweb.securities.eastmoney.com/"})
    data = r.json()
    items = []
    if not isinstance(data, dict):
        return items
    raw = data.get("gszx")
    lst = []
    if isinstance(raw, list):
        lst = raw
    elif isinstance(raw, dict):
        inner = raw.get("data")
        if isinstance(inner, list):
            lst = inner
        elif isinstance(inner, dict):
            for k in ("list", "news", "items", "data"):
                v = inner.get(k)
                if isinstance(v, list):
                    lst = v
                    break
        if not lst:
            for k in ("list", "news", "items"):
                v = raw.get(k)
                if isinstance(v, list):
                    lst = v
                    break
    for it in lst:
        if not isinstance(it, dict):
            continue
        title = _strip_html(it.get("title") or "")
        if not title:
            continue
        summary = _strip_html(it.get("summary") or it.get("content") or "")
        t = _norm_time(it.get("showTime") or it.get("date") or it.get("time") or "")
        u = it.get("url") or ""
        if u and u.startswith("//"):
            u = "https:" + u
        if u and not str(u).startswith("http"):
            art = it.get("artCode") or it.get("code") or ""
            u = f"https://data.eastmoney.com/report/info/{art}.html" if art else ""
        items.append({
            "title": title, "time": t, "summary": summary,
            "source": it.get("mediaName") or "东财F10", "url": u,
        })
    return items


def _fetch_qq_news(code):
    """腾讯个股新闻（兜底）。"""
    prefix = _market_prefix_lower(code)
    url = "https://proxy.finance.qq.com/ifzqgtimg/appstock/news/info/search"
    params = {"page": "1", "symbol": f"{prefix}{code}"}
    r = sess_get(url, params=params, headers=_QQ_HEADERS)
    data = r.json()
    items = []
    if not isinstance(data, dict):
        return items
    payload = data.get("data") or {}
    lst = None
    if isinstance(payload, dict):
        lst = payload.get("list") or payload.get("news") or payload.get("data")
    elif isinstance(payload, list):
        lst = payload
    if not lst:
        return items
    for it in lst:
        if not isinstance(it, dict):
            continue
        title = _strip_html(it.get("title") or it.get("shortTitle") or "")
        if not title:
            continue
        summary = _strip_html(it.get("summary") or it.get("content") or it.get("digest") or "")
        t = _norm_time(it.get("time") or it.get("pub_time") or it.get("publish_time") or it.get("date") or "")
        u = it.get("url") or it.get("link") or ""
        if u and u.startswith("//"):
            u = "https:" + u
        items.append({"title": title, "time": t, "summary": summary,
                      "source": "腾讯财经", "url": u})
    return items


def _match_market_news(code, name, days, market=None):
    """从全市场快讯中按关键词匹配个股相关新闻。"""
    if market is None:
        try:
            market = getNewsByColumns()
        except Exception as e:
            _log(f"_match_market_news 获取市场快讯失败: {e}")
            return []
    keys = []
    if code:
        keys.append(str(code))
    if name:
        keys.append(str(name))
    try:
        from . import store
        w = store.get_watch(code)
        if w:
            for a in (list(w.get("tags") or []) + [w.get("name") or ""]):
                if a and len(str(a)) >= 2:
                    keys.append(str(a))
    except Exception:
        pass
    keys = [k for k in dict.fromkeys(keys) if k and len(k) >= 2]
    if not keys:
        return []
    cutoff = None
    if days:
        try:
            cutoff = (datetime.datetime.now() - datetime.timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    out = []
    for it in market:
        text = (it.get("title") or "") + " " + (it.get("summary") or "")
        if not any(k and k in text for k in keys):
            continue
        if cutoff and it.get("time") and it["time"] < cutoff:
            continue
        out.append({
            "title": it.get("title") or "", "time": it.get("time") or "",
            "summary": it.get("summary") or "",
            "source": it.get("source") or "东财快讯", "url": it.get("url") or "",
        })
    return out


def get_news(code, days=None, name=None):
    """返回 (stock_news, market_news)。stock = F10 gszx + 快讯关键词命中，按标题去重。"""
    code = str(code).strip()
    try:
        days = int(days) if days else int(getattr(config, "NEWS_DAYS", 7) or 7)
    except Exception:
        days = 7

    market_news = []
    try:
        market_news = getNewsByColumns(columns=("345", "347"), page_size=50)
    except Exception as e:
        _log(f"get_news 市场快讯抓取失败: {e}")

    collected = []
    try:
        collected.extend(_fetch_f10_news(code))
    except Exception as e:
        _log(f"get_news F10 抓取失败 {code}: {e}")
    try:
        collected.extend(_match_market_news(code, name, days, market=market_news))
    except Exception as e:
        _log(f"get_news 市场快讯匹配失败: {e}")

    seen = set()
    stock_news = []
    for it in collected:
        title = (it.get("title") or "").strip()
        if not title or title in seen:
            continue
        seen.add(title)
        it["title"] = title
        it["time"] = _norm_time(it.get("time") or "")
        it["summary"] = it.get("summary") or ""
        it["source"] = it.get("source") or ""
        it["url"] = it.get("url") or ""
        stock_news.append(it)

    if days:
        try:
            cutoff = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
            stock_news = [x for x in stock_news if not x.get("time") or x["time"] >= cutoff]
        except Exception:
            pass

    stock_news.sort(key=lambda x: x.get("time") or "", reverse=True)
    return stock_news, market_news


# ---------------- 巨潮公告 ----------------

_cninfo_orgid_cache = {}


def _cninfo_orgid(code):
    code = str(code).strip()
    if code in _cninfo_orgid_cache:
        return _cninfo_orgid_cache[code]
    try:
        r = sess_get("http://www.cninfo.com.cn/new/data/szse_stock.json",
                     headers={"User-Agent": UA}, timeout=15)
        for it in r.json().get("stockList", []):
            if str(it.get("code")) == code:
                org = it.get("orgId")
                _cninfo_orgid_cache[code] = org
                return org
    except Exception as e:
        _log(f"_cninfo_orgid 查询失败 {code}: {e}")
    org = f"gssx0{code}"
    _cninfo_orgid_cache[code] = org
    return org


def get_notices(code, days=None):
    """巨潮公告全文检索（hisAnnouncement/query）。"""
    code = str(code).strip()
    try:
        days = int(days) if days else int(getattr(config, "NOTICE_DAYS", 30) or 30)
    except Exception:
        days = 30
    start = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    end = datetime.datetime.now().strftime("%Y-%m-%d")
    org = _cninfo_orgid(code)

    url = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
    data = {
        "pageNum": "1", "pageSize": "50",
        "column": "szse", "tabName": "fulltext",
        "plate": "", "stock": f"{code},{org}",
        "searchkey": "", "secdate": "", "tdate": "",
        "type": "", "category": "",
        "trade": "", "seDate": f"{start}~{end}",
        "sortName": "", "sortType": "", "isHLtitle": "true",
    }
    try:
        r = sess_post(url, data=data,
                      headers={"User-Agent": UA,
                               "Referer": "http://www.cninfo.com.cn/"},
                      timeout=20)
        j = r.json()
    except Exception as e:
        _log(f"get_notices 请求失败 {code}: {e}")
        return []

    out = []
    for it in (j.get("announcements") or []):
        if not isinstance(it, dict):
            continue
        ts = it.get("announcementTime")
        dt = ""
        if ts:
            try:
                dt = datetime.datetime.fromtimestamp(float(ts) / 1000).strftime("%Y-%m-%d")
            except Exception:
                dt = _norm_time(ts)[:10]
        title = str(it.get("announcementTitle", "")).replace("<em>", "").replace("</em>", "")
        title = _strip_html(title)
        if not title:
            continue
        adj = it.get("adjunctUrl") or ""
        out.append({
            "date": dt, "time": dt, "title": title,
            "type": it.get("announcementTypeName") or "",
            "summary": "", "source": "巨潮公告",
            "url": ("http://static.cninfo.com.cn/" + adj) if adj else "",
        })
    out.sort(key=lambda x: x.get("date") or "", reverse=True)
    return out


def get_announcements(code, days=30):
    return get_notices(code, days=days)


# ---------------- 巨潮互动易（两步） ----------------

def get_interactive(code, page_size=20):
    """投资者提问 + 公司回复。第一步 queryKeyboardInfo 拿 orgId，第二步 company/question。"""
    code = str(code).strip()
    try:
        r1 = sess_post(
            "https://irm.cninfo.com.cn/newircs/index/queryKeyboardInfo",
            data={"keyWord": code},
            headers={"User-Agent": UA, "Referer": "https://irm.cninfo.com.cn/"},
            timeout=15,
        )
        d1 = r1.json().get("data") or []
    except Exception as e:
        _log(f"get_interactive 第一步失败 {code}: {e}")
        return []
    if not d1:
        return []
    org_id = None
    for it in d1:
        if isinstance(it, dict) and str(it.get("stockCode") or it.get("secid") or "") == code:
            org_id = it.get("secid")
            break
    if org_id is None:
        org_id = d1[0].get("secid") if isinstance(d1[0], dict) else None
    if not org_id:
        return []

    params = {
        "_t": int(time.time() * 1000), "stockcode": code, "orgId": org_id,
        "pageSize": str(page_size), "pageNum": "1",
        "keyWord": "", "startDay": "", "endDay": "",
    }
    try:
        r2 = sess_post(
            "https://irm.cninfo.com.cn/newircs/company/question",
            params=params,
            headers={"User-Agent": UA, "Referer": "https://irm.cninfo.com.cn/"},
            timeout=15,
        )
        js = r2.json()
    except Exception as e:
        _log(f"get_interactive 第二步失败 {code}: {e}")
        return []

    rows = js.get("rows") or js.get("data") or []
    out = []
    for it in rows:
        if not isinstance(it, dict):
            continue
        pd_ = it.get("pubDate")
        t = ""
        if pd_:
            try:
                t = datetime.datetime.fromtimestamp(float(pd_) / 1000).strftime("%Y-%m-%d %H:%M")
            except Exception:
                t = _norm_time(pd_)
        q = _strip_html(it.get("mainContent") or it.get("question") or "")
        a = _strip_html(it.get("attachedContent") or it.get("answer") or "")
        if not q and not a:
            continue
        out.append({
            "time": t, "title": q[:60] if q else a[:60],
            "question": q, "answer": a or None,
            "answerer": it.get("attachedAuthor") or "",
            "summary": a, "source": "巨潮互动易",
            "url": it.get("url") or "",
        })
    out.sort(key=lambda x: x.get("time") or "", reverse=True)
    return out


def get_irm(code, page_size=20):
    return get_interactive(code, page_size=page_size)


# ---------------- 研报（东财） ----------------

def get_reports(code, max_pages=1):
    """个股研报 + 评级 + 三年 EPS 预测。"""
    code = str(code).strip()
    url = "https://reportapi.eastmoney.com/report/list"
    out = []
    for page in range(1, max_pages + 1):
        params = {
            "industryCode": "*", "pageSize": "50", "industry": "*",
            "rating": "*", "ratingChange": "*",
            "beginTime": "2024-01-01", "endTime": "2030-01-01",
            "pageNo": str(page), "fields": "", "qType": "0",
            "orgCode": "", "code": code, "rcode": "",
        }
        try:
            r = em_get(url, params=params, headers={"Referer": "https://data.eastmoney.com/"})
            txt = r.text.strip()
            if txt.startswith("(") and txt.endswith(")"):
                txt = txt[1:-1]
            d = json.loads(txt) if txt else {}
        except Exception as e:
            _log(f"get_reports 失败 {code}: {e}")
            break
        rows = d.get("data") or []
        if not rows:
            break
        for it in rows:
            if not isinstance(it, dict):
                continue
            title = _strip_html(it.get("title") or "")
            if not title:
                continue
            info_code = it.get("infoCode") or ""
            u = f"https://data.eastmoney.com/report/info/{info_code}.html" if info_code else ""
            out.append({
                "date": (it.get("publishDate") or "")[:10],
                "time": _norm_time(it.get("publishDate") or ""),
                "org": it.get("orgSName") or "", "title": title,
                "rating": it.get("emRatingName") or "",
                "eps_cur": it.get("predictThisYearEps"),
                "eps_next": it.get("predictNextYearEps"),
                "industry": it.get("indvInduName") or "",
                "info_code": info_code,
                "summary": _strip_html(it.get("summary") or ""),
                "source": "东财研报", "url": u,
            })
        if page >= (d.get("TotalPage", 1) or 1):
            break
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


# ---------------- 行情（腾讯） ----------------

def get_quote(code):
    """腾讯行情：价格 + PE/PB/市值/换手率/涨跌停/量比。"""
    code = str(code).strip()
    prefix = _market_prefix_lower(code)
    url = f"https://qt.gtimg.cn/q={prefix}{code}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk")
        vals = raw.split('"')[1].split("~")
        if len(vals) < 53:
            return {}

        def f(i):
            try:
                return float(vals[i]) if vals[i] else 0.0
            except (ValueError, IndexError):
                return 0.0

        return {
            "code": code, "name": vals[1], "price": f(3), "prev_close": f(4),
            "open": f(5), "volume": f(6), "change_amt": f(31), "change": f(31),
            "pct": f(32), "change_pct": f(32), "high": f(33), "low": f(34),
            "amount_wan": f(37), "turnover_pct": f(38), "pe_ttm": f(39),
            "amplitude_pct": f(43), "mcap_yi": f(44), "float_mcap_yi": f(45),
            "pb": f(46), "limit_up": f(47), "limit_down": f(48),
            "vol_ratio": f(49), "pe_static": f(52),
            "time": _norm_time(vals[30] or ""), "source": "tencent",
        }
    except Exception as e:
        _log(f"get_quote 失败 {code}: {e}")
        return {}


# ---------------- 数据源探测 ----------------

def probe_sources(sample_code="600500"):
    """检测 6 个外部数据源的连通性与返回条数。"""
    code = str(sample_code).strip()

    def _probe(name, fn):
        start = time.time()
        try:
            res = fn()
            latency = int((time.time() - start) * 1000)
            ok = bool(res)
            detail = ""
            if isinstance(res, tuple):
                detail = f"个股 {len(res[0])} 条 / 快讯 {len(res[1])} 条"
            elif isinstance(res, list):
                detail = f"返回 {len(res)} 条"
            elif isinstance(res, dict):
                detail = f"字段 {len(res)} 个"
            elif res is not None:
                detail = str(res)[:80]
            return {"name": name, "ok": ok, "latency_ms": latency,
                    "detail": detail, "error": "" if ok else "空结果"}
        except Exception as e:
            latency = int((time.time() - start) * 1000)
            _log(f"probe_sources {name} 失败: {e}")
            return {"name": name, "ok": False, "latency_ms": latency,
                    "detail": "", "error": str(e)}

    def _probe_tencent_quote():
        url = "http://qt.gtimg.cn/q=sh600500"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk")
        vals = raw.split('"')[1].split("~")
        if len(vals) < 53:
            return {}
        return {"name": vals[1], "price": vals[3], "pct": vals[32]}

    def _probe_cninfo_irm():
        return get_interactive("000001")

    tasks = [
        ("东财快讯", lambda: getNewsByColumns(columns=("345", "347"), page_size=10)),
        ("东财F10个股新闻", lambda: _fetch_f10_news(code)),
        ("巨潮公告", lambda: get_notices(code, days=7)),
        ("巨潮互动易", _probe_cninfo_irm),
        ("东财研报", lambda: get_reports(code)),
        ("腾讯行情", _probe_tencent_quote),
    ]

    results = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futures = {ex.submit(_probe, name, fn): name for name, fn in tasks}
        for fut in as_completed(futures):
            try:
                results.append(fut.result())
            except Exception as e:
                results.append({"name": futures[fut], "ok": False,
                                "latency_ms": 0, "detail": "", "error": str(e)})
    order = {name: i for i, (name, _) in enumerate(tasks)}
    results.sort(key=lambda x: order.get(x.get("name"), 99))
    return results
