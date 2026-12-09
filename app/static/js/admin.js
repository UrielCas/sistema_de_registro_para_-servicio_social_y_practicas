(() => {
  'use strict';

  const adminConfig = window.ADMIN_CONFIG || {
    cameraMode: 'browser',
    adminAuthEnabled: false,
    defaultHorasMetaSS: 480,
    defaultHorasMetaPracticas: 240
  };

  let enrollCameraMode = adminConfig.cameraMode || 'browser';
  let enrollStream = null;
  let enrollCamActive = false;
  let enrollmentSessionId = null;
  let samplesCollected = 0;

  // Cámara dentro del modal de Editar (para agregar/actualizar rostro)
  let editStream = null;
  let editCamActive = false;
  let editEnrollmentSessionId = null;
  let editSamplesCollected = 0;

  // Cámara del modal dedicado de Captura Rápida de Rostro
  let qfStream = null;
  let qfCamActive = false;
  let qfEnrollmentSessionId = null;
  let qfSamplesCollected = 0;

  let cachedPrestadores = [];
  let cachedAreas = [];
  let cachedAreasCatalogo = [];
  let quickSearchTimer = null;

  const BITACORA_PAGE_SIZE = 100;
  let bitacoraOffset = 0;

  // ==================== Utilidades ====================
  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function showToast(message, type = 'success') {
    const toast = document.getElementById('adminToast');
    toast.classList.remove('hidden', 'bg-emerald-600', 'bg-rose-700', 'bg-gold-600', 'bg-brand-700');
    toast.classList.add(
      type === 'error' ? 'bg-rose-700' : type === 'warning' ? 'bg-gold-600' : 'bg-emerald-600'
    );
    toast.textContent = message;
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => toast.classList.add('hidden'), 4200);
  }

  function setButtonLoading(btn, loading, normalLabel, loadingLabel = 'Guardando...') {
    if (!btn) return;
    btn.disabled = loading;
    if (loading) {
      btn.innerHTML = `<span class="inline-flex items-center gap-2"><span class="formal-spinner"></span>${escapeHtml(loadingLabel)}</span>`;
    } else {
      btn.textContent = normalLabel;
    }
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    if (resp.status === 401 && adminConfig.adminAuthEnabled) {
      window.location.href = '/admin/login';
      throw new Error('Sesión expirada.');
    }
    const contentType = resp.headers.get('content-type') || '';
    const data = contentType.includes('application/json') ? await resp.json() : null;
    if (!resp.ok) {
      const detail = data?.detail;
      const msg = Array.isArray(detail)
        ? detail.map((d) => d.msg).join(' ')
        : (detail || `Error HTTP ${resp.status}`);
      throw new Error(msg);
    }
    return data;
  }

  function formatTime(isoStr) {
    if (!isoStr) return '—';
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr;
    return d.toLocaleTimeString('es-MX', {
      hour12: false,
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit'
    });
  }

  function toDatetimeLocalValue(isoStr) {
    const d = isoStr ? new Date(isoStr) : new Date();
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function populateAreaSelects(areasRegistradas, areasCatalogo) {
    cachedAreas = areasRegistradas || [];
    cachedAreasCatalogo = areasCatalogo && areasCatalogo.length ? areasCatalogo : cachedAreas;

    ['quickSearchArea', 'filterPrestadorArea', 'bArea'].forEach((id) => {
      const sel = document.getElementById(id);
      if (!sel) return;
      const current = sel.value;
      const defaultLabel = 'Todas las áreas';
      sel.innerHTML = `<option value="">${defaultLabel}</option>` +
        cachedAreas.map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a)}</option>`).join('');
      if (cachedAreas.includes(current)) sel.value = current;
    });

    const dl = document.getElementById('adminAreasDatalist');
    if (dl) {
      dl.innerHTML = cachedAreasCatalogo
        .map((a) => `<option value="${escapeHtml(a)}"></option>`)
        .join('');
    }
  }

  // ==================== Menú Opciones en Cabecera y Menú Flotante de Fila ====================
  const btnAdminOptions = document.getElementById('btnAdminOptions');
  const adminOptionsMenu = document.getElementById('adminOptionsMenu');
  const rowActionMenu = document.getElementById('rowActionMenu');

  function closeAllMenus() {
    if (adminOptionsMenu) adminOptionsMenu.classList.add('hidden');
    if (rowActionMenu) rowActionMenu.classList.add('hidden');
  }

  if (btnAdminOptions && adminOptionsMenu) {
    btnAdminOptions.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = adminOptionsMenu.classList.contains('hidden');
      closeAllMenus();
      if (willOpen) adminOptionsMenu.classList.remove('hidden');
    });
    adminOptionsMenu.addEventListener('click', (e) => {
      if (e.target.closest('button') || e.target.closest('a')) {
        adminOptionsMenu.classList.add('hidden');
      } else {
        e.stopPropagation();
      }
    });
  }

  document.addEventListener('click', closeAllMenus);
  window.addEventListener('scroll', () => {
    if (rowActionMenu && !rowActionMenu.classList.contains('hidden')) {
      rowActionMenu.classList.add('hidden');
    }
  }, true);
  window.addEventListener('resize', closeAllMenus);

  function openRowActionMenu(prestador, anchorBtn) {
    if (!rowActionMenu || !prestador || !anchorBtn) return;
    rowActionMenu.innerHTML = `
      <button type="button" data-row-action="print" class="simple-menu-item">Imprimir constancia (PDF)</button>
      <button type="button" data-row-action="edit" class="simple-menu-item">Editar datos</button>
      <button type="button" data-row-action="face" class="simple-menu-item">${prestador.tiene_biometria ? 'Cambiar foto de rostro' : 'Tomar foto de rostro'}</button>
      <button type="button" data-row-action="toggle" class="simple-menu-item">${prestador.activo ? 'Desactivar alumno' : 'Reactivar alumno'}</button>
      <div class="simple-menu-divider"></div>
      <button type="button" data-row-action="delete" class="simple-menu-item simple-menu-danger">Eliminar alumno</button>
    `;

    rowActionMenu.classList.remove('hidden');
    const rect = anchorBtn.getBoundingClientRect();
    const menuW = rowActionMenu.offsetWidth || 232;
    const menuH = rowActionMenu.offsetHeight || 220;
    const left = Math.max(12, Math.min(window.innerWidth - menuW - 12, rect.right - menuW));
    const showAbove = rect.bottom + menuH + 12 > window.innerHeight && rect.top - menuH - 8 > 8;
    const top = showAbove ? (rect.top - menuH - 6) : (rect.bottom + 6);
    rowActionMenu.style.left = `${left}px`;
    rowActionMenu.style.top = `${top}px`;

    rowActionMenu.querySelector('[data-row-action="print"]').addEventListener('click', () => {
      closeAllMenus();
      openPrintSheetModal(prestador.id);
    });
    rowActionMenu.querySelector('[data-row-action="edit"]').addEventListener('click', () => {
      closeAllMenus();
      openEditModal(prestador.id);
    });
    rowActionMenu.querySelector('[data-row-action="face"]').addEventListener('click', () => {
      closeAllMenus();
      openQuickFaceModal(prestador.id);
    });
    rowActionMenu.querySelector('[data-row-action="toggle"]').addEventListener('click', () => {
      closeAllMenus();
      togglePrestadorActivo(prestador.id, prestador.activo);
    });
    rowActionMenu.querySelector('[data-row-action="delete"]').addEventListener('click', () => {
      closeAllMenus();
      deletePrestadorPermanent(prestador.id, prestador.nombre_completo);
    });
  }

  // ==================== Navegación por Pestañas ====================
  const tabBtns = document.querySelectorAll('.tab-btn');
  const tabPanels = document.querySelectorAll('.tab-panel');

  function activateTab(tabName) {
    closeAllMenus();
    tabBtns.forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle('tab-btn-active', active);
      btn.classList.toggle('tab-btn-inactive', !active);
    });
    tabPanels.forEach((panel) => {
      panel.classList.toggle('hidden', panel.id !== `tab-${tabName}`);
    });

    if (tabName !== 'alta' && enrollCamActive) {
      stopEnrollCamera();
    }
    if (tabName === 'dashboard') loadDashboard();
    if (tabName === 'padron') loadPrestadores();
    if (tabName === 'bitacora') loadBitacora(true);
  }

  tabBtns.forEach((btn) => {
    btn.addEventListener('click', () => activateTab(btn.dataset.tab));
  });

  // ==================== Hoja Imprimible / PDF Individual ====================
  const printSheetModal = document.getElementById('printSheetModal');
  const printSheetTitle = document.getElementById('printSheetTitle');
  const printSheetBody = document.getElementById('printSheetBody');

  async function openPrintSheetModal(prestadorId) {
    printSheetBody.innerHTML = `
      <div class="py-10 flex flex-col items-center justify-center gap-3 text-slate-500">
        <p class="text-xs font-semibold">Generando constancia de horas...</p>
      </div>
    `;
    printSheetModal.classList.remove('hidden');
    printSheetModal.classList.add('flex');

    try {
      const data = await apiFetch(`/api/admin/prestadores/${prestadorId}/detalle`);
      const p = data.prestador;
      const rows = data.asistencias || [];
      printSheetTitle.textContent = `${p.nombre_completo} — ${p.ocupacion}`;

      const pct = Math.min(100, Number(p.porcentaje_avance || 0));
      const rowsHtml = rows.length
        ? rows.map((a) => `
            <tr class="border-b border-slate-200">
              <td class="py-2 px-2.5 font-mono text-xs">${escapeHtml(a.fecha)}</td>
              <td class="py-2 px-2.5 text-xs">${escapeHtml(a.dia_semana)}</td>
              <td class="py-2 px-2.5 font-mono text-xs">${escapeHtml(a.hora_entrada)}</td>
              <td class="py-2 px-2.5 font-mono text-xs">${a.hora_salida ? escapeHtml(a.hora_salida) : 'SIN SALIDA'}</td>
              <td class="py-2 px-2.5 font-semibold text-xs text-right">${Number(a.horas_sesion || 0).toFixed(2)} h</td>
              <td class="py-2 px-2.5 text-xs text-slate-600">${escapeHtml(a.observaciones || a.metodo_registro)}</td>
            </tr>
          `).join('')
        : '<tr><td colspan="6" class="py-4 text-center text-xs text-slate-400">Sin registros de asistencia capturados en el sistema aún.</td></tr>';

      printSheetBody.innerHTML = `
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 bg-[#FAF7F5] border border-slate-200 rounded-xl p-4 text-xs">
          <div><span class="text-slate-500 uppercase font-bold">Nombre completo:</span><p class="text-sm font-bold text-slate-900">${escapeHtml(p.nombre_completo)}</p></div>
          <div><span class="text-slate-500 uppercase font-bold">Ocupación / Folio:</span><p class="text-sm font-bold text-brand-800">${escapeHtml(p.ocupacion)} • <span class="font-mono">${escapeHtml(p.matricula)}</span></p></div>
          <div><span class="text-slate-500 uppercase font-bold">Área del Ayuntamiento:</span><p class="font-semibold text-slate-800">${escapeHtml(p.area_asignada)}</p></div>
          <div><span class="text-slate-500 uppercase font-bold">Institución Educativa:</span><p class="font-semibold text-slate-800">${escapeHtml(p.institucion_educativa || '—')}</p></div>
        </div>

        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 text-center">
          <div class="p-3 rounded-xl border border-slate-200 bg-white">
            <p class="text-[11px] uppercase font-bold text-slate-500">Horas Previas</p>
            <p class="text-lg font-extrabold text-slate-800">${Number(p.horas_previas).toFixed(2)} h</p>
          </div>
          <div class="p-3 rounded-xl border border-slate-200 bg-white">
            <p class="text-[11px] uppercase font-bold text-slate-500">En Sistema</p>
            <p class="text-lg font-extrabold text-slate-800">${Number(p.horas_en_sistema).toFixed(2)} h</p>
          </div>
          <div class="p-3 rounded-xl border border-brand-200 bg-brand-50">
            <p class="text-[11px] uppercase font-bold text-brand-700">Total Acumulado</p>
            <p class="text-lg font-extrabold text-brand-800">${Number(p.horas_acumuladas).toFixed(2)} / ${p.horas_meta} h</p>
          </div>
          <div class="p-3 rounded-xl border border-emerald-200 bg-emerald-50">
            <p class="text-[11px] uppercase font-bold text-emerald-700">Avance</p>
            <p class="text-lg font-extrabold text-emerald-700">${pct.toFixed(1)}%</p>
          </div>
        </div>

        <div class="overflow-x-auto border border-slate-200 rounded-xl">
          <table class="w-full text-left">
            <thead class="bg-[#FAF7F5] text-[11px] uppercase text-brand-800 border-b border-slate-200">
              <tr>
                <th class="py-2 px-2.5">Fecha</th>
                <th class="py-2 px-2.5">Día</th>
                <th class="py-2 px-2.5">Entrada</th>
                <th class="py-2 px-2.5">Salida</th>
                <th class="py-2 px-2.5 text-right">Horas</th>
                <th class="py-2 px-2.5">Detalle</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>

        <div class="pt-8 grid grid-cols-2 gap-8 text-center text-xs text-slate-600">
          <div>
            <div class="border-t border-slate-400 pt-2 font-bold text-slate-800">Firma del Prestador / Practicante</div>
            <p class="mt-0.5">${escapeHtml(p.nombre_completo)}</p>
          </div>
          <div>
            <div class="border-t border-slate-400 pt-2 font-bold text-slate-800">Vo. Bo. Coordinación / Administración</div>
            <p class="mt-0.5">H. Ayuntamiento de Poza Rica • Emitido: ${escapeHtml(data.fecha_emision)}</p>
          </div>
        </div>
      `;
    } catch (err) {
      printSheetBody.innerHTML = `<p class="text-center text-rose-600 py-8">${escapeHtml(err.message)}</p>`;
    }
  }

  function closePrintSheetModal() {
    printSheetModal.classList.add('hidden');
    printSheetModal.classList.remove('flex');
  }

  document.getElementById('btnClosePrintSheet').addEventListener('click', closePrintSheetModal);
  document.getElementById('btnDoPrintSheet').addEventListener('click', () => window.print());

  // ==================== TAB 1: INICIO ====================
  async function loadDashboard() {
    try {
      const data = await apiFetch('/api/admin/dashboard');
      document.getElementById('kpiActivos').textContent = data.total_activos;
      document.getElementById('kpiDesgloseOcupacion').textContent =
        `Servicio Social: ${data.total_servicio_social ?? 0} • Prácticas: ${data.total_practicas ?? 0}`;
      document.getElementById('kpiPresentes').textContent = data.presentes_hoy;
      document.getElementById('kpiEnTurno').textContent = `En turno ahora: ${data.en_turno_ahora}`;
      document.getElementById('kpiMetas').textContent = data.metas_completadas;
      document.getElementById('kpiHorasGlobales').textContent =
        `Total acumulado: ${Number(data.horas_acumuladas_globales).toFixed(1)} h`;

      populateAreaSelects(data.areas || [], data.areas_catalogo || []);

      const pendingAlert = document.getElementById('pendingExitsAlert');
      const pendingCount = Number(data.salidas_pendientes_anteriores_count || 0);
      if (pendingCount > 0) {
        document.getElementById('pendingExitsCount').textContent = pendingCount;
        pendingAlert.classList.remove('hidden');
      } else {
        pendingAlert.classList.add('hidden');
      }

      const tbody = document.getElementById('dashboardTodayBody');
      const rows = data.presentes_detalle || [];
      if (!rows.length) {
        tbody.innerHTML = '<tr><td colspan="5" class="px-4 py-6 text-center text-slate-400">Todavía no ha llegado nadie hoy.</td></tr>';
        return;
      }
      tbody.innerHTML = rows.map((r) => `
        <tr class="hover:bg-[#FAF7F5]">
          <td class="px-4 py-3">
            <p class="font-bold text-slate-900">${escapeHtml(r.nombre_completo)}</p>
            <p class="text-xs text-slate-500">${escapeHtml(r.area_asignada)} • ${escapeHtml(r.ocupacion || 'Servicio Social')}</p>
          </td>
          <td class="px-4 py-3 font-mono text-emerald-700 font-semibold">${escapeHtml(r.hora_entrada)}</td>
          <td class="px-4 py-3 font-mono ${r.hora_salida ? 'text-slate-700' : 'text-gold-700 font-bold'}">
            ${r.hora_salida ? escapeHtml(r.hora_salida) : 'En turno'}
          </td>
          <td class="px-4 py-3 font-bold">${Number(r.horas_sesion || 0).toFixed(2)} h</td>
          <td class="px-4 py-3 text-right whitespace-nowrap space-x-1">
            <a href="/api/admin/prestadores/${r.prestador_id}/excel" class="inline-block px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold">
              Excel
            </a>
            <button data-print-id="${r.prestador_id}" type="button" class="btn-print-sheet px-3 py-1.5 rounded-lg btn-outlined-guinda text-xs font-semibold">
              PDF
            </button>
          </td>
        </tr>
      `).join('');

      tbody.querySelectorAll('.btn-print-sheet').forEach((btn) => {
        btn.addEventListener('click', () => openPrintSheetModal(Number(btn.dataset.printId)));
      });
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  document.getElementById('btnRefreshDashboard').addEventListener('click', loadDashboard);
  document.getElementById('btnGoPendingExits').addEventListener('click', () => {
    document.getElementById('bFechaInicio').value = '';
    document.getElementById('bFechaFin').value = '';
    document.getElementById('bArea').value = '';
    document.getElementById('bOcupacion').value = '';
    document.getElementById('bMatricula').value = '';
    document.getElementById('bSoloAbiertas').checked = true;
    activateTab('bitacora');
  });

  // Buscador rápido en Dashboard
  async function runQuickSearch() {
    const q = document.getElementById('quickSearchName').value.trim();
    const area = document.getElementById('quickSearchArea').value;
    const box = document.getElementById('quickSearchResults');

    if (!q && !area) {
      box.classList.add('hidden');
      box.innerHTML = '';
      return;
    }

    const params = new URLSearchParams();
    if (q) params.set('q', q);
    if (area) params.set('area', area);

    try {
      const list = await apiFetch(`/api/admin/prestadores?${params.toString()}`);
      box.classList.remove('hidden');
      if (!list.length) {
        box.innerHTML = '<p class="p-4 text-xs text-slate-500 text-center">No se encontraron personas con ese nombre o área.</p>';
        return;
      }

      box.innerHTML = list.slice(0, 12).map((p) => {
        const pct = Math.min(100, Number(p.porcentaje_avance || 0));
        return `
          <div class="px-4 py-3 flex flex-wrap items-center justify-between gap-3 bg-white hover:bg-[#FAF7F5]">
            <div class="min-w-0">
              <p class="font-bold text-slate-900 text-sm">${escapeHtml(p.nombre_completo)}</p>
              <p class="text-xs text-slate-500">
                ${escapeHtml(p.ocupacion)} • ${escapeHtml(p.area_asignada)} •
                <strong class="text-brand-800">${Number(p.horas_acumuladas).toFixed(2)} / ${p.horas_meta} h (${pct.toFixed(1)}%)</strong>
                (Restantes: ${Number(p.horas_restantes).toFixed(2)} h)
              </p>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <a href="/api/admin/prestadores/${p.id}/excel" class="px-3.5 py-1.5 rounded-full bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold shadow-sm transition">
                Descargar Excel
              </a>
              <button data-print-id="${p.id}" type="button" class="btn-print-sheet px-3 py-1.5 rounded-full btn-outlined-guinda text-xs font-bold transition">
                Constancia PDF
              </button>
            </div>
          </div>
        `;
      }).join('');

      box.querySelectorAll('.btn-print-sheet').forEach((btn) => {
        btn.addEventListener('click', () => openPrintSheetModal(Number(btn.dataset.printId)));
      });
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  document.getElementById('btnQuickSearchGo').addEventListener('click', runQuickSearch);
  document.getElementById('quickSearchArea').addEventListener('change', runQuickSearch);
  document.getElementById('quickSearchName').addEventListener('input', () => {
    clearTimeout(quickSearchTimer);
    quickSearchTimer = setTimeout(runQuickSearch, 250);
  });

  // ==================== TAB 3: ALTA Y CAPTURA 3 MUESTRAS ====================
  const enrollVideo = document.getElementById('enrollVideo');
  const enrollMjpeg = document.getElementById('enrollMjpeg');
  const enrollCanvas = document.getElementById('enrollCanvas');
  const enrollPlaceholder = document.getElementById('enrollPlaceholder');
  const btnToggleEnrollCam = document.getElementById('btnToggleEnrollCam');
  const btnCaptureSample = document.getElementById('btnCaptureSample');
  const btnResetSamples = document.getElementById('btnResetSamples');
  const enrollStatusText = document.getElementById('enrollStatusText');
  const enrollBadge = document.getElementById('enrollBadge');

  document.getElementById('fOcupacion').addEventListener('change', (e) => {
    const horasInput = document.getElementById('fHorasMeta');
    horasInput.value = e.target.value === 'Prácticas'
      ? (adminConfig.defaultHorasMetaPracticas || 240)
      : (adminConfig.defaultHorasMetaSS || 480);
  });

  function updateSampleUI() {
    enrollBadge.textContent = `${samplesCollected} / 3 fotos`;
    enrollBadge.className = samplesCollected >= 3
      ? 'px-2.5 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-bold'
      : 'px-2.5 py-0.5 rounded-full bg-gold-100 text-gold-800 font-bold';

    if (samplesCollected >= 3) {
      btnCaptureSample.textContent = '3/3 Fotos Listas';
      btnCaptureSample.disabled = true;
    } else if (!enrollCamActive) {
      btnCaptureSample.textContent = 'Encender Cámara para Tomar Fotos';
      btnCaptureSample.disabled = false;
    } else {
      btnCaptureSample.textContent = `Tomar Foto (${samplesCollected}/3)`;
      btnCaptureSample.disabled = false;
    }

    for (let i = 1; i <= 3; i++) {
      const box = document.getElementById(`sampleStep${i}`);
      if (i <= samplesCollected) {
        box.className = 'rounded-xl border border-emerald-400 bg-emerald-50 p-2.5 text-center text-emerald-800';
      } else {
        box.className = 'rounded-xl border border-slate-200 bg-[#FAF7F5] p-2.5 text-center text-slate-600';
      }
    }
  }

  function stopEnrollCamera() {
    enrollCamActive = false;
    if (enrollStream) {
      enrollStream.getTracks().forEach((t) => t.stop());
      enrollStream = null;
    }
    enrollVideo.srcObject = null;
    enrollVideo.classList.add('hidden');
    enrollMjpeg.src = '';
    enrollMjpeg.classList.add('hidden');
    enrollPlaceholder.classList.remove('hidden');
    btnToggleEnrollCam.textContent = 'Encender Cámara';
    updateSampleUI();
  }

  async function startEnrollCamera() {
    stopEnrollCamera();
    if (enrollCameraMode === 'opencv') {
      enrollMjpeg.onload = () => {
        enrollCamActive = true;
        enrollPlaceholder.classList.add('hidden');
        enrollMjpeg.classList.remove('hidden');
        btnToggleEnrollCam.textContent = 'Apagar Cámara';
        updateSampleUI();
      };
      enrollMjpeg.onerror = () => {
        showToast('No se pudo abrir la cámara OpenCV local. Cambiando a cámara web...', 'warning');
        enrollCameraMode = 'browser';
        startEnrollCamera();
      };
      enrollMjpeg.src = `/api/camera/stream?t=${Date.now()}`;
      return;
    }

    try {
      enrollStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
        audio: false
      });
      enrollVideo.srcObject = enrollStream;
      await enrollVideo.play();
      enrollCamActive = true;
      enrollPlaceholder.classList.add('hidden');
      enrollVideo.classList.remove('hidden');
      btnToggleEnrollCam.textContent = 'Apagar Cámara';
      enrollStatusText.textContent = 'Cámara lista. Toma la foto 1 mirando de frente.';
      updateSampleUI();
    } catch (_) {
      showToast('No se pudo encender la cámara. Puedes marcar "Guardar sin foto por ahora".', 'error');
    }
  }

  btnToggleEnrollCam.addEventListener('click', () => {
    if (enrollCamActive) stopEnrollCamera();
    else startEnrollCamera();
  });

  if (enrollPlaceholder) {
    enrollPlaceholder.addEventListener('click', () => {
      if (!enrollCamActive) startEnrollCamera();
    });
    enrollPlaceholder.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        if (!enrollCamActive) startEnrollCamera();
      }
    });
  }

  async function resetEnrollmentSession() {
    if (enrollmentSessionId) {
      await fetch(`/api/admin/prestadores/enroll-session/${enrollmentSessionId}`, { method: 'DELETE' }).catch(() => {});
    }
    enrollmentSessionId = null;
    samplesCollected = 0;
    enrollStatusText.textContent = 'Fotos reiniciadas.';
    updateSampleUI();
  }

  btnResetSamples.addEventListener('click', resetEnrollmentSession);

  btnCaptureSample.addEventListener('click', async () => {
    if (samplesCollected >= 3) return;
    if (!enrollCamActive) {
      await startEnrollCamera();
      return;
    }
    btnCaptureSample.disabled = true;
    enrollStatusText.textContent = 'Analizando foto...';

    try {
      let payload;
      if (enrollCameraMode === 'opencv') {
        payload = { session_id: enrollmentSessionId, frame: null, use_server_camera: true };
      } else {
        const targetW = 480;
        const targetH = Math.round((enrollVideo.videoHeight / enrollVideo.videoWidth) * targetW);
        enrollCanvas.width = targetW;
        enrollCanvas.height = targetH;
        enrollCanvas.getContext('2d').drawImage(enrollVideo, 0, 0, targetW, targetH);
        const frameB64 = enrollCanvas.toDataURL('image/jpeg', 0.88);
        payload = { session_id: enrollmentSessionId, frame: frameB64, use_server_camera: false };
      }

      const data = await apiFetch('/api/admin/prestadores/enroll-sample', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      enrollmentSessionId = data.session_id;
      samplesCollected = data.samples_collected;
      enrollStatusText.textContent = data.message;
      showToast(data.message, 'success');
    } catch (err) {
      enrollStatusText.textContent = err.message;
      showToast(err.message, 'error');
    } finally {
      updateSampleUI();
    }
  });

  const createPrestadorForm = document.getElementById('createPrestadorForm');
  const createFormError = document.getElementById('createFormError');

  createPrestadorForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    createFormError.classList.add('hidden');
    const btn = document.getElementById('btnSavePrestador');
    setButtonLoading(btn, true, 'Guardar Alumno', 'Guardando...');

    try {
      const rawPrevias = document.getElementById('fHorasPrevias').value;
      const body = {
        nombre: document.getElementById('fNombre').value.trim(),
        apellidos: document.getElementById('fApellidos').value.trim(),
        ocupacion: document.getElementById('fOcupacion').value,
        area_asignada: document.getElementById('fArea').value.trim(),
        institucion_educativa: document.getElementById('fInstitucion').value.trim(),
        matricula: document.getElementById('fMatricula').value.trim().toUpperCase() || null,
        horas_meta: Number(document.getElementById('fHorasMeta').value),
        horas_previas: rawPrevias === '' ? 0 : Number(rawPrevias),
        enrollment_session_id: enrollmentSessionId,
        permitir_sin_rostro: document.getElementById('fPermitirSinRostro').checked
      };

      const created = await apiFetch('/api/admin/prestadores', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      });

      showToast(`${created.nombre_completo} registrado correctamente.`, 'success');
      createPrestadorForm.reset();
      document.getElementById('fHorasMeta').value = adminConfig.defaultHorasMetaSS || 480;
      enrollmentSessionId = null;
      samplesCollected = 0;
      enrollStatusText.textContent = '';
      updateSampleUI();
      loadDashboard();
    } catch (err) {
      createFormError.textContent = err.message;
      createFormError.classList.remove('hidden');
    } finally {
      setButtonLoading(btn, false, 'Guardar Alumno');
    }
  });

  document.getElementById('btnResetCreateForm').addEventListener('click', () => {
    createPrestadorForm.reset();
    document.getElementById('fHorasMeta').value = adminConfig.defaultHorasMetaSS || 480;
    createFormError.classList.add('hidden');
    resetEnrollmentSession();
  });

  // ==================== TAB 2: PADRÓN DE PERSONAS ====================
  function getPadronParams() {
    const params = new URLSearchParams();
    const q = document.getElementById('searchPrestador').value.trim();
    const area = document.getElementById('filterPrestadorArea').value;
    const ocup = document.getElementById('filterPrestadorOcupacion').value;
    const soloActivos = document.getElementById('filterSoloActivos').checked;
    const soloPendBio = document.getElementById('filterSoloPendientesBio').checked;
    if (q) params.set('q', q);
    if (area) params.set('area', area);
    if (ocup) params.set('ocupacion', ocup);
    if (soloActivos) params.set('solo_activos', 'true');
    if (soloPendBio) params.set('solo_pendientes_biometria', 'true');
    return params;
  }

  async function loadPrestadores() {
    const params = getPadronParams();
    try {
      const list = await apiFetch(`/api/admin/prestadores?${params.toString()}`);
      cachedPrestadores = list;
      const tbody = document.getElementById('padronBody');
      if (!list.length) {
        tbody.innerHTML = '<tr><td colspan="4" class="px-4 py-6 text-center text-slate-400">No se encontraron alumnos con esa búsqueda.</td></tr>';
        return;
      }

      tbody.innerHTML = list.map((p) => {
        const pct = Math.min(100, Number(p.porcentaje_avance || 0));
        const barColor = pct >= 100 ? 'bg-emerald-600' : 'bg-brand-700';
        const ocupClass = p.ocupacion === 'Prácticas'
          ? 'bg-gold-100 text-gold-800'
          : 'bg-brand-50 text-brand-700';
        const statusTag = p.activo
          ? ''
          : ' <span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-slate-200 text-slate-600">Inactivo</span>';
        const rostroCell = p.tiene_biometria
          ? '<span class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">Registrado</span>'
          : `<button data-face-id="${p.id}" type="button" class="btn-quick-face px-3 py-1.5 rounded-xl btn-outlined-gold text-xs font-bold">Tomar foto</button>`;
        return `
          <tr class="hover:bg-[#FAF7F5]">
            <td class="px-4 py-3.5">
              <p class="font-bold text-slate-900">${escapeHtml(p.nombre_completo)}${statusTag}</p>
              <div class="flex flex-wrap items-center gap-1.5 mt-1 text-xs text-slate-600">
                <span class="px-2 py-0.5 rounded-full text-[11px] font-bold ${ocupClass}">${escapeHtml(p.ocupacion)}</span>
                <span>• ${escapeHtml(p.area_asignada)}</span>
              </div>
            </td>
            <td class="px-4 py-3.5 whitespace-nowrap">
              ${rostroCell}
            </td>
            <td class="px-4 py-3.5">
              <div class="flex justify-between text-xs mb-1">
                <span class="font-bold text-slate-800">${Number(p.horas_acumuladas).toFixed(1)} / ${p.horas_meta} h</span>
                <span class="text-slate-500 font-semibold">${pct.toFixed(0)}%</span>
              </div>
              <div class="w-full h-2.5 bg-slate-200 rounded-full overflow-hidden">
                <div class="h-full ${barColor} rounded-full" style="width:${pct}%"></div>
              </div>
            </td>
            <td class="px-4 py-3.5 text-right whitespace-nowrap space-x-1">
              <a href="/api/admin/prestadores/${p.id}/excel" class="inline-block px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold shadow-sm">
                Excel
              </a>
              <button data-menu-id="${p.id}" type="button" class="btn-row-menu px-3 py-2 rounded-xl btn-outlined-guinda text-xs font-bold">
                Más ▾
              </button>
            </td>
          </tr>
        `;
      }).join('');

      tbody.querySelectorAll('.btn-quick-face').forEach((btn) => {
        btn.addEventListener('click', () => openQuickFaceModal(Number(btn.dataset.faceId)));
      });
      tbody.querySelectorAll('.btn-row-menu').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          const pid = Number(btn.dataset.menuId);
          const item = cachedPrestadores.find((x) => x.id === pid);
          openRowActionMenu(item, btn);
        });
      });
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  document.getElementById('btnFilterPrestadores').addEventListener('click', loadPrestadores);
  document.getElementById('filterPrestadorArea').addEventListener('change', loadPrestadores);
  document.getElementById('filterPrestadorOcupacion').addEventListener('change', loadPrestadores);
  document.getElementById('filterSoloActivos').addEventListener('change', loadPrestadores);
  document.getElementById('filterSoloPendientesBio').addEventListener('change', loadPrestadores);
  document.getElementById('searchPrestador').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') loadPrestadores();
  });
  document.getElementById('btnExportPadronExcel').addEventListener('click', () => {
    const params = getPadronParams();
    params.delete('solo_activos');
    params.delete('solo_pendientes_biometria');
    window.location.href = `/api/admin/reportes/excel?${params.toString()}`;
  });

  // ==================== Modal: Importación Masiva desde Excel ====================
  const importModal = document.getElementById('importExcelModal');
  const importForm = document.getElementById('importExcelForm');
  const importFileInput = document.getElementById('importExcelFile');
  const importErrorBox = document.getElementById('importErrorBox');
  const importResultBox = document.getElementById('importResultBox');
  const importErrorsListWrap = document.getElementById('importErrorsListWrap');
  const importErrorsList = document.getElementById('importErrorsList');
  const importGoPendingWrap = document.getElementById('importGoPendingWrap');

  function openImportModal() {
    importErrorBox.classList.add('hidden');
    importResultBox.classList.add('hidden');
    importErrorsListWrap.classList.add('hidden');
    importGoPendingWrap.classList.add('hidden');
    importForm.reset();
    importModal.classList.remove('hidden');
    importModal.classList.add('flex');
  }

  function closeImportModal() {
    importModal.classList.add('hidden');
    importModal.classList.remove('flex');
  }

  ['btnOpenImportExcel', 'btnOpenImportExcelAlta', 'btnOpenImportExcelHeader'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('click', openImportModal);
  });
  document.getElementById('btnCloseImportModal').addEventListener('click', closeImportModal);
  document.getElementById('btnCancelImport').addEventListener('click', closeImportModal);

  document.getElementById('btnGoPendingBiometry').addEventListener('click', () => {
    closeImportModal();
    document.getElementById('searchPrestador').value = '';
    document.getElementById('filterPrestadorArea').value = '';
    document.getElementById('filterPrestadorOcupacion').value = '';
    document.getElementById('filterSoloPendientesBio').checked = true;
    activateTab('padron');
  });

  importForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    importErrorBox.classList.add('hidden');
    importResultBox.classList.add('hidden');
    importErrorsListWrap.classList.add('hidden');
    importGoPendingWrap.classList.add('hidden');

    const file = importFileInput.files?.[0];
    if (!file) {
      importErrorBox.textContent = 'Selecciona un archivo Excel (.xlsx) antes de subir.';
      importErrorBox.classList.remove('hidden');
      return;
    }

    const btn = document.getElementById('btnSubmitImport');
    setButtonLoading(btn, true, 'Subir lista', 'Subiendo...');

    try {
      const formData = new FormData();
      formData.append('file', file);

      const data = await apiFetch('/api/admin/prestadores/importar-excel', {
        method: 'POST',
        body: formData
      });

      document.getElementById('importResultTitle').textContent = data.message || 'Importación finalizada.';
      document.getElementById('importCountCreados').textContent = data.creados ?? 0;
      document.getElementById('importCountActualizados').textContent = data.actualizados ?? 0;
      const errs = data.errores || [];
      document.getElementById('importCountErrores').textContent = errs.length;

      if (errs.length) {
        importErrorsList.innerHTML = errs
          .map((er) => `<li><strong>Fila ${escapeHtml(er.fila)}:</strong> ${escapeHtml(er.motivo)}</li>`)
          .join('');
        importErrorsListWrap.classList.remove('hidden');
      }
      if ((data.creados ?? 0) > 0) {
        importGoPendingWrap.classList.remove('hidden');
      }
      importResultBox.classList.remove('hidden');
      showToast(data.message || 'Padrón importado correctamente.', errs.length ? 'warning' : 'success');
      loadPrestadores();
      loadDashboard();
    } catch (err) {
      importErrorBox.textContent = err.message;
      importErrorBox.classList.remove('hidden');
    } finally {
      setButtonLoading(btn, false, 'Subir lista');
    }
  });

  // ==================== Modal: Captura Rápida de Rostro (3 muestras) ====================
  const quickFaceModal = document.getElementById('quickFaceModal');
  const qfVideo = document.getElementById('qfVideo');
  const qfMjpeg = document.getElementById('qfMjpeg');
  const qfCanvas = document.getElementById('qfCanvas');
  const qfCamPlaceholder = document.getElementById('qfCamPlaceholder');
  const qfPlaceholderText = document.getElementById('qfPlaceholderText');
  const qfStatusText = document.getElementById('qfStatusText');
  const qfErrorBox = document.getElementById('qfErrorBox');
  const btnQfCapture = document.getElementById('btnQfCapture');
  const btnQfReset = document.getElementById('btnQfReset');
  const btnSaveQuickFace = document.getElementById('btnSaveQuickFace');

  function updateQuickFaceUI() {
    btnQfCapture.textContent = qfSamplesCollected >= 3
      ? '3/3 Fotos Listas'
      : `Tomar Foto (${qfSamplesCollected}/3)`;
    btnQfCapture.disabled = !qfCamActive || qfSamplesCollected >= 3;
    btnSaveQuickFace.disabled = qfSamplesCollected < 3;

    for (let i = 1; i <= 3; i++) {
      const box = document.getElementById(`qfStep${i}`);
      if (i <= qfSamplesCollected) {
        box.className = 'rounded-xl border border-emerald-400 bg-emerald-50 p-2 text-center text-emerald-800';
      } else {
        box.className = 'rounded-xl border border-slate-200 bg-[#FAF7F5] p-2 text-center text-slate-600';
      }
    }
  }

  function stopQuickFaceCamera() {
    qfCamActive = false;
    if (qfStream) {
      qfStream.getTracks().forEach((t) => t.stop());
      qfStream = null;
    }
    qfVideo.srcObject = null;
    qfVideo.classList.add('hidden');
    qfMjpeg.src = '';
    qfMjpeg.classList.add('hidden');
    qfCamPlaceholder.classList.remove('hidden');
    updateQuickFaceUI();
  }

  async function startQuickFaceCamera() {
    stopQuickFaceCamera();
    qfPlaceholderText.textContent = 'Encendiendo cámara...';

    if (enrollCameraMode === 'opencv') {
      qfMjpeg.onload = () => {
        qfCamActive = true;
        qfCamPlaceholder.classList.add('hidden');
        qfMjpeg.classList.remove('hidden');
        qfStatusText.textContent = 'Cámara lista. Toma 3 fotos rápidas (frente, izq. y der.).';
        updateQuickFaceUI();
      };
      qfMjpeg.onerror = () => {
        enrollCameraMode = 'browser';
        startQuickFaceCamera();
      };
      qfMjpeg.src = `/api/camera/stream?t=${Date.now()}`;
      return;
    }

    try {
      qfStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
        audio: false
      });
      qfVideo.srcObject = qfStream;
      await qfVideo.play();
      qfCamActive = true;
      qfCamPlaceholder.classList.add('hidden');
      qfVideo.classList.remove('hidden');
      qfStatusText.textContent = 'Cámara lista. Toma 3 fotos rápidas (frente, izq. y der.).';
      updateQuickFaceUI();
    } catch (_) {
      qfPlaceholderText.textContent = 'No se pudo acceder a la cámara web. Verifica permisos.';
      showToast('No se pudo encender la cámara web.', 'error');
    }
  }

  function openQuickFaceModal(prestadorId) {
    const p = cachedPrestadores.find((item) => item.id === prestadorId);
    if (!p) return;

    qfEnrollmentSessionId = null;
    qfSamplesCollected = 0;
    qfErrorBox.classList.add('hidden');
    qfStatusText.textContent = '';
    document.getElementById('qfPrestadorId').value = p.id;
    document.getElementById('qfPrestadorName').textContent = p.nombre_completo;
    document.getElementById('qfPrestadorMeta').textContent =
      `${p.matricula} • ${p.area_asignada} • Horas intactas: ${Number(p.horas_acumuladas).toFixed(2)} / ${p.horas_meta} h`;

    quickFaceModal.classList.remove('hidden');
    quickFaceModal.classList.add('flex');
    updateQuickFaceUI();
    startQuickFaceCamera();
  }

  function closeQuickFaceModal(clearSession = true) {
    stopQuickFaceCamera();
    if (clearSession && qfEnrollmentSessionId) {
      fetch(`/api/admin/prestadores/enroll-session/${qfEnrollmentSessionId}`, { method: 'DELETE' }).catch(() => {});
    }
    qfEnrollmentSessionId = null;
    qfSamplesCollected = 0;
    quickFaceModal.classList.add('hidden');
    quickFaceModal.classList.remove('flex');
  }

  document.getElementById('btnCloseQuickFace').addEventListener('click', () => closeQuickFaceModal(true));
  document.getElementById('btnCancelQuickFace').addEventListener('click', () => closeQuickFaceModal(true));

  btnQfReset.addEventListener('click', async () => {
    if (qfEnrollmentSessionId) {
      await fetch(`/api/admin/prestadores/enroll-session/${qfEnrollmentSessionId}`, { method: 'DELETE' }).catch(() => {});
    }
    qfEnrollmentSessionId = null;
    qfSamplesCollected = 0;
    qfErrorBox.classList.add('hidden');
    qfStatusText.textContent = 'Fotos reiniciadas. Toma las 3 fotos nuevamente.';
    updateQuickFaceUI();
  });

  btnQfCapture.addEventListener('click', async () => {
    if (!qfCamActive || qfSamplesCollected >= 3) return;
    qfErrorBox.classList.add('hidden');
    btnQfCapture.disabled = true;
    qfStatusText.textContent = 'Analizando foto...';
    try {
      let payload;
      if (enrollCameraMode === 'opencv') {
        payload = { session_id: qfEnrollmentSessionId, frame: null, use_server_camera: true };
      } else {
        const targetW = 480;
        const targetH = Math.round((qfVideo.videoHeight / qfVideo.videoWidth) * targetW);
        qfCanvas.width = targetW;
        qfCanvas.height = targetH;
        qfCanvas.getContext('2d').drawImage(qfVideo, 0, 0, targetW, targetH);
        payload = {
          session_id: qfEnrollmentSessionId,
          frame: qfCanvas.toDataURL('image/jpeg', 0.88),
          use_server_camera: false
        };
      }
      const data = await apiFetch('/api/admin/prestadores/enroll-sample', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      qfEnrollmentSessionId = data.session_id;
      qfSamplesCollected = data.samples_collected;
      qfStatusText.textContent = data.message;
    } catch (err) {
      qfErrorBox.textContent = err.message;
      qfErrorBox.classList.remove('hidden');
      qfStatusText.textContent = '';
    } finally {
      updateQuickFaceUI();
    }
  });

  btnSaveQuickFace.addEventListener('click', async () => {
    if (!qfEnrollmentSessionId || qfSamplesCollected < 3) return;
    qfErrorBox.classList.add('hidden');
    setButtonLoading(btnSaveQuickFace, true, 'Guardar Foto', 'Guardando...');
    const pid = document.getElementById('qfPrestadorId').value;
    try {
      const updated = await apiFetch(`/api/admin/prestadores/${pid}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enrollment_session_id: qfEnrollmentSessionId })
      });
      closeQuickFaceModal(false);
      showToast(`Foto guardada para ${updated.nombre_completo}.`, 'success');
      loadPrestadores();
      loadDashboard();
    } catch (err) {
      qfErrorBox.textContent = err.message;
      qfErrorBox.classList.remove('hidden');
    } finally {
      setButtonLoading(btnSaveQuickFace, false, 'Guardar Foto');
      updateQuickFaceUI();
    }
  });

  // ==================== Modal Editar Persona (+ Re-enrolamiento Facial) ====================
  const editModal = document.getElementById('editPrestadorModal');
  const editError = document.getElementById('editError');
  const editCamPanel = document.getElementById('editCamPanel');
  const editVideo = document.getElementById('editVideo');
  const editMjpeg = document.getElementById('editMjpeg');
  const editCanvas = document.getElementById('editCanvas');
  const btnToggleEditCam = document.getElementById('btnToggleEditCam');
  const btnEditCaptureSample = document.getElementById('btnEditCaptureSample');
  const btnEditResetSamples = document.getElementById('btnEditResetSamples');
  const editEnrollMsg = document.getElementById('editEnrollMsg');
  const eBioStatus = document.getElementById('eBioStatus');

  function updateEditSampleUI() {
    btnEditCaptureSample.textContent = editSamplesCollected >= 3
      ? '3/3 Fotos Listas'
      : `Tomar Foto (${editSamplesCollected}/3)`;
    btnEditCaptureSample.disabled = !editCamActive || editSamplesCollected >= 3;
    if (editSamplesCollected >= 3) {
      eBioStatus.textContent = 'Nueva foto lista (3/3). Presiona Guardar Cambios.';
      eBioStatus.className = 'text-[11px] font-bold text-emerald-700';
    }
  }

  function stopEditCamera() {
    editCamActive = false;
    if (editStream) {
      editStream.getTracks().forEach((t) => t.stop());
      editStream = null;
    }
    editVideo.srcObject = null;
    editVideo.classList.add('hidden');
    editMjpeg.src = '';
    editMjpeg.classList.add('hidden');
    editCamPanel.classList.add('hidden');
    btnToggleEditCam.textContent = 'Tomar / Cambiar Foto';
    updateEditSampleUI();
  }

  async function startEditCamera() {
    stopEditCamera();
    editCamPanel.classList.remove('hidden');
    btnToggleEditCam.textContent = 'Cerrar Cámara';

    if (enrollCameraMode === 'opencv') {
      editMjpeg.onload = () => {
        editCamActive = true;
        editMjpeg.classList.remove('hidden');
        updateEditSampleUI();
      };
      editMjpeg.onerror = () => {
        showToast('Error con OpenCV, cambiando a cámara web...', 'warning');
        enrollCameraMode = 'browser';
        startEditCamera();
      };
      editMjpeg.src = `/api/camera/stream?t=${Date.now()}`;
      return;
    }

    try {
      editStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
        audio: false
      });
      editVideo.srcObject = editStream;
      await editVideo.play();
      editCamActive = true;
      editVideo.classList.remove('hidden');
      editEnrollMsg.textContent = 'Cámara activa. Toma 3 muestras (frente, leve izq., leve der.).';
      updateEditSampleUI();
    } catch (_) {
      stopEditCamera();
      showToast('No se pudo abrir la cámara web.', 'error');
    }
  }

  btnToggleEditCam.addEventListener('click', () => {
    if (editCamActive) stopEditCamera();
    else startEditCamera();
  });

  btnEditResetSamples.addEventListener('click', async () => {
    if (editEnrollmentSessionId) {
      await fetch(`/api/admin/prestadores/enroll-session/${editEnrollmentSessionId}`, { method: 'DELETE' }).catch(() => {});
    }
    editEnrollmentSessionId = null;
    editSamplesCollected = 0;
    editEnrollMsg.textContent = 'Muestras reiniciadas.';
    eBioStatus.textContent = 'Sin cambios en rostro';
    eBioStatus.className = 'text-[11px] text-slate-500';
    updateEditSampleUI();
  });

  btnEditCaptureSample.addEventListener('click', async () => {
    if (!editCamActive || editSamplesCollected >= 3) return;
    btnEditCaptureSample.disabled = true;
    editEnrollMsg.textContent = 'Procesando muestra facial...';
    try {
      let payload;
      if (enrollCameraMode === 'opencv') {
        payload = { session_id: editEnrollmentSessionId, frame: null, use_server_camera: true };
      } else {
        const targetW = 480;
        const targetH = Math.round((editVideo.videoHeight / editVideo.videoWidth) * targetW);
        editCanvas.width = targetW;
        editCanvas.height = targetH;
        editCanvas.getContext('2d').drawImage(editVideo, 0, 0, targetW, targetH);
        payload = {
          session_id: editEnrollmentSessionId,
          frame: editCanvas.toDataURL('image/jpeg', 0.88),
          use_server_camera: false
        };
      }
      const data = await apiFetch('/api/admin/prestadores/enroll-sample', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      editEnrollmentSessionId = data.session_id;
      editSamplesCollected = data.samples_collected;
      editEnrollMsg.textContent = data.message;
      showToast(data.message, 'success');
    } catch (err) {
      editEnrollMsg.textContent = err.message;
      showToast(err.message, 'error');
    } finally {
      updateEditSampleUI();
    }
  });

  function openEditModal(id) {
    const p = cachedPrestadores.find((item) => item.id === id);
    if (!p) return;
    stopEditCamera();
    editEnrollmentSessionId = null;
    editSamplesCollected = 0;
    editEnrollMsg.textContent = '';

    editError.classList.add('hidden');
    document.getElementById('eId').value = p.id;
    document.getElementById('eNombre').value = p.nombre || p.nombre_completo;
    document.getElementById('eApellidos').value = p.apellidos || '';
    document.getElementById('eOcupacion').value = p.ocupacion || 'Servicio Social';
    document.getElementById('eInstitucion').value = p.institucion_educativa || '';
    document.getElementById('eArea').value = p.area_asignada;
    document.getElementById('eHorasMeta').value = p.horas_meta;
    document.getElementById('eHorasPrevias').value = Number(p.horas_previas || 0);
    document.getElementById('eActivo').checked = p.activo;
    eBioStatus.textContent = p.tiene_biometria
      ? 'Ya tiene foto de rostro (puedes cambiarla si deseas).'
      : 'Aún no tiene foto de rostro.';
    eBioStatus.className = 'text-[11px] text-slate-500';

    editModal.classList.remove('hidden');
    editModal.classList.add('flex');
  }

  function closeEditModal(clearSession = true) {
    stopEditCamera();
    if (clearSession && editEnrollmentSessionId) {
      fetch(`/api/admin/prestadores/enroll-session/${editEnrollmentSessionId}`, { method: 'DELETE' }).catch(() => {});
    }
    editEnrollmentSessionId = null;
    editSamplesCollected = 0;
    editModal.classList.add('hidden');
    editModal.classList.remove('flex');
  }

  document.getElementById('btnCloseEditModal').addEventListener('click', () => closeEditModal(true));
  document.getElementById('btnCancelEdit').addEventListener('click', () => closeEditModal(true));

  document.getElementById('editPrestadorForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    editError.classList.add('hidden');
    const btn = document.getElementById('btnSubmitEdit');
    setButtonLoading(btn, true, 'Guardar Cambios');

    const id = document.getElementById('eId').value;
    const rawEditPrevias = document.getElementById('eHorasPrevias').value;
    const payload = {
      nombre: document.getElementById('eNombre').value.trim(),
      apellidos: document.getElementById('eApellidos').value.trim(),
      ocupacion: document.getElementById('eOcupacion').value,
      institucion_educativa: document.getElementById('eInstitucion').value.trim(),
      area_asignada: document.getElementById('eArea').value.trim(),
      horas_meta: Number(document.getElementById('eHorasMeta').value),
      horas_previas: rawEditPrevias === '' ? 0 : Number(rawEditPrevias),
      activo: document.getElementById('eActivo').checked
    };
    if (editEnrollmentSessionId && editSamplesCollected >= 3) {
      payload.enrollment_session_id = editEnrollmentSessionId;
    }

    try {
      await apiFetch(`/api/admin/prestadores/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      closeEditModal(false);
      showToast('Datos actualizados correctamente.', 'success');
      loadPrestadores();
      loadDashboard();
    } catch (err) {
      editError.textContent = err.message;
      editError.classList.remove('hidden');
    } finally {
      setButtonLoading(btn, false, 'Guardar Cambios');
    }
  });

  async function togglePrestadorActivo(id, currentlyActive) {
    try {
      await apiFetch(`/api/admin/prestadores/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ activo: !currentlyActive })
      });
      showToast(currentlyActive ? 'Registro desactivado.' : 'Registro reactivado.', 'success');
      loadPrestadores();
      loadDashboard();
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  async function deletePrestadorPermanent(id, nombre) {
    const paso1 = window.confirm(
      `¿Seguro que deseas ELIMINAR PERMANENTEMENTE a "${nombre}"?\n\nEsto borrará su perfil biométrico y TODAS sus asistencias registradas. (Si solo ya terminó su servicio, mejor usa "Desactivar".)`
    );
    if (!paso1) return;
    const paso2 = window.confirm(
      `Confirmación final: ¿Eliminar definitivamente a "${nombre}"? Esta acción no se puede deshacer.`
    );
    if (!paso2) return;

    try {
      await apiFetch(`/api/admin/prestadores/${id}?hard=true`, { method: 'DELETE' });
      showToast(`Registro "${nombre}" eliminado definitivamente.`, 'success');
      loadPrestadores();
      loadDashboard();
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // ==================== TAB 4: BITÁCORA Y REPORTES EXCEL ====================
  function getBitacoraParams() {
    const params = new URLSearchParams();
    const fi = document.getElementById('bFechaInicio').value;
    const ff = document.getElementById('bFechaFin').value;
    const area = document.getElementById('bArea').value;
    const ocup = document.getElementById('bOcupacion').value;
    const mat = document.getElementById('bMatricula').value.trim();
    const abiertas = document.getElementById('bSoloAbiertas').checked;
    if (fi) params.set('fecha_inicio', fi);
    if (ff) params.set('fecha_fin', ff);
    if (area) params.set('area', area);
    if (ocup) params.set('ocupacion', ocup);
    if (mat) params.set('q', mat);
    if (abiertas) params.set('solo_abiertas', 'true');
    return params;
  }

  function renderBitacoraRow(a) {
    const entrada = formatTime(a.hora_entrada).slice(0, 5);
    const salida = a.hora_salida ? formatTime(a.hora_salida).slice(0, 5) : null;
    return `
      <tr class="hover:bg-[#FAF7F5]">
        <td class="px-4 py-3 whitespace-nowrap">
          <p class="font-bold text-slate-800 text-xs">${escapeHtml(a.dia_semana || '')}</p>
          <p class="font-mono text-xs text-slate-500">${escapeHtml(a.fecha)}</p>
        </td>
        <td class="px-4 py-3">
          <p class="font-bold text-slate-900">${escapeHtml(a.nombre_completo)}</p>
          <p class="text-xs text-slate-500">${escapeHtml(a.area_asignada)} • ${escapeHtml(a.ocupacion || '')}</p>
        </td>
        <td class="px-4 py-3 whitespace-nowrap text-xs">
          <span class="font-mono text-emerald-700 font-bold">${entrada}</span>
          <span class="text-slate-400"> → </span>
          ${salida
            ? `<span class="font-mono text-slate-700 font-semibold">${salida}</span>`
            : '<span class="px-2 py-0.5 rounded-full bg-gold-100 text-gold-800 font-bold">Sin salida</span>'}
        </td>
        <td class="px-4 py-3 whitespace-nowrap">
          <p class="font-bold text-slate-900">${Number(a.horas_sesion || 0).toFixed(2)} h</p>
          <p class="text-[11px] text-slate-500">Total: ${Number(a.horas_acumuladas_prestador).toFixed(1)}/${a.horas_meta_prestador} h</p>
        </td>
        <td class="px-4 py-3 text-right whitespace-nowrap space-x-1">
          <button
            data-id="${a.id}"
            data-nombre="${escapeHtml(a.nombre_completo)}"
            data-entrada="${escapeHtml(a.hora_entrada)}"
            data-salida="${escapeHtml(a.hora_salida || '')}"
            data-obs="${escapeHtml(a.observaciones || '')}"
            class="btn-fix-asistencia px-3 py-1.5 rounded-xl ${a.hora_salida ? 'btn-outlined-guinda' : 'btn-outlined-gold'} text-xs font-bold">
            ${a.hora_salida ? 'Corregir' : 'Poner salida'}
          </button>
          <button data-del-id="${a.id}" data-nombre="${escapeHtml(a.nombre_completo)}" class="btn-del-asistencia px-2.5 py-1.5 rounded-xl bg-rose-50 hover:bg-rose-100 text-rose-700 text-xs font-semibold">
            Borrar
          </button>
        </td>
      </tr>
    `;
  }

  function bindBitacoraRowEvents() {
    document.querySelectorAll('.btn-fix-asistencia').forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', () => openFixModal(btn.dataset));
    });
    document.querySelectorAll('.btn-del-asistencia').forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', () => deleteAsistencia(Number(btn.dataset.delId), btn.dataset.nombre));
    });
  }

  async function loadBitacora(reset = true) {
    if (reset) bitacoraOffset = 0;
    const params = getBitacoraParams();
    params.set('limit', String(BITACORA_PAGE_SIZE));
    params.set('offset', String(bitacoraOffset));

    try {
      const list = await apiFetch(`/api/admin/asistencias?${params.toString()}`);
      const tbody = document.getElementById('bitacoraBody');
      const loadMoreWrap = document.getElementById('bitacoraLoadMoreWrap');

      if (reset) {
        if (!list.length) {
          tbody.innerHTML = '<tr><td colspan="5" class="px-4 py-6 text-center text-slate-400">No hay asistencias para mostrar.</td></tr>';
          loadMoreWrap.classList.add('hidden');
          return;
        }
        tbody.innerHTML = list.map(renderBitacoraRow).join('');
      } else {
        tbody.insertAdjacentHTML('beforeend', list.map(renderBitacoraRow).join(''));
      }

      bitacoraOffset += list.length;
      loadMoreWrap.classList.toggle('hidden', list.length < BITACORA_PAGE_SIZE);
      bindBitacoraRowEvents();
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  async function deleteAsistencia(id, nombre) {
    if (!window.confirm(`¿Eliminar este registro de asistencia de ${nombre}?`)) return;
    try {
      await apiFetch(`/api/admin/asistencias/${id}`, { method: 'DELETE' });
      showToast('Registro de asistencia eliminado.', 'success');
      loadBitacora(true);
      loadDashboard();
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  document.getElementById('btnFilterBitacora').addEventListener('click', () => loadBitacora(true));
  document.getElementById('bSoloAbiertas').addEventListener('change', () => loadBitacora(true));
  document.getElementById('bMatricula').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') loadBitacora(true);
  });
  document.getElementById('btnLoadMoreBitacora').addEventListener('click', () => loadBitacora(false));
  document.getElementById('btnClearBitacora').addEventListener('click', () => {
    document.getElementById('bFechaInicio').value = '';
    document.getElementById('bFechaFin').value = '';
    document.getElementById('bArea').value = '';
    document.getElementById('bOcupacion').value = '';
    document.getElementById('bMatricula').value = '';
    document.getElementById('bSoloAbiertas').checked = false;
    loadBitacora(true);
  });

  document.getElementById('btnExportExcel').addEventListener('click', () => {
    const params = getBitacoraParams();
    params.delete('solo_abiertas');
    window.location.href = `/api/admin/reportes/excel?${params.toString()}`;
  });

  // Modal Agregar Asistencia Manual
  const manualModal = document.getElementById('manualAsistenciaModal');
  const manualError = document.getElementById('manualError');

  async function openManualAsistenciaModal() {
    manualError.classList.add('hidden');
    try {
      const list = await apiFetch('/api/admin/prestadores?solo_activos=true');
      const sel = document.getElementById('mPrestadorId');
      if (!list.length) {
        showToast('Primero registra al menos una persona activa.', 'warning');
        return;
      }
      sel.innerHTML = list.map((p) =>
        `<option value="${p.id}">${escapeHtml(p.nombre_completo)} — ${escapeHtml(p.area_asignada)} (${escapeHtml(p.ocupacion)})</option>`
      ).join('');

      const now = new Date();
      const pad = (n) => String(n).padStart(2, '0');
      const dayStr = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
      document.getElementById('mHoraEntrada').value = `${dayStr}T09:00`;
      document.getElementById('mHoraSalida').value = `${dayStr}T13:00`;
      document.getElementById('mObservaciones').value = '';

      manualModal.classList.remove('hidden');
      manualModal.classList.add('flex');
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  function closeManualModal() {
    manualModal.classList.add('hidden');
    manualModal.classList.remove('flex');
  }

  document.getElementById('btnOpenManualAsistencia').addEventListener('click', openManualAsistenciaModal);
  document.getElementById('btnCloseManualModal').addEventListener('click', closeManualModal);
  document.getElementById('btnCancelManual').addEventListener('click', closeManualModal);

  document.getElementById('manualAsistenciaForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    manualError.classList.add('hidden');
    const btn = document.getElementById('btnSubmitManual');
    setButtonLoading(btn, true, 'Guardar Asistencia');

    const salidaVal = document.getElementById('mHoraSalida').value;
    const payload = {
      prestador_id: Number(document.getElementById('mPrestadorId').value),
      hora_entrada: document.getElementById('mHoraEntrada').value,
      hora_salida: salidaVal ? salidaVal : null,
      observaciones: document.getElementById('mObservaciones').value.trim() || null
    };
    try {
      await apiFetch('/api/admin/asistencias', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      closeManualModal();
      showToast('Asistencia manual registrada correctamente.', 'success');
      loadBitacora(true);
      loadDashboard();
    } catch (err) {
      manualError.textContent = err.message;
      manualError.classList.remove('hidden');
    } finally {
      setButtonLoading(btn, false, 'Guardar Asistencia');
    }
  });

  // Modal Corregir Asistencia
  const fixModal = document.getElementById('fixModal');
  const fixError = document.getElementById('fixError');

  function openFixModal(ds) {
    fixError.classList.add('hidden');
    document.getElementById('fixAsistenciaId').value = ds.id;
    document.getElementById('fixModalSubtitle').textContent = `Alumno: ${ds.nombre}`;
    document.getElementById('fixHoraEntrada').value = toDatetimeLocalValue(ds.entrada);
    document.getElementById('fixHoraSalida').value = toDatetimeLocalValue(ds.salida || new Date().toISOString());
    document.getElementById('fixObservaciones').value = ds.obs || '';
    fixModal.classList.remove('hidden');
    fixModal.classList.add('flex');
  }

  function closeFixModal() {
    fixModal.classList.add('hidden');
    fixModal.classList.remove('flex');
  }

  document.getElementById('btnCloseFixModal').addEventListener('click', closeFixModal);
  document.getElementById('btnCancelFix').addEventListener('click', closeFixModal);

  const btnFixPlus4h = document.getElementById('btnFixPlus4h');
  if (btnFixPlus4h) {
    btnFixPlus4h.addEventListener('click', () => {
      const entradaVal = document.getElementById('fixHoraEntrada').value;
      if (!entradaVal) return;
      const d = new Date(entradaVal);
      if (Number.isNaN(d.getTime())) return;
      d.setHours(d.getHours() + 4);
      document.getElementById('fixHoraSalida').value = toDatetimeLocalValue(d.toISOString());
    });
  }

  const btnFixNow = document.getElementById('btnFixNow');
  if (btnFixNow) {
    btnFixNow.addEventListener('click', () => {
      document.getElementById('fixHoraSalida').value = toDatetimeLocalValue(new Date().toISOString());
    });
  }

  document.getElementById('fixForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    fixError.classList.add('hidden');
    const btn = document.getElementById('btnSubmitFix');
    setButtonLoading(btn, true, 'Guardar Corrección');

    const id = document.getElementById('fixAsistenciaId').value;
    const payload = {
      hora_entrada: document.getElementById('fixHoraEntrada').value,
      hora_salida: document.getElementById('fixHoraSalida').value,
      observaciones: document.getElementById('fixObservaciones').value.trim()
    };

    try {
      await apiFetch(`/api/admin/asistencias/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      closeFixModal();
      showToast('Asistencia corregida y horas recalculadas.', 'success');
      loadBitacora(true);
      loadDashboard();
    } catch (err) {
      fixError.textContent = err.message;
      fixError.classList.remove('hidden');
    } finally {
      setButtonLoading(btn, false, 'Guardar Corrección');
    }
  });

  // ==================== Contraseña y Logout (solo si ADMIN_AUTH_ENABLED=true) ====================
  const passwordModal = document.getElementById('passwordModal');
  const btnOpenPasswordModal = document.getElementById('btnOpenPasswordModal');
  const btnLogout = document.getElementById('btnLogout');

  if (btnOpenPasswordModal && passwordModal) {
    const passwordError = document.getElementById('passwordError');
    btnOpenPasswordModal.addEventListener('click', () => {
      passwordError.classList.add('hidden');
      document.getElementById('passwordForm').reset();
      passwordModal.classList.remove('hidden');
      passwordModal.classList.add('flex');
    });
    const closePasswordModal = () => {
      passwordModal.classList.add('hidden');
      passwordModal.classList.remove('flex');
    };
    document.getElementById('btnClosePasswordModal').addEventListener('click', closePasswordModal);
    document.getElementById('btnCancelPassword').addEventListener('click', closePasswordModal);
    document.getElementById('passwordForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      passwordError.classList.add('hidden');
      try {
        await apiFetch('/api/auth/change-password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            current_password: document.getElementById('pCurrent').value,
            new_password: document.getElementById('pNew').value
          })
        });
        closePasswordModal();
        showToast('Contraseña actualizada correctamente.', 'success');
      } catch (err) {
        passwordError.textContent = err.message;
        passwordError.classList.remove('hidden');
      }
    });
  }

  if (btnLogout) {
    btnLogout.addEventListener('click', async () => {
      stopEnrollCamera();
      stopEditCamera();
      await fetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
      window.location.href = '/admin/login';
    });
  }

  // Cerrar modales con Escape o clic fuera
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeAllMenus();
      if (!importModal.classList.contains('hidden')) closeImportModal();
      if (!quickFaceModal.classList.contains('hidden')) closeQuickFaceModal(true);
      if (!editModal.classList.contains('hidden')) closeEditModal(true);
      if (!fixModal.classList.contains('hidden')) closeFixModal();
      if (!manualModal.classList.contains('hidden')) closeManualModal();
      if (!printSheetModal.classList.contains('hidden')) closePrintSheetModal();
      if (passwordModal && !passwordModal.classList.contains('hidden')) {
        passwordModal.classList.add('hidden');
        passwordModal.classList.remove('flex');
      }
    }
  });
  [
    [importModal, closeImportModal],
    [quickFaceModal, () => closeQuickFaceModal(true)],
    [editModal, () => closeEditModal(true)],
    [fixModal, closeFixModal],
    [manualModal, closeManualModal],
    [printSheetModal, closePrintSheetModal]
  ].forEach(([el, fn]) => {
    el.addEventListener('click', (e) => {
      if (e.target === el) fn();
    });
  });

  window.addEventListener('beforeunload', () => {
    stopEnrollCamera();
    stopEditCamera();
    stopQuickFaceCamera();
  });

  updateSampleUI();
  loadDashboard();
})();
