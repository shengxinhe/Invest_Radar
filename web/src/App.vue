<template>
  <div class="app-shell">
    <!-- 断网横幅 -->
    <div v-if="offline" class="offline-bar" @click="onOnline">
      当前离线 · 点此重新连接
    </div>

    <!-- ============ 左侧固定导航轨（桌面端 >= 960px） ============ -->
    <aside class="cockpit-rail" aria-label="主导航">
      <div class="rail-logo" @click="goHome" title="投资雷达 Quant-Editorial Cockpit">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="1.5" stroke-opacity="0.35" />
          <circle cx="12" cy="12" r="5" stroke="currentColor" stroke-width="1.5" stroke-opacity="0.65" />
          <circle cx="12" cy="12" r="2" fill="currentColor" />
          <path d="M12 12L18.5 5.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
        </svg>
        <span class="radar-ping" style="position:absolute;inset:6px;border-radius:50%;color:rgba(255,255,255,0.45);pointer-events:none"></span>
      </div>

      <nav class="rail-nav">
        <button
          v-for="item in navItems"
          :key="item.k"
          class="rail-item"
          :class="{ active: tab === item.k }"
          @click="switchMainTab(item.k)"
        >
          <span class="rail-icon" v-html="item.svg"></span>
          <span>{{ item.l }}</span>
        </button>
      </nav>

      <div class="rail-foot">
        <div class="stream-pill" :title="streamStatus === 'open' ? '实时行情流已连接' : '行情流重连中'">
          <span class="stream-dot radar-ping" :class="{ offline: streamStatus !== 'open' }"></span>
          <span>{{ streamStatus === 'open' ? 'LIVE' : 'SYNC' }}</span>
        </div>
      </div>
    </aside>

    <!-- ============ 顶部悬浮顶栏（height: 56px 毛玻璃） ============ -->
    <header class="cockpit-topbar">
      <!-- 实时行情快讯条（Live Ticker Marquee） -->
      <div class="ticker-marquee" aria-label="实时行情快讯">
        <div class="ticker-track">
          <div
            v-for="(tk, idx) in tickerItems"
            :key="'tk1-' + idx"
            class="ticker-item"
            @click="tk.code && goStock(tk.code)"
          >
            <span class="ticker-name">{{ tk.name }}</span>
            <span class="ticker-price num">{{ tk.price ?? "—" }}</span>
            <span class="ticker-pct num" :class="pctCls(tk.pct)">{{ fmtPct(tk.pct) }}</span>
          </div>
          <div
            v-for="(tk, idx) in tickerItems"
            :key="'tk2-' + idx"
            class="ticker-item"
            @click="tk.code && goStock(tk.code)"
          >
            <span class="ticker-name">{{ tk.name }}</span>
            <span class="ticker-price num">{{ tk.price ?? "—" }}</span>
            <span class="ticker-pct num" :class="pctCls(tk.pct)">{{ fmtPct(tk.pct) }}</span>
          </div>
        </div>
      </div>

      <!-- Spotlight 风格搜索框 -->
      <div class="spotlight-wrap">
        <div class="spotlight-box">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="color:var(--text-3);flex-shrink:0">
            <circle cx="11" cy="11" r="8" /><path d="m21 21-4.3-4.3" />
          </svg>
          <input
            ref="searchInputRef"
            v-model="q"
            placeholder="搜索代码 / 名称 / 拼音…"
            @input="onSearchInput"
            @focus="showDD = true"
          />
          <button v-if="q" class="spotlight-clear" @click="clearSearch" aria-label="清空">×</button>
          <span v-else class="spotlight-kbd">⌘K</span>
        </div>

        <!-- 搜索下拉 -->
        <div v-if="showDD && q && results.length" class="dropdown">
          <div v-for="r in results" :key="r.code" class="dd-item" @click="goStock(r.code)">
            <div>
              <div class="dd-name">{{ r.name }}</div>
              <div class="dd-code num">{{ r.code }} · {{ r.industry || "—" }}</div>
            </div>
            <span class="dd-chevron">›</span>
          </div>
        </div>
        <div v-else-if="showDD && q && !results.length && !searching" class="dropdown">
          <div class="dd-empty">没找到「{{ q }}」</div>
        </div>
      </div>
    </header>

    <!-- ============ 主工作区（max-width: 1440px 居中） ============ -->
    <main class="cockpit-main">
      <div class="cockpit-workspace">
        <KeepAlive :max="2">
          <!-- 1. 雷达动态（驾驶舱首页） -->
          <section v-if="tab === 'home'" key="home">
            <!-- 3 列 Bento 概览指标卡 -->
            <div class="bento-grid">
              <div
                class="bento-card card-reveal"
                style="--stagger-index:0;cursor:pointer"
                title="点击定位到今日雷达异动"
                @click="jumpToTodayRadar"
              >
                <div class="bento-head">
                  <span>今日雷达异动</span>
                  <span class="tag t-risk" style="gap:5px">
                    <span class="radar-ping" style="width:6px;height:6px;border-radius:50%;background:currentColor;display:inline-block"></span>
                    实时监控
                  </span>
                </div>
                <div class="bento-val-row">
                  <div class="bento-val num">{{ pulse.risk + pulse.positive }}</div>
                  <div class="bento-sub num">
                    <span class="up">风险 {{ pulse.risk }}</span> · <span class="down">利好 {{ pulse.positive }}</span>
                  </div>
                </div>
              </div>

              <div class="bento-card card-reveal" style="--stagger-index:1">
                <div class="bento-head">
                  <span>自选平均涨跌幅</span>
                  <span class="bento-sub">{{ watchList.length }} 只标的</span>
                </div>
                <div class="bento-val-row">
                  <div class="bento-val num" :class="pctCls(avgWatchPct)">{{ fmtPct(avgWatchPct) }}</div>
                  <svg width="88" height="28" viewBox="0 0 88 28" fill="none">
                    <polyline
                      :points="avgSparkPoints"
                      fill="none"
                      :stroke="avgWatchPct >= 0 ? 'var(--up)' : 'var(--down)'"
                      stroke-width="2"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                    />
                  </svg>
                </div>
              </div>

              <div class="bento-card card-reveal" style="--stagger-index:2">
                <div class="bento-head">
                  <span>市场情绪温度</span>
                  <span class="bento-sub num">{{ sentimentScore }}°</span>
                </div>
                <div>
                  <div style="height:8px;border-radius:999px;background:var(--bg-subtle);overflow:hidden;border:1px solid var(--border-color)">
                    <div
                      :style="{
                        width: sentimentScore + '%',
                        height: '100%',
                        borderRadius: '999px',
                        background: 'linear-gradient(90deg, #059669, #2563EB, #DC2626)',
                        transition: 'width 0.5s var(--ease-out)'
                      }"
                    ></div>
                  </div>
                  <div class="bento-sub" style="margin-top:6px;display:flex;justify-content:space-between">
                    <span>偏冷</span>
                    <span>{{ sentimentLabel }}</span>
                    <span>过热</span>
                  </div>
                </div>
              </div>
            </div>

            <!-- 左右分屏驾驶舱（65% / 35%） -->
            <div class="cockpit-split">
              <div class="cockpit-stage">
                <PulseBar :risk="pulse.risk" :positive="pulse.positive" :queued="pulse.queued" />
                <MarketOverview @open="openEntry" />

                <div class="mobile-only">
                  <div class="section-label">我的关注</div>
                  <WatchStrip :list="watchList" @select="goStock" @add="tab = 'watch'" />
                </div>

                <TodayFocus />

                <div ref="feedSectionRef" class="section-label">
                  <span>最新雷达情报</span>
                  <button class="see-all" @click="tab = 'quote'">全部 ›</button>
                </div>
                <FeedList ref="feedListRef" @open="openEntry" @ai="quickAI" @go-stock="goStock" />

                <div class="ai-note">AI 生成内容仅供研究参考，不构成投资建议</div>
              </div>

              <!-- 右侧常驻自选股实时监控面板 -->
              <aside class="cockpit-aside">
                <div class="card card-static">
                  <div class="card-title">
                    <span>自选股实时监控</span>
                    <button class="see-all" @click="tab = 'watch'">管理 ›</button>
                  </div>

                  <div style="margin-bottom:10px">
                    <input
                      v-model="watchFilter"
                      placeholder="过滤自选股名称 / 代码…"
                      style="width:100%;background:var(--bg-subtle);border:1px solid var(--border-color);border-radius:10px;padding:7px 11px;font-size:12px;outline:none"
                    />
                  </div>

                  <div v-if="!filteredWatch.length" class="empty" style="padding:20px 10px">
                    暂无匹配自选股，上方搜索添加
                  </div>
                  <div v-else>
                    <div
                      v-for="w in filteredWatch"
                      :key="w.code"
                      class="watch-item"
                      :class="flashMap[w.code]"
                      @click="goStock(w.code)"
                    >
                      <div class="wi-left">
                        <div class="wi-name">
                          {{ w.name }} <span class="wi-code num">{{ w.code }}</span>
                        </div>
                        <div class="wi-thesis">{{ w.thesis || "未写投资逻辑" }}</div>
                      </div>
                      <svg width="46" height="20" viewBox="0 0 46 20" fill="none" style="flex-shrink:0">
                        <polyline
                          :points="miniSpark(w.pct)"
                          fill="none"
                          :stroke="(w.pct ?? 0) >= 0 ? 'var(--up)' : 'var(--down)'"
                          stroke-width="1.6"
                          stroke-linecap="round"
                          stroke-linejoin="round"
                        />
                      </svg>
                      <button type="button" class="wi-edit" @click.stop="editThesis(w)" title="编辑投资逻辑">✎</button>
                      <div class="wi-right">
                        <div class="wi-price num" :class="pctCls(w.pct)">{{ w.price ?? "—" }}</div>
                        <div class="wi-pct num" :class="pctCls(w.pct)">{{ fmtPct(w.pct) }}</div>
                      </div>
                    </div>
                  </div>
                </div>
              </aside>
            </div>
          </section>

          <!-- 2. 行情市场 -->
          <section v-else-if="tab === 'quote'" key="quote">
            <template v-if="!stockCode">
              <FeedList v-if="quoteMode === 'feed'" @open="openEntry" @ai="quickAI" @go-stock="goStock" />
            </template>
            <StockView
              v-else
              :code="stockCode"
              :key="stockCode"
              @open-entry="openEntry"
              @add-watch="loadWatch"
              @back="stockCode = ''; quoteMode = 'feed'"
            />
          </section>

          <!-- 3. 自选监控 -->
          <section v-else-if="tab === 'watch'" key="watch">
            <div class="card card-static">
              <div class="card-title">
                <span>自选股监控池（{{ watchList.length }}）</span>
              </div>
              <div v-if="!watchList.length" class="empty">
                还没有关注任何股票<br />上方搜索框输入代码添加
              </div>
              <template v-else>
                <div
                  v-for="w in watchList"
                  :key="w.code"
                  class="watch-item"
                  :class="flashMap[w.code]"
                  @click="goStock(w.code)"
                >
                  <div class="wi-left">
                    <div class="wi-name">
                      {{ w.name }} <span class="wi-code num">{{ w.code }}</span>
                      <span v-if="w.role" class="tag t-n">{{ w.role }}</span>
                    </div>
                    <div class="wi-thesis">{{ w.thesis || "未写投资逻辑" }}</div>
                  </div>
                  <button type="button" class="wi-edit" @click.stop="editThesis(w)" title="修改逻辑">✎</button>
                  <div class="wi-right">
                    <div class="wi-price num" :class="pctCls(w.pct)">{{ w.price ?? "—" }}</div>
                    <div class="wi-pct num" :class="pctCls(w.pct)">{{ fmtPct(w.pct) }}</div>
                  </div>
                </div>
              </template>
            </div>
          </section>

          <!-- 4. AI 投研 -->
          <section v-else-if="tab === 'ai'" key="ai">
            <div class="card ai-hero ai-hero-card">
              <div class="ai-hero-head">
                <div class="ai-hero-title">AI 投研助手 <span class="ai-hero-badge">RAG 已接入</span></div>
                <button class="see-all" @click="genDaily" :disabled="dailyStreaming">
                  {{ dailyStreaming ? "生成中…" : "✨ 晨报" }}
                </button>
              </div>
              <div v-if="dailyText && !dailyStreaming" class="daily-box ai-daily-box">{{ dailyText }}</div>
            </div>

            <GlobalAI />

            <div class="section-label" style="margin-top:16px">研究工作台</div>
            <ResearchView />

            <div class="card" style="margin-top:16px">
              <div class="card-title">用量与成本</div>
              <div v-if="usage" class="grid">
                <div class="metric">
                  <div class="k">解读缓存</div>
                  <div class="v num">{{ usage.cached_interpretations }}</div>
                </div>
                <div class="metric">
                  <div class="k">对话轮次</div>
                  <div class="v num">{{ usage.chat_rounds }}</div>
                </div>
                <div class="metric">
                  <div class="k">本月估算</div>
                  <div class="v num" style="color:var(--accent)">¥{{ usage.est_cost_cny }}</div>
                </div>
              </div>
              <div v-else class="loading" style="padding:14px"><div class="spinner"></div></div>
              <div class="ai-note" style="margin-top:8px">{{ usage?.note }}</div>
            </div>
          </section>

          <!-- 5. 设置 -->
          <section v-else-if="tab === 'me'" key="me">
            <Settings />
          </section>
        </KeepAlive>
      </div>
    </main>

    <!-- 词条详情抽屉 -->
    <Drawer v-if="entryId" :entry-id="entryId" @close="entryId = null" />
    <!-- 快速 AI 结果抽屉 -->
    <QuickAI v-if="quickAIItem" :item="quickAIItem" @close="quickAIItem = null" />

    <!-- 移动端底部悬浮导航栏 -->
    <div class="mobile-only">
      <GlassNav v-model="tab" />
    </div>
    <div v-if="toastMsg" class="radar-toast">{{ toastMsg }}</div>
  </div>
</template>

<script setup>
import { ref, computed, watch, defineAsyncComponent, onMounted, onUnmounted } from "vue";
import GlassNav from "./components/GlassNav.vue";
import PulseBar from "./components/PulseBar.vue";
import WatchStrip from "./components/WatchStrip.vue";
import FeedList from "./components/FeedList.vue";
const StockView = defineAsyncComponent(() => import("./components/StockView.vue"));
const Drawer = defineAsyncComponent(() => import("./components/Drawer.vue"));
import QuickAI from "./components/QuickAI.vue";
import GlobalAI from "./components/GlobalAI.vue";
import ResearchView from "./components/ResearchView.vue";
import MarketOverview from "./components/MarketOverview.vue";
import TodayFocus from "./components/TodayFocus.vue";
import Settings from "./components/Settings.vue";
import { api, req as rawReq, pctCls, fmtPct } from "./api.js";
import { API_BASE } from "./env.js";
import { postSSE } from "./sse.js";
import { useSearch } from "./composables/useSearch.js";
import { useQuoteStream } from "./composables/useQuoteStream.js";

const offline = ref(false);
const searchInputRef = ref(null);
const watchFilter = ref("");
const flashMap = ref({});

const navItems = [
  {
    k: "home",
    l: "雷达动态",
    svg: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2v4m0 12v4M4.93 4.93l2.83 2.83m8.48 8.48 2.83 2.83M2 12h4m12 0h4M4.93 19.07l2.83-2.83m8.48-8.48 2.83-2.83"/></svg>`,
  },
  {
    k: "quote",
    l: "行情市场",
    svg: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/></svg>`,
  },
  {
    k: "watch",
    l: "自选监控",
    svg: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>`,
  },
  {
    k: "ai",
    l: "AI 投研",
    svg: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`,
  },
  {
    k: "me",
    l: "系统设置",
    svg: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>`,
  },
];

// 共享行情流
const { status: streamStatus } = useQuoteStream((m) => {
  const w = watchList.value.find((x) => x.code === m.code);
  if (w) {
    const oldP = Number(w.price);
    const newP = Number(m.price);
    if (!Number.isNaN(oldP) && !Number.isNaN(newP) && oldP !== newP) {
      flashMap.value[w.code] = newP > oldP ? "flash-up" : "flash-down";
      setTimeout(() => {
        if (flashMap.value[w.code]) delete flashMap.value[w.code];
      }, 900);
    }
    w.price = m.price;
    w.pct = m.pct;
    w.pe = m.pe;
    w.pb = m.pb;
  }
});

// 搜索竞态保护
const {
  q, results, searching, onInput: onSearchInput, reset: resetSearch,
} = useSearch((kw, signal) =>
  fetch(`${API_BASE}/api/search?q=${encodeURIComponent(kw)}`, {
    credentials: "include", signal,
  }).then((r) => (r.ok ? r.json() : { data: [] })).then((j) => j.data || [])
);

const tab = ref("home");
const stockCode = ref("");
const quoteMode = ref("feed");
const entryId = ref(null);
const quickAIItem = ref(null);

const showDD = ref(false);
const watchList = ref([]);
const pulse = ref({ risk: 0, positive: 0, queued: 0 });

const dailyText = ref("");
const dailyStreaming = ref(false);
const usage = ref(null);

// 跑马灯数据（优先自选股，不足时补充示例指数占位）
const tickerItems = computed(() => {
  if (watchList.value.length) return watchList.value;
  return [
    { name: "上证指数", price: "3328.45", pct: 0.42 },
    { name: "深证成指", price: "10654.12", pct: 0.68 },
    { name: "创业板指", price: "2218.90", pct: -0.15 },
    { name: "科创50", price: "984.30", pct: 1.12 },
  ];
});

// Bento 计算属性
const avgWatchPct = computed(() => {
  const valid = watchList.value.filter((w) => typeof w.pct === "number");
  if (!valid.length) return 0;
  return valid.reduce((s, w) => s + w.pct, 0) / valid.length;
});
const avgSparkPoints = computed(() => {
  const up = avgWatchPct.value >= 0;
  return up ? "2,22 18,18 34,20 50,12 68,14 86,5" : "2,6 18,10 34,8 50,16 68,15 86,23";
});
const sentimentScore = computed(() => {
  const total = pulse.value.risk + pulse.value.positive;
  if (!total) return 52;
  return Math.min(95, Math.max(15, Math.round((pulse.value.positive / total) * 100)));
});
const sentimentLabel = computed(() => {
  const s = sentimentScore.value;
  if (s >= 65) return "偏暖积极";
  if (s <= 35) return "谨慎防御";
  return "中性均衡";
});

const filteredWatch = computed(() => {
  const kw = watchFilter.value.trim().toLowerCase();
  if (!kw) return watchList.value;
  return watchList.value.filter(
    (w) => (w.name || "").toLowerCase().includes(kw) || (w.code || "").toLowerCase().includes(kw)
  );
});

function miniSpark(pct) {
  return (pct ?? 0) >= 0 ? "2,15 12,13 22,14 32,8 44,4" : "2,5 12,8 22,7 32,13 44,16";
}

function switchMainTab(k) {
  tab.value = k;
  if (k !== "quote") stockCode.value = "";
}

async function editThesis(w) {
  const t = prompt(`修改 ${w.name} 的投资逻辑（thesis）：`, w.thesis || "");
  if (t === null) return;
  try {
    await rawReq(`/api/watch/${w.code}/thesis`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: w.code, thesis: t }),
    });
    loadWatch();
  } catch (e) { alert("保存失败: " + e.message); }
}

async function loadUsage() {
  try { usage.value = await rawReq("/api/ai/usage"); } catch {}
}
async function loadWatch() {
  try { watchList.value = await api.watch(); } catch {}
}
async function loadPulse() {
  try { pulse.value = await api.pulse(); } catch {}
}

function clearSearch() {
  resetSearch();
  showDD.value = false;
}

function goStock(code) {
  stockCode.value = code;
  tab.value = "quote";
  quoteMode.value = "stock";
  showDD.value = false;
  q.value = ""; results.value = [];
}
function goHome() {
  if (stockCode.value) { stockCode.value = ""; }
  else { tab.value = "home"; }
  loadWatch();
}
function openEntry(id) { entryId.value = id; }
function quickAI(item) { quickAIItem.value = item; }

async function genDaily() {
  if (dailyStreaming.value) return;
  dailyStreaming.value = true;
  dailyText.value = "";
  try {
    await postSSE(`${API_BASE}/api/ai/daily-brief`, null, {
      onChunk: (text) => { dailyText.value += text; },
    });
  } catch (e) {
    dailyText.value = "⚠ " + e.message;
  } finally {
    dailyStreaming.value = false;
  }
}

function onDocClick(e) {
  if (!e.target.closest(".spotlight-wrap")) showDD.value = false;
}

function onKeyDown(e) {
  const tag = (e.target?.tagName || "").toLowerCase();
  const isInput = tag === "input" || tag === "textarea";
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    searchInputRef.value?.focus();
    showDD.value = true;
  } else if (e.key === "/" && !isInput) {
    e.preventDefault();
    searchInputRef.value?.focus();
    showDD.value = true;
  } else if (e.key === "Escape") {
    showDD.value = false;
    searchInputRef.value?.blur();
  }
}

const feedListRef = ref(null);
const feedSectionRef = ref(null);
const toastMsg = ref("");
let toastTimer = null;

function showToast(text) {
  toastMsg.value = text;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastMsg.value = ""; }, 2200);
}

function jumpToTodayRadar() {
  if ((pulse.risk || 0) + (pulse.positive || 0) === 0) {
    showToast("今日暂无雷达异动");
    return;
  }
  feedListRef.value?.focusToday();
  feedSectionRef.value?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function applyHash() {
  const h = (window.location.hash || "#home").replace(/^#/, "");
  const [t, code] = h.split("/");
  if (["home", "quote", "watch", "ai", "me"].includes(t)) {
    tab.value = t;
    if (t === "quote" && code) {
      stockCode.value = code;
      quoteMode.value = "stock";
    } else {
      stockCode.value = "";
      quoteMode.value = "feed";
    }
  }
}

watch([tab, stockCode, quoteMode], ([t, code]) => {
  const target = t === "quote" && code ? `#quote/${code}` : `#${t}`;
  if (window.location.hash !== target) {
    window.location.hash = target;
  }
});

onMounted(() => {
  const savedTheme = localStorage.getItem("radar_theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);
  applyHash();
  window.addEventListener("hashchange", applyHash);
  loadWatch();
  loadPulse();
  loadUsage();

  window.addEventListener("online", onOnline);
  window.addEventListener("offline", onOffline);
  offline.value = typeof navigator !== "undefined" && navigator.onLine === false;

  document.addEventListener("click", onDocClick);
  window.addEventListener("keydown", onKeyDown);
});
function onOffline() { offline.value = true; }
function onOnline() {
  offline.value = false;
  loadWatch();
  loadPulse();
}
onUnmounted(() => {
  window.removeEventListener("hashchange", applyHash);
  document.removeEventListener("click", onDocClick);
  window.removeEventListener("keydown", onKeyDown);
  window.removeEventListener("online", onOnline);
  window.removeEventListener("offline", onOffline);
});
</script>

<style>
.offline-bar {
  position: sticky; top: 0; z-index: 120;
  background: var(--up); color: #fff;
  font-size: 12.5px; text-align: center; padding: 7px 12px; cursor: pointer;
}
.radar-toast {
  position: fixed;
  left: 50%;
  bottom: 84px;
  transform: translateX(-50%);
  z-index: 220;
  background: var(--text-primary);
  color: var(--bg-surface);
  font-size: 12.5px;
  font-weight: 500;
  padding: 8px 16px;
  border-radius: 999px;
  box-shadow: var(--shadow-hover);
  pointer-events: none;
}
</style>
