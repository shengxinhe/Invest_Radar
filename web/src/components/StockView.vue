<template>
  <div>
    <div v-if="loading" class="card card-static">
      <div class="shimmer-box" style="height:28px;width:40%;margin-bottom:12px"></div>
      <div class="shimmer-box" style="height:44px;width:28%;margin-bottom:16px"></div>
      <div class="grid">
        <div class="shimmer-box" style="height:54px"></div>
        <div class="shimmer-box" style="height:54px"></div>
        <div class="shimmer-box" style="height:54px"></div>
      </div>
    </div>

    <template v-else>
      <!-- ===== 个股 Hero 看板 ===== -->
      <div class="card card-static hero-card">
        <div class="hero-top">
          <div style="min-width: 0">
            <div class="hero-title-row">
              <button class="icon-btn" @click="$emit('back')" title="返回">‹</button>
              <h1 class="hero-name">{{ info.name }}</h1>
              <span class="wi-code num">{{ code }}</span>
              <span v-if="info.in_watch" class="tag t-n">{{ info.watch?.role || "已关注" }}</span>
            </div>
            <div class="hero-sub">
              {{ info.industry || "行业未收录" }} · {{ marketLabel }}
            </div>
            <div v-if="info.freshness" class="fresh-tag" :data-st="info.freshness.status">
              <span class="fresh-dot"></span>
              行情 {{ info.freshness.at || "—" }}
              <span v-if="info.freshness.status === 'stale'">（已过期）</span>
              <span v-else-if="info.freshness.status === 'delayed'">（延迟）</span>
              <span v-else-if="info.freshness.status === 'missing'">（无数据）</span>
            </div>
          </div>

          <div class="hero-quote">
            <div class="hero-price num" :class="pctCls(info.quote?.pct)">
              {{ info.quote?.price ?? "—" }}
            </div>
            <div class="hero-pct-pill num" :class="pctCls(info.quote?.pct)">
              {{ fmtPct(info.quote?.pct) }}
            </div>
          </div>
        </div>

        <!-- 核心盘口指标网格 -->
        <div class="hero-metrics">
          <div class="metric">
            <div class="k">总市值</div>
            <div class="v">{{ info.quote?.mcap_yi ? info.quote.mcap_yi.toFixed(0) + "亿" : "—" }}</div>
          </div>
          <div class="metric">
            <div class="k">PE(TTM)</div>
            <div class="v">{{ info.quote?.pe_ttm ? info.quote.pe_ttm.toFixed(1) : "—" }}</div>
          </div>
          <div class="metric">
            <div class="k">PB</div>
            <div class="v">{{ info.quote?.pb ? info.quote.pb.toFixed(2) : "—" }}</div>
          </div>
          <div class="metric">
            <div class="k">最高 / 最低</div>
            <div class="v">{{ info.quote?.high ?? "—" }} / {{ info.quote?.low ?? "—" }}</div>
          </div>
          <div class="metric">
            <div class="k">成交量</div>
            <div class="v">{{ info.quote?.volume ? fmtShares(info.quote.volume) : "—" }}</div>
          </div>
          <div class="metric">
            <div class="k">换手率</div>
            <div class="v">{{ info.quote?.turnover != null ? info.quote.turnover + "%" : "—" }}</div>
          </div>
        </div>

        <div v-if="info.trend" class="hero-verdict">
          <div style="font-size: 13px; font-weight: 600; margin-bottom: 4px">{{ info.trend.verdict }}</div>
          <div style="color: var(--text-2); font-size: 12px; line-height: 1.7">
            <div v-for="(p, i) in info.trend.points" :key="i">· {{ p }}</div>
          </div>
        </div>
      </div>

      <!-- 关注操作 -->
      <div v-if="!info.in_watch" class="card card-static">
        <div style="font-size: 13px; font-weight: 600; margin-bottom: 10px">加入自选监控</div>
        <input
          v-model="thesis"
          placeholder="写一句投资逻辑（这票靠什么赚钱？）"
          style="width: 100%; background: var(--panel2); border: 1px solid var(--line);
                 border-radius: 10px; padding: 9px 11px; outline: none; margin-bottom: 10px"
        />
        <div style="display: flex; gap: 8px">
          <button class="btn btn-primary" @click="addWatch">加入关注池</button>
          <button class="btn" @click="sync">抓取全部数据</button>
        </div>
      </div>
      <div v-else style="display: flex; gap: 8px; margin-bottom: 14px">
        <button class="btn btn-sm" @click="sync" :disabled="syncing">
          {{ syncing ? "抓取中…" : "刷新数据" }}
        </button>
        <button class="btn btn-sm" @click="removeWatch">取消关注</button>
      </div>

      <!-- ===== 分段胶囊控制器（Segmented Control） ===== -->
      <div class="seg-control">
        <div class="seg-slider" :style="{ transform: `translateX(${segIndex * 100}%)` }"></div>
        <button
          v-for="(s, idx) in segOptions"
          :key="s.key"
          class="seg-btn"
          :class="{ active: segIndex === idx }"
          @click="selectSeg(s.key)"
        >
          {{ s.label }}
        </button>
      </div>

      <!-- 1. K线技术分析 -->
      <div v-if="mainMode === 'kline'" class="card card-static" style="padding:14px">
        <div ref="klineWrapRef" class="kline-theme-wrap">
          <KLinePanel :code="code" />
        </div>
      </div>

      <!-- 2. 雷达异动与基本面 -->
      <div v-else-if="mainMode === 'fundamental'">
        <div class="tabs">
          <div
            v-for="t in tabList"
            :key="t.key"
            class="tab"
            :class="{ active: curTab === t.key }"
            @click="switchTab(t.key)"
          >
            {{ t.label }}<span v-if="t.n" style="opacity: 0.65"> {{ t.n }}</span>
          </div>
        </div>

        <div v-if="curTab === 'overview'" class="card card-static">
          <div class="card-title">估值摘要</div>
          <div style="color: var(--dim); font-size: 13px; line-height: 1.8">
            <div v-for="(v, i) in info.valuation" :key="i">· {{ v }}</div>
            <div v-if="!info.valuation?.length">暂无估值摘要</div>
          </div>
        </div>

        <div v-else-if="['notice', 'news', 'qa', 'report'].includes(curTab)" class="card card-static">
          <div style="display: flex; gap: 6px; margin-bottom: 10px; flex-wrap: wrap">
            <button
              v-for="f in filters"
              :key="f.key"
              class="btn btn-sm"
              :class="{ 'btn-primary': filter === f.key }"
              @click="setFilter(f.key)"
            >{{ f.label }}</button>
            <button
              v-for="s in statusFilters"
              :key="s.key"
              class="btn btn-sm"
              :class="{ 'btn-primary': statusFilter === s.key }"
              @click="setStatusFilter(s.key)"
            >{{ s.label }}</button>
          </div>

          <div v-if="entriesLoading" class="loading"><div class="spinner"></div>加载中…</div>
          <div v-else-if="!entries.length && !(curTab === 'news' && marketNews.length)" class="empty">
            {{ emptyText }}
          </div>
          <template v-else>
            <div v-if="selected.length" style="display:flex;gap:8px;align-items:center;padding:8px 0;margin-bottom:4px">
              <span style="color:var(--dim);font-size:12px">已选 {{ selected.length }}</span>
              <button class="btn btn-primary btn-sm" @click="batchAsk" :disabled="batchStreaming">
                {{ batchStreaming ? "AI 分析中…" : "⚡ 一起问 AI" }}
              </button>
              <button class="btn btn-sm" @click="selected = []">取消</button>
            </div>
            <div v-if="batchResult" class="daily-box" style="margin-bottom:12px">
              <div class="card-title">AI 批量点评（{{ batchCount }} 条）</div>
              <div style="white-space:pre-wrap;font-size:13px;line-height:1.75">{{ batchResult }}</div>
            </div>

            <div v-for="e in entries" :key="e.id" class="entry" :class="{ 'is-read': e.is_read }">
              <input
                type="checkbox"
                :checked="selected.includes(e.id)"
                @change="toggleSel(e.id)"
                style="width:16px;height:16px;accent-color:var(--accent);margin-top:5px;flex-shrink:0"
              />
              <div class="entry-dot" :style="{ background: levelDot(e.level) }"></div>
              <div class="entry-body" @click="$emit('open-entry', e.id)">
                <div class="entry-title">{{ e.title }}</div>
                <div class="entry-meta">
                  <span>{{ e.date }}</span>
                  <span v-if="e.type === 'report'">研报</span>
                  <span v-if="e.status && e.status !== 'unread'" class="tag t-n">{{ statusLabel(e.status) }}</span>
                </div>
              </div>
              <button class="icon-btn" @click.stop="cycleStatus(e)" :title="'当前：' + statusLabel(e.status)">
                {{ statusIcon(e.status) }}
              </button>
            </div>
          </template>
        </div>

        <template v-else-if="curTab === 'chip'">
          <div v-if="chipLoading" class="loading"><div class="spinner"></div>加载中…</div>
          <template v-else>
            <div v-if="chip.holders?.length" class="card card-static">
              <div class="card-title">股东户数（筹码集中度）</div>
              <div class="grid-2">
                <div class="metric">
                  <div class="k">户数</div>
                  <div class="v">{{ Number(chip.holders[0].num).toLocaleString() }}</div>
                </div>
                <div class="metric">
                  <div class="k">环比</div>
                  <div class="v" :class="chip.holders[0].ratio > 0 ? 'up' : 'down'">
                    {{ chip.holders[0].ratio > 0 ? "+" : "" }}{{ Number(chip.holders[0].ratio).toFixed(2) }}%
                  </div>
                </div>
              </div>
            </div>
            <div v-if="!chip.holders?.length && !chip.margin?.length && !chip.lockup?.length" class="empty">
              暂无筹码数据
            </div>
          </template>
        </template>
      </div>

      <!-- 3. AI 深度研报 -->
      <div v-else-if="mainMode === 'ai'" class="card card-static">
        <div class="card-title">当前 Thesis（第 {{ thesisVer }} 版）</div>
        <div v-if="info.watch?.thesis" class="daily-box" style="margin-bottom:12px">
          {{ info.watch.thesis }}
        </div>
        <div v-else class="empty" style="padding:16px">尚未设定投资逻辑</div>

        <div style="display:flex;gap:8px;margin-bottom:14px">
          <button class="btn btn-primary btn-sm" @click="editThesis">编辑逻辑</button>
          <button class="btn btn-sm" @click="loadThesisHistory">刷新历史</button>
          <button class="btn btn-sm" @click="genReview" :disabled="reviewing">
            {{ reviewing ? "生成中…" : "月度复盘" }}
          </button>
        </div>

        <div v-if="reviewText" class="daily-box" style="margin-bottom:14px;white-space:pre-wrap">
          {{ reviewText }}
        </div>

        <div class="card-title">历史版本</div>
        <div v-if="!thesisHistory.length" class="empty" style="padding:16px">暂无修改记录</div>
        <div v-for="h in thesisHistory" :key="h.id" class="th-item">
          <div class="th-head">
            <span>{{ fmtTs(h.changed_at) }}</span>
            <span v-if="h.reason">{{ h.reason }}</span>
          </div>
          <div class="th-diff">
            <div class="th-old">− {{ h.thesis_old || "（空）" }}</div>
            <div class="th-new">+ {{ h.thesis_new || "（空）" }}</div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from "vue";
import { API_BASE } from "../env.js";
import { api, pctCls, fmtPct, fmtShares, levelDot } from "../api.js";
import { postSSE } from "../sse.js";
import KLinePanel from "./kline/KLinePanel.vue";

const props = defineProps({ code: String });
const emit = defineEmits(["open-entry", "add-watch", "back"]);

const info = ref({});
const loading = ref(true);
const syncing = ref(false);
const thesis = ref("");

const mainMode = ref("kline");
const segOptions = [
  { key: "kline", label: "K线技术分析" },
  { key: "fundamental", label: "雷达异动与基本面" },
  { key: "ai", label: "AI 深度研报" },
];
const segIndex = computed(() => Math.max(0, segOptions.findIndex((s) => s.key === mainMode.value)));

function selectSeg(k) {
  mainMode.value = k;
  if (k === "ai" && !thesisHistory.value.length) loadThesisHistory();
  if (k === "kline") nextTick(applyKlineTheme);
}

/* ---------- K 线主题：对齐三主题自适应 token（红涨绿跌） ---------- */
const klineWrapRef = ref(null);
let themeObserver = null;

function readToken(name, fallback) {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  } catch {
    return fallback;
  }
}

function applyKlineTheme() {
  const el = klineWrapRef.value?.querySelector("[_klinecharts_id], canvas")?.parentElement;
  const chart = el?.__klinecharts__ || window.__klineChartInstance;
  if (!chart || typeof chart.setStyles !== "function") return;

  const up = readToken("--up", "#DC2626");
  const down = readToken("--down", "#059669");
  const grid = readToken("--border-color", "rgba(15, 23, 42, 0.07)");
  const axis = readToken("--text-secondary", "#64748B");
  const text = readToken("--text-primary", "#0F172A");

  chart.setStyles({
    grid: {
      horizontal: { color: grid },
      vertical: { color: grid },
    },
    candle: {
      bar: {
        upColor: up,
        downColor: down,
        upBorderColor: up,
        downBorderColor: down,
        upWickColor: up,
        downWickColor: down,
      },
      priceMark: {
        last: {
          upColor: up,
          downColor: down,
          noChangeColor: axis,
        },
      },
      tooltip: {
        text: { color: text },
      },
    },
    xAxis: { tickText: { color: axis } },
    yAxis: { tickText: { color: axis } },
  });
}

function watchTheme() {
  if (themeObserver) return;
  themeObserver = new MutationObserver(() => {
    if (mainMode.value === "kline") applyKlineTheme();
  });
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
}

const curTab = ref("overview");
const entries = ref([]);
const entriesLoading = ref(false);
const filter = ref("all");
const chip = ref({});
const chipLoading = ref(false);
const marketNews = ref([]);
const selected = ref([]);
const batchResult = ref("");
const batchStreaming = ref(false);
const batchCount = ref(0);
const counts = ref({});

const tabList = computed(() => [
  { key: "overview", label: "概览" },
  { key: "notice", label: "公告", n: counts.value.notice },
  { key: "news", label: "新闻", n: counts.value.news },
  { key: "report", label: "研报", n: counts.value.report },
  { key: "qa", label: "互动", n: counts.value.qa },
  { key: "chip", label: "筹码" },
]);

const filters = [
  { key: "all", label: "全部" },
  { key: "risk", label: "风险" },
  { key: "positive", label: "利好" },
];
const statusFilters = [
  { key: "", label: "不限状态" },
  { key: "pending", label: "待核查" },
  { key: "saved", label: "稍后" },
  { key: "processed", label: "已处理" },
];
const statusFilter = ref("");

const STATUS_LABEL = {
  unread: "未读", reading: "研究中", pending: "待核查",
  processed: "已处理", ignored: "已忽略", saved: "稍后研究",
};
const STATUS_ICON = {
  unread: "○", reading: "◐", pending: "⚑",
  processed: "✓", ignored: "✕", saved: "★",
};
const CYCLE = ["unread", "pending", "saved", "processed", "ignored"];

const marketLabel = computed(() => {
  const c = props.code || "";
  return c.startsWith("6") ? "沪市" : (c.startsWith("4") || c.startsWith("8")) ? "北交所" : "深市";
});

function statusLabel(s) { return STATUS_LABEL[s || "unread"] || "未读"; }
function statusIcon(s) { return STATUS_ICON[s || "unread"] || "○"; }

async function cycleStatus(e) {
  const i = CYCLE.indexOf(e.status || "unread");
  const next = CYCLE[(i + 1) % CYCLE.length];
  e.status = next;
  e.is_read = next !== "unread" ? 1 : 0;
  try { await api.setEntryState(e.id, { status: next, is_read: next !== "unread" }); } catch {}
}

function setStatusFilter(k) { statusFilter.value = k; loadEntries(); }
function toggleSel(id) {
  const i = selected.value.indexOf(id);
  if (i >= 0) selected.value.splice(i, 1);
  else selected.value.push(id);
}

async function batchAsk() {
  if (!selected.value.length) return;
  batchStreaming.value = true;
  batchResult.value = "";
  batchCount.value = selected.value.length;
  try {
    await postSSE(`${API_BASE}/api/ai/batch`, { entry_ids: selected.value }, {
      onChunk: (text) => { batchResult.value += text; },
      onError: (m) => { batchResult.value += "\n⚠ " + m.msg; },
    });
  } catch (e) {
    batchResult.value = "⚠ " + e.message;
  } finally {
    batchStreaming.value = false;
  }
}

const emptyText = computed(() => ({
  notice: "近期无公告",
  news: "近期无个股新闻",
  qa: "暂无投资者问答",
  report: "暂无机构研报",
}[curTab.value] || "暂无数据"));

/* ---------- 计数：直接复用 /api/stock/{code} 的 entries_count ---------- */
function applyCountsFromInfo() {
  const ec = info.value?.entries_count;
  if (!ec || typeof ec !== "object") return;
  counts.value = {
    notice: Number(ec.notice) || 0,
    news: Number(ec.news) || 0,
    report: Number(ec.report) || 0,
    qa: Number(ec.qa) || 0,
  };
}

async function load() {
  loading.value = true;
  try { info.value = await api.stock(props.code); }
  catch { info.value = { name: props.code, quote: null }; }
  finally { loading.value = false; }
  applyCountsFromInfo();
  nextTick(applyKlineTheme);
}

async function switchTab(k) {
  curTab.value = k;
  if (["notice", "news", "qa", "report"].includes(k)) await loadEntries();
  if (k === "news" && !marketNews.value.length) await loadMarket();
  if (k === "chip" && !chip.value.holders) await loadChip();
}

const thesisHistory = ref([]);
const thesisVer = ref(1);
async function loadThesisHistory() {
  try {
    thesisHistory.value = await api.thesisHistory(props.code);
    thesisVer.value = thesisHistory.value.length + 1;
  } catch { thesisHistory.value = []; }
}

function fmtTs(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

async function editThesis() {
  const old = info.value.watch?.thesis || "";
  const t = prompt("修改投资逻辑（thesis）：", old);
  if (t === null) return;
  const reason = prompt("修改原因（可留空）：", "") || "";
  try {
    const r = await api.updateThesis(props.code, { thesis: t, reason });
    thesisVer.value = r.thesis_version || thesisVer.value + 1;
    await load();
    await loadThesisHistory();
  } catch (e) { alert("保存失败: " + e.message); }
}

const reviewing = ref(false);
const reviewText = ref("");
async function genReview() {
  reviewing.value = true;
  reviewText.value = "";
  const period = new Date().toISOString().slice(0, 7);
  await postSSE(`${API_BASE}/api/ai/monthly-review`, { code: props.code, period }, {
    onChunk: (t) => { reviewText.value += t; },
    onError: (m) => { reviewText.value = "⚠ " + m.msg; },
  }, { timeoutMs: 240000 });
  reviewing.value = false;
}

async function loadMarket() {
  try { marketNews.value = (await api.market()).slice(0, 30); }
  catch { marketNews.value = []; }
}
async function loadEntries() {
  entriesLoading.value = true;
  try {
    const t = curTab.value;
    const days = t === "report" ? 3650 : 30;
    const lv = filter.value === "all" ? "" : filter.value;
    const st = statusFilter.value || "";
    let rows = await api.entries(props.code, t, days, lv);
    if (st) rows = rows.filter((x) => (x.status || "unread") === st);
    entries.value = rows;
  } catch { entries.value = []; }
  finally { entriesLoading.value = false; }
}
function setFilter(f) { filter.value = f; loadEntries(); }
async function loadChip() {
  chipLoading.value = true;
  try { chip.value = await api.extras(props.code); }
  catch { chip.value = {}; }
  finally { chipLoading.value = false; }
}
async function sync() {
  syncing.value = true;
  try {
    await api.syncStock(props.code);
    await load();
    if (["notice", "news", "qa", "report"].includes(curTab.value)) await loadEntries();
  } catch (e) { alert("抓取失败: " + e.message); }
  finally { syncing.value = false; }
}
async function addWatch() {
  try {
    await api.addWatch({ code: props.code, thesis: thesis.value || "" });
    await load();
    emit("add-watch");
  } catch (e) { alert("添加失败: " + e.message); }
}
async function removeWatch() {
  if (!confirm("确定取消关注？")) return;
  try {
    await api.delWatch(props.code);
    await load();
    emit("add-watch");
  } catch (e) { alert("失败: " + e.message); }
}

onMounted(() => {
  watchTheme();
  load();
});

onBeforeUnmount(() => {
  if (themeObserver) {
    themeObserver.disconnect();
    themeObserver = null;
  }
});
</script>

<style scoped>
.hero-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
}
.hero-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.hero-name {
  font-size: 20px;
  font-weight: 700;
  color: var(--text-primary);
}
.hero-sub {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 4px;
}
.hero-quote {
  text-align: right;
  flex-shrink: 0;
}
.hero-price {
  font-size: 30px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.1;
}
.hero-pct-pill {
  display: inline-block;
  margin-top: 4px;
  padding: 2px 10px;
  border-radius: var(--r-full);
  font-size: 12.5px;
  font-weight: 600;
}
.hero-pct-pill.up { background: var(--up-bg); color: var(--up); }
.hero-pct-pill.down { background: var(--down-bg); color: var(--down); }

.hero-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 16px;
}
@media (min-width: 720px) {
  .hero-metrics { grid-template-columns: repeat(6, minmax(0, 1fr)); }
}
.hero-verdict {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--border-color);
}

/* 分段胶囊控制器 */
.seg-control {
  position: relative;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  border-radius: var(--r-full);
  padding: 4px;
  margin-bottom: 14px;
  box-shadow: var(--shadow-card);
}
.seg-slider {
  position: absolute;
  top: 4px;
  left: 4px;
  bottom: 4px;
  width: calc((100% - 8px) / 3);
  border-radius: var(--r-full);
  background: var(--accent);
  transition: transform 0.28s var(--ease-out);
}
.seg-btn {
  position: relative;
  z-index: 1;
  padding: 8px 10px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-secondary);
  border-radius: var(--r-full);
  transition: color 0.2s;
}
.seg-btn.active { color: #FFFFFF; }

.kline-theme-wrap {
  background: var(--bg-surface);
  border-radius: 10px;
  overflow: hidden;
}
</style>
