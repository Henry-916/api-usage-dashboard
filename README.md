# API Usage Dashboard

本机运行的三站统一余额/用量 Dashboard：

- UU API — `https://uuapi.net/api/v1`
- 云渡 — `https://yundu.lol/api/v1`
- MyTokk — `https://api.mytokk.com/api/v1`

三站共享同一套 Adapter，读取 `/auth/me`、`/usage/dashboard/stats` 和 `/usage`。MyTokk 的请求额外兼容 `X-Device-ID`。

## v0.2：不再手抄 Bearer Token

认证链：

```text
Playwright persistent Chromium
        ↓
你在网站正常登录
        ↓
监听网站真实 /api/v1 请求
        ↓
在内存捕获 Authorization / X-Device-ID
        ↓
统一 Usage Adapter
```

Bearer Token 不写入 `.env`、SQLite 或日志。网站登录 Session 保存在本机 `data/browser-profile/`，该目录已被 `.gitignore` 排除。

## 功能

- 三站当前余额
- 今日实际消费 / 今日请求 / 今日 Token / RPM / TPM
- 最近调用：模型、API Key 名称、Input / Output / Cache Token、实际费用、延迟
- 每 10 分钟自动采集 SQLite 快照
- 首次人工网页登录，此后复用持久化浏览器 Profile
- 401/403 时刷新对应站点页面，尝试捕获新的 Authorization 后重试一次
- Dashboard 显示各站登录状态并提供“登录/打开后台”按钮

## 安装

要求 Python 3.11+。

```powershell
cd api-usage-dashboard
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m playwright install chromium
Copy-Item .env.example .env
```

`.env` 不需要任何账户 Token。默认配置即可启动。

## 启动

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

默认会打开一个独立 Chromium，并打开 UU API、云渡、MyTokk 三个后台页。第一次在这个 Chromium 中分别完成登录。程序会监听站点自己的 API 请求并捕获认证 Header；敏感值只保存在当前 Python 进程内存。

Dashboard：

```text
http://127.0.0.1:8765
```

如果某站显示“需要登录”，点击 Dashboard 对应的“登录”按钮，在 Chromium 中完成登录后再点“刷新数据”。

## 浏览器设置

```dotenv
BROWSER_PROFILE_PATH=data/browser-profile
BROWSER_HEADLESS=false
BROWSER_AUTO_OPEN=true
```

首次登录必须使用 `BROWSER_HEADLESS=false`。已有有效 Profile 后可以尝试 `BROWSER_HEADLESS=true`，但发生登录过期时仍需切回可见模式重新登录。

## 测试

```powershell
python -m pip install -e ".[dev]"
pytest
```

单元测试使用 `httpx.MockTransport` 与假的凭据源，不访问真实中转站，也不需要真实账户凭据。

## 本地 API

```text
GET  /api/providers
GET  /api/auth/status
POST /api/auth/open/{provider_slug}
GET  /api/dashboard
POST /api/refresh
GET  /api/usage?limit=50
GET  /api/history?hours=168
```

## 数据与安全边界

- SQLite：`data/usage.db`
- Chromium Profile：`data/browser-profile/`
- 默认只监听 `127.0.0.1`，不要直接暴露到公网。
- 不保存密码、Bearer Token、Cookie、Access Token 到数据库或配置文件。
- 持久化浏览器 Profile 本身包含网站登录 Session，应视为敏感本地数据，不要复制、同步或提交 Git。
- 上游仅调用只读 GET；本地 `POST /api/refresh` 和 `/api/auth/open/...` 不会修改中转站账户数据。
