/** Absolute Axis - AI 文件：摘要、翻譯、問答（本機 Ollama）。從私有雲的「⋯」選單打開。 */
const AiDocs = {
    EXTS: ['.txt', '.md', '.log', '.csv', '.json', '.xml', '.yml', '.yaml', '.ini', '.py', '.js', '.html', '.css', '.srt', '.vtt', '.rtf', '.docx', '.pdf'],
    can(f) { return !f.is_dir && axisCan('ai_docs') && this.EXTS.includes((f.ext || '').toLowerCase()); },
    open(file, space) {
        let id = null, closed = false;
        const what = cxSelect([['summary', '摘要重點'], ['translate', '翻譯'], ['ask', '問問題']], 'summary');
        const lang = cxSelect([['zh', '繁體中文'], ['en', '英文'], ['ja', '日文']], 'zh');
        const q = sxInput('', { maxlength: '500', placeholder: '例如：付款期限是哪一天？' });
        const lf = cxField('翻譯成', lang), qf = cxField('問題', q);
        const sync = () => { lf.hidden = what.value !== 'translate'; qf.hidden = what.value !== 'ask'; q.required = what.value === 'ask'; };
        what.onchange = sync;
        sync();
        const state = h('p', { class: 'w-muted', role: 'status' }), out = h('div', { class: 'ai-out', hidden: true }), src = h('details', { class: 'ai-src', hidden: true });
        const go = h('button', { type: 'submit', class: 'btn btn-sm btn-primary', text: '開始' }), stop = cxBtn('取消', () => cloudApi(`/api/ai-docs/${id}/cancel`, undefined, 'POST').catch(() => {})), copy = cxBtn('複製結果', async () => { try { await navigator.clipboard.writeText(out.textContent); toastText('已複製', 'success'); } catch (_) { toastText('瀏覽器不允許複製，請手動選取', 'error'); } });
        const busy = (on) => { go.disabled = on; stop.hidden = !on; };
        stop.hidden = copy.hidden = true;
        const poll = async () => {
            const j = await cloudApi(`/api/ai-docs/${id}`);
            if (closed) return;
            if (j.answer) { out.hidden = false; out.textContent = j.answer; }
            if (['wait', 'run'].includes(j.status)) { state.textContent = j.status === 'wait' ? '排隊中…' : `處理中${j.total > 1 ? `（${j.done}／${j.total} 段）` : ''}，可能要幾分鐘…`; return void setTimeout(() => poll().catch(fail), 1500); }
            busy(false);
            copy.hidden = !j.answer;
            state.textContent = { done: `${j.cut ? '文件很長，只處理了前面一部分。' : ''}AI 可能出錯，重要內容請核對原文。`, failed: j.message, cancelled: '已取消' }[j.status];
            src.hidden = !j.sources.length;
            src.replaceChildren(h('summary', { text: '參考的段落' }), ...j.sources.map((s) => h('blockquote', { text: s })));
        };
        const fail = (err) => { busy(false); state.textContent = err.message; };
        const dlg = cxDialog(`AI 文件：${file.name || file.path.split('/').pop()}`, h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            busy(true);
            out.hidden = src.hidden = copy.hidden = true;
            state.textContent = '送出中…';
            try { id = (await cloudApi('/api/ai-docs', { path: file.path, space, action: what.value, lang: lang.value, question: q.value.trim() })).id; await poll(); } catch (err) { fail(err); }
        } }, cxField('要做什麼', what), lf, qf, h('div', { class: 'sx-acts' }, go, stop, copy), state, out, src, h('p', { class: 'w-muted', text: '使用這台伺服器上的模型，文件不會送到外部服務。' })));
        dlg.classList.add('wide');
        dlg.addEventListener('close', () => { closed = true; if (go.disabled && id) cloudApi(`/api/ai-docs/${id}/cancel`, undefined, 'POST').catch(() => {}); });
    },
};
window.AiDocs = AiDocs;
