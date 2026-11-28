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
        const lane = d.lane === 'deep' ? '營運／專案' : '伺服器狀態';
        _aiBubble('assistant', d.answer, `${d.model} · ${lane} · ${d.elapsed}s`);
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
