<template>
  <div>
    <div class="feed-filters">
      <button
        v-for="f in filters"
        :key="f.key"
        class="ff-btn"
        :class="{ active: filter === f.key }"
        @click="setFilter(f.key)"
      >{{ f.label }}</button>
    </div>

    <!-- 流光骨架屏 -->
    <div v-if="loading && !items.length" class="feed-skeletons">
      <div v-for="i in 4" :key="'sk' + i" class="feed-sk-card">
        <div class="shimmer-box" style="width:140px;height:14px;margin-bottom:10px"></div>
        <div class="shimmer-box" style="width:85%;height:18px;margin-bottom:8px"></div>
        <div class="shimmer-box" style="width:60%;height:14px"></div>
      </div>
    </div>

    <EmptyState
      v-else-if="error"
      kind="error"
      :text="error"
      retry
      @retry="load(true)"
    />

    <!-- 时间轴情报卡片列表 -->
    <div v-else-if="items.length" class="feed-timeline">
      <article
        v-for="(it, idx) in items"
        :key="it.id"
        class="intel-card card-reveal"
        :class="{
          'is-risk': it.level === 'risk',
          'is-positive': it.level === 'positive',
          'is-highlight-pulse': idx === 0 && highlightFirst
        }"
        :style="{ '--stagger-index': Math.min(idx, 10) }"
        @click="$emit('open', it.id)"
      >
        <div class="intel-head">
          <div class="intel-meta-left">
            <span class="intel-src">{{ typeLabel(it.type) }}</span>
            <span class="intel-time">{{ it.date || "刚刚" }}</span>
          </div>
          <button
            v-if="it.code || it.watch?.name"
            type="button"
            class="stock-pill"
            @click.stop="$emit('go-stock', it.code || it.watch?.code)"
          >
            {{ it.watch?.name || it.name || it.code }}
            <span v-if="it.code" class="num" style="opacity:0.7">{{ it.code }}</span>
          </button>
        </div>

        <h3 class="intel-title">{{ it.title }}</h3>
        <p v-if="it.summary || it.ai?.summary" class="intel-summary">
          {{ it.summary || it.ai?.summary }}
        </p>

        <div class="intel-foot">
          <span v-if="it.level === 'risk'" class="tag t-risk">高优风险</span>
          <span v-else-if="it.level === 'positive'" class="tag t-good">利好异动</span>
          <span v-else class="tag t-n">常规情报</span>

          <button
            type="button"
            class="intel-ai-btn"
            @click.stop="$emit('ai', it)"
          >
            ⚡ AI 速读
          </button>
        </div>
      </article>
    </div>

    <div v-if="loading && items.length" class="loading">
      <div class="spinner"></div>加载中…
    </div>
    <EmptyState v-else-if="!loading && !items.length" kind="empty" text="暂无内容" />
    <div v-else-if="!hasMore" class="end">— 到底了 —</div>
    <div ref="sentinel" style="height:1px"></div>
  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted } from "vue";
import EmptyState from "./ui/EmptyState.vue";
import { api } from "../api.js";

const emit = defineEmits(["open", "ai", "go-stock"]);

const items = ref([]);
const loading = ref(false);
const hasMore = ref(true);
const error = ref("");
const sentinel = ref(null);
const filter = ref("");
const highlightFirst = ref(false);
let highlightTimer = null;

function focusToday() {
  filter.value = "";
  load(true).then(() => {
    if (highlightTimer) clearTimeout(highlightTimer);
    highlightFirst.value = true;
    highlightTimer = setTimeout(() => {
      highlightFirst.value = false;
    }, 2200);
  });
}

defineExpose({ focusToday });

const filters = [
  { key: "", label: "全部" },
  { key: "risk", label: "风险" },
  { key: "positive", label: "利好" },
];

function typeLabel(t) {
  return { notice: "公告", news: "快讯", qa: "互动", report: "研报" }[t] || "情报";
}

let seq = 0;
let ctrl = null;

async function load(reset = false) {
  if (loading.value && !reset) return;
  if (!reset && !hasMore.value) return;

  const mySeq = ++seq;
  if (ctrl) ctrl.abort();
  ctrl = new AbortController();

  loading.value = true;
  error.value = "";
  if (reset) {
    items.value = [];
    hasMore.value = true;
  }

  try {
    const cursor = reset
      ? ""
      : (items.value.length ? items.value[items.value.length - 1]._cursor : "");
    const d = await api.feed(cursor, 25, filter.value || undefined);
    if (mySeq !== seq) return;

    const seen = new Set(items.value.map((y) => y.id));
    const fresh = (d.items || []).filter((x) => {
      if (seen.has(x.id)) return false;
      seen.add(x.id);
      return true;
    });
    if (fresh.length) {
      fresh.forEach((x) => (x._cursor = d.next_cursor || ""));
      items.value.push(...fresh);
    }
    hasMore.value = d.next_cursor != null;
    if (!fresh.length && d.next_cursor == null) hasMore.value = false;
  } catch (e) {
    if (mySeq !== seq) return;
    if (e?.name === "AbortError") return;
    error.value = e?.message || "加载失败";
  } finally {
    if (mySeq === seq) loading.value = false;
  }
}

function setFilter(k) {
  if (filter.value === k) return;
  filter.value = k;
  load(true);
}

let io;
onMounted(() => {
  load(true);
  io = new IntersectionObserver(
    (entries) => {
      if (entries[0].isIntersecting && !error.value) load();
    },
    { rootMargin: "400px" }
  );
  if (sentinel.value) io.observe(sentinel.value);
});
onUnmounted(() => {
  io?.disconnect();
  if (ctrl) ctrl.abort();
});
</script>

<style scoped>
.feed-filters { display: flex; gap: 8px; margin-bottom: var(--sp-3); }
.ff-btn {
  padding: 6px 14px; border-radius: var(--r-full); font-size: var(--fs-sm);
  background: var(--bg-surface); border: 1px solid var(--border-color);
  color: var(--text-secondary); min-height: 34px; font-weight: 500;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}
.ff-btn:hover { background: #F8FAFC; color: var(--text-primary); }
.ff-btn.active {
  background: var(--accent-dim); color: var(--accent);
  border-color: var(--accent-border); font-weight: 600;
}

.feed-sk-card {
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  border-radius: var(--r-card);
  padding: 16px;
  margin-bottom: 12px;
}

.feed-timeline {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.intel-card {
  position: relative;
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  border-radius: var(--r-card);
  padding: 15px 18px;
  box-shadow: var(--shadow-card);
  cursor: pointer;
  overflow: hidden;
  transition: transform 0.24s var(--ease-out), box-shadow 0.24s var(--ease-out), border-color 0.24s;
}
.intel-card:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-hover);
  border-color: var(--border-hover);
}
.intel-card.is-risk { border-left: 3px solid var(--up); }
.intel-card.is-positive { border-left: 3px solid var(--down); }

.intel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.intel-meta-left {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--text-secondary);
}
.intel-src {
  font-weight: 600;
  color: var(--text-primary);
  background: var(--bg-subtle);
  padding: 2px 8px;
  border-radius: 6px;
}
.stock-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 9px;
  border-radius: var(--r-full);
  background: var(--accent-dim);
  color: var(--accent);
  font-size: 11.5px;
  font-weight: 600;
  transition: background 0.15s;
}
.stock-pill:hover { background: rgba(37, 99, 235, 0.16); }

.intel-title {
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--text-primary);
  margin-bottom: 6px;
}
.intel-summary {
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  margin-bottom: 10px;
}
.intel-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.intel-ai-btn {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--accent);
  padding: 3px 9px;
  border-radius: 7px;
  background: var(--accent-dim);
  transition: background 0.15s;
}
.intel-ai-btn:hover { background: rgba(37, 99, 235, 0.16); }

.end { text-align: center; color: var(--text-2); font-size: 11px; padding: 14px; }

.is-highlight-pulse {
  animation: radarCardPulse 1.1s ease-in-out 2;
  border-color: var(--accent) !important;
}
@keyframes radarCardPulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(37, 99, 235, 0); }
  50% { box-shadow: 0 0 0 5px var(--accent-dim); }
}
</style>
