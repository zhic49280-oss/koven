# Koven 品牌与视觉规格 v2（深色工坊）

来源：`koven-ui-redesign-analysis.md` 第 7 节 + `apps/desktop/src/theme/tokens.css` 现有角色色板。
所有颜色由既有 hex 换算为 OKLch，未新造色相。

## 六枚核心令牌

| Token | OKLch | 来源 | 用途 |
|---|---|---|---|
| `--bg` | `oklch(16.8% 0.016 261.5)` | `#0b0f16` | 应用画布 |
| `--surface` | `oklch(20.4% 0.024 262.3)` | `#111722` | 面板、卡片 |
| `--fg` | `oklch(94.4% 0.015 257.2)` | `#e6edf7` | 主文字 |
| `--muted` | `oklch(67.3% 0.033 258.9)` | `#8a97ab` | 次要文字、元信息 |
| `--border` | `oklch(29.2% 0.030 260.5)` | `#232c3b` | 分隔、输入框 |
| `--accent` | `oklch(78.5% 0.133 181.9)` | `#2dd4bf` | 唯一强调色：主操作 + 实时状态 |

派生层：`--surface-2 oklch(23% .027 262.5)`、`--surface-3 oklch(26.5% .03 262)`、
`--accent-ink oklch(21% .04 195)`、`--accent-soft oklch(30% .05 190)`。

角色色（身份编码，不做大面积底色）：architect `oklch(66.6% .157 58.3)`、
researcher `oklch(70% .14 242)`、frontend `oklch(70% .19 0.6)`、backend `oklch(70.9% .159 293.5)`、
security `oklch(77.3% .153 163.2)`、docs `oklch(71.4% .143 254.6)`、verifier `oklch(71.1% .166 22.2)`。

## 字体

- Display：`"Space Grotesk"`（拉丁）+ `"Microsoft YaHei"` 兜底；用于品牌、数字、标题。
- Body：`"IBM Plex Sans"` + `"Microsoft YaHei"`；13–14.5px，行高 1.6–1.75。
- Mono：`"JetBrains Mono"`；任务号、路径、命令、计数。
- 字体文件本地化在 `assets/fonts/`（42 个 woff2），无外链。

## 五条观察到的规则

1. 深底 + 单 teal 强调：teal 每屏最多两处（主 CTA、运行中状态点），其余靠层级与角色色区分。
2. 角色色只出现在细边、头像环、时间线节点、看板标签；不允许做卡片大面积底色。
3. 面板 14 / 卡片 12 / 控件 8 / 徽章 6，四档圆角各司其职，不再全站 10px。
4. 信息分层靠「底色提亮 + 1px 描边」而不是阴影；阴影只用于浮层与抽屉。
5. 唯一签名动效：交接线——2px 角色色从发起者流向接收者，420ms；其余状态 120ms 淡入。

一句话概括：墨蓝工坊底色上，用一条 teal 电流和一个有面孔的团队，把「工作正在发生」讲清楚。
