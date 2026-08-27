# UU API「Token 使用趋势」调查报告

调查时间：2026-08-27（Asia/Shanghai）  
目标页面：`https://uuapi.io/usage`（用户给出的 `https://uuapi.net` 当前生产页面落在 `.io` 域名）  
证据范围：登录后的运行时页面、筛选交互、Chart.js Tooltip、当期生产 bundle。未读取或记录 Authorization、Cookie、Access Token、Refresh Token、Session、API Key 的值。

核心结论：后续单模型趋势应直接请求 `/api/v1/usage/dashboard/snapshot-v2`，传入一个具体 `model`，再把返回的 `trend` 原样绘图；该接口已由 UU API 生产页面实证支持单模型过滤，前端不需要再次按模型聚合或过滤。

## 原版行为

### 默认时间范围

页面存在显式时间范围选择器，默认文案为「近24小时」，同时存在「粒度」选择器，默认是「按小时」。日期预设包括今天、昨天、近24小时、近7天、近14天、近30天、本月、上月和自定义起止日期。

「近24小时」的真实实现不是严格滚动 24 小时，而是：

`当前时间 - 24h → 取本地日期字符串 → start_date`  
`当前时间 → 取本地日期字符串 → end_date`

本次页面在 2026-08-27 下午加载时，实际构造：

```text
start_date=2026-08-26
end_date=2026-08-27
granularity=hour
timezone=Asia/Shanghai
```

因为只传日期，后端按日历日边界聚合。本次图表包含 `2026-08-26 01:00`，它在页面加载时已经早于 24 小时，证明「近24小时」实际上覆盖起止两个日历日内的记录，而不是精确的 `now - 24h` 窗口。

### 时间粒度

原版只提供 `hour` 和 `day` 两种粒度。日期变化时，前端自动选择规则是：

```text
ceil((end_date 00:00 - start_date 00:00) / 1 day) <= 1 ? hour : day
```

因此同一天或相邻两天自动用 `hour`，跨度超过 1 天自动用 `day`。用户仍可通过粒度下拉框手动改成另一种粒度；不存在 `minute`，也没有把 `auto` 作为 API 参数传给后端。

### X 轴规则

X 轴直接使用每个趋势项的 `date` 字段，是 Chart.js 的分类轴，不是连续时间轴：

```javascript
labels = trend.map(item => item.date)
```

小时粒度实际标签形如 `2026-08-26 01:00`；日粒度按同一规则使用后端返回的日标签。由于是分类轴，缺失的小时不会保留时间比例：`01:00`、`12:00`、次日 `00:00` 即使间隔不同，也会作为相邻分类等距绘制。

### 补零规则

后端没有为无调用时间桶补 0，前端也没有补零。全模型运行时图表只出现真实有数据的 7 个小时；中间无调用的小时完全缺席。筛选 `claude-opus-4-6` 后，24 小时视图只返回并显示 `2026-08-26 01:00` 一个数据点。

一个已返回时间桶中，某项指标为 0 时正常绘制 0；例如 Claude 样本的 `cache_creation_tokens=0` 显示在零线，并在 Tooltip 中显示 `0`。当 `trend=[]` 时，组件显示「暂无数据」。生产代码没有显式处理字段值 `null`；实现端应把缺失 Token 字段规范化为 0，避免 Chart.js 产生断线。

### 刷新行为

页面首次挂载或整页刷新时，会重新请求用量列表、汇总统计、模型统计和 `snapshot-v2`。页面「刷新」按钮也重新发起这四类请求。

时间范围或 API 密钥、模型、分组、请求类型、计费类型、计费模式变化时，同样重新请求四类数据。单独改变粒度时只重新请求 `snapshot-v2`，不会重取列表和统计。

页面没有发现趋势定时轮询；更新来自首次挂载、整页刷新、刷新按钮和筛选变化。

### 其他筛选对趋势的影响

趋势受页面用量筛选条件影响。传给 `snapshot-v2` 的公共筛选对象可包含：

```text
api_key_id
model
group_id
request_type / stream
billing_type
billing_mode
start_date
end_date
```

`model_source=requested` 只用于模型统计接口，不传给本页的 `snapshot-v2`。

## API

### 请求公共行为

生产 Axios client 的 `baseURL=/api/v1`，GET 请求拦截器会自动追加：

```text
timezone=<Intl.DateTimeFormat().resolvedOptions().timeZone>
```

本次环境和项目默认值均为 `Asia/Shanghai`。

应用层可见请求头名称如下；报告不记录任何值：

```text
Authorization
Cookie
Accept-Language
Content-Type
X-User-UI-Request
```

UU API 前端会使用浏览器 Cookie，并在存在登录令牌时设置 `Authorization`；用户端受保护接口还会设置 `X-User-UI-Request`。浏览器还会按同源请求规则添加常规传输头，但生产 JS 没有为该 GET 显式设置 `Origin` 或 `Referer`。UU API 趋势请求没有 `X-Device-ID` 要求。

### 1. GET `/api/v1/usage/dashboard/snapshot-v2`

这是当前「Token 使用趋势」生产页面真实使用的趋势接口。

默认请求结构：

```text
GET /api/v1/usage/dashboard/snapshot-v2
  ?start_date=2026-08-26
  &end_date=2026-08-27
  &granularity=hour
  &include_trend=true
  &include_model_stats=false
  &include_group_stats=true
  &timezone=Asia/Shanghai
```

筛选单模型时增加：

```text
&model=claude-opus-4-6
```

可随公共筛选对象增加 `api_key_id`、`group_id`、`request_type`/`stream`、`billing_type`、`billing_mode`。空值和 `undefined` 不进入最终 Query。

本页消费的响应顶层结构：

```json
{
  "trend": [],
  "groups": [],
  "models": []
}
```

`include_trend`、`include_model_stats`、`include_group_stats` 决定对应部分是否请求。本页设置 `include_model_stats=false`，模型统计由独立接口获取。

页面实际消费的每个 `trend` 项字段为：

```json
{
  "date": "2026-08-26 01:00",
  "input_tokens": 796,
  "output_tokens": 567,
  "cache_creation_tokens": 0,
  "cache_read_tokens": 384,
  "actual_cost": "number",
  "cost": "number"
}
```

`actual_cost` 和 `cost` 用于 Tooltip 页脚；Token 图线只依赖前五个数据字段。生产组件没有读取 `cache_hit_rate` 字段。

### 2. GET `/api/v1/usage/dashboard/models`

生产请求结构：

```text
GET /api/v1/usage/dashboard/models
  ?start_date=2026-08-26
  &end_date=2026-08-27
  &model_source=requested
  &timezone=Asia/Shanghai
```

它接受同一组筛选参数。为构造模型下拉框，应保留其他筛选但故意省略 `model`，否则已选模型会把模型统计也过滤成单项。

响应结构：

```json
{
  "models": [
    {
      "model": "grok-4.6",
      "requests": 41,
      "total_tokens": 4180000,
      "actual_cost": 1.44,
      "cost": 3.61,
      "account_cost": "number or omitted"
    }
  ]
}
```

本次运行时返回的模型全部有正请求数和正 Token，没有模型目录中“可调用但从未使用”的模型。当前页面下拉框最终显示 `claude-opus-4-6`、`gemini-3.7-flash`、`grok-4.5`、`grok-4.6`。

接口没有被生产页面读取的“最后调用时间”字段。生产页面会把多次请求得到的模型名累积到一个集合后按字母排序，所以页面下拉顺序不能用于判断最近使用模型，也不能当作 API 原始顺序。

### 3. GET `/api/v1/usage`

生产请求结构：

```text
GET /api/v1/usage
  ?page=1
  &page_size=20
  &start_date=2026-08-26
  &end_date=2026-08-27
  &sort_by=created_at
  &sort_order=desc
  &timezone=Asia/Shanghai
```

还支持公共筛选参数，包括 `model`。响应结构为：

```json
{
  "items": [
    {
      "id": "string or number",
      "created_at": "datetime",
      "model": "model name",
      "input_tokens": 0,
      "output_tokens": 0,
      "cache_read_tokens": 0,
      "cache_creation_tokens": 0,
      "actual_cost": 0,
      "total_cost": 0,
      "api_key": { "name": "omitted from this report" },
      "inbound_endpoint": "path",
      "request_type": "string",
      "stream": true,
      "billing_type": 0,
      "billing_mode": "token",
      "first_token_ms": 0,
      "duration_ms": 0
    }
  ],
  "total": 247
}
```

它最适合判断最近使用模型：请求 `page_size=1&sort_by=created_at&sort_order=desc`，取第一条非空 `model`。不应为趋势从 `/usage` 分页后自行聚合，因为 `snapshot-v2` 已直接提供相同筛选条件下的服务端聚合结果。

### 4. GET `/api/v1/usage/stats`

本页使用此接口填充所选范围的请求数、Token、费用、平均耗时和端点分布。参数为公共筛选对象加 `timezone`。

与本任务相关的汇总字段包括：

```text
total_requests
total_tokens
total_input_tokens
total_output_tokens
total_cache_read_tokens
total_cache_creation_tokens
total_actual_cost
total_cost
average_duration_ms
endpoints[]
```

它适合范围总计，不提供按小时/日的趋势数组，因此不是模型趋势主数据源。

### 5. GET `/api/v1/usage/dashboard/trend`

生产 API client 中存在：

```javascript
getDashboardTrend(params) => GET /usage/dashboard/trend?...
```

client 会原样转发调用方参数，因此可携带 `model`、日期、粒度和自动附加的 `timezone`。但是当前用户「使用记录」页面没有调用该接口，实际调用的是 `snapshot-v2`。本次实现依据不依赖 `/trend`，避免把“client 能构造参数”误当成“当前生产卡片已运行验证”。

### 6. GET `/api/v1/usage/dashboard/stats`

该接口存在于生产 client，也正被当前 `api-usage-dashboard` 用于账户总览快照；当前 UU API「使用记录」页面的范围统计则调用 `/usage/stats`。它没有本页 Token 趋势数组，不应替代 `snapshot-v2`。

## 五个指标映射

| UI 指标 | 后端字段 / 计算方法 |
| --- | --- |
| 输入 Tokens | `trend[i].input_tokens` |
| 输出 Tokens | `trend[i].output_tokens` |
| 缓存创建 | `trend[i].cache_creation_tokens` |
| 缓存读取 | `trend[i].cache_read_tokens` |
| 缓存命中率 | 前端计算：`cache_read_tokens / (input_tokens + cache_read_tokens + cache_creation_tokens) * 100` |

输出 Tokens 不进入缓存命中率分母。缓存命中率不是后端直接返回字段。

## 缓存命中率公式

生产 bundle 中 dataset 的原始逻辑是：

```javascript
const denominator = item.input_tokens
  + item.cache_read_tokens
  + item.cache_creation_tokens

cache_hit_rate = denominator > 0
  ? item.cache_read_tokens / denominator * 100
  : 0
```

即：

```text
cache_hit_rate = cache_read_tokens
                 / (input_tokens + cache_read_tokens + cache_creation_tokens)
                 * 100
```

分子：`cache_read_tokens`。  
分母：`input_tokens + cache_read_tokens + cache_creation_tokens`。  
分母为 0：前端返回 `0`，Tooltip 显示 `0.0%`。

真实数据验证来自筛选 `claude-opus-4-6` 后的 `2026-08-26 01:00` Tooltip：

```text
input_tokens          = 796
output_tokens         = 567
cache_creation_tokens = 0
cache_read_tokens     = 384

cache_hit_rate
= 384 / (796 + 384 + 0) * 100
= 32.542372881...%
→ Tooltip 保留 1 位小数：32.5%
```

页面实际显示 `32.5%`，与生产公式完全一致。`output_tokens=567` 只作为独立曲线显示，没有进入分母。

## 时间聚合算法

数据流为：

```text
日期范围 + granularity + 筛选条件
→ snapshot-v2 服务端分桶求和
→ 返回仅包含有数据的桶
→ 前端按返回顺序作为分类轴绘制
```

小时粒度中，`date="2026-08-26 01:00"` 表示 `[2026-08-26 01:00:00, 2026-08-26 02:00:00)` 的聚合桶；Token 与费用字段是该桶内符合所有筛选条件记录的求和。日粒度相应表示本地日 `[00:00:00, 次日 00:00:00)`。

请求带 `timezone=Asia/Shanghai`，所以日期边界应以该时区解释。前端不做二次分桶、不补零，也不按真实时间差重新定位点。

## 单模型过滤

**现有 API 是否直接支持 `model=`：YES。**

推荐且已由生产页面运行验证的请求格式：

```text
GET /api/v1/usage/dashboard/snapshot-v2
  ?start_date=2026-08-26
  &end_date=2026-08-27
  &granularity=hour
  &model=claude-opus-4-6
  &include_trend=true
  &include_model_stats=false
  &include_group_stats=false
  &timezone=Asia/Shanghai
```

本次在页面选择 `claude-opus-4-6` 后：

- 模型分布只剩 `claude-opus-4-6`，请求数为 4；
- 用量明细只剩该模型；
- 趋势只剩该模型在 `2026-08-26 01:00` 的一个数据点；
- 生产代码直接执行 `trendData = response.trend || []`，没有任何 `filter(item.model === selectedModel)` 或前端聚合逻辑。

因此返回的 `trend` 已经是单模型聚合结果，不需要前端再次过滤。后续产品没有必要实现“全部模型”选项。

## 模型列表

### 模型列表数据源

使用：

```text
GET /api/v1/usage/dashboard/models
  ?start_date=<与趋势相同>
  &end_date=<与趋势相同>
  &model_source=requested
  &timezone=Asia/Shanghai
```

保留 API 密钥、分组、类型、计费条件等会改变趋势可用性的筛选，但不要传当前 `model`。取 `response.models[].model` 去重，并过滤 `requests <= 0` 或 `total_tokens <= 0` 的异常项。这样下拉框中的每个模型都在当前趋势范围和其他筛选条件下真实产生过用量，切换后不会天然得到空图。

选择 `model_source=requested`，因为产品下拉展示的是调用者请求的模型名；不要混入上游重写模型或映射名。

该接口同时提供 `requests`、`total_tokens`、`actual_cost`、`cost`，但生产页面没有使用或暴露最后调用时间字段。它不会返回纯模型目录中的未使用模型。

### 默认模型兜底逻辑

```text
fresh models list
→ DEFAULT_TREND_MODEL 存在：使用配置值
→ 否则查最近一条 usage：使用其 model
→ 再否则取 models 中 total_tokens 最大者
→ 再否则取稳定排序后的第一项
```

具体建议：

1. 先用不带 `model` 的 `/usage/dashboard/models` 获取当前可用集合。
2. `DEFAULT_TREND_MODEL` 在集合中时直接选中。
3. 不存在时，请求 `/usage?page=1&page_size=1&sort_by=created_at&sort_order=desc`，带同一时间范围和其他筛选条件；若第一条 `model` 在集合中，选择它。这是唯一能可靠表达“最近使用”的现有数据源。
4. 若没有明细或模型名为空，选择 `total_tokens` 最大的模型；不要依赖 API 顺序或 UU 页面下拉顺序。
5. 若 Token 也相同，再按模型名升序取第一项，保证刷新后结果稳定。

## 图表实现

原版使用 **Chart.js**，生产 chunk 为 `vendor-chart-*.js`，组件注册 LineController、LineElement、PointElement、CategoryScale、LinearScale、Tooltip、Legend，并通过 Vue 包装组件绘制折线图。

关键配置：

| 行为 | 原版配置 |
| --- | --- |
| 图形 | 五条 line；前四条 Token 线带 area fill，命中率不填充 |
| 平滑 | `tension: 0.3` |
| 数据点 | 未关闭 PointElement，实际显示圆形点 |
| 输入颜色 | `#3b82f6` |
| 输出颜色 | `#10b981` |
| 缓存创建颜色 | `#f59e0b` |
| 缓存读取颜色 | `#06b6d4` |
| 命中率颜色 | `#8b5cf6`，`borderDash: [5,5]` |
| 左 Y 轴 | Token 数；按 B/M/K 格式化，固定 2 位小数 |
| 右 Y 轴 | `yPercent`，固定 `min:0, max:100`，刻度加 `%` |
| 命中率轴 | `yAxisID: "yPercent"` |
| X 轴 | CategoryScale；直接显示后端 `date`，无自定义 formatter |
| Tooltip | `interaction.mode="index"`、`intersect=false`；同一 X 显示五项指标；命中率 1 位小数，Token 用 B/M/K；页脚显示 Actual 与 Standard 费用 |
| Legend | 顶部、圆点样式；未禁用默认 click，因而可点击隐藏/显示曲线 |
| 响应式 | `responsive:true`、`maintainAspectRatio:false` |

Token 格式化规则：

```text
>= 1,000,000,000 → value / 1e9，2 位小数 + B
>= 1,000,000     → value / 1e6，2 位小数 + M
>= 1,000         → value / 1e3，2 位小数 + K
其他             → locale string
```

0 值正常显示；无时间桶不生成点；空数组显示无数据状态。

## 推荐给 api-usage-dashboard 的实现方案

主链路：

```text
同一范围的 models 聚合
→ 解析 DEFAULT_TREND_MODEL / 最近使用兜底
→ snapshot-v2(model=<单个模型>)
→ 规范化趋势点
→ Chart.js 五曲线绘制
```

建议后端在现有 `UsageProviderClient` 上增加两个只读方法：

```text
get_dashboard_models(start_date, end_date, filters_without_model)
get_token_trend(start_date, end_date, granularity, model, filters)
```

`get_token_trend` 应调用 `snapshot-v2`，固定：

```text
include_trend=true
include_model_stats=false
include_group_stats=false
```

现有 `_get()` 已自动添加项目 `TIMEZONE`，并复用内存中的认证头与一次 401/403 刷新逻辑，适合沿用；不要把凭据或趋势响应写入 `.env`、SQLite 或日志。趋势是即时查询结果，当前 SQLite `snapshots` 表只保存账户快照，不必为了复刻卡片而修改其含义。

建议内部趋势点结构：

```text
date
input_tokens
output_tokens
cache_creation_tokens
cache_read_tokens
cache_hit_rate
actual_cost
cost
```

其中前四个 Token 字段在服务端响应缺失时转为 0；命中率严格复用 UU 公式，并在分母为 0 时返回 0。

前端只提供单选模型框，不创建“全部模型”：

```text
Token 使用趋势                [ gpt-5.6-terra ▼ ]

输入 Tokens  输出 Tokens  缓存创建  缓存读取  缓存命中率

                         趋势图
```

模型切换后仅重新请求选中模型的 `snapshot-v2` 趋势；时间范围或其他公共筛选变化时，先刷新不带 `model` 的模型集合，重新执行默认模型有效性判断，再请求单模型趋势。

最后一个实现判断：如果产品文案继续写「近24小时」，应改为发送精确时间戳并确认后端接受，或把文案改为「近两日/昨日到今日」。若完全复刻 UU API 当前行为，就保留日期参数和当前日历日语义，但不要把它解释成严格滚动 24 小时。
