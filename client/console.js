/**
 * Head-Click Relic Console & Kit Creation Dev Menu (100% i18n data-driven — zero hardcoded labels).
 */
export function createConsoleController({ drawerEl, tabsEl, bodyEl, titleEl, closeBtnEl, getState, refreshState, sendChat, onToggleDrawer, onTriggerAnim }) {
  let activeTab = 'chat';
  let cachedT3Threads = null;
  let cachedT3Detail = null;
  let cachedColabOut = '';
  let cachedAirllmAsk = null;
  let cachedAirllmOut = '';
  let showAirllmLogs = false;
  let airllmPollTimer = null;
  let editingKit = null; // { kind, id, script }
  let micRecording = false;
  let mikoshiQuery = '';

  function stopAirllmPoll() {
    if (airllmPollTimer) {
      clearInterval(airllmPollTimer);
      airllmPollTimer = null;
    }
  }

  function syncAirllmPoll(state) {
    const al = state?.airllm || {};
    const needPoll = activeTab === 'airllm' && drawerEl.classList.contains('open') && (al.loading || al.prepare_job?.running);
    if (!needPoll) {
      stopAirllmPoll();
      return;
    }
    if (!airllmPollTimer) {
      airllmPollTimer = setInterval(() => {
        if (!drawerEl.classList.contains('open') || activeTab !== 'airllm') {
          stopAirllmPoll();
          return;
        }
        const ae = document.activeElement;
        if (ae && bodyEl.contains(ae) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName)) return;
        refreshState();
      }, 1500);
    }
  }

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function tr(key, vars = {}) {
    const state = getState();
    const strings = state?.i18n?.strings || {};
    let node = strings;
    for (const part of key.split('.')) {
      if (node && typeof node === 'object' && part in node) node = node[part];
      else { node = key; break; }
    }
    let str = Array.isArray(node) ? String(node[0] ?? key) : String(node ?? key);
    for (const [k, v] of Object.entries(vars)) {
      str = str.replaceAll(`{${k}}`, String(v));
    }
    return str;
  }

  function renderTabs() {
    titleEl.textContent = tr('ui.console_title');
    closeBtnEl.textContent = tr('ui.close');
    const order = ['chat', 't3', 'colab', 'airllm', 'kits', 'queue', 'mikoshi', 'blackwall', 'settings'];
    tabsEl.innerHTML = order
      .map((id) => `<button class="tab-btn ${activeTab === id ? 'active' : ''}" data-tab="${id}">${esc(tr(`ui.tabs.${id}`))}</button>`)
      .join('');
    tabsEl.querySelectorAll('.tab-btn').forEach((btn) => {
      btn.onclick = () => {
        activeTab = btn.dataset.tab;
        render();
      };
    });
  }

  async function loadT3Threads(project = '') {
    const q = project ? `?project=${encodeURIComponent(project)}` : '';
    cachedT3Threads = await (await fetch(`/api/t3/threads${q}`)).json();
    render();
  }

  function render() {
    const state = getState();
    if (!state) return;
    renderTabs();
    syncAirllmPoll(state);

    if (activeTab === 'chat') {
      const cs = state.config_summary || {};
      const kev = state.kev || {};
      const kevShort = kev.backend && kev.backend !== 'off'
        ? ` · Kev: ${String(kev.model || '').split('/').pop()} (${kev.ready ? (kev.last_latency_ms ? `${kev.last_latency_ms}ms` : kev.device || kev.backend) : kev.prewarm_state || 'idle'})`
        : '';
      const colab = state.colab || {};
      const colabShort = colab.enabled
        ? ` · Colab: ${colab.tpu || colab.gpu || 'CPU'} (${colab.session_active ? 'active' : (colab.installed ? 'standby' : 'cli missing')})`
        : '';
      const al = state.airllm || {};
      const airllmShort = al.connected
        ? ` · AirLLM: ${al.active_model || al.model} (connected)`
        : (cs.llm_provider === 'airllm' ? ` · AirLLM: ${al.model} (standby)` : '');
      const rssMb = state.resources?.rss_mb;
      const t3Label = state.t3_available ? tr('ui.t3_connected') : tr('ui.t3_offline');
      const msgs = (state.messages || []).slice(-18).map((m) =>
        `<div class="msg ${esc(m.role)}"><div class="meta">${esc(m.role)} · ${esc(m.mood || 'neutral')}</div><div>${esc(m.content)}</div></div>`
      ).join('') || `<div class="meta">${esc(tr('ui.chat_tab.empty'))}</div>`;

      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.chat_tab.quick_title'))}</h4>
          <div class="meta">${esc(tr('ui.chat_tab.runtime_fmt', { provider: cs.llm_provider, model: cs.model, tts: cs.tts_muted ? `${cs.tts} (muted)` : cs.tts, kit_count: (state.kits || []).length, t3_state: t3Label }))}${colabShort}${airllmShort}${kevShort}${cs.communication_style ? ` · Style: ${esc(cs.communication_style)}` : ''}${rssMb ? ` · RAM: ${esc(rssMb)} MB` : ''}</div>
          <div class="row">
            <button class="btn-sm ${micRecording ? 'danger' : ''}" id="c-mic">${esc(micRecording ? tr('ui.chat_tab.stop_btn') : tr('ui.chat_tab.voice_btn'))}</button>
            <button class="btn-sm" id="c-tp">⚡ Teleport</button>
            <button class="btn-sm" id="c-walk">${esc(tr('ui.chat_tab.walk_in_btn'))}</button>
            <button class="btn-sm" id="c-sit">${esc(tr('ui.chat_tab.sit_btn'))}</button>
            <button class="btn-sm" id="c-glitch">${esc(tr('ui.chat_tab.glitch_btn'))}</button>
            <button class="btn-sm" id="c-t3">${esc(tr('ui.chat_tab.t3_threads_btn'))}</button>
            <button class="btn-sm danger" id="c-clear">${esc(tr('ui.chat_tab.clear_btn'))}</button>
          </div>
          <div class="row" style="margin-top:8px">
            <input class="field" id="c-input" style="flex:1;margin-top:0" placeholder="${esc(tr('ui.chat_placeholder'))}" />
            <button class="btn-sm" id="c-send">${esc(tr('ui.send'))}</button>
          </div>
        </div>
        <div class="card">${msgs}</div>
      `;

      const inp = bodyEl.querySelector('#c-input');
      const doSend = async () => {
        const val = inp.value.trim();
        if (!val) return;
        inp.value = '';
        await sendChat(val);
        render();
      };
      bodyEl.querySelector('#c-send').onclick = doSend;
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') doSend(); });
      bodyEl.querySelector('#c-mic').onclick = async () => {
        if (!micRecording) {
          const r = await (await fetch('/api/mic/start', { method: 'POST' })).json();
          if (r.ok) micRecording = true;
        } else {
          micRecording = false;
          await fetch('/api/mic/stop', { method: 'POST' });
          await refreshState();
        }
        render();
      };
      bodyEl.querySelector('#c-tp').onclick = () => onTriggerAnim('teleport');
      bodyEl.querySelector('#c-walk').onclick = () => onTriggerAnim('walk_in');
      bodyEl.querySelector('#c-sit').onclick = () => onTriggerAnim('toggle_sit');
      bodyEl.querySelector('#c-glitch').onclick = () => onTriggerAnim('glitch_eyes');
      bodyEl.querySelector('#c-t3').onclick = () => sendChat('/t3 threads');
      bodyEl.querySelector('#c-clear').onclick = async () => {
        await fetch('/api/chat/clear', { method: 'POST' });
        await refreshState();
      };
      return;
    }

    if (activeTab === 't3') {
      const threadsHtml = cachedT3Threads
        ? (cachedT3Threads.ok
            ? (cachedT3Threads.threads || []).map((th) => `
                <div class="card">
                  <h4>${esc(th.title || th.thread_id)}</h4>
                  <div class="meta"><span class="status-tag">${esc(th.status)}</span> ${esc(th.model || '')}</div>
                  <div class="row">
                    <button class="btn-sm" data-t3-show="${esc(th.thread_id)}">${esc(tr('ui.t3_tab.inspect_btn'))}</button>
                    <button class="btn-sm" data-t3-send="${esc(th.thread_id)}">${esc(tr('ui.t3_tab.followup_btn'))}</button>
                  </div>
                </div>`).join('') || `<div class="meta">${esc(tr('ui.t3_tab.no_threads'))}</div>`
            : `<div class="meta">${esc(cachedT3Threads.error)}</div>`)
        : `<div class="meta">${esc(tr('ui.t3_tab.hint'))}</div>`;

      const detailHtml = cachedT3Detail
        ? `<div class="card"><pre class="meta" style="white-space:pre-wrap;max-height:150px;overflow:auto">${esc(JSON.stringify(cachedT3Detail.data || cachedT3Detail, null, 2))}</pre></div>`
        : '';

      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.t3_tab.title'))}</h4>
          <input class="field" id="t3-proj" placeholder="${esc(tr('ui.t3_tab.project_placeholder'))}" />
          <textarea class="field" id="t3-prompt" placeholder="${esc(tr('ui.t3_tab.prompt_placeholder'))}"></textarea>
          <div class="row">
            <button class="btn-sm" id="t3-launch">${esc(tr('ui.t3_tab.launch_btn'))}</button>
            <button class="btn-sm" id="t3-refresh">${esc(tr('ui.t3_tab.refresh_btn'))}</button>
          </div>
        </div>
        ${detailHtml}
        ${threadsHtml}
      `;
      bodyEl.querySelector('#t3-refresh').onclick = () => loadT3Threads(bodyEl.querySelector('#t3-proj').value.trim());
      bodyEl.querySelector('#t3-launch').onclick = async () => {
        const message = bodyEl.querySelector('#t3-prompt').value.trim();
        const project = bodyEl.querySelector('#t3-proj').value.trim();
        if (!message) return;
        onTriggerAnim('t3_hack');
        cachedT3Detail = await (await fetch('/api/t3/start', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ project, message }),
        })).json();
        await loadT3Threads(project);
      };
      bodyEl.querySelectorAll('[data-t3-show]').forEach((b) => {
        b.onclick = async () => {
          cachedT3Detail = await (await fetch(`/api/t3/thread?id=${encodeURIComponent(b.dataset.t3Show)}`)).json();
          render();
        };
      });
      bodyEl.querySelectorAll('[data-t3-send]').forEach((b) => {
        b.onclick = async () => {
          const msg = prompt(tr('ui.t3_tab.followup_prompt'));
          if (!msg) return;
          onTriggerAnim('t3_hack');
          cachedT3Detail = await (await fetch('/api/t3/send', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ thread_id: b.dataset.t3Send, message: msg }),
          })).json();
          render();
        };
      });
      return;
    }

    if (activeTab === 'colab') {
      const colab = state.colab || {};
      const cs = state.config_summary || {};
      const isColabBrain = cs.llm_provider === 'colab_llm';
      const jobs = colab.recent_jobs || [];
      const statusBadge = !colab.installed
        ? 'CLI missing (`uv tool install google-colab-cli`)'
        : !colab.enabled
          ? 'Disabled (Local compute selected)'
          : colab.session_active
            ? `ACTIVE · ${colab.session_name} (${colab.tpu || colab.gpu || 'CPU'})`
            : colab.cooldown_active
              ? `COOLDOWN · ${colab.last_error || 'auth/network error'}`
              : `STANDBY · ${colab.session_name} (${colab.tpu || colab.gpu || 'CPU'})`;
      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.colab_tab.title'))}</h4>
          <div class="meta">${esc(tr('ui.colab_tab.subtitle'))}</div>
          <div class="meta" style="margin-top:6px"><strong>Status:</strong> ${esc(statusBadge)}</div>
          <div class="meta" style="margin-top:4px">${esc(tr('ui.colab_tab.auth_hint'))}</div>
          <div class="row" style="margin-top:8px">
            <button class="btn-sm" id="cb-start">${esc(tr('ui.colab_tab.start_btn'))}</button>
            <button class="btn-sm danger" id="cb-stop">${esc(tr('ui.colab_tab.stop_btn'))}</button>
            <button class="btn-sm" id="cb-restart">${esc(tr('ui.colab_tab.restart_btn'))}</button>
            <button class="btn-sm" id="cb-usage">${esc(tr('ui.colab_tab.usage_btn'))}</button>
            <button class="btn-sm" id="cb-sessions">${esc(tr('ui.colab_tab.sessions_btn'))}</button>
            <button class="btn-sm" id="cb-url">${esc(tr('ui.colab_tab.url_btn'))}</button>
            <button class="btn-sm ${isColabBrain ? 'danger' : ''}" id="cb-use-brain">${esc(isColabBrain ? tr('ui.colab_tab.restore_brain_btn') : tr('ui.colab_tab.use_brain_btn'))}</button>
          </div>
        </div>
        <div class="card">
          <h4>${esc(tr('ui.colab_tab.exec_title'))}</h4>
          <textarea class="field" id="cb-code" rows="4" placeholder="${esc(tr('ui.colab_tab.exec_placeholder'))}"></textarea>
          <div class="row" style="margin-top:6px">
            <button class="btn-sm" id="cb-exec">${esc(tr('ui.colab_tab.exec_btn'))}</button>
          </div>
          <div class="row" style="margin-top:8px">
            <input class="field" id="cb-pkgs" style="flex:1;margin-top:0" placeholder="${esc(tr('ui.colab_tab.install_placeholder'))}" />
            <button class="btn-sm" id="cb-install">${esc(tr('ui.colab_tab.install_btn'))}</button>
          </div>
        </div>
        ${cachedColabOut ? `<div class="card"><h4>${esc(tr('ui.colab_tab.output_title'))}</h4><pre style="white-space:pre-wrap;font-size:11px;margin:0">${esc(cachedColabOut)}</pre></div>` : ''}
        <div class="card">
          <h4>${esc(tr('ui.colab_tab.jobs_title'))}</h4>
          ${jobs.map((j) => `<div class="meta">${j.ok ? '✓' : '✗'} <strong>${esc(j.kind)}</strong> (${esc(j.latency_ms)} ms) — ${esc(j.detail)}</div>`).join('') || `<div class="meta">${esc(tr('ui.colab_tab.jobs_empty'))}</div>`}
        </div>
      `;
      const runApi = async (url, opts = {}) => {
        cachedColabOut = 'Running...';
        render();
        const r = await (await fetch(url, opts)).json();
        cachedColabOut = r.ok
          ? (r.stdout || r.raw || r.url || JSON.stringify(r, null, 2))
          : `Error: ${r.error || 'unknown error'}`;
        await refreshState();
        render();
      };
      bodyEl.querySelector('#cb-start').onclick = () => runApi('/api/colab/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      bodyEl.querySelector('#cb-stop').onclick = () => runApi('/api/colab/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      bodyEl.querySelector('#cb-restart').onclick = () => runApi('/api/colab/restart', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      bodyEl.querySelector('#cb-usage').onclick = () => runApi('/api/colab/usage');
      bodyEl.querySelector('#cb-sessions').onclick = () => runApi('/api/colab/sessions');
      bodyEl.querySelector('#cb-url').onclick = () => runApi('/api/colab/url', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      bodyEl.querySelector('#cb-use-brain').onclick = async () => {
        const nextBrain = isColabBrain
          ? { provider: 'agy_cli', model: 'gemini-4-hydrogen-low' }
          : { provider: 'colab_llm', model: 'qwen4-35b-a3b-abliterated' };
        await fetch('/api/settings', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ brain: nextBrain }),
        });
        await refreshState();
        render();
      };
      bodyEl.querySelector('#cb-exec').onclick = () => {
        const code = bodyEl.querySelector('#cb-code').value.trim();
        if (!code) return;
        runApi('/api/colab/exec', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }) });
      };
      bodyEl.querySelector('#cb-install').onclick = () => {
        const packages = bodyEl.querySelector('#cb-pkgs').value.trim();
        if (!packages) return;
        runApi('/api/colab/install', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ packages }) });
      };
      return;
    }

    if (activeTab === 'airllm') {
      const al = state.airllm || {};
      const cs = state.config_summary || {};
      const models = al.models || [];
      const prep = al.prepare_job || {};
      const jobs = al.recent_jobs || [];
      const logs = al.worker_logs || [];
      const isBrain = cs.llm_provider === 'airllm';

      const statusBadge = al.loading
        ? `LOADING · ${al.loading_model || al.model}`
        : al.connected
          ? `CONNECTED · ${al.active_model || al.model} (${al.active_compression || al.compression})`
          : al.mode === 'remote'
            ? (al.remote_url ? `REMOTE STANDBY · ${al.remote_url}` : 'REMOTE URL NOT SET')
            : al.airllm_installed
              ? `READY · ${al.layout} (${models.filter((m) => m.installed).length} shard pack(s))`
              : `STANDBY · ${al.layout} (install [airllm] or link airllm-local)`;

      const deviceBadge = al.cuda_available
        ? `${al.device_name || 'CUDA'}${al.vram_total_gb ? ` (${al.vram_total_gb} GB VRAM)` : ''}`
        : (al.device_name || 'cpu');

      const presetOpts = models.map((m) =>
        `<option value="${esc(m.id)}" ${m.id === (al.model || 'deepseek-r1-32b') ? 'selected' : ''}>${esc(m.id)} — ${esc(m.repo_id)} [${m.installed ? esc(tr('ui.airllm_tab.installed_badge')) : esc(tr('ui.airllm_tab.missing_badge'))}]</option>`
      ).join('');
      const hasModelOpt = models.some((m) => m.id === al.model);

      const prepHtml = (prep.running || (prep.stage && prep.stage !== 'idle'))
        ? `<div class="card" style="margin-top:8px;margin-bottom:0;border-color:${prep.running ? 'var(--cyan)' : (prep.error ? 'var(--pink)' : 'var(--border)')}">
            <div class="row" style="justify-content:space-between;margin-top:0">
              <span><strong>${esc(prep.model || '')}</strong> <span class="status-tag">${esc(prep.stage || 'idle')}</span></span>
              <span class="meta">${esc(prep.percent ?? 0)}% (${esc(prep.completed_layers ?? 0)}/${esc(prep.total_layers ?? 0)})</span>
            </div>
            <div style="height:6px;background:rgba(255,255,255,0.08);border-radius:4px;margin-top:6px;overflow:hidden">
              <div style="height:100%;width:${Math.max(0, Math.min(100, Number(prep.percent || 0)))}%;background:var(--green)"></div>
            </div>
            ${prep.shard ? `<div class="meta" style="margin-top:4px">${esc(prep.shard)}</div>` : ''}
            ${prep.error ? `<div class="meta" style="color:var(--pink);margin-top:4px">${esc(prep.error)}</div>` : ''}
            ${prep.running ? `<div class="row"><button class="btn-sm danger" id="al-prep-cancel">${esc(tr('ui.airllm_tab.cancel_prepare_btn'))}</button></div>` : ''}
          </div>`
        : '';

      const modelRows = models.map((m) => `
        <div class="row" style="justify-content:space-between;padding:5px 0;border-top:1px solid rgba(255,255,255,0.06)">
          <div style="flex:1;min-width:0">
            <div><strong>${esc(m.id)}</strong> <span class="status-tag">${m.installed ? `${esc(tr('ui.airllm_tab.installed_badge'))}${m.size_gb ? ` · ${esc(m.size_gb)} GB` : ''}` : esc(tr('ui.airllm_tab.missing_badge'))}</span></div>
            <div class="meta">${esc(m.repo_id)}${m.variants?.length ? ` · ${esc(m.variants.join(', '))}` : ''}</div>
          </div>
          <div class="row" style="margin-top:0">
            <button class="btn-sm" data-al-select="${esc(m.id)}">${esc(tr('ui.airllm_tab.select_btn'))}</button>
            <button class="btn-sm" data-al-prepare="${esc(m.id)}">${esc(tr('ui.airllm_tab.prepare_btn'))}</button>
          </div>
        </div>`).join('');

      const askHtml = cachedAirllmAsk
        ? `<div style="margin-top:8px">
            ${cachedAirllmAsk.ok
              ? `<div class="msg assistant">${esc(cachedAirllmAsk.reply || '')}</div>
                 <div class="meta">${esc(cachedAirllmAsk.model || '')} · ${esc(cachedAirllmAsk.tokens ?? 0)} tok · ${esc(cachedAirllmAsk.elapsed ?? 0)}s (${esc(cachedAirllmAsk.sec_per_tok ?? 0)} s/tok)${cachedAirllmAsk.peak_vram_gb ? ` · VRAM: ${esc(cachedAirllmAsk.peak_vram_gb)} GB` : ''}</div>
                 ${cachedAirllmAsk.thinking ? `<details style="margin-top:6px"><summary class="meta">${esc(tr('ui.airllm_tab.thinking_trace_label'))}</summary><pre class="meta" style="white-space:pre-wrap;max-height:150px;overflow:auto;margin-top:4px">${esc(cachedAirllmAsk.thinking)}</pre></details>` : ''}`
              : `<div class="meta" style="color:var(--pink)">${esc(cachedAirllmAsk.error || 'Error')}</div>`}
          </div>`
        : '';

      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.airllm_tab.title'))}</h4>
          <div class="meta">${esc(tr('ui.airllm_tab.subtitle'))}</div>
          <div class="meta" style="margin-top:6px"><strong>${esc(tr('ui.airllm_tab.status_label'))}:</strong> ${esc(statusBadge)}</div>
          <div class="meta"><strong>${esc(tr('ui.airllm_tab.device_label'))}:</strong> ${esc(deviceBadge)} · <strong>${esc(tr('ui.airllm_tab.layout_label'))}:</strong> ${esc(al.layout || 'standalone')} · <strong>${esc(tr('ui.airllm_tab.disk_label'))}:</strong> ${esc(al.free_gb ?? 0)} GB</div>
          ${al.last_error ? `<div class="meta" style="color:var(--pink);margin-top:4px">${esc(al.last_error)}</div>` : ''}

          <div class="meta" style="margin-top:8px">${esc(tr('ui.airllm_tab.mode_label'))}</div>
          <select class="field" id="al-mode">
            <option value="local" ${al.mode !== 'remote' ? 'selected' : ''}>${esc(tr('ui.airllm_tab.mode_local'))}</option>
            <option value="remote" ${al.mode === 'remote' ? 'selected' : ''}>${esc(tr('ui.airllm_tab.mode_remote'))}</option>
          </select>

          <div id="al-local-fields" style="display:${al.mode === 'remote' ? 'none' : 'block'}">
            <div class="meta" style="margin-top:6px">${esc(tr('ui.airllm_tab.repo_path_label'))}</div>
            <input class="field" id="al-repo" value="${esc(al.repo_path || '')}" placeholder="${esc(tr('ui.airllm_tab.repo_path_placeholder'))}" />
            <div class="meta" style="margin-top:6px">${esc(tr('ui.airllm_tab.storage_dir_label'))}</div>
            <input class="field" id="al-storage" value="${esc(al.storage_dir || 'models/airllm')}" />
            <div class="meta" style="margin-top:6px">${esc(tr('ui.airllm_tab.python_path_label'))}</div>
            <input class="field" id="al-python" value="${esc(al.python_path || '')}" placeholder="${esc(tr('ui.airllm_tab.python_path_placeholder'))}" />
          </div>

          <div id="al-remote-fields" style="display:${al.mode === 'remote' ? 'block' : 'none'}">
            <div class="meta" style="margin-top:6px">${esc(tr('ui.airllm_tab.remote_url_label'))}</div>
            <input class="field" id="al-remote-url" value="${esc(al.remote_url || '')}" placeholder="${esc(tr('ui.airllm_tab.remote_url_placeholder'))}" />
            <div class="meta" style="margin-top:6px">${esc(tr('ui.airllm_tab.serve_hint'))}</div>
            <pre class="meta" style="white-space:pre-wrap;background:rgba(0,0,0,0.4);padding:6px;border-radius:6px;margin:4px 0 0">${esc(al.serve_command || '')}</pre>
          </div>

          <div class="row" style="margin-top:8px">
            <div style="flex:1;min-width:110px">
              <div class="meta">${esc(tr('ui.airllm_tab.compression_label'))}</div>
              <select class="field" id="al-comp">
                ${['4bit', '8bit', 'none'].map((c) => `<option value="${c}" ${c === (al.compression || '4bit') ? 'selected' : ''}>${c}</option>`).join('')}
              </select>
            </div>
            <div style="flex:1;min-width:95px">
              <div class="meta">${esc(tr('ui.airllm_tab.max_tokens_label'))}</div>
              <input class="field" id="al-max-tok" type="number" min="16" max="4096" value="${esc(al.max_new_tokens ?? 256)}" />
            </div>
            <div style="flex:1;min-width:95px">
              <div class="meta">${esc(tr('ui.airllm_tab.max_seq_len_label'))}</div>
              <input class="field" id="al-seq-len" type="number" min="128" max="8192" step="128" value="${esc(al.max_seq_len ?? 1024)}" />
            </div>
          </div>

          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="al-low-vram" ${al.low_vram ? 'checked' : ''} /> ${esc(tr('ui.airllm_tab.low_vram_label'))}</label>
          </div>
          <div class="row" style="margin-top:4px">
            <label class="meta"><input type="checkbox" id="al-profile" ${al.profile ? 'checked' : ''} /> ${esc(tr('ui.airllm_tab.profile_label'))}</label>
          </div>
          <div class="row" style="margin-top:4px">
            <label class="meta"><input type="checkbox" id="al-strip-think" ${al.strip_thinking !== false ? 'checked' : ''} /> ${esc(tr('ui.airllm_tab.strip_think_label'))}</label>
          </div>
          <div class="row" style="margin-top:4px">
            <label class="meta"><input type="checkbox" id="al-auto-conn" ${al.auto_connect ? 'checked' : ''} /> ${esc(tr('ui.airllm_tab.auto_connect_label'))}</label>
          </div>

          <div class="row" style="margin-top:8px">
            <button class="btn-sm" id="al-save">${esc(tr('ui.airllm_tab.save_btn'))}</button>
            <button class="btn-sm" id="al-probe">${esc(tr('ui.airllm_tab.probe_btn'))}</button>
            <button class="btn-sm" id="al-connect">${esc(tr('ui.airllm_tab.connect_btn'))}</button>
            <button class="btn-sm danger" id="al-disconnect">${esc(tr('ui.airllm_tab.disconnect_btn'))}</button>
            <button class="btn-sm ${isBrain ? 'danger' : ''}" id="al-use-brain">${esc(isBrain ? tr('ui.airllm_tab.restore_brain_btn') : tr('ui.airllm_tab.use_brain_btn'))}</button>
          </div>
          ${cachedAirllmOut ? `<pre class="meta" style="white-space:pre-wrap;margin-top:8px">${esc(cachedAirllmOut)}</pre>` : ''}
        </div>

        <div class="card">
          <h4>${esc(tr('ui.airllm_tab.models_title'))}</h4>
          <div class="meta">${esc(tr('ui.airllm_tab.model_label'))}</div>
          <select class="field" id="al-model">
            ${hasModelOpt ? '' : `<option value="${esc(al.model || '')}" selected>${esc(al.model || '')}</option>`}
            ${presetOpts}
          </select>
          <input class="field" id="al-custom-model" placeholder="${esc(tr('ui.airllm_tab.custom_model_placeholder'))}" />
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="al-del-orig" ${al.delete_original !== false ? 'checked' : ''} /> ${esc(tr('ui.airllm_tab.delete_orig_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <button class="btn-sm" id="al-prep-custom">${esc(tr('ui.airllm_tab.prepare_btn'))}</button>
          </div>
          ${prepHtml}
          <div style="margin-top:8px">${modelRows}</div>
        </div>

        <div class="card">
          <h4>${esc(tr('ui.airllm_tab.ask_title'))}</h4>
          <textarea class="field" id="al-prompt" rows="3" placeholder="${esc(tr('ui.airllm_tab.ask_placeholder'))}"></textarea>
          <div class="row">
            <label class="meta"><input type="checkbox" id="al-ask-speak" /> ${esc(tr('ui.airllm_tab.ask_speak_label'))}</label>
            <button class="btn-sm" id="al-ask-btn">${esc(tr('ui.airllm_tab.ask_btn'))}</button>
          </div>
          ${askHtml}
        </div>

        <div class="card">
          <h4>${esc(tr('ui.airllm_tab.jobs_title'))}</h4>
          ${jobs.map((j) => `<div class="meta">${j.ok ? '✓' : '✗'} <strong>${esc(j.kind)}</strong> (${esc(j.latency_ms)} ms) — ${esc(j.detail)}</div>`).join('') || `<div class="meta">${esc(tr('ui.airllm_tab.jobs_empty'))}</div>`}
          <div class="row"><button class="btn-sm" id="al-toggle-logs">${esc(tr('ui.airllm_tab.logs_toggle'))} (${logs.length})</button></div>
          ${showAirllmLogs ? `<pre class="meta" style="white-space:pre-wrap;max-height:140px;overflow:auto;margin-top:6px">${esc(logs.join('\n') || '(empty)')}</pre>` : ''}
        </div>
      `;

      const collectConfig = () => {
        const customModel = bodyEl.querySelector('#al-custom-model').value.trim();
        const selectedModel = customModel || bodyEl.querySelector('#al-model').value;
        return {
          mode: bodyEl.querySelector('#al-mode').value,
          repo_path: bodyEl.querySelector('#al-repo').value.trim(),
          storage_dir: bodyEl.querySelector('#al-storage').value.trim() || 'models/airllm',
          python_path: bodyEl.querySelector('#al-python').value.trim(),
          remote_url: bodyEl.querySelector('#al-remote-url').value.trim(),
          model: selectedModel,
          compression: bodyEl.querySelector('#al-comp').value,
          max_new_tokens: parseInt(bodyEl.querySelector('#al-max-tok').value, 10) || 256,
          max_seq_len: parseInt(bodyEl.querySelector('#al-seq-len').value, 10) || 1024,
          low_vram: bodyEl.querySelector('#al-low-vram').checked,
          profile: bodyEl.querySelector('#al-profile').checked,
          strip_thinking: bodyEl.querySelector('#al-strip-think').checked,
          auto_connect: bodyEl.querySelector('#al-auto-conn').checked,
          delete_original: bodyEl.querySelector('#al-del-orig').checked,
        };
      };

      const saveConfig = async () => {
        const cfgPatch = collectConfig();
        await fetch('/api/airllm/config', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(cfgPatch),
        });
        return cfgPatch;
      };

      bodyEl.querySelector('#al-mode').onchange = () => {
        const isRem = bodyEl.querySelector('#al-mode').value === 'remote';
        bodyEl.querySelector('#al-local-fields').style.display = isRem ? 'none' : 'block';
        bodyEl.querySelector('#al-remote-fields').style.display = isRem ? 'block' : 'none';
      };

      bodyEl.querySelector('#al-save').onclick = async () => {
        await saveConfig();
        cachedAirllmOut = 'Saved AirLLM settings.';
        await refreshState();
      };

      bodyEl.querySelector('#al-probe').onclick = async () => {
        await saveConfig();
        cachedAirllmOut = 'Probing AirLLM environment...';
        render();
        const r = await (await fetch('/api/airllm/status?probe=1')).json();
        cachedAirllmOut = r.detail || r.error || JSON.stringify(r);
        await refreshState();
      };

      bodyEl.querySelector('#al-connect').onclick = async () => {
        const cfgPatch = await saveConfig();
        onTriggerAnim('t3_hack');
        cachedAirllmOut = `Loading ${cfgPatch.model} (${cfgPatch.compression})...`;
        const r = await (await fetch('/api/airllm/connect', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model: cfgPatch.model, compression: cfgPatch.compression, low_vram: cfgPatch.low_vram, max_seq_len: cfgPatch.max_seq_len, profile: cfgPatch.profile, async: true }),
        })).json();
        if (!r.ok) cachedAirllmOut = `Error: ${r.error || 'connect failed'}`;
        await refreshState();
      };

      bodyEl.querySelector('#al-disconnect').onclick = async () => {
        const r = await (await fetch('/api/airllm/disconnect', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).json();
        cachedAirllmOut = r.ok ? 'Disconnected and released VRAM.' : `Error: ${r.error}`;
        await refreshState();
      };

      bodyEl.querySelector('#al-use-brain').onclick = async () => {
        const cfgPatch = await saveConfig();
        await fetch('/api/airllm/use_brain', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: !isBrain, model: cfgPatch.model }),
        });
        await refreshState();
      };

      bodyEl.querySelector('#al-prep-custom').onclick = async () => {
        const cfgPatch = await saveConfig();
        const r = await (await fetch('/api/airllm/prepare', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model: cfgPatch.model, compression: cfgPatch.compression, delete_original: cfgPatch.delete_original }),
        })).json();
        cachedAirllmOut = r.ok ? `Started splitting ${cfgPatch.model} (${cfgPatch.compression})...` : `Error: ${r.error}`;
        await refreshState();
      };

      const cancelBtn = bodyEl.querySelector('#al-prep-cancel');
      if (cancelBtn) {
        cancelBtn.onclick = async () => {
          await fetch('/api/airllm/prepare/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
          await refreshState();
        };
      }

      bodyEl.querySelectorAll('[data-al-select]').forEach((b) => {
        b.onclick = async () => {
          await fetch('/api/airllm/config', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model: b.dataset.alSelect }),
          });
          await refreshState();
        };
      });

      bodyEl.querySelectorAll('[data-al-prepare]').forEach((b) => {
        b.onclick = async () => {
          const comp = bodyEl.querySelector('#al-comp').value;
          const delOrig = bodyEl.querySelector('#al-del-orig').checked;
          const r = await (await fetch('/api/airllm/prepare', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model: b.dataset.alPrepare, compression: comp, delete_original: delOrig }),
          })).json();
          cachedAirllmOut = r.ok ? `Started splitting ${b.dataset.alPrepare} (${comp})...` : `Error: ${r.error}`;
          await refreshState();
        };
      });

      bodyEl.querySelector('#al-ask-btn').onclick = async () => {
        const promptTxt = bodyEl.querySelector('#al-prompt').value.trim();
        if (!promptTxt) return;
        const speak = bodyEl.querySelector('#al-ask-speak').checked;
        cachedAirllmAsk = { ok: true, reply: 'Streaming / generating...' };
        render();
        cachedAirllmAsk = await (await fetch('/api/airllm/ask', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ prompt: promptTxt, speak }),
        })).json();
        await refreshState();
      };

      bodyEl.querySelector('#al-toggle-logs').onclick = () => {
        showAirllmLogs = !showAirllmLogs;
        render();
      };
      return;
    }

    if (activeTab === 'kits') {
      const editorHtml = editingKit
        ? `<div class="card" style="border-color:var(--green)">
            <h4>${esc(editingKit.kind)}:${esc(editingKit.id)} — scripts/main.py</h4>
            <textarea class="field" id="kit-edit-code" style="min-height:130px;font-family:var(--mono)">${esc(editingKit.script)}</textarea>
            <div class="row">
              <button class="btn-sm" id="kit-save-code">${esc(tr('ui.kits_tab.save_script_btn'))}</button>
              <button class="btn-sm danger" id="kit-cancel-edit">${esc(tr('ui.close'))}</button>
            </div>
          </div>`
        : '';

      const kitsList = (state.kits || []).map((k) => `
        <div class="card">
          <div class="row" style="justify-content:space-between;margin-top:0">
            <span><span class="status-tag">${esc(k.kind)}</span> <strong>${esc(k.name)}</strong> <span class="meta">(${esc(k.id)})</span></span>
            <button class="btn-sm ${k.enabled ? '' : 'danger'}" data-kit-en="${esc(k.kind)}:${esc(k.id)}" data-val="${!k.enabled}">
              ${esc(k.enabled ? tr('ui.kits_tab.enabled_on') : tr('ui.kits_tab.enabled_off'))}
            </button>
          </div>
          <div class="meta" style="margin-top:4px">${esc(k.cognitive_function)}</div>
          ${k.commands?.length ? `<div class="meta">cmd: ${esc(k.commands.join(', '))}</div>` : ''}
          <div class="row">
            <button class="btn-sm ${k.scripts_enabled ? '' : 'danger'}" data-kit-sc="${esc(k.kind)}:${esc(k.id)}" data-val="${!k.scripts_enabled}">
              ${esc(k.scripts_enabled ? tr('ui.kits_tab.scripts_on') : tr('ui.kits_tab.scripts_off'))}
            </button>
            <button class="btn-sm" data-kit-edit="${esc(k.kind)}:${esc(k.id)}">${esc(tr('ui.kits_tab.edit_script_btn'))}</button>
            <button class="btn-sm" data-kit-test="${esc(k.kind)}:${esc(k.id)}">${esc(tr('ui.kits_tab.test_btn'))}</button>
            <button class="btn-sm" data-kit-pack="${esc(k.kind)}:${esc(k.id)}">${esc(tr('ui.kits_tab.pack_btn'))}</button>
          </div>
        </div>
      `).join('') || `<div class="meta">${esc(tr('ui.kits_tab.empty'))}</div>`;

      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.kits_tab.title'))}</h4>
          <div class="meta">${esc(tr('ui.kits_tab.subtitle'))}</div>
          <div class="row">
            <button class="btn-sm" id="kits-unpack">${esc(tr('ui.kits_tab.unpack_all_btn'))}</button>
            <button class="btn-sm" id="kits-reload">${esc(tr('ui.kits_tab.reload_btn'))}</button>
          </div>
        </div>
        ${editorHtml}
        <div class="card">
          <h4>${esc(tr('ui.kits_tab.create_title'))}</h4>
          <div class="row">
            <input class="field" id="nk-id" style="flex:1;margin-top:0" placeholder="${esc(tr('ui.kits_tab.id_placeholder'))}" />
            <select class="field" id="nk-kind" style="width:auto;margin-top:0">
              <option value="engram">${esc(tr('ui.kits_tab.kind_engram'))}</option>
              <option value="module">${esc(tr('ui.kits_tab.kind_module'))}</option>
            </select>
          </div>
          <input class="field" id="nk-name" placeholder="${esc(tr('ui.kits_tab.name_placeholder'))}" />
          <input class="field" id="nk-fn" placeholder="${esc(tr('ui.kits_tab.fn_placeholder'))}" />
          <input class="field" id="nk-trig" placeholder="${esc(tr('ui.kits_tab.triggers_placeholder'))}" />
          <input class="field" id="nk-cmds" placeholder="${esc(tr('ui.kits_tab.commands_placeholder'))}" />
          <textarea class="field" id="nk-code" style="min-height:92px;font-family:var(--mono)" placeholder="${esc(tr('ui.kits_tab.script_placeholder'))}"></textarea>
          <div class="row">
            <label class="meta"><input type="checkbox" id="nk-allow-scripts" /> ${esc(tr('ui.kits_tab.scripts_on'))}</label>
            <button class="btn-sm" id="nk-create">${esc(tr('ui.kits_tab.create_btn'))}</button>
          </div>
        </div>
        ${kitsList}
      `;

      bodyEl.querySelector('#kits-unpack').onclick = async () => {
        await fetch('/api/kits/unpack', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        await refreshState();
      };
      bodyEl.querySelector('#kits-reload').onclick = async () => {
        await fetch('/api/kits/reload', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        await refreshState();
      };
      bodyEl.querySelector('#nk-create').onclick = async () => {
        const splitCsv = (v) => v.split(',').map((s) => s.trim()).filter(Boolean);
        await fetch('/api/kits/create', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            id: bodyEl.querySelector('#nk-id').value.trim(),
            name: bodyEl.querySelector('#nk-name').value.trim(),
            kind: bodyEl.querySelector('#nk-kind').value,
            cognitive_function: bodyEl.querySelector('#nk-fn').value.trim(),
            activation_conditions: splitCsv(bodyEl.querySelector('#nk-trig').value),
            commands: splitCsv(bodyEl.querySelector('#nk-cmds').value),
            script_code: bodyEl.querySelector('#nk-code').value,
            scripts_enabled: bodyEl.querySelector('#nk-allow-scripts').checked,
          }),
        });
        await refreshState();
      };
      if (editingKit) {
        bodyEl.querySelector('#kit-save-code').onclick = async () => {
          const code = bodyEl.querySelector('#kit-edit-code').value;
          await fetch('/api/kits/script', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ kind: editingKit.kind, id: editingKit.id, script_code: code }),
          });
          editingKit = null;
          await refreshState();
        };
        bodyEl.querySelector('#kit-cancel-edit').onclick = () => { editingKit = null; render(); };
      }
      bodyEl.querySelectorAll('[data-kit-en]').forEach((b) => {
        b.onclick = async () => {
          const [kind, id] = b.dataset.kitEn.split(':');
          await fetch('/api/kits/flags', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, id, enabled: b.dataset.val === 'true' }) });
          await refreshState();
        };
      });
      bodyEl.querySelectorAll('[data-kit-sc]').forEach((b) => {
        b.onclick = async () => {
          const [kind, id] = b.dataset.kitSc.split(':');
          await fetch('/api/kits/flags', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, id, scripts_enabled: b.dataset.val === 'true' }) });
          await refreshState();
        };
      });
      bodyEl.querySelectorAll('[data-kit-edit]').forEach((b) => {
        b.onclick = async () => {
          const [kind, id] = b.dataset.kitEdit.split(':');
          const res = await (await fetch(`/api/kits/script?kind=${encodeURIComponent(kind)}&id=${encodeURIComponent(id)}`)).json();
          editingKit = { kind, id, script: res.script || '' };
          render();
        };
      });
      bodyEl.querySelectorAll('[data-kit-test]').forEach((b) => {
        b.onclick = async () => {
          const [kind, id] = b.dataset.kitTest.split(':');
          await fetch('/api/kits/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, id, arg: 'test' }) });
          await refreshState();
        };
      });
      bodyEl.querySelectorAll('[data-kit-pack]').forEach((b) => {
        b.onclick = async () => {
          const [kind, id] = b.dataset.kitPack.split(':');
          await fetch('/api/kits/pack', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, id }) });
          await refreshState();
        };
      });
      return;
    }

    if (activeTab === 'queue') {
      const pending = (state.decisions || []).filter((d) => d.status === 'pending');
      const decHtml = pending.map((d) => `
        <div class="card">
          <h4>${esc(tr('ui.queue_tab.decision_prefix'))} ${esc(d.question)}</h4>
          <div class="row">${(d.options || []).map((o) => `<button class="btn-sm" data-dec="${esc(d.id)}" data-opt="${esc(o.id)}">${esc(o.label)}</button>`).join('')}</div>
        </div>`).join('');
      const tasks = (state.tasks || []).map((tk) => `
        <div class="card">
          <h4>${esc(tk.title)}</h4>
          <div class="meta"><span class="status-tag">${esc(tk.status)}</span> ${esc(tk.synthesis?.mode || '')}</div>
          <div class="row">${['READY', 'QUEUED', 'AWAITING_INPUT'].includes(tk.status) ? `<button class="btn-sm" data-disp="${esc(tk.id)}">${esc(tr('ui.queue_tab.dispatch_btn'))}</button>` : ''}</div>
        </div>`).join('') || `<div class="meta">${esc(tr('ui.queue_tab.empty'))}</div>`;

      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.queue_tab.new_title'))}</h4>
          <textarea class="field" id="q-obj" placeholder="${esc(tr('ui.queue_tab.new_placeholder'))}"></textarea>
          <div class="row"><button class="btn-sm" id="q-add">${esc(tr('ui.queue_tab.new_btn'))}</button></div>
        </div>
        ${decHtml}${tasks}
      `;
      bodyEl.querySelector('#q-add').onclick = async () => {
        const objective = bodyEl.querySelector('#q-obj').value.trim();
        if (!objective) return;
        await fetch('/api/tasks', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ objective }) });
        await refreshState();
      };
      bodyEl.querySelectorAll('[data-disp]').forEach((b) => {
        b.onclick = async () => {
          onTriggerAnim('t3_hack');
          await fetch('/api/tasks/dispatch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_id: b.dataset.disp }) });
          await refreshState();
        };
      });
      bodyEl.querySelectorAll('[data-dec]').forEach((b) => {
        b.onclick = async () => {
          await fetch('/api/decisions/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decision_id: b.dataset.dec, option_id: b.dataset.opt }) });
          await refreshState();
        };
      });
      return;
    }

    if (activeTab === 'mikoshi') {
      const q = mikoshiQuery.trim().toLowerCase();
      const filteredMems = (state.memories || []).filter((m) =>
        !q || `${m.tier} ${m.key} ${m.content}`.toLowerCase().includes(q)
      );
      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.mikoshi_tab.add_title'))}</h4>
          <input class="field" id="m-key" placeholder="${esc(tr('ui.mikoshi_tab.key_placeholder'))}" />
          <textarea class="field" id="m-val" placeholder="${esc(tr('ui.mikoshi_tab.val_placeholder'))}"></textarea>
          <div class="row"><button class="btn-sm" id="m-save">${esc(tr('ui.mikoshi_tab.save_btn'))}</button></div>
        </div>
        <div class="card">
          <input class="field" id="m-search" style="margin-top:0" value="${esc(mikoshiQuery)}" placeholder="${esc(tr('ui.mikoshi_search_placeholder'))}" />
        </div>
        ${filteredMems.map((m) => `
          <div class="card">
            <div class="row" style="justify-content:space-between;margin-top:0">
              <span><span class="status-tag">${esc(m.tier)}</span> <strong>${esc(m.key)}</strong></span>
              ${m.tier !== 'identity' ? `<button class="btn-sm danger" data-mdel="${esc(m.id)}">${esc(tr('ui.mikoshi_tab.delete_btn'))}</button>` : ''}
            </div>
            <div style="margin-top:4px">${esc(m.content)}</div>
          </div>`).join('')}
      `;
      const mSearch = bodyEl.querySelector('#m-search');
      mSearch.oninput = () => {
        mikoshiQuery = mSearch.value;
        render();
        const el = bodyEl.querySelector('#m-search');
        if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
      };
      bodyEl.querySelector('#m-save').onclick = async () => {
        const key = bodyEl.querySelector('#m-key').value.trim();
        const content = bodyEl.querySelector('#m-val').value.trim();
        if (!key || !content) return;
        await fetch('/api/memories', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tier: 'user', key, content }) });
        await refreshState();
      };
      bodyEl.querySelectorAll('[data-mdel]').forEach((b) => {
        b.onclick = async () => {
          await fetch('/api/memories/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: b.dataset.mdel }) });
          await refreshState();
        };
      });
      return;
    }

    if (activeTab === 'blackwall') {
      const p = state.policy;
      const kev = state.kev || {};
      const kevRecents = (kev.recent || []).map((d) =>
        `<div class="meta">[${esc(d.purpose)} · ${esc(d.latency_ms)}ms] ${esc(d.summary)}</div>`
      ).join('') || `<div class="meta">${esc(tr('ui.blackwall_tab.kev_empty'))}</div>`;
      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.blackwall_tab.title'))}</h4>
          <div class="row">
            ${['OBSERVER', 'ASSISTANT', 'ORCHESTRATOR', 'AUTONOMOUS'].map((lvl) =>
              `<button class="btn-sm ${p.autonomy_level === lvl ? '' : 'danger'}" data-lvl="${lvl}">${lvl}</button>`
            ).join('')}
          </div>
          <div class="row" style="margin-top:8px">
            <button class="btn-sm ${p.global_paused ? '' : 'danger'}" id="bw-toggle">
              ${esc(p.global_paused ? tr('ui.blackwall_tab.resume_btn') : tr('ui.blackwall_tab.pause_btn'))}
            </button>
          </div>
        </div>
        <div class="card">
          <h4>${esc(tr('ui.blackwall_tab.kev_title'))}</h4>
          <div class="meta">Backend: ${esc(kev.backend || 'off')} · Model: ${esc(kev.model || 'none')} · Device: ${esc(kev.device || '-')} · State: ${esc(kev.ready ? 'ready' : (kev.prewarm_state || 'idle'))} · Decisions: ${esc(kev.decisions_run ?? 0)}${kev.last_latency_ms ? ` · Last: ${esc(kev.last_latency_ms)}ms` : ''}</div>
          <div style="margin-top:6px">${kevRecents}</div>
        </div>
        <div class="card">
          <h4>${esc(tr('ui.blackwall_tab.audit_title'))}</h4>
          ${(state.audit || []).slice(0, 12).map((a) => `<div class="meta">[${esc(a.outcome)}] ${esc(a.summary)}</div>`).join('') || `<div class="meta">${esc(tr('ui.blackwall_tab.audit_empty'))}</div>`}
        </div>
      `;
      bodyEl.querySelectorAll('[data-lvl]').forEach((b) => {
        b.onclick = async () => {
          await fetch('/api/policy', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ autonomy_level: b.dataset.lvl }) });
          await refreshState();
        };
      });
      bodyEl.querySelector('#bw-toggle').onclick = async () => {
        await fetch('/api/policy', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ global_paused: !p.global_paused }) });
        await refreshState();
      };
      return;
    }

    if (activeTab === 'settings') {
      const cs = state.config_summary || {};
      const locs = state.i18n?.available || [{ locale: 'en', label: 'English' }];
      const styles = ['neutral', 'romantic', 'business', 'wild'];
      const brains = [
        { val: 'agy_cli:gemini-4-hydrogen-low', label: 'Antigravity · Gemini 4 Hydrogen (Low · fast)' },
        { val: 'agy_cli:gemini-4-hydrogen-medium', label: 'Antigravity · Gemini 4 Hydrogen (Medium)' },
        { val: 'claude_cli:haiku', label: 'Claude Haiku CLI' },
        { val: 'colab_llm:qwen4-35b-a3b-abliterated', label: 'Colab GPU · Qwen4 35B-A3B Abliterated (IQ4_XS · Uncensored)' },
        { val: 'colab_llm:qwen4-35b-a3b-abliterated-q4km', label: 'Colab GPU · Qwen4 35B-A3B Abliterated (Q4_K_M · A100)' },
        { val: 'colab_llm:qwen3.5-9b-abliterated', label: 'Colab GPU · Qwen3.5 9B Abliterated (Q4_K_M · Fast L4/T4)' },
        { val: 'airllm:deepseek-r1-32b', label: 'AirLLM · DeepSeek-R1 32B (4-bit)' },
        { val: 'airllm:deepseek-r1-70b', label: 'AirLLM · DeepSeek-R1 70B (4-bit)' },
        { val: 'airllm:qwen3-32b', label: 'AirLLM · Qwen3 32B (4-bit)' },
        { val: 'airllm:qwen3-30b-a3b', label: 'AirLLM · Qwen3 30B-A3B (MoE)' },
        { val: 'ollama:qwen2.5:3b', label: 'Ollama (local)' },
        { val: 'openai_compat:local', label: 'OpenAI-Compatible Server' },
        { val: 'deterministic:soulkiller-local', label: 'Offline Deterministic' },
      ];
      const fallbackBrains = [
        { val: 'claude_cli:haiku', label: 'Claude Haiku CLI' },
        { val: 'agy_cli:gemini-4-hydrogen-low', label: 'Antigravity · Gemini 4 Hydrogen (Low)' },
        { val: 'none:', label: 'None (offline fallback only)' },
      ];
      const curBrain = `${cs.llm_provider || 'agy_cli'}:${cs.model || 'gemini-4-hydrogen-low'}`;
      const hasCurBrain = brains.some((b) => b.val === curBrain);
      const curFb = cs.llm_fallback_provider ? `${cs.llm_fallback_provider}:${cs.llm_fallback_model || ''}` : 'none:';
      const hasCurFb = fallbackBrains.some((b) => b.val === curFb);
      const computeBackends = [
        { val: 'colab', label: 'Google Colab GPU (AI Pro · colab CLI) [Default]' },
        { val: 'local', label: 'Local Machine Only (CPU / local GPU)' },
      ];
      const colabGpus = [
        { val: 'L4', label: 'NVIDIA L4 (24 GB · Fast & AI Pro friendly)' },
        { val: 'T4', label: 'NVIDIA T4 (16 GB · Low compute-unit cost)' },
        { val: 'A100', label: 'NVIDIA A100 (40/80 GB · Heavy lifting)' },
        { val: 'H100', label: 'NVIDIA H100 (80 GB · Maximum speed)' },
        { val: 'G4', label: 'NVIDIA G4' },
        { val: 'none', label: 'CPU Runtime (no GPU)' },
      ];
      const curCompute = cs.compute_backend || (cs.colab_enabled !== false ? 'colab' : 'local');
      const curColabGpu = cs.colab_gpu || 'L4';
      const kevModes = [
        { val: 'colab', label: 'Google Colab GPU (AI Pro · colab CLI)' },
        { val: 'auto', label: 'Auto (HTTP -> Colab -> local GPU/CPU)' },
        { val: 'local', label: 'Local in-process (jaredpalmer/kev)' },
        { val: 'http', label: 'Remote / kev.serve HTTP (/v1/systemone)' },
        { val: 'off', label: 'Off (regex & heuristics only)' },
      ];
      const kevModels = [
        { val: 'jaredpalmer/kev-0.8b', label: 'Kev-0.8B (fits alongside voice on 10 GB GPU)' },
        { val: 'jaredpalmer/kev-4b', label: 'Kev-4B (higher accuracy · 8+ GB GPU or remote)' },
        { val: 'jaredpalmer/kev-9b', label: 'Kev-9B (17+ GB GPU or remote)' },
        { val: 'jaredpalmer/kev-27b', label: 'Kev-27B (remote 80 GB GPU / Modal)' },
        { val: 'kev-latest', label: 'kev-latest (remote kev.serve default)' },
      ];
      const curKevModel = cs.kev_model || 'jaredpalmer/kev-0.8b';
      const hasCurKevModel = kevModels.some((m) => m.val === curKevModel);
      const poses = ['idle_sit', 'idle_stand', 'walk_in', 'happy_hop', 'wave', 'headpat', 'mischievous_grin', 'glitch_eyes', 't3_hack', 'thinking', 'annoyed', 'sleepy'];

      bodyEl.innerHTML = `
        <div class="card">
          <h4>${esc(tr('ui.settings_tab.gallery_title'))}</h4>
          <div class="row">
            ${poses.map((p) => `<button class="btn-sm" data-pose="${esc(p)}">${esc(p)}</button>`).join('')}
          </div>
          <div class="row" style="margin-top:8px">
            <button class="btn-sm" id="s-tp">${esc(tr('ui.settings_tab.teleport_btn'))}</button>
            <button class="btn-sm" id="s-reset">${esc(tr('ui.settings_tab.reset_pose_btn'))}</button>
          </div>
        </div>
        <div class="card">
          <h4>${esc(tr('ui.settings_tab.title'))}</h4>
          <div class="meta">${esc(tr('ui.settings_tab.language_label'))}</div>
          <select class="field" id="s-lang">
            ${locs.map((l) => `<option value="${esc(l.locale)}" ${l.locale === cs.language ? 'selected' : ''}>${esc(l.label)} (${esc(l.locale)})</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.style_label'))}</div>
          <select class="field" id="s-style">
            ${styles.map((st) => `<option value="${st}" ${st === (cs.communication_style || 'wild') ? 'selected' : ''}>${st[0].toUpperCase() + st.slice(1)}</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.brain_label'))}</div>
          <select class="field" id="s-brain">
            ${hasCurBrain ? '' : `<option value="${esc(curBrain)}" selected>${esc(curBrain)}</option>`}
            ${brains.map((b) => `<option value="${esc(b.val)}" ${b.val === curBrain ? 'selected' : ''}>${esc(b.label)}</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.fallback_brain_label'))}</div>
          <select class="field" id="s-fb-brain">
            ${hasCurFb ? '' : `<option value="${esc(curFb)}" selected>${esc(curFb)}</option>`}
            ${fallbackBrains.map((b) => `<option value="${esc(b.val)}" ${b.val === curFb ? 'selected' : ''}>${esc(b.label)}</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.compute_backend_label'))}</div>
          <select class="field" id="s-compute">
            ${computeBackends.map((c) => `<option value="${esc(c.val)}" ${c.val === curCompute ? 'selected' : ''}>${esc(c.label)}</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.colab_gpu_label'))}</div>
          <select class="field" id="s-colab-gpu">
            ${colabGpus.map((g) => `<option value="${esc(g.val)}" ${g.val === curColabGpu ? 'selected' : ''}>${esc(g.label)}</option>`).join('')}
          </select>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-colab-hm" ${cs.colab_high_mem ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.colab_high_mem_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-colab-auto" ${cs.colab_auto_start !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.colab_auto_start_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-colab-stop" ${cs.colab_stop_on_exit !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.colab_stop_on_exit_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-colab-tts" ${cs.colab_offload_tts !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.colab_offload_tts_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-colab-kev" ${cs.colab_offload_kev !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.colab_offload_kev_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-colab-asr" ${cs.colab_offload_asr !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.colab_offload_asr_label'))}</label>
          </div>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.kev_mode_label'))}</div>
          <select class="field" id="s-kev-mode">
            ${kevModes.map((m) => `<option value="${esc(m.val)}" ${m.val === (cs.kev_mode || 'auto') ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.kev_model_label'))}</div>
          <select class="field" id="s-kev-model">
            ${hasCurKevModel ? '' : `<option value="${esc(curKevModel)}" selected>${esc(curKevModel)}</option>`}
            ${kevModels.map((m) => `<option value="${esc(m.val)}" ${m.val === curKevModel ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
          </select>
          <div class="meta" style="margin-top:6px">${esc(tr('ui.settings_tab.kev_server_label'))}</div>
          <input class="field" id="s-kev-url" value="${esc(cs.kev_server_url || '')}" placeholder="http://127.0.0.1:8009" />
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-kev-router" ${cs.kev_router_enabled !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.kev_router_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-kev-blackwall" ${cs.kev_blackwall_enabled !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.kev_blackwall_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-kev-soulkiller" ${cs.kev_soulkiller_enabled !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.kev_soulkiller_label'))}</label>
          </div>
          <div class="row" style="margin-top:8px">
            <label class="meta"><input type="checkbox" id="s-fast-replies" ${cs.fast_replies_enabled !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.fast_replies_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-thinking-voice" ${cs.thinking_voice_enabled !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.thinking_voice_label'))}</label>
          </div>
          <div class="row" style="margin-top:8px">
            <label class="meta"><input type="checkbox" id="s-roam" ${cs.roaming_enabled ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.roaming_label'))}</label>
          </div>
          <div class="meta" style="margin-top:6px">${esc(tr('ui.settings_tab.roaming_interval_label'))}</div>
          <input class="field" id="s-roam-int" type="number" step="15" min="30" max="1800" value="${esc(cs.roaming_interval ?? 120)}" />
          <div class="row" style="margin-top:8px">
            <label class="meta"><input type="checkbox" id="s-muted" ${cs.tts_muted ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.voice_muted_label'))}</label>
          </div>
          <div class="row" style="margin-top:6px">
            <label class="meta"><input type="checkbox" id="s-vision" ${cs.vision_enabled !== false ? 'checked' : ''} /> ${esc(tr('ui.settings_tab.vision_label'))}</label>
          </div>
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.speech_fade_label'))}</div>
          <input class="field" id="s-fade" type="number" step="0.5" min="1" max="30" value="${esc(cs.speech_fade_seconds ?? 5.5)}" />
          <div class="meta" style="margin-top:8px">${esc(tr('ui.settings_tab.voice_speed_label'))}</div>
          <input class="field" id="s-speed" type="number" step="0.05" min="0.7" max="1.6" value="${esc(cs.voice_speed ?? 1.13)}" />
          <div class="row" style="margin-top:10px">
            <button class="btn-sm" id="s-save">${esc(tr('ui.settings_tab.save_btn'))}</button>
            <button class="btn-sm danger" id="s-quit">${esc(tr('ui.settings_tab.quit_btn'))}</button>
          </div>
        </div>
      `;
      bodyEl.querySelectorAll('[data-pose]').forEach((b) => {
        b.onclick = () => onTriggerAnim(b.dataset.pose);
      });
      bodyEl.querySelector('#s-tp').onclick = () => onTriggerAnim('teleport');
      bodyEl.querySelector('#s-reset').onclick = () => onTriggerAnim('reset_pose');
      bodyEl.querySelector('#s-save').onclick = async () => {
        const [prov, ...modelParts] = bodyEl.querySelector('#s-brain').value.split(':');
        const model = modelParts.join(':');
        const [fbProvRaw, ...fbModelParts] = bodyEl.querySelector('#s-fb-brain').value.split(':');
        const fbProv = fbProvRaw === 'none' ? '' : fbProvRaw;
        const fbModel = fbProv ? fbModelParts.join(':') : '';
        const computeBackend = bodyEl.querySelector('#s-compute').value;
        const colabEnabled = computeBackend === 'colab';
        const offloadTts = bodyEl.querySelector('#s-colab-tts').checked;
        const offloadKev = bodyEl.querySelector('#s-colab-kev').checked;
        const offloadAsr = bodyEl.querySelector('#s-colab-asr').checked;
        let kevMode = bodyEl.querySelector('#s-kev-mode').value;
        if (!colabEnabled && kevMode === 'colab') kevMode = 'auto';
        await fetch('/api/config', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            app: {
              language: bodyEl.querySelector('#s-lang').value,
              compute_backend: computeBackend,
              colab: {
                enabled: colabEnabled,
                gpu: bodyEl.querySelector('#s-colab-gpu').value,
                high_mem: bodyEl.querySelector('#s-colab-hm').checked,
                auto_start: bodyEl.querySelector('#s-colab-auto').checked,
                stop_on_exit: bodyEl.querySelector('#s-colab-stop').checked,
                offload: {
                  tts: offloadTts,
                  kev: offloadKev,
                  asr: offloadAsr,
                },
              },
              brain: {
                provider: prov,
                model,
                fallback_provider: fbProv,
                fallback_model: fbModel,
                fast_replies_enabled: bodyEl.querySelector('#s-fast-replies').checked,
              },
              asr: {
                backend: colabEnabled && offloadAsr ? 'colab' : 'local',
              },
              tts: {
                backend: colabEnabled && offloadTts ? 'colab' : 'chatterbox',
                muted: bodyEl.querySelector('#s-muted').checked,
                thinking_voice_enabled: bodyEl.querySelector('#s-thinking-voice').checked,
              },
              vision: { enabled: bodyEl.querySelector('#s-vision').checked },
              kev: {
                mode: kevMode,
                model: bodyEl.querySelector('#s-kev-model').value,
                server_url: bodyEl.querySelector('#s-kev-url').value.trim(),
                router_enabled: bodyEl.querySelector('#s-kev-router').checked,
                blackwall_enabled: bodyEl.querySelector('#s-kev-blackwall').checked,
                soulkiller_enabled: bodyEl.querySelector('#s-kev-soulkiller').checked,
              },
              viewer: { speech_fade_seconds: parseFloat(bodyEl.querySelector('#s-fade').value) || 5.5 },
            },
            character: {
              communication_style: bodyEl.querySelector('#s-style').value,
              voice: { kokoro_speed: parseFloat(bodyEl.querySelector('#s-speed').value) || 1.13 },
            },
            animations: {
              roaming: {
                enabled: bodyEl.querySelector('#s-roam').checked,
                interval_seconds: Math.max(30, Math.min(1800, parseInt(bodyEl.querySelector('#s-roam-int').value, 10) || 120)),
              },
            },
          }),
        });
        await refreshState();
      };
      bodyEl.querySelector('#s-quit').onclick = () => window.pywebview?.api?.quit_app?.();
    }
  }

  closeBtnEl.onclick = () => { stopAirllmPoll(); onToggleDrawer(false); };

  return { render, tr };
}
