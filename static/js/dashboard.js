// Absolute Axis - Dashboard, Metrics & Stats Module
let cpuChart, ramChart;

// Chart.js 需要實際的顏色字串（不認 var(--…)），所以從目前主題的 CSS 變數讀出來
function cssVar(name) {
    return getComputedStyle(document.body).getPropertyValue(name).trim() || '#888888';
}

// ---------- CPU、記憶體的讀數：數字、圓環、曲線都只讀這一份 ----------
const METRIC_POINTS = 30;       // 每 5 秒一點＝2.5 分鐘
const CPU_HOLD_MS = 30000;      // 沒有可用讀數時，最多沿用上一筆多久
const metricLog = { time: Array(METRIC_POINTS).fill(''), cpu: Array(METRIC_POINTS).fill(null), ram: Array(METRIC_POINTS).fill(null) };
let _cpuShown = null, _cpuAt = 0, _cpuFull = 0;

/**
 * 伺服器兩次取樣隔太近時，cpu_percent 會是剛好 0 或 100，那不是真的負載。
 * 0 不採用；100 要連續三筆才算。採用的讀數和上一筆平均，避免單一尖峰亂跳。沒有可用讀數時回 null。
 */
function readCpu(raw) {
    _cpuFull = raw >= 100 ? _cpuFull + 1 : 0;
    if (raw > 0 && (raw < 100 || _cpuFull >= 3)) {
        _cpuShown = _cpuShown === null ? raw : (_cpuShown + raw) / 2;
        _cpuAt = Date.now();
    } else if (Date.now() - _cpuAt > CPU_HOLD_MS) {
        _cpuShown = null;
    }
    return _cpuShown;
}

function drawCharts() {
    if (cpuChart) cpuChart.update('none');
    if (ramChart) ramChart.update('none');
}

function renderLoad(cpu, ram) {
    const push = (list, v) => { list.push(v); list.shift(); };
    push(metricLog.time, new Date().toLocaleTimeString('en-GB'));
    push(metricLog.cpu, cpu);
    push(metricLog.ram, ram);
    [['cpu', cpu], ['ram', ram]].forEach(([key, v]) => {
        const text = v === null ? '--%' : v.toFixed(1) + '%';
        [`${key}-val`, `mt-${key}-now`].forEach((id) => { const el = document.getElementById(id); if (el) el.textContent = text; });
        const ring = document.getElementById(`${key}-gauge`);
        if (ring) ring.style.strokeDashoffset = 125.66 * (1 - (v || 0) / 100);
    });
    const note = document.getElementById('mt-cpu-note');
    if (note) note.textContent = cpu === null ? '伺服器這次沒有回傳可用的讀數' : '目前使用率';
    drawCharts();
}

// ---------- 網速：記住上一次的結果，重新整理時直接顯示，不回到「測速中」 ----------
function renderBandwidth(bw) {
    let last = null;
    try { last = JSON.parse(localStorage.getItem('axis-bw')); } catch (_) { /* 壞掉就當作沒有 */ }
    if (parseFloat(bw.down) > 0 && (!last || last.up !== bw.up || last.down !== bw.down)) {
        last = { up: bw.up, down: bw.down, at: Date.now() };
        localStorage.setItem('axis-bw', JSON.stringify(last));
    }
    const set = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
    set('bw-up', last ? last.up : '--');
    set('bw-dn', last ? last.down : '--');
    const at = last && new Date(last.at).toLocaleString('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
    // 2026-12-30：不再自動測速，只有管理員按「測速」才測（每次約 40 MB，連到 speed.cloudflare.com）。
    const role = localStorage.getItem('axis_role');
    const isAdmin = (role === 'admin' || role === 'Administrator');
    const btn = document.getElementById('bw-test');
    if (btn) { btn.style.display = isAdmin ? '' : 'none'; btn.disabled = !!bw.running; }
    set('bw-note', bw.running ? '測速中…' : last ? `上次測速 ${at}` : isAdmin ? '尚未測速，按「測速」開始' : '尚未測速');
}

async function runSpeedtest() {
    const btn = document.getElementById('bw-test');
    if (btn) btn.disabled = true;
    try {
        const r = await authFetch('/api/system/speedtest', { method: 'POST' });
        if (r && r.ok) {
            const d = await r.json();
            if (!d.started && !d.bandwidth.running) showToast('剛測過，請一分鐘後再試', 'info');
            renderBandwidth(d.bandwidth);
        } else if (btn) { btn.disabled = false; }
    } catch (_) { if (btn) btn.disabled = false; }
}

function initCharts() {
    if (cpuChart) return;
    const ctxCpu = document.getElementById('chart-cpu');
    const ctxRam = document.getElementById('chart-ram');
    if (!ctxCpu || !ctxRam) return;

    const config = (label, color, points) => ({
        type: 'line',
        data: { labels: metricLog.time, datasets: [{ label: label, data: points, borderColor: color, tension: 0.35, cubicInterpolationMode: 'monotone', fill: true, backgroundColor: color + '22',
            pointRadius: (c) => (c.dataIndex === METRIC_POINTS - 1 ? 4 : 0), pointBackgroundColor: color, pointHoverRadius: 4, borderWidth: 2 }] },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            animation: { duration: 0 },
            scales: {
                y: { min: 0, max: 100, grid: { color: cssVar('--border-color') },
                     ticks: { color: cssVar('--text-muted'), stepSize: 25, callback: (v) => v + '%' } },
                x: { display: false }
            },
            plugins: { legend: { display: false },
                       tooltip: { displayColors: false, callbacks: { label: (c) => `${c.dataset.label} ${Number(c.raw).toFixed(1)}%` } } }
        }
    });

    cpuChart = new Chart(ctxCpu.getContext('2d'), config('CPU', cssVar('--accent-color'), metricLog.cpu));
    ramChart = new Chart(ctxRam.getContext('2d'), config('記憶體', cssVar('--sakura'), metricLog.ram));

    // 切換晝／夜或強調色時，圖表跟著換色
    new MutationObserver(() => {
        [[cpuChart, '--accent-color'], [ramChart, '--sakura']].forEach(([chart, name]) => {
            const color = cssVar(name), y = chart.options.scales.y;
            Object.assign(chart.data.datasets[0], { borderColor: color, backgroundColor: color + '22', pointBackgroundColor: color });
            y.grid.color = cssVar('--border-color');
            y.ticks.color = cssVar('--text-muted');
            chart.update('none');
        });
    }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
}

// ==================== 拆分後的三段獨立輪詢 ====================

/**
 * pollMetrics - 高頻（每 5 秒）
 * 取得 CPU、RAM、磁碟、頻寬
 */
async function pollMetrics() {
    try {
        const s = await authFetch('/api/system/metrics');
        axisStale(!s.ok);
        if (s.ok) {
            const d = await s.json();

            renderLoad(readCpu(d.cpu_percent), d.ram_percent);
            renderBandwidth(d.bandwidth);

            const sLab = document.getElementById('sys-label');
            const sBar = document.getElementById('sys-bar');
            if (sLab) sLab.innerText = `${(d.sys_disk.used/(1024**3)).toFixed(1)}G / ${(d.sys_disk.total/(1024**3)).toFixed(0)}G`;
            if (sBar) sBar.style.width = d.sys_disk.percent + '%';

            const nLab = document.getElementById('nas-label');
            const nBar = document.getElementById('nas-bar');
            if (nLab) nLab.innerText = `${(d.nas_disk.used/(1024**3)).toFixed(1)}G / ${(d.nas_disk.total/(1024**3)).toFixed(0)}G`;
            if (nBar) nBar.style.width = d.nas_disk.percent + '%';

            const ssdVal = document.getElementById('nas-ssd-val');
            const ssdBar = document.getElementById('nas-ssd-bar');
            if (ssdVal) ssdVal.innerText = d.sys_disk.percent.toFixed(1) + '%';
            if (ssdBar) ssdBar.style.width = d.sys_disk.percent + '%';

            const hddVal = document.getElementById('nas-hdd-val');
            const hddBar = document.getElementById('nas-hdd-bar');
            if (hddVal) hddVal.innerText = d.nas_disk.percent.toFixed(1) + '%';
            if (hddBar) hddBar.style.width = d.nas_disk.percent + '%';
        }
    } catch (e) {
        console.error("Metrics polling error:", e);
        axisStale(true);
    } finally {
        if (window._metricsTimer) clearTimeout(window._metricsTimer);
        window._metricsTimer = setTimeout(pollMetrics, 5000);
    }
}

/**
 * pollSensors - 中頻（每 30 秒）
 * 取得溫濕度、Minecraft 狀態
 */
async function pollSensors() {
    try {
        const s = await authFetch('/api/system/sensors');
        if (s.ok) {
            const d = await s.json();

            const temp = document.getElementById('sensor-temp');
            const humid = document.getElementById('sensor-humid');
            const note = document.getElementById('sensor-note');
            // 感測器離線或雲端查不到時不顯示數字（Blynk 會一直回最後一次的舊值）
            const known = d.sensors.temp !== null;
            if (temp) temp.innerText = (known ? d.sensors.temp : '--') + '°C';
            if (humid) humid.innerText = (known ? d.sensors.humid : '--') + '%';
            if (note) note.textContent = known ? '室內環境' : d.sensors.status === 'offline' ? '室內感測器離線' : '讀不到室內感測器';

            if (d.minecraft) {
                const mcStatus = document.getElementById('mc-status');
                const mcIp = document.getElementById('mc-ip');
                const mcCfg = document.getElementById('mc-config');

                if (mcStatus) {
                    if (d.minecraft.paused) {
                        // 沒人玩、自動暫停省電中；有人連線就會醒來（DeviceHub FR-19c）
                        mcStatus.textContent = '省電中';
                        mcStatus.title = '有人連線就會醒來';
                        mcStatus.className = 'pill info';
                    } else if (d.minecraft.online) {
                        mcStatus.textContent = '連線中';
                        mcStatus.className = 'pill ok';
                    } else {
                        mcStatus.textContent = '離線';
                        mcStatus.className = 'pill bad';
                    }
                }
                if (mcIp) mcIp.innerText = d.minecraft.ip !== 'Unknown' ? `${d.minecraft.ip}:${d.minecraft.port}` : '--';
                if (mcCfg && d.minecraft.specs) mcCfg.innerText = `配置：${d.minecraft.specs.ram} RAM / ${d.minecraft.specs.cores} Threads`;
            }
        }
    } catch (e) {
        console.error("Sensors polling error:", e);
    } finally {
        if (window._sensorsTimer) clearTimeout(window._sensorsTimer);
        window._sensorsTimer = setTimeout(pollSensors, 30000);
    }
}

/**
 * pollGithub - 低頻（每 120 秒）
 * 取得 GitHub 倉庫狀態（後端已有 120 秒快取）
 */
async function pollGithub() {
    try {
        const s = await authFetch('/api/system/github');
        if (s.ok) {
            const g = await s.json();
            const dot = document.getElementById('gh-dot');
            const repo = document.getElementById('gh-repo');
            const commit = document.getElementById('gh-commit');
            const sTime = document.getElementById('gh-time');
            const stars = document.getElementById('gh-stars');

            if (dot) dot.className = `status-dot ${g.online ? 'online pulse' : ''}`;
            if (repo) repo.innerText = g.repo;
            if (commit) commit.innerText = g.last_commit;
            if (sTime) {
                const now = new Date();
                sTime.innerText = g.online
                    ? `上次同步：${now.getHours()}:${String(now.getMinutes()).padStart(2,'0')}:${String(now.getSeconds()).padStart(2,'0')}`
                    : '目前連不到 GitHub';
            }
            if (stars) stars.innerText = `★ ${g.stars}`;
        }
    } catch (e) {
        console.error("GitHub polling error:", e);
    } finally {
        if (window._githubTimer) clearTimeout(window._githubTimer);
        window._githubTimer = setTimeout(pollGithub, 120000);
    }
}

/**
 * renderLogs - 渲染與過濾日誌
 */
const _LOG_TAGS = [
    ['SECURITY:', 'log-badge-security', '安全警報'],
    ['BROADCAST:', 'log-badge-broadcast', '廣播'],
    ['MC_COMMAND:', 'log-badge-mc', 'MC 指令'],
    ['Admin:', 'log-badge-admin', '管理'],
    ['Cloud storage:', 'log-badge-cloud', '私有雲'],
    ['SYSTEM:', 'log-badge-system', '系統'],
];

function renderLogs(logs) {
    const logBox = document.getElementById('terminal-logs');
    if (!logBox) return;

    const filterText = (document.getElementById('log-search-input')?.value || '').toLowerCase().trim();
    const filtered = logs.filter(x => String(x).toLowerCase().includes(filterText));

    if (!filtered.length) {
        logBox.replaceChildren(axisState('empty', filterText ? '沒有符合的紀錄' : '還沒有系統紀錄', filterText ? '換個關鍵字試試。' : ''));
        return;
    }

    // 紀錄內容含使用者輸入（廣播訊息、上傳檔名…）：只用 textContent，標籤用獨立的 span
    logBox.replaceChildren(...filtered.map(x => {
        const line = String(x);
        // 取最前面出現的類別字樣：動作本身的前綴，而不是使用者訊息裡的字（避免偽裝成「安全警報」）
        let tag = null, i = -1;
        for (const t of _LOG_TAGS) {
            const at = line.indexOf(t[0]);
            if (at !== -1 && (i === -1 || at < i)) { tag = t; i = at; }
        }
        if (!tag) return h('div', { class: 'log-line', text: line });
        return h('div', { class: 'log-line' },
            line.slice(0, i),
            h('span', { class: `log-badge ${tag[1]}`, text: tag[2] }),
            line.slice(i + tag[0].length));
    }));

    if (document.activeElement !== document.getElementById('log-search-input')) {
        logBox.scrollTop = logBox.scrollHeight;
    }
}

function filterLogs() {
    renderLogs(window._cachedLogs || []);
}
window.filterLogs = filterLogs;

/**
 * 服務狀態與稽核日誌輪詢（每 5 秒）
 */
async function pollServices() {
    try {
        const l = await authFetch('/api/system/logs');
        if (l.ok) {
            const logs = await l.json();
            window._cachedLogs = logs;
            renderLogs(logs);
        } else if (!window._cachedLogs) {
            document.getElementById('terminal-logs')?.replaceChildren(axisState('error', '讀不到系統紀錄', '每 5 秒會自動重試。'));
        }

        const sv = await authFetch('/api/services_status');
        if (sv.ok) {
            const svcs = await sv.json();
            const svcList = document.getElementById('svc-list');
            if (svcList) {
                if (!svcs.length) svcList.replaceChildren(axisState('empty', '沒有監測中的服務'));
                else svcList.replaceChildren(...svcs.map(x => h('div', { class: 'svc-row' },
                    h('span', { text: x.name }),
                    h('span', { class: `svc-state ${x.online ? 'ok' : 'bad'}`, text: x.online ? '正常' : '離線' }))));
            }
        } else {
            const svcList = document.getElementById('svc-list');
            if (svcList && svcList.querySelector('.skel')) svcList.replaceChildren(axisState('error', '讀不到服務狀態', '會自動重試。'));
        }
    } catch (e) {
        console.error("Services polling error:", e);
    } finally {
        if (window._servicesTimer) clearTimeout(window._servicesTimer);
        window._servicesTimer = setTimeout(pollServices, 5000);
    }
}

/**
 * startPolling - 統一入口，啟動全部輪詢
 * 由 app.js 在登入後呼叫
 */
function startPolling() {
    pollMetrics();
    pollSensors();
    pollGithub();
    pollServices();

    // 所有已登入使用者皆顯示系統廣播區塊
    const broadSec = document.getElementById('broadcast-sec');
    if (broadSec) {
        broadSec.style.display = 'flex';
    }

    // 管理者顯示公告發布區塊
    const role = localStorage.getItem('axis_role');
    const isAdmin = (role === 'admin' || role === 'Administrator');
    const annPostSec = document.getElementById('announcement-post-sec');
    if (annPostSec) {
        annPostSec.style.display = isAdmin ? 'flex' : 'none';
    }
    
    // 預載公告列表
    loadAnnouncements();
}

async function loadSpecs() {
    const box = document.getElementById('sys-specs-grid');
    const failed = () => box && box.replaceChildren(axisState('error', '讀不到伺服器規格', '', { retry: loadSpecs }));
    let res;
    try { res = await authFetch('/api/sys_config'); } catch (_) { failed(); return; }
    if (!res.ok) { failed(); return; }
    const s = await res.json();
    const ks = [['作業系統','os'],['Python','python'],['CPU 核心','cpu_cores'],['記憶體','ram_total'],['主機名稱','hostname'],['開機時間','boot_time'],['GPU','gpu']];
    const el = document.getElementById('sys-specs-grid');
    if (!el) return;
    // 設定頁「伺服器規格」：iOS 清單列（名稱／數值），伺服器回傳的字串一律 textContent
    el.replaceChildren(...ks.map(([label, k]) => {
        const row = document.createElement('div');
        row.className = 'ios-row static';
        const l = document.createElement('span');
        l.className = 'ios-label';
        l.textContent = label;
        const v = document.createElement('span');
        v.className = 'ios-value';
        v.textContent = s[k] == null || s[k] === '' ? '—' : String(s[k]);
        row.append(l, v);
        return row;
    }));
}

async function broadCast() {
    const m = document.getElementById('msg-input');
    if (m && m.value) {
        if (!(await axisAsk({ title: '送出廣播訊息？', message: '會寫進稽核日誌，所有登入的使用者都看得到。', ok: '送出' }))) return;
        await authFetch('/api/system/message', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ message: m.value }) });
        m.value = '';
    }
}

window.switchTerminalTab = function(tab) {
    const tabLogTitle = document.getElementById('tab-log-title');
    const tabAnnTitle = document.getElementById('tab-ann-title');
    const logContent = document.getElementById('terminal-log-content');
    const annContent = document.getElementById('terminal-ann-content');
    const logSearchInput = document.getElementById('log-search-input');
    
    if (tabLogTitle) tabLogTitle.setAttribute('aria-pressed', String(tab === 'log'));
    if (tabAnnTitle) tabAnnTitle.setAttribute('aria-pressed', String(tab === 'ann'));

    if (tab === 'log') {
        if (logContent) logContent.style.display = 'flex';
        if (annContent) annContent.style.display = 'none';
        if (logSearchInput) logSearchInput.style.display = 'block';
    } else if (tab === 'ann') {
        if (logContent) logContent.style.display = 'none';
        if (annContent) annContent.style.display = 'flex';
        if (logSearchInput) logSearchInput.style.display = 'none';
        
        loadAnnouncements();
    }
};

async function loadAnnouncements() {
    const annBox = document.getElementById('terminal-announcements');
    if (!annBox) return;

    try {
        const res = await authFetch('/api/system/announcements');
        if (!res.ok) {
            annBox.replaceChildren(axisState('error', '無法載入公告', '', { retry: loadAnnouncements }));
            return;
        }
        const anns = await res.json();
        if (!anns.length) {
            annBox.replaceChildren(axisState('empty', '目前沒有公告'));
            return;
        }
        annBox.replaceChildren(...anns.map(x => h('div', { class: 'ann-item' },
            h('div', { class: 'ann-meta' },
                h('span', { text: `公告・${x.author}` }),
                h('span', { text: x.timestamp })),
            h('div', { class: 'ann-body', text: x.content }))));
        annBox.scrollTop = annBox.scrollHeight;
    } catch (e) {
        console.error("Failed to load announcements:", e);
        annBox.replaceChildren(axisState('error', '載入公告時發生錯誤', '', { retry: loadAnnouncements }));
    }
}

window.loadAnnouncements = loadAnnouncements;

window.publishAnnouncement = async function() {
    const input = document.getElementById('ann-input');
    if (!input) return;
    
    const content = input.value.trim();
    if (!content) {
        toastText("請輸入公告內容！", "error");
        return;
    }
    
    if (!(await axisAsk({ title: '發布這則公告？', message: '所有登入的使用者都會看到。', ok: '發布' }))) return;
    
    try {
        const res = await authFetch('/api/system/announcements', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ content })
        });
        
        if (res.ok) {
            toastText("公告發布成功！", "success");
            input.value = '';
            await loadAnnouncements();
        } else {
            const err = await res.json().catch(() => ({}));
            toastText(typeof err.detail === 'string' ? err.detail : "發布公告失敗", "error");
        }
    } catch (e) {
        toastText("網路錯誤：" + e.message, "error");
    }
};
