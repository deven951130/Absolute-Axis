'use strict';
const $ = (id) => document.getElementById(id);
const text = (id, v) => { if ($(id).textContent !== v) $(id).textContent = v; };

const POLL_MS = 2000;
const RECENT_PRESS_S = 180; // 剛按過電源鍵：主機可能還在開機或關機，再按一次會中斷
const EXPIRE_MS = 58000;    // Worker 60 秒未執行就作廢，留一點誤差

let last = null;     // 最近一次狀態
let asked = null;    // 對話框正在問的動作 { action, state }
let sent = null;     // 送出後等控制器執行 { at }
let expired = false; // Access 登入過期
let fails = 0;
let busy = false;
let noteTimer = 0;

const ACTIONS = {
    on: { action: 'press', label: '按電源鍵開機', title: '要開機嗎？', body: '會短按一次電源鍵。伺服器大約需要幾分鐘才會有回應。', yes: '開機', cls: 'primary' },
    off: { action: 'press', label: '正常關機', title: '要正常關機嗎？', body: '會短按一次電源鍵。伺服器上的所有服務都會停止，直到再次開機。', yes: '關機', cls: 'danger-solid' },
    toggle: { action: 'press', label: '按電源鍵', title: '要按電源鍵嗎？', body: '目前不知道伺服器有沒有開機。關著會開機，開著會正常關機。', yes: '按下電源鍵', cls: 'primary' },
    force: { action: 'force', title: '要強制關機嗎？', body: '會按住電源鍵 5 秒直接斷電，沒存檔的資料會遺失，也可能損壞檔案。只在伺服器當機、正常關機沒反應時使用。', yes: '強制關機', cls: 'danger-solid' },
};

const stateOf = (d) => (!d.device_online ? 'lost' : d.pc_on === true ? 'on' : d.pc_on === false ? 'off' : 'unknown');
const pressFor = (state) => ACTIONS[state === 'on' ? 'off' : state === 'off' ? 'on' : 'toggle'];
const recentPress = (d) => d.last_action === 'press' && d.last_action_ago_s < RECENT_PRESS_S;

function ago(s) {
    if (s === null || s === undefined) return '沒有紀錄';
    if (s < 5) return '剛剛';
    if (s < 60) return s + ' 秒前';
    if (s < 3600) return Math.floor(s / 60) + ' 分鐘前';
    if (s < 86400) return Math.floor(s / 3600) + ' 小時前';
    return Math.floor(s / 86400) + ' 天前';
}

function note(msg, bad) {
    text('note', msg);
    $('note').classList.toggle('bad', !!bad);
    clearTimeout(noteTimer);
    if (msg && !sent) noteTimer = setTimeout(() => note(''), 15000); // 等待執行中的提示留著，其他的過一陣子收掉
}

// redirect: 'manual'：登入過期時 Access 會轉到登入網域，不跟過去，直接當作過期處理
async function api(path, opts) {
    const r = await fetch(path, { cache: 'no-store', redirect: 'manual', headers: { 'X-Requested-With': 'XMLHttpRequest' }, ...opts });
    if (r.type === 'opaqueredirect' || r.status === 401) {
        expired = true;
        throw new Error('expired');
    }
    return r;
}

function showDown(title, sub) {
    if ($('dlg').open) $('dlg').close();
    $('panel').dataset.state = 'lost';
    text('title', title);
    text('sub', sub);
    if (!sent) note('');
    $('press').disabled = $('force').disabled = true;
    ['temp', 'humid', 'rssi'].forEach((id) => text(id, '--'));
}

function showExpired() {
    showDown('登入已過期', '重新登入後就能繼續控制伺服器。');
    $('stats').hidden = $('actions').hidden = true;
    $('relogin').hidden = false;
    note('');
}

function render(d) {
    const state = stateOf(d);
    const live = state !== 'lost';
    // 對話框開著時主機狀態變了：同一個按鍵的意思已經不同，請使用者重看一次
    if (asked && asked.state !== state) {
        $('dlg').close();
        note('伺服器狀態剛剛改變，請確認後再按一次。', true);
    }
    $('panel').dataset.state = state;
    text('title', { on: '伺服器運行中', off: '伺服器沒有回應', unknown: '伺服器狀態不明', lost: '控制器離線' }[state]);
    text('sub', state === 'lost'
        ? '電源控制器最後連線：' + ago(d.last_seen_s_ago) + '。請檢查它的電源和家中網路。'
        : state === 'off' && recentPress(d) ? '剛按過電源鍵（' + ago(d.last_action_ago_s) + '），可能還在開機或關機。'
        : d.last_action ? '上次操作：' + (d.last_action === 'force' ? '強制關機' : '按電源鍵') + '，' + ago(d.last_action_ago_s)
        : '還沒有操作紀錄');

    text('temp', live && d.temp !== null ? d.temp.toFixed(1) + ' °C' : '--');
    text('humid', live && d.humid !== null ? d.humid.toFixed(0) + ' %' : '--');
    text('rssi', live && d.rssi !== null ? d.rssi + ' dBm' : '--');

    text('press', pressFor(state).label);
    $('press').classList.toggle('primary', state === 'off' && !recentPress(d));
    $('press').disabled = $('force').disabled = !live || d.pending || sent !== null && sent.at === null;

    if (sent && sent.at !== null && !d.pending) {
        const ok = Date.now() - sent.at < EXPIRE_MS;
        sent = null;
        note(ok ? '控制器已收到並處理，主機狀態稍後更新。' : '控制器超過 60 秒沒有執行，指令已作廢。', !ok);
    }
}

async function refresh() {
    if (busy || expired || document.hidden) return;
    busy = true;
    const order = sent, waiting = sent !== null && sent.at === null;
    try {
        const r = await api('/api/status');
        if (r.status === 403) { showDown('無法驗證身分', 'Worker 的 Access 驗證設定有誤，電源控制已停用。'); return; }
        if (!r.ok) throw new Error('http ' + r.status);
        const d = await r.json();
        if (order !== sent || waiting) return; // 查詢途中送出了指令：這份是舊狀態，等下一次
        last = d;
        fails = 0;
        render(last);
    } catch (e) {
        if (expired) showExpired();
        else if (++fails >= 3 || !last) showDown('連不上電源服務', '請檢查這台裝置的網路，恢復後會自動更新。');
    } finally {
        busy = false;
    }
}

function ask(kind) {
    const a = kind === 'force' ? ACTIONS.force : pressFor(stateOf(last));
    asked = { action: a.action, state: stateOf(last) };
    text('dlg-title', a.title);
    text('dlg-text', a.body);
    const warn = a.action === 'press' && recentPress(last);
    $('dlg-warn').hidden = !warn;
    text('dlg-warn', warn ? '上次按電源鍵：' + ago(last.last_action_ago_s) + '。現在再按可能會中斷開機或關機。' : '');
    text('dlg-yes', a.yes);
    $('dlg-yes').className = 'btn ' + a.cls;
    $('dlg').showModal();
}

async function send(action) {
    sent = { at: null };
    $('press').disabled = $('force').disabled = true;
    note('正在送出');
    try {
        const r = await api('/api/power?action=' + action, { method: 'POST' });
        if (r.ok) {
            sent.at = Date.now();
            note('已送出，等控制器執行（通常 3 秒內）。');
            return;
        }
        sent = null;
        note(r.status === 409 ? '上一個指令還在處理，請稍後再試。' : '沒有送出，伺服器電源沒有變動（錯誤 ' + r.status + '）。', true);
    } catch (e) {
        sent = null;
        if (expired) showExpired();
        else note('網路中斷，不確定指令有沒有送達。請先看伺服器狀態，不要馬上再按。', true);
    }
}

$('press').addEventListener('click', () => ask('press'));
$('force').addEventListener('click', () => ask('force'));
$('dlg').addEventListener('close', () => { asked = null; });
$('dlg-no').addEventListener('click', () => $('dlg').close());
$('dlg-yes').addEventListener('click', () => {
    if (!asked) return;
    const { action } = asked;
    $('dlg').close();
    asked = null;
    send(action);
});
$('relogin').addEventListener('click', () => location.reload());
$('theme').addEventListener('click', () => {
    const day = document.documentElement.dataset.theme !== 'day';
    document.documentElement.dataset.theme = day ? 'day' : 'night';
    try { localStorage.setItem('axis-bg-mode', day ? 'light' : 'dark'); } catch (e) { /* 不能存就只套用這一次 */ }
});
document.addEventListener('visibilitychange', refresh);
refresh();
setInterval(refresh, POLL_MS);
