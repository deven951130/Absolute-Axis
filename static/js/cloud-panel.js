/**
 * Absolute Axis - 私有雲的詳細資訊側欄、共用與連結、版本、活動、空間用量、資料夾選擇器
 */
const CLOUD_ACT = { upload: '上傳', replace: '上傳新版本', rename: '改名', move: '移動', copy: '複製', trash: '刪除', restore: '還原', mkdir: '建立資料夾',
    share: '共用給', unshare: '取消共用', link: '建立分享連結', restore_version: '還原舊版本' };

const cxTime = (iso) => (iso ? shortTime(iso) : '—');
const cxBtn = (text, onclick, cls = 'btn-outline') => h('button', { type: 'button', class: `btn btn-sm ${cls}`, text, onclick });
const cxField = (label, control) => h('label', { class: 'field' }, h('span', { text: label }), control);
function cxSelect(options, value) {
    const s = h('select', { class: 't-input' }, ...options.map(([v, t]) => new Option(t, v)));
    s.value = value;
    return s;
}

const CloudPanel = {
    file: null, tab: 'info', seq: 0,

    async open(f, tab = 'info') {
        this.file = { path: f.path, name: f.name, is_dir: f.is_dir, space: NASManager.spaceOf(f) };
        this.tab = tab;
        document.getElementById('cloud-detail').hidden = false;
        this.render();
        document.getElementById('cloud-detail').querySelector('[data-close]').focus({ preventScroll: true });
    },
    /** 側欄開著時，選別的檔案就跟著換 */
    follow(f) {
        if (!f || !this.file || document.getElementById('cloud-detail').hidden || f.path === this.file.path) return;
        this.file = { path: f.path, name: f.name, is_dir: f.is_dir, space: NASManager.spaceOf(f) };
        if (this.tab === 'share' && this.file.space) this.tab = 'info';
        this.render();
    },
    close() { this.file = null; document.getElementById('cloud-detail').hidden = true; },

    render() {
        const box = document.getElementById('cloud-detail');
        const f = this.file;
        const tabs = [['info', '資訊'], !f.space && ['share', '共用'], !f.is_dir && ['versions', '版本'], ['activity', '活動']].filter(Boolean);
        if (!tabs.some(([k]) => k === this.tab)) this.tab = 'info';
        const body = h('div', { class: 'cd-body' }, h('p', { class: 'w-muted', role: 'status', text: '讀取中…' }));
        box.replaceChildren(
            h('header', {}, h('b', { text: f.name, title: f.name }), h('button', { type: 'button', class: 'round-btn sm', 'data-close': '', 'aria-label': '關閉詳細資訊', text: '×', onclick: () => this.close() })),
            h('div', { class: 'seg', role: 'group', 'aria-label': '詳細資訊分類' }, ...tabs.map(([k, t]) => h('button', { type: 'button', 'aria-pressed': String(k === this.tab), text: t, onclick: () => { this.tab = k; this.render(); } }))),
            body);
        const seq = ++this.seq;
        this[this.tab](f).then((nodes) => { if (seq === this.seq) body.replaceChildren(...nodes.filter(Boolean)); })
            .catch((err) => { if (seq === this.seq) body.replaceChildren(axisState('error', '讀不到資料', err.message, { retry: () => this.render() })); });
    },

    q(f) { return `path=${encodeURIComponent(f.path)}&space=${encodeURIComponent(f.space)}`; },

    async info(f) {
        const d = await cloudApi(`/api/cloud/info?${this.q(f)}`);
        const rows = [['類型', CLOUD_KIND[d.kind]], ['大小', `${NASManager.formatSize(d.size)}（${d.size.toLocaleString()} 位元組）`],
            d.is_dir && ['內容', `${d.files} 個檔案、${d.folders} 個資料夾`], ['位置', d.path.split('/').slice(0, -1).join('/') || '最上層'], ['修改時間', d.modified],
            ['擁有者', d.owner], f.space && ['我的權限', d.permission === 'edit' ? '可編輯' : '可檢視'], !d.is_dir && ['舊版本', `${d.versions} 個`],
            d.image && ['尺寸', `${d.image.width} × ${d.image.height}`], d.image?.taken && ['拍攝時間', d.image.taken], d.image?.camera && ['相機', d.image.camera]].filter(Boolean);
        const pic = h('div', { class: 'cd-pic' });
        if (CLOUD_THUMB.some((e) => f.name.toLowerCase().endsWith(e))) CloudThumbs.get(f.path, f.space, 'detail').then((src) => src && pic.append(h('img', { src, alt: '' })));
        return [pic, h('dl', { class: 'cd-rows' }, ...rows.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })]))];
    },

    // ---------- 共用 ----------
    async share(f) {
        const [shares, users, links] = await Promise.all([cloudApi(`/api/cloud/shares?path=${encodeURIComponent(f.path)}`), cloudApi('/api/nas/users'), cloudApi(`/api/cloud/links?path=${encodeURIComponent(f.path)}`)]);
        const act = async (task, ok) => { try { await task(); toastText(ok, 'success'); } catch (err) { toastText(err.message, 'error'); } this.render(); NASManager.reload(); };
        const who = cxSelect(users.map((u) => [u.username, u.username]), users[0]?.username);
        const perm = cxSelect([['view', '可檢視、下載'], ['edit', '可編輯（上傳、改名、刪除）']], 'view');
        const days = cxSelect([['', '不會到期'], ['1', '1 天'], ['7', '7 天'], ['30', '30 天']], '7');
        const form = users.length ? h('form', { class: 'cd-form', onsubmit: (e) => { e.preventDefault(); act(() => cloudApi('/api/cloud/shares', { path: f.path, target: who.value, permission: perm.value, days: Number(days.value) || null }), `已共用給 ${who.value}`); } },
            cxField('共用給', who), cxField('權限', perm), cxField('期限', days), h('button', { type: 'submit', class: 'btn btn-primary', text: '共用' })) : h('p', { class: 'w-muted', text: '還沒有其他帳號可以共用。' });
        return [h('h3', { class: 'cd-h', text: '共用給 Axis 帳號' }),
            ...shares.map((s) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: s.target }), h('small', { text: `${s.permission === 'edit' ? '可編輯' : '可檢視'} · ${s.expired ? '已到期' : s.expires_at ? `到 ${cxTime(s.expires_at)}` : '不會到期'}` })),
                cxBtn('取消', () => act(() => cloudApi(`/api/cloud/shares/${s.id}`, undefined, 'DELETE'), '已取消共用')))),
            form, h('h3', { class: 'cd-h', text: '分享連結' }), ...links.links.map((l) => this.linkRow(l, act)), links.can_create ? this.linkForm(f) : h('p', { class: 'w-muted', text: '目前只有管理員能建立分享連結。' })];
    },

    linkRow(l, act) {
        const state = { active: '有效', expired: '已到期', revoked: '已撤銷', used: '次數用完' }[l.state];
        return h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: `連結 #${l.id}（${state}）` }),
            h('small', { text: [l.login_required ? '要登入' : '任何人', l.has_password && '有密碼', `到 ${cxTime(l.expires_at)}`, `下載 ${l.downloads}${l.max_downloads ? `／${l.max_downloads}` : ''} 次`].filter(Boolean).join(' · ') })),
            l.state === 'active' ? cxBtn('撤銷', () => act(() => cloudApi(`/api/cloud/links/${l.id}/revoke`, undefined, 'POST'), '連結已撤銷'), 'btn-danger') : null);
    },

    linkForm(f) {
        const who = cxSelect([['1', '要登入 Axis 的人'], ['0', '拿到連結的任何人']], '1');
        const days = cxSelect([['1', '1 天'], ['7', '7 天'], ['30', '30 天'], ['90', '90 天']], '7');
        const max = h('input', { class: 't-input', type: 'number', min: '1', placeholder: '不限' });
        const pass = h('input', { class: 't-input', type: 'password', autocomplete: 'new-password', placeholder: '不設密碼就留空', minlength: '6' });
        const out = h('div', { 'aria-live': 'polite' });
        return h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            if (who.value === '0' && !pass.value && !await axisAsk({ title: '不設密碼？', message: '任何拿到連結的人都能下載，不用登入也不用密碼。', ok: '仍要建立' })) return;
            try {
                const r = await cloudApi('/api/cloud/links', { path: f.path, days: Number(days.value), login_required: who.value === '1', password: pass.value || null, max_downloads: Number(max.value) || null });
                const url = location.origin + r.url;
                const box = h('input', { class: 't-input', readonly: true, value: url, 'aria-label': '分享連結' });
                out.replaceChildren(box, cxBtn('複製連結', async () => {
                    try { await navigator.clipboard.writeText(url); } catch (_) { box.select(); document.execCommand('copy'); }
                    toastText('已複製連結', 'success');
                }, 'btn-primary'), h('p', { class: 'w-muted', text: '完整網址只顯示這一次，關掉後要重新建立。' }));
                box.select();
            } catch (err) { toastText(err.message, 'error'); }
        } }, cxField('誰能開', who), cxField('期限', days), cxField('下載次數上限', max), cxField('密碼（至少 6 個字）', pass), h('button', { type: 'submit', class: 'btn btn-primary', text: '建立連結' }), out);
    },

    /** 「我分享的」頁 */
    async renderSharing(exp, seq) {
        exp.className = 'file-list';
        try {
            const [shares, links] = await Promise.all([cloudApi('/api/cloud/shares'), cloudApi('/api/cloud/links')]);
            if (seq !== NASManager.state.loadSeq) return;
            const act = async (task, ok) => { try { await task(); toastText(ok, 'success'); } catch (err) { toastText(err.message, 'error'); } NASManager.reload(); };
            if (!shares.length && !links.links.length) return exp.replaceChildren(axisState('empty', '還沒有分享任何檔案', '在檔案上按「⋯」再選「共用」。'));
            exp.replaceChildren(h('h3', { class: 'cd-h', text: `共用給帳號（${shares.length}）` }),
                ...shares.map((s) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: s.path }), h('small', { text: `給 ${s.target} · ${s.permission === 'edit' ? '可編輯' : '可檢視'} · ${s.expired ? '已到期' : s.expires_at ? `到 ${cxTime(s.expires_at)}` : '不會到期'}` })),
                    cxBtn('取消共用', () => act(() => cloudApi(`/api/cloud/shares/${s.id}`, undefined, 'DELETE'), '已取消共用')))),
                h('h3', { class: 'cd-h', text: `分享連結（${links.links.length}）` }),
                ...links.links.map((l) => { const r = this.linkRow(l, act); r.querySelector('b').textContent = `${l.path}（${{ active: '有效', expired: '已到期', revoked: '已撤銷', used: '次數用完' }[l.state]}）`; return r; }));
        } catch (err) { exp.replaceChildren(axisState('error', '讀不到分享清單', err.message, { retry: () => NASManager.reload() })); }
    },

    // ---------- 版本、活動 ----------
    async versions(f) {
        const list = await cloudApi(`/api/cloud/versions?${this.q(f)}`);
        if (!list.length) return [axisState('empty', '沒有舊版本', '上傳同名檔案並選「取代」時，舊的內容會留在這裡。')];
        const dl = async (v) => {
            const res = await authFetch(`/api/cloud/versions/${v.id}/download`);
            if (!res.ok) return toastText('下載失敗', 'error');
            const url = URL.createObjectURL(await res.blob());
            NASManager.follow(url, `舊版${v.id}_${f.name}`);
            setTimeout(() => URL.revokeObjectURL(url), 10000);
        };
        return list.map((v) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: cxTime(v.modified) }), h('small', { text: `${NASManager.formatSize(v.size)} · ${v.by || '—'} 於 ${cxTime(v.replaced_at)} 取代` })),
            h('div', { class: 'cd-acts' }, cxBtn('下載', () => dl(v)), cxBtn('還原', async () => {
                if (!await axisAsk({ title: '還原這個版本？', message: '目前的內容會留成一個舊版本，之後可以再換回來。', ok: '還原' })) return;
                try { await cloudApi(`/api/cloud/versions/${v.id}/restore`, undefined, 'POST'); toastText('已還原', 'success'); } catch (err) { toastText(err.message, 'error'); }
                this.render(); NASManager.reload();
            }))));
    },
    async activity(f) {
        const list = await cloudApi(`/api/cloud/activity?${this.q(f)}`);
        if (!list.length) return [axisState('empty', '還沒有活動紀錄', '從這一版開始記錄，之前的操作不會出現。')];
        return list.map((a) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: `${a.user} ${CLOUD_ACT[a.action] || a.action}${a.path !== f.path ? `「${a.path.split('/').pop()}」` : ''}` }), h('small', { text: [cxTime(a.time), a.detail].filter(Boolean).join(' · ') }))));
    },

    // ---------- 空間用量 ----------
    async usage() {
        const body = h('div', { class: 'cx-usage' }, h('p', { class: 'w-muted', role: 'status', text: '計算中…' }));
        const dlg = cxDialog('空間用量', body);
        try {
            const d = await cloudApi('/api/cloud/usage');
            const f = NASManager.formatSize;
            const color = { image: '#2FB463', video: '#A45DE0', audio: '#FF375F', doc: '#3E7BFA', archive: '#A2845E', other: '#8E8E93' };
            const admin = localStorage.getItem('axis_role') === 'Administrator';
            const td = h('input', { class: 't-input', type: 'number', min: '0', max: '3650', value: d.retention.trash_days });
            const vk = h('input', { class: 't-input', type: 'number', min: '1', max: '100', value: d.retention.versions_keep });
            body.replaceChildren(
                h('p', { class: 'cx-total' }, h('b', { text: f(d.used) }), ` / ${f(d.quota)} · ${d.files} 個檔案`),
                h('div', { class: 'cx-stack', role: 'img', 'aria-label': d.kinds.map((k) => `${CLOUD_KIND[k.kind]} ${f(k.size)}`).join('、') }, ...d.kinds.map((k) => h('i', { style: `width:${k.size / Math.max(d.quota, d.used, 1) * 100}%;background:${color[k.kind]}` }))),
                h('ul', { class: 'cx-legend' }, ...d.kinds.map((k) => h('li', {}, h('i', { style: `background:${color[k.kind]}` }), CLOUD_KIND[k.kind], h('span', { class: 'num', text: f(k.size) })))),
                h('p', { class: 'w-muted', text: `另外：最近刪除 ${f(d.trash)}、舊版本 ${f(d.versions)}（不算在上限內）` }),
                h('h3', { class: 'cd-h', text: '最大的檔案' }),
                ...(d.largest.length ? d.largest.map((x) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: x.path.split('/').pop() }), h('small', { text: x.path.split('/').slice(0, -1).join('/') || '最上層' })), h('span', { class: 'num', text: f(x.size) }),
                    cxBtn('前往', () => { dlg.close(); NASManager.state.mode = 'drive'; NASManager.loadFiles(x.path.split('/').slice(0, -1).join('/'), ''); }))) : [h('p', { class: 'w-muted', text: '還沒有檔案' })]),
                h('h3', { class: 'cd-h', text: '保留設定' }),
                admin ? h('form', { class: 'cd-form', onsubmit: async (e) => {
                    e.preventDefault();
                    const n = Number(td.value);
                    if (n > 0 && !await axisAsk({ title: `超過 ${n} 天自動永久刪除？`, message: '會套用到所有帳號的「最近刪除」，清掉後無法復原。', ok: '套用', danger: true })) return;
                    try { await cloudApi('/api/cloud/retention', { trash_days: n, versions_keep: Number(vk.value) }); toastText('已儲存', 'success'); } catch (err) { toastText(err.message, 'error'); }
                } }, cxField('「最近刪除」保留天數（0＝不自動清除）', td), cxField('每個檔案保留幾個舊版本', vk), h('button', { type: 'submit', class: 'btn btn-primary', text: '儲存' }))
                    : h('p', { class: 'w-muted', text: `「最近刪除」${d.retention.trash_days ? `保留 ${d.retention.trash_days} 天` : '不會自動清除'}；每個檔案保留 ${d.retention.versions_keep} 個舊版本。` }));
        } catch (err) { body.replaceChildren(axisState('error', '算不出用量', err.message)); }
    },
};

/** 通用視窗：關閉就移除 */
function cxDialog(title, body, ...actions) {
    const dlg = h('dialog', { class: 'axis-ask cx-dialog', 'aria-label': title });
    dlg.append(h('header', {}, h('p', { class: 'axis-ask-title', text: title }), h('button', { type: 'button', class: 'round-btn sm', 'aria-label': '關閉', text: '×', onclick: () => dlg.close() })), body);
    if (actions.length) dlg.append(h('div', { class: 'axis-ask-actions' }, ...actions));
    dlg.addEventListener('close', () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    return dlg;
}

/** 選目的資料夾 → Promise<路徑|null>；groups＝也能選共用資料夾，回傳 { path, space } */
const CloudPicker = {
    pick(title, ok, groups = false) {
        return new Promise((resolve) => {
            const writable = groups ? cloudGroupList.filter((g) => g.permission === 'edit') : [];
            let space = writable.some((g) => g.space === NASManager.state.space) ? NASManager.state.space : '';
            let path = NASManager.state.space !== space ? '' : NASManager.state.path;
            const where = cxSelect([['', '我的雲端硬碟'], ...writable.map((g) => [g.space, g.name])], space);
            where.setAttribute('aria-label', '位置');
            where.onchange = () => { space = where.value; show(''); };
            let value = null;
            const list = h('div', { class: 'cx-folders' });
            const here = h('p', { class: 'w-muted', role: 'status' });
            const show = async (p) => {
                try {
                    const d = await cloudApi(`/api/nas/list?mode=drive&path=${encodeURIComponent(p)}&space=${encodeURIComponent(space)}`);
                    path = p;
                    here.textContent = `目前：${p || where.selectedOptions[0].textContent}`;
                    const dirs = d.files.filter((f) => f.is_dir);
                    list.replaceChildren(...[p ? h('button', { type: 'button', class: 'context-menu-item', text: '‹ 上一層', onclick: () => show(p.split('/').slice(0, -1).join('/')) }) : null,
                        ...dirs.map((f) => h('button', { type: 'button', class: 'context-menu-item', onclick: () => show(f.path) }, cloudIcon(CX.open), h('span', { text: f.name })))].filter(Boolean),
                        ...(dirs.length ? [] : [h('p', { class: 'w-muted cx-wait', text: '這裡沒有子資料夾' })]));
                } catch (err) { if (p) show(''); else list.replaceChildren(h('p', { text: err.message })); }
            };
            const dlg = cxDialog(title, h('div', {}, writable.length ? where : null, here, list),
                h('button', { type: 'button', class: 'btn btn-outline', text: '取消', onclick: () => dlg.close() }),
                h('button', { type: 'button', class: 'btn btn-primary', text: `${ok}到這裡`, onclick: () => { value = groups ? { path, space } : path; dlg.close(); } }));
            dlg.addEventListener('close', () => resolve(value));
            show(path);
        });
    },
};
Object.assign(window, { CloudPanel, CloudPicker, cxDialog, cxBtn, cxField, cxSelect });
