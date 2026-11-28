    // 备注不属于图表数据：打开弹窗才读取，周期切换不预取数量或内容。
    function initInstrumentNotes(instrumentId, request) {
        const get = suffix => document.getElementById('note' + suffix);
        const opener = get('Open');
        opener.disabled = !Number.isSafeInteger(instrumentId) || instrumentId <= 0;
        if (opener.disabled) {
            opener.title = '当前标的尚未登记，暂不可添加备注';
            return;
        }
        const dialog = get('Dialog'), form = get('Form'), input = get('Content');
        const add = get('Add'), feedback = get('SaveStatus'), list = get('List');
        const status = get('ListStatus'), more = get('More');
        const identity = [currentMarket.replace(/^market=/, ''), currentAssetClass.replace(/^asset_class=/, ''), currentSymbol].join(':');
        const url = '/api/v1/instruments/' + instrumentId + '/notes?expected_identity=' + encodeURIComponent(identity);
        const notes = new Map();
        let reader = null, cursor = null, readError = '', writing = false, submission = null, formatter;

        function syncForm() {
            input.readOnly = writing;
            add.disabled = writing || !input.value.trim();
            add.textContent = writing ? '正在保存…' : '追加备注';
        }
        function syncList() {
            status.textContent = reader ? '正在读取备注…' : readError || (notes.size ? '' : '暂无备注。');
            more.hidden = !!reader || (!readError && cursor === null);
            more.textContent = readError ? '重试加载' : '加载更多';
        }
        function valid(note) {
            return note && note.instrument_id === instrumentId && Number.isSafeInteger(note.id) && note.id > 0
                && typeof note.content === 'string' && Number.isFinite(Date.parse(note.created_at));
        }
        function merge(batch) {
            for (const note of batch) notes.set(note.id, note);
            formatter ??= new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit',
                day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'});
            // POST 的应答可能早于打开/翻页的 GET；按 ID 合并而非用迟到的响应覆盖列表。
            const ordered = [...notes.values()].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id);
            list.replaceChildren(...ordered.map(note => {
                const li = document.createElement('li'), time = document.createElement('time'), text = document.createElement('p');
                time.dateTime = note.created_at;
                time.textContent = formatter.format(new Date(note.created_at));
                text.textContent = note.content;
                li.append(time, text);
                return li;
            }));
        }
        function cancelRead() {
            const previous = reader;
            reader = null;
            previous?.abort();
        }
        async function load() {
            if (reader || !dialog.open) return;
            const current = new AbortController();
            reader = current;
            readError = '';
            syncList();
            try {
                const page = await request(url + (cursor === null ? '' : '&before_id=' + cursor),
                    {cache: 'no-store', signal: current.signal});
                if (reader !== current) return;
                if (!Array.isArray(page?.items) || !page.items.every(valid) || !(page.next_before_id === null ||
                    (Number.isSafeInteger(page.next_before_id) && page.next_before_id > 0))) throw new Error('响应格式有误');
                merge(page.items);
                cursor = page.next_before_id;
            } catch (error) {
                if (reader === current) readError = '备注加载失败：' + error.message;
            } finally {
                if (reader === current) { reader = null; syncList(); }
            }
        }
        function requestId() {
            if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
            // 局域网 HTTP 没有 randomUUID，但可以使用 getRandomValues 生成 UUID v4。
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            bytes[6] = (bytes[6] & 15) | 64;
            bytes[8] = (bytes[8] & 63) | 128;
            const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
            return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
        }
        form.addEventListener('submit', async event => {
            event.preventDefault();
            const content = input.value.trim();
            if (!dialog.open || writing || !content) return;
            writing = true;
            syncForm();
            feedback.textContent = '正在保存…';
            try {
                if (submission?.content !== content) submission = {content, request_id: requestId()};
                const note = await request(url, {method: 'POST', body: JSON.stringify(submission)});
                if (!valid(note)) throw new Error('响应格式有误');
                merge([note]);
                submission = null;
                input.value = '';
                feedback.textContent = '备注已追加。';
                syncList();
            } catch (error) {
                feedback.textContent = '保存未确认：' + error.message + '。原文已保留，重试相同内容不会重复。';
            } finally {
                writing = false;
                syncForm();
            }
        });
        opener.addEventListener('click', () => {
            if (dialog.open) return;
            cancelRead();
            notes.clear();
            cursor = null;
            list.replaceChildren();
            if (!writing && !submission) feedback.textContent = '';
            syncForm();
            dialog.showModal();
            load();
        });
        get('Close').addEventListener('click', () => dialog.close());
        dialog.addEventListener('close', () => {
            if (dialog.open) return;
            cancelRead();
            opener.focus();
        });
        dialog.addEventListener('keydown', event => event.stopPropagation());
        more.addEventListener('click', load);
        input.addEventListener('input', syncForm);
    }
    initInstrumentNotes(window.currentInstrumentId, requestJson);
