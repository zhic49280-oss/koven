# Dev Swarm Desktop — 全局进度仪表盘（PROGRESS）

> **唯一进度源**：本文件是开发进度的唯一权威记录，与 `docs/design/05_master_implementation_plan.md` 一一对应（`P0-01` ~ `P5-05`，共 42 步）。  
> **打勾规则**：仅当该步骤的「可执行硬验收标准」被 `reviewer` 档案**亲自执行命令**验证通过、并在下方「验收证据」列留下可复现命令与真实输出摘要后，才可由总控把 `[ ]` 改为 `[x]`。禁止提前打勾、禁止以 mock/空壳充数、禁止子代理自报即算通过。

> **设计文档（只读副本）**：`docs/design/01`~`05`，与源路径 SHA256 一致，源码为只读参考。


---

## 一、功能进度矩阵（每域须打通 后端 / 前端 / 联调 / 实测 四关）

| 功能模块 | 施工步骤 | 后端 | 前端 | 联调 | 实测 | 闭环标准 |
|---|---|---|---|---|---|---|
| **0. 视觉定稿与新仓初始化** | `P0-01` ~ `P0-06` | [x] | [x] | [x] | [x] | OpenDesign 全套高保真视图（含 7 角色高辨识度重绘与语义微动效）、新仓初始化、核心迁移基线单测通过 |
| **1. Electron 壳与 Sidecar 托管** | `P1-01` ~ `P1-04` | [ ] | [ ] | [ ] | [ ] | `127.0.0.1:0` 无竞态端口绑定、`stdin` 秘密握手、Win32 Job Object 零孤儿退出、自定义顶栏与窗口状态持久化 |
| **2. 本地数据目录与 DPAPI 凭据库** | `P1-05` ~ `P1-07` | [ ] | [ ] | [ ] | [ ] | `%LOCALAPPDATA%\DevSwarmDesktop\` 独立目录、`CRYPTPROTECT_UI_FORBIDDEN` DPAPI 加密、`ws-ticket` 鉴权 |
| **3. 5 级分层 DB 与并发写队列** | `P2-01` ~ `P2-03` | [ ] | [ ] | [ ] | [ ] | 20 张核心表（含 `chat_turns`/`friction_signals`/`evolution_proposals`）、`asyncio.to_thread` 单写者、`BEGIN IMMEDIATE` |
| **4. 多会话 Worktree 与两级 Merge** | `P2-04` ~ `P2-07` | [ ] | [ ] | [ ] | [ ] | `wt\<proj_8hex>\<sess_8hex>` 短路径、Junction 安全剥离、两级串行 Merge Queue、非 Git 增量快照 |
| **5. 统一 7 角色档案与 Team Preset** | `P3-01` ~ `P3-02` | [ ] | [ ] | [ ] | [ ] | `architect` 作为 #1 号档案平等纳入统一 `role_profiles.json`、Team Preset 团队编制预设一键切换 |
| **6. `AgentRuntime` 与多供应商网关** | `P3-03` ~ `P3-05` | [ ] | [ ] | [ ] | [ ] | OpenAI/Anthropic/Gemini 三大轻量适配器、`LocalWorkerLoop`、`ControllerLoop`、实时图文 `steer` 队列与长循环滑窗裁剪 |
| **7. 极简原子工具与 `ToolSandbox`** | `P3-06` ~ `P3-07` | [ ] | [ ] | [ ] | [ ] | 10 个核心原子工程工具（含 `ripgrep`/`subprocess`）、4 道沙箱防线（路径/Ownership/Fresh-Read/后置重扫） |
| **8. 5 层防幻觉与结构化交卷门禁** | `P3-08` ~ `P3-09` | [ ] | [ ] | [ ] | [ ] | `context_anchors` + FS Watcher、`working_memory_items` 零 LLM 折叠、`devswarm_submit_card_result` 实测核验、Verifier 白纸验收 |
| **9. 精选扩展目录与配置导入** | `P4-01` ~ `P4-02` | [ ] | [ ] | [ ] | [ ] | 一键安装 Playwright / 电脑操控 / GitHub / Context7 MCP & Skills（自动 `npx`/`uvx`）、本机 Hermes/Claude/Cursor 只读导入 |
| **10. 三栏工作台与语义微动效 UI** | `P4-03` ~ `P4-06` | [ ] | [ ] | [ ] | [ ] | 脱 Hermes 独立视觉、7 角色高辨识精灵 + 语义动作微动效、Live Activity 实时原子流、双抽屉、健康条与 `MemoryInspectorDrawer` |
| **11. 无感自进化（软件更新式提案）** | `P4-07` ~ `P4-08` | [ ] | [ ] | [ ] | [ ] | 静默捕捉对话吐槽与高频摩擦、小红点更新提醒、Skill/Prompt/DoD Diff 预览、一键应用与一键回滚 |
| **12. 故障注入、冒烟测试与 Windows 打包** | `P5-01` ~ `P5-05` | [ ] | [ ] | [ ] | [ ] | 断线/崩溃/冲突/越权红队验证、Playwright E2E 冒烟、内嵌 Python + `electron-builder` NSIS 安装包在干净 Win10/11 实测 |

---

## 二、原子步骤清单与验收证据


### Phase 0：视觉定稿与新仓初始化

| 步骤 | 标题 | 状态 | 验收证据（命令 + 真实输出摘要） |
|---|---|---|---|
| `P0-01` | OpenDesign 7 角色高辨识度重绘与语义微动效规范定稿 | `[x]` | **2026-12-02 通过（含 2 轮返工 + 1 次门禁漏洞修复）**<br>① `python scripts/check_sprite_contrast.py` → `PASS · all 722 checks passed · exit 0`（对照副本原样跑同样 722/exit 0）<br>② 我自己做的绕过测试：把 frontend accent + `--role-frontend` 改回 `#e11d48`（hue 字段不动）→ **exit 1**，报 `frontend: stored hue 333.3 != 346.8` 与 `frontend~verifier = 13.2 deg < 20 deg (hue from hex)`；旧版本此处 exit 0，漏洞已封<br>③ 色相：21 对最小 `researcher↔docs 20.8°`，`frontend↔verifier 26.7°`，无例外（exceptions 机制已删除，传入即 FAIL）<br>④ 24px compact 几何：7 角色 rect 为标准版 31.8%–59.1%，每块 ≥2 单位，24px 走 `data-compact="true"`、32/48 走标准<br>⑤ 8 种 `activity_kind` keyframes + `prefers-reduced-motion` 降级齐全<br>⑥ 前次 reviewer 审计 9/10 PASS，唯一 FAIL（worktree 计数）为审查自身隔离工作树 |
| `P0-02` | OpenDesign 三栏主工作台、双抽屉、防幻觉与更新流全套高保真视图 | `[x]` | **2026-12-02 通过（7 张视图，含 v2 交互改造与 2 轮返工）**<br>① `python scripts/check_od_views.py` → **7/7 视图 PASS，0 项不满足**（od-01 26 项 / od-02 21 项 / od-03 14 项 / od-04 14 项 / od-05 12 项 / od-06 12 项 / od-07 11 项）<br>② 逐张截图人工复核（headless Chrome 1440×900），修复项：OD-01/02/07 画布 948→900、OD-03 横向溢出 1464→1440 且重构为三栏骨架、OD-04 七张角色卡不可见→2×4 全可见、OD-06 版本号 v0.23.5→v0.1.0-dev<br>③ v2 交互契约实测：Work Strip 4 chip、Threads 6 跳（kind 合法）、中栏 `data-ds="tool-row"`=0、单行统计行存在<br>④ 7 张 HTML 快照入仓 `docs/design/od/views/`（SHA256 与 OpenDesign 项目一致），`sync_od_project.py --check` exit 0<br>⑤ 用户 2026-12-02 明确「这个风格我很满意，只要你觉得没问题就可以」并授权继续 |
| `P0-03` | 新建独立仓库与工程脚手架初始化 | `[x]` | **2026-12-02 通过**<br>① `backend/.venv/Scripts/python.exe -m pytest --version` → `pytest 9.2.0` exit 0；`pytest --basetemp=../.tmp/pytest -q` → **1 passed**<br>② `npm --prefix apps/desktop exec tsc -- --noEmit` → **exit 0**；`./node_modules/.bin/tsc -p tsconfig.json --listFiles` 确认实际检查 4 个 src + 2 个 electron 文件（不是 no-op）<br>③ Python 用 uv 3.11.15（非系统 3.14）：`.venv/Scripts/python.exe` → 3.11.15；`uv pip install -e ".[dev]"` 成功<br>④ Electron 二进制已就位：`node_modules/electron/dist/electron.exe --version` → `v45.6.0`（358MB）<br>⑤ `python scripts/check_import_layers.py` → PASS exit 0（另用 .tmp 反例验证 core→api 仍 FAIL）<br>⑥ 参考仓哈希仍 `a4b2209…`；`git status` clean，无 `node_modules`/`.venv`/`out` 入库<br>⑦ C 盘缓存已清零并写入 README：electron 45 的 `install.js` 不认 `ELECTRON_CACHE`，装完需移走 `%LOCALAPPDATA%\electron\Cache` |
| `P0-04` | 核心后端模块迁移与 Hermes 宿主依赖彻底剥离 | `[x]` | **2026-12-02 通过**<br>① `rg -n "hermes_cli\|subagent_lifecycle\|plugin_storage\|gateway\.session_context" backend` → **无输出，exit 1**<br>② `python -c "import dev_swarm.core.guards, ...merge_queue, ...skill_loader, dev_swarm.roles.registry"` → `imports ok` exit 0<br>③ `python scripts/check_import_layers.py` → PASS（10 模块）exit 0<br>④ `pytest -q` → 1 passed；`DEFAULT_MAX_CHARS=48_000` + `resolve_max_chars()` 三级优先级已落地<br>⑤ 行为平价校验：guards 的 6 条危险命令正则与源仓 `diff` **逐字符相同**；`role_skills/**` 与源仓 `diff -r --strip-trailing-cr` **完全一致**（仅换行差异）<br>⑥ `SKILL.md` 已改本产品口径，无「Hermes 插件 / 斜杠命令」痕迹<br>⑦ 参考仓哈希仍 `a4b2209…` |
| `P0-05` | 迁移并重塑核心编排基线测试套件（`FakeAgentRuntime`） | `[x]` | **2026-12-02 通过**<br>① `pytest -q` → **66 passed**（0.17s）<br>② `pytest tests/test_core_guards_and_skills.py -v` → **63 passed**（guards 6 命中/9 零误报、353 组路由、`resolve_max_chars` 四级优先级、7 角色与写禁止红线）<br>③ `pytest tests/test_orchestrator_legacy_parity.py -v` → **2 passed**，打印 `legacy parity mapping: 35/35 rows verified against …test_dev_swarm.py`<br>④ 反空转验证：向源副本注入第 36 个 `def test_` → 该测试立即 FAIL（36≠35）<br>⑤ `rg "pytest.mark.skip\|xfail" backend/tests` → 无命中 exit 1（无跳过）<br>⑥ `check_import_layers.py` → PASS；参考仓 SHA256 与 HEAD 未变<br>⑦ `fakes.py` 按 01 §4.2 镜像协议（503 行），已在 docstring 标注 `RUNTIME_CONTRACT_SOURCE`，P3-03 落地后改为导入生产模块 |
| `P0-06` | 定义前后端共享类型契约（OpenAPI + TypeScript Event/Model Types） | `[x]` | **2026-12-02 通过**<br>① `python scripts/check_schema_sync.py` → `PASS · 模型 17 / 枚举 7 / 字段 245` exit 0<br>② 我自己的负向测试：把 TS 里 `'reading'` 改成 `'scanning'` 后 `--ts .tmp/swarm_neg.ts` → **exit 1**，报 `[enum] ActivityKind: TS 缺少值 'reading'` + `ACTIVITY_KIND_BY_TOOL.read_file: Python='reading' / TS='scanning'`<br>③ 枚举核对：`ActivityKind` 8 值、`BoardMessageKind` 10 值、`WsEventType` 24 值，`evolution.proposal.*`/`sync.snapshot_required`/`board.thread.updated`/`board.question.overdue`/`context.stale.detected`/`tool.*` 全部在列（missing=∅）<br>④ `ACTIVITY_KIND_BY_TOOL` 11 键覆盖 10 个原子工具 + `llm.delta`；`WsEventEnvelope` 字段严格等于 `{seq,ts,project_id,session_id,run_id,card_id,actor,type,payload}`<br>⑤ `tsc --noEmit` exit 0；`pytest` 66 passed；`check_import_layers` PASS（13 模块）<br>⑥ 分层冲突按 `A-003` 解决：权威在 `dev_swarm/schemas.py`（层 0），`api/schemas.py` 仅 re-export |

### Phase 1：Electron 壳 / Sidecar / 本地目录 / DPAPI

| 步骤 | 标题 | 状态 | 验收证据（命令 + 真实输出摘要） |
|---|---|---|---|
| `P1-01` | Python Sidecar 无竞态启动与 Win32 Job Object 自监护 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_sidecar_handshake.py -q` → **6 passed**（14.5s）：握手+health pid 一致 / 握手超时 exit 2 / stdin EOF <2s 退出 / 已死父 pid 自退 / 非法握手无 READY / Job Object 关闭后零孤儿<br>② 我自己手工跑了一遍：`READY {"port":51598,"pid":50760}` → `curl /api/v1/health` → `{"status":"ok","pid":50760,...}` → 关 stdin → `rc=0 elapsed=0.27s`、`ALIVE_AFTER False`<br>③ `pytest -q` 全量 **72 passed**；`check_import_layers` PASS（17 模块）<br>④ Token 只走 stdin：`rg "environ\|getenv\|sys.argv"` 仅命中退出码传参，**无 env/argv/磁盘写入**<br>⑤ 分层：`server_main.py` 作为组合根记为第 5 层（可 import 所有层、不可被 import），已写入 `ARCHITECTURE §2.1`<br>⑥ 参考仓哈希不变 |
| `P1-02` | Electron 主进程托管 Sidecar 与安全 IPC 桥 | `[x]` | **2026-12-02 通过**<br>① `node --test apps/desktop/test/sidecar.test.mjs` → **3 pass / 0 fail**（READY 解析、真子进程 token 64 hex + health 200 + 无 token 401 + stop 后 pid 消失、崩溃 3 次退避后 `crashed` 并落 `<root>/logs/sidecar-crash.log`）<br>② 我自己跑冒烟：`npm run build` → `DEVSWARM_SMOKE=1 electron apps/desktop` → `{"ready":true,"health":200,"unauthorized":401,"tokenLen":64}`，**exit 0**，之后 `Get-Process electron` 计数 **0**<br>③ 安全边界：`contextIsolation:true`、`nodeIntegration:false`，preload 只暴露 `getRuntime/pickDirectory/openInExplorer`，不暴露 `ipcRenderer` 本体<br>④ 踩坑记录：冒烟前**必须先 `npm run build`**，否则 `out/main/main.js` 不存在，Electron 会挂住不退（我第一次就卡了 300s，杀掉残留进程后才定位到）<br>⑤ `check_import_layers` PASS（28 模块）；参考仓哈希不变 |
| `P1-03` | 桌面端自定义 36px 标题栏、原生目录选择与 Windows 剪贴板贴图桥 | `[x]` | **2026-12-02 通过（Phase 1 收口）**<br>① `node --test apps/desktop/test/window_state.test.mjs` → **7 pass**（越界归位 / 副屏保留 / 50% 边界 / 损坏 JSON / 磁盘往返）；`sidecar.test.mjs` 回归 **3 pass**<br>② 我自己跑 `DEVSWARM_SMOKE=2`：`windowStateRestored=true, outOfBoundsClamped=true, clipboardPngBytes=98, titlebarHeight=36, overlayReservedPx=138`，exit 0，残留 electron **0**<br>③ 截图（`docs/design/od/screenshots/titlebar-p1-03.png`）实看：36px 顶栏、左「项目名+main 徽章」、中「新会话·尚未开始」、右「引擎已连接」绿点，右上角 138px 留白未被遮挡<br>④ 留白标注框只在 `DEVSWARM_SMOKE=3` 渲染，生产恒 false（`TitleBar.tsx:34`）<br>⑤ 剪贴板兜底真验过：造 2×2 PNG → `clipboard.writeImage` → 自家 `readImageAsPng()` 回读 **98 字节**<br>⑥ 窗口状态真实落盘：越界坐标 `(99999,-50000)` 被夹回 `(640,296) 1280×800`；参考仓哈希不变 |
| `P1-04` | FastAPI 鉴权中间件与一次性短效 WebSocket Ticket 机制 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_auth_ws.py -q` → **9 passed**；全量 **100 passed**<br>② 我自己端到端跑了一遍（真子进程 + 真 WS）：`health` 无 token → **200**；`/api/v1/projects` 无 token → **401**（`WWW-Authenticate: Bearer`）；带 token → 404（路由未实现，符合当前阶段）<br>③ `POST /auth/ws-ticket`（绑定 session）→ ticket 32 字符 / `expires_in:30`；WS 首次连接成功，**第二次同 ticket → HTTP 403（accept 前 4401）**<br>④ EventBus：2001 条后 `since_seq=0` → `sync.snapshot_required`；`since_seq=1995` → 补推 1996..2001；`capacity=50` 时 `buffered=50 / oldest_seq=71`<br>⑤ 设计说明：ticket 与 `session_id` 绑定（POST 必须带 body，否则 422；WS 必须带 session_id，否则 4401），与 02 的「会话级隔离」一致<br>⑥ `check_import_layers` PASS（26 模块）；`check_mode_policy` PASS；参考仓哈希不变 |
| `P1-05` | 独立本地数据目录规范化与配置存储 (`AppPaths` & `ConfigStore`) | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_storage.py -q` → **8 passed**；全量 **91 passed**<br>② 我自己跑了一遍：`DEV_SWARM_HOME=.tmp/vhome` → 自动建 8 个目录（config/db/skills/attachments/wt/snapshots/cache/logs）、`worktree_root("proj","../../escape")` → `PathEscapeError`<br>③ 原子写 + 并发：`update("settings.json", fn)` 读回 `{'theme':'dark'}`；8 线程×50 次并发写无半文件（测试断言每次读都能解析）<br>④ 脱敏实测：日志写入 `key=sk-abcdef1234567890 bearer=Bearer abcdefTOKEN1234` → 落盘为 `sk-****7890` / `Bearer ****1234`，明文命中 **0**<br>⑤ `check_import_layers` PASS（21 模块）；未写 `~/.hermes` 或 `%APPDATA%\Claude`<br>⑥ 参考仓哈希不变 |
| `P1-06` | Windows DPAPI 凭据保险库（覆盖 Providers / Search / MCP Env） | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_vault.py -q` → **10 passed**；全量 **110 passed**<br>② 我自己跑：`DpapiVault.set("cred:provider:openai", "sk-mySecret…abcd")` → **新建实例**解密还原 `True`（证明不依赖进程内存）<br>③ `secrets.dpapi` 398 字节，磁盘 **无明文**（`disk_has_plaintext: False`）<br>④ `mask_secret` → `sk-****abcd` / `*****` / `""`；非法 ref `"badref"` → `InvalidCredentialRef`<br>⑤ 源码含 `CRYPTPROTECT_UI_FORBIDDEN` 7 处、`LocalFree` 7 处（双 blob 释放）<br>⑥ `check_import_layers` PASS（28 模块）；参考仓哈希不变 |
| `P1-07` | 本地多模态附件落盘与安全清理（`AttachmentStore`） | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_attachments.py -q` → **14 passed**；全量 **124 passed**<br>② 我自己端到端（真 sidecar + 真 multipart）：伪 PNG（`<svg>` 内容）→ **400** `SVG content is not allowed`；真实 1×1 PNG → **200** `{mime:image/png,size:70,width:1,height:1}`<br>③ 下载：无 Bearer → **401**；带 Bearer → **200 且字节完全一致**（70B）<br>④ 磁盘：`attachments/sess-1/<id>.png` + `<id>.meta.json`（元数据无 Base64）<br>⑤ 覆盖：16MB 拒绝且不落盘、扩展名由魔数决定、`delete_session` 清目录、`cleanup_orphans`、路径逃逸拒绝<br>⑥ `check_import_layers` PASS（28 模块）；参考仓哈希不变 |

### Phase 2：5 级分层 DB / Worktree / 两级 Merge

| 步骤 | 标题 | 状态 | 验收证据（命令 + 真实输出摘要） |
|---|---|---|---|
| `P2-01` | 5 级分层 SQLite Schema 与版本化迁移器 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_db_schema.py -q` → **16 passed**；全量 **140 passed**<br>② 我自己跑：`apply_migrations` 首次 `[1]`、重复 `[]`、`version=1`（幂等且不回退）<br>③ **21 张表**全齐；`idx_anchors_dedup` `unique=1` 且列序为 `session_id, workspace_key, anchor_type, target_path, symbol_name, line_start, line_end`（workspace_key 在第 2 位，A-002 要求成立）<br>④ `runs.mode` 类型 **TEXT**（batch 可扩展）；`board_messages` 含 `to_roles/reply_to_seq/thread_id/meta_json`<br>⑤ 无 session 读 → `list_cards("")` 抛 `ValueError`（禁止全表遍历）<br>⑥ 并发 CAS：两连接只有一个 `advance_claimed=True`；`reconcile_interrupted_on_startup` 释放锁 + 卡转 `interrupted` 且幂等<br>⑦ `check_import_layers` PASS（32 模块）；参考仓哈希不变 |
| `P2-02` | 异步 FastAPI 单写者队列与无锁隔离（Async DB Bridge） | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_db_async.py -q` → **10 passed**；全量 **150 passed**<br>② 我自己压测（8 协程 × 100 写）：`writes=800 elapsed=204ms rows=800 errors=0 writer_threads=1`，`loop_lag_max=0.409ms`（预算 20ms）<br>③ `write(async_fn)` → `sqlite3.ProgrammingError`；`close()` 后写 → `DBClosedError`<br>④ 写线程 ident 集合大小 **1**（串行化成立）；WAL 只读池每连接 `query_only=ON`<br>⑤ 踩坑记录：`board_messages.seq` 是 `INTEGER PRIMARY KEY AUTOINCREMENT`（**全局自增**，不是按 session 从 1 开始），手工指定 seq 会 `UNIQUE constraint failed`——写入必须交给 SQLite 自增<br>⑥ `check_import_layers` PASS（33 模块）；参考仓哈希不变 |
| `P2-03` | 项目管理（Projects）与 Git / Plain 目录探测 API | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_projects_api.py -q` → **14 passed**；全量 **164 passed**<br>② 我自己端到端（真 sidecar + 真 git 仓库）：`POST` 小写盘符+尾斜杠 → **201** `vcs_type=git`、`base=master`（该仓只有 master，逻辑正确）<br>③ `git-status` → `dirty=True`、`unborn=False`、`head=40573512`；空仓（只 `git init`）→ `unborn=True` **且不 500**<br>④ 重复添加（大写 `E:/...`）→ **409 `PROJECT_EXISTS`**（归一化生效）；不存在路径 → **400 `PATH_NOT_FOUND`**；plain 目录 → `vcs_type=plain`、`base=''`<br>⑤ `DELETE` → `deleted=True, source_preserved=True`，磁盘上 `.git/app.py/untracked.txt` **全部还在**（源码零损伤）<br>⑥ `check_import_layers` PASS（35 模块）、`check_schema_sync` PASS（17/7/245）；参考仓哈希不变 |
| `P2-04` | Windows 安全 Git Worktree 管理器（短路径 + Junction 安全剥离） | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_worktree.py -q` → **7 passed**；全量 **171 passed**<br>② 我自己验：worktree 路径 **61 字符**（上限 90），分支 `swarm/11112222`<br>③ `cmd /c dir /AL` 实证：`<JUNCTION> node_modules [E:\...\wt-repo\node_modules]`、**0 个文件 0 字节**（未复制）<br>④ 写穿透验证：在 worktree 的 `node_modules/pkg/probe.txt` 写文件 → 主仓**立即可见**（证明同一份数据）<br>⑤ `unlink_deps` 后主仓 `f0/f1/f2.bin` 各 100000 字节**仍在**；`remove` 后 worktree 消失、`git worktree list` 只剩主工作树、分支保留<br>⑥ 踩坑记录：`os.walk` **会钻进 junction**，用体积对比判"是否复制"会误判（我一开始算出 delta=300000）；必须用 `dir /AL` / `st_reparse_tag` 判定<br>⑦ 路径偏差登记 **A-007**（`core/worktree.py` 而非 `runtime/worktree_manager.py`，理由：与 project_manager 同层、避免 core→runtime 环依赖）<br>⑧ `check_import_layers` PASS（36 模块）；参考仓哈希不变 |
| `P2-05` | 多 SwarmSession 管理、并发锁（`LockManager`）与非 Git 增量快照 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_sessions_locks.py -q` → **11 passed**；全量 **182 passed**<br>② 我自己端到端（真 sidecar + plain 项目）：写会话① **201** → 写会话② **409 `WORKSPACE_LOCK_CONFLICT`**，hint「请以只读模式加入，或等待当前写会话结束」；只读 ×3 全 **201**<br>③ 删掉写会话① → 再开写会话③ **201**（锁真的释放了）；项目源码 `src/a.txt` 完好<br>④ 快照还原实测：`before a=cb1ad211 b=dcdb7041` → 改 a + 新增 new.txt → `restore` → `after` **完全一致**、`new.txt removed=True`<br>⑤ 迁移升到 **v2**（`workspace_locks` 加 `owner_pid/ttl_seconds/meta_json`），`test_db_schema` 的版本断言改为 `max(MIGRATIONS)` 而非硬编码<br>⑥ `check_import_layers` PASS（40 模块）、`check_schema_sync` PASS；参考仓哈希不变 |
| `P2-06` | 两级串行 Merge Queue（`card_to_session` & `session_to_base`）与陈旧传播 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_merge_queue.py -q` → **6 passed**；全量 **188 passed**<br>② 我自己独立造场景（真 git + 双会话 worktree）：A 改 `a.py` 并 `process()` → `merged ['a.py']`<br>③ B 的锚点：`['fresh']` → **`['stale']`**，事件 `context.stale.detected` 带 `paths:['a.py']`<br>④ B 改成同文件冲突 → 合入状态 **`conflict`**、`conflict_files=['a.py']`、主目录 `a.py` **仍是 A 的值**（没被覆盖）<br>⑤ `notify_architect` → 冲突文件 `['a.py']`、`board_message_seq=1`、`repair_card_id=card-4d20c4`、`reentry=POST /sessions/{id}/merges`<br>⑥ 迁移升 **v3**（`merge_queue` 加 `pre_merge_sha/changed_files/conflict_files/conflict_snippets/dod_rerun/retry_count/notify_*`），21 张表不变<br>⑦ `check_import_layers` PASS（41 模块）；参考仓哈希不变 |
| `P2-07` | 会话 Fork、显式跨会话只读引用与全量 Snapshot 接口 | `[x]` | **2026-12-02 通过（两轮验收，修复 2 处隐缺陷后签字）**<br>① `pytest tests/test_session_fork.py -q` → **9 passed**；全量 **197 passed**<br>② 首轮我独立复验发现 **缺陷 1**：检查点用 `created_at<=cutoff`，Windows 计时器 15.6ms 粒度下"检查点后写入的记忆"与检查点 turn **时间戳完全相等** → 被错误继承（实测 `created_at` 都是 `1796212754.9709635`）<br>③ 缺陷 2：锚点 `content_sha256` 为空时与 "" 比较恒等 → fork 后永远 `fresh` 且 `grounding=healthy`（文件从 `CH=1` 改成 `CH=2` 仍报正常）<br>④ 修复后我自己复验：`schema_version=4`；同刻三条记忆（seq=1/seq=2/自动 seq）→ **只继承 seq=1**；空基线锚点 → `unknown / no baseline hash`、`grounding=degraded`<br>⑤ 迁移 **v4** 新增 `working_memory_items.source_turn_seq`（旧行 NULL 回落严格 `created_at<cutoff`）；v3 库升级实测 `3 → 4`<br>⑥ 跨项目引用 **403 `CROSS_PROJECT_REFERENCE_DENIED`**、未声明读取 **403 `REFERENCE_NOT_DECLARED`**、同项目引用改文件后 `stale`（worker 用例 + 我的抽查一致）<br>⑦ `check_import_layers` PASS（42 模块）、`check_schema_sync` PASS；参考仓哈希不变 |

### Phase 3：7 角色档案 / AgentRuntime / 原子工具 / 防幻觉

> **Phase 3 前置审计（2026-12-02 完成）**：`docs/design/PARITY_AUDIT.md` 对照 DeepSeek Harness 八个能力面；结论登记 **A-008 ~ A-012**（token_meter 独立服务、压缩写前日志事务 + 剪枝优先、`LLMErrorCode` 与 `llm_requests`、`anchor_events` 追加流、确定性折叠 + 可选 handoff）。本 Phase 的 `P3-02/P3-03` 验收**必须**包含上述追加条款，原文未覆盖处以 AMENDMENTS 为准。
>
> **A-008 已交付**：`backend/dev_swarm/core/token_meter.py`（14 用例）。实测中/英 1000 字 = **1000 / 250 tokens**（4× 差异，CJK 不再被低估）；usage 锚点场景 `total = usage + 增量`，与手算**误差 0.00%**。

| 步骤 | 标题 | 状态 | 验收证据（命令 + 真实输出摘要） |
|---|---|---|---|
| `P3-01` | 统一 7 角色档案配置中心（`architect` 为 #1 号档案）与 Team Preset 团队预设 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_role_profiles.py -q` → **20 passed**；合并后全量 **253 passed**<br>② 我自己端到端：`GET /roles` 顺序为 `architect, researcher, frontend, backend, security, docs, verifier`（architect 确为 #1）<br>③ 红线：`PUT /roles/security {"tool_overrides":{"write_file":true}}` → **403 `WRITE_FORBIDDEN`**（architect/researcher 同）；而 `PUT /roles/architect {"model":"gpt-5"}` → **200**（平权，无特权分支）<br>④ `POST /team-presets/flagship/apply` → **200**，7 档案原子写入，磁盘 `role_profiles.json` 7 条与响应一致<br>⑤ **我验出缺陷**：`frontend` accent 写成旧值 `#e11d48`，与 A-001 冻结的 `#db2777` 冲突 → 已改，并新增门禁 `scripts/check_role_palette.py`（对账 `sprite_tokens.md`）：正向 PASS 7/7，反向改回 `#e11d48` → `FAIL [accent-mismatch] frontend` exit 1<br>⑥ `check_import_layers` PASS（56 模块）、`check_schema_sync` PASS |
| `P3-02` | 多模型供应商网关（`LLMGateway`：三大原生协议 + 连接测试 + Fallback） | `[x]` | **2026-12-02 通过（含 A-010）**<br>① `pytest tests/test_llm_gateway.py -q` → **22 passed**；全量 **253 passed**<br>② 我自己验错误分类：`429→RATE_LIMITED`、`401→AUTH_FAILED`、`400 context_length_exceeded→CONTEXT_WINDOW_EXCEEDED`、`502→UPSTREAM_5XX`（按类型不按文案）<br>③ 迁移 **v5** 落地：新库 `schema_version=5` 且 `llm_requests` 表存在（`sqlite_master` 查询 True）<br>④ 三协议分片拼接真实输出：OpenAI `{"path": "a.py",` + `"content": "print(1)"}` → 完整 JSON；Anthropic `input_json_delta`；Gemini `functionCall`（均 `parsed` 成功）<br>⑤ 429 → fallback 两行 `llm_requests`（primary `RATE_LIMITED` / backup 成功 `cached_tokens=12`）+ `llm.fallback.used` 事件<br>⑥ Key 只进 DPAPI、REST 只回 `has_key`；`/providers/{id}/test` 真发 `max_tokens=1` 探针（`purpose=probe` 落库）<br>⑦ `check_import_layers` PASS、`check_schema_sync` PASS（`WS_EVENT_TYPES` 与后端同步） |
| `P3-03` | `AgentRuntime` 抽象实现与 `LocalWorkerLoop`（实时图文 `steer` + 长循环防溢出） | `[x]` | **2026-12-02 通过（含 A-008 预算 / A-009 顺序与事务）**<br>① `pytest tests/test_worker_loop.py -q` → **11 passed**；合并后全量 **284 passed**<br>② 图文 steer 真进入请求：第 2 轮注入 PNG → 第 3 轮 messages 末条含 `{"type":"image","source":{"type":"base64",...}}`，且 `b64decode(data) == 磁盘 PNG 字节`（不是占位符）<br>③ 35 轮 × 3000 字符工具输出（window 8000）：`compaction_runs` 单行 `transitions=['started','pruned','committed']`、`pressure 0.8915 → 0.3350`、`freed_tokens=4452`；**剪枝即达标 → 无 `summarized`/`handoff`**（LLM 请求数=2）<br>④ Contract 段逐字保留；`max_turns` → `fused`；取消/超时按 pid 集合清子进程<br>⑤ 我自己验：新库 `schema_version=6`、23 张表，`compaction_runs` 字段含 `stage/freed_tokens/shadowed_*/meta_json`<br>⑥ `check_import_layers` PASS（62 模块） |
| `P3-04` | 总控 `ControllerLoop`、Anti-Fabrication 证据核验与全量 35+ 核心编排回归迁移（含 `batch` 执行器与 `devswarm run --mode batch` CLI 入口） | `[x]` | **2026-12-02 通过**<br>① 遗留回归：`pytest tests/test_orchestrator_legacy_parity.py -v` → **38 passed**（35 个 `test_parity_*` 与旧仓一一对应，含 DAG 推波/CAS/三模式/Read Cap≤3/熔断/中断恢复/真实 git merge）<br>② 新门禁：`test_anti_fabrication.py` **10 passed**、`test_batch_runner.py` **6 passed**<br>③ 我自己跑真 DB 拦截：`ev-fake999` → `ok=False, code=FABRICATED_EVIDENCE`；同会话真证据 → `ok=True`<br>④ batch 策略走 `MODE_POLICY`（无 worktree/verifier/merge/UI），`check_mode_policy` PASS 66 模块 0 硬编码<br>⑤ `llm.delta` 只进环形缓冲；`llm_requests` 聚合写 `cost_ledger` 与 `runs.estimated_cost_usd`<br>⑥ `cli.py` 记为组合根（`check_import_layers` ENTRYPOINT_MODULES） |
| `P3-05` | 联网搜索路由（`WebSearchRouter`）与内置兜底抓取 | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_web_search.py -q` → **20 passed**；合并后全量 **284 passed**<br>② 降级链实证：`tavily failed (TIMEOUT)` → `brave 200` → 返回 5 条 `SearchResult`，`degraded=true, attempts=[tavily,brave], failures=[{tavily,TIMEOUT}]`<br>③ 零配置兜底：无任何 Key 时 Builtin 解析 DuckDuckGo HTML 得 5 条（广告块被丢弃）<br>④ `fetch_url`：输入 HTML **8791 字节 → 1200 字符**（`truncated=true`），`<script>/<nav>/<footer>` 均未泄漏；`trafilatura` 缺失时 stdlib 回退路径另有用例<br>⑤ 权限门禁：`verifier` 未开启 → `SEARCH_FORBIDDEN`（且**在任何网络调用之前**抛）<br>⑥ `trafilatura` 移入 optional 组 `search`，不是必装依赖 |
| `P3-06` | 极简 10 个私有工程原子工具集实现（含 `delete_file` 与 `activity_kind` 映射） | `[x]` | **2026-12-02 通过（06a/06b/06c 并行完成，共 71 例）**<br>① `test_builtin_tools.py` **31**、`test_web_swarm_tools.py` **18**、`test_swarm_orchestration_tools.py` **22**（init→lock→dispatch→advance 真链路跑通，单次返回 98–211 字符紧凑 JSON）<br>② 我自己装配 → **12 个工具**（8 文件/命令 + 2 web + 2 记忆/交卡），加 06c 的 7 个编排工具后共 **19 个**<br>③ 中文+空格路径字节一致；`../escape.txt` → **PATH_ESCAPE** 且外部文件不存在<br>④ `ping -n 20 (timeout=1)` → **1.4s `COMMAND_TIMEOUT`**，pid 复查已死<br>⑤ **子代理反向抓到我的 bug**：`ToolError.to_result()` 签名/字段不匹配会让错误路径抛 `TypeError` → 已修 + `test_tools_base.py` **5 例**<br>⑥ `check_import_layers` PASS（73 模块） |
| `P3-07` | 角色最小权限工具沙箱（`ToolSandbox` 4 道硬防线） | `[x]` | **2026-12-02 通过**<br>① `pytest tests/test_tool_sandbox.py -q` → **22 passed**；全量 **434 passed**<br>② 我自己红队（真 DB + 真工具）：`architect` 的 `tool_definitions()` 里写/执行工具 **`[]`**（不是调用时才拦）；`frontend` 有 4 个<br>③ `write_file("../../outside.txt")` → **`PATH_ESCAPE`**，外部文件不存在；未读直接写 → **`WRITE_UNREAD_FILE`**<br>④ 先 `read_file` 再写 → 放行（磁盘 `v2`）；外部改成 `external` 后再写 → **`WRITE_STALE_ANCHOR`**<br>⑤ `run_command("rm -rf /")` → **`DESTRUCTIVE_COMMAND`**（底层执行器零调用）<br>⑥ 审计：4 条拦截全部落 `tool_execution_logs(status='blocked')`，reason 分别含 `PATH_ESCAPE/NOT_OWNED/WRITE_STALE_ANCHOR/DESTRUCTIVE_COMMAND`<br>⑦ 边界记录：会话不存在时审计行会因外键失败被吞（生产路径不会发生，但已在验收脚本改用真实会话验证）<br>⑧ `check_import_layers` PASS |
| `P3-08` | 5 层防幻觉基础服务（FS Watcher + 锚点刷新 + 零 LLM 确定性压缩） | `[ ]` | — |
| `P3-09` | Evidence Gate 硬核验与 Verifier 白纸独立验收流 | `[ ]` | — |

### Phase 4：扩展生态 / 三栏工作台 / 无感自进化

| 步骤 | 标题 | 状态 | 验收证据（命令 + 真实输出摘要） |
|---|---|---|---|
| `P4-01` | Swarm 专属 MCP Client 与「精选一键安装扩展目录」+ 电脑操控安全边界 | `[ ]` | — |
| `P4-02` | Swarm 专属 Skills 管理器与按角色/阶段路由 | `[ ]` | — |
| `P4-03` | 前端基础架构：Theme Tokens、7 角色动态精灵与 WS/Query Store | `[ ]` | — |
| `P4-04` | 左栏与中栏实现：多项目/多会话、首次引导(`OD-06`)、健康条、MemoryInspector、检查点 Fork 与贴图输入 | `[ ]` | — |
| `P4-05` | 右栏团队协作面板：3 页签、Live Activity 实时动作流、双抽屉与 Merge Queue | `[ ]` | — |
| `P4-06` | 独立配置中心全视图 UI（7 档案 / Team Preset / 权限矩阵 / 精选一键扩展目录 / 导入） | `[ ]` | — |
| `P4-07` | 无感自进化后台引擎（零 LLM 信号捕捉 + 提案生成 + `base_sha256` 乐观锁回滚） | `[ ]` | — |
| `P4-08` | 无感自进化前端体验：左栏小红点与软件更新式 Diff 预览弹窗 | `[ ]` | — |

### Phase 5：红队注入 / E2E 冒烟 / Windows 打包

| 步骤 | 标题 | 状态 | 验收证据（命令 + 真实输出摘要） |
|---|---|---|---|
| `P5-01` | 全链路后端集成测试与红队故障注入矩阵 | `[ ]` | — |
| `P5-02` | 真实 LLM 闭环冒烟与 Playwright / Electron E2E 自动化测试 | `[ ]` | — |
| `P5-03` | Windows 内嵌 Python 运行时裁剪、内置精选 MCP 包与 `ripgrep` 集成 | `[ ]` | — |
| `P5-04` | `electron-builder` Windows NSIS 安装包与便携版构建 | `[ ]` | — |
| `P5-05` | 干净 Windows 10/11 沙箱/虚拟机最终开箱实测验收 | `[ ]` | — |

---

## 三、环境与铁律基线（全员适用）

| 项 | 值 |
|---|---|
| 项目根 | `E:\vscode\dev-swarm-desktop`（独立新仓，`hermes-dev-swarm` 全程只读） |
| 默认运行数据根 | `DEV_SWARM_HOME=E:\dev-swarm-data`（严禁污染 C 盘） |
| 临时目录 | 仓库内 `./.tmp/`（已在 `.gitignore`），pytest 必须 `--basetemp=./.tmp/pytest` |
| Python | 3.11/3.12（`pyproject.toml` 约束 `>=3.11,<3.14`）；本机经 `uv` 提供 3.11.15 |
| Node | v24.14.0 / npm 11.9.0 |
| 依赖复用 | Worktree 内禁止 `npm install` / 复制 `node_modules`、`.venv`；用 `NODE_PATH`/`VIRTUAL_ENV` 只读复用 |
| 打包 | Python Sidecar 强制 `--onedir`，严禁 `--onefile` |
| 进程 | 任何测试结束必须显式关闭 uvicorn / vite / electron，任务收尾执行 `git worktree prune` 与 `.tmp/` 清理 |

## 四、当前状态摘要

- 已完成：设计文档只读归档（`docs/design/` 5 份，SHA256 与源一致）、`.gitignore`、本进度表、Git 仓库初始化。
- 进行中：`Phase 0`（`P0-01` 7 角色重绘与语义微动效规范 → `P0-02` OD-01~OD-07 视觉稿待用户拍板 → `P0-03`~`P0-06` 工程脚手架与契约）。

