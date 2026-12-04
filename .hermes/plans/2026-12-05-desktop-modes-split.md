# 计划：桌面端「普通 / 开发」两套模式真正分家

> 状态：待执行（2026-12-05）
> 范围：`apps/desktop/**`（渲染层为主，少量 `shared/`）
> 目标：普通模式 = 一个 agent 的对话；开发模式 = 项目 + 团队。两套 UI 不再互相污染。

## 0. 一句话结论

现在的问题不是"缺功能"，是**两个产品的 UI 塞在同一个壳里，只靠 `workMode` 一个布尔值切文案**：
右栏 TeamPanel 无条件渲染、侧栏把"默认工作区"当项目、会话列表带任务流筛子、输入框草稿是 App 级单值。
本计划把这四件事按模式拆开。

## 1. 现状证据（改之前先对照）

| 现象 | 代码位置 | 说明 |
|---|---|---|
| 普通模式也有「团队协作 7 角色」 | `src/App.tsx:773` `<TeamPanel sessionId={...} />` 无条件渲染 | 没有任何 `workMode` 判断 |
| 输入框内容跨会话共用 | `src/App.tsx:152` `const [pendingText, setPendingText] = useState<string \| null>(null)` | 全局单值，不是 `Map<sessionId, text>` |
| 开发模式把「默认工作区」当项目 | `src/App.tsx:158` `workspaceProject = workMode === 'normal' ? defaultProjectOf(projects) : activeProject` + `Sidebar` 的 `workspaceProject` prop | 开发模式下 `activeProject` 落到了默认工作区 |
| 会话列表有「全部 / 进行中 / 阻塞」 | `src/components/sidebar/SessionList.tsx` + `sessionFilter.ts` | 任务流筛子，普通对话无意义 |
| 会话不按项目过滤 | `SessionList.tsx` 的 `sessions` prop 来自全局列表 | 点项目不改变列表内容 |
| 提供商 logo 缺 | `src/components/settings/*` + `ds-cfg-logo--mono` 回退 | 缺资产，不是渲染 bug |
| AI 自称 "Dev Swarm 的 main 角色" | `backend/koven/core/orchestrator.py:1701` 等 52 文件仍有 `Dev Swarm` | 改名漏了带空格写法 |

## 2. 目标信息架构

| 区域 | 普通模式（normal） | 开发模式（dev） |
|---|---|---|
| 左栏顶部 | 模式切换 | 模式切换 |
| 左栏主体 | **项目列表（只读展示当前项目名）+ 会话列表** | **用户项目列表 → 选中项目 → 该项目下的会话** |
| 「默认工作区」 | 不出现（它只是存取目录，不是项目） | **绝对不出现** |
| 会话筛选（全部/进行中/阻塞） | 删除 | 删除（状态徽章保留在会话行上） |
| 右栏 | **不渲染 TeamPanel** | TeamPanel（团队/任务板） |
| 输入框 footer | 模型 + 思考强度 | 模型 + 思考强度 +（有团队时才显示角色路由） |
| 新建对话 | 直接建（不需要选项目） | 需要一个项目；没有项目时禁用并提示加文件夹 |
| 空态 | `还没有对话。` | 没项目：`还没有项目。添加一个文件夹。`<br>有项目无对话：`这个项目还没有对话。` |

## 3. 改动清单（按 PR 切，每片可独立验收）

### P1 侧栏按模式渲染（前端，1 个 PR）

- `src/components/sidebar/Sidebar.tsx`
  - 仅在 `workMode === 'dev'` 时渲染 `<ProjectSwitcher />`（项目列表）
  - 普通模式不传 `workspaceProject` 给项目卡；改传 `projects.length ? projects[0].name : null` 作为副标题（只读）
- `src/components/sidebar/SessionList.tsx`
  - 删除筛选行（`sessionFilter.ts` 与 `全部/进行中/阻塞` 按钮），保留会话行状态徽章
  - 新增 prop `emptyHint?: string`，由父组件给文案（见 §4）
- `src/App.tsx`
  - `workspaceProject` 计算只在 normal 模式下用于**标题展示**，dev 模式一律 `activeProject`
  - 会话列表改为 `sessions.filter(s => s.project_id === activeProjectId)`（dev）；normal 模式下 `s.project_id === defaultWorkspaceId ?? null`

### P2 右栏只属于开发模式（前端，与 P1 同一 PR 可接受）

- `src/App.tsx:773` 改为 `{workMode === 'dev' && <TeamPanel sessionId={activeSessionId ?? undefined} />}`
- 普通模式下右栏整列不渲染（主区宽度自适应，不留空白列）
- `src/components/team/team.css` 不动

### P3 会话按项目归属（前后端契约）

**已核实**：后端已有 `GET /api/v1/projects/{project_id}/sessions`（`backend/koven/api/sessions.py:338`），
`SessionOut.project_id` 也已存在（同文件 `:59`），前端类型 `Session.project_id` 也有（`src/types/swarm.ts:142`）。
所以**不需要加字段、不需要改后端**：前端把"全局会话列表"改成"选项目后调项目级接口"即可。

- `src/components/sidebar/sidebarApi.ts`：`listSessions(projectId)` 走 `/projects/{projectId}/sessions`
- `src/App.tsx`：`activeProjectId` 变化时重取；未选中项目 → 不请求、不显示列表
- 普通模式：沿用 `defaultProjectOf(projects)` 的 id 取会话（普通模式本来就有默认工作区这个 project）

### P4 草稿按会话隔离（前端，独立 bug 修复）

- `src/App.tsx`：`pendingText: string | null` → `drafts: Record<string, string>`，键为 `sessionId`（新会话用 `NEW_SESSION_KEY = '__new__'`）
- `src/components/chat/Composer.tsx`：接收 `value` / `onChange`，不再自己持有跨会话状态
- 验收：会话 A 输入半句 → 切到会话 B → 输入框为空 → 切回 A → 半句还在；重启应用后允许丢失（不落盘，见 §7）

### P5 输入框 `/` 命令（前端，可选但已承诺）

现状：输入 `/` 只是字符。两条路，二选一：

- **做**：`/new`、`/model <name>`、`/clear` 三条最小集，弹出列表 + 键盘上下选择，命令在发送前拦截（不发到后端）
- **不做**：删除输入框 placeholder 里暗示命令的说法，并在计划文档标注"暂不支持"

推荐做最小三条（成本 ~1 天），因为用户已经按 `/` 试过了。

### P6 改名收尾（全仓，独立 PR，低风险）

- `Dev Swarm` → `Koven`（52 个文件，含 `orchestrator.py` 角色提示词、`api/app.py` title、`project_manager.py` 的 git user.name）
- 排除：`docs/archive/`、`docs/baseline/`、`docs/design/01..05_*.md`、`hermes-dev-swarm`

## 4. 文案规范（由 `koven-copy` 执行，禁止发挥）

规则：一句话、句号结尾、不用感叹号、不用营销词、不解释原理、不超过 20 字。空态只说"有什么/该做什么"。

| 场景 | 文案 |
|---|---|
| 开发模式：没有项目 | `还没有项目。添加一个文件夹。` |
| 开发模式：选中项目但没有会话 | `这个项目还没有对话。` |
| 普通模式：没有会话 | `还没有对话。` |
| 添加项目按钮 | `添加文件夹` |
| 新建对话（无项目时禁用） | `先添加一个文件夹` |
| 会话列表空 + 未锁定项目 | 不显示列表，只显示：`选一个项目看它的对话。` |

> 反例（禁止）：`把你的目标告诉团队，他们会分工完成。` / `从一个目标开始` / `暂无数据` / `操作成功`。

## 5. 验收（必须真实执行并贴输出）

前端：

```bash
npm --prefix apps/desktop run typecheck
npm --prefix apps/desktop run test        # 现有 633 条必须仍绿
```

新增/改写的 vitest 用例（写进 `*.test.tsx`）：

1. normal 模式不渲染 `TeamPanel`（`App` 快照层）
2. dev 模式下 `workspaceProject` 不出现在项目列表里
3. 会话列表按 `project_id` 过滤（两个项目各 1 个会话 → 切换项目只剩 1 条）
4. 草稿按会话隔离（A 输入 → 切 B 为空 → 切回 A 有值）
5. 筛选行不存在（`expect(html).not.toContain('进行中')`）
6. 空态文案与 §4 完全一致

手工点测（用户执行）：

1. 普通模式：无项目列表、无团队面板、能对话
2. 开发模式：左栏只有用户项目；点 A 项目 → 只看到 A 的对话
3. 启动无项目 → 开发模式显示 `还没有项目。添加一个文件夹。`

## 6. 风险与回滚

- 会话归属依赖后端 `project_id`：**先验证**字段是否存在（`api/sessions.py`；DB `sessions` 表）。不存在则本计划 P3 降级为"前端按 `project_root` 过滤"，不要造字段。
- 删除筛选行会动到 4 个测试文件（`SessionList.test.tsx` 等），随代码一起改，不保留死代码。
- 回滚：按 PR 逐个 revert；P1/P2 互不依赖，可单独撤。

## 7. 明确不做

- 普通模式不做子代理/多 agent（一个 agent）
- 草稿不做持久化（磁盘缓存留到后续）
- 不改 TeamPanel 内部（团队/任务板只解决"什么时候显示"）
