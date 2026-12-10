// Absolute Axis - 核心助手（本機 Ollama：伺服器狀態用小模型、公司營運／專案進度用大模型）
// 模型回答是不受信任的文字：一律用 h()／textContent 顯示（dom.js），不插入 HTML。
// API：app/routers/assistant.py（/api/assistant，僅管理員）

const _aiHistory = [];   // [{role, content}]，後端只取最後 6 筆
let _aiBusy = false;
let _aiBound = false;

async function loadAssistant() {
    if (!_aiBound) {
        _aiBound = true;
        document.querySelectorAll('#view-assistant .ai-suggest [data-q]').forEach((b) =>
            b.addEventListener('click', () => {
                document.getElementById('ai-input').value = b.dataset.q;
                assistantSend();
            }));
    }
    const st = document.getElementById('ai-status');
    try {
        const r = await authFetch('/api/assistant/status');
        if (!r.ok) throw new Error();
        const d = await r.json();
        document.getElementById('ai-fast-name').textContent = d.fast.model;
        document.getElementById('ai-deep-name').textContent = d.deep.model;
        const missing = [d.fast, d.deep].filter((m) => !m.installed).map((m) => m.model);
        if (!d.online) st.textContent = 'Ollama 未啟動';
        else if (missing.length) st.textContent = '缺少模型：' + missing.join('、');
        else st.textContent = 'Ollama 已連線';
        st.classList.toggle('ai-ok', d.online && !missing.length);
    } catch (_) {
        st.textContent = '無法取得 Ollama 狀態';
    }
}

function _aiBubble(role, text, meta) {
    const log = document.getElementById('ai-log');
    const el = h('div', { class: `ai-msg ai-${role}` },
        h('div', { class: 'ai-bubble', text }),
        meta ? h('div', { class: 'ai-meta w-muted', text: meta }) : null);
    log.append(el);
    log.scrollTop = log.scrollHeight;
    return el;
}

async function assistantSend(ev) {
    if (ev) ev.preventDefault();
    const input = document.getElementById('ai-input');
    const q = input.value.trim();
    if (!q || _aiBusy) return;
    _aiBusy = true;
    input.value = '';
    document.getElementById('ai-send').disabled = true;
    _aiBubble('user', q);
    const pending = _aiBubble('assistant', '思考中…');
    try {
        const r = await authFetch('/api/assistant/ask', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ question: q, history: _aiHistory.slice(-6) }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`);
        pending.remove();
        const lane = d.escalated ? '小模型答不出，改問大模型' : (d.lane === 'deep' ? '營運／專案' : '伺服器狀態');
        _aiBubble('assistant', d.answer, `${d.model} · ${lane} · ${d.elapsed}s`);
        if (d.actions && d.actions.length) _aiActionCard(d.actions);
        _aiHistory.push({ role: 'user', content: q }, { role: 'assistant', content: d.answer.slice(0, 4000) });
    } catch (e) {
        pending.remove();
        _aiBubble('error', '發生錯誤：' + (e.message || '未知錯誤'));
    } finally {
        _aiBusy = false;
        document.getElementById('ai-send').disabled = false;
        input.focus();
    }
}

// 模型提議的操作（目前只有專案目標）：使用者按「確認執行」才送到 /api/assistant/execute。
// 執行結果一律以後端回傳為準，不採信模型自己說的「已完成」。
function _aiActionCard(actions) {
    const list = h('ul', { class: 'ai-actions' }, actions.map((a) => h('li', { text: a.summary })));
    const confirmBtn = h('button', { type: 'button', class: 'btn btn-primary btn-sm', text: '確認執行' });
    const cancelBtn = h('button', { type: 'button', class: 'btn btn-outline btn-sm', text: '取消' });
    const status = h('div', { class: 'ai-meta w-muted' });
    const card = h('div', { class: 'ai-msg ai-assistant' },
        h('div', { class: 'ai-bubble ai-action-card' }, list, h('div', { class: 'ai-action-btns' }, confirmBtn, cancelBtn)),
        status);
    const done = (text) => { confirmBtn.remove(); cancelBtn.remove(); status.textContent = text; };
    cancelBtn.addEventListener('click', () => done('已取消，沒有寫入任何資料'));
    confirmBtn.addEventListener('click', async () => {
        confirmBtn.disabled = cancelBtn.disabled = true;
        status.textContent = '執行中…';
        try {
            const r = await authFetch('/api/assistant/execute', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ actions }),
            });
            const d = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`);
            done('');
            d.results.forEach((x) => _aiBubble(x.ok ? 'assistant' : 'error', (x.ok ? '✓ ' : '✕ ') + x.message, '系統執行結果'));
            if (typeof loadGoals === 'function' && d.results.some((x) => x.ok)) loadGoals();
        } catch (e) {
            confirmBtn.disabled = cancelBtn.disabled = false;
            status.textContent = '執行失敗：' + (e.message || '未知錯誤');
        }
    });
    const log = document.getElementById('ai-log');
    log.append(card);
    log.scrollTop = log.scrollHeight;
}
