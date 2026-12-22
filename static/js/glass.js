/**
 * Absolute Axis - 玻璃介面的小功能（版面：Claude Design「Absolute Axis 版面重設計」）
 * - 頂部日期、總覽頁的問候標題
 * - 側邊欄搜尋（過濾功能選單）
 * - 側邊欄底部的帳號名稱
 * - 主題切換鈕的說明文字
 * 所有使用者資料都用 textContent 顯示。
 */

// 太陽／月亮圖示寫在 index.html，由 CSS 依主題顯示；這裡只更新說明文字與瀏覽器外框顏色
window.updateThemeIcon = function () {
    const light = document.body.classList.contains('light-mode');
    document.querySelectorAll('#theme-toggle, #login-theme').forEach((btn) =>
        btn.setAttribute('aria-label', light ? '切換成夜版（深色）' : '切換成晝版（淺色）'));
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', light ? '#F6EBDD' : '#0B1E3A');
};

function _glassToday() {
    const el = document.getElementById('today-date');
    if (el) el.textContent = new Date().toLocaleDateString('zh-TW', { month: 'long', day: 'numeric', weekday: 'long' });
}

function _glassApplyTitle(view) {
    if (view !== 'dashboard') return;
    const t = document.getElementById('page-title-text');
    if (t) t.textContent = window.axisGreeting();
}

function _glassProfile() {
    const user = localStorage.getItem('axis_user') || '訪客';
    const role = localStorage.getItem('axis_role');
    const name = document.getElementById('side-user-name');
    const roleEl = document.getElementById('side-user-role');
    const av = document.getElementById('side-avatar');
    if (name) name.textContent = user;
    if (roleEl) roleEl.textContent = role === 'Administrator' || role === 'admin' ? '管理員' : '會員';
    if (av) av.textContent = (user.trim()[0] || 'A').toUpperCase();
}

// 側邊欄搜尋：只過濾「看得到」的功能（被停用或無權限的項目本來就隱藏）
window.filterNav = function (q) {
    const needle = String(q || '').trim().toLowerCase();
    document.querySelectorAll('.sidebar .nav-item').forEach((li) => {
        const label = (li.textContent || '').toLowerCase();
        li.classList.toggle('nav-filtered', needle !== '' && !label.includes(needle));
    });
    document.querySelectorAll('.sidebar .nav-heading').forEach((h) => h.classList.toggle('nav-filtered', needle !== ''));
};

// 手機底部分頁列（index.html #tabbar）：高亮目前頁面；不在四個分頁裡的頁面算「更多」
const _GLASS_TABS = ['dashboard', 'smart', 'virtual', 'cloud'];
function _glassTabbar(view) {
    const target = _GLASS_TABS.includes(view) ? view : 'more';
    document.querySelectorAll('#tabbar .tab').forEach((t) => {
        if (t.dataset.view === target) t.setAttribute('aria-current', 'page');
        else t.removeAttribute('aria-current');
    });
}

document.addEventListener('view-switched', (e) => {
    const view = e.detail && e.detail.view;
    _glassApplyTitle(view);
    _glassTabbar(view);
});

document.addEventListener('DOMContentLoaded', () => {
    _glassToday();
    _glassProfile();
    window.updateThemeIcon();
    _glassTabbar(document.querySelector('.nav-item.active a')?.dataset.view);
    setInterval(_glassToday, 60000);
});
