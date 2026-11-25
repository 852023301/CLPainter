'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const harness = require('./frontend_storage_harness');
const html = harness.readTemplate(process.argv[2]);
let confirmResult = false, confirms = [];
const context = vm.createContext({URL, window: {
    location: {origin: 'http://example.test'},
    confirm(message) { confirms.push(message); return confirmResult; },
}});
vm.runInContext(harness.declaration(html, 'resolveChartNavigation'), context);
const resolve = url => vm.runInContext('resolveChartNavigation(' + JSON.stringify(url) + ')', context);
const base = '/api/v1/test_api/lightweight_charts_demo?symbol=AAA&market=cn&asset_class=stock&frequency=30min';
assert.equal(resolve(base), base);
assert.equal(confirms.length, 0);
assert.equal(resolve(base.replace('asset_class=stock', 'asset_class=fund')), null);
assert.equal(confirms.length, 1);
confirmResult = true;
const fund = resolve(base.replace('asset_class=stock', 'asset_class=fund'));
assert.equal(new URL(fund, 'http://example.test').searchParams.get('frequency'), '1day');
const before = confirms.length;
assert.equal(resolve(base.replace('frequency=30min', 'frequency=1day')), base.replace('frequency=30min', 'frequency=1day'));
assert.equal(confirms.length, before);
assert(html.includes('id="minuteHistoryNotice"'));
assert(html.includes('max_history_trading_days'));
assert(html.includes('resolveChartNavigation(target)'));
assert(html.includes('resolveChartNavigation(link.href)'));
const history = require('node:fs').readFileSync(require('node:path').join(require('node:path').dirname(process.argv[2]), '../static/js/screener-history.js'), 'utf8');
assert(history.includes("'30min': '30分'"));
console.log('30min scope navigation and history labels: OK');
