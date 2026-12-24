/** Absolute Axis - 維運中心（/ops，只限管理員）：告警、備份、Docker、自動化。後端每支 API 都再檢查一次權限。 */
const OPS_LEVEL = { info: ['info', '一般'], warn: ['warn', '注意'], critical: ['bad', '嚴重'] };
const opsSize = (n) => NASManager.formatSize(n);

// ---------- 告警 ----------
let opsHours = 24;
Suite.add('ops', { key: 'alerts', label: '告警', every: 30, async load() {
    const [d, hist, n] = await Promise.all([cloudApi('/api/monitor'), cloudApi(`/api/monitor/history?hours=${opsHours}`), cloudApi('/api/monitor/notices')]);
    OpsBell.set(n.unread);
    const bad = d.rules.filter((r) => r.active);
    const tiles = d.rules.map((r) => h('div', { class: 'sx-tile', dataset: { active: r.active ? '1' : '' } }, h('span', { text: r.label }),
        h('b', { class: 'num', text: r.value == null ? (r.metric === 'backup_age' ? '還沒備份' : '讀不到') : `${r.value}${r.unit === '%' || r.unit === '°C' ? '' : ' '}${r.unit}` }), h('small', { text: !r.enabled ? '沒有告警' : r.active ? '超過門檻' : `門檻 ${r.threshold} ${r.unit}` })));
    const hours = cxSelect([['6', '6 小時'], ['24', '24 小時'], ['168', '7 天'], ['336', '14 天']], String(opsHours));
    hours.setAttribute('aria-label', '圖表範圍');
    hours.onchange = () => { opsHours = Number(hours.value); hours.blur(); Suite.reload(); };
    return [
        h('div', { class: 'sx-status', dataset: { bad: bad.length ? '1' : '' }, role: 'status' }, h('b', { text: bad.length ? `${bad.length} 項超過門檻` : '一切正常' }), h('span', { text: bad.map((r) => r.label + (d.detail[r.metric] ? `：${d.detail[r.metric]}` : '')).join('、') })),
        h('div', { class: 'sx-tiles' }, ...tiles),
        sxCard('使用率', hours, sxChart(hist, [{ key: 'cpu', label: 'CPU', color: 'var(--accent-color)' }, { key: 'ram', label: '記憶體', color: 'var(--axis-highlight)' }, { key: 'disk_nas', label: 'NAS 磁碟', color: 'var(--axis-accent-2)' }])),
        sxCard('通知', [cxBtn('告警規則', () => opsRules(d.rules)), n.items.some((i) => !i.read) && cxBtn('全部標成已讀', () => Suite.act(() => cloudApi('/api/monitor/notices/read', undefined, 'POST')))],
            ...(n.items.length ? n.items.map((i) => h('div', { class: 'cd-item', dataset: { read: i.read ? '1' : '' } }, h('div', {}, h('b', { text: i.title }), h('small', { text: [cxTime(i.at), i.body].filter(Boolean).join(' · ') })), sxPill(OPS_LEVEL[i.level][1], OPS_LEVEL[i.level][0]))) : [h('p', { class: 'w-muted', text: '還沒有通知' })])),
    ];
} });

function opsRules(rules) {
    const rows = rules.map((r) => {
        const on = sxSwitch(`${r.label}告警`, r.enabled, () => {});
        const th = sxInput(r.threshold, { type: 'number', min: '0', step: 'any', 'aria-label': `${r.label}門檻` });
        const min = sxInput(r.minutes, { type: 'number', min: '0', max: '1440', 'aria-label': `${r.label}持續分鐘` });
        const lv = cxSelect([['info', '一般'], ['warn', '注意'], ['critical', '嚴重']], r.level);
        lv.setAttribute('aria-label', `${r.label}等級`);
        return { cells: [on, r.label, h('span', { class: 'sx-unit' }, th, r.unit), h('span', { class: 'sx-unit' }, min, '分鐘'), lv], get: () => ({ metric: r.metric, enabled: on.checked, threshold: Number(th.value), minutes: Number(min.value), level: lv.value }) };
    });
    const dlg = cxDialog('告警規則', h('div', {}, h('p', { class: 'w-muted', text: '數值達到門檻並持續指定時間才通知；恢復時再通知一次。' }), sxTable(['開', '項目', '門檻', '持續', '等級'], rows.map((r) => r.cells))),
        cxBtn('取消', () => dlg.close()), cxBtn('儲存', async () => { if (await Suite.act(() => cloudApi('/api/monitor/rules', rows.map((r) => r.get())), '已儲存')) dlg.close(); }, 'btn-primary'));
    dlg.classList.add('wide');
}

// ---------- 備份 ----------
Suite.add('ops', { key: 'backup', label: '備份', every: 5, async load() {
    const d = await cloudApi('/api/backup');
    const p = d.progress;
    const ok = d.runs.filter((r) => r.available);
    const nas = sxSwitch('包含私有雲檔案', d.settings.include_nas, save);
    const keep = sxInput(d.settings.keep, { type: 'number', min: '1', max: '60', onchange: save });
    function save() { Suite.act(() => cloudApi('/api/backup/settings', { include_nas: nas.checked, keep: Number(keep.value) }), '已儲存'); }
    const again = async (r) => {
        if (!await axisAsk({ title: '還原測試？', message: '會把這份備份解到新的測試資料夾並檢查資料庫。線上資料不會被改動。', ok: '開始' })) return;
        toastText('還原測試中…', 'info');
        const x = await Suite.act(() => cloudApi(`/api/backup/${r.id}/restore-test`, undefined, 'POST'));
        if (x) axisAsk({ title: '還原測試通過', message: `資料夾：${x.folder}\n${x.files} 個檔案、${x.users} 個帳號。\n看完可以自行刪除這個資料夾。`, ok: '知道了' });
    };
    return [
        h('div', { class: 'sx-status', dataset: { bad: d.age_hours == null || d.age_hours > 48 ? '1' : '' }, role: 'status' }, h('b', { text: `上次成功備份：${sxAgo(d.age_hours)}` }),
            h('span', { text: d.second ? (d.second_ready ? '第二份：已接上' : '第二份：找不到資料夾，請檢查硬碟有沒有掛上') : '第二份：還沒設定（.env 的 AXIS_BACKUP_DIR_2）' })),
        sxCard('備份', cxBtn(p.running ? '備份中…' : '立即備份', () => Suite.act(() => cloudApi('/api/backup/run', undefined, 'POST'), '開始備份'), 'btn-primary'),
            p.running && h('div', {}, h('div', { class: 'progress-bar', role: 'progressbar', 'aria-label': '備份進度', 'aria-valuenow': String(p.total ? Math.round(p.done / p.total * 100) : 0) }, h('div', { class: 'progress-fill', style: `width:${p.total ? Math.min(100, p.done / p.total * 100) : 5}%` })),
                h('p', { class: 'w-muted num', text: `${p.stage}　${opsSize(p.done)} / ${opsSize(p.total)}` })),
            h('label', { class: 'sx-line' }, h('span', {}, '包含私有雲檔案', h('small', { text: '資料庫與設定一定會備份；檔案多時備份會很大' })), nas),
            h('label', { class: 'sx-line' }, h('span', {}, '保留幾份', h('small', { text: '超過就刪最舊的；只刪這裡做的備份' })), keep),
            h('p', { class: 'w-muted', text: `存放在 ${d.folder}。備份含帳號資料，請當機密保管；.env 與 GitHub token 不在備份裡，要另外保存。` }),
            h('p', {}, cxBtn('設定自動備份', () => { Suite.open('ops', 'automation').then(() => opsRule({ name: '每天備份', trigger: { type: 'daily', time: '03:00' }, action: 'backup', enabled: true })); }))),
        sxCard(`紀錄（${ok.length} 份可用）`, null, sxTable(['時間', '結果', '大小', '內容', '驗證', '第二份', ''], d.runs.map((r) => [cxTime(r.created_at),
            sxPill({ ok: '成功', failed: '失敗', running: '進行中' }[r.status], { ok: 'ok', failed: 'bad', running: 'info' }[r.status]), r.size ? opsSize(r.size) : null,
            r.status === 'failed' ? r.message : `${r.files} 個檔案${r.include_nas ? '（含私有雲）' : ''}${r.message ? `，${r.message}` : ''}`,
            r.verify_ok == null ? null : sxPill(r.verify_ok ? '通過' : '不通過', r.verify_ok ? 'ok' : 'bad'), r.second_ok == null ? null : r.second_ok ? '有' : '失敗',
            r.available ? h('div', { class: 'cd-acts' }, cxBtn('驗證', () => Suite.act(() => cloudApi(`/api/backup/${r.id}/verify`, undefined, 'POST'), (x) => { if (!x.ok) toastText(x.message, 'error'); return x.ok && `驗證通過，${x.files} 個檔案都正確`; })), cxBtn('還原測試', () => again(r)),
                cxBtn('下載', () => Suite.act(async () => NASManager.follow((await cloudApi(`/api/backup/${r.id}/ticket`, undefined, 'POST')).url))),
                cxBtn('刪除', async () => { if (await axisAsk({ title: '刪除這份備份？', message: '兩個備份位置的檔案都會刪除，無法復原。', ok: '刪除', danger: true })) Suite.act(() => cloudApi(`/api/backup/${r.id}`, undefined, 'DELETE'), '已刪除'); }, 'btn-danger')) : r.status === 'ok' ? '檔案已清除' : null]), '還沒有備份過')),
    ];
} });

// ---------- Docker ----------
let opsStats = {};
Suite.add('ops', { key: 'docker', label: 'Docker', every: 15, async load() {
    const [list, images] = await Promise.all([cloudApi('/api/docker/containers'), cloudApi('/api/docker/images')]);
    cloudApi('/api/docker/stats').then((s) => {   // 要取樣約 1 秒，先顯示清單再補上
        opsStats = Object.fromEntries(s.map((x) => [x.id, x]));
        document.querySelectorAll('[data-stat]').forEach((e) => { e.textContent = opsUse(e.dataset.stat); });
    }).catch(() => {});
    const control = async (c, act, word) => {
        if (act !== 'start' && !await axisAsk({ title: `${word}「${c.Names}」？`, message: c.Names === 'axis-server' ? '這是 Axis 自己，網站會中斷。' : '執行中的服務會中斷。', ok: word, danger: act === 'stop' })) return;
        Suite.act(() => cloudApi('/api/docker/control', { container_id: c.ID, action: act }), `已${word} ${c.Names}`);
    };
    const free = images.filter((i) => !i.used_by.length);
    return [
        sxCard(`容器（${list.filter((c) => c.State === 'running').length}／${list.length} 執行中）`, null, sxTable(['名稱', '狀態', '用量', '映像', ''], list.map((c) => [h('b', { text: c.Names }),
            sxPill({ running: '執行中', exited: '已停止', paused: '暫停', restarting: '重啟中', created: '未啟動' }[c.State] || c.State, c.State === 'running' ? 'ok' : c.State === 'restarting' ? 'warn' : 'bad'),
            h('span', { class: 'num', dataset: { stat: c.ID }, text: c.State === 'running' ? opsUse(c.ID) : '—' }), c.Image,
            h('div', { class: 'cd-acts' }, cxBtn('紀錄', () => opsLogs(c)), cxBtn('資訊', () => opsInspect(c)), c.State === 'running' ? [cxBtn('重啟', () => control(c, 'restart', '重新啟動')), cxBtn('停止', () => control(c, 'stop', '停止'), 'btn-danger')] : cxBtn('啟動', () => control(c, 'start', '啟動')))]), '沒有容器')),
        sxCard(`映像（${images.length} 個，沒在用的共 ${opsSize(free.reduce((n, i) => n + i.size, 0))}）`, null, sxTable(['名稱', '大小', '使用中的容器', ''], images.map((i) => [i.tags[0] || i.id.slice(7, 19), opsSize(i.size), i.used_by.join('、') || null,
            i.used_by.length ? '' : cxBtn('刪除', async () => { if (await axisAsk({ title: '刪除這個映像？', message: `${i.tags[0] || i.id.slice(7, 19)}\n之後要用會重新下載。`, ok: '刪除', danger: true })) Suite.act(() => cloudApi(`/api/docker/images/${encodeURIComponent(i.id)}`, undefined, 'DELETE'), '已刪除'); }, 'btn-danger')]))),
    ];
} });
const opsUse = (id) => { const s = opsStats[id]; return s ? `CPU ${s.cpu ?? '—'}% · ${s.mem == null ? '—' : opsSize(s.mem)}` : '…'; };
async function opsLogs(c) {
    const pre = h('pre', { class: 'sx-log', tabindex: '0', text: '讀取中…' });
    const find = sxInput('', { type: 'search', placeholder: '只看包含…', 'aria-label': '篩選紀錄' });
    let text = '';
    const show = () => { pre.textContent = text.split('\n').filter((l) => l.toLowerCase().includes(find.value.toLowerCase())).join('\n') || '沒有紀錄'; pre.scrollTop = pre.scrollHeight; };
    const get = async () => { try { text = (await cloudApi(`/api/docker/containers/${c.ID}/logs?tail=500`)).text; show(); } catch (err) { pre.textContent = err.message; } };
    find.oninput = show;
    cxDialog(`${c.Names} 的紀錄`, h('div', {}, h('div', { class: 'sx-bar' }, find, cxBtn('重新整理', get)), pre)).classList.add('wide');
    await get();
}
async function opsInspect(c) {
    try {
        const d = await cloudApi(`/api/docker/containers/${c.ID}/inspect`);
        const rows = [['映像', d.image], ['狀態', `${d.status}${d.health ? `（${d.health}）` : ''}`], ['啟動時間', cxTime(d.started)], ['重啟次數', d.restarts], ['重啟規則', d.restart_policy], ['網路', d.network], ['結束代碼', d.exit_code]];
        cxDialog(d.name, h('div', { class: 'cx-usage' }, h('dl', { class: 'cd-rows' }, ...rows.filter(([, v]) => v != null && v !== '').flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: String(v) })])),
            h('h3', { class: 'cd-h', text: '掛載' }), sxTable(['主機', '容器', '權限'], d.mounts.map((m) => [m.from, m.to, m.rw ? '可寫' : '唯讀']), '沒有掛載'),
            h('h3', { class: 'cd-h', text: '環境變數（只顯示名稱）' }), h('p', { class: 'w-muted sx-wrap', text: d.env.join('、') || '沒有' }))).classList.add('wide');
    } catch (err) { toastText(err.message, 'error'); }
}

// ---------- 自動化 ----------
const OPS_DAYS = ['週一', '週二', '週三', '週四', '週五', '週六', '週日'];
let opsAuto = null;
const opsWhen = (t) => ({ every: () => (t.minutes % 60 ? `每 ${t.minutes} 分鐘` : `每 ${t.minutes / 60} 小時`), daily: () => `每天 ${t.time}`, weekly: () => `每${OPS_DAYS[t.day]} ${t.time}`,
    alert: () => `告警：${opsAuto.metrics.find((m) => m.key === t.metric)?.label || t.metric}` })[t.type]();
Suite.add('ops', { key: 'automation', label: '自動化', every: 15, async load() {
    const d = opsAuto = await cloudApi('/api/automation');
    const act = Object.fromEntries(d.actions.map((a) => [a.key, a]));
    return [sxCard('規則', cxBtn('＋ 新增規則', () => opsRule(), 'btn-primary'),
        d.rules.length ? null : axisState('empty', '還沒有規則', '例如每天凌晨自動備份、容器停掉時自動重啟。'),
        ...d.rules.map((r) => { const last = r.runs[0]; return h('div', { class: 'cd-item sx-rule' }, sxSwitch(`啟用 ${r.name}`, r.enabled, (on) => Suite.act(() => cloudApi(`/api/automation/${r.id}`, { ...r, enabled: on }, 'PUT'), on ? '已啟用' : '已停用')),
            h('div', {}, h('b', { text: r.name }), h('small', { text: `${opsWhen(r.trigger)} → ${act[r.action]?.label || r.action}${r.param ? `：${r.param}` : ''}` }),
                h('small', { text: [r.next_run && `下次 ${cxTime(r.next_run)}`, last && `上次 ${cxTime(last.at)}：${last.message || '執行中'}`].filter(Boolean).join(' · ') || '還沒執行過' })),
            last && last.ok != null && sxPill(last.ok ? '成功' : '失敗', last.ok ? 'ok' : 'bad'),
            h('div', { class: 'cd-acts' }, cxBtn('執行一次', async () => { if (await axisAsk({ title: `現在執行「${r.name}」？`, message: '會真的執行這個動作。', ok: '執行' })) Suite.act(() => cloudApi(`/api/automation/${r.id}/run`, undefined, 'POST'), (x) => { if (!x.ok) toastText(x.message, 'error'); return x.ok && x.message; }); }),
                cxBtn('編輯', () => opsRule(r)), cxBtn('刪除', async () => { if (await axisAsk({ title: `刪除「${r.name}」？`, ok: '刪除', danger: true })) Suite.act(() => cloudApi(`/api/automation/${r.id}`, undefined, 'DELETE'), '已刪除'); }, 'btn-danger'))); }),
        h('p', { class: 'w-muted', text: '只能執行清單裡的動作，不能執行任意指令。' }))];
} });

function opsRule(r = { name: '', trigger: { type: 'daily', time: '03:00' }, action: 'backup', enabled: true }) {
    const d = opsAuto, t = r.trigger;
    const name = sxInput(r.name, { required: true, maxlength: '80', placeholder: '例如：每天備份' });
    const type = cxSelect([['daily', '每天'], ['weekly', '每週'], ['every', '每隔一段時間'], ['alert', '告警觸發時']], t.type);
    const time = sxInput(t.time || '03:00', { type: 'time' }), day = cxSelect(OPS_DAYS.map((x, i) => [String(i), x]), String(t.day ?? 6));
    const mins = sxInput(t.minutes || 60, { type: 'number', min: '5', max: '10080' }), metric = cxSelect(d.metrics.map((m) => [m.key, m.label]), t.metric || d.metrics[0].key);
    const action = cxSelect(d.actions.map((a) => [a.key, a.label]), r.action), param = sxInput(r.param || '', { maxlength: '200' });
    const f = { day: cxField('星期', day), time: cxField('時間', time), mins: cxField('間隔（分鐘）', mins), metric: cxField('哪一項告警', metric), param: cxField('', param) };
    const sync = () => {
        f.day.hidden = type.value !== 'weekly'; f.time.hidden = !['daily', 'weekly'].includes(type.value); f.mins.hidden = type.value !== 'every'; f.metric.hidden = type.value !== 'alert';
        const a = d.actions.find((x) => x.key === action.value);
        f.param.hidden = !a.param; f.param.firstChild.textContent = a.param || '';
    };
    type.onchange = action.onchange = sync;
    const form = h('form', { class: 'cd-form', onsubmit: async (e) => {
        e.preventDefault();
        const trigger = { daily: { type: 'daily', time: time.value }, weekly: { type: 'weekly', day: Number(day.value), time: time.value }, every: { type: 'every', minutes: Number(mins.value) }, alert: { type: 'alert', metric: metric.value } }[type.value];
        if (await Suite.act(() => cloudApi(r.id ? `/api/automation/${r.id}` : '/api/automation', { name: name.value, trigger, action: action.value, param: param.value || null, enabled: r.enabled }, r.id ? 'PUT' : 'POST'), '已儲存')) dlg.close();
    } }, cxField('名稱', name), cxField('什麼時候', type), f.day, f.time, f.mins, f.metric, cxField('做什麼', action), f.param, h('button', { type: 'submit', class: 'btn btn-primary', text: '儲存' }));
    sync();
    const dlg = cxDialog(r.id ? '編輯規則' : '新增規則', form);
}

/** 右上角鈴鐺：未讀的注意／嚴重通知數（只有管理員看得到） */
const OpsBell = {
    set(n) {
        const b = document.getElementById('ops-bell');
        b.hidden = !Suite.admin();
        b.setAttribute('aria-label', n ? `${n} 則未讀告警` : '告警與通知');
        b.querySelector('i').textContent = n > 99 ? '99+' : n || '';
    },
    async poll() {
        if (Suite.admin() && localStorage.getItem('axis_token') && !document.hidden) try { this.set((await cloudApi('/api/monitor/notices?limit=1')).unread); } catch (_) { /* 下次再試 */ }
    },
};
window.OpsBell = OpsBell;
OpsBell.poll();
setInterval(() => OpsBell.poll(), 60000);

// ---------- 功能開放 ----------
Suite.add('ops', { key: 'access', label: '功能開放', async load() {
    const d = await cloudApi('/api/features');
    return [sxCard('誰可以使用', null, h('p', { class: 'w-muted', text: '新功能預設只有管理員能用。會員只看得到自己的檔案與資料。' }),
        ...d.features.map((f) => {
            const s = cxSelect([['admin', '只有管理員'], ['member', '所有會員']], f.access);
            s.disabled = f.locked;
            s.setAttribute('aria-label', `${f.label}開放對象`);
            s.onchange = () => { s.blur(); Suite.act(() => cloudApi(`/api/features/${f.key}`, { access: s.value }), '已儲存'); };
            return h('div', { class: 'sx-line' }, h('span', {}, f.label, f.locked ? h('small', { text: '會影響整台主機，固定只限管理員' }) : null), h('span', { class: 'sx-acts' }, s));
        }))];
} });
