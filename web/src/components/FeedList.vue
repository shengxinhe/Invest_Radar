<template>
  <div class="feed-list">
    <div class="feed-toolbar">
      <div class="filter-tabs">
        <button
          v-for="tab in filterTabs"
          :key="tab.value"
          class="filter-tab"
          :class="{ active: filter === tab.value }"
          @click="setFilter(tab.value)"
        >
          {{ tab.label }}
        </button>
      </div>
      <button class="refresh-btn" :disabled="loading" @click="loadData">
        {{ loading ? '加载中…' : '刷新' }}
      </button>
    </div>

    <div v-if="loading && items.length === 0" class="feed-state">加载中…</div>
    <div v-else-if="error" class="feed-state error">{{ error }}</div>
    <div v-else-if="items.length === 0" class="feed-state">暂无数据</div>

    <div v-else class="feed-items">
      <article
        v-for="(item, idx) in items"
        :key="item.id ?? idx"
        class="feed-card"
        :class="{ 'is-highlight-pulse': highlightFirst && idx === 0 }"
      >
        <header class="card-header">
          <span class="card-title">{{ item.title }}</span>
          <span v-if="item.tag" class="card-tag">{{ item.tag }}</span>
        </header>
        <p v-if="item.summary" class="card-summary">{{ item.summary }}</p>
        <footer class="card-footer">
          <span v-if="item.source" class="card-source">{{ item.source }}</span>
          <time v-if="item.time" class="card-time">{{ item.time }}</time>
        </footer>
      </article>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'

const props = defineProps({
  apiBase: {
    type: String,
    default: '/api/feed'
  }
})

const filterTabs = [
  { value: 'all', label: '全部' },
  { value: 'today', label: '今日异动' },
  { value: 'watch', label: '自选' }
]

const filter = ref('all')
const items = ref([])
const loading = ref(false)
const error = ref('')
const highlightFirst = ref(false)

let highlightTimer = null

function clearHighlightTimer() {
  if (highlightTimer) {
    clearTimeout(highlightTimer)
    highlightTimer = null
  }
}

function triggerHighlight() {
  clearHighlightTimer()
  highlightFirst.value = false
  // 强制下一帧再置为 true，确保动画可重复触发
  requestAnimationFrame(() => {
    highlightFirst.value = true
    highlightTimer = setTimeout(() => {
      highlightFirst.value = false
      highlightTimer = null
    }, 2200)
  })
}

async function loadData() {
  loading.value = true
  error.value = ''
  try {
    const url = `${props.apiBase}?filter=${encodeURIComponent(filter.value)}`
    const res = await fetch(url)
    if (!res.ok) {
      throw new Error(`请求失败：${res.status}`)
    }
    const data = await res.json()
    items.value = Array.isArray(data) ? data : (data.items ?? [])
  } catch (e) {
    error.value = e?.message || '加载失败'
    items.value = []
  } finally {
    loading.value = false
  }
}

function setFilter(value) {
  if (filter.value === value) return
  filter.value = value
  loadData()
}

async function focusToday() {
  filter.value = 'all'
  await loadData()
  if (items.value.length > 0) {
    triggerHighlight()
  }
}

onMounted(() => {
  loadData()
})

onBeforeUnmount(() => {
  clearHighlightTimer()
})

defineExpose({ focusToday })
</script>

<style scoped>
.feed-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.feed-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.filter-tabs {
  display: flex;
  gap: 8px;
}

.filter-tab {
  padding: 6px 14px;
  border: 1px solid #d0d7de;
  border-radius: 999px;
  background: #fff;
  color: #57606a;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s ease;
}

.filter-tab:hover {
  border-color: #0969da;
  color: #0969da;
}

.filter-tab.active {
  background: #0969da;
  border-color: #0969da;
  color: #fff;
}

.refresh-btn {
  padding: 6px 14px;
  border: 1px solid #d0d7de;
  border-radius: 6px;
  background: #f6f8fa;
  color: #24292f;
  font-size: 13px;
  cursor: pointer;
}

.refresh-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.feed-state {
  padding: 24px;
  text-align: center;
  color: #57606a;
  font-size: 14px;
}

.feed-state.error {
  color: #cf222e;
}

.feed-items {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.feed-card {
  position: relative;
  padding: 14px 16px;
  border: 1px solid #d0d7de;
  border-radius: 10px;
  background: #fff;
  transition: box-shadow 0.2s ease, border-color 0.2s ease;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.card-title {
  font-size: 15px;
  font-weight: 600;
  color: #24292f;
}

.card-tag {
  padding: 2px 8px;
  border-radius: 999px;
  background: #ddf4ff;
  color: #0969da;
  font-size: 12px;
}

.card-summary {
  margin: 8px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: #57606a;
}

.card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
  font-size: 12px;
  color: #8c959f;
}

.is-highlight-pulse {
  animation: highlight-pulse 2.2s ease-out;
}

@keyframes highlight-pulse {
  0% {
    border-color: #0969da;
    box-shadow: 0 0 0 0 rgba(9, 105, 218, 0.55);
  }
  25% {
    border-color: #0969da;
    box-shadow: 0 0 0 6px rgba(9, 105, 218, 0.28);
  }
  50% {
    border-color: #0969da;
    box-shadow: 0 0 0 10px rgba(9, 105, 218, 0.12);
  }
  75% {
    border-color: #0969da;
    box-shadow: 0 0 0 6px rgba(9, 105, 218, 0.2);
  }
  100% {
    border-color: #d0d7de;
    box-shadow: 0 0 0 0 rgba(9, 105, 218, 0);
  }
}
</style>
