/** Absolute Axis - NAS 管理：共用資料夾與配額、網路磁碟（WebDAV、SMB、NFS）、索引與快取；私有雲側欄的共用資料夾。 */
const sizeGB = (n) => NASManager.formatSize(n);
const copyText = async (text, done) => { try { await navigator.clipboard.writeText(text); toastText(done, 'success'); } catch (_) { toastText('瀏覽器不允許複製，請手動選取', 'error'); } };

nasTab({ key: 'shares', label: '共用資料夾', feature: NAS_ADMIN, async load() {
    const [d, q] = await Promise.all([cloudApi('/api/shared/folders'), cloudApi('/api/shared/quotas')]);
    const edit = (f) => {
        const name = sxInput(f?.name, { required: true, maxlength: '80' }), quota = sxInput(f?.quota_gb ?? 50, { type: 'number', min: '0.1', step: '0.1', required: true });
        const rows = d.users.map((u) => { const s = cxSelect([['', '沒有權限'], ['view', '可檢視'], ['edit', '可編輯']], f?.access[u] || ''); s.setAttribute('aria-label', `${u} 的權限`); return { u, s }; });
        const msg = h('p', { class: 'vt-note', role: 'alert' });
        const dlg = cxDialog(f ? `編輯「${f.name}」` : '新增共用資料夾', h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            const access = Object.fromEntries(rows.filter((r) => r.s.value).map((r) => [r.u, r.s.value]));
            try { await cloudApi(f ? `/api/shared/folders/${f.id}` : '/api/shared/folders', { name: name.value.trim(), quota_gb: Number(quota.value), access }, f ? 'PUT' : 'POST'); dlg.close(); toastText('已儲存', 'success'); cloudGroups(); Suite.reload(); } catch (err) { msg.textContent = err.message; }
        } }, cxField('名稱', name), cxField('容量上限（GB）', quota), h('p', { class: 'w-muted', text: '誰可以使用（管理員也要加進來才看得到內容）' }), ...rows.map((r) => h('div', { class: 'sx-line' }, h('span', { text: r.u }), h('span', { class: 'sx-acts' }, r.s))), msg, h('button', { type: 'submit', class: 'btn btn-primary', text: '儲存' })));
    };
    const pct = (r) => (r.quota ? r.used / r.quota * 100 : 0);
    return [sxCard(`共用資料夾（${d.folders.length}）`, cxBtn('＋ 新增', () => edit(), 'btn-primary'), h('p', { class: 'w-muted', text: '有權限的人會在私有雲左側看到。不能再轉分享給別人或建立分享連結。' }),
        ...(d.folders.length ? d.folders.map((f) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: f.name }), h('small', { text: Object.entries(f.access).map(([u, p]) => `${u}（${p === 'edit' ? '可編輯' : '可檢視'}）`).join('、') || '還沒有人有權限' })), h('div', { class: 'sx-acts' }, cxBtn('編輯', () => edit(f)), cxBtn('SMB／NFS 設定', () => exportDialog(f)),
            cxBtn('刪除', async () => { if (await axisAsk({ title: `刪除「${f.name}」？`, message: '只有資料夾和它的最近刪除都清空時才能刪。', ok: '刪除', danger: true })) { await Suite.act(() => cloudApi(`/api/shared/folders/${f.id}`, undefined, 'DELETE'), '已刪除'); cloudGroups(); } }, 'btn-danger')))) : [h('p', { class: 'w-muted', text: '還沒有共用資料夾' })])),
    sxCard('配額', null, q.promised > q.disk_total ? h('p', { class: 'vt-note', text: `配額加起來 ${sizeGB(q.promised)}，超過硬碟的 ${sizeGB(q.disk_total)}；大家都用滿時會不夠。` }) : null,
        sxTable(['名稱', '已用', '上限', ''], q.rows.map((r) => [h('span', {}, h('b', { text: r.name }), h('small', { class: 'w-muted', text: ` ${r.kind}` })),
            h('span', { class: 'qt-use' }, h('span', { class: 'num', text: `${sizeGB(r.used)}（${pct(r).toFixed(0)}%）` }), h('span', { class: 'progress-bar' }, h('span', { class: 'progress-fill', style: `width:${Math.min(100, pct(r))}%;${pct(r) > 90 ? 'background:var(--danger-color)' : ''}` }))), sizeGB(r.quota),
            cxBtn('調整', async () => { const v = await axisAsk({ title: `「${r.name}」的容量上限（GB）`, message: `目前已用 ${sizeGB(r.used)}。調到比已用還小時，檔案不會被刪，但不能再新增。`, ok: '儲存', input: String(Math.round(r.quota / 1073741824 * 10) / 10) }); if (v !== null) Suite.act(() => cloudApi('/api/shared/quotas', { owner: r.owner, quota_gb: Number(v) }), '已調整'); })])))];
} });

function exportDialog(f) {
    const proto = cxSelect([['smb', 'SMB（Windows、macOS）'], ['nfs', 'NFS（Linux）']], 'smb'), path = sxInput('/opt/Absolute-Axis/nas', { required: true }), net = sxInput('192.168.1.0/24', { required: true }), users = sxInput('', { placeholder: '例如 tom amy' });
    const write = cxSelect([['', '只能讀取'], ['1', '可以寫入']], ''), uf = cxField('主機上的系統帳號（空白分隔）', users), out = h('div', { class: 'suite-body', role: 'status' });
    proto.onchange = () => { uf.hidden = proto.value !== 'smb'; };
    cxDialog(`「${f.name}」的 SMB／NFS 設定`, h('form', { class: 'cd-form', onsubmit: async (e) => {
        e.preventDefault();
        try { const { text } = await cloudApi('/api/shared/export', { folder_id: f.id, host_path: path.value.trim(), protocol: proto.value, write: !!write.value, network: net.value.trim(), users: users.value.trim() }); out.replaceChildren(h('pre', { class: 'sx-log', text }), cxBtn('複製', () => copyText(text, '已複製'))); } catch (err) { out.replaceChildren(h('p', { class: 'vt-note', text: err.message })); }
    } }, h('p', { class: 'w-muted', text: '只產生設定文字，要由你在主機上套用。SMB、NFS 直接讀寫硬碟：這裡設定的權限、配額、最近刪除與版本都不會生效，請維持只能讀取，或改用 WebDAV。' }),
    cxField('協定', proto), cxField('主機上 nas 資料夾的路徑', path), cxField('允許的內部網段', net), uf, cxField('權限', write), h('button', { type: 'submit', class: 'btn btn-primary', text: '產生設定' }), out)).classList.add('wide');
}

nasTab({ key: 'dav', label: '網路磁碟', feature: 'webdav', async load() {
    const d = await cloudApi('/api/shared/webdav');
    const admin = Suite.admin(), url = `${location.origin}/dav/`;
    const add = () => {
        const name = sxInput('', { required: true, maxlength: '60', placeholder: '例如：書房筆電' }), mode = cxSelect([['1', '只能讀取'], ['', '可以讀寫']], '1'), msg = h('p', { class: 'vt-note', role: 'alert' });
        const site = sxInput('', { type: 'password', required: true, autocomplete: 'current-password' }), otp = sxInput('', { autocomplete: 'one-time-code', maxlength: '40', placeholder: '沒開兩步驟驗證就留空' });
        const dlg = cxDialog('新增連線密碼', h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            try {
                const { password } = await cloudApi('/api/shared/webdav/passwords', { name: name.value.trim(), read_only: !!mode.value, password: site.value, code: otp.value.trim() });
                dlg.close();
                await Suite.reload();
                cxDialog('連線密碼（只顯示這一次）', h('div', { class: 'cx-usage' }, h('pre', { class: 'sx-log', text: password }), h('p', { class: 'w-muted', text: '帳號用你的登入帳號。遺失時刪掉重建即可，不影響網站密碼。' })), cxBtn('複製', () => copyText(password, '已複製'), 'btn-primary'));
            } catch (err) { msg.textContent = err.message; }
        } }, cxField('用在哪個裝置', name), cxField('權限', mode), cxField('網站密碼（再確認一次）', site), cxField('驗證碼或復原碼', otp), msg, h('button', { type: 'submit', class: 'btn btn-primary', text: '建立' })));
    };
    return [sxCard('WebDAV 網路磁碟', sxPill(d.enabled ? '已開啟' : '已關閉', d.enabled ? 'ok' : 'info'),
        admin ? h('div', { class: 'sx-line' }, h('span', {}, '開啟 WebDAV', h('small', { text: '關閉時，所有連線密碼立刻失效' })), sxSwitch('開啟 WebDAV', d.enabled, (on) => Suite.act(() => cloudApi('/api/shared/webdav', { on }), on ? '已開啟' : '已關閉'))) : null,
        h('div', { class: 'sx-line' }, h('span', {}, '連線網址', h('small', { class: 'num', text: url })), cxBtn('複製', () => copyText(url, '已複製'))),
        location.protocol === 'https:' ? null : h('p', { class: 'vt-note', text: '目前是沒有加密的連線，密碼會以明碼傳送；請用 https 網址連線。' }),
        h('p', { class: 'w-muted', text: 'Windows：檔案總管 → 連線網路磁碟機。macOS：Finder → 前往 → 連接伺服器。權限、配額、版本與最近刪除都和網站一樣。經過 Cloudflare 時單檔上限 100 MB，大檔請用網頁上傳。' })),
    sxCard(`連線密碼（${d.passwords.length}）`, cxBtn('＋ 新增', add, 'btn-primary'), ...(d.passwords.length ? d.passwords.map((p) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: p.name }), h('small', { text: `${p.read_only ? '只能讀取' : '可以讀寫'} · ${p.used ? `上次使用 ${shortTime(p.used)}` : '還沒用過'}` })),
        cxBtn('刪除', () => Suite.act(() => cloudApi(`/api/shared/webdav/passwords/${p.id}`, undefined, 'DELETE'), '已刪除，那個裝置不能再連線'), 'btn-danger'))) : [h('p', { class: 'w-muted', text: '每個裝置建一組，弄丟時只要刪那一組。' })]))];
} });

nasTab({ key: 'index', label: '索引與快取', feature: NAS_ADMIN, every: 5, async load() {
    const d = await cloudApi('/api/shared/index');
    return [sxCard('檔名索引', cxBtn('重建索引', () => Suite.act(() => cloudApi('/api/shared/index', undefined, 'POST'), '已開始重建')), h('div', { class: 'dk-facts' }, ...[['項目', d.files.toLocaleString()], ['最早更新', d.at ? new Date(d.at * 1000).toLocaleString('zh-TW', { hour12: false }) : '還沒有建立'], ['掃描花費', `${d.seconds} 秒`]].map(([k, v]) => h('span', {}, h('small', { text: k }), h('b', { class: 'num', text: v })))),
        h('p', { class: 'w-muted', text: '在私有雲最上層搜尋時使用，會一起找共用資料夾。經過網站或 WebDAV 的變更會馬上反映；直接改硬碟的變更最慢 30 分鐘。' })),
    sxCard('縮圖快取', cxBtn('清除縮圖', async () => { if (await axisAsk({ title: '清除縮圖？', message: '原始照片不受影響，下次瀏覽時會重新產生。', ok: '清除' })) Suite.act(() => cloudApi('/api/shared/thumbs', undefined, 'DELETE'), '已清除'); }), h('p', { class: 'num', text: sizeGB(d.thumbs) }))];
} });

// ---------- 私有雲側欄 ----------
let cloudGroupList = [];
async function cloudGroups() {
    try { cloudGroupList = await cloudApi('/api/shared/mine'); } catch (_) { return; }
    const box = document.getElementById('cloud-groups');
    box.replaceChildren(...(cloudGroupList.length ? [h('p', { class: 'files-heading', text: '共用資料夾' }), ...cloudGroupList.map((g) => h('button', { type: 'button', class: 'files-nav nas-nav', dataset: { space: g.space }, onclick: () => NASManager.openGroup(g) }, h('span', { class: 'fn-ico', style: 'background:#5E5CE6' }, cloudIcon(CX.open)), h('span', { text: g.name })))] : []));
    NASManager.markNav();
}
async function groupTrash(g) {
    const list = h('div');
    const draw = async () => {
        const rows = await cloudApi(`/api/shared/folders/${g.id}/trash`);
        const act = (stored, forever) => cxBtn(forever ? '永久刪除' : '還原', async () => {
            if (forever && !await axisAsk({ title: `永久刪除「${stored}」？`, message: '刪除後無法復原。', ok: '永久刪除', danger: true })) return;
            try { await cloudApi(`/api/shared/folders/${g.id}/trash`, { stored, forever }); toastText(forever ? '已永久刪除' : '已還原', 'success'); await draw(); NASManager.reload(); } catch (err) { toastText(err.message, 'error'); }
        }, forever ? 'btn-danger' : 'btn-outline');
        list.replaceChildren(...(rows.length ? rows.map((r) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: r.path }), h('small', { text: r.at ? `刪除時間 ${shortTime(r.at)}` : '' })), h('div', { class: 'sx-acts' }, act(r.stored, false), act(r.stored, true)))) : [h('p', { class: 'w-muted', text: '沒有最近刪除的項目' })]));
    };
    try { await draw(); cxDialog(`「${g.name}」的最近刪除`, list).classList.add('wide'); } catch (err) { toastText(err.message, 'error'); }
}
document.addEventListener('view-switched', (e) => { if (e.detail.view === 'cloud') cloudGroups(); });
if (document.getElementById('view-cloud')?.classList.contains('active')) cloudGroups();
