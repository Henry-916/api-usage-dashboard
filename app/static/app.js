'use strict';

// DOM Selectors
const cards = document.querySelector('#cards');
const usageBody = document.querySelector('#usageBody');
const usagePagination = document.querySelector('#usagePagination');
const usagePaginationSummary = document.querySelector('#usagePaginationSummary');
const usagePageNumbers = document.querySelector('#usagePageNumbers');
const usagePrevPage = document.querySelector('#usagePrevPage');
const usageNextPage = document.querySelector('#usageNextPage');
const usageModelFilter = document.querySelector('#usageModelFilter');
const modelBody = document.querySelector('#modelBody');
const refreshBtn = document.querySelector('#refreshBtn');
const updatedAt = document.querySelector('#updatedAt');
const notice = document.querySelector('#notice');
const modelError = document.querySelector('#modelError');
const trendError = document.querySelector('#trendError');
const usageError = document.querySelector('#usageError');
const modelRange = document.querySelector('#modelRange');
const trendRange = document.querySelector('#trendRange');
const modelSelect = document.querySelector('#modelSelect');
const modeTokenBtn = document.querySelector('#modeTokenBtn');
const modeCostBtn = document.querySelector('#modeCostBtn');
const modelEmpty = document.querySelector('#modelEmpty');
const trendEmpty = document.querySelector('#trendEmpty');
const modelCanvas = document.querySelector('#modelChart');
const trendCanvas = document.querySelector('#trendChart');
const trendBox = document.querySelector('.trend-box');

const summaryCost = document.querySelector('#summaryCost');
const summaryRequests = document.querySelector('#summaryRequests');
const summaryTokens = document.querySelector('#summaryTokens');

const modelCenterStat = document.querySelector('#modelCenterStat');
const modelCenterValue = document.querySelector('#modelCenterValue');
const modelCenterUnit = document.querySelector('#modelCenterUnit');

// State
const state = {
  modelResponse: null,
  modelMode: 'token',
  selectedModel: null,
  trendController: null,
  trendSequence: 0,
  trendInFlight: false,
  trendLoadingTimer: null,
  modelTableAnimationTimer: null,
  usageItems: [],
  usagePage: 1,
  usagePageSize: 15,
  usageSequence: 0,
  usageModelFilter: '',
  providerStatus: new Map(),
  hoveredModel: null
};

const STORAGE_MODEL_KEY = 'api-usage-dashboard.selected-trend-model';
const STORAGE_ALL_MODELS_KEY = 'api-usage-dashboard.selected-trend-all-models';
const TrendSelection = window.DashboardTrendSelection;
const TrendCache = window.DashboardTrendCache;
const DashboardScheduling = window.DashboardScheduling;
const trendCache = TrendCache.createTrendCache();
const ALL_MODELS_SELECTION = TrendSelection.ALL_MODELS_SELECTION;

// Formatters & Utilities
const isFiniteNumber = value => value !== null && value !== '' && Number.isFinite(Number(value));
const isYuanLabel = label => ['credits', '¥', '￥', 'cny'].includes(String(label ?? '').trim().toLowerCase());

function prefersReducedMotion() {
  return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
}

function providerBrandClass(item) {
  const rawSlug = String(item?.provider || item?.slug || '').trim().toLowerCase();
  const rawName = String(item?.provider_name || item?.name || '').trim().toLowerCase();
  const combined = `${rawSlug} ${rawName}`;
  if (combined.includes('uu')) return 'brand-uu-api';
  if (combined.includes('yundu') || combined.includes('云渡')) return 'brand-yundu';
  if (combined.includes('mytokk') || combined.includes('tokk')) return 'brand-mytokk';
  return 'brand-default';
}

function animateCountUp(element, targetVal, { formatter = val => String(Math.round(val)), duration = 600, fallback = '—', animate = false } = {}) {
  if (!element) return;
  if (!isFiniteNumber(targetVal)) {
    if (element._currentAnimation) cancelAnimationFrame(element._currentAnimation);
    element._currentAnimation = null;
    element._currentVal = null;
    element.textContent = fallback;
    return;
  }
  const end = Number(targetVal);
  if (!animate || prefersReducedMotion()) {
    if (element._currentAnimation) cancelAnimationFrame(element._currentAnimation);
    element._currentAnimation = null;
    element._currentVal = end;
    element.textContent = formatter(end);
    return;
  }
  const start = isFiniteNumber(element._currentVal) ? Number(element._currentVal) : 0;
  const startTime = performance.now();
  element._currentVal = end;

  function step(now) {
    const elapsed = now - startTime;
    const progress = Math.min(1, Math.max(0, elapsed / duration));
    const ease = 1 - Math.pow(1 - progress, 3);
    const current = start + (end - start) * ease;
    element.textContent = formatter(current);
    if (progress < 1) {
      element._currentAnimation = requestAnimationFrame(step);
    } else {
      element.textContent = formatter(end);
      element._currentAnimation = null;
    }
  }
  if (element._currentAnimation) cancelAnimationFrame(element._currentAnimation);
  element._currentAnimation = requestAnimationFrame(step);
}

function renderSkeletonSummary() {
  summaryCost.innerHTML = '<span class="shimmer-placeholder shimmer-summary-num"></span>';
  summaryRequests.innerHTML = '<span class="shimmer-placeholder shimmer-summary-num"></span>';
  summaryTokens.innerHTML = '<span class="shimmer-placeholder shimmer-summary-num"></span>';
}

function renderSkeletonCards() {
  cards.innerHTML = [1, 2, 3].map(() => `
    <article class="card brand-default">
      <div class="card-top">
        <div>
          <span class="shimmer-placeholder shimmer-card-title"></span>
        </div>
        <span class="status skeleton-status"></span>
      </div>
      <div class="shimmer-placeholder shimmer-card-balance"></div>
      <div class="shimmer-placeholder shimmer-card-sublabel"></div>
      <div class="metric-grid">
        <div class="shimmer-placeholder shimmer-metric-block"></div>
        <div class="shimmer-placeholder shimmer-metric-block"></div>
        <div class="shimmer-placeholder shimmer-metric-block"></div>
      </div>
      <div class="card-auth">
        <span class="shimmer-placeholder shimmer-card-sublabel"></span>
      </div>
    </article>
  `).join('');
}

// Every money value on the page uses the same symbol and the same number of
// decimals, so figures stay comparable across panels.
const CURRENCY_SYMBOL = '¥';
const MONEY_DIGITS = 4;

const fmtCurrency = (value, label, digits = MONEY_DIGITS) => {
  if (!isFiniteNumber(value)) return '—';
  const number = Number(value);
  const amount = number.toFixed(digits);
  const withUnit = text => isYuanLabel(label) ? `${CURRENCY_SYMBOL}${text}` : `${text} ${label || ''}`.trim();
  // A tiny per-call cost must not collapse into a flat 0.0000.
  if (number > 0 && Number(amount) === 0) return `<${withUnit(Math.pow(10, -digits).toFixed(digits))}`;
  return withUnit(amount);
};

const fmtNum = value => isFiniteNumber(value) ? new Intl.NumberFormat('zh-CN').format(Number(value)) : '—';

const fmtCompact = value => {
  if (!isFiniteNumber(value)) return '—';
  const n = Number(value);
  const a = Math.abs(n);
  if (a >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(n / 1e3).toFixed(2)}K`;
  return new Intl.NumberFormat('zh-CN').format(n);
};

const fmtMoney = (value, label) => fmtCurrency(value, label, MONEY_DIGITS);

// One date/time shape across the page: YYYY-MM-DD HH:mm:ss, matching fmtRange.
const pad2 = value => String(value).padStart(2, '0');

const fmtClock = date => `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;

const fmtDateTime = date =>
  `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${fmtClock(date)}`;

const fmtTime = value => {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? String(value) : fmtDateTime(d);
};

const esc = value => String(value ?? '—').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
}[ch]));

function setModuleMessage(element, text = '', kind = 'error') {
  element.textContent = text;
  element.classList.toggle('hidden', !text);
  element.classList.toggle('warning', Boolean(text) && kind === 'warning');
}

function providerWarning(response) {
  const failed = (response?.providers || []).filter(item => !item.ok);
  return failed.length ? `部分站点不可用：${failed.map(item => `${item.slug}（${item.error || 'unknown'}）`).join('、')}` : '';
}

function fmtRange(range) {
  return range ? `${range.start_date} 00:00 → ${range.end_date} 当前 · ${range.timezone || ''}` : '';
}

function fmtReasoning(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return '—';
  const key = raw.toLowerCase();
  const map = {
    low: 'Low',
    medium: 'Medium',
    high: 'High',
    xhigh: 'XHigh',
    'x-high': 'XHigh',
    max: 'Max',
    maximum: 'Max',
    minimal: 'Minimal',
    none: 'None'
  };
  const label = map[key] || raw;
  const classKey = ({ 'x-high': 'xhigh', maximum: 'max' })[key] || key;
  return `<span class="usage-reasoning usage-reasoning-${esc(classKey)}">${esc(label)}</span>`;
}

function fmtLatency(value) {
  if (!isFiniteNumber(value)) return '—';
  const milliseconds = Number(value);
  return milliseconds >= 1000 ? `${(milliseconds / 1000).toFixed(2)}s` : `${Math.round(milliseconds)}ms`;
}

function renderLatencyCell(firstTokenMs, durationMs) {
  const firstStr = fmtLatency(firstTokenMs);
  const totalStr = fmtLatency(durationMs);
  const first = Number(firstTokenMs);
  const total = Number(durationMs);
  const ratio = Number.isFinite(first) && Number.isFinite(total) && total > 0
    ? Math.min(95, Math.max(8, Math.round((first / total) * 100)))
    : 45;

  let ttftColorClass = 'usage-latency-ttft-neutral';
  if (isFiniteNumber(firstTokenMs)) {
    const ms = Number(firstTokenMs);
    if (ms < 3000) {
      ttftColorClass = 'usage-latency-ttft-good';
    } else if (ms <= 10000) {
      ttftColorClass = 'usage-latency-ttft-warn';
    } else {
      ttftColorClass = 'usage-latency-ttft-bad';
    }
  }

  return `<div class="usage-latency">
    <div class="latency-metrics">
      <span class="usage-latency-first ${ttftColorClass}" title="首字耗时 (TTFT)">${esc(firstStr)}</span>
      <span class="latency-slash">/</span>
      <span class="usage-latency-total" title="总耗时">${esc(totalStr)}</span>
    </div>
    <div class="latency-bar" title="首字比例: ${ratio}%"><div class="latency-fill-first" style="width: ${ratio}%"></div></div>
  </div>`;
}

function modelFamilyClass(model) {
  const m = String(model || '').toLowerCase();
  if (m.includes('claude')) return 'model-badge model-claude';
  if (m.includes('gpt') || m.includes('o1') || m.includes('o3') || m.includes('o4') || m.includes('chatgpt')) return 'model-badge model-gpt';
  if (m.includes('deepseek')) return 'model-badge model-deepseek';
  if (m.includes('gemini')) return 'model-badge model-gemini';
  if (m.includes('qwen')) return 'model-badge model-qwen';
  return 'model-badge model-default';
}

const tokenIcon = kind => ({
  input: '<svg class="usage-token-icon usage-token-icon-input" aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M19 14l-7 7m0 0l-7-7m7 7V3"></path></svg>',
  output: '<svg class="usage-token-icon usage-token-icon-output" aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M5 10l7-7m0 0l7 7m-7-7v18"></path></svg>',
  cache: '<svg class="usage-token-icon usage-token-icon-cache" aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M5 8h14M5 8a2 2 0 110-4h14a2 2 0 110 4M5 8v10a2 2 0 002 2h10a2 2 0 002-2V8m-9 4h4"></path></svg>'
}[kind] || '');

function beginTrendSwitch(sequence) {
  clearTimeout(state.trendLoadingTimer);
  modelSelect.setAttribute('aria-busy', 'true');
  state.trendLoadingTimer = setTimeout(() => {
    if (sequence === state.trendSequence) trendBox.classList.add('is-switching');
  }, 90);
}

function endTrendSwitch(sequence, animate = false) {
  if (sequence !== state.trendSequence) return;
  clearTimeout(state.trendLoadingTimer);
  state.trendLoadingTimer = null;
  modelSelect.removeAttribute('aria-busy');
  trendBox.classList.remove('is-switching');
  if (!animate) return;
  trendBox.classList.remove('trend-refreshed');
  void trendBox.offsetWidth;
  trendBox.classList.add('trend-refreshed');
  setTimeout(() => {
    if (sequence === state.trendSequence) trendBox.classList.remove('trend-refreshed');
  }, 360);
}

async function getJSON(url, options = {}) {
  const response = await fetch(url, options);
  let data = null;
  try {
    data = await response.json();
  } catch (_) {
    data = null;
  }
  if (!response.ok) {
    const failed = Array.isArray(data?.providers)
      ? data.providers.filter(item => !item.ok).map(item => `${item.slug}: ${item.error || 'failed'}`).join('; ')
      : '';
    const detail = failed || data?.detail || `${response.status} ${response.statusText}`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

// Auth State (folded into the provider cards)
// The cards own this DOM, so the status poll only patches each card footer in
// place; re-rendering here would restart the card count-up animations.
function authDetail(status) {
  if (!status) return { ready: false, text: '登录状态未知', action: '打开后台' };
  const ready = status.authenticated && (!status.requires_device_id || status.device_id_captured);
  if (ready) {
    return {
      ready: true,
      text: `已就绪${status.captured_at ? ` · ${fmtTime(status.captured_at)}` : ''}`,
      action: '打开后台'
    };
  }
  return {
    ready: false,
    text: status.authenticated ? '已捕获 Bearer，但缺少设备标识' : '需在本地浏览器登录',
    action: '登录'
  };
}

function applyAuthState() {
  cards.querySelectorAll('[data-auth-slug]').forEach(node => {
    const { ready, text, action } = authDetail(state.providerStatus.get(node.dataset.authSlug));
    const stateEl = node.querySelector('.card-auth-state');
    const button = node.querySelector('.login-btn');
    if (stateEl) {
      stateEl.textContent = text;
      stateEl.classList.toggle('is-pending', !ready);
    }
    if (button) button.textContent = action;
  });
}

cards.addEventListener('click', async event => {
  const button = event.target.closest('.login-btn');
  if (!button || button.disabled) return;
  button.disabled = true;
  try {
    await getJSON(`/api/auth/open/${encodeURIComponent(button.dataset.provider)}`, { method: 'POST' });
    notice.textContent = '浏览器已切到对应站点。完成登录后，网页会自动捕获新的登录态；再点“刷新数据”即可。';
    notice.classList.remove('hidden');
    setTimeout(loadProviderStatus, 2500);
  } catch (error) {
    notice.textContent = `打开登录页失败：${error.message}`;
    notice.classList.remove('hidden');
  } finally {
    button.disabled = false;
  }
});

async function loadProviderStatus() {
  try {
    const providers = await getJSON('/api/providers');
    state.providerStatus = new Map(providers.map(item => [item.slug, item]));
    applyAuthState();
    const missing = providers.filter(item => !item.authenticated || (item.requires_device_id && !item.device_id_captured));
    if (missing.length) {
      notice.textContent = `等待登录：${missing.map(item => item.name).join('、')}。点击“登录”，在本地 Chromium 中完成登录即可。`;
      notice.classList.remove('hidden');
    } else if (!notice.textContent.includes('浏览器已切到')) {
      notice.classList.add('hidden');
    }
  } catch (error) {
    notice.textContent = `登录状态加载失败：${error.message}`;
    notice.classList.remove('hidden');
  }
}

// Render Provider Cards
function renderCards(items, { animate = false } = {}) {
  cards.innerHTML = items.map((item, index) => {
    const cost = item.today_actual_cost ?? item.today_cost;
    const hasError = Boolean(item.error);
    const brandClass = providerBrandClass(item);
    const auth = authDetail(state.providerStatus.get(item.provider));
    return `<article class="card ${brandClass}">
      <div class="card-top">
        <div>
          <p class="eyebrow">${esc(item.provider)}</p>
          <h2>${esc(item.provider_name)}</h2>
        </div>
        <span class="status ${hasError ? 'bad' : ''}"></span>
      </div>
      <div class="balance" data-card-balance="${index}">${fmtMoney(item.balance, item.currency_label)}</div>
      <div class="muted card-sublabel">当前账户余额</div>
      <div class="metric-grid">
        <div class="metric"><span>今日消费</span><strong data-card-cost="${index}">${fmtMoney(cost, item.currency_label)}</strong></div>
        <div class="metric"><span>今日请求</span><strong data-card-req="${index}">${fmtNum(item.today_requests)}</strong></div>
        <div class="metric"><span>今日 Token</span><strong data-card-tok="${index}">${fmtCompact(item.today_tokens)}</strong></div>
      </div>
      ${hasError ? `<div class="error">${esc(item.error)}</div>` : ''}
      <div class="card-auth" data-auth-slug="${esc(item.provider)}">
        <span class="card-auth-state${auth.ready ? '' : ' is-pending'}">${esc(auth.text)}</span>
        <button type="button" class="secondary login-btn" data-provider="${esc(item.provider)}">${esc(auth.action)}</button>
      </div>
    </article>`;
  }).join('');

  if (animate) {
    items.forEach((item, index) => {
      const cost = item.today_actual_cost ?? item.today_cost;
      const balanceEl = cards.querySelector(`[data-card-balance="${index}"]`);
      const costEl = cards.querySelector(`[data-card-cost="${index}"]`);
      const reqEl = cards.querySelector(`[data-card-req="${index}"]`);
      const tokEl = cards.querySelector(`[data-card-tok="${index}"]`);

      if (isFiniteNumber(item.balance)) {
        animateCountUp(balanceEl, item.balance, { formatter: v => fmtMoney(v, item.currency_label), animate: true });
      }
      if (isFiniteNumber(cost)) {
        animateCountUp(costEl, cost, { formatter: v => fmtMoney(v, item.currency_label), animate: true });
      }
      if (isFiniteNumber(item.today_requests)) {
        animateCountUp(reqEl, item.today_requests, { formatter: v => fmtNum(Math.round(v)), animate: true });
      }
      if (isFiniteNumber(item.today_tokens)) {
        animateCountUp(tokEl, item.today_tokens, { formatter: v => fmtCompact(Math.round(v)), animate: true });
      }
    });
  }
}

// Render Summary Card
function renderSummaryCard(items, { animate = false } = {}) {
  const validItems = items.filter(item => !item.error);
  const sumField = field => {
    const values = validItems.map(item => item[field]).filter(isFiniteNumber).map(Number);
    return values.length ? values.reduce((sum, value) => sum + value, 0) : null;
  };

  // Group by explicit cost_group only. Missing actual costs keep the group unknown.
  // Standard costs are never mixed in as a fallback for actual costs.
  const costGroups = new Map();
  let hasUngroupedCost = false;
  for (const item of validItems) {
    const group = String(item.cost_group || '').trim();
    if (!group) {
      if (isFiniteNumber(item.today_actual_cost)) hasUngroupedCost = true;
      continue;
    }
    if (!costGroups.has(group)) costGroups.set(group, { sum: 0, complete: true, label: item.currency_label || '' });
    const entry = costGroups.get(group);
    if (isFiniteNumber(item.today_actual_cost)) {
      entry.sum += Number(item.today_actual_cost);
    } else {
      entry.complete = false;
    }
  }

  if (hasUngroupedCost || costGroups.size === 0) {
    animateCountUp(summaryCost, null, { fallback: '—', animate: false });
  } else if (costGroups.size === 1) {
    const { sum, complete, label } = [...costGroups.values()][0];
    if (complete) {
      animateCountUp(summaryCost, sum, { formatter: v => fmtMoney(v, label), animate });
    } else {
      animateCountUp(summaryCost, null, { fallback: fmtMoney(null, label), animate: false });
    }
  } else {
    // Multi cost group text: direct assignment, no CountUp
    const parts = [...costGroups.entries()].map(([group, { sum, complete, label }]) => {
      const amount = complete ? fmtMoney(sum, label) : fmtMoney(null, label);
      return `${group} ${amount}`;
    });
    if (summaryCost._currentAnimation) cancelAnimationFrame(summaryCost._currentAnimation);
    summaryCost._currentAnimation = null;
    summaryCost._currentVal = null;
    summaryCost.textContent = parts.join(' · ');
  }

  animateCountUp(summaryRequests, sumField('today_requests'), { formatter: v => fmtNum(Math.round(v)), animate });
  animateCountUp(summaryTokens, sumField('today_tokens'), { formatter: v => fmtCompact(Math.round(v)), animate });
}

async function loadAccountCards({ animate = false } = {}) {
  try {
    const items = await getJSON('/api/dashboard');
    renderSummaryCard(items, { animate });
    renderCards(items, { animate });
  } catch (error) {
    const hadInitialSkeleton = Boolean(
      cards.querySelector('.shimmer-placeholder')
      || summaryCost.querySelector('.shimmer-placeholder')
      || summaryRequests.querySelector('.shimmer-placeholder')
      || summaryTokens.querySelector('.shimmer-placeholder')
    );
    if (hadInitialSkeleton) {
      cards.innerHTML = '';
      summaryCost.textContent = '—';
      summaryRequests.textContent = '—';
      summaryTokens.textContent = '—';
    }
    notice.textContent = `账户卡片加载失败：${error.message}`;
    notice.classList.remove('hidden');
  }
}

// Recent Usage Table & Pagination
function usagePageCount(total) {
  return Math.max(1, Math.ceil(total / state.usagePageSize));
}

function clampUsagePage(page, total) {
  const pages = usagePageCount(total);
  return Math.min(Math.max(1, page || 1), pages);
}

function usageModelName(item) {
  return String(item?.model ?? '').trim();
}

function filteredUsageItems(items = state.usageItems) {
  const selected = state.usageModelFilter;
  return selected ? items.filter(item => usageModelName(item) === selected) : items;
}

function uniqueUsageModels(items) {
  return [...new Set(items.map(usageModelName).filter(Boolean))].sort((left, right) =>
    left.toLowerCase().localeCompare(right.toLowerCase(), 'zh-CN') || left.localeCompare(right)
  );
}

function syncUsageModelFilter(items) {
  const models = uniqueUsageModels(items);
  if (state.usageModelFilter && !models.includes(state.usageModelFilter)) state.usageModelFilter = '';
  usageModelFilter.innerHTML = `<option value="">全部模型</option>${models.map(model => `<option value="${esc(model)}">${esc(model)}</option>`).join('')}`;
  usageModelFilter.value = state.usageModelFilter;
  usageModelFilter.disabled = !items.length;
}

function renderUsagePagination(total) {
  const pages = usagePageCount(total);
  const page = state.usagePage;
  const start = total ? ((page - 1) * state.usagePageSize) + 1 : 0;
  const end = Math.min(page * state.usagePageSize, total);
  usagePagination.classList.toggle('is-empty', !total);
  usagePaginationSummary.textContent = total ? `显示 ${start} 至 ${end}，共 ${total} 条` : '暂无调用数据';
  usagePrevPage.disabled = page <= 1 || !total;
  usageNextPage.disabled = page >= pages || !total;
  usagePrevPage.dataset.usagePage = String(page - 1);
  usageNextPage.dataset.usagePage = String(page + 1);
  usagePageNumbers.innerHTML = total ? Array.from({ length: pages }, (_, index) => {
    const current = index + 1;
    const active = current === page ? ' active' : '';
    return `<button type="button" class="usage-page-btn usage-page-num${active}" data-usage-page="${current}" aria-label="第 ${current} 页"${current === page ? ' aria-current="page"' : ''}>${current}</button>`;
  }).join('') : '';
}

function renderUsage(items) {
  const rows = Array.isArray(items) ? items : [];
  state.usageItems = rows;
  syncUsageModelFilter(state.usageItems);
  const visible = filteredUsageItems(state.usageItems);
  state.usagePage = clampUsagePage(state.usagePage, visible.length);

  if (!visible.length) {
    usageBody.innerHTML = `<tr><td colspan="7" class="muted">${rows.length ? '当前模型暂无调用数据。' : '暂无调用数据。'}</td></tr>`;
    renderUsagePagination(0);
    return;
  }

  const start = (state.usagePage - 1) * state.usagePageSize;
  const pageItems = visible.slice(start, start + state.usagePageSize);

  usageBody.innerHTML = pageItems.map(item => {
    const hasCacheRead = isFiniteNumber(item.cache_read_tokens);
    const hasCacheCreation = isFiniteNumber(item.cache_creation_tokens);
    const cache = hasCacheRead || hasCacheCreation
      ? Number(item.cache_read_tokens || 0) + Number(item.cache_creation_tokens || 0)
      : null;
    const cost = fmtCurrency(item.actual_cost, item.currency_label);

    return `<tr>
      <td>
        <div class="usage-site">${esc(item.provider_name)}</div>
        <span class="usage-group">${esc(item.group)}</span>
      </td>
      <td class="model" title="${esc(item.model)}">
        <span class="${modelFamilyClass(item.model)}">${esc(item.model)}</span>
      </td>
      <td>${fmtReasoning(item.reasoning_effort)}</td>
      <td>
        <div class="usage-tokens">
          <div class="usage-token-line">
            <span class="usage-token-item" title="输入 Token">${tokenIcon('input')}<span class="tabular-nums">${fmtNum(item.input_tokens)}</span></span>
            <span class="usage-token-item" title="输出 Token">${tokenIcon('output')}<span class="tabular-nums">${fmtNum(item.output_tokens)}</span></span>
          </div>
          <div class="usage-token-line">
            <span class="usage-token-item" title="缓存 Token">${tokenIcon('cache')}<span class="tabular-nums">${fmtNum(cache)}</span></span>
            <span class="usage-info" tabindex="0" aria-label="缓存 Token 明细">
              <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path></svg>
              <span class="usage-tooltip" role="tooltip">
                <strong>缓存 Token 明细</strong>
                <span><span>缓存创建</span><span class="tabular-nums">${fmtNum(item.cache_creation_tokens)}</span></span>
                <span><span>缓存读取</span><span class="tabular-nums">${fmtNum(item.cache_read_tokens)}</span></span>
              </span>
            </span>
          </div>
        </div>
      </td>
      <td class="usage-cost">${esc(cost)}</td>
      <td>${renderLatencyCell(item.first_token_ms, item.duration_ms)}</td>
      <td class="usage-time">${esc(fmtTime(item.created_at))}</td>
    </tr>`;
  }).join('');

  renderUsagePagination(visible.length);
}

async function loadRecentUsage({ resetPage = false } = {}) {
  const sequence = ++state.usageSequence;
  try {
    const response = await getJSON('/api/usage?limit=50');
    if (sequence !== state.usageSequence) return;
    if (resetPage) state.usagePage = 1;
    const items = Array.isArray(response) ? response : (response?.items || []);
    renderUsage(items);
    const warning = response?.partial ? providerWarning(response) : '';
    setModuleMessage(usageError, warning, warning ? 'warning' : 'error');
    updatedAt.textContent = `更新：${fmtClock(new Date())}`;
  } catch (error) {
    if (sequence !== state.usageSequence) return;
    setModuleMessage(usageError, `最近调用加载失败：${error.message}`);
  }
}

usagePagination.addEventListener('click', event => {
  const button = event.target.closest('[data-usage-page]');
  if (!button || button.disabled) return;
  const page = Number(button.dataset.usagePage);
  if (!Number.isInteger(page) || page === state.usagePage) return;
  state.usagePage = clampUsagePage(page, filteredUsageItems().length);
  renderUsage(state.usageItems);
});

usageModelFilter.addEventListener('change', () => {
  state.usageModelFilter = usageModelFilter.value;
  state.usagePage = 1;
  renderUsage(state.usageItems);
});

// Analytics: Model Distribution & Breakdown
function formatCostGroups(costs, key, { rowIndex = null } = {}) {
  if (!Array.isArray(costs) || !costs.length) return '—';
  return costs.map((cost, costIndex) => {
    const value = cost?.[key];
    const labels = Array.isArray(cost.labels) ? cost.labels : [];
    const label = labels[0] || (String(cost.group || '').toUpperCase() === 'CNY' ? 'CNY' : '');
    const text = fmtCurrency(value, label);
    const showGroup = String(cost.group || '').toUpperCase() !== 'CNY' && Boolean(cost.group);
    const valueAttr = rowIndex !== null ? ` data-model-cost="${rowIndex}-${costIndex}"` : '';
    return `<span class="cost-line">${showGroup ? `<small>${esc(cost.group)}</small>` : ''}<span${valueAttr}>${esc(text)}</span></span>`;
  }).join('');
}

function modelActualCost(item) {
  if (!Array.isArray(item.costs)) return null;
  const actuals = item.costs.map(cost => cost?.actual).filter(isFiniteNumber).map(Number);
  return actuals.length ? actuals.reduce((sum, value) => sum + value, 0) : null;
}

function sortModelItems(items) {
  return items.map((item, index) => {
    const value = state.modelMode === 'cost' ? modelActualCost(item) : Number(item.total_tokens);
    return { item, index, value: Number.isFinite(value) ? value : state.modelMode === 'cost' ? null : 0 };
  }).sort((left, right) => {
    if (left.value === null && right.value !== null) return 1;
    if (left.value !== null && right.value === null) return -1;
    if (left.value !== null && right.value !== null && left.value !== right.value) return right.value - left.value;
    const leftName = String(left.item.model ?? '');
    const rightName = String(right.item.model ?? '');
    return leftName.toLowerCase().localeCompare(rightName.toLowerCase()) || leftName.localeCompare(rightName) || left.index - right.index;
  }).map(entry => entry.item);
}

function animateModelTable() {
  clearTimeout(state.modelTableAnimationTimer);
  modelBody.classList.remove('model-sort-transition');
  void modelBody.offsetWidth;
  modelBody.classList.add('model-sort-transition');
  state.modelTableAnimationTimer = setTimeout(() => {
    modelBody.classList.remove('model-sort-transition');
    state.modelTableAnimationTimer = null;
  }, 420);
}

function dashboardCharts() {
  const charts = window.DashboardCharts;
  return charts && typeof charts === 'object' ? charts : null;
}

function modelTableColors(items) {
  try {
    const colors = dashboardCharts()?.modelColors?.(items, state.modelMode);
    return colors instanceof Map ? colors : new Map();
  } catch {
    return new Map();
  }
}

function renderModelTable(items, { animate = false } = {}) {
  const sortedItems = sortModelItems(items);
  const colors = modelTableColors(sortedItems);
  if (!sortedItems.length) {
    modelBody.innerHTML = '<tr><td colspan="4" class="muted">暂无模型用量数据。</td></tr>';
  } else {
    modelBody.innerHTML = sortedItems.map((item, rowIndex) => {
      const color = colors.get(String(item.model));
      const badgeClass = color ? 'model-badge model-swatch' : modelFamilyClass(item.model);
      return `<tr data-model-name="${esc(item.model)}" tabindex="0"${color ? ` style="--swatch: ${esc(color)}"` : ''}>
      <td class="model"><span class="${badgeClass}">${esc(item.model)}</span></td>
      <td class="tabular-nums" data-model-requests="${rowIndex}">${fmtNum(item.requests)}</td>
      <td class="tabular-nums" data-model-tokens="${rowIndex}">${fmtCompact(item.total_tokens)}</td>
      <td>${formatCostGroups(item.costs, 'actual', { rowIndex })}</td>
    </tr>`;
    }).join('');
  }
  highlightModelRow(state.hoveredModel);
  if (animate) {
    sortedItems.forEach((item, rowIndex) => {
      animateCountUp(modelBody.querySelector(`[data-model-requests="${rowIndex}"]`), item.requests, {
        formatter: value => fmtNum(Math.round(value)),
        animate: true
      });
      animateCountUp(modelBody.querySelector(`[data-model-tokens="${rowIndex}"]`), item.total_tokens, {
        formatter: value => fmtCompact(Math.round(value)),
        animate: true
      });
      (item.costs || []).forEach((cost, costIndex) => {
        const labels = Array.isArray(cost.labels) ? cost.labels : [];
        const label = labels[0] || (String(cost.group || '').toUpperCase() === 'CNY' ? 'CNY' : '');
        animateCountUp(modelBody.querySelector(`[data-model-cost="${rowIndex}-${costIndex}"]`), cost.actual, {
          formatter: value => fmtCurrency(value, label),
          animate: true
        });
      });
    });
    animateModelTable();
  }
}

function updateModelCenterStat(rendered, { animate = false } = {}) {
  if (!modelCenterStat || !modelCenterValue) return;
  if (!rendered || !state.modelResponse) {
    modelCenterStat.classList.add('hidden');
    return;
  }
  const items = state.modelResponse.items || [];
  if (!items.length) {
    modelCenterStat.classList.add('hidden');
    return;
  }

  const modeChanged = modelCenterValue.dataset.countupMode !== state.modelMode;
  if (modeChanged) {
    if (modelCenterValue._currentAnimation) cancelAnimationFrame(modelCenterValue._currentAnimation);
    modelCenterValue._currentAnimation = null;
    modelCenterValue._currentVal = null;
    modelCenterValue.dataset.countupMode = state.modelMode;
  }

  if (state.modelMode === 'token') {
    const totalTokens = items.reduce((sum, item) => {
      const val = Number(item.total_tokens);
      return isFiniteNumber(val) ? sum + val : sum;
    }, 0);
    animateCountUp(modelCenterValue, totalTokens, {
      formatter: value => fmtCompact(Math.round(value)),
      animate
    });
    if (modelCenterUnit) modelCenterUnit.textContent = 'Tokens';
    modelCenterStat.classList.remove('hidden');
  } else if (state.modelMode === 'cost') {
    const comparable = Boolean(state.modelResponse?.cost_capability?.comparable);
    if (!comparable) {
      modelCenterStat.classList.add('hidden');
      return;
    }
    let totalCost = 0;
    let complete = true;
    let label = '';
    for (const item of items) {
      if (!Array.isArray(item.costs) || item.costs.length === 0) {
        complete = false;
        break;
      }
      for (const cost of item.costs) {
        if (!isFiniteNumber(cost?.actual)) {
          complete = false;
          break;
        }
        totalCost += Number(cost.actual);
        if (!label && Array.isArray(cost.labels) && cost.labels.length) {
          label = cost.labels[0];
        }
      }
      if (!complete) break;
    }
    if (complete) {
      animateCountUp(modelCenterValue, totalCost, {
        formatter: value => fmtMoney(value, label),
        animate
      });
      if (modelCenterUnit) modelCenterUnit.textContent = '实际消费';
      modelCenterStat.classList.remove('hidden');
    } else {
      animateCountUp(modelCenterValue, null, { fallback: '—', animate: false });
      if (modelCenterUnit) modelCenterUnit.textContent = '实际消费';
      modelCenterStat.classList.remove('hidden');
    }
  }
}

function highlightModelRow(model) {
  modelBody.querySelectorAll('tr[data-model-name]').forEach(row => {
    row.classList.toggle('model-row-active', model !== null && row.dataset.modelName === model);
  });
}

function syncModelHighlight(model) {
  if (state.hoveredModel === model) return;
  state.hoveredModel = model;
  highlightModelRow(model);
  try {
    dashboardCharts()?.highlightModelSlice?.(model);
  } catch {
    // Keep table hover usable even if the chart is unavailable or mid-render.
  }
}

function selectTrendModelFromChart(model) {
  if (!model) return;
  const selection = String(model);
  const changed = state.selectedModel !== selection;
  state.selectedModel = selection;
  modelSelect.value = TrendSelection.encodeOptionValue(selection);
  persistTrendSelection(selection);
  // Only scroll when the trend actually switches: re-picking the current model
  // (or double-clicking a cell to copy a number) must not move the page.
  if (!changed) return;
  void loadTrend(selection);
  trendBox.closest('.analytics-panel')?.scrollIntoView({
    behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    block: 'start'
  });
}

function renderModelChart({ animate = false } = {}) {
  const response = state.modelResponse;
  const charts = dashboardCharts();
  if (!response || !charts?.renderModelDistribution) {
    updateModelCenterStat(false, { animate: false });
    if (response) modelEmpty.classList.remove('hidden');
    return;
  }
  try {
    const rendered = charts.renderModelDistribution(
      modelCanvas,
      sortModelItems(response.items || []),
      state.modelMode,
      { onHoverModel: syncModelHighlight, onSelectModel: selectTrendModelFromChart }
    );
    modelEmpty.classList.toggle('hidden', rendered);
    updateModelCenterStat(rendered, { animate });
  } catch (error) {
    updateModelCenterStat(false, { animate: false });
    modelEmpty.classList.remove('hidden');
    // The empty state alone hides the cause; let the caller report it.
    throw error;
  }
  // A fresh chart instance starts with no active slice, so re-apply the hover
  // the table is still showing; syncModelHighlight would otherwise skip it.
  if (state.hoveredModel !== null) {
    try {
      charts.highlightModelSlice?.(state.hoveredModel);
    } catch {
      // A chart without the restored highlight is still usable.
    }
  }
}

// Returns the first render error (if any) so callers can surface it instead of
// leaving a stale table behind a "success" state.
function renderModelViews({ animate = false } = {}) {
  const items = state.modelResponse?.items || [];
  let failure = null;
  try {
    renderModelTable(items, { animate });
  } catch (error) {
    console.error('renderModelTable failed', error);
    failure = failure || error;
  }
  try {
    renderModelChart({ animate });
  } catch (error) {
    console.error('renderModelChart failed', error);
    failure = failure || error;
  }
  return failure;
}

// A render failure replaces the provider warning; a later success restores it.
function applyModelRenderResult(failure) {
  if (failure) {
    setModuleMessage(modelError, `模型分布渲染失败：${failure.message}`);
    return;
  }
  const response = state.modelResponse;
  const warning = response?.partial ? providerWarning(response) : '';
  setModuleMessage(modelError, warning, warning ? 'warning' : 'error');
}

function refreshModelViews({ animate = false } = {}) {
  applyModelRenderResult(renderModelViews({ animate }));
}

function updateModelModeControls() {
  const comparable = Boolean(state.modelResponse?.cost_capability?.comparable);
  modeCostBtn.disabled = !comparable;
  modeCostBtn.title = comparable ? '' : '多个站点的成本单位尚未确认可直接比较';
  if (!comparable && state.modelMode === 'cost') state.modelMode = 'token';
  modeTokenBtn.classList.toggle('active', state.modelMode === 'token');
  modeCostBtn.classList.toggle('active', state.modelMode === 'cost');
}

function chooseModel(response) {
  const models = uniqueModelNames(response.items);
  const storedModel = localStorage.getItem(STORAGE_MODEL_KEY);
  const storedAllModelsRaw = localStorage.getItem(STORAGE_ALL_MODELS_KEY);
  const storedAllModels = storedAllModelsRaw === null ? null : storedAllModelsRaw === '1';
  const storedSelection = TrendSelection.resolveStoredSelection(models, storedModel, storedAllModels);
  if (storedSelection !== null) return storedSelection;
  if (storedModel) localStorage.removeItem(STORAGE_MODEL_KEY);
  if (storedAllModels) localStorage.removeItem(STORAGE_ALL_MODELS_KEY);
  const available = new Set(models);
  const recommended = String(response.recommended_model ?? '').trim();
  if (recommended && available.has(recommended)) return recommended;
  return models[0] || null;
}

function persistTrendSelection(selection) {
  if (TrendSelection.isAllModels(selection)) {
    localStorage.setItem(STORAGE_ALL_MODELS_KEY, '1');
    localStorage.removeItem(STORAGE_MODEL_KEY);
    return;
  }
  localStorage.setItem(STORAGE_ALL_MODELS_KEY, '0');
  if (selection) localStorage.setItem(STORAGE_MODEL_KEY, selection);
  else localStorage.removeItem(STORAGE_MODEL_KEY);
}

function uniqueModelNames(items) {
  const models = [];
  const seen = new Set();
  for (const item of items || []) {
    const model = String(item?.model ?? '').trim();
    if (!model || seen.has(model)) continue;
    seen.add(model);
    models.push(model);
  }
  return models;
}

function renderModelSelect(items, selected) {
  const models = uniqueModelNames(items);
  const options = models.map(model => `<option value="${esc(TrendSelection.encodeOptionValue(model))}">${esc(model)}</option>`).join('');
  modelSelect.innerHTML = models.length
    ? `<option value="${TrendSelection.encodeOptionValue(ALL_MODELS_SELECTION)}">全部模型</option>${options}`
    : '';
  modelSelect.disabled = !models.length;
  if (selected !== null) modelSelect.value = TrendSelection.encodeOptionValue(selected);
}

async function loadModels({ loadTrendAfter = true, bypassTrendCache = false } = {}) {
  try {
    const response = await getJSON('/api/analytics/models');
    state.modelResponse = response;
    modelRange.textContent = fmtRange(response.range);
    updateModelModeControls();
    applyModelRenderResult(renderModelViews());
    const selected = chooseModel(response);
    state.selectedModel = selected;
    renderModelSelect(response.items || [], selected);
    persistTrendSelection(selected);
    if (loadTrendAfter && selected !== null) {
      await loadTrend(selected, { bypassCache: bypassTrendCache });
    }
    if (!selected) {
      dashboardCharts()?.destroyTrend?.();
      trendEmpty.classList.remove('hidden');
      trendRange.textContent = '';
    }
  } catch (error) {
    setModuleMessage(modelError, `模型分布加载失败：${error.message}`);
  }
}

function mergeTrendResponses(responses) {
  const byDate = new Map();
  for (const response of responses) {
    for (const item of response.items || []) {
      let bucket = byDate.get(item.date);
      if (!bucket) {
        bucket = {
          date: item.date,
          input_tokens: 0,
          output_tokens: 0,
          cache_creation_tokens: 0,
          cache_read_tokens: 0,
          costs: new Map()
        };
        byDate.set(item.date, bucket);
      }
      bucket.input_tokens += Number(item.input_tokens) || 0;
      bucket.output_tokens += Number(item.output_tokens) || 0;
      bucket.cache_creation_tokens += Number(item.cache_creation_tokens) || 0;
      bucket.cache_read_tokens += Number(item.cache_read_tokens) || 0;
      for (const cost of item.costs || []) {
        const group = cost.group || '';
        let total = bucket.costs.get(group);
        if (!total) {
          total = { group, labels: new Set(), actual: 0, standard: 0, actualComplete: true, standardComplete: true };
          bucket.costs.set(group, total);
        }
        for (const label of cost.labels || []) total.labels.add(label);
        if (cost.actual == null) total.actualComplete = false;
        else total.actual += Number(cost.actual) || 0;
        if (cost.standard == null) total.standardComplete = false;
        else total.standard += Number(cost.standard) || 0;
      }
    }
  }
  return [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date)).map(bucket => {
    const denominator = bucket.input_tokens + bucket.cache_read_tokens + bucket.cache_creation_tokens;
    return {
      date: bucket.date,
      input_tokens: bucket.input_tokens,
      output_tokens: bucket.output_tokens,
      cache_creation_tokens: bucket.cache_creation_tokens,
      cache_read_tokens: bucket.cache_read_tokens,
      cache_hit_rate: denominator > 0 ? bucket.cache_read_tokens / denominator * 100 : 0,
      costs: [...bucket.costs.values()].map(cost => ({
        group: cost.group,
        labels: [...cost.labels].sort(),
        actual: cost.actualComplete ? cost.actual : null,
        standard: cost.standardComplete ? cost.standard : null
      }))
    };
  });
}

async function getConcreteTrendResponse(model, signal, { bypassCache = false } = {}) {
  if (!bypassCache) {
    const cached = trendCache.get(model);
    if (cached !== undefined) return cached;
  }
  const response = await getJSON(`/api/analytics/token-trend?model=${encodeURIComponent(model)}`, { signal });
  // Only successful JSON responses reach this point. Failed requests are never cached.
  trendCache.set(model, response);
  return response;
}

async function getTrendResponse(selection, signal, { bypassCache = false } = {}) {
  const models = uniqueModelNames(state.modelResponse?.items);
  const requestedModels = TrendSelection.requestModelsForSelection(selection, models);
  if (!TrendSelection.isAllModels(selection)) {
    const model = requestedModels[0];
    return getConcreteTrendResponse(model, signal, { bypassCache });
  }
  const results = await DashboardScheduling.runLimitedFanOut(
    requestedModels,
    (name, requestSignal) => getConcreteTrendResponse(name, requestSignal, { bypassCache }),
    { concurrency: 3, signal }
  );
  const responses = results.filter(result => result.status === 'fulfilled').map(result => result.value);
  if (!responses.length) {
    const failure = results.find(result => result.status === 'rejected');
    throw failure?.reason || new Error('暂无可用模型趋势数据');
  }
  return {
    range: responses[0].range,
    items: mergeTrendResponses(responses),
    partial: results.some(result => result.status === 'rejected') || responses.some(response => response.partial),
    providers: responses.flatMap(response => response.providers || [])
  };
}

async function loadTrend(selection, { silent = false, bypassCache = false } = {}) {
  if (selection === null) return;
  if (silent && state.trendInFlight) return;
  if (state.trendController) state.trendController.abort();
  const controller = new AbortController();
  state.trendController = controller;
  const sequence = ++state.trendSequence;
  state.trendInFlight = true;
  let updated = false;
  if (!silent) beginTrendSwitch(sequence);
  try {
    const response = await getTrendResponse(selection, controller.signal, { bypassCache });
    if (sequence !== state.trendSequence) return;
    trendRange.textContent = fmtRange(response.range);
    const warning = response.partial
      ? (TrendSelection.isAllModels(selection) ? '部分模型或站点趋势加载失败，已显示可用数据。' : providerWarning(response))
      : '';
    setModuleMessage(trendError, warning, warning ? 'warning' : 'error');
    let rendered = false;
    try {
      rendered = dashboardCharts()?.renderTokenTrend?.(trendCanvas, response.items || []) ?? false;
    } catch (renderError) {
      console.error('renderTokenTrend failed', renderError);
      setModuleMessage(trendError, `Token 趋势渲染失败：${renderError.message}`);
    }
    trendEmpty.classList.toggle('hidden', rendered);
    updated = true;
  } catch (error) {
    if (error.name === 'AbortError' || sequence !== state.trendSequence) return;
    setModuleMessage(trendError, `Token 趋势加载失败：${error.message}`);
  } finally {
    if (sequence === state.trendSequence) state.trendInFlight = false;
    endTrendSwitch(sequence, silent ? false : updated);
  }
}

modelBody.addEventListener('mouseover', event => {
  const row = event.target.closest('tr[data-model-name]');
  if (!row || !modelBody.contains(row)) return;
  syncModelHighlight(row.dataset.modelName);
});

modelBody.addEventListener('mouseleave', () => {
  syncModelHighlight(null);
});

// Only the model-name column is clickable; the number columns stay selectable
// so a double-click can copy a value without switching the trend.
modelBody.addEventListener('click', event => {
  const cell = event.target.closest('td.model');
  if (!cell || !modelBody.contains(cell)) return;
  const row = cell.parentElement;
  if (!row?.dataset.modelName) return;
  selectTrendModelFromChart(row.dataset.modelName);
});

// Keyboard equivalent of the row click, plus the hover highlight for focus.
modelBody.addEventListener('keydown', event => {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  const row = event.target.closest('tr[data-model-name]');
  if (!row || !modelBody.contains(row)) return;
  event.preventDefault();
  selectTrendModelFromChart(row.dataset.modelName);
});

modelBody.addEventListener('focusin', event => {
  const row = event.target.closest('tr[data-model-name]');
  if (!row || !modelBody.contains(row)) return;
  syncModelHighlight(row.dataset.modelName);
});

modelBody.addEventListener('focusout', () => {
  syncModelHighlight(null);
});

modeTokenBtn.addEventListener('click', () => {
  if (state.modelMode === 'token') return;
  state.modelMode = 'token';
  updateModelModeControls();
  refreshModelViews({ animate: true });
});

modeCostBtn.addEventListener('click', () => {
  if (modeCostBtn.disabled || state.modelMode === 'cost') return;
  state.modelMode = 'cost';
  updateModelModeControls();
  refreshModelViews({ animate: true });
});

modelSelect.addEventListener('change', () => {
  const selection = TrendSelection.decodeOptionValue(modelSelect.value);
  state.selectedModel = selection;
  persistTrendSelection(selection);
  loadTrend(selection);
});

// Refresh button state helper
function setRefreshButtonLoading(loading) {
  refreshBtn.disabled = loading;
  if (loading) {
    refreshBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span><span>刷新中…</span>';
  } else {
    refreshBtn.innerHTML = '<svg class="btn-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"></path><path d="M3 3v5h5"></path><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"></path><path d="M21 21v-5h-5"></path></svg><span>刷新数据</span>';
  }
}

// Initial Load & Polling (preserving independent promises per AGENTS.md)
async function initialLoad() {
  renderSkeletonSummary();
  renderSkeletonCards();
  await Promise.allSettled([
    loadProviderStatus(),
    loadAccountCards({ animate: true }),
    loadRecentUsage({ resetPage: true }),
    loadModels()
  ]);
}

refreshBtn.addEventListener('click', async () => {
  setRefreshButtonLoading(true);
  try {
    try {
      await getJSON('/api/refresh', { method: 'POST' });
    } catch (error) {
      notice.textContent = `账户快照刷新失败：${error.message}`;
      notice.classList.remove('hidden');
    }
    await Promise.allSettled([
      loadProviderStatus(),
      loadAccountCards({ animate: true }),
      loadRecentUsage({ resetPage: true }),
      loadModels({ bypassTrendCache: true })
    ]);
  } finally {
    setRefreshButtonLoading(false);
  }
});

// 60-second lightweight poll (does not poll models; refreshes current trend, no countup/skeleton).
// The scheduler waits for this whole batch to finish before starting its next
// delay, so slow requests cannot create overlapping polling rounds.
const pollScheduler = DashboardScheduling.createPollScheduler({
  intervalMs: 60_000,
  hidden: document.hidden,
  onPoll: () => Promise.allSettled([
    loadProviderStatus(),
    loadAccountCards({ animate: false }),
    loadRecentUsage(),
    loadTrend(state.selectedModel, { silent: true, bypassCache: true })
  ])
});

document.addEventListener('visibilitychange', () => {
  pollScheduler.setHidden(document.hidden);
});

initialLoad().finally(() => {
  pollScheduler.start({ completedAt: Date.now() });
});
