/* ECharts helpers (classic script; exposes window.charts).
   Rules: DC colours are fixed per DC (never by rank), one y-axis per chart, 2 px lines, rounded bar ends,
   recessive grid, legend whenever there are 2+ series, crosshair tooltips on lines, per-bar tooltips on bars.
   Charts register a render function so the theme toggle and window resizes can redraw them. */
(function () {
  "use strict";

  const registry = new Map(); // id -> { el, build }

  function css(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function theme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function tokens() {
    return {
      ink: css("--ink"), ink2: css("--ink-2"), muted: css("--ink-muted"), grid: css("--grid"), axis: css("--axis"),
      surface: css("--surface-2"), border: css("--border-strong"), font: css("--font") || "system-ui",
    };
  }

  function base(t, opts) {
    const o = opts || {};
    return {
      animationDuration: 300,
      textStyle: { fontFamily: t.font, color: t.ink2, fontSize: 12 },
      grid: { left: 8, right: 16, top: o.legend === false ? 16 : 40, bottom: 8, containLabel: true },
      legend: o.legend === false ? undefined : {
        top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, itemGap: 16,
        textStyle: { color: t.ink2, fontSize: 12 },
      },
      tooltip: {
        trigger: o.trigger || "axis",
        axisPointer: { type: o.pointer || "line", lineStyle: { color: t.axis }, crossStyle: { color: t.axis }, shadowStyle: { color: "rgba(127,127,127,0.08)" } },
        backgroundColor: t.surface, borderColor: t.border, borderWidth: 1,
        textStyle: { color: t.ink, fontSize: 12 }, extraCssText: "border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.12);",
        valueFormatter: o.valueFormatter,
      },
    };
  }

  function timeAxis(t) {
    return {
      type: "time", axisLine: { lineStyle: { color: t.axis } }, axisTick: { show: false },
      axisLabel: { color: t.muted, hideOverlap: true, formatter: { month: "{MMM}", day: "{d} {MMM}", year: "{yyyy}" } },
      splitLine: { show: false },
    };
  }

  function valueAxis(t, formatter, extra) {
    return Object.assign({
      type: "value", axisLine: { show: false }, axisTick: { show: false },
      axisLabel: { color: t.muted, formatter }, splitLine: { lineStyle: { color: t.grid, width: 1 } },
    }, extra || {});
  }

  function categoryAxis(t, data, extra) {
    return Object.assign({
      type: "category", data, axisLine: { lineStyle: { color: t.axis } }, axisTick: { show: false },
      axisLabel: { color: t.muted, hideOverlap: true },
    }, extra || {});
  }

  function render(id, build) {
    const el = document.getElementById(id);
    if (!el || !window.echarts) return;
    let inst = window.echarts.getInstanceByDom(el);
    if (!inst) inst = window.echarts.init(el, null, { renderer: "svg" });
    registry.set(id, { el, build });
    try {
      inst.setOption(build(tokens(), theme()), true);
      inst.resize();
    } catch (e) {
      console.error("chart " + id + " failed", e);
    }
  }

  function redrawAll() {
    registry.forEach((entry, id) => {
      if (!document.body.contains(entry.el)) { registry.delete(id); return; }
      render(id, entry.build);
    });
  }

  function resizeAll() {
    registry.forEach((entry) => {
      const inst = window.echarts && window.echarts.getInstanceByDom(entry.el);
      if (inst) inst.resize();
    });
  }

  function dispose(id) {
    const entry = registry.get(id);
    if (entry && window.echarts) {
      const inst = window.echarts.getInstanceByDom(entry.el);
      if (inst) inst.dispose();
    }
    registry.delete(id);
  }

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(resizeAll, 120);
  });

  /* Group rows into one series per DC in the fixed DC order. */
  function byDc(rows, xKey, yKey) {
    const groups = {};
    (rows || []).forEach((r) => {
      const dc = r.dc_id;
      if (!groups[dc]) groups[dc] = [];
      groups[dc].push([r[xKey], r[yKey] === null || r[yKey] === undefined ? null : Number(r[yKey])]);
    });
    const order = window.fmt.DC_ORDER.filter((d) => groups[d]).concat(Object.keys(groups).filter((d) => !window.fmt.DC_ORDER.includes(d)));
    return order.map((dc) => ({ dc, data: groups[dc].sort((a, b) => String(a[0]).localeCompare(String(b[0]))) }));
  }

  function lineByDc(id, rows, xKey, yKey, yFormatter) {
    render(id, (t, th) => {
      const groups = byDc(rows, xKey, yKey);
      const o = base(t, { legend: groups.length > 1, valueFormatter: yFormatter });
      o.xAxis = timeAxis(t);
      o.yAxis = valueAxis(t, yFormatter, { scale: true });
      o.series = groups.map((g) => ({
        name: window.fmt.dcName(g.dc), type: "line", data: g.data, showSymbol: false, symbolSize: 8,
        lineStyle: { width: 2, color: window.fmt.dcColor(g.dc, th) }, itemStyle: { color: window.fmt.dcColor(g.dc, th) },
        emphasis: { focus: "series" },
      }));
      return o;
    });
  }

  /* Stacked weekly bars by DC (same unit across stacks; 2 px surface gap between segments). */
  function stackedByDc(id, rows, xKey, yKey, yFormatter) {
    render(id, (t, th) => {
      const groups = byDc(rows, xKey, yKey);
      const weeks = Array.from(new Set((rows || []).map((r) => r[xKey]))).sort();
      const o = base(t, { legend: groups.length > 1, valueFormatter: yFormatter, pointer: "shadow" });
      o.xAxis = categoryAxis(t, weeks, { axisLabel: { color: t.muted, hideOverlap: true, formatter: (v) => window.fmt.shortDate(v) } });
      o.yAxis = valueAxis(t, yFormatter);
      o.series = groups.map((g) => {
        const m = new Map(g.data);
        return {
          name: window.fmt.dcName(g.dc), type: "bar", stack: "dc", barMaxWidth: 28,
          data: weeks.map((w) => (m.has(w) ? m.get(w) : 0)),
          itemStyle: { color: window.fmt.dcColor(g.dc, th), borderColor: t.surface, borderWidth: 1, borderRadius: [3, 3, 0, 0] },
          emphasis: { focus: "series" },
        };
      });
      return o;
    });
  }

  /* Horizontal bar per DC (single measure, coloured by DC identity). */
  function barByDc(id, rows, yKey, formatter) {
    render(id, (t, th) => {
      const sorted = window.fmt.DC_ORDER.map((dc) => (rows || []).find((r) => r.dc_id === dc)).filter(Boolean);
      const o = base(t, { legend: false, trigger: "item", valueFormatter: formatter });
      o.grid.top = 8;
      o.yAxis = categoryAxis(t, sorted.map((r) => window.fmt.dcName(r.dc_id)), { inverse: true });
      o.xAxis = valueAxis(t, formatter);
      o.series = [{
        type: "bar", barMaxWidth: 18,
        data: sorted.map((r) => ({ value: Number(r[yKey] || 0), itemStyle: { color: window.fmt.dcColor(r.dc_id, th), borderRadius: [0, 4, 4, 0] } })),
        label: { show: true, position: "right", color: t.ink2, formatter: (p) => formatter(p.value) },
      }];
      return o;
    });
  }

  /* SKU detail: projected on hand per DC with inbound arrivals marked as points on the line. */
  function projection(id, perDc, valueKey) {
    render(id, (t, th) => {
      const key = valueKey || "on_hand";
      const series = [];
      const sorted = (perDc || []).slice().sort((a, b) => window.fmt.DC_ORDER.indexOf(a.dc_id) - window.fmt.DC_ORDER.indexOf(b.dc_id));
      sorted.forEach((d) => {
        const color = window.fmt.dcColor(d.dc_id, th);
        const days = d.days || [];
        series.push({
          name: window.fmt.dcName(d.dc_id), type: "line", showSymbol: false, step: "end",
          data: days.map((x) => [x.date, Number(x[key] || 0)]),
          lineStyle: { width: 2, color }, itemStyle: { color },
        });
        const inbound = days.filter((x) => Number(x.inbound || 0) > 0);
        if (inbound.length) {
          series.push({
            name: window.fmt.dcName(d.dc_id) + " inbound", type: "scatter", symbol: "triangle", symbolSize: 10,
            data: inbound.map((x) => ({ value: [x.date, Number(x[key] || 0)], inbound: Number(x.inbound) })),
            itemStyle: { color, borderColor: t.surface, borderWidth: 2 },
            tooltip: { trigger: "item", formatter: (p) => p.seriesName + "<br>" + window.fmt.date(p.value[0]) + ": +" + window.fmt.num(p.data.inbound) + " units arrive" },
          });
        }
      });
      const o = base(t, { legend: true, valueFormatter: (v) => window.fmt.num(v) + " units" });
      o.legend.data = sorted.map((d) => window.fmt.dcName(d.dc_id));
      o.xAxis = timeAxis(t);
      o.yAxis = valueAxis(t, (v) => window.fmt.compactNum(v), { min: 0 });
      o.series = series;
      return o;
    });
  }

  window.charts = { render, redrawAll, resizeAll, dispose, lineByDc, stackedByDc, barByDc, projection, theme };
})();
