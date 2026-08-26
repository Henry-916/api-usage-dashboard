const cards = document.querySelector('#cards');
const authPanel = document.querySelector('#authPanel');
const usageBody = document.querySelector('#usageBody');
const refreshBtn = document.querySelector('#refreshBtn');
const updatedAt = document.querySelector('#updatedAt');
const notice = document.querySelector('#notice');

const fmtNum = (value) => value == null ? '—' : new Intl.NumberFormat('zh-CN').format(value);
const fmtMoney = (value, label) => value == null ? '—' : `${Number(value).toFixed(4)} ${label || ''}`.trim();
const fmtTime = (value) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false });
};
const esc = (value) => String(value ?? '—').replace(/[&<>"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[ch]));

function renderAuth(items) {
  authPanel.innerHTML = items.map(item => {
    const ready = item.authenticated && (!item.requires_device_id || item.device_id_captured);
    const detail = ready
      ? `已捕获登录态${item.captured_at ? ` · ${esc(fmtTime(item.captured_at))}` : ''}`
      : item.authenticated
        ? '已捕获 Bearer，但缺少设备标识'
        : '需要在本地浏览器登录';
    return `
      <article class="auth-row">
        <div class="auth-copy">
          <span class="status ${ready ? '' : 'bad'}"></span>
          <div><strong>${esc(item.name)}</strong><span>${detail}</span></div>
        </div>
        <button class="secondary login-btn" data-provider="${esc(item.slug)}">${ready ? '打开后台' : '登录'}</button>
      </article>`;
  }).join('');

  document.querySelectorAll('.login-btn').forEach(button => {
    button.addEventListener('click', async () => {
      button.disabled = true;
      const provider = button.dataset.provider;
      try {
        await getJSON(`/api/auth/open/${encodeURIComponent(provider)}`, { method: 'POST' });
        notice.textContent = '浏览器已切到对应站点。完成登录后，网页会自动捕获新的登录态；再点“刷新数据”即可。';
        notice.classList.remove('hidden');
        setTimeout(load, 2500);
      } catch (error) {
        notice.textContent = `打开登录页失败：${error.message}`;
        notice.classList.remove('hidden');
      } finally {
        button.disabled = false;
      }
    });
  });
}

function renderCards(items) {
  cards.innerHTML = items.map(item => {
    const cost = item.today_actual_cost ?? item.today_cost;
    const hasError = Boolean(item.error);
    return `
      <article class="card">
        <div class="card-top">
          <div><p class="eyebrow">${esc(item.provider)}</p><h2>${esc(item.provider_name)}</h2></div>
          <span class="status ${hasError ? 'bad' : ''}"></span>
        </div>
        <div class="balance">${fmtMoney(item.balance, item.currency_label)}</div>
        <div class="muted">当前余额</div>
        <div class="metric-grid">
          <div class="metric"><span>今日消费</span><strong>${fmtMoney(cost, item.currency_label)}</strong></div>
          <div class="metric"><span>今日请求</span><strong>${fmtNum(item.today_requests)}</strong></div>
          <div class="metric"><span>RPM / TPM</span><strong>${fmtNum(item.rpm)} / ${fmtNum(item.tpm)}</strong></div>
          <div class="metric"><span>今日 Token</span><strong>${fmtNum(item.today_tokens)}</strong></div>
        </div>
        ${hasError ? `<div class="error">${esc(item.error)}</div>` : ''}
      </article>`;
  }).join('');
}

function renderUsage(items) {
  if (!items.length) {
    usageBody.innerHTML = '<tr><td colspan="9" class="muted">暂无数据；首次使用请在上方完成三站登录。</td></tr>';
    return;
  }
  usageBody.innerHTML = items.map(item => {
    const cache = (item.cache_read_tokens || 0) + (item.cache_creation_tokens || 0);
    return `
      <tr>
        <td>${esc(fmtTime(item.created_at))}</td>
        <td>${esc(item.provider_name)}</td>
        <td class="model">${esc(item.model)}</td>
        <td>${esc(item.api_key_name)}</td>
        <td>${fmtNum(item.input_tokens)}</td>
        <td>${fmtNum(item.output_tokens)}</td>
        <td>${fmtNum(cache)}</td>
        <td>${item.actual_cost == null ? '—' : Number(item.actual_cost).toFixed(5)}</td>
        <td>${item.duration_ms == null ? '—' : `${Math.round(item.duration_ms)} ms`}</td>
      </tr>`;
  }).join('');
}

async function getJSON(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
  return response.json();
}

async function load() {
  try {
    const [dashboard, usage, providers] = await Promise.all([
      getJSON('/api/dashboard'), getJSON('/api/usage?limit=50'), getJSON('/api/providers')
    ]);
    renderCards(dashboard);
    renderUsage(usage);
    renderAuth(providers);
    updatedAt.textContent = `更新：${new Date().toLocaleTimeString('zh-CN', {hour12: false})}`;

    const missing = providers.filter(p => !p.authenticated).map(p => p.name);
    if (missing.length) {
      notice.textContent = `等待登录：${missing.join('、')}。点击“登录”，在程序打开的本地 Chromium 中完成登录即可，不需要复制 Bearer Token。`;
      notice.classList.remove('hidden');
    } else if (!notice.textContent.includes('浏览器已切到')) {
      notice.classList.add('hidden');
    }
  } catch (error) {
    notice.textContent = `加载失败：${error.message}`;
    notice.classList.remove('hidden');
  }
}

refreshBtn.addEventListener('click', async () => {
  refreshBtn.disabled = true;
  refreshBtn.textContent = '刷新中…';
  try {
    await getJSON('/api/refresh', { method: 'POST' });
    await load();
  } catch (error) {
    notice.textContent = `刷新失败：${error.message}`;
    notice.classList.remove('hidden');
  } finally {
    refreshBtn.disabled = false;
    refreshBtn.textContent = '刷新数据';
  }
});

load();
setInterval(load, 60_000);
