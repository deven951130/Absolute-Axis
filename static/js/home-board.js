/** Absolute Axis - 家用儀表板（/home）：適合放在牆上平板的一頁。 */
Suite.add('home', { key: 'board', label: '家用儀表板', feature: 'home_board', every: 30, async load() {
    const d = await cloudApi('/api/home');
    const tile = (label, value, note, kind = '') => h('div', { class: `card hb-tile ${kind}` }, h('span', { text: label }), h('b', { class: 'num', text: value }), note ? h('small', { text: note }) : null);
    const time = h('b', { class: 'num' }), date = h('span');
    const tick = () => { const n = new Date(); time.textContent = n.toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit', hour12: false }); date.textContent = n.toLocaleDateString('zh-TW', { month: 'long', day: 'numeric', weekday: 'long' }); };
    tick();
    clearInterval(this.clock);
    this.clock = setInterval(() => { if (time.isConnected) tick(); else clearInterval(this.clock); }, 1000);
    const add = (kind, label) => { const i = sxInput('', { maxlength: '300', required: true, placeholder: label, 'aria-label': label });
        return h('form', { class: 'sx-toolbar', onsubmit: async (e) => { e.preventDefault(); const text = i.value; if (await Suite.act(() => cloudApi('/api/home/items', { kind, text }))) document.querySelector(`[aria-label="${label}"]`)?.focus(); } }, i, h('button', { type: 'submit', class: 'btn btn-sm btn-primary', text: '加入' })); };
    const del = (i) => h('button', { type: 'button', class: 'round-btn sm', 'aria-label': `刪除 ${i.text}`, text: '×', onclick: () => Suite.act(() => cloudApi(`/api/home/items/${i.id}`, undefined, 'DELETE')) });
    const shop = [...d.shop].sort((a, b) => a.done - b.done);
    const done = shop.filter((i) => i.done);
    const full = document.fullscreenElement;
    return [
        h('section', { class: 'card hb-clock' }, h('div', {}, time, date), cxBtn(full ? '離開全螢幕' : '全螢幕', () => (document.fullscreenElement ? document.exitFullscreen() : document.getElementById('view-home').requestFullscreen()).then(() => Suite.reload()).catch(() => toastText('這個瀏覽器不支援全螢幕', 'error')))),
        h('div', { class: 'hb-tiles' },
            ...(d.room ? [tile('室溫', d.room.temp == null ? '—' : `${d.room.temp}°C`), tile('濕度', d.room.humid == null ? '—' : `${d.room.humid}%`)] : []),
            tile('儲存空間', `${d.disk.percent}%`, `還有 ${NASManager.formatSize(d.disk.free)}`, d.disk.percent >= 90 ? 'bad' : ''),
            d.alerts ? tile('主機', d.alerts.length ? `${d.alerts.length} 個告警` : '正常', d.alerts.join('、'), d.alerts.length ? 'bad' : '') : null,
            'backup_hours' in d ? tile('上次備份', d.backup_hours == null ? '還沒有' : d.backup_hours < 1 ? '剛剛' : d.backup_hours < 48 ? `${Math.floor(d.backup_hours)} 小時前` : `${Math.floor(d.backup_hours / 24)} 天前`, '', d.backup_hours == null || d.backup_hours > 48 ? 'warn' : '') : null),
        h('div', { class: 'hb-cols' },
            sxCard(`購物清單${shop.length ? `（剩 ${shop.length - done.length}）` : ''}`, done.length ? cxBtn('清掉已買', () => Suite.act(() => Promise.all(done.map((i) => cloudApi(`/api/home/items/${i.id}`, undefined, 'DELETE'))), '已清掉')) : null, add('shop', '要買什麼'),
                ...shop.map((i) => { const c = h('input', { type: 'checkbox' }); c.checked = i.done; c.onchange = () => { c.blur(); Suite.act(() => cloudApi(`/api/home/items/${i.id}`, { done: c.checked })); }; return h('div', { class: 'hb-item' }, h('label', { class: i.done ? 'done' : '' }, c, h('span', { text: i.text })), del(i)); })),
            sxCard('家庭留言', null, add('note', '想說的話'), ...d.notes.map((i) => h('div', { class: 'hb-item' }, h('p', {}, h('span', { text: i.text }), h('small', { text: `${i.by} · ${shortTime(i.at)}` })), i.mine ? del(i) : null)))),
    ];
} });
