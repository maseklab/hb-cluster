// Tailwind CSS pro webové rozhraní HB Manageru (dřív se generovalo v prohlížeči z cdn.tailwindcss.com).
// Třídy se hledají v index.html a app.js – nové třídy proto pište vždy celé (ne skládané z kousků).
// Barvy jsou CSS proměnné podle barevného tématu (web/themes.js, 2.19.0-dev.2): zvlášť podklad (b), písmo (t) a linky (l).
const { family } = require('./web/themes');
const bg = family('b'), text = family('t'), line = family('l');

module.exports = {
  content: ['./index.html', './app.js'],
  darkMode: 'class',
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono', 'Consolas', 'monospace']
      },
      backgroundColor: bg, gradientColorStops: bg, accentColor: bg,
      textColor: text, placeholderColor: text, textDecorationColor: text, fill: text, stroke: text,
      borderColor: line, divideColor: line, ringColor: line, outlineColor: line
    }
  }
};
