# team.css 令牌映射表

> 范围：`apps/desktop/src/components/team/team.css`（TeamPanel 自包含样式）。
> 令牌来源：`apps/desktop/src/theme/tokens.css`（颜色 / 字体族 / 圆角）与
> `apps/desktop/src/theme/scale.css`（字号阶梯 / 行高 / 间距 / 卡片）。
> 本表只记录**已发生**的替换，不新增颜色值，不改布局结构。

## 0. 修复的未定义令牌

| 原来的写法 | 问题 | 现在 |
|---|---|---|
| `var(--ds-font-mono, ui-monospace, ...)` ×15 | `--ds-font-mono` 全仓未定义，永远落到兜底字体 | `var(--font-mono)`（`tokens.css` L85） |

## 1. 字号（72 处裸值 → 全部令牌化）

| 原值 | 处数 | 令牌 | 最终 px |
|---|---:|---|---:|
| 9px | 10 | `--fs-eyebrow` | 10 |
| 9.5px | 19 | `--fs-eyebrow` | 10 |
| 10px | 9 | `--fs-eyebrow` | 10 |
| 10.5px | 19 | `--fs-meta` | 11 |
| 11px | 7 | `--fs-meta` | 11 |
| 11.5px | 2 | `--fs-meta` | 11 |
| 12px | 2 | `--fs-body` | 12.5 |
| 13px | 3 | `--fs-body` | 12.5 |
| 17px | 1 | `--fs-display` | 18 |

说明：
- 9 / 9.5px 低于可读下限，统一抬到 `--fs-eyebrow`（10px）；
- 每档取**最近的令牌**（10.5→11、11.5→11、12→12.5 都是 ±0.5px），
  13px 按任务要求归 `--fs-body`，17px 归 `--fs-display`；
- 没有新增字号令牌，也没有出现第四种正文。

## 2. 行高（16 处裸 px → 单位化令牌）

| 原值 | 处数 | 令牌 | 说明 |
|---|---:|---|---|
| 13px | 1 | `--lh-title` | 10px × 1.3 = 13，精确 |
| 14px | 2 | `--lh-meta` | 10px 等宽日志/预览 |
| 15px | 8 | `--lh-meta` | 10–11px 元信息 |
| 16px | 3 | `--lh-meta` | 11px 提示/说明 |
| 18px | 1 | `--lh-meta` | 12.5px 标题 |
| 20px | 1 | `--lh-title` | KPI 大数字（18px），需要紧行高 |

行高改为无单位倍数后随字号缩放，避免"字号改令牌、行高仍钉死 px"的错位。

## 3. 圆角（16 处裸值 → 令牌）

| 原值 | 处数 | 令牌 |
|---|---:|---|
| 999px | 7 | `--r-pill` |
| 3px | 5 | `--ds-radius-sm`（6px） |
| 4px | 2 | `--ds-radius-sm`（6px） |
| 50% | 6 | **保留**：真圆点（状态点/头像），不是"圆角" |
| `2px 2px 0 0` | 2 | **保留**：tab 下划线的不对称圆角，无对应令牌 |

## 4. 间距（padding / gap / margin）

只替换**精确命中阶梯**的值，半令牌组合保留（如 `2px var(--sp-2)`）：

| 原值 | 令牌 | 命中处数 |
|---|---|---:|
| 4px | `--sp-1` | 25 |
| 6px | `--sp-2` | 35 |
| 8px | `--sp-3` | 22 |
| 10px | `--sp-4` | 2 |
| 12px | `--sp-5` | 3 |

阶梯外的手写值**保持原样**（不硬套、不放大）：1 / 2 / 3 / 5 / 7 / 9 / 14 / 18 / 22px。
它们多是 1px 描边补偿、紧排文字行或 22rem 窄栏下的光学微调。

## 5. 卡片类统一描边与阴影

5 个卡片容器从 `border: 1px solid var(--ds-border)` 改为
`border: var(--card-border)` + `box-shadow: var(--card-shadow)`：

| 类 | 说明 |
|---|---|
| `.ds-team-kpi` | KPI 小卡 |
| `.ds-roster-tile` | 角色精灵磁贴 |
| `.ds-board-column` | 看板列 |
| `.ds-task-card` | 任务卡 |
| `.ds-member-card` | 成员卡 |

配套：`.ds-member-card.is-focused` 的焦点内环改为
`box-shadow: var(--card-shadow), 0 0 0 1px var(--ds-accent) inset`，不丢卡片阴影。

未纳入的扁平列表行（`.ds-merge-item`、`.ds-log-row`、`.ds-activity-row`）保持无阴影，
避免列表内每行都浮起。

## 6. 交互态（hover / focus-visible）

补 hover（全部用既有颜色令牌，无新增色）：

| 选择器 | hover 效果 |
|---|---|
| `.ds-role-chip` | 边框 `--ds-border-strong`、底 `--ds-surface-1`、字 `--ds-text-secondary` |
| `.ds-task-card-main` | 底 `--ds-surface-2` |
| `.ds-member-link` | 字 `--ds-accent-hover` + 下划线 |
| `.ds-member-archive summary` | 字 `--ds-text-secondary` |
| `.ds-drawer-tabs button` | 字 `--ds-text` |
| `.ds-steer-attachment button` | 底 `--ds-danger`（移除草稿的破坏性动作） |
| `.ds-steer-notice button` | 字 `--ds-text` |

键盘焦点：`.ds-team-scroll` 是 `overflow-y: auto`，全局 `:focus-visible` 的
`outline-offset: 2px` 会被裁掉，因此面板内可聚焦控件统一改用**内嵌焦点环**：

```css
outline: 2px solid var(--ds-ring);
outline-offset: -2px;
```

覆盖 `.ds-role-chip`、`.ds-task-card-main`、`.ds-member-link`、
`.ds-member-archive summary`、`.ds-log-summary`、`.ds-drawer-tabs button`、
`.ds-steer-attachment button`、`.ds-steer-notice button`，
外加同处滚动容器内的 `.ds-team-tabs button` / `.ds-team-btn` / `.ds-sec-link`。

## 7. 验收命令与结果

```bash
rg -c "font-size: [0-9]" apps/desktop/src/components/team/team.css   # 0（无输出，exit 1）
rg -c "ds-font-mono"       apps/desktop/src/components/team/team.css   # 0
```

剩余的非令牌值只有：`border-radius: 50%`（6 处真圆点）与
`border-radius: 2px 2px 0 0`（2 处 tab 下划线），已在 §3 记录为有意保留。

## 8. 已知的可见变化

- 9 / 9.5px 文案 +1px 左右，10.5 / 11.5 / 12px 文案 ±0.5px（见 §1）；
- 3px / 4px 小圆角统一为 6px（标签、wave 徽章、日志 detail 块）；
- KPI 大数字行高 20px → 23.4px，磁贴高度约 +3px；
- 卡片多一层 1px 极浅阴影（light: rgba 4%）。

均属令牌收敛的预期结果，未改结构、未改 DOM、未新增颜色。
