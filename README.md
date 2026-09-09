# API Usage Dashboard

本机运行的三站统一余额/用量 Dashboard：UU API、云渡、MyTokk。三站共享同一套只读 Adapter；认证来自本机 Playwright 持久化 Chromium 的真实网站请求，Bearer Token、Cookie 和设备标识不会写入 `.env`、SQLite 或日志。

## v0.3 Dashboard Analytics

- 三站余额、今日消费、今日请求、RPM/TPM、今日 Token
- 模型分布：按 Token 查看跨站点模型占比；只有成本单位明确可比时才允许“按实际消费”
- 单模型 Token 使用趋势：输入、输出、缓存创建、缓存读取、缓存命中率
- 模型下拉框列出真实产生过用量的模型；“全部模型”是客户端逐模型请求后合并的选择，最多同时请求 3 个模型，部分失败时保留可用数据
- 默认趋势模型：`DEFAULT_TREND_MODEL` → 最近使用模型 → Token 最大模型
- 最近调用显示“推理强度”，不再显示 API Key 列
- Analytics 接口支持 Provider 部分失败：至少一站成功即返回 `200 + partial=true`；全部失败返回 503
- SQLite 仍只保存账户快照，趋势数据即时从上游只读接口获取

缓存命中率：`cache_read / (input + cache_read + cache_creation) * 100`，Output Token 不进入分母。

## 资源使用

- 后台首次采集只执行一次，后续采集在完整的 `COLLECT_INTERVAL_SECONDS` 间隔后开始。
- 浏览器认证管理器与 Chromium 生命周期分离。自动登录成功后关闭自动页面并释放 Chromium/驱动；内存凭据和专用 Playwright 线程保留，后续认证失败或手动登录时按需重新启动浏览器。用户手动打开的登录页不会自动关闭。
- 页面轮询在每轮请求完成 60 秒后才安排下一轮；隐藏页面不安排新轮询，重新可见时按上一轮完成时间恢复。趋势请求保留 45 秒、32 项客户端缓存，轮询与手动刷新绕过缓存。
- 单模型趋势的上游 HTTP 请求在进程内最多 6 个并行；认证恢复等待不占用该限额。
- SQLite 通过每站最新快照指针读取看板数据；旧数据库首次启动会回填一次，之后不会为最新快照查询扫描历史记录。

## 安装与启动

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

也可以直接使用仓库 `.vscode/launch.json`。Dashboard：`http://127.0.0.1:8765`。

## Analytics 时间范围

v0.3 不提供时间范围选择器。趋势固定使用配置的 `TIMEZONE`：`start_date=昨天`、`end_date=今天`、`granularity=hour`。默认 `Asia/Shanghai`；页面展示日期范围，不把它描述成严格滚动“近 24 小时”。

## 成本单位

`currency_label` 只是显示标签，不代表不同 Provider 的成本可以相加。三个 Provider 默认使用不同 `cost_group`：

```dotenv
UUAPI_COST_GROUP=uuapi
YUNDU_COST_GROUP=yundu
MYTOKK_COST_GROUP=mytokk
```

只有确认不同站点的成本使用同一可比较单位后，才把它们配置成相同 group。成本缺失保留 `null`，不会被当成 0。

## 三站 Analytics Contract Probe

UU API 的单模型趋势已经做过生产运行时调查。云渡/MyTokk 与 UU 的运行时契约在本机有效登录态下验证：

```powershell
python scripts/probe_analytics_contract.py
```

脚本只做只读 GET，验证 `/usage/dashboard/models` 和 `/usage/dashboard/snapshot-v2?model=...` 的结构；只打印状态、字段名和类型，不打印 Authorization、Cookie、Token 或完整响应数据。

## 测试

```powershell
pytest
```

单元测试使用 `httpx.MockTransport` / fake clients，不访问真实中转站。

## 本地 API

```text
GET  /api/providers
GET  /api/auth/status
POST /api/auth/open/{provider_slug}
GET  /api/dashboard
POST /api/refresh
GET  /api/usage?limit=50
GET  /api/history?hours=168
GET  /api/analytics/models
GET  /api/analytics/token-trend?model=<model>
```

成功但无数据是 `HTTP 200 + items=[]`；三站全部请求失败时返回 HTTP 503，不伪装成空成功。

## 安全边界

- SQLite：`data/usage.db`
- Chromium Profile：`data/browser-profile/`
- 默认只监听 `127.0.0.1`
- 不保存密码、Bearer Token、Cookie、Access Token 到数据库或配置文件
- 浏览器 Profile 包含网站 Session，应视为敏感本地数据，不要同步或提交 Git
- 上游只调用只读 GET
