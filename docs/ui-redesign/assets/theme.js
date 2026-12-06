/* Koven 主题引导
   在 <head> 同步执行：先把 data-theme 定下来再渲染，避免浅色下闪黑。
   三态：dark / light / system（system 用 prefers-color-scheme 解析成 dark|light）。
   存储键 koven-theme，四页共用；file:// 下 localStorage 可能被禁，降级为默认深色。 */
(function () {
  var KEY = 'koven-theme';
  var root = document.documentElement;

  function readPref() {
    try {
      var v = localStorage.getItem(KEY);
      if (v === 'light' || v === 'dark' || v === 'system') return v;
    } catch (e) {}
    return 'dark';
  }
  function systemTheme() {
    try {
      if (window.matchMedia && matchMedia('(prefers-color-scheme: light)').matches) return 'light';
    } catch (e) {}
    return 'dark';
  }
  function resolve(p) {
    return p === 'system' ? systemTheme() : (p === 'light' ? 'light' : 'dark');
  }
  function apply(p) {
    root.setAttribute('data-theme-pref', p);
    root.setAttribute('data-theme', resolve(p));
    try {
      document.dispatchEvent(new CustomEvent('koven:theme', {
        detail: { pref: p, theme: root.getAttribute('data-theme') }
      }));
    } catch (e) {}
  }

  apply(readPref());

  try {
    if (window.matchMedia) {
      matchMedia('(prefers-color-scheme: light)').addEventListener('change', function () {
        if (readPref() === 'system') apply('system');
      });
    }
  } catch (e) {}

  window.kovenTheme = {
    pref: readPref,
    theme: function () { return root.getAttribute('data-theme'); },
    set: function (p) {
      try { localStorage.setItem(KEY, p); } catch (e) {}
      apply(p);
    },
    /* 单击循环：深 → 浅 → 跟随系统 */
    cycle: function () {
      var order = ['dark', 'light', 'system'];
      var next = order[(order.indexOf(readPref()) + 1) % 3];
      try { localStorage.setItem(KEY, next); } catch (e) {}
      apply(next);
      return next;
    }
  };
})();
