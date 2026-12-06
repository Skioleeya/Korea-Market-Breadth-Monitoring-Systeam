# AGENTS.md — 韩股广度监控系统 (Pro) 项目级开发规范

> 本文件继承并严格服从全局 `~/.gemini/AGENTS.md`（R1–R5、失败处理、V1–V3 验证与报告纪律）。任何内容均不得放宽全局总纲。
> 系统架构、接口契约、状态机与多档位聚合规则唯一以仓库根目录 `code_artifact.md` 为准。

---

## 项目适配

### 1. 运行环境（强制使用本机 `.venv` Python 3.12）
- 解释器路径：`.venv\Scripts\python.exe`（Windows）/ `.venv/bin/python`（Linux 生产）
- 严禁直接使用宿主机全局 Python 3.14 运行本项目。

### 2. 标准验证命令（交付前必跑，须附退出码 `RC`）

- **单元测试**：
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests -v ; "RC=$LASTEXITCODE"
  ```

- **代码静态检查 (Ruff)**：
  ```powershell
  .\.venv\Scripts\python.exe -m ruff check app tests ; "RC=$LASTEXITCODE"
  ```

- **R1 单文件行数检查（排除 `.venv` 与第三方 `static/lib`，所有源码文件严格 `< 400` 行）**：
  ```powershell
  Get-ChildItem -Recurse -File -Include *.py,*.js,*.ts | Where-Object { $_.FullName -notmatch '\\\.venv\\|\\static\\lib\\' } | ForEach-Object { [PSCustomObject]@{ Lines = (Get-Content $_.FullName).Count; File = $_.FullName } } | Sort-Object Lines -Descending | Select-Object -First 12
  ```

- **本机启动服务（单进程红线）**：
  ```powershell
  .\.venv\Scripts\python.exe -m uvicorn app.L3_api.main:app --host 127.0.0.1 --port 8000 --workers 1
  ```

### 3. 分层依赖边界（R4）
- 严格遵循 `L3_api -> L2_service -> L1_infra -> L0_domain` 单向依赖。
- `config/*.yaml` 各文件彼此独立自包含（R5），`L1_infra/config_loader.py` 缺键或类型不符立即抛出 `ConfigError`（R3）。
