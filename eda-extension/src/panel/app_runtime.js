import { DEFAULT_BRIDGE_BASE, EXT_VERSION, PREFS_KEY, VIEWER_CACHE_LIMIT, getBridgeBase, isVersionOlder, parseSemver, resetBridgeBase, setBridgeBase } from './config';
import { Obj3DLruCache, formatBytesCompact } from './obj3d_cache';
import { resolveTabTarget } from './nav';
import { mountMultiBoardAlignCanvas } from './multiboard_canvas';

export function bootJigCraftPanel() {
    // Constants injected from ./config.ts (SSOT)
    let activeJobId = null;
    let activeJobEs = null;
    let activeJobPoll = null;
    let activeJobTimer = null;
    let activeJobStartMs = 0;

    // parseSemver & isVersionOlder imported from ./config.ts

    function showUpgradeBanner(msg) {
      const ban = $('versionUpgradeBanner');
      const txt = $('versionUpgradeText');
      if (txt) txt.textContent = msg;
      if (ban) ban.hidden = false;
    }
    window.state = {
      activeTab: 'shell',
      groupLastTab: { enclosure: 'shell', inspect: 'audit', tools: 'ai-mesh' },
      auditFilter: 'all',
      auditIssues: [],
      jigView: 'svg',
      jigAssets: { svg: '', cad: '' },
      jigViewerBundle: null,
      panelAssets: { svg: '' },
      shellView: '3d',
      shellAssets: { preview: '', draft: '' },
      shellViewerBundle: null,
      aiView: '3d',
      aiAssets: { preview: '', draft: '' },
      aiViewerBundle: null,
      aiUploadMeshB64: '',
      aiUploadMeshName: '',
      aiUploadImgB64: '',
      aiUploadImgName: '',
      dxfView: '3d',
      dxfAssets: { cad: '' },
      dxfViewerBundle: null,
      dxfUploadB64: '',
      dxfUploadName: '',
      dxfApplyArgs: null,
      aiMode: 'mesh',
      lastOutputDir: '',
      lastCarrierPcbUuid: '',
      lastCarrierStem: '',
      standaloneSnapshot: null,
      lightboxZoomActual: false,
      obj3DCache: new Obj3DLruCache(8),
      last3DModelStatus: null,
      shellMode: 'wish',
      wishGallery: [],
      wishCapsules: [],
      wishState: null,
      wishQuestions: [],
      wishDetectedComponents: [],
      wishPrintGuide: null,
      wishChanges: [],
      wishDeepMode: false,
      wishGalleryCollapsed: false,
      wishOpenQuestions: new Set(['q_mount', 'q_components']),
      wishUndoStack: [],
      wishBusy: false,
    };
    const state = window.state;
    const activeViewers = new Map();
    const viewerMeshCache = new Map();
    let lightboxViewerHandle = null;
    let viewer3dLoadingPromise = null;

    const $ = id => document.getElementById(id);

    function setStatus(msg, tone = '') {
      const el = $('statusMsg');
      el.textContent = msg;
      el.className = 'status-msg' + (tone ? ' ' + tone : '');
    }

    function getEda() {
      return window.eda || (window.parent && window.parent.eda) || null;
    }

    function applyTheme(theme) {
      document.documentElement.setAttribute('data-theme', theme);
      const icon = $('themeIcon');
      if (theme === 'dark') {
        icon.innerHTML = '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>';
      } else {
        icon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
      }
      try { localStorage.setItem('jigcraft_theme', theme); } catch {}
      activeViewers.forEach(entry => {
        if (entry && entry.ctrl && typeof entry.ctrl.setTheme === 'function') {
          entry.ctrl.setTheme(theme === 'dark' ? 'dark' : 'light');
        }
      });
      if (lightboxViewerHandle && typeof lightboxViewerHandle.setTheme === 'function') {
        lightboxViewerHandle.setTheme(theme === 'dark' ? 'dark' : 'light');
      }
    }

    function initTheme() {
      let saved = 'light';
      try { saved = localStorage.getItem('jigcraft_theme') || 'light'; } catch {}
      applyTheme(saved === 'dark' ? 'dark' : 'light');
    }

    function updateTelemetry(board) {
      if (!board) return;
      $('telProject').innerHTML = `<strong>${escapeHtml(board.project_name || 'dut_pcb')}</strong>`;
      $('telSize').textContent = `${Number(board.width_mm || 0).toFixed(1)} × ${Number(board.height_mm || 0).toFixed(1)} mm`;
      $('telCounts').textContent = `${board.component_count || 0} 器件 · ${board.pad_count || 0} 焊盘 · ${board.net_count || 0} 网络`;
      $('kpiAuditHoles').textContent = String(board.mounting_hole_count ?? '--');
    }

    function escapeHtml(str) {
      return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    function setDeliverables(outputDir, files) {
      state.lastOutputDir = outputDir || '';
      const bar = $('deliverablesBar');
      const wrap = $('filePills');
      wrap.innerHTML = '';
      if (!outputDir && (!files || files.length === 0)) {
        bar.hidden = true;
        return;
      }
      bar.hidden = false;
      for (const f of (files || []).slice(0, 14)) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'file-pill mono';
        btn.title = f.path;
        btn.innerHTML = `<span>${escapeHtml(f.name)}</span><span class="size">${Number(f.size_kb || 0).toFixed(1)}KB</span>`;
        btn.addEventListener('click', () => copyText(f.path, `已复制文件路径: ${f.name}`));
        wrap.appendChild(btn);
      }
    }

    async function copyText(text, okMsg) {
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        setStatus(okMsg, 'ok');
      } catch {
        const ta = document.createElement('textarea');
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        setStatus(okMsg, 'ok');
      }
    }

    async function requestBridge(path, method = 'GET', bodyObj = null) {
      const api = getEda();
      const url = `${getBridgeBase()}${path}`;
      const baseHeaders = { 'X-JigCraft-Ext-Version': EXT_VERSION };
      let resp;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === 'function') {
        if (method === 'GET') {
          resp = await api.sys_ClientUrl.request(url, 'GET', undefined, { headers: baseHeaders });
        } else {
          resp = await api.sys_ClientUrl.request(url, 'POST', JSON.stringify(bodyObj || {}), {
            headers: { ...baseHeaders, 'Content-Type': 'application/json' },
          });
        }
      } else {
        const opts = { method, headers: { ...baseHeaders } };
        if (bodyObj !== null) {
          opts.headers['Content-Type'] = 'application/json';
          opts.body = JSON.stringify(bodyObj);
        }
        resp = await fetch(url, opts);
      }
      const data = JSON.parse(await resp.text());
      if (resp.status === 426 || data.code === 'UPGRADE_REQUIRED') {
        const msg = data.message || `扩展版本 (v${EXT_VERSION}) 过旧，请更新或重新导入最新 .eext 扩展包。`;
        showUpgradeBanner(msg);
        throw new Error(msg);
      }
      if (!resp.ok || data.error) {
        throw new Error(data.error || `HTTP ${resp.status}`);
      }
      return data;
    }

    let bridgeReconnectTimer = null;
    let bridgePollInFlight = false;
    let bridgeSeenOffline = false;
    const BRIDGE_RECONNECT_INTERVAL_MS = 4000;

    function stopOfflineHandshakePoll() {
      if (bridgeReconnectTimer) {
        clearInterval(bridgeReconnectTimer);
        bridgeReconnectTimer = null;
      }
    }

    function scheduleOfflineHandshakePoll() {
      if (bridgeReconnectTimer) return;
      bridgeReconnectTimer = setInterval(async () => {
        if (document.hidden || bridgePollInFlight) return;
        bridgePollInFlight = true;
        try {
          const online = await checkBridge();
          if (online && bridgeSeenOffline) {
            bridgeSeenOffline = false;
            try { await refreshTelemetry(); } catch {}
          }
        } finally {
          bridgePollInFlight = false;
        }
      }, BRIDGE_RECONNECT_INTERVAL_MS);
    }

    let lastBridgeOnline = false;
    let lastBridgeError = '';

    async function checkBridge() {
      const dot = $('bridgeDot');
      const label = $('bridgeLabel');
      const offlineBanner = $('bridgeOfflineBanner');
      try {
        const h = await requestBridge('/health', 'GET');
        lastBridgeOnline = true;
        lastBridgeError = '';
        dot.className = 'dot online';
        label.textContent = `桥接在线 v${h.version || '?'}`;
        if (offlineBanner) offlineBanner.hidden = true;
        stopOfflineHandshakePoll();
        try {
          const meta = await requestBridge('/ui/meta', 'GET');
          if (meta && meta.min_extension_version && isVersionOlder(EXT_VERSION, meta.min_extension_version)) {
            showUpgradeBanner(`当前面板版本 v${EXT_VERSION} 低于桥接最低要求 v${meta.min_extension_version}（桥接 v${meta.bridge_version || h.version}），请重新导入最新 .eext。`);
          }
        } catch {}
        return true;
      } catch (err) {
        lastBridgeOnline = false;
        lastBridgeError = err && err.message ? err.message : String(err || '连接失败');
        dot.className = 'dot offline';
        label.textContent = '桥接未连接';
        if (offlineBanner) offlineBanner.hidden = false;
        bridgeSeenOffline = true;
        scheduleOfflineHandshakePoll();
        return false;
      }
    }

    async function manualReconnectBridge(triggerBtn) {
      const run = async () => {
        setStatus(`正在连接本地桥接 (${getBridgeBase()})...`);
        await refreshTelemetry();
        if (!lastBridgeOnline) {
          const now = new Date();
          const hhmmss = [now.getHours(), now.getMinutes(), now.getSeconds()]
            .map(n => String(n).padStart(2, '0')).join(':');
          const reason = lastBridgeError || '无响应';
          setStatus(`[${hhmmss}] 重连失败（${reason}）。请确认已运行 jigcraft serve 且扩展管理器已勾选「允许外部交互」。`, 'err');
        }
      };
      if (triggerBtn && typeof runWithBusy === 'function') {
        await runWithBusy(triggerBtn, '重连中...', run);
      } else {
        await run();
      }
    }

    function stopActiveJobWatch() {
      if (activeJobEs) { try { activeJobEs.close(); } catch {} activeJobEs = null; }
      if (activeJobPoll) { clearInterval(activeJobPoll); activeJobPoll = null; }
      if (activeJobTimer) { clearInterval(activeJobTimer); activeJobTimer = null; }
    }

    function updateJobBar(pct, stageText) {
      const wrap = $('jobProgressBarWrap');
      const bar = $('jobProgressBar');
      const st = $('jobStageText');
      if (wrap) wrap.hidden = false;
      if (bar) {
        if (pct == null || pct <= 0) {
          bar.removeAttribute('value');
        } else {
          bar.value = Math.min(100, Math.max(0, Number(pct)));
        }
      }
      if (st) st.textContent = stageText || '执行中…';
    }

    async function runAsyncJob(kind, payload, onComplete) {
      stopActiveJobWatch();
      const submitted = await requestBridge('/api/jobs', 'POST', { kind, ...payload });
      activeJobId = (submitted && submitted.job && submitted.job.job_id) || (submitted && submitted.job_id) || null;
      if (!activeJobId) {
        updateJobBar(100, '提交失败');
        setStatus('任务提交失败：未返回有效的 job_id', 'err');
        throw new Error('任务提交失败：未返回有效的 job_id');
      }
      activeJobStartMs = Date.now();
      updateJobBar(5, '任务已提交，正在排队…');
      activeJobTimer = setInterval(() => {
        const el = $('jobElapsedText');
        if (el) el.textContent = `${((Date.now() - activeJobStartMs) / 1000).toFixed(1)}s`;
      }, 250);

      return await new Promise((resolve) => {
        let settled = false;
        const finish = (val) => {
          if (settled) return;
          settled = true;
          resolve(val);
        };

        const handleTerminal = async (job) => {
          stopActiveJobWatch();
          activeJobId = null;
          if (job.status === 'cancelled') {
            updateJobBar(0, '任务已中止');
            setStatus('后台任务已中止', 'warn');
            setTimeout(() => { if (!activeJobId && $('jobProgressBarWrap')) $('jobProgressBarWrap').hidden = true; }, 1200);
            finish(null);
            return;
          }
          if (job.status === 'failed') {
            updateJobBar(100, '任务失败');
            setStatus(`任务失败: ${job.error || job.message || '未知错误'}`, 'err');
            setTimeout(() => { if (!activeJobId && $('jobProgressBarWrap')) $('jobProgressBarWrap').hidden = true; }, 1800);
            finish(null);
            return;
          }
          updateJobBar(100, '已完成');
          setTimeout(() => { if (!activeJobId && $('jobProgressBarWrap')) $('jobProgressBarWrap').hidden = true; }, 1200);
          let fullJob = job;
          if (!fullJob.result) {
            try {
              const fetched = await requestBridge(`/api/jobs/${job.job_id}`, 'GET');
              fullJob = fetched.job || job;
            } catch {}
          }
          const resultPayload = fullJob.result || fullJob;
          try {
            if (onComplete) onComplete(resultPayload, fullJob);
          } catch (cbErr) {
            setStatus(`结果渲染失败: ${cbErr && cbErr.message ? cbErr.message : String(cbErr)}`, 'err');
          }
          finish(resultPayload);
        };

        const startPolling = () => {
          if (activeJobPoll) return;
          activeJobPoll = setInterval(async () => {
            if (!activeJobId) { stopActiveJobWatch(); finish(null); return; }
            try {
              const resp = await requestBridge(`/api/jobs/${activeJobId}`, 'GET');
              const j = resp.job;
              if (!j) return;
              updateJobBar(j.progress_pct, j.message || j.stage);
              if (['completed', 'failed', 'cancelled'].includes(j.status)) {
                await handleTerminal(j);
              }
            } catch {}
          }, 800);
        };

        if (typeof EventSource === 'function') {
          try {
            const es = new EventSource(`${getBridgeBase()}/api/jobs/${activeJobId}/events`);
            activeJobEs = es;
            es.addEventListener('progress', (ev) => {
              try {
                const j = JSON.parse(ev.data);
                updateJobBar(j.progress_pct, j.message || j.stage);
              } catch {}
            });
            es.addEventListener('done', async (ev) => {
              try {
                const j = JSON.parse(ev.data);
                await handleTerminal(j);
              } catch { startPolling(); }
            });
            es.onerror = () => {
              try { es.close(); } catch {}
              activeJobEs = null;
              startPolling();
            };
          } catch {
            startPolling();
          }
        } else {
          startPolling();
        }
      });
    }

    async function collectSnapshot(opts = {}) {
      const api = getEda();
      if (!api) {
        if (state.standaloneSnapshot) {
          return state.standaloneSnapshot;
        }
        throw new Error('当前为独立预览模式，请点击顶部「载入演示板」或「导入快照」，或在嘉立创EDA专业版内打开面板');
      }
      const projInfo = await api.dmt_Project.getCurrentProjectInfo();
      if (!projInfo) {
        throw new Error('请先打开一个包含 PCB 文档的工程');
      }
      const allPolylines = await api.pcb_PrimitivePolyline.getAll();
      const outlines = [];
      for (const line of allPolylines || []) {
        if (Number(line.getState_Layer()) !== 11) continue;
        const poly = line.getState_Polygon();
        if (poly && typeof poly.getSource === 'function') outlines.push(poly.getSource());
      }
      const rawComps = await api.pcb_PrimitiveComponent.getAll();
      const components = [];
      const pads = [];
      const seenPadIds = new Set();
      const MECH_KEYS = [
        '3D Model Title', '3D Model Transform', 'Supplier Footprint', 'Supplier Part',
        'Z-Height of the Board', 'Height', 'Component Height', 'Body Height', 'Package Height',
        'Length of Mating Pin', 'Insulation Height', 'Length of End Connection Pin',
        'Mounting Type', 'Center Height', 'Length',
      ];
      const pickOther = (rawOther) => {
        const picked = {};
        if (rawOther && typeof rawOther === 'object') {
          for (const k of MECH_KEYS) {
            if (rawOther[k] !== undefined && rawOther[k] !== null && String(rawOther[k]).trim() !== '') {
              picked[k] = String(rawOther[k]);
            }
          }
        }
        return picked;
      };
      for (const comp of rawComps || []) {
        const cid = comp.getState_PrimitiveId();
        const designator = comp.getState_Designator() || '';
        const fpVal = comp.getState_Footprint();
        const fpName = typeof fpVal === 'string'
          ? fpVal
          : ((fpVal && (fpVal.name || fpVal.title || fpVal.uuid)) || '');
        const model3D = comp.getState_Model3D ? comp.getState_Model3D() : null;
        const model3DTitle = (model3D && typeof model3D === 'object' && model3D.name) ? String(model3D.name) : '';
        let otherProperty = {};
        try {
          if (comp.getState_OtherProperty) {
            otherProperty = pickOther(comp.getState_OtherProperty());
          }
        } catch {}
        components.push({
          primitiveId: cid,
          designator,
          name: comp.getState_Name() || '',
          footprint: String(fpName || ''),
          layer: Number(comp.getState_Layer()),
          x: comp.getState_X(),
          y: comp.getState_Y(),
          rotation: comp.getState_Rotation(),
          model3D: Boolean(model3D),
          model3DTitle,
          otherProperty,
          supplierId: comp.getState_SupplierId() || '',
        });
        const pins = await api.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid);
        for (const p of pins || []) {
          const pid = p.getState_PrimitiveId();
          if (seenPadIds.has(pid)) continue;
          seenPadIds.add(pid);
          pads.push({
            primitiveId: pid,
            componentId: cid,
            designator,
            padNumber: p.getState_PadNumber(),
            net: p.getState_Net() || '',
            layer: Number(p.getState_Layer()),
            x: p.getState_X(),
            y: p.getState_Y(),
            rotation: p.getState_Rotation(),
            pad: p.getState_Pad(),
            hole: p.getState_Hole(),
            metallization: Boolean(p.getState_Metallization()),
            padType: Number(p.getState_PadType()),
          });
        }
      }
      const standalonePads = api.pcb_PrimitivePad ? await api.pcb_PrimitivePad.getAll() : [];
      for (const p of standalonePads || []) {
        const pid = p.getState_PrimitiveId();
        if (seenPadIds.has(pid)) continue;
        seenPadIds.add(pid);
        pads.push({
          primitiveId: pid,
          componentId: '',
          designator: '',
          padNumber: p.getState_PadNumber(),
          net: p.getState_Net() || '',
          layer: Number(p.getState_Layer()),
          x: p.getState_X(),
          y: p.getState_Y(),
          rotation: p.getState_Rotation(),
          pad: p.getState_Pad(),
          hole: p.getState_Hole(),
          metallization: Boolean(p.getState_Metallization()),
          padType: Number(p.getState_PadType()),
        });
      }
      const rawVias = await api.pcb_PrimitiveVia.getAll();
      const vias = (rawVias || []).map(v => ({
        primitiveId: v.getState_PrimitiveId(),
        net: v.getState_Net() || '',
        x: v.getState_X(),
        y: v.getState_Y(),
        diameter: v.getState_Diameter(),
        holeDiameter: v.getState_HoleDiameter(),
        tentedBottom: true,
      }));
      let pcbUuid = null;
      try {
        if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === 'function') {
          const pcbInfo = await api.dmt_Pcb.getCurrentPcbInfo();
          if (pcbInfo && pcbInfo.uuid) pcbUuid = pcbInfo.uuid;
        }
      } catch {}
      // 可选：通过官方 LIB_Device.getByLcscIds 批量补全缺少直接高度字段的立创料号
      if (api.lib_Device && typeof api.lib_Device.getByLcscIds === 'function') {
        try {
          const needIds = Array.from(new Set(
            components
              .filter(c => c.supplierId && !(c.otherProperty && (c.otherProperty['Z-Height of the Board'] || c.otherProperty['Height'] || c.otherProperty['Length of Mating Pin'] || c.otherProperty['3D Model Title'])))
              .map(c => c.supplierId)
          ));
          for (let i = 0; i < needIds.length; i += 20) {
            const batch = needIds.slice(i, i + 20);
            const devs = await api.lib_Device.getByLcscIds(batch);
            if (!Array.isArray(devs)) continue;
            const byId = new Map();
            for (const d of devs) {
              const op = (d && d.otherProperty) || {};
              const sp = String(op['Supplier Part'] || '').trim();
              if (sp) byId.set(sp, d);
            }
            for (const c of components) {
              const d = byId.get(c.supplierId);
              if (!d) continue;
              if (!c.model3DTitle && d.model3DName) c.model3DTitle = String(d.model3DName);
              c.otherProperty = Object.assign({}, pickOther(d.otherProperty), c.otherProperty || {});
            }
          }
        } catch {}
      }

      // 可选/自动：抓真实 3D OBJ+MTL（兼容 JLCEDA V4 application/zip 包，同板会话内自动缓存）
      let obj3DText = '';
      let obj3DZipBase64 = '';
      const real3dEl = $('chkReal3dModels');
      const real3dPref = real3dEl ? Boolean(real3dEl.checked) : true;
      const want3D = Boolean(opts && (opts.include3DObj === true || (opts.include3DObj === 'auto' && real3dPref)));
      const forceRefresh3D = Boolean(opts && opts.forceRefresh3D);
      const cacheKey3D = `${projInfo.uuid || ''}:${pcbUuid || ''}`;
      const cached3D = (want3D && !forceRefresh3D && state.obj3DCache) ? state.obj3DCache.get(cacheKey3D) : null;
      if (cached3D) {
        obj3DText = cached3D.obj3DText || '';
        obj3DZipBase64 = cached3D.obj3DZipBase64 || '';
        update3DModelStatus({
          mode: 'cached_3d',
          label: `3D缓存 ${formatBytesCompact(cached3D.bytes)}`,
          reason: `已复用多板 LRU 缓存（${state.obj3DCache.size}/8 块板），如需重新导出请点击「同步 3D 实测层高」`,
          bytes: cached3D.bytes,
        });
      } else if (!want3D) {
        update3DModelStatus({
          mode: 'fallback_disabled',
          label: '分色包络（未启用 3D）',
          reason: real3dPref ? '当前操作未请求导出真实 3D 模型，使用分色器件包络。' : '已关闭「真实 3D 器件」开关，使用分色器件包络。',
        });
      } else if (!api.pcb_ManufactureData || typeof api.pcb_ManufactureData.get3DFile !== 'function') {
        update3DModelStatus({
          mode: 'fallback_no_api',
          label: '分色包络（无 3D 接口）',
          reason: '当前嘉立创EDA环境未提供 pcb_ManufactureData.get3DFile，已回退为分色器件包络。',
        });
      } else {
        try {
          setStatus('正在导出 3D OBJ+MTL 真实器件模型...');
          const objFile = await api.pcb_ManufactureData.get3DFile('jigcraft_3d', 'obj', ['Component Model'], 'Parts', true);
          if (objFile) {
            const ab = await objFile.arrayBuffer();
            const u8 = new Uint8Array(ab);
            if (u8.length <= 18 * 1024 * 1024) {
              if (u8.length >= 2 && u8[0] === 0x50 && u8[1] === 0x4b) {
                let bin = '';
                const chunk = 0x8000;
                for (let i = 0; i < u8.length; i += chunk) {
                  bin += String.fromCharCode.apply(null, u8.subarray(i, i + chunk));
                }
                obj3DZipBase64 = btoa(bin);
              } else {
                obj3DText = new TextDecoder().decode(u8);
              }
              if (obj3DText || obj3DZipBase64) {
                state.obj3DCache.set(cacheKey3D, { obj3DText, obj3DZipBase64, bytes: u8.length });
                update3DModelStatus({
                  mode: 'real_3d',
                  label: `真实 3D ${formatBytesCompact(u8.length)}`,
                  reason: `已导出并缓存当前板真实 3D 模型（${state.obj3DCache.size}/8 块板）。`,
                  bytes: u8.length,
                });
              } else {
                update3DModelStatus({
                  mode: 'fallback_empty',
                  label: '分色包络（空 3D 文件）',
                  reason: '导出的 3D 文件内容为空，已自动回退为分色器件包络。',
                });
                setStatus('导出的 3D 模型为空，已回退为分色器件包络。', 'warn');
              }
            } else {
              update3DModelStatus({
                mode: 'fallback_oversize',
                label: `分色包络（${formatBytesCompact(u8.length)} 超限）`,
                reason: `真实 3D 模型 ${formatBytesCompact(u8.length)} 超过 18 MB 上限，已自动回退为分色器件包络。`,
                bytes: u8.length,
              });
              setStatus(`真实 3D 模型超过 18MB 上限（${formatBytesCompact(u8.length)}），已自动回退为分色器件包络。`, 'warn');
            }
          } else {
            update3DModelStatus({
              mode: 'fallback_empty',
              label: '分色包络（无模型数据）',
              reason: '嘉立创EDA未返回 3D 模型文件，已回退为分色器件包络。',
            });
            setStatus('未获取到真实 3D 模型文件，已回退为分色器件包络。', 'warn');
          }
        } catch (err) {
          const msg = (err && err.message) ? String(err.message) : String(err || '未知错误');
          update3DModelStatus({
            mode: 'fallback_error',
            label: '分色包络（导出失败）',
            reason: `导出真实 3D 模型失败：${msg}，已自动回退为分色器件包络。`,
          });
          setStatus(`真实 3D 模型导出失败（${msg.slice(0, 80)}），已回退为分色器件包络。`, 'warn');
        }
      }

      return {
        schemaVersion: '1.0.0',
        sourceExtension: `eprj3-jigcraft-companion@${EXT_VERSION}`,
        projectName: projInfo.friendlyName || projInfo.name || 'dut_pcb',
        projectUuid: projInfo.uuid,
        pcbUuid,
        outlines,
        components,
        pads,
        vias,
        ...(obj3DText ? { obj3DText } : {}),
        ...(obj3DZipBase64 ? { obj3DZipBase64 } : {}),
        warnings: [],
      };
    }

    function savePrefs(patch = {}) {
      try {
        const cur = JSON.parse(localStorage.getItem(PREFS_KEY) || '{}');
        const next = { ...cur, ...patch };
        localStorage.setItem(PREFS_KEY, JSON.stringify(next));
      } catch {}
    }

    function restorePrefs() {
      try {
        const prefs = JSON.parse(localStorage.getItem(PREFS_KEY) || '{}');
        const fields = [
          'shellStyle', 'shellFastener', 'shellWall', 'shellClearance',
          'mbStyle', 'mbFastener', 'mbMargin',
          'jigProbeType', 'aiFastener', 'aiWall',
        ];
        for (const id of fields) {
          const el = $(id);
          if (el && prefs[id] != null && prefs[id] !== '') {
            el.value = String(prefs[id]);
          }
          if (el) {
            el.addEventListener('change', () => savePrefs({ [id]: el.value }));
          }
        }
        const real3dChk = $('chkReal3dModels');
        if (real3dChk) {
          if (prefs.real3dModels != null) real3dChk.checked = Boolean(prefs.real3dModels);
          real3dChk.addEventListener('change', () => savePrefs({ real3dModels: real3dChk.checked }));
        }
        if (prefs.activeTab && (TAB_GROUP_MAP[prefs.activeTab] || $(`pane-${prefs.activeTab}`))) {
          activateTab(prefs.activeTab || 'shell', false);
        } else {
          activateTab('shell', false);
        }
        setShellMode(prefs.shellMode === 'expert' ? 'expert' : 'wish', false);
      } catch {}
    }

    async function refreshTelemetry() {
      const isStandalone = !getEda();
      const demoBtn = $('btnLoadDemoBoard');
      const presetSel = $('demoPresetSelect');
      const impBtn = $('btnImportSnapshot');
      if (demoBtn) demoBtn.hidden = !isStandalone;
      if (presetSel) presetSel.hidden = !isStandalone;
      if (impBtn) impBtn.hidden = !isStandalone;

      const online = await checkBridge();
      if (!online) return;
      if (isStandalone) {
        await loadWishGallery(state.standaloneSnapshot || null);
        if (state.standaloneSnapshot) {
          setStatus('独立预览模式：已载入板卡数据，全部模块均可直接运行。', 'ok');
        } else {
          setStatus('独立预览模式：点选左侧任意样式卡即可自动加载演示板并生成 3D 预览。');
        }
        return;
      }
      try {
        const snapshot = await collectSnapshot();
        const data = await requestBridge('/api/inspect', 'POST', { snapshot });
        updateTelemetry(data.board);
        await loadWishGallery(snapshot);
        setStatus(`已同步工程遥测: ${data.project_name}`, 'ok');
      } catch (err) {
        await loadWishGallery(null);
        setStatus(err && err.message ? err.message : String(err));
      }
    }

    /* Tab switching (3 primary groups + sub-mode switcher, backward-compatible with all pane names) */
    const tabBtns = Array.from(document.querySelectorAll('.rail-tab'));
    const subTabBtns = Array.from(document.querySelectorAll('[data-sub-tab]'));
    const ctxItems = Array.from(document.querySelectorAll('[data-ctx-tab]'));

    function activateTab(tabName, persist = true) {
      const resolved = resolveTabTarget(tabName, state.groupLastTab, state.aiMode);
      const { group, paneName, subKey, nextAiMode } = resolved;
      if (nextAiMode) state.aiMode = nextAiMode;

      state.activeTab = subKey;
      if (!state.groupLastTab) state.groupLastTab = { enclosure: 'shell', inspect: 'audit', tools: 'ai-mesh' };
      state.groupLastTab[group] = subKey;
      const toolsHint = $('toolsMaintHint');
      if (toolsHint) toolsHint.hidden = group !== 'tools';

      for (const btn of tabBtns) {
        const active = btn.dataset.group === group;
        btn.setAttribute('aria-selected', String(active));
        btn.tabIndex = active ? 0 : -1;
        if (active) btn.scrollIntoView({ block: 'nearest', inline: 'center' });
      }
      for (const sb of subTabBtns) {
        const inGroup = sb.dataset.subGroup === group;
        sb.hidden = !inGroup;
        sb.setAttribute('aria-pressed', String(sb.dataset.subTab === subKey));
      }
      for (const el of ctxItems) {
        const match = el.dataset.ctxTab;
        el.hidden = match !== paneName && match !== subKey;
      }
      document.querySelectorAll('.tabpanel').forEach(pane => {
        pane.hidden = pane.id !== `pane-${paneName}`;
      });
      if (paneName === 'ai' && typeof switchAiMode === 'function') {
        switchAiMode(state.aiMode, false);
      }
      activeViewers.forEach((entry, stageId) => {
        if (!entry || !entry.ctrl || typeof entry.ctrl.setPaused !== 'function') return;
        const stageEl = $(stageId);
        const pane = stageEl ? stageEl.closest('.tabpanel') : null;
        const shouldPause = pane ? pane.id !== `pane-${paneName}` : false;
        entry.ctrl.setPaused(shouldPause);
      });
      if (persist) savePrefs({ activeTab: subKey });
    }
    tabBtns.forEach((btn, idx) => {
      btn.addEventListener('click', () => activateTab(btn.dataset.group || btn.dataset.tab));
      btn.addEventListener('keydown', e => {
        if (!['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) return;
        e.preventDefault();
        let next = idx;
        if (e.key === 'ArrowDown' || e.key === 'ArrowRight') next = (idx + 1) % tabBtns.length;
        if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') next = (idx - 1 + tabBtns.length) % tabBtns.length;
        if (e.key === 'Home') next = 0;
        if (e.key === 'End') next = tabBtns.length - 1;
        tabBtns[next].focus();
        activateTab(tabBtns[next].dataset.group || tabBtns[next].dataset.tab);
      });
    });
    subTabBtns.forEach(sb => {
      sb.addEventListener('click', () => activateTab(sb.dataset.subTab));
    });

    /* Interactive 3D Viewer loader & reusable stage */
    async function fetchRemoteText(path) {
      const api = getEda();
      const url = `${getBridgeBase()}${path}`;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === 'function') {
        const resp = await api.sys_ClientUrl.request(url, 'GET');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.text();
      }
      const resp = await fetch(url, { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      return await resp.text();
    }

    async function ensureViewer3DLoaded() {
      if (window.JigCraftViewer3D && typeof window.JigCraftViewer3D.createViewer === 'function') {
        return window.JigCraftViewer3D;
      }
      if (!viewer3dLoadingPromise) {
        viewer3dLoadingPromise = new Promise((resolve, reject) => {
          const isStandalonePreview = window.location && window.location.origin === getBridgeBase();
          const primarySrc = isStandalonePreview ? `${getBridgeBase()}/ui/viewer3d.js` : './viewer3d.bundle.js';
          const fallbackSrc = isStandalonePreview ? './viewer3d.bundle.js' : `${getBridgeBase()}/ui/viewer3d.js`;
          const tryInlineBridge = async () => {
            try {
              const jsCode = await fetchRemoteText('/ui/viewer3d.js');
              if (!jsCode || jsCode.length < 100) {
                throw new Error('返回的 viewer3d.js 为空');
              }
              const inlineScript = document.createElement('script');
              inlineScript.textContent = jsCode;
              document.head.appendChild(inlineScript);
              if (window.JigCraftViewer3D && typeof window.JigCraftViewer3D.createViewer === 'function') {
                resolve(window.JigCraftViewer3D);
              } else {
                reject(new Error('内联注入 viewer3d.js 后未注册 JigCraftViewer3D'));
              }
            } catch (e) {
              reject(new Error(`无法加载本地 3D 查看器脚本 (${primarySrc} / ${fallbackSrc} / inline): ${e && e.message ? e.message : String(e)}`));
            }
          };
          const tryLoad = (src, nextStep) => {
            const script = document.createElement('script');
            script.src = src;
            script.async = true;
            script.onload = () => {
              if (window.JigCraftViewer3D && typeof window.JigCraftViewer3D.createViewer === 'function') {
                resolve(window.JigCraftViewer3D);
              } else {
                nextStep();
              }
            };
            script.onerror = () => nextStep();
            document.head.appendChild(script);
          };
          tryLoad(primarySrc, () => tryLoad(fallbackSrc, () => { void tryInlineBridge(); }));
        }).catch(err => {
          viewer3dLoadingPromise = null;
          throw err;
        });
      }
      return viewer3dLoadingPromise;
    }

    function base64ToArrayBuffer(b64) {
      const bin = atob(b64);
      const len = bin.length;
      const bytes = new Uint8Array(len);
      for (let i = 0; i < len; i += 1) bytes[i] = bin.charCodeAt(i);
      return bytes.buffer;
    }

    async function fetchBundleParts(bundle) {
      if (!bundle || !bundle.token || !Array.isArray(bundle.parts)) return [];
      const out = [];
      for (const p of bundle.parts) {
        const cacheKey = `${bundle.token}:${p.key}`;
        let buf = viewerMeshCache.get(cacheKey);
        if (!buf) {
          const data = await requestBridge(`/api/viewer-mesh?token=${encodeURIComponent(bundle.token)}&part=${encodeURIComponent(p.key)}&encoding=base64`, 'GET');
          buf = base64ToArrayBuffer(data.b64 || '');
          if (viewerMeshCache.size >= VIEWER_CACHE_LIMIT) {
            const oldestKey = viewerMeshCache.keys().next().value;
            if (oldestKey !== undefined) viewerMeshCache.delete(oldestKey);
          }
          viewerMeshCache.set(cacheKey, buf);
        }
        out.push({
          key: p.key,
          label: p.label,
          color: p.color,
          explodeDir: Number(p.explode_dir || 0),
          opacity: p.opacity != null ? Number(p.opacity) : (p.key === 'mold_top' ? 0.72 : 1),
          highlight: Boolean(p.highlight || p.key === 'clash'),
          format: p.format || 'stl',
          defaultVisible: p.default_visible !== false,
          buffer: buf.slice(0),
        });
      }
      return out;
    }

    function disposeStageViewer(stageEl) {
      if (!stageEl || !stageEl.id) return;
      const prev = activeViewers.get(stageEl.id);
      if (prev && typeof prev.cleanup === 'function') {
        prev.cleanup();
      }
      if (prev && prev.ctrl && typeof prev.ctrl.dispose === 'function') {
        prev.ctrl.dispose();
      }
      activeViewers.delete(stageEl.id);
    }

    async function mountViewerBundle(stageEl, zoomBtn, bundle, title, fallbackImg, initialViewState = null, viewerOpts = {}) {
      if (!stageEl) return null;
      disposeStageViewer(stageEl);
      if (!bundle || !bundle.token || !bundle.parts || bundle.parts.length === 0) {
        stageEl.classList.remove('has-image');
        stageEl.onclick = null;
        if (zoomBtn) zoomBtn.disabled = true;
        stageEl.innerHTML = '<div class="empty"><p>当前结果暂未包含 3D 网格，请先生成 3D 夹具或外壳。</p></div>';
        return null;
      }
      stageEl.classList.remove('has-image');
      stageEl.onclick = null;
      stageEl.innerHTML = '<div class="skeleton" aria-label="正在加载 3D 交互模型"></div>';

      try {
        const lib = await ensureViewer3DLoaded();
        if (!lib.isWebGLAvailable()) {
          if (fallbackImg) {
            const reason = '当前渲染环境不支持 WebGL，已回退为静态 2D 工程图';
            renderStageImage(stageEl, zoomBtn, fallbackImg, title);
            const warnBar = document.createElement('div');
            warnBar.className = 'result-banner warn';
            warnBar.style.marginBottom = '6px';
            warnBar.textContent = `3D 交互回退为静态 2D 图：${reason}`;
            stageEl.insertBefore(warnBar, stageEl.firstChild);
            setStatus(reason, 'err');
          } else {
            stageEl.innerHTML = '<div class="empty"><p>当前环境不支持 WebGL，无法启动 3D 交互视口。</p></div>';
          }
          return null;
        }
        const loadedParts = await fetchBundleParts(bundle);
        const wrap = document.createElement('div');
        wrap.className = 'viewer3d-wrap';
        const host = document.createElement('div');
        host.className = 'viewer3d-host';
        const bar = document.createElement('div');
        bar.className = 'viewer3d-bar';

        const row1 = document.createElement('div');
        row1.className = 'viewer3d-row';
        row1.innerHTML = `
          <div class="seg" role="group" aria-label="视角预设">
            <button type="button" data-v3d="preset" data-preset="top">顶</button>
            <button type="button" data-v3d="preset" data-preset="front">前</button>
            <button type="button" data-v3d="preset" data-preset="right">右</button>
            <button type="button" data-v3d="preset" data-preset="iso">等轴</button>
            <button type="button" data-v3d="reset">复位</button>
          </div>
          <button type="button" class="btn sm" data-v3d="wire" aria-pressed="false">线框</button>
          <button type="button" class="btn sm" data-v3d="measure" aria-pressed="false" title="点击模型表面两点测量距离">测距</button>
          <button type="button" class="btn sm" data-v3d="clearMeasure" hidden>清测距</button>
          <label class="viewer3d-ctrl"><span>爆炸</span><input type="range" min="0" max="24" step="1" value="0" data-v3d="explode" /><span class="mono" data-v3d="explodeVal">0mm</span></label>
          <label class="viewer3d-ctrl"><span>剖切</span><select data-v3d="clipAxis"><option value="none">关闭</option><option value="z">Z 水平</option><option value="x">X 纵向</option></select><input type="range" min="0" max="100" step="1" value="100" data-v3d="clipPos" disabled /></label>
        `;
        const chipsWrap = document.createElement('div');
        chipsWrap.className = 'viewer3d-chips';
        bar.appendChild(row1);
        bar.appendChild(chipsWrap);

        wrap.appendChild(host);
        wrap.appendChild(bar);
        stageEl.innerHTML = '';
        stageEl.appendChild(wrap);

        const hint = document.createElement('span');
        hint.className = 'viewer3d-hint';
        hint.textContent = '左键旋转 · 滚轮缩放 · 右键平移';

        const pickCard = document.createElement('div');
        pickCard.className = 'viewer3d-pick-card';
        pickCard.hidden = true;
        const measureHud = document.createElement('div');
        measureHud.className = 'viewer3d-measure-hud mono';
        measureHud.hidden = true;

        const clearMeasureBtn = row1.querySelector('[data-v3d="clearMeasure"]');
        const curTheme = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
        const onComponentAction = (viewerOpts && typeof viewerOpts.onComponentAction === 'function')
          ? viewerOpts.onComponentAction
          : null;
        const QUICK_ACTIONS = [
          { action: 'avoid', label: '包进去' },
          { action: 'ignore', label: '忽略' },
          { action: 'top_cutout', label: '顶开窗' },
          { action: 'side_slot', label: '侧开口' },
          { action: 'button', label: '按压键帽' },
          { action: 'display', label: '屏幕窗' },
          { action: 'rotary', label: '旋钮孔' },
          { action: 'auto', label: '恢复自动' },
        ];
        const hidePickCard = (clearSelection = true) => {
          pickCard.hidden = true;
          if (clearSelection && typeof ctrl.selectComponent === 'function') {
            ctrl.selectComponent(null);
          }
        };
        const renderPickCard = (t) => {
          if (!t) {
            pickCard.hidden = true;
            return;
          }
          const actionGridHtml = onComponentAction
            ? `
              <div class="viewer3d-pick-actions" role="menu" aria-label="器件外壳处理策略">
                ${QUICK_ACTIONS.map(a => `<button type="button" role="menuitem" class="viewer3d-pick-act" data-pick-action="${a.action}">${a.label}</button>`).join('')}
              </div>
              <div class="viewer3d-pick-hrow">
                <span>高度</span>
                <input type="number" step="0.5" min="0.2" max="80" value="${Number(t.height_mm || 2).toFixed(1)}" data-pick-height="1" aria-label="器件高度毫米" />
                <span>mm</span>
                <button type="button" class="btn sm" data-pick-apply-h="1" style="height:22px;padding:0 6px;font-size:10.5px;">改高度</button>
              </div>
            `
            : '';
          pickCard.innerHTML = `
            <div class="viewer3d-pick-head">
              <span>${escapeHtml(t.designator || '器件')}${t.board_id ? ' · ' + escapeHtml(t.board_id) : ''}</span>
              <button type="button" class="btn sm" data-pick-close="1" style="height:20px;padding:0 5px;font-size:10.5px;">×</button>
            </div>
            <div class="viewer3d-pick-meta">${escapeHtml(t.name || '')} ${t.footprint ? '(' + escapeHtml(t.footprint) + ')' : ''}</div>
            <div class="viewer3d-pick-meta mono">高度 ${Number(t.height_mm || 0).toFixed(2)} mm · ${escapeHtml(t.height_source || 'unknown')}</div>
            ${actionGridHtml}
            <button type="button" class="btn sm primary" data-pick-locate="1" style="margin-top:3px;">在嘉立创EDA定位</button>
          `;
          pickCard.hidden = false;
          const cBtn = pickCard.querySelector('[data-pick-close]');
          if (cBtn) cBtn.onclick = () => hidePickCard(true);
          if (onComponentAction) {
            pickCard.querySelectorAll('[data-pick-action]').forEach((aBtn) => {
              aBtn.onclick = async () => {
                const act = aBtn.dataset.pickAction;
                pickCard.hidden = true;
                await onComponentAction({ designator: t.designator, action: act });
              };
            });
            const applyHBtn = pickCard.querySelector('[data-pick-apply-h]');
            const hInput = pickCard.querySelector('[data-pick-height]');
            if (applyHBtn && hInput) {
              applyHBtn.onclick = async () => {
                const hVal = Number(hInput.value);
                if (!Number.isFinite(hVal) || hVal < 0.2 || hVal > 80) {
                  setStatus('器件高度须在 0.2–80 mm 之间', 'warn');
                  return;
                }
                pickCard.hidden = true;
                await onComponentAction({ designator: t.designator, action: 'auto', height_mm: hVal });
              };
            }
          }
          const lBtn = pickCard.querySelector('[data-pick-locate]');
          if (lBtn) lBtn.onclick = async () => {
            const api = getEda();
            if (api && t.designator && api.pcb_SelectControl && typeof api.pcb_SelectControl.doCrossProbeSelect === 'function') {
              try {
                await api.pcb_SelectControl.doCrossProbeSelect([t.designator], [], [], true, true);
                setStatus(`已在嘉立创EDA画布定位 ${t.designator}`, 'ok');
              } catch (e) {
                setStatus(`画布定位失败: ${e && e.message ? e.message : String(e)}`, 'warn');
              }
            } else {
              setStatus(`独立预览模式：已选中 ${t.designator}（在嘉立创EDA内可一键交叉定位）`, 'warn');
            }
          };
        };
        const onPickKeydown = (ev) => {
          if (ev.key === 'Escape' && !pickCard.hidden) {
            hidePickCard(true);
          }
        };
        document.addEventListener('keydown', onPickKeydown);
        const ctrl = lib.createViewer(host, {
          theme: curTheme,
          onPick: (t) => renderPickCard(t),
          onMeasure: (m) => {
            if (!m) {
              measureHud.hidden = true;
              if (clearMeasureBtn) clearMeasureBtn.hidden = true;
              return;
            }
            if (clearMeasureBtn) clearMeasureBtn.hidden = false;
            if (m.dist_mm == null) {
              measureHud.textContent = `A: (${m.p1[0]}, ${m.p1[1]}, ${m.p1[2]}) · 请点击第 2 点`;
            } else {
              measureHud.textContent = `d=${m.dist_mm.toFixed(2)} mm | ΔX=${m.dx_mm.toFixed(2)} ΔY=${m.dy_mm.toFixed(2)} ΔZ=${m.dz_mm.toFixed(2)}`;
            }
            measureHud.hidden = false;
          },
        });
        host.appendChild(hint);
        host.appendChild(pickCard);
        host.appendChild(measureHud);
        await ctrl.loadParts(loadedParts, { pickTargets: bundle.pick_targets || [] });

        const st = typeof ctrl.getStats === 'function' ? ctrl.getStats() : null;
        if (st && Array.isArray(st.sizeMm) && (st.sizeMm[0] > 0 || st.sizeMm[1] > 0 || st.sizeMm[2] > 0)) {
          const dimsBadge = document.createElement('span');
          dimsBadge.className = 'viewer3d-dims mono';
          const modeTag = bundle.has_real_3d ? ' · 真实 3D 器件' : ' · 分色器件包络';
          dimsBadge.textContent = `${st.sizeMm[0]} × ${st.sizeMm[1]} × ${st.sizeMm[2]} mm · ${(st.triangles / 1000).toFixed(1)}k 面${modeTag}`;
          host.appendChild(dimsBadge);
        }

        const chipByKey = new Map();
        for (const p of loadedParts) {
          const chip = document.createElement('button');
          chip.type = 'button';
          chip.className = 'viewer3d-chip';
          const initVis = p.defaultVisible !== false;
          chip.setAttribute('aria-pressed', String(initVis));
          chip.innerHTML = `<span class="viewer3d-swatch" style="background:${escapeHtml(p.color)};"></span><span>${escapeHtml(p.label)}</span>`;
          chip.addEventListener('click', () => {
            const next = chip.getAttribute('aria-pressed') !== 'true';
            chip.setAttribute('aria-pressed', String(next));
            ctrl.setPartVisible(p.key, next);
          });
          chipsWrap.appendChild(chip);
          chipByKey.set(p.key, chip);
        }

        const explodeEl = row1.querySelector('[data-v3d="explode"]');
        const explodeVal = row1.querySelector('[data-v3d="explodeVal"]');
        const clipAxisEl = row1.querySelector('[data-v3d="clipAxis"]');
        const clipPosEl = row1.querySelector('[data-v3d="clipPos"]');
        const wireBtn = row1.querySelector('[data-v3d="wire"]');
        const measureBtn = row1.querySelector('[data-v3d="measure"]');
        const resetBtn = row1.querySelector('[data-v3d="reset"]');

        explodeEl.addEventListener('input', () => {
          const v = Number(explodeEl.value || 0);
          explodeVal.textContent = `${v}mm`;
          ctrl.setExplode(v);
        });
        const updateClip = () => {
          const axis = clipAxisEl.value;
          clipPosEl.disabled = axis === 'none';
          ctrl.setClip(axis, Number(clipPosEl.value || 100) / 100);
        };
        clipAxisEl.addEventListener('change', updateClip);
        clipPosEl.addEventListener('input', updateClip);
        wireBtn.addEventListener('click', () => {
          const next = wireBtn.getAttribute('aria-pressed') !== 'true';
          wireBtn.setAttribute('aria-pressed', String(next));
          ctrl.setWireframe(next);
        });
        if (measureBtn) {
          measureBtn.addEventListener('click', () => {
            const next = measureBtn.getAttribute('aria-pressed') !== 'true';
            measureBtn.setAttribute('aria-pressed', String(next));
            if (typeof ctrl.setMeasureMode === 'function') ctrl.setMeasureMode(next);
            if (next) {
              measureHud.textContent = '测距模式：依次点击模型表面两点';
              measureHud.hidden = false;
            }
          });
        }
        if (clearMeasureBtn) {
          clearMeasureBtn.addEventListener('click', () => {
            if (typeof ctrl.clearMeasure === 'function') ctrl.clearMeasure();
          });
        }
        row1.querySelectorAll('[data-v3d="preset"]').forEach((pBtn) => {
          pBtn.addEventListener('click', () => {
            if (typeof ctrl.setViewPreset === 'function') ctrl.setViewPreset(pBtn.dataset.preset || 'iso');
          });
        });
        resetBtn.addEventListener('click', () => ctrl.resetCamera());

        if (initialViewState && typeof ctrl.applyViewState === 'function') {
          ctrl.applyViewState(initialViewState);
          if (initialViewState.explode != null) {
            explodeEl.value = String(initialViewState.explode);
            explodeVal.textContent = `${initialViewState.explode}mm`;
          }
          if (initialViewState.clipAxis != null) {
            clipAxisEl.value = initialViewState.clipAxis;
            clipPosEl.disabled = initialViewState.clipAxis === 'none';
          }
          if (initialViewState.clipRatio != null) {
            clipPosEl.value = String(Math.round(Number(initialViewState.clipRatio) * 100));
          }
          if (initialViewState.wireframe != null) {
            wireBtn.setAttribute('aria-pressed', String(Boolean(initialViewState.wireframe)));
          }
          if (Array.isArray(initialViewState.hiddenKeys)) {
            const hiddenSet = new Set(initialViewState.hiddenKeys);
            chipByKey.forEach((chip, key) => chip.setAttribute('aria-pressed', String(!hiddenSet.has(key))));
          }
        }

        const showPickCardForTarget = (designator) => {
          const targets = Array.isArray(bundle.pick_targets) ? bundle.pick_targets : [];
          const found = targets.find(item => String(item.designator || '').toUpperCase() === String(designator || '').toUpperCase());
          if (!found) return false;
          if (typeof ctrl.selectComponent === 'function') ctrl.selectComponent(found.designator);
          renderPickCard(found);
          return true;
        };
        const cleanup = () => {
          document.removeEventListener('keydown', onPickKeydown);
        };
        const handle = { ctrl, bundle, explodeEl, explodeVal, clipAxisEl, clipPosEl, wireBtn, showPickCardForTarget, cleanup };
        if (stageEl.id) activeViewers.set(stageEl.id, handle);
        if (zoomBtn) {
          zoomBtn.disabled = false;
          zoomBtn.onclick = () => {
            const snapState = typeof ctrl.getState === 'function' ? ctrl.getState() : null;
            open3DLightbox(bundle, title, snapState);
          };
        }
        return handle;
      } catch (err) {
        const rawReason = err && err.message ? err.message : String(err);
        const isExpired = /404|token.*not found/i.test(rawReason);
        const reason = isExpired
          ? '历史任务的 3D 网格缓存已随桥接重启清理，已显示保存的静态工程图（重新生成即可恢复交互 3D）'
          : rawReason;
        if (fallbackImg) {
          renderStageImage(stageEl, zoomBtn, fallbackImg, title);
          const warnBar = document.createElement('div');
          warnBar.className = 'result-banner warn';
          warnBar.style.marginBottom = '6px';
          warnBar.textContent = isExpired ? reason : `3D 交互回退为静态 2D 图：${reason}`;
          stageEl.insertBefore(warnBar, stageEl.firstChild);
          setStatus(reason, isExpired ? 'warn' : 'err');
        } else {
          stageEl.innerHTML = `<div class="empty"><p>3D 视口加载失败: ${escapeHtml(reason)}</p></div>`;
        }
        return null;
      }
    }

    async function open3DLightbox(bundle, title, initialViewState = null) {
      if (!bundle) return;
      if (lightboxViewerHandle && typeof lightboxViewerHandle.dispose === 'function') {
        lightboxViewerHandle.dispose();
        lightboxViewerHandle = null;
      }
      $('lightboxTitle').textContent = title || '3D 交互高清预览';
      $('btnToggleZoom').hidden = true;
      const body = $('lightboxBody');
      body.classList.remove('zoom-actual');
      body.classList.add('has-3d');
      body.innerHTML = '';
      const dlgStage = document.createElement('div');
      dlgStage.style.width = '100%';
      dlgStage.style.height = '100%';
      dlgStage.style.display = 'flex';
      body.appendChild(dlgStage);
      lightbox.showModal();
      const handle = await mountViewerBundle(dlgStage, null, bundle, title, '', initialViewState);
      lightboxViewerHandle = handle ? handle.ctrl : null;
    }

    /* Stage rendering & Lightbox */
    function setStageLoading(stageEl) {
      disposeStageViewer(stageEl);
      stageEl.classList.remove('has-image');
      stageEl.onclick = null;
      stageEl.innerHTML = '<div class="skeleton" aria-label="正在生成预览"></div>';
    }

    function renderStageImage(stageEl, zoomBtn, dataUri, title) {
      disposeStageViewer(stageEl);
      if (!dataUri) {
        stageEl.classList.remove('has-image');
        stageEl.onclick = null;
        if (zoomBtn) zoomBtn.disabled = true;
        stageEl.innerHTML = '<div class="empty"><p>当前视图暂无渲染图像，请切换模式或重新生成。</p></div>';
        return;
      }
      stageEl.classList.add('has-image');
      const img = document.createElement('img');
      img.src = dataUri;
      img.alt = title;
      stageEl.innerHTML = '';
      stageEl.appendChild(img);
      const hint = document.createElement('span');
      hint.className = 'zoom-hint';
      hint.textContent = '点击放大';
      stageEl.appendChild(hint);
      const openFn = () => openLightbox(dataUri, title);
      stageEl.onclick = openFn;
      if (zoomBtn) {
        zoomBtn.disabled = false;
        zoomBtn.onclick = openFn;
      }
    }

    const lightbox = $('lightboxDialog');
    lightbox.addEventListener('close', () => {
      if (lightboxViewerHandle && typeof lightboxViewerHandle.dispose === 'function') {
        lightboxViewerHandle.dispose();
        lightboxViewerHandle = null;
      }
      $('lightboxBody').classList.remove('has-3d');
      $('btnToggleZoom').hidden = false;
    });
    function openLightbox(src, title) {
      if (!src) return;
      if (lightboxViewerHandle && typeof lightboxViewerHandle.dispose === 'function') {
        lightboxViewerHandle.dispose();
        lightboxViewerHandle = null;
      }
      state.lightboxZoomActual = false;
      $('btnToggleZoom').hidden = false;
      $('lightboxTitle').textContent = title || '工程图高清预览';
      const body = $('lightboxBody');
      body.classList.remove('zoom-actual', 'has-3d');
      body.innerHTML = '';
      const img = document.createElement('img');
      img.src = src;
      img.alt = title || '工程图放大预览';
      body.appendChild(img);
      $('btnToggleZoom').textContent = '原始大小 (100%)';
      lightbox.showModal();
    }
    $('btnToggleZoom').addEventListener('click', () => {
      state.lightboxZoomActual = !state.lightboxZoomActual;
      $('lightboxBody').classList.toggle('zoom-actual', state.lightboxZoomActual);
      $('btnToggleZoom').textContent = state.lightboxZoomActual ? '适配窗口' : '原始大小 (100%)';
    });
    // Fallback light-dismiss for engines without closedby
    if (!('closedBy' in HTMLDialogElement.prototype)) {
      const outside = (e, dlg) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      let pressedOut = false;
      lightbox.addEventListener('pointerdown', e => { pressedOut = outside(e, lightbox); });
      lightbox.addEventListener('pointerup', e => { if (pressedOut && outside(e, lightbox)) lightbox.close(); });
    }

    /* Audit rendering */
    async function locateDesignator(designator) {
      if (!designator) return;
      const api = getEda();
      if (!api) return;
      try {
        await api.pcb_SelectControl.doCrossProbeSelect([designator], [], [], true, true);
        if (api.dmt_EditorControl && typeof api.dmt_EditorControl.zoomToSelectedPrimitives === 'function') {
          await api.dmt_EditorControl.zoomToSelectedPrimitives();
        }
        setStatus(`已在 PCB 画布高亮并缩放定位: ${designator}`, 'ok');
      } catch (err) {
        setStatus(`画布定位失败 (${designator}): ${err && err.message ? err.message : String(err)}`, 'err');
      }
    }

    function renderAuditIssues() {
      const list = $('auditIssueList');
      list.innerHTML = '';
      const filtered = state.auditIssues.filter(item => {
        if (state.auditFilter === 'all') return true;
        return String(item.severity || 'info').toLowerCase() === state.auditFilter;
      });
      if (filtered.length === 0) {
        const li = document.createElement('li');
        li.className = 'empty';
        li.style.margin = 'auto';
        li.innerHTML = '<p>当前筛选条件下无机械审计发现项。</p>';
        list.appendChild(li);
        return;
      }
      for (const item of filtered) {
        const sev = String(item.severity || 'info').toLowerCase();
        const li = document.createElement('li');
        li.className = 'issue-item';
        const main = document.createElement('div');
        main.className = 'issue-main';
        const badge = document.createElement('span');
        badge.className = `badge ${sev === 'error' ? 'error' : sev === 'warning' ? 'warning' : 'info'}`;
        badge.textContent = sev === 'error' ? '错误' : sev === 'warning' ? '警告' : '提示';
        const text = document.createElement('span');
        text.className = 'issue-text';
        text.textContent = item.message || '';
        main.appendChild(badge);
        main.appendChild(text);
        li.appendChild(main);
        if (item.designator) {
          const pill = document.createElement('span');
          pill.className = 'locate-pill mono';
          pill.textContent = `定位 ${item.designator}`;
          li.appendChild(pill);
          li.addEventListener('click', () => locateDesignator(item.designator));
        }
        list.appendChild(li);
      }
    }

    document.querySelectorAll('[data-filter]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.auditFilter = btn.dataset.filter;
        document.querySelectorAll('[data-filter]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
        renderAuditIssues();
      });
    });

    /* View switchers */
    document.querySelectorAll('[data-jig-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.jigView = btn.dataset.jigView;
        document.querySelectorAll('[data-jig-view]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
        if (state.jigView === '3d') {
          mountViewerBundle($('jigStage'), $('btnZoomJig'), state.jigViewerBundle, '单板针床 3D 交互预览', state.jigAssets.cad);
        } else {
          const src = state.jigAssets[state.jigView];
          const title = state.jigView === 'svg' ? '单板针床 2D 镜像核验 SVG' : '单板针床 4 视图预览';
          if (src) renderStageImage($('jigStage'), $('btnZoomJig'), src, title);
        }
      });
    });

    document.querySelectorAll('[data-shell-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.shellView = btn.dataset.shellView;
        document.querySelectorAll('[data-shell-view]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
        if (state.shellView === '3d') {
          mountViewerBundle(
            $('shellStage'),
            $('btnZoomShell'),
            state.shellViewerBundle,
            '异形外壳 3D 交互预览',
            state.shellAssets.preview,
            null,
            { onComponentAction: handleShellComponentAction },
          );
        } else {
          const src = state.shellAssets[state.shellView];
          const title = state.shellView === 'preview' ? '外壳与装配 4 视图预览' : '拔模角与倒扣热力图';
          if (src) renderStageImage($('shellStage'), $('btnZoomShell'), src, title);
        }
      });
    });

    document.querySelectorAll('[data-ai-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.aiView = btn.dataset.aiView;
        document.querySelectorAll('[data-ai-view]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
        if (state.aiView === '3d') {
          mountViewerBundle($('aiStage'), $('btnZoomAi'), state.aiViewerBundle, 'AI 3D 塑壳交互预览', state.aiAssets.preview);
        } else {
          const src = state.aiAssets[state.aiView];
          const title = state.aiView === 'preview' ? 'AI 3D 塑壳 4 视图预览' : 'AI 3D 塑壳拔模热力图';
          if (src) renderStageImage($('aiStage'), $('btnZoomAi'), src, title);
        }
      });
    });

    document.querySelectorAll('[data-dxf-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        state.dxfView = btn.dataset.dxfView;
        document.querySelectorAll('[data-dxf-view]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
        if (state.dxfView === '3d') {
          mountViewerBundle($('dxfStage'), $('btnZoomDxf'), state.dxfViewerBundle, 'DXF 改版 3D 夹具交互预览', state.dxfAssets.cad);
        } else if (state.dxfAssets.cad) {
          renderStageImage($('dxfStage'), $('btnZoomDxf'), state.dxfAssets.cad, 'DXF 改版 4 视图预览');
        }
      });
    });

    $('aiProvider').addEventListener('change', () => {
      const p = $('aiProvider').value;
      $('aiMeshPathField').hidden = p !== 'file';
      $('aiEndpointField').hidden = p !== 'hunyuan_http';
    });

    /* AI Mode Switch (slimmed: AI Mesh only) */
    function switchAiMode(_mode, syncHeader = true) {
      state.aiMode = 'mesh';
      if (syncHeader && state.activeTab && (state.activeTab === 'ai-mesh' || state.activeTab === 'ai')) {
        state.activeTab = 'ai-mesh';
      }
    }

    /* Actions */
    async function runWithBusy(btn, busyLabel, fn) {
      const origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = busyLabel;
      try {
        await fn();
      } catch (err) {
        setStatus(err && err.message ? err.message : String(err), 'err');
      } finally {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    }

    async function executeAudit(include3DObj) {
      setStatus(include3DObj ? '正在采集 PCB 与 3D 实测模型并执行审计...' : '正在采集 PCB 快照并执行机械审计...');
      const snapshot = await collectSnapshot({ include3DObj, forceRefresh3D: Boolean(include3DObj) });
      const data = await requestBridge('/api/audit', 'POST', { snapshot });
      updateTelemetry(data.board);
      state.auditIssues = data.issues || [];
      state.auditProjectKey = data.project_key || (data.board && data.board.project_name) || '';
      renderHeightSummary(data.height_summary || null);
      renderUncertainOverrides(data.uncertain_components || []);
      const stEl = $('kpiAuditStatus');
      stEl.textContent = data.ok ? 'PASS' : 'FAIL';
      stEl.className = 'kpi-val ' + (data.ok ? 'ok' : 'err');
      const errEl = $('kpiAuditErr');
      errEl.textContent = String(data.error_count ?? 0);
      errEl.className = 'kpi-val ' + ((data.error_count || 0) > 0 ? 'err' : 'ok');
      const warnEl = $('kpiAuditWarn');
      warnEl.textContent = String(data.warning_count ?? 0);
      warnEl.className = 'kpi-val ' + ((data.warning_count || 0) > 0 ? 'warn' : '');
      renderAuditIssues();
      setStatus(`机械审计完成: ${data.ok ? 'PASS' : 'FAIL'}（错误 ${data.error_count ?? 0}，警告 ${data.warning_count ?? 0}）`, data.ok ? 'ok' : 'err');
    }

    $('btnRunAudit').addEventListener('click', () => runWithBusy($('btnRunAudit'), '审计中...', () => executeAudit(false)));
    if ($('btnSync3DHeights')) {
      $('btnSync3DHeights').addEventListener('click', () => runWithBusy($('btnSync3DHeights'), '同步 3D 中...', () => executeAudit(true)));
    }

    function applyJigResult(data) {
      updateTelemetry(data.board);
      state.jigAssets.svg = data.overlay_svg_b64 ? `data:image/svg+xml;base64,${data.overlay_svg_b64}` : '';
      state.jigAssets.cad = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : '';
      state.jigViewerBundle = data.viewer_bundle || null;
      if (state.jigViewerBundle) {
        state.jigView = '3d';
        document.querySelectorAll('[data-jig-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.jigView === '3d')));
        mountViewerBundle($('jigStage'), $('btnZoomJig'), state.jigViewerBundle, '单板针床 3D 交互预览', state.jigAssets.cad);
      } else {
        state.jigView = state.jigAssets[state.jigView] ? state.jigView : (state.jigAssets.svg ? 'svg' : 'cad');
        document.querySelectorAll('[data-jig-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.jigView === state.jigView)));
        renderStageImage($('jigStage'), $('btnZoomJig'), state.jigAssets[state.jigView], state.jigView === 'svg' ? '单板针床 2D 镜像核验 SVG' : '单板针床 4 视图预览');
      }

      $('kpiJigProbes').textContent = `${data.probe_count ?? '--'} / ${data.target_net_count ?? '--'}`;
      $('kpiJigCov').textContent = `${Math.round(Number(data.coverage_ratio || 0) * 100)}%`;
      $('kpiJigAlign').textContent = data.alignment_strategy || '--';
      $('kpiJigInterf').textContent = data.interference_mm3 == null ? '未执行' : `${Number(data.interference_mm3).toFixed(3)} mm³`;

      const issWrap = $('jigIssuesWrap');
      const issList = $('jigIssueList');
      issList.innerHTML = '';
      if (data.issues && data.issues.length > 0) {
        issWrap.hidden = false;
        for (const iss of data.issues) {
          const li = document.createElement('li');
          li.className = 'issue-item';
          li.style.cursor = 'default';
          li.innerHTML = `<div class="issue-main"><span class="badge ${iss.severity === 'error' ? 'error' : 'warning'}">${escapeHtml(iss.net || iss.code)}</span><span class="issue-text">${escapeHtml(iss.message)}</span></div>`;
          issList.appendChild(li);
        }
      } else {
        issWrap.hidden = true;
      }
      setDeliverables(data.output_dir, data.files);
      setStatus(`针床规划完成: 命中 ${data.probe_count ?? 0}/${data.target_net_count ?? 0} (${Math.round(Number(data.coverage_ratio || 0) * 100)}%)`, data.ok ? 'ok' : 'err');
    }

    $('btnRunJig').addEventListener('click', () => runWithBusy($('btnRunJig'), '规划中...', async () => {
      const mode = $('jig3dMode').value;
      setStatus(mode === 'fast' ? '正在规划 DFT 弹簧探针与 2D 镜像 SVG...' : '正在规划 DFT 针床并编译 3D 夹具与干涉校验...');
      setStageLoading($('jigStage'));
      const snapshot = await collectSnapshot({ include3DObj: mode !== 'fast' ? 'auto' : false });
      const payload = {
        snapshot,
        probe_type: $('jigProbeType').value,
        nets: $('jigNets').value.trim() || null,
        allow_vias: $('jigAllowVias').checked,
        allow_downgrade: $('jigAllowDowngrade').checked,
        generate_3d: mode !== 'fast',
        enclosure_mode: mode === 'enc',
        build_report: $('jigBuildReport').checked,
      };
      if (mode !== 'fast' && typeof runAsyncJob === 'function') {
        await runAsyncJob('plan_jig', payload, applyJigResult);
      } else {
        applyJigResult(await requestBridge('/api/plan-jig', 'POST', payload));
      }
    }));

    /* Non-destructive 1:1 mirrored carrier PCB creator in JLCEDA */
    async function createCarrierPcbInEda(api, args) {
      let curProj = null;
      try { curProj = await api.dmt_Project.getCurrentProjectInfo(); } catch {}
      let curPcb = null;
      try {
        if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === 'function') {
          curPcb = await api.dmt_Pcb.getCurrentPcbInfo();
        }
      } catch {}
      const projectUuid = args.projectUuid || (curProj && curProj.uuid) || '';
      const dutPcbUuid = args.dutPcbUuid || (curPcb && curPcb.uuid) || '';
      const carrierName = args.carrierName;
      const existingPcbs = await api.dmt_Pcb.getAllPcbsInfo();
      for (const p of existingPcbs || []) {
        if (p.name === carrierName) {
          if (dutPcbUuid && p.uuid === dutPcbUuid) {
            throw new Error(`REFUSE_DELETE_DUT_PCB: 拒绝删除原 DUT PCB (${carrierName})`);
          }
          await api.dmt_Pcb.deletePcb(p.uuid);
          if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 60000);
        }
      }
      const pcbUuid = await api.dmt_Pcb.createPcb();
      if (!pcbUuid) throw new Error('dmt_Pcb.createPcb() 返回空');
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 60000);
      await api.dmt_Pcb.modifyPcbName(pcbUuid, carrierName);
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 60000);
      const tabId = await api.dmt_EditorControl.openDocument(pcbUuid);
      if (tabId) await api.dmt_EditorControl.waitForDocumentReady(tabId, 60000);

      const ob = args.outlineMil;
      let outlinePoly = (args.outlinePolyFlat && args.outlinePolyFlat.length >= 8)
        ? api.pcb_MathPolygon.createPolygon(args.outlinePolyFlat)
        : null;
      if (!outlinePoly) outlinePoly = api.pcb_MathPolygon.createPolygon(['R', ob.xLeft, ob.yTop, ob.w, ob.h, 0, ob.r]);
      await api.pcb_PrimitivePolyline.create('', 11, outlinePoly, 10, false);

      const db = args.dutRefMil;
      let dutRefPoly = (args.dutRefPolyFlat && args.dutRefPolyFlat.length >= 8)
        ? api.pcb_MathPolygon.createPolygon(args.dutRefPolyFlat)
        : null;
      if (!dutRefPoly) dutRefPoly = api.pcb_MathPolygon.createPolygon(['R', db.xLeft, db.yTop, db.w, db.h, 0, db.r]);
      await api.pcb_PrimitivePolyline.create('', 3, dutRefPoly, 8, false);

      for (const mh of args.mountingHolesMil || []) {
        await api.pcb_PrimitivePad.create(12, mh.label, mh.x, mh.y, 0, ['ELLIPSE', 197, 197], '', ['ROUND', 126], 0, 0, 0, false, 0);
      }
      for (const pr of args.probesMil || []) {
        await api.pcb_PrimitivePad.create(12, pr.padNumber, pr.x, pr.y, 0, ['ELLIPSE', pr.padDiaMil, pr.padDiaMil], pr.net, ['ROUND', pr.drillDiaMil], 0, 0, 0, true, 0);
      }
      for (const hp of args.headerPadsMil || []) {
        await api.pcb_PrimitivePad.create(12, hp.padNumber, hp.x, hp.y, 0, ['RECT', 67, 67, 0], hp.net, ['ROUND', 39.4], 0, 0, 0, true, 0);
      }
      for (const sp of args.silkscreenSpecs || []) {
        try {
          await api.pcb_PrimitiveString.create(3, sp.xMil, sp.yMil, sp.text, 'default', sp.fontSize, sp.lineWidth, sp.alignMode, sp.rotation, false, 0, false, false);
        } catch {}
      }
      if (api.pcb_Document && typeof api.pcb_Document.save === 'function') {
        try { await api.pcb_Document.save(); } catch {}
      } else {
        try { await api.dmt_Project.saveProject(); } catch {}
      }
      let routeNote = '未自动布线';
      if (args.runAutoroute && api.pcb_Document && typeof api.pcb_Document.autoRouting === 'function') {
        try {
          const rr = await api.pcb_Document.autoRouting();
          routeNote = rr ? `布通 ${rr.successNetsCount ?? '?'}/${rr.totalNetsCount ?? '?'}` : '已触发自动布线';
        } catch (re) {
          routeNote = `自动布线跳过 (${re && re.message ? re.message : re})`;
        }
      }
      if (api.pcb_Document && typeof api.pcb_Document.save === 'function') {
        try { await api.pcb_Document.save(); } catch {}
      } else {
        try { await api.dmt_Project.saveProject(); } catch {}
      }
      const drcOk = await api.pcb_Drc.check(true, false, false);
      const drcRaw = await api.pcb_Drc.check(true, false, true);
      const drcViolations = Array.isArray(drcRaw) ? drcRaw.length : 0;
      if (api.pcb_Document && typeof api.pcb_Document.save === 'function') {
        try { await api.pcb_Document.save(); } catch {}
      } else {
        try { await api.dmt_Project.saveProject(); } catch {}
      }
      return { pcbUuid, carrierName, drcOk: Boolean(drcOk), drcViolations, routeNote };
    }

    $('btnGenCarrierPcb').addEventListener('click', () => runWithBusy($('btnGenCarrierPcb'), '生成底板中...', async () => {
      setStatus('正在计算 1:1 镜像测试底板几何与丝印...');
      const snapshot = await collectSnapshot();
      const data = await requestBridge('/api/plan-carrier-pcb', 'POST', {
        snapshot,
        probe_type: $('jigProbeType').value,
        nets: $('jigNets').value.trim() || null,
        allow_vias: $('jigAllowVias').checked,
        allow_downgrade: $('jigAllowDowngrade').checked,
        margin_mm: Number($('carrierMargin').value || 8),
        outline_mode: $('carrierOutlineMode').value,
        breakout_template: $('carrierTemplate') ? $('carrierTemplate').value : 'header_254',
        enable_gnd_pour: $('carrierGndPour') ? $('carrierGndPour').checked : true,
        run_autoroute: $('carrierAutoroute').checked,
      });
      updateTelemetry(data.board);
      if (data.overlay_svg_b64) {
        state.jigAssets.svg = `data:image/svg+xml;base64,${data.overlay_svg_b64}`;
        if (state.jigView === 'svg') {
          renderStageImage($('jigStage'), $('btnZoomJig'), state.jigAssets.svg, '测试底板 2D 镜像核验 SVG');
        }
      }
      setDeliverables(data.output_dir, data.files);
      const banner = $('carrierBanner');
      banner.hidden = false;
      const api = getEda();
      if (api && api.dmt_Pcb && typeof api.dmt_Pcb.createPcb === 'function') {
        setStatus(`正在嘉立创EDA新建测试底板 ${data.carrier_name}...`);
        const live = await createCarrierPcbInEda(api, data.eda_args);
        state.lastCarrierPcbUuid = live.pcbUuid || '';
        state.lastCarrierStem = live.carrierName || '';
        banner.className = 'result-banner ' + (live.drcOk ? 'ok' : 'warn');
        banner.textContent = `已新建 ${live.carrierName} | ${data.probe_count} 针 · ${live.routeNote} · DRC=${live.drcOk ? '0 违规通过' : `${live.drcViolations} 项违规`}`;
        setStatus(`测试底板已写入嘉立创EDA: ${live.carrierName}`, live.drcOk ? 'ok' : 'err');
      } else {
        banner.className = 'result-banner ok';
        banner.textContent = `已就绪 ${data.carrier_name}（${data.probe_count} 针 · ${data.outline_mode}）— 在嘉立创EDA内打开即可一键建板`;
        setStatus(`测试底板规划完成（独立预览模式）: ${data.carrier_name}`, 'ok');
      }
    }));

    $('btnRunPanel').addEventListener('click', () => runWithBusy($('btnRunPanel'), '展开拼板中...', async () => {
      setStatus('正在生成多联拼板 DFT 针床与分槽产测脚本...');
      setStageLoading($('panelStage'));
      const snapshot = await collectSnapshot();
      const data = await requestBridge('/api/panel-dft', 'POST', {
        snapshot,
        cols: Number($('panelCols').value || 2),
        rows: Number($('panelRows').value || 2),
        gap_x_mm: Number($('panelGapX').value || 3.0),
        gap_y_mm: Number($('panelGapY').value || 3.0),
        rail_y_mm: Number($('panelRailY').value || 5.0),
        probe_type: $('panelProbeType').value,
        generate_3d: $('panelGen3d').checked,
      });
      updateTelemetry(data.board);
      state.panelAssets.svg = data.overlay_svg_b64 ? `data:image/svg+xml;base64,${data.overlay_svg_b64}` : '';
      renderStageImage($('panelStage'), $('btnZoomPanel'), state.panelAssets.svg, `${data.cols}×${data.rows} 拼板全局镜像 SVG`);
      $('kpiPanelSize').textContent = `${Number(data.panel_width_mm || 0).toFixed(1)}×${Number(data.panel_height_mm || 0).toFixed(1)}`;
      $('kpiPanelSlots').textContent = `${data.slot_count} (${data.cols}×${data.rows})`;
      $('kpiPanelProbes').textContent = String(data.total_probes ?? 0);
      $('kpiPanelPerSlot').textContent = String(data.probes_per_slot ?? 0);
      setDeliverables(data.output_dir, data.files);
      setStatus(`拼板 DFT 完成: ${data.cols}×${data.rows} 共 ${data.total_probes} 探针`, data.ok ? 'ok' : 'err');
    }));

    /* Custom recipe & drag-drop upload helpers */
    function syncCustomRecipeVisibility() {
      $('customRecipeBox').hidden = $('shellStyle').value !== 'custom';
      const hdrRow = $('shellHeaderCutoutsRow');
      if (hdrRow) hdrRow.hidden = $('shellStyle').value === 'open_frame';
      $('recCutoutFields').hidden = !$('recCutoutOn').checked;
    }
    $('shellStyle').addEventListener('change', syncCustomRecipeVisibility);
    $('recCutoutOn').addEventListener('change', syncCustomRecipeVisibility);
    syncCustomRecipeVisibility();

    function buildCustomRecipePayload() {
      const cutouts = [];
      if ($('recCutoutOn').checked) {
        cutouts.push({
          shape: $('recCutoutShape').value,
          offset_x_mm: Number($('recCutoutX').value || 0),
          offset_y_mm: Number($('recCutoutY').value || 0),
          width_mm: Number($('recCutoutW').value || 20),
          height_mm: Number($('recCutoutH').value || 12),
        });
      }
      return {
        body_shape: $('recShape').value,
        corner_radius_mm: Number($('recRadius').value || 5.0),
        extra_margin_mm: 0.0,
        slope_deg: Number($('recSlope').value || 0.0),
        mount_feature: $('recMount').value,
        ornament: $('recOrnament').value,
        top_engrave_text: $('recEngrave').value.trim(),
        top_cutouts: cutouts,
      };
    }

    $('btnParseRecipe').addEventListener('click', () => runWithBusy($('btnParseRecipe'), '解析中...', async () => {
      const prompt = $('recipePrompt').value.trim();
      if (!prompt) {
        setStatus('请先输入一句话外观描述，例如：八角形桌面盒，壁挂耳，刻字 LED', 'err');
        return;
      }
      const data = await requestBridge('/api/parse-recipe', 'POST', { prompt });
      const rec = data.recipe || {};
      $('shellStyle').value = 'custom';
      $('recShape').value = rec.body_shape || 'rounded_rect';
      $('recRadius').value = String(rec.corner_radius_mm ?? 5.0);
      $('recSlope').value = String(rec.slope_deg ?? 0);
      $('recMount').value = rec.mount_feature || 'none';
      $('recOrnament').value = rec.ornament || 'none';
      $('recEngrave').value = rec.top_engrave_text || '';
      if (rec.top_cutouts && rec.top_cutouts.length > 0) {
        const co = rec.top_cutouts[0];
        $('recCutoutOn').checked = true;
        $('recCutoutShape').value = co.shape || 'rect';
        $('recCutoutW').value = String(co.width_mm ?? 20);
        $('recCutoutH').value = String(co.height_mm ?? 12);
        $('recCutoutX').value = String(co.offset_x_mm ?? 0);
        $('recCutoutY').value = String(co.offset_y_mm ?? 0);
      } else {
        $('recCutoutOn').checked = false;
      }
      if (data.fastener_type) $('shellFastener').value = data.fastener_type;
      if (data.vent_grille === true && $('shellVentMode')) $('shellVentMode').value = 'louver';
      if (data.generate_mold === true) $('shellMold').checked = true;
      syncCustomRecipeVisibility();
      if ($('customRecipeBox')) $('customRecipeBox').open = true;
      const notesEl = $('recipeNotes');
      notesEl.hidden = false;
      notesEl.textContent = (data.matched_notes || []).join(' · ');
      setStatus(`已解析外观配方 (${data.source || 'rules'})，点击「生成异形外壳与预览」编译真 CAD`, 'ok');
    }));

    function readFileAsBase64(file) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const s = String(reader.result || '');
          const idx = s.indexOf(',');
          resolve(idx >= 0 ? s.slice(idx + 1) : s);
        };
        reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
        reader.readAsDataURL(file);
      });
    }

    async function handleMeshFile(file) {
      if (!file) return;
      if (file.size > 30 * 1024 * 1024) {
        setStatus('3D 模型文件超过 30MB 限制，请先减面后上传', 'err');
        return;
      }
      const b64 = await readFileAsBase64(file);
      state.aiUploadMeshB64 = b64;
      state.aiUploadMeshName = file.name;
      $('aiMeshDropLabel').textContent = `已选: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      $('btnClearMesh').hidden = false;
      $('aiProvider').value = 'file';
      $('aiMeshPathField').hidden = false;
      setStatus(`已载入本地 3D 模型: ${file.name}`, 'ok');
    }

    async function handleImgFile(file) {
      if (!file) return;
      const b64 = await readFileAsBase64(file);
      state.aiUploadImgB64 = b64;
      state.aiUploadImgName = file.name;
      $('aiImgDropLabel').textContent = `已选: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      $('btnClearImg').hidden = false;
      setStatus(`已载入概念图: ${file.name}`, 'ok');
    }

    $('aiMeshFile').addEventListener('change', e => handleMeshFile(e.target.files && e.target.files[0]));
    $('aiImgFile').addEventListener('change', e => handleImgFile(e.target.files && e.target.files[0]));
    $('btnClearMesh').addEventListener('click', e => {
      e.preventDefault();
      e.stopPropagation();
      state.aiUploadMeshB64 = '';
      state.aiUploadMeshName = '';
      $('aiMeshFile').value = '';
      $('aiMeshDropLabel').textContent = '点击选择或拖入任意 3D 模型文件';
      $('btnClearMesh').hidden = true;
    });
    $('btnClearImg').addEventListener('click', e => {
      e.preventDefault();
      e.stopPropagation();
      state.aiUploadImgB64 = '';
      state.aiUploadImgName = '';
      $('aiImgFile').value = '';
      $('aiImgDropLabel').textContent = '点击选择参考概念图';
      $('btnClearImg').hidden = true;
    });
    const meshDrop = $('aiMeshDrop');
    meshDrop.addEventListener('dragover', e => { e.preventDefault(); meshDrop.classList.add('dragover'); });
    meshDrop.addEventListener('dragleave', () => meshDrop.classList.remove('dragover'));
    meshDrop.addEventListener('drop', e => {
      e.preventDefault();
      meshDrop.classList.remove('dragover');
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) handleMeshFile(f);
    });

    function applyShellResult(data) {
      updateTelemetry(data.board);
      state.shellAssets.preview = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : '';
      state.shellAssets.draft = data.draft_heatmap_b64 ? `data:image/png;base64,${data.draft_heatmap_b64}` : '';
      const draftBtn = document.querySelector('[data-shell-view="draft"]');
      if (draftBtn) draftBtn.hidden = !state.shellAssets.draft;
      state.shellViewerBundle = data.viewer_bundle || null;
      if (state.shellViewerBundle) {
        state.shellView = '3d';
        document.querySelectorAll('[data-shell-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.shellView === '3d')));
        mountViewerBundle(
          $('shellStage'),
          $('btnZoomShell'),
          state.shellViewerBundle,
          '异形外壳 3D 交互预览',
          state.shellAssets.preview,
          null,
          { onComponentAction: handleShellComponentAction },
        );
      } else if (state.shellAssets.draft) {
        renderStageImage($('shellStage'), $('btnZoomShell'), state.shellAssets.draft, '拔模角与倒扣热力图');
      }
      const okEl = $('kpiShellOk');
      okEl.textContent = data.ok ? 'PASS' : 'FAIL';
      okEl.className = 'kpi-val ' + (data.ok ? 'ok' : 'err');
      $('kpiShellInterf').textContent = `${Number(data.interference_mm3 ?? 0).toFixed(4)} mm³`;
      const dr = data.draft_report || {};
      $('kpiShellUndercut').textContent = dr.undercut_area_ratio != null ? `${(Number(dr.undercut_area_ratio) * 100).toFixed(2)}%` : '--';
      $('kpiShellParting').textContent = dr.recommended_parting_z_mm != null ? `${Number(dr.recommended_parting_z_mm).toFixed(2)} mm` : '--';
      setDeliverables(data.output_dir, data.files);
      const fpNote = data.faceplate_dxf ? ' · 已同步导出 faceplate.dxf' : '';
      setStatus(`外壳生成完成: ${data.ok ? 'PASS' : 'FAIL'} | 干涉 ${Number(data.interference_mm3 ?? 0).toFixed(4)} mm³${fpNote}`, data.ok ? 'ok' : 'err');
    }

    $('btnRunShell').addEventListener('click', () => runWithBusy($('btnRunShell'), '编译外壳中...', async () => {
      setStatus('正在编译参数化异形外壳与拔模角分析...');
      setStageLoading($('shellStage'));
      const snapshot = await collectSnapshot({ include3DObj: 'auto' });
      const style = $('shellStyle').value;
      const ventMode = $('shellVentMode') ? $('shellVentMode').value : 'off';
      const ledMode = $('shellLedMode') ? $('shellLedMode').value : 'window';
      const wantMold = $('shellMold').checked;
      const body = {
        snapshot,
        style,
        fastener_type: $('shellFastener').value,
        wall_thickness_mm: Number($('shellWall').value || 2.2),
        clearance_mm: Number($('shellClearance').value || 0.6),
        print_profile: $('shellPrintProfile') ? $('shellPrintProfile').value : 'custom',
        plug_overmold_recess: $('shellPlugOvermold') ? $('shellPlugOvermold').checked : true,
        header_top_cutouts: $('shellHeaderCutouts') ? $('shellHeaderCutouts').checked : true,
        acrylic_faceplate: $('shellAcrylicFaceplate') ? $('shellAcrylicFaceplate').checked : false,
        cable_tie_anchors: $('shellCableTies') ? $('shellCableTies').checked : false,
        vent_grille: false,
        vent_grille_pro: ventMode !== 'off',
        vent_pattern: ventMode === 'hex' ? 'hex' : 'louver',
        led_windows: ledMode !== 'off',
        led_light_tubes: ledMode === 'tube',
        auto_parting_z: $('shellAutoParting').checked,
        mold: wantMold,
        mold_mode: $('shellMoldMode').value,
        mold_type: $('shellMoldType').value,
        battery_door: $('shellBatteryDoor') ? $('shellBatteryDoor').checked : false,
        oring_seal_groove: $('shellOringGroove') ? $('shellOringGroove').checked : false,
        top_engrave_text: $('recEngrave') ? $('recEngrave').value.trim() : '',
        draft_analysis: wantMold,
        render_preview_png: false,
        render_exploded_png: false,
        optimize_print_orientation: false,
        component_overrides: state.componentOverrides || [],
      };
      if (style === 'custom') {
        body.custom_recipe = buildCustomRecipePayload();
      }
      if (typeof runAsyncJob === 'function') {
        await runAsyncJob('gen_form', body, applyShellResult);
      } else {
        applyShellResult(await requestBridge('/api/gen-form', 'POST', body));
      }
    }));

    /* Wish Studio (Offline-First Dual-Mode Gallery + Grill-Me + Incremental Patch) */
    const WISH_STYLE_ICONS = {
      desk_console: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 17l2-11h12l2 11H4z"/><rect x="7.5" y="9" width="9" height="5" rx="1"/><path d="M7 20h10"/></svg>',
      geek_sandwich: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="4" rx="1"/><rect x="3" y="10" width="18" height="4" rx="1"/><rect x="3" y="15" width="18" height="4" rx="1"/></svg>',
      rm_armor: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 4v6c0 5-3.4 8.7-8 10-4.6-1.3-8-5-8-10V6l8-4z"/><path d="M8 11h8M12 7v8"/></svg>',
      handheld_tool: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="3" width="12" height="18" rx="4"/><circle cx="12" cy="14" r="2"/><path d="M9 7h6"/></svg>',
      home_minimal: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="6" width="16" height="12" rx="3"/><circle cx="8.5" cy="12" r="1.3"/><circle cx="15.5" cy="12" r="1.3"/></svg>',
      cute_desk: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 10l2-5 4 3h2l4-3 2 5v6a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4v-6z"/><circle cx="9.5" cy="13.5" r="1"/><circle cx="14.5" cy="13.5" r="1"/></svg>',
    };

    const WISH_ACTION_LABELS = {
      avoid: '包进去',
      ignore: '忽略',
      top_cutout: '顶开窗',
      side_slot: '侧口',
      button: '按键',
      display: '屏幕',
      rotary: '旋钮',
      auto: '自动',
    };

    function syncWishStateToExpertForm(ws) {
      if (!ws) return;
      const rec = ws.recipe || {};
      if ($('shellStyle')) $('shellStyle').value = ws.form_style || 'custom';
      if ($('shellFastener')) {
        const hwMap = { no_tool_snap: 'snap_fit', m3_screw: 'm3_screw', m2_insert: 'm2_insert', pin: 'pin' };
        $('shellFastener').value = hwMap[ws.hardware_kit] || 'm3_screw';
      }
      if ($('shellWall')) $('shellWall').value = String(ws.wall_thickness_mm ?? 2.2);
      if ($('shellClearance')) $('shellClearance').value = String(ws.clearance_mm ?? 0.6);
      if ($('shellHeaderCutouts')) $('shellHeaderCutouts').checked = Boolean(ws.header_top_cutouts);
      if ($('shellAcrylicFaceplate')) $('shellAcrylicFaceplate').checked = Boolean(ws.acrylic_faceplate || ws.form_style === 'sandwich');
      if ($('shellCableTies')) $('shellCableTies').checked = Boolean(ws.cable_tie_anchors);
      if ($('shellVentMode')) $('shellVentMode').value = ws.vent_mode || 'off';
      if ($('shellLedMode')) $('shellLedMode').value = ws.led_mode || 'window';
      if ($('recShape')) $('recShape').value = rec.body_shape || 'rounded_rect';
      if ($('recRadius')) $('recRadius').value = String(rec.corner_radius_mm ?? 5.0);
      if ($('recSlope')) $('recSlope').value = String(rec.slope_deg ?? 0);
      if ($('recMount')) $('recMount').value = rec.mount_feature || 'none';
      if ($('recOrnament')) $('recOrnament').value = rec.ornament || 'none';
      if ($('recEngrave')) $('recEngrave').value = rec.top_engrave_text || '';
      syncCustomRecipeVisibility();
    }

    function setShellMode(mode, persist = true) {
      const next = mode === 'expert' ? 'expert' : 'wish';
      state.shellMode = next;
      document.querySelectorAll('[data-shell-mode]').forEach(btn => {
        btn.setAttribute('aria-pressed', String(btn.dataset.shellMode === next));
      });
      if ($('wishModeBody')) $('wishModeBody').hidden = next !== 'wish';
      if ($('wishFooter')) $('wishFooter').hidden = next !== 'wish';
      if ($('expertModeBody')) $('expertModeBody').hidden = next !== 'expert';
      if ($('expertFooter')) $('expertFooter').hidden = next !== 'expert';
      if (next === 'expert' && state.wishState) {
        syncWishStateToExpertForm(state.wishState);
      }
      if (persist) savePrefs({ shellMode: next });
    }

    document.querySelectorAll('[data-shell-mode]').forEach(btn => {
      btn.addEventListener('click', () => setShellMode(btn.dataset.shellMode));
    });

    function renderWishCapsules() {
      const row = $('wishCapsulesRow');
      if (!row) return;
      row.innerHTML = '';
      for (const cap of state.wishCapsules || []) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'wish-capsule-btn';
        btn.textContent = cap.label || cap.id;
        btn.addEventListener('click', () => runWishGenerate({ capsule_id: cap.id }));
        row.appendChild(btn);
      }
    }

    function renderWishGallery() {
      const grid = $('wishGalleryGrid');
      const toggleBtn = $('btnToggleGallery');
      if (!grid) return;
      const hasGenerated = Boolean(state.wishState && (state.wishQuestions || []).length > 0);
      if (toggleBtn) {
        toggleBtn.hidden = !hasGenerated;
        toggleBtn.textContent = state.wishGalleryCollapsed ? '换样式' : '收起';
      }
      grid.hidden = Boolean(hasGenerated && state.wishGalleryCollapsed);
      grid.innerHTML = '';
      for (const card of state.wishGallery || []) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'wish-style-card';
        btn.setAttribute('role', 'listitem');
        const activeId = state.wishState && state.wishState.style_id;
        if (activeId === card.id) btn.classList.add('is-active');
        const iconSvg = WISH_STYLE_ICONS[card.id] || WISH_STYLE_ICONS.desk_console;
        const recHtml = card.recommended
          ? `<div class="wish-rec-row"><span class="wish-rec-pill">最配当前板</span><span class="wish-rec-reason">${escapeHtml(card.match_reason || '')}</span></div>`
          : '';
        btn.innerHTML = `
          <div class="wish-style-head">
            <span class="wish-style-icon" style="color:${escapeHtml(card.accent || 'var(--accent)')};">${iconSvg}</span>
            <span class="wish-style-tag">${escapeHtml(card.tag || '')}</span>
          </div>
          <div class="wish-style-title">${escapeHtml(card.title || card.id)}</div>
          <div class="wish-style-sub">${escapeHtml(card.subtitle || '')}</div>
          ${recHtml}
        `;
        btn.addEventListener('click', () => runWishGenerate({
          style_id: card.id,
          resetState: true,
          preferredPreset: card.preset_hint || 'desk_mini_tv',
        }));
        grid.appendChild(btn);
      }
    }

    function openShellComponentQuickMenu(designator) {
      const entry = activeViewers.get('shellStage');
      if (entry && typeof entry.showPickCardForTarget === 'function') {
        const ok = entry.showPickCardForTarget(designator);
        if (ok) {
          setStatus(`已在 3D 视口选中 ${designator}，可直接点击浮窗按钮修改策略。`, 'ok');
          return;
        }
      }
      setStatus(`请先生成 3D 外壳，再点击器件 ${designator}。`, 'warn');
    }

    function renderWishGrill() {
      const sec = $('wishGrillSection');
      const qList = $('wishQuestionsList');
      const detWrap = $('wishDetectedWrap');
      const detList = $('wishDetectedList');
      if (!sec || !qList) return;
      const qs = state.wishQuestions || [];
      sec.hidden = qs.length === 0;
      if (qs.length === 0) return;

      const det = state.wishDetectedComponents || [];
      if (detWrap && detList) {
        detWrap.hidden = det.length === 0;
        detList.innerHTML = '';
        for (const comp of det.slice(0, 12)) {
          const pill = document.createElement('button');
          pill.type = 'button';
          pill.className = 'wish-comp-pill mono' + (comp.override_active ? ' is-overridden' : '');
          const actLabel = WISH_ACTION_LABELS[comp.current_action] || comp.current_action || '避让';
          pill.title = `${comp.name || comp.designator} · ${comp.height_mm}mm（点击高亮并改策略）`;
          pill.innerHTML = `<span>${escapeHtml(comp.designator)}</span><span class="wish-comp-act">${escapeHtml(actLabel)}</span>`;
          pill.addEventListener('click', () => openShellComponentQuickMenu(comp.designator));
          detList.appendChild(pill);
        }
      }

      qList.innerHTML = '';
      for (const q of qs) {
        const details = document.createElement('details');
        details.className = 'wish-q-card';
        details.dataset.qid = q.id;
        details.open = state.wishOpenQuestions.has(q.id);
        details.addEventListener('toggle', () => {
          if (details.open) state.wishOpenQuestions.add(q.id);
          else state.wishOpenQuestions.delete(q.id);
        });
        const curOpt = (q.options || []).find(o => o.id === q.current_value);
        const curBadge = curOpt ? (curOpt.badge || curOpt.label.slice(0, 8)) : (q.current_value || '待选');
        const summary = document.createElement('summary');
        summary.innerHTML = `
          <span class="wish-q-title-wrap">
            <span class="wish-q-step">${escapeHtml(q.step || '')}</span>
            <span>${escapeHtml(q.title || '')}</span>
          </span>
          <span class="wish-q-cur">${escapeHtml(curBadge)}</span>
        `;
        details.appendChild(summary);
        if (q.subtitle) {
          const sub = document.createElement('div');
          sub.className = 'wish-q-sub';
          sub.textContent = q.subtitle;
          details.appendChild(sub);
        }
        const optWrap = document.createElement('div');
        optWrap.className = 'wish-opt-list';
        for (const opt of q.options || []) {
          const ob = document.createElement('button');
          ob.type = 'button';
          ob.className = 'wish-opt-btn' + (opt.id === q.current_value ? ' is-selected' : '');
          ob.innerHTML = `
            <div class="wish-opt-top">
              <span>${escapeHtml(opt.label || '')}</span>
              ${opt.badge ? `<span class="wish-opt-badge">${escapeHtml(opt.badge)}</span>` : ''}
            </div>
            ${opt.desc ? `<div class="wish-opt-desc">${escapeHtml(opt.desc)}</div>` : ''}
          `;
          ob.addEventListener('click', () => runWishGenerate({
            patch: opt.patch,
            question_id: q.id,
            option_id: opt.id,
          }));
          optWrap.appendChild(ob);
        }
        details.appendChild(optWrap);
        qList.appendChild(details);
      }
    }

    function renderWishPrintGuide() {
      const card = $('wishPrintGuideCard');
      const noteEl = $('wishChangesNote');
      const headEl = $('wishGuideHeadline');
      const ulEl = $('wishGuideBullets');
      if (!card || !headEl || !ulEl) return;
      const g = state.wishPrintGuide;
      card.hidden = !g;
      if (!g) return;
      if (noteEl) {
        const ch = state.wishChanges || [];
        noteEl.hidden = ch.length === 0;
        noteEl.textContent = ch.length ? `已应用：${ch.join(' · ')}` : '';
      }
      headEl.textContent = g.headline || '打印与装配指引';
      ulEl.innerHTML = '';
      for (const line of g.bullets || []) {
        const li = document.createElement('li');
        li.textContent = line;
        ulEl.appendChild(li);
      }
    }

    async function ensureWishSnapshot(preferredPresetId) {
      if (getEda()) {
        return await collectSnapshot({ include3DObj: 'auto' });
      }
      if (state.standaloneSnapshot) {
        return state.standaloneSnapshot;
      }
      const targetPreset = preferredPresetId || ($('demoPresetSelect') ? $('demoPresetSelect').value : 'desk_mini_tv') || 'desk_mini_tv';
      const data = await requestBridge(`/api/demo-board?preset=${encodeURIComponent(targetPreset)}`, 'GET');
      state.standaloneSnapshot = data.dut_ir;
      if ($('demoPresetSelect')) $('demoPresetSelect').value = targetPreset;
      updateTelemetry(data.board);
      return state.standaloneSnapshot;
    }

    async function loadWishGallery(snapshotOverride = null) {
      try {
        const body = snapshotOverride ? { snapshot: snapshotOverride } : {};
        const data = await requestBridge('/api/wish/gallery', 'POST', body);
        state.wishGallery = data.gallery || [];
        state.wishCapsules = data.quick_capsules || [];
        renderWishGallery();
        renderWishCapsules();
      } catch (err) {
        setStatus(`加载参考样式画廊失败: ${err && err.message ? err.message : String(err)}`, 'warn');
      }
    }

    async function runWishGenerate(opts = {}) {
      if (state.wishBusy) return;
      state.wishBusy = true;
      const undoBtn = $('btnWishUndo');
      const promptBtn = $('btnWishApplyPrompt');
      if (promptBtn) promptBtn.disabled = true;
      try {
        const prevStateSnap = state.wishState ? JSON.parse(JSON.stringify(state.wishState)) : null;
        if (!state.shellViewerBundle) {
          setStageLoading($('shellStage'));
        }
        setStatus(opts.resetState ? '正在按参考样式生成 3D 外壳预览...' : '正在按新需求增量重编译 3D 外壳...');
        const snapshot = await ensureWishSnapshot(opts.preferredPreset);
        const body = {
          snapshot,
          deep_mode: Boolean(state.wishDeepMode),
        };
        if (opts.resetState) {
          body.style_id = opts.style_id || 'desk_console';
          if (opts.prompt) body.prompt = opts.prompt;
        } else {
          body.state = opts.overrideState || state.wishState;
          if (!body.state) body.style_id = 'desk_console';
          if (opts.patch) body.patch = opts.patch;
          if (opts.prompt) body.prompt = opts.prompt;
          if (opts.capsule_id) body.capsule_id = opts.capsule_id;
          if (opts.question_id) body.question_id = opts.question_id;
          if (opts.option_id) body.option_id = opts.option_id;
          if (opts.component_action) body.component_action = opts.component_action;
        }
        const data = await requestBridge('/api/wish/generate', 'POST', body);
        if (!opts.isUndo && prevStateSnap) {
          state.wishUndoStack.push(prevStateSnap);
          if (state.wishUndoStack.length > 15) state.wishUndoStack.shift();
        }
        if (undoBtn) undoBtn.disabled = state.wishUndoStack.length === 0;
        state.wishState = data.state || null;
        state.wishQuestions = data.questions || [];
        state.wishDetectedComponents = data.detected_components || [];
        state.wishPrintGuide = data.print_guide || null;
        state.wishChanges = data.changes || [];
        if (data.quick_capsules) {
          state.wishCapsules = data.quick_capsules;
          renderWishCapsules();
        }
        if (opts.resetState) {
          state.wishGalleryCollapsed = true;
        }
        applyShellResult(data);
        renderWishGallery();
        renderWishGrill();
        renderWishPrintGuide();
        if (opts.clearPrompt && $('wishPromptInput')) {
          $('wishPromptInput').value = '';
        }
      } catch (err) {
        setStatus(`许愿生成失败: ${err && err.message ? err.message : String(err)}`, 'err');
      } finally {
        state.wishBusy = false;
        if (promptBtn) promptBtn.disabled = false;
        if (undoBtn) undoBtn.disabled = state.wishUndoStack.length === 0;
      }
    }

    async function handleShellComponentAction(actionObj) {
      if (!actionObj || !actionObj.designator) return;
      if (state.shellMode === 'wish' || state.wishState) {
        await runWishGenerate({ component_action: actionObj });
        return;
      }
      const next = (state.componentOverrides || []).filter(o => o.designator !== actionObj.designator);
      next.push({
        designator: actionObj.designator,
        height_mm: actionObj.height_mm,
        keepout_action: (actionObj.action === 'top_cutout' || actionObj.action === 'side_slot') ? actionObj.action : 'avoid',
        semantic_override: ['ignore', 'display', 'button', 'rotary', 'auto'].includes(actionObj.action) ? actionObj.action : 'auto',
      });
      state.componentOverrides = next;
      setStatus(`已记录 ${actionObj.designator} 策略 (${actionObj.action})，点击「生成外壳与 3D 预览」生效。`, 'ok');
    }

    if ($('btnToggleGallery')) {
      $('btnToggleGallery').addEventListener('click', () => {
        state.wishGalleryCollapsed = !state.wishGalleryCollapsed;
        renderWishGallery();
      });
    }
    if ($('wishDeepModeToggle')) {
      $('wishDeepModeToggle').addEventListener('change', async () => {
        state.wishDeepMode = Boolean($('wishDeepModeToggle').checked);
        if (state.wishDeepMode) {
          ['q_faceplate_finish', 'q_strain_and_cooling', 'q_detail_polish'].forEach(id => state.wishOpenQuestions.add(id));
        }
        if (!state.wishState) return;
        try {
          const snapshot = await ensureWishSnapshot();
          const data = await requestBridge('/api/wish/grill', 'POST', {
            snapshot,
            state: state.wishState,
            deep_mode: state.wishDeepMode,
          });
          state.wishQuestions = data.questions || [];
          state.wishDetectedComponents = data.detected_components || [];
          renderWishGrill();
        } catch (err) {
          setStatus(`切换深挖模式失败: ${err && err.message ? err.message : String(err)}`, 'warn');
        }
      });
    }
    if ($('btnWishApplyPrompt')) {
      $('btnWishApplyPrompt').addEventListener('click', () => {
        const text = $('wishPromptInput') ? $('wishPromptInput').value.trim() : '';
        if (!text) {
          setStatus('请先输入一句微调需求，例如：改25度斜面、加磁吸、刻字 TV', 'warn');
          return;
        }
        runWishGenerate({ prompt: text, clearPrompt: true, resetState: !state.wishState });
      });
    }
    if ($('wishPromptInput')) {
      $('wishPromptInput').addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          const text = $('wishPromptInput').value.trim();
          if (text) runWishGenerate({ prompt: text, clearPrompt: true, resetState: !state.wishState });
        }
      });
    }
    if ($('btnWishUndo')) {
      $('btnWishUndo').addEventListener('click', () => {
        if (!state.wishUndoStack.length) return;
        const prev = state.wishUndoStack.pop();
        runWishGenerate({ overrideState: prev, isUndo: true });
      });
    }

    $('btnRunNativeShell').addEventListener('click', () => runWithBusy($('btnRunNativeShell'), '编译 .epcb2...', async () => {
      setStatus('正在生成嘉立创EDA原生 .epcb2 3D 外壳并校验...');
      const snapshot = await collectSnapshot();
      const data = await requestBridge('/api/gen-shell', 'POST', {
        snapshot,
        shell_type: $('nativeShellType').value,
        validate: true,
      });
      updateTelemetry(data.board);
      const banner = $('nativeShellBanner');
      banner.hidden = false;
      const validOk = data.validation_ok === true;
      banner.className = 'result-banner ' + (validOk ? 'ok' : 'warn');
      const errDetail = data.validation_summary && data.validation_summary.error ? ` · ${data.validation_summary.error}` : '';
      banner.textContent = `原生壳 ${data.shell_type} | 基准线=${data.crease_count} · 挖槽=${data.slot_count} · 校验=${validOk ? '通过' : '未通过'}${errDetail}`;
      setDeliverables(data.output_dir, data.files);
      setStatus(`原生 .epcb2 外壳已输出: ${data.epcb2_path}`, validOk ? 'ok' : '');
    }));

    function applyAiMeshResult(data) {
      updateTelemetry(data.board);
      state.aiAssets.preview = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : '';
      state.aiAssets.draft = data.draft_heatmap_b64 ? `data:image/png;base64,${data.draft_heatmap_b64}` : '';
      const draftBtn = document.querySelector('[data-ai-view="draft"]');
      if (draftBtn) draftBtn.hidden = !state.aiAssets.draft;
      state.aiViewerBundle = data.viewer_bundle || null;
      if (state.aiViewerBundle) {
        state.aiView = '3d';
        document.querySelectorAll('[data-ai-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.aiView === '3d')));
        mountViewerBundle($('aiStage'), $('btnZoomAi'), state.aiViewerBundle, 'AI 3D 塑壳交互预览', state.aiAssets.preview);
      } else if (state.aiAssets.draft) {
        renderStageImage($('aiStage'), $('btnZoomAi'), state.aiAssets.draft, 'AI 3D 塑壳拔模热力图');
      }
      $('kpiAiFaces').textContent = String(data.faces_raw ?? '--');
      const wtEl = $('kpiAiWatertight');
      wtEl.textContent = data.raw_watertight ? '水密' : '已自动修补';
      wtEl.className = 'kpi-val ' + (data.raw_watertight ? 'ok' : 'warn');
      $('kpiAiInterf').textContent = `${Number(data.interference_mm3 ?? 0).toFixed(4)} mm³`;
      const dr = data.draft_report || {};
      $('kpiAiUndercut').textContent = dr.undercut_area_ratio != null ? `${(Number(dr.undercut_area_ratio) * 100).toFixed(2)}%` : '--';
      setDeliverables(data.output_dir, data.files);
      setStatus(`AI 3D 塑壳编译完成: ${data.ok ? 'PASS' : 'FAIL'} | 干涉 ${Number(data.interference_mm3 ?? 0).toFixed(4)} mm³`, data.ok ? 'ok' : 'err');
    }

    $('btnRunAi').addEventListener('click', () => runWithBusy($('btnRunAi'), '编译 AI 塑壳...', async () => {
      setStatus('正在执行 AI 3D 网格修补、掏空分壳与干涉门禁...');
      setStageLoading($('aiStage'));
      const snapshot = await collectSnapshot({ include3DObj: 'auto' });
      const payload = {
        snapshot,
        provider: state.aiUploadMeshB64 ? 'file' : $('aiProvider').value,
        up_axis: $('aiUpAxis').value,
        prompt: $('aiPrompt').value,
        endpoint_url: $('aiEndpoint').value.trim() || null,
        rotate_z_deg: Number($('aiRotateZ').value || 0),
        scale: $('aiScale').value ? Number($('aiScale').value) : null,
        fastener_type: $('aiFastener').value,
        wall_thickness_mm: Number($('aiWall').value || 2.2),
        auto_repair_mesh: $('aiRepair').checked,
        auto_parting_z: $('aiAutoParting').checked,
        draft_analysis: false,
        render_preview_png: false,
        render_exploded_png: false,
        optimize_print_orientation: false,
        export_step: $('aiHybridStep').checked,
        export_hybrid_step: $('aiHybridStep').checked,
        component_overrides: state.componentOverrides || [],
      };
      if (state.aiUploadMeshB64) {
        payload.mesh_file_b64 = state.aiUploadMeshB64;
        payload.mesh_filename = state.aiUploadMeshName || 'upload.glb';
      }
      if (state.aiUploadImgB64) {
        payload.image_b64 = state.aiUploadImgB64;
        payload.image_filename = state.aiUploadImgName || 'concept.png';
      }
      if (typeof runAsyncJob === 'function') {
        await runAsyncJob('ai_shell', payload, applyAiMeshResult);
      } else {
        applyAiMeshResult(await requestBridge('/api/ai-shell', 'POST', payload));
      }
    }));

    /* DXF Roundtrip Sync */
    async function handleDxfFile(file) {
      if (!file) return;
      if (!file.name.toLowerCase().endsWith('.dxf')) {
        setStatus('仅支持 .dxf 文件', 'err');
        return;
      }
      if (file.size > 10 * 1024 * 1024) {
        setStatus('DXF 文件超过 10MB 限制', 'err');
        return;
      }
      const b64 = await readFileAsBase64(file);
      state.dxfUploadB64 = b64;
      state.dxfUploadName = file.name;
      $('dxfDropLabel').textContent = `已选: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      $('btnClearDxf').hidden = false;
      setStatus(`已载入改版 DXF: ${file.name}`, 'ok');
    }
    $('dxfFile').addEventListener('change', e => handleDxfFile(e.target.files && e.target.files[0]));
    $('btnClearDxf').addEventListener('click', e => {
      e.preventDefault();
      e.stopPropagation();
      state.dxfUploadB64 = '';
      state.dxfUploadName = '';
      $('dxfFile').value = '';
      $('dxfDropLabel').textContent = '点击选择或拖入改版 .dxf 文件（最大 10MB）';
      $('btnClearDxf').hidden = true;
    });
    const dxfDrop = $('dxfDrop');
    dxfDrop.addEventListener('dragover', e => { e.preventDefault(); dxfDrop.classList.add('dragover'); });
    dxfDrop.addEventListener('dragleave', () => dxfDrop.classList.remove('dragover'));
    dxfDrop.addEventListener('drop', e => {
      e.preventDefault();
      dxfDrop.classList.remove('dragover');
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) handleDxfFile(f);
    });

    function renderDxfIssues(diff) {
      const list = $('dxfIssueList');
      list.innerHTML = '';
      const holes = (diff && diff.hole_changes) || [];
      const viols = (diff && diff.clearance_violations) || [];
      if (holes.length === 0 && viols.length === 0) {
        list.innerHTML = '<li class="empty" style="padding:14px 8px;"><p>几何 diff 与净距校验全部通过，无安装孔变更或违规项。</p></li>';
        return;
      }
      for (const v of viols) {
        const li = document.createElement('li');
        li.className = 'issue-item';
        const des = v.designator || '';
        li.innerHTML = `<div class="issue-main"><span class="badge error">${escapeHtml(des || v.net || v.kind)}</span><span class="issue-text">${escapeHtml(v.message)}</span></div><span class="issue-loc">${des ? '点击定位' : `${Number(v.distance_mm || 0).toFixed(2)}mm`}</span>`;
        if (des) li.addEventListener('click', () => locateDesignator(des));
        list.appendChild(li);
      }
      for (const h of holes) {
        const li = document.createElement('li');
        li.className = 'issue-item';
        li.style.cursor = 'default';
        const dTxt = h.delta_mm ? ` Δ(${Number(h.delta_mm[0]).toFixed(2)}, ${Number(h.delta_mm[1]).toFixed(2)})mm` : '';
        li.innerHTML = `<div class="issue-main"><span class="badge warning">${escapeHtml(h.kind)}</span><span class="issue-text">安装孔 ${escapeHtml(h.hole_id)} Ø${Number(h.diameter_mm || 0).toFixed(2)}mm${escapeHtml(dTxt)}</span></div>`;
        list.appendChild(li);
      }
    }

    function applyDxfResult(data) {
      const diff = data.diff || {};
      const dw = Number(diff.delta_width_mm || 0);
      const dh = Number(diff.delta_height_mm || 0);
      const holeCount = (diff.hole_changes || []).length;
      const vCount = (diff.clearance_violations || []).length;
      $('kpiDxfDw').textContent = `${dw >= 0 ? '+' : ''}${dw.toFixed(2)} mm`;
      $('kpiDxfDh').textContent = `${dh >= 0 ? '+' : ''}${dh.toFixed(2)} mm`;
      $('kpiDxfHoles').textContent = String(holeCount);
      const vEl = $('kpiDxfViolations');
      vEl.textContent = String(vCount);
      vEl.className = 'kpi-val mono ' + (vCount > 0 ? 'err' : 'ok');
      renderDxfIssues(diff);

      state.dxfApplyArgs = data.live_apply_args || null;
      $('btnApplyDxfClone').disabled = !state.dxfApplyArgs;
      state.dxfAssets.cad = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : '';
      state.dxfViewerBundle = data.viewer_bundle || null;
      if (state.dxfViewerBundle) {
        mountViewerBundle($('dxfStage'), $('btnZoomDxf'), state.dxfViewerBundle, 'DXF 改版 3D 夹具交互预览', state.dxfAssets.cad);
      } else if (state.dxfAssets.cad) {
        renderStageImage($('dxfStage'), $('btnZoomDxf'), state.dxfAssets.cad, 'DXF 改版预览');
      }
      setDeliverables(data.output_dir, data.files);
    }

    $('btnRunDxfSync').addEventListener('click', () => runWithBusy($('btnRunDxfSync'), '校验 DXF 中...', async () => {
      if (!state.dxfUploadB64) {
        setStatus('请先拖入或选择改版后的 .dxf 文件', 'err');
        return;
      }
      setStatus('正在解析改版 DXF、执行净距校验并按需重生成 3D...');
      if ($('dxfRegen3d').checked) setStageLoading($('dxfStage'));
      const snapshot = await collectSnapshot({ include3DObj: $('dxfRegen3d').checked ? 'auto' : false });
      const data = await requestBridge('/api/sync-dxf', 'POST', {
        snapshot,
        dxf_b64: state.dxfUploadB64,
        dxf_filename: state.dxfUploadName || 'modified_layout.dxf',
        regenerate_3d: $('dxfRegen3d').checked,
        clone_name: $('dxfCloneName').value.trim() || null,
      });
      updateTelemetry(data.board);
      applyDxfResult(data);
      const api = getEda();
      if (api && data.highlight_designators && data.highlight_designators.length > 0) {
        try {
          await api.pcb_SelectControl.doCrossProbeSelect(data.highlight_designators, [], [], true, true);
        } catch {}
      }
      const vLen = (data.diff && data.diff.clearance_violations ? data.diff.clearance_violations.length : 0);
      setStatus(`DXF 校验完成: ${data.ok ? 'PASS' : `发现 ${vLen} 项净距违规`}`, data.ok ? 'ok' : 'err');
    }));

    $('btnApplyDxfClone').addEventListener('click', () => runWithBusy($('btnApplyDxfClone'), '写入克隆板...', async () => {
      const args = state.dxfApplyArgs;
      if (!args) {
        setStatus('请先执行 DXF 净距校验', 'err');
        return;
      }
      const api = getEda();
      const banner = $('dxfApplyBanner');
      banner.hidden = false;
      if (!api || !api.dmt_Pcb || typeof api.dmt_Pcb.createPcb !== 'function') {
        banner.className = 'result-banner ok';
        banner.textContent = `克隆 PCB 数据已就绪（${args.pcbName}），请在嘉立创EDA内打开面板一键写入`;
        setStatus('当前为独立预览模式，未连接嘉立创EDA画布');
        return;
      }
      let curProj = null;
      try { curProj = await api.dmt_Project.getCurrentProjectInfo(); } catch {}
      let curPcb = null;
      try {
        if (api.dmt_Pcb && typeof api.dmt_Pcb.getCurrentPcbInfo === 'function') {
          curPcb = await api.dmt_Pcb.getCurrentPcbInfo();
        }
      } catch {}
      const projectUuid = args.projectUuid || (curProj && curProj.uuid) || '';
      const dutPcbUuid = args.dutPcbUuid || (curPcb && curPcb.uuid) || '';
      const existing = await api.dmt_Pcb.getAllPcbsInfo();
      for (const p of existing || []) {
        if (p.name === args.pcbName) {
          if (dutPcbUuid && p.uuid === dutPcbUuid) {
            throw new Error(`REFUSE_DELETE_DUT_PCB: 拒绝删除原 DUT PCB (${args.pcbName})`);
          }
          await api.dmt_Pcb.deletePcb(p.uuid);
          if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 60000);
        }
      }
      const pcbUuid = await api.dmt_Pcb.createPcb();
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 60000);
      await api.dmt_Pcb.modifyPcbName(pcbUuid, args.pcbName);
      if (projectUuid) await api.dmt_Project.waitForReady(projectUuid, 60000);
      const tabId = await api.dmt_EditorControl.openDocument(pcbUuid);
      if (tabId) await api.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
      let poly = api.pcb_MathPolygon.createPolygon(args.outlinePolyFlat);
      if (!poly) poly = api.pcb_MathPolygon.createPolygon(['R', args.outlineRectMil.xLeft, args.outlineRectMil.yTop, args.outlineRectMil.w, args.outlineRectMil.h, 0, 0]);
      await api.pcb_PrimitivePolyline.create('', 11, poly, 10, false);
      for (const pad of args.padsMil || []) {
        const layer = pad.holeMil > 0 ? 12 : (pad.layerId === 1 ? 1 : 2);
        await api.pcb_PrimitivePad.create(layer, pad.padNumber, pad.xMil, pad.yMil, 0, ['ELLIPSE', pad.wMil, pad.hMil], pad.net, pad.holeMil > 0 ? ['ROUND', pad.holeMil] : null, 0, 0, 0, true, 0);
      }
      for (const mh of args.holesMil || []) {
        await api.pcb_PrimitivePad.create(12, mh.id, mh.xMil, mh.yMil, 0, ['ELLIPSE', mh.diaMil, mh.diaMil], '', ['ROUND', mh.diaMil], 0, 0, 0, false, 0);
      }
      if (api.pcb_Document && typeof api.pcb_Document.save === 'function') {
        try { await api.pcb_Document.save(); } catch {}
      } else {
        try { await api.dmt_Project.saveProject(); } catch {}
      }
      const drcOk = await api.pcb_Drc.check(true, false, false);
      const drcRaw = await api.pcb_Drc.check(true, false, true);
      const viols = Array.isArray(drcRaw) ? drcRaw.length : 0;
      banner.className = 'result-banner ' + (drcOk ? 'ok' : 'warn');
      banner.textContent = `已写入克隆板 ${args.pcbName} | DRC=${drcOk ? '0 违规通过' : `${viols} 项违规`}`;
      setStatus(`克隆 PCB 已新建: ${args.pcbName}`, drcOk ? 'ok' : 'err');
    }));

    $('btnCheckBridge').addEventListener('click', () => manualReconnectBridge($('btnCheckBridge')));
    $('btnRefreshBoard').addEventListener('click', refreshTelemetry);
    $('btnCopyDir').addEventListener('click', () => copyText(state.lastOutputDir, `已复制输出目录: ${state.lastOutputDir}`));
    if ($('btnOpenDir')) {
      $('btnOpenDir').addEventListener('click', async () => {
        if (!state.lastOutputDir) return;
        try {
          await requestBridge('/api/open-dir', 'POST', { path: state.lastOutputDir });
          setStatus(`已打开输出目录: ${state.lastOutputDir}`, 'ok');
        } catch (err) {
          setStatus(`打开目录失败: ${err && err.message ? err.message : String(err)}`, 'err');
        }
      });
    }
    if ($('btnCopyServeCmd')) {
      $('btnCopyServeCmd').addEventListener('click', () => copyText('jigcraft serve', '已复制启动命令: jigcraft serve'));
    }
    if ($('btnRetryBridge')) {
      $('btnRetryBridge').addEventListener('click', () => manualReconnectBridge($('btnRetryBridge')));
    }
    const PROFILE_DEFAULTS = {
      fdm_04: { wall: '2.4', clr: '0.6' },
      jlc_sla: { wall: '1.8', clr: '0.45' },
      sls_nylon: { wall: '2.0', clr: '0.5' },
    };
    if ($('shellPrintProfile')) {
      $('shellPrintProfile').addEventListener('change', () => {
        const d = PROFILE_DEFAULTS[$('shellPrintProfile').value];
        if (d) {
          if ($('shellWall')) $('shellWall').value = d.wall;
          if ($('shellClearance')) $('shellClearance').value = d.clr;
        }
      });
    }
    async function loadDemoPreset(presetId) {
      const pid = presetId || ($('demoPresetSelect') ? $('demoPresetSelect').value : 'desk_mini_tv');
      const data = await requestBridge(`/api/demo-board?preset=${encodeURIComponent(pid)}`, 'GET');
      state.standaloneSnapshot = data.dut_ir;
      state.wishState = null;
      state.wishUndoStack = [];
      state.wishQuestions = [];
      state.wishDetectedComponents = [];
      state.wishPrintGuide = null;
      state.wishChanges = [];
      state.wishGalleryCollapsed = false;
      if ($('btnWishUndo')) $('btnWishUndo').disabled = true;
      updateTelemetry(data.board);
      renderWishGrill();
      renderWishPrintGuide();
      await loadWishGallery(state.standaloneSnapshot);
      const bName = (data.board && data.board.project_name) || pid;
      setStatus(`已载入预设板卡 (${bName})，已按板卡器件重新排序推荐样式。`, 'ok');
    }
    if ($('btnLoadDemoBoard')) {
      $('btnLoadDemoBoard').addEventListener('click', () => runWithBusy($('btnLoadDemoBoard'), '加载中...', async () => {
        await loadDemoPreset();
      }));
    }
    if ($('demoPresetSelect')) {
      $('demoPresetSelect').addEventListener('change', () => {
        if (!getEda()) {
          loadDemoPreset($('demoPresetSelect').value).catch((err) => {
            setStatus(`载入预设失败: ${err && err.message ? err.message : String(err)}`, 'err');
          });
        }
      });
    }
    if ($('btnImportSnapshot') && $('globalSnapshotInput')) {
      $('btnImportSnapshot').addEventListener('click', () => $('globalSnapshotInput').click());
      $('globalSnapshotInput').addEventListener('change', async (ev) => {
        const file = ev.target.files && ev.target.files[0];
        if (!file) return;
        try {
          const parsed = JSON.parse(await file.text());
          state.standaloneSnapshot = parsed;
          state.wishState = null;
          state.wishUndoStack = [];
          state.wishQuestions = [];
          state.wishDetectedComponents = [];
          state.wishPrintGuide = null;
          state.wishChanges = [];
          state.wishGalleryCollapsed = false;
          const res = await requestBridge('/api/inspect', 'POST', { snapshot: parsed });
          updateTelemetry(res.board);
          renderWishGrill();
          renderWishPrintGuide();
          await loadWishGallery(parsed);
          setStatus(`已导入板卡快照: ${res.project_name || file.name}`, 'ok');
        } catch (err) {
          setStatus(`导入快照失败: ${err && err.message ? err.message : String(err)}`, 'err');
        } finally {
          ev.target.value = '';
        }
      });
    }
    $('btnThemeToggle').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme');
      applyTheme(cur === 'dark' ? 'light' : 'dark');
    });

    // 暴露常用方法给自动化截图与调试脚本
    
    function update3DModelStatus(info) {
      state.last3DModelStatus = info || null;
      const el = $('model3dStatusBadge');
      if (!el) return;
      if (!info) {
        el.hidden = true;
        return;
      }
      el.hidden = false;
      el.textContent = info.label || '3D 状态';
      el.title = info.reason || '';
      const isOk = info.mode === 'real_3d' || info.mode === 'cached_3d';
      const isWarn = info.mode === 'fallback_oversize' || info.mode === 'fallback_error' || info.mode === 'fallback_empty';
      el.className = 'model3d-badge' + (isOk ? ' ok' : (isWarn ? ' warn' : ''));
    }

    function initBridgeConfigUi() {
      const dlg = $('bridgeConfigDialog');
      const btnOpen = $('btnBridgeConfig');
      const btnClose = $('btnCloseBridgeConfig');
      const btnSave = $('btnSaveBridgeConfig');
      const btnReset = $('btnResetBridgeConfig');
      const input = $('bridgeBaseInput');
      const errEl = $('bridgeConfigErr');
      const lbl = $('bridgeOfflineAddr');
      if (lbl) lbl.textContent = getBridgeBase().replace(/^https?:\/\//, '');
      if (!dlg || !btnOpen) return;
      btnOpen.addEventListener('click', () => {
        if (input) input.value = getBridgeBase();
        if (errEl) errEl.textContent = '';
        if (typeof dlg.showModal === 'function') dlg.showModal();
        else dlg.setAttribute('open', '');
      });
      if (btnClose) btnClose.addEventListener('click', () => {
        if (typeof dlg.close === 'function') dlg.close();
        else dlg.removeAttribute('open');
      });
      if (btnReset) btnReset.addEventListener('click', () => {
        const defVal = resetBridgeBase();
        if (input) input.value = defVal;
        if (errEl) errEl.textContent = '';
        if (lbl) lbl.textContent = defVal.replace(/^https?:\/\//, '');
        checkBridge();
      });
      if (btnSave) btnSave.addEventListener('click', () => {
        const res = setBridgeBase(input ? input.value : '');
        if (!res.ok) {
          if (errEl) errEl.textContent = res.error || '地址格式无效';
          return;
        }
        if (errEl) errEl.textContent = '';
        if (lbl) lbl.textContent = res.value.replace(/^https?:\/\//, '');
        if (typeof dlg.close === 'function') dlg.close();
        else dlg.removeAttribute('open');
        setStatus(`已切换桥接地址至 ${res.value}，正在重新连接...`);
        checkBridge();
      });
    }
    initBridgeConfigUi();

    Object.assign(window, {
      update3DModelStatus,
      getBridgeBase,
      activateTab,
      updateTelemetry,
      renderStageImage,
      openLightbox,
      mountViewerBundle,
      applyDxfResult,
      setDeliverables,
      setStatus,
      applyTheme,
      syncCustomRecipeVisibility,
      switchAiMode,
      setShellMode,
      loadWishGallery,
      runWishGenerate,
      openShellComponentQuickMenu,
    });

    async function fetchRemoteUiHtml() {
      const api = getEda();
      const url = `${getBridgeBase()}/ui?t=${Date.now()}`;
      if (api && api.sys_ClientUrl && typeof api.sys_ClientUrl.request === 'function') {
        const resp = await api.sys_ClientUrl.request(url, 'GET');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.text();
      }
      const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
      const timer = ctrl ? setTimeout(() => ctrl.abort(), 1500) : null;
      try {
        const resp = await fetch(url, ctrl ? { signal: ctrl.signal, cache: 'no-store' } : { cache: 'no-store' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.text();
      } finally {
        if (timer) clearTimeout(timer);
      }
    }

    async function bootWithHotReload() {
      const search = window.location.search || '';
      const allowHot = search.includes('dev_hot=1') && !window.__JIGCRAFT_HOT_LOADED__;
      if (allowHot) {
        try {
          const remoteHtml = await fetchRemoteUiHtml();
          const parsed = new DOMParser().parseFromString(remoteHtml, 'text/html');
          const remoteStyle = parsed.getElementById('jigcraft-style');
          const remoteScript = parsed.getElementById('jigcraft-app');
          const localStyle = document.getElementById('jigcraft-style');
          const localScript = document.getElementById('jigcraft-app');
          const remoteBodyHtml = parsed.body ? parsed.body.innerHTML : '';
          const changed = remoteScript && (
            !localScript
            || remoteScript.textContent !== localScript.textContent
            || (remoteStyle && localStyle && remoteStyle.textContent !== localStyle.textContent)
            || remoteBodyHtml.length !== document.body.innerHTML.length
          );
          if (changed) {
            window.__JIGCRAFT_HOT_LOADED__ = true;
            window.__JIGCRAFT_HOT_SYNCED__ = true;
            if (remoteStyle && localStyle) {
              localStyle.textContent = remoteStyle.textContent;
            }
            if (parsed.title) {
              document.title = parsed.title;
            }
            // 移除旧脚本标记后再替换 DOM 并执行远端主脚本（保留 window.eda）
            const clonedBody = parsed.body.cloneNode(true);
            clonedBody.querySelectorAll('script').forEach(s => s.remove());
            document.body.innerHTML = clonedBody.innerHTML;
            const nextScript = document.createElement('script');
            nextScript.id = 'jigcraft-app';
            nextScript.textContent = remoteScript.textContent;
            document.body.appendChild(nextScript);
            return;
          }
        } catch {
          // 本地桥接未启动或拉取超时时，无感回退至内置离线版本
        }
      }
      initTheme();
      restorePrefs();
      await refreshTelemetry();
      if (window.__JIGCRAFT_HOT_SYNCED__) {
        const cur = $('statusMsg').textContent || '';
        setStatus(`${cur} · 已从本地桥接热加载最新界面`, 'ok');
      }
    }

    /* v0.8.0: Cancel job, History Drawer & Uncertain Component Override Table */
    const cancelBtn = $('btnCancelJob');
    if (cancelBtn) {
      cancelBtn.addEventListener('click', async () => {
        if (!activeJobId) return;
        try {
          await requestBridge(`/api/jobs/${activeJobId}/cancel`, 'POST', {});
        } catch {}
      });
    }

    function renderHeightSummary(summary) {
      const box = $('auditHeightSummary');
      if (!box) return;
      if (!summary || !summary.total) {
        box.hidden = true;
        box.innerHTML = '';
        return;
      }
      box.hidden = false;
      box.innerHTML = [
        `<span class="badge">共 ${summary.total} 颗</span>`,
        `<span class="badge ok">3D/覆写 ${summary.measured || 0}</span>`,
        `<span class="badge" style="color:var(--accent);border-color:var(--accent);">立创/记忆库 ${summary.catalog_or_lcsc || 0}</span>`,
        `<span class="badge">封装解析 ${summary.estimated || 0}</span>`,
        `<span class="badge ${summary.fallback ? 'error' : ''}">缺失兜底 ${summary.fallback || 0}</span>`,
        `<span class="badge ${summary.tht_protrusion_count ? 'warning' : ''}">通孔穿脚 ${summary.tht_protrusion_count || 0}</span>`,
      ].join('');
    }

    function renderUncertainOverrides(items) {
      const card = $('uncertainCompCard');
      const body = $('uncertainCompBody');
      if (!card || !body) return;
      body.innerHTML = '';
      if (!items || items.length === 0) {
        card.hidden = true;
        return;
      }
      card.hidden = false;
      const srcClass = (s) => {
        if (s === 'model_3d' || s === 'user_override') return 'ok';
        if (s === 'default_fallback') return 'error';
        if (s === 'catalog' || s === 'lcsc_property' || s === 'model_title') return '';
        return 'warning';
      };
      for (const c of items) {
        const tr = document.createElement('tr');
        if (c.height_source === 'default_fallback') tr.className = 'is-fallback';
        tr.dataset.designator = c.designator || '';
        tr.dataset.supplierId = c.supplier_id || '';
        tr.dataset.footprint = c.footprint || '';
        const supTag = c.supplier_id ? `<span class="badge mono">${escapeHtml(c.supplier_id)}</span>` : '';
        tr.innerHTML = `
          <th class="mono"><button type="button" class="btn sm" data-ov-locate="${escapeHtml(c.designator || '')}" title="在嘉立创EDA画布高亮定位" style="padding:1px 6px;">${escapeHtml(c.designator || '-')}</button></th>
          <td>${escapeHtml(c.footprint || c.name || '-')} ${supTag} <span class="badge">${escapeHtml(c.semantic_role || 'generic')}</span></td>
          <td><span class="badge ${srcClass(c.height_source)}">${escapeHtml(c.height_source || '')}</span></td>
          <td><input type="number" step="0.1" min="0.1" max="120" value="${Number(c.height_mm || 2).toFixed(2)}" data-ov-h style="width:72px;" /></td>
          <td><input type="number" step="0.1" min="0" max="30" value="${Number(c.through_protrusion_mm || 0).toFixed(2)}" data-ov-prot style="width:66px;" title="通孔焊脚/定位脚穿透 PCB 背面伸出量" /></td>
          <td>
            <select data-ov-act>
              <option value="avoid" ${c.keepout_action === 'avoid' ? 'selected' : ''}>普通避让</option>
              <option value="top_cutout" ${c.keepout_action === 'top_cutout' ? 'selected' : ''}>顶部开窗</option>
              <option value="side_slot" ${c.keepout_action === 'side_slot' ? 'selected' : ''}>边沿出线槽</option>
              <option value="no_snap" ${c.keepout_action === 'no_snap' ? 'selected' : ''}>禁止卡扣</option>
            </select>
          </td>
        `;
        body.appendChild(tr);
      }
      body.querySelectorAll('[data-ov-locate]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const des = btn.dataset.ovLocate;
          const api = getEda();
          if (api && des && api.pcb_SelectControl && typeof api.pcb_SelectControl.doCrossProbeSelect === 'function') {
            try {
              await api.pcb_SelectControl.doCrossProbeSelect([des], [], [], true, true);
              if (api.dmt_EditorControl && typeof api.dmt_EditorControl.zoomToSelectedPrimitives === 'function') {
                await api.dmt_EditorControl.zoomToSelectedPrimitives();
              }
              setStatus(`已在画布定位高亮: ${des}`, 'ok');
            } catch {}
          } else {
            setStatus(`位号 ${des}（独立预览模式无 EDA 画布定位）`, 'warn');
          }
        });
      });
    }

    const saveOvBtn = $('btnSaveOverrides');
    if (saveOvBtn) {
      saveOvBtn.addEventListener('click', () => runWithBusy(saveOvBtn, '保存中...', async () => {
        const rows = Array.from(document.querySelectorAll('#uncertainCompBody tr'));
        const overrides = rows.map(tr => ({
          designator: tr.dataset.designator,
          supplier_id: tr.dataset.supplierId || '',
          footprint: tr.dataset.footprint || '',
          height_mm: Number(tr.querySelector('[data-ov-h]').value || 2.0),
          through_protrusion_mm: Number(tr.querySelector('[data-ov-prot]').value || 0.0),
          keepout_action: tr.querySelector('[data-ov-act]').value,
        })).filter(o => o.designator);
        state.componentOverrides = overrides;
        const saveToCatalog = $('chkSaveToCatalog') ? $('chkSaveToCatalog').checked : true;
        if (state.auditProjectKey) {
          const r = await requestBridge('/api/component-overrides', 'POST', {
            project: state.auditProjectKey,
            overrides,
            save_to_catalog: saveToCatalog,
          });
          const catNote = (r && r.catalog_updated) ? `，并记入本地器件库 ${r.catalog_updated} 键` : '';
          setStatus(`已保存 ${overrides.length} 条器件层高/避让覆写${catNote}`, 'ok');
        } else {
          setStatus(`已保存 ${overrides.length} 条器件高度/避让覆写`, 'ok');
        }
      }));
    }

    const exportFabBtn = $('btnExportCarrierFab');
    if (exportFabBtn) {
      exportFabBtn.addEventListener('click', () => runWithBusy(exportFabBtn, '导出打板包...', async () => {
        const stem = (state.lastCarrierStem || state.auditProjectKey || 'carrier_pcb').replace(/[^\w-]+/g, '_');
        const payload = { stem };
        if (state.lastCarrierPcbUuid) payload.carrier_pcb_uuid = state.lastCarrierPcbUuid;
        const res = await requestBridge('/api/export-carrier-fab', 'POST', payload);
        if (res.output_dir || (Array.isArray(res.files) && res.files.length > 0)) {
          setDeliverables(res.output_dir || '', res.files || []);
        }
        setStatus(res.ok ? `已导出打板包: ${res.zip_path || res.output_dir}` : '打板包导出未返回文件', res.ok ? 'ok' : 'err');
      }));
    }

    const drawer = $('historyDrawer');
    const openHistoryBtn = $('btnOpenHistory');
    const closeHistoryBtn = $('btnCloseHistory');
    const refreshHistoryBtn = $('btnRefreshHistory');
    if (drawer && openHistoryBtn) {
      const openDrawer = async () => {
        if (!drawer.open) drawer.showModal();
        openHistoryBtn.setAttribute('aria-expanded', 'true');
        await loadHistoryList();
      };
      const closeDrawer = () => {
        if (drawer.open) drawer.close();
        openHistoryBtn.setAttribute('aria-expanded', 'false');
      };
      openHistoryBtn.addEventListener('click', openDrawer);
      if (closeHistoryBtn) closeHistoryBtn.addEventListener('click', closeDrawer);
      drawer.addEventListener('click', (ev) => { if (ev.target === drawer) closeDrawer(); });
      drawer.addEventListener('cancel', (ev) => { if (ev.cancelable) { ev.preventDefault(); closeDrawer(); } });
    }

    async function restoreHistoryJob(jobId) {
      try {
        const resp = await requestBridge(`/api/jobs/${encodeURIComponent(jobId)}`, 'GET');
        const job = resp.job;
        if (!job || !job.result) {
          setStatus('该历史任务暂无可恢复的结果数据。', 'warn');
          return;
        }
        if (drawer) drawer.close();
        if (openHistoryBtn) openHistoryBtn.setAttribute('aria-expanded', 'false');
        const kind = job.kind;
        const res = job.result;
        if (kind === 'multiboard_shell') {
          activateTab('multiboard');
          applyMultiboardResult(res);
        } else if (kind === 'gen_form') {
          activateTab('shell');
          applyShellResult(res);
        } else if (kind === 'ai_shell') {
          activateTab('ai');
          switchAiMode('mesh');
          applyAiMeshResult(res);
        } else if (kind === 'ai_codegen') {
          setStatus('该历史任务为旧版 AI 代码任务，已在精简面板中隐藏（可通过 CLI / API 查看）', 'warn');
          return;
        } else if (kind === 'plan_jig') {
          activateTab('jig');
          applyJigResult(res);
        }
        setStatus(`已恢复历史任务: ${job.project_name || kind}`, 'ok');
      } catch (err) {
        setStatus(`恢复历史任务失败: ${err && err.message ? err.message : String(err)}`, 'err');
      }
    }

    async function loadHistoryList() {
      const list = $('historyList');
      if (!list) return;
      try {
        const res = await requestBridge('/api/jobs', 'GET');
        const jobs = res.jobs || [];
        list.innerHTML = jobs.length ? '' : '<p style="font-size:12px;opacity:.7;">暂无历史任务记录。</p>';
        for (const j of jobs) {
          const card = document.createElement('div');
          card.className = 'history-card';
          card.title = j.status === 'completed' ? '点击将此历史任务结果恢复到工作台' : '';
          const thumbHtml = j.has_thumb ? `<img class="history-thumb" src="${getBridgeBase()}/api/jobs/${encodeURIComponent(j.job_id)}/thumb" alt="缩略图" />` : `<div class="history-thumb"></div>`;
          card.innerHTML = `
            ${thumbHtml}
            <div style="min-width:0;">
              <div style="font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(j.project_name || j.kind)} · ${escapeHtml(j.status)}</div>
              <div style="font-size:11px;opacity:.75;">${escapeHtml(j.kind)} · ${(Number(j.elapsed_ms || 0) / 1000).toFixed(1)}s</div>
            </div>
          `;
          if (j.status === 'completed') {
            card.addEventListener('click', () => restoreHistoryJob(j.job_id));
          }
          list.appendChild(card);
        }
      } catch {
        list.innerHTML = '<p style="font-size:12px;opacity:.7;">无法加载历史任务。</p>';
      }
    }
    if (refreshHistoryBtn) refreshHistoryBtn.addEventListener('click', loadHistoryList);

    /* v0.9.0: Multi-Board Stackup MVP */
    const MB_PALETTE = ['#10b981', '#3b82f6', '#f59e0b', '#8b5cf6', '#ec4899'];
    const mbState = {
      boards: [],
      lastReport: null,
      viewerBundle: null,
      assets: { exploded: '', preview: '' },
      bomRows: [],
      view: '3d',
    };

    function mbRenderBoards() {
      const list = $('mbBoardList');
      if (!list) return;
      if (!mbState.boards.length) {
        list.innerHTML = `<div class="empty" style="padding:18px 8px;"><p>点击「加载演示双板」快速体验，或从当前工程加入多块 PCB。</p></div>`;
        return;
      }
      list.innerHTML = '';
      mbState.boards.forEach((b, idx) => {
        const card = document.createElement('div');
        card.className = 'mb-board-card';
        const dotCol = MB_PALETTE[idx % MB_PALETTE.length];
        const mate = b.mate || { kind: 'auto_hole_match', standoff_mm: 8.0, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false };
        const isFirst = idx === 0;
        const sizeLabel = (b.dut_ir && b.dut_ir.outline)
          ? `${Number(b.dut_ir.outline.width_mm).toFixed(0)}×${Number(b.dut_ir.outline.height_mm).toFixed(0)}mm`
          : ((b.snapshot && (b.snapshot.projectName || b.snapshot.project_name)) ? (b.snapshot.projectName || b.snapshot.project_name) : 'PCB');
        card.innerHTML = `
          <div class="mb-board-head">
            <span class="mb-board-title">
              <span class="mb-layer-dot" style="background:${dotCol};"></span>
              <span>${idx + 1}. ${escapeHtml(b.label || b.board_id)}</span>
              <span class="mono" style="font-size:10.5px;opacity:.7;">(${escapeHtml(sizeLabel)})</span>
            </span>
            <span style="display:inline-flex;gap:4px;">
              <button type="button" class="btn sm" data-mb-up="${idx}" ${isFirst ? 'disabled' : ''}>上移</button>
              <button type="button" class="btn sm" data-mb-down="${idx}" ${idx === mbState.boards.length - 1 ? 'disabled' : ''}>下移</button>
              <button type="button" class="btn sm" data-mb-del="${idx}">移除</button>
            </span>
          </div>
          <div class="mb-board-grid">
            <label class="mb-field">角色
              <select data-mb-field="role" data-idx="${idx}">
                <option value="main" ${b.role === 'main' ? 'selected' : ''}>主板</option>
                <option value="daughter" ${b.role === 'daughter' ? 'selected' : ''}>扩展子板</option>
                <option value="display_top" ${b.role === 'display_top' ? 'selected' : ''}>显示顶板</option>
                <option value="power_bottom" ${b.role === 'power_bottom' ? 'selected' : ''}>电源底板</option>
                <option value="sensor" ${b.role === 'sensor' ? 'selected' : ''}>传感小板</option>
              </select>
            </label>
            <label class="mb-field">固定方式
              <select data-mb-field="mount_target" data-idx="${idx}">
                <option value="bottom_shell" ${b.mount_target === 'bottom_shell' ? 'selected' : ''}>锁底壳</option>
                <option value="standoff_stack" ${b.mount_target === 'standoff_stack' ? 'selected' : ''}>铜柱/阶梯柱</option>
                <option value="top_shell" ${b.mount_target === 'top_shell' ? 'selected' : ''}>锁上盖</option>
              </select>
            </label>
            ${isFirst ? '' : `
            <label class="mb-field">对齐方式
              <select data-mb-mate="kind" data-idx="${idx}">
                <option value="auto_hole_match" ${mate.kind === 'auto_hole_match' ? 'selected' : ''}>孔位自动配对</option>
                <option value="center_offset" ${mate.kind === 'center_offset' ? 'selected' : ''}>中心偏移对齐</option>
              </select>
            </label>
            <label class="mb-field">铜柱高(mm)
              <input type="number" step="0.5" min="1" max="120" data-mb-mate="standoff_mm" data-idx="${idx}" value="${mate.standoff_mm ?? 8}" />
            </label>
            <label class="mb-field">板间互联
              <select data-mb-mate="interconnect_kind" data-idx="${idx}">
                <option value="none" ${(mate.interconnect_kind || 'none') === 'none' ? 'selected' : ''}>纯独立铜柱</option>
                <option value="pin_header_254_11mm" ${mate.interconnect_kind === 'pin_header_254_11mm' ? 'selected' : ''}>2.54排针+排母(11mm)</option>
                <option value="smd_female_254_8p5mm" ${mate.interconnect_kind === 'smd_female_254_8p5mm' ? 'selected' : ''}>贴片排母(8.5mm)</option>
                <option value="b2b_low_profile_5mm" ${mate.interconnect_kind === 'b2b_low_profile_5mm' ? 'selected' : ''}>低矮B2B(5mm)</option>
                <option value="custom" ${mate.interconnect_kind === 'custom' ? 'selected' : ''}>自定义合高</option>
              </select>
            </label>
            ${mate.interconnect_kind === 'custom' ? `
            <label class="mb-field">互联定高(mm)
              <input type="number" step="0.5" min="1" max="80" data-mb-mate="interconnect_height_mm" data-idx="${idx}" value="${mate.interconnect_height_mm ?? 11}" />
            </label>` : ''}
            <label class="mb-field">ΔX / ΔY (mm)
              <span style="display:flex;gap:3px;">
                <input type="number" step="1" data-mb-mate="dx_mm" data-idx="${idx}" value="${mate.dx_mm ?? 0}" style="width:50%;" aria-label="X偏移" />
                <input type="number" step="1" data-mb-mate="dy_mm" data-idx="${idx}" value="${mate.dy_mm ?? 0}" style="width:50%;" aria-label="Y偏移" />
              </span>
            </label>
            <label class="mb-field">旋转(°)
              <input type="number" step="90" data-mb-mate="rot_z_deg" data-idx="${idx}" value="${mate.rot_z_deg ?? 0}" />
            </label>
            <label style="display:inline-flex;align-items:center;gap:4px;font-size:11px;padding-bottom:4px;cursor:pointer;">
              <input type="checkbox" data-mb-mate="flip_180" data-idx="${idx}" ${mate.flip_180 ? 'checked' : ''} />翻转180°
            </label>`}
          </div>
        `;
        list.appendChild(card);
      });

      list.querySelectorAll('[data-mb-del]').forEach((el) => el.addEventListener('click', () => {
        mbState.boards.splice(Number(el.dataset.mbDel), 1);
        mbRenderBoards();
      }));
      list.querySelectorAll('[data-mb-up]').forEach((el) => el.addEventListener('click', () => {
        const i = Number(el.dataset.mbUp);
        if (i > 0) {
          [mbState.boards[i - 1], mbState.boards[i]] = [mbState.boards[i], mbState.boards[i - 1]];
          mbRenderBoards();
        }
      }));
      list.querySelectorAll('[data-mb-down]').forEach((el) => el.addEventListener('click', () => {
        const i = Number(el.dataset.mbDown);
        if (i < mbState.boards.length - 1) {
          [mbState.boards[i + 1], mbState.boards[i]] = [mbState.boards[i], mbState.boards[i + 1]];
          mbRenderBoards();
        }
      }));
      list.querySelectorAll('[data-mb-field]').forEach((el) => el.addEventListener('change', () => {
        mbState.boards[Number(el.dataset.idx)][el.dataset.mbField] = el.value;
      }));
      list.querySelectorAll('[data-mb-mate]').forEach((el) => el.addEventListener('change', () => {
        const b = mbState.boards[Number(el.dataset.idx)];
        if (!b.mate) b.mate = { kind: 'auto_hole_match', standoff_mm: 8.0, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false };
        const key = el.dataset.mbMate;
        if (key === 'flip_180') b.mate[key] = el.checked;
        else if (['standoff_mm', 'dx_mm', 'dy_mm', 'rot_z_deg', 'interconnect_height_mm'].includes(key)) b.mate[key] = Number(el.value || 0);
        else b.mate[key] = el.value;
        if (key === 'interconnect_kind') mbRenderBoards();
      }));
    }

    function mbBuildPayload() {
      return {
        assembly_name: ($('mbAssemblyName') ? $('mbAssemblyName').value.trim() : '') || 'MultiBoard_Stack',
        safety_margin_mm: Number(($('mbMargin') && $('mbMargin').value) || 1.0),
        style: ($('mbStyle') && $('mbStyle').value) || 'box_rounded',
        fastener_type: ($('mbFastener') && $('mbFastener').value) || 'm2_insert',
        print_profile: ($('mbPrintProfile') && $('mbPrintProfile').value) || 'custom',
        auto_fix_standoff: $('mbAutoFixStandoff') ? $('mbAutoFixStandoff').checked : false,
        render_static_pngs: false,
        boards: mbState.boards.map((b, idx) => ({
          board_id: b.board_id || `board_${idx}`,
          label: b.label || b.board_id || `board_${idx}`,
          role: b.role || (idx === 0 ? 'main' : 'daughter'),
          mount_target: b.mount_target || (idx === 0 ? 'bottom_shell' : 'standoff_stack'),
          ...(b.dut_ir ? { dut_ir: b.dut_ir } : { snapshot: b.snapshot }),
          mate: idx === 0 ? null : {
            ...(b.mate || { kind: 'auto_hole_match', standoff_mm: 8.0, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false }),
            ref_board_id: (mbState.boards[idx - 1] && mbState.boards[idx - 1].board_id) || undefined,
          },
        })),
      };
    }

    function mbRenderReport(rep, interfMm3) {
      mbState.lastReport = rep;
      const stEl = $('kpiMbStatus');
      if (stEl) {
        stEl.textContent = rep.ok ? 'PASS' : 'FAIL';
        stEl.className = 'kpi-val ' + (rep.ok ? 'ok' : 'err');
      }
      const gaps = rep.layer_gaps || [];
      if ($('kpiMbMinClr')) $('kpiMbMinClr').textContent = gaps.length ? `${Math.min(...gaps.map((g) => Number(g.min_clearance_mm))).toFixed(2)} mm` : '--';
      const maxRec = gaps.length ? Math.max(...gaps.map((g) => Number(g.recommended_commercial_standoff_mm))) : null;
      if ($('kpiMbRecStandoff')) $('kpiMbRecStandoff').textContent = maxRec != null ? `${maxRec.toFixed(0)} mm` : '--';
      if ($('kpiMbInterf')) $('kpiMbInterf').textContent = interfMm3 != null ? `${Number(interfMm3).toFixed(4)} mm³` : '--';
      const needsStandoffUpdate = (g) => (
        Number(g.min_clearance_mm) < 0
        || (g.interconnect_kind && g.interconnect_kind !== 'none'
            && Math.abs(Number(g.current_standoff_mm) - Number(g.recommended_commercial_standoff_mm)) > 0.05)
      );
      if ($('btnMbApplyRecommended')) $('btnMbApplyRecommended').disabled = !gaps.some(needsStandoffUpdate);

      const clList = $('mbClashList');
      if (clList) {
        clList.innerHTML = '';
        const clashes = rep.clashes || [];
        if (clashes.length) {
          for (const c of clashes) {
            const li = document.createElement('li');
            li.className = 'issue-item error';
            li.innerHTML = `<span class="badge error">碰撞</span><span>${escapeHtml(c.suggestion)} (余量 ${Number(c.clearance_mm).toFixed(2)}mm)</span>`;
            clList.appendChild(li);
          }
        } else {
          const li = document.createElement('li');
          li.className = 'issue-item';
          li.innerHTML = `<span class="badge ok">通过</span><span>${rep.board_count} 块 PCB 板间净空安全，共规划 ${(rep.standoffs || []).length} 根铜柱/支撑柱。</span>`;
          clList.appendChild(li);
        }
        for (const lg of gaps) {
          if (lg.bottleneck_summary) {
            const li = document.createElement('li');
            li.className = 'issue-item ' + (lg.interconnect_compatible === false ? 'error' : '');
            li.innerHTML = `<span class="badge ${lg.interconnect_compatible === false ? 'error' : 'ok'}">层高</span><span>${escapeHtml(lg.lower_board_id)} → ${escapeHtml(lg.upper_board_id)}：${escapeHtml(lg.bottleneck_summary)}</span>`;
            clList.appendChild(li);
          }
        }
        for (const w of (rep.warnings || [])) {
          const li = document.createElement('li');
          li.className = 'issue-item warning';
          li.innerHTML = `<span class="badge warning">提示</span><span>${escapeHtml(w)}</span>`;
          clList.appendChild(li);
        }
      }
    }

    function mbRenderBom() {
      const body = $('mbBomBody');
      if (!body) return;
      body.innerHTML = '';
      for (const r of (mbState.bomRows || [])) {
        const tr = document.createElement('tr');
        tr.innerHTML = `<td>${escapeHtml(r.item)}</td><td>${escapeHtml(r.category)}</td><td class="mono">${escapeHtml(r.spec)}</td><td class="mono">${escapeHtml(r.qty)}</td><td class="mono">${escapeHtml(r.est_mass_g)}</td><td>${escapeHtml(r.notes)}</td>`;
        body.appendChild(tr);
      }
    }

    function mbRefreshStage() {
      const stage = $('mbStage');
      const bomWrap = $('mbBomWrap');
      const zoomBtn = $('btnZoomMb');
      if (!stage) return;
      document.querySelectorAll('[data-mb-view]').forEach((btn) => {
        btn.setAttribute('aria-pressed', btn.dataset.mbView === mbState.view ? 'true' : 'false');
      });
      if (mbState.view === 'bom') {
        stage.hidden = true;
        if (bomWrap) bomWrap.hidden = false;
        if (zoomBtn) zoomBtn.disabled = true;
        mbRenderBom();
        return;
      }
      stage.hidden = false;
      if (bomWrap) bomWrap.hidden = true;
      if (mbState.view === 'align2d') {
        if (zoomBtn) zoomBtn.disabled = true;
        const curTheme = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
        mountMultiBoardAlignCanvas(stage, {
          boards: mbState.boards,
          theme: curTheme,
          onPoseChange: (idx, dx, dy) => {
            if (mbState.boards[idx]) {
              if (!mbState.boards[idx].mate) mbState.boards[idx].mate = {};
              mbState.boards[idx].mate.dx_mm = dx;
              mbState.boards[idx].mate.dy_mm = dy;
              mbState.boards[idx].mate.kind = 'offset_from_anchor';
            }
          },
        });
        return;
      }
      if (mbState.view === '3d' && mbState.viewerBundle) {
        mountViewerBundle(stage, zoomBtn, mbState.viewerBundle, '多板叠层 3D 交互预览', mbState.assets.exploded);
      } else {
        const src = mbState.assets[mbState.view] || mbState.assets.exploded || mbState.assets.preview;
        if (src) {
          renderStageImage(stage, zoomBtn, src, mbState.view === 'preview' ? '多板 2x2 工程图' : '多板分层装配爆炸图');
        }
      }
    }

    document.querySelectorAll('[data-mb-view]').forEach((btn) => {
      btn.addEventListener('click', () => {
        mbState.view = btn.dataset.mbView;
        mbRefreshStage();
      });
    });

    if ($('btnMbLoadDemo')) $('btnMbLoadDemo').addEventListener('click', () => runWithBusy($('btnMbLoadDemo'), '加载中...', async () => {
      const data = await requestBridge('/api/multiboard/demo', 'GET');
      mbState.boards = data.boards || [];
      if ($('mbAssemblyName') && data.assembly_name) $('mbAssemblyName').value = data.assembly_name;
      mbRenderBoards();
      setStatus(`已加载演示双板 (${mbState.boards.length} 块 PCB)，可点击「板间防撞体检」或「生成多板外壳」。`, 'ok');
    }));

    if ($('btnMbAddCurrent')) $('btnMbAddCurrent').addEventListener('click', () => runWithBusy($('btnMbAddCurrent'), '采集中...', async () => {
      const snap = await collectSnapshot({ include3DObj: 'auto' });
      const idx = mbState.boards.length;
      const pName = snap.projectName || snap.project_name || `PCB #${idx + 1}`;
      const isIr = Boolean(snap && snap.outline);
      mbState.boards.push({
        board_id: `board_${idx}_${String(pName).replace(/[^\w-]/g, '_').slice(0, 18)}`,
        label: pName,
        role: idx === 0 ? 'main' : 'daughter',
        mount_target: idx === 0 ? 'bottom_shell' : 'standoff_stack',
        ...(isIr ? { dut_ir: snap } : { snapshot: snap }),
        mate: idx === 0 ? null : { kind: 'auto_hole_match', standoff_mm: 8.0, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false },
      });
      mbRenderBoards();
      setStatus(`已将「${pName}」加入叠层清单（共 ${mbState.boards.length} 块）。`, 'ok');
    }));

    if ($('btnMbScanProject')) $('btnMbScanProject').addEventListener('click', () => runWithBusy($('btnMbScanProject'), '扫描中...', async () => {
      const api = getEda();
      if (!api || !api.dmt_Pcb || !api.dmt_Pcb.getAllPcbsInfo) {
        setStatus('请在嘉立创EDA专业版客户端内打开工程后使用「扫描工程全部 PCB」，或点击「导入快照 JSON / 加载演示双板」。', 'err');
        return;
      }
      const allPcbs = await api.dmt_Pcb.getAllPcbsInfo();
      const pcbs = (allPcbs || []).filter((info) => !/^(JigCarrier_|SyncRoundtrip_)|_Clone$/i.test(String(info.name || '')));
      if (!pcbs.length) {
        setStatus('当前工程未发现可用于叠层的真实 PCB 文档（已自动过滤载板/克隆板）。', 'err');
        return;
      }
      let added = 0;
      for (const info of pcbs) {
        const uuid = info.uuid || info.pcbUuid;
        if (uuid && api.dmt_EditorControl && api.dmt_EditorControl.openDocument) {
          const tabId = await api.dmt_EditorControl.openDocument(uuid);
          if (tabId && typeof api.dmt_EditorControl.waitForDocumentReady === 'function') {
            await api.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
          } else {
            await new Promise((r) => setTimeout(r, 400));
          }
        }
        const snap = await collectSnapshot({ include3DObj: 'auto' });
        const idx = mbState.boards.length;
        const pName = info.name || snap.projectName || snap.project_name || `PCB #${idx + 1}`;
        mbState.boards.push({
          board_id: `board_${idx}_${String(pName).replace(/[^\w-]/g, '_').slice(0, 18)}`,
          label: pName,
          role: idx === 0 ? 'main' : 'daughter',
          mount_target: idx === 0 ? 'bottom_shell' : 'standoff_stack',
          snapshot: snap,
          mate: idx === 0 ? null : { kind: 'auto_hole_match', standoff_mm: 8.0, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false },
        });
        added += 1;
      }
      mbRenderBoards();
      setStatus(`已扫描并加入工程内 ${added} 块真实 PCB（已自动跳过载板/克隆板）。`, 'ok');
    }));

    if ($('btnMbImportJson') && $('mbFileInput')) {
      $('btnMbImportJson').addEventListener('click', () => $('mbFileInput').click());
      $('mbFileInput').addEventListener('change', async (ev) => {
        const files = Array.from(ev.target.files || []);
        for (const f of files) {
          try {
            const parsed = JSON.parse(await f.text());
            const idx = mbState.boards.length;
            const isIr = Boolean(parsed && parsed.outline);
            mbState.boards.push({
              board_id: `board_${idx}_${f.name.replace(/\.json$/i, '').replace(/[^\w-]/g, '_').slice(0, 18)}`,
              label: parsed.project_name || f.name.replace(/\.json$/i, ''),
              role: idx === 0 ? 'main' : 'daughter',
              mount_target: idx === 0 ? 'bottom_shell' : 'standoff_stack',
              ...(isIr ? { dut_ir: parsed } : { snapshot: parsed }),
              mate: idx === 0 ? null : { kind: 'auto_hole_match', standoff_mm: 8.0, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false },
            });
          } catch (err) {
            setStatus(`解析 ${f.name} 失败: ${err}`, 'err');
          }
        }
        ev.target.value = '';
        mbRenderBoards();
        setStatus(`已导入 ${files.length} 个文件，当前叠层共 ${mbState.boards.length} 块板。`, 'ok');
      });
    }

    if ($('btnMbCheck')) $('btnMbCheck').addEventListener('click', () => runWithBusy($('btnMbCheck'), '体检中...', async () => {
      if (!mbState.boards.length) {
        setStatus('请先加入至少 1 块 PCB（或点击「加载演示双板」）。', 'err');
        return;
      }
      const data = await requestBridge('/api/multiboard/check', 'POST', mbBuildPayload());
      mbRenderReport(data.report, null);
      const hasInterconnectMismatch = (data.report.layer_gaps || []).some(
        (g) => g.interconnect_kind && g.interconnect_kind !== 'none'
          && Math.abs(Number(g.current_standoff_mm) - Number(g.recommended_commercial_standoff_mm)) > 0.05
      );
      if (data.ok && hasInterconnectMismatch) {
        setStatus('板间净空安全，但当前铜柱与选定互联件合高不一致，可点击「采纳铜柱」一键对齐。', 'warn');
      } else {
        setStatus(data.ok ? '板间防撞体检通过：无器件碰撞。' : `检测到 ${(data.report.clashes || []).length} 处板间碰撞，可点击「采纳推荐铜柱」。`, data.ok ? 'ok' : 'err');
      }
    }));

    if ($('btnMbApplyRecommended')) $('btnMbApplyRecommended').addEventListener('click', () => {
      const rep = mbState.lastReport;
      if (!rep || !rep.layer_gaps) return;
      for (const lg of rep.layer_gaps) {
        const needsUpdate = Number(lg.min_clearance_mm) < 0
          || (lg.interconnect_kind && lg.interconnect_kind !== 'none'
              && Math.abs(Number(lg.current_standoff_mm) - Number(lg.recommended_commercial_standoff_mm)) > 0.05);
        if (needsUpdate) {
          const target = mbState.boards.find((b) => b.board_id === lg.upper_board_id);
          if (target) {
            if (!target.mate) target.mate = { kind: 'auto_hole_match', standoff_mm: lg.recommended_commercial_standoff_mm, dx_mm: 0, dy_mm: 0, rot_z_deg: 0, flip_180: false };
            else target.mate.standoff_mm = lg.recommended_commercial_standoff_mm;
          }
        }
      }
      mbRenderBoards();
      setStatus('已按推荐标准铜柱高度更新叠层参数，请重新点击「板间防撞体检」或「生成多板外壳」。', 'ok');
    });

    function applyMultiboardResult(data) {
      const res = data.result || {};
      mbState.assets.exploded = data.exploded_view_png_b64 ? `data:image/png;base64,${data.exploded_view_png_b64}` : '';
      mbState.assets.preview = data.preview_png_b64 ? `data:image/png;base64,${data.preview_png_b64}` : '';
      mbState.viewerBundle = data.viewer_bundle || null;
      mbState.bomRows = data.mechanical_bom_rows || res.mechanical_bom_rows || [];
      if (res.stackup_report) mbRenderReport(res.stackup_report, res.total_interference_volume_mm3);
      mbState.view = '3d';
      mbRefreshStage();
      setDeliverables(data.output_dir, data.files);
      setStatus(`多板外壳生成完成: ${data.ok ? 'PASS' : 'FAIL'} | 干涉 ${Number(res.total_interference_volume_mm3 || 0).toFixed(4)} mm³`, data.ok ? 'ok' : 'err');
    }

    if ($('btnMbGenerate')) $('btnMbGenerate').addEventListener('click', () => runWithBusy($('btnMbGenerate'), '生成中...', async () => {
      if (!mbState.boards.length) {
        setStatus('请先加入至少 1 块 PCB（或点击「加载演示双板」）。', 'err');
        return;
      }
      const payload = mbBuildPayload();
      if (typeof runAsyncJob === 'function') {
        await runAsyncJob('multiboard_shell', payload, applyMultiboardResult);
      } else {
        applyMultiboardResult(await requestBridge('/api/multiboard/generate', 'POST', payload));
      }
    }));

    bootWithHotReload();

}
