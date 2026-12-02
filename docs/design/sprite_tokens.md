# Dev Swarm Desktop — 7 角色像素矢量精灵与语义动效规范（P0-01）

> 文档编号：`sprite_tokens.md`　|　上游：`05_master_implementation_plan.md` P0-01、`03_desktop_ui_ux_design.md` §2.4 / §4.1　|　下游：`P4-03` 前端 `spriteData.ts` / `RoleAvatar.tsx`
>
> 唯一数据源：`docs/design/sprite_preview/sprite_data.js`；样式：`preview.css`；机读门禁：`scripts/check_sprite_contrast.py` → `docs/design/sprite_contrast_report.json`。
> 本文所有色值、对比度、色相角、rect 坐标均由脚本从上述文件实测生成，禁止手工改写数值。

---

## 0. 交付清单与验证入口

| 交付物 | 路径 | 说明 |
|---|---|---|
| 规范文档 | `docs/design/sprite_tokens.md` | 本文 |
| 数据源 | `docs/design/sprite_preview/sprite_data.js` | `ROLE_CATALOG` / `SPRITE_BODIES` / `SPRITE_BODIES_COMPACT` / `COMPACT_META` / `ACTIVITY_KEYFRAMES` / `ACTIVITY_OVERLAYS` / `THEME_TOKENS` / `HUE_RULES` |
| 24px compact 几何 | `sprite_data.js` → `SPRITE_BODIES_COMPACT` + `COMPACT_META` + `bodyFor()` | 24px 专用重绘几何：每块 ≥ 2×2 单位、3–6 个色层、rect 数 ≤ 标准 60%、标志物 bbox ≥ 25% |
| 预览页 | `docs/design/sprite_preview/index.html` | Light + Dark 双区块，8 精灵 × 24/32/48（24px 走 compact + `data-compact="true"`）+ 24px 标准/compact 对比区 + 8 态动效行 |
| 样式 | `docs/design/sprite_preview/preview.css` | `--ds-*` token、`--role-*` 身份 token（与 `ROLE_CATALOG` 逐值对齐）、8 套 `@keyframes`、reduced-motion 降级 |
| 门禁 | `scripts/check_sprite_contrast.py` | 纯 stdlib，正则/纯文本解析，不执行 JS |
| 实测报告 | `docs/design/sprite_contrast_report.json` | 门禁机读结果 |

```bash
# 对比度 + 色相 + compact 几何门禁（失败退出码 1，成功 0）
python scripts/check_sprite_contrast.py

# 静态预览（file:// 直接打开即可，无构建、无外部依赖）
start docs/design/sprite_preview/index.html
```

当前实测：**780 项检查全部通过，退出码 0**。色相一律**由 hex 实算**（`hex_to_hue()`，HSV，保留 1 位小数）：主色相由 `accent` 实算，`ROLE_CATALOG.hue` 只是缓存标签且必须与实算值相差 ≤ 0.6°；`HUE_RULES.exceptions` **机制已移除**，21 对主色全部 ≥ 20°，任何例外直接判失败。**壳体色相**同样由 `silhouette` hex 实算：`|壳体 − accent| ≤ 12°`，且 light / dark 两组各自 7 个壳体两两 `≥ 15°`（P0-01.4）。

---

## 1. 为什么必须「双极性双墨色」（Two-Ink）而不是单一深色壳体

旧版精灵统一使用 `#1e293b` 深石板壳体 + 亮 accent 冠饰。该方案在浅色画布成立，但在深色画布 `#0b0f16` 上壳体对比度仅约 `1.25:1`，剪影直接消失。

这不是选色不够好，而是**数学上不可能**用单一填充色同时满足两块画布：

| 量 | 值 |
|---|---|
| 浅色画布 `#f2f5f9` 相对亮度 L | `0.9102` |
| 深色画布 `#0b0f16` 相对亮度 L | `0.0047` |
| 两块画布之间的最大可达对比比 | `17.55:1` |
| 同时 ≥ 4.5:1 所需的最小画布间对比比 | `4.5 × 4.5 = 20.25:1` |

因为 `17.55 < 20.25`，**不存在**任何一个 sRGB 颜色能同时对两种画布达到 4.5:1。
因此规范强制采用「同一份几何、两套极性墨色」：

| 画布 | 壳体（silhouette） | 冠饰（decor） | 细节（detail） | 高光（glint） | 观感 |
|---|---|---|---|---|---|
| Light | 深色角色调壳体（L ≈ 0.010–0.030，带角色色偏） | 亮色 accentSoft（400 档） | 近白细线 | 近黑瞳孔 | 正极印刷 |
| Dark | 亮色角色调壳体（L ≈ 0.51–0.75，带角色色偏） | 深色 accentDeep（700/800 档） | 近黑细线 | 近白瞳孔 | 负极印刷 |

实现方式：`SPRITE_BODIES` 里所有 rect 只引用 `fill="var(--sp-*)"`，主题层只需替换 7 个变量即可整体反相——**一份几何，两种极性，零重复代码**。因此 `P4-03` 的 React 组件只需传 `theme`，不需要维护两套 SVG。

---

## 2. 角色色表（Light / Dark 两套实测 hex）

`accent` / `accentSoft` / `accentDeep` 严格取自 05 文档第 4 项（backend 已从旧版 `#4f46e5` 改为 `#6d28d9`）。**`frontend` 已由用户拍板从 `#e11d48`/`#fb7185` 改为 `#db2777`/`#f472b6`**（P0-01.2）——05 文档为只读基线，仍写着旧值，本文件的色表以用户决定为准；`shell` / `decor` / `decor2` / `detail` / `glint` 为渲染层推导值，`frontend` 的极性墨色已按新主色同族重推（hue 333.3°）。

**P0-01.4（用户拍板选项 A）**：7 个角色壳体不再是同一块深石板，而是各自被拉到 `accent` 的色相族里（`|壳体色相 − accent 色相| ≤ 12°`），并保证同一主题组内 7 个壳体两两 `≥ 15°`。色相列与色相差列全部由 `silhouette` hex 实算（HSV），门禁不允许手写字段。`all` 是聚合徽章，不参与 7 壳体色相门禁。

### 2.1 身份三色（全应用通用：徽章、边框、图表、文字）

| 角色 | 中文 | 色名 | accent | accentSoft | accentDeep |
|---|---|---|---|---|---|
| `architect` | 总控 | 帝王琥珀金 | `#d97706` | `#fbbf24` | `#78350f` |
| `researcher` | 侦察 | 冰川青蓝 | `#0284c7` | `#38bdf8` | `#0c4a6e` |
| `frontend` | 前端 | 霓虹洋红粉 | `#db2777` | `#f472b6` | `#9f1239` |
| `backend` | 后端 | 深邃电光紫 | `#6d28d9` | `#a78bfa` | `#4c1d95` |
| `security` | 安全 | 翡翠碧绿 | `#059669` | `#34d399` | `#064e3b` |
| `docs` | 文档 | 皇家钴蓝 | `#2563eb` | `#60a5fa` | `#1e3a8a` |
| `verifier` | 验收 | 警示猩红 | `#dc2626` | `#f87171` | `#7f1d1d` |
| `all` | 全部 | 工程青绿聚合徽章 | `#0f766e` | `#5eead4` | `#134e4a` |

### 2.2 精灵渲染 token（7 个 `--sp-*` 变量）

| 角色 | 主题 | silhouette<br>`--sp-shell` | 壳体色相<br>（HSV，hex 实算） | 与 accent 色相差 | decor<br>`--sp-decor` | decor2<br>`--sp-decor2` | deep<br>`--sp-deep` | edge<br>`--sp-edge` | detail<br>`--sp-detail` | glint<br>`--sp-glint` |
|---|---|---|---|---|---|---|---|---|---|---|
| `architect` | light | `#402404` | 32.0° | 0.1° | `#fbbf24` | `#2dd4bf` | `#140e04` | `#856415` | `#f8fafc` | `#0b1220` |
| `architect` | dark | `#f7d49a` | 37.4° | 5.3° | `#78350f` | `#134e4a` | `#e5cfa9` | `#b78b58` | `#0b1220` | `#f8fafc` |
| `researcher` | light | `#06303f` | 195.8° | 4.6° | `#38bdf8` | `#f59e0b` | `#060e15` | `#1f6384` | `#f8fafc` | `#0b1220` |
| `researcher` | dark | `#a6dcf7` | 200.0° | 0.4° | `#0c4a6e` | `#92400e` | `#c5dae9` | `#729cb7` | `#0b1220` | `#f8fafc` |
| `frontend` | light | `#3d0920` | 333.5° | 0.2° | `#f472b6` | `#38bdf8` | `#150409` | `#863863` | `#f8fafc` | `#0b1220` |
| `frontend` | dark | `#f7bcd3` | 336.6° | 3.3° | `#9f1239` | `#075985` | `#e7c6d3` | `#c775a2` | `#0b1220` | `#f8fafc` |
| `backend` | light | `#240d40` | 267.1° | 3.7° | `#a78bfa` | `#34d399` | `#0d0819` | `#58478a` | `#f8fafc` | `#0b1220` |
| `backend` | dark | `#ceb0ff` | 262.8° | 0.6° | `#4c1d95` | `#065f46` | `#cfc8e6` | `#937bc2` | `#0b1220` | `#f8fafc` |
| `security` | light | `#06382a` | 163.2° | 1.8° | `#34d399` | `#fbbf24` | `#03120d` | `#1b7152` | `#f8fafc` | `#0b1220` |
| `security` | dark | `#a7f0d3` | 156.2° | 5.2° | `#064e3b` | `#78350f` | `#c0dcd3` | `#6b9f91` | `#0b1220` | `#f8fafc` |
| `docs` | light | `#0a1c4e` | 224.1° | 2.9° | `#60a5fa` | `#fbbf24` | `#060c1c` | `#31568d` | `#f8fafc` | `#0b1220` |
| `docs` | dark | `#b8c9f7` | 223.8° | 2.6° | `#1e3a8a` | `#78350f` | `#c7d3ea` | `#7a90c2` | `#0b1220` | `#f8fafc` |
| `verifier` | light | `#3d0a0a` | 0.0° | 0.0° | `#f87171` | `#34d399` | `#150606` | `#843838` | `#f8fafc` | `#0b1220` |
| `verifier` | dark | `#f7b3b3` | 0.0° | 0.0° | `#7f1d1d` | `#065f46` | `#e5c6c6` | `#ba7979` | `#0b1220` | `#f8fafc` |
| `all` | light | `#111a26` | —（聚合） | — | `#2dd4bf` | `#5eead4` | `#090e15` | `#347874` | `#f8fafc` | `#0b1220` |
| `all` | dark | `#b9c6d6` | —（聚合） | — | `#0f766e` | `#134e4a` | `#cfd8e3` | `#7f9ca5` | `#0b1220` | `#f8fafc` |

语义：

- `--sp-shell`：主体剪影壳体，唯一承担「轮廓对画布 ≥ 4.5:1」的填充；色相按角色着色（P0-01.4），由 `index.html` 逐角色/逐主题注入，`preview.css` 不再硬编码任何壳体 hex（回退值是 `currentColor`，门禁禁止 `--sp-shell: #xxxxxx`）。
- `--sp-deep`：内凹面板 / 阴影（目镜、胸甲、机架面板、印台）。
- `--sp-edge`：斜角段与描边（画笔笔杆、折角、目镜外环、机翼尖端）。
- `--sp-decor`：主强调色标记（眼睛、宝石、齿轮齿、锁体、印台对勾之外的标记）。
- `--sp-decor2`：次强调色（喙、机架灯、火漆、对勾、折角翻片），用于语义点缀。
- `--sp-detail`：与壳体反相的高反差细线（终端扫描线、卷筒高光、齿轮轮毂）。
- `--sp-glint`：与 `decor` 反相的瞳孔 / 锁孔高光。

`all` 是聚合徽章而非角色档案，其 `accent`（`#0f766e` / `#5eead4`）取主题工程青绿，不参与 §7 的 7 角色色相分离计算；7 个角色色以 2×2 站点形式出现在徽章上。

---

## 3. 剪影标志物（Silhouette Signatures）

辨识度设计原则：**先在外轮廓上取胜，再谈内部细节**。每枚精灵必须满足：

1. 去掉所有内部细节后，仅凭外轮廓仍能区分 7 个角色；
2. 每个角色有一组明确的外向标志物（伸出主体轮廓之外），且互不重复；
3. 主色块厚度 ≥ 4 网格单位，保证 24px 下仍有 ≥ 3px 的实心面积。

| 角色 | 色名 | 剪影签名 | 外向标志物 | 辨识要点 |
|---|---|---|---|---|
| `architect` | 帝王琥珀金 | 高耸三尖王冠 + 指挥权杖 | 王冠三尖（y1..5 越出头部）+ 右侧权杖（x27..28，y6..27 贯穿到底） | 三尖王冠压顶、右手竖持权杖到底，肩线最宽，剪影呈「冠 + 杖」非对称轮廓。 |
| `researcher` | 冰川青蓝 | 雷达猫头鹰 | 双侧机翼（x3..5 / x26..28）+ 头顶雷达横杆（x10..20，y1..2） | 双侧展开的翼状耳簇 + 头顶雷达天线横杆 + 两枚同心圆环目镜，剪影呈「展翼」横向轮廓。 |
| `frontend` | 霓虹洋红粉 | 棱镜调色盘 + 斜角画笔 | 右上 45° 画笔（x21..27 越出调色盘轮廓） | 左下圆角调色盘块 + 右上 45° 斜插画笔，剪影呈「团块 + 斜棒」组合。24px 见 §3.1。 |
| `backend` | 深邃电光紫 | 咬合双齿轮 + 机架灯 | 左侧机架塔（x2..7，y6..22）+ 四向齿轮齿（越出八边形主体） | 左侧细高机架塔 + 中部大齿轮 + 右下小齿轮，剪影呈「塔 + 双齿」三段起伏。 |
| `security` | 翡翠碧绿 | 菱形护盾 + 锁芯 | 盾尾尖（y29..31 收成 4 单位宽） | 上下收尖的菱形护盾外框 + 中央挂锁徽记，剪影为唯一「纵向菱形」轮廓。 |
| `docs` | 皇家钴蓝 | 羽毛笔 + 折角卷轴 | 卷筒（比纸面左右各宽 1 单位）+ 羽毛笔羽枝（x19..26） | 左侧卷轴纸面 + 底端加宽卷筒 + 右上折角与斜插羽毛笔，剪影「下宽上窄」。 |
| `verifier` | 警示猩红 | 红外目镜 + 对勾印章 | 左右侧绑带（x1..3 / x27..29） | 顶部横贯全宽的战术目镜带 + 两侧绑带 + 底部印台对勾，剪影「T 形头 + 方形印」。 |
| `all` | 工程青绿聚合徽章 | 星座徽章（7 站点环绕 + 中心枢纽） | 7 枚角色站点（环绕中心枢纽之外的轨道上） | 中心方形枢纽 + 七个角色色站点沿轨道环绕，用于 All / @all 过滤与广播。 |

`all`（All Constellation Crest）：中心方形枢纽 + 7 枚角色色站点沿轨道环绕，站点的 4×4 深色底座承担对比度、内部 2×2 角色色只做身份提示，因此两种主题下都不会因亮色点而对画布失去对比。

### 3.1 24px compact 标志物（`SPRITE_BODIES_COMPACT` + `COMPACT_META`）

24px 下 1 网格单位 = 0.75px，标准几何的 1 单位点缀必然消失，因此 7 个角色各有一份**重绘**的小尺寸几何（不是缩放）。标志物用 `<rect ... data-sig="<part>">` 显式分组，`COMPACT_META.signatureParts` 声明哪些 part 属于「一眼辨识」标志，门禁据此算出**紧凑 bbox**（tight bbox，不是手写估计值），并把它与 `COMPACT_META.signatureBBox` 逐字段比对，防止悄悄缩小。

| 角色 | 标志物 part（`data-sig`） | tight bbox `x,y,w,h` | 占 32×32 面积 | 24px 下的读法 |
|---|---|---|---|---|
| `frontend` | `dots` + `brush` | `6,3,26,17` | 43.2% | 大调色盘 + 3 枚 **4×4** 颜料点 + **5×5 阶梯斜杖笔**（45°，压住盘沿） |
| `backend` | `gear-big` + `gear-small` + `rack-light` | `2,1,29,30` | 85.0% | **12×12 大齿轮**（4×4 四向齿 + 6×6 内凹轮毂）+ **8×8 小齿轮**（3×3 四向齿，齿顶与大齿轮下齿咬合）+ **4×4 机架灯** |
| `architect` | `crown` + `scepter` | `6,0,25,28` | 68.4% | 三尖王冠（4×3 尖齿）+ 3 单位宽权杖贯穿到底 + 5×5 宝球 |
| `researcher` | `radar` + `eyes` + `wings` | `2,2,28,22` | 60.2% | 9×3 雷达横杆 + 两枚 6×6 目镜 + 3×10 双侧机翼 |
| `security` | `shield` + `lock` | `5,2,22,28` | 60.2% | 五段收尖菱形盾 + 8×6 锁体（4×3 锁梁） |
| `docs` | `scroll` + `fold` + `seal` | `3,3,24,26` | 60.9% | 20×24 纸面 + 24×5 下宽卷筒 + 5×5 折角 + 5×5 火漆 |
| `verifier` | `goggles` + `eyes` + `stamp` + `check` | `2,6,28,24` | 65.6% | 28×10 全宽目镜带 + 两枚 8×4 红外目 + 22×10 印台 + 两段式对勾 |

`all` 不提供 compact：它需要在轨道上放 7 个身份 hex，超过「3–6 个色层」预算，且它是过滤页签徽章而非角色头像，24px 直接回退标准几何（`bodyFor()` 的 fallback 分支，门禁对此有专门断言）。

---

## 4. 32×32 几何网格规范

### 4.1 硬性约束（门禁逐条校验）

| 约束 | 规则 | 门禁行为 |
|---|---|---|
| 坐标系 | `viewBox="0 0 32 32"`，原点左上 | `index.html` / 组件必须一致 |
| 图元 | 仅 `<rect>`，`x/y/width/height` 全为整数 | 非整数直接判失败 |
| 边界 | `0 ≤ x`、`0 ≤ y`、`x+w ≤ 32`、`y+h ≤ 32` | 越界直接判失败 |
| 渲染 | `shape-rendering="crispEdges"` | 页面/组件必须声明 |
| 填充 | 仅 `var(--sp-*)`（`all` 的站点色为 7 个身份 hex） | 未知 token 判失败 |
| 禁用 | `stroke`、`filter`、`rx`、`<path>`、`<circle>`、渐变、模糊 | 代码评审 + 门禁 token 白名单 |
| 数量 | 单枚 ≥ 12 个 rect（实测 8 枚共 185 个） | 少于 12 判失败 |
| 24px 专用几何 | 7 个非聚合角色各有 `SPRITE_BODIES_COMPACT`，与标准几何并存 | 缺任一角色判失败 |
| 24px 图元下限 | compact 每个 rect 的 width、height 均 ≥ **2** 单位 | 出现 1 单位碎块判失败 |
| 24px 色层 | compact 只用 3–6 个填充色层（一个大块 = 一个色层） | 少 3 或多 6 判失败 |
| 24px 简化率 | compact rect 数 ≤ 标准几何的 **60%** | 超标判失败（直接复制标准几何会被抓） |
| 24px 标志物 | `data-sig` 分组的 tight bbox ≥ 32×32 的 **25%**，且与 `COMPACT_META.signatureBBox` 完全一致 | 低于 25% 或声明值与实测不符判失败 |

### 4.2 分组与绘制顺序

绘制顺序固定为 `shell → deep → edge → decor → decor2 → detail → glint`，即「先壳体、再凹陷、再描边、后标记、最后高光」，保证小的反相细节永远压在大色块之上。

| 角色 | shell | deep | edge | decor | decor2 | detail | glint | 合计 |
|---|---|---|---|---|---|---|---|---|
| `architect` | 9 | 6 | 0 | 10 | 5 | 2 | 3 | 35 |
| `researcher` | 7 | 3 | 2 | 5 | 3 | 1 | 2 | 23 |
| `frontend` | 5 | 3 | 3 | 5 | 2 | 1 | 1 | 20 |
| `backend` | 7 | 3 | 0 | 9 | 1 | 2 | 0 | 22 |
| `security` | 7 | 4 | 0 | 4 | 3 | 1 | 1 | 20 |
| `docs` | 4 | 4 | 4 | 2 | 6 | 2 | 0 | 22 |
| `verifier` | 6 | 5 | 0 | 2 | 4 | 2 | 2 | 21 |
| `all` | 8 | 1 | 4 | 1 | 0 | 0 | 8 | 22 |

### 4.3 每人关键 rect 分组（坐标 = `x,y,w,h`，与 `SPRITE_BODIES` 逐字一致）

#### `architect` — 总控

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 王冠底带 | `7,6,18,3` | `shell` |
| 中尖冠齿 | `14,1,4,5` | `shell` |
| 左/右冠齿 | `8,2,3,4` | `shell` |
| 冠齿宝石尖 | `14,1,4,1` | `decor` |
| 面部壳体 | `9,9,14,7` | `shell` |
| 眼窗 | `11,11,3,3` | `decor` |
| 肩甲横梁 | `5,18,22,8` | `shell` |
| 胸甲徽记 | `14,20,4,3` | `decor` |
| 权杖杆 | `27,6,2,22` | `shell` |
| 权杖宝球 | `26,3,4,4` | `decor` |
| 权杖十字横杆 | `24,6,8,1` | `decor2` |

#### `researcher` — 侦察

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 雷达天线横杆 | `10,1,11,2` | `decor` |
| 天线桅杆 | `15,0,2,5` | `shell` |
| 双耳簇 | `7,4,3,3` | `shell` |
| 头部壳体 | `6,6,20,13` | `shell` |
| 面盘内凹 | `8,7,16,10` | `deep` |
| 左/右翼 | `3,12,3,10` | `shell` |
| 目镜外环 | `8,9,6,6` | `edge` |
| 目镜核心 | `9,10,4,4` | `decor` |
| 喙 | `15,15,2,2` | `decor2` |
| 躯干 | `10,18,12,8` | `shell` |

#### `frontend` — 前端

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 调色盘顶层 | `7,9,17,2` | `shell` |
| 调色盘主块 | `5,11,20,10` | `shell` |
| 调色盘底托 | `7,21,16,3` | `shell` |
| 盘面内凹 | `7,12,16,7` | `deep` |
| 颜料点 A | `8,13,3,3` | `decor` |
| 颜料点 B | `12,13,3,3` | `decor2` |
| 画笔握柄 | `24,2,4,3` | `shell` |
| 画笔笔杆 | `19,7,3,3` | `edge` |
| 画笔金属箍 | `15,13,3,3` | `detail` |
| 画笔笔锋 | `13,15,3,3` | `decor` |

#### `backend` — 后端

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 机架塔体 | `2,6,6,17` | `shell` |
| 机架面板 | `3,7,4,14` | `deep` |
| 机架灯 A | `3,8,2,2` | `decor` |
| 机架灯 B | `3,12,2,2` | `decor2` |
| 大齿轮八边形主体 | `8,8,10,6` | `shell` |
| 大齿轮齿 | `11,3,3,3` | `decor` |
| 大齿轮轮毂 | `12,10,3,3` | `detail` |
| 小齿轮主体 | `18,18,8,3` | `shell` |
| 小齿轮齿 | `22,14,2,2` | `decor` |

#### `security` — 安全

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 盾顶尖 | `15,2,2,3` | `shell` |
| 盾肩 | `8,7,16,5` | `shell` |
| 盾腰（最宽） | `5,12,22,8` | `shell` |
| 盾尖收敛 | `11,25,10,4` | `shell` |
| 盾尾尖 | `14,29,4,2` | `shell` |
| 盾面内凹 | `7,12,18,7` | `deep` |
| 锁梁 | `13,9,6,2` | `decor` |
| 锁体 | `12,13,8,6` | `decor` |
| 锁孔 | `15,14,2,3` | `glint` |
| 盾心宝石 | `15,4,2,2` | `decor2` |

#### `docs` — 文档

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 卷轴顶边 | `6,4,15,2` | `shell` |
| 折角斜切 | `6,6,13,2` | `shell` |
| 纸面 | `5,8,18,14` | `shell` |
| 卷筒（下宽） | `4,22,20,4` | `shell` |
| 折角翻片 | `19,3,4,2` | `decor2` |
| 羽毛笔羽枝 | `25,5,2,2` | `decor2` |
| 笔锋 / 墨迹 | `16,15,3,3` | `decor` |
| 火漆印 | `17,19,3,3` | `decor` |
| 正文行 1 | `8,10,9,2` | `deep` |
| 卷筒高光带 | `4,23,20,1` | `detail` |

#### `verifier` — 验收

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 目镜壳体（全宽） | `3,6,26,9` | `shell` |
| 侧绑带 | `1,8,3,6` | `shell` |
| 镜片内凹 | `5,8,22,5` | `deep` |
| 红外目 A | `7,9,6,3` | `decor` |
| 红外目 B | `19,9,6,3` | `decor` |
| 下颚壳体 | `9,15,14,4` | `shell` |
| 印台壳体 | `6,21,20,10` | `shell` |
| 印台内凹 | `8,23,16,5` | `deep` |
| 对勾上臂 | `18,22,4,3` | `decor2` |
| 对勾折点 | `12,27,4,2` | `decor2` |

#### `all` — 全部

| 部件 | rect `x,y,w,h` | 组 |
|---|---|---|
| 中心枢纽 | `11,11,11,11` | `shell` |
| 枢纽内凹 | `13,13,7,7` | `deep` |
| 枢纽青绿核心 | `14,14,5,5` | `decor` |
| 角色站点（7 枚 4×4） | `14,3,4,4` | `shell` |
| architect 站点色 | `15,4,2,2` | `角色身份 hex` |
| researcher 站点色 | `23,9,2,2` | `角色身份 hex` |
| frontend 站点色 | `26,18,2,2` | `角色身份 hex` |
| backend 站点色 | `20,26,2,2` | `角色身份 hex` |
| security 站点色 | `10,26,2,2` | `角色身份 hex` |
| docs 站点色 | `4,18,2,2` | `角色身份 hex` |
| verifier 站点色 | `6,9,2,2` | `角色身份 hex` |

### 4.4 24px compact 几何实测（`SPRITE_BODIES_COMPACT`）

数字全部来自 `python scripts/check_sprite_contrast.py` 的 `compact_geometry` 段，`keep` = compact rect 数 / 标准 rect 数（阈值 ≤ 60%）。

| 角色 | 标准 rect | compact rect | keep | 色层 | 最小块 | 主导层 | 标志物 bbox | 面积占比 |
|---|---|---|---|---|---|---|---|---|
| `architect` | 35 | 13 | 37.1% | 3 | 3×2 | shell | 25×28 | 68.4% |
| `researcher` | 23 | 10 | 43.5% | 4 | 3×3 | shell | 28×22 | 60.2% |
| `frontend` | 20 | **10** | **50.0%** | 4 | 4×3 | shell | 26×17 | **43.2%** |
| `backend` | 22 | **13** | **59.1%** | 4 | 3×3 | shell | 29×30 | **85.0%** |
| `security` | 20 | 9 | 45.0% | 4 | 4×3 | shell | 22×28 | 60.2% |
| `docs` | 22 | 7 | 31.8% | 4 | 5×3 | shell | 24×26 | 60.9% |
| `verifier` | 21 | 10 | 47.6% | 4 | 2×3 | shell | 28×24 | 65.6% |
| `all` | 22 | — | — | — | — | — | — | 回退标准几何 |

要点：

1. **没有 1 单位碎块**：compact 全体 rect 的 width/height 最小值为 2（`verifier` 的 2×3 是唯一 2 宽块），标准几何里的 1×1 瞳孔、1 单位描边全部删除；
2. **主导层永远是 shell**：24px 下承担「轮廓对画布 ≥ 4.5:1」的必须是壳体，门禁按面积算出主导色层并断言它就是 shell；
3. **`backend` 的 59.1% 是上限贴线**：13/22 恰好低于 60%，任何再加一块的改动都会立刻被门禁打回，这是刻意的防回退设计。

---

## 5. 8 种 `activity_kind` → 微动效映射

`activity_kind` 由后端 `tool.started` / `llm.delta` / `card.updated` 的 `payload.activity_kind` 显式携带（见 `P0-06` 冻结枚举），前端**只消费、不猜测**。`state` 是旧的 4 态视觉语义，二者映射如下。

| activity_kind | 语义 | 后端触发 | 动效名 | `@keyframes` | 时长 | 缓动 | 叠层元素 | 降级类 |
|---|---|---|---|---|---|---|---|---|
| `reading` | 扫读光束 | `read_file` / `list_dir` / `git_inspect` | scan-beam sweep | `ds-act-reading` | `2.4s` | `ease-in-out` | `.sp-beam` | `.sp-beam--static` |
| `writing` | 笔触脉冲 | `write_file` / `edit_file` / `delete_file` | nib pulse | `ds-act-writing` | `1.2s` | `cubic-bezier(.4,0,.6,1)` | `.sp-nib` | `.sp-nib--static` |
| `running_cmd` | 终端光标闪烁 | `run_command` / Playwright / MCP 执行 | cursor blink + scanline | `ds-act-cmd-cursor` | `1s` | `steps(1,end)` | `.sp-cursor` | `.sp-cursor--static` |
| `searching` | 雷达同心波纹 | `search_code` / `web_search` / `web_fetch` | concentric radar rings | `ds-act-radar` | `2s` | `cubic-bezier(.2,.8,.3,1)` | `.sp-radar` | `.sp-radar--static` |
| `thinking` | 呼吸脉冲 | `llm.delta` 流式思考 | breathing halo | `ds-act-breath` | `2.6s` | `ease-in-out` | `.sp-breath` | `.sp-breath--static` |
| `blocked` | 琥珀告警轻抖 | 卡片 `blocked` / 工具 error / stale 拦截 | amber nudge + alert ring | `ds-act-blocked` | `0.9s` | `ease-in-out` | `.sp-alert` | `.sp-alert--static` |
| `idle` | zZ 漂浮 | 排队等待 / 0 任务待命 | zZ drift | `ds-act-zzz` | `3.2s` | `ease-in-out` | `.sp-zzz` | `.sp-zzz--static` |
| `done` | 青绿完成角标 | 卡片 `done` / Wave 结算 | corner badge pop | `ds-act-done-badge` | `0.5s` | `cubic-bezier(.2,.9,.3,1.4)` | `.sp-done` | `.sp-done--static` |

补充规则：

- **一次只跑一个态**：`data-activity` 单值，切换即整体替换叠层 DOM，避免两个动效互相盖住。
- **动效不改变几何**：所有动效只作用于叠层元素（`opacity` / `transform` / `translate`），SVG 本体不缩放、不旋转，保证任何时刻像素网格对齐。
- **旧 4 态兼容映射**：`working` → 由真实 `activity_kind` 取代（不再笼统显示 Working）；`idle` → `idle`；`blocked` → `blocked`；`done` → `done`。
- **`running_cmd` 双动画**：`ds-act-cmd-cursor`（`steps(1,end)` 硬切闪烁）+ `ds-act-cmd-scan`（1.8s 线性扫描线），模拟终端光标与输出滚动。

### 5.1 降级态（`prefers-reduced-motion: reduce`）

`preview.css` 的降级块对全部 8 态给出**静态终态**（不是简单隐藏），确保无动效时语义仍可读：

| activity_kind | 降级表现为 |
|---|---|
| `reading` | 光束静态停在容器左侧约 30% 处（`translateX(190%)`，`opacity 0.55`） |
| `writing` | 笔尖常亮、`scale(1)` |
| `running_cmd` | 光标常亮 + 扫描线固定在 `translateY(14px)`（`opacity 0.5`） |
| `searching` | 两圈雷达环静态停在 1.06× / 1.28×（`0.55` / `0.28` 透明度） |
| `thinking` | 光晕静态 `opacity 0.30` |
| `blocked` | 琥珀框常亮 `opacity 0.90`，取消抖动 |
| `idle` | `zZ` 静态停在原位（`opacity 0.85`） |
| `done` | 青绿角标静态常显 `scale(1)` |

浏览器实测（Chrome DevTools 协议 `Emulation.setEmulatedMedia` 注入 `prefers-reduced-motion: reduce`）：
8 行动效中所有元素与 `::before` 伪元素的 `animation-name` 全部为 `none`，叠层 `opacity` 均 > 0（可见），即「无动画但不丢信息」。预览页顶部的「模拟 prefers-reduced-motion 降级」按钮使用同一套静态终态，便于评审在任意系统设置下复现。

---

## 6. 尺寸适配规则（24 / 32 / 48）

三种尺寸**不再共用同一份几何**：24px 走专用 compact 几何，32/48 走标准几何。切换点只有一处——`SpriteData.bodyFor(roleId, size)` / `SpriteData.isCompact(roleId, size)`，预览页与将来的 `RoleAvatar.tsx` 都必须调它，不得自己判断尺寸。

| 尺寸 | 1 网格单位 | 几何 | 用途 | 保真策略 |
|---|---|---|---|---|
| `24×24` | 0.75 px | `SPRITE_BODIES_COMPACT`（`all` 回退标准） | `Board` 横向角色过滤轨、迷你计数徽章 | 只保留 **3–6 个大块**，每块 **≥ 2×2 单位**，标志物放大到 bbox ≥ 25%，1 单位点缀全部删除 |
| `32×32` | 1.00 px | `SPRITE_BODIES` | `Overview` 8 精灵阵列 / `Roster` 主视图 | 全保真，1 单位细节全部可见 |
| `48×48` | 1.50 px | `SPRITE_BODIES` | 设置页 7 档案卡、成员卡 36→48 放大 | 全保真，允许 `crispEdges` 的整数吸附 |

为什么不能继续缩放：24px 下 1 单位 = 0.75px，标准几何的 1×1 瞳孔、1 单位描边、2×2 指尖在缩小时被抗锯齿吃掉，`frontend` 的调色盘与画笔、`backend` 的双齿轮退化为不可分辨的团块（红队 WARN）。compact 的做法是**重画**：调色盘/齿轮这类标志物直接放大到 4×4–12×12 的大块，次要结构整层删掉。

实现约束：

1. 24px 与 32/48 是**两套几何**，既不是 `transform: scale()`，也不是同一 body 的等比缩放；
2. 页面/组件必须用 `data-compact="true|false"` 显式标记当前实际使用的几何（门禁校验该属性确实被发出，且 24px 单元格为 `true`）；
3. `bodyFor()` 的 `size === 24` 分支与 `SPRITE_BODIES_COMPACT` 引用被门禁逐字锁定，改坏即失败；
4. 缩放仍通过 `width`/`height` + `shape-rendering="crispEdges"`，不使用 `transform: scale()`（非整数缩放会触发重采样模糊）；
5. 组件 API 仅接受 `24 | 32 | 48`（`SPRITE_SIZES`），其它值走最近档；`image-rendering: pixelated` 仅用于位图兜底；
6. 24px 关键色约束（门禁逐项计算）：主导色层必须是 `shell` 且对两块画布 ≥ 4.5:1；每个标记色（`decor` / `decor2`）对其所在壳体 ≥ 3.0:1；`decor` 对画布的比值只作为信息项写入报告（400/700 档在浅色画布上数学上达不到 4.5:1，详见 §8.2）。

---

## 7. 色相分离表

### 7.1 7 个主色 hue 角（HSV，由 `accent` hex 实算）

> 门禁不再信任 `ROLE_CATALOG.hue` 里手写的数字：每一对间距都由 `hex_to_hue(accent)` 现算，手写值与实算值相差 > 0.6° 即判失败（防止「改色不改数」蒙混过关）。

| 角色 | accent | hue | 与顺时针邻居的间距 |
|---|---|---|---|
| `verifier` | `#dc2626` | 0.0° | 32.1° → `architect` |
| `architect` | `#d97706` | 32.1° | 129.3° → `security` |
| `security` | `#059669` | 161.4° | 39.0° → `researcher` |
| `researcher` | `#0284c7` | 200.4° | 20.8° → `docs` |
| `docs` | `#2563eb` | 221.2° | 42.2° → `backend` |
| `backend` | `#6d28d9` | 263.4° | 69.9° → `frontend` |
| `frontend` | `#db2777` | 333.3° | 26.7° → `verifier` |

### 7.2 全部 21 对间距（升序，前 8 对）

| 角色对 | 间距 | 判定 |
|---|---|---|
| `researcher` ↔ `docs` | 20.8° | PASS（全表最小，仍是硬门槛本身） |
| `frontend` ↔ `verifier` | 26.7° | PASS（改色前为 13.2° 例外） |
| `architect` ↔ `verifier` | 32.1° | PASS |
| `researcher` ↔ `security` | 39.0° | PASS |
| `backend` ↔ `docs` | 42.2° | PASS |
| `architect` ↔ `frontend` | 58.8° | PASS |
| `security` ↔ `docs` | 59.8° | PASS |
| `researcher` ↔ `backend` | 63.0° | PASS |

关键对：`frontend` ↔ `backend` **69.9°**（改色前 83.4°，仍远高于门槛），`frontend` ↔ `verifier` **26.7°**（改色前 13.2°）。最小间距 `20.8°`（`researcher` ↔ `docs`），**21 对全部 ≥ 20°，例外列表为空**。

### 7.3 例外机制：已移除（禁止登记）

`verifier` 固定为警示猩红 `#dc2626`（hue 0°），`frontend` 现已按用户拍板改为 `#db2777`（hue 333.3°），两者间距从 **13.2° → 26.7°**。原有的 13.2° 例外已删除，**例外机制本身也已移除**：留下可登记的通道等于留后门。

门禁规则（`HUE_RULES.exceptions` 只要有任意一条即失败）：

1. `exceptions` 非空 → `FAIL`，报错 `HUE_RULES.exceptions is not supported: 本项目要求 21 对全部 ≥20°，不允许例外`；
2. `HUE_RULES.minSeparationDeg` 低于 20 → `FAIL`（门槛本身不可下调）；
3. 门禁输出：`exceptions: none (forbidden by policy; all 21 pairs must clear 20 deg)`。

真正需要例外时只能**改颜色**（像 P0-01.2 把 `frontend` 换成 `#db2777` 那样），不能改规则。

改色带来的连锁影响（已全部同步）：`accent` `#db2777`、`accentSoft` `#f472b6`、`accentDeep` 维持 `#9f1239`；极性墨色 `shell` / `deep` / `edge` 按 333.3° 同族重推（`#270719`/`#d5b2c6`、`#150409`/`#e7c6d3`、`#863863`/`#c775a2`）；`all` 徽章上的 `frontend` 站点色同步为 `#f472b6`；`preview.css` 的 `--role-frontend*` 三个 token 与 `ROLE_CATALOG` 逐值对齐（门禁校验）。

---

### 7.4 壳体色相（P0-01.4，32px 阵列可仅凭颜色辨识）

> 背景：32px 阵列里旧壳体全是近黑石板（`#251a08` / `#0a1a26` / `#0a1633` …），色相虽有差异但彩度太低，肉眼仍读成同一块深石板。P0-01.4（用户拍板选项 A）把每个壳体拉进各自 `accent` 的色相族，并提高彩度/明度让色偏在 32px 可读。
>
> 门禁从 `silhouette.{light,dark}` hex 实算 HSV 色相（`hex_to_hue()`），**不读任何手写字段**：每个壳体须落在其 `accent` 的 ±12° 内；同一主题组内 21 对壳体间距须 ≥ 15°（light / dark 各算一组）。对比度门禁（§8）与冠饰 ≥ 3.0:1 同时生效——「拉开色偏」不能靠压低对比度换。

| 角色 | shell·light | 色相 | 与 accent 差 | shell·dark | 色相 | 与 accent 差 |
|---|---|---|---|---|---|---|
| `architect` | `#402404` | 32.0° | 0.1° | `#f7d49a` | 37.4° | 5.3° |
| `researcher` | `#06303f` | 195.8° | 4.6° | `#a6dcf7` | 200.0° | 0.4° |
| `frontend` | `#3d0920` | 333.5° | 0.2° | `#f7bcd3` | 336.6° | 3.3° |
| `backend` | `#240d40` | 267.1° | 3.7° | `#ceb0ff` | 262.8° | 0.6° |
| `security` | `#06382a` | 163.2° | 1.8° | `#a7f0d3` | 156.2° | 5.2° |
| `docs` | `#0a1c4e` | 224.1° | 2.9° | `#b8c9f7` | 223.8° | 2.6° |
| `verifier` | `#3d0a0a` | 0.0° | 0.0° | `#f7b3b3` | 0.0° | 0.0° |

最小间距：light **26.5°**（`frontend` ↔ `verifier`），dark **23.4°**（`frontend` ↔ `verifier`）；两组各 21 对全部 ≥ 15°。light 组壳体相对亮度 L ≈ 0.010–0.030，dark 组 ≈ 0.51–0.75，离 4.5:1 的亮度边界都很远，加色偏没有牺牲剪影可读性；冠饰对比最小值仍为 **4.13:1**（`backend` 的 `decor2`·dark，门槛 3.0）。

负向验证（`.tmp/neg-shell` 副本，均 `exit 1`）：

- `backend.silhouette.light = #f2f5f9`（与浅色画布同色）→ `[contrast] backend: silhouette.light vs canvas = 1.00:1 < 4.5` 且 `[shell-hue] backend.light: shell #f2f5f9 hue 214.3 deg is 49.1 deg from accent #6d28d9 (263.4 deg) > 12 deg`；
- `docs.silhouette.light = #05301f`（绿色，远离钴蓝色相）→ `[shell-hue] docs.light: shell #05301f hue 156.3 deg is 64.9 deg from accent #2563eb (221.2 deg) > 12 deg` 且 `[shell-hue] light: security (#06382a 163.2 deg) ~ docs (#05301f 156.3 deg) = 6.9 deg < 15 deg`。

---

## 8. 对比度实测表（WCAG 2.x）

标准：sRGB 相对亮度，`C = (L1 + 0.05) / (L2 + 0.05)`，阈值 4.5:1（轮廓）/ 3.0:1（冠饰与细线）。

| 角色 | 壳体·Light<br>vs `#f2f5f9` | 壳体·Dark<br>vs `#0b0f16` | 冠饰 L<br>vs 壳体 | 冠饰 D<br>vs 壳体 | 次色 L | 次色 D | 瞳孔 L | 瞳孔 D | 最小 | 判定 |
|---|---|---|---|---|---|---|---|---|---|---|
| `architect` | 13.05 | 13.56 | 8.55 | 6.41 | 7.66 | 6.70 | 11.22 | 8.67 | 5.97 | PASS |
| `researcher` | 12.78 | 12.98 | 6.53 | 6.40 | 6.51 | 4.79 | 8.74 | 9.04 | 4.79 | PASS |
| `frontend` | 15.26 | 11.96 | 6.30 | 5.00 | 7.79 | 4.71 | 7.07 | 7.66 | 4.71 | PASS |
| `backend` | 15.92 | 10.31 | 6.40 | 5.88 | 9.05 | 4.13 | 6.88 | 10.47 | 4.13 | PASS |
| `security` | 11.95 | 14.67 | 6.80 | 7.43 | 7.83 | 6.93 | 9.74 | 9.29 | 6.23 | PASS |
| `docs` | 14.90 | 11.64 | 6.41 | 6.28 | 9.76 | 5.50 | 7.36 | 9.90 | 5.50 | PASS |
| `verifier` | 15.41 | 11.02 | 6.09 | 5.75 | 8.77 | 4.41 | 6.77 | 9.58 | 4.41 | PASS |
| `all` | 16.01 | 11.07 | 9.40 | 3.16 | 11.83 | 5.46 | 10.06 | 5.23 | 3.16 | PASS |

动效叠层色（与画布的对比度，保证动效在任何主题下都看得见）：

| token | Light | 对比度 | Dark | 对比度 |
|---|---|---|---|---|
| `--ds-beam` | `#0f766e` | 5.01 | `#5eead4` | 12.97 |
| `--ds-ring` | `#0f766e` | 5.01 | `#2dd4bf` | 10.31 |
| `--ds-cursor` | `#0f766e` | 5.01 | `#5eead4` | 12.97 |
| `--ds-warn` | `#b45309` | 4.59 | `#fbbf24` | 11.50 |
| `--ds-done` | `#0f766e` | 5.01 | `#2dd4bf` | 10.31 |
| `--ds-idle` | `#475569` | 6.93 | `#94a3b8` | 7.49 |

### 8.2 为什么像素冠饰用 400/700 档，而不是 500 档 `accent`

| 角色 | `accent` | 对深壳体（Light 主题） | 对亮壳体（Dark 主题） | 对纯黑理论上限 |
|---|---|---|---|---|
| `architect` | `#d97706` | 4.48 | 2.25 | 6.59 |
| `researcher` | `#0284c7` | 3.41 | 2.77 | 5.13 |
| `frontend` | `#db2777` | 3.63 | 2.86 | 4.57 |
| `backend` | `#6d28d9` | 2.45 | 3.82 | 2.96 |
| `security` | `#059669` | 3.47 | 2.88 | 5.57 |
| `docs` | `#2563eb` | 3.15 | 3.13 | 4.06 |
| `verifier` | `#dc2626` | 3.49 | 2.77 | 4.35 |
| `all` | `#0f766e` | 3.20 | 3.16 | 3.84 |

规则：`accent`（500/600 档）只用于 **UI 层**——角色徽章底色、边框、图表、文字；像素层冠饰一律使用 `accentSoft`（400 档，浅色主题）/ `accentDeep`（700/800 档，深色主题），即 `--sp-decor`。

原因是硬性算术：`backend` 的 `#6d28d9`（相对亮度 L ≈ 0.098）即使在纯黑 `#000000` 上也只到 `2.96:1`，要达到 3:1 需要 `L ≤ -0.017`（不存在）；`docs` 的 `#2563eb` 在自身亮壳体上也只有 2.78。因此门禁校验的是**实际绘画用的 `decor` 色**，同时把 `accent` 的真实数值完整写入 `accent_500_accounting`，不做隐藏。

全量明细见 `docs/design/sprite_contrast_report.json`（780 项检查，含 `compact_geometry` 段、`hue_sync` 段、`shell_hue` 段与 `hue_exceptions_found: []`）。

---

## 9. 门禁如何防止回退（防敷衍）

`scripts/check_sprite_contrast.py` 用纯文本解析 `sprite_data.js`（**不执行 JS**），逐项校验：

| # | 检查 | 失败含义 |
|---|---|---|
| 1 | 8 枚壳体的 `silhouette.{light,dark}` 对各自画布 ≥ 4.5:1 | 剪影在某个主题下会糊 / 消失 |
| 1b | 7 个角色壳体色相（由 `silhouette` hex 实算）与 `accent` 相差 ≤ 12°；同主题组 7 壳体两两 ≥ 15°；`preview.css` 不得硬编码 `--sp-shell: #hex`，`index.html` 必须逐角色注入 `role.silhouette[theme]` | 壳体退回同一块石板 / 色相跑出角色族 / 改回 CSS 里的共享壳色 |
| 2 | `decor` / `decor2` / `detail` 对壳体、`glint` 对 `decor`、`decor*` 对内凹面板 ≥ 3.0:1 | 眼睛 / 冠饰 / 细节看不清 |
| 3 | 7 主色两两 hue 间距 ≥ 20°，**间距由 `accent` hex 实算（HSV）**；每个角色的 `ROLE_CATALOG.hue` 与实算值相差 ≤ 0.6°；`HUE_RULES.exceptions` 非空、或 `minSeparationDeg` 被下调 → 直接判失败 | 角色之间色相撞车 / 改色改数不同步 / 想靠例外或降门槛绕过 |
| 4 | 8 套动效色 token 对画布 ≥ 4.5:1，且 `preview.css` 与 `THEME_TOKENS` 逐值相等 | 数据与样式漂移 |
| 5 | 8 个 `activity_kind` 的 `@keyframes` 都在 CSS 中，且降级类都在 `prefers-reduced-motion` 块内 | 退回「只有 4 态」或「只有静态图」 |
| 6 | 每枚精灵的 rect 全为整数、在 0..32 内、填充只用白名单 token | 糊边 / 越界 / 混入杂色 |
| 7 | 预览页含 Light + Dark 双区块、`SPRITE_SIZES=[24,32,48]`、`crispEdges`、`data-activity` 切换面 | 预览页偷工减料 |
| 8 | 7 个非聚合角色都有 `SPRITE_BODIES_COMPACT`；每个 compact rect 的宽高 **≥ 2 单位**、整数、在 0..32 内；色层 **3–6**；rect 数 **≤ 标准 60%** | 24px 仍是缩小的标准几何（团块 / 碎块） |
| 9 | compact 标志物（`data-sig` 分组）tight bbox **≥ 25%** 精灵面积，且与 `COMPACT_META.signatureBBox` 逐字段相等；未声明的 `data-sig` 分组判失败 | 标志物被悄悄缩小 / bbox 声明造假 |
| 10 | compact 主导色层必须是 `shell` 且对两块画布 ≥ 4.5:1；每个标记色（`decor`/`decor2`）对其壳体 ≥ 3.0:1；`preview.css` 的 `--role-*` 三色与 `ROLE_CATALOG` 逐值相等 | 24px 底色失去对比 / 改色只改一个文件 |
| 11 | 预览页 24px 真实走 compact：`data-compact` 属性、`SpriteData.bodyFor` / `isCompact` 调用、`data-compare="24px-standard-vs-compact"` 对比区、`bodyFor()` 内 `size === 24` 分支 | 页面继续把标准几何缩到 24px |
| 12 | 壳体色相 14 项（7 角色 × light/dark）+ 壳体两两 42 项（2 组 × 21 对）+ 壳色注入来源 2 项 = **58 项**（722 → 780） | 只改色不改对账 / 用低彩度蒙混 / 恢复共享壳色 |

任一失败：终端打印失败项并 `exit 1`；全部通过：`PASS · all N checks passed · exit code 0`。

---

## 10. 待用户拍板项

1. ~~**frontend / verifier 色相 13.2°**~~ —— **已拍板并落地（P0-01.2）**：`frontend` 主色 `#db2777` / 辅助 `#f472b6`，间距 26.7°，`HUE_RULES.exceptions` 清空。
2. **`all` 徽章的双极性**：目前 `all` 用 7 个身份色站点 + 中性壳体底座；若希望它更「青绿品牌化」，可把中心枢纽从 `#2dd4bf`（Light）/ `#0f766e`（Dark）改为 `--ds-accent` 主题值。
3. ~~**24px 细节取舍**~~ —— **已解决（P0-01.2）**：24px 改用 `SPRITE_BODIES_COMPACT`，标志物放大到 4×4–12×12 大块，硬指标见 §4.4 / §9。
4. **新**:`all` 是否也要 compact 几何？当前回退标准几何——要给它 compact 就必须放弃「3–6 色层」预算（轨道上有 7 个身份 hex），需要拍板是放宽该角色预算还是维持回退。
5. **新**:`docs/design/05_master_implementation_plan.md` 第 4 项仍写着 `frontend` = `#e11d48`/`#fb7185`。该文件本轮为只读基线，未改动；下次修订 05 时需把这两处 hex 同步为 `#db2777`/`#f472b6`，否则文字规范与本文件/代码会长期不一致。
6. ~~**32px 壳体色雷同**~~ —— **已拍板并落地（P0-01.4，选项 A）**：7 角色壳体按 `accent` 色相族着色（`|Δ| ≤ 12°`，组内两两 `≥ 15°`），`accent`/`accentSoft`/`accentDeep` 未动，见 §2.2 / §7.4。

---

## 11. 变更记录

| 版本 | 变更 |
|---|---|
| P0-01.1 | 首版：7 角色 + All 重绘、双极性双墨色体系、8 态动效、对比度门禁（431 项） |
| P0-01.2 | ① `frontend` 主色 `#e11d48`→`#db2777`、辅助 `#fb7185`→`#f472b6`，极性墨色同族重推，`all` 站点色同步；色相 `frontend`↔`verifier` 13.2°→26.7°、`frontend`↔`backend` 69.9°，`HUE_RULES.exceptions` 清空并新增 stale 例外检查；`preview.css` 新增 `--role-*` 身份 token 与门禁逐值校验。② 新增 24px 专用 `SPRITE_BODIES_COMPACT` + `COMPACT_META` + `bodyFor()`/`isCompact()`（7 角色），预览页 24px 真实走 compact（`data-compact`）并新增标准/compact 对比区；门禁新增 8–11 号 compact 硬指标 → **712 项检查**。 |
| P0-01.3 | 门禁堵漏：色相间距改为**由 `accent` hex 实算**（新增 `hex_to_hue()`，HSV，1 位小数），新增 `ROLE_CATALOG.hue` 与实算值 ≤ 0.6° 的一致性检查（8 项）、`HUE_RULES.exceptions` 禁止登记与 `minSeparationDeg` 不可下调检查；删除例外/stale 例外整条路径 → **722 项检查**（原 712）。负向验证：只把 `frontend` 改回 `#e11d48`（hue 字段不动）→ `frontend~verifier = 13.2° < 20°` 且 `stored hue 333.3 != 346.8`，exit 1。 |
| P0-01.4 | **用户拍板选项 A：7 角色壳体带角色色偏**。7 个 `silhouette.{light,dark}` 重推为各自 `accent` 色相族（彩度/明度上调，32px 下仅凭颜色可辨），`accent`/`accentSoft`/`accentDeep` hex 一律未动；`preview.css` 移除硬编码 `--sp-shell: #1e293b`，回退值改为 `currentColor`，实际壳色由 `index.html` 逐角色/逐主题注入。门禁新增：壳体色相 vs accent ≤ 12°（14 项）、同组 7 壳体两两 ≥ 15°（42 项）、壳色注入来源与「禁止 CSS 硬编码壳色」2 项 → **780 项检查**（原 722）。对比度未降：壳体对画布 10.31–16.01，冠饰对壳体最小 4.13（`backend` decor2·dark）。负向验证：`backend.light = #f2f5f9` 与 `docs.light = #05301f`（绿色）均 exit 1。 |

<!-- 本文件由 .tmp 生成脚本从 sprite_data.js / sprite_contrast_report.json 实测生成；校验 780 项 -->
