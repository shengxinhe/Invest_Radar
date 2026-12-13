<template>
  <div class="settings">
    <!-- 1. 外观与配色 -->
    <div class="sec">
      <div class="sec-title">外观与配色</div>
      <div class="theme-grid">
        <button
          v-for="t in themes"
          :key="t.id"
          class="theme-card"
          :class="{ active: currentTheme === t.id }"
          @click="setTheme(t.id)"
        >
          <span class="theme-swatch" :style="{ background: t.bg, borderColor: t.accent }">
            <span class="theme-dot" :style="{ background: t.accent }"></span>
          </span>
          <span class="theme-name">{{ t.name }}</span>
          <span class="theme-desc">{{ t.desc }}</span>
        </button>
      </div>
    </div>

    <!-- 2. 数据源状态自检 -->
    <div class="sec">
      <div class="sec-title">
        数据源状态自检
        <button class="btn ghost sm" style="margin-left:auto" :disabled="probing" @click="runProbe">
          {{ probing ? "自检中…" : "立即自检" }}
        </button>
      </div>
      <div v-if="probeItems.length" class="probe-list">
        <div v-for="p in probeItems" :key="p.name" class="probe-row">
          <span class="probe-name">{{ p.name }}</span>
          <span class="badge" :class="p.ok ? 'ok' : 'bad'">
            {{ p.ok ? `正常${p.latency_ms ? ' · ' + p.latency_ms + 'ms' : ''}` : (p.error || '异常') }}
          </span>
        </div>
      </div>
      <div v-else class="hint" style="margin-top:4px">
        {{ probeErr || "点击「立即自检」探测行情与公告数据源连通性（/api/system/probe）。" }}
      </div>
    </div>

    <!-- 3. 监控与告警规则 -->
    <div class="sec">
      <div class="sec-title">监控与告警规则</div>
      <div class="row">
        <span class="k">异动实时提醒</span>
        <input v-model="alertRules.enabled" type="checkbox" @change="saveAlertRules" />
      </div>
      <div class="edit-row">
        <label class="rule-field">
          <span>涨跌幅阈值 (%)</span>
          <input v-model.number="alertRules.pctThreshold" type="number" step="0.5" min="0.5" class="inp" @change="saveAlertRules" />
        </label>
        <label class="rule-field">
          <span>轮询间隔 (秒)</span>
          <input v-model.number="alertRules.pollSec" type="number" step="5" min="5" class="inp" @change="saveAlertRules" />
        </label>
      </div>
      <div v-if="ruleSaved" class="result ok">告警规则已保存到本地</div>
    </div>

    <!-- 4. 模型与系统参数 -->
    <div class="sec">
      <div class="sec-title">
        模型与系统参数 · DeepSeek API Key
        <span v-if="key.has_key" class="badge ok">已配置</span>
        <span v-else class="badge warn">未配置</span>
      </div>

      <div v-if="key.has_key" class="row">
        <span class="k">当前</span>
        <span class="v mono">{{ key.key_hint }}</span>
      </div>

      <div class="edit-row">
        <input
          v-model="keyInput"
          class="inp mono"
          type="password"
          placeholder="sk-..."
          autocomplete="off"
          spellcheck="false"
        />
        <button class="btn" :disabled="!keyInput.trim() || saving" @click="save">
          {{ saving ? "…" : key.has_key ? "更换" : "保存" }}
        </button>
      </div>

      <div class="btn-row">
        <button class="btn ghost" :disabled="!key.has_key || testing" @click="test">
          {{ testing ? "测试中…" : "测试连接" }}
        </button>
        <button class="btn danger" :disabled="!key.has_key || deleting" @click="del">
          {{ deleting ? "…" : "删除" }}
        </button>
      </div>

      <div v-if="testResult" class="result" :class="testResult.ok ? 'ok' : 'bad'">
        {{ testResult.ok ? `连接正常：${testResult.reply || "OK"}` : testResult.msg }}
      </div>
      <div v-if="msg" class="result" :class="msgOk ? 'ok' : 'bad'">{{ msg }}</div>

      <div class="hint">
        Key 加密保存在本机，只有你能用；不会出现在安装包里，也不会写进日志。
        留空不填则 AI 功能不可用，其他功能照常。
      </div>
    </div>

    <div class="sec">
      <div class="sec-title">AI 模型</div>
      <div class="edit-row">
        <input v-model="mCheap" class="inp" placeholder="快捷模型" />
        <input v-model="mStrong" class="inp" placeholder="深度模型" />
      </div>
      <div class="btn-row">
        <button class="btn ghost" @click="saveModels">保存模型设置</button>
      </div>
      <div class="hint">默认 deepseek-chat（快、便宜）/ deepseek-reasoner（深度推理）。</div>
    </div>

    <div class="sec">
      <div class="sec-title">我的用量</div>
      <div class="grid">
        <div class="metric"><div class="k">解读缓存</div><div class="v">{{ usage?.cached_interpretations ?? "-" }}</div></div>
        <div class="metric"><div class="k">对话轮次</div><div class="v">{{ usage?.chat_rounds ?? "-" }}</div></div>
        <div class="metric"><div class="k">本月估算</div><div class="v accent">¥{{ usage?.est_cost_cny ?? "-" }}</div></div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from "vue";
import { api, req } from "../api.js";

const key = ref({ has_key: false, key_hint: "" });
const usage = ref(null);

const keyInput = ref("");
const mCheap = ref("deepseek-chat");
const mStrong = ref("deepseek-reasoner");

const themes = [
  { id: "light", name: "极简亮白", desc: "清爽高对比", bg: "#F3F5F8", accent: "#2563EB" },
  { id: "dark", name: "暗夜终端", desc: "深邃低眩光", bg: "#0B0F17", accent: "#38BDF8" },
  { id: "paper", name: "暖调护眼", desc: "柔和纸感", bg: "#F4EFE6", accent: "#B45309" },
];
const currentTheme = ref(localStorage.getItem("radar_theme") || "light");

function setTheme(id) {
  currentTheme.value = id;
  document.documentElement.setAttribute("data-theme", id);
  localStorage.setItem("radar_theme", id);
}

const probing = ref(false);
const probeItems = ref([]);
const probeErr = ref("");

async function runProbe() {
  probing.value = true;
  probeErr.value = "";
  try {
    const res = await req("/api/system/probe");
    if (Array.isArray(res?.sources)) {
      probeItems.value = res.sources;
    } else if (res && typeof res === "object") {
      probeItems.value = Object.entries(res).map(([name, v]) =>
        typeof v === "object" ? { name, ok: !!v.ok, latency_ms: v.latency_ms, error: v.error } : { name, ok: !!v }
      );
    }
  } catch (e) {
    probeErr.value = e?.message || "自检接口暂不可用";
  } finally {
    probing.value = false;
  }
}

function loadAlertRules() {
  try {
    const raw = localStorage.getItem("radar_alert_rules");
    if (raw) return JSON.parse(raw);
  } catch {}
  return { enabled: true, pctThreshold: 3, pollSec: 15 };
}
const alertRules = ref(loadAlertRules());
const ruleSaved = ref(false);
function saveAlertRules() {
  localStorage.setItem("radar_alert_rules", JSON.stringify(alertRules.value));
  ruleSaved.value = true;
  setTimeout(() => { ruleSaved.value = false; }, 1800);
}

const saving = ref(false);
const deleting = ref(false);
const testing = ref(false);
const msg = ref("");
const msgOk = ref(false);
const testResult = ref(null);

function say(text, ok = false) {
  msg.value = text;
  msgOk.value = ok;
  setTimeout(() => { msg.value = ""; }, 4000);
}

async function load() {
  try { key.value = await api.myKey(); } catch {}
  try { usage.value = await req("/api/ai/usage"); } catch {}
  mCheap.value = key.value.model_cheap || "deepseek-chat";
  mStrong.value = key.value.model_strong || "deepseek-reasoner";
}

async function save() {
  saving.value = true;
  testResult.value = null;
  try {
    key.value = await api.saveKey(keyInput.value.trim());
    keyInput.value = "";
    say("已保存（加密存储）", true);
  } catch (e) {
    say(e.message);
  } finally {
    saving.value = false;
  }
}

async function test() {
  testing.value = true;
  testResult.value = null;
  try {
    const r = await api.testKey();
    testResult.value = r.ok ? { ok: true, reply: r.reply } : { ok: false, msg: r.msg };
  } catch (e) {
    testResult.value = { ok: false, msg: e.message };
  } finally {
    testing.value = false;
  }
}

async function del() {
  if (!confirm("删除后 AI 功能将不可用，确定？")) return;
  deleting.value = true;
  try {
    key.value = await api.delKey();
    say("已删除", true);
  } catch (e) {
    say(e.message);
  } finally {
    deleting.value = false;
  }
}

async function saveModels() {
  try {
    key.value = await api.saveAiSettings({
      model_cheap: mCheap.value.trim() || "deepseek-chat",
      model_strong: mStrong.value.trim() || "deepseek-reasoner",
    });
    say("模型设置已保存", true);
  } catch (e) {
    say(e.message);
  }
}

onMounted(load);
</script>

<style scoped>
.settings { padding: 12px 14px 90px; }
.sec {
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  box-shadow: var(--shadow-card);
  border-radius: 14px;
  padding: 16px;
  margin-bottom: 14px;
}
.sec-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.theme-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}
.theme-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
  padding: 12px 8px;
  border-radius: 12px;
  background: var(--bg-subtle);
  border: 1.5px solid var(--border-color);
  cursor: pointer;
  transition: border-color .15s, transform .15s;
}
.theme-card.active {
  border-color: var(--accent);
  background: var(--accent-dim);
}
.theme-swatch {
  width: 34px;
  height: 22px;
  border-radius: 6px;
  border: 1.5px solid;
  display: flex;
  align-items: center;
  justify-content: center;
}
.theme-dot { width: 8px; height: 8px; border-radius: 50%; }
.theme-name { font-size: 12.5px; font-weight: 600; color: var(--text-primary); }
.theme-desc { font-size: 11px; color: var(--text-2); }
.probe-list { display: flex; flex-direction: column; gap: 8px; }
.probe-row {
  display: flex; align-items: center; justify-content: space-between;
  font-size: 12.5px; padding: 6px 10px; border-radius: 8px;
  background: var(--bg-subtle);
}
.probe-name { color: var(--text-primary); font-weight: 500; }
.rule-field {
  flex: 1; display: flex; flex-direction: column; gap: 4px;
  font-size: 11.5px; color: var(--text-2);
}
.badge {
  font-size: 10.5px;
  padding: 2px 7px;
  border-radius: 999px;
  font-weight: 500;
}
.badge.ok { background: var(--down-bg); color: var(--down); }
.badge.warn { background: rgba(245, 158, 11, 0.16); color: var(--warn); }
.badge.bad { background: var(--up-bg); color: var(--up); }
.row { display: flex; justify-content: space-between; align-items: center; font-size: 13px; padding: 4px 0; }
.k { color: var(--text-2); }
.v { color: var(--text-primary); }
.mono { font-family: ui-monospace, Menlo, monospace; }
.edit-row { display: flex; gap: 8px; margin-top: 8px; }
.inp {
  flex: 1;
  min-width: 0;
  background: var(--bg-subtle);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 9px 11px;
  color: var(--text-primary);
  font-size: 13px;
  outline: none;
}
.inp:focus { border-color: var(--accent); }
.btn {
  padding: 9px 14px;
  border-radius: 8px;
  background: var(--accent);
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.btn.sm { padding: 5px 10px; font-size: 12px; }
.btn:disabled { opacity: 0.4; }
.btn.ghost {
  background: var(--bg-subtle);
  color: var(--text-primary);
  border: 1px solid var(--border-color);
}
.btn.danger {
  background: var(--up-bg);
  color: var(--up);
  border: 1px solid var(--up);
}
.btn.wide { width: 100%; margin-top: 2px; }
.btn-row { display: flex; gap: 8px; margin-top: 8px; }
.hint {
  color: var(--text-2);
  font-size: 11.5px;
  line-height: 1.65;
  margin-top: 10px;
}
.result {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12.5px;
}
.result.ok { background: rgba(34, 197, 94, 0.12); color: #4ade80; }
.result.bad { background: rgba(239, 68, 68, 0.12); color: #f87171; }
.grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.metric { text-align: center; }
.metric .k { font-size: 11px; }
.metric .v { font-size: 16px; font-weight: 600; margin-top: 3px; }
.accent { color: var(--accent); }
</style>
