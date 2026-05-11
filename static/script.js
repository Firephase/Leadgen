/* ── Helpers ───────────────────────────────────────────────────────────────── */
function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function api(method, path, body) {
  const opts = { method, headers: { 'Content-Type': 'application/json' } };
  if (body !== undefined) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || 'Ошибка сервера');
  return data;
}

function showError(id, msg) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = msg;
  el.classList.remove('hidden');
}

function hideError(id) {
  const el = document.getElementById(id);
  if (el) el.classList.add('hidden');
}

function setLoading(btn, loading) {
  btn.disabled = loading;
  if (loading) btn.dataset.orig = btn.textContent;
  btn.textContent = loading ? 'Подождите...' : btn.dataset.orig;
}

function formatDate(ts) {
  if (!ts) return '—';
  const d = new Date(ts.replace(' ', 'T') + 'Z');
  return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/* ── Auth (index.html) ─────────────────────────────────────────────────────── */
const Auth = {
  showStep(id) {
    ['step-credentials', 'step-code', 'step-2fa'].forEach(s => {
      const el = document.getElementById(s);
      if (el) el.classList.toggle('hidden', s !== id);
    });
  },

  async sendCode() {
    hideError('err-credentials');
    const btn = event.target;
    const api_id = document.getElementById('api-id')?.value.trim();
    const api_hash = document.getElementById('api-hash')?.value.trim();
    const phone = document.getElementById('phone')?.value.trim();
    if (!api_id || !api_hash || !phone) {
      showError('err-credentials', 'Заполните все поля');
      return;
    }
    setLoading(btn, true);
    try {
      await api('POST', '/api/auth/init', { api_id, api_hash, phone });
      Auth.showStep('step-code');
      setTimeout(() => document.getElementById('code')?.focus(), 100);
    } catch (e) {
      showError('err-credentials', e.message);
    } finally {
      setLoading(btn, false);
    }
  },

  async verifyCode() {
    hideError('err-code');
    const btn = event.target;
    const code = document.getElementById('code')?.value.trim();
    if (!code) { showError('err-code', 'Введите код'); return; }
    setLoading(btn, true);
    try {
      const data = await api('POST', '/api/auth/verify', { code });
      if (data.status === '2fa_required') {
        Auth.showStep('step-2fa');
        setTimeout(() => document.getElementById('password-2fa')?.focus(), 100);
      } else {
        window.location.href = '/dashboard';
      }
    } catch (e) {
      showError('err-code', e.message);
    } finally {
      setLoading(btn, false);
    }
  },

  async verify2FA() {
    hideError('err-2fa');
    const btn = event.target;
    const password = document.getElementById('password-2fa')?.value;
    if (!password) { showError('err-2fa', 'Введите пароль'); return; }
    setLoading(btn, true);
    try {
      await api('POST', '/api/auth/2fa', { password });
      window.location.href = '/dashboard';
    } catch (e) {
      showError('err-2fa', e.message);
    } finally {
      setLoading(btn, false);
    }
  },

  back() {
    hideError('err-code');
    Auth.showStep('step-credentials');
  }
};

/* Enter key support for auth inputs */
document.addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  const visible = id => document.getElementById(id) && !document.getElementById(id).classList.contains('hidden');
  if (visible('step-credentials')) Auth.sendCode();
  else if (visible('step-code')) Auth.verifyCode();
  else if (visible('step-2fa')) Auth.verify2FA();
});

/* ── Dashboard ─────────────────────────────────────────────────────────────── */
const Dashboard = {
  _pollTimer: null,
  _scanning: false,

  async init() {
    if (!document.getElementById('tab-scan')) return; // not on dashboard
    try {
      const st = await api('GET', '/api/auth/status');
      if (!st.authenticated) { window.location.href = '/'; return; }
      if (st.phone) document.getElementById('user-phone').textContent = st.phone;
    } catch {
      window.location.href = '/';
      return;
    }
    await Dashboard.loadGroups();
    await Dashboard.loadKeywords();
    await Dashboard.loadChatList();
  },

  async logout() {
    try { await api('POST', '/api/auth/logout'); } catch {}
    window.location.href = '/';
  },

  switchTab(tab) {
    document.querySelectorAll('.tab-content').forEach(el => el.classList.add('hidden'));
    document.querySelectorAll('.tab-btn').forEach(btn => btn.classList.remove('active'));
    document.getElementById('tab-' + tab)?.classList.remove('hidden');
    document.querySelector(`[data-tab="${tab}"]`)?.classList.add('active');
    if (tab === 'analytics') Dashboard.loadAnalytics();
  },

  async loadGroups() {
    const sel = document.getElementById('target-group');
    if (!sel) return;
    sel.innerHTML = '<option value="">— Загрузка... —</option>';
    try {
      const data = await api('GET', '/api/groups');
      sel.innerHTML = '<option value="">— Выберите группу —</option>';
      data.groups.forEach(g => {
        const opt = document.createElement('option');
        opt.value = g.id;
        opt.textContent = `${g.type === 'channel' ? '📢' : '👥'} ${g.name}`;
        sel.appendChild(opt);
      });
    } catch (e) {
      sel.innerHTML = '<option value="">Ошибка загрузки</option>';
    }
  },

  async loadKeywords() {
    const ta = document.getElementById('keywords-area');
    if (!ta) return;
    try {
      const data = await api('GET', '/api/keywords');
      ta.value = data.keywords.join('\n');
    } catch {}
  },

  async saveKeywords() {
    const ta = document.getElementById('keywords-area');
    if (!ta) return;
    const words = ta.value.split('\n').map(w => w.trim()).filter(Boolean);
    try {
      await api('POST', '/api/keywords', { keywords: words });
      const msg = document.getElementById('kw-save-msg');
      if (msg) {
        msg.classList.remove('hidden');
        setTimeout(() => msg.classList.add('hidden'), 2000);
      }
    } catch (e) {
      alert('Ошибка сохранения: ' + e.message);
    }
  },

  async loadChatList() {
    const preview = document.getElementById('chat-list-preview');
    const badge = document.getElementById('chat-count-badge');
    if (!preview) return;
    try {
      const data = await api('GET', '/api/chats');
      const chats = data.chats || [];
      if (badge) {
        badge.textContent = chats.length;
        badge.classList.toggle('hidden', chats.length === 0);
      }
      if (chats.length === 0) {
        preview.innerHTML = '<p class="empty-hint">Список не загружен — будет использован только глобальный поиск</p>';
        return;
      }
      const shown = chats.slice(0, 50);
      const rest = chats.length - shown.length;
      preview.innerHTML =
        shown.map(c => `<span class="chat-tag">${c}</span>`).join('') +
        (rest > 0 ? `<span class="chat-tag-more">+${rest} ещё</span>` : '');
    } catch {}
  },

  async uploadChatFile(input) {
    const file = input.files[0];
    if (!file) return;
    const msg = document.getElementById('chat-upload-msg');
    try {
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch('/api/chats/upload', { method: 'POST', body: formData });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Ошибка');
      if (msg) {
        msg.textContent = `✓ Загружено ${data.count} чатов`;
        msg.classList.remove('hidden');
        setTimeout(() => msg.classList.add('hidden'), 3000);
      }
      await Dashboard.loadChatList();
    } catch (e) {
      if (msg) {
        msg.textContent = '✗ Ошибка: ' + e.message;
        msg.classList.remove('hidden');
        setTimeout(() => msg.classList.add('hidden'), 4000);
      }
    }
    input.value = '';
  },

  async clearChatList() {
    try {
      await api('POST', '/api/chats/clear');
      await Dashboard.loadChatList();
    } catch (e) {
      alert('Ошибка: ' + e.message);
    }
  },

  async toggleScan() {
    if (Dashboard._scanning) {
      await Dashboard.stopScan();
    } else {
      await Dashboard.startScan();
    }
  },

  async startScan() {
    const target_group = document.getElementById('target-group')?.value;
    if (!target_group) { alert('Выберите целевую группу'); return; }

    const limit = parseInt(document.getElementById('limit-slider')?.value || '50');
    const skip_duplicates = document.getElementById('skip-duplicates')?.checked ?? true;
    const date_from = document.getElementById('date-from')?.value || '';

    try {
      await Dashboard.saveKeywords();
      await api('POST', '/api/scan/start', { target_group, limit, skip_duplicates, date_from });
      Dashboard._scanning = true;
      Dashboard._updateScanBtn();
      const idleHint = document.getElementById('scan-idle-hint');
      if (idleHint) idleHint.style.display = 'none';
      Dashboard._startPolling();
    } catch (e) {
      alert('Ошибка запуска: ' + e.message);
    }
  },

  async stopScan() {
    try { await api('POST', '/api/scan/stop'); } catch {}
    Dashboard._scanning = false;
    Dashboard._updateScanBtn();
    Dashboard._stopPolling();
  },

  _updateScanBtn() {
    const btn = document.getElementById('btn-scan');
    if (!btn) return;
    if (Dashboard._scanning) {
      btn.textContent = '⏹ Остановить';
      btn.classList.add('scanning');
    } else {
      btn.textContent = '▶ Запустить сканирование';
      btn.classList.remove('scanning');
    }
  },

  _startPolling() {
    Dashboard._pollTimer = setInterval(Dashboard._poll, 2000);
  },

  _stopPolling() {
    if (Dashboard._pollTimer) {
      clearInterval(Dashboard._pollTimer);
      Dashboard._pollTimer = null;
    }
  },

  async _poll() {
    try {
      const [s, m] = await Promise.all([
        api('GET', '/api/scan/status'),
        api('GET', '/api/scan/messages'),
      ]);

      document.getElementById('prog-forwarded').textContent = s.forwarded ?? 0;
      document.getElementById('prog-scanned').textContent = s.scanned ?? 0;

      const phaseEl = document.getElementById('prog-phase');
      if (phaseEl) phaseEl.textContent = s.phase || '';

      const kwRow = document.getElementById('prog-keyword-row');
      const kwEl = document.getElementById('prog-keyword');
      if (s.current_keyword) {
        kwEl.textContent = s.current_keyword;
        if (kwRow) kwRow.style.display = '';
      } else {
        if (kwRow) kwRow.style.display = 'none';
      }

      const idleHint = document.getElementById('scan-idle-hint');
      if (idleHint) idleHint.style.display = s.running ? 'none' : '';

      const errEl = document.getElementById('prog-error');
      if (s.error) {
        errEl.textContent = 'Ошибка: ' + s.error;
        errEl.classList.remove('hidden');
      } else {
        errEl.classList.add('hidden');
      }

      Dashboard._renderMessages(m.messages || []);

      if (!s.running && Dashboard._scanning) {
        Dashboard._scanning = false;
        Dashboard._updateScanBtn();
        Dashboard._stopPolling();
        Dashboard.loadAnalytics();
        const idleHint = document.getElementById('scan-idle-hint');
        if (idleHint) idleHint.style.display = '';
      }
    } catch {}
  },

  _renderMessages(messages) {
    const list = document.getElementById('found-messages-list');
    const badge = document.getElementById('msg-count-badge');
    if (!list) return;

    if (!messages || messages.length === 0) {
      list.innerHTML = '<p class="empty-hint">Сообщения появятся здесь во время сканирования</p>';
      if (badge) badge.classList.add('hidden');
      return;
    }

    if (badge) {
      badge.textContent = messages.length;
      badge.classList.remove('hidden');
    }

    // Рендерим только если изменилось количество
    if (list.dataset.count === String(messages.length)) return;
    list.dataset.count = messages.length;

    // Показываем последние сообщения сверху
    const reversed = [...messages].reverse();
    list.innerHTML = reversed.map(msg => {
      const text = msg.text.length > 220 ? msg.text.slice(0, 220) + '…' : msg.text;
      const fwd = msg.forwarded
        ? '<span class="msg-badge-fwd">✓ переслано</span>'
        : '<span class="msg-badge-pending">ожидает</span>';
      return `<div class="msg-card ${msg.forwarded ? 'msg-card-done' : ''}">
        <div class="msg-card-header">
          <span class="msg-chat">${escapeHtml(msg.chat)}</span>
          ${fwd}
        </div>
        <div class="msg-text">${escapeHtml(text)}</div>
      </div>`;
    }).join('');
  },

  clearFoundMessages() {
    const list = document.getElementById('found-messages-list');
    const badge = document.getElementById('msg-count-badge');
    if (list) {
      list.innerHTML = '<p class="empty-hint">Сообщения появятся здесь во время сканирования</p>';
      list.dataset.count = '0';
    }
    if (badge) badge.classList.add('hidden');
  },

  async loadAnalytics() {
    try {
      const data = await api('GET', '/api/analytics');
      document.getElementById('stat-total').textContent = data.total_forwarded ?? 0;
      document.getElementById('stat-today').textContent = data.forwarded_today ?? 0;

      const kwData = await api('GET', '/api/keywords');
      document.getElementById('stat-keywords').textContent = kwData.keywords?.length ?? 0;

      const list = document.getElementById('recent-list');
      if (!list) return;
      if (!data.recent || data.recent.length === 0) {
        list.innerHTML = '<p class="empty-hint">Нет данных</p>';
        return;
      }
      list.innerHTML = data.recent.map(ts =>
        `<div class="recent-item">
          <span class="recent-item-target">Пересылка</span>
          <span class="recent-item-ts">${formatDate(ts)}</span>
        </div>`
      ).join('');
    } catch {}
  }
};

/* ── Init ──────────────────────────────────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  Dashboard.init();
});
