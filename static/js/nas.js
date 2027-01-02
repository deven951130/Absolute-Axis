/**
 * Absolute Axis - 私有雲（檔案總管）
 * 分工：nas.js 列表與檔案操作｜cloud-panel.js 詳細資訊、共用、版本、活動、用量｜cloud-upload.js 上傳佇列｜cloud-preview.js 預覽
 * 檔名與帳號一律用 h()／textContent 顯示，不組 HTML。
 */

const CLOUD_KIND = { folder: '資料夾', image: '圖片', video: '影片', audio: '聲音', doc: '文件', archive: '壓縮檔', other: '其他' };
const CLOUD_EXT = {
    image: ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.heic', '.avif', '.bmp', '.svg', '.tif', '.tiff'],
    video: ['.mp4', '.m4v', '.mov', '.webm', '.mkv', '.avi', '.ogv', '.wmv', '.ts'],
    audio: ['.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg', '.opus'],
    doc: ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.odt', '.ods', '.odp', '.txt', '.md', '.csv', '.rtf', '.epub'],
    archive: ['.zip', '.rar', '.7z', '.tar', '.gz', '.xz', '.iso'],
};
const CLOUD_THUMB = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.avif', '.tif', '.tiff'];
const CLOUD_MODES = { drive: '我的雲端硬碟', shared: '與我共用', starred: '已加星號', recent: '最近使用', trash: '最近刪除', sharing: '我分享的' };

/** 呼叫私有雲 API；失敗時丟出伺服器給的中文原因 */
async function cloudApi(url, body, method) {
    const res = await authFetch(url, body === undefined && !method ? {} : {
        method: method || 'POST', headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
        const err = new Error(typeof data.detail === 'string' ? data.detail : `伺服器回應 ${res.status}`);
        err.status = res.status;
        err.detail = data.detail;
        throw err;
    }
    return data;
}

function cloudIcon(path) {
    const s = h('span', { class: 'cx-ico', 'aria-hidden': 'true' });
    s.innerHTML = `<svg viewBox="0 0 24 24">${path}</svg>`;  // 只傳入下面的固定圖形
    return s;
}
const CX = {
    open: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    dl: '<path d="M12 4v11M7.5 11l4.5 4.5L16.5 11M5 20h14"/>',
    share: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M18 8v6M15 11h6"/>',
    star: '<path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/>',
    rename: '<path d="M4 20h4L19 9l-4-4L4 16zM13 7l4 4"/>',
    move: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 13h6M12.500 10.500L15 13l-2.500 2.500"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    info: '<circle cx="12" cy="12" r="8.500"/><path d="M12 11v5M12 8h.01"/>',
    trash: '<path d="M4 7h16M9 7V4.500h6V7M6 7l1 13h10l1-13"/>',
    back: '<path d="M4 9h10a5 5 0 0 1 0 10H9M8 5L4 9l4 4"/>',
    more: '<circle cx="5.500" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18.500" cy="12" r="1"/>',
};

const NASManager = {
    state: {
        mode: 'drive', path: '', space: '', top: '', items: [], view: [], selected: new Set(), anchor: null, loadSeq: 0, canEdit: true,
        viewMode: localStorage.getItem('nas_view_mode') || 'grid',
        sort: localStorage.getItem('nas_sort') || 'name', desc: localStorage.getItem('nas_sort_desc') === '1',
        kind: '', q: '', searching: false,
        cols: JSON.parse(localStorage.getItem('nas_cols') || '["modified","kind","size"]'),
    },

    // ==================== 載入 ====================
    async nav(mode, space = '') {
        Object.assign(this.state, { mode, path: '', space, top: '', q: '', kind: '' });
        const q = document.getElementById('cloud-q');
        if (q) q.value = '';
        await this.loadFiles('', space);
    },

    /** 目前所在的共用資料夾；在個人空間時是 undefined */
    group() { return this.state.mode === 'drive' ? cloudGroupList.find((g) => g.space === this.state.space) : undefined; },
    async openGroup(g) {
        await this.nav('drive', g.space);
    },
    markNav() {
        const s = this.state;
        document.querySelectorAll('.nas-nav').forEach((e) => {
            const on = e.dataset.space ? s.mode === 'drive' && e.dataset.space === s.space : e.id === `nas-nav-${s.mode}` && !(s.mode === 'drive' && s.space);
            e.classList.toggle('active', on);
            if (on) e.setAttribute('aria-current', 'page'); else e.removeAttribute('aria-current');
        });
    },

    /** 目前位置重新整理 */
    reload() { return this.state.q ? this.search() : this.loadFiles(this.state.path, this.state.space); },

    async loadFiles(path = '', space = this.state.space) {
        const exp = document.getElementById('nas-explorer');
        if (!exp) return;
        const s = this.state;
        const seq = ++s.loadSeq;   // 連點不同資料夾時以最後一次為準
        if (path && ['starred', 'recent'].includes(s.mode)) s.mode = 'drive';
        const moved = s.path !== path || s.space !== space;
        Object.assign(s, { path, space, q: '', searching: false });
        const q = document.getElementById('cloud-q');
        if (q) q.value = '';
        if (moved) this.clearSelection(false);
        if (s.mode === 'drive' && !space) localStorage.setItem('nas_current_path', path);
        this.markNav();
        this.renderCrumb();
        this.renderTools();
        if (s.mode === 'sharing') return CloudPanel.renderSharing(exp, seq);
        try {
            const mode = s.mode === 'shared' && path ? 'drive' : s.mode;
            const data = await cloudApi(`/api/nas/list?path=${encodeURIComponent(path)}&mode=${mode}&space=${encodeURIComponent(space)}`);
            if (seq !== s.loadSeq) return;
            s.items = data.files;
            s.canEdit = mode === 'drive' ? data.permission !== 'view' : false;
            this.renderTools();
            this.updateQuota(data);
            this.render();
        } catch (err) {
            if (seq !== s.loadSeq) return;
            if (err.status === 404 && path) {   // 上次停留的資料夾已經不在：回到最上層
                toastText('資料夾已被移動或刪除，已回到上一層', 'warning');
                return this.loadFiles(space ? '' : path.split('/').slice(0, -1).join('/'), space && !path.includes('/') ? '' : space);
            }
            s.items = s.view = [];
            exp.className = 'file-list';
            exp.replaceChildren(axisState('error', '讀不到檔案', err.message, { retry: () => this.loadFiles(path, space) }));
        }
    },

    async search() {
        const s = this.state;
        const exp = document.getElementById('nas-explorer');
        const seq = ++s.loadSeq;
        s.searching = true;
        this.clearSelection(false);
        this.renderTools();
        exp.className = 'file-list';
        exp.replaceChildren(h('p', { class: 'w-muted cx-wait', role: 'status', text: '搜尋中…' }));
        try {
            const p = new URLSearchParams({ q: s.q, kind: s.kind, path: s.path, space: s.space });
            const everywhere = s.mode === 'drive' && !s.path && !s.space && s.q.trim() && !s.kind;   // 最上層：用索引一起找共用資料夾
            const data = await cloudApi(everywhere ? `/api/shared/search?q=${encodeURIComponent(s.q)}` : `/api/cloud/search?${p}`);
            if (seq !== s.loadSeq) return;
            s.items = data.files;
            this.render();
            if (data.more) exp.append(h('p', { class: 'w-muted cx-wait', text: '結果太多，只顯示前 300 筆；請多加幾個關鍵字。' }));
        } catch (err) {
            if (seq === s.loadSeq) exp.replaceChildren(axisState('error', '搜尋失敗', err.message, { retry: () => this.search() }));
        }
    },

    // ==================== 工具列 ====================
    renderCrumb() {
        const bc = document.getElementById('nas-breadcrumb');
        if (!bc) return;
        const s = this.state;
        const link = (text, onclick, last) => h('button', { type: 'button', class: `crumb${last ? '' : ' muted'}`, text, onclick, 'aria-current': last ? 'location' : null });
        const parts = s.path.split('/').filter(Boolean);
        const skip = s.top ? s.top.split('/').length - 1 : 0;   // 共用資料夾：不顯示看不到的上層
        const nodes = [link(this.group()?.name || CLOUD_MODES[s.mode], () => this.nav(s.mode, this.group() ? s.space : ''), !parts.length)];
        parts.forEach((p, i) => {
            if (i < skip) return;
            const target = parts.slice(0, i + 1).join('/');
            nodes.push(h('span', { class: 'crumb-sep', 'aria-hidden': 'true', text: '›' }), link(p, () => this.loadFiles(target, s.space), i === parts.length - 1));
        });
        bc.replaceChildren(...nodes);
    },

    renderTools() {
        const s = this.state;
        const show = (id, on) => { const e = document.getElementById(id); if (e) e.hidden = !on; };
        const browsing = s.mode === 'drive' || (s.mode === 'shared' && !!s.path);
        show('cloud-new', browsing && s.canEdit);
        show('cloud-search', browsing);
        show('cloud-filters', s.mode !== 'sharing');
        show('cloud-empty-trash', s.mode === 'trash');
        show('cloud-group-trash', !!this.group() && s.canEdit);
        const set = (id, v) => { const e = document.getElementById(id); if (e) e.value = v; };
        set('cloud-kind', s.kind);
        set('cloud-sort', s.sort);
        const dir = document.getElementById('cloud-dir');
        if (dir) { dir.textContent = s.desc ? '↓' : '↑'; dir.setAttribute('aria-label', s.desc ? '目前遞減，按一下改成遞增' : '目前遞增，按一下改成遞減'); }
        document.getElementById('btn-grid')?.setAttribute('aria-pressed', String(s.viewMode === 'grid'));
        document.getElementById('btn-list')?.setAttribute('aria-pressed', String(s.viewMode === 'list'));
        const adminOnly = document.getElementById('cloud-upload-restart');
        if (adminOnly) adminOnly.hidden = localStorage.getItem('axis_role') !== 'Administrator';
    },

    toggleView(mode) {
        this.state.viewMode = mode;
        localStorage.setItem('nas_view_mode', mode);
        this.renderTools();
        if (this.state.mode !== 'sharing') this.render();
    },

    setSort(key, desc = this.state.sort === key ? !this.state.desc : key !== 'name' && key !== 'kind') {
        Object.assign(this.state, { sort: key, desc });
        localStorage.setItem('nas_sort', key);
        localStorage.setItem('nas_sort_desc', desc ? '1' : '0');
        this.renderTools();
        this.render();
    },

    setKind(kind) {
        this.state.kind = kind;
        if (this.state.searching) this.search(); else this.render();
    },

    onSearch(value) {
        clearTimeout(this._searchTimer);
        this._searchTimer = setTimeout(() => {
            this.state.q = value.trim();
            if (this.state.q) this.search(); else if (this.state.searching) this.loadFiles(this.state.path);
        }, 300);
    },

    // ==================== 列表 ====================
    kindOf(f) { return f.is_dir ? 'folder' : (Object.keys(CLOUD_EXT).find((k) => CLOUD_EXT[k].includes((f.ext || '').toLowerCase())) || 'other'); },
    spaceOf(f) { return f.owner && f.owner !== localStorage.getItem('axis_user') ? `u:${f.owner}` : this.state.space; },
    keyOf(f) { return `${this.spaceOf(f)}|${f.path}`; },

    sorted() {
        const { items, sort, desc, kind, searching } = this.state;
        const by = {
            name: (a, b) => a.name.localeCompare(b.name, 'zh-Hant', { numeric: true }),
            modified: (a, b) => (a.mtime || 0) - (b.mtime || 0),
            size: (a, b) => (a.is_dir ? 0 : a.size) - (b.is_dir ? 0 : b.size),
            kind: (a, b) => this.kindOf(a).localeCompare(this.kindOf(b)) || by.name(a, b),
        };
        const keep = this.state.mode === 'recent' && sort === 'name';  // 最近使用：沒有另外選排序就照時間
        const list = items.filter((f) => !kind || searching || this.kindOf(f) === kind);
        return keep ? list : list.sort((a, b) => (b.is_dir - a.is_dir) || (desc ? -1 : 1) * by[sort](a, b));
    },

    render() {
        const exp = document.getElementById('nas-explorer');
        const s = this.state;
        s.view = this.sorted();
        const grid = s.viewMode === 'grid';
        exp.className = grid ? 'file-grid' : 'file-list';
        if (!s.view.length) {
            const [t, d] = s.searching ? ['找不到符合的檔案', '換個關鍵字，或把類型改成「全部類型」。']
                : s.kind ? [`這裡沒有${CLOUD_KIND[s.kind]}`, '']
                : s.mode === 'trash' ? ['沒有最近刪除的項目', ''] : s.mode === 'shared' ? ['還沒有人共用檔案給你', '']
                : s.mode === 'drive' ? ['這裡還沒有檔案', s.canEdit ? '把檔案拖進來，或按「＋ 新增」。' : ''] : ['這裡還沒有檔案', ''];
            exp.replaceChildren(axisState('empty', t, d));
        } else {
            exp.replaceChildren(...(grid ? [] : [this.listHead()]), ...s.view.map((f) => this.row(f, grid)));
        }
        this.renderSelection();
        CloudThumbs.watch(exp);
    },

    listHead() {
        const s = this.state;
        const cell = (key, text) => h('button', { type: 'button', class: `fx-th fx-c-${key}`, onclick: () => this.setSort(key),
            'aria-label': `依${text}排序` }, text, s.sort === key ? h('span', { 'aria-hidden': 'true', text: s.desc ? ' ↓' : ' ↑' }) : null);
        const all = h('input', { type: 'checkbox', class: 'fx-check', 'aria-label': '全選', onchange: (e) => (e.target.checked ? this.selectAll() : this.clearSelection()) });
        all.id = 'fx-all';
        return h('div', { class: 'fx-head', style: this.gridCols() }, all, h('span'), cell('name', '名稱'),
            ...s.cols.map((c) => cell(c, { modified: '修改日期', kind: '類型', size: '大小' }[c])),
            h('button', { type: 'button', class: 'fx-more', 'aria-label': '選擇要顯示的欄位', onclick: (e) => this.columnMenu(e) }, cloudIcon(CX.more)));
    },

    gridCols() {
        const w = { modified: '136px', kind: '72px', size: '84px' };
        return `--fx-cols: 24px 36px minmax(0, 1fr) ${this.state.cols.map((c) => w[c]).join(' ')} 36px`;
    },

    columnMenu(e) {
        const s = this.state;
        this.openMenu(e, [['modified', '修改日期'], ['kind', '類型'], ['size', '大小']].map(([c, label]) => ({
            label: `${s.cols.includes(c) ? '✓ ' : '　 '}${label}`,
            run: () => {
                s.cols = ['modified', 'kind', 'size'].filter((x) => (x === c ? !s.cols.includes(c) : s.cols.includes(x)));
                localStorage.setItem('nas_cols', JSON.stringify(s.cols));
                this.render();
            },
        })));
    },

    row(f, grid) {
        const s = this.state;
        const key = this.keyOf(f);
        const check = h('input', { type: 'checkbox', class: 'fx-check', 'aria-label': `選取 ${f.name}` });
        check.checked = s.selected.has(key);
        check.addEventListener('click', (e) => { e.stopPropagation(); this.select(f, e.shiftKey ? 'range' : 'toggle'); });
        const icon = h('div', { class: 'fx-icon' });
        icon.innerHTML = this.fileIconSvg(f);
        if (!f.is_dir && CLOUD_THUMB.includes(f.ext) && s.mode !== 'trash') Object.assign(icon.dataset, { thumb: f.path, space: this.spaceOf(f), stamp: f.mtime || '' });
        const place = s.searching || s.mode === 'starred' || s.mode === 'recent' ? [f.place, ...f.path.split('/').slice(0, -1)].filter(Boolean).join('/') || '最上層'
            : s.mode === 'trash' ? (f.days_left != null ? `${f.days_left} 天後清除` : f.original ? `原位置：${f.original.split('/').slice(0, -1).join('/') || '最上層'}` : '')
            : f.owner ? `${f.owner} · ${f.permission === 'edit' ? '可編輯' : '可檢視'}` : '';
        const badges = [f.starred && '★', f.shared && '已共用'].filter(Boolean).join(' ');
        const name = h('div', { class: 'fx-name', title: f.name }, h('span', { text: f.name }),
            badges ? h('span', { class: 'fx-badge', text: badges }) : null, !grid && place ? h('small', { text: place }) : null);
        const more = h('button', { type: 'button', class: 'fx-more', 'aria-label': `${f.name} 的更多動作`, onclick: (e) => { e.stopPropagation(); this.menu(e, f); } }, cloudIcon(CX.more));
        const el = h('div', { class: grid ? 'card file-card fx-card' : 'file-list-item fx-row', tabindex: '0', role: 'group', 'aria-label': `${f.name}，按 Enter 開啟`,
            dataset: { key }, style: grid ? null : this.gridCols() });
        const size = f.is_dir ? '—' : this.formatSize(f.size);
        if (grid) el.append(check, more, icon, name, h('div', { class: 'fx-meta', text: place || (f.is_dir ? '資料夾' : size) }));
        else el.append(check, icon, name, ...s.cols.map((c) => h('span', { class: `fx-meta num fx-c-${c}`, text: { modified: f.modified, kind: CLOUD_KIND[this.kindOf(f)], size }[c] })), more);
        el.classList.toggle('selected', check.checked);
        el.addEventListener('click', (e) => {
            if (e.ctrlKey || e.metaKey) return this.select(f, 'toggle');
            if (e.shiftKey) return this.select(f, 'range');
            this.open(f);
        });
        el.addEventListener('contextmenu', (e) => this.menu(e, f));
        return el;
    },

    open(f) {
        const s = this.state;
        if (s.mode === 'trash') return this.menuAt(f);
        if (f.is_dir) {
            const space = this.spaceOf(f);
            if (s.mode === 'shared' && !s.path) s.top = f.path;
            return this.loadFiles(f.path, space);
        }
        const files = s.view.filter((x) => !x.is_dir).map((x) => ({ path: x.path, ext: x.ext, space: this.spaceOf(x) }));
        CloudPreview.open(files.find((x) => x.path === f.path && x.space === this.spaceOf(f)), files);
    },

    // ==================== 選取 ====================
    select(f, how) {
        const s = this.state;
        const key = this.keyOf(f);
        if (how === 'range' && s.anchor) {
            const keys = s.view.map((x) => this.keyOf(x));
            const [a, b] = [keys.indexOf(s.anchor), keys.indexOf(key)].sort((x, y) => x - y);
            if (a >= 0) keys.slice(a, b + 1).forEach((k) => s.selected.add(k));
        } else if (s.selected.has(key)) s.selected.delete(key); else s.selected.add(key);
        s.anchor = key;
        this.renderSelection();
    },
    selectAll() { this.state.view.forEach((f) => this.state.selected.add(this.keyOf(f))); this.renderSelection(); },
    clearSelection(render = true) { this.state.selected.clear(); this.state.anchor = null; if (render) this.renderSelection(); },
    chosen() { return this.state.view.filter((f) => this.state.selected.has(this.keyOf(f))); },

    renderSelection() {
        const s = this.state;
        document.querySelectorAll('#nas-explorer [data-key]').forEach((el) => {
            const on = s.selected.has(el.dataset.key);
            el.classList.toggle('selected', on);
            el.querySelector('.fx-check').checked = on;
        });
        const list = this.chosen();
        const all = document.getElementById('fx-all');
        if (all) { all.checked = list.length > 0 && list.length === s.view.length; all.indeterminate = list.length > 0 && !all.checked; }
        document.getElementById('nas-explorer').classList.toggle('picking', list.length > 0);
        const bar = document.getElementById('cloud-selection');
        if (!bar) return;
        bar.hidden = !list.length;
        if (list.length) {
            const size = list.reduce((n, f) => n + (f.is_dir ? 0 : f.size), 0);
            const acts = this.actions(list).filter((a) => a.bar);
            bar.replaceChildren(h('b', { role: 'status', text: `已選 ${list.length} 項${size ? `（${this.formatSize(size)}）` : ''}` }),
                ...acts.map((a) => h('button', { type: 'button', class: `btn btn-sm ${a.bad ? 'btn-danger' : 'btn-outline'}`, text: a.bar, onclick: a.run })),
                h('button', { type: 'button', class: 'btn btn-sm btn-outline', text: '取消選取', onclick: () => this.clearSelection() }));
        }
        CloudPanel.follow(list.length === 1 ? list[0] : null);
    },

    // ==================== 動作 ====================
    /** 對 list 可以做的事；右鍵選單與選取列共用同一份 */
    actions(list) {
        const s = this.state;
        const one = list.length === 1 ? list[0] : null;
        if (s.mode === 'trash') return [
            { label: '還原', bar: '還原', icon: CX.back, run: () => this.restore(list) },
            { label: '永久刪除（無法復原）', bar: '永久刪除', icon: CX.trash, bad: true, run: () => this.purge(list) }];
        const foreign = list.some((f) => this.spaceOf(f));
        const canEdit = s.canEdit || ['starred', 'recent'].includes(s.mode) || (s.searching && s.canEdit);
        const topShared = s.mode === 'shared' && !s.path;
        return [
            one && { label: one.is_dir ? '開啟資料夾' : '預覽', icon: CX.open, run: () => this.open(one) },
            one && { label: '詳細資訊', bar: '詳細資訊', icon: CX.info, run: () => CloudPanel.open(one) },
            one && AiDocs.can(one) && { label: 'AI 摘要、翻譯、問答', icon: CX.info, run: () => AiDocs.open(one, this.spaceOf(one)) },
            { label: '下載', bar: '下載', icon: CX.dl, run: () => this.downloadItems(list) },
            one && !foreign && { label: '共用', bar: '共用', icon: CX.share, run: () => CloudPanel.open(one, 'share') },
            !foreign && { label: list.every((f) => f.starred) ? '移除星號' : '加上星號', icon: CX.star, run: () => this.star(list) },
            one && canEdit && !topShared && { label: '重新命名', icon: CX.rename, run: () => this.rename(one) },
            canEdit && !topShared && { label: '移動到…', bar: '移動', icon: CX.move, run: () => this.transfer(list, 'move') },
            { label: '複製到…', bar: '複製', icon: CX.copy, run: () => this.transfer(list, 'copy') },
            topShared && one && { label: '從清單移除', icon: CX.trash, bad: true, run: () => this.leaveShare(one) },
            canEdit && !topShared && { label: '移到最近刪除', bar: '刪除', icon: CX.trash, bad: true, run: () => this.trash(list) },
        ].filter(Boolean);
    },

    menu(e, f) {
        const list = this.state.selected.has(this.keyOf(f)) ? this.chosen() : [f];
        this.openMenu(e, this.actions(list));
    },
    menuAt(f) {
        const el = [...document.querySelectorAll('#nas-explorer [data-key]')].find((x) => x.dataset.key === this.keyOf(f));
        el?.querySelector('.fx-more').click();
    },

    openMenu(e, items) {
        e.preventDefault();
        e.stopPropagation();
        const cm = document.getElementById('nas-context-menu');
        cm.replaceChildren(...items.map((a) => h('button', { type: 'button', role: 'menuitem', class: `context-menu-item${a.bad ? ' bad' : ''}`,
            onclick: () => { this.closeMenu(); a.run(); } }, a.icon ? cloudIcon(a.icon) : null, h('span', { text: a.label }))));
        cm.style.display = 'block';
        this._menuFrom = e.currentTarget instanceof Element ? e.currentTarget : null;
        const from = e.clientX || e.clientY ? { x: e.clientX, y: e.clientY } : (() => { const r = e.currentTarget.getBoundingClientRect(); return { x: r.left, y: r.bottom }; })();
        // 靠近畫面邊緣時往回收，不會被切掉
        cm.style.left = `${Math.max(8, Math.min(from.x, innerWidth - cm.offsetWidth - 8))}px`;
        cm.style.top = `${Math.max(8, Math.min(from.y, innerHeight - cm.offsetHeight - 8))}px`;
        cm.querySelector('button')?.focus();
    },
    closeMenu() {
        const cm = document.getElementById('nas-context-menu');
        if (cm) cm.style.display = 'none';
    },

    /** 同一批項目可能來自不同人的共用：依空間分開送 */
    async each(list, url, extra = {}) {
        const groups = {};
        list.forEach((f) => (groups[this.spaceOf(f)] ||= []).push(f.path));
        const failed = [];
        let done = 0;
        for (const [space, paths] of Object.entries(groups)) {
            const r = await cloudApi(url, { paths, space, ...extra });
            done += r.done.length;
            failed.push(...r.failed);
        }
        if (failed.length) toastText(`${done} 項完成，${failed.length} 項失敗：${failed[0].error}`, 'warning');
        return done;
    },

    async run(task, ok) {
        try {
            const n = await task();
            if (ok && n !== 0) toastText(typeof ok === 'function' ? ok(n) : ok, 'success');
            this.clearSelection(false);
        } catch (err) { if (err.status !== 401) toastText(err.message, 'error'); }
        await this.reload();
    },

    async rename(f) {
        const name = await axisAsk({ title: '重新命名', ok: '改名', input: f.name });
        if (name === null || name.trim() === f.name) return;
        await this.run(() => cloudApi('/api/cloud/rename', { path: f.path, name, space: this.spaceOf(f) }), '已改名');
    },
    async star(list) { const on = !list.every((f) => f.starred); await this.run(() => this.each(list, `/api/cloud/star?on=${on}`)); },
    async trash(list) { await this.run(() => this.each(list, '/api/cloud/trash'), (n) => `${n} 項已移到最近刪除`); },
    async restore(list) { await this.run(() => cloudApi('/api/cloud/trash/restore', { paths: list.map((f) => f.name) }), '已還原到原本的位置'); },
    async purge(list) {
        const ok = await axisAsk({ title: `永久刪除 ${list.length} 項？`, message: `${list.slice(0, 3).map((f) => f.name).join('、')}${list.length > 3 ? '…' : ''}\n刪除後無法復原。`, ok: '永久刪除', danger: true });
        if (ok) await this.run(() => cloudApi('/api/cloud/trash/purge', { paths: list.map((f) => f.name) }), '已永久刪除');
    },
    async emptyTrash() { if (this.state.items.length) await this.purge(this.state.items); },
    async leaveShare(f) {
        if (await axisAsk({ title: '從「與我共用」移除？', message: '移除後要請對方重新共用才看得到。', ok: '移除' }))
            await this.run(() => cloudApi(`/api/cloud/shares/${f.share_id}`, undefined, 'DELETE'), '已移除');
    },

    async transfer(list, how) {
        const word = how === 'move' ? '移動' : '複製';
        const to = await CloudPicker.pick(`${word} ${list.length} 項到`, word, true);
        if (to === null) return;
        const { path: dest, space } = to;
        await this.run(() => this.each(list, `/api/cloud/${how}`, { dest, dest_space: space }), (n) => `已${word} ${n} 項到「${[cloudGroupList.find((g) => g.space === space)?.name, dest].filter(Boolean).join('/') || '我的雲端硬碟'}」`);
    },

    async downloadItems(list) {
        if (list.length === 1 && !list[0].is_dir) return this.download(list[0].path, this.spaceOf(list[0]));
        try {
            const space = this.spaceOf(list[0]);
            if (list.some((f) => this.spaceOf(f) !== space)) throw new Error('不同人共用的檔案請分開下載');
            const { url } = await cloudApi('/api/cloud/zip', { paths: list.map((f) => f.path), space });
            this.follow(url);
            toastText('開始打包下載', 'info');
        } catch (err) { toastText(`下載失敗：${err.message}`, 'error'); }
    },

    // 交給瀏覽器直接下載（有進度、不佔記憶體），大檔案也不會卡住頁面
    async download(path, space = '') {
        try {
            const { url } = await CloudPreview.ticket(path, space);
            this.follow(`${url}&dl=1`, path.split('/').pop());
        } catch (err) { toastText(`下載失敗：${err.message}`, 'error'); }
    },
    follow(url, name = '') {
        const a = h('a', { href: url, download: name });
        document.body.append(a);
        a.click();
        a.remove();
    },

    async mkdir() {
        document.getElementById('new-menu').style.display = 'none';
        const name = await axisAsk({ title: '新增資料夾', ok: '建立', input: '', placeholder: '資料夾名稱' });
        if (name === null) return;
        await this.run(() => cloudApi('/api/nas/mkdir', { path: this.state.path, space: this.state.space, name }), '已建立資料夾');
    },

    // ==================== 顯示用 ====================
    // 像「檔案」App 的圖示：資料夾是藍色資料夾；檔案是一張紙，下方色帶寫副檔名
    fileIconSvg(f) {
        if (f.is_dir) {
            return '<svg viewBox="0 0 64 52" aria-hidden="true"><path d="M4 10a6 6 0 0 1 6-6h14l6 6h24a6 6 0 0 1 6 6v26a6 6 0 0 1-6 6H10a6 6 0 0 1-6-6z" fill="#6BBDFA"></path><path d="M4 18a6 6 0 0 1 6-6h44a6 6 0 0 1 6 6v24a6 6 0 0 1-6 6H10a6 6 0 0 1-6-6z" fill="#3E9BF0"></path></svg>';
        }
        const e = (f.ext || '').toLowerCase();
        const kind = this.kindOf(f);
        const color = e === '.pdf' ? '#FF453A' : { image: '#2FB463', video: '#A45DE0', audio: '#FF375F', archive: '#A2845E', doc: '#3E7BFA' }[kind]
            || (['.json', '.py', '.js', '.html', '.css', '.log', '.yml', '.yaml'].includes(e) ? '#3E7BFA' : '#8E8E93');
        const label = e.replace('.', '').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 4) || 'FILE';
        return `<svg viewBox="0 0 48 60" aria-hidden="true"><path d="M6 2h26l12 12v40a4 4 0 0 1-4 4H6a4 4 0 0 1-4-4V6a4 4 0 0 1 4-4z" fill="#F5F5F7"></path><path d="M32 2v10a2 2 0 0 0 2 2h10z" fill="#D5D5DB"></path><rect x="2" y="36" width="44" height="13" fill="${color}"></rect><text x="24" y="45.6" text-anchor="middle" font-size="8.5" font-weight="700" fill="#FFFFFF" font-family="-apple-system, Geist, sans-serif">${label}</text></svg>`;
    },

    formatSize(bytes) {
        if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(1) + ' GB';
        if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + ' MB';
        if (bytes >= 1024) return Math.round(bytes / 1024) + ' KB';
        return (bytes || 0) + ' B';
    },

    updateQuota(data) {
        const bar = document.getElementById('quota-bar');
        const label = document.getElementById('quota-label');
        if (!data || data.quota_used === undefined) return;
        const pct = data.quota_total ? data.quota_used / data.quota_total * 100 : 0;
        if (bar) { bar.style.width = `${Math.min(pct, 100)}%`; bar.style.background = pct > 90 ? 'var(--danger-color)' : 'var(--accent-color)'; }
        if (label) label.textContent = `${this.formatSize(data.quota_used)} / ${this.formatSize(data.quota_total)}`;
    },

    // ==================== 鍵盤 ====================
    onKey(e) {
        const view = document.getElementById('view-cloud');
        if (!view?.classList.contains('active') || document.querySelector('dialog[open]') || document.getElementById('modal-preview')?.style.display === 'flex') return;
        const menu = document.getElementById('nas-context-menu');
        if (menu.style.display === 'block') {
            const items = [...menu.querySelectorAll('button')];
            const i = items.indexOf(document.activeElement);
            if (e.key === 'Escape') { this.closeMenu(); this._menuFrom?.focus(); }
            else if (e.key === 'ArrowDown') items[(i + 1) % items.length].focus();
            else if (e.key === 'ArrowUp') items[(i - 1 + items.length) % items.length].focus();
            else return;
            return e.preventDefault();
        }
        if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== 'checkbox') return;
        const el = e.target.closest?.('#nas-explorer [data-key]');
        const f = el && this.state.view.find((x) => this.keyOf(x) === el.dataset.key);
        const list = this.chosen().length ? this.chosen() : f ? [f] : [];
        const can = (label) => this.actions(list).find((a) => a.label === label);
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a' && (f || this.chosen().length)) this.selectAll();
        else if (e.key === 'Escape' && this.chosen().length) this.clearSelection();
        else if (f && e.target === el && e.key === 'Enter') this.open(f);
        else if (f && e.target === el && e.key === ' ') { if (f.is_dir || this.state.mode === 'trash') this.select(f, 'toggle'); else this.open(f); }
        else if (e.key === 'F2' && list.length === 1) can('重新命名')?.run();
        else if (e.key === 'Delete' && list.length) (can('移到最近刪除') || can('永久刪除（無法復原）'))?.run();
        else if (f && e.key.startsWith('Arrow')) {
            const all = [...document.querySelectorAll('#nas-explorer [data-key]')];
            const per = this.state.viewMode === 'grid' ? all.filter((x) => x.offsetTop === all[0].offsetTop).length : 1;
            const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: per, ArrowUp: -per }[e.key];
            all[all.indexOf(el) + step]?.focus();
        } else return;
        e.preventDefault();
    },
};

/** 縮圖：捲到才載入、最多同時 4 張；讀不到就保留檔案圖示 */
const CloudThumbs = {
    cache: new Map(), queue: [], busy: 0, io: null,
    watch(root) {
        this.io?.disconnect();
        this.queue = [];
        this.io = new IntersectionObserver((es) => es.forEach((e) => {
            if (!e.isIntersecting) return;
            this.io.unobserve(e.target);
            this.queue.push(e.target);
            this.pump();
        }), { rootMargin: '200px' });
        root.querySelectorAll('[data-thumb]').forEach((el) => this.io.observe(el));
    },
    async pump() {
        if (this.busy >= 4 || !this.queue.length) return;
        const el = this.queue.shift();
        this.busy++;
        try {
            const { thumb, space, stamp } = el.dataset;
            const src = await this.get(thumb, space, stamp);
            if (src && el.isConnected) {
                const img = h('img', { alt: '', src });
                await img.decode();
                el.replaceChildren(img);
            }
        } catch (_) { /* 保留檔案圖示 */ } finally { this.busy--; this.pump(); }
    },
    async get(path, space = '', stamp = '') {
        const key = `${space}|${path}|${stamp}`;
        if (this.cache.has(key)) return this.cache.get(key);
        const res = await authFetch(`/api/cloud/thumb?path=${encodeURIComponent(path)}&space=${encodeURIComponent(space)}`);
        const src = res.ok ? URL.createObjectURL(await res.blob()) : null;
        this.cache.set(key, src);
        if (this.cache.size > 600) {
            const [k, old] = this.cache.entries().next().value;
            if (old) URL.revokeObjectURL(old);
            this.cache.delete(k);
        }
        return src;
    },
};

// 其他檔案與 HTML 上的 onclick 用
window.NASManager = NASManager;
window.CloudThumbs = CloudThumbs;
window.cloudApi = cloudApi;
window.toggleNASView = (m) => NASManager.toggleView(m);
window.nasNav = (m) => NASManager.nav(m);
window.loadNASFiles = (p) => NASManager.loadFiles(p);
window.closePreview = () => CloudPreview.close();

document.addEventListener('keydown', (e) => NASManager.onKey(e));
window.addEventListener('click', () => NASManager.closeMenu());
window.addEventListener('scroll', () => NASManager.closeMenu(), { passive: true });
