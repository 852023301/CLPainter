'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join, dirname} = require('node:path');
const vm = require('node:vm');
const html = readFileSync(process.argv[2], 'utf8');
const script = readFileSync(join(dirname(process.argv[2]), '_instrument_notes.js'), 'utf8');
class Element {
    constructor(tagName) { this.tagName = tagName; this.children = []; this.events = {}; this.value = ''; this.textContent = ''; }
    addEventListener(type, f) { this.events[type] = f; }
    fire(type) { return this.events[type]?.({preventDefault() {}, stopPropagation() {}}); }
    showModal() { this.open = true; }
    close() { this.open = false; this.fire('close'); }
    focus() { this.focused = true; }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
}
function boot(id) {
    const items = new Map(); const calls = []; let keys = 0;
    const document = {getElementById(key) {
        assert(html.includes('id="' + key + '"'), 'Missing control: ' + key);
        if (!items.has(key)) items.set(key, new Element('control'));
        return items.get(key);
    }, createElement: tag => new Element(tag)};
    const crypto = {getRandomValues(array) { array.fill(++keys); return array; }}; // HTTP: no randomUUID()
    const requestJson = (path, options = {}) => new Promise((resolve, reject) => calls.push({path, options, resolve, reject}));
    vm.runInNewContext(script, {document, crypto, window: {currentInstrumentId:id}, currentMarket:'market=cn', currentAssetClass:'asset_class=stock', currentSymbol:'000001SZ', requestJson, AbortController, Intl});
    return {calls, get: key => document.getElementById('note' + key)};
}
const tick = () => new Promise(resolve => setImmediate(resolve));
const row = (id, content) => ({id, instrument_id:7, content, created_at:'2026-11-28T02:03:04Z'});
(async () => {
    const absent = boot(null); assert(absent.get('Open').disabled); assert.equal(absent.calls.length, 0);
    const {get, calls} = boot(7);
    assert.equal(calls.length, 0); get('Open').fire('click'); assert(get('Dialog').open);
    assert.equal(calls.length, 1); assert.equal(calls[0].path, '/api/v1/instruments/7/notes?expected_identity=cn%3Astock%3A000001SZ');
    calls[0].reject(Error('offline')); await tick(); assert(get('ListStatus').textContent.includes('失败'));
    get('More').fire('click'); calls[1].resolve({items: [], next_before_id:null}); await tick();
    assert(get('ListStatus').textContent.includes('暂无')); assert(get('More').hidden);
    const text = '<b>shared, multiline</b>\nsecond';
    get('Content').value = text; get('Content').fire('input');
    get('Form').fire('submit'); get('Form').fire('submit'); assert.equal(calls.length, 3);
    const payload = JSON.parse(calls[2].options.body); assert.equal(payload.content, text);
    assert.match(payload.request_id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    calls[2].reject(Error('timeout')); await tick(); assert.equal(get('Content').value,text);
    get('Close').fire('click'); get('Open').fire('click'); assert.equal(calls.length, 4);
    get('Form').fire('submit'); assert.equal(JSON.parse(calls[4].options.body).request_id, payload.request_id);
    calls[4].resolve(row(4,text)); await tick(); assert.equal(get('Content').value, '');
    calls[3].resolve({items:[row(4,text),row(3,'older')], next_before_id:3}); await tick();
    assert.equal(get('List').children.length,2); const first=get('List').children[0];
    assert.equal(first.children[1].textContent,text); assert(first.children[0].textContent.includes('10:03:04'));
    get('More').fire('click'); assert(calls[5].path.endsWith('&before_id=3')); calls[5].reject(Error('offline')); await tick();
    assert.equal(get('List').children.length,2); get('More').fire('click'); assert.equal(calls[6].path,calls[5].path);
    calls[6].resolve({items:[row(2,'oldest')],next_before_id:null}); await tick(); assert.equal(get('List').children.length,3);
    assert(get('More').hidden);
    get('Close').fire('click'); get('Open').fire('click'); get('Close').fire('click'); get('Open').fire('click');
    calls[8].resolve({items:[row(9,'fresh')],next_before_id:null}); await tick();
    calls[7].resolve({items:[row(8,'stale')],next_before_id:null}); await tick();
    assert.deepEqual(get('List').children.map(li=>li.children[1].textContent), ['fresh']);
    console.log('Shared note dialog: lazy reads, append/retry, pagination, late responses, Beijing time and plain text passed.');
})().catch(e => {console.error(e); process.exitCode=1;});
