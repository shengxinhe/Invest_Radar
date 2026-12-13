<template>
  <div class="gai-wrap">
    <div v-if="messages.length > 1" class="gai-toolbar">
      <span class="gai-count">共 {{ messages.length }} 条对话</span>
      <button class="gai-toggle-all" @click="toggleAll">
        {{ allExpanded ? "全部折叠" : "全部展开" }}
      </button>
    </div>

    <div ref="listRef" class="gai-list" @scroll="onListScroll">
      <!-- 对话记录 -->
      <div
        v-for="(m, i) in messages"
        :key="i"
        class="gm"
        :class="[m.role, { collapsed: !isExpanded(i) }]"
      >
        <div
          v-if="!isExpanded(i)"
          class="gm-collapsed-bar"
          @click="toggleItem(i)"
        >
          <span class="gm-role-pill" :class="m.role">{{ m.role === "user" ? "我" : "AI" }}</span>
          <span class="gm-summary">{{ summarize(m.content) }}</span>
          <span class="gm-arrow">▸ 展开</span>
        </div>

        <template v-else>
          <div class="gm-head" @click="i < messages.length - 1 || streaming ? toggleItem(i) : null">
            <span class="gm-label">{{ m.role === "user" ? "我" : "AI 投研助手" }}</span>
            <span v-if="i < messages.length - 1 || streaming" class="gm-fold-btn">▾ 收起</span>
          </div>
          <div
            v-if="m.role === 'assistant'"
            class="gm-bubble ai-card"
            v-html="formatContent(m.content)"
          ></div>
          <div v-else class="gm-bubble">{{ m.content }}</div>
        </template>
      </div>

      <div v-if="streaming" class="gm assistant">
        <div class="gm-head">
          <span class="gm-label">AI 投研助手 · 生成中</span>
        </div>
        <div class="gm-bubble ai-card">
          <span v-html="formatContent(streamText)"></span><span class="gm-cursor">▌</span>
        </div>
      </div>

      <div v-if="!messages.length && !streaming" class="empty">
        问我任何事，比如：<br />
        「冠农最近的公告跟我的逻辑什么关系」<br />
        「两只票现在哪个估值更低」<br />
        「总结一下这周所有风险公告」
      </div>
    </div>

    <button
      v-if="showScrollBtn"
      class="gai-jump-btn"
      :class="{ streaming }"
      @click="scrollToBottom"
    >
      ↓ 跳转最新消息<span v-if="streaming" class="pulse-dot"></span>
    </button>

    <!-- 快捷追问 -->
    <div class="gai-prompts">
      <button
        v-for="p in quickPrompts"
        :key="p"
        class="gai-prompt-chip"
        :disabled="streaming"
        @click="askPreset(p)"
      >
        {{ p }}
      </button>
    </div>

    <!-- 输入 -->
    <div class="gai-input">
      <input v-model="q" placeholder="问点什么都行…"
             @keyup.enter="ask()" :disabled="streaming" />
      <button class="gai-web" :class="{ on: webOn }" @click="webOn = !webOn"
              :title="webOn ? '联网检索：开' : '联网检索：关'">{{ webOn ? "🌐" : "🔒" }}</button>
      <button class="gai-send" @click="ask()" :disabled="streaming || !q.trim()">➤</button>
    </div>
    <button v-if="messages.length" class="gai-clear" @click="clearAll">清空对话</button>
    <div class="ai-note">AI 生成，非投资建议；上下文自动带上关注池与相关词条</div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, nextTick } from "vue";
import { API_BASE } from "../env.js";
import { api, req as rawReq } from "../api.js";
import { postSSE } from "../sse.js";

const messages = ref([]);
const q = ref("");
const streaming = ref(false);
const streamText = ref("");
const webOn = ref(true);

const listRef = ref(null);
const showScrollBtn = ref(false);
const expandedMap = ref({});

const quickPrompts = ["总结核心风险", "对比估值分位", "给出操作建议"];

const allExpanded = computed(() => {
  if (!messages.value.length) return false;
  return messages.value.every((_, i) => isExpanded(i));
});

function isExpanded(i) {
  if (expandedMap.value[i] !== undefined) return expandedMap.value[i];
  // 默认仅最新 1 条展开（流式生成时也视为非历史，历史全部折叠）
  return !streaming.value && i === messages.value.length - 1;
}

function toggleItem(i) {
  expandedMap.value = { ...expandedMap.value, [i]: !isExpanded(i) };
}

function toggleAll() {
  const next = !allExpanded.value;
  const map = {};
  messages.value.forEach((_, i) => { map[i] = next; });
  expandedMap.value = map;
}

function summarize(text) {
  const clean = (text || "").replace(/\s+/g, " ").trim();
  return clean.length > 34 ? clean.slice(0, 34) + "…" : clean || "空消息";
}

function formatContent(text) {
  const escaped = (text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  return escaped.replace(/\[(公告|研报|行情|快讯|互动)\]/g, '<span class="cite-badge">$1</span>');
}

function onListScroll() {
  const el = listRef.value;
  if (!el) return;
  const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
  showScrollBtn.value = dist > 150;
}

function scrollToBottom() {
  const el = listRef.value;
  if (!el) return;
  el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  showScrollBtn.value = false;
}

async function loadHistory() {
  try {
    const h = await rawReq("/api/chat/global");
    messages.value = h.map((x) => ({ role: x.role, content: x.content }));
    expandedMap.value = {};
    nextTick(scrollToBottom);
  } catch {}
}

function askPreset(text) {
  if (streaming.value) return;
  q.value = text;
  ask();
}

async function ask() {
  const question = q.value.trim();
  if (!question || streaming.value) return;
  q.value = "";
  messages.value.push({ role: "user", content: question });
  expandedMap.value = {};
  streaming.value = true;
  streamText.value = "";
  nextTick(scrollToBottom);
  try {
    await postSSE(`${API_BASE}/api/ai/global`, { question, web: webOn.value }, {
      onChunk: (text) => { streamText.value += text; },
      onDone: () => {
        messages.value.push({ role: "assistant", content: streamText.value });
        streamText.value = "";
        expandedMap.value = {};
      },
      onError: (m) => {
        messages.value.push({ role: "assistant", content: "⚠ " + m.msg });
      },
    });
  } catch (e) {
    messages.value.push({ role: "assistant", content: "⚠ " + e.message });
  } finally {
    streaming.value = false;
    nextTick(scrollToBottom);
  }
}

async function clearAll() {
  try { await rawReq("/api/chat/global", { method: "DELETE" }); } catch {}
  messages.value = [];
  expandedMap.value = {};
  showScrollBtn.value = false;
}

onMounted(loadHistory);
</script>

<style scoped>
.gai-wrap{position:relative}
.gai-toolbar{
  display:flex;align-items:center;justify-content:space-between;
  margin-bottom:10px;padding:4px 2px;
}
.gai-count{font-size:11.5px;color:var(--text-3)}
.gai-toggle-all{
  font-size:11.5px;color:var(--accent);background:var(--accent-dim);
  padding:3px 10px;border-radius:999px;font-weight:600;cursor:pointer;
}
.gai-list{
  max-height:60vh;overflow-y:auto;padding-right:4px;
}
.gm{margin-bottom:12px}
.gm-head{
  display:flex;align-items:center;justify-content:space-between;
  margin-bottom:4px;cursor:pointer;
}
.gm-label{font-size:11px;color:var(--text-2);font-weight:600}
.gm-fold-btn{font-size:11px;color:var(--text-3)}
.gm-collapsed-bar{
  display:flex;align-items:center;gap:8px;
  padding:7px 11px;border-radius:10px;
  background:var(--bg-subtle);border:1px solid var(--border-color);
  cursor:pointer;transition:border-color .15s;
}
.gm-collapsed-bar:hover{border-color:var(--accent-border)}
.gm-role-pill{
  font-size:10px;font-weight:700;padding:1px 6px;border-radius:6px;flex-shrink:0;
}
.gm-role-pill.user{background:var(--accent-dim);color:var(--accent)}
.gm-role-pill.assistant{background:var(--down-bg);color:var(--down)}
.gm-summary{
  flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  font-size:12px;color:var(--text-2);
}
.gm-arrow{font-size:11px;color:var(--text-3);flex-shrink:0}
.gm.user .gm-bubble{
  background:var(--accent-dim);border:1px solid var(--accent-border);
  border-radius:12px 12px 4px 12px;padding:10px 13px;font-size:13px;line-height:1.7;
  color:var(--text-primary);white-space:pre-wrap;word-break:break-word;
}
.gm.assistant .gm-bubble.ai-card{
  background:var(--bg-surface);border:1px solid var(--border-color);
  box-shadow:var(--shadow-card);
  border-radius:4px 14px 14px 14px;padding:12px 14px;font-size:13.5px;line-height:1.8;
  color:var(--text-primary);white-space:pre-wrap;word-break:break-word;
}
.gm-cursor{opacity:.55;animation:blink 1s infinite}
@keyframes blink{0%,100%{opacity:.2}50%{opacity:.85}}
:deep(.cite-badge){
  display:inline-block;padding:1px 7px;margin:0 2px;
  border-radius:999px;font-size:11px;font-weight:600;
  background:var(--accent-dim);color:var(--accent);border:1px solid var(--accent-border);
  vertical-align:baseline;
}
.gai-jump-btn{
  position:sticky;bottom:14px;float:right;margin-top:-36px;z-index:20;
  display:inline-flex;align-items:center;gap:6px;
  padding:7px 13px;border-radius:999px;font-size:12px;font-weight:600;
  background:var(--accent);color:#fff;box-shadow:var(--shadow-hover);cursor:pointer;
}
.pulse-dot{
  width:7px;height:7px;border-radius:50%;background:#fff;
  animation:pulseDot 1.2s infinite;
}
@keyframes pulseDot{0%,100%{opacity:.35;transform:scale(.85)}50%{opacity:1;transform:scale(1.15)}}
.gai-prompts{
  display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;clear:both;
}
.gai-prompt-chip{
  font-size:11.5px;padding:4px 10px;border-radius:999px;
  background:var(--bg-subtle);border:1px solid var(--border-color);
  color:var(--text-2);cursor:pointer;transition:all .15s;
}
.gai-prompt-chip:hover:not(:disabled){
  border-color:var(--accent-border);color:var(--accent);background:var(--accent-dim);
}
.gai-input{display:flex;gap:8px;margin-top:8px;position:sticky;bottom:90px}
.gai-input input{
  flex:1;background:var(--bg-subtle);border:1px solid var(--border-color);
  color:var(--text-primary);border-radius:12px;padding:11px 13px;outline:none;font-size:13.5px;
}
.gai-send{
  width:44px;border-radius:12px;background:var(--accent);color:#fff;
  font-size:16px;font-weight:700;cursor:pointer;
}
.gai-send:disabled{opacity:.4}
.gai-send:active{opacity:.7}
.gai-web{
  width:44px;border-radius:12px;font-size:16px;
  background:var(--bg-subtle);border:1px solid var(--border-color);cursor:pointer;
}
.gai-web.on{background:var(--accent-dim);border-color:var(--accent-border)}
.gai-clear{
  margin:12px auto 0;display:block;font-size:11.5px;color:var(--text-2);
  padding:5px 14px;border-radius:12px;border:1px solid var(--border-color);cursor:pointer;
}
.gai-clear:active{opacity:.6}
</style>
