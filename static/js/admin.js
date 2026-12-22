// Absolute Axis - Administration Module
window.allUsersCache = [];
let currentFilter = 'all';

async function loadUsers() {
    try {
        const res = await authFetch('/api/admin/users');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        window.allUsersCache = await res.json();
    } catch (e) {
        document.getElementById('user-table-body')?.replaceChildren(axisState('error', '讀不到成員清單', '', { retry: loadUsers }));
        return;
    }
    renderUsers();
    loadDeployStatus();
}
window.loadUsers = loadUsers;

// 自動部署狀態（docs/specs/auto-deploy.md 第 6 節）：commit 標題來自 git，一律 textContent
const _DEPLOY_RESULT = {
    deployed: ['ok', '部署成功'], tests_failed: ['bad', '測試失敗，未部署'],
    deploy_failed_rolled_back: ['warn', '啟動失敗，已回到舊版'], rollback_failed: ['bad', '回退失敗，需要人工處理'],
    update_failed: ['bad', '更新失敗'], dirty_worktree: ['warn', '伺服器有未提交修改，已暫停'],
    not_fast_forward: ['warn', '伺服器版本分岔，已暫停'], fetch_failed: ['warn', '連不到 GitHub'],
};

function _fmtDeployTime(iso) {
    const d = iso ? new Date(iso) : null;
    return d && !isNaN(d) ? d.toLocaleString('zh-TW', { hour12: false }) : '—';
}

async function loadDeployStatus() {
    const box = document.getElementById('admin-deploy-status');
    if (!box) return;
    let data = null;
    try {
        const res = await authFetch('/api/admin/deploy-status');
        if (res.ok) data = await res.json();
    } catch (e) { data = null; }
    if (!data) { box.replaceChildren(); return; }
    const rows = [];
    if (!data.enabled) {
        rows.push(h('div', { class: 'ios-row static' }, h('span', { class: 'ios-label ios-muted', text: '自動部署未啟用' })));
    } else {
        const c = data.last_deployed_commit;
        rows.push(h('div', { class: 'ios-row static' },
            h('span', { class: 'row-main' },
                h('b', { text: '最後部署' }),
                h('span', { text: c ? `${c.slice(0, 7)} ${data.last_deployed_subject || ''}`.trim() : '尚未自動部署過' })),
            h('span', { class: 'ios-muted', text: _fmtDeployTime(data.last_deployed_at) })));
        const a = data.last_attempt;
        if (a && a.result !== 'deployed') {
            const [tone, label] = _DEPLOY_RESULT[a.result] || ['muted', a.result];
            rows.push(h('div', { class: 'ios-row static' },
                h('span', { class: 'row-main' },
                    h('b', { text: '最近一次嘗試' }),
                    h('span', { text: `${(a.commit || '').slice(0, 7)} ${a.subject || ''}`.trim() || '—' })),
                h('span', { class: `pill ${tone}`, text: label }),
                h('span', { class: 'ios-muted', text: _fmtDeployTime(a.at) })));
        }
    }
    box.replaceChildren(...rows);
}
window.loadDeployStatus = loadDeployStatus;

const _ADMIN_STATUS = {
    Approved: ['ok', '已核准'], Pending: ['warn', '等待中'], Rejected: ['bad', '已拒絕'],
};

// 帳號名稱來自註冊表單（任何人都能申請）：一律 textContent＋事件綁定，不插入 HTML（見 app/naming.py）
function renderUsers() {
    const list = document.getElementById('user-table-body');
    if (!list) return;
    const users = window.allUsersCache || [];
    const pending = users.filter((u) => (u.status || 'Approved') === 'Pending').length;
    const count = document.getElementById('admin-pending-count');
    if (count) { count.textContent = String(pending); count.hidden = pending === 0; }

    const filtered = users.filter((u) => currentFilter === 'all'
        || (u.status || 'Approved').toLowerCase() === currentFilter.toLowerCase());
    if (!filtered.length) {
        list.replaceChildren(axisState('empty', currentFilter === 'Pending' ? '沒有等待核准的申請' : '沒有符合的成員'));
        return;
    }
    const me = localStorage.getItem('axis_user');
    list.replaceChildren(...filtered.map((u) => {
        const status = u.status || 'Approved';
        const [tone, label] = _ADMIN_STATUS[status] || ['muted', status];
        const isAdmin = u.role === 'Administrator';
        const quotaGb = Math.round((u.quota_bytes || 0) / 1073741824);
        const ava = h('img', { class: 'row-avatar', alt: '' });
        ava.src = u.avatar || ('https://api.dicebear.com/7.x/avataaars/svg?seed=' + encodeURIComponent(u.username));
        const actions = h('span', { class: 'row-actions' });
        if (status === 'Pending') {
            actions.append(
                h('button', { type: 'button', class: 'btn btn-primary btn-sm', text: '核准', onclick: () => approveUser(u.username) }),
                h('button', { type: 'button', class: 'btn btn-outline btn-sm', text: '拒絕', onclick: () => rejectUser(u.username) }));
        }
        actions.append(h('button', { type: 'button', class: 'btn btn-outline btn-sm', text: '編輯',
            onclick: () => editUser(u.username, u.role, quotaGb) }));
        if (u.username !== me) {
            actions.append(h('button', { type: 'button', class: 'btn btn-danger btn-sm', text: '刪除', onclick: () => deleteUser(u.username) }));
        }
        return h('div', { class: 'ios-row static user-row' },
            ava,
            h('span', { class: 'row-main' },
                h('b', { text: u.username }),
                h('span', { text: `${isAdmin ? '管理員' : '會員'} · 儲存空間 ${((u.quota_bytes || 0) / 1073741824).toFixed(1)} GB` })),
            h('span', { class: `pill ${tone}`, text: label }),
            actions);
    }));
}
window.renderUsers = renderUsers;

function filterUsers(status, btn) {
    currentFilter = status;
    document.querySelectorAll('.admin-tab').forEach((t) =>
        t.setAttribute('aria-pressed', String(t === btn || t.dataset.filter === status)));
    renderUsers();
}
window.filterUsers = filterUsers;

async function _adminUpdate(username, status, okText, tone) {
    const res = await authFetch('/api/admin/update_user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_user: username, status })
    });
    if (res.ok) {
        toastText(`${okText}「${username}」`, tone);
        loadUsers();
    } else {
        const err = await res.json().catch(() => ({}));
        toastText(`操作失敗：${err.detail || '未知錯誤'}`, 'error');
    }
}

async function approveUser(username) {
    if (!(await axisAsk({ title: `核准「${username}」？`, message: '核准後對方就能登入 Absolute Axis。', ok: '核准' }))) return;
    await _adminUpdate(username, 'Approved', '已核准', 'success');
}
window.approveUser = approveUser;

async function rejectUser(username) {
    if (!(await axisAsk({ title: `拒絕「${username}」的申請？`, ok: '拒絕', danger: true }))) return;
    await _adminUpdate(username, 'Rejected', '已拒絕', 'warning');
}
window.rejectUser = rejectUser;


async function confirmCreateUser() {
    const u = document.getElementById('new-user-name').value;
    const p = document.getElementById('new-user-pass').value;
    const r = document.getElementById('new-user-role').value;
    const q = document.getElementById('new-user-quota').value;
    if (!u || !p) return toastText("請填寫帳號與密碼", "error");
    
    const res = await authFetch('/api/admin/create_user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: u, password: p, role: r, quota_gb: parseInt(q) })
    });
    
    if (res.ok) {
        toastText("帳號已建立", "success");
        document.getElementById('modal-create-user').style.display = 'none';
        loadUsers();
    } else {
        const err = await res.json();
        toastText("建立失敗：" + (err.detail || "未知錯誤"), "error");
    }
}

let editingUser = "";
function editUser(u, r, q) {
    editingUser = u;
    document.getElementById('target-user-name').textContent = u;
    document.getElementById('admin-user-role').value = r;
    document.getElementById('admin-user-quota').value = q || 1;
    document.getElementById('modal-admin-edit').style.display = 'flex';
}

async function confirmAdminEdit() {
    const p = document.getElementById('admin-user-pass').value;
    const r = document.getElementById('admin-user-role').value;
    const q = document.getElementById('admin-user-quota').value;
    const res = await authFetch('/api/admin/update_user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_user: editingUser, new_pass: p, new_role: r, quota_gb: parseInt(q) })
    });
    if (res.ok) {
        toastText("變更已儲存", "success");
        document.getElementById('modal-admin-edit').style.display = 'none';
        loadUsers();
    }
}

async function saveProfile() {
    const name = document.getElementById('edit-name').value;
    const pass = document.getElementById('edit-pass').value;
    const res = await authFetch('/api/user/update_profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ new_name: name, new_pass: pass })
    });
    if (res.ok) {
        const data = await res.json();
        if (data.new_username && data.new_username !== localStorage.getItem('axis_user')) {
            // 登入憑證綁舊名稱：改名後請用新名稱重新登入（以前這裡把名稱寫進 axis_token，等於默默登出）
            localStorage.removeItem('axis_token');
            localStorage.setItem('axis_user', data.new_username);
            toastText("名稱已更新，請用新名稱重新登入", "success");
            setTimeout(() => location.reload(), 1200);
            return;
        }
        location.reload();
    } else {
        const err = await res.json().catch(() => ({}));
        toastText("修改失敗：" + (err.detail || "未知錯誤"), "error");
    }
}

window.saveAvatar = async function() {
    const ava = document.getElementById('edit-ava').value.trim();
    const res = await authFetch('/api/user/update_profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ avatar: ava })
    });
    
    if (res.ok) {
        // 核心修正：不論是否為空，皆同步 localStorage 確保快取一致性
        localStorage.setItem('axis_avatar', ava);
        toastText("頭像已更新", "success");
        location.reload();
    } else {
        toastText("更新失敗，請檢查網路或圖片網址", "error");
    }
}

async function deleteUser(username) {
    if (!(await axisAsk({ title: `永久刪除「${username}」？`, ok: '刪除', danger: true,
        message: '會清除這個成員的所有資料與 NAS 儲存空間，無法復原。' }))) return;
    const res = await authFetch(`/api/admin/users/${encodeURIComponent(username)}`, {
        method: 'DELETE'
    });
    if (res.ok) {
        toastText(`已刪除「${username}」`, 'success');
        loadUsers();
    } else {
        const err = await res.json().catch(() => ({}));
        toastText(`刪除失敗：${err.detail || '未知錯誤'}`, 'error');
    }
}
window.deleteUser = deleteUser;

