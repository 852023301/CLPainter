'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {boot, makeServer, flush} = require('./frontend_screener_presets.js');
const NOW = Date.parse('2026-11-22T02:00:00Z');
const clone = value => JSON.parse(JSON.stringify(value));
const filters = {market: 'cn', asset_class: 'stock', frequency: '1day', scope: 'bi', second_point_type: 0, third_point_type: null};
const result = (changes = {}) => ({count: 1, results: [{code: 'AAA', display_name: 'Cached Alpha', asset_class: 'stock', frequencies: ['1day'], url: '/chart?symbol=AAA'}], data_version: 'version-A', queried_at: new Date(NOW - 1000).toISOString(), ...changes});
function environment() {
    const server = makeServer(), original = server.fetch;
    server.version = 'version-A'; server.versionCalls = 0; server.failVersion = false;
    server.fetch = async (url, config) => {
        if (url.endsWith('/version')) {
            server.versionCalls += 1;
            if (server.holdVersion) { server.holdVersion = false; await new Promise(resolve => server.releaseVersion = resolve); }
            if (server.failVersion) throw new Error('version offline');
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
    ['fresh snapshot is marked unverified until the version returns', async () => { const s = environment(); s.holdVersion = true; const p = await page(s, result(), {storage: resultHandoff()}); assert(names(p).includes('Cached Alpha')); assert(p.elements.screenerCacheStatus.textContent.includes('核验中')); assert(!p.elements.screenerCacheStatus.textContent.includes('已核对')); assert.equal(s.versionCalls, 1); s.releaseVersion(); await flush(); assert(names(p).includes('Cached Alpha')); assert.equal(queryCount(s), 0); assert.equal(p.elements.screenerResults.scrollTop, 40); assert(p.elements.screenerCacheStatus.textContent.includes('2026')); }],
    ['ordinary reload waits for verification before presenting old rows', async () => {
        const s = environment(); s.holdVersion = true; const p = await page(s, result());
        const hiddenWhilePending = !names(p).includes('Cached Alpha');
        s.releaseVersion(); await flush();
        assert(hiddenWhilePending); assert(names(p).includes('Cached Alpha')); assert.equal(queryCount(s), 0);
    }],
    ['changed version clears old names and scroll', async () => { const s = environment(); s.version = 'version-B'; const p = await page(s, result()); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); assert.equal(JSON.parse(p.storage.get('screener:state')).results, null); assert.equal(p.field('second_point_type').value, '0'); assert.equal(p.storage.has('screener:results-scroll'), false); assert.equal(queryCount(s), 0); }],
    ['legacy unversioned cache is never shown', async () => { const s = environment(); const cached = result(); delete cached.data_version; const p = await page(s, cached); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); assert.equal(queryCount(s), 0); }],
    ['expired cache is rejected without network query', async () => { const s = environment(); const p = await page(s, result({queried_at: new Date(NOW - 5 * 60 * 1000 - 1).toISOString()})); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); assert.equal(queryCount(s), 0); }],
    ['future or malformed timestamps are not trusted', async () => { for (const timestamp of ['invalid', new Date(NOW + 10 * 60 * 1000).toISOString()]) { const p = await page(environment(), result({queried_at: timestamp})); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); } }],
    ['version failure retains the snapshot and position; retry does not rerun the query', async () => {
        const s = environment(); s.failVersion = true;
        const p = await page(s, result(), {storage: resultHandoff()});
        assert(names(p).includes('Cached Alpha')); assert(!names(p).includes('没有匹配'));
        assert.deepEqual(JSON.parse(p.storage.get('screener:state')).results, result());
        assert(p.elements.screenerCacheStatus.textContent.includes('版本未核验'));
        assert(!p.elements.screenerRun.disabled); assert.equal(p.elements.screenerCacheRetry.hidden, false);
        const row = p.elements.screenerResults.children[1]; p.elements.screenerResults.scrollTop = 71;
        s.failVersion = false; await p.elements.screenerCacheRetry.click(); await flush();
        assert.strictEqual(p.elements.screenerResults.children[1], row);
        assert.equal(p.elements.screenerResults.scrollTop, 71); assert(p.elements.screenerCacheRetry.hidden);
        assert(p.elements.screenerCacheStatus.textContent.includes('已核对')); assert.equal(queryCount(s), 0);
    }],
    ['ordinary offline reload preserves a retryable cache without presenting it as verified', async () => {
        const s = environment(); s.failVersion = true; const p = await page(s, result());
        assert(!names(p).includes('Cached Alpha')); assert(!names(p).includes('没有匹配'));
        assert.deepEqual(JSON.parse(p.storage.get('screener:state')).results, result());
        s.failVersion = false; s.version = 'changed'; await p.elements.screenerCacheRetry.click(); await flush();
        assert.equal(JSON.parse(p.storage.get('screener:state')).results, null);
        assert(names(p).includes('已更新')); assert(p.elements.screenerCacheRetry.hidden); assert.equal(queryCount(s), 0);
    }],
    ['options outage on the destination is independent of result restoration', async () => {
        const s = environment(); const a = await page(s, result());
        a.elements.screenerResults.scrollTop = 18; await a.elements.screenerResults.children[1].click();
        s.failOptions = true;
        const b = await page(s, null, {storage: a.storage, now: NOW + 10000});
        assert(names(b).includes('Cached Alpha')); assert(names(b).includes('最近'));
        assert.equal(b.elements.screenerResults.scrollTop, 18); assert.equal(b.field('second_point_type').value, '0');
        assert(b.elements.screenerRun.disabled); assert(b.elements.screenerCacheStatus.textContent.includes('已核对'));
        const row = b.elements.screenerResults.children[1]; s.failOptions = false;
        await b.elements.screenerFilters.querySelectorAll('button')[0].click(); await flush();
        assert(!b.elements.screenerRun.disabled); assert.strictEqual(b.elements.screenerResults.children[1], row);
        assert.equal(queryCount(s), 0);
    }],
    ['rapid navigation ignores interrupted and stale old-page checks on shared storage', async () => {
        const s = environment(); const a = await page(s, null);
        await a.elements.screenerRun.click(); const saved = JSON.parse(a.storage.get('screener:state')).results;
        a.clock.now += 10000; s.holdVersion = true; const lateA = a.events.focus(); await flush();
        a.elements.screenerResults.scrollTop = 51; await a.elements.screenerResults.children[1].click();
        const calls = s.versionCalls, releaseA = s.releaseVersion;
        await a.timers[0].fn(); await flush(); // A poll between clicking and pagehide must not consume the handoff.
        s.failVersion = true; releaseA(); await lateA; s.failVersion = false;
        assert.equal(s.versionCalls, calls);
        assert.deepEqual(JSON.parse(a.storage.get('screener:state')).results, saved);
        s.holdVersion = true; const b = await page(s, null, {storage: a.storage, now: a.clock.now});
        assert(names(b).includes('最近')); assert.equal(b.elements.screenerResults.scrollTop, 51);
        b.elements.screenerResults.scrollTop = 72; await b.elements.screenerResults.children[1].click();
        s.version = 'late-mismatch'; s.releaseVersion(); await flush(); s.version = saved.data_version;
        const c = await page(s, null, {storage: b.storage, now: a.clock.now + 1000});
        assert.deepEqual(JSON.parse(c.storage.get('screener:state')).results, saved);
        assert(names(c).includes('最近')); assert.equal(c.elements.screenerResults.scrollTop, 72); assert.equal(queryCount(s), 1);
    }],
    ['back-forward cache resumes from the destination state, not a discarded old result', async () => {
        const s = environment(), a = await page(s, result());
        s.holdVersion = true; const old = a.events.focus(); await flush();
        a.events.pagehide({persisted:true});
        const b = await page(s, null, {storage:a.storage}); await b.elements.screenerReset.click();
        await a.events.pageshow({persisted:true}); s.releaseVersion(); await old; await flush();
        assert(!names(a).includes('Cached Alpha')); assert(names(a).includes('选择条件后点击确认'));
        assert.equal(JSON.parse(b.storage.get('screener:state')).results, null);
        await a.elements.screenerRun.click(); assert(names(a).includes('Cached Alpha'));
        s.version = 'changed'; await a.events.focus(); assert(!names(a).includes('Cached Alpha'));
    }],
    ['invalid cached rows cannot break page startup', async () => {
        const s = environment(); const p = await page(s, result({results: [null]}));
        assert.equal(JSON.parse(p.storage.get('screener:state')).results, null);
        assert(names(p).includes('重新查询')); assert.equal(s.versionCalls, 0);
    }],
    ['failed validation cannot extend an expired snapshot', async () => {
        const s = environment(); s.holdVersion = true; const p = await page(s, result());
        p.clock.now += 5 * 60 * 1000; s.failVersion = true; s.releaseVersion(); await flush();
        assert.equal(JSON.parse(p.storage.get('screener:state')).results, null); assert(!names(p).includes('Cached Alpha'));
        assert(names(p).includes('过期')); assert.equal(queryCount(s), 0);
    }],
    ['successful empty result can be restored', async () => { const s = environment(); const p = await page(s, result({count: 0, results: []})); assert.equal(s.versionCalls, 1); assert(names(p).includes('没有匹配')); assert.equal(queryCount(s), 0); }],
    ['late validation cannot replace a new query', async () => { const s = environment(); s.holdVersion = true; const p = await page(s, result()); s.queryPayload = result({results: [{code: 'NEW', display_name: 'New query result', asset_class: 'stock', frequencies: ['1day'], url: '/chart?symbol=NEW'}], data_version: 'version-B', queried_at: new Date(NOW).toISOString()}); await p.elements.screenerRun.click(); assert(names(p).includes('New query result')); s.version = 'version-B'; s.releaseVersion(); await flush(); assert(names(p).includes('New query result')); assert.equal(queryCount(s), 1); }],
    ['reset invalidates a held validation', async () => { const s = environment(); s.holdVersion = true; const p = await page(s, result()); await p.elements.screenerReset.click(); s.releaseVersion(); await flush(); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('选择条件后点击确认')); assert.equal(queryCount(s), 0); }],
    ['focus and polling invalidate a changed dataset', async () => { const s = environment(); const p = await page(s, result()); assert(names(p).includes('Cached Alpha')); s.version = 'version-B'; await p.events.focus(); await flush(); assert(!names(p).includes('Cached Alpha')); assert.equal(queryCount(s), 0); const s2 = environment(); const p2 = await page(s2, result()); assert(p2.timers.some(item => item.interval === 60000)); s2.version = 'version-B'; await p2.timers[0].fn(); await flush(); assert(!names(p2).includes('Cached Alpha')); }],
    ['background checks are skipped until visible', async () => { const s = environment(); const p = await page(s, result()); const calls = s.versionCalls; p.context.document.visibilityState = 'hidden'; await p.timers[0].fn(); await flush(); assert.equal(s.versionCalls, calls); p.context.document.visibilityState = 'visible'; s.version = 'version-B'; await p.events.visibilitychange(); await flush(); assert(!names(p).includes('Cached Alpha')); }],
    ['expiry on an already open page clears the cache', async () => { const s = environment(); const p = await page(s, result()); p.clock.now += 5 * 60 * 1000 + 1; await check(p); assert(!names(p).includes('Cached Alpha')); assert(names(p).includes('重新查询')); }],
    ['parallel validation requests are deduplicated', async () => { const s = environment(); const p = await page(s, result()); s.holdVersion = true; const first = vm.runInContext('restoreScreenerCache()', p.context); const second = vm.runInContext('restoreScreenerCache()', p.context); await flush(); assert.equal(s.versionCalls, 2); s.releaseVersion(); await Promise.all([first, second]); }],
    ['manual query recovers after invalidation', async () => { const s = environment(); s.version = 'version-B'; const p = await page(s, result()); s.queryPayload = result({data_version: 'version-B', queried_at: new Date(NOW).toISOString()}); await p.elements.screenerRun.click(); assert(names(p).includes('Cached Alpha')); assert.equal(queryCount(s), 1); assert.equal(JSON.parse(p.storage.get('screener:state')).results.data_version, 'version-B'); }],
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
