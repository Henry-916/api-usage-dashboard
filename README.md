# API Usage Dashboard

一个只运行在本机的三站统一余额/用量 Dashboard，当前针对：

- UU API — `https://uuapi.net/api/v1`
- 云渡 — `https://yundu.lol/api/v1`
- MyTokk — `https://api.mytokk.com/api/v1`

三站共享同一套 Adapter，读取 `/auth/me`、`/usage/dashboard/stats` 和 `/usage`。MyTokk 额外支持 `X-Device-ID`。

## MVP 功能

- 三站当前余额
- 今日实际消费 / 今日请求 / 今日 Token / RPM / TPM
- 合并显示最近调用：模型、API Key 名称、Input / Output / Cache Token、实际费用、延迟
- 每 10 分钟自动采集一次快照到 SQLite
- 手动刷新
- 401/403 会显示为认证过期，不会把凭据返回给前端或写入 SQLite

## 运行

要求 Python 3.11+。

```powershell
cd api-usage-dashboard
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
Copy-Item .env.example .env
```

编辑 `.env`，填写三家**账户后台登录态使用的 Bearer Token**：

```dotenv
UUAPI_BEARER_TOKEN=...
YUNDU_BEARER_TOKEN=...
MYTOKK_BEARER_TOKEN=...
MYTOKK_DEVICE_ID=...
```

这些不是用于调用模型的 `sk-...` API Key。不要把 `.env` 提交到 Git；项目已在 `.gitignore` 中排除它。

启动：

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

浏览器打开：

```text
http://127.0.0.1:8765
```

## 测试

```powershell
pip install -e ".[dev]"
pytest
```

测试使用 `httpx.MockTransport`，不会访问真实中转站，也不需要真实凭据。

## 数据

SQLite 默认位于：

```text
data/usage.db
```

主要 API：

```text
GET  /api/providers
GET  /api/dashboard
POST /api/refresh
GET  /api/usage?limit=50
GET  /api/history?hours=168
```

## 安全边界

- 默认只监听 `127.0.0.1`，不要直接暴露到公网。
- `.env`、数据库和任何账户凭据都不应提交到仓库。
- 上游只调用只读 GET 接口；`POST /api/refresh` 只是本地触发刷新。
- 当前 MVP 不保存密码，不实现充值、API Key 创建/删除或任何上游写操作。

## 下一步

当前 MVP 的唯一明显短板是 Bearer Token 可能过期。下一版可以加入 Playwright persistent profile：首次人工登录三站，后续由本地浏览器会话自动续期，避免手工维护 Token。
