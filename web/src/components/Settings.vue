<template>
  <div class="settings-page">
    <div class="settings-header">
      <h1>系统设置</h1>
      <p class="subtitle">配置外观、数据源、告警规则与模型参数</p>
    </div>

    <div class="settings-grid">
      <!-- 1. 外观与配色 -->
      <section class="settings-card">
        <div class="card-head">
          <span class="card-icon">🎨</span>
          <div>
            <h2>外观与配色</h2>
            <p class="card-desc">选择你喜欢的界面主题，立即生效</p>
          </div>
        </div>
        <div class="theme-options">
          <button
            v-for="t in themes"
            :key="t.id"
            class="theme-card"
            :class="{ active: currentTheme === t.id }"
            @click="applyTheme(t.id)"
          >
            <div class="theme-preview" :style="{ background: t.bg }">
              <span class="swatch" :style="{ background: t.accent }"></span>
              <span class="swatch" :style="{ background: t.text }"></span>
              <span class="swatch" :style="{ background: t.card }"></span>
            </div>
            <div class="theme-meta">
              <span class="theme-name">{{ t.name }}</span>
              <span class="theme-id">{{ t.id }}</span>
            </div>
            <span v-if="currentTheme === t.id" class="check">✓</span>
          </button>
        </div>
      </section>

      <!-- 2. 数据源状态自检 -->
      <section class="settings-card">
        <div class="card-head">
          <span class="card-icon">📡</span>
          <div>
            <h2>数据源状态自检</h2>
            <p class="card-desc">检测各数据源连通性与响应延迟</p>
          </div>
          <button class="btn btn-primary probe-btn" :disabled="probing" @click="runProbe">
            {{ probing ? '检测中…' : '立即自检' }}
          </button>
        </div>
        <div v-if="probeError" class="alert alert-error">{{ probeError }}</div>
        <div v-if="probeResults.length" class="probe-list">
          <div v-for="(item, idx) in probeResults" :key="idx" class="probe-item">
            <span class="status-dot" :class="item.ok ? 'ok' : 'fail'"></span>
            <span class="probe-name">{{ item.name || item.source || `数据源 ${idx + 1}` }}</span>
            <span class="probe-latency" :class="{ slow: item.latency > 1000 }">
              {{ item.latency != null ? item.latency + ' ms' : '—' }}
            </span>
            <span class="probe-status" :class="item.ok ? 'ok' : 'fail'">
              {{ item.ok ? '正常' : '异常' }}
            </span>
          </div>
        </div>
        <div v-else-if="!probing && !probeError" class="empty-hint">
          点击「立即自检」开始检测数据源状态
        </div>
      </section>

      <!-- 3. 监控与告警规则 -->
      <section class="settings-card">
        <div class="card-head">
          <span class="card-icon">🔔</span>
          <div>
            <h2>监控与告警规则</h2>
            <p class="card-desc">本地保存，控制异动推送与轮询频率</p>
          </div>
        </div>
        <div class="form-group">
          <label class="switch-row">
            <span>异动推送</span>
            <input type="checkbox" v-model="alertRules.pushEnabled" @change="saveAlertRules" />
            <span class="switch"></span>
          </label>
        </div>
        <div class="form-group">
          <label>最小涨跌幅阈值 (%)</label>
          <input
            type="number"
            step="0.1"
            min="0"
            v-model.number="alertRules.minChangePct"
            @change="saveAlertRules"
          />
        </div>
        <div class="form-group">
          <label>轮询间隔 (秒)</label>
          <select v-model.number="alertRules.pollInterval" @change="saveAlertRules">
            <option :value="10">10 秒</option>
            <option :value="30">30 秒</option>
            <option :value="60">60 秒</option>
            <option :value="120">120 秒</option>
            <option :value="300">300 秒</option>
          </select>
        </div>
        <div class="form-group">
          <label>告警声音</label>
          <label class="switch-row">
            <span>开启提示音</span>
            <input type="checkbox" v-model="alertRules.soundEnabled" @change="saveAlertRules" />
            <span class="switch"></span>
          </label>
        </div>
        <p class="saved-hint" v-if="rulesSaved">✓ 已保存到本地</p>
      </section>

      <!-- 4. 模型与系统参数 -->
      <section class="settings-card">
        <div class="card-head">
          <span class="card-icon">🧠</span>
          <div>
            <h2>模型与系统参数</h2>
            <p class="card-desc">DeepSeek API Key 与 AI 模型配置</p>
          </div>
        </div>

        <div class="form-group">
          <label>DeepSeek API Key</label>
          <div class="input-row">
            <input
              :type="showKey ? 'text' : 'password'"
              v-model="apiKey"
              placeholder="sk-..."
              autocomplete="off"
            />
            <button class="btn btn-ghost" @click="showKey = !showKey">
              {{ showKey ? '隐藏' : '显示' }}
            </button>
          </div>
          <div class="btn-row">
            <button class="btn btn-primary" :disabled="testing" @click="testConnection">
              {{ testing ? '测试中…' : '测试连接' }}
            </button>
            <button class="btn btn-danger" :disabled="!apiKey" @click="deleteKey">删除</button>
          </div>
          <p v-if="testResult" class="test-result" :class="testResult.ok ? 'ok' : 'fail'">
            {{ testResult.message }}
          </p>
        </div>

        <div class="form-group">
          <label>AI 模型设置</label>
          <div class="model-row">
            <div class="model-field">
              <span class="model-label">轻量模型 (mCheap)</span>
              <input v-model="models.mCheap" placeholder="deepseek-chat" />
            </div>
            <div class="model-field">
              <span class="model-label">强力模型 (mStrong)</span>
              <input v-model="models.mStrong" placeholder="deepseek-reasoner" />
            </div>
          </div>
          <button class="btn btn-primary" @click="saveModels">保存模型设置</button>
        </div>

        <div class="form-group">
          <label>我的用量统计</label>
          <div class="usage-grid">
            <div class="usage-item">
              <span class="usage-value">{{ usage.totalCalls ?? '—' }}</span>
              <span class="usage-label">总调用次数</span>
            </div>
            <div class="usage-item">
              <span class="usage-value">{{ usage.totalTokens ?? '—' }}</span>
              <span class="usage-label">总 Token 数</span>
            </div>
            <div class="usage-item">
              <span class="usage-value">{{ usage.todayCalls ?? '—' }}</span>
              <span class="usage-label">今日调用</span>
            </div>
            <div class="usage-item">
              <span class="usage-value">{{ usage.todayTokens ?? '—' }}</span>
              <span class="usage-label">今日 Token</span>
            </div>
          </div>
          <button class="btn btn-ghost" @click="loadUsage">刷新用量</button>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { req } from '../api'

const THEME_KEY = 'radar_theme'
const RULES_KEY = 'radar_alert_rules'
const MODELS_KEY = 'radar_models'
const KEY_STORE = 'radar_deepseek_key'

const themes = [
  { id: 'light', name: '极简亮白', bg: '#ffffff', accent: '#2563eb', text: '#1f2937', card: '#f3f4f6' },
  { id: 'dark', name: '暗夜终端', bg: '#0d1117', accent: '#22d3ee', text: '#e6edf3', card: '#161b22' },
  { id: 'paper', name: '暖调护眼', bg: '#f5efe0', accent: '#b45309', text: '#3f3a2e', card: '#ece3cf' }
]

const currentTheme = ref('light')

function applyTheme(id) {
  currentTheme.value = id
  document.documentElement.setAttribute('data-theme', id)
  try {
    localStorage.setItem(THEME_KEY, id)
  } catch (e) {
    /* ignore */
  }
}

// 数据源自检
const probing = ref(false)
const probeResults = ref([])
const probeError = ref('')

async function runProbe() {
  probing.value = true
  probeError.value = ''
  try {
    const res = await req('/api/system/probe')
    const data = res?.data ?? res
    let list = []
    if (Array.isArray(data)) list = data
    else if (Array.isArray(data?.sources)) list = data.sources
    else if (Array.isArray(data?.results)) list = data.results
    else if (data && typeof data === 'object') {
      list = Object.entries(data).map(([k, v]) => {
        if (v && typeof v === 'object') return { name: k, ...v }
        return { name: k, ok: !!v, latency: null }
      })
    }
    probeResults.value = list.map((it) => ({
      name: it.name || it.source || it.label,
      ok: it.ok ?? it.status === 'ok' ?? it.success ?? false,
      latency: it.latency ?? it.latency_ms ?? it.ms ?? null
    }))
  } catch (e) {
    probeError.value = '自检失败：' + (e?.message || e)
    probeResults.value = []
  } finally {
    probing.value = false
  }
}

// 告警规则
const alertRules = reactive({
  pushEnabled: true,
  minChangePct: 3,
  pollInterval: 60,
  soundEnabled: false
})
const rulesSaved = ref(false)

function loadAlertRules() {
  try {
    const raw = localStorage.getItem(RULES_KEY)
    if (raw) Object.assign(alertRules, JSON.parse(raw))
  } catch (e) {
    /* ignore */
  }
}

function saveAlertRules() {
  try {
    localStorage.setItem(RULES_KEY, JSON.stringify({ ...alertRules }))
    rulesSaved.value = true
    setTimeout(() => (rulesSaved.value = false), 1500)
  } catch (e) {
    /* ignore */
  }
}

// 模型与系统参数
const apiKey = ref('')
const showKey = ref(false)
const testing = ref(false)
const testResult = ref(null)
const models = reactive({ mCheap: 'deepseek-chat', mStrong: 'deepseek-reasoner' })
const usage = reactive({ totalCalls: null, totalTokens: null, todayCalls: null, todayTokens: null })

function loadKey() {
  try {
    apiKey.value = localStorage.getItem(KEY_STORE) || ''
  } catch (e) {
    /* ignore */
  }
}

function loadModels() {
  try {
    const raw = localStorage.getItem(MODELS_KEY)
    if (raw) Object.assign(models, JSON.parse(raw))
  } catch (e) {
    /* ignore */
  }
}

function saveModels() {
  try {
    localStorage.setItem(MODELS_KEY, JSON.stringify({ ...models }))
    testResult.value = { ok: true, message: '模型设置已保存' }
  } catch (e) {
    testResult.value = { ok: false, message: '保存失败：' + e.message }
  }
}

async function testConnection() {
  if (!apiKey.value) {
    testResult.value = { ok: false, message: '请先填写 API Key' }
    return
  }
  testing.value = true
  testResult.value = null
  try {
    const res = await req('/api/system/test-key', {
      method: 'POST',
      body: { apiKey: apiKey.value }
    })
    const data = res?.data ?? res
    const ok = data?.ok ?? data?.success ?? true
    testResult.value = { ok, message: data?.message || (ok ? '连接成功' : '连接失败') }
    if (ok) {
      try {
        localStorage.setItem(KEY_STORE, apiKey.value)
      } catch (e) {
        /* ignore */
      }
    }
  } catch (e) {
    testResult.value = { ok: false, message: '连接失败：' + (e?.message || e) }
  } finally {
    testing.value = false
  }
}

function deleteKey() {
  apiKey.value = ''
  testResult.value = null
  try {
    localStorage.removeItem(KEY_STORE)
  } catch (e) {
    /* ignore */
  }
}

async function loadUsage() {
  try {
    const res = await req('/api/system/usage')
    const data = res?.data ?? res
    if (data && typeof data === 'object') {
      usage.totalCalls = data.totalCalls ?? data.total_calls ?? null
      usage.totalTokens = data.totalTokens ?? data.total_tokens ?? null
      usage.todayCalls = data.todayCalls ?? data.today_calls ?? null
      usage.todayTokens = data.todayTokens ?? data.today_tokens ?? null
    }
  } catch (e) {
    /* ignore */
  }
}

onMounted(() => {
  let saved = 'light'
  try {
    saved = localStorage.getItem(THEME_KEY) || 'light'
  } catch (e) {
    /* ignore */
  }
  if (!themes.some((t) => t.id === saved)) saved = 'light'
  applyTheme(saved)
  loadAlertRules()
  loadKey()
  loadModels()
  loadUsage()
})
</script>

<style scoped>
.settings-page {
  padding: 24px;
  max-width: 1200px;
  margin: 0 auto;
  color: var(--text-primary, #1f2937);
}

.settings-header h1 {
  font-size: 22px;
  margin: 0 0 4px;
}

.subtitle {
  margin: 0 0 20px;
  font-size: 13px;
  color: var(--text-secondary, #6b7280);
}

.settings-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
  gap: 20px;
}

.settings-card {
  background: var(--card-bg, #fff);
  border: 1px solid var(--border-color, #e5e7eb);
  border-radius: 12px;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.card-icon {
  font-size: 22px;
  line-height: 1;
}

.card-head h2 {
  font-size: 16px;
  margin: 0 0 2px;
}

.card-desc {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}

.probe-btn {
  margin-left: auto;
}

.theme-options {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}

.theme-card {
  position: relative;
  border: 2px solid var(--border-color, #e5e7eb);
  border-radius: 10px;
  padding: 10px;
  background: transparent;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s, transform 0.15s;
}

.theme-card:hover {
  transform: translateY(-2px);
}

.theme-card.active {
  border-color: var(--accent, #2563eb);
}

.theme-preview {
  height: 56px;
  border-radius: 6px;
  display: flex;
  align-items: flex-end;
  gap: 4px;
  padding: 8px;
  margin-bottom: 8px;
}

.swatch {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  border: 1px solid rgba(0, 0, 0, 0.1);
}

.theme-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.theme-name {
  font-size: 13px;
  font-weight: 600;
}

.theme-id {
  font-size: 11px;
  color: var(--text-secondary, #6b7280);
}

.check {
  position: absolute;
  top: 6px;
  right: 8px;
  color: var(--accent, #2563eb);
  font-weight: 700;
}

.probe-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.probe-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--bg-subtle, #f9fafb);
  font-size: 13px;
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.status-dot.ok {
  background: #22c55e;
}

.status-dot.fail {
  background: #ef4444;
}

.probe-name {
  flex: 1;
  font-weight: 500;
}

.probe-latency {
  color: var(--text-secondary, #6b7280);
  font-variant-numeric: tabular-nums;
}

.probe-latency.slow {
  color: #f59e0b;
}

.probe-status.ok {
  color: #22c55e;
}

.probe-status.fail {
  color: #ef4444;
}

.empty-hint {
  font-size: 13px;
  color: var(--text-secondary, #6b7280);
  text-align: center;
  padding: 16px 0;
}

.alert {
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 13px;
}

.alert-error {
  background: #fef2f2;
  color: #b91c1c;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.form-group > label {
  font-size: 13px;
  font-weight: 600;
}

.form-group input[type='text'],
.form-group input[type='password'],
.form-group input[type='number'],
.form-group select,
.model-field input {
  padding: 8px 10px;
  border: 1px solid var(--border-color, #d1d5db);
  border-radius: 8px;
  font-size: 13px;
  background: var(--input-bg, #fff);
  color: inherit;
  outline: none;
}

.form-group input:focus,
.form-group select:focus,
.model-field input:focus {
  border-color: var(--accent, #2563eb);
}

.input-row {
  display: flex;
  gap: 8px;
}

.input-row input {
  flex: 1;
}

.btn-row {
  display: flex;
  gap: 8px;
}

.btn {
  padding: 8px 14px;
  border-radius: 8px;
  font-size: 13px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: opacity 0.15s;
}

.btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.btn-primary {
  background: var(--accent, #2563eb);
  color: #fff;
}

.btn-danger {
  background: #ef4444;
  color: #fff;
}

.btn-ghost {
  background: transparent;
  border-color: var(--border-color, #d1d5db);
  color: inherit;
}

.switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  cursor: pointer;
}

.switch-row input {
  display: none;
}

.switch {
  width: 40px;
  height: 22px;
  border-radius: 11px;
  background: #d1d5db;
  position: relative;
  transition: background 0.2s;
  flex-shrink: 0;
}

.switch::after {
  content: '';
  position: absolute;
  top: 2px;
  left: 2px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #fff;
  transition: transform 0.2s;
}

.switch-row input:checked + .switch {
  background: var(--accent, #2563eb);
}

.switch-row input:checked + .switch::after {
  transform: translateX(18px);
}

.saved-hint {
  font-size: 12px;
  color: #22c55e;
  margin: 0;
}

.test-result {
  font-size: 13px;
  margin: 0;
}

.test-result.ok {
  color: #22c55e;
}

.test-result.fail {
  color: #ef4444;
}

.model-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.model-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.model-label {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}

.usage-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
}

.usage-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 12px 8px;
  border-radius: 8px;
  background: var(--bg-subtle, #f9fafb);
}

.usage-value {
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.usage-label {
  font-size: 11px;
  color: var(--text-secondary, #6b7280);
  text-align: center;
}

@media (max-width: 640px) {
  .settings-grid {
    grid-template-columns: 1fr;
  }
  .theme-options {
    grid-template-columns: 1fr;
  }
  .model-row {
    grid-template-columns: 1fr;
  }
  .usage-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
