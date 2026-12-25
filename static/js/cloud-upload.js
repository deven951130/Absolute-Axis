/**
 * Absolute Axis - 私有雲上傳佇列
 * - 每檔切成 8 MB 一段（不受 Cloudflare 單次 100 MB 限制），最多同時傳 2 個檔案
 * - 斷線自動重試；重新整理後再選同一個檔案會從中斷的地方接著傳
 * - 同名檔案先問：取代（舊的留成版本）、兩個都保留、略過；可套用到全部
 */
const CloudUpload = {
    CHUNK: 8 * 1024 * 1024,
    items: [], active: 0, applyAll: null, asking: Promise.resolve(), restart: false,

    pick(kind, restart = false) {
        this.restart = restart;
        document.getElementById('new-menu').style.display = 'none';
        document.getElementById(kind === 'folder' ? 'nas-up-dir' : 'nas-up').click();
    },

    picked(input) {
        this.add([...input.files].map((file) => ({ file, subdir: (file.webkitRelativePath || '').split('/').slice(0, -1).join('/') })));
        input.value = '';
    },

    add(files) {
        const { path, space, canEdit } = NASManager.state;
        if (!files.length) return;
        if (!canEdit) return toastText('你只有檢視權限，不能上傳到這裡', 'warning');
        if (!this.items.some((i) => ['wait', 'run', 'paused'].includes(i.state))) { this.items = []; this.applyAll = null; }
        files.filter(({ file }) => !file.name.startsWith('.')).forEach(({ file, subdir }) => this.items.push({ file, subdir, path, space, sent: 0, state: 'wait', note: '' }));
        this.render();
        this.pump();
    },

    pump() {
        while (this.active < 2) {
            const it = this.items.find((i) => i.state === 'wait');
            if (!it) break;
            it.state = 'run';
            this.active++;
            this.send(it).catch((err) => { if (it.state === 'run') { it.state = 'error'; it.note = err.message; } })
                .finally(() => { this.active--; this.render(); this.pump(); });
        }
        if (!this.active && this.items.length && !this.items.some((i) => i.state === 'wait')) this.finished();
    },

    memo(it) { return `axis-up|${it.space}|${it.path}|${it.subdir}|${it.file.name}|${it.file.size}|${it.file.lastModified}`; },

    async send(it) {
        it.speedFrom = { t: Date.now(), sent: null };
        if (!it.id) {
            const saved = localStorage.getItem(this.memo(it));
            if (saved) try { const s = await cloudApi(`/api/cloud/uploads/${saved}`); it.id = saved; it.sent = s.received; it.note = '接續上次的進度'; } catch (_) { localStorage.removeItem(this.memo(it)); }
        }
        if (!it.id) {
            const body = { name: it.file.name, size: it.file.size, path: it.path, subdir: it.subdir, space: it.space, conflict: it.conflict || this.applyAll || 'ask' };
            let r = await cloudApi('/api/cloud/uploads', body);
            if (r.status === 'conflict') {
                it.note = '等你決定怎麼處理同名檔案';
                this.render();
                // 一次只問一個；前一個選了「全部套用」就不再問
                const choice = await (this.asking = this.asking.then(() => this.applyAll || this.askConflict(it, r)));
                it.note = '';
                r = choice === 'skip' ? { status: 'skipped' } : await cloudApi('/api/cloud/uploads', { ...body, conflict: choice });
            }
            if (r.status === 'skipped') { it.state = 'skipped'; it.note = '已略過（同名）'; return; }
            it.id = r.id;
            localStorage.setItem(this.memo(it), it.id);
        }
        it.speedFrom = { t: Date.now(), sent: it.sent };
        let tries = 0;
        while (it.sent < it.file.size) {
            if (it.state !== 'run') return;   // 暫停或取消
            try {
                it.sent = await this.chunk(it);
                tries = 0;
                it.note = '';
            } catch (err) {
                if (it.state !== 'run') return;
                if (err.received !== undefined) { it.sent = err.received; continue; }
                if (err.fatal || ++tries > 5) throw err;
                it.note = `連線中斷，第 ${tries} 次重試…`;
                this.render();
                await new Promise((r) => setTimeout(r, Math.min(15000, 1000 * 2 ** (tries - 1))));
                try { it.sent = (await cloudApi(`/api/cloud/uploads/${it.id}`)).received; } catch (_) { /* 下一輪再試 */ }
            }
        }
        if (it.state !== 'run') return;
        const r = await cloudApi(`/api/cloud/uploads/${it.id}/finish`, undefined, 'POST');
        localStorage.removeItem(this.memo(it));
        it.state = 'done';
        it.note = r.name !== it.file.name ? `存成「${r.name}」` : '';
        const s = NASManager.state;
        if (s.mode !== 'trash' && !s.searching && s.path === it.path && s.space === it.space) { clearTimeout(this._refresh); this._refresh = setTimeout(() => NASManager.reload(), 400); }
    },

    /** 用 XMLHttpRequest 才拿得到上傳中的進度 */
    chunk(it) {
        const from = it.sent;
        const blob = it.file.slice(from, from + this.CHUNK);
        return new Promise((resolve, reject) => {
            const x = it.xhr = new XMLHttpRequest();
            x.open('PUT', `/api/cloud/uploads/${it.id}?offset=${from}`);
            x.setRequestHeader('Authorization', `Bearer ${authToken}`);
            x.timeout = 180000;
            x.upload.onprogress = (e) => { it.sent = from + Math.min(e.loaded, blob.size); this.progress(it); };
            x.onload = () => {
                let d = {};
                try { d = JSON.parse(x.responseText); } catch (_) { /* 不是 JSON */ }
                if (x.status === 200) return resolve(d.received);
                it.sent = from;
                const err = new Error(typeof d.detail === 'string' ? d.detail : `伺服器回應 ${x.status}`);
                if (x.status === 409 && d.detail) err.received = d.detail.received;
                else err.fatal = x.status >= 400 && x.status < 500 && x.status !== 408 && x.status !== 429;
                if (x.status === 404) { localStorage.removeItem(this.memo(it)); it.id = null; }
                reject(err);
            };
            x.onerror = x.ontimeout = x.onabort = () => { it.sent = from; reject(new Error('連線中斷')); };
            x.send(blob);
        });
    },

    async askConflict(it, info) {
        return new Promise((resolve) => {
            const all = h('input', { type: 'checkbox' });
            const done = (v) => { if (all.checked) this.applyAll = v; dlg.close(); dlg.remove(); resolve(v); };
            const many = this.items.filter((i) => i.state === 'wait').length;
            const dlg = h('dialog', { class: 'axis-ask', 'aria-labelledby': 'up-ask-t' },
                h('p', { class: 'axis-ask-title', id: 'up-ask-t', text: `「${it.file.name}」已經存在` }),
                h('p', { class: 'axis-ask-msg', text: `現有：${NASManager.formatSize(info.size)}，${info.modified}\n要上傳：${NASManager.formatSize(it.file.size)}，${new Date(it.file.lastModified).toLocaleString('zh-TW', { dateStyle: 'short', timeStyle: 'short' })}` }),
                h('div', { class: 'up-choices' },
                    info.is_dir ? null : h('button', { type: 'button', class: 'btn btn-primary', text: '取代（舊的留成版本）', onclick: () => done('replace') }),
                    h('button', { type: 'button', class: 'btn btn-outline', text: '兩個都保留', onclick: () => done('rename') }),
                    h('button', { type: 'button', class: 'btn btn-outline', text: '略過', onclick: () => done('skip') })),
                many ? h('label', { class: 'cx-check' }, all, `其他 ${many} 個檔案遇到同名時也這樣處理`) : null);
            dlg.oncancel = (e) => { e.preventDefault(); done('skip'); };
            document.body.append(dlg);
            dlg.showModal();
        });
    },

    pause(it) { it.state = 'paused'; it.xhr?.abort(); this.render(); },
    resume(it) { it.state = 'wait'; it.note = ''; this.render(); this.pump(); },
    async cancel(it) {
        it.state = 'cancelled';
        it.xhr?.abort();
        localStorage.removeItem(this.memo(it));
        if (it.id) await cloudApi(`/api/cloud/uploads/${it.id}`, undefined, 'DELETE').catch(() => {});
        this.items = this.items.filter((i) => i !== it);
        this.render();
    },

    async finished() {
        const bad = this.items.filter((i) => i.state === 'error').length;
        const ok = this.items.filter((i) => i.state === 'done').length;
        if (this.items.some((i) => i.state === 'paused')) return;
        if (ok) toastText(`上傳完成 ${ok} 個${bad ? `，${bad} 個失敗` : ''}`, bad ? 'warning' : 'success');
        if (this.restart && ok && !bad) {
            this.restart = false;
            toastText('正在重新啟動伺服器…', 'info');
            await authFetch('/api/action/restart', { method: 'POST' }).catch(() => {});
            setTimeout(() => location.reload(), 3000);
        }
    },

    progress(it) {
        if (it.bar) it.bar.style.width = `${it.file.size ? it.sent / it.file.size * 100 : 100}%`;
        if (it.meta) it.meta.textContent = this.describe(it);
    },
    describe(it) {
        const f = NASManager.formatSize;
        if (it.note) return it.note;
        if (it.state === 'done') return `${f(it.file.size)} · 完成`;
        if (it.state === 'wait') return '等待中';
        if (it.state === 'paused') return `已暫停 · ${f(it.sent)} / ${f(it.file.size)}`;
        const secs = (Date.now() - it.speedFrom.t) / 1000;
        const speed = secs > 0.5 ? (it.sent - (it.speedFrom.sent || 0)) / secs : 0;
        const left = speed > 0 ? Math.ceil((it.file.size - it.sent) / speed) : 0;
        return `${f(it.sent)} / ${f(it.file.size)}${speed > 0 ? ` · ${f(speed)}/秒 · 剩 ${left > 90 ? `${Math.ceil(left / 60)} 分` : `${left} 秒`}` : ''}`;
    },

    render() {
        const box = document.getElementById('upload-monitor');
        if (!box) return;
        box.hidden = !this.items.length;
        const busy = this.items.filter((i) => ['wait', 'run', 'paused'].includes(i.state)).length;
        const btn = (text, run) => h('button', { type: 'button', class: 'btn btn-sm btn-outline', text, onclick: run });
        box.replaceChildren(
            h('div', { class: 'up-head' }, h('b', { role: 'status', text: busy ? `上傳中，還有 ${busy} 個` : '上傳清單' }),
                busy ? null : btn('關閉', () => { this.items = []; this.render(); })),
            h('ul', { class: 'up-list' }, ...this.items.map((it) => {
                it.bar = h('div', { class: 'progress-fill' });
                it.meta = h('span', { class: 'up-meta num' });
                const li = h('li', { dataset: { state: it.state } },
                    h('div', { class: 'up-main' }, h('span', { class: 'up-name', text: (it.subdir ? it.subdir + '/' : '') + it.file.name }), it.meta, h('div', { class: 'progress-bar' }, it.bar)),
                    it.state === 'run' ? btn('暫停', () => this.pause(it)) : it.state === 'paused' ? btn('繼續', () => this.resume(it)) : it.state === 'error' ? btn('重試', () => this.resume(it)) : null,
                    ['run', 'paused', 'wait', 'error'].includes(it.state) ? btn('取消', () => this.cancel(it)) : null);
                this.progress(it);
                return li;
            })));
    },

    // ---------- 拖曳上傳 ----------
    async dropped(dt) {
        const out = [];
        const walk = async (entry, dir) => {
            if (entry.isFile) return out.push({ file: await new Promise((ok, no) => entry.file(ok, no)), subdir: dir });
            const reader = entry.createReader();
            for (;;) {   // 一次最多給 100 個，要讀到空為止
                const batch = await new Promise((ok, no) => reader.readEntries(ok, no));
                if (!batch.length) break;
                for (const e of batch) await walk(e, dir ? `${dir}/${entry.name}` : entry.name);
            }
        };
        const entries = [...dt.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
        try { for (const e of entries) await walk(e, ''); } catch (_) { return toastText('讀不到拖進來的檔案', 'error'); }
        this.add(out);
    },
};
window.CloudUpload = CloudUpload;

(() => {
    const zone = (e) => document.getElementById('view-cloud')?.classList.contains('active') && [...(e.dataTransfer?.types || [])].includes('Files');
    const mark = (on) => document.querySelector('.files-main')?.classList.toggle('dropping', on);
    document.addEventListener('dragover', (e) => { if (zone(e)) { e.preventDefault(); mark(true); } });
    document.addEventListener('dragleave', (e) => { if (!e.relatedTarget) mark(false); });
    document.addEventListener('drop', (e) => { if (zone(e)) { e.preventDefault(); mark(false); CloudUpload.dropped(e.dataTransfer); } });
    window.addEventListener('beforeunload', (e) => { if (CloudUpload.items.some((i) => ['run', 'wait'].includes(i.state))) e.preventDefault(); });
})();
