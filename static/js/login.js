/**
 * 登入卡的畫面狀態與微動效（送出中、錯誤、成功翻卡、密碼顯示）。
 * 只管呈現；登入／註冊的請求與 token 儲存在 api.js。
 * 動效用瀏覽器原生 Web Animations API，不載入動畫套件；系統設定「減少動態效果」時全部略過。
 */
const AuthUI = (() => {
    const WELCOME_MS = 1100;
    const $ = (id) => document.getElementById(id);
    const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let busy = false;

    async function play(el, keyframes, options) {
        if (!el || !el.animate || reduced()) return;
        try { await el.animate(keyframes, options).finished; } catch (_) { /* 動畫被取消不影響流程 */ }
    }

    function showMessage(text, kind = 'info') {
        const box = $('auth-msg');
        if (!box) return;
        box.textContent = text || '';
        box.dataset.kind = kind;
        box.hidden = !text;
    }

    function markInvalid(on) {
        ['login-user', 'login-pass'].forEach((id) => {
            const input = $(id);
            if (!input) return;
            if (on) input.setAttribute('aria-invalid', 'true');
            else input.removeAttribute('aria-invalid');
        });
    }

    /** 顯示錯誤；focusId 是要讓使用者接著修正的欄位，invalid 表示帳密本身有問題 */
    function showError(text, { focusId = null, invalid = false } = {}) {
        showMessage(text, 'error');
        markInvalid(invalid);
        const field = focusId && $(focusId);
        if (field) field.focus();
        play($('auth-card'),
            [0, -7, 6, -4, 2, 0].map((x) => ({ transform: `translateX(${x}px)` })),
            { duration: 340, easing: 'ease-out' });
    }

    function clearError() {
        markInvalid(false);
        const box = $('auth-msg');
        if (box && box.dataset.kind === 'error') showMessage('');
    }

    function setPasswordVisible(visible) {
        const input = $('login-pass');
        const btn = $('auth-eye');
        if (!input || !btn) return;
        input.type = visible ? 'text' : 'password';
        btn.setAttribute('aria-pressed', String(visible));
        btn.setAttribute('aria-label', visible ? '隱藏密碼' : '顯示密碼');
    }

    function setMode(mode) {
        const login = mode === 'login';
        $('tab-login-btn')?.setAttribute('aria-pressed', String(login));
        $('tab-register-btn')?.setAttribute('aria-pressed', String(!login));
        const tabs = $('auth-tabs');
        if (tabs) tabs.dataset.mode = mode;
        const label = $('auth-action-label');
        if (label) label.textContent = login ? '登入' : '提交註冊申請';
        const forgot = $('auth-forgot');
        if (forgot) forgot.hidden = !login;
        // 讓密碼管理器分得出「填入既有密碼」和「建議新密碼」
        $('login-pass')?.setAttribute('autocomplete', login ? 'current-password' : 'new-password');
        markInvalid(false);
        showMessage(login ? '' : '註冊帳號需經管理員審核核准');
    }

    /** 送出中：按鈕轉圈、欄位鎖定。按鈕不用 disabled，鍵盤焦點才不會掉 */
    function setBusy(on) {
        busy = on;
        const btn = $('auth-action-btn');
        if (btn) {
            btn.setAttribute('aria-disabled', String(on));
            btn.classList.toggle('is-busy', on);
        }
        $('auth-form')?.setAttribute('aria-busy', String(on));
        ['login-user', 'login-pass'].forEach((id) => { const i = $(id); if (i) i.readOnly = on; });
        ['tab-login-btn', 'tab-register-btn'].forEach((id) => { const b = $(id); if (b) b.disabled = on; });
        const status = $('auth-status');
        if (status) status.textContent = on ? '處理中，請稍候' : '';
    }

    /** 登入成功：翻到歡迎面，停留片刻後由呼叫端接續原本的流程 */
    async function showWelcome(username) {
        const card = $('auth-card');
        const front = $('auth-form');
        const back = $('auth-welcome');
        if (!card || !front || !back) return;
        setPasswordVisible(false);
        const flip = (from, to, easing) => play(card,
            [{ transform: `perspective(1200px) rotateY(${from}deg)` }, { transform: `perspective(1200px) rotateY(${to}deg)` }],
            { duration: 230, easing });
        await flip(0, 90, 'ease-in');
        card.style.minHeight = `${card.offsetHeight}px`;
        front.hidden = true;
        back.hidden = false;
        $('auth-welcome-name').textContent = username || '';
        back.focus();
        await flip(-90, 0, 'ease-out');
        await new Promise((done) => setTimeout(done, WELCOME_MS));
    }

    function init() {
        // 已登入的人重新整理時，不要先閃一下登入卡（boot() 之後也會做同一件事）
        const overlay = $('login-overlay');
        if (overlay && localStorage.getItem('axis_token')) overlay.style.display = 'none';

        $('auth-eye')?.addEventListener('click', () => {
            setPasswordVisible($('login-pass').type === 'password');
        });
        ['login-user', 'login-pass'].forEach((id) => $(id)?.addEventListener('input', clearError));
        // 後端沒有自助重設密碼，只有管理員能改：直接說明該怎麼做
        $('auth-forgot')?.addEventListener('click', () => {
            markInvalid(false);
            showMessage('密碼要由管理員重設。請聯絡管理員，並告訴對方你的帳號名稱；管理員可以在「帳號管理」替你設定新密碼。');
        });
    }
    init();

    return { setMode, setBusy, isBusy: () => busy, showMessage, showError, clearError, showWelcome };
})();
window.AuthUI = AuthUI;
