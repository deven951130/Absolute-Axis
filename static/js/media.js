/** Absolute Axis - 影音中心（/media）：相簿、影音庫、下載中心。檔案都在自己的私有雲，這裡只讀不搬。 */
const mediaPick = { on: false, set: new Set() };
let mediaAlbum = 0;

// ---------- 相簿 ----------
Suite.add('media', { key: 'photos', label: '相簿', feature: 'photos', async load() {
    const [d, albums] = await Promise.all([cloudApi(`/api/media/photos?album=${mediaAlbum}`), cloudApi('/api/media/albums')]);
    const album = albums.find((a) => a.id === mediaAlbum);
    if (mediaAlbum && !album) { mediaAlbum = 0; return this.load(); }
    if (d.pending) { clearTimeout(this.more); this.more = setTimeout(() => !mediaPick.on && Suite.reload(true), 1500); }   // 拍攝時間分批讀
    const go = (id) => { mediaAlbum = id; mediaPick.on = false; mediaPick.set.clear(); Suite.reload(); };
    const list = d.photos.map((p) => ({ path: p.path, ext: p.ext, space: '' }));
    const groups = new Map();
    d.photos.forEach((p, i) => { const k = p.date.slice(0, 7); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(i); });
    const tile = (i) => {
        const p = d.photos[i], name = p.path.split('/').pop();
        const b = h('button', { type: 'button', class: 'ph-tile', 'aria-label': `${name}，${p.date.slice(0, 10)}`, 'aria-pressed': mediaPick.on ? String(mediaPick.set.has(p.path)) : null,
            dataset: CLOUD_THUMB.includes(p.ext) ? { thumb: p.path, space: '', stamp: p.stamp } : {}, onclick: () => {
                if (!mediaPick.on) return CloudPreview.open(list[i], list);
                if (!mediaPick.set.delete(p.path)) mediaPick.set.add(p.path);
                b.setAttribute('aria-pressed', String(mediaPick.set.has(p.path)));
                count.textContent = `已選 ${mediaPick.set.size} 張`;
            } }, h('span', { text: name }));
        return b;
    };
    const count = h('b', { role: 'status', text: `已選 ${mediaPick.set.size} 張` });
    const picked = async (task, ok) => { if (!mediaPick.set.size) return toastText('請先點選照片', 'warning'); if (await Suite.act(task, ok) !== null) { mediaPick.on = false; mediaPick.set.clear(); Suite.reload(); } };
    const addTo = async () => {
        if (!mediaPick.set.size) return toastText('請先點選照片', 'warning');
        const pick = cxSelect([['0', '＋ 新相簿'], ...albums.filter((a) => a.id !== mediaAlbum).map((a) => [String(a.id), a.name])], '0');
        const name = sxInput('', { maxlength: '80', placeholder: '相簿名稱' });
        const nf = cxField('新相簿名稱', name);
        pick.onchange = () => { nf.hidden = pick.value !== '0'; };
        const dlg = cxDialog(`把 ${mediaPick.set.size} 張照片加到相簿`, h('form', { class: 'cd-form', onsubmit: async (e) => {
            e.preventDefault();
            const paths = [...mediaPick.set];
            await picked(() => (pick.value === '0' ? cloudApi('/api/media/albums', { name: name.value.trim() || '未命名相簿', paths }) : cloudApi(`/api/media/albums/${pick.value}/add`, { paths })), (r) => `已加入 ${r.added} 張`);
            dlg.close();
        } }, cxField('相簿', pick), nf, h('button', { type: 'submit', class: 'btn btn-primary', text: '加入' })));
    };
    queueMicrotask(() => requestAnimationFrame(() => CloudThumbs.watch(document.getElementById('view-media'))));
    return [
        h('div', { class: 'ph-albums' }, h('button', { type: 'button', class: 'ph-album', 'aria-pressed': String(!mediaAlbum), onclick: () => go(0) }, h('span', { class: 'ph-cover' }, cloudIcon('<rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="9" cy="9.500" r="1.500"/><path d="M4 16l5-4 4 3 3-2 4 3"/>')), h('b', { text: '全部照片' })),
            ...albums.map((a) => h('button', { type: 'button', class: 'ph-album', 'aria-pressed': String(a.id === mediaAlbum), onclick: () => go(a.id) },
                h('span', { class: 'ph-cover', dataset: a.cover ? { thumb: a.cover, space: '', stamp: 'cover' } : {} }), h('b', { text: a.name }), h('small', { text: `${a.count} 張` })))),
        h('div', { class: 'sx-toolbar' }, h('span', { class: 'w-muted', text: `${album ? album.name : '全部照片'} · ${d.total} 張${d.pending ? `（正在讀取拍攝時間，還有 ${d.pending} 張）` : ''}` }),
            ...(mediaPick.on ? [count, cxBtn('加到相簿', addTo, 'btn-primary'), album && cxBtn('從相簿移除', () => picked(() => cloudApi(`/api/media/albums/${mediaAlbum}/remove`, { paths: [...mediaPick.set] }), '已移除，照片還在原本的資料夾')),
                cxBtn('取消', () => { mediaPick.on = false; mediaPick.set.clear(); Suite.reload(); })]
                : [d.total ? cxBtn('選取', () => { mediaPick.on = true; Suite.reload(); }) : null,
                    album && cxBtn('改名', async () => { const n = await axisAsk({ title: '相簿改名', ok: '改名', input: album.name }); if (n?.trim()) Suite.act(() => cloudApi(`/api/media/albums/${mediaAlbum}/rename`, { name: n.trim() }), '已改名'); }),
                    album && cxBtn('刪除相簿', async () => { if (await axisAsk({ title: `刪除相簿「${album.name}」？`, message: '只刪相簿，照片還在原本的資料夾。', ok: '刪除', danger: true })) { await Suite.act(() => cloudApi(`/api/media/albums/${mediaAlbum}`, undefined, 'DELETE'), '已刪除相簿'); go(0); } }, 'btn-danger')])),
        ...(d.photos.length ? [...groups].map(([month, idx]) => h('section', { class: 'ph-month' }, h('h2', { class: 'card-h', text: `${month.slice(0, 4)} 年 ${Number(month.slice(5))} 月` }), h('div', { class: 'ph-grid' }, ...idx.map(tile))))
            : [axisState('empty', album ? '這本相簿是空的' : '還沒有照片', album ? '' : '把照片上傳到私有雲，這裡會依拍攝時間排好。')]),
    ];
} });

// ---------- 影音庫 ----------
let mediaFind = '';
const mediaTime = (s) => { s = Math.floor(s); const m = Math.floor(s / 60) % 60, hh = Math.floor(s / 3600); return `${hh ? `${hh}:${String(m).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`; };
Suite.add('media', { key: 'videos', label: '影音庫', feature: 'videos', async load() {
    const d = await cloudApi('/api/media/videos');
    const half = (v) => v.position > 10 && v.position < v.duration * 0.95;
    const card = (v) => {
        const name = v.path.split('/').pop().replace(/\.[^.]+$/, '');
        const pic = h('span', { class: 'vd-pic', dataset: { kind: v.kind } }, cloudIcon(v.kind === 'video' ? '<path d="M8 5.500v13l11-6.500z"/>' : '<circle cx="7" cy="18" r="2.500"/><circle cx="17" cy="16" r="2.500"/><path d="M9.500 18V6l10-2v12"/>'));
        if (d.posters && v.kind === 'video') mediaPoster(v.path, pic);
        return h('button', { type: 'button', class: 'vd-card', onclick: () => mediaPlay(v), 'aria-label': `播放 ${name}` }, pic,
            half(v) ? h('span', { class: 'progress-bar' }, h('span', { class: 'progress-fill', style: `width:${v.position / v.duration * 100}%` })) : null,
            h('b', { text: name }), h('small', { text: [half(v) ? `看到 ${mediaTime(v.position)}／${mediaTime(v.duration)}` : NASManager.formatSize(v.size), v.subtitles.length && '有字幕', !v.playable && '瀏覽器可能播不了'].filter(Boolean).join(' · ') }));
    };
    const grid = h('div', { class: 'suite-body' });
    const draw = () => {
        const hit = d.items.filter((v) => v.path.toLowerCase().includes(mediaFind.toLowerCase()));
        const going = hit.filter(half).sort((a, b) => b.watched_at.localeCompare(a.watched_at));
        const sec = (t, list) => (list.length ? h('section', { class: 'ph-month' }, h('h2', { class: 'card-h', text: t }), h('div', { class: 'vd-grid' }, ...list.map(card))) : null);
        grid.replaceChildren(...[sec('繼續看', going), sec('影片', hit.filter((v) => v.kind === 'video')), sec('音樂與聲音', hit.filter((v) => v.kind === 'audio')), hit.length ? null : axisState('empty', mediaFind ? '找不到' : '還沒有影片或音樂', mediaFind ? '' : '把檔案上傳到私有雲就會出現。字幕檔（.srt、.vtt）放在同一個資料夾並取相同檔名。')].filter(Boolean));
    };
    const q = sxInput(mediaFind, { type: 'search', placeholder: '搜尋影片與音樂', 'aria-label': '搜尋影片與音樂', oninput: () => { mediaFind = q.value; draw(); } });
    draw();
    return [h('div', { class: 'sx-toolbar' }, q), grid];
} });
async function mediaPoster(path, box) {
    try { const res = await authFetch(`/api/media/poster?path=${encodeURIComponent(path)}`); if (res.ok) box.replaceChildren(h('img', { alt: '', src: URL.createObjectURL(await res.blob()) })); } catch (_) { /* 沒有封面就用圖示 */ }
}
async function mediaPlay(v) {
    const name = v.path.split('/').pop();
    const el = h(v.kind, { controls: true, autoplay: true, playsinline: true, class: 'vd-player' });
    let last = 0;
    const save = () => { if (el.duration && el.currentTime > 5) { last = Date.now(); return cloudApi('/api/media/progress', { path: v.path, position: el.currentTime, duration: el.duration }).catch(() => {}); } };
    const note = h('p', { class: 'w-muted', role: 'status' });
    const dlg = cxDialog(name, h('div', { class: 'cx-usage' }, el, note), cxBtn('從頭播放', () => { el.currentTime = 0; el.play(); }), cxBtn('下載', () => NASManager.download(v.path)));
    dlg.classList.add('wide');
    el.ontimeupdate = () => { if (Date.now() - last > 10000) save(); };
    el.onpause = save;
    el.onerror = () => { note.textContent = '瀏覽器不支援這個檔案的編碼，請下載後播放。'; };
    el.onloadedmetadata = () => { if (v.position > 10 && v.position < el.duration * 0.95) { el.currentTime = v.position; note.textContent = `從上次的 ${mediaTime(v.position)} 繼續`; } };
    let sub = null;
    dlg.addEventListener('close', async () => { await save(); el.pause(); el.removeAttribute('src'); el.load(); if (sub) URL.revokeObjectURL(sub); if (Suite.current.tab.key === 'videos') Suite.reload(); });
    try {
        if (v.subtitles.length) {
            const res = await authFetch(`/api/media/subtitle?path=${encodeURIComponent(v.path)}`);
            if (res.ok) { sub = URL.createObjectURL(new Blob([await res.text()], { type: 'text/vtt' })); el.append(h('track', { kind: 'subtitles', src: sub, srclang: 'zh-Hant', label: '字幕', default: true })); }
        }
        el.src = (await CloudPreview.ticket(v.path)).url;
    } catch (err) { note.textContent = err.message; }
}

// ---------- 下載中心 ----------
let mediaFolder = '';
Suite.add('media', { key: 'downloads', label: '下載中心', feature: 'downloads', every: 2, async load() {
    const list = await cloudApi('/api/downloads');
    const busy = list.some((d) => ['wait', 'run'].includes(d.status));
    this.every = busy ? 2 : 30;
    const url = sxInput(this.draft || '', { type: 'url', required: true, placeholder: 'https://…', 'aria-label': '檔案網址', oninput: () => { this.draft = url.value; } });
    const where = cxBtn(`存到：${mediaFolder || '我的雲端硬碟'}`, async () => { const p = await CloudPicker.pick('下載到哪個資料夾', '下載'); if (p !== null) { mediaFolder = p; where.textContent = `存到：${p || '我的雲端硬碟'}`; } });
    const STATE = { wait: ['排隊中', 'info'], run: ['下載中', 'info'], done: ['完成', 'ok'], failed: ['失敗', 'bad'], cancelled: ['已取消', 'warn'] };
    return [sxCard('新增下載', null, h('form', { class: 'sx-toolbar', onsubmit: (e) => { e.preventDefault(); Suite.act(async () => { await cloudApi('/api/downloads', { url: url.value.trim(), folder: mediaFolder }); this.draft = ''; url.blur(); }, '已加入下載'); } }, url, where, h('button', { type: 'submit', class: 'btn btn-sm btn-primary', text: '下載' })),
        h('p', { class: 'w-muted', text: '由伺服器直接下載，關掉網頁也會繼續。只支援 http／https 的公開檔案，不能下載內部網路的位址。' })),
    sxCard('下載紀錄', null, ...(list.length ? list.map((d) => h('div', { class: 'cd-item' }, h('div', {}, h('b', { text: d.name || d.source }), h('small', { text: [d.name && d.source, d.message].filter(Boolean).join(' · ') }),
        d.status === 'run' ? h('div', { class: 'progress-bar', role: 'progressbar', 'aria-label': `${d.name || '下載'}進度` }, h('div', { class: 'progress-fill', style: `width:${d.size ? d.received / d.size * 100 : 15}%` })) : null,
        ['run', 'done'].includes(d.status) && h('small', { class: 'num', text: `${NASManager.formatSize(d.received)}${d.size && d.status === 'run' ? ` / ${NASManager.formatSize(d.size)}` : ''}` })),
    sxPill(...STATE[d.status]), ['wait', 'run'].includes(d.status) ? cxBtn('取消', () => Suite.act(() => cloudApi(`/api/downloads/${d.id}/cancel`, undefined, 'POST'))) : cxBtn('清除紀錄', () => Suite.act(() => cloudApi(`/api/downloads/${d.id}`, undefined, 'DELETE'))))) : [h('p', { class: 'w-muted', text: '還沒有下載過' })]))];
} });
