(() => {
  'use strict';
  let modelChart = null;
  let trendChart = null;
  let trendItems = [];
  const palette = ['#3b82f6','#10b981','#f59e0b','#8b5cf6','#06b6d4','#ef4444','#84cc16','#f97316','#14b8a6','#a855f7'];
  const compact = value => {
    const number = Number(value); if (!Number.isFinite(number)) return '—'; const abs = Math.abs(number);
    if (abs >= 1e9) return `${(number / 1e9).toFixed(2)}B`; if (abs >= 1e6) return `${(number / 1e6).toFixed(2)}M`; if (abs >= 1e3) return `${(number / 1e3).toFixed(2)}K`;
    return new Intl.NumberFormat('zh-CN').format(number);
  };
  const isYuanLabel = label => ['credits','¥','￥','cny'].includes(String(label ?? '').trim().toLowerCase());
  const currencyText = (value, label, digits = 5) => {
    const number = Number(value); if (!Number.isFinite(number)) return '—'; const amount = number.toFixed(digits);
    return isYuanLabel(label) ? `￥${amount}` : `${amount} ${label || ''}`.trim();
  };
  const costText = costs => {
    if (!Array.isArray(costs) || !costs.length) return []; const rows = [];
    for (const cost of costs) {
      const labels = Array.isArray(cost.labels) ? cost.labels : [];
      const label = labels[0] || (String(cost.group || '').toUpperCase() === 'CNY' ? '￥' : '');
      const prefix = String(cost.group || '').toUpperCase() === 'CNY' ? '' : `${cost.group} `;
      if (Number.isFinite(Number(cost.actual))) rows.push(`${prefix}Actual: ${currencyText(cost.actual, label)}`);
      if (Number.isFinite(Number(cost.standard))) rows.push(`${prefix}Standard: ${currencyText(cost.standard, label)}`);
    }
    return rows;
  };
  function ensureChart() { if (!window.Chart) throw new Error('Chart.js 未加载'); }
  function destroyModel() { if (modelChart) { modelChart.destroy(); modelChart = null; } }
  function destroyTrend() { if (trendChart) { trendChart.destroy(); trendChart = null; } trendItems = []; }
  function modelValue(item, mode) {
    if (mode === 'cost') { if (!Array.isArray(item.costs) || item.costs.length !== 1) return null; const actual = Number(item.costs[0].actual); return Number.isFinite(actual) ? actual : null; }
    const tokens = Number(item.total_tokens); return Number.isFinite(tokens) ? tokens : 0;
  }
  function renderModelDistribution(canvas, items, mode) {
    ensureChart(); destroyModel(); const rows = (items || []).map(item => ({item, value: modelValue(item, mode)})).filter(row => row.value != null && row.value > 0); if (!rows.length) return false;
    modelChart = new Chart(canvas, {type:'doughnut',data:{labels:rows.map(row=>row.item.model),datasets:[{data:rows.map(row=>row.value),backgroundColor:rows.map((_,i)=>palette[i%palette.length]),borderColor:'#11161f',borderWidth:3,hoverOffset:5}]},options:{responsive:true,maintainAspectRatio:false,cutout:'66%',plugins:{legend:{position:'bottom',labels:{color:'#cbd5e1',usePointStyle:true,boxWidth:8,padding:14}},tooltip:{callbacks:{label(context){const value=context.raw;return mode==='cost'?`${context.label}: ￥${Number(value).toFixed(5)}`:`${context.label}: ${compact(value)} Tokens`;}}}}}});
    return true;
  }
  function trendSeries(items) {
    const common={type:'line',tension:.3,pointRadius:3,pointHoverRadius:5,borderWidth:2,fill:true};
    return [
      {...common,label:'输入 Tokens',data:items.map(item=>item.input_tokens||0),borderColor:'#3b82f6',backgroundColor:'rgba(59,130,246,.10)',yAxisID:'y'},
      {...common,label:'输出 Tokens',data:items.map(item=>item.output_tokens||0),borderColor:'#10b981',backgroundColor:'rgba(16,185,129,.08)',yAxisID:'y'},
      {...common,label:'缓存创建',data:items.map(item=>item.cache_creation_tokens||0),borderColor:'#f59e0b',backgroundColor:'rgba(245,158,11,.08)',yAxisID:'y'},
      {...common,label:'缓存读取',data:items.map(item=>item.cache_read_tokens||0),borderColor:'#06b6d4',backgroundColor:'rgba(6,182,212,.08)',yAxisID:'y'},
      {...common,label:'缓存命中率',data:items.map(item=>item.cache_hit_rate||0),borderColor:'#8b5cf6',backgroundColor:'transparent',borderDash:[5,5],fill:false,yAxisID:'yPercent'}
    ];
  }
  function renderTokenTrend(canvas, items) {
    ensureChart();
    if (!Array.isArray(items) || !items.length) { destroyTrend(); return false; }
    trendItems = items;
    const labels = items.map(item=>item.date);
    const series = trendSeries(items);
    if (trendChart) {
      trendChart.data.labels = labels;
      series.forEach((next,index) => {
        const current = trendChart.data.datasets[index];
        if (current) current.data = next.data;
      });
      trendChart.update();
      return true;
    }
    trendChart = new Chart(canvas,{type:'line',data:{labels,datasets:series},options:{responsive:true,maintainAspectRatio:false,animation:{duration:320,easing:'easeOutQuart'},interaction:{mode:'index',intersect:false},scales:{x:{type:'category',ticks:{color:'#8f9bad',maxRotation:0,autoSkip:true},grid:{color:'rgba(143,155,173,.08)'}},y:{beginAtZero:true,position:'left',ticks:{color:'#8f9bad',callback:value=>compact(value)},grid:{color:'rgba(143,155,173,.10)'}},yPercent:{min:0,max:100,position:'right',ticks:{color:'#a78bfa',callback:value=>`${value}%`},grid:{drawOnChartArea:false}}},plugins:{legend:{position:'top',labels:{color:'#cbd5e1',usePointStyle:true,boxWidth:8,padding:16}},tooltip:{callbacks:{label(context){return context.dataset.yAxisID==='yPercent'?`${context.dataset.label}: ${Number(context.raw).toFixed(1)}%`:`${context.dataset.label}: ${compact(context.raw)}`;},footer(contexts){const index=contexts?.[0]?.dataIndex;return index==null?[]:costText(trendItems[index]?.costs);}}}}}});
    return true;
  }
  window.DashboardCharts={renderModelDistribution,renderTokenTrend,destroyModel,destroyTrend};
})();
