/**
 * 7 角色 + All 聚合徽章 + 12 预设精灵的 32×32 像素矢量 body 数据。
 *
 * 单一事实源：`docs/design/sprite_preview/sprite_data.js`（P0-01.3，780 项对比度/色相门禁通过）。
 * 本文件由该源文件逐字转写（`body` / `bodyCompact` 未做任何手工改动），仅供渲染层消费：
 * - 所有填充走 `var(--sp-*)`，body 内不含任何 hex，主题/角色配色由 `src/theme/tokens.css` 注入；
 * - 契约：viewBox `0 0 32 32`、整数 `<rect>`、`shape-rendering="crispEdges"`；
 * - 24px 使用 compact body（7 角色有，All 无），32/48px 使用标准 body。
 *
 * 重新生成时不要手改本文件，改源 JS 后重新转写并跑 `scripts/check_sprite_contrast.py`。
 */

import type { RoleId } from '@/types/swarm'

/** 7 个角色 + `all` 聚合徽章。 */
export type SpriteRoleId = RoleId | 'all'

export interface RoleSprite {
  id: SpriteRoleId
  /** 中文名（如「总控」）。 */
  name: string
  /** 英文标题（如 `Architect`）。 */
  title: string
  /** 色系描述（如「帝王琥珀金」）。 */
  tone: string
  /** 标志物（如「高耸三尖王冠 + 指挥权杖」）。 */
  signature: string
  /** 剪影说明。 */
  signatureNote: string
  /** CSS 变量引用：主色。组件不得写死 hex，只用这三个变量。 */
  accentVar: string
  accentSoftVar: string
  accentDeepVar: string
  /** `all` 是聚合徽章而非 7 角色档案之一。 */
  aggregate: boolean
  /** 标准 32×32 body（24/48px 也用它，除非有 compact）。 */
  body: string
  /** 24px 专用简化 body；`all` 没有。 */
  bodyCompact: string | null
}

/** Roster / filter rail / settings 的统一渲染顺序：7 角色在前，All 收尾。 */
export const SPRITE_ROLE_ORDER = [
  'architect',
  'researcher',
  'frontend',
  'backend',
  'security',
  'docs',
  'verifier',
  'all',
] as const satisfies readonly SpriteRoleId[]

/** 7 个专业角色（不含 All）。 */
export const SPRITE_ROLES = SPRITE_ROLE_ORDER.filter(
  (id): id is RoleId => id !== 'all'
)

export const ROLE_SPRITES: Record<SpriteRoleId, RoleSprite> = {
  architect: {
    id: 'architect',
    name: "总控",
    title: "Architect",
    tone: "帝王琥珀金",
    signature: "高耸三尖王冠 + 指挥权杖",
    signatureNote: "三尖王冠压顶、右手竖持权杖到底，肩线最宽，剪影呈「冠 + 杖」非对称轮廓。",
    accentVar: 'var(--role-architect)',
    accentSoftVar: 'var(--role-architect-soft)',
    accentDeepVar: 'var(--role-architect-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="7" y="6" width="18" height="3"/>
    <rect x="8" y="2" width="3" height="4"/>
    <rect x="14" y="1" width="4" height="5"/>
    <rect x="21" y="2" width="3" height="4"/>
    <rect x="9" y="9" width="14" height="7"/>
    <rect x="5" y="18" width="22" height="8"/>
    <rect x="7" y="26" width="6" height="4"/>
    <rect x="19" y="26" width="6" height="4"/>
    <rect x="27" y="6" width="2" height="22"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="10" y="10" width="12" height="5"/>
    <rect x="14" y="16" width="4" height="2"/>
    <rect x="9" y="19" width="14" height="5"/>
    <rect x="8" y="24" width="16" height="1"/>
    <rect x="7" y="30" width="6" height="2"/>
    <rect x="19" y="30" width="6" height="2"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="8" y="2" width="3" height="1"/>
    <rect x="14" y="1" width="4" height="1"/>
    <rect x="21" y="2" width="3" height="1"/>
    <rect x="11" y="11" width="3" height="3"/>
    <rect x="18" y="11" width="3" height="3"/>
    <rect x="14" y="20" width="4" height="3"/>
    <rect x="6" y="19" width="2" height="3"/>
    <rect x="24" y="19" width="2" height="3"/>
    <rect x="26" y="3" width="4" height="4"/>
    <rect x="15" y="24" width="2" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="15" y="7" width="2" height="1"/>
    <rect x="11" y="7" width="2" height="1"/>
    <rect x="19" y="7" width="2" height="1"/>
    <rect x="24" y="6" width="8" height="1"/>
    <rect x="26" y="27" width="4" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="10" y="15" width="12" height="1"/>
    <rect x="26" y="7" width="2" height="1"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="12" y="12" width="1" height="1"/>
    <rect x="19" y="12" width="1" height="1"/>
    <rect x="15" y="21" width="2" height="1"/>
  </g>
    `,
    bodyCompact: `
  <g fill="var(--sp-shell)" data-part="crown">
    <rect x="6" y="4" width="20" height="4" data-sig="crown"/>
    <rect x="13" y="0" width="6" height="4" data-sig="crown"/>
    <rect x="7" y="1" width="4" height="3" data-sig="crown"/>
    <rect x="21" y="1" width="4" height="3" data-sig="crown"/>
  </g>
  <g fill="var(--sp-shell)" data-part="head">
    <rect x="8" y="8" width="16" height="8"/>
  </g>
  <g fill="var(--sp-shell)" data-part="shoulders">
    <rect x="4" y="16" width="24" height="10"/>
  </g>
  <g fill="var(--sp-shell)" data-part="scepter">
    <rect x="28" y="4" width="3" height="24" data-sig="scepter"/>
  </g>
  <g fill="var(--sp-decor)" data-part="marks">
    <rect x="11" y="10" width="4" height="4"/>
    <rect x="18" y="10" width="4" height="4"/>
    <rect x="14" y="19" width="5" height="4"/>
    <rect x="26" y="1" width="5" height="5" data-sig="scepter"/>
    <rect x="13" y="1" width="6" height="2" data-sig="crown"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="crossbar">
    <rect x="25" y="5" width="6" height="2" data-sig="scepter"/>
  </g>
    `,
  },
  researcher: {
    id: 'researcher',
    name: "侦察",
    title: "Researcher",
    tone: "冰川青蓝",
    signature: "雷达猫头鹰",
    signatureNote: "双侧展开的翼状耳簇 + 头顶雷达天线横杆 + 两枚同心圆环目镜，剪影呈「展翼」横向轮廓。",
    accentVar: 'var(--role-researcher)',
    accentSoftVar: 'var(--role-researcher-soft)',
    accentDeepVar: 'var(--role-researcher-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="15" y="0" width="2" height="5"/>
    <rect x="7" y="4" width="3" height="3"/>
    <rect x="22" y="4" width="3" height="3"/>
    <rect x="6" y="6" width="20" height="13"/>
    <rect x="3" y="12" width="3" height="10"/>
    <rect x="26" y="12" width="3" height="10"/>
    <rect x="10" y="18" width="12" height="8"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="8" y="7" width="16" height="10"/>
    <rect x="11" y="19" width="10" height="2"/>
    <rect x="11" y="22" width="10" height="1"/>
  </g>
  <!-- 描边与斜角段 -->
  <g fill="var(--sp-edge)">
    <rect x="8" y="9" width="6" height="6"/>
    <rect x="18" y="9" width="6" height="6"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="10" y="1" width="11" height="2"/>
    <rect x="9" y="10" width="4" height="4"/>
    <rect x="19" y="10" width="4" height="4"/>
    <rect x="3" y="20" width="3" height="2"/>
    <rect x="26" y="20" width="3" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="15" y="15" width="2" height="2"/>
    <rect x="10" y="26" width="3" height="2"/>
    <rect x="19" y="26" width="3" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="11" y="21" width="10" height="1"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="10" y="11" width="2" height="2"/>
    <rect x="20" y="11" width="2" height="2"/>
  </g>
    `,
    bodyCompact: `
  <g fill="var(--sp-shell)" data-part="head">
    <rect x="5" y="8" width="22" height="14"/>
    <rect x="15" y="4" width="3" height="4" data-sig="radar"/>
  </g>
  <g fill="var(--sp-shell)" data-part="wings">
    <rect x="2" y="14" width="3" height="10" data-sig="wings"/>
    <rect x="27" y="14" width="3" height="10" data-sig="wings"/>
  </g>
  <g fill="var(--sp-shell)" data-part="torso">
    <rect x="10" y="22" width="12" height="7"/>
  </g>
  <g fill="var(--sp-deep)" data-part="face-panel">
    <rect x="8" y="10" width="16" height="8"/>
  </g>
  <g fill="var(--sp-decor)" data-part="radar">
    <rect x="12" y="2" width="9" height="3" data-sig="radar"/>
    <rect x="9" y="11" width="6" height="6" data-sig="eyes"/>
    <rect x="17" y="11" width="6" height="6" data-sig="eyes"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="beak">
    <rect x="14" y="19" width="4" height="3"/>
  </g>
    `,
  },
  frontend: {
    id: 'frontend',
    name: "前端",
    title: "Frontend",
    tone: "霓虹洋红粉",
    signature: "棱镜调色盘 + 斜角画笔",
    signatureNote: "左下圆角调色盘块 + 右上 45° 斜插画笔，剪影呈「团块 + 斜棒」组合。",
    accentVar: 'var(--role-frontend)',
    accentSoftVar: 'var(--role-frontend-soft)',
    accentDeepVar: 'var(--role-frontend-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="7" y="9" width="17" height="2"/>
    <rect x="5" y="11" width="20" height="10"/>
    <rect x="7" y="21" width="16" height="3"/>
    <rect x="10" y="24" width="10" height="2"/>
    <rect x="24" y="2" width="4" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="7" y="12" width="16" height="7"/>
    <rect x="9" y="19" width="12" height="2"/>
    <rect x="5" y="18" width="2" height="2"/>
  </g>
  <!-- 描边与斜角段 -->
  <g fill="var(--sp-edge)">
    <rect x="19" y="7" width="3" height="3"/>
    <rect x="17" y="10" width="3" height="3"/>
    <rect x="8" y="17" width="2" height="2"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="8" y="13" width="3" height="3"/>
    <rect x="18" y="13" width="3" height="3"/>
    <rect x="12" y="17" width="3" height="2"/>
    <rect x="13" y="15" width="3" height="3"/>
    <rect x="15" y="17" width="2" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="12" y="13" width="3" height="3"/>
    <rect x="21" y="4" width="3" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="15" y="13" width="3" height="3"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="16" y="14" width="1" height="1"/>
  </g>
    `,
    bodyCompact: `
  <!-- 调色盘主体（大块，圆角靠三段错宽模拟） -->
  <g fill="var(--sp-shell)" data-part="palette">
    <rect x="3" y="13" width="18" height="13"/>
    <rect x="6" y="10" width="12" height="3"/>
    <rect x="6" y="26" width="12" height="3"/>
  </g>
  <!-- 盘面内凹（颜料池） -->
  <g fill="var(--sp-deep)" data-part="well">
    <rect x="5" y="15" width="15" height="7"/>
  </g>
  <!-- 3 枚大颜料点（4x4 = 24px 下 3px） -->
  <g fill="var(--sp-decor)" data-part="dots">
    <rect x="6" y="16" width="4" height="4" data-sig="dots"/>
    <rect x="11" y="16" width="4" height="4" data-sig="dots"/>
    <rect x="16" y="16" width="4" height="4" data-sig="dots"/>
  </g>
  <!-- 斜杖笔（45° 三块阶梯，压住盘沿） -->
  <g fill="var(--sp-decor2)" data-part="brush">
    <rect x="20" y="11" width="5" height="5" data-sig="brush"/>
    <rect x="24" y="7" width="5" height="5" data-sig="brush"/>
    <rect x="28" y="3" width="4" height="4" data-sig="brush"/>
  </g>
    `,
  },
  backend: {
    id: 'backend',
    name: "后端",
    title: "Backend",
    tone: "深邃电光紫",
    signature: "咬合双齿轮 + 机架灯",
    signatureNote: "左侧细高机架塔 + 中部大齿轮 + 右下小齿轮，剪影呈「塔 + 双齿」三段起伏。",
    accentVar: 'var(--role-backend)',
    accentSoftVar: 'var(--role-backend-soft)',
    accentDeepVar: 'var(--role-backend-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="2" y="6" width="6" height="17"/>
    <rect x="10" y="6" width="7" height="2"/>
    <rect x="8" y="8" width="10" height="6"/>
    <rect x="10" y="14" width="7" height="2"/>
    <rect x="20" y="16" width="5" height="2"/>
    <rect x="18" y="18" width="8" height="3"/>
    <rect x="20" y="21" width="5" height="2"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="3" y="7" width="4" height="14"/>
    <rect x="10" y="8" width="6" height="6"/>
    <rect x="19" y="18" width="6" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="11" y="3" width="3" height="3"/>
    <rect x="11" y="16" width="3" height="3"/>
    <rect x="19" y="9" width="3" height="3"/>
    <rect x="22" y="14" width="2" height="2"/>
    <rect x="22" y="23" width="2" height="2"/>
    <rect x="16" y="18" width="2" height="2"/>
    <rect x="26" y="18" width="2" height="2"/>
    <rect x="3" y="8" width="2" height="2"/>
    <rect x="3" y="16" width="2" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="3" y="12" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="12" y="10" width="3" height="3"/>
    <rect x="21" y="18" width="3" height="2"/>
  </g>
    `,
    bodyCompact: `
  <!-- 机架塔 + 机架灯 -->
  <g fill="var(--sp-shell)" data-part="rack">
    <rect x="1" y="4" width="6" height="24"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="rack-light">
    <rect x="2" y="8" width="4" height="4" data-sig="rack-light"/>
  </g>
  <!-- 大齿轮：12x12 轮体 + 四向齿（4x4）+ 内凹轮毂 -->
  <g fill="var(--sp-shell)" data-part="gear-big">
    <rect x="12" y="5" width="12" height="12" data-sig="gear-big"/>
  </g>
  <g fill="var(--sp-deep)" data-part="gear-hub">
    <rect x="15" y="8" width="6" height="6" data-sig="gear-big"/>
  </g>
  <g fill="var(--sp-decor)" data-part="teeth-big">
    <rect x="16" y="1" width="4" height="4" data-sig="gear-big"/>
    <rect x="16" y="17" width="4" height="4" data-sig="gear-big"/>
    <rect x="8" y="9" width="4" height="4" data-sig="gear-big"/>
    <rect x="24" y="9" width="4" height="4" data-sig="gear-big"/>
  </g>
  <!-- 小齿轮：8x8 轮体 + 四向齿，齿顶与大齿轮下齿咬合 -->
  <g fill="var(--sp-shell)" data-part="gear-small">
    <rect x="20" y="20" width="8" height="8" data-sig="gear-small"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="teeth-small">
    <rect x="22" y="17" width="3" height="3" data-sig="gear-small"/>
    <rect x="28" y="22" width="3" height="3" data-sig="gear-small"/>
    <rect x="17" y="22" width="3" height="3" data-sig="gear-small"/>
    <rect x="22" y="28" width="3" height="3" data-sig="gear-small"/>
  </g>
    `,
  },
  security: {
    id: 'security',
    name: "安全",
    title: "Security",
    tone: "翡翠碧绿",
    signature: "菱形护盾 + 锁芯",
    signatureNote: "上下收尖的菱形护盾外框 + 中央挂锁徽记，剪影为唯一「纵向菱形」轮廓。",
    accentVar: 'var(--role-security)',
    accentSoftVar: 'var(--role-security-soft)',
    accentDeepVar: 'var(--role-security-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="15" y="2" width="2" height="3"/>
    <rect x="11" y="4" width="10" height="3"/>
    <rect x="8" y="7" width="16" height="5"/>
    <rect x="5" y="12" width="22" height="8"/>
    <rect x="8" y="20" width="16" height="5"/>
    <rect x="11" y="25" width="10" height="4"/>
    <rect x="14" y="29" width="4" height="2"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="9" y="8" width="14" height="4"/>
    <rect x="7" y="12" width="18" height="7"/>
    <rect x="9" y="20" width="14" height="4"/>
    <rect x="12" y="25" width="8" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="13" y="9" width="6" height="2"/>
    <rect x="12" y="11" width="2" height="2"/>
    <rect x="18" y="11" width="2" height="2"/>
    <rect x="12" y="13" width="8" height="6"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="15" y="4" width="2" height="2"/>
    <rect x="7" y="14" width="2" height="2"/>
    <rect x="23" y="14" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="10" y="5" width="12" height="1"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="15" y="14" width="2" height="3"/>
  </g>
    `,
    bodyCompact: `
  <g fill="var(--sp-shell)" data-part="shield">
    <rect x="13" y="2" width="6" height="4" data-sig="shield"/>
    <rect x="8" y="6" width="16" height="6" data-sig="shield"/>
    <rect x="5" y="12" width="22" height="9" data-sig="shield"/>
    <rect x="9" y="21" width="14" height="6" data-sig="shield"/>
    <rect x="13" y="27" width="6" height="3" data-sig="shield"/>
  </g>
  <g fill="var(--sp-deep)" data-part="shield-panel">
    <rect x="8" y="13" width="16" height="7"/>
  </g>
  <g fill="var(--sp-decor)" data-part="lock">
    <rect x="14" y="9" width="4" height="3" data-sig="lock"/>
    <rect x="12" y="14" width="8" height="6" data-sig="lock"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="gem">
    <rect x="14" y="4" width="4" height="4"/>
  </g>
    `,
  },
  docs: {
    id: 'docs',
    name: "文档",
    title: "Docs",
    tone: "皇家钴蓝",
    signature: "羽毛笔 + 折角卷轴",
    signatureNote: "左侧卷轴纸面 + 底端加宽卷筒 + 右上折角与斜插羽毛笔，剪影「下宽上窄」。",
    accentVar: 'var(--role-docs)',
    accentSoftVar: 'var(--role-docs-soft)',
    accentDeepVar: 'var(--role-docs-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="6" y="4" width="15" height="2"/>
    <rect x="6" y="6" width="13" height="2"/>
    <rect x="5" y="8" width="18" height="14"/>
    <rect x="4" y="22" width="20" height="4"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="8" y="10" width="9" height="2"/>
    <rect x="8" y="14" width="10" height="2"/>
    <rect x="8" y="18" width="7" height="2"/>
    <rect x="6" y="26" width="12" height="2"/>
  </g>
  <!-- 描边与斜角段 -->
  <g fill="var(--sp-edge)">
    <rect x="21" y="8" width="2" height="2"/>
    <rect x="4" y="22" width="2" height="4"/>
    <rect x="22" y="22" width="2" height="4"/>
    <rect x="17" y="13" width="2" height="2"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="16" y="15" width="3" height="3"/>
    <rect x="17" y="19" width="3" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="19" y="3" width="4" height="2"/>
    <rect x="23" y="2" width="3" height="3"/>
    <rect x="25" y="5" width="2" height="2"/>
    <rect x="23" y="7" width="2" height="2"/>
    <rect x="21" y="9" width="2" height="2"/>
    <rect x="19" y="11" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="5" y="8" width="1" height="12"/>
    <rect x="4" y="23" width="20" height="1"/>
  </g>
    `,
    bodyCompact: `
  <g fill="var(--sp-shell)" data-part="scroll">
    <rect x="5" y="4" width="20" height="24" data-sig="scroll"/>
    <rect x="3" y="24" width="24" height="5" data-sig="scroll"/>
  </g>
  <g fill="var(--sp-deep)" data-part="text">
    <rect x="8" y="9" width="12" height="3"/>
    <rect x="8" y="14" width="14" height="3"/>
    <rect x="8" y="19" width="10" height="3"/>
  </g>
  <g fill="var(--sp-decor)" data-part="seal">
    <rect x="16" y="19" width="5" height="5" data-sig="seal"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="fold">
    <rect x="20" y="3" width="5" height="5" data-sig="fold"/>
  </g>
    `,
  },
  verifier: {
    id: 'verifier',
    name: "验收",
    title: "Verifier",
    tone: "警示猩红",
    signature: "红外目镜 + 对勾印章",
    signatureNote: "顶部横贯全宽的战术目镜带 + 两侧绑带 + 底部印台对勾，剪影「T 形头 + 方形印」。",
    accentVar: 'var(--role-verifier)',
    accentSoftVar: 'var(--role-verifier-soft)',
    accentDeepVar: 'var(--role-verifier-deep)',
    aggregate: false,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="1" y="8" width="3" height="6"/>
    <rect x="27" y="8" width="3" height="6"/>
    <rect x="3" y="6" width="26" height="9"/>
    <rect x="9" y="15" width="14" height="4"/>
    <rect x="14" y="19" width="4" height="2"/>
    <rect x="6" y="21" width="20" height="10"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="5" y="8" width="22" height="5"/>
    <rect x="15" y="8" width="2" height="5"/>
    <rect x="11" y="16" width="4" height="2"/>
    <rect x="17" y="16" width="4" height="2"/>
    <rect x="8" y="23" width="16" height="5"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="7" y="9" width="6" height="3"/>
    <rect x="19" y="9" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="10" y="25" width="4" height="2"/>
    <rect x="12" y="27" width="4" height="2"/>
    <rect x="15" y="24" width="4" height="2"/>
    <rect x="18" y="22" width="4" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="8" y="21" width="18" height="1"/>
    <rect x="22" y="6" width="2" height="1"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="9" y="10" width="2" height="2"/>
    <rect x="21" y="10" width="2" height="2"/>
  </g>
    `,
    bodyCompact: `
  <g fill="var(--sp-shell)" data-part="goggles">
    <rect x="2" y="6" width="28" height="10" data-sig="goggles"/>
  </g>
  <g fill="var(--sp-shell)" data-part="jaw">
    <rect x="10" y="16" width="12" height="4"/>
  </g>
  <g fill="var(--sp-shell)" data-part="stamp">
    <rect x="5" y="20" width="22" height="10" data-sig="stamp"/>
  </g>
  <g fill="var(--sp-deep)" data-part="recess">
    <rect x="6" y="8" width="20" height="6"/>
    <rect x="15" y="8" width="2" height="6"/>
    <rect x="7" y="22" width="18" height="6"/>
  </g>
  <g fill="var(--sp-decor)" data-part="ir-eyes">
    <rect x="7" y="9" width="8" height="4" data-sig="eyes"/>
    <rect x="18" y="9" width="8" height="4" data-sig="eyes"/>
  </g>
  <g fill="var(--sp-decor2)" data-part="check">
    <rect x="11" y="26" width="6" height="3" data-sig="check"/>
    <rect x="16" y="22" width="7" height="3" data-sig="check"/>
  </g>
    `,
  },
  all: {
    id: 'all',
    name: "全部",
    title: "All",
    tone: "工程青绿聚合徽章",
    signature: "星座徽章（7 站点环绕 + 中心枢纽）",
    signatureNote: "中心方形枢纽 + 七个角色色站点沿轨道环绕，用于 All / @all 过滤与广播。",
    accentVar: 'var(--role-all)',
    accentSoftVar: 'var(--role-all-soft)',
    accentDeepVar: 'var(--role-all-deep)',
    aggregate: true,
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="14" y="3" width="4" height="4"/>
    <rect x="22" y="8" width="4" height="4"/>
    <rect x="25" y="17" width="4" height="4"/>
    <rect x="19" y="25" width="4" height="4"/>
    <rect x="9" y="25" width="4" height="4"/>
    <rect x="3" y="17" width="4" height="4"/>
    <rect x="5" y="8" width="4" height="4"/>
    <rect x="11" y="11" width="11" height="11"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="13" y="13" width="7" height="7"/>
  </g>
  <!-- 描边与斜角段 -->
  <g fill="var(--sp-edge)">
    <rect x="15" y="8" width="2" height="3"/>
    <rect x="8" y="15" width="3" height="2"/>
    <rect x="21" y="15" width="3" height="2"/>
    <rect x="15" y="21" width="2" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="14" y="14" width="5" height="5"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="15" y="15" width="3" height="3"/>
  </g>
  <!-- 角色色站点 architect -->
  <g fill="var(--role-architect-soft)">
    <rect x="15" y="4" width="2" height="2"/>
  </g>
  <!-- 角色色站点 researcher -->
  <g fill="var(--role-researcher-soft)">
    <rect x="23" y="9" width="2" height="2"/>
  </g>
  <!-- 角色色站点 frontend -->
  <g fill="var(--role-frontend-soft)">
    <rect x="26" y="18" width="2" height="2"/>
  </g>
  <!-- 角色色站点 backend -->
  <g fill="var(--role-backend-soft)">
    <rect x="20" y="26" width="2" height="2"/>
  </g>
  <!-- 角色色站点 security -->
  <g fill="var(--role-security-soft)">
    <rect x="10" y="26" width="2" height="2"/>
  </g>
  <!-- 角色色站点 docs -->
  <g fill="var(--role-docs-soft)">
    <rect x="4" y="18" width="2" height="2"/>
  </g>
  <!-- 角色色站点 verifier -->
  <g fill="var(--role-verifier-soft)">
    <rect x="6" y="9" width="2" height="2"/>
  </g>
    `,
    bodyCompact: null,
  },
}

export interface PresetSprite {
  id: string
  name: string
  /** 适配岗位（如「构建/CI、运维」）。 */
  fitting: string
  body: string
  bodyCompact: string
}

/** 12 套无色几何预设：同一 body 可在任意 accent 下通过 `--sp-*` 上色。 */
export const PRESET_SPRITES: readonly PresetSprite[] = [
  {
    id: 'gear',
    name: "齿轮",
    fitting: "构建/CI、运维",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="8" y="8" width="16" height="16"/>
    <rect x="13" y="3" width="6" height="5"/>
    <rect x="13" y="24" width="6" height="5"/>
    <rect x="3" y="13" width="5" height="6"/>
    <rect x="24" y="13" width="5" height="6"/>
    <rect x="5" y="5" width="5" height="5"/>
    <rect x="22" y="5" width="5" height="5"/>
    <rect x="5" y="22" width="5" height="5"/>
    <rect x="22" y="22" width="5" height="5"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="12" y="12" width="8" height="8"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="13" y="13" width="6" height="6"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="9" y="9" width="2" height="2"/>
    <rect x="21" y="9" width="2" height="2"/>
    <rect x="9" y="21" width="2" height="2"/>
    <rect x="21" y="21" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="8" y="8" width="16" height="1"/>
  </g>
  <!-- 瞳孔 / 锁孔高光 -->
  <g fill="var(--sp-glint)">
    <rect x="15" y="15" width="2" height="2"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="7" y="7" width="18" height="18"/>
    <rect x="13" y="3" width="6" height="5"/>
    <rect x="13" y="24" width="6" height="5"/>
    <rect x="3" y="13" width="5" height="6"/>
    <rect x="24" y="13" width="5" height="6"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="12" y="12" width="8" height="8"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="14" y="14" width="4" height="4"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="9" y="9" width="3" height="3"/>
    <rect x="20" y="9" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'terminal',
    name: "终端",
    fitting: "脚本、命令行",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="2" y="4" width="28" height="21"/>
    <rect x="4" y="24" width="24" height="2"/>
    <rect x="13" y="25" width="6" height="3"/>
    <rect x="8" y="28" width="16" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="4" y="7" width="24" height="16"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="7" y="11" width="2" height="2"/>
    <rect x="9" y="13" width="2" height="2"/>
    <rect x="11" y="15" width="2" height="2"/>
    <rect x="14" y="18" width="6" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="22" y="16" width="4" height="4"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="4" y="7" width="24" height="1"/>
    <rect x="8" y="28" width="16" height="1"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="2" y="5" width="28" height="19"/>
    <rect x="11" y="25" width="10" height="4"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="5" y="8" width="22" height="13"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="8" y="12" width="3" height="3"/>
    <rect x="11" y="15" width="3" height="3"/>
    <rect x="16" y="19" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="24" y="17" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'database',
    name: "数据库",
    fitting: "数据、迁移",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="6" y="4" width="20" height="3"/>
    <rect x="4" y="7" width="24" height="5"/>
    <rect x="4" y="12" width="24" height="12"/>
    <rect x="6" y="24" width="20" height="3"/>
    <rect x="8" y="27" width="16" height="2"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="6" y="8" width="20" height="2"/>
    <rect x="6" y="14" width="20" height="2"/>
    <rect x="6" y="20" width="20" height="2"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="5" y="9" width="6" height="2"/>
    <rect x="5" y="15" width="5" height="2"/>
    <rect x="5" y="21" width="5" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="22" y="9" width="3" height="2"/>
    <rect x="22" y="15" width="3" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="15" y="12" width="2" height="12"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="7" y="2" width="18" height="3"/>
    <rect x="5" y="4" width="22" height="24"/>
    <rect x="8" y="26" width="16" height="2"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="7" y="10" width="18" height="3"/>
    <rect x="7" y="18" width="18" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="8" y="13" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="20" y="13" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'table',
    name: "表格",
    fitting: "数据录入、报表",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="4" y="4" width="24" height="2"/>
    <rect x="3" y="6" width="26" height="21"/>
    <rect x="3" y="27" width="4" height="2"/>
    <rect x="25" y="27" width="4" height="2"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="5" y="8" width="22" height="17"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="5" y="8" width="22" height="4"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="11" y="12" width="2" height="13"/>
    <rect x="18" y="12" width="2" height="13"/>
    <rect x="5" y="16" width="22" height="2"/>
    <rect x="5" y="22" width="22" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="11" y="8" width="1" height="4"/>
    <rect x="18" y="8" width="1" height="4"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="4" y="3" width="24" height="3"/>
    <rect x="3" y="6" width="26" height="21"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="6" y="9" width="20" height="15"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="6" y="9" width="20" height="5"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="13" y="14" width="2" height="10"/>
    <rect x="6" y="18" width="20" height="2"/>
  </g>
      `,
  },
  {
    id: 'magnifier',
    name: "放大镜",
    fitting: "检索、审计",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="6" y="3" width="16" height="3"/>
    <rect x="4" y="6" width="20" height="4"/>
    <rect x="3" y="10" width="22" height="10"/>
    <rect x="5" y="20" width="18" height="4"/>
    <rect x="8" y="24" width="12" height="2"/>
    <rect x="22" y="22" width="4" height="4"/>
    <rect x="25" y="25" width="4" height="4"/>
    <rect x="28" y="28" width="3" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="6" y="6" width="16" height="16"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="8" y="8" width="3" height="8"/>
    <rect x="11" y="8" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="24" y="24" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="6" y="6" width="16" height="1"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="5" y="5" width="18" height="4"/>
    <rect x="4" y="9" width="20" height="11"/>
    <rect x="6" y="20" width="16" height="4"/>
    <rect x="21" y="21" width="5" height="5"/>
    <rect x="26" y="26" width="4" height="4"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="7" y="9" width="14" height="14"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="9" y="11" width="4" height="7"/>
  </g>
      `,
  },
  {
    id: 'cloud',
    name: "云",
    fitting: "部署、同步",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="10" y="4" width="9" height="3"/>
    <rect x="7" y="7" width="18" height="4"/>
    <rect x="4" y="11" width="24" height="7"/>
    <rect x="7" y="18" width="16" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="8" y="9" width="16" height="7"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="14" y="23" width="4" height="5"/>
    <rect x="10" y="27" width="12" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="9" y="13" width="3" height="3"/>
    <rect x="20" y="13" width="3" height="3"/>
    <rect x="24" y="15" width="3" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="9" y="8" width="14" height="1"/>
    <rect x="4" y="11" width="24" height="1"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="8" y="5" width="16" height="4"/>
    <rect x="5" y="9" width="22" height="8"/>
    <rect x="8" y="17" width="16" height="4"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="8" y="10" width="16" height="5"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="14" y="22" width="4" height="5"/>
    <rect x="10" y="26" width="12" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="10" y="12" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'cube',
    name: "立方体",
    fitting: "架构、模块",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="12" y="3" width="8" height="2"/>
    <rect x="9" y="5" width="14" height="2"/>
    <rect x="6" y="7" width="20" height="2"/>
    <rect x="4" y="9" width="24" height="2"/>
    <rect x="4" y="11" width="12" height="4"/>
    <rect x="5" y="15" width="11" height="6"/>
    <rect x="7" y="21" width="9" height="6"/>
    <rect x="10" y="27" width="6" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="16" y="9" width="12" height="6"/>
    <rect x="16" y="15" width="11" height="6"/>
    <rect x="16" y="21" width="9" height="6"/>
    <rect x="16" y="27" width="6" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="12" y="5" width="8" height="3"/>
    <rect x="16" y="8" width="2" height="22"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="6" y="12" width="3" height="3"/>
    <rect x="9" y="18" width="3" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="4" y="9" width="24" height="1"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="9" y="6" width="14" height="3"/>
    <rect x="6" y="9" width="20" height="3"/>
    <rect x="6" y="12" width="10" height="10"/>
    <rect x="8" y="22" width="8" height="6"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="16" y="12" width="10" height="10"/>
    <rect x="16" y="22" width="8" height="6"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="15" y="9" width="2" height="19"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="8" y="14" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'flask',
    name: "烧瓶",
    fitting: "实验、测试",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="11" y="2" width="10" height="2"/>
    <rect x="13" y="4" width="6" height="5"/>
    <rect x="11" y="9" width="10" height="3"/>
    <rect x="9" y="12" width="14" height="4"/>
    <rect x="7" y="16" width="18" height="4"/>
    <rect x="5" y="20" width="22" height="4"/>
    <rect x="4" y="24" width="24" height="4"/>
    <rect x="5" y="28" width="22" height="2"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="7" y="21" width="18" height="4"/>
    <rect x="5" y="25" width="22" height="2"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="12" y="17" width="3" height="3"/>
    <rect x="17" y="13" width="3" height="3"/>
    <rect x="9" y="12" width="2" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="20" y="11" width="3" height="2"/>
    <rect x="21" y="15" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="6" y="22" width="2" height="5"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="13" y="3" width="6" height="6"/>
    <rect x="9" y="9" width="14" height="5"/>
    <rect x="5" y="14" width="22" height="12"/>
    <rect x="6" y="26" width="20" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="8" y="20" width="16" height="7"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="12" y="16" width="4" height="4"/>
    <rect x="18" y="11" width="3" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="22" y="8" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'megaphone',
    name: "喇叭",
    fitting: "通知、运营",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="24" y="6" width="4" height="20"/>
    <rect x="20" y="8" width="5" height="16"/>
    <rect x="16" y="11" width="5" height="10"/>
    <rect x="12" y="14" width="4" height="6"/>
    <rect x="8" y="16" width="4" height="4"/>
    <rect x="9" y="23" width="5" height="7"/>
    <rect x="11" y="21" width="3" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="25" y="9" width="2" height="14"/>
    <rect x="17" y="12" width="2" height="8"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="10" y="25" width="3" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="28" y="8" width="2" height="5"/>
    <rect x="28" y="15" width="2" height="5"/>
    <rect x="30" y="11" width="2" height="4"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="24" y="6" width="1" height="20"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="22" y="5" width="6" height="22"/>
    <rect x="16" y="8" width="6" height="16"/>
    <rect x="11" y="12" width="5" height="8"/>
    <rect x="10" y="20" width="5" height="9"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="24" y="9" width="3" height="14"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="11" y="24" width="3" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="29" y="10" width="3" height="4"/>
    <rect x="29" y="18" width="3" height="4"/>
  </g>
      `,
  },
  {
    id: 'clipboard',
    name: "剪贴板",
    fitting: "流程、验收",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="5" y="4" width="22" height="26"/>
    <rect x="11" y="2" width="10" height="6"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="7" y="8" width="18" height="20"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="13" y="3" width="6" height="2"/>
    <rect x="10" y="12" width="3" height="2"/>
    <rect x="13" y="14" width="4" height="2"/>
    <rect x="10" y="19" width="3" height="2"/>
    <rect x="13" y="21" width="4" height="2"/>
    <rect x="10" y="26" width="3" height="2"/>
    <rect x="13" y="28" width="4" height="2"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="24" y="5" width="2" height="2"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="18" y="13" width="5" height="2"/>
    <rect x="18" y="20" width="5" height="2"/>
    <rect x="18" y="27" width="5" height="2"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="4" y="4" width="24" height="26"/>
    <rect x="11" y="1" width="10" height="5"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="7" y="9" width="18" height="19"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="11" y="14" width="4" height="3"/>
    <rect x="15" y="17" width="6" height="3"/>
    <rect x="11" y="23" width="4" height="3"/>
    <rect x="15" y="26" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="23" y="7" width="3" height="3"/>
  </g>
      `,
  },
  {
    id: 'wrench',
    name: "扳手",
    fitting: "修复、维护",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="20" y="2" width="6" height="6"/>
    <rect x="18" y="5" width="6" height="6"/>
    <rect x="16" y="8" width="6" height="6"/>
    <rect x="14" y="11" width="6" height="6"/>
    <rect x="12" y="14" width="6" height="6"/>
    <rect x="10" y="17" width="6" height="6"/>
    <rect x="8" y="20" width="6" height="6"/>
    <rect x="24" y="2" width="5" height="4"/>
    <rect x="24" y="9" width="5" height="4"/>
    <rect x="20" y="4" width="4" height="7"/>
    <rect x="2" y="20" width="9" height="3"/>
    <rect x="1" y="23" width="11" height="4"/>
    <rect x="2" y="27" width="9" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="5" y="24" width="4" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="19" y="4" width="3" height="3"/>
    <rect x="15" y="10" width="3" height="3"/>
    <rect x="11" y="16" width="3" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="26" y="2" width="2" height="3"/>
    <rect x="3" y="24" width="2" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="24" y="7" width="4" height="1"/>
    <rect x="20" y="4" width="4" height="1"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="19" y="8" width="7" height="7"/>
    <rect x="15" y="13" width="7" height="7"/>
    <rect x="11" y="18" width="7" height="7"/>
    <rect x="24" y="2" width="6" height="4"/>
    <rect x="24" y="9" width="6" height="4"/>
    <rect x="20" y="4" width="4" height="7"/>
    <rect x="3" y="20" width="8" height="3"/>
    <rect x="2" y="23" width="9" height="4"/>
    <rect x="3" y="27" width="8" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="5" y="24" width="3" height="3"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="17" y="13" width="3" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="25" y="2" width="2" height="3"/>
  </g>
      `,
  },
  {
    id: 'robot',
    name: "机器人",
    fitting: "通用自定义",
    body: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="15" y="1" width="2" height="5"/>
    <rect x="7" y="6" width="18" height="14"/>
    <rect x="9" y="21" width="14" height="7"/>
    <rect x="4" y="21" width="4" height="7"/>
    <rect x="24" y="21" width="4" height="7"/>
    <rect x="11" y="28" width="4" height="3"/>
    <rect x="17" y="28" width="4" height="3"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="9" y="8" width="14" height="10"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="12" y="11" width="8" height="4"/>
    <rect x="13" y="22" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="14" y="0" width="4" height="2"/>
    <rect x="5" y="23" width="2" height="3"/>
    <rect x="25" y="23" width="2" height="3"/>
  </g>
  <!-- 高反差细线 / 轮毂 -->
  <g fill="var(--sp-detail)">
    <rect x="12" y="17" width="8" height="1"/>
    <rect x="9" y="21" width="14" height="1"/>
  </g>
      `,
    bodyCompact: `
  <!-- 主体剪影壳体 -->
  <g fill="var(--sp-shell)">
    <rect x="14" y="1" width="4" height="5"/>
    <rect x="6" y="6" width="20" height="14"/>
    <rect x="9" y="20" width="14" height="8"/>
  </g>
  <!-- 内凹面板 / 阴影 -->
  <g fill="var(--sp-deep)">
    <rect x="9" y="9" width="14" height="8"/>
  </g>
  <!-- 主强调色标记 -->
  <g fill="var(--sp-decor)">
    <rect x="12" y="11" width="8" height="4"/>
    <rect x="13" y="22" width="6" height="3"/>
  </g>
  <!-- 次强调色标记 -->
  <g fill="var(--sp-decor2)">
    <rect x="13" y="0" width="6" height="2"/>
  </g>
      `,
  },
]

export const PRESET_SPRITE_IDS = PRESET_SPRITES.map((preset) => preset.id)

export interface BodyForOptions {
  /** true = 24px 简化 body（有 compact 时生效）。 */
  compact?: boolean
}

/**
 * 尺寸/角色 → body 的唯一选择点（对齐源文件 `bodyFor(roleId, size)`）。
 * 未知角色返回空串，由调用方显示占位而不是抛错（空态不崩）。
 */
export function bodyFor(role: SpriteRoleId | string, options: BodyForOptions = {}): string {
  const sprite = ROLE_SPRITES[role as SpriteRoleId]
  if (sprite === undefined) {
    return ''
  }
  if (options.compact === true && sprite.bodyCompact !== null) {
    return sprite.bodyCompact
  }
  return sprite.body
}

/** 该角色是否有 24px compact 版本。 */
export function hasCompactBody(role: SpriteRoleId | string): boolean {
  const sprite = ROLE_SPRITES[role as SpriteRoleId]
  return sprite !== undefined && sprite.bodyCompact !== null
}
