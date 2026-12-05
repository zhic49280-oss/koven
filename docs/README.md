# docs 索引（从这里找文档）

> 目的：仓库里文档曾经「谁都在读、谁都不知道哪份过期」。本索引给**每份文档一句话职责 + 状态标签**。
> 状态只有三种：**当前有效**（可以照着做） / **历史存档**（只用于追溯，命令和路径可能已失效） / **只读设计稿**（不可就地修改）。
>
> 新增文档的规矩：
> 1. 能写进「当前有效」文档的，不要新开一份；
> 2. 一次性/日期化的结论（评审、计划、交接、差距分析）写进 `docs/archive/`，并在本索引登记；
> 3. 本索引必须同步更新，否则等于没写。

## 0. 当前事实来源（发生冲突时以这几份 + 代码为准）

| 问题 | 看哪份 |
|---|---|
| 现在还剩哪些欠账 / 哪些已收口 | [`BACKLOG.md`](BACKLOG.md) **§F.4**（最新；A–E 为历史判断） |
| 首启耗时、安装体积等可量化数字 | [`BASELINE.md`](BASELINE.md) |
| 代码必须遵守的分层与契约 | [`ARCHITECTURE.md`](ARCHITECTURE.md) + 仓库根 [`AGENTS.md`](../AGENTS.md) |
| 怎么装（CLI / 桌面 / 开发环境） | [`INSTALL.md`](INSTALL.md)、[`INSTALL-LAYOUT.md`](INSTALL-LAYOUT.md)、[`desktop-installer.md`](desktop-installer.md) |
| 发版产物长什么样、CI 怎么构建 | [`packaging.md`](packaging.md) |
| 每个改动跑什么测试 | [`testing-policy.md`](testing-policy.md) |

`PROGRESS.md` / `DELIVERY.md` / `HANDOFF*.md` **不是**当前事实来源，见 §2、§3。

## 1. 当前有效

| 文档 | 一句话职责 |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | 代码必须遵守的实现契约：分层、依赖方向、单一事实源、扩展点、反模式、门禁 |
| [`BACKLOG.md`](BACKLOG.md) | 欠账清单（`B-A*` 用户可感知 / `B-B*` 工程债 / `B-D*` 平台接入）+ §F.4 收口记录 |
| [`BASELINE.md`](BASELINE.md) | 首启耗与体积的**实测**基线（CLI 367ms、桌面 zip 155.42MiB 等），附回归告警线 |
| [`INSTALL.md`](INSTALL.md) | 安装与首次启动：一键安装、`koven` 命令、开发环境、VPS 无头网关、FAQ |
| [`INSTALL-LAYOUT.md`](INSTALL-LAYOUT.md) | 安装后文件都在哪：uv / Python / Node / 浏览器 / 桌面壳全在 `<home>` 下，不依赖系统环境 |
| [`DEV-VS-RELEASE.md`](DEV-VS-RELEASE.md) | 开发仓库与发布安装是两套目录：两套 AGENTS.md、默认配置、密钥、数据各自落在哪，开发必须设 `KOVEN_HOME` |
| [`desktop-installer.md`](desktop-installer.md) | 双击 `koven-setup.exe` 与命令行 `scripts/install.ps1` 两种装法、SmartScreen 说明 |
| [`packaging.md`](packaging.md) | 发版形态：CLI wheel + 桌面 `win-unpacked/` + zip；CI 构建、产物断言、§7 已废的 PyInstaller sidecar |
| [`testing-policy.md`](testing-policy.md) | 每个改动该跑哪一层测试（类型 / 前端单测 / 定向 pytest / 全量）与耗时 |
| [`handoff-prompt.md`](handoff-prompt.md) | 新会话启动提示词：强制先读本索引 + 交接快照 + §F.4 + 安装布局，附防编造纪律 |
| [`cli-and-gateway.md`](cli-and-gateway.md) | CLI + 用户可见文件配置为跨平台核心、桌面只是 UI、Linux 只跑无头网关的设计与实测快照 |

仓库根另有 [`README.md`](../README.md)（项目概况与快速开始）和 [`AGENTS.md`](../AGENTS.md)（改代码的硬规矩）。

## 2. 已过时但仍留根目录（文件头有醒目横幅，别照着执行）

| 文档 | 状态 | 说明 |
|---|---|---|
| [`PROGRESS.md`](PROGRESS.md) | 历史存档 | 42 步（P0–P5）进度与证据表。**已由 [`BACKLOG.md`](BACKLOG.md) §F.4 + [`BASELINE.md`](BASELINE.md) 取代**；保留作过程追溯 |
| [`DELIVERY.md`](DELIVERY.md) | 历史存档 | 2026-12-03 的交付验收总账。**已由 [`BACKLOG.md`](BACKLOG.md) §F.4 + [`BASELINE.md`](BASELINE.md) 取代** |
| [`BRANDING.md`](BRANDING.md) | 混合 | §5 为现行结论（产品名 **Koven**）；§1–§4 是改名前的名字/图标候选，历史存档 |
| [`ui-feedback.md`](ui-feedback.md) | 历史存档 | 2026-12-03 用户实测反馈记录（只记录不施工）；条目处理结果见 `BACKLOG.md` 的 `B-A*` |

> 这四份留在根目录不归档，是因为 `docs/design/` 只读稿里有链接指向它们；移动会打断那些链接。

## 3. 历史存档 `docs/archive/`

已完成的日期化文档，统一移入 `docs/archive/`，文件头有「历史存档」横幅。**不要据此施工**。

| 文档 | 一句话职责 | 归档原因 |
|---|---|---|
| [`archive/HANDOFF.md`](archive/HANDOFF.md) | 「下次开工从这里读」的 2026-12-03 交接快照 | 被 `HANDOFF-2026-12-03.md`，再被 `BACKLOG.md` §F.4 + `BASELINE.md` 取代 |
| [`archive/HANDOFF-2026-12-03.md`](archive/HANDOFF-2026-12-03.md) | 2026-12-03 收尾交接：架构、命令、文件地图、踩坑、待修清单 | 其中的 PyInstaller/NSIS 安装链、`verify_installer.py`、`verify_clean_room.py`、worktree 清单均已失效 |
| [`archive/PM-REVIEW-2026-12-03-session2.md`](archive/PM-REVIEW-2026-12-03-session2.md) | 2026-12-03 第二轮产品评审（用户实测反馈，只记录） | 已立项项在 `BACKLOG.md` §F.4 收口 |
| [`archive/INSTALL-LAYOUT-GAPS-2026-12-03.md`](archive/INSTALL-LAYOUT-GAPS-2026-12-03.md) | 「装完什么都看不到」的结构差距分析 | 差距项已立项并收口；现行布局见 `INSTALL-LAYOUT.md` |
| [`archive/plans/2026-12-04-agent-harness-and-extension-center-v2.md`](archive/plans/2026-12-04-agent-harness-and-extension-center-v2.md) | 0.2 开发计划 v2（agent 内核 + 扩展中心） | 计划已执行完毕，条目见 §F.4 |
| [`archive/plans/2026-12-04-cli-desktop-split.md`](archive/plans/2026-12-04-cli-desktop-split.md) | CLI 与桌面拆分方案（分发、启动顺序、迁移） | 已落地为 wheel + dir/zip，见 `packaging.md` |
| [`archive/plans/2026-12-04-extension-center-and-agent-core.md`](archive/plans/2026-12-04-extension-center-and-agent-core.md) | 0.2 计划 v1（**已作废**） | 被同目录 v2 取代 |
| [`archive/plans/2026-12-04-impl-spec.md`](archive/plans/2026-12-04-impl-spec.md) | 施工细则：接口签名、请求/响应、错误码、断言 | 对应实现已收口 |
| [`archive/plans/2026-12-04-multi-agent-communication-design.md`](archive/plans/2026-12-04-multi-agent-communication-design.md) | 多智能体通讯协议与上下文架构设计 | 实现已收口；现行约束见 `ARCHITECTURE.md` |

## 4. 只读设计稿 `docs/design/`（**不可就地修改**）

任何偏离都必须登记到 [`design/AMENDMENTS.md`](design/AMENDMENTS.md)，不要改原稿。

| 文档 | 一句话职责 |
|---|---|
| [`design/01_architecture_tech_stack.md`](design/01_architecture_tech_stack.md) | 架构与技术栈选型总设计 |
| [`design/02_multi_session_anti_hallucination.md`](design/02_multi_session_anti_hallucination.md) | 多会话模型与系统性防上下文幻觉架构 |
| [`design/03_desktop_ui_ux_design.md`](design/03_desktop_ui_ux_design.md) | 桌面端 UI/UX 与前端工程架构 |
| [`design/04_review_and_decisions.md`](design/04_review_and_decisions.md) | 架构交叉评审、统一架构总览、用户决策清单 |
| [`design/05_master_implementation_plan.md`](design/05_master_implementation_plan.md) | 42 步施工步骤书（P0–P5） |
| [`design/06_interaction_and_comms.md`](design/06_interaction_and_comms.md) | 智能体通信协议与交互可视化规范 |
| [`design/07_role_catalog.md`](design/07_role_catalog.md) | 角色编制与精灵预设规范 |
| [`design/08_providers_secrets_and_tools.md`](design/08_providers_secrets_and_tools.md) | 模型接入、密钥、OAuth、CLI 复用的现状与施工依据（`B-D*`） |
| [`design/AMENDMENTS.md`](design/AMENDMENTS.md) | 设计偏离登记（`A-00x`），偏离原稿的唯一合法出口 |
| [`design/UI_SPEC.md`](design/UI_SPEC.md) | 字号/间距/卡片/状态色令牌 + 7 张界面的验收总账 |
| [`design/design-system.html`](design/design-system.html) | 设计系统规格页（基础层 + 组件全状态 + 对齐规则，离线单文件；`check_design_system.py` 校验它与令牌逐值一致） |
| [`design/sprite_tokens.md`](design/sprite_tokens.md) | 7 角色像素矢量精灵与语义动效规范（角色色表的事实源） |
| [`design/AUDIT_INVENTORY.md`](design/AUDIT_INVENTORY.md) | 能力面实现盘点（2026-12-02 只读取证） |
| [`design/PARITY_AUDIT.md`](design/PARITY_AUDIT.md) | 与 DeepSeek Harness（dsh）的对照审计 |
| [`design/legacy_parity_matrix.md`](design/legacy_parity_matrix.md) | 核心编排回归清单（零退化门禁） |
| [`design/od/OD_PLAYBOOK.md`](design/od/OD_PLAYBOOK.md) | OpenDesign 出稿流程手册 |
| [`design/od/OD_VIEW_SPECS.md`](design/od/OD_VIEW_SPECS.md) | od-02 ~ od-07 视图施工规格 |
| [`design/od/views/`](design/od/views/) | od-01 ~ od-10 的 HTML 稿（`tokens.css` 只读） |
| [`design/od/screenshots/`](design/od/screenshots/) | 稿与实现的对照截图、E2E 证据图、P4 各阶段验收图 |
| [`design/sprite_preview/`](design/sprite_preview/) | 精灵预览页（自包含 HTML/CSS/JS） |

## 5. 数据与附件（非文档，勿当说明看）

| 路径 | 内容 |
|---|---|
| [`baseline/`](baseline/) | 只读参考仓 `hermes-dev-swarm` 的 HEAD/status 快照（2026-12-02） |
| [`branding/`](branding/) | 改名前的 logo 候选 PNG（`montage.png` 为总览），历史素材 |
| [`ui-feedback/shots/`](ui-feedback/shots/) | `ui-feedback.md` 里 UX-0x 的截图证据 |
| `design/sprite_contrast_report.json` | `scripts/check_sprite_contrast.py` 的对比度报告 |
