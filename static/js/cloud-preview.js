/**
 * Absolute Axis - 私有雲檔案預覽
 * 圖片、影片、聲音、PDF 用短效票證網址直接給瀏覽器（影片可邊下載邊播）；文字只讀前 1 MB。
 * 檔名與內容一律 textContent，不組 HTML。
 */
const CloudPreview = {
    TEXT_LIMIT: 1024 * 1024,
    TEXT_EXT: ['.txt', '.md', '.log', '.csv', '.json', '.xml', '.yml', '.yaml', '.toml', '.ini', '.conf', '.py', '.js', '.ts', '.html', '.css',
        '.svg', '.c', '.cpp', '.h', '.java', '.go', '.rs', '.sh', '.bat', '.ps1', '.sql', '.srt', '.vtt'],
    seq: 0,
    lastFocus: null,
    list: [],
    file: null,

    async ticket(path, space = '') {
        const res = await authFetch('/api/nas/ticket', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path, space }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || '讀不到檔案');
        return data;
    },

    /** list：同一個畫面的其他檔案，可用左右鍵切換 */
    async open(file, list = this.list) {
        const modal = document.getElementById('modal-preview');
        if (!modal || !file) return;
        Object.assign(this, { file, list });
        const at = list.indexOf(file);
        document.getElementById('preview-pos').textContent = at >= 0 && list.length > 1 ? `${at + 1} / ${list.length}` : '';
        document.getElementById('preview-prev').hidden = document.getElementById('preview-next').hidden = at < 0 || list.length < 2;
        const seq = ++this.seq;
        const fresh = modal.style.display !== 'flex';
        if (fresh) this.lastFocus = document.activeElement;
        document.getElementById('preview-filename').textContent = file.path.split('/').pop();
        modal.style.display = 'flex';
        if (fresh) modal.querySelector('[data-close]').focus();
        this.show('loading', h('div', { class: 'pv-bar', 'aria-hidden': 'true' }, h('i')), h('p', { class: 'pv-note', role: 'status', text: '正在讀取檔案…' }));

        const ext = (file.ext || '').toLowerCase();
        try {
            if (this.TEXT_EXT.includes(ext)) return await this.openText(file, seq);
            const t = await this.ticket(file.path, file.space);
            if (seq !== this.seq) return;
            this.openMedia(file, t, seq);
        } catch (err) {
            if (seq === this.seq) this.fail(file, err.message);
        }
    },

    /** 換掉預覽區內容；kind 決定襯底（stage.css） */
    show(kind, ...nodes) {
        const box = document.getElementById('preview-content');
        box.dataset.kind = kind;
        box.replaceChildren(...nodes);
    },

    openMedia(file, { url, mime }, seq) {
        const kind = (mime || '').split('/')[0];
        const name = file.path.split('/').pop();
        const broken = (msg) => () => { if (seq === this.seq) this.fail(file, msg, false); };
        if (kind === 'image') {
            const img = h('img', { alt: name, onerror: broken('圖片檔可能損壞，瀏覽器無法顯示') });
            img.onload = () => { if (seq === this.seq) this.show('image', img); };  // 讀完才換掉「讀取中」，不會先看到一片黑
            img.src = url;
        } else if (kind === 'video') {
            this.show('video', h('video', { src: url, controls: true, autoplay: true, playsinline: true, onerror: broken('瀏覽器不支援這個影片的編碼，請下載後播放') }));
        } else if (kind === 'audio') {
            this.show('audio', h('p', { class: 'pv-note', text: name }), h('audio', { src: url, controls: true, autoplay: true, onerror: broken('瀏覽器不支援這個聲音格式，請下載後播放') }));
        } else if (mime === 'application/pdf') {
            this.show('pdf', h('iframe', { src: url, title: name }));
        } else {
            this.fail(file, `這個檔案類型（${file.ext || '沒有副檔名'}）不能線上預覽`, false);
        }
    },

    async openText(file, seq) {
        const q = `path=${encodeURIComponent(file.path)}&space=${encodeURIComponent(file.space || '')}`;
        const res = await authFetch(`/api/nas/download?${q}`, { headers: { Range: `bytes=0-${this.TEXT_LIMIT - 1}` } });
        let text = '';
        let cut = false;
        if (res.status !== 416) {  // 416＝空檔案
            if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || '讀不到檔案');
            const buf = await res.arrayBuffer();
            const total = Number((res.headers.get('Content-Range') || '').split('/')[1]) || buf.byteLength;
            cut = total > buf.byteLength;
            text = this.decode(buf, cut);
        }
        if (seq !== this.seq) return;
        if (!text) return this.show('empty', h('p', { class: 'pv-note', text: '這是空白檔案' }));
        const pre = h('pre', { tabindex: '0', text });
        if (cut) pre.append(h('p', { class: 'pv-note', text: '\n檔案較大，只顯示前 1 MB；完整內容請下載。' }));
        this.show('text', pre);
    },

    /** UTF-8 讀不通就當 Big5（舊的繁中文字檔） */
    decode(buf, cut) {
        try { return new TextDecoder('utf-8', { fatal: true }).decode(buf, { stream: cut }); } catch (_) { /* 往下試 */ }
        try { return new TextDecoder('big5', { fatal: true }).decode(buf, { stream: cut }); } catch (_) { /* 往下 */ }
        return new TextDecoder().decode(buf);
    },

    fail(file, message, retry = true) {
        this.show('message',
            h('p', { text: message, role: 'alert' }),
            h('div', { class: 'dlg-actions' },
                retry ? h('button', { type: 'button', class: 'btn btn-outline', text: '再試一次', onclick: () => this.open(file) }) : null,
                h('button', { type: 'button', class: 'btn btn-primary', text: '下載檔案', onclick: () => this.download() })));
    },

    step(n) {
        const at = this.list.indexOf(this.file);
        if (at >= 0 && this.list.length > 1) this.open(this.list[(at + n + this.list.length) % this.list.length]);
    },
    download() { if (this.file) NASManager.download(this.file.path, this.file.space); },

    close() {
        this.seq++;  // 還在路上的讀取全部作廢
        const modal = document.getElementById('modal-preview');
        if (!modal) return;
        modal.style.display = 'none';
        this.show('empty');  // 影片與聲音停止播放、釋放連線
        if (this.lastFocus && this.lastFocus.isConnected) this.lastFocus.focus();
    },
};
window.CloudPreview = CloudPreview;

document.addEventListener('keydown', (e) => {
    const modal = document.getElementById('modal-preview');
    if (!modal || modal.style.display !== 'flex' || document.querySelector('dialog[open]')) return;
    if (e.key === 'Escape') CloudPreview.close();
    // 影片與聲音的左右鍵留給播放器快轉
    else if (e.key === 'ArrowLeft' && !/^(VIDEO|AUDIO)$/.test(e.target.tagName)) CloudPreview.step(-1);
    else if (e.key === 'ArrowRight' && !/^(VIDEO|AUDIO)$/.test(e.target.tagName)) CloudPreview.step(1);
    else if (e.key === ' ' && e.target === modal.querySelector('[data-close]')) { e.preventDefault(); CloudPreview.close(); }
});
