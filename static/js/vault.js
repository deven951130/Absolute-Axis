/**
 * Absolute Axis - 密碼庫（/vault）：帳號密碼、加密筆記、兩步驟驗證碼。
 * 主密碼 → PBKDF2-SHA256（60 萬次）→ AES-256-GCM，全部在瀏覽器做；伺服器只收到密文。
 * 解開的內容只留在記憶體：5 分鐘沒動作、重新整理或關掉分頁就上鎖。主密碼忘了沒有人救得回來。
 */
const Vault = {
    ITER: 600000, IDLE: 5 * 60 * 1000, AAD: new TextEncoder().encode('axis-vault-v1'),
    key: null, items: [], meta: null, find: '',

    b64: (buf) => { let s = ''; for (const b of new Uint8Array(buf)) s += String.fromCharCode(b); return btoa(s); },
    raw: (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0)),
    async derive(password, salt, iterations) {
        const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(password.normalize('NFKC')), 'PBKDF2', false, ['deriveKey']);
        return crypto.subtle.deriveKey({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations }, base, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    },
    async seal(key, items) {
        const iv = crypto.getRandomValues(new Uint8Array(12));   // 每次儲存都換新的
        const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: this.AAD }, key, new TextEncoder().encode(JSON.stringify({ v: 1, items })));
        return { iv: this.b64(iv), ct: this.b64(ct) };
    },
    async unlock(password) {
        const d = await cloudApi('/api/vault');
        const key = await this.derive(password, this.raw(d.salt), d.iterations);
        let text;
        try { text = new TextDecoder().decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: this.raw(d.iv), additionalData: this.AAD }, key, this.raw(d.ct))); } catch (_) { throw new Error('主密碼不正確'); }
        Object.assign(this, { key, items: JSON.parse(text).items, meta: { version: d.version, salt: d.salt, iterations: d.iterations } });
        this.touch();
    },
    /** 建立新的密碼庫，或換主密碼 */
    async setMaster(password, items, version) {
        const salt = crypto.getRandomValues(new Uint8Array(16));
        const key = await this.derive(password, salt, this.ITER);
        const meta = { salt: this.b64(salt), iterations: this.ITER };
        const r = await cloudApi('/api/vault', { base_version: version, ...meta, ...await this.seal(key, items), rekey: version > 0 }, 'PUT');
        Object.assign(this, { key, items, meta: { ...meta, version: r.version } });
        this.touch();
    },
    /** 伺服器收下後才換掉畫面上的資料；失敗時原本的內容不變 */
    async save(items) {
        const { version, salt, iterations } = this.meta;
        const r = await cloudApi('/api/vault', { base_version: version, salt, iterations, ...await this.seal(this.key, items) }, 'PUT');
        this.items = items;
        this.meta.version = r.version;
    },
    touch() { clearTimeout(this.timer); if (this.key) this.timer = setTimeout(() => this.lock('太久沒有動作，已自動上鎖'), this.IDLE); },
    lock(msg) {
        Object.assign(this, { key: null, items: [], meta: null, find: '' });
        clearTimeout(this.timer);
        document.querySelectorAll('dialog.vault-dialog').forEach((d) => d.close());
        if (msg) toastText(msg, 'info');
        if (Suite.current?.page === 'vault') Suite.reload();
    },

    /** 兩步驟驗證碼（RFC 6238）：接受 Base32 金鑰或 otpauth:// 網址 */
    parseTotp(input) {
        let secret = input.trim(), digits = 6, period = 30, algo = 'SHA1';
        if (/^otpauth:/i.test(secret)) {
            const u = new URL(secret);
            if (!/^otpauth:\/\/totp\//i.test(secret)) throw new Error('只支援時間型（TOTP）驗證碼');
            secret = u.searchParams.get('secret') || '';
            digits = Number(u.searchParams.get('digits')) || 6;
            period = Number(u.searchParams.get('period')) || 30;
            algo = (u.searchParams.get('algorithm') || 'SHA1').toUpperCase();
        }
        secret = secret.replace(/[\s-]/g, '').replace(/=+$/, '').toUpperCase();
        if (!/^[A-Z2-7]{8,}$/.test(secret) || ![6, 7, 8].includes(digits) || period < 5 || !['SHA1', 'SHA256', 'SHA512'].includes(algo)) throw new Error('驗證碼金鑰格式不正確');
        return { secret, digits, period, algo };
    },
    async totp({ secret, digits, period, algo }, now = Date.now()) {
        const out = [];
        let bits = 0, val = 0;
        for (const c of secret) { val = (val << 5) | 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c); bits += 5; if (bits >= 8) { bits -= 8; out.push((val >>> bits) & 255); val &= (1 << bits) - 1; } }
        const msg = new DataView(new ArrayBuffer(8));
        msg.setBigUint64(0, BigInt(Math.floor(now / 1000 / period)));
        const key = await crypto.subtle.importKey('raw', new Uint8Array(out), { name: 'HMAC', hash: algo.replace('SHA', 'SHA-') }, false, ['sign']);
        const mac = new DataView(await crypto.subtle.sign('HMAC', key, msg.buffer));
        const at = mac.getUint8(mac.byteLength - 1) & 15;
        return String((mac.getUint32(at) & 0x7fffffff) % 10 ** digits).padStart(digits, '0');
    },
    generate(length = 20, symbols = true) {
        const sets = ['ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnpqrstuvwxyz', '23456789', ...(symbols ? ['!@#$%^&*-_=+?'] : [])];
        const all = sets.join('');
        const pick = (s) => { const max = 256 - 256 % s.length, b = new Uint8Array(1); do crypto.getRandomValues(b); while (b[0] >= max); return s[b[0] % s.length]; };
        for (;;) { const p = Array.from({ length }, () => pick(all)).join(''); if (sets.every((s) => [...p].some((c) => s.includes(c)))) return p; }
    },
    async copy(text, what) {
        try { await navigator.clipboard.writeText(text); } catch (_) { return toastText('瀏覽器不允許複製，請手動選取', 'error'); }
        toastText(`已複製${what}，30 秒後清掉剪貼簿`, 'success');
        clearTimeout(this.clip);
        this.clip = setTimeout(() => navigator.clipboard.writeText('').catch(() => {}), 30000);
    },

    // ---------- 畫面 ----------
    secretInput(attrs) {
        const i = sxInput('', { type: 'password', spellcheck: 'false', autocapitalize: 'off', ...attrs });
        const eye = cxBtn('顯示', () => i.reveal(i.type === 'password'));
        i.reveal = (show) => { i.type = show ? 'text' : 'password'; eye.textContent = show ? '隱藏' : '顯示'; };
        return [i, h('span', { class: 'vt-pass' }, i, eye)];
    },
    async gate() {
        if (!window.crypto?.subtle) return [axisState('error', '這個連線不能使用密碼庫', '瀏覽器只在加密連線（https）提供加密功能，請改用正式網址開啟。')];
        const d = await cloudApi('/api/vault');
        const fresh = !d.version;
        const [pw, box] = this.secretInput({ required: true, autocomplete: fresh ? 'new-password' : 'current-password', minlength: fresh ? '10' : null });
        const [pw2, box2] = this.secretInput({ required: fresh, autocomplete: 'new-password' });
        const note = h('p', { class: 'vt-note', role: 'alert' });
        const go = h('button', { type: 'submit', class: 'btn btn-primary', text: fresh ? '建立密碼庫' : '解鎖' });
        setTimeout(() => pw.focus(), 50);
        return [sxCard(fresh ? '建立密碼庫' : '解鎖密碼庫', null, h('form', { class: 'cd-form vt-gate', onsubmit: async (e) => {
            e.preventDefault();
            if (fresh && pw.value !== pw2.value) { note.textContent = '兩次輸入的主密碼不一樣'; return; }
            go.disabled = true;
            note.textContent = fresh ? '正在建立…' : '正在解鎖…';
            try { await (fresh ? this.setMaster(pw.value, [], 0) : this.unlock(pw.value)); pw.value = pw2.value = ''; Suite.reload(); } catch (err) { note.textContent = err.message; go.disabled = false; pw.select(); }
        } }, h('p', { class: 'w-muted', text: fresh ? '主密碼至少 10 個字，建議用幾個不相關的詞組成。伺服器不會收到它，忘記就無法復原，請另外抄下來保管。' : '內容在瀏覽器裡解密，伺服器只存加密後的資料。' }),
        cxField('主密碼', box), fresh ? cxField('再輸入一次', box2) : null, go, note,
        fresh ? null : cxBtn('忘記主密碼…', () => {
            // 清空無法復原：除了輸入固定文字，還要再確認網站密碼（開了兩步驟驗證再加驗證碼）
            const word = sxInput('', { required: true, placeholder: '清空密碼庫', autocomplete: 'off' });
            const site = sxInput('', { type: 'password', required: true, autocomplete: 'current-password' });
            const otp = sxInput('', { autocomplete: 'one-time-code', maxlength: '40', placeholder: '沒開兩步驟驗證就留空' });
            const msg = h('p', { class: 'vt-note', role: 'alert' });
            const dlg = cxDialog('清空密碼庫？', h('form', { class: 'cd-form', onsubmit: async (e) => {
                e.preventDefault();
                try {
                    await cloudApi('/api/vault/reset', { confirm: word.value.trim(), password: site.value, code: otp.value.trim() });
                    dlg.close();
                    toastText('已清空密碼庫', 'success');
                    await Suite.reload();
                } catch (err) { msg.textContent = err.message; }
            } }, h('p', { class: 'w-muted', text: '忘記主密碼就無法解開，只能清空重來。所有帳密、筆記與驗證碼都會永久刪除。確定的話請輸入「清空密碼庫」，並輸入網站的登入密碼。' }),
            cxField('輸入「清空密碼庫」', word), cxField('網站密碼', site), cxField('驗證碼或復原碼', otp), msg, h('button', { type: 'submit', class: 'btn btn-danger-solid', text: '永久清空' })));
        })))];
    },
    bar(kind, label) {
        const q = sxInput(this.find, { type: 'search', placeholder: '搜尋', 'aria-label': '搜尋密碼庫' });
        q.oninput = () => { this.find = q.value; document.querySelectorAll('[data-find]').forEach((e) => { e.hidden = !e.dataset.find.includes(q.value.toLowerCase()); }); };
        setTimeout(() => q.oninput(), 0);
        return h('div', { class: 'sx-toolbar' }, q, cxBtn(`＋ ${label}`, () => this.edit({ type: kind }), 'btn-primary'), cxBtn('換主密碼', () => this.rekey()), cxBtn('上鎖', () => this.lock()));
    },
    row(it, sub, ...acts) { return h('div', { class: 'cd-item', dataset: { find: `${it.title} ${it.username || ''} ${it.url || ''}`.toLowerCase() } }, h('div', {}, h('b', { text: it.title }), sub), h('div', { class: 'sx-acts' }, ...acts.filter(Boolean), cxBtn('編輯', () => this.edit(it)))); },
    list(kind) { return this.items.filter((i) => i.type === kind).sort((a, b) => a.title.localeCompare(b.title, 'zh-Hant')); },

    edit(it) {
        const note = it.type === 'note';
        const f = { title: sxInput(it.title, { required: true, maxlength: '120' }), username: sxInput(it.username, { autocomplete: 'off', maxlength: '300' }), url: sxInput(it.url, { placeholder: 'https://', maxlength: '1000' }), totp: sxInput(it.totp, { autocomplete: 'off', spellcheck: 'false', placeholder: '網站給的金鑰，或 otpauth:// 網址' }) };
        const [pw, box] = this.secretInput({ autocomplete: 'off', maxlength: '500' });
        pw.value = it.password || '';
        box.append(cxBtn('產生', () => { pw.value = this.generate(); pw.reveal(true); }));
        const text = h('textarea', { class: 't-input', rows: note ? '12' : '3', maxlength: '50000' });
        text.value = it.note || '';
        const msg = h('p', { class: 'vt-note', role: 'alert' });
        const store = async (items, done) => { try { await this.save(items); dlg.close(); toastText(done, 'success'); Suite.reload(); } catch (err) { msg.textContent = err.message; } };
        const dlg = cxDialog(it.id ? '編輯' : note ? '新增筆記' : '新增帳密', h('form', { class: 'cd-form', onsubmit: (e) => {
            e.preventDefault();
            try { if (f.totp.value.trim()) this.parseTotp(f.totp.value); } catch (err) { msg.textContent = err.message; return; }
            const one = { id: it.id || crypto.randomUUID(), type: it.type, title: f.title.value.trim(), note: text.value, updated: new Date().toISOString() };
            if (!note) Object.assign(one, { username: f.username.value.trim(), password: pw.value, url: f.url.value.trim(), totp: f.totp.value.trim() });
            store([...this.items.filter((x) => x.id !== one.id), one], '已加密儲存');
        } }, cxField('名稱', f.title), ...(note ? [] : [cxField('帳號', f.username), cxField('密碼', box), cxField('網址', f.url), cxField('兩步驟驗證金鑰', f.totp)]), cxField(note ? '內容' : '備註', text), msg,
        h('div', { class: 'sx-acts' }, h('button', { type: 'submit', class: 'btn btn-sm btn-primary', text: '儲存' }), it.id ? cxBtn('刪除', async () => { if (await axisAsk({ title: `刪除「${it.title}」？`, message: '刪除後無法復原。', ok: '刪除', danger: true })) store(this.items.filter((x) => x.id !== it.id), '已刪除'); }, 'btn-danger') : null)));
        dlg.classList.add('vault-dialog');
    },
    rekey() {
        const [old, b0] = this.secretInput({ required: true, autocomplete: 'current-password' });
        const [pw, b1] = this.secretInput({ required: true, minlength: '10', autocomplete: 'new-password' });
        const [pw2, b2] = this.secretInput({ required: true, autocomplete: 'new-password' });
        const msg = h('p', { class: 'vt-note', role: 'alert' });
        const dlg = cxDialog('換主密碼', h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            if (pw.value !== pw2.value) { msg.textContent = '兩次輸入的新主密碼不一樣'; return; }
            msg.textContent = '處理中…';
            try { await this.unlock(old.value); await this.setMaster(pw.value, this.items, this.meta.version); dlg.close(); toastText('已換主密碼', 'success'); Suite.reload(); } catch (err) { msg.textContent = err.message; }
        } }, cxField('目前的主密碼', b0), cxField('新的主密碼（至少 10 個字）', b1), cxField('再輸入一次', b2), h('button', { type: 'submit', class: 'btn btn-primary', text: '換主密碼' }), msg));
        dlg.classList.add('vault-dialog');
    },
};
['pointerdown', 'keydown'].forEach((e) => document.addEventListener(e, () => Vault.touch(), { passive: true }));

Suite.add('vault', { key: 'logins', label: '帳號密碼', feature: 'vault', async load() {
    if (!Vault.key) return Vault.gate();
    const list = Vault.list('login');
    const safe = (u) => /^https?:\/\//i.test(u || '');
    return [Vault.bar('login', '新增帳密'), sxCard(`帳號密碼（${list.length}）`, null, ...(list.length ? list.map((i) => Vault.row(i, h('small', { text: [i.username, i.url].filter(Boolean).join(' · ') }),
        i.username && cxBtn('複製帳號', () => Vault.copy(i.username, '帳號')), i.password && cxBtn('複製密碼', () => Vault.copy(i.password, '密碼')), safe(i.url) && h('a', { class: 'btn btn-sm btn-outline', href: i.url, target: '_blank', rel: 'noopener noreferrer', text: '開啟' })))
        : [h('p', { class: 'w-muted', text: '還沒有帳密。' })]))];
} });
Suite.add('vault', { key: 'notes', label: '加密筆記', feature: 'vault', async load() {
    if (!Vault.key) return Vault.gate();
    const list = Vault.list('note');
    return [Vault.bar('note', '新增筆記'), sxCard(`加密筆記（${list.length}）`, null, ...(list.length ? list.map((i) => Vault.row(i, h('small', { text: `${i.note.length} 字 · ${shortTime(i.updated)}` }))) : [h('p', { class: 'w-muted', text: '還沒有筆記。' })]))];
} });
Suite.add('vault', { key: 'codes', label: '驗證碼', feature: 'vault', async load() {
    if (!Vault.key) return Vault.gate();
    const list = Vault.list('login').filter((i) => i.totp);
    const rows = list.map((i) => { const code = h('b', { class: 'vt-code num' }), left = h('small'); return { t: Vault.parseTotp(i.totp), code, left, el: Vault.row(i, h('small', { text: i.username || '' }), code, left, cxBtn('複製', () => Vault.copy(code.textContent.replace(' ', ''), '驗證碼'))) }; });
    const tick = async () => {
        for (const r of rows) {
            const c = await Vault.totp(r.t);
            r.code.textContent = `${c.slice(0, c.length / 2)} ${c.slice(c.length / 2)}`;
            r.left.textContent = `${r.t.period - Math.floor(Date.now() / 1000) % r.t.period} 秒`;
        }
    };
    await tick();
    clearInterval(this.clock);
    if (rows.length) this.clock = setInterval(() => { if (Vault.key && rows[0].el.isConnected) tick(); else clearInterval(this.clock); }, 1000);
    return [Vault.bar('login', '新增帳密'), sxCard('兩步驟驗證碼', null, ...(rows.length ? rows.map((r) => r.el) : [h('p', { class: 'w-muted', text: '在帳密裡填「兩步驟驗證金鑰」，這裡就會產生驗證碼。' })]),
        h('p', { class: 'w-muted', text: '密碼和驗證碼放在一起比較方便，但主密碼外洩時兩道鎖會一起失守。重要帳號建議把驗證碼放在手機。' }))];
} });
window.Vault = Vault;
