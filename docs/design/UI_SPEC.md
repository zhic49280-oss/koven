# UI_SPEC — 工作台密度与层次规范（P4-04b）

> 视觉基准：`docs/design/od/views/od-01.html`（1440×900）+ `docs/design/od/tokens.css`。
> 一句话：**这是工具界面，不是网页。** od-01 靠 9–11px 元信息、8–10px 卡片内边距和
> 三层信息把同样内容压进一屏；网页式 13–14px 正文 + 20px 留白会让界面显得空、层次少。

令牌实现：`apps/desktop/src/theme/scale.css`（`--fs-*` / `--sp-*` / `--card-*` / `--st-*`）。
门禁脚本：`scripts/check_ui_density.py`（§6）。

---

## §1 字号阶梯（只有这些档位）

| 令牌 | 值 | 用途 | 禁止 |
| --- | --- | --- | --- |
| `--fs-9` | 9px | 序号 `#12`、极微状态字 | 正文 |
| `--fs-10` | 10px | 元信息行、分区 eyebrow（大写）、等宽计数 | 正文 |
| `--fs-11` | 11px | 单行 chip、按钮小字、工具统计行 | 长句 |
| `--fs-12` | 12px | 卡片标题（会话/项目）、按钮 | 正文段落 |
| `--fs-13` | 13px | 正文（对话内容、描述、输入框） | 大段标题 |
| `--fs-14` | 14px | markdown 内 h1–h4、正文强调 | 列表项 |
| `--fs-15` | 15px | 引导步骤标题 | 正文 |
| `--fs-18` | 18px | 引导主标题 | 列表 |
| `--fs-22` | 22px | 引导品牌字（全站唯一大字） | 任何面板标题 |

规则：

1. 组件 CSS 里的 `font-size` **必须是** `var(--fs-*)`；裸 `px` 一律 FAIL（§6）。
2. 同一张卡片里相邻两层字号至少差一档（标题 12 / 元信息 10），否则层次读不出来。
3. 正文最大 13px：界面上不存在「网页正文 14–16px」。

## §2 间距阶梯

`--sp-1:2 · --sp-2:4 · --sp-3:6 · --sp-4:8 · --sp-5:10 · --sp-6:12 · --sp-7:14 · --sp-8:18 · --sp-9:24`

- 面板内边距：`--sp-5`（10px）左右、`--sp-4`（8px）上下，禁止 20px+。
- 列表卡之间：`--card-gap`（4px）；同一分区的卡片上下不再加大间距。
- 分区之间：`--sp-6`（12px）；`--sp-9`（24px）只允许出现在首次引导。

## §3 卡片

所有「一块内容」都必须有容器感：

```css
border: var(--card-border);
border-radius: var(--card-r);
background: var(--card-bg);
box-shadow: var(--card-shadow);
padding: var(--card-pad);        /* 8px 10px */
```

| 卡片 | 选择器 | padding |
| --- | --- | --- |
| 项目卡 | `.ds-project` | `--card-pad` |
| 会话卡 | `.ds-session-item` | `--card-pad` |
| 消息块 | `.ds-msg-body` | `--card-pad` |
| 工具调用折叠行 | `.ds-toolsum` | `--card-pad-sm` |
| 工具明细行 | `.ds-tool-card` | `--card-pad-sm` |
| 阶段结算块 | `.ds-wave-card` | `--card-pad` |
| 分区容器 | `.ds-section` | `--card-pad` |

卡片 padding ≥ 20px 记 WARN（§6）：那是网页留白，会把一屏压成半屏。

## §4 状态色（只许用令牌）

| 语义 | 令牌 | 用在哪 |
| --- | --- | --- |
| 进行中 | `--st-live` / `--st-live-soft` | 会话状态点、卡片左色条、健康条 |
| 待命 | `--st-idle` / `--st-idle-soft` | 默认状态点 |
| 受阻 | `--st-blocked` / `--st-blocked-soft` | 阻塞点、打回块、脏点 |
| 出错 | `--st-error` / `--st-error-soft` | 失败工具、错误横幅 |
| 待审 | `--st-review` / `--st-review-soft` | 评审中、记忆抽屉 |
| 完成 | `--st-done` / `--st-done-soft` | 已完成会话、阶段结算 |

**零硬编码 hex**：组件里出现 `#rgb` / `#rrggbb` 即违规；也不许自己 `color-mix` 出新色相，
只允许用它做透明度派生（如 `color-mix(in oklab, var(--st-blocked) 20%, transparent)`）。

## §5 三个必须有信息层

每张卡至少三层，缺一层就算「空」：

1. **标题层**（`--fs-12`，600）：项目名 / 会话名 / 消息角色 / 阶段名。
2. **元信息层**（`--fs-10`，等宽，`--ds-text-muted`）：`分支 · 计数 · 时间`。
   - 项目卡：`feat/ui · 3 个对话 · 2h ago`
   - 会话卡：`wt: swarm/s1f8 · 工作中 · 2m ago`
   - 消息块：`architect · #12 · 21:34`
   - **计数必须来自真实字段**；没有就是没有，不补 0、不造数字。
3. **动作/统计层**：工具调用折叠行、阶段结算三栏、Fork 入口。

### 5.1 工具调用折叠行

一条消息一轮的工具调用收敛成一行统计，点击展开明细：

```
⚙  读 6 · 写 3 · 跑 2 · 2m18s                     ›
```

- 计数由 `tool_calls_json[].name` 真实归类：读（read_file/list_dir/git_inspect）、
  写（write_file/edit_file/delete_file）、跑（run_command）、查（search_code/web_search/web_fetch）、
  其他。**计数为 0 的类别不出现。**
- 时长只在数据里真有 `duration_ms` 或 `started_at`/`finished_at` 时显示，否则整段省略。
- 展开后每条明细仍是小卡（`--card-pad-sm`），JSON 原样展示，绝不 `[object Object]`。

### 5.2 分区 eyebrow

分区标题固定 10px、大写（中文不加粗英文也不加粗）、`letter-spacing: .9px` + 计数徽章：
`项目 2` / `对话 3` / `最近动态`。

## §6 门禁：`scripts/check_ui_density.py`

| 规则 | 级别 | 说明 |
| --- | --- | --- |
| 组件 CSS 出现裸 `font-size: <n>px` | **FAIL** | 必须 `var(--fs-*)`（`theme/scale.css` 的令牌定义除外） |
| 卡片选择器 padding 任一分量 ≥ 20px | WARN | 网页式留白 |
| 统计并打印 | 信息 | 字号种类数 / 卡片数 / 状态色令牌使用数 |

扫描范围：`apps/desktop/src/index.css` 与 `apps/desktop/src/components/**` 下的组件 CSS。
**排除** `components/team/**`（另一张卡在改）与 `theme/*.css`（令牌事实源）。

```bash
backend/.venv/Scripts/python.exe scripts/check_ui_density.py
```

退出码：0 = 无 FAIL（WARN 允许）；1 = 有 FAIL。
