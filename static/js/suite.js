/**
 * Absolute Axis - 分頁式功能頁（維運中心等）的共用骨架
 * Suite.add('ops', { key, label, load(box, ctx) })：load 回傳要顯示的節點；切換分頁或離開頁面時自動停掉更新。
 * 內容一律用 h() 產生，不組 HTML。
 */
const Suite = {
    pages: {}, seq: {}, timers: {},

    add(page, tab) { (this.pages[page] ||= []).push(tab); },
    tabs(page) { return this.pages[page].filter((t) => !t.feature || axisCan(t.feature)); },
    admin() { return localStorage.getItem('axis_role') === 'Administrator'; },

    open(page, key = new URLSearchParams(location.search).get('tab') || localStorage.getItem(`suite-${page}`)) {
        const root = document.querySelector(`[data-suite="${page}"]`);
        const tabs = this.tabs(page);
        const tab = tabs.find((t) => t.key === key) || tabs[0];
        if (!tab) return root.replaceChildren(axisState('empty', '這個功能還沒有開放給你', '請向管理員詢問。'));
        localStorage.setItem(`suite-${page}`, tab.key);
        if (new URLSearchParams(location.search).has('tab')) history.replaceState(history.state, '', `${location.pathname}?tab=${tab.key}`);   // 重新整理要留在同一個分頁
        const bar = h('div', { class: 'suite-tabs', role: 'tablist' }, ...tabs.map((t) => h('button', { type: 'button', role: 'tab', id: `st-${page}-${t.key}`,
            'aria-selected': String(t === tab), 'aria-controls': `sb-${page}`, tabindex: t === tab ? '0' : '-1', text: t.label, onclick: () => this.open(page, t.key) })));
        bar.addEventListener('keydown', (e) => {
            const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
            if (!step) return;
            this.open(page, tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length].key);
            document.getElementById(`st-${page}-${localStorage.getItem(`suite-${page}`)}`).focus();
        });
        const box = h('div', { class: 'suite-body', id: `sb-${page}`, role: 'tabpanel', 'aria-labelledby': `st-${page}-${tab.key}` }, h('p', { class: 'w-muted cx-wait', role: 'status', text: '讀取中…' }));
        root.replaceChildren(...(tabs.length > 1 ? [bar] : []), box);
        const on = bar.querySelector('[aria-selected="true"]');
        if (on && bar.scrollWidth > bar.clientWidth) bar.scrollLeft = on.offsetLeft - 16;   // 手機上選中的分頁要看得到
        this.current = { page, tab, box };
        return this.reload();
    },

    /** 重新讀取目前的分頁；輸入到一半時不重畫 */
    async reload(auto = false) {
        const { page, tab, box } = this.current;
        if (auto && (box.contains(document.activeElement) && /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName) || document.querySelector('dialog[open]'))) return this.again();
        const seq = this.seq[page] = (this.seq[page] || 0) + 1;
        clearTimeout(this.timer);
        try {
            const nodes = await tab.load();
            if (seq !== this.seq[page] || !box.isConnected) return;
            box.replaceChildren(...nodes.flat().filter(Boolean));
        } catch (err) {
            if (seq === this.seq[page] && box.isConnected) box.replaceChildren(axisState('error', '讀不到資料', err.message, { retry: () => this.reload() }));
        }
        this.again();
    },
    again() {
        clearTimeout(this.timer);
        const { page, tab, box } = this.current;
        if (tab.every) this.timer = setTimeout(() => { if (box.isConnected && document.getElementById(`view-${page}`).classList.contains('active') && !document.hidden) this.reload(true); else this.again(); }, tab.every * 1000);
    },

    /** 執行動作：成功提示＋重讀，失敗顯示伺服器給的原因 */
    async act(task, ok) {
        try {
            const r = await task();
            const msg = typeof ok === 'function' ? ok(r) : ok;
            if (msg) toastText(msg, 'success');
            await this.reload();
            return r;
        } catch (err) { if (err.status !== 401) toastText(err.message, 'error'); return null; }
    },
};

/** 卡片：標題、右側按鈕、內容 */
function sxCard(title, actions, ...children) {
    return h('section', { class: 'card sx-card' }, h('header', {}, h('h2', { class: 'card-h', text: title }), h('div', { class: 'sx-acts' }, ...[actions].flat().filter(Boolean))), ...children);
}
const sxPill = (text, kind = 'info') => h('span', { class: `pill ${kind}`, text });
/** 可橫向捲動的表格；rows 的每格是文字或節點 */
function sxTable(heads, rows, empty = '沒有資料') {
    if (!rows.length) return h('p', { class: 'w-muted', text: empty });
    return h('div', { class: 'sx-scroll', tabindex: '0', role: 'region', 'aria-label': heads.filter(Boolean).join('、') }, h('table', { class: 'sx-table' },
        h('thead', {}, h('tr', {}, ...heads.map((t) => h('th', { scope: 'col', text: t })))),
        h('tbody', {}, ...rows.map((r) => h('tr', {}, ...r.map((c, i) => h('td', { 'data-h': heads[i] || null }, c ?? '—')))))));
}
const sxAgo = (hours) => (hours == null ? '從來沒有' : hours < 1 ? '不到 1 小時前' : hours < 48 ? `${Math.round(hours)} 小時前` : `${Math.round(hours / 24)} 天前`);
function sxSwitch(label, on, change) {
    const i = h('input', { type: 'checkbox', role: 'switch', class: 'sx-switch', 'aria-label': label, onchange: () => change(i.checked) });
    i.checked = on;
    return i;
}
function sxInput(value, attrs = {}) { const i = h('input', { class: 't-input', ...attrs }); i.value = value ?? ''; return i; }

/** 折線圖：lines＝[{label, color, key}]，data＝[{t, …}]，讀不到的點留空 */
function sxChart(data, lines, { max = 100, unit = '%' } = {}) {
    if (data.length < 2) return h('p', { class: 'w-muted', text: '資料還不夠畫圖，開機後每分鐘記錄一次。' });
    const NS = 'http://www.w3.org/2000/svg';
    const W = 800, H = 200;
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', lines.map((l) => `${l.label} 目前 ${data.at(-1)[l.key] ?? '讀不到'}${unit}`).join('，'));
    const x = (i) => i / (data.length - 1) * W, y = (v) => H - Math.min(v, max) / max * H;
    const line = (d, cls, color) => { const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); p.setAttribute('class', cls); if (color) p.style.stroke = color; svg.append(p); };
    [0.25, 0.5, 0.75].forEach((g) => line(`M0 ${H * g}H${W}`, 'grid'));
    lines.forEach((l) => {
        let d = '', pen = false;
        data.forEach((p, i) => { const v = p[l.key]; if (v == null) { pen = false; return; } d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`; pen = true; });
        line(d, 'line', l.color);
    });
    const time = (t) => new Date(t).toLocaleString('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
    const tip = h('span', { class: 'num', 'aria-hidden': 'true' });
    svg.addEventListener('pointermove', (e) => {
        const p = data[Math.round(e.offsetX / svg.clientWidth * (data.length - 1))];
        if (p) tip.textContent = `${time(p.t)}　${lines.map((l) => `${l.label} ${p[l.key] ?? '—'}${p[l.key] == null ? '' : unit}`).join('　')}`;
    });
    svg.addEventListener('pointerleave', () => { tip.textContent = ''; });
    return h('div', { class: 'sx-chart' }, h('div', { class: 'sx-legend' }, ...lines.map((l) => h('span', {}, h('i', { style: `background:${l.color}` }), l.label)), tip),
        h('div', { class: 'sx-plot' }, svg, h('span', { class: 'top num', text: `${max}${unit}` }), h('span', { class: 'mid num', text: `${max / 2}${unit}` })),
        h('div', { class: 'sx-axis num' }, h('span', { text: time(data[0].t) }), h('span', { text: time(data.at(-1).t) })));
}
Object.assign(window, { Suite, sxCard, sxPill, sxTable, sxAgo, sxSwitch, sxInput, sxChart });
/** 開放清單可能被管理員改過：進站後重新讀一次，選單跟著更新 */
if (localStorage.getItem('axis_token')) cloudApi('/api/features').then((d) => {
    localStorage.setItem('axis-features', JSON.stringify(d.features.filter((f) => f.allowed).map((f) => f.key)));
    axisShowPages();
}).catch(() => {});
document.addEventListener('view-switched', (e) => { if (Suite.pages[e.detail.view]) Suite.open(e.detail.view); });
