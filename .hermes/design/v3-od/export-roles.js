// 从 sprite_data.js 导出 8 个角色 SVG（浅色主题，颜色内联）
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const SRC = 'docs/design/sprite_preview/sprite_data.js';
const OUT = '.hermes/design/v3-od/roles';

const code = fs.readFileSync(SRC, 'utf8');
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(code, sandbox);
const SD = sandbox.SpriteData || sandbox.globalThis?.SpriteData;
if (!SD) throw new Error('SpriteData not found');

fs.mkdirSync(OUT, { recursive: true });
const report = [];

for (const role of SD.ROLE_CATALOG) {
  const body = SD.SPRITE_BODIES[role.id];
  if (!body) { report.push(`${role.id}: MISSING`); continue; }
  const t = role.tokens.light;
  const vars = {
    '--sp-shell': role.silhouette.light,
    '--sp-deep': t.deep,
    '--sp-edge': t.edge,
    '--sp-decor': t.decor,
    '--sp-decor2': t.decor2 || t.decor,
    '--sp-detail': t.detail,
    '--sp-glint': t.glint,
  };
  let inner = body;
  for (const [k, v] of Object.entries(vars)) inner = inner.split(`var(${k})`).join(v);
  const leftover = (inner.match(/var\(--sp-[a-z0-9-]*\)/g) || []).length;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="32" height="32" shape-rendering="crispEdges" aria-hidden="true">${inner}</svg>`;
  fs.writeFileSync(path.join(OUT, `${role.id}.svg`), svg);
  report.push(`${role.id}: ${svg.length}B rects=${(inner.match(/<rect/g) || []).length} leftoverVar=${leftover}`);
}

console.log(report.join('\n'));
