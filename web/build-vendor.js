// Připraví static/vendor/ pro Manager: Vue, SortableJS, sestavený Tailwind CSS, barevná témata a písmo webu (Inter, JetBrains Mono).
// Spouští se při sestavení Docker obrazu (Dockerfile.manager, fáze web-builder) – lze i ručně: npm ci && npm run build
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { execFileSync } = require('child_process');

const root = path.resolve(__dirname, '..');
const out = path.join(root, 'static', 'vendor');
fs.mkdirSync(out, { recursive: true });

const copy = (from, name) => {
  fs.copyFileSync(path.join(root, 'node_modules', from), path.join(out, name));
  console.log('vendor:', name);
};
copy('vue/dist/vue.global.prod.js', 'vue.global.prod.js');
copy('sortablejs/Sortable.min.js', 'Sortable.min.js');

// Písmo webu (2.16.0-dev.8): Inter a JetBrains Mono (Fontsource, licence SIL OFL 1.1) přímo v Manageru – web vypadá
// stejně na Windows, Androidu i v testech a nic se nestahuje z internetu. Jen latinka a rozšířená latinka (čeština).
const fontsDir = path.join(out, 'fonts');
fs.mkdirSync(fontsDir, { recursive: true });
const LATIN = 'U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD';
const LATIN_EXT = 'U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF';
const FONTS = [
  { family: 'Inter', pkg: '@fontsource-variable/inter', file: 'inter', lic: 'LICENSE-Inter.txt' },
  { family: 'JetBrains Mono', pkg: '@fontsource-variable/jetbrains-mono', file: 'jetbrains-mono', lic: 'LICENSE-JetBrainsMono.txt' }
];
const sha = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex').slice(0, 12);      // stejný otisk jako web_assets.py
let fontCss = '/* Písmo webu HB Manageru – Inter a JetBrains Mono (SIL Open Font License 1.1, licence ve složce fonts/). */\n';
for (const f of FONTS) {
  fs.copyFileSync(path.join(root, 'node_modules', f.pkg, 'LICENSE'), path.join(fontsDir, f.lic));
  for (const [sub, range] of [['latin-ext', LATIN_EXT], ['latin', LATIN]]) {
    const name = `${f.file}-${sub}-wght-normal.woff2`;
    fs.copyFileSync(path.join(root, 'node_modules', f.pkg, 'files', name), path.join(fontsDir, name));
    fontCss += `@font-face { font-family: '${f.family}'; font-style: normal; font-weight: 100 900; font-display: swap; ` +
      `src: url('fonts/${name}?v=${sha(path.join(fontsDir, name))}') format('woff2'); unicode-range: ${range}; }\n`;
  }
}
fs.writeFileSync(path.join(out, 'hb-fonts.css'), fontCss);
console.log('vendor: hb-fonts.css + fonts/');

execFileSync(process.execPath, [
  path.join(root, 'node_modules', 'tailwindcss', 'lib', 'cli.js'),
  '-c', path.join(root, 'tailwind.config.js'),
  '-i', path.join(root, 'web', 'tailwind.input.css'),
  '-o', path.join(out, 'hb-tailwind.css'),
  '--minify'
], { stdio: 'inherit', cwd: root });

// Barevná témata (2.19.0-dev.2): proměnné všech témat, jen ty, které web používá (třídy Tailwindu i vlastní styly v HTML)
const themes = require('./themes');
const twCss = path.join(out, 'hb-tailwind.css');
fs.writeFileSync(twCss, themes.markFills(fs.readFileSync(twCss, 'utf8')));
const read = f => fs.readFileSync(path.join(root, f), 'utf8');
const pages = ['index.html', 'app.js', 'login.html'].map(read);
const extra = read('web/themes.css');
fs.writeFileSync(path.join(out, 'hb-themes.css'), themes.css([fs.readFileSync(twCss, 'utf8'), extra, ...pages]) + extra);
console.log('vendor: hb-themes.css');

for (const f of ['vue.global.prod.js', 'Sortable.min.js', 'hb-tailwind.css', 'hb-themes.css', 'hb-fonts.css',
  'fonts/inter-latin-wght-normal.woff2', 'fonts/inter-latin-ext-wght-normal.woff2',
  'fonts/jetbrains-mono-latin-wght-normal.woff2', 'fonts/jetbrains-mono-latin-ext-wght-normal.woff2']) {
  const st = fs.statSync(path.join(out, f));
  if (st.size < 1000) throw new Error('vendor file too small: ' + f);
}
require('./build-app')(root, out).then(() => console.log('vendor: hotovo'), (e) => { console.error(e); process.exit(1); });
