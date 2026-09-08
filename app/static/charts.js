(() => {
  'use strict';
  let modelChart = null;
  let modelSliceIndex = new Map();
  let trendChart = null;
  let trendItems = [];

  // Linear Dark Tech Palette (Sophisticated & Crisp)
  const palette = [
    '#6366f1', // Indigo
    '#38bdf8', // Sky / Cyan
    '#10b981', // Emerald
    '#f59e0b', // Amber
    '#ec4899', // Pink
    '#8b5cf6', // Purple
    '#06b6d4', // Cyan
    '#f97316', // Orange
    '#14b8a6', // Teal
    '#a855f7'  // Violet
  ];

  const compact = value => {
    if (value == null || value === '') return '—';
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    const abs = Math.abs(number);
    if (abs >= 1e9) return `${(number / 1e9).toFixed(2)}B`;
    if (abs >= 1e6) return `${(number / 1e6).toFixed(2)}M`;
    if (abs >= 1e3) return `${(number / 1e3).toFixed(2)}K`;
    return new Intl.NumberFormat('zh-CN').format(number);
  };

  const isYuanLabel = label => ['credits', '¥', '￥', 'cny'].includes(String(label ?? '').trim().toLowerCase());

  // Keep in step with fmtCurrency in app.js: same symbol, same decimals.
  const CURRENCY_SYMBOL = '¥';
  const MONEY_DIGITS = 4;

  const currencyText = (value, label, digits = MONEY_DIGITS) => {
    if (value == null || value === '') return '—';
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    const amount = number.toFixed(digits);
    const withUnit = text => isYuanLabel(label) ? `${CURRENCY_SYMBOL}${text}` : `${text} ${label || ''}`.trim();
    if (number > 0 && Number(amount) === 0) return `<${withUnit(Math.pow(10, -digits).toFixed(digits))}`;
    return withUnit(amount);
  };

  const costText = costs => {
    if (!Array.isArray(costs) || !costs.length) return [];
    const rows = [];
    for (const cost of costs) {
      const labels = Array.isArray(cost.labels) ? cost.labels : [];
      const label = labels[0] || (String(cost.group || '').toUpperCase() === 'CNY' ? 'CNY' : '');
      const prefix = String(cost.group || '').toUpperCase() === 'CNY' ? '' : `${cost.group} `;
      if (Number.isFinite(Number(cost.actual))) rows.push(`${prefix}实际消费: ${currencyText(cost.actual, label)}`);
      if (Number.isFinite(Number(cost.standard))) rows.push(`${prefix}标准消费: ${currencyText(cost.standard, label)}`);
    }
    return rows;
  };

  function ensureChart() {
    if (!window.Chart) throw new Error('Chart.js 未加载');
  }

  // Keep the centre readout (TOTAL) legible while a slice is hovered.
  // The tooltip is wider than the ring's hole, so it cannot sit inside it. It
  // is docked in one fixed slot just below the centre text instead: the same
  // place for every slice, so moving between slices swaps the contents without
  // the panel jumping around. .doughnut-box is sized so that slot fits.
  const CENTRE_CLEARANCE = 34;

  // The docked tooltip has to fit inside the canvas, below the centre. Padding
  // the bottom harder than the top lifts the ring — and its centre — enough to
  // open that slot, so .doughnut-box can stay compact instead of growing a tall
  // unused band above the ring. It also trims the radius, which is wanted here.
  const RING_PADDING = { top: 8, right: 30, bottom: 54, left: 30 };

  // The centre readout is HTML centred on .doughnut-box, so the lopsided
  // padding above would leave it sitting below the ring's real centre. Publish
  // the offset as a custom property and let the stylesheet shift it back.
  const ringCentreOffset = {
    id: 'ringCentreOffset',
    // afterDraw, not afterLayout: the arc has no resolved centre yet at layout
    // time, so reading it there yields NaN.
    afterDraw(chart) {
      const box = chart.canvas.parentElement;
      const arc = chart.getDatasetMeta(0)?.data?.[0];
      if (!box || !arc || !Number.isFinite(arc.y)) return;
      const offset = `${(arc.y - chart.height / 2).toFixed(2)}px`;
      if (box.style.getPropertyValue('--ring-offset-y') === offset) return;
      box.style.setProperty('--ring-offset-y', offset);
    }
  };

  function ensureModelTooltipPositioner() {
    const positioners = window.Chart?.Tooltip?.positioners;
    if (!positioners || positioners.modelAvoidCentre) return;

    positioners.modelAvoidCentre = function (elements) {
      const arc = elements?.[0]?.element;
      if (!arc) return false;

      return {
        x: arc.x,
        y: arc.y + CENTRE_CLEARANCE,
        xAlign: 'center',
        yAlign: 'top'
      };
    };
  }

  function prefersReducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  function doughnutAnimation() {
    if (prefersReducedMotion()) {
      return { animateRotate: false, animateScale: false, duration: 0 };
    }
    return { animateRotate: true, animateScale: true, duration: 650, easing: 'easeOutQuart' };
  }

  function trendAnimation() {
    return prefersReducedMotion() ? { duration: 0 } : { duration: 360, easing: 'easeOutQuart' };
  }

  // Chart.js only fires options.onHover for mousemove, never for mouseout, so a
  // pointer that exits straight through the ring leaves the last slice stuck in
  // its hover state. This listener is the only reliable "hover ended" signal.
  let modelHoverCanvas = null;
  let modelLeaveHandler = null;

  function detachModelLeave() {
    if (modelHoverCanvas && modelLeaveHandler) {
      modelHoverCanvas.removeEventListener('mouseleave', modelLeaveHandler);
    }
    modelHoverCanvas = null;
    modelLeaveHandler = null;
  }

  function destroyModel() {
    detachModelLeave();
    modelSliceIndex = new Map();
    if (modelChart) {
      modelChart.destroy();
      modelChart = null;
    }
  }

  function highlightModelSlice(model) {
    if (!modelChart || model == null || !modelSliceIndex.has(String(model))) {
      if (!modelChart) return;
      modelChart.setActiveElements([]);
      modelChart.tooltip?.setActiveElements([], {});
      modelChart.update('none');
      return;
    }

    const index = modelSliceIndex.get(String(model));
    const arc = modelChart.getDatasetMeta(0)?.data?.[index];
    if (!arc) {
      modelChart.setActiveElements([]);
      modelChart.tooltip?.setActiveElements([], {});
      modelChart.update('none');
      return;
    }

    const elements = [{ datasetIndex: 0, index }];
    modelChart.setActiveElements(elements);
    modelChart.tooltip?.setActiveElements(elements, { x: arc.x, y: arc.y });
    modelChart.update('none');
  }

  function destroyTrend() {
    if (trendChart) {
      trendChart.destroy();
      trendChart = null;
    }
    trendItems = [];
  }

  function modelValue(item, mode) {
    if (mode === 'cost') {
      if (!Array.isArray(item.costs) || item.costs.length !== 1) return null;
      const actual = Number(item.costs[0].actual);
      return Number.isFinite(actual) ? actual : null;
    }
    const tokens = Number(item.total_tokens);
    return Number.isFinite(tokens) ? tokens : 0;
  }

  function modelTooltipLines(item, mode, value) {
    const cacheHitRate = item.cache_hit_rate == null || item.cache_hit_rate === '' || !Number.isFinite(Number(item.cache_hit_rate))
      ? '—'
      : `${Number(item.cache_hit_rate).toFixed(1)}%`;
    if (mode !== 'cost') {
      return [
        ` 用量: ${compact(value)} Tokens`,
        ` 输入 Tokens: ${compact(item.input_tokens)} Tokens`,
        ` 输出 Tokens: ${compact(item.output_tokens)} Tokens`,
        ` 缓存创建: ${compact(item.cache_creation_tokens)} Tokens`,
        ` 缓存读取: ${compact(item.cache_read_tokens)} Tokens`,
        ` 缓存命中率: ${cacheHitRate}`
      ];
    }
    const cost = Array.isArray(item.costs) && item.costs.length === 1 ? item.costs[0] : null;
    const labels = Array.isArray(cost?.labels) ? cost.labels : [];
    const label = labels[0] || '';
    const breakdown = cost?.actual_breakdown || {};
    return [
      ` 实际消费: ${currencyText(value, label)}`,
      ` 输入 Tokens: ${currencyText(breakdown.input, label)}`,
      ` 输出 Tokens: ${currencyText(breakdown.output, label)}`,
      ` 缓存创建: ${currencyText(breakdown.cache_creation, label)}`,
      ` 缓存读取: ${currencyText(breakdown.cache_read, label)}`,
      ` 缓存命中率: ${cacheHitRate}`
    ];
  }

  // The doughnut slices and the breakdown table share one colour assignment.
  // It is keyed by model name, so rows the chart drops (zero/unknown value)
  // can never shift the mapping out of step with the table.
  function modelChartRows(items, mode) {
    return (items || []).map(item => ({ item, value: modelValue(item, mode) }))
      .filter(row => row.value != null && row.value > 0)
      .map((row, index) => ({ ...row, color: palette[index % palette.length] }));
  }

  function modelColors(items, mode) {
    return new Map(modelChartRows(items, mode).map(row => [String(row.item.model), row.color]));
  }

  function renderModelDistribution(canvas, items, mode, { onHoverModel = null, onSelectModel = null } = {}) {
    ensureChart();
    ensureModelTooltipPositioner();
    destroyModel();
    const rows = modelChartRows(items, mode);
    if (!rows.length) return false;
    modelSliceIndex = new Map();
    rows.forEach((row, index) => modelSliceIndex.set(String(row.item.model), index));

    const labels = rows.map(row => row.item.model);
    const data = rows.map(row => row.value);
    const backgroundColor = rows.map(row => row.color);

    modelChart = new Chart(canvas, {
      type: 'doughnut',
      plugins: [ringCentreOffset],
      data: {
        labels,
        datasets: [{
          data,
          backgroundColor,
          borderColor: '#0f1422',
          borderWidth: 2,
          borderRadius: 4,
          hoverOffset: 6
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: '68%',
        layout: { padding: RING_PADDING },
        animation: doughnutAnimation(),
        // The breakdown table already names every model in a matching colour,
        // so a legend here would be a third copy of the same list.
        onHover(event, active) {
          if (!onHoverModel) return;
          const index = active?.[0]?.index;
          onHoverModel(index == null ? null : String(rows[index].item.model));
        },
        onClick(event, active) {
          if (!onSelectModel) return;
          const index = active?.[0]?.index;
          if (index == null) return;
          onSelectModel(String(rows[index].item.model));
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            position: 'modelAvoidCentre',
            // The anchor is a parking spot, not a point on the slice, so a
            // caret would be pointing at nothing.
            caretSize: 0,
            backgroundColor: 'rgba(12, 16, 26, 0.95)',
            borderColor: 'rgba(255, 255, 255, 0.12)',
            borderWidth: 1,
            padding: 11,
            cornerRadius: 8,
            titleColor: '#ffffff',
            titleFont: { family: "'JetBrains Mono', monospace", size: 12, weight: 'bold' },
            bodyColor: '#cbd5e1',
            bodyFont: { family: "'JetBrains Mono', monospace", size: 11 },
            callbacks: {
              label(context) {
                const row = rows[context.dataIndex];
                return row ? modelTooltipLines(row.item, mode, context.raw) : [];
              }
            }
          }
        }
      }
    });

    if (onHoverModel) {
      modelHoverCanvas = canvas;
      modelLeaveHandler = () => onHoverModel(null);
      canvas.addEventListener('mouseleave', modelLeaveHandler);
    }
    return true;
  }

  function makeGradient(ctx, chartArea, startColor, endColor = 'rgba(0,0,0,0)') {
    if (!chartArea) return startColor;
    const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
    gradient.addColorStop(0, startColor);
    gradient.addColorStop(1, endColor);
    return gradient;
  }

  function trendSeries(items) {
    const common = {
      type: 'line',
      tension: 0.35,
      pointRadius: 0,
      pointHitRadius: 7,
      pointHoverRadius: 5,
      pointBackgroundColor: '#ffffff',
      borderWidth: 2,
      fill: true
    };

    return [
      {
        ...common,
        label: '输入 Tokens',
        data: items.map(item => item.input_tokens || 0),
        borderColor: '#38bdf8',
        backgroundColor: context => {
          const { chart } = context;
          const { ctx, chartArea } = chart;
          return makeGradient(ctx, chartArea, 'rgba(56, 189, 248, 0.18)', 'rgba(56, 189, 248, 0.0)');
        },
        yAxisID: 'y'
      },
      {
        ...common,
        label: '输出 Tokens',
        data: items.map(item => item.output_tokens || 0),
        borderColor: '#10b981',
        backgroundColor: context => {
          const { chart } = context;
          const { ctx, chartArea } = chart;
          return makeGradient(ctx, chartArea, 'rgba(16, 185, 129, 0.18)', 'rgba(16, 185, 129, 0.0)');
        },
        yAxisID: 'y'
      },
      {
        ...common,
        label: '缓存创建',
        data: items.map(item => item.cache_creation_tokens || 0),
        borderColor: '#f59e0b',
        backgroundColor: context => {
          const { chart } = context;
          const { ctx, chartArea } = chart;
          return makeGradient(ctx, chartArea, 'rgba(245, 158, 11, 0.14)', 'rgba(245, 158, 11, 0.0)');
        },
        yAxisID: 'y'
      },
      {
        ...common,
        label: '缓存读取',
        data: items.map(item => item.cache_read_tokens || 0),
        borderColor: '#06b6d4',
        backgroundColor: context => {
          const { chart } = context;
          const { ctx, chartArea } = chart;
          return makeGradient(ctx, chartArea, 'rgba(6, 182, 212, 0.14)', 'rgba(6, 182, 212, 0.0)');
        },
        yAxisID: 'y'
      },
      {
        ...common,
        label: '缓存命中率',
        data: items.map(item => item.cache_hit_rate || 0),
        borderColor: '#a855f7',
        backgroundColor: 'transparent',
        borderDash: [5, 5],
        borderWidth: 2,
        fill: false,
        pointRadius: 0,
        yAxisID: 'yPercent'
      }
    ];
  }

  function renderTokenTrend(canvas, items) {
    ensureChart();
    if (!Array.isArray(items) || !items.length) {
      destroyTrend();
      return false;
    }
    trendItems = items;
    const labels = items.map(item => item.date);
    const series = trendSeries(items);

    if (trendChart) {
      trendChart.data.labels = labels;
      series.forEach((next, index) => {
        const current = trendChart.data.datasets[index];
        if (current) current.data = next.data;
      });
      trendChart.options.animation = trendAnimation();
      trendChart.update(prefersReducedMotion() ? 'none' : undefined);
      return true;
    }

    trendChart = new Chart(canvas, {
      type: 'line',
      data: { labels, datasets: series },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: trendAnimation(),
        animations: { active: { duration: 0 } },
        transitions: { active: { animation: { duration: 0 } } },
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            type: 'category',
            ticks: {
              color: '#8492a6',
              font: { family: "'JetBrains Mono', monospace", size: 11 },
              maxRotation: 0,
              autoSkip: true
            },
            grid: { color: 'rgba(255, 255, 255, 0.04)' }
          },
          y: {
            beginAtZero: true,
            position: 'left',
            ticks: {
              color: '#8492a6',
              font: { family: "'JetBrains Mono', monospace", size: 11 },
              callback: value => compact(value)
            },
            grid: { color: 'rgba(255, 255, 255, 0.05)' }
          },
          yPercent: {
            min: 0,
            max: 100,
            position: 'right',
            ticks: {
              color: '#c084fc',
              font: { family: "'JetBrains Mono', monospace", size: 11 },
              callback: value => `${value}%`
            },
            grid: { drawOnChartArea: false }
          }
        },
        plugins: {
          legend: {
            position: 'top',
            labels: {
              color: '#cbd5e1',
              usePointStyle: true,
              pointStyle: 'circle',
              boxWidth: 7,
              boxHeight: 7,
              padding: 16,
              font: { family: "'Inter', -apple-system, sans-serif", size: 11, weight: '500' }
            }
          },
          tooltip: {
            animation: { duration: 0 },
            backgroundColor: 'rgba(12, 16, 26, 0.95)',
            borderColor: 'rgba(255, 255, 255, 0.12)',
            borderWidth: 1,
            padding: 12,
            cornerRadius: 10,
            titleColor: '#ffffff',
            titleFont: { family: "'JetBrains Mono', monospace", size: 12, weight: 'bold' },
            bodyColor: '#cbd5e1',
            bodyFont: { family: "'JetBrains Mono', monospace", size: 11 },
            boxPadding: 4,
            usePointStyle: true,
            callbacks: {
              label(context) {
                return context.dataset.yAxisID === 'yPercent'
                  ? ` ${context.dataset.label}: ${Number(context.raw).toFixed(1)}%`
                  : ` ${context.dataset.label}: ${compact(context.raw)}`;
              },
              footer(contexts) {
                const index = contexts?.[0]?.dataIndex;
                return index == null ? [] : costText(trendItems[index]?.costs);
              }
            }
          }
        }
      }
    });
    return true;
  }

  window.DashboardCharts = {
    renderModelDistribution,
    renderTokenTrend,
    modelColors,
    highlightModelSlice,
    destroyModel,
    destroyTrend
  };
})();
