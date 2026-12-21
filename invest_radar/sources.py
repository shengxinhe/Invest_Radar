# -*- coding: utf-8 -*-
"""
源健康探针框架（P1）。

每个数据源注册一个 probe 函数，统一产出：
  {name, label, ok, latency_ms, detail, error,
   last_ok_at, last_fail_at, consecutive_failures, rate_limit}
供 /api/system/probe 自检与降级逻辑共用。扩源时先在这里注册探针，
实测可用后再进正式抓取（见 docs/OPTIMIZATION_PLAN.md）。

注意：探针会真实请求上游（只读）。东财源仍走 em_get 全局串行限流，
探针并发不会突破 1.2s 间隔。测试里用 register() 注入 mock 探针。
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

_lock = threading.Lock()
_registry = {}   # name -> {label, fn, rate_limit}
_state = {}      # name -> 健康状态
_defaults_loaded = False


def register(name, label, fn, rate_limit=""):
    """注册/覆盖一个源探针。fn() 返回任意真值=可用，空/异常=不可用。"""
    with _lock:
        _registry[name] = {"label": label, "fn": fn, "rate_limit": rate_limit}
        _state.setdefault(name, {
            "last_ok_at": 0, "last_fail_at": 0, "last_latency_ms": None,
            "last_error": "", "consecutive_failures": 0,
            "total_probes": 0, "total_ok": 0,
        })


def registered():
    ensure_defaults()
    with _lock:
        return list(_registry.keys())


def _detail(res):
    if isinstance(res, tuple):
        return " / ".join(f"{len(x)} 条" if hasattr(x, "__len__") else str(x)[:30]
                           for x in res)
    if isinstance(res, (list, dict)):
        return f"返回 {len(res)} 条" if isinstance(res, list) else f"字段 {len(res)} 个"
    if res is not None:
        return str(res)[:80]
    return ""


def probe(name):
    """探一个源，更新健康状态，返回结果 dict。未注册返回 None。"""
    ensure_defaults()
    with _lock:
        entry = _registry.get(name)
    if not entry:
        return None
    start = time.time()
    ok, detail, error = False, "", ""
    try:
        res = entry["fn"]()
        ok = bool(res)
        detail = _detail(res)
        error = "" if ok else "空结果"
    except Exception as e:  # noqa: BLE001 探针失败就是结果本身
        error = str(e)[:200]
    latency = int((time.time() - start) * 1000)
    now = int(time.time())
    with _lock:
        st = _state.setdefault(name, {
            "last_ok_at": 0, "last_fail_at": 0, "last_latency_ms": None,
            "last_error": "", "consecutive_failures": 0,
            "total_probes": 0, "total_ok": 0})
        st["total_probes"] += 1
        st["last_latency_ms"] = latency
        if ok:
            st["last_ok_at"] = now
            st["consecutive_failures"] = 0
            st["last_error"] = ""
            st["total_ok"] += 1
        else:
            st["last_fail_at"] = now
            st["consecutive_failures"] += 1
            st["last_error"] = error
        snapshot = dict(st)
    return {
        "name": name, "label": entry["label"], "ok": ok,
        "latency_ms": latency, "detail": detail, "error": error,
        "rate_limit": entry["rate_limit"],
        **snapshot,
    }


def probe_all(names=None):
    """并发探全部（或指定）源；东财源内部仍被 em_get 串行限流。"""
    ensure_defaults()
    with _lock:
        order = list(_registry.keys())
    targets = [n for n in order if names is None or n in names]
    results = {}
    if targets:
        with ThreadPoolExecutor(max_workers=min(8, len(targets))) as ex:
            futs = {ex.submit(probe, n): n for n in targets}
            for fut in as_completed(futs):
                try:
                    r = fut.result()
                except Exception as e:  # noqa: BLE001
                    r = {"name": futs[fut], "ok": False, "error": str(e)[:200]}
                if r:
                    results[r["name"]] = r
    return [results[n] for n in targets if n in results]


def health(name=None):
    """只读健康快照（不发请求）：降级逻辑判断源是否刚失败过用。"""
    ensure_defaults()
    with _lock:
        if name:
            st = _state.get(name)
            return dict(st) if st else None
        return {k: dict(v) for k, v in _state.items()}


def record_result(name, ok, error=""):
    """正式抓取路径回写健康状态（不发探针请求）。"""
    now = int(time.time())
    with _lock:
        st = _state.setdefault(name, {
            "last_ok_at": 0, "last_fail_at": 0, "last_latency_ms": None,
            "last_error": "", "consecutive_failures": 0,
            "total_probes": 0, "total_ok": 0})
        if ok:
            st["last_ok_at"] = now
            st["consecutive_failures"] = 0
            st["last_error"] = ""
        else:
            st["last_fail_at"] = now
            st["consecutive_failures"] += 1
            st["last_error"] = str(error)[:200]


def ensure_defaults():
    """注册现有源探针（幂等）。fetcher 延迟导入避免循环。"""
    global _defaults_loaded
    if _defaults_loaded:
        return
    _defaults_loaded = True
    try:
        from . import fetcher
    except Exception:
        return
    em_rl = "东财串行限流 ≥1.2s（em_get）"
    register("tencent_quote", "腾讯行情",
             lambda: fetcher.get_quote("600500"), "批量合并请求")
    register("em_news", "东财快讯",
             lambda: fetcher.getNewsByColumns(columns=("345",), page_size=10), em_rl)
    register("em_f10", "东财F10个股新闻",
             lambda: fetcher._fetch_f10_news("600500"), em_rl)
    register("em_report", "东财研报",
             lambda: fetcher.get_reports("600500"), em_rl)
    register("cninfo_notice", "巨潮公告",
             lambda: fetcher.get_notices("600500", days=30), "直连")
    register("cninfo_irm", "巨潮互动易（深市）",
             lambda: fetcher.get_interactive("000001"), "直连；沪市无数据")
    register("sina_news", "新浪个股新闻",
             lambda: fetcher._fetch_sina_news("600500", limit=5), "直连")
    # ---- 扩源第一批（2026-12-21 实测）----
    register("sse_irm", "上交所e互动（沪市）",
             lambda: fetcher.get_sse_interactive("601318", page_size=5),
             "直连；uid 经 getCompany.do 查询并缓存")
    register("em_blocktrade", "东财大宗交易",
             lambda: fetcher.get_block_trade("600519", page_size=3), em_rl)
    register("em_survey", "东财机构调研",
             lambda: fetcher.get_org_survey("002594", page_size=3), em_rl)
    register("em_holder_change", "东财股东增减持",
             lambda: fetcher.get_holder_change("600519", page_size=3), em_rl)
    register("em_forecast", "东财业绩预告/快报",
             lambda: fetcher.get_earnings_forecast("600519", page_size=3), em_rl)
    register("em_dividend", "东财分红送转",
             lambda: fetcher.get_dividend("600519", page_size=3), em_rl)
    register("em_northbound", "东财北向资金",
             lambda: fetcher.get_northbound(3), em_rl + "；净买入已停披露")
    register("em_hot_rank", "东财人气榜",
             lambda: fetcher.get_hot_rank(page_size=10), em_rl)
    register("em_macro", "东财宏观实际值",
             lambda: fetcher.get_macro_latest(), em_rl)
    register("tencent_overseas", "腾讯海外隔夜",
             lambda: fetcher.get_overseas(), "批量合并请求")
    register("sina_futures", "新浪商品期货",
             lambda: fetcher.get_futures("AU0"), "直连")
    # ---- 扩源第二批（2026-12-21 实测）----
    register("wscn_flash", "华尔街见闻快讯",
             lambda: fetcher.get_wscn_flash(5), "直连；同源间隔 ≥3s")
    register("jin10_flash", "金十快讯",
             lambda: fetcher.get_jin10_flash(), "直连；同源间隔 ≥3s；锁定条目过滤")
    register("em_limit_pool", "东财涨停/炸板/跌停池",
             lambda: fetcher.get_limit_pools(), em_rl)
    register("xueqiu_hot", "雪球热帖",
             lambda: fetcher.get_xueqiu_hot(5),
             "访客 cookie；同源间隔 ≥5s；只取标题与热度")
    register("em_guba", "东财股吧热帖",
             lambda: fetcher.get_guba_hot("600519", limit=5), em_rl)
    register("policy_gov", "国务院最新政策",
             lambda: fetcher.get_gov_policy(5), "直连；政策源间隔 ≥5s")
    register("policy_csrc", "证监会新闻",
             lambda: fetcher.get_csrc_news(5), "http 直连（https 超时）；间隔 ≥5s")
    register("policy_sse", "上交所新闻",
             lambda: fetcher.get_sse_news(5), "直连；政策源间隔 ≥5s")
    register("policy_szse", "深交所新闻",
             lambda: fetcher.get_szse_news(5), "直连；政策源间隔 ≥5s")
