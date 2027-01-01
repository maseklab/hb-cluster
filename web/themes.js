// Barevná témata webu (2.19.0-dev.2) – jediné místo s barvami.
// Třídy Tailwindu (tailwind.config.js) i vlastní styly v index.html a login.html berou barvu z CSS proměnné
//   --<druh>-<barva>-<odstín>      druh: b = podklad, t = písmo, l = linka (rámeček, stín)
// a téma tytéž proměnné přepíše (data-theme na <html>). Druhy jsou zvlášť, protože světlé téma potřebuje jiný odstín pro písmo,
// podklad i rámeček. Tmavé téma = přesně barvy Tailwindu, jen dva nejslabší šedé texty jsou světlejší (čitelnost 4,5 : 1).
// Význam barvy se tématem nemění: zelená běží / hotovo, tyrkysová přenos, oranžová pozor / pauza, červená chyba, modrá výběr a akce,
// fialová jen aktualizace, indigová spí. Mění se jen odstín, aby byl na podkladu čitelný.
// build-vendor.js z toho složí static/vendor/hb-themes.css (jen proměnné, které web opravdu používá).
const tw = require('tailwindcss/colors');

const SHADES = ['50', '100', '200', '300', '400', '500', '600', '700', '800', '900', '950'];
const HUES = ['red', 'orange', 'amber', 'yellow', 'green', 'emerald', 'teal', 'cyan', 'sky', 'blue', 'indigo', 'violet', 'purple', 'fuchsia', 'rose'];
const NAMES = ['dark', 'light', 'oled', 'graphite', 'contrast'];

const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const mix = (a, b, t) => a.map((x, i) => x * (1 - t) + b[i] * t);
const P = {};
for (const h of ['slate', ...HUES]) { P[h] = {}; for (const s of SHADES) P[h][s] = rgb(tw[h][s]); }
const WHITE = [255, 255, 255], BLACK = [0, 0, 0];

function set(v, map) { for (const k in map) v[k] = typeof map[k] === 'string' ? rgb(map[k]) : map[k]; return v; }

// neutrální řada (slate 50 … 950) pro písmo, podklad i linky najednou
function neutrals(v, list) {
  list.split(' ').forEach((c, i) => { for (const f of 'btl') v[`${f}-slate-${SHADES[i]}`] = rgb(c); });
  return v;
}

function dark() {
  const v = {};
  for (const f of 'btl') {
    for (const h in P) for (const s of SHADES) v[`${f}-${h}-${s}`] = P[h][s];
    v[`${f}-white`] = WHITE; v[`${f}-black`] = BLACK;
  }
  return set(v, {
    't-slate-500': '#77879d', 't-slate-600': '#64748b',      // Tailwind #64748b (3,8 : 1) a #475569 (2,4 : 1) se na kartě špatně četly
    'page': '#090d16', 'b-well': '#090d16', 'b-tag': '#0b1220', 'l-tree': '#3e4c66', 'l-tip': '#263449',
    't-sys': '#a5a3c7', 'b-sysbar': '#1e1b3a', 'b-crop': '#1e3a5f', 't-mute': '#8796ab'
  });
}

function oled() {
  const v = neutrals(dark(), '#f8fafc #f3f4f6 #e5e7eb #d1d5db #a3a8b1 #7b818c #6b717c #343942 #21252c #000000 #000000');
  return set(v, {
    'page': BLACK, 'b-well': BLACK, 'b-tag': '#08090b', 'l-tree': '#424852', 'l-tip': '#2a2f37', 'b-sysbar': '#18152c', 't-mute': '#8b919c',
    'l-slate-800': '#2a2f37', 'l-slate-700': '#3c424c', 'l-slate-600': '#565d69', 'b-slate-800': '#1a1d22', 'b-slate-700': '#2b3038', 'b-slate-600': '#565c67'
  });
}

function graphite() {
  const v = neutrals(dark(), '#fafafa #f2f2f1 #e4e4e2 #cdcdca #a8a8a5 #969694 #7c7c79 #474745 #363634 #262625 #181817');
  for (const h of HUES) v[`b-${h}-950`] = mix(P[h]['950'], P[h]['900'], .35);       // tónované podklady o něco světlejší, ať je na šedé vidět tón
  return set(v, {
    'page': '#131312', 'b-well': '#1a1a19', 'b-tag': '#1f1f1e', 'l-tree': '#5a5a57', 'l-tip': '#3a3a38', 'b-sysbar': '#2b2740', 't-mute': '#a8a8a5',
    'b-slate-600': '#62625f', 'l-slate-600': '#62625f'
  });
}

function light() {
  const v = neutrals(dark(), '#020617 #0f172a #1e293b #334155 #4b596f #5c6b82 #7b899d #c3cddb #dde4ed #ffffff #f3f6fa');
  set(v, {
    'page': '#e9eef4', 'b-well': '#f3f6fa', 'b-tag': '#f3f6fa', 'l-tree': '#a9b6c8', 'l-tip': '#b7c3d3', 't-mute': '#526077',
    'l-slate-900': '#e2e8f0', 'l-slate-800': '#d5dde8', 'l-slate-700': '#c0cbd9', 'l-slate-600': '#a3b0c2', 'l-slate-500': '#8a97aa', 'l-slate-400': '#64748b',
    'b-slate-800': '#e6ecf3', 'b-slate-700': '#cbd5e1', 'b-slate-600': '#a9b5c5', 'b-slate-500': '#8a97aa', 'b-slate-300': '#64748b',
    'b-white': WHITE, 't-white': '#0b1324', 'l-white': '#0b1324'
  });
  for (const h of HUES) {
    const p = P[h], warm = ['amber', 'yellow', 'orange'].includes(h), mid = ['teal', 'cyan', 'emerald', 'green', 'sky', 'blue'].includes(h);
    // písmo: světlé odstíny → tmavé
    const T = { 50: 950, 100: 900, 200: 800, 300: 700, 400: 600, 500: 600, 600: 600, 700: 700, 800: 800, 900: 900, 950: 950 };
    if (warm || mid) { T[400] = 700; T[500] = 700; }
    // podklad: nejtmavší odstíny → světlé tóny, plné výplně 500–700 zůstávají
    const B = { 50: 100, 100: 200, 200: 300, 300: 400, 400: 500, 500: 500, 600: 600, 700: 700, 800: 200, 900: 200, 950: 100 };
    if (warm) { B[300] = 300; B[400] = 400; }
    const L = { 50: 100, 100: 200, 200: 300, 300: 400, 400: 500, 500: 500, 600: 500, 700: 400, 800: 300, 900: 200, 950: 200 };
    if (warm) { L[400] = 500; L[500] = 600; L[600] = 600; L[700] = 500; }
    for (const s of SHADES) { v[`t-${h}-${s}`] = p[T[s]]; v[`b-${h}-${s}`] = p[B[s]]; v[`l-${h}-${s}`] = p[L[s]]; }
  }
  for (const s of ['400', '500']) v[`t-amber-${s}`] = mix(P.amber['700'], P.amber['800'], .3);
  return set(v, { 't-sys': '#6d6a94', 'b-sysbar': '#ddd6fe', 'b-crop': '#bae6fd' });
}

function contrast() {
  const v = neutrals(dark(), '#ffffff #ffffff #ffffff #f0f0f0 #d6d6d6 #bdbdbd #9a9a9a #6b6b6b #4a4a4a #000000 #000000');
  set(v, {
    'page': BLACK, 'b-well': BLACK, 'b-tag': BLACK, 'l-tree': '#969696', 'l-tip': '#9a9a9a', 'b-sysbar': '#333333', 't-mute': '#d6d6d6', 't-sys': '#d6d6d6',
    'l-slate-900': '#5a5a5a', 'l-slate-800': '#767676', 'l-slate-700': '#9a9a9a', 'l-slate-600': '#d0d0d0', 'l-slate-500': WHITE,
    'b-slate-800': '#1f1f1f', 'b-slate-700': '#3a3a3a'
  });
  // modrá (výběr, akce, klid) je bílá, stavové barvy zůstávají, jen jasnější
  for (const h of ['sky', 'blue']) for (const s of SHADES) {
    v[`t-${h}-${s}`] = v[`l-${h}-${s}`] = WHITE;
    v[`b-${h}-${s}`] = { 700: [225, 225, 225], 800: [60, 60, 60], 900: [46, 46, 46], 950: [34, 34, 34] }[s] || WHITE;
  }
  for (const h of HUES) {
    if (h === 'sky' || h === 'blue') continue;
    const p = P[h], T = { 50: 100, 100: 100, 200: 200, 300: 300, 400: 300, 500: 400, 600: 400, 700: 400 };
    for (const s in T) v[`t-${h}-${s}`] = p[T[s]];
    for (const s of ['400', '500', '600', '700']) v[`l-${h}-${s}`] = v[`b-${h}-${s}`] = p['400'];
    for (const s of ['800', '900', '950']) { v[`l-${h}-${s}`] = p['500']; v[`b-${h}-${s}`] = mix(p['950'], BLACK, .35); }
  }
  return v;
}

const THEMES = { dark: dark(), light: light(), oled: oled(), graphite: graphite(), contrast: contrast() };
// Písmo na plné barevné výplni (tlačítko, stav): on-solid na syté, on-bright na jasné; shadow = síla stínů
const EXTRA = {
  dark:     { 'on-solid': WHITE, 'on-bright': P.slate['950'], shadow: '1' },
  light:    { 'on-solid': WHITE, 'on-bright': P.slate['950'], shadow: '.22' },
  oled:     { 'on-solid': WHITE, 'on-bright': P.slate['950'], shadow: '0' },
  graphite: { 'on-solid': WHITE, 'on-bright': P.slate['950'], shadow: '.8' },
  contrast: { 'on-solid': BLACK, 'on-bright': BLACK, shadow: '0' }
};

// Barvy pro tailwind.config.js. Černý podklad (bg-black: obraz filmu, ztmavení stránky) zůstává černý v každém tématu.
function family(f) {
  const o = { white: `rgb(var(--${f}-white) / <alpha-value>)`, black: f === 'b' ? 'rgb(0 0 0 / <alpha-value>)' : `rgb(var(--${f}-black) / <alpha-value>)` };
  for (const h of ['slate', ...HUES]) { o[h] = {}; for (const s of SHADES) o[h][s] = `rgb(var(--${f}-${h}-${s}) / <alpha-value>)`; }
  return o;
}

// Prvek s plnou barevnou výplní: bílé písmo na něm zůstane bílé a tmavé tmavé v každém tématu
const ON_FILL = '--t-white:var(--on-solid);--t-slate-950:var(--on-bright);--t-slate-900:var(--on-bright)';
const FILL_RX = new RegExp('background-color:\\s*rgb\\(var\\(--b-(?:' + HUES.join('|') + ')-(?:400|500|600|700)\\)\\s*(?:/\\s*(?:var\\(--tw-bg-opacity(?:,\\s*1)?\\)|0?\\.[789]\\d*|1))?\\)');
function markFills(css) {
  return css.replace(/([^{}]+)\{([^{}]*)\}/g, (m, sel, body) => FILL_RX.test(body) ? `${sel}{${body.replace(/;\s*$/, '')};${ON_FILL}}` : m);
}

// Proměnné všech témat: každé téma má celou sadu, aby šlo použít i na kousek stránky (ukázky témat v Nastavení)
function css(sources) {
  const used = new Set();
  for (const s of sources) for (const m of s.matchAll(/var\(--([a-z0-9-]+)/g)) used.add(m[1]);
  const missing = [...used].filter(k => /^(?:[btl]-|page$)/.test(k) && !(k in THEMES.dark));
  if (missing.length) throw new Error('themes.js: neznámá barva ' + missing.join(', '));
  return NAMES.map(n => {
    const sel = `[data-theme="${n}"]`;
    const vars = Object.entries({ ...THEMES[n], ...EXTRA[n] }).filter(([k]) => used.has(k))
      .map(([k, c]) => `--${k}:${typeof c === 'string' ? c : c.map(x => Math.round(x)).join(' ')}`).join(';');
    // tmavý ostrov: obraz filmu (černý podklad) má i ve světlém tématu světlé písmo
    return (n === 'dark' ? `:root,${sel},[data-theme="light"] .bg-black` : sel) + `{${vars};color-scheme:${n === 'light' ? 'light' : 'dark'}}`;
  }).join('\n') + '\n';
}

module.exports = { NAMES, THEMES, EXTRA, family, markFills, css };
