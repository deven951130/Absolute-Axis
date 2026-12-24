/** Absolute Axis - 登入兩步驟驗證（設定頁）與 NAS 管理的「安全」分頁。 */
const TwoStep = {
    async open() {
        let s;
        try { s = await cloudApi('/api/security/2fa'); } catch (err) { return toastText(err.message, 'error'); }
        if (s.enabled) return this.disable(s);
        if (!s.allowed) return toastText('管理員還沒有開放這個功能', 'warning');
        if (!s.ready) return toastText('伺服器要先設定固定的 AXIS_JWT_SECRET 才能開啟', 'warning');
        const pw = sxInput('', { type: 'password', autocomplete: 'current-password', required: true });
        this.form('開啟兩步驟驗證', [h('p', { class: 'w-muted', text: '之後登入除了密碼，還要輸入手機驗證器 App（Google Authenticator、Microsoft Authenticator 等）的 6 位數。' }), cxField('目前的密碼', pw)], '下一步', async () => this.scan(await cloudApi('/api/security/2fa/setup', { password: pw.value })));
    },
    /** 送出成功就關掉這個視窗，再執行 submit 回傳的下一步 */
    form(title, body, ok, submit) {
        const msg = h('p', { class: 'vt-note', role: 'alert' }), btn = h('button', { type: 'submit', class: 'btn btn-primary', text: ok });
        const dlg = cxDialog(title, h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            btn.disabled = true;
            try { const next = await submit(); dlg.close(); next?.(); } catch (err) { msg.textContent = err.message; } finally { btn.disabled = false; }
        } }, ...body, msg, btn));
        return dlg;
    },
    scan(d) {
        return () => {
            const code = sxInput('', { inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '7', required: true });
            this.form('掃描 QR 碼', [h('img', { class: 'ts-qr', src: d.qr, alt: '兩步驟驗證 QR 碼' }), h('details', {}, h('summary', { text: '不能掃描？手動輸入金鑰' }), h('p', { class: 'num ts-key', text: d.secret.match(/.{1,4}/g).join(' ') })), cxField('App 上顯示的 6 位數', code)], '開啟', async () => {
                const { recovery } = await cloudApi('/api/security/2fa/enable', { sealed: d.sealed, code: code.value });
                return () => this.codes(recovery);
            });
        };
    },
    codes(list) {
        const text = list.join('\n');
        cxDialog('復原碼（只顯示這一次）', h('div', { class: 'cx-usage' }, h('p', { text: '兩步驟驗證已開啟。手機遺失時，用下面任一組代替 6 位數登入，每組只能用一次。請存在手機以外的地方。' }), h('pre', { class: 'sx-log', text })), cxBtn('複製', () => copyText(text, '已複製'), 'btn-primary'));
    },
    disable(s) {
        const pw = sxInput('', { type: 'password', autocomplete: 'current-password', required: true }), code = sxInput('', { autocomplete: 'one-time-code', maxlength: '40', required: true });
        this.form('兩步驟驗證已開啟', [h('p', { class: 'w-muted', text: `還有 ${s.recovery_left} 組復原碼。要換手機或重新產生復原碼，請先關閉再重新開啟。` }), cxField('目前的密碼', pw), cxField('驗證碼或復原碼', code)], '關閉兩步驟驗證', async () => { await cloudApi('/api/security/2fa/disable', { password: pw.value, code: code.value }); toastText('已關閉兩步驟驗證', 'success'); });
    },
};

nasTab({ key: 'security', label: '安全', feature: NAS_ADMIN, async load() {
    const d = await cloudApi('/api/security/overview');
    const limit = sxInput(d.guard.limit, { type: 'number', min: '20', max: '100000' });
    limit.setAttribute('aria-label', '檔案數上限');
    const save = (enabled) => Suite.act(() => cloudApi('/api/security/guard', { enabled, limit: Number(limit.value) }), '已儲存');
    const isAdmin = (u) => u.role === 'Administrator';
    const weak = d.users.filter((u) => isAdmin(u) && !u.twofactor);
    return [sxCard('寫入鎖定', d.locks.length ? sxPill(`${d.locks.length} 個帳號被鎖`, 'bad') : sxPill(d.read_only ? '唯讀模式' : '正常', d.read_only ? 'warn' : 'ok'),
        ...d.locks.map((l) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: l.username }), h('small', { text: `${new Date(l.at * 1000).toLocaleString('zh-TW', { hour12: false })} · ${l.reason}` })), h('div', { class: 'sx-acts' }, cxBtn('解除', async () => { if (await axisAsk({ title: `解除「${l.username}」的鎖定？`, message: '請先確認變更是本人做的。如果是勒索軟體，先把那台電腦斷網，再從快照或版本還原。', ok: '解除' })) Suite.act(() => cloudApi('/api/security/unlock', { username: l.username }), '已解除'); })))),
        h('div', { class: 'sx-line' }, h('span', {}, '唯讀模式', h('small', { text: '所有人（包含管理員）都不能新增、修改或刪除私有雲檔案' })), sxSwitch('唯讀模式', d.read_only, (on) => Suite.act(() => cloudApi('/api/security/read-only', { on }), on ? '已改成唯讀' : '已恢復寫入'))),
        h('p', { class: 'w-muted', text: '有鎖定時，快照與最近刪除不會自動清除。' })),
    sxCard('勒索偵測', null, h('div', { class: 'sx-line' }, h('span', {}, '自動鎖定', h('small', { text: '5 分鐘內變更太多檔案，或 20 個檔案疑似被加密時，暫停那個帳號的寫入' })), sxSwitch('自動鎖定', d.guard.enabled, save)),
        h('div', { class: 'sx-line' }, h('span', {}, '檔案數上限', h('small', { text: '5 分鐘內刪除、覆蓋或改名的檔案數' })), h('span', { class: 'sx-acts' }, limit, cxBtn('儲存', () => save(d.guard.enabled)))),
        h('p', { class: 'w-muted', text: '只看得到經過網站與 WebDAV 的變更；SMB、NFS 直接改硬碟的看不到，請靠快照與異地備份。' })),
    sxCard('登入兩步驟驗證', cxBtn('設定我的', () => TwoStep.open()), weak.length ? h('p', { class: 'vt-note', text: `還沒開啟的管理員：${weak.map((u) => u.username).join('、')}` }) : null,
        sxTable(['帳號', '身分', '狀態', ''], d.users.map((u) => [u.username, isAdmin(u) ? '管理員' : '會員', sxPill(u.twofactor ? '已開啟' : '未開啟', u.twofactor ? 'ok' : 'info'),
            u.twofactor && u.username !== localStorage.getItem('axis_user') ? cxBtn('重設', async () => { if (await axisAsk({ title: `重設「${u.username}」的兩步驟驗證？`, message: '重設後只要密碼就能登入。請先確認是本人提出的。', ok: '重設', danger: true })) Suite.act(() => cloudApi('/api/security/2fa/reset', { username: u.username }), '已重設'); }, 'btn-danger') : ''])))];
} });
window.TwoStep = TwoStep;
