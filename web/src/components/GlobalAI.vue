<template>
  <div class="global-ai">
    <div class="ai-header">
      <div class="ai-title">
        <span class="ai-dot"></span>
        <span>AI 投研助手</span>
      </div>
      <div class="ai-actions">
        <button class="mini-btn" @click="expandAll">全部展开</button>
        <button class="mini-btn" @click="collapseAll">全部折叠</button>
      </div>
    </div>

    <div ref="listRef" class="ai-list" @scroll="onScroll">
      <div
        v-for="(msg, idx) in messages"
        :key="msg.id"
        class="msg-row"
        :class="[msg.role, { collapsed: isCollapsed(msg, idx) }]"
      >
        <div
          class="msg-summary"
          v-if="isCollapsed(msg, idx)"
          @click="toggleCollapse(msg.id)"
        >
          <span class="sum-role">{{ msg.role === 'user' ? '我' : 'AI' }}</span>
          <span class="sum-meta">#{{ idx + 1 }}</span>
          <span class="sum-text">{{ summaryOf(msg) }}</span>
          <span class="sum-arrow">▸</span>
        </div>

        <div class="msg-body" v-else>
          <div class="msg-head">
            <span class="role-tag">{{ msg.role === 'user' ? '我' : 'AI 投研' }}</span>
            <span class="msg-time">{{ msg.time }}</span>
            <button
              v-if="!isLatest(msg, idx)"
              class="fold-btn"
              @click="toggleCollapse(msg.id)"
            >收起 ▾</button>
          </div>

          <div class="bubble" :class="msg.role">
            <template v-if="msg.role === 'user'">
              <div class="user-text">{{ msg.content }}</div>
            </template>
            <template v-else>
              <div class="ai-card">
                <div class="ai-content" v-html="renderRich(msg.content)"></div>
                <div v-if="msg.streaming" class="stream-cursor">▍</div>
                <div v-if="!msg.streaming && msg.content" class="followups">
                  <button
                    v-for="q in quickAsks"
                    :key="q"
                    class="followup-btn"
                    @click="sendQuick(q)"
                  >{{ q }}</button>
                </div>
              </div>
            </template>
          </div>
        </div>
      </div>
    </div>

    <transition name="fade">
      <button
        v-if="showJump"
        class="jump-btn"
        :class="{ pulsing: streaming }"
        @click="jumpToLatest"
      >
        ↓ 跳转最新消息
      </button>
    </transition>
  </div>
</template>

<script setup>
import { ref, computed, nextTick, watch } from 'vue'

const props = defineProps({
  messages: { type: Array, default: () => [] }
})
const emit = defineEmits(['send'])

const listRef = ref(null)
const showJump = ref(false)
const collapsedIds = ref(new Set())
const expandedIds = ref(new Set())

const quickAsks = ['总结核心风险', '对比估值分位', '给出操作建议']

const streaming = computed(() => props.messages.some(m => m.streaming))

function isLatest(msg, idx) {
  return idx === props.messages.length - 1
}

function isCollapsed(msg, idx) {
  if (msg.streaming) return false
  if (isLatest(msg, idx)) return false
  if (expandedIds.value.has(msg.id)) return false
  if (collapsedIds.value.has(msg.id)) return true
  return true
}

function toggleCollapse(id) {
  if (collapsedIds.value.has(id)) {
    collapsedIds.value.delete(id)
    expandedIds.value.add(id)
  } else {
    expandedIds.value.delete(id)
    collapsedIds.value.add(id)
  }
  collapsedIds.value = new Set(collapsedIds.value)
  expandedIds.value = new Set(expandedIds.value)
}

function expandAll() {
  collapsedIds.value = new Set()
  expandedIds.value = new Set(props.messages.map(m => m.id))
}

function collapseAll() {
  expandedIds.value = new Set()
  collapsedIds.value = new Set(props.messages.map(m => m.id))
}

function summaryOf(msg) {
  const text = (msg.content || '').replace(/\s+/g, ' ').trim()
  return text.length > 28 ? text.slice(0, 28) + '…' : text
}

function escapeHtml(s) {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

function renderRich(content) {
  if (!content) return ''
  let html = escapeHtml(content)
  html = html.replace(
    /\[(公告|研报|行情|新闻|财报|数据)\]/g,
    '<span class="cite-badge">$1</span>'
  )
  html = html.replace(/\n/g, '<br/>')
  return html
}

function onScroll() {
  const el = listRef.value
  if (!el) return
  const distance = el.scrollHeight - el.scrollTop - el.clientHeight
  showJump.value = distance > 150
}

function jumpToLatest() {
  const el = listRef.value
  if (!el) return
  el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
}

function sendQuick(q) {
  emit('send', q)
}

watch(
  () => props.messages.length,
  async () => {
    await nextTick()
    const el = listRef.value
    if (!el) return
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distance < 200) {
      el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    }
  }
)

watch(
  () => streaming.value,
  async (val) => {
    if (val) {
      await nextTick()
      const el = listRef.value
      if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    }
  }
)
</script>

<style scoped>
.global-ai {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  background: #f7f8fa;
  border-radius: 12px;
  overflow: hidden;
}

.ai-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  background: linear-gradient(135deg, #1e293b, #334155);
  color: #fff;
}

.ai-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  font-size: 15px;
}

.ai-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #22d3ee;
  box-shadow: 0 0 8px #22d3ee;
}

.ai-actions {
  display: flex;
  gap: 8px;
}

.mini-btn {
  border: 1px solid rgba(255, 255, 255, 0.3);
  background: rgba(255, 255, 255, 0.1);
  color: #fff;
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.2s;
}

.mini-btn:hover {
  background: rgba(255, 255, 255, 0.22);
}

.ai-list {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
  scroll-behavior: smooth;
}

.msg-row {
  margin-bottom: 14px;
}

.msg-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  cursor: pointer;
  font-size: 13px;
  color: #64748b;
  transition: all 0.2s;
}

.msg-summary:hover {
  border-color: #94a3b8;
  background: #f8fafc;
}

.sum-role {
  font-weight: 600;
  color: #334155;
  flex-shrink: 0;
}

.sum-meta {
  color: #94a3b8;
  font-size: 12px;
  flex-shrink: 0;
}

.sum-text {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sum-arrow {
  color: #94a3b8;
  flex-shrink: 0;
}

.msg-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 12px;
  color: #94a3b8;
}

.role-tag {
  font-weight: 600;
  color: #475569;
}

.fold-btn {
  margin-left: auto;
  border: none;
  background: transparent;
  color: #94a3b8;
  font-size: 12px;
  cursor: pointer;
}

.fold-btn:hover {
  color: #475569;
}

.bubble {
  display: flex;
}

.bubble.user {
  justify-content: flex-end;
}

.user-text {
  max-width: 78%;
  padding: 10px 14px;
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: #fff;
  border-radius: 12px 12px 2px 12px;
  font-size: 14px;
  line-height: 1.6;
  word-break: break-word;
}

.ai-card {
  max-width: 88%;
  padding: 14px 16px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px 12px 12px 2px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
}

.ai-content {
  font-size: 14px;
  line-height: 1.75;
  color: #1e293b;
  word-break: break-word;
}

.ai-content :deep(.cite-badge) {
  display: inline-block;
  padding: 1px 8px;
  margin: 0 2px;
  font-size: 12px;
  font-weight: 600;
  color: #0369a1;
  background: #e0f2fe;
  border: 1px solid #bae6fd;
  border-radius: 999px;
  vertical-align: middle;
}

.stream-cursor {
  display: inline-block;
  color: #3b82f6;
  animation: blink 1s steps(2) infinite;
}

@keyframes blink {
  50% { opacity: 0; }
}

.followups {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed #e5e7eb;
}

.followup-btn {
  padding: 6px 12px;
  font-size: 12px;
  color: #2563eb;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 999px;
  cursor: pointer;
  transition: all 0.2s;
}

.followup-btn:hover {
  background: #dbeafe;
  border-color: #93c5fd;
}

.jump-btn {
  position: absolute;
  right: 20px;
  bottom: 20px;
  padding: 8px 16px;
  font-size: 13px;
  color: #fff;
  background: #2563eb;
  border: none;
  border-radius: 999px;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.35);
  cursor: pointer;
  z-index: 10;
}

.jump-btn.pulsing {
  animation: pulse 1.4s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% { box-shadow: 0 4px 12px rgba(37, 99, 235, 0.35); }
  50% { box-shadow: 0 4px 20px rgba(37, 99, 235, 0.75); }
}

.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.2s;
}

.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
