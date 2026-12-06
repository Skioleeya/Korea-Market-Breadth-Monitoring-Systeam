# 韩股广度监控系统 (Pro) — 系统架构与工程规范

> **唯一技术蓝图声明**：本文件为仓库唯一工程规范文档，全项目开发、验证与上线均严格以本文件及根目录 `AGENTS.md` 为准。
> **目标环境**：本机开发环境（Python 3.12+）→ 单台 2c 4GB 20GB Linux 云服务器（`uvicorn --workers 1`）
> **数据规模**：KRX 常规盘 15 秒网格采样 ≈ 1,560 条/天（~300KB/天，年数据量 < 80MB）
> **架构原则**：单进程异步、零重型中间件、15 秒唯一真相源、严格单向分层（L3→L2→L1→L0）、零业务硬编码、Fail-Fast

## 1. 系统整体架构与单向分层图

```mermaid
flowchart TB
    subgraph Upstream["上游权威源 (Naver Finance 唯一网关)"]
        STATUS_API["GET /front-api/marketStatus?exchanges=krx<br/>交易日判定 / 常规盘开收盘状态权威源"]
        BREADTH_API["GET /api/index/{KOSPI|KOSDAQ}/integration<br/>upDownStockInfo 涨跌/平盘/涨跌停唯一采集源"]
    end

    subgraph App["FastAPI + Uvicorn (--workers 1) | 严格单向分层 L3 → L2 → L1 → L0"]
        subgraph L3["L3_api (路由与协议适配层)"]
            AUTH_HOOK["auth_hook.py<br/>统一鉴权挂载点 (上线前启用 Cookie 登录)"]
            ROUTES_SSE["routes_stream.py + sse_format.py<br/>GET /api/stream?tier=15|30|60"]
            ROUTES_REST["routes_rest.py<br/>/api/health /api/archives /api/archive/{date}"]
            MAIN["main.py (唯一组装根)"]
        end

        subgraph L2["L2_service (会话编排与广播层)"]
            CLOCK["session_clock.py<br/>日历唤醒 + Naver 权威状态机"]
            LOOP["collect_loop.py<br/>15s 整点时隙采集编排 (回调注入)"]
            BUFFER["day_buffer.py<br/>当日 15s 真相内存表"]
            HUB["broadcaster.py<br/>多档位 SSE 订阅队列与心跳"]
            ARCH_JOB["archive_job.py<br/>收盘幂等归档与启动补归档"]
        end

        subgraph L1["L1_infra (外部 I/O 与配置加载层)"]
            CLIENT["naver_client.py<br/>httpx 异步连接池 (无重试/无回退)"]
            PARSER["naver_parser.py<br/>严格 Schema 校验与整型解析"]
            CAL["trading_calendar.py<br/>exchange_calendars XKRX 预排程"]
            REPO["sqlite_repo.py<br/>SQLite WAL 同步读写"]
            ARCH_IO["archive_writer.py / archive_reader.py<br/>gzip 读写"]
            CFG["config_loader.py<br/>YAML 独立加载 (缺键即抛错)"]
        end

        subgraph L0["L0_domain (纯业务模型与纯函数计算层)"]
            TICK["tick.py<br/>RawTick / EnrichedTick 不可变值对象"]
            IND["indicators.py<br/>动态分母 / 15s 底层 Δ5M / A/D Ratio"]
            REGIME["regime.py<br/>Bull / Bear / Neutral 判定"]
            TIER["tier_view.py<br/>15s 基础单位 → 30s(2单位)/60s(4单位) 聚合"]
        end
    end

    subgraph Storage["本地持久化存储"]
        SQLITE[("data/breadth.db<br/>SQLite WAL 真相源 (仅存 15s 原始计数)")]
        GZ[("data/archive/YYYY-MM-DD.json.gz<br/>冷数据归档 (~15KB/天)")]
    end

    subgraph Client["浏览器前端 (Vanilla JS 模块化 + 本地 ECharts)"]
        UI_CTRL["控制区: 实盘/回测切换 + 15s/30s/60s 档位切换"]
        UI_KPI["8 格 KPI + 会话状态胶囊"]
        UI_CHARTS["Apache ECharts 三图联动 (echarts.connect)"]
    end

    STATUS_API --> CLIENT
    BREADTH_API --> CLIENT
    L3 --> L2 --> L1 --> L0
    REPO --> SQLITE
    ARCH_IO --> GZ
    NGINX["Nginx 反向代理 (SSE 关缓冲)"]
    Client <-->|"SSE / REST"| NGINX <--> L3
```

**分层铁律（对应 `AGENTS.md` R4）**：
- 允许的 `import` 方向仅限 `L3_api → L2_service → L1_infra → L0_domain`。同层模块禁止环形依赖，下层严禁 `import` 上层。
- `collect_loop` 通过 `main.py` 注入的 `on_tick` / `on_status` 回调通知 `broadcaster`，不直接依赖推送与传输细节。

---

## 2. 上游 Naver Finance 接口契约（本机探针实测确认）

系统遵循**单一职责单接口、无回退（No Fallback）、缺字段即停采**原则。两个上游接口分工独立，互不替代：

### 2.1 广度数据唯一采集接口
- **Endpoint**：`GET https://m.stock.naver.com/api/index/{market}/integration`（`market` 取 `KOSPI`、`KOSDAQ`，两路并发请求）
- **为何唯一选用该接口（实测依据）**：
  - `polling.finance.naver.com/api/realtime/domestic/index/{market}` 与 `m.stock.naver.com/api/index/{market}/basic` **均不含** `riseCount / fallCount / steadyCount / upperCount / lowerCount` 字段。
  - `/api/index/{market}/integration` 稳定返回 `upDownStockInfo` 字典，实测结构如下：
    ```json
    {
      "itemCode": "KOSPI",
      "upDownStockInfo": {
        "upperCount": "1",
        "riseCount": "127",
        "lowerCount": "0",
        "fallCount": "759",
        "steadyCount": "24"
      }
    }
    ```
- **字段语义（经 Naver 前端 `total-*.js` 渲染模板 `${riseCount} (${upperCount})` 实测核实）**：
  - `riseCount` 为上涨总家数（**已包含** `upperCount` 涨停家数）；`fallCount` 为下跌总家数（**已包含** `lowerCount` 跌停家数）；`steadyCount` 为平盘家数。
  - 全市场样本分母 `total = adv + dec + steady` 不得重复加计 `upperCount` 与 `lowerCount`。
- **严格校验规则**：5 个键必须全部存在且可解析为非负整数（去除千分位逗号后转换），且单市场 `rise + fall + steady > 0`。禁止使用 `.get("upperCount", 0)` 填默认值。

### 2.2 交易日与开收盘权威状态接口
- **Endpoint**：`GET https://m.stock.naver.com/front-api/marketStatus?exchanges=krx`
- **实测响应结构**：
  ```json
  {
    "isSuccess": true,
    "result": {
      "serverTime": "2026-12-06T15:49:04+09:00",
      "exchanges": [
        {
          "exchange": "krx",
          "zoneId": "Asia/Seoul",
          "statuses": [
            {
              "marketType": "KOSPI",
              "stockType": "stock",
              "today": { "date": "2026-12-06", "isTradingDay": false, "isWeekdayHoliday": false },
              "latest": {
                "tradeBaseAt": "2026-12-04",
                "session": {
                  "marketStatusDetailType": "close",
                  "marketSessionType": "afterMarket",
                  "openAt": "2026-12-04T20:00:00+09:00",
                  "closeAt": "2026-12-05T08:00:00+09:00"
                }
              },
              "next": {
                "tradeBaseAt": "2026-12-07",
                "session": {
                  "marketStatusDetailType": "preopen",
                  "openAt": "2026-12-07T08:00:00+09:00",
                  "closeAt": "2026-12-07T09:00:00+09:00"
                }
              }
            }
          ]
        }
      ]
    }
  }
  ```
- **关键判定规则（过滤韩国 NXT 盘后市场干扰）**：
  - 取 `exchange == "krx"` 下 `marketType in ("KOSPI", "KOSDAQ")` 且 `stockType == "stock"` 的条目（或 `marketType == "KOSPI" and stockType == "etf"` 作为纯常规盘参照）。
  - **今日是否开盘**：以 `today.isTradingDay == true` 为权威判定。
  - **常规盘是否交易中（OPEN）**：`today.isTradingDay == true` 且 `latest.tradeBaseAt == today.date` 且 `latest.session.marketSessionType == "regularMarket"` 且 `latest.session.marketStatusDetailType == "open"`。
  - **常规盘是否已收盘（REGULAR_CLOSED）**：当日曾进入常规盘（或当前 KST 时间 ≥ 日历收盘时刻），且满足以下任一条件即判定常规盘已结束并产出收盘终值：
    1. `latest.session.marketSessionType == "regularMarket"` 且 `latest.session.marketStatusDetailType == "close"`（常规盘刚收盘）；
    2. `latest.session.marketSessionType == "afterMarket"`（已切入盘后阶段，常规盘必已收盘）。

---

## 3. 日历唤醒、Naver 权威对齐与会话状态机

### 3.1 双层日历职责划分
1. **本地预排程层（`exchange_calendars` 的 `XKRX` 日历）**：
   - 仅用于**决定何时唤醒进程自检**，自动覆盖周末、农历春节/中秋及替代休日、固定公休日、12/31 年末休市、年初首日推迟 1 小时开盘。
   - **已知边界**：`exchange_calendars` 中韩国高考（修能日 CSAT）推迟 1 小时及临时公休日/选举日为库内维护列表，存在发版滞后；且在 Python 3.14 Windows 环境下存在 C 扩展崩溃风险，运行环境统一要求 **Python 3.12** 并锁定库版本。
2. **运行时权威层（Naver `/front-api/marketStatus`）**：
   - 当本地日历与 Naver 状态不一致时，**一律以 Naver Finance 为准**：
     - 本地日历判“交易日”，但唤醒后 Naver 返回 `today.isTradingDay == false`（如临时公休日未入库）：立即切入 `HOLIDAY`，当日不采集。
     - 本地日历判“09:00 开盘”，但当日为修能日（10:00 开盘）：08:55 唤醒后 Naver 仍处于 `preopen`，系统保持 `WAKING` 按轮询间隔等待，直到 Naver 变为常规盘 `open` 才进入 `LIVE` 采集。
     - 即使本地日历误判“休市”，每日固定在常规早盘唤醒点（配置 `daily_probe_kst`，如 `08:55:00`）向 Naver `/front-api/marketStatus` 发 **1 次** 探针；若 Naver 返回 `today.isTradingDay == true`，照常进入 `WAKING → LIVE`，彻底消除日历库漏更风险。

### 3.2 会话状态机与收盘终值采集

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> WAKING: 到达唤醒点 (日历开盘前 5 分钟 或 每日固定探针点)
    WAKING --> HOLIDAY: Naver today.isTradingDay == false
    WAKING --> LIVE: Naver 进入 regularMarket + open
    WAKING --> HALTED: 契约失败 / 403 / 429
    LIVE --> STALE: 传输超时连续达 stale_after_failures
    STALE --> LIVE: 下一时隙抓取成功
    LIVE --> CLOSING: 到达日历收盘时刻 或 Naver 切为收盘状态
    STALE --> CLOSING: 到达日历收盘时刻
    CLOSING --> CLOSED: 确认 Naver 常规盘已 close 后再成功采入 1 条收盘终值
    CLOSING --> HALTED: 超过 close_final_deadline_sec 仍未拿到终值 或 契约失败
    LIVE --> HALTED: 契约失败 / 403 / 429
    CLOSED --> IDLE: SQLite 导出 .json.gz 归档完成
    HOLIDAY --> IDLE: 跨过 KST 00:00
```

- **开盘前 5 分钟唤醒（`WAKING`）**：检查 SQLite 可写、请求 `marketStatus` 与 1 次 `integration` 验证 Schema 契约（**不入库**）。验证通过后等待 Naver 变为常规盘 `open`。
- **盘中采集（`LIVE`）**：按 KST 墙钟整 15 秒网格（`:00 / :15 / :30 / :45`）并发抓取 KOSPI + KOSDAQ `integration` 以及 `marketStatus`。**上游连续返回相同数值时，照常按每个 15s 时隙入库**，状态保持 `LIVE`（前端显示 `FRESH`）。
- **收盘终值采集（`CLOSING → CLOSED`）**：韩国股市 15:20–15:30 为收盘集合竞价，最终撮合结果在 15:30 后落定。进入 `CLOSING` 后继续按 15s 网格采集，直到观测到 Naver `marketStatus` 判定为 `REGULAR_CLOSED` **之后**再成功落库 **1 条** 终值点位，随即停止当日采集并转入 `CLOSED` 触发归档。

### 3.3 失败分级铁律（零静默降级）

| 失败类型 | 触发条件 | 系统动作 |
|---|---|---|
| **传输瞬态失败** | `httpx.TimeoutException`、`ConnectError`、HTTP `5xx`（单市场或双市场） | 当前 15s 时隙丢弃（**严禁拿上一条旧值拼凑**），记录 `ERROR` 日志；连续失败次数 `>= stale_after_failures` 时广播 `status = STALE` 并**继续下一时隙采集**；一旦恢复成功立即切回 `LIVE`（`FRESH`） |
| **封禁与契约失败** | HTTP `403` / `429` / 其他非 `200`、JSON 解析失败、`upDownStockInfo` 缺任一字段、字段非整数、`total <= 0` | **立即停止当日全部上游请求**，状态切入 `HALTED`，广播带明确原因的 `event: status`；Web 服务保持在线供查看已采数据与历史归档，等待人工介入 |

---

## 4. 指标公式与 15s / 30s / 60s 多档位聚合规范

### 4.1 唯一真相源与多档位聚合（以 15 秒为基础单位）
- **存储层唯一真相**：SQLite 与内存 `day_buffer` **仅存储 15 秒基础单位（`base_unit = 15s`）的原始点位**。主键 `slot_ts` 严格对齐 15 秒整倍数（`slot_ts % 15 == 0`）。
- **档位窗口定义**：
  - `tier = 15`：**1 个基础单位**（每 15s 一个窗口 `[B, B+15)`，直接输出基础点位）。
  - `tier = 30`：**2 个基础单位**（每 30s 一个对齐窗口 `[B, B+30)`，包含 `B` 与 `B+15` 两个 15s 单位，`B % 30 == 0`）。
  - `tier = 60`：**4 个基础单位**（每 60s 一个对齐窗口 `[B, B+60)`，包含 `B, B+15, B+30, B+45` 四个 15s 单位，`B % 60 == 0`）。
- **聚合取值规则**：
  - 市场涨跌家数为**时点截面存量**（不可将多个单位的家数相加）。对每个已闭合的 N 秒窗口（包含 K = N/15 个 15s 基础单位）：
    - **截面计数（adv / dec / steady / up / lo）**：取该窗口 K 个基础单位中**最新一条有效点位**作为该窗口收盘截面值；同时附带窗口内 `net_high = max(net)`、`net_low = min(net)` 与 `units_captured`（实际采到条数，如 `4/4`）。
    - **空窗口处理**：若某窗口内 K 个基础单位全部因网络超时缺失，则该窗口不产出点位（留空，**严禁跨窗口向前填充**）。
  - **SSE 实时推送节奏**：`GET /api/stream?tier=N` 连接仅在整 N 秒窗口边界（`slot_ts % N == (N - 15)`，即窗口最后一个基础单位落定后，或在下一个整点边界）向该客户端推送聚合后的 `event: tick`；前端切换 `15秒 / 30秒 / 1分钟` 按钮时，重新打开对应 `?tier=N` 的 `EventSource`（回测模式下则请求 `/api/archive/{date}?tier=N`）。

### 4.2 衍生指标纯函数计算公式（`L0_domain`）
所有衍生指标均在读取/推送时由原始计数字段实时计算，不在数据库冗余落盘：

| 输出字段 | 计算公式 | 边界与空值规则 |
|---|---|---|
| `adv` / `dec` / `steady` | `kp_adv + kq_adv` / `kp_dec + kq_dec` / `kp_steady + kq_steady` | 整型 |
| `kp_total` / `kq_total` / `total` | 各市场 `adv + dec + steady`（动态分母，不含涨跌停重复项） | `<= 0` 在解析层即判契约失败 |
| `net` | `adv - dec` | 整型 |
| `kp_ratio` / `kq_ratio` / `ratio` | `(对应 adv - 对应 dec) / 对应 total` | 按配置 `ratio_precision`（如 `4` 位小数）`round` |
| `spread_kp_kq` | `kp_ratio - kq_ratio`（大盘 - 中小盘剪刀差） | `4` 位小数 |
| `ad_ratio` | `adv / dec` | 当 `dec == 0` 时返回 `null`（**严禁返回 `0`**） |
| `delta_5m` | 在 **15s 底层真相表**中精确查找 `slot_ts == current_slot_ts - delta_window_sec`（配置 300s，即 20 个基础单位前）的 `net`：`cur.net - prev.net` | 开盘前 5 分钟内或目标历史时隙缺失时返回 `null`（所有档位的 `delta_5m` 口径完全一致） |
| `regime` | `ratio >= bull_threshold` → `"Bull"`；`ratio <= bear_threshold` → `"Bear"`；否则 `"Neutral"` | 阈值从 `config/indicators.yaml` 读取 |

---

## 5. 目录结构与独立配置规范（遵守 R1–R5）

### 5.1 仓库目录结构（单文件严格 `< 400` 行，无 `utils/helpers/common`）

```text
e:\Naver Finance\
├── AGENTS.md                        # 项目级适配命令（构建/测试/lint/行数检查）
├── code_artifact.md                 # 本文件：唯一系统架构与工程规范
├── requirements.txt                 # 锁定精确版本号 (Python 3.12+)
├── config/                          # R5: 各配置文件彼此独立、自包含、无默认值兜底
│   ├── upstream.yaml                # Naver URL、Headers、connect/read 超时秒数
│   ├── schedule.yaml                # 时区 Asia/Seoul、15s 基础单位、唤醒提前量、收盘终值超时、心跳秒数
│   ├── tiers.yaml                   # 允许档位 [15, 30, 60]
│   ├── indicators.yaml              # bull/bear 阈值、Δ5M 秒数、小数精度
│   ├── health.yaml                  # stale_after_failures 连续超时阈值
│   ├── storage.yaml                 # SQLite 路径、archive 目录、WAL busy_timeout_ms
│   └── server.yaml                  # 监听 host/port、最大并发 SSE 连接数、auth_enabled 开关
├── app/
│   ├── L0_domain/
│   │   ├── tick.py                  # RawTick / EnrichedTick / WindowTick frozen dataclass
│   │   ├── indicators.py            # 净广度、动态分母比率、Δ5M、A/D Ratio 纯函数
│   │   ├── regime.py                # 市场状态 Bull/Bear/Neutral 纯函数判定
│   │   └── tier_view.py             # 15s 基础序列 → 15/30/60 档窗口聚合纯函数
│   ├── L1_infra/
│   │   ├── config_loader.py         # YAML 读取与强类型必填键校验（缺键抛 ConfigError）
│   │   ├── naver_client.py          # httpx.AsyncClient 抓取 integration 与 marketStatus
│   │   ├── naver_parser.py          # JSON → MarketStatusSnapshot / RawMarketCounts 严格解析
│   │   ├── trading_calendar.py      # exchange_calendars XKRX 封装与预计算边界自检
│   │   ├── sqlite_repo.py           # SQLite WAL 建表、单条幂等写入、按交易日读取
│   │   ├── archive_writer.py        # 从 SQLite 导出当日全量 15s 点位为 .json.gz（原子替换）
│   │   └── archive_reader.py        # 列出归档日期、读取并解压指定 YYYY-MM-DD.json.gz
│   ├── L2_service/
│   │   ├── day_buffer.py            # 进程内当日 15s RawTick 有序字典（O(1) 按 slot_ts 寻址计算 Δ5M）
│   │   ├── session_clock.py         # 状态机转移纯逻辑与下一动作定时计算
│   │   ├── collect_loop.py          # 异步主循环编排：唤醒自检 → 15s 对齐抓取 → 落盘 → 触发回调
│   │   ├── broadcaster.py           # 按 tier 分发 SSE 事件、Last-Event-ID 切片补发、慢连接驱逐
│   │   └── archive_job.py           # 收盘触发归档 + 进程启动扫描未归档历史日补归档
│   └── L3_api/
│       ├── auth_hook.py             # 鉴权依赖挂载点（开发期 auth_enabled=false 放行；上线前挂载 Cookie 登录）
│       ├── sse_format.py            # SSE 帧序列化（id / event / data / retry / :ping）
│       ├── routes_stream.py         # GET /api/stream?tier=
│       ├── routes_rest.py           # GET /api/health, /api/archives, /api/archive/{date}?tier=
│       └── main.py                  # FastAPI lifespan 组装根与跨配置一致性校验
├── static/
│   ├── index.html                   # 看板骨架页面（无外部 CDN）
│   ├── app.css                      # 本地暗黑主题样式表
│   ├── lib/
│   │   └── echarts.min.js           # 本地托管 Apache ECharts
│   └── js/
│       ├── boot.js                  # 页面初始化与控件事件绑定
│       ├── state_store.js           # 前端状态容器（live/replay、tier、ticks、sessionStatus）
│       ├── stream_client.js         # EventSource 连接、档位切换重连与倒计时
│       ├── rest_client.js           # 历史归档列表与指定日期回测数据拉取
│       ├── kpi_panel.js             # 8 格 KPI、顶栏样本数与状态胶囊渲染
│       ├── chart_main.js            # 主图：Net Breadth 红绿柱+折线 + KOSPI/KOSDAQ Ratio 双轴
│       ├── chart_limit.js           # 左副图：±30% 涨跌停分层柱状图
│       └── chart_advdec.js          # 右副图：Advancers vs Decliners 对比折线图
├── data/
│   ├── breadth.db                   # SQLite 热库（.gitignore 忽略）
│   └── archive/                     # YYYY-MM-DD.json.gz 历史归档
├── scripts/
│   └── probe_naver.py               # 单接口连通性、Schema 与 marketStatus 探针脚本
├── deploy/
│   ├── krx-breadth.service          # systemd 守护配置 (--workers 1)
│   ├── nginx-krx.conf               # Nginx 反向代理 (SSE 关缓冲 + 排除 event-stream gzip)
│   └── logrotate-krx                # 日志轮转配置
└── tests/
    ├── fixtures/                    # 真实 Naver JSON 样本（正常、休市、缺字段、零值）
    ├── test_indicators_and_tier.py  # L0 指标、Δ5M、除零 null、2单位/4单位聚合单测
    ├── test_naver_parser.py         # L1 严格解析与契约失败抛错单测
    ├── test_session_clock.py        # L2 状态机（修能日推迟、临时休市、收盘终值确认）单测
    └── test_api_and_sse.py          # L3 REST/SSE 首次快照、断线增量补发、档位切换集成测试
```

---

## 6. SQLite 表结构与归档文件规范

### 6.1 SQLite 热库（`data/breadth.db`）
```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 3000;

CREATE TABLE IF NOT EXISTS breadth_ticks (
    slot_ts        INTEGER PRIMARY KEY,  -- KST 15s 整点网格 Unix 秒 (slot_ts % 15 == 0)，兼作 SSE id
    fetched_at_ms  INTEGER NOT NULL,     -- 实际抓取完成 Unix 毫秒
    trade_date     TEXT NOT NULL,        -- 'YYYY-MM-DD' (KST)
    is_close_final INTEGER NOT NULL,     -- 0=盘中点位, 1=收盘确认终值
    kp_adv         INTEGER NOT NULL,
    kp_dec         INTEGER NOT NULL,
    kp_steady      INTEGER NOT NULL,
    kp_up          INTEGER NOT NULL,
    kp_lo          INTEGER NOT NULL,
    kq_adv         INTEGER NOT NULL,
    kq_dec         INTEGER NOT NULL,
    kq_steady      INTEGER NOT NULL,
    kq_up          INTEGER NOT NULL,
    kq_lo          INTEGER NOT NULL,
    latency_ms     INTEGER NOT NULL      -- 并发请求最大耗时 (ms)
);

CREATE INDEX IF NOT EXISTS idx_breadth_trade_date ON breadth_ticks(trade_date);
```
- **真相源原则**：盘后归档**必须从 SQLite 按 `trade_date` 查询导出**（不从内存直接导出），写入临时文件后原子重命名为 `data/archive/YYYY-MM-DD.json.gz`。
- **归档文件内容**：保存当日元信息与全量 15s 原始点位数组（确保回测模式下仍可按 `15 / 30 / 60` 秒任意档位精确聚合）。

---

## 7. REST API 与 SSE 协议契约

### 7.1 REST 接口
- `GET /api/health`：返回 `session_status`（`IDLE | WAKING | LIVE | STALE | CLOSING | CLOSED | HOLIDAY | HALTED`）、`halt_reason`、`trade_date`、`tick_count_today`、`last_slot_ts`、`consecutive_failures`、`last_latency_ms`。
- `GET /api/archives`：返回 `data/archive/` 下可用的历史交易日数组（`["2026-12-04", ...]`，倒序）。
- `GET /api/archive/{date}?tier=15|30|60`：
  - `date` 严格校验 `^\d{4}-\d{2}-\d{2}$`，防路径穿越；不存在返回 `404`。
  - `tier` 必须在 `config/tiers.yaml` 允许列表中，非法返回 `422`。
  - 后端读取 `YYYY-MM-DD.json.gz` 的 15s 真相序列，先在 15s 底层算出每点的 `delta_5m`，再按 `tier`（1 / 2 / 4 个基础单位）聚合后返回 JSON。

### 7.2 SSE 实时流 (`GET /api/stream?tier=15|30|60`)
1. **首次连接 / 跨日重连（`event: snapshot`）**：
   - 带 `id: <当前最新 slot_ts 或 0>` 与 `retry: 3000`。
   - 下发当前 `session_status`、`tier`、`trade_date`、`next_slot_ts` 及按该 `tier` 聚合后的当日全量 `ticks` 数组。
2. **盘中增量推送（`event: tick`）**：
   - 仅在对应 `tier` 窗口闭合时推送，带 `id: <window_last_slot_ts>`：
   ```json
   {
     "slot_ts": 1796364000,
     "kst_time": "09:00:00",
     "tier": 15,
     "units_captured": 1,
     "is_close_final": false,
     "kp_adv": 127, "kp_dec": 759, "kp_steady": 24, "kp_up": 1, "kp_lo": 0,
     "kq_adv": 288, "kq_dec": 1404, "kq_steady": 58, "kq_up": 8, "kq_lo": 0,
     "adv": 415, "dec": 2163, "steady": 82, "total": 2660,
     "net": -1748, "net_high": -1748, "net_low": -1748,
     "ratio": -0.6571, "kp_ratio": -0.6945, "kq_ratio": -0.6377, "spread_kp_kq": -0.0568,
     "delta_5m": -120, "ad_ratio": 0.19, "regime": "Bear", "latency_ms": 485
   }
   ```
3. **断线续传（`Last-Event-ID`）**：
   - 同一交易日内：筛选所有闭合点 `slot_ts > Last-Event-ID` 的 `tier` 窗口，按序补发 `event: tick`。
   - 跨交易日：直接下发新交易日 `event: snapshot` 全量覆盖。
4. **会话状态变更（`event: status`）**：
   - 当状态在 `WAKING / LIVE / STALE / CLOSING / CLOSED / HOLIDAY / HALTED` 之间发生转移时立即广播：
   ```json
   { "session_status": "STALE", "reason": "KOSDAQ request timeout", "last_ok_slot_ts": 1796364000, "next_slot_ts": 1796364045 }
   ```
5. **保活心跳**：每 `heartbeat_sec`（如 15s）若无业务事件下发，发送注释帧 `: ping <unix_ts>\n\n` 防止反代断连。

### 7.3 前端控件映射规范（对齐 UI 原型）
- **实盘 / 回测按钮**：`实盘` 连接 `EventSource(/api/stream?tier=N)`；`回测` 关闭 SSE，启用日期下拉框（数据源为 `GET /api/archives`，彻底移除原型中的合成假数据），选中后拉取 `GET /api/archive/{date}?tier=N`。
- **15秒 / 30秒 / 1分钟按钮**：全模式可用。实盘下切换时关闭旧 `EventSource` 并以新 `tier` 重连获取对应聚合快照与后续增量；回测下按新 `tier` 重新请求当前归档日期。
- **顶部状态与倒计时**：基于服务端 `next_slot_ts` 驱动倒计时显示；移除原型中的手动“刷新数据”按钮或将其改为手动重连 SSE 流。
- **断档可视化**：ECharts 折线图统一配置 `connectNulls: false`，真实呈现网络超时导致的空窗口断档。

---

## 8. 鉴权预留方案（上线云服务器前启用）

- **开发阶段**：`config/server.yaml` 中 `auth_enabled: false`，`L3_api/auth_hook.py` 直接放行，便于本机无感联调。
- **上线前启用**：切换 `auth_enabled: true`，采用**登录页 `POST /api/login` + `HttpOnly; SameSite=Strict` 签名 Session Cookie**（因浏览器原生 `EventSource` 不支持自定义 `Authorization` 请求头，同源 Cookie 可自动随 `/api/stream` 携带）。账号与密码 Argon2/bcrypt 哈希仅从环境变量或独立密钥文件读取，严禁写入代码仓库。

---

## 9. 生产部署红线检查清单（上线阶段执行）

1. **Python 与单进程**：云服务器固定 Python 3.12 虚拟环境，启动命令强制 `uvicorn app.L3_api.main:app --host 127.0.0.1 --port 8000 --workers 1`。
2. **Nginx SSE 关缓冲与防压缩**：`/api/stream` 必须配置 `proxy_buffering off; proxy_cache off; proxy_http_version 1.1; proxy_set_header Connection ""; proxy_read_timeout 3600s;`，且 Nginx `gzip_types` 严禁包含 `text/event-stream`。
3. **日志限额**：`systemd` 配置 `StandardOutput`/`journald` 限制 `SystemMaxUse=100M`，`logrotate` 限制 Nginx 与应用日志单文件 `20M` × `5` 份压缩轮转。
4. **上线前探针与鉴权**：部署前在目标云服务器上运行 `python scripts/probe_naver.py` 验证机房 IP 无 `403/429` 封禁，并开启 `auth_enabled: true`。
