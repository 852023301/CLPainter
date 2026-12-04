'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {boot, makeServer, flush} = require('./frontend_screener_presets.js');
const NOW = Date.parse('2026-11-22T02:00:00Z');
const HALF_HOUR_MS = 30 * 60 * 1000;
const clone = value => JSON.parse(JSON.stringify(value));
const filters = {market: 'cn', asset_class: 'stock', frequency: '1day', scope: 'bi', second_point_type: 0, third_point_type: null};
const result = (changes = {}) => ({count: 1, results: [{code: 'AAA', display_name: 'Cached Alpha', asset_class: 'stock', frequencies: ['1day'], url: '/chart?symbol=AAA'}], data_version: 'version-A', queried_at: new Date(NOW - 1000).toISOString(), ...changes});
function environment() {
    const server = makeServer(), original = server.fetch;
    server.version = 'version-A'; server.versionCalls = 0;
    server.fetch = async (url, config) => {
        if (url.endsWith('/version')) {
            server.versionCalls += 1;
            return {ok: true, status: 200, json: async () => ({data_version: server.version})};
        }
        if (url.endsWith('/options') && server.failOptions) throw new Error('options offline');
        const response = await original(url, config);
        if (url.endsWith('/query') && response.ok) return {...response, json: async () => clone(server.queryPayload || result({queried_at: new Date(NOW).toISOString()}))};
        return response;
    };
    return server;
}
const resultHandoff = () => new Map([['screener:last-clicked', 'AAA'], ['screener:results-scroll', '40']]);
async function page(server, cached, changes = {}) {
    const storage = changes.storage || new Map();
    if (cached != null) storage.set('screener:state', JSON.stringify({filters, results: cached}));
    if (!changes.storage) storage.set('screener:results-scroll', '40');
    const clock = {now: changes.now ?? NOW}; const events = {}, timers = [];
    const value = await boot(server, storage, context => {
        context.Date = class extends Date { static now() { return clock.now; } };
        context.window.addEventListener = (name, fn) => events[name] = fn;
        context.document.visibilityState = changes.hidden ? 'hidden' : 'visible';
        context.document.addEventListener = (name, fn) => events[name] = fn;
        context.window.setInterval = (fn, interval) => { timers.push({fn, interval}); return timers.length; };
    });
    return {...value, clock, events, timers};
}
function names(value) { return value.elements.screenerResults.textContent; }
function queryCount(server) { return server.requests.filter(r => r.url.endsWith('/query')).length; }
async function check(value) { await vm.runInContext('restoreScreenerCache()', value.context); await flush(); }
const cases = [
    ['large lists restore a bounded row window and can reach both ends', async () => {
        const st = resultHandoff(), n = 5224, rows = Array.from({length:n}, (_,i) => ({...result().results[0],code:'S'+i}));
        st.set('screener:results-scroll','96000'); st.set('screener:last-clicked','S3000');
        const p = await page(environment(), result({count:n,results:rows}), {storage:st});
        const box=p.elements.screenerResults, links=()=>box.querySelectorAll('a');
        assert(links().length<360 && links().some(a=>a.textContent.endsWith('S3000') && a['aria-current']==='true'));
        assert.equal(box.scrollTop,96000);
        for(const [top,code] of [[166400,'S5200'],[0,'S0']]) {
            box.scrollTop=top; await box.emit('scroll');
            assert(links().length<360 && links().some(a=>a.textContent.includes(code)));
        }
        await p.elements.screenerReset.click(); await box.emit('scroll'); assert.equal(links().length,0);
    }],
    ['reload immediately restores the original snapshot despite a newer backend version', async () => {
        const s = environment(); s.version = 'version-B';
        const cached = result({queried_at: new Date(NOW - HALF_HOUR_MS + 1).toISOString()});
        const p = await page(s, cached);
        assert(names(p).includes('Cached Alpha')); assert(p.elements.screenerCacheStatus.textContent.includes('查询时间'));
        assert.deepEqual(JSON.parse(p.storage.get('screener:state')).results, cached);
        assert.equal(s.versionCalls, 0); assert.equal(queryCount(s), 0);
        p.clock.now += 1; await p.events.focus();
        assert(names(p).includes('过期')); assert.equal(p.field('second_point_type').value, '0');
        assert.equal(JSON.parse(p.storage.get('screener:state')).results, null);
    }],
    ['legacy unversioned cache is never shown', async () => { const s = environment(); const cached = result(); delete cached.data_version; const p = await page(s, cached); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); assert.equal(queryCount(s), 0); }],
    ['expired cache is rejected without network query', async () => { const s = environment(); const p = await page(s, result({queried_at: new Date(NOW - HALF_HOUR_MS).toISOString()})); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); assert.equal(queryCount(s), 0); }],
    ['future or malformed timestamps are not trusted', async () => { for (const timestamp of ['invalid', new Date(NOW + 10 * 60 * 1000).toISOString()]) { const p = await page(environment(), result({queried_at: timestamp})); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); } }],
    ['options outage on the destination is independent of result restoration', async () => {
        const s = environment(); const a = await page(s, result());
        a.elements.screenerResults.scrollTop = 18; await a.elements.screenerResults.children[1].click();
        s.failOptions = true;
        const b = await page(s, null, {storage: a.storage, now: NOW + 10000});
        assert(names(b).includes('Cached Alpha')); assert(names(b).includes('最近'));
        assert.equal(b.elements.screenerResults.scrollTop, 18); assert.equal(b.field('second_point_type').value, '0');
        assert(b.elements.screenerRun.disabled); assert(b.elements.screenerCacheStatus.textContent.includes('查询时间'));
        const row = b.elements.screenerResults.children[1]; s.failOptions = false;
        await b.elements.screenerFilters.querySelectorAll('button')[0].click(); await flush();
        assert(!b.elements.screenerRun.disabled); assert.strictEqual(b.elements.screenerResults.children[1], row);
        assert.equal(queryCount(s), 0);
    }],
    ['rapid navigation preserves the snapshot, recent row and scroll without requerying', async () => {
        const s = environment(), a = await page(s, null); await a.elements.screenerRun.click();
        const saved = JSON.parse(a.storage.get('screener:state')).results;
        s.version = 'version-B'; a.clock.now += 10000; await a.events.focus();
        a.elements.screenerResults.scrollTop = 51; await a.elements.screenerResults.children[1].click();
        await a.timers[0].fn(); // The leaving page must not consume the handoff.
        const b = await page(s, null, {storage:a.storage, now:a.clock.now});
        assert(names(b).includes('最近')); assert.equal(b.elements.screenerResults.scrollTop, 51);
        b.elements.screenerResults.scrollTop = 72; await b.elements.screenerResults.children[1].click();
        const c = await page(s, null, {storage:b.storage, now:a.clock.now+1000});
        assert.deepEqual(JSON.parse(c.storage.get('screener:state')).results, saved);
        assert(names(c).includes('最近')); assert.equal(c.elements.screenerResults.scrollTop, 72);
        assert.equal(queryCount(s), 1); assert.equal(s.versionCalls, 0);
    }],
    ['back-forward cache resumes from destination state after an explicit reset', async () => {
        const s = environment(), a = await page(s, result()); a.events.pagehide({persisted:true});
        const b = await page(s, null, {storage:a.storage}); await b.elements.screenerReset.click();
        await a.events.pageshow({persisted:true});
        assert(!names(a).includes('Cached Alpha')); assert(names(a).includes('选择条件后点击确认'));
        assert.equal(JSON.parse(a.storage.get('screener:state')).results, null);
        assert.equal(s.versionCalls, 0); assert.equal(queryCount(s), 0);
    }],
    ['invalid cached rows cannot break page startup', async () => {
        const s = environment(); const p = await page(s, result({results: [null]}));
        assert.equal(JSON.parse(p.storage.get('screener:state')).results, null);
        assert(names(p).includes('重新查询')); assert.equal(s.versionCalls, 0);
    }],
    ['successful empty result stays empty even if the dataset changes', async () => {
        const s = environment(); s.version = 'version-B'; const p = await page(s, result({count:0, results:[]}));
        assert(names(p).includes('没有匹配')); assert.equal(s.versionCalls, 0); assert.equal(queryCount(s), 0);
    }],
    ['focus, visibility and polling retain rows and scroll without checking the server', async () => {
        const s = environment(), p = await page(s, result(), {storage:resultHandoff()});
        s.version = 'version-B'; p.clock.now += 20 * 60 * 1000;
        const row = p.elements.screenerResults.children[1]; p.elements.screenerResults.scrollTop = 71;
        await p.events.focus(); assert.equal(p.timers[0].interval, 60000); await p.timers[0].fn(); await p.events.visibilitychange();
        assert.strictEqual(p.elements.screenerResults.children[1], row); assert.equal(p.elements.screenerResults.scrollTop, 71);
        assert.deepEqual(JSON.parse(p.storage.get('screener:state')).results, result());
        assert.equal(s.versionCalls, 0); assert.equal(queryCount(s), 0);
    }],
    ['expiry in the background is handled when visible again', async () => {
        const s = environment(), p = await page(s, result()); p.context.document.visibilityState = 'hidden';
        p.clock.now += HALF_HOUR_MS; await p.timers[0].fn(); assert(names(p).includes('Cached Alpha'));
        p.context.document.visibilityState = 'visible'; await p.events.visibilitychange();
        assert(names(p).includes('过期')); assert.equal(s.versionCalls, 0); assert.equal(queryCount(s), 0);
    }],
    ['expiry on an already open page clears the cache', async () => { const s = environment(); const p = await page(s, result({queried_at: new Date(NOW).toISOString()}));
        p.clock.now += HALF_HOUR_MS - 1; await check(p); assert(names(p).includes('Cached Alpha'));
        p.clock.now += 1; await check(p); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); }],
    ['manual confirm fetches new data and starts a new 30-minute lifetime', async () => {
        const s = environment(), p = await page(s, result()); p.clock.now += 20 * 60 * 1000;
        s.version = 'version-B'; s.queryPayload = result({data_version:s.version, queried_at:new Date(p.clock.now).toISOString(),
            results:[{...result().results[0], display_name:'New manual result'}]});
        await p.elements.screenerRun.click(); p.clock.now += 15 * 60 * 1000; await p.events.focus();
        assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('New manual result'));
        assert.deepEqual(JSON.parse(p.storage.get('screener:state')).results, s.queryPayload);
        assert.equal(s.versionCalls, 0); assert.equal(queryCount(s), 1);
    }],
    ['a failed query cannot resurrect the old cache', async () => { const s = environment(); const p = await page(s, result()); s.failNext = {method: 'POST', status: 503}; await p.elements.screenerRun.click(); assert(names(p).includes('查询失败')); assert(!names(p).includes('Cached Alpha')); assert.equal(JSON.parse(p.storage.get('screener:state')).results, null); }],
];
(async () => {
    const report = [];
    for (const [name, run] of cases) {
        try { await run(); report.push({name, status: 'passed'}); }
        catch (error) { report.push({name, status: 'failed', error: error.stack || String(error)}); }
    }
    console.log(JSON.stringify(report, null, 2));
    if (report.some(item => item.status !== 'passed')) process.exitCode = 1;
})();
