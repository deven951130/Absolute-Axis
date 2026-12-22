/**
 * Absolute Axis - 舞台：場景、進場編排、狀態畫面、彈窗的鍵盤操作。只管呈現，不呼叫 API。
 * 動態用 Motion（static/vendor/motion，MIT）；沒載入、系統要求減少動態、或使用者在
 * 「系統設定 › 主題與外觀」關掉動態效果時，畫面直接出現。
 */
const Stage = (() => {
    const reducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    const wantsMotion = () => localStorage.getItem('axis-motion') !== 'off';
    const lively = () => wantsMotion() && !reducedQuery.matches && !document.hidden && !!window.Motion;
    const EASE = [0.16, 1, 0.3, 1];

    /** 播完就清掉 inline 樣式：殘留的 transform 會讓裡面的 position:fixed 彈窗跑位 */
    function play(els, keyframes, options) {
        const list = [...els];
        if (!list.length || !lively()) return;
        const clean = () => list.forEach((el) => { for (const p of ['opacity', 'transform', 'filter', 'will-change']) el.style.removeProperty(p); });
        Promise.resolve(window.Motion.animate(list, keyframes, { ease: EASE, ...options })).then(clean, clean);
    }

    // ---------- 換頁 ----------
    const GROUPS = '.widgets, .page-wrap, .two-pane, .nas-grid, .mv-grid, .metrics-grid, .repo-grid, .post-list, .vm-cards, .vm-stats, .goals-grid, #settings-main, #smart-tab-home, #dh-home, .dh-layout, .dh-cards';
    function beats(root) {
        const out = [];
        const walk = (el) => {
            for (const c of el.children) {
                if (c.hidden || c.matches('dialog, .sheet-overlay, .login-overlay, .stale') || !c.getClientRects().length) continue;
                if (c.matches(GROUPS)) walk(c);
                else if (c.getBoundingClientRect().top < window.innerHeight) out.push(c);
            }
        };
        walk(root);
        return out.slice(0, 16);
    }

    function enter(view) {
        const section = document.getElementById('view-' + view);
        document.body.dataset.view = view;
        document.querySelectorAll('.nav-item .nav-row').forEach((row) => {
            if (row.parentElement.classList.contains('active')) row.setAttribute('aria-current', 'page');
            else row.removeAttribute('aria-current');
        });
        moveGlow(true);
        if (!section || !localStorage.getItem('axis_token') || !lively()) return;
        section.style.animation = 'none';  // 有 Motion 編排時，不再疊 CSS 的整頁淡入
        play(document.querySelectorAll('#page-title-text'), { opacity: [0, 1], y: [18, 0], filter: ['blur(10px)', 'blur(0px)'] }, { duration: 0.8 });
        play(beats(section), { opacity: [0, 1], y: [26, 0] }, { duration: 0.7, delay: window.Motion.stagger(0.045) });
    }
    document.addEventListener('view-switched', (e) => enter(e.detail && e.detail.view));

    // ---------- 側邊欄光標 ----------
    let glow = null;
    function moveGlow(animated) {
        const active = document.querySelector('.nav-item.active');
        if (!glow) return;
        if (!active || !active.offsetHeight) { glow.style.opacity = '0'; return; }
        const y = active.offsetTop + active.parentElement.offsetTop;
        const shown = glow.style.opacity === '1';
        glow.style.opacity = '1';
        if (animated && shown && lively()) window.Motion.animate(glow, { y }, { type: 'spring', stiffness: 420, damping: 36 });
        else if (window.Motion) window.Motion.animate(glow, { y }, { duration: 0 });
        else glow.style.transform = `translateY(${y}px)`;
    }

    // ---------- 游標光 ----------
    function initPointerLight() {
        if (!window.matchMedia('(hover: hover)').matches) return;
        const CARD = '.widget, .form-card, .post-card, .repo-card, .dh-panel, .dh-tile, .ios-list, .ios-profile';
        let last = null, frame = 0;
        const clear = (el) => { el.style.removeProperty('--mx'); el.style.removeProperty('--my'); };
        document.addEventListener('pointermove', (e) => {
            if (frame) return;
            frame = requestAnimationFrame(() => {
                frame = 0;
                const card = e.target instanceof Element ? e.target.closest(CARD) : null;
                if (last && last !== card) clear(last);
                last = card;
                if (!card) return;
                const r = card.getBoundingClientRect();
                card.style.setProperty('--mx', `${e.clientX - r.left}px`);
                card.style.setProperty('--my', `${e.clientY - r.top}px`);
            });
        }, { passive: true });
    }

    // ---------- 彈窗：對話框語意、Esc、焦點圈住並歸還 ----------
    const FOCUSABLE = 'a[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled)';
    const openDialogs = [];
    const visible = (el) => el.getClientRects().length > 0;
    function onDialogToggle(overlay) {
        const at = openDialogs.findIndex((d) => d.overlay === overlay);
        if (visible(overlay) && at === -1) {
            openDialogs.push({ overlay, back: document.activeElement });
            const first = [...overlay.querySelectorAll(FOCUSABLE)].filter(visible);
            (first.find((el) => el.matches('input, select, textarea')) || first[0])?.focus();
            play([overlay.firstElementChild], { opacity: [0, 1], y: [28, 0], scale: [0.96, 1] }, { duration: 0.45 });
        } else if (!visible(overlay) && at !== -1) {
            const { back } = openDialogs.splice(at, 1)[0];
            if (back && back.isConnected) back.focus();
        }
    }
    function initDialogs() {
        document.querySelectorAll('.modal-overlay, .sheet-overlay, #vm-console-modal').forEach((overlay) => {
            const box = overlay.firstElementChild;
            const title = overlay.querySelector('h2, h3, #preview-filename');
            box.setAttribute('role', 'dialog');
            box.setAttribute('aria-modal', 'true');
            if (title) { title.id = title.id || `${overlay.id}-title`; box.setAttribute('aria-labelledby', title.id); }
            new MutationObserver(() => onDialogToggle(overlay)).observe(overlay, { attributes: true, attributeFilter: ['style', 'class'] });
        });
    }
    document.addEventListener('keydown', (e) => {
        const top = openDialogs[openDialogs.length - 1];
        if (e.key === 'Escape') {
            if (top) { top.overlay.querySelector('[data-close]')?.click(); return; }
            document.getElementById('user-popover')?.classList.remove('active');
            document.querySelectorAll('.context-menu').forEach((m) => { m.style.display = 'none'; });
            if (typeof closeSidebar === 'function') closeSidebar();
        } else if (e.key === 'Tab' && top) {
            const items = [...top.overlay.querySelectorAll(FOCUSABLE)].filter(visible);
            if (!items.length) return;
            const edge = e.shiftKey ? items[0] : items[items.length - 1];
            if (document.activeElement === edge || !top.overlay.contains(document.activeElement)) {
                e.preventDefault();
                (e.shiftKey ? items[items.length - 1] : items[0]).focus();
            }
        } else if ((e.key === 'Enter' || e.key === ' ') && e.target instanceof Element && e.target.matches('.nav-row, div[role="button"]:not(.fx-card):not(.fx-row)')) {
            // 不是原生按鈕的可點元素，補上鍵盤操作
            e.preventDefault();
            e.target.click();
        }
    });

    // ---------- 背景圖：先顯示漸層，圖解碼完再淡入；切換晝夜時重來一次 ----------
    let photoUrl = '';
    function paintPhoto() {
        const el = document.querySelector('.scene-photo');
        if (!el) return;
        const url = (getComputedStyle(el).backgroundImage.match(/url\("(.+?)"\)/) || [])[1] || '';
        if (url === photoUrl) return;
        photoUrl = url;
        el.classList.remove('in');
        const img = new Image();
        img.src = url;
        img.decode().then(() => { if (url === photoUrl) el.classList.add('in'); }, () => { /* 載不到就留著漸層 */ });
    }

    // ---------- 動態效果開關 ----------
    function applyMotionPref() {
        document.body.classList.toggle('still', !wantsMotion());
        const box = document.getElementById('set-motion');
        if (box) box.checked = wantsMotion();
    }
    function setMotion(on) {
        localStorage.setItem('axis-motion', on ? 'on' : 'off');
        applyMotionPref();
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('.nav-item .nav-row').forEach((row) => { row.tabIndex = 0; row.setAttribute('role', 'link'); });
        const nav = document.querySelector('.sidebar-nav-container');
        if (nav) {
            glow = document.createElement('div');
            glow.className = 'nav-glow';
            glow.setAttribute('aria-hidden', 'true');
            nav.prepend(glow);
            new ResizeObserver(() => moveGlow(false)).observe(nav.querySelector('.nav-menu'));
        }
        initPointerLight();
        applyMotionPref();
        new MutationObserver(paintPhoto).observe(document.body, { attributes: true, attributeFilter: ['class'] });
        window.addEventListener('resize', paintPhoto);
    });

    /** 元件（views／modals）都插入頁面後，由 app.js 呼叫 */
    function ready() {
        initDialogs();
        paintPhoto();
        applyMotionPref();
    }

    return { ready, setMotion };
})();
window.Stage = Stage;

// ---------- 載入／空白／錯誤畫面（各頁共用） ----------
const _STATE_ICON = {
    empty: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="5"></circle><path d="M3.2 15.8c-.9 1.5-1.1 2.7-.5 3.3 1.5 1.5 6.9-1.5 12-6.6s8.1-10.5 6.6-12c-.6-.6-1.8-.4-3.3.5" transform="translate(0 1.5)"></path></svg>',
    error: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4l9 16H3z"></path><path d="M12 10v4.5M12 17.3v.1"></path></svg>',
};

/** axisState('empty'｜'error', 標題, 說明?, { retry?: 重試函式, boxed?: 外面有沒有自己的底 }) */
function axisState(kind, title, text, { retry = null, boxed = false } = {}) {
    const ico = h('span', { class: 'state-ico' });
    ico.innerHTML = _STATE_ICON[kind];  // 固定的 SVG 常數
    return h('div', { class: `state${boxed ? ' boxed' : ''}`, role: kind === 'error' ? 'alert' : 'status', dataset: { kind } },
        ico,
        h('p', { class: 'state-title', text: title }),
        text ? h('p', { class: 'state-text', text }) : null,
        retry ? h('button', { type: 'button', class: 'btn btn-outline', text: '再試一次', onclick: () => retry() }) : null);
}

/** 即時資料中斷時，保留最後的數字並說明；恢復後自動收起 */
function axisStale(on) {
    document.querySelectorAll('.stale').forEach((el) => { el.hidden = !on; });
}
window.axisState = axisState;
window.axisStale = axisStale;
