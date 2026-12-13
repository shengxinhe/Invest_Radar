import { onBeforeUnmount, onMounted, watch } from 'vue'

const THEME_STYLES = {
  dark: {
    grid: 'rgba(255,255,255,0.06)',
    axisText: '#94A3B8',
    crosshairLabel: '#1E293B',
    crosshairText: '#E2E8F0',
  },
  light: {
    grid: 'rgba(15,23,42,0.06)',
    axisText: '#64748B',
    crosshairLabel: '#F1F5F9',
    crosshairText: '#334155',
  },
}

function resolveTheme() {
  if (typeof document === 'undefined') return 'light'
  const attr = document.documentElement.getAttribute('data-theme')
  if (attr === 'dark') return 'dark'
  return 'light'
}

function buildStyles(theme) {
  const palette = THEME_STYLES[theme] || THEME_STYLES.light
  return {
    grid: {
      horizontal: { color: palette.grid },
      vertical: { color: palette.grid },
    },
    candle: {
      priceMark: {
        last: {
          text: { color: palette.axisText },
        },
      },
      tooltip: {
        text: { color: palette.axisText },
      },
    },
    xAxis: {
      axisLine: { color: palette.grid },
      tickLine: { color: palette.grid },
      tickText: { color: palette.axisText },
    },
    yAxis: {
      axisLine: { color: palette.grid },
      tickLine: { color: palette.grid },
      tickText: { color: palette.axisText },
    },
    crosshair: {
      horizontal: {
        line: { color: palette.axisText },
        text: {
          backgroundColor: palette.crosshairLabel,
          color: palette.crosshairText,
        },
      },
      vertical: {
        line: { color: palette.axisText },
        text: {
          backgroundColor: palette.crosshairLabel,
          color: palette.crosshairText,
        },
      },
    },
  }
}

export function useKline(options = {}) {
  const { chartRef, chart: externalChart } = options

  let chart = externalChart || null
  let observer = null
  let currentTheme = 'light'
  let disposed = false

  function getChart() {
    if (chart) return chart
    const el = chartRef && chartRef.value
    if (el && typeof el.getChart === 'function') {
      chart = el.getChart()
    }
    return chart
  }

  function applyTheme(theme) {
    const instance = getChart()
    if (!instance || typeof instance.setStyles !== 'function') return
    currentTheme = theme
    try {
      instance.setStyles(buildStyles(theme))
    } catch (e) {
      // ignore style application errors
    }
  }

  function syncTheme() {
    if (disposed) return
    const theme = resolveTheme()
    if (theme !== currentTheme) {
      applyTheme(theme)
    }
  }

  function startObserver() {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
    if (observer) return
    observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        if (mutation.type === 'attributes' && mutation.attributeName === 'data-theme') {
          syncTheme()
          break
        }
      }
    })
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    })
  }

  function stopObserver() {
    if (observer) {
      observer.disconnect()
      observer = null
    }
  }

  function dispose() {
    disposed = true
    stopObserver()
    chart = null
  }

  onMounted(() => {
    currentTheme = resolveTheme()
    applyTheme(currentTheme)
    startObserver()
  })

  if (chartRef && typeof watch === 'function') {
    watch(
      () => (chartRef.value ? chartRef.value.getChart && chartRef.value.getChart() : null),
      (instance) => {
        if (instance) {
          chart = instance
          applyTheme(currentTheme)
        }
      },
      { immediate: false }
    )
  }

  onBeforeUnmount(() => {
    dispose()
  })

  return {
    applyTheme,
    syncTheme,
    dispose,
    getChart,
  }
}

export default useKline
