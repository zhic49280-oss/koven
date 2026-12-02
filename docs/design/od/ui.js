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

  /* 「全部」聚合徽记的中性青绿 token：跟随主题 accent，不再依赖 ROLE_CATALOG 是否存在
     id === "all" 的条目（P0-01 的 SPRITE_BODIES.all 是唯一几何来源）。 */
  var AGGREGATE_TOKENS = {
    shell: "var(--ds-accent)",
    deep: "var(--ds-accent-hover)",
    edge: "var(--ds-accent-soft)",
    decor: "var(--ds-accent)",
    decor2: "var(--ds-accent-soft)",
    detail: "var(--ds-accent-fg)",
    glint: "var(--ds-accent-fg)"
  };

  /* 单体精灵：size 24 -> 优先 compact 几何；32/48 -> 标准几何 */
  function sprite(id, opts) {
    opts = opts || {};
    var size = opts.size || 32;
    var activity = opts.activity || "idle";
    var theme = opts.theme || document.body.getAttribute("data-theme") || "light";
    var role = roleById(id);
    var aggregate = id === "all" || !!(role && role.aggregate);
    var compact = !aggregate && size <= 24 && D.SPRITE_BODIES_COMPACT && D.SPRITE_BODIES_COMPACT[id];
    var body = compact ? D.SPRITE_BODIES_COMPACT[id] : (D.SPRITE_BODIES && D.SPRITE_BODIES[id]);
    if (!body) return "";
    var vars;
    if (aggregate) {
      var a = AGGREGATE_TOKENS;
      vars = [
        "--sprite-size:" + size + "px",
        "--sp-shell:" + a.shell, "--sp-deep:" + a.deep, "--sp-edge:" + a.edge,
        "--sp-decor:" + a.decor, "--sp-decor2:" + a.decor2,
        "--sp-detail:" + a.detail, "--sp-glint:" + a.glint
      ].join(";");
    } else {
      if (!role) return "";
      var t = role.tokens[theme];
      vars = [
        "--sprite-size:" + size + "px",
        "--sp-shell:" + role.silhouette[theme],
        "--sp-deep:" + t.deep, "--sp-edge:" + t.edge, "--sp-decor:" + t.decor,
        "--sp-decor2:" + t.decor2, "--sp-detail:" + t.detail, "--sp-glint:" + t.glint
      ].join(";");
    }
    return '<span class="ds-sprite" data-role="' + id + '" data-size="' + size + '" data-activity="' + activity + '"' +
      ' data-compact="' + (compact ? "true" : "false") + '" style="' + vars + '">' +
      '<svg viewBox="0 0 32 32" width="' + size + '" height="' + size + '" shape-rendering="crispEdges" role="img" aria-label="' +
      (role ? role.title : "All") + '">' + body + '</svg>' + (D.ACTIVITY_OVERLAYS[activity] || "") + '</span>';
  }

  function setTheme(name) {
    document.body.setAttribute("data-theme", name);
  }

  var UI = { sprite: sprite, setTheme: setTheme, role: roleById, data: D };
  global.UI = UI;
})(window);
