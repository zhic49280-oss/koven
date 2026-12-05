/* Koven 拟人半身像 · 8 枚预设形态
 * 统一构造：肩线 / 颈 / 头 / 五官 / 发或头饰 / 角色色配件。
 * 角色色以 var(--pt-accent) 注入，因此同一形态可配任意角色色。
 */
(function () {
  const S = (id, inner) => `<symbol id="${id}" viewBox="0 0 96 96">${inner}</symbol>`;

  const face = (skin, shade, eye = '#1c2029') => `
    <circle cx="32.6" cy="43" r="3.3" fill="${shade}"/>
    <circle cx="63.4" cy="43" r="3.3" fill="${shade}"/>
    <ellipse cx="48" cy="42" rx="15.6" ry="17.6" fill="${skin}"/>
    <g fill="none" stroke="${shade}" stroke-width="1.7" stroke-linecap="round">
      <path d="M37.6 36.4h5.2M53.2 36.4h5.2"/>
      <path d="M48 42.6v4.6"/>
      <path d="M43.6 51.6q4.4 2.6 8.8 0"/>
    </g>
    <g fill="${eye}"><circle cx="41" cy="43.2" r="1.85"/><circle cx="55" cy="43.2" r="1.85"/></g>
    <path d="M41 57.5c4.5 1.4 9.5 1.4 14 0" fill="none" stroke="${shade}" stroke-width="1.6" opacity=".45" stroke-linecap="round"/>`;

  const bust = (garment, garment2) => `
    <path d="M41 56h14v11.5c0 5-14 5-14 0Z" fill="var(--pt-skin)"/>
    <path d="M10 96c3-19 16-29 38-29s35 10 38 29Z" fill="${garment}"/>
    <path d="M38 68 48 79l10-11c6 2 10 6 12 11l-8 3-14 4-14-4-8-3c2-5 6-9 12-11Z" fill="${garment2}"/>
    <path d="M38 68 48 79l10-11" fill="none" stroke="var(--pt-accent)" stroke-width="1.6" opacity=".55"/>`;

  const symbols = [
    S('pt-architect', `
      <g style="--pt-skin:#e9c3a0">${bust('#1a2536', '#22304a')}${face('#e9c3a0', '#c99a72')}
        <circle cx="48" cy="16.4" r="5.6" fill="#241d18"/>
        <path d="M32 44c-2-16 6-25.6 16-25.6S66 28 64 44c-1.6-6.6-5-10.4-9-11.4-3.6 2.4-12 2.4-15.6 0-4 1-6.6 5.4-7.4 11.4Z" fill="#241d18"/>
        <path d="M38 68h20l-4 4H42Z" fill="var(--pt-accent)" opacity=".18"/>
        <path d="M62.8 30c1.4 13-2 23-8.8 28" fill="none" stroke="var(--pt-accent)" stroke-width="1.5" opacity=".4"/>
      </g>`),
    S('pt-researcher', `
      <g>${bust('#1b2a31', '#233a42')}
        <path d="M24 74c-4-31 8-45 24-45s28 14 24 45l-9-6c3-20-4-30-15-30s-18 10-15 30Z" fill="#22333b"/>
        <path d="M24 74c-4-31 8-45 24-45s28 14 24 45" fill="none" stroke="var(--pt-accent)" stroke-width="1.4" opacity=".35"/>
        ${face('#c78a63', '#a06a48')}
        <path d="M34 33c2-8 7-12 14-12s12 4 14 12c-4-2.4-8-3.4-14-3.4S38 30.6 34 33Z" fill="#241d18"/>
        <path d="M30 44c0-15 7.5-23 18-23s18 8 18 23" fill="none" stroke="#3d4a5e" stroke-width="3.4"/>
        <rect x="26" y="40" width="6" height="10" rx="3" fill="#3d4a5e"/>
        <rect x="64" y="40" width="6" height="10" rx="3" fill="#3d4a5e"/>
        <circle cx="29" cy="45" r="1.4" fill="var(--pt-accent)"/>
      </g>`),
    S('pt-frontend', `
      <g>${bust('#26202e', '#332a3d')}${face('#f2d6bd', '#d3ac8e')}
        <path d="M30 37c0-12 8-19 18-19s18 7 18 18l-1 5H31Z" fill="#2f3a52"/>
        <path d="M27 39.5h42c2.4 0 3 2.2.8 3.2-4 1.8-38 2-40-.2-1.2-1.2-2-2-2.8-3Z" fill="#202a3c"/>
        <rect x="44" y="24" width="8" height="4" rx="2" fill="var(--pt-accent)" opacity=".85"/>
        <path d="M29 43c0-16 8-24 19-24s19 8 19 24" fill="none" stroke="#3b465c" stroke-width="3.6"/>
        <rect x="25" y="41" width="7" height="11" rx="3.4" fill="#3b465c"/>
        <rect x="64" y="41" width="7" height="11" rx="3.4" fill="#3b465c"/>
        <circle cx="28.5" cy="46.5" r="1.5" fill="var(--pt-accent)"/>
      </g>`),
    S('pt-backend', `
      <g>${bust('#1c2433', '#253349')}${face('#c08a60', '#98643f', '#191a1f')}
        <path d="M32.4 40c0-13 7-21 15.6-21S63.6 27 63.6 40c-2.6-6-5.6-9.6-8.6-10.6-4 2-10 2-14 0-3 1-6 4.6-8.6 10.6Z" fill="#1c1815"/>
        <path d="M35 45c-1 12 4 19 13 19s14-7 13-19c-1 9-6 13-13 13s-12-4-13-13Z" fill="#1c1815" opacity=".4"/>
        <path d="M33 68h30v6l-15 6-15-6Z" fill="#2a3a52"/>
        <circle cx="63" cy="44" r="1.6" fill="var(--pt-accent)"/>
      </g>`),
    S('pt-security', `
      <g>${bust('#182a2b', '#22393a')}${face('#e0b78d', '#b98a63')}
        <path d="M32.4 40c0-13 7-21 15.6-21S63.6 27 63.6 40c-3-5-6-7.6-9-8.2-4 1.6-10 1.6-14 0-3 .6-6 3.2-8.2 8.2Z" fill="#191d24"/>
        <g stroke="var(--pt-accent)" stroke-width="1.5" fill="rgba(45,212,191,.12)">
          <rect x="35.5" y="26" width="10.5" height="7" rx="2.6"/>
          <rect x="50" y="26" width="10.5" height="7" rx="2.6"/>
          <path d="M46 29.5h4"/>
        </g>
        <path d="M33 67h30v7l-15 7-15-7Z" fill="#203a3a"/>
        <path d="M33 67h30" stroke="var(--pt-accent)" stroke-width="1.4" opacity=".6"/>
      </g>`),
    S('pt-docs', `
      <g>${bust('#1e2537', '#2a3450')}${face('#f0dcc8', '#d1b49c')}
        <circle cx="64" cy="22" r="5" fill="#3a2a20"/>
        <path d="M32 43c-1-15 7-23 16-23s16 8 16 23c-2-7.4-6-10.6-9-11.6-4 2-11 2-15 0-4 1-7 4.2-8 11.6Z" fill="#3a2a20"/>
        <g fill="none" stroke="#cbd5e1" stroke-width="1.5">
          <circle cx="41" cy="43" r="5.6"/><circle cx="55" cy="43" r="5.6"/><path d="M46.6 43h2.8"/>
        </g>
        <path d="M34 68h28l-3 11H37Z" fill="var(--pt-accent)" opacity=".3"/>
      </g>`),
    S('pt-verifier', `
      <g>${bust('#221f2e', '#2e2a3d')}${face('#cf9a70', '#a87049')}
        <path d="M33 38c1-12 8-19 15.6-19S63 26 63 38c-2-4-5-6.4-7-7.4-5 1.4-11 1.4-16 0-3 1-5 3.4-7 7.4Z" fill="#151a21"/>
        <path d="M31.6 42c.2-5 .8-8 1.8-10.4V42Z" fill="#151a21"/>
        <g fill="none" stroke="#c8d2e0" stroke-width="1.4">
          <path d="M36.6 37.8 44 36.4M59.4 37.8 52 36.4"/>
        </g>
        <path d="M62 44c3.4.4 4.6 3.6 3.4 7" fill="none" stroke="var(--pt-accent)" stroke-width="1.8"/>
        <circle cx="65.6" cy="52.4" r="2" fill="var(--pt-accent)"/>
        <path d="M33 68h30v5l-15 7-15-7Z" fill="#2c2a44"/>
      </g>`),
    S('pt-neutral', `
      <g>${bust('#1f2839', '#2a3549')}
        <path d="M27 66c-2-29 8-41 21-41s23 12 21 41l-8-4c2-19-4-27-13-27s-15 8-13 27Z" fill="#232c3b"/>
        <ellipse cx="48" cy="42" rx="15.6" ry="17.6" fill="#d3b79c"/>
        <rect x="35" y="38.4" width="26" height="7.4" rx="3.7" fill="var(--pt-accent)" opacity=".62"/>
        <path d="M43.6 51.6q4.4 2.6 8.8 0" fill="none" stroke="#a88a70" stroke-width="1.7" stroke-linecap="round"/>
        <path d="M38 68 48 79l10-11" fill="none" stroke="var(--pt-accent)" stroke-width="1.6" opacity=".5"/>
      </g>`),
  ].join('');

  const ROLE_SYMBOL = {
    architect: 'pt-architect',
    researcher: 'pt-researcher',
    frontend: 'pt-frontend',
    backend: 'pt-backend',
    security: 'pt-security',
    docs: 'pt-docs',
    verifier: 'pt-verifier',
    neutral: 'pt-neutral',
  };

  function mount() {
    const host = document.createElement('div');
    host.setAttribute('aria-hidden', 'true');
    host.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden';
    host.innerHTML = `<svg width="0" height="0" style="position:absolute">${symbols}</svg>`;
    document.body.prepend(host);
  }

  function html(role, cls = '') {
    const id = ROLE_SYMBOL[role] || 'pt-neutral';
    return `<svg class="pt ${cls}" viewBox="0 0 96 96" aria-hidden="true" focusable="false"><use href="#${id}"/></svg>`;
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mount);
  } else {
    mount();
  }
  window.KovenPortraits = { html, mount, roles: Object.keys(ROLE_SYMBOL) };
})();
