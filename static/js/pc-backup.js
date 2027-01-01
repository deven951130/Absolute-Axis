// Absolute Axis - 電腦備份（docs/specs/pc-backup.md）
// 電腦名稱、檔名、錯誤訊息都來自外部：一律用 h()／textContent 顯示（dom.js），不插入 HTML。

const _PCB_STATUS = {
    ok: ['ok', '備份完成'], partial: ['warn', '有檔案沒備份到'], error: ['bad', '備份失敗'],
    running: ['info', '備份中'], interrupted: ['bad', '備份中斷'],
};
// 固定的圖示；不含任何外部文字
const _PCB_ICON = {
    pc: '<rect x="3" y="4" width="18" height="12" rx="2.5"/><path d="M8.5 20h7M12 16v4"/>',
    dir: '<path d="M3 7.500a2.500 2.500 0 0 1 2.500-2.500h3.700l2.300 2.300h7a2.500 2.500 0 0 1 2.500 2.500v6.700a2.500 2.500 0 0 1-2.500 2.500h-13A2.500 2.500 0 0 1 3 16.500z"/>',
    file: '<path d="M7 3.500h6.500L18.500 8.500V18a2.500 2.500 0 0 1-2.500 2.500H7.500A2.500 2.500 0 0 1 5 18V5.500a2 2 0 0 1 2-2z"/><path d="M13.500 3.500v5h5"/>',
    close: '<path d="M6.500 6.500l11 11M17.500 6.500l-11 11"/>',
};
let _pcbOpen = null;  // 正在瀏覽哪一台
let _pcbSeq = 0;  // 連點不同資料夾時以最後一次為準

function _pcbSize(n) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(i && n < 100 ? 1 : 0)} ${units[i]}`;
}

function _pcbIcon(name, cls) {
    const el = h('span', { class: cls, 'aria-hidden': 'true' });
    el.innerHTML = `<svg class="pcb-ico" viewBox="0 0 24 24">${_PCB_ICON[name]}</svg>`;
    return el;
}

function _pcbAgo(iso) {
    if (!iso) return '還沒有';
    const min = Math.max(0, Math.floor((Date.now() - new Date(iso)) / 60000));
    if (min < 1) return '剛剛';
    if (min < 60) return `${min} 分鐘前`;
    if (min < 1440) return `${Math.floor(min / 60)} 小時前`;
    return `${Math.floor(min / 1440)} 天前`;
}

function _pcbSteps(...steps) {
    return h('ol', { class: 'pcb-steps' }, steps.map(([title, text]) => h('li', null, h('strong', { text: title }), text)));
}

async function _pcbApi(url, body, method) {
    const opts = method ? { method } : body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await authFetch(`/api/pc-backup${url}`, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `操作失敗（${r.status}）`);
    return data;
}

async function loadPcBackup() {
    const list = document.getElementById('pcb-list');
    if (!list) return;
    try {
        const data = await _pcbApi('');
        _pcbQuota(data.quota_used, data.quota_total);
        list.classList.toggle('pcb-grid', data.devices.length > 0);
        list.replaceChildren(...(data.devices.length ? data.devices.map(_pcbCard) : [_pcbWelcome()]));
    } catch (e) {
        list.replaceChildren(axisState('error', '讀不到備份狀態', '', { retry: loadPcBackup, boxed: true }));
    }
}

function _pcbQuota(used, total) {
    const pct = total ? Math.min(100, used / total * 100) : 100;
    const bar = h('i');
    bar.style.width = `${pct}%`;
    const box = document.getElementById('pcb-quota');
    box.classList.toggle('full', pct > 90);
    box.replaceChildren(
        h('div', { class: 'pcb-bar-track', role: 'progressbar', 'aria-label': '雲端容量', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(Math.round(pct)) }, bar),
        h('p', { text: `雲端容量已用 ${_pcbSize(used)}，共 ${_pcbSize(total)}${pct > 90 ? '。快滿了，放不下的檔案不會備份' : ''}` }));
    box.hidden = false;
}

function _pcbWelcome() {
    return h('article', { class: 'post-card pcb-guide' },
        h('h3', { text: '三個步驟，開始自動備份' }),
        _pcbSteps(['安裝備份程式', '從 Onei Hub 安裝「Axis 電腦備份」。不用 Hub 的話按上方下載，需要先安裝 Python。'],
            ['登入', '在備份程式裡輸入你的 Axis 帳號和密碼。'],
            ['選擇資料夾', '決定多久備份一次，之後會在背景自動執行。']));
}

function _pcbFact(label, value, title) {
    return h('div', { title }, h('dt', { text: label }), h('dd', { text: value }));
}

function _pcbCard(d) {
    const [tone, label] = !d.enabled ? ['muted', '已登出'] : _PCB_STATUS[d.status] || ['muted', '等待第一次備份'];
    const problem = d.enabled && ['warn', 'bad'].includes(tone);
    return h('article', { class: `post-card pcb-card ${tone}${_pcbOpen === d.id ? ' open' : ''}`, dataset: { id: d.id } },
        h('div', { class: 'pcb-top' }, _pcbIcon('pc', 'pcb-badge'),
            h('div', { class: 'pcb-who' }, h('h3', { text: d.name }), h('p', { class: 'pcb-state', text: label }))),
        h('dl', { class: 'pcb-facts' },
            _pcbFact('上次完整備份', _pcbAgo(d.last_ok), d.last_ok ? shortTime(d.last_ok) : null),
            _pcbFact('檔案', d.files ? d.files.toLocaleString() : '—'),
            _pcbFact('占用容量', d.used ? _pcbSize(d.used) : '—')),
        problem ? h('p', { class: 'pcb-note', text: d.message || `最後連線：${shortTime(d.last_seen)}` }) : null,
        h('div', { class: 'pcb-actions' },
            h('button', { type: 'button', class: 'btn btn-outline btn-sm', text: '瀏覽備份', onclick: () => _pcbBrowse(d, '') }),
            d.enabled ? h('button', { type: 'button', class: 'pcb-quiet', text: '登出', 'aria-label': `登出 ${d.name}`, onclick: () => _pcbDisable(d) })
                : h('button', { type: 'button', class: 'pcb-quiet', text: '移除電腦', 'aria-label': `移除 ${d.name}`, onclick: () => _pcbRemove(d) })));
}

async function _pcbDisable(d) {
    if (!await axisAsk({ title: `登出「${d.name}」？`, message: '這台電腦會停止備份，要在備份程式重新登入才會繼續。已經備份的檔案會保留。', ok: '登出', danger: true })) return;
    try {
        await _pcbApi(`/devices/${d.id}/disable`, {});
        loadPcBackup();
    } catch (e) {
        toastText(e.message, 'error');
    }
}

async function _pcbRemove(d) {
    if (!await axisAsk({ title: `移除「${d.name}」和它的備份？`, message: '這台電腦的備份會永久刪除，無法復原。電腦上的檔案不受影響。', ok: '永久刪除', danger: true })) return;
    try {
        await _pcbApi(`/devices/${d.id}`, null, 'DELETE');
        if (_pcbOpen === d.id) _pcbClose();
        toastText('已移除', 'success');
    } catch (e) {
        toastText(e.message, 'error');
    }
    loadPcBackup();
}

async function _pcbDelete(d, path, f) {
    const what = f.is_dir ? '這個資料夾和裡面的檔案' : '這個檔案';
    if (!await axisAsk({ title: `刪除「${f.name}」？`, message: `${what}會從備份中永久刪除，無法復原。如果電腦上還有，下次會再備份。`, ok: '永久刪除', danger: true })) return;
    try {
        await _pcbApi(`/devices/${d.id}/files?path=${encodeURIComponent(path ? `${path}/${f.name}` : f.name)}`, null, 'DELETE');
    } catch (e) {
        toastText(e.message, 'error');
    }
    _pcbBrowse(d, path);
    loadPcBackup();
}

async function _pcbBrowse(d, path) {
    const box = document.getElementById('pcb-files');
    const seq = ++_pcbSeq;
    let files;
    try {
        files = (await _pcbApi(`/devices/${d.id}/files?path=${encodeURIComponent(path)}`)).files;
    } catch (e) {
        toastText(e.message, 'error');
        return;
    }
    if (seq !== _pcbSeq) return;
    const switched = _pcbOpen !== d.id;
    _pcbOpen = d.id;
    _pcbMark();
    const parts = path ? path.split('/') : [];
    const drive = (name, top) => (top && name.length === 1 ? `${name}:` : name);
    const crumbs = [d.name, ...parts].flatMap((name, i) => [
        i ? h('span', { text: '›', 'aria-hidden': 'true' }) : null,
        h('button', { type: 'button', text: drive(name, i === 1), onclick: () => _pcbBrowse(d, parts.slice(0, i).join('/')) })]);
    const rows = files.map((f) => {
        const full = path ? `${path}/${f.name}` : f.name;
        return h('div', { class: 'pcb-line' }, h('button', { type: 'button', class: 'pcb-row', title: f.is_dir ? null : '下載', onclick: () => (f.is_dir ? _pcbBrowse(d, full) : _pcbDownload(d, full)) },
            _pcbIcon(f.is_dir ? 'dir' : 'file', `pcb-type${f.is_dir ? ' dir' : ''}`),
            h('span', { class: 'pcb-name', text: drive(f.name, !path) }),
            h('span', { class: 'num', text: f.is_dir ? '' : _pcbSize(f.size) }),
            h('span', { class: 'num pcb-date', text: f.is_dir ? '' : f.modified })),
            h('button', { type: 'button', class: 'pcb-quiet', text: '刪除', 'aria-label': `刪除 ${f.name}`, onclick: () => _pcbDelete(d, path, f) }));
    });
    const closeBtn = _pcbIcon('close', '');
    box.replaceChildren(h('div', { class: 'post-card pcb-browser' },
        h('div', { class: 'pcb-bar' }, h('nav', { class: 'pcb-crumbs', 'aria-label': '目前位置' }, crumbs),
            h('button', { type: 'button', class: 'round-btn sm', 'aria-label': '關閉瀏覽', onclick: _pcbClose }, closeBtn.firstChild)),
        rows.length ? h('div', null, rows) : axisState('empty', '這裡還沒有檔案', '')));
    box.hidden = false;
    if (switched) box.scrollIntoView({ block: 'start' });  // 面板在清單下面，不跳過去會像沒反應
}

function _pcbMark() {
    document.querySelectorAll('.pcb-card').forEach((el) => el.classList.toggle('open', el.dataset.id === String(_pcbOpen)));
}

function _pcbClose() {
    _pcbSeq++;
    _pcbOpen = null;
    _pcbMark();
    const box = document.getElementById('pcb-files');
    box.replaceChildren();
    box.hidden = true;
}

async function _pcbDownload(d, path) {
    try {
        const { url } = await _pcbApi(`/devices/${d.id}/ticket`, { path });
        const a = h('a', { href: url, download: '' });
        document.body.append(a);
        a.click();
        a.remove();
    } catch (e) {
        toastText(e.message, 'error');
    }
}

window.loadPcBackup = loadPcBackup;
