<script setup>
import { ref, reactive, onMounted } from 'vue'

const feedListRef = ref(null)
const feedSectionRef = ref(null)

const pulse = reactive({
  risk: 0,
  positive: 0
})

const toast = reactive({
  visible: false,
  message: '',
  timer: null
})

function showToast(message) {
  toast.message = message
  toast.visible = true
  if (toast.timer) {
    clearTimeout(toast.timer)
  }
  toast.timer = setTimeout(() => {
    toast.visible = false
    toast.timer = null
  }, 2000)
}

function jumpToTodayRadar() {
  if (pulse.risk + pulse.positive === 0) {
    showToast('今日暂无雷达异动')
    return
  }
  feedListRef.value?.focusToday()
  feedSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

onMounted(() => {
  const theme = localStorage.getItem('radar_theme') || 'light'
  document.documentElement.setAttribute('data-theme', theme)
})
</script>

<template>
  <div class="app">
    <section class="bento-grid">
      <div class="bento-card today-radar-card" @click="jumpToTodayRadar">
        <div class="card-header">
          <h3 class="card-title">今日雷达异动</h3>
        </div>
        <div class="card-body">
          <div class="pulse-stats">
            <div class="pulse-item risk">
              <span class="pulse-label">风险</span>
              <span class="pulse-value">{{ pulse.risk }}</span>
            </div>
            <div class="pulse-item positive">
              <span class="pulse-label">利好</span>
              <span class="pulse-value">{{ pulse.positive }}</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section ref="feedSectionRef" class="feed-section">
      <FeedList ref="feedListRef" />
    </section>

    <transition name="toast-fade">
      <div v-if="toast.visible" class="toast">{{ toast.message }}</div>
    </transition>
  </div>
</template>

<style scoped>
.app {
  min-height: 100vh;
  padding: 16px;
  box-sizing: border-box;
}

.bento-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 16px;
  margin-bottom: 24px;
}

.bento-card {
  background: var(--card-bg, #ffffff);
  border-radius: 16px;
  padding: 20px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
  transition: transform 0.2s ease, box-shadow 0.2s ease;
}

.today-radar-card {
  cursor: pointer;
}

.today-radar-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.1);
}

.card-header {
  margin-bottom: 12px;
}

.card-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary, #1f2937);
}

.pulse-stats {
  display: flex;
  gap: 24px;
}

.pulse-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.pulse-label {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}

.pulse-value {
  font-size: 24px;
  font-weight: 700;
}

.pulse-item.risk .pulse-value {
  color: #ef4444;
}

.pulse-item.positive .pulse-value {
  color: #10b981;
}

.feed-section {
  scroll-margin-top: 16px;
}

.toast {
  position: fixed;
  left: 50%;
  bottom: 48px;
  transform: translateX(-50%);
  background: rgba(31, 41, 55, 0.92);
  color: #ffffff;
  padding: 10px 20px;
  border-radius: 999px;
  font-size: 14px;
  z-index: 9999;
  pointer-events: none;
}

.toast-fade-enter-active,
.toast-fade-leave-active {
  transition: opacity 0.25s ease, transform 0.25s ease;
}

.toast-fade-enter-from,
.toast-fade-leave-to {
  opacity: 0;
  transform: translateX(-50%) translateY(8px);
}
</style>
