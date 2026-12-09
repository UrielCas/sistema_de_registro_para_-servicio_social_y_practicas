(() => {
  'use strict';

  const config = window.KIOSK_CONFIG || {
    cameraMode: 'browser',
    livenessEnabled: true,
    cooldownMinutes: 5,
    onlyWeekdays: true,
    esDiaHabilHoy: true,
    defaultHorasMetaSS: 480,
    defaultHorasMetaPracticas: 240
  };

  let activeCameraMode = config.cameraMode || 'browser';
  let mediaStream = null;
  let cameraReady = false;
  let isScanning = false;
  let autoScanTimer = null;
  let pauseAutoUntil = 0;
  let prevMotionData = null;
  let lastOpencvAutoScan = 0;

  let pendingEnrollmentSessionId = null;
  let nameSearchDebounce = null;

  // Elementos del DOM
  const clockEl = document.getElementById('kioskClock');
  const dateEl = document.getElementById('kioskDate');
  const videoEl = document.getElementById('kioskVideo');
  const mjpegEl = document.getElementById('kioskMjpeg');
  const faceMeshCanvas = document.getElementById('faceMeshCanvas');
  const canvasEl = document.getElementById('captureCanvas');
  const motionCanvasEl = document.getElementById('motionCanvas');
  const placeholderEl = document.getElementById('cameraPlaceholder');
  const placeholderTextEl = document.getElementById('cameraPlaceholderText');
  const faceGuideOverlay = document.getElementById('faceGuideOverlay');
  const guideEllipseEl = document.getElementById('guideEllipse');
  const scanBarEl = document.getElementById('scanBar');
  const scanningBadge = document.getElementById('scanningBadge');
  const scanStatusPill = document.getElementById('scanStatusPill');
  const cameraModePill = document.getElementById('cameraModePill');
  const engineStatusBadge = document.getElementById('engineStatusBadge');

  const btnStartRegister = document.getElementById('btnStartRegister');
  const btnScanNow = document.getElementById('btnScanNow');
  const btnCloseCamera = document.getElementById('btnCloseCamera');
  const btnToggleCameraMode = document.getElementById('btnToggleCameraMode');
  const chkAutoScan = document.getElementById('chkAutoScan');
  const chkVoiceEnabled = document.getElementById('chkVoiceEnabled');
  const btnFullscreen = document.getElementById('btnFullscreen');
  const btnKioskSettings = document.getElementById('btnKioskSettings');
  const kioskSettingsMenu = document.getElementById('kioskSettingsMenu');

  const resultCard = document.getElementById('resultCard');
  const resultIcon = document.getElementById('resultIcon');
  const resultTitle = document.getElementById('resultTitle');
  const resultSubtitle = document.getElementById('resultSubtitle');
  const resultMetaBadge = document.getElementById('resultMetaBadge');
  const resultMethodBadge = document.getElementById('resultMethodBadge');
  const resultProgressWrap = document.getElementById('resultProgressWrap');
  const resultHoursText = document.getElementById('resultHoursText');
  const resultPctText = document.getElementById('resultPctText');
  const resultProgressBar = document.getElementById('resultProgressBar');

  const recentListEl = document.getElementById('recentList');
  const btnRefreshRecent = document.getElementById('btnRefreshRecent');

  // Modal 1: Alta Automática de Persona Nueva
  const quickRegisterModal = document.getElementById('quickRegisterModal');
  const qrFaceBadge = document.getElementById('qrFaceBadge');
  const qrSubtitle = document.getElementById('qrSubtitle');
  const quickRegisterForm = document.getElementById('quickRegisterForm');
  const qrNombre = document.getElementById('qrNombre');
  const qrApellidos = document.getElementById('qrApellidos');
  const qrArea = document.getElementById('qrArea');
  const qrInstitucion = document.getElementById('qrInstitucion');
  const qrHorasMeta = document.getElementById('qrHorasMeta');
  const qrHorasPrevias = document.getElementById('qrHorasPrevias');
  const qrErrorBox = document.getElementById('qrErrorBox');
  const btnSubmitQuickRegister = document.getElementById('btnSubmitQuickRegister');
  const btnCloseQuickRegister = document.getElementById('btnCloseQuickRegister');
  const btnCancelQuickRegister = document.getElementById('btnCancelQuickRegister');

  // Modal 2: Registrar con Nombre (Respaldo)
  const nameModal = document.getElementById('nameModal');
  const btnOpenNameModal = document.getElementById('btnOpenNameModal');
  const btnCloseNameModal = document.getElementById('btnCloseNameModal');
  const btnCancelNameModal = document.getElementById('btnCancelNameModal');
  const nameSearchInput = document.getElementById('nameSearchInput');
  const nameAreaFilter = document.getElementById('nameAreaFilter');
  const nameResultsList = document.getElementById('nameResultsList');
  const nameErrorBox = document.getElementById('nameErrorBox');
  const btnNewPersonNoCamera = document.getElementById('btnNewPersonNoCamera');

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function isAnyModalOpen() {
    return (
      !quickRegisterModal.classList.contains('hidden') ||
      !nameModal.classList.contains('hidden')
    );
  }

  function playTone(type) {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      if (type === 'success') {
        osc.frequency.setValueAtTime(660, ctx.currentTime);
        osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.14);
      } else if (type === 'warning') {
        osc.frequency.setValueAtTime(440, ctx.currentTime);
      } else {
        osc.frequency.setValueAtTime(260, ctx.currentTime);
      }
      gain.gain.setValueAtTime(0.06, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.25);
      osc.start();
      osc.stop(ctx.currentTime + 0.25);
    } catch (_) {
      // Ignorar si el navegador bloquea audio sin interacción previa
    }
  }

  // Saludo por voz desactivado (solo confirmación visual y tono breve)
  function speakGreeting() {}

  // ==================== Guía Visual Limpia (sin malla verde sci-fi) ====================
  function setMeshAccent(_mode, _durationMs = 2600) {
    // El color del óvalo guía se maneja directamente en showResultCard
  }

  function startFaceMeshTracking() {
    // Desactivado intencionalmente para mantener la cámara limpia y ligera en CPU
  }

  function stopFaceMeshTracking() {
    if (faceMeshCanvas) {
      faceMeshCanvas.classList.add('hidden');
    }
  }

  // ==================== Reloj Digital ====================
  function updateClock() {
    const now = new Date();
    clockEl.textContent = now.toLocaleTimeString('es-MX', {
      hour12: false,
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit'
    });
    dateEl.textContent = now.toLocaleDateString('es-MX', {
      weekday: 'long',
      year: 'numeric',
      month: 'long',
      day: 'numeric'
    });
  }

  // ==================== Estado del Backend y Áreas ====================
  async function loadHealth() {
    try {
      const resp = await fetch('/api/health');
      const data = await resp.json();
      const fe = data.face_engine || {};
      if (fe.insightface_installed && fe.onnxruntime_installed) {
        engineStatusBadge.innerHTML = '<span class="w-2 h-2 rounded-full bg-emerald-400"></span> Cámara y rostro listos';
      } else {
        engineStatusBadge.innerHTML = '<span class="w-2 h-2 rounded-full bg-gold-400"></span> Solo registro por nombre';
      }
    } catch (_) {
      engineStatusBadge.innerHTML = '<span class="w-2 h-2 rounded-full bg-rose-400"></span> Sin conexión';
    }
  }

  async function loadAreas() {
    try {
      const resp = await fetch('/api/kiosk/areas');
      const data = await resp.json();
      const catalogo = data.areas_catalogo || [];
      const registradas = data.areas_registradas || [];

      const dl = document.getElementById('kioskAreasDatalist');
      if (dl) {
        dl.innerHTML = catalogo.map((a) => `<option value="${escapeHtml(a)}"></option>`).join('');
      }
      if (nameAreaFilter) {
        const current = nameAreaFilter.value;
        const list = registradas.length ? registradas : catalogo;
        nameAreaFilter.innerHTML = '<option value="">Todas las áreas</option>' +
          list.map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a)}</option>`).join('');
        if (list.includes(current)) nameAreaFilter.value = current;
      }
    } catch (_) {
      // Silencioso
    }
  }

  // ==================== Gestión de Cámara ====================
  function stopAllCameras() {
    cameraReady = false;
    prevMotionData = null;
    stopFaceMeshTracking();
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    videoEl.srcObject = null;
    videoEl.classList.add('hidden');
    mjpegEl.src = '';
    mjpegEl.classList.add('hidden');
    faceGuideOverlay.classList.add('hidden');
    scanningBadge.classList.add('hidden');
    btnCloseCamera.classList.add('hidden');
    placeholderEl.classList.remove('hidden');
    placeholderTextEl.textContent = 'Cámara lista';
    btnScanNow.innerHTML = '<span>Registrar Asistencia</span>';
    scanStatusPill.textContent = 'Presiona Registrar Asistencia';
  }

  async function startCamera(triggerInitialScan = false) {
    stopAllCameras();
    placeholderEl.classList.remove('hidden');
    placeholderTextEl.textContent = 'Encendiendo cámara...';
    if (cameraModePill) {
      cameraModePill.textContent = activeCameraMode === 'opencv' ? 'Cámara: Local' : 'Cámara: Navegador';
    }

    if (activeCameraMode === 'opencv') {
      mjpegEl.onload = () => {
        cameraReady = true;
        placeholderEl.classList.add('hidden');
        mjpegEl.classList.remove('hidden');
        faceGuideOverlay.classList.remove('hidden');
        btnCloseCamera.classList.remove('hidden');
        btnScanNow.innerHTML = '<span>Tomar Asistencia Ahora</span>';
        scanStatusPill.textContent = 'Mira al frente dentro del óvalo';
        startFaceMeshTracking();
        if (triggerInitialScan) {
          setTimeout(() => performFacialScan(false), 900);
        }
      };
      mjpegEl.onerror = () => {
        cameraReady = false;
        mjpegEl.classList.add('hidden');
        faceGuideOverlay.classList.add('hidden');
        placeholderEl.classList.remove('hidden');
        placeholderTextEl.textContent = 'No se pudo encender la cámara. Usa "Registrar con Nombre".';
      };
      mjpegEl.src = `/api/camera/stream?t=${Date.now()}`;
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      placeholderTextEl.textContent = 'Este navegador no abre la cámara. Usa "Registrar con Nombre".';
      return;
    }

    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
        audio: false
      });
      videoEl.srcObject = mediaStream;
      await videoEl.play();
      cameraReady = true;
      placeholderEl.classList.add('hidden');
      videoEl.classList.remove('hidden');
      faceGuideOverlay.classList.remove('hidden');
      btnCloseCamera.classList.remove('hidden');
      btnScanNow.innerHTML = '<span>Tomar Asistencia Ahora</span>';
      scanStatusPill.textContent = 'Mira al frente dentro del óvalo';
      startFaceMeshTracking();

      if (triggerInitialScan) {
        setTimeout(() => performFacialScan(false), 1100);
      }
    } catch (_) {
      cameraReady = false;
      placeholderEl.classList.remove('hidden');
      placeholderTextEl.textContent = 'No se pudo encender la cámara. Usa el botón "Registrar con Nombre".';
    }
  }

  function grabBrowserFrameBase64() {
    if (!videoEl.videoWidth || !videoEl.videoHeight) return null;
    const targetW = 480;
    const targetH = Math.round((videoEl.videoHeight / videoEl.videoWidth) * targetW);
    canvasEl.width = targetW;
    canvasEl.height = targetH;
    const ctx = canvasEl.getContext('2d');
    ctx.drawImage(videoEl, 0, 0, targetW, targetH);
    return canvasEl.toDataURL('image/jpeg', 0.82);
  }

  function detectCanvasMotion() {
    if (!videoEl.videoWidth || !videoEl.videoHeight) return false;
    const w = 64;
    const h = 48;
    motionCanvasEl.width = w;
    motionCanvasEl.height = h;
    const ctx = motionCanvasEl.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(videoEl, 0, 0, w, h);
    const data = ctx.getImageData(0, 0, w, h).data;

    const gray = new Uint8Array(w * h);
    for (let i = 0, p = 0; i < data.length; i += 4, p++) {
      gray[p] = (data[i] * 77 + data[i + 1] * 150 + data[i + 2] * 29) >> 8;
    }

    if (!prevMotionData) {
      prevMotionData = gray;
      return false;
    }

    let diffSum = 0;
    for (let i = 0; i < gray.length; i++) {
      diffSum += Math.abs(gray[i] - prevMotionData[i]);
    }
    prevMotionData = gray;
    return (diffSum / gray.length) >= 4.5;
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function captureBrowserBurst(count = 3, intervalMs = 280) {
    const frames = [];
    for (let i = 0; i < count; i++) {
      const f = grabBrowserFrameBase64();
      if (f) frames.push(f);
      if (i < count - 1) await sleep(intervalMs);
    }
    return frames;
  }

  // ==================== Tarjeta de Resultado (Paleta Poza Rica) ====================
  function showResultCard(data) {
    resultCard.classList.remove(
      'hidden',
      'bg-emerald-600', 'border-emerald-400', 'text-white',
      'bg-brand-700', 'border-gold-400',
      'bg-gold-100', 'border-gold-500', 'text-slate-900',
      'bg-rose-700', 'border-rose-400'
    );
    resultProgressWrap.classList.add('hidden');
    resultMetaBadge.classList.add('hidden');

    const status = data.status;
    resultTitle.textContent = data.message || 'Respuesta del sistema';
    resultMethodBadge.textContent = data.metodo_registro ? `Método: ${data.metodo_registro}` : 'Verificación';

    if (status === 'entrada') {
      resultCard.classList.add('bg-emerald-600', 'border-emerald-400', 'text-white');
      resultIcon.textContent = '✓';
      resultIcon.className = 'w-10 h-10 rounded-xl flex items-center justify-center text-xl font-bold bg-emerald-800/50 text-white shrink-0';
      const parts = [data.ocupacion, data.area_asignada].filter(Boolean);
      resultSubtitle.textContent = parts.join(' • ');
      guideEllipseEl.setAttribute('stroke', '#34d399');
      setMeshAccent('entrada', 3000);
      playTone('success');
      speakGreeting('entrada', data);
      pauseAutoUntil = Date.now() + 5500;
    } else if (status === 'salida') {
      resultCard.classList.add('bg-brand-700', 'border-gold-400', 'text-white');
      resultIcon.textContent = '◷';
      resultIcon.className = 'w-10 h-10 rounded-xl flex items-center justify-center text-xl font-bold bg-black/25 text-white shrink-0';
      const parts = [data.ocupacion, data.area_asignada, `Sesión: ${(data.horas_sesion ?? 0).toFixed(2)} h`].filter(Boolean);
      resultSubtitle.textContent = parts.join(' • ');
      guideEllipseEl.setAttribute('stroke', '#D4B278');
      setMeshAccent('salida', 3000);
      playTone('success');
      speakGreeting('salida', data);
      pauseAutoUntil = Date.now() + 5500;
    } else if (status === 'cooldown') {
      resultCard.classList.add('bg-gold-100', 'border-gold-500', 'text-slate-900');
      resultIcon.textContent = '!';
      resultIcon.className = 'w-10 h-10 rounded-xl flex items-center justify-center text-xl font-bold bg-gold-500/25 text-gold-800 shrink-0';
      const mins = Math.ceil((data.segundos_restantes || 60) / 60);
      resultSubtitle.textContent = `${data.nombre_completo || ''} • Espera aprox. ${mins} min antes de registrar otra marca.`;
      guideEllipseEl.setAttribute('stroke', '#D4B278');
      setMeshAccent('cooldown', 2800);
      playTone('warning');
      pauseAutoUntil = Date.now() + 5000;
    } else if (status === 'non_working_day') {
      resultCard.classList.add('bg-gold-100', 'border-gold-500', 'text-slate-900');
      resultIcon.textContent = '!';
      resultIcon.className = 'w-10 h-10 rounded-xl flex items-center justify-center text-xl font-bold bg-gold-500/25 text-gold-800 shrink-0';
      resultSubtitle.textContent = 'El registro de asistencias está habilitado de lunes a viernes.';
      guideEllipseEl.setAttribute('stroke', '#D4B278');
      playTone('warning');
      pauseAutoUntil = Date.now() + 5000;
    } else {
      resultCard.classList.add('bg-rose-700', 'border-rose-400', 'text-white');
      resultIcon.textContent = '✕';
      resultIcon.className = 'w-10 h-10 rounded-xl flex items-center justify-center text-xl font-bold bg-rose-900/50 text-white shrink-0';
      const detail = (data.liveness_detail && !/aprobada/i.test(data.liveness_detail)) ? data.liveness_detail : '';
      resultSubtitle.textContent = detail || 'Intenta nuevamente mirando al frente o utiliza "Registrar con Nombre".';
      guideEllipseEl.setAttribute('stroke', '#fb7185');
      playTone('error');
    }

    if (data.meta_completada) {
      resultMetaBadge.textContent = 'Meta de horas completada (100%)';
      resultMetaBadge.classList.remove('hidden');
    }

    if (typeof data.horas_acumuladas === 'number' && typeof data.horas_meta === 'number' && data.horas_meta > 0) {
      const pct = Math.min(100, (data.horas_acumuladas / data.horas_meta) * 100);
      resultHoursText.textContent = `Avance: ${data.horas_acumuladas.toFixed(2)} / ${data.horas_meta} hrs`;
      resultPctText.textContent = `${pct.toFixed(1)}%`;
      resultProgressBar.style.width = `${pct.toFixed(1)}%`;
      resultProgressWrap.classList.remove('hidden');
    }

    setTimeout(() => {
      guideEllipseEl.setAttribute('stroke', '#D4B278');
    }, 3000);
  }

  // ==================== Reconocimiento Facial ====================
  async function performFacialScan(isAuto = false) {
    if (isScanning || !cameraReady) return;
    if (isAnyModalOpen()) return;
    if (isAuto && Date.now() < pauseAutoUntil) return;

    isScanning = true;
    btnScanNow.disabled = true;
    btnScanNow.innerHTML = '<span class="formal-spinner"></span><span>Verificando...</span>';
    if (scanBarEl) scanBarEl.classList.remove('hidden');
    scanningBadge.classList.remove('hidden');
    scanStatusPill.textContent = 'Mira al frente un momento...';

    try {
      let bodyPayload;
      if (activeCameraMode === 'opencv') {
        bodyPayload = { frames: [], use_server_camera: true };
      } else {
        const frames = await captureBrowserBurst(3, 280);
        if (frames.length < 2) {
          throw new Error('No se pudieron capturar cuadros de la cámara.');
        }
        bodyPayload = { frames, use_server_camera: false };
      }

      const resp = await fetch('/api/kiosk/recognize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(bodyPayload)
      });
      const data = await resp.json();

      if (data.status === 'no_match' && data.pending_enrollment_session_id) {
        playTone('warning');
        scanStatusPill.textContent = 'Persona nueva detectada — completa su registro';
        openQuickRegisterModal(data.pending_enrollment_session_id);
        return;
      }

      const msgLower = (data.message || '').toLowerCase();
      if (isAuto && (msgLower.includes('no se detectó ningún rostro') || msgLower.includes('no se detecto'))) {
        scanStatusPill.textContent = 'Esperando persona frente a la cámara...';
      } else {
        showResultCard(data);
        if (data.status === 'entrada' || data.status === 'salida') {
          loadRecent();
        }
        scanStatusPill.textContent = 'Listo para el siguiente registro';
      }
    } catch (err) {
      if (!isAuto) {
        showResultCard({
          status: 'error',
          message: err.message || 'No se pudo completar el reconocimiento facial.'
        });
      }
      scanStatusPill.textContent = 'Error temporal al escanear';
    } finally {
      isScanning = false;
      btnScanNow.disabled = false;
      btnScanNow.innerHTML = cameraReady
        ? '<span>Tomar Asistencia Ahora</span>'
        : '<span>Registrar Asistencia</span>';
      if (scanBarEl) scanBarEl.classList.add('hidden');
      scanningBadge.classList.add('hidden');
      guideEllipseEl.classList.remove('face-guide-scanning');
    }
  }

  function setupAutoScan() {
    if (autoScanTimer) clearInterval(autoScanTimer);
    autoScanTimer = setInterval(() => {
      if (!chkAutoScan.checked || !cameraReady || isScanning || isAnyModalOpen()) return;
      if (Date.now() < pauseAutoUntil) return;

      if (activeCameraMode === 'browser') {
        if (detectCanvasMotion()) {
          performFacialScan(true);
        }
      } else if (Date.now() - lastOpencvAutoScan > 4500) {
        lastOpencvAutoScan = Date.now();
        performFacialScan(true);
      }
    }, 1500);
  }

  // ==================== Modal 1: Alta Automática de Persona Nueva ====================
  function openQuickRegisterModal(sessionId = null) {
    pendingEnrollmentSessionId = sessionId;
    qrErrorBox.classList.add('hidden');
    quickRegisterForm.reset();

    qrHorasMeta.value = config.defaultHorasMetaSS || 480;
    qrHorasPrevias.value = 0;

    if (sessionId) {
      qrFaceBadge.textContent = '✓ Rostro capturado';
      qrFaceBadge.className = 'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/25 text-emerald-100 border border-emerald-300/40 mb-1';
      qrSubtitle.textContent = 'Completa estos datos para registrar al alumno y marcar su entrada.';
    } else {
      qrFaceBadge.textContent = 'Registro por Nombre';
      qrFaceBadge.className = 'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-gold-500/30 text-gold-100 border border-gold-300/50 mb-1';
      qrSubtitle.textContent = 'Se guardará el registro y se marcará su entrada.';
    }

    quickRegisterModal.classList.remove('hidden');
    quickRegisterModal.classList.add('flex');
    loadAreas();
    setTimeout(() => qrNombre.focus(), 60);
  }

  function closeQuickRegisterModal(clearSession = true) {
    if (clearSession && pendingEnrollmentSessionId) {
      fetch(`/api/admin/prestadores/enroll-session/${pendingEnrollmentSessionId}`, {
        method: 'DELETE'
      }).catch(() => {});
    }
    pendingEnrollmentSessionId = null;
    quickRegisterModal.classList.add('hidden');
    quickRegisterModal.classList.remove('flex');
    pauseAutoUntil = Date.now() + 4000;
  }

  document.querySelectorAll('input[name="qrOcupacion"]').forEach((radio) => {
    radio.addEventListener('change', (e) => {
      qrHorasMeta.value = e.target.value === 'Prácticas'
        ? (config.defaultHorasMetaPracticas || 240)
        : (config.defaultHorasMetaSS || 480);
    });
  });

  quickRegisterForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    qrErrorBox.classList.add('hidden');
    btnSubmitQuickRegister.disabled = true;
    btnSubmitQuickRegister.innerHTML = '<span class="formal-spinner"></span><span>Guardando...</span>';

    const selectedOcupacion =
      document.querySelector('input[name="qrOcupacion"]:checked')?.value || 'Servicio Social';

    try {
      const payload = {
        nombre: qrNombre.value.trim(),
        apellidos: qrApellidos.value.trim(),
        ocupacion: selectedOcupacion,
        area_asignada: qrArea.value.trim(),
        institucion_educativa: qrInstitucion.value.trim(),
        horas_meta: Number(qrHorasMeta.value) || undefined,
        horas_previas: qrHorasPrevias.value === '' ? 0 : Number(qrHorasPrevias.value),
        enrollment_session_id: pendingEnrollmentSessionId,
        registrar_entrada_inmediata: true
      };

      const resp = await fetch('/api/kiosk/quick-register', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await resp.json();
      if (!resp.ok) {
        const detail = data.detail;
        const msg = Array.isArray(detail)
          ? detail.map((d) => d.msg).join(' ')
          : (detail || 'No se pudo guardar el registro.');
        qrErrorBox.textContent = msg;
        qrErrorBox.classList.remove('hidden');
        return;
      }

      const hadFace = Boolean(pendingEnrollmentSessionId);
      closeQuickRegisterModal(false);
      loadAreas();
      loadRecent();

      if (data.attendance && data.attendance.status === 'entrada') {
        showResultCard(data.attendance);
      } else if (data.attendance && data.attendance.status === 'non_working_day') {
        showResultCard({
          status: 'non_working_day',
          message: `Registro guardado: ${data.prestador.nombre_completo}. ${data.attendance.message}`,
          metodo_registro: hadFace ? 'Facial' : 'Nombre'
        });
      } else {
        showResultCard({
          status: 'entrada',
          message: `Registrado correctamente: ${data.prestador.nombre_completo}`,
          ocupacion: data.prestador.ocupacion,
          area_asignada: data.prestador.area_asignada,
          horas_acumuladas: data.prestador.horas_acumuladas,
          horas_meta: data.prestador.horas_meta,
          metodo_registro: 'Alta Rápida'
        });
      }
    } catch (_) {
      qrErrorBox.textContent = 'Error de conexión con el servidor local.';
      qrErrorBox.classList.remove('hidden');
    } finally {
      btnSubmitQuickRegister.disabled = false;
      btnSubmitQuickRegister.innerHTML = '<span>Guardar y Registrar Entrada</span>';
    }
  });

  btnCloseQuickRegister.addEventListener('click', () => closeQuickRegisterModal(true));
  btnCancelQuickRegister.addEventListener('click', () => closeQuickRegisterModal(true));

  // ==================== Modal 2: Registrar con Nombre (Respaldo) ====================
  async function loadNameSearchResults() {
    nameErrorBox.classList.add('hidden');
    const params = new URLSearchParams();
    const q = nameSearchInput.value.trim();
    const area = nameAreaFilter.value;
    if (q) params.set('q', q);
    if (area) params.set('area', area);

    try {
      const resp = await fetch(`/api/kiosk/search-prestadores?${params.toString()}`);
      const data = await resp.json();
      const items = data.items || [];

      if (!items.length) {
        nameResultsList.innerHTML = `
          <div class="text-center py-6 px-4 rounded-xl bg-[#FAF7F5] border border-slate-200">
            <p class="text-sm text-brand-800 font-bold">No se encontró a nadie con ese nombre.</p>
            <p class="text-xs text-slate-500 mt-1">Revisa que esté bien escrito o búscalo en Administrar.</p>
          </div>
        `;
        return;
      }

      nameResultsList.innerHTML = items.map((p) => {
        const actionLabel = p.en_turno_hoy ? 'Marcar Salida' : 'Marcar Entrada';
        const btnClass = p.en_turno_hoy
          ? 'bg-brand-700 hover:bg-brand-600 text-white'
          : 'bg-emerald-600 hover:bg-emerald-500 text-white';
        return `
          <div class="p-3.5 rounded-xl bg-[#FAF7F5] border border-slate-200 flex flex-wrap items-center justify-between gap-2">
            <div class="min-w-0">
              <p class="font-bold text-slate-900 truncate">${escapeHtml(p.nombre_completo)}</p>
              <p class="text-xs text-slate-500 mt-0.5 truncate">${escapeHtml(p.area_asignada)} • ${escapeHtml(p.ocupacion)}</p>
            </div>
            <button data-pid="${p.id}" type="button" class="btn-name-checkin px-4 py-2 rounded-xl text-sm font-bold shrink-0 shadow-sm transition ${btnClass}">
              ${actionLabel}
            </button>
          </div>
        `;
      }).join('');

      document.querySelectorAll('.btn-name-checkin').forEach((btn) => {
        btn.addEventListener('click', () => handleNameCheckIn(Number(btn.dataset.pid), btn));
      });
    } catch (_) {
      nameResultsList.innerHTML = '<p class="text-xs text-rose-600 text-center py-6">Error al consultar la base de datos local.</p>';
    }
  }

  async function handleNameCheckIn(prestadorId, btn) {
    nameErrorBox.classList.add('hidden');
    const pinInput = document.getElementById('nameAdminPin');
    const adminPin = pinInput ? pinInput.value.trim() : '';
    if (config.kioskRequireAdminPin && !adminPin) {
      nameErrorBox.textContent = 'Ingresa el PIN de Administradora arriba para autorizar el registro sin cámara.';
      nameErrorBox.classList.remove('hidden');
      if (pinInput) pinInput.focus();
      return;
    }
    const prevLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Registrando...';
    try {
      const resp = await fetch('/api/kiosk/name-checkin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prestador_id: prestadorId, admin_pin: adminPin || null })
      });
      const data = await resp.json();
      if (!resp.ok) {
        nameErrorBox.textContent = data.detail || 'No se pudo registrar.';
        nameErrorBox.classList.remove('hidden');
        btn.textContent = prevLabel;
        return;
      }
      if (data.status === 'error' || data.status === 'no_match') {
        nameErrorBox.textContent = data.message;
        nameErrorBox.classList.remove('hidden');
        btn.textContent = prevLabel;
        return;
      }

      closeNameModal();
      showResultCard(data);
      loadRecent();
    } catch (_) {
      nameErrorBox.textContent = 'Error de conexión con el servidor local.';
      nameErrorBox.classList.remove('hidden');
      btn.textContent = prevLabel;
    } finally {
      btn.disabled = false;
    }
  }

  function openNameModal() {
    nameErrorBox.classList.add('hidden');
    nameSearchInput.value = '';
    const pinInput = document.getElementById('nameAdminPin');
    if (pinInput) pinInput.value = '';
    nameModal.classList.remove('hidden');
    nameModal.classList.add('flex');
    loadAreas().then(() => loadNameSearchResults());
    setTimeout(() => nameSearchInput.focus(), 60);
  }

  function closeNameModal() {
    const pinInput = document.getElementById('nameAdminPin');
    if (pinInput) pinInput.value = '';
    nameModal.classList.add('hidden');
    nameModal.classList.remove('flex');
    pauseAutoUntil = Date.now() + 2500;
  }

  nameSearchInput.addEventListener('input', () => {
    clearTimeout(nameSearchDebounce);
    nameSearchDebounce = setTimeout(loadNameSearchResults, 200);
  });
  nameAreaFilter.addEventListener('change', loadNameSearchResults);

  btnOpenNameModal.addEventListener('click', openNameModal);
  btnCloseNameModal.addEventListener('click', closeNameModal);
  btnCancelNameModal.addEventListener('click', closeNameModal);
  if (btnNewPersonNoCamera) {
    btnNewPersonNoCamera.addEventListener('click', () => {
      const typed = nameSearchInput.value.trim();
      closeNameModal();
      openQuickRegisterModal(null);
      if (typed) {
        const parts = typed.split(/\s+/);
        qrNombre.value = parts[0] || '';
        qrApellidos.value = parts.slice(1).join(' ');
      }
    });
  }

  // ==================== Actividad Reciente ====================
  async function loadRecent() {
    try {
      const resp = await fetch('/api/kiosk/recent');
      const data = await resp.json();
      const items = data.items || [];
      if (!items.length) {
        recentListEl.innerHTML = '<p class="text-slate-400 text-xs">Aún no hay registros el día de hoy.</p>';
        return;
      }
      recentListEl.innerHTML = items.slice(0, 6).map((item) => {
        const isSalida = item.tipo === 'Salida';
        const badgeClass = isSalida
          ? 'bg-brand-50 text-brand-700 border-brand-200'
          : 'bg-emerald-50 text-emerald-700 border-emerald-200';
        return `
          <div class="p-3 rounded-xl bg-[#FAF7F5] border border-slate-200/80 flex items-center justify-between gap-2">
            <div class="min-w-0">
              <p class="font-bold text-slate-900 truncate">${escapeHtml(item.nombre_completo)}</p>
              <p class="text-xs text-slate-500 truncate">${escapeHtml(item.area_asignada)}</p>
            </div>
            <div class="text-right shrink-0">
              <span class="inline-block text-xs px-2.5 py-0.5 rounded-full border ${badgeClass} font-bold">${escapeHtml(item.tipo)}</span>
              <p class="text-xs font-mono text-slate-600 mt-0.5">${escapeHtml(item.hora)}</p>
            </div>
          </div>
        `;
      }).join('');
    } catch (_) {
      recentListEl.innerHTML = '<p class="text-rose-600 text-xs">No se pudo cargar la actividad reciente.</p>';
    }
  }

  // ==================== Eventos principales ====================
  function handleRegisterButtonClick() {
    if (!cameraReady) {
      startCamera(true);
    } else {
      performFacialScan(false);
    }
  }

  if (btnStartRegister) {
    btnStartRegister.addEventListener('click', handleRegisterButtonClick);
  }
  if (placeholderEl) {
    placeholderEl.addEventListener('click', handleRegisterButtonClick);
    placeholderEl.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        handleRegisterButtonClick();
      }
    });
  }
  btnScanNow.addEventListener('click', handleRegisterButtonClick);
  btnCloseCamera.addEventListener('click', () => {
    if (activeCameraMode === 'opencv') {
      fetch('/api/camera/release', { method: 'POST' }).catch(() => {});
    }
    stopAllCameras();
  });

  if (btnKioskSettings && kioskSettingsMenu) {
    btnKioskSettings.addEventListener('click', (e) => {
      e.stopPropagation();
      kioskSettingsMenu.classList.toggle('hidden');
    });
    kioskSettingsMenu.addEventListener('click', (e) => e.stopPropagation());
    document.addEventListener('click', () => kioskSettingsMenu.classList.add('hidden'));
  }

  btnToggleCameraMode.addEventListener('click', async () => {
    const wasReady = cameraReady;
    if (activeCameraMode === 'opencv') {
      await fetch('/api/camera/release', { method: 'POST' }).catch(() => {});
      activeCameraMode = 'browser';
    } else {
      activeCameraMode = 'opencv';
    }
    if (cameraModePill) {
      cameraModePill.textContent = activeCameraMode === 'opencv' ? 'Cámara: Local' : 'Cámara: Navegador';
    }
    if (wasReady) {
      startCamera(false);
    }
  });

  btnRefreshRecent.addEventListener('click', loadRecent);

  if (btnFullscreen) {
    btnFullscreen.addEventListener('click', () => {
      if (!document.fullscreenElement) {
        document.documentElement.requestFullscreen?.().catch(() => {});
      } else {
        document.exitFullscreen?.().catch(() => {});
      }
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (!quickRegisterModal.classList.contains('hidden')) closeQuickRegisterModal(true);
      if (!nameModal.classList.contains('hidden')) closeNameModal();
    }
  });
  quickRegisterModal.addEventListener('click', (e) => {
    if (e.target === quickRegisterModal) closeQuickRegisterModal(true);
  });
  nameModal.addEventListener('click', (e) => {
    if (e.target === nameModal) closeNameModal();
  });

  window.addEventListener('beforeunload', () => {
    stopAllCameras();
  });

  updateClock();
  setInterval(updateClock, 1000);
  loadHealth();
  loadAreas();
  loadRecent();
  setInterval(loadRecent, 30000);
  setupAutoScan();
})();
