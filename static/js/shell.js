/**
 * Absolute Axis - 外殼的第一眼：日期時鐘、標題、頭像、選單項目。
 * 緊接在 <main> 後面執行，不等各頁面元件與 API，重新整理時不會閃過空白、破圖或別頁的標題。
 */
window.axisGreeting = () => {
    const hour = new Date().getHours();
    const word = hour < 5 ? '夜深了' : hour < 11 ? '早安' : hour < 14 ? '午安' : hour < 18 ? '下午好' : '晚上好';
    const user = localStorage.getItem('axis_user');
    return user ? `${word}，${user}` : word;
};

/** 依功能開放清單顯示選單；真正的權限在後端每支 API 檢查 */
const AXIS_PAGES = { media: ['photos', 'videos', 'downloads'], vault: ['vault'], home: ['home_board'] };
window.axisCan = (feature) => localStorage.getItem('axis_role') === 'Administrator' || JSON.parse(localStorage.getItem('axis-features') || '[]').includes(feature);
window.axisShowPages = () => Object.entries(AXIS_PAGES).forEach(([page, features]) => { document.getElementById(`nav-${page}`).style.display = features.some(window.axisCan) ? 'block' : 'none'; });

/** 頭像：載到才顯示，載不到就留著名字的第一個字 */
window.axisAvatar = () => {
    const user = localStorage.getItem('axis_user') || '';
    const saved = (localStorage.getItem('axis_avatar') || '').trim();
    const url = saved || `https://api.dicebear.com/7.x/avataaars/svg?seed=${user}`;
    const letter = document.getElementById('avatar-letter');
    if (letter) letter.textContent = (user.trim()[0] || 'A').toUpperCase();
    ['top-avatar', 'pop-avatar'].forEach((id) => {
        const img = document.getElementById(id);
        if (!img || img.getAttribute('src') === url) return;
        img.hidden = true;
        img.onload = () => { img.hidden = false; };
        img.onerror = () => { img.hidden = true; };
        img.src = url;
    });
};

(() => {
    const now = new Date();
    document.getElementById('clock').textContent = now.toLocaleTimeString('en-GB');
    document.getElementById('today-date').textContent = now.toLocaleDateString('zh-TW', { month: 'long', day: 'numeric', weekday: 'long' });
    if (!localStorage.getItem('axis_token')) return;
    window.axisAvatar();
    window.axisShowPages();
    if (localStorage.getItem('axis_role') === 'Administrator') {
        ['nav-admin', 'nav-goals', 'nav-ai', 'nav-ops'].forEach((id) => { document.getElementById(id).style.display = 'block'; });
    }
    ['gigs', 'opensource', 'multiverse'].forEach((name) => {
        if (localStorage.getItem(`axis-feature-${name}`) === 'false') document.getElementById(`nav-${name}`).style.display = 'none';
    });
    // 對不到、或沒有權限的網址，app.js 會帶到總覽，這裡就先顯示總覽
    const link = [...document.querySelectorAll('.nav-menu a')].find((a) => a.pathname === location.pathname && a.parentElement.style.display !== 'none')
        || document.querySelector('#nav-dashboard a');
    document.querySelectorAll('.nav-item').forEach((li) => li.classList.toggle('active', li === link.parentElement));
    document.getElementById('page-title-text').textContent = link.dataset.view === 'dashboard' ? window.axisGreeting() : link.dataset.title;
})();
