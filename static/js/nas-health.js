/** Absolute Axis - NAS 管理的分頁：硬碟健康、儲存池計畫、快照。總覽沿用 nas-mgnt.js。 */
const NAS_ADMIN = 'admin-only';    // 不是功能鍵，會員永遠沒有
function nasTab(tab) {
    const load = tab.load;
    tab.load = function () { document.getElementById('nas-overview').hidden = tab.key !== 'overview'; return load.call(this); };
    Suite.add('nas-mgnt', tab);
}
nasTab({ key: 'overview', label: '總覽', async load() { return []; } });

const DISK_STATE = { OK: ['正常', 'ok'], WARNING: ['有異常磁區', 'bad'], FAILING: ['即將故障', 'bad'], STANDBY: ['休眠中', 'info'], VIRTUAL: ['虛擬硬碟', 'info'], UNKNOWN: ['讀不到', 'warn'] };
const POOL_STATE = { ONLINE: ['正常', 'ok'], DEGRADED: ['降級，請盡快換硬碟', 'bad'], REBUILDING: ['重建中', 'warn'], INACTIVE: ['沒有啟動', 'bad'], UNKNOWN: ['讀不到狀態', 'warn'] };

nasTab({ key: 'health', label: '硬碟健康', feature: NAS_ADMIN, async load() {
    const d = await cloudApi('/api/nas-admin/disks');
    const fact = (k, v) => (v == null ? null : h('span', {}, h('small', { text: k }), h('b', { class: 'num', text: v })));
    const tests = async (disk) => {
        const list = h('div', {}, h('p', { class: 'w-muted', text: '讀取中…' }));
        const read = async () => { try { const rows = await cloudApi(`/api/nas-admin/disks/test?device=${encodeURIComponent(disk.device)}`); list.replaceChildren(sxTable(['種類', '結果', '當時通電時數'], rows.map((r) => [r.kind || '—', sxPill(r.result || '—', r.ok === false ? 'bad' : r.ok ? 'ok' : 'info'), r.hours ?? '—']), '還沒有測試紀錄（休眠中的硬碟也讀不到）')); } catch (err) { list.replaceChildren(h('p', { text: err.message })); } };
        const run = (kind) => cxBtn(kind === 'short' ? '短測試（約 2 分鐘）' : '完整測試（數小時）', async () => { try { await cloudApi('/api/nas-admin/disks/test', { device: disk.device, kind }); toastText('已開始，完成後會出現在紀錄裡', 'success'); } catch (err) { toastText(err.message, 'error'); } });
        cxDialog(`自我測試：${disk.name}`, h('div', { class: 'cx-usage' }, h('p', { class: 'w-muted', text: '由硬碟自己執行，不會動到資料；完整測試期間硬碟會變慢。' }), list), run('short'), run('long')).classList.add('wide');
        read();
    };
    return [h('div', { class: 'sx-toolbar' }, h('span', { class: 'w-muted', text: d.at ? `上次讀取：${new Date(d.at * 1000).toLocaleString('zh-TW', { hour12: false })}（每小時一次，不叫醒休眠的硬碟）` : '' }), cxBtn('立即讀取', () => Suite.act(() => cloudApi('/api/nas-admin/disks/sample', undefined, 'POST'), '已更新'))),
        ...(d.disks.length ? d.disks.map((k) => {
            const s = k.smart || {};
            const temps = k.history.filter((x) => x.temp != null).map((x) => ({ at: x.day, temp: x.temp }));
            return sxCard(k.name, [sxPill(...(DISK_STATE[k.status] || DISK_STATE.UNKNOWN)), k.status !== 'VIRTUAL' && cxBtn('自我測試', () => tests(k))],
                h('div', { class: 'dk-facts' }, fact('裝置', k.device), fact('容量', `${k.total_gb} GB`), fact('溫度', s.temp == null ? null : `${s.temp}°C`), fact('通電', s.power_on_hours == null ? null : `${(s.power_on_hours / 8760).toFixed(1)} 年`), fact('重新配置磁區', s.reallocated), fact('待處理磁區', s.pending), fact('剩餘壽命', s.life_left == null ? null : `${s.life_left}%`)),
                k.trend ? h('p', { class: 'vt-note', text: k.trend }) : null, k.smart_note ? h('p', { class: 'w-muted', text: k.smart_note }) : null,
                temps.length > 1 ? h('details', {}, h('summary', { text: `每日最高溫（${temps.length} 天）` }), sxTable(['日期', '最高溫', '異常磁區', '剩餘壽命'], k.history.slice(-30).reverse().map((x) => [x.day, x.temp == null ? '—' : `${x.temp}°C`, (x.reallocated ?? 0) + (x.pending ?? 0), x.life_left == null ? '—' : `${x.life_left}%`]))) : null);
        }) : [axisState('empty', '讀不到硬碟', '這台主機沒有 lsblk，或主控台沒有權限。')])];
} });

nasTab({ key: 'pools', label: '儲存池', feature: NAS_ADMIN, async load() {
    const [d, disks] = await Promise.all([cloudApi('/api/nas-admin/disks'), cloudApi('/api/nas-admin/plan')]);
    const level = cxSelect([['raid1', 'RAID 1（鏡像，最簡單）'], ['raid5', 'RAID 5（至少 3 顆，可壞 1 顆）'], ['raid6', 'RAID 6（至少 4 顆，可壞 2 顆）'], ['raid10', 'RAID 10（至少 4 顆，速度快）']], 'raid1');
    const tool = cxSelect([['mdadm', 'mdadm＋ext4'], ['zfs', 'ZFS']], 'mdadm');
    const out = h('div', { class: 'suite-body', role: 'status' });
    const size = (n) => `${(n / 1e12).toFixed(2)} TB`;
    const boxes = disks.map((k) => { const c = h('input', { type: 'checkbox', value: k.device }); c.disabled = !k.free; return h('label', { class: 'pl-disk' }, c, h('span', {}, h('b', { text: `${k.name} · ${size(k.size)}` }), h('small', { text: `${k.device}${k.serial ? ` · ${k.serial}` : ''}${k.free ? '' : ' · 使用中，不能選'}` }))); });
    return [sxCard('目前的儲存池', null, sxTable(['名稱', '類型', '狀態', '硬碟'], d.pools.map((p) => [h('b', { text: p.name }), p.level, h('span', {}, sxPill(...(POOL_STATE[p.status] || [p.status, 'warn'])), p.note ? h('small', { text: ` ${p.note}` }) : null), p.devices.join('、') || '—']), '沒有偵測到 RAID 或儲存池')),
        sxCard('規劃新的儲存池', null, h('p', { class: 'w-muted', text: '這裡只計算容量並列出指令，不會動到硬碟。指令要由你在主機上自己執行，會清空選到的硬碟。' }),
            h('form', { class: 'cd-form', onsubmit: async (e) => {
                e.preventDefault();
                try {
                    const p = await cloudApi('/api/nas-admin/plan', { level: level.value, tool: tool.value, disks: boxes.map((b) => b.querySelector('input')).filter((c) => c.checked).map((c) => c.value) });
                    out.replaceChildren(h('div', { class: 'dk-facts' }, ...[['可用容量', size(p.usable)], ['硬碟總和', size(p.raw)], ['可以壞幾顆', `${p.can_lose} 顆`], p.wasted ? ['大小不同而浪費', size(p.wasted)] : null].filter(Boolean).map(([k, v]) => h('span', {}, h('small', { text: k }), h('b', { class: 'num', text: v })))),
                        h('pre', { class: 'sx-log', text: p.commands }), h('p', { class: 'w-muted', text: p.note }), cxBtn('複製指令', async () => { try { await navigator.clipboard.writeText(p.commands); toastText('已複製，執行前請核對序號', 'success'); } catch (_) { toastText('瀏覽器不允許複製，請手動選取', 'error'); } }));
                } catch (err) { out.replaceChildren(h('p', { class: 'vt-note', text: err.message })); }
            } }, cxField('等級', level), cxField('工具', tool), ...(boxes.length ? boxes : [h('p', { class: 'w-muted', text: '找不到硬碟。' })]), h('button', { type: 'submit', class: 'btn btn-primary', text: '計算並列出指令' })), out)];
} });

const snapTime = (n) => `${n.slice(0, 4)}-${n.slice(4, 6)}-${n.slice(6, 8)} ${n.slice(9, 11)}:${n.slice(11, 13)}`;
nasTab({ key: 'snapshots', label: '快照', feature: 'snapshots', async load() {
    const [d, groups] = await Promise.all([cloudApi('/api/nas-admin/snapshots'), cloudApi('/api/shared/mine')]);
    this.every = d.running ? 2 : 0;
    const admin = !!d.settings;
    const browse = (name) => {
        const list = h('div', { class: 'cx-folders' }), at = h('p', { class: 'w-muted', role: 'status' });
        let path = '', space = '';
        const where = cxSelect([['', '我的檔案'], ...groups.map((g) => [g.space, g.name])], '');
        where.setAttribute('aria-label', '位置');
        where.onchange = () => { space = where.value; show(''); };
        const back = async (p, label) => {
            if (!await axisAsk({ title: `還原「${label}」？`, message: '會複製到你的雲端硬碟裡一個新的資料夾，不會覆蓋現有檔案。', ok: '還原' })) return;
            try { const r = await cloudApi(`/api/nas-admin/snapshots/${name}/restore`, { path: p, space }); toastText(`已還原到「${r.folder}」`, 'success'); } catch (err) { toastText(err.message, 'error'); }
        };
        const show = async (p) => {
            try {
                const items = await cloudApi(`/api/nas-admin/snapshots/${name}/files?path=${encodeURIComponent(p)}&space=${encodeURIComponent(space)}`);
                path = p;
                at.textContent = `目前：${p || where.selectedOptions[0].textContent}`;
                list.replaceChildren(...[p ? h('button', { type: 'button', class: 'context-menu-item', text: '‹ 上一層', onclick: () => show(p.split('/').slice(0, -1).join('/')) }) : null, ...items.map((i) => { const full = `${p}/${i.name}`.replace(/^\//, ''); return h('div', { class: 'cd-item' }, h('div', {}, i.is_dir ? h('button', { type: 'button', class: 'sn-dir', text: `${i.name}/`, onclick: () => show(full) }) : h('b', { text: i.name }), h('small', { text: i.is_dir ? '資料夾' : `${NASManager.formatSize(i.size)} · ${i.modified}` })), cxBtn('還原', () => back(full, i.name))); }), items.length ? null : h('p', { class: 'w-muted', text: '空的資料夾' })].filter(Boolean));
            } catch (err) { at.textContent = err.message; }
        };
        cxDialog(`快照 ${snapTime(name)}`, h('div', { class: 'cx-usage' }, groups.length ? where : null, at, list), cxBtn('還原這一層', () => back(path, path || where.selectedOptions[0].textContent), 'btn-primary')).classList.add('wide');
        show('');
    };
    const keep = sxInput(d.settings?.keep, { type: 'number', min: '1', max: '365', 'aria-label': '保留幾份快照' });
    keep.onchange = () => { keep.blur(); Suite.act(() => cloudApi('/api/nas-admin/snapshots/settings', { keep: Number(keep.value) }), '已儲存'); };
    return [admin ? sxCard('3-2-1 檢查', cxBtn('記錄：今天已存一份到別處', () => Suite.act(() => cloudApi('/api/nas-admin/snapshots/offsite', undefined, 'POST'), '已記錄')), ...d.rule321.map((r) => h('div', { class: 'sx-line' }, h('span', {}, r.label, h('small', { text: r.note })), sxPill(r.ok ? '符合' : '還沒', r.ok ? 'ok' : 'warn')))) : null,
        sxCard(`快照（${d.snapshots.length} 份）`, admin ? cxBtn(d.running ? `進行中（${d.files} 個檔案）` : '立即做快照', () => !d.running && Suite.act(() => cloudApi('/api/nas-admin/snapshots', undefined, 'POST'), '已開始'), 'btn-primary') : null,
            h('p', { class: 'w-muted', text: '誤刪或改壞時可以拿回舊檔案。快照和原始檔在同一顆硬碟，硬碟壞掉時救不了，仍然要有備份。第一份會完整複製，之後只存有變動的檔案。' }),
            admin ? h('div', { class: 'sx-line' }, h('span', {}, '保留幾份', h('small', { text: '下次做快照時清掉較舊的；自動執行請到維運中心 → 自動化' })), keep) : null,
            ...(d.snapshots.length ? d.snapshots.map((n) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { class: 'num', text: snapTime(n) })), h('div', { class: 'sx-acts' }, cxBtn('瀏覽與還原', () => browse(n)), admin && cxBtn('刪除', async () => { if (await axisAsk({ title: `刪除 ${snapTime(n)} 的快照？`, message: '刪除後無法復原；其他快照不受影響。', ok: '刪除', danger: true })) Suite.act(() => cloudApi(`/api/nas-admin/snapshots/${n}`, undefined, 'DELETE'), '已刪除'); }, 'btn-danger')))) : [h('p', { class: 'w-muted', text: '還沒有快照' })]))];
} });

// ---------- 維運中心：推播 ----------
Suite.add('ops', { key: 'push', label: '推播', async load() {
    const d = await cloudApi('/api/nas-admin/push');
    const lv = cxSelect([['critical', '只有嚴重'], ['warn', '注意以上'], ['info', '全部']], d.level);
    lv.setAttribute('aria-label', '推播等級');
    lv.onchange = () => { lv.blur(); Suite.act(() => cloudApi('/api/nas-admin/push', { level: lv.value }), '已儲存'); };
    const NAME = { ntfy: 'ntfy', discord: 'Discord' };
    return [sxCard('推播到手機', d.channels.length ? cxBtn('送出測試通知', () => Suite.act(() => cloudApi('/api/nas-admin/push/test', undefined, 'POST'), (r) => Object.entries(r).map(([k, v]) => `${NAME[k]}：${v === 'ok' ? '成功' : v}`).join('、')), 'btn-primary') : null,
        ...['ntfy', 'discord'].map((c) => h('div', { class: 'sx-line' }, h('span', {}, NAME[c], d.last[c] ? h('small', { text: `上次：${d.last[c] === 'ok' ? '成功' : d.last[c]}` }) : null), sxPill(d.channels.includes(c) ? '已設定' : '沒有設定', d.channels.includes(c) ? 'ok' : 'info'))),
        h('div', { class: 'sx-line' }, h('span', {}, '哪些要推播', h('small', { text: '站內通知不受影響，一定會留著' })), h('span', { class: 'sx-acts' }, lv)),
        h('p', { class: 'w-muted', text: '在 .env 填 AXIS_NTFY_URL 或 AXIS_DISCORD_WEBHOOK 後重啟才會啟用；沒有設定就不會送出任何資料。推播內容會經過對方的伺服器。' }))];
} });
