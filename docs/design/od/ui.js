/* Dev Swarm Desktop — OD 视觉稿共享运行时
   依赖: tokens.css + sprites.js（P0-01 定稿数据，window.SpriteData）
   供 od-01.html ~ od-07.html 统一调用，保证 7 张图的精灵/色带/动效完全一致。*/
(function (global) {
  "use strict";
  var D = global.SpriteData;

  function roleById(id) {
    for (var i = 0; i < D.ROLE_CATALOG.length; i++) if (D.ROLE_CATALOG[i].id === id) return D.ROLE_CATALOG[i];
    return null;
  }

  /* 单体精灵：size 24 -> 优先 compact 几何；32/48 -> 标准几何 */
  function sprite(id, opts) {
    opts = opts || {};
    var size = opts.size || 32;
    var activity = opts.activity || "idle";
    var theme = opts.theme || document.body.getAttribute("data-theme") || "light";
    var role = roleById(id);
    if (!role) return "";
    var t = role.tokens[theme];
    var compact = size <= 24 && D.SPRITE_BODIES_COMPACT && D.SPRITE_BODIES_COMPACT[id];
    var body = compact ? D.SPRITE_BODIES_COMPACT[id] : D.SPRITE_BODIES[id];
    var vars = [
      "--sprite-size:" + size + "px",
      "--sp-shell:" + role.silhouette[theme],
      "--sp-deep:" + t.deep, "--sp-edge:" + t.edge, "--sp-decor:" + t.decor,
      "--sp-decor2:" + t.decor2, "--sp-detail:" + t.detail, "--sp-glint:" + t.glint
    ].join(";");
    return '<span class="ds-sprite" data-role="' + id + '" data-size="' + size + '" data-activity="' + activity + '"' +
      ' data-compact="' + (compact ? "true" : "false") + '" style="' + vars + '">' +
      '<svg viewBox="0 0 32 32" width="' + size + '" height="' + size + '" shape-rendering="crispEdges" role="img" aria-label="' +
      role.title + '">' + body + '</svg>' + (D.ACTIVITY_OVERLAYS[activity] || "") + '</span>';
  }

  function setTheme(name) {
    document.body.setAttribute("data-theme", name);
  }

  var UI = { sprite: sprite, setTheme: setTheme, role: roleById, data: D };
  global.UI = UI;
})(window);
