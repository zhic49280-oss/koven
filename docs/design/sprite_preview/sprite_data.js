/* =============================================================================
   Dev Swarm Desktop — P0-01 sprite single source of truth
   Role: ROLE_CATALOG / SPRITE_BODIES / PRESET_SPRITES / ACTIVITY_KEYFRAMES
   Contract: viewBox="0 0 32 32", integer <rect>, shape-rendering="crispEdges",
   fills are CSS custom properties (--sp-*) so one body serves Light + Dark.
   Consumed by: docs/design/sprite_preview/index.html, preview.css,
   scripts/check_sprite_contrast.py (regex/plain-text parse, never executed).
   ============================================================================= */

(function (global) {
  "use strict";

  var ACTIVITY_KINDS = ["reading", "writing", "running_cmd", "searching", "thinking", "blocked", "idle", "done"];

  var THEME_TOKENS = {
    light: { canvas: "#f2f5f9", surface: "#ffffff", text: "#0f172a", accent: "#0f766e",
             beam: "#0f766e", ring: "#0f766e", cursor: "#0f766e", warn: "#b45309",
             done: "#0f766e", idle: "#475569" },
    dark: { canvas: "#0b0f16", surface: "#111722", text: "#e6edf6", accent: "#2dd4bf",
             beam: "#5eead4", ring: "#2dd4bf", cursor: "#5eead4", warn: "#fbbf24",
             done: "#2dd4bf", idle: "#94a3b8" },
  };

  /* 7 roles + All crest.  silhouette = the theme-polarity shell that carries the outline;
     tokens = the 6 other fills used inside SPRITE_BODIES.
     P0-01.4 (user decision A): every role shell is hue-shifted into its own accent family so
     the 32px roster is readable by colour alone. The shell hue is NOT stored here — the gate
     derives it from the hex (HSV) and requires |shellHue - accentHue| <= 12 deg plus >= 15 deg
     pairwise separation inside each theme group. See docs/design/sprite_tokens.md §7.4. */
  var ROLE_CATALOG = [
    {
      id: "architect",
      name: "总控",
      title: "Architect",
      label: "architect",
      tone: "帝王琥珀金",
      signature: "高耸三尖王冠 + 指挥权杖",
      signatureNote: "三尖王冠压顶、右手竖持权杖到底，肩线最宽，剪影呈「冠 + 杖」非对称轮廓。",
      accent: "#d97706",
      accentSoft: "#fbbf24",
      accentDeep: "#78350f",
      hue: 32.1,
      silhouette: { light: "#402404", dark: "#f7d49a" },
      tokens: {
        light: { deep: "#140e04", edge: "#856415", decor: "#fbbf24",
                 decor2: "#2dd4bf", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#e5cfa9", edge: "#b78b58", decor: "#78350f",
                 decor2: "#134e4a", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "researcher",
      name: "侦察",
      title: "Researcher",
      label: "researcher",
      tone: "冰川青蓝",
      signature: "雷达猫头鹰",
      signatureNote: "双侧展开的翼状耳簇 + 头顶雷达天线横杆 + 两枚同心圆环目镜，剪影呈「展翼」横向轮廓。",
      accent: "#0284c7",
      accentSoft: "#38bdf8",
      accentDeep: "#0c4a6e",
      hue: 200.4,
      silhouette: { light: "#06303f", dark: "#a6dcf7" },
      tokens: {
        light: { deep: "#060e15", edge: "#1f6384", decor: "#38bdf8",
                 decor2: "#f59e0b", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#c5dae9", edge: "#729cb7", decor: "#0c4a6e",
                 decor2: "#92400e", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "frontend",
      name: "前端",
      title: "Frontend",
      label: "frontend",
      tone: "霓虹洋红粉",
      signature: "棱镜调色盘 + 斜角画笔",
      signatureNote: "左下圆角调色盘块 + 右上 45° 斜插画笔，剪影呈「团块 + 斜棒」组合。",
      accent: "#db2777",
      accentSoft: "#f472b6",
      accentDeep: "#9f1239",
      hue: 333.3,
      silhouette: { light: "#3d0920", dark: "#f7bcd3" },
      tokens: {
        light: { deep: "#150409", edge: "#863863", decor: "#f472b6",
                 decor2: "#38bdf8", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#e7c6d3", edge: "#c775a2", decor: "#9f1239",
                 decor2: "#075985", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "backend",
      name: "后端",
      title: "Backend",
      label: "backend",
      tone: "深邃电光紫",
      signature: "咬合双齿轮 + 机架灯",
      signatureNote: "左侧细高机架塔 + 中部大齿轮 + 右下小齿轮，剪影呈「塔 + 双齿」三段起伏。",
      accent: "#6d28d9",
      accentSoft: "#a78bfa",
      accentDeep: "#4c1d95",
      hue: 263.4,
      silhouette: { light: "#240d40", dark: "#ceb0ff" },
      tokens: {
        light: { deep: "#0d0819", edge: "#58478a", decor: "#a78bfa",
                 decor2: "#34d399", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#cfc8e6", edge: "#937bc2", decor: "#4c1d95",
                 decor2: "#065f46", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "security",
      name: "安全",
      title: "Security",
      label: "security",
      tone: "翡翠碧绿",
      signature: "菱形护盾 + 锁芯",
      signatureNote: "上下收尖的菱形护盾外框 + 中央挂锁徽记，剪影为唯一「纵向菱形」轮廓。",
      accent: "#059669",
      accentSoft: "#34d399",
      accentDeep: "#064e3b",
      hue: 161.4,
      silhouette: { light: "#06382a", dark: "#a7f0d3" },
      tokens: {
        light: { deep: "#03120d", edge: "#1b7152", decor: "#34d399",
                 decor2: "#fbbf24", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#c0dcd3", edge: "#6b9f91", decor: "#064e3b",
                 decor2: "#78350f", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "docs",
      name: "文档",
      title: "Docs",
      label: "docs",
      tone: "皇家钴蓝",
      signature: "羽毛笔 + 折角卷轴",
      signatureNote: "左侧卷轴纸面 + 底端加宽卷筒 + 右上折角与斜插羽毛笔，剪影「下宽上窄」。",
      accent: "#2563eb",
      accentSoft: "#60a5fa",
      accentDeep: "#1e3a8a",
      hue: 221.2,
      silhouette: { light: "#0a1c4e", dark: "#b8c9f7" },
      tokens: {
        light: { deep: "#060c1c", edge: "#31568d", decor: "#60a5fa",
                 decor2: "#fbbf24", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#c7d3ea", edge: "#7a90c2", decor: "#1e3a8a",
                 decor2: "#78350f", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "verifier",
      name: "验收",
      title: "Verifier",
      label: "verifier",
      tone: "警示猩红",
      signature: "红外目镜 + 对勾印章",
      signatureNote: "顶部横贯全宽的战术目镜带 + 两侧绑带 + 底部印台对勾，剪影「T 形头 + 方形印」。",
      accent: "#dc2626",
      accentSoft: "#f87171",
      accentDeep: "#7f1d1d",
      hue: 0.0,
      silhouette: { light: "#3d0a0a", dark: "#f7b3b3" },
      tokens: {
        light: { deep: "#150606", edge: "#843838", decor: "#f87171",
                 decor2: "#34d399", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#e5c6c6", edge: "#ba7979", decor: "#7f1d1d",
                 decor2: "#065f46", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
    {
      id: "all",
      name: "全部",
      title: "All",
      label: "all",
      tone: "工程青绿聚合徽章",
      signature: "星座徽章（7 站点环绕 + 中心枢纽）",
      signatureNote: "中心方形枢纽 + 七个角色色站点沿轨道环绕，用于 All / @all 过滤与广播。",
      accent: "#0f766e",
      accentSoft: "#5eead4",
      accentDeep: "#134e4a",
      hue: 175.0,
      silhouette: { light: "#111a26", dark: "#b9c6d6" },
      aggregate: true,
      tokens: {
        light: { deep: "#090e15", edge: "#347874", decor: "#2dd4bf",
                 decor2: "#5eead4", detail: "#f8fafc", glint: "#0b1220" },
        dark: { deep: "#cfd8e3", edge: "#7f9ca5", decor: "#0f766e",
                 decor2: "#134e4a", detail: "#0b1220", glint: "#f8fafc" },
      },
      states: ACTIVITY_KINDS.slice(),
    },
  ];

  /* 32x32 pixel-vector bodies. Every rect is integer-aligned inside 0..32 so the
     shape stays crisp at 24 / 32 / 48 CSS px (1 unit = 0.75 / 1 / 1.5 px). */
  var SPRITE_BODIES = {
    /* architect */
    architect: `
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
    /* researcher */
    researcher: `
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
    /* frontend */
    frontend: `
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
    /* backend */
    backend: `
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
    /* security */
    security: `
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
    /* docs */
    docs: `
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
    /* verifier */
    verifier: `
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
    /* all */
    all: `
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
  <!-- 角色色站点 #fbbf24 -->
  <g fill="#fbbf24">
    <rect x="15" y="4" width="2" height="2"/>
  </g>
  <!-- 角色色站点 #38bdf8 -->
  <g fill="#38bdf8">
    <rect x="23" y="9" width="2" height="2"/>
  </g>
  <!-- 角色色站点 #f472b6 -->
  <g fill="#f472b6">
    <rect x="26" y="18" width="2" height="2"/>
  </g>
  <!-- 角色色站点 #a78bfa -->
  <g fill="#a78bfa">
    <rect x="20" y="26" width="2" height="2"/>
  </g>
  <!-- 角色色站点 #34d399 -->
  <g fill="#34d399">
    <rect x="10" y="26" width="2" height="2"/>
  </g>
  <!-- 角色色站点 #60a5fa -->
  <g fill="#60a5fa">
    <rect x="4" y="18" width="2" height="2"/>
  </g>
  <!-- 角色色站点 #f87171 -->
  <g fill="#f87171">
    <rect x="6" y="9" width="2" height="2"/>
  </g>
    `,
  };

  /* ---------------------------------------------------------------------------
     24px compact bodies (P0-01.2).

     At 24 CSS px one grid unit is 0.75 px, so the 32x32 standard bodies degrade
     the brand marks into mush. These bodies are a *redrawn* small-size geometry,
     not a scale-down:

       * only big masses survive: every rect is >= 2 units wide AND >= 2 units tall
       * the whole sprite uses 3..6 fill layers (a layer == one visual mass colour)
       * rect count stays <= 60% of the standard body (proof of simplification)
       * signature marks (data-sig="<part>") grow: their tight bbox must cover
         >= 25% of the 32x32 sprite area (see COMPACT_META + check_sprite_contrast.py)

     `all` keeps its standard geometry at 24px: the crest needs 7 identity hexes on
     the orbit, which would blow the 3..6 layer budget, and it is a filter-tab
     crest rather than a role avatar.
     --------------------------------------------------------------------------- */
  var SPRITE_BODIES_COMPACT = {
    /* frontend · 大调色盘 + 3 枚大颜料点 + 斜杖笔 */
    frontend: `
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
    /* backend · 两个大齿轮（咬合）+ 机架灯 */
    backend: `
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
    /* architect · 三尖王冠 + 权杖 */
    architect: `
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
    /* researcher · 雷达猫头鹰 */
    researcher: `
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
    /* security · 菱形护盾 + 锁 */
    security: `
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
    /* docs · 卷轴 + 火漆 */
    docs: `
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
    /* verifier · 目镜带 + 对勾印台 */
    verifier: `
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
  };

  /* Declared signature sets for the compact bodies: the parts that must stay
     big enough to be recognisable at 24px. `signatureBBox` is the tight bbox of
     the tagged rects, locked here so the gate can detect silent shrinking. */
  var COMPACT_META = {
    frontend: {
      signatureParts: ["dots", "brush"],
      signatureBBox: { x: 6, y: 3, w: 26, h: 17 },
      note: "3 枚 4x4 颜料点 + 45° 斜杖笔（5x5 阶梯），组合成本角色独占的「画/调色」标志。",
    },
    backend: {
      signatureParts: ["gear-big", "gear-small", "rack-light"],
      signatureBBox: { x: 2, y: 1, w: 29, h: 30 },
      note: "12x12 大齿轮（4x4 四向齿 + 6x6 轮毂）与 8x8 小齿轮（3x3 四向齿）齿顶咬合，加机架灯。",
    },
    architect: {
      signatureParts: ["crown", "scepter"],
      signatureBBox: { x: 6, y: 0, w: 25, h: 28 },
      note: "三尖王冠越出头部 + 右侧权杖贯穿到底，冠杖轴构成非对称剪影。",
    },
    researcher: {
      signatureParts: ["radar", "eyes", "wings"],
      signatureBBox: { x: 2, y: 2, w: 28, h: 22 },
      note: "头顶雷达横杆 + 两枚 6x6 目镜 + 双侧机翼，展翼横向轮廓。",
    },
    security: {
      signatureParts: ["shield", "lock"],
      signatureBBox: { x: 5, y: 2, w: 22, h: 28 },
      note: "上下收尖的菱形盾体 + 中央 8x6 锁体，唯一纵向菱形轮廓。",
    },
    docs: {
      signatureParts: ["scroll", "fold", "seal"],
      signatureBBox: { x: 3, y: 3, w: 24, h: 26 },
      note: "纸面 + 下宽卷筒 + 折角翻片 + 火漆印，「下宽上窄」轮廓。",
    },
    verifier: {
      signatureParts: ["goggles", "eyes", "stamp", "check"],
      signatureBBox: { x: 2, y: 6, w: 28, h: 24 },
      note: "全宽目镜带 + 两枚 8x4 红外目 + 印台对勾，T 形头 + 方形印。",
    },
  };

  /* ---------------------------------------------------------------------------
     PRESET_SPRITES (07 §4 · 预设精灵库)

     12 colourless preset bodies for the "add role" wizard. They are geometry
     only: every fill is a --sp-* token, so ONE body renders under ANY accent
     (see presetPalette() below). Same contract as SPRITE_BODIES:
     viewBox 0 0 32 32, integer rects, crispEdges. bodyCompact is the 24px
     redraw: every rect >= 2x2 units and rect count <= 60% of the standard body.
     --------------------------------------------------------------------------- */
  var PRESET_SPRITES = [
    {
      id: "gear",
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
      id: "terminal",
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
      id: "database",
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
      id: "table",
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
      id: "magnifier",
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
      id: "cloud",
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
      id: "cube",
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
      id: "flask",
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
      id: "megaphone",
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
      id: "clipboard",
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
      id: "wrench",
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
      id: "robot",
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
  ];

  /* Accent -> --sp-* ladder for presets. Light theme: deep shell + bright decor;
     dark theme: pale shell + deep decor (same polarity as ROLE_CATALOG). Only
     HSL lightness targets live here — hue and saturation come from the role's
     accent, so a preset can wear any hue. check_sprite_contrast.py parses these
     numbers and re-derives the palettes to gate 4.5:1 / 3.0:1. */
  var PRESET_PALETTE_STEPS = {
    light: { shellL: 0.22, deepL: 0.11, edgeL: 0.42, decorL: 0.64, decor2L: 0.80 },
    dark: { shellL: 0.80, deepL: 0.70, edgeL: 0.55, decorL: 0.30, decor2L: 0.22 },
  };

  function hexToHsl(hex) {
    var n = parseInt(hex.replace("#", ""), 16);
    var r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
    var mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
    var h = 0, s = 0, l = (mx + mn) / 2;
    if (d !== 0) {
      s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
      if (mx === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6;
      else if (mx === g) h = ((b - r) / d + 2) / 6;
      else h = ((r - g) / d + 4) / 6;
    }
    return [h * 360, s, l];
  }

  function hue2rgb(p, q, t) {
    if (t < 0) t += 1;
    if (t > 1) t -= 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
  }

  function hslToHex(h, s, l) {
    h = (((h % 360) + 360) % 360) / 360;
    var r, g, b;
    if (s === 0) {
      r = g = b = l;
    } else {
      var q = l < 0.5 ? l * (1 + s) : l + s - l * s;
      var p = 2 * l - q;
      r = hue2rgb(p, q, h + 1 / 3);
      g = hue2rgb(p, q, h);
      b = hue2rgb(p, q, h - 1 / 3);
    }
    var to = function (v) {
      var c = Math.max(0, Math.min(255, Math.round(v * 255))).toString(16);
      return c.length === 1 ? "0" + c : c;
    };
    return "#" + to(r) + to(g) + to(b);
  }

  /* presetPalette("#0891b2") -> { light: {shell, deep, ...}, dark: {...} }.
     The page and the add-role wizard both call THIS, so an accent never gets a
     second, hand-tuned colour set. */
  function presetPalette(accent) {
    var hsl = hexToHsl(accent);
    var hue = hsl[0];
    var sat = Math.max(0.35, Math.min(0.9, hsl[1]));
    var out = {};
    ["light", "dark"].forEach(function (theme) {
      var st = PRESET_PALETTE_STEPS[theme];
      out[theme] = {
        shell: hslToHex(hue, sat, st.shellL),
        deep: hslToHex(hue, sat, st.deepL),
        edge: hslToHex(hue, sat, st.edgeL),
        decor: hslToHex(hue, sat, st.decorL),
        decor2: hslToHex(hue, sat, st.decor2L),
        detail: theme === "light" ? "#f8fafc" : "#0b1220",
        glint: theme === "light" ? "#0b1220" : "#f8fafc",
      };
    });
    return out;
  }

  /* Geometry chooser: the only place that decides which body a size renders.
     24px gets the compact body when one exists, everything else the standard. */
  function bodyFor(roleId, size) {
    if (size === 24 && Object.prototype.hasOwnProperty.call(SPRITE_BODIES_COMPACT, roleId)) {
      return SPRITE_BODIES_COMPACT[roleId];
    }
    return SPRITE_BODIES[roleId] || "";
  }

  function isCompact(roleId, size) {
    return size === 24 && Object.prototype.hasOwnProperty.call(SPRITE_BODIES_COMPACT, roleId);
  }

  var ACTIVITY_KEYFRAMES = {
    reading: {
      kind: "reading",
      label: "扫读光束",
      keyframes: "ds-act-reading",
      duration: "2.4s",
      easing: "ease-in-out",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-beam",
      reduced: "sp-beam--static",
      description: "横向光束在精灵上自左向右扫过，模拟 read_file / list_dir / git_inspect 的逐行扫读。",
    },
    writing: {
      kind: "writing",
      label: "笔触脉冲",
      keyframes: "ds-act-writing",
      duration: "1.2s",
      easing: "cubic-bezier(.4,0,.6,1)",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-nib",
      reduced: "sp-nib--static",
      description: "笔尖方块 1.2s 呼吸缩放 + 透明度脉冲，对应 write_file / edit_file / delete_file。",
    },
    running_cmd: {
      kind: "running_cmd",
      label: "终端光标闪烁",
      keyframes: "ds-act-cmd-cursor",
      duration: "1s",
      easing: "steps(1,end)",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-cursor",
      reduced: "sp-cursor--static",
      description: "左下终端光标硬切闪烁（steps 保证像素感），配套 ds-act-cmd-scan 扫描线。",
    },
    searching: {
      kind: "searching",
      label: "雷达同心波纹",
      keyframes: "ds-act-radar",
      duration: "2s",
      easing: "cubic-bezier(.2,.8,.3,1)",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-radar",
      reduced: "sp-radar--static",
      description: "两圈同心方环自 0.6 倍扩散至 1.5 倍并淡出，错开 1s，对应 search_code / web_search / web_fetch。",
    },
    thinking: {
      kind: "thinking",
      label: "呼吸脉冲",
      keyframes: "ds-act-breath",
      duration: "2.6s",
      easing: "ease-in-out",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-breath",
      reduced: "sp-breath--static",
      description: "整体光晕 0.94 → 1.04 倍缓慢呼吸，对应 llm.delta 流式思考。",
    },
    blocked: {
      kind: "blocked",
      label: "琥珀告警轻抖",
      keyframes: "ds-act-blocked",
      duration: "0.9s",
      easing: "ease-in-out",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-alert",
      reduced: "sp-alert--static",
      description: "水平 ±1px 轻抖 + 琥珀环脉冲，对应 blocked 卡片与 tool error。",
    },
    idle: {
      kind: "idle",
      label: "zZ 漂浮",
      keyframes: "ds-act-zzz",
      duration: "3.2s",
      easing: "ease-in-out",
      iterations: "infinite",
      delay: "0s",
      overlay: "sp-zzz",
      reduced: "sp-zzz--static",
      description: "两枚 zZ 交错上浮淡出，对应待命 / 排队等待。",
    },
    done: {
      kind: "done",
      label: "青绿完成角标",
      keyframes: "ds-act-done-badge",
      duration: "0.5s",
      easing: "cubic-bezier(.2,.9,.3,1.4)",
      iterations: "1",
      delay: "0s",
      overlay: "sp-done",
      reduced: "sp-done--static",
      description: "右下青绿角标一次性弹入（200ms 内完成），随后 2.4s 低频呼吸保持。",
    },
  };

  var ACTIVITY_OVERLAYS = {
    reading: "<span class=\"sp-beam\" aria-hidden=\"true\"></span>",
    writing: "<span class=\"sp-nib\" aria-hidden=\"true\"></span>",
    running_cmd: "<span class=\"sp-cursor\" aria-hidden=\"true\"></span><span class=\"sp-scan\" aria-hidden=\"true\"></span>",
    searching: "<span class=\"sp-radar\" aria-hidden=\"true\"><i></i><i></i></span>",
    thinking: "<span class=\"sp-breath\" aria-hidden=\"true\"></span>",
    blocked: "<span class=\"sp-alert\" aria-hidden=\"true\"></span>",
    idle: "<span class=\"sp-zzz\" aria-hidden=\"true\"><i>z</i><i>Z</i></span>",
    done: "<span class=\"sp-done\" aria-hidden=\"true\">&#10003;</span>",
  };

  /* Hue-separation gate. The 7 mandated primaries are fixed by 05 §4.1. The
     frontend primary was re-picked to #db2777 (hue 333.3deg) by user decision, so
     the old 13.2deg red/red adjacency is gone: frontend~verifier is now 26.7deg
     and frontend~backend 69.9deg, i.e. every pair clears the 20deg floor.

     Hue is DERIVED from each role's accent hex by the gate (hex_to_hue, HSV);
     the `hue` field on ROLE_CATALOG is only a cached label and must match the
     derived value within 0.6deg.

     There is NO exception mechanism: all 21 primary pairs must stay >= 20deg.
     Any entry in `exceptions` fails the gate — fix the colour, never the rule. */
  var HUE_RULES = {
    minSeparationDeg: 20,
    exceptions: [],
  };

  global.SpriteData = {
    version: "P0-01.3",
    ACTIVITY_KINDS: ACTIVITY_KINDS,
    ROLE_CATALOG: ROLE_CATALOG,
    SPRITE_BODIES: SPRITE_BODIES,
    SPRITE_BODIES_COMPACT: SPRITE_BODIES_COMPACT,
    PRESET_SPRITES: PRESET_SPRITES,
    PRESET_PALETTE_STEPS: PRESET_PALETTE_STEPS,
    presetPalette: presetPalette,
    COMPACT_META: COMPACT_META,
    COMPACT_SIZES: [24],
    bodyFor: bodyFor,
    isCompact: isCompact,
    ACTIVITY_KEYFRAMES: ACTIVITY_KEYFRAMES,
    ACTIVITY_OVERLAYS: ACTIVITY_OVERLAYS,
    THEME_TOKENS: THEME_TOKENS,
    HUE_RULES: HUE_RULES,
  };
})(typeof window !== "undefined" ? window : globalThis);
