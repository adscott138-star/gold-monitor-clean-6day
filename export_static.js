/* 将当前快照渲染为一份自包含静态 HTML（离线可读，用于归档 / 交付） */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const snapPath = process.argv[2];
const outPath = process.argv[3];
const snap = JSON.parse(fs.readFileSync(snapPath, 'utf8'));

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
global.setTimeout = () => 0;

vm.runInThisContext(fs.readFileSync(path.join(__dirname, 'static', 'app.js'), 'utf8'), { filename: 'app.js' });

(async () => {
  await new Promise(r => setImmediate(r));
  const body = els.get('#app')._html.replace(/type="range"/g, 'type="range" disabled');
  const ts = els.get('#ts').textContent;
  const css = fs.readFileSync(path.join(__dirname, 'static', 'style.css'), 'utf8');
  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>黄金实时监控与反转预警系统 · 静态快照</title>
<style>${css}</style>
</head>
<body>
<div class="topbar">
  <div class="topbar-in">
    <div class="brand">
      <span class="dot"></span>
      <span>黄金实时监控与反转预警系统
        <small>静态快照 · 一手官方源 · 非实时</small>
      </span>
    </div>
    <div class="spacer"></div>
    <span class="muted mono" style="font-size:11px">${ts || (snap.data && snap.data.server_ts) || ''}</span>
  </div>
</div>
<div class="wrap">
  <div class="err" style="display:block;margin-bottom:12px">
    本页为静态归档快照，数据不会自动更新。实时版本请访问监控站服务（/api/snapshot 每 30 秒轮询）。
  </div>
  <div id="app">${body}</div>
</div>
</body>
</html>`;
  fs.writeFileSync(outPath, html);
  console.log('已导出:', outPath, (html.length / 1024).toFixed(0) + ' KB');
})();
