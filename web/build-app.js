// Stránka přeložená předem (2.20.0-dev.18): šablony Vue z index.html a app.js přeloží už sestavení obrazu. Dřív je překládal prohlížeč při
// každém otevření webu a na telefonu to trvalo déle než všechno stahování dohromady.
// Výstup ve static/vendor: hb-page.html (index.html bez šablony), hb-render.js (přeložené šablony) a hb-page.json (otisk souborů, ze kterých
// vznikly). Manager je použije, jen když otisk sedí na index.html a app.js vedle něj (web_assets.py); jinak web funguje jako dřív.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { compile } = require('@vue/compiler-dom/dist/compiler-dom.cjs.prod.js');
const babel = require('@babel/parser');

// Odsazení a poznámky pryč (soubor je pak o třetinu menší); na začátku řádku uvnitř textu se nesahá
function tidy(code) {
  const ast = babel.parse(code, { sourceType: 'script', tokens: true, allowReturnOutsideFunction: true });
  const keep = ast.tokens.filter(t => t.type.label === 'template' || t.type.label === 'string').map(t => [t.start, t.end]).filter(([a, b]) => code.slice(a, b).includes('\n'));
  const notes = ast.comments.map(c => [c.start, c.end]);
  let out = '', i = 0, k = 0;
  for (const [a, b] of notes) { out += code.slice(i, a); i = b; }
  if (notes.length) return tidy(out + code.slice(i));
  out = '';
  for (let at = 0; at < code.length;) {
    let end = code.indexOf('\n', at);
    if (end < 0) end = code.length;
    while (k < keep.length && keep[k][1] <= at) k++;
    const inside = k < keep.length && keep[k][0] < at;
    const line = inside ? code.slice(at, end) : code.slice(at, end).trimStart();
    if (line || inside) out += line + '\n';
    at = end + 1;
  }
  return out;
}

function render(src, name) {
  const bad = [];
  const { code } = compile(src, { mode: 'function', prefixIdentifiers: true, hoistStatic: true, cacheHandlers: true, comments: false, onError: e => bad.push(e), onWarn: () => {} });
  if (bad.length) throw new Error(`šablona ${name || 'index.html'}: ${bad[0].message} (${bad.length}×), řádek ${((bad[0].loc || {}).start || {}).line}`);
  return tidy(code);
}

// Šablony součástí z app.js: HB_APP.component('název', { … template: `…` })
function parts(app) {
  const at = [...app.matchAll(/^HB_APP\.component\('([\w-]+)',/gm)], out = {};
  at.forEach((m, i) => {
    const end = i + 1 < at.length ? at[i + 1].index : app.length, a = app.indexOf('  template: `', m.index);
    if (a < 0 || a > end) throw new Error(`součást ${m[1]} nemá šablonu`);
    const from = a + '  template: `'.length;
    let to = from;
    while (app[to] !== '`') to += app[to] === '\\' ? 2 : 1;
    const raw = app.slice(from, to);
    if (/\$\{/.test(raw)) throw new Error(`součást ${m[1]}: šablona s \${…} se předem přeložit nedá`);
    out[m[1]] = new Function('return `' + raw + '`')();
  });
  return out;
}

module.exports = async function buildApp(root, out) {
  const { parse, serialize } = await import('parse5');
  const html = fs.readFileSync(path.join(root, 'index.html')), app = fs.readFileSync(path.join(root, 'app.js'));
  const text = html.toString('utf8').replace(/^\uFEFF/, '');
  const find = n => (n.attrs || []).some(a => a.name === 'id' && a.value === 'app') ? n : (n.childNodes || []).reduce((r, c) => r || find(c), null);
  const box = find(parse(text, { sourceCodeLocationInfo: true })), loc = box.sourceCodeLocation;
  // stejný text, jaký by Vue dostalo v prohlížeči z innerHTML
  const list = Object.entries({ '': serialize(box), ...parts(app.toString('utf8')) }).map(([name, src]) => `P[${JSON.stringify(name)}] = (() => {\n${render(src, name)}})();\n`);
  const js = `// přeložené šablony webu (web/build-app.js)\nwindow.HB_RENDER = (() => {\nconst P = {};\n${list.join('')}return P;\n})();\n`;
  const page = text.slice(0, loc.startTag.endOffset) + text.slice(loc.endTag.startOffset).replace('<script defer src="/app.js"></script>', '<script defer src="/static/vendor/hb-render.js"></script>\n<script defer src="/app.js"></script>');
  if (!page.includes('hb-render.js')) throw new Error('index.html nenačítá /app.js');
  new Function(js);                                            // jde to vůbec přečíst?
  fs.writeFileSync(path.join(out, 'hb-render.js'), js);
  fs.writeFileSync(path.join(out, 'hb-page.html'), page);
  fs.writeFileSync(path.join(out, 'hb-page.json'), JSON.stringify({ src: crypto.createHash('sha256').update(html).update(app).digest('hex') }) + '\n');
  console.log(`vendor: hb-page.html ${Math.round(page.length / 1024)} kB, hb-render.js ${Math.round(js.length / 1024)} kB (šablon ${list.length})`);
};
