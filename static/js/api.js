// Absolute Axis - API & Auth Module
let authToken = localStorage.getItem('axis_token');
let myRole = localStorage.getItem('axis_role');

// ==================== Toast 通知系統 ====================

/**
 * showToast - 顯示右下角浮現通知
 * @param {string} message - 通知訊息
 * @param {'success'|'error'|'warning'|'info'} type - 通知類型
 */
function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    if (!container) return;

    // 相同訊息還在畫面上就不重複跳出（輪詢失敗時才不會洗版）
    if ([...container.querySelectorAll('.toast')].some((t) => t.dataset.key === `${type}:${message}`)) return;

    const toast = document.createElement('div');
    toast.dataset.key = `${type}:${message}`;
    toast.className = `toast toast-${type}`;

    const icons = { success: '✓', error: '✕', warning: '⚠', info: 'ℹ' };
    toast.innerHTML = `
        <span class="toast-icon">${icons[type] || icons.info}</span>
        <span class="toast-msg">${message}</span>
    `;

    container.appendChild(toast);

    // 觸發進場動畫
    requestAnimationFrame(() => toast.classList.add('toast-visible'));

    // 3 秒後自動移除
    setTimeout(() => {
        toast.classList.remove('toast-visible');
        toast.addEventListener('transitionend', () => toast.remove());
    }, 3000);
}

// ==================== 認證 Fetch Wrapper ====================

async function authFetch(url, opts = {}) {
    if (!opts.headers) opts.headers = {};
    if (authToken) {
        opts.headers['Authorization'] = `Bearer ${authToken}`;
    }

    let r;
    try {
        r = await fetch(url, opts);
    } catch (networkErr) {
        showToast('無法連線至伺服器，請確認網路狀態', 'error');
        throw networkErr;
    }

    if (r.status === 401) {
        localStorage.clear();
        location.reload();
        return r;
    }

    if (r.status === 403) {
        showToast('權限不足，此操作需要更高權限', 'warning');
    }

    if (r.status >= 500) {
        let detail = `伺服器錯誤 [${r.status}]`;
        try {
            const errData = await r.clone().json();
            if (errData.detail) detail = `伺服器錯誤：${errData.detail}`;
        } catch (_) {}
        showToast(detail, 'error');
    }

    return r;
}

// ==================== 登入 / 註冊 / 登出 ====================

let currentAuthMode = 'login';

function toggleAuthMode(mode) {
    currentAuthMode = mode;
    document.getElementById('login-otp-field').hidden = true;
    AuthUI.setMode(mode);
}
window.toggleAuthMode = toggleAuthMode;

async function handleAuthSubmit(event) {
    if (event) event.preventDefault();
    if (AuthUI.isBusy()) return;
    const u = document.getElementById('login-user').value.trim();
    const p = document.getElementById('login-pass').value.trim();
    if (!u || !p) return AuthUI.showError('請填寫帳號密碼', { focusId: u ? 'login-pass' : 'login-user' });

    AuthUI.clearError();
    AuthUI.setBusy(true);
    try {
        if (currentAuthMode === 'login') {
            await doLogin();
        } else {
            await doRegister(u, p);
        }
    } finally {
        AuthUI.setBusy(false);
    }
}
window.handleAuthSubmit = handleAuthSubmit;

async function doRegister(u, p) {
    try {
        const res = await fetch('/api/auth/register', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: u, password: p })
        });

        if (res.ok) {
            const data = await res.json();
            toggleAuthMode('login');
            AuthUI.showMessage(data.message || '註冊成功，請等待管理員審核！', 'success');
            document.getElementById('login-user').value = '';
            document.getElementById('login-pass').value = '';
        } else {
            const errData = await res.json().catch(() => ({}));
            AuthUI.showError(`註冊失敗：${errData.detail || `伺服器回應 ${res.status}`}`, { focusId: 'login-user' });
        }
    } catch (e) {
        console.error(e);
        AuthUI.showError('連不上伺服器，請檢查網路後再試');
    }
}
window.doRegister = doRegister;

async function doLogin() {
    const u = document.getElementById('login-user').value;
    const p = document.getElementById('login-pass').value;
    if (!u || !p) return AuthUI.showError('請填寫帳號密碼');
    const otpField = document.getElementById('login-otp-field'), otp = document.getElementById('login-otp');

    try {
        const res = await fetch('/api/auth/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: u, password: p, otp: otpField.hidden ? '' : otp.value.trim() })
        });

        if (res.ok) {
            const d = await res.json();
            localStorage.setItem('axis_token', d.token);
            localStorage.setItem('axis_role', d.role);
            localStorage.setItem('axis_user', d.username);
            localStorage.setItem('axis_avatar', d.avatar);
            await AuthUI.showWelcome(d.username);
            location.reload();
        } else {
            const errData = await res.json().catch(() => ({}));
            // 401 的 detail 是英文「Unauthorized」，換成看得懂的說明；403／429 沿用伺服器的中文訊息
            if (errData.detail === 'OTP_REQUIRED') {
                const again = !otpField.hidden;
                otpField.hidden = false;
                otp.focus();
                if (again) AuthUI.showError('請輸入驗證碼', { focusId: 'login-otp' });
                else AuthUI.showMessage('請輸入驗證器 App 上的 6 位數', 'info');
            } else if (errData.detail === 'OTP_INVALID') {
                otp.value = '';
                AuthUI.showError('驗證碼不正確或已經用過，請等下一組再試', { focusId: 'login-otp' });
            } else if (res.status === 401) {
                AuthUI.showError('帳號或密碼不正確，請再試一次', { focusId: 'login-pass', invalid: true });
            } else {
                AuthUI.showError(`登入失敗：${errData.detail || `伺服器回應 ${res.status}`}`);
            }
        }
    } catch (e) {
        console.error(e);
        AuthUI.showError('連不上伺服器，請檢查網路後再試');
    }
}
window.doLogin = doLogin;

function doLogout() {
    localStorage.clear();
    location.reload();
}

