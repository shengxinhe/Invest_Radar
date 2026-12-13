import { init, dispose } from "klinecharts";

export function useKline(elRef) {
  let chart = null;
  let themeObserver = null;

  const getThemeStyles = () => {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    return {
      grid: {
        show: true,
        horizontal: { color: isDark ? "rgba(255,255,255,0.06)" : "rgba(15,23,42,0.06)" },
        vertical: { color: isDark ? "rgba(255,255,255,0.06)" : "rgba(15,23,42,0.06)" },
      },
      xAxis: {
        axisLine: { color: isDark ? "rgba(148,163,184,0.2)" : "rgba(15,23,42,0.12)" },
        tickText: { color: isDark ? "#94A3B8" : "#64748B" },
      },
      yAxis: {
        axisLine: { color: isDark ? "rgba(148,163,184,0.2)" : "rgba(15,23,42,0.12)" },
        tickText: { color: isDark ? "#94A3B8" : "#64748B" },
      },
      crosshair: {
        horizontal: {
          line: { color: isDark ? "#38BDF8" : "#2563EB", style: "dashed" },
          text: {
            backgroundColor: isDark ? "#131A26" : "#0F172A",
            borderColor: isDark ? "#38BDF8" : "#2563EB",
            color: "#F8FAFC",
          },
        },
        vertical: {
          line: { color: isDark ? "#38BDF8" : "#2563EB", style: "dashed" },
          text: {
            backgroundColor: isDark ? "#131A26" : "#0F172A",
            borderColor: isDark ? "#38BDF8" : "#2563EB",
            color: "#F8FAFC",
          },
        },
      },
    };
  };

  const applyThemeStyles = () => {
    if (!chart) return;
    chart.setStyles(getThemeStyles());
  };

  const initChart = () => {
    if (!elRef.value || chart) return chart;
    const tStyles = getThemeStyles();
    chart = init(elRef.value, {
      locale: "zh-CN",
      timezone: "Asia/Shanghai",
      styles: {
        ...tStyles,
        candle: {
          bar: {
            upColor: "#3DDC97", downColor: "#FF5C7A",
            upBorderColor: "#3DDC97", downBorderColor: "#FF5C7A",
            upWickColor: "#3DDC97", downWickColor: "#FF5C7A",
          },
          priceMark: { last: { show: true } },
        },
        indicator: {
          bars: [
            { upColor: "rgba(61,220,151,.5)", downColor: "rgba(255,92,122,.5)",
              noChangeColor: "rgba(138,143,163,.4)" },
          ],
        },
      },
    });
    if (!themeObserver && typeof MutationObserver !== "undefined") {
      themeObserver = new MutationObserver(() => applyThemeStyles());
      themeObserver.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ["data-theme"],
      });
    }
    return chart;
  };

  const bindCrosshair = (onBar) => {
    if (!chart) return;
    chart.subscribeAction("onCrosshairChange", (data) => {
      if (!data || !data.kLineData) return onBar(null);
      onBar(data.kLineData);
    });
  };

  const load = (bars) => {
    if (!chart) return;
    chart.applyNewData(
      bars.map((b) => ({
        timestamp: b.timestamp, open: b.open, high: b.high,
        low: b.low, close: b.close, volume: b.volume, turnover: b.turnover,
      }))
    );
  };

  const loadTimeline = (points, preClose) => {
    if (!chart) return;
    // 分时：用 close=price 喂给图表（蜡烛退化为线）
    chart.applyNewData(
      points.map((p) => ({
        timestamp: p.timestamp, open: p.price, high: p.price,
        low: p.price, close: p.price, volume: p.volume,
      }))
    );
    // 昨收基准虚线
    if (preClose) {
      chart.createOverlay({
        name: "horizontalStraightLine",
        mode: "normal",
        points: [{ value: preClose }],
        styles: {
          line: { color: "#8A8FA3", style: "dashed", dashValue: [4, 4] },
        },
      });
    }
  };

  const createMA = () => {
    if (!chart) return;
    chart.createIndicator("MA", false, { id: "candle_pane" });
    chart.createIndicator("VOL", false, { id: "vol_pane" });
  };

  const setPeriod = () => {
    if (!chart) return;
    // 切周期时清掉 overlays（昨收线等）
    chart.removeOverlay();
  };

  return {
    initChart, bindCrosshair, load, loadTimeline, createMA, setPeriod,
    getChart: () => chart,
    disposeChart: () => {
      if (themeObserver) {
        themeObserver.disconnect();
        themeObserver = null;
      }
      if (chart && elRef.value) {
        dispose(elRef.value);
        chart = null;
      }
    },
  };
}
