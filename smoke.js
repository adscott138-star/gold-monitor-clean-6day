/* Node DOM stub 冒烟：验证 app.js 在真实快照数据下渲染无 undefined / NaN */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const snap = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const els = new Map();
function mk(sel) {
  return {
    _sel: sel, _html: '', textContent: '', value: '',
    set innerHTML(v) { this._html = String(v); }, get innerHTML() { return this._html; },
    style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener() {}, querySelectorAll: () => [],
    appendChild() {}, remove() {},
  };
}
global.document = {
  querySelector(s) { if (!els.has(s)) els.set(s, mk(s)); return els.get(s); },
  querySelectorAll() { return []; },
  createElement() { return mk('el'); },
  addEventListener() {},
};
global.window = { addEventListener() {}, location: { href: '' } };
global.fetch = async () => ({ json: async () => snap });
global.setInterval = () => 0;
global.clearInterval = () => {};
global.setTimeout = (fn) => 0;

const code = fs.readFileSync(path.join(__dirname, 'static', 'app.js'), 'utf8');
try {
  vm.runInThisContext(code, { filename: 'app.js' });
} catch (e) {
  console.log('RUNTIME ERROR:', e.message, '\n', e.stack.split('\n').slice(0, 4).join('\n'));
  process.exit(1);
}

(async () => {
  await new Promise(r => setImmediate(r));
  const html = [...els.values()].map(e => e._html).join('\n');
  const txt = [...els.values()].map(e => e.textContent).join('\n');
  const all = html + '\n' + txt;
  const bad = [];
  const countOf = (hay, needle) => {
    let n = 0, i = hay.indexOf(needle);
    while (i !== -1) { n++; i = hay.indexOf(needle, i + needle.length); }
    return n;
  };
  for (const w of ['undefined', 'NaN', '[object Object]', '>null<', 'Infinity']) {
    const n = countOf(all, w);
    if (n) bad.push(`${w}×${n}`);
  }
  // 关键标题是否出现
  const need = ['七维评分', '仪表盘', '对照', 'FOMC', '情景', '技术位', '操作', '来源', '口径'];
  const miss = need.filter(k => !all.includes(k));
  console.log('渲染字符数:', all.length, '| 渲染节点:', els.size);
  console.log('异常词:', bad.length ? bad.join(', ') : '无');
  console.log('缺失模块标题:', miss.length ? miss.join(', ') : '无');
  if (bad.length) {
    const idx = all.search(/undefined|NaN|\[object Object\]/);
    console.log('上下文:', all.slice(Math.max(0, idx - 200), idx + 200).replace(/\s+/g, ' '));
  }
  fs.writeFileSync('/tmp/rendered.html', all);
  console.log('渲染结果已写入 /tmp/rendered.html');
})();
