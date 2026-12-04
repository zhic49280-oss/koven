# 品牌：名字与图标候选

> **状态**：产品名已定为 **Koven**（2026-12-03，见 §5）。**§1–§4 是改名前的候选过程（历史存档）**；§5 是现行结论。文中提到的 NSIS 安装包已不存在（现行形态为 dir + zip，见 [`docs/packaging.md`](packaging.md)）。

## 1. 名字候选

| # | 中文名 | 英文名 | 含义 | 撞名风险 |
|---|---|---|---|---|
| 1 | **蜂巢** | **Hive** | 多角色分工协作，最贴"团队"语义 | 中（Hive 是常见词/产品） |
| 2 | **匠行** | **Guild** | 行会：一群匠人各司其职 | 低 |
| 3 | **匠队** | **Crew** | 直接说清"一支干活的队" | 中（Crew 常见） |
| 4 | **织机** | **Loom** | 把多个 agent 织成一块布 | 高（Loom 视频工具已占） |
| 5 | **合流** | **Conflux** | 多条支流汇成一条 | 中（有同名区块链项目） |
| 6 | **接力** | **Relay** | 卡片在成员之间接力 | 高（Meta Relay 等） |

**我的推荐**：`匠行 / Guild`（撞名少、语义准）或 `蜂巢 / Hive`（一眼懂）。
`织机 / Loom` 与 `接力 / Relay` 虽然好听，但已被占用，不建议对外用。

## 2. 图标候选（512×512，深底 + 单一强调色）

![6 个候选](montage.png)

| 文件 | 对应名字 | 优点 | 缺点 |
|---|---|---|---|
| `hive.png` | 蜂巢 / Hive | 六边形蜂窝，**"分工协作"最直观**；32px 仍可辨 | 蜂巢意象被用得较多 |
| `crew.png` | 匠队 / Crew | 四个节点围成队形，像"成员在岗" | 缩小后略像网络拓扑 |
| `loom.png` | 织机 / Loom | 经纬网格，呼应"编织" | 缩小后像表格/加载中 |
| `mosaic.png` | 拼图 / Mosaic | 四色块拼合，视觉最活泼 | **和微软四宫格撞脸，建议弃** |
| `forge.png` | 工坊 / Forge | 锤子 + 火花，有"干活"感 | 轮廓像字母 T，辨识一般 |
| `relay.png` | 接力 / Relay | 双箭头，32px 最清晰 | 语义偏"转发/流程"，不像团队 |

**我的推荐**：`hive.png`（配 蜂巢/Hive）或 `crew.png`（配 匠行/Guild）。
两个都可以直接作为 NSIS 安装包图标（需要另出 `.ico`：多尺寸 16/32/48/64/128/256）。

## 3. 选定后要改的地方（清单）

- [ ] `apps/desktop/package.json` → `productName` / `name`
- [ ] `apps/desktop/electron-builder.yml` → `productName` / `win.icon` / `nsis.shortcutName`
- [ ] `apps/desktop/electron/main.ts` → 窗口标题、`app.setName()`、数据目录名（**改名会换数据目录，需要迁移**）
- [ ] `scripts/build_installer.py` → 产物文件名
- [ ] `build/devswarm.cmd.in` → 命令名（若名字不是 devswarm，这里也要改）
- [ ] `docs/branding/icon.ico`（多尺寸）与 `icon.png`（512）
- [ ] 安装包与关于页展示的版本信息

> ⚠️ 注意：`app.setName()` 会改变 `%LOCALAPPDATA%\<name>` 数据目录。现在还没发布，改成本最低；
> 一旦用户装过，再改名就必须写迁移逻辑（把旧目录复制到新目录）。

## 4. 生成方式

图标全部由 `.tmp/make_icons.py` 用内联 SVG 生成（无第三方素材、无版权风险），
Chrome 无头渲染 512×512，可随时改配色/形状重新生成。

## 5. 已定名：Koven（用户 2026-12-03 选定）

- 只使用英文名 **Koven**，**不设中文名**（界面、安装包、快捷方式一律 Koven）。
- 为什么不是 Hive/Guild/Crew/Loom/Relay：这些是现成英文词，AI 工具里重名概率高，已全部排除。
- Koven 的核查口径：npm 包名空；4–6 字母短名 `.com` 已被注册属行业常态，不作为判据；
  商标库未查（需用户或代理机构确认）。
- Logo：OD 重设计中（三方向：汇流 K / 相结 / 负空间 K），定稿后替换 `build/icon.ico`、
  `productName`、窗口标题、安装包与快捷方式名。
