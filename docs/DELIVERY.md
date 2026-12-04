# 交付标准（DELIVERY）

> **已过时（历史存档）**：交付总账**已由 [`docs/BACKLOG.md`](BACKLOG.md) §F.4（欠账收口）+ [`docs/BASELINE.md`](BASELINE.md)（可量化基线）取代**。本文件只保留 2026-12-03 的验收口径，不要当作当前清单。

> 一句话：**42 步只是"施工计划"，不是"交付标准"。**
> 真正的交付 = 42 步 + BACKLOG 欠账 + 7 张界面验收 + 可安装包 + 干净环境实测。
> 本文件是唯一总账，任何一项没勾都不算交付。

## 0. 总览

| 轨道 | 总数 | 已完成 | 进行中 | 未开始 | 权威来源 |
|---|---|---|---|---|---|
| A. 施工计划（P0–P5） | 42 | **40** | 1（P5-02） | 2（P5-04、P5-05） | `docs/PROGRESS.md` |
| B. 用户可感知欠账（B-A*） | 7 | 0 | 0 | 7 | `docs/BACKLOG.md` §A |
| C. 工程债（B-B*） | 6 | 0 | 0 | 6 | `docs/BACKLOG.md` §B |
| D. 平台接入（B-D*） | 10 | 3 | 2 | 5 | `docs/BACKLOG.md` §D |
| E. 界面验收（7 张 OD 稿） | 7 | 4 | 0 | 3（缺叠加证据） | `docs/design/UI_SPEC.md` §8 |
| F. 打包与发布 | 3 | 0 | 1 | 2 | `docs/packaging.md` |

## 1. 施工计划（42 步）

- 已完成 40：Phase 0–4 全部 + `P5-01` 故障注入 + `P5-03` 运行时裁剪
- 未完成：
  - `P5-02` 真实 LLM 闭环 + Electron E2E —— **进行中**（已打通 architect 拆卡与 worker 真实 turn，卡在 DoD 解释器）
  - `P5-04` NSIS 安装包 + `devswarm` 命令 —— WIP 分支 `hermes-subagent/subagent-sa-1-2de6646f`（`441fb10`）
  - `P5-05` 干净环境实测 —— 脚本就绪 `scripts/verify_clean_install.ps1 -ZipPath <zip>`（zip 形态：临时 home → `koven desktop install` → 产物/`desktop.json` 断言 → 清理）

## 2. 用户可感知欠账（必须做完才算"好用"）

| ID | 内容 | 状态 |
|---|---|---|
| B-A1 | 左栏「新建对话」+ 全部/进行中/阻塞筛选 | 未开始 |
| B-A2 | 中栏「更早 N 轮已压缩为索引」分隔行 | 未开始 |
| B-A3 | 会话卡「3/7 任务」计数（只读聚合） | 未开始 |
| B-A4 | 中栏琥珀色「打回」独立卡 | 未开始 |
| B-A5 | 右栏结构与 od-01 Threads 视图统一（或改稿并登记） | 未开始 |
| B-A6 | 附件缩略图行 / `@file` 提及 | 未开始 |
| B-A7 | 外观三态（跟随系统 / 浅色 / 深色） | 未开始 |

## 3. 工程债

| ID | 内容 | 状态 |
|---|---|---|
| B-B1 | 真实 LLM 成本/重试/降级策略（429、上下文超限、工具格式错误） | 未开始（P5-02 会暴露一批） |
| B-B2 | 评测集：同一任务跑 20 次看稳定性 | 未开始 |
| B-B3 | `messageCompat` 兼容层上移为后端契约 | 未开始 |
| B-B4 | 崩溃上报 + 导出诊断日志 | 未开始 |
| B-B5 | 自动更新（差分） | 未开始 |
| B-B6 | 首启时间 / 安装包体积基线 | 未开始 |

## 4. 平台接入（模型 / 密钥 / 工具服务）

| ID | 内容 | 状态 |
|---|---|---|
| B-D1 | `openai_compatible` + 18 项密钥目录 + DPAPI + 真连通测试 + 8 源 CLI 导入 + 搜索源回退 | **已完成**（`test_secrets` 27 + `test_search_registry` 9） |
| B-D2 | 密钥中心 UI（设置→工具与密钥） | 未开始 |
| B-D3 | CLI 登录态导入 UI（后端已就绪） | 未开始 |
| B-D4 | 搜索源选择 UI + 失败回退可见 | 未开始 |
| B-D5 | 设置四页（模型/提供方/工具与密钥/搜索） | 未开始（配置中心已有模型/角色/扩展三页） |
| B-D6 | 统一 OAuth 引擎（xai/minimax/openrouter；nous/codex/qwen/anthropic 标 unsupported） | **已完成**（32 例，回环随机端口 + 设备码） |
| B-D7 | 订阅复用合规提示（`risk_note` + 默认关闭） | **已完成**（含在 D1/D6 里） |
| B-D8a | CLI 作单轮推理后端 | 未开始 |
| B-D8b | CLI 作卡片执行器（worktree + 证据门禁验收） | 未开始 |
| B-D9 | Nous 原生登录 | **已关闭**：不冒用 `hermes-cli`，注册表标 `unsupported`；改走 `B-D3`/API Key |
| — | **预设提供方**（26 条 + 自定义项 + xiaomi 双端点） | **WIP**（分支 `…-cee539b1`，`4ea1e0d`，缺前端/测试/双端点/custom） |

## 5. 界面验收（7 张 OD 稿）

| 稿 | 界面 | 实现 | 叠加图证据 |
|---|---|---|---|
| od-01 | 三栏工作台 | ✅ | ✅ `overlay-od01-vs-impl.png` |
| od-02 | 防幻觉态 | ✅ | ❌ 缺 |
| od-03 | 双抽屉 + 合并队列 | ✅ | ❌ 缺 |
| od-04 | 配置中心·模型与 7 档案 | ✅ | ❌ 缺（有实现图 `p4-06-config-*.png`） |
| od-05 | 权限矩阵 / 精选扩展 | ✅ | ❌ 缺 |
| od-06 | 首次引导 | ✅ | ✅（中英双版截图） |
| od-07 | 进化提案弹窗 | ✅（单列改双列，待登记） | ❌ 缺 |

**判据**：截图 + 与稿 50% 叠加 + `check_ui_density` + `check_i18n --strict` + `check_ui_copy`，五样齐才算过。

## 6. 打包与发布

| 项 | 状态 |
|---|---|
| 桌面 win-unpacked 目录 + `koven-desktop-<ver>-win-x64-unpacked.zip`（无 NSIS） | 已接线（`scripts/build_installer.py` + `release.yml`；本机未做完整 electron-builder 打包） |
| `devswarm` 终端命令（PATH shim，卸载可摘） | WIP（`build/devswarm.cmd.in` 已在 WIP 分支） |
| 干净环境实测（`scripts/verify_clean_install.ps1 -ZipPath <zip>`） | 未开始（无需 Sandbox，新本地用户/另一台机器皆可） |

## 7. 文档一致性（容易被忽略，但属于交付）

- [ ] `UI_SPEC.md §8` 状态列更新为"已实现 + 证据路径"
- [ ] `od-04/05/07` 的叠加图补齐，未对齐项写进 `AMENDMENTS.md`
- [ ] `HANDOFF.md` 基线随每轮合并更新
- [ ] `PROGRESS.md` 只认实测证据，未验证不打勾

## 8. 当前基线（用于回归判断）

```
后端 pytest        671 passed
前端 vitest        163 passed
分层门禁            PASS（114 模块 / 12 层）
i18n               zh/en 473 keys 一致
密度门禁           5 种字号 / 56 条卡片规则 / 9 个状态令牌
```

低于以上任何一项 = 回归，不允许交付。
## 9. G. 品牌与命名（交付的一部分，不是装饰）

| 项 | 状态 |
|---|---|
| 产品名（中/英） | **待你拍板**（ 6 个候选，推荐 匠行/Guild 或 蜂巢/Hive） |
| 应用图标 512 PNG | 6 个候选已生成（），待选 |
|  多尺寸 | 选定后生成 |
| 改名落地（productName / icon / 窗口标题 / 数据目录 / 安装包名 / devswarm 命令） | 选定后一次性改完 |

> 改名会改变数据目录（）；现在没发布，成本最低，越晚改越贵。

