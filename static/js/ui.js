// Absolute Axis - UI & Navigation Module
const THEMES = ['default', 'gold', 'pink', 'green', 'red', 'purple'];

function toggleTheme() {
    document.body.classList.toggle('light-mode');
    const isLight = document.body.classList.contains('light-mode');
    document.documentElement.dataset.theme = isLight ? 'day' : 'night';  // axis-theme.css
    localStorage.setItem('axis-bg-mode', isLight ? 'light' : 'dark');
    updateThemeIcon();
}

function setTheme(theme) {
    THEMES.forEach(t => document.body.classList.remove('theme-' + t));
    document.body.classList.add('theme-' + theme);
    localStorage.setItem('axis-accent-theme', theme);
}

const ROUTE_MAP = {
    '/main': 'dashboard',
    '/virtual': 'virtual',
    '/virtal': 'virtual',  // 舊網址拼錯；伺服器會轉址，這裡接住瀏覽器的上一頁紀錄
    '/iot': 'smart',
    '/axcloud': 'cloud',
    '/nas': 'nas-mgnt',
    '/axai': 'assistant',
    '/livedata': 'metrics',
    '/system': 'settings',
    '/idmanage': 'admin',
    '/multiverse': 'multiverse',
    '/login': 'login',
    '/gigs': 'gigs',
    '/code-share': 'opensource',
    '/feedback-hub': 'feedback',
    '/goals': 'goals',
    '/ops': 'ops',
    '/media': 'media',
    '/vault': 'vault',
    '/home': 'home'
};

const VIEW_TO_ROUTE = {
    'dashboard': '/main',
    'virtual': '/virtual',
    'smart': '/iot',
    'cloud': '/axcloud',
    'nas-mgnt': '/nas',
    'ai': '/axai',
    'assistant': '/axai',
    'placeholder': '/axai',
    'metrics': '/livedata',
    'settings': '/system',
    'admin': '/idmanage',
    'multiverse': '/multiverse',
    'login': '/login',
    'gigs': '/gigs',
    'opensource': '/code-share',
    'feedback': '/feedback-hub',
    'goals': '/goals',
    'ops': '/ops',
    'media': '/media',
    'vault': '/vault',
    'home': '/home'
};

// 暴露至全域供外部存取
window.ROUTE_MAP = ROUTE_MAP;
window.VIEW_TO_ROUTE = VIEW_TO_ROUTE;

function switchView(v, pushHistory = true) {
    // 同步側邊欄功能顯示與設定頁面勾選狀態
    if (typeof updateFeaturesUI === 'function') updateFeaturesUI();

    const token = localStorage.getItem('axis_token');
    
    // 檢查功能模組是否啟用
    const gigsEnabled = localStorage.getItem('axis-feature-gigs') !== 'false';
    const opensourceEnabled = localStorage.getItem('axis-feature-opensource') !== 'false';
    const multiverseEnabled = localStorage.getItem('axis-feature-multiverse') !== 'false';

    const originalV = v;
    if (v === 'gigs' && !gigsEnabled) v = 'dashboard';
    if (v === 'opensource' && !opensourceEnabled) v = 'dashboard';
    if (v === 'multiverse' && !multiverseEnabled) v = 'dashboard';

    // 若功能被攔截，強制更新網址列
    if (v !== originalV) {
        pushHistory = true;
    }

    // 已登入狀態下訪問登入路徑，自動重導向至後台主頁
    if (token && v === 'login') {
        v = 'dashboard';
    }

    // 前端 Route Guard 強化，限制未登入存取所有後台視圖
    if (!token && v !== 'login') {
        console.warn(`Unauthorized attempt to view: ${v}. Redirecting to login.`);
        v = 'login';
    }

    if (pushHistory) {
        const route = VIEW_TO_ROUTE[v];
        if (route && window.location.pathname !== route) {
            history.pushState(null, '', route);
        }
    }

    // 處理 login 虛擬視圖的底層轉換與彈窗開啟
    if (v === 'login') {
        v = 'dashboard';
        setTimeout(() => {
            if (typeof showLoginOverlay === 'function') showLoginOverlay(false);
        }, 100);
    }

    // 核心助手：舊的 'ai' 視圖名稱（/axai）對應到 assistant 視圖
    if (v === 'ai') v = 'assistant';

    // 獨立前台頁面樣式控制（未登入或正在登入視圖時隱藏側邊欄及 Header）
    if (!token || v === 'login') {
        document.body.classList.add('full-screen-view');
    } else {
        document.body.classList.remove('full-screen-view');
    }
    
    // 如果已經在該視圖且已載入完成，則跳過重複載入（除非是手動重新啟動）
    const currentActiveView = document.querySelector('.view-section.active');
    if (currentActiveView && currentActiveView.id === 'view-' + v && v !== 'dashboard') {
        console.log(`Already in view: ${v}, skipping redundant switch.`);
        return;
    }

    document.querySelectorAll('.view-section').forEach(e => e.classList.remove('active'));
    document.querySelectorAll('.nav-item').forEach(e => e.classList.remove('active'));
    
    const targetView = document.getElementById('view-' + v);
    if (targetView) targetView.classList.add('active');
    
    let nId = 'nav-' + v;
    if (v === 'placeholder' || v === 'assistant') {
        nId = 'nav-ai';
    }
    
    const n = document.getElementById(nId);
    if (n) n.classList.add('active');

    // 更新底部問題反饋按鈕的 active 狀態
    const footerFeedbackBtn = document.getElementById('footer-feedback-btn');
    if (footerFeedbackBtn) {
        if (v === 'feedback') {
            footerFeedbackBtn.classList.add('active');
        } else {
            footerFeedbackBtn.classList.remove('active');
        }
    }

    // 標題寫在選單連結的 data-title（index.html），外殼（shell.js）和這裡用同一份
    document.getElementById('page-title-text').innerText = (v !== 'placeholder' && n?.querySelector('a')?.dataset.title)
        || document.getElementById('ph-title').textContent.replace(' 尚未開放', '');

    // 儲存當前視圖，實現持久化
    localStorage.setItem('axis_current_view', v);

    // 路由行為觸發器
    if (v === 'cloud') { 
        if (typeof loadNASFiles === 'function') {
            const savedPath = localStorage.getItem('nas_current_path') || '';
            loadNASFiles(savedPath); 
        } 
    }
    if (v === 'admin') { if (typeof loadUsers === 'function') loadUsers(); }
    if (v === 'settings') { if (typeof closeSettingPanel === 'function') { closeSettingPanel(); loadSpecs(); } }
    if (v === 'virtual') { 
        if (typeof loadDocker === 'function') loadDocker(); 
        if (typeof loadProxmoxStatus === 'function') loadProxmoxStatus();
        if (typeof loadProxmoxVMs === 'function') loadProxmoxVMs();
    }
    if (v === 'metrics') { if (typeof initCharts === 'function') initCharts(); }
    if (v === 'nas-mgnt') { if (typeof refreshNASHardware === 'function') refreshNASHardware(); }
    if (v === 'multiverse') { if (typeof loadMultiverse === 'function') loadMultiverse(); }
    if (v === 'smart') { if (typeof loadSmart === 'function') loadSmart(); }
    if (v === 'gigs') { if (typeof loadGigs === 'function') loadGigs(); }
    if (v === 'opensource') { if (typeof loadGitHubRepos === 'function') loadGitHubRepos(); }
    if (v === 'feedback') { if (typeof loadFeedbacks === 'function') loadFeedbacks(); }
    if (v === 'goals') { if (typeof loadGoals === 'function') loadGoals(); }
    if (v === 'assistant') { if (typeof loadAssistant === 'function') loadAssistant(); }

    // 收合行動端側邊欄
    if (typeof closeSidebar === 'function') closeSidebar();
 
    // 觸發視圖切換自定義事件
    document.dispatchEvent(new CustomEvent('view-switched', { detail: { view: v } }));
}

// 選單是真的連結：一般點擊在頁內切換；Ctrl／⌘／Shift／中鍵交給瀏覽器開新分頁
document.addEventListener('click', (e) => {
    const link = e.target instanceof Element && e.target.closest('a[data-view]');
    if (!link || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    switchView(link.dataset.view);
});

// 「跳到主內容」：只移焦點，不改網址
document.querySelector('.skip-link').addEventListener('click', (e) => {
    e.preventDefault();
    const main = document.getElementById('main-content');
    main.focus({ preventScroll: true });
    window.scrollTo(0, 0);
});

function openSettingPanel(id) {
    document.getElementById('settings-main').style.display = 'none';
    document.querySelectorAll('.settings-panel').forEach(p => p.classList.remove('active'));
    document.getElementById(id).classList.add('active');


}

function closeSettingPanel() {
    document.getElementById('settings-main').style.display = 'block';
    document.querySelectorAll('.settings-panel').forEach(p => p.classList.remove('active'));
    

}

window.toggleAxisPopover = function(e) {
    if (e) e.stopPropagation();
    const p = document.getElementById('user-popover');
    if (p) p.classList.toggle('active');
}

window.addEventListener('click', (e) => {
    // avatar popover
    const avatarBtn = document.getElementById('avatar-btn');
    const popover = document.getElementById('user-popover');
    if (avatarBtn && popover && !avatarBtn.contains(e.target) && !popover.contains(e.target)) {
        popover.classList.remove('active');
    }
    
    // nas new menu
    const newMenuBtn = document.querySelector('[onclick*="toggleNewMenu"]');
    const newMenu = document.getElementById('new-menu');
    if (newMenu && !newMenu.contains(e.target) && (!newMenuBtn || !newMenuBtn.contains(e.target))) {
        newMenu.style.display = 'none';
    }

    // 行動端側邊欄點擊外部收合
    const sidebar = document.querySelector('.sidebar');
    const menuBtn = document.getElementById('menu-btn');
    if (sidebar && sidebar.classList.contains('active') && !sidebar.contains(e.target) && (!menuBtn || !menuBtn.contains(e.target))) {
        sidebar.classList.remove('active');
    }
});

window.toggleNewMenu = function(e) {
    if (e) e.stopPropagation();
    const m = document.getElementById('new-menu');
    if (m) m.style.display = (m.style.display === 'none' ? 'block' : 'none');
}

// 個人設定彈窗觸發器 (Identity Panel Triggers)
window.openProfileEdit = function() {
    const m = document.getElementById('modal-profile');
    if (m) m.style.display = 'flex';
}

window.openAvatarEdit = function() {
    const m = document.getElementById('modal-avatar');
    if (m) m.style.display = 'flex';
}

// 個人設定彈窗觸發器 (Identity Panel Triggers)
window.openProfileEdit = function() {
    const m = document.getElementById('modal-profile');
    if (m) m.style.display = 'flex';
}

window.openAvatarEdit = function() {
    const m = document.getElementById('modal-avatar');
    if (m) m.style.display = 'flex';
}

// Clock logic
setInterval(() => {
    const clock = document.getElementById('clock');
    if (clock) clock.innerText = new Date().toLocaleTimeString('en-GB');
}, 1000);

// Login overlay controls
window.showLoginOverlay = function(pushHistory = true) {
    // 若使用者已登入，點擊登入相關按鈕直接跳轉至後台
    if (localStorage.getItem('axis_token')) {
        if (typeof switchView === 'function') {
            switchView('dashboard', true);
        }
        return;
    }

    const loginOverlay = document.getElementById('login-overlay');
    if (loginOverlay) {
        if (typeof toggleAuthMode === 'function') {
            toggleAuthMode('login');
        }
        loginOverlay.style.display = 'flex';
        const userField = document.getElementById('login-user');
        if (userField) userField.focus();
    }
    if (pushHistory && window.location.pathname !== '/login') {
        history.pushState(null, '', '/login');
    }
};

window.hideLoginOverlay = function() {
    // 若未登入，禁止隱藏登入遮罩以防繞過驗證
    if (!localStorage.getItem('axis_token')) {
        document.body.classList.add('not-logged-in');
        if (window.location.pathname !== '/login') {
            if (typeof switchView === 'function') {
                switchView('login', true);
            }
        }
        return;
    }
    const loginOverlay = document.getElementById('login-overlay');
    if (loginOverlay) loginOverlay.style.display = 'none';
};

window.toggleSidebar = function(e) {
    if (e) e.stopPropagation();
    const sidebar = document.querySelector('.sidebar');
    if (sidebar) sidebar.classList.toggle('active');
};

window.closeSidebar = function() {
    const sidebar = document.querySelector('.sidebar');
    if (sidebar) sidebar.classList.remove('active');
};

// 監聽瀏覽器上一頁與下一頁導覽事件
window.addEventListener('popstate', () => {
    const matchedView = ROUTE_MAP[window.location.pathname];
    if (matchedView) {
        switchView(matchedView, false);
    }
});

// 模組化功能控制 (Gigs, Opensource, Multiverse)
function updateFeaturesUI() {
    const features = {
        gigs: localStorage.getItem('axis-feature-gigs') !== 'false',
        opensource: localStorage.getItem('axis-feature-opensource') !== 'false',
        multiverse: localStorage.getItem('axis-feature-multiverse') !== 'false'
    };
    
    const navGigs = document.getElementById('nav-gigs');
    const navOpensource = document.getElementById('nav-opensource');
    const navMultiverse = document.getElementById('nav-multiverse');
    
    if (navGigs) navGigs.style.display = features.gigs ? 'block' : 'none';
    if (navOpensource) navOpensource.style.display = features.opensource ? 'block' : 'none';
    if (navMultiverse) navMultiverse.style.display = features.multiverse ? 'block' : 'none';
    
    const chkGigs = document.getElementById('feature-gigs');
    const chkOpensource = document.getElementById('feature-opensource');
    const chkMultiverse = document.getElementById('feature-multiverse');
    
    if (chkGigs) chkGigs.checked = features.gigs;
    if (chkOpensource) chkOpensource.checked = features.opensource;
    if (chkMultiverse) chkMultiverse.checked = features.multiverse;

    // 當前使用者若是管理員，顯示開源專案設定區塊並載入資料
    const role = localStorage.getItem('axis_role');
    const isAdmin = (role === 'admin' || role === 'Administrator');
    const adminSection = document.getElementById('os-config-admin-section');
    if (adminSection) {
        if (isAdmin) {
            adminSection.style.display = 'flex';
            if (typeof loadOSConfigValues === 'function') {
                loadOSConfigValues();
            }
        } else {
            adminSection.style.display = 'none';
        }
    }
}

window.toggleFeature = function(feature, enabled) {
    localStorage.setItem('axis-feature-' + feature, enabled ? 'true' : 'false');
    updateFeaturesUI();
    
    // 若關閉的功能為當前檢視頁面，自動導回首頁
    const currentView = localStorage.getItem('axis_current_view');
    if (currentView === feature && !enabled) {
        switchView('dashboard', true);
    }
};

window.updateFeaturesUI = updateFeaturesUI;

async function loadOSConfigValues() {
    try {
        const res = await authFetch('/api/github/config');
        if (res.ok) {
            const data = await res.json();
            const inputName = document.getElementById('cfg-os-name');
            const inputUrl = document.getElementById('cfg-os-url');
            const inputToken = document.getElementById('cfg-os-token');
            if (inputName) inputName.value = data.developer_name || '';
            if (inputUrl) inputUrl.value = data.github_url || '';
            if (inputToken) {
                inputToken.value = data.has_token ? '••••••••••••••••' : '';
            }
        }
    } catch (e) {
        console.error("Failed to load OS config values:", e);
    }
}

window.saveOSConfig = async function() {
    const nameInput = document.getElementById('cfg-os-name');
    const urlInput = document.getElementById('cfg-os-url');
    const tokenInput = document.getElementById('cfg-os-token');
    if (!nameInput || !urlInput) return;
    
    const name = nameInput.value.trim();
    const url = urlInput.value.trim();
    const token = tokenInput ? tokenInput.value : '';
    
    if (!name || !url) {
        if (typeof showToast === 'function') showToast("請填寫開發者帳號名稱與主頁連結！", "error");
        return;
    }
    
    try {
        const res = await authFetch('/api/github/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                developer_name: name,
                github_url: url,
                github_token: token
            })
        });
        if (res.ok) {
            if (typeof showToast === 'function') showToast("開源專案設定已成功儲存！", "success");
            // 重新整理 Token 遮罩狀態
            await loadOSConfigValues();
            // 同步載入新的專案列表，因為名字、連結或 Token 變更了
            if (typeof loadGitHubRepos === 'function') {
                await loadGitHubRepos();
            }
        } else {
            const data = await res.json();
            toastText(typeof data.detail === 'string' ? data.detail : "儲存設定失敗", "error");
        }
    } catch (e) {
        if (typeof showToast === 'function') showToast("網路錯誤：" + e.message, "error");
    }
};

