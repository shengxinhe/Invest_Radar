// 极简 API 封装
import { API_BASE } from "./env.js";

const BASE = API_BASE;
const CACHE_TTL = 10_000;
const _cache = new Map();     // path -> { data, exp }
const _inflight = new Map();  // path -> Promise

export function clearApiCache(prefix = "") {
  if (!prefix) {
    _cache.clear();
    return;
  }
  for (const k of _cache.keys()) {
    if (k.startsWith(prefix)) _cache.delete(k);
  }
}

export async function req(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const isGet = method === "GET";
  const skipCache = !isGet || path.includes("refresh=true");

  if (!isGet) {
    clearApiCache();
  } else if (!skipCache) {
    const hit = _cache.get(path);
    if (hit && Date.now() < hit.exp) return hit.data;
    if (_inflight.has(path)) return _inflight.get(path);
  }

  const run = (async () => {
    const res = await fetch(BASE + path, {
      headers: {
        "Content-Type": "application/json",
        ...(opts.headers || {}),
      },
      ...opts,
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (typeof j.detail === "string") msg = j.detail;
        else if (j.detail) msg = JSON.stringify(j.detail).slice(0, 160);
        else if (j.msg) msg = j.msg;
      } catch {}
      throw new Error(msg);
    }
    const j = await res.json();
    if (j && j.ok === false) throw new Error(j.msg || "请求失败");
    const data = j.data !== undefined ? j.data : j;
    if (!skipCache) {
      _cache.set(path, { data, exp: Date.now() + CACHE_TTL });
    }
    return data;
  })();

  if (!skipCache) {
    _inflight.set(path, run);
    try {
      return await run;
    } finally {
      _inflight.delete(path);
    }
  }
  return run;
}

export const api = {
  health: () => req("/api/health"),

  // DeepSeek Key（单用户）
  myKey: () => req("/api/me/key"),
  saveKey: (api_key) =>
    req("/api/me/key", { method: "PUT", body: JSON.stringify({ api_key }) }),
  delKey: () => req("/api/me/key", { method: "DELETE" }),
  testKey: () => req("/api/me/key/test", { method: "POST" }),
  saveAiSettings: (body) =>
    req("/api/me/ai-settings", { method: "PUT", body: JSON.stringify(body) }),

  watch: () => req("/api/watch"),
  addWatch: (body) =>
    req("/api/watch", { method: "POST", body: JSON.stringify(body) }),
  delWatch: (code) => req(`/api/watch/${code}`, { method: "DELETE" }),

  search: (q) => req(`/api/search?q=${encodeURIComponent(q)}`),

  stock: (code, refresh = false) =>
    req(`/api/stock/${code}${refresh ? "?refresh=true" : ""}`),
  chart: (code, days = 120) => req(`/api/stock/${code}/chart?days=${days}`),
  kline: (code, period = "day", limit = 250) =>
    req(`/api/stock/${code}/kline?period=${period}&limit=${limit}`),
  timeline: (code, days = 1) => req(`/api/stock/${code}/timeline?days=${days}`),
  entries: (code, type = "", days = 30, level = "") => {
    const p = new URLSearchParams({ days });
    if (type) p.set("type", type);
    if (level) p.set("level", level);
    return req(`/api/stock/${code}/entries?${p}`);
  },
  extras: (code) => req(`/api/stock/${code}/extras`),
  reports: (code) => req(`/api/stock/${code}/reports`),
  market: () => req("/api/market"),

  entry: (id) => req(`/api/entry/${id}`),
  setEntryState: (id, patch) =>
    req(`/api/entry/${id}/state`, { method: "POST", body: JSON.stringify(patch) }),
  bulkState: (ids, patch) =>
    req("/api/entries/state", { method: "POST", body: JSON.stringify({ entry_ids: ids, ...patch }) }),
  stateCounts: () => req("/api/entries/states"),
  thesisHistory: (code) => req(`/api/watch/${code}/thesis/history`),
  updateThesis: (code, patch) =>
    req(`/api/watch/${code}/thesis`, { method: "PUT", body: JSON.stringify({ code, ...patch }) }),
  reorderWatch: (codes) =>
    req("/api/watch/reorder", { method: "PUT", body: JSON.stringify({ codes }) }),
  // M6 研究笔记与报告
  researchList: (q = "") => req(`/api/research?q=${encodeURIComponent(q)}`),
  researchAdd: (body) => req("/api/research", { method: "POST", body: JSON.stringify(body) }),
  researchUpdate: (id, body) => req(`/api/research/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  researchDelete: (id) => req(`/api/research/${id}`, { method: "DELETE" }),
  reportList: (kind = "") => req(`/api/reports${kind ? `?kind=${kind}` : ""}`),
  reportGet: (id) => req(`/api/reports/${id}`),
  syncStock: (code) => req(`/api/stock/${code}/sync`, { method: "POST" }),
  feed: (cursor = "", limit = 25, filter) => {
    const p = new URLSearchParams({ limit });
    if (cursor) p.set("cursor", cursor);
    if (filter) p.set("filter", filter);
    return req(`/api/feed?${p}`);
  },
  pulse: () => req("/api/pulse"),
  marketOverview: () => req("/api/market/overview"),
};

// 工具
export const fmtPct = (v) =>
  v == null ? "-" : (v > 0 ? "+" : "") + Number(v).toFixed(2) + "%";
export const pctCls = (v) =>
  v == null ? "flat" : v > 0 ? "up" : v < 0 ? "down" : "flat";
export const fmtMoney = (v) => {
  if (v == null) return "-";
  const a = Math.abs(v);
  if (a < 1e4) return Math.round(v);
  if (a < 1e8) return (v / 1e4).toFixed(0) + "万";
  return (v / 1e8).toFixed(2) + "亿";
};
export const fmtShares = (v) => {
  if (v == null) return "-";
  const a = Math.abs(v);
  if (a < 1e4) return Math.round(v) + "股";
  if (a < 1e8) return (v / 1e4).toFixed(0) + "万股";
  return (v / 1e8).toFixed(2) + "亿股";
};
export const tsToDate = (ts, withTime = false) => {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, "0");
  const s = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  return withTime ? `${s} ${p(d.getHours())}:${p(d.getMinutes())}` : s;
};
export const levelDot = (lv) =>
  lv === "risk" ? "#ef4444" : lv === "positive" ? "#22c55e" : "#4b5563";
