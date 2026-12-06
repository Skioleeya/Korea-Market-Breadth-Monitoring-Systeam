# 韩股广度监控系统 (Pro) | Korea Market Breadth Monitoring System

实时追踪韩国证券市场（**KOSPI + KOSDAQ**）日内市场广度的轻量级监控与历史回测系统。

系统以 **15 秒整点网格** 为唯一底层真相源，采集全市场上涨、下跌、平盘及 `±30%` 涨跌停家数，实时计算动态分母广度比率、双市强弱剪刀差、5 分钟净变动（`Δ5M`）、涨跌比（`A/D Ratio`）与市场状态（`Bull / Bear / Neutral`），并通过 **SSE（Server-Sent Events）** 驱动本地 Apache ECharts 三图联动暗黑看板。

---

## 核心特性

- **双市全样本实时广度**：并发采集 Naver Finance 权威源（`KOSPI` + `KOSDAQ`），采用亚洲市场“红涨绿跌”专业暗黑看板展示 8 格核心 KPI 与三张联动图表（日内净广度 & 双市剪刀差、`±30%` 涨跌停分层板、涨跌家数对比）。
- **15 秒唯一真相源 + 多档位实时聚合**：SQLite WAL 热库与内存表仅存 15 秒基础单位原始计数；前端支持一键切换 `15秒`（1 单位）、`30秒`（2 单位）、`1分钟`（4 单位）窗口视图，所有档位的 `Δ5M` 统一基于 15 秒底层精确回溯。
- **韩国交易时段精准对齐（`Asia/Seoul`）**：结合 `exchange_calendars`（`XKRX`）开盘前 5 分钟预唤醒与 Naver `/front-api/marketStatus` 实时权威状态覆盖，自动适配韩国法定假日、修能日（高考）推迟开收盘及 `15:30` 收盘集合竞价终值确认。
- **热冷双层零丢失存储**：盘中每 15 秒同步落盘 SQLite WAL（防崩溃/重启秒级热恢复）+ SSE `Last-Event-ID` 断线增量续传；收盘确认终值后自动从 SQLite 幂等归档为 `YYYY-MM-DD.json.gz`（约 `17 KB/天`，年均总落盘 `< 40 MB`），无缝支持历史日期回测。
- **严格工程边界**：遵循单向四层架构（`L3_api → L2_service → L1_infra → L0_domain`）、独立 YAML 配置强校验（缺键即抛错，零业务硬编码）与单接口无静默降级设计，单台 `2c 4GB` 云服务器单进程常驻内存 `< 150 MB`。

---

## 系统架构与目录结构

详细架构图、接口契约、状态机与多档位聚合规范见仓库唯一工程蓝图 [`code_artifact.md`](./code_artifact.md)。

```text
├── app/
│   ├── L0_domain/          # 纯业务值对象、衍生指标公式、Regime 判定、1/2/4 单位窗口聚合
│   ├── L1_infra/           # 独立 YAML 加载器、Naver 异步客户端与严格解析器、XKRX 日历、SQLite WAL、gzip 归档
│   ├── L2_service/         # 会话状态机、15s 整点采集编排、当日热表、多档位 SSE 广播中心、幂等归档任务
│   └── L3_api/             # FastAPI 组装根、REST 路由、SSE 流式路由、统一鉴权挂载点
├── config/                 # 7 份彼此独立的 YAML 配置文件 (upstream / schedule / tiers / indicators / health / storage / server)
├── static/                 # 零外部 CDN 前端看板 (Vanilla ES Modules + 本地托管 ECharts 5.6)
├── scripts/probe_naver.py  # 上游单接口连通性与 Schema 探针脚本
├── deploy/                 # 生产部署模板 (systemd / Nginx SSE 关缓冲 / logrotate)
├── tests/                  # 覆盖 L0–L3 的单元与集成测试套件
├── code_artifact.md        # 系统架构与工程规范蓝图
└── AGENTS.md               # 项目级验证与分层开发规范
```

---

## 快速开始（本机环境）

> **环境要求**：Python **3.12**（建议使用 `uv` 或 `venv` 创建虚拟环境；请勿使用 Python 3.14，因底层日历依赖库在 3.14 下存在兼容性边界）。

### 1. 安装依赖

```powershell
# Windows PowerShell (使用 uv)
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

```bash
# Linux / macOS
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. 运行上游连通性探针（可选）

```powershell
.\.venv\Scripts\python.exe scripts\probe_naver.py --rounds 1
```

### 3. 启动单进程服务（强制 `--workers 1`）

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.L3_api.main:app --host 127.0.0.1 --port 8000 --workers 1
```

启动后浏览器访问 `http://127.0.0.1:8000` 即可打开实时监控与历史回测看板。

---

## API 概览

| 端点 | 说明 |
|---|---|
| `GET /` | 前端暗黑 Pro 监控与回测看板 |
| `GET /api/stream?tier=15\|30\|60` | SSE 实时流（首次下发 `snapshot`，盘中推送 `tick` / `status` 与心跳，支持 `Last-Event-ID` 断线补发） |
| `GET /api/health` | 服务健康状态、当前会话阶段（`IDLE / WAKING / LIVE / STALE / CLOSING / CLOSED / HOLIDAY / HALTED`）、当日条数与上游延迟 |
| `GET /api/archives` | 获取 `data/archive/` 下可用的历史归档日期列表（倒序） |
| `GET /api/archive/{YYYY-MM-DD}?tier=15\|30\|60` | 按指定采样档位聚合返回对应交易日的完整历史回测序列 |

---

## 测试与静态检查

```powershell
# 运行全套单元与集成测试
.\.venv\Scripts\python.exe -m pytest tests -v

# 运行 Ruff 代码静态检查
.\.venv\Scripts\python.exe -m ruff check app tests scripts
```

---

## 已知边界与生产部署说明

1. **单进程红线**：进程内维护当日热数据 `DayBuffer` 与 SSE 订阅队列，Uvicorn 启动参数**必须固定 `--workers 1`**。
2. **Nginx 反代配置**：生产环境反代 `/api/stream` 必须关闭缓冲（`proxy_buffering off;`）并在 `gzip_types` 中排除 `text/event-stream`（详见 [`deploy/nginx-krx.conf`](./deploy/nginx-krx.conf)）。
3. **日历与时区**：全链路锚定韩国标准时间 `Asia/Seoul`（UTC+9），服务器仅需保持系统 NTP 时间同步；当本地日历库与韩国临时公休日出现差异时，运行时自动以 Naver Finance 官方市场状态为准。
4. **访问鉴权**：本机开发默认 `config/server.yaml` 中 `auth_enabled: false`；公网部署前请切换为 `true` 并在 `app/L3_api/auth_hook.py` 接入签名 Session Cookie 登录。
