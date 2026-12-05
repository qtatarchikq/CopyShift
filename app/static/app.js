// CopyShift — Modern Copy-Center Converter Frontend

const PRIMARY_FORMATS = ["pdf", "jpg", "png", "docx"];
const SECONDARY_FORMATS = ["webp", "tiff", "xlsx", "csv", "txt", "bmp", "html", "ico"];
const TARGET_FORMATS = [...PRIMARY_FORMATS, ...SECONDARY_FORMATS];
const PRIMARY_FORMAT_HINTS = {
  pdf: "Печать / A4",
  jpg: "Фото",
  png: "Без потерь",
  docx: "Word",
};
const PRESET_ICON_TONES = {
  "phone-jpg": "tone-emerald",
  "pdf-images": "tone-emerald",
  "doc-pdf": "tone-amber",
  "compress": "tone-amber",
  "bw-scan": "tone-slate",
};

const PRESET_ICONS = {
  "passport": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="3.5" y="2.5" width="13" height="15" rx="1.8"/><rect x="5.5" y="4.5" width="9" height="4.5" rx=".8"/><rect x="5.5" y="11" width="9" height="4.5" rx=".8"/></svg>`,
  "grid4": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="3" y="3" width="6" height="6" rx="1.2"/><rect x="11" y="3" width="6" height="6" rx="1.2"/><rect x="3" y="11" width="6" height="6" rx="1.2"/><rect x="11" y="11" width="6" height="6" rx="1.2"/></svg>`,
  "print-pdf": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M5 7V3.5h10V7M5 14H3.5a1 1 0 0 1-1-1V8.5a1 1 0 0 1 1-1h13a1 1 0 0 1 1 1V13a1 1 0 0 1-1 1H15M5.5 11.5h9v5h-9v-5Z"/></svg>`,
  "phone-jpg": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="5" y="2.5" width="10" height="15" rx="2"/><circle cx="10" cy="14.5" r=".7" fill="currentColor"/></svg>`,
  "doc-pdf": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M5.5 2.5h6l4 4v11h-10v-15Z"/><path d="M11.5 2.5v4h4M7.5 10.5h5M7.5 13.5h3.5"/></svg>`,
  "bw-scan": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M10 3a7 7 0 0 1 0 14V3Z" fill="currentColor"/></svg>`,
  "compress": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M4 10h12M10 3v4.5m0 0-2-2m2 2 2-2M10 17v-4.5m0 0-2 2m2-2 2 2"/></svg>`,
  "pdf-images": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="3" y="4" width="14" height="12" rx="2"/><circle cx="7.5" cy="8.5" r="1.2"/><path d="m4 14 4-3.5 3 2.5 2.5-2 2.5 3"/></svg>`,
  "custom": `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="m10 3 2.1 4.3 4.7.7-3.4 3.3.8 4.7L10 13.8 5.8 16l.8-4.7-3.4-3.3 4.7-.7L10 3Z" stroke-linejoin="round"/></svg>`,
};

const state = {
  capabilities: null,
  presets: [],
  files: [], // UploadedFileInfo[]
  overrides: new Map(), // fileId -> { target_format?, rotation? }
  targetFormat: "pdf",
  activePresetId: null,
  activePresetName: "",
  currentJob: null,
  eventSource: null,
  appEventSource: null,
  pollTimer: null,
  isConverting: false,
  isUploading: false,
  dragCounter: 0,
  draggingFileIdx: null,
  previewToken: 0,
  history: [],
  watchStatus: null,
  idPhotoPresets: [],
  aiBgStatus: null,
  idStudio: {
    fileId: null,
    origImage: null,
    nobgImage: null,
    nobgModelId: "",
    presetId: "35x45",
    rotation90: 0,
    fineAngle: 0,
    zoom: 1,
    panX: 0,
    panY: 0,
    brightness: 1,
    contrast: 1,
    colorMode: "original",
    cornerCut: "none",
    bgReplace: false,
    bgColor: "#FFFFFF",
    bgModelId: "silueta",
    showGuides: true,
    isRemovingBg: false,
    isGenerating: false,
    lastResult: null,
    panStartX: 0,
    panStartY: 0,
    startPanX: 0,
    startPanY: 0,
  },
};

const els = {
  globalDropOverlay: document.getElementById("globalDropOverlay"),
  engineBadgeText: document.getElementById("engineBadgeText"),
  appVersionBadge: document.getElementById("appVersionBadge"),
  aboutList: document.getElementById("aboutList"),
  presetsGrid: document.getElementById("presetsGrid"),
  btnOpenIdPhoto: document.getElementById("btnOpenIdPhoto"),
  btnSavePreset: document.getElementById("btnSavePreset"),
  dropZone: document.getElementById("dropZone"),
  fileInput: document.getElementById("fileInput"),
  folderInput: document.getElementById("folderInput"),
  btnSelectFiles: document.getElementById("btnSelectFiles"),
  btnSelectFolder: document.getElementById("btnSelectFolder"),
  btnPasteClipboard: document.getElementById("btnPasteClipboard"),
  btnAddMore: document.getElementById("btnAddMore"),
  btnAddFolder: document.getElementById("btnAddFolder"),
  btnClearQueue: document.getElementById("btnClearQueue"),
  queueSection: document.getElementById("queueSection"),
  queueCountBadge: document.getElementById("queueCountBadge"),
  queueTotalSize: document.getElementById("queueTotalSize"),
  queueReorderHint: document.getElementById("queueReorderHint"),
  fileList: document.getElementById("fileList"),
  resultBanner: document.getElementById("resultBanner"),
  resultBannerTitle: document.getElementById("resultBannerTitle"),
  resultBannerMeta: document.getElementById("resultBannerMeta"),
  btnDownloadPrimary: document.getElementById("btnDownloadPrimary"),
  btnOpenPrimaryFile: document.getElementById("btnOpenPrimaryFile"),
  btnPreviewPrimary: document.getElementById("btnPreviewPrimary"),
  btnOpenJobFolder: document.getElementById("btnOpenJobFolder"),
  btnOpenOutputRoot: document.getElementById("btnOpenOutputRoot"),
  btnUpdatePill: document.getElementById("btnUpdatePill"),
  updatePillText: document.getElementById("updatePillText"),
  btnOpenWatch: document.getElementById("btnOpenWatch"),
  watchDot: document.getElementById("watchDot"),
  watchCountBadge: document.getElementById("watchCountBadge"),
  btnOpenHistory: document.getElementById("btnOpenHistory"),
  historyCountBadge: document.getElementById("historyCountBadge"),
  btnOpenHelp: document.getElementById("btnOpenHelp"),
  btnOpenSettings: document.getElementById("btnOpenSettings"),
  convertForm: document.getElementById("convertForm"),
  activeModeText: document.getElementById("activeModeText"),
  btnResetOptions: document.getElementById("btnResetOptions"),
  targetFormatGrid: document.getElementById("targetFormatGrid"),
  btnToggleMoreFormats: document.getElementById("btnToggleMoreFormats"),
  moreFormatsGrid: document.getElementById("moreFormatsGrid"),
  activeFormatPill: document.getElementById("activeFormatPill"),
  mergeBlock: document.getElementById("mergeBlock"),
  qualityColorBlock: document.getElementById("qualityColorBlock"),
  qualitySummaryText: document.getElementById("qualitySummaryText"),
  dpiFieldGroup: document.getElementById("dpiFieldGroup"),
  colorFieldGroup: document.getElementById("colorFieldGroup"),
  qualityFieldGroup: document.getElementById("qualityFieldGroup"),
  pdfToolsDisclosure: document.getElementById("pdfToolsDisclosure"),
  pdfSummaryText: document.getElementById("pdfSummaryText"),
  imageToolsDisclosure: document.getElementById("imageToolsDisclosure"),
  imageSummaryText: document.getElementById("imageSummaryText"),
  optSheetLayout: document.getElementById("optSheetLayout"),
  sheetLayoutExtras: document.getElementById("sheetLayoutExtras"),
  optSheetGapMm: document.getElementById("optSheetGapMm"),
  optCutLines: document.getElementById("optCutLines"),
  optAutoRotateLayout: document.getElementById("optAutoRotateLayout"),
  optRepeatSingle: document.getElementById("optRepeatSingle"),
  optMergePdf: document.getElementById("optMergePdf"),
  mergedNameWrap: document.getElementById("mergedNameWrap"),
  optMergedFilename: document.getElementById("optMergedFilename"),
  optQuality: document.getElementById("optQuality"),
  qualityOutput: document.getElementById("qualityOutput"),
  optColorMode: document.getElementById("optColorMode"),
  optPageSize: document.getElementById("optPageSize"),
  optMarginMm: document.getElementById("optMarginMm"),
  optFitMode: document.getElementById("optFitMode"),
  optPdfCompress: document.getElementById("optPdfCompress"),
  optPageRange: document.getElementById("optPageRange"),
  optSplitPages: document.getElementById("optSplitPages"),
  optFitExcel: document.getElementById("optFitExcel"),
  optResizePreset: document.getElementById("optResizePreset"),
  customSizeFields: document.getElementById("customSizeFields"),
  optCustomW: document.getElementById("optCustomW"),
  optCustomH: document.getElementById("optCustomH"),
  optRotation: document.getElementById("optRotation"),
  optMultipageTiff: document.getElementById("optMultipageTiff"),
  progressWrap: document.getElementById("progressWrap"),
  progressText: document.getElementById("progressText"),
  progressPct: document.getElementById("progressPct"),
  jobProgress: document.getElementById("jobProgress"),
  btnConvert: document.getElementById("btnConvert"),
  btnConvertLabel: document.getElementById("btnConvertLabel"),
  previewDialog: document.getElementById("previewDialog"),
  previewDialogTitle: document.getElementById("previewDialogTitle"),
  previewDialogMeta: document.getElementById("previewDialogMeta"),
  previewDownloadLink: document.getElementById("previewDownloadLink"),
  previewDialogBody: document.getElementById("previewDialogBody"),
  settingsDialog: document.getElementById("settingsDialog"),
  helpDialog: document.getElementById("helpDialog"),
  historyDialog: document.getElementById("historyDialog"),
  historyEmptyState: document.getElementById("historyEmptyState"),
  historyList: document.getElementById("historyList"),
  btnClearHistory: document.getElementById("btnClearHistory"),
  savePresetDialog: document.getElementById("savePresetDialog"),
  savePresetForm: document.getElementById("savePresetForm"),
  presetNameInput: document.getElementById("presetNameInput"),
  presetDescInput: document.getElementById("presetDescInput"),
  savePresetSummary: document.getElementById("savePresetSummary"),
  btnSubmitPreset: document.getElementById("btnSubmitPreset"),
  watchDialog: document.getElementById("watchDialog"),
  watchForm: document.getElementById("watchForm"),
  watchStatusBanner: document.getElementById("watchStatusBanner"),
  watchStatusPill: document.getElementById("watchStatusPill"),
  watchStatusStats: document.getElementById("watchStatusStats"),
  watchStatusMeta: document.getElementById("watchStatusMeta"),
  watchDirInput: document.getElementById("watchDirInput"),
  btnPickWatchDir: document.getElementById("btnPickWatchDir"),
  btnOpenWatchDir: document.getElementById("btnOpenWatchDir"),
  watchPresetSelect: document.getElementById("watchPresetSelect"),
  watchEnabledToggle: document.getElementById("watchEnabledToggle"),
  watchAutoStart: document.getElementById("watchAutoStart"),
  watchRecursive: document.getElementById("watchRecursive"),
  btnWatchOpenHistory: document.getElementById("btnWatchOpenHistory"),
  btnSaveWatch: document.getElementById("btnSaveWatch"),
  themeSystemLabel: document.getElementById("themeSystemLabel"),
  enginesList: document.getElementById("enginesList"),
  outputRootPath: document.getElementById("outputRootPath"),
  btnSettingsOpenRoot: document.getElementById("btnSettingsOpenRoot"),
  btnChangeOutputRoot: document.getElementById("btnChangeOutputRoot"),
  btnCleanupOutputs: document.getElementById("btnCleanupOutputs"),
  updateStatusCard: document.getElementById("updateStatusCard"),
  updateStatusPill: document.getElementById("updateStatusPill"),
  updateCheckedMeta: document.getElementById("updateCheckedMeta"),
  updateStatusMessage: document.getElementById("updateStatusMessage"),
  updateNotesPreview: document.getElementById("updateNotesPreview"),
  updateProgressWrap: document.getElementById("updateProgressWrap"),
  updateProgressText: document.getElementById("updateProgressText"),
  updateProgressPct: document.getElementById("updateProgressPct"),
  updateProgressBar: document.getElementById("updateProgressBar"),
  btnCheckUpdates: document.getElementById("btnCheckUpdates"),
  btnInstallUpdate: document.getElementById("btnInstallUpdate"),
  updateReleaseLink: document.getElementById("updateReleaseLink"),
  optCheckUpdatesOnStart: document.getElementById("optCheckUpdatesOnStart"),
  idPhotoDialog: document.getElementById("idPhotoDialog"),
  idPhotoFileInput: document.getElementById("idPhotoFileInput"),
  idPhotoFileSelect: document.getElementById("idPhotoFileSelect"),
  btnIdPhotoUpload: document.getElementById("btnIdPhotoUpload"),
  btnIdPhotoPaste: document.getElementById("btnIdPhotoPaste"),
  btnIdEmptyUpload: document.getElementById("btnIdEmptyUpload"),
  idStageWrap: document.getElementById("idStageWrap"),
  idPhotoEmptyState: document.getElementById("idPhotoEmptyState"),
  idCanvasFrame: document.getElementById("idCanvasFrame"),
  idPhotoCanvas: document.getElementById("idPhotoCanvas"),
  idPhotoGuidesSvg: document.getElementById("idPhotoGuidesSvg"),
  idPhotoAnnounce: document.getElementById("idPhotoAnnounce"),
  btnIdRotLeft: document.getElementById("btnIdRotLeft"),
  btnIdRotRight: document.getElementById("btnIdRotRight"),
  btnIdResetPose: document.getElementById("btnIdResetPose"),
  optIdShowGuides: document.getElementById("optIdShowGuides"),
  idPhotoQualityBadge: document.getElementById("idPhotoQualityBadge"),
  idAiEnginePill: document.getElementById("idAiEnginePill"),
  idAiModelSelect: document.getElementById("idAiModelSelect"),
  btnIdRemoveBg: document.getElementById("btnIdRemoveBg"),
  idAiProgressWrap: document.getElementById("idAiProgressWrap"),
  idAiProgressText: document.getElementById("idAiProgressText"),
  idAiProgressPct: document.getElementById("idAiProgressPct"),
  idAiProgressBar: document.getElementById("idAiProgressBar"),
  idPhotoForm: document.getElementById("idPhotoForm"),
  idPresetGrid: document.getElementById("idPresetGrid"),
  idPresetDesc: document.getElementById("idPresetDesc"),
  optIdZoom: document.getElementById("optIdZoom"),
  idZoomOutput: document.getElementById("idZoomOutput"),
  btnIdZoomOut: document.getElementById("btnIdZoomOut"),
  btnIdZoomIn: document.getElementById("btnIdZoomIn"),
  optIdAngle: document.getElementById("optIdAngle"),
  idAngleOutput: document.getElementById("idAngleOutput"),
  optIdBrightness: document.getElementById("optIdBrightness"),
  idBrightnessOutput: document.getElementById("idBrightnessOutput"),
  optIdContrast: document.getElementById("optIdContrast"),
  idContrastOutput: document.getElementById("idContrastOutput"),
  optIdCornerCut: document.getElementById("optIdCornerCut"),
  optIdColorMode: document.getElementById("optIdColorMode"),
  optIdSheetSize: document.getElementById("optIdSheetSize"),
  optIdCount: document.getElementById("optIdCount"),
  idSheetPreviewSvg: document.getElementById("idSheetPreviewSvg"),
  idSheetLayoutTitle: document.getElementById("idSheetLayoutTitle"),
  idSheetLayoutNote: document.getElementById("idSheetLayoutNote"),
  optIdGapMm: document.getElementById("optIdGapMm"),
  optIdOutputFormat: document.getElementById("optIdOutputFormat"),
  optIdCutStyle: document.getElementById("optIdCutStyle"),
  optIdDpi: document.getElementById("optIdDpi"),
  optIdCutLines: document.getElementById("optIdCutLines"),
  optIdIncludeSingle: document.getElementById("optIdIncludeSingle"),
  idPhotoResultBox: document.getElementById("idPhotoResultBox"),
  idResultTitle: document.getElementById("idResultTitle"),
  idResultSummary: document.getElementById("idResultSummary"),
  btnIdResultOpen: document.getElementById("btnIdResultOpen"),
  btnIdResultPreview: document.getElementById("btnIdResultPreview"),
  btnIdResultSave: document.getElementById("btnIdResultSave"),
  btnIdResultFolder: document.getElementById("btnIdResultFolder"),
  btnIdPhotoGenerate: document.getElementById("btnIdPhotoGenerate"),
  btnIdPhotoGenerateLabel: document.getElementById("btnIdPhotoGenerateLabel"),
  toastStack: document.getElementById("toastStack"),
};

// ---------- Helpers ----------

function formatBytes(bytes) {
  if (!bytes || bytes < 0) return "0 Б";
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} МБ`;
}

function formatDuration(ms) {
  if (ms < 1000) return `${ms} мс`;
  return `${(ms / 1000).toFixed(2)} с`;
}

function hasDesktopApi() {
  return Boolean(window.pywebview?.api);
}

function syncDesktopModeUi() {
  if (hasDesktopApi()) {
    els.btnChangeOutputRoot.hidden = false;
    if (els.btnPickWatchDir) els.btnPickWatchDir.hidden = false;
  }
}

async function handleArtifactSaveClick(event, jobId, relPath, filename) {
  if (!hasDesktopApi() || !window.pywebview.api.save_file_as) return;
  event.preventDefault();
  try {
    const res = await window.pywebview.api.save_file_as(jobId, relPath, filename);
    if (res?.ok) {
      showToast(`Сохранено: ${res.name || filename}`, "success");
    } else if (res && !res.cancelled && res.error) {
      showToast(res.error, "error");
    }
  } catch (err) {
    showToast(err?.message || "Не удалось сохранить файл", "error");
  }
}

async function openConvertedFile(jobId, relPath) {
  try {
    if (hasDesktopApi() && window.pywebview.api.open_file) {
      const res = await window.pywebview.api.open_file(jobId, relPath);
      if (res?.ok) showToast("Файл открыт для просмотра / печати");
      else showToast(res?.error || "Не удалось открыть файл", "error");
      return;
    }
    const encodedRel = relPath.split("/").map(encodeURIComponent).join("/");
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/open-file/${encodedRel}`, { method: "POST" });
    if (res.ok) showToast("Файл открыт в системном приложении");
    else showToast("Файл не найден или уже удалён", "error");
  } catch {
    showToast("Не удалось открыть файл", "error");
  }
}

function showToast(message, type = "info") {
  while (els.toastStack.children.length >= 4) {
    els.toastStack.firstElementChild?.remove();
  }
  const el = document.createElement("div");
  el.className = `toast ${type === "error" ? "is-error" : type === "success" ? "is-success" : ""}`;
  el.textContent = message;
  els.toastStack.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

// ---------- Modern Dialog Top-Layer Exit & Light-Dismiss Fallbacks ----------

let _supportsDisplayTransition;
function canTransitionDisplay() {
  if (_supportsDisplayTransition !== undefined) return _supportsDisplayTransition;
  if (!window.CSS?.supports?.("transition-behavior", "allow-discrete") || !document.body) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText = "transition: display 1s allow-discrete !important; display: block;";
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = "none";
  _supportsDisplayTransition = getComputedStyle(probe).display === "block";
  probe.remove();
  return _supportsDisplayTransition;
}

function supportsTopLayerExit() {
  return Boolean(window.CSS?.supports?.("overlay", "auto") && canTransitionDisplay());
}

async function closeDialogSmooth(dialog) {
  if (!dialog || !dialog.open) return;
  if (!supportsTopLayerExit()) {
    dialog.setAttribute("data-closing", "");
    const animations = dialog.getAnimations({ subtree: true });
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 400)),
      ]);
    }
    if (!dialog.hasAttribute("data-closing")) return;
    dialog.removeAttribute("data-closing");
  }
  dialog.close();
}

function wireDialogFallbacks(dialog) {
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeDialogSmooth(dialog);
  });

  if (!("closedBy" in HTMLDialogElement.prototype)) {
    dialog.addEventListener("click", (event) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) closeDialogSmooth(dialog);
    });
  }
}

// ---------- Color Scheme Management (3-state in Settings) ----------

const systemDarkMq = window.matchMedia("(prefers-color-scheme: dark)");

function getStoredColorScheme() {
  try {
    return localStorage.getItem("color-scheme") || "light dark";
  } catch {
    return "light dark";
  }
}

function applyColorScheme(value, persist = true) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.content = value;
  if (persist) {
    try {
      if (value === "light dark") {
        localStorage.removeItem("color-scheme");
      } else {
        localStorage.setItem("color-scheme", value);
      }
    } catch {}
  }
  const radio = document.querySelector(`input[name="theme_choice"][value="${value}"]`);
  if (radio) radio.checked = true;
}

function updateSystemThemeLabel() {
  const current = systemDarkMq.matches ? "тёмная" : "светлая";
  els.themeSystemLabel.textContent = `Системная (${current})`;
}

// ---------- Capabilities & Presets ----------

async function loadCapabilities() {
  const res = await fetch("/api/capabilities");
  if (!res.ok) throw new Error("Не удалось подключиться к локальному серверу");
  const data = await res.json();
  state.capabilities = data;

  if (data.app) {
    if (els.appVersionBadge) els.appVersionBadge.textContent = `v${data.app.version}`;
    if (els.aboutList) {
      els.aboutList.innerHTML = "";
      const rows = [
        ["Программа", `${data.app.name} v${data.app.version}`],
        ["Автор", data.app.author],
        ["Права", data.app.copyright],
      ];
      for (const [k, v] of rows) {
        const dt = document.createElement("dt");
        dt.textContent = k;
        const dd = document.createElement("dd");
        dd.textContent = v;
        els.aboutList.append(dt, dd);
      }
    }
  }

  const eng = data.engines;
  const parts = [];
  if (eng.heif) parts.push("HEIC");
  if (eng.pymupdf) parts.push("PyMuPDF");
  if (eng.ms_word && eng.pywin32) parts.push("MS Office");
  else if (eng.libreoffice) parts.push("LibreOffice");
  else if (eng.chromium) parts.push("Edge/Chrome PDF");
  els.engineBadgeText.textContent = parts.join(" · ") || "Готов к работе";

  els.outputRootPath.textContent = data.output_root;
  els.enginesList.innerHTML = `
    <dt>Фото и HEIC (iPhone)</dt><dd>${eng.heif ? "Pillow + pillow-heif" : "Pillow"}</dd>
    <dt>PDF и SVG</dt><dd>${eng.pymupdf ? "PyMuPDF (C++ движок)" : "Нет"}</dd>
    <dt>Офисные документы</dt><dd>${eng.office_engine}</dd>
    <dt>Word / Excel / PPT</dt><dd>${[eng.ms_word && "Word", eng.ms_excel && "Excel", eng.ms_powerpoint && "PowerPoint"].filter(Boolean).join(", ") || "Встроенный рендер"}</dd>
  `;

  state.presets = Array.isArray(data.presets) ? data.presets : [];
  state.idPhotoPresets = Array.isArray(data.id_photo_presets) ? data.id_photo_presets : [];
  renderPresets(state.presets);
  populateWatchPresetSelect();
  renderIdPhotoPresetButtons();
  if (data.ai_bg) applyAiBgStatus(data.ai_bg);
  renderTargetFormatGrid();

  if (data.watch) {
    applyWatchStatus(data.watch);
  }
  if (data.update) {
    applyUpdateStatus(data.update);
  }
  if (typeof data.history_count === "number") {
    updateHistoryBadge(data.history_count);
  }
  loadHistory().catch(() => {});
  connectAppEvents();

  // Sync any files pre-loaded via CLI arguments / drag-onto-exe / right-click menu
  try {
    const preRes = await fetch("/api/files");
    if (preRes.ok) {
      const preFiles = await preRes.json();
      if (Array.isArray(preFiles) && preFiles.length > 0) {
        appendUploadedFilesToQueue(preFiles, { silent: true });
      }
    }
  } catch {}
}

function renderPresets(presets) {
  state.presets = presets;
  els.presetsGrid.innerHTML = "";
  for (const preset of presets) {
    const isCustom = Boolean(preset.is_custom);
    const wrap = document.createElement("div");
    wrap.className = "preset-item";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `preset-card${isCustom ? " is-custom" : ""}`;
    btn.dataset.presetId = preset.id;
    btn.setAttribute("aria-pressed", state.activePresetId === preset.id ? "true" : "false");
    const iconTone = PRESET_ICON_TONES[preset.icon] || "";
    btn.innerHTML = `
      <span class="preset-icon ${iconTone}">${PRESET_ICONS[preset.icon] || PRESET_ICONS["doc-pdf"]}</span>
      <span>
        <span class="preset-name-row">
          <span class="preset-name"></span>
          ${isCustom ? '<span class="preset-custom-badge">Свой</span>' : ""}
        </span>
        <span class="preset-desc"></span>
      </span>
    `;
    btn.querySelector(".preset-name").textContent = preset.name;
    btn.querySelector(".preset-desc").textContent = preset.description || "";
    if (preset.description) btn.title = preset.description;
    btn.addEventListener("click", () => applyPreset(preset));
    wrap.appendChild(btn);

    if (isCustom) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "preset-delete-btn";
      delBtn.setAttribute("aria-label", `Удалить сценарий ${preset.name}`);
      delBtn.title = "Удалить сценарий";
      delBtn.textContent = "✕";
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteCustomPreset(preset);
      });
      wrap.appendChild(delBtn);
    }

    els.presetsGrid.appendChild(wrap);
  }
}

function setActivePresetHighlight(presetId, presetName = "") {
  state.activePresetId = presetId;
  state.activePresetName = presetId ? presetName : "";
  for (const btn of els.presetsGrid.querySelectorAll(".preset-card")) {
    btn.setAttribute("aria-pressed", btn.dataset.presetId === presetId ? "true" : "false");
  }
}

function applyPreset(preset) {
  const s = preset.settings || {};
  setActivePresetHighlight(preset.id, preset.name);

  if (s.target_format) setTargetFormat(s.target_format, false);
  const layout = s.sheet_layout || "single";
  els.optSheetLayout.value = layout;
  els.sheetLayoutExtras.hidden = layout === "single";

  if (s.sheet_gap_mm !== undefined) els.optSheetGapMm.value = String(s.sheet_gap_mm);
  els.optCutLines.checked = Boolean(s.cut_lines);
  els.optAutoRotateLayout.checked = s.auto_rotate_layout !== undefined ? Boolean(s.auto_rotate_layout) : true;
  els.optRepeatSingle.checked = s.repeat_single_on_sheet !== undefined ? Boolean(s.repeat_single_on_sheet) : true;

  els.optMergePdf.checked = Boolean(s.merge_to_single_pdf) || layout !== "single";
  els.mergedNameWrap.hidden = !els.optMergePdf.checked;
  if (s.merged_filename) els.optMergedFilename.value = s.merged_filename;

  if (s.page_size) els.optPageSize.value = s.page_size;
  if (s.page_margin_mm !== undefined) els.optMarginMm.value = String(s.page_margin_mm);
  if (s.fit_mode) els.optFitMode.value = s.fit_mode;
  if (s.color_mode) els.optColorMode.value = s.color_mode;
  els.optPdfCompress.value = s.pdf_compress !== undefined ? s.pdf_compress : "none";

  els.optPageRange.value = s.page_range || "";
  els.optSplitPages.checked = Boolean(s.split_pdf_pages);
  els.optRotation.value = String(s.rotation ?? 0);
  els.optMultipageTiff.checked = Boolean(s.multipage_tiff);

  const resize = s.resize_preset || "original";
  els.optResizePreset.value = resize;
  els.customSizeFields.hidden = resize !== "custom";
  els.optCustomW.value = s.custom_width ? String(s.custom_width) : "";
  els.optCustomH.value = s.custom_height ? String(s.custom_height) : "";

  if (s.quality !== undefined) {
    els.optQuality.value = String(s.quality);
    els.qualityOutput.textContent = `${s.quality}%`;
    updateRangeProgress(els.optQuality);
  }
  if (s.dpi !== undefined) {
    const dpiRadio = document.querySelector(`input[name="dpi"][value="${s.dpi}"]`);
    if (dpiRadio) dpiRadio.checked = true;
  }
  if (s.fit_excel_width !== undefined) {
    els.optFitExcel.checked = Boolean(s.fit_excel_width);
  }

  // Clear per-file format overrides so preset applies uniformly
  for (const [fid, ov] of state.overrides.entries()) {
    delete ov.target_format;
    if (Object.keys(ov).length === 0) state.overrides.delete(fid);
  }

  renderFileList();
  syncControlPanelContext();
  updateConvertButton();
  showToast(`Включён сценарий «${preset.name}»`);
}

function resetConversionOptions() {
  setActivePresetHighlight(null);
  state.targetFormat = "pdf";
  els.activeFormatPill.textContent = "PDF";
  els.optSheetLayout.value = "single";
  els.sheetLayoutExtras.hidden = true;
  els.optSheetGapMm.value = "6";
  els.optCutLines.checked = false;
  els.optAutoRotateLayout.checked = true;
  els.optRepeatSingle.checked = true;
  els.optMergePdf.checked = false;
  els.mergedNameWrap.hidden = true;
  els.optMergedFilename.value = "Документ_печать";
  els.optQuality.value = "92";
  els.qualityOutput.textContent = "92%";
  updateRangeProgress(els.optQuality);
  const dpi300 = document.querySelector('input[name="dpi"][value="300"]');
  if (dpi300) dpi300.checked = true;
  els.optColorMode.value = "original";
  els.optPageSize.value = "a4_auto";
  els.optMarginMm.value = "6";
  els.optFitMode.value = "contain";
  els.optPdfCompress.value = "none";
  els.optPageRange.value = "";
  els.optSplitPages.checked = false;
  els.optFitExcel.checked = true;
  els.optResizePreset.value = "original";
  els.customSizeFields.hidden = true;
  els.optCustomW.value = "";
  els.optCustomH.value = "";
  els.optRotation.value = "0";
  els.optMultipageTiff.checked = false;

  for (const [fid, ov] of state.overrides.entries()) {
    delete ov.target_format;
    if (Object.keys(ov).length === 0) state.overrides.delete(fid);
  }

  if (els.moreFormatsGrid) {
    els.moreFormatsGrid.hidden = true;
    els.btnToggleMoreFormats?.setAttribute("aria-expanded", "false");
  }

  renderTargetFormatGrid();
  renderFileList();
  syncControlPanelContext();
  updateConvertButton();
  showToast("Параметры сброшены к стандартным");
}

function syncControlPanelContext() {
  const fmt = state.targetFormat;
  const isPdf = fmt === "pdf";
  const isTextOrTable = ["docx", "xlsx", "csv", "txt", "html"].includes(fmt);
  const isLosslessImg = ["png", "bmp", "ico", "tiff"].includes(fmt);
  const hasPdfOrOfficeInput = state.files.some((f) => f.category !== "image");

  if (els.mergeBlock) els.mergeBlock.hidden = !isPdf;
  if (els.qualityColorBlock) els.qualityColorBlock.hidden = isTextOrTable;
  if (els.qualityFieldGroup) els.qualityFieldGroup.hidden = isTextOrTable || isLosslessImg;
  if (els.pdfToolsDisclosure) {
    els.pdfToolsDisclosure.hidden = !isPdf && !hasPdfOrOfficeInput;
  }
  if (els.imageToolsDisclosure) {
    els.imageToolsDisclosure.hidden = isTextOrTable;
  }

  if (els.qualitySummaryText) {
    const dpiVal = document.querySelector('input[name="dpi"]:checked')?.value || "300";
    const colorMap = { original: "Цветной", grayscale: "Ч/Б", bw_scan: "Ч/Б скан" };
    const qParts = [`${dpiVal} DPI`, colorMap[els.optColorMode.value] || "Цветной"];
    if (!isLosslessImg) qParts.push(`${els.optQuality.value}%`);
    els.qualitySummaryText.textContent = qParts.join(" · ");
  }

  // Live 1-line summary badges inside collapsed <summary> triggers
  if (els.pdfSummaryText) {
    const pageMap = {
      a4_auto: "A4 авто",
      a4_portrait: "A4 книжн.",
      a4_landscape: "A4 альб.",
      a3_auto: "A3 авто",
      photo_10x15: "10×15 см",
      original: "Как фото",
    };
    const compMap = { light: "лёгкое сжатие", medium: "Госуслуги", strong: "сильное сжатие" };
    const pParts = [pageMap[els.optPageSize.value] || "A4", `поля ${els.optMarginMm.value} мм`];
    if (els.optPdfCompress.value !== "none") pParts.push(compMap[els.optPdfCompress.value]);
    if (els.optPageRange.value.trim()) pParts.push(`стр. ${els.optPageRange.value.trim()}`);
    if (els.optSplitPages.checked) pParts.push("разбить");
    els.pdfSummaryText.textContent = pParts.join(" · ");
  }

  if (els.imageSummaryText) {
    const resMap = {
      original: "Оригинал",
      a4_300: "A4 300 DPI",
      photo_10x15: "10×15 см",
      max_2560: "≤2560 px",
      max_1920: "≤1920 px",
      custom: "Свой размер",
    };
    const iParts = [resMap[els.optResizePreset.value] || "Оригинал"];
    if (els.optRotation.value !== "0") iParts.push(`↻ ${els.optRotation.value}°`);
    if (els.optMultipageTiff.checked && fmt === "tiff") iParts.push("многостр. TIFF");
    els.imageSummaryText.textContent = iParts.join(" · ");
  }

  // Active mode bar & Reset button visibility
  if (els.activeModeText) {
    const opts = collectConversionPayload().options;
    els.activeModeText.textContent = state.activePresetName
      ? `Сценарий: ${state.activePresetName}`
      : summarizeCurrentOptions(opts);
  }
  if (els.btnResetOptions) {
    const isNonDefault =
      Boolean(state.activePresetId) ||
      fmt !== "pdf" ||
      els.optSheetLayout.value !== "single" ||
      els.optMergePdf.checked ||
      els.optColorMode.value !== "original" ||
      els.optPdfCompress.value !== "none" ||
      els.optRotation.value !== "0" ||
      els.optResizePreset.value !== "original" ||
      Boolean(els.optPageRange.value.trim());
    els.btnResetOptions.hidden = !isNonDefault;
  }
}

function summarizeCurrentOptions(opts) {
  const parts = [(opts.target_format || "pdf").toUpperCase()];
  if (opts.sheet_layout === "passport_a4") parts.push("Паспорт A4");
  else if (opts.sheet_layout === "grid_2x2_a4") parts.push("4 фото на A4");
  else if (opts.sheet_layout === "grid_2x3_a4") parts.push("6 фото на A4");
  else if (opts.merge_to_single_pdf && opts.target_format === "pdf") parts.push("Общий PDF");
  parts.push(`${opts.dpi || 300} DPI`);
  if (opts.color_mode === "bw_scan") parts.push("Ч/Б скан");
  else if (opts.color_mode === "grayscale") parts.push("Ч/Б");
  if (opts.pdf_compress && opts.pdf_compress !== "none" && opts.target_format === "pdf") {
    const m = { light: "Лёгкое сжатие", medium: "Среднее сжатие", strong: "Сильное сжатие" };
    parts.push(m[opts.pdf_compress] || opts.pdf_compress);
  }
  if (opts.target_format === "pdf") parts.push(`Поля ${opts.page_margin_mm} мм`);
  return parts.join(" · ");
}

function openSavePresetModal() {
  const opts = collectConversionPayload().options;
  const summary = summarizeCurrentOptions(opts);
  els.savePresetSummary.textContent = summary;
  els.presetNameInput.value = "";
  els.presetDescInput.value = "";
  els.presetDescInput.placeholder = summary;
  els.savePresetDialog.showModal();
  els.presetNameInput.focus();
}

async function handleSavePresetSubmit(event) {
  event.preventDefault();
  const name = els.presetNameInput.value.trim();
  if (!name) {
    showToast("Введите название сценария", "error");
    els.presetNameInput.focus();
    return;
  }
  const description = els.presetDescInput.value.trim();
  const options = collectConversionPayload().options;

  els.btnSubmitPreset.disabled = true;
  try {
    const res = await fetch("/api/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, description, icon: "custom", settings: options }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Не удалось сохранить сценарий");
    }
    if (Array.isArray(data.presets)) {
      renderPresets(data.presets);
      populateWatchPresetSelect();
    }
    if (data.preset?.id) {
      setActivePresetHighlight(data.preset.id, data.preset.name);
    }
    closeDialogSmooth(els.savePresetDialog);
    showToast(`Сценарий «${name}» сохранён`, "success");
  } catch (err) {
    showToast(err.message || "Ошибка сохранения сценария", "error");
  } finally {
    els.btnSubmitPreset.disabled = false;
  }
}

async function deleteCustomPreset(preset) {
  try {
    const res = await fetch(`/api/presets/${encodeURIComponent(preset.id)}`, { method: "DELETE" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Не удалось удалить сценарий");
    }
    if (state.activePresetId === preset.id) {
      setActivePresetHighlight(null);
    }
    if (Array.isArray(data.presets)) {
      renderPresets(data.presets);
      populateWatchPresetSelect();
    }
    showToast(`Сценарий «${preset.name}» удалён`);
  } catch (err) {
    showToast(err.message || "Ошибка удаления сценария", "error");
  }
}

function setTargetFormat(fmt, clearPreset = true) {
  state.targetFormat = fmt.toLowerCase();
  els.activeFormatPill.textContent = state.targetFormat.toUpperCase();
  if (clearPreset) setActivePresetHighlight(null);

  const isPdf = state.targetFormat === "pdf";
  if (!isPdf) {
    els.optSheetLayout.value = "single";
    els.sheetLayoutExtras.hidden = true;
    els.optMergePdf.checked = false;
    els.mergedNameWrap.hidden = true;
  }

  if (SECONDARY_FORMATS.includes(state.targetFormat) && els.moreFormatsGrid?.hidden) {
    els.moreFormatsGrid.hidden = false;
    els.btnToggleMoreFormats?.setAttribute("aria-expanded", "true");
  }

  renderTargetFormatGrid();
  renderFileList();
  syncControlPanelContext();
  updateConvertButton();
}

function getCommonOrAnyAllowedTargets() {
  if (state.files.length === 0) return new Set(TARGET_FORMATS);
  const union = new Set();
  for (const f of state.files) {
    for (const t of f.allowed_targets) union.add(t);
  }
  return union;
}

function renderTargetFormatGrid() {
  const allowed = getCommonOrAnyAllowedTargets();
  const matrix = state.capabilities?.output_matrix;
  const isAvailable = (fmt) => {
    if (!matrix) return true;
    return Object.values(matrix).some((arr) => arr.includes(fmt));
  };

  els.targetFormatGrid.innerHTML = "";
  for (const fmt of PRIMARY_FORMATS.filter(isAvailable)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fmt-btn is-primary";
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-checked", state.targetFormat === fmt ? "true" : "false");
    btn.disabled = state.files.length > 0 && !allowed.has(fmt);
    btn.innerHTML = `<span class="fmt-code">${fmt.toUpperCase()}</span><span class="fmt-hint">${PRIMARY_FORMAT_HINTS[fmt] || ""}</span>`;
    btn.addEventListener("click", () => setTargetFormat(fmt));
    els.targetFormatGrid.appendChild(btn);
  }

  if (els.moreFormatsGrid) {
    els.moreFormatsGrid.innerHTML = "";
    for (const fmt of SECONDARY_FORMATS.filter(isAvailable)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fmt-btn";
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", state.targetFormat === fmt ? "true" : "false");
      btn.textContent = fmt.toUpperCase();
      btn.disabled = state.files.length > 0 && !allowed.has(fmt);
      btn.addEventListener("click", () => setTargetFormat(fmt));
      els.moreFormatsGrid.appendChild(btn);
    }
  }
}

// ---------- File Upload & Clipboard Paste ----------

function appendUploadedFilesToQueue(uploaded, { silent = false, toastText = "" } = {}) {
  const existingIds = new Set(state.files.map((f) => f.id));
  const fresh = (uploaded || []).filter((f) => f && f.id && !existingIds.has(f.id));
  if (fresh.length === 0) return 0;

  state.files.push(...fresh);
  state.currentJob = null;
  els.resultBanner.hidden = true;

  const allowed = getCommonOrAnyAllowedTargets();
  if (!allowed.has(state.targetFormat) && fresh[0]?.allowed_targets?.length) {
    setTargetFormat(fresh[0].allowed_targets[0], false);
  }

  renderTargetFormatGrid();
  renderFileList();
  syncControlPanelContext();
  updateConvertButton();
  if (!silent) {
    showToast(toastText || `Добавлено файлов: ${fresh.length}`, "success");
  }
  return fresh.length;
}

async function uploadFileList(fileList) {
  const arr = Array.from(fileList || []).filter((f) => f && f.size > 0);
  if (arr.length === 0 || state.isUploading) return;

  state.isUploading = true;
  els.btnSelectFiles.disabled = true;
  els.btnSelectFolder.disabled = true;
  els.btnAddMore.disabled = true;
  els.btnAddFolder.disabled = true;
  const prevSelectText = els.btnSelectFiles.textContent;
  els.btnSelectFiles.textContent = "Загрузка…";

  const supportedSet = state.capabilities?.supported_inputs
    ? new Set(state.capabilities.supported_inputs)
    : null;
  const toSend = [];
  const preSkipped = [];
  for (const f of arr) {
    const ext = (f.name.split(".").pop() || "").toLowerCase();
    if (supportedSet && (!ext || !supportedSet.has(ext))) {
      preSkipped.push(f.name);
      continue;
    }
    toSend.push(f);
  }

  try {
    if (toSend.length === 0) {
      const sample = preSkipped.slice(0, 2).join(", ");
      throw new Error(`Нет поддерживаемых файлов (${sample || "неизвестный формат"}).`);
    }

    const allUploaded = [];
    const allSkipped = [...preSkipped];
    // Upload in batches of 50 to keep large folder drops smooth and responsive
    const CHUNK = 50;
    for (let i = 0; i < toSend.length; i += CHUNK) {
      const slice = toSend.slice(i, i + CHUNK);
      const formData = new FormData();
      for (const f of slice) {
        formData.append("files", f, f.name);
      }
      const res = await fetch("/api/upload", { method: "POST", body: formData });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Ошибка загрузки (${res.status})`);
      }
      const body = await res.json();
      const uploaded = Array.isArray(body) ? body : (body.uploaded || []);
      const skipped = Array.isArray(body) ? [] : (body.skipped || []);
      allUploaded.push(...uploaded);
      allSkipped.push(...skipped);
    }

    if (allUploaded.length > 0) {
      appendUploadedFilesToQueue(allUploaded);
    }

    if (allSkipped.length > 0) {
      const sample = allSkipped.slice(0, 2).join(", ");
      const more = allSkipped.length > 2 ? ` и ещё ${allSkipped.length - 2}` : "";
      showToast(`Пропущено (неподдерживаемый формат): ${sample}${more}`, "error");
    }
  } catch (err) {
    showToast(err.message || "Не удалось загрузить файлы", "error");
  } finally {
    state.isUploading = false;
    els.btnSelectFiles.disabled = false;
    els.btnSelectFolder.disabled = false;
    els.btnAddMore.disabled = false;
    els.btnAddFolder.disabled = false;
    els.btnSelectFiles.textContent = prevSelectText;
  }
}

async function selectInputFolder() {
  if (state.isUploading) return;
  if (hasDesktopApi() && window.pywebview.api.choose_input_folder) {
    state.isUploading = true;
    els.btnSelectFolder.disabled = true;
    els.btnAddFolder.disabled = true;
    try {
      const res = await window.pywebview.api.choose_input_folder();
      if (res?.ok) {
        const count = appendUploadedFilesToQueue(res.uploaded || [], {
          toastText: `Добавлено из папки: ${(res.uploaded || []).length}`,
        });
        if (count === 0) {
          showToast("В выбранной папке не найдено поддерживаемых файлов", "error");
        } else if (res.skipped > 0) {
          showToast(`Пропущено неподдерживаемых файлов: ${res.skipped}`);
        }
      } else if (res && !res.cancelled && res.error) {
        showToast(res.error, "error");
      }
    } catch {
      showToast("Не удалось прочитать выбранную папку", "error");
    } finally {
      state.isUploading = false;
      els.btnSelectFolder.disabled = false;
      els.btnAddFolder.disabled = false;
    }
    return;
  }
  els.folderInput.click();
}

function readAllDirectoryEntries(dirReader) {
  return new Promise((resolve) => {
    const entries = [];
    const readChunk = () => {
      dirReader.readEntries(
        (batch) => {
          if (!batch || batch.length === 0) {
            resolve(entries);
          } else {
            entries.push(...batch);
            readChunk();
          }
        },
        () => resolve(entries),
      );
    };
    readChunk();
  });
}

async function collectFilesFromEntry(entry, outFiles, depth = 0) {
  if (!entry || outFiles.length >= 500 || depth > 6) return;
  if (entry.isFile) {
    const file = await new Promise((resolve) => entry.file(resolve, () => resolve(null)));
    if (file && file.size > 0 && !file.name.startsWith(".") && !file.name.startsWith("~$")) {
      outFiles.push(file);
    }
    return;
  }
  if (entry.isDirectory) {
    const reader = entry.createReader();
    const children = await readAllDirectoryEntries(reader);
    children.sort((a, b) => a.name.localeCompare(b.name, "ru"));
    for (const child of children) {
      if (outFiles.length >= 500) break;
      await collectFilesFromEntry(child, outFiles, depth + 1);
    }
  }
}

async function handleDroppedDataTransfer(entries, fallbackFiles) {
  if (entries.length > 0) {
    const collected = [];
    for (const entry of entries) {
      if (collected.length >= 500) break;
      await collectFilesFromEntry(entry, collected, 0);
    }
    if (collected.length > 0) {
      await uploadFileList(collected);
      return;
    }
  }
  if (fallbackFiles.length > 0) {
    await uploadFileList(fallbackFiles);
  }
}

async function handleClipboardPaste(clipboardData) {
  const items = clipboardData?.items ? Array.from(clipboardData.items) : [];
  const files = [];
  for (const item of items) {
    if (item.kind === "file") {
      const f = item.getAsFile();
      if (f) {
        const ext = f.type === "image/jpeg" ? "jpg" : f.type === "image/webp" ? "webp" : "png";
        const stamp = new Date().toTimeString().slice(0, 8).replaceAll(":", "-");
        const named = f.name && f.name !== "image.png" ? f : new File([f], `Буфер_${stamp}.${ext}`, { type: f.type || "image/png" });
        files.push(named);
      }
    }
  }
  if (files.length > 0) {
    await uploadFileList(files);
    return true;
  }
  return false;
}

async function pasteFromClipboardButton() {
  if (!navigator.clipboard?.read) {
    showToast("Нажмите Ctrl+V в любом месте окна, чтобы вставить фото из буфера");
    return;
  }
  try {
    const items = await navigator.clipboard.read();
    const files = [];
    for (const item of items) {
      const imgType = item.types.find((t) => t.startsWith("image/"));
      if (imgType) {
        const blob = await item.getType(imgType);
        const ext = imgType.includes("jpeg") ? "jpg" : imgType.includes("webp") ? "webp" : "png";
        const stamp = new Date().toTimeString().slice(0, 8).replaceAll(":", "-");
        files.push(new File([blob], `Буфер_${stamp}.${ext}`, { type: imgType }));
      }
    }
    if (files.length === 0) {
      showToast("В буфере обмена нет картинки — скопируйте фото и попробуйте снова", "error");
      return;
    }
    await uploadFileList(files);
  } catch {
    showToast("Нажмите Ctrl+V, чтобы вставить картинку из буфера обмена");
  }
}

// ---------- Queue Rendering & Item Controls ----------

function isUnifiedPdfMode() {
  return state.targetFormat === "pdf" && (els.optMergePdf.checked || els.optSheetLayout.value !== "single");
}

function getEffectiveTarget(fileInfo) {
  if (isUnifiedPdfMode()) {
    return "pdf";
  }
  const ov = state.overrides.get(fileInfo.id);
  if (ov?.target_format && fileInfo.allowed_targets.includes(ov.target_format)) {
    return ov.target_format;
  }
  if (fileInfo.allowed_targets.includes(state.targetFormat)) {
    return state.targetFormat;
  }
  return fileInfo.allowed_targets[0] || "pdf";
}

function getResultForFile(fileId) {
  if (!state.currentJob?.results) return null;
  return state.currentJob.results.find((r) => r.file_id === fileId) || null;
}

function renderFileList() {
  const hasFiles = state.files.length > 0;
  els.queueSection.hidden = !hasFiles;
  els.dropZone.classList.toggle("is-compact", hasFiles);

  els.queueCountBadge.textContent = String(state.files.length);
  const totalBytes = state.files.reduce((sum, f) => sum + (f.size_bytes || 0), 0);
  els.queueTotalSize.textContent = hasFiles ? formatBytes(totalBytes) : "";
  if (els.queueReorderHint) {
    els.queueReorderHint.hidden = state.files.length < 2;
  }

  els.fileList.innerHTML = "";
  const isMergeMode = isUnifiedPdfMode();
  const layout = els.optSheetLayout.value;
  const mergeTagSuffix =
    layout === "passport_a4"
      ? "Паспорт A4"
      : layout === "grid_2x2_a4"
        ? "4 на A4"
        : layout === "grid_2x3_a4"
          ? "6 на A4"
          : "Общий PDF";

  state.files.forEach((f, idx) => {
    const res = getResultForFile(f.id);
    const ov = state.overrides.get(f.id) || {};
    const effectiveTarget = getEffectiveTarget(f);
    const canReorder = state.files.length > 1;

    const li = document.createElement("li");
    li.className = "file-item";
    li.dataset.fileIdx = String(idx);
    if (canReorder) {
      li.classList.add("is-reorderable");
      li.draggable = true;
      wireQueueItemDrag(li, idx);
    }
    if (res?.status === "done") li.classList.add("is-done");
    if (res?.status === "error") li.classList.add("is-error");

    if (canReorder) {
      const grip = document.createElement("span");
      grip.className = "drag-handle";
      grip.setAttribute("aria-hidden", "true");
      grip.title = "Перетащите для изменения порядка";
      grip.innerHTML = `<svg viewBox="0 0 14 18" fill="currentColor"><circle cx="4" cy="4" r="1.4"/><circle cx="10" cy="4" r="1.4"/><circle cx="4" cy="9" r="1.4"/><circle cx="10" cy="9" r="1.4"/><circle cx="4" cy="14" r="1.4"/><circle cx="10" cy="14" r="1.4"/></svg>`;
      li.appendChild(grip);
    }

    // Thumbnail / format badge button
    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "file-thumb-btn";
    thumbBtn.setAttribute("aria-label", `Предпросмотр ${f.original_name}`);
    if (f.has_thumbnail && f.thumbnail_url) {
      const img = document.createElement("img");
      img.src = f.thumbnail_url;
      img.alt = "";
      img.width = 56;
      img.height = 56;
      img.loading = "lazy";
      thumbBtn.appendChild(img);
    } else {
      const badge = document.createElement("span");
      badge.className = `file-ext-badge cat-${f.category}`;
      badge.textContent = f.ext.toUpperCase();
      thumbBtn.appendChild(badge);
    }
    thumbBtn.addEventListener("click", () => {
      if (f.category === "image") {
        openPreviewModal({
          title: f.original_name,
          meta: buildFileMetaText(f),
          url: `/api/files/${f.id}/preview`,
          isPdf: false,
        });
      } else if (f.category === "pdf") {
        openPreviewModal({
          title: f.original_name,
          meta: buildFileMetaText(f),
          pdfUploadId: f.id,
          pdfPageCount: f.page_count || 1,
          isPdf: true,
        });
      } else {
        showToast("Предпросмотр доступен для фото, PDF и готовых результатов");
      }
    });

    // Main info column
    const mainDiv = document.createElement("div");
    mainDiv.className = "file-main";

    const nameRow = document.createElement("div");
    nameRow.className = "file-name-row";
    const nameSpan = document.createElement("span");
    nameSpan.className = "file-name";
    nameSpan.textContent = f.original_name;
    nameRow.appendChild(nameSpan);

    const metaRow = document.createElement("div");
    metaRow.className = "file-meta-row";
    const extTag = document.createElement("span");
    extTag.className = "meta-tag";
    extTag.textContent = f.ext;
    metaRow.appendChild(extTag);

    const sizeTxt = document.createElement("span");
    sizeTxt.textContent = buildFileMetaText(f);
    metaRow.appendChild(sizeTxt);

    if (ov.rotation) {
      const rotTag = document.createElement("span");
      rotTag.className = "meta-tag";
      rotTag.textContent = `↻ ${ov.rotation}°`;
      metaRow.appendChild(rotTag);
    }

    mainDiv.append(nameRow, metaRow);

    // Live conversion result row
    if (res) {
      const resRow = document.createElement("div");
      resRow.className = "file-result-row";

      if (res.status === "processing") {
        const pill = document.createElement("span");
        pill.className = "status-pill is-processing";
        pill.textContent = "Конвертация…";
        resRow.appendChild(pill);
      } else if (res.status === "done") {
        const pill = document.createElement("span");
        pill.className = "status-pill is-done";
        pill.textContent = isMergeMode ? "Добавлен в PDF" : "Готово";
        resRow.appendChild(pill);

        if (!isMergeMode && res.output_size > 0) {
          const deltaPct = res.original_size > 0
            ? Math.round(((res.output_size - res.original_size) / res.original_size) * 100)
            : 0;
          const deltaLabel = deltaPct <= -5 ? ` (${deltaPct}%)` : deltaPct >= 15 ? ` (+${deltaPct}%)` : "";
          const stats = document.createElement("span");
          stats.textContent = `${formatBytes(res.output_size)}${deltaLabel} · ${formatDuration(res.duration_ms)}`;
          resRow.appendChild(stats);
        } else if (res.duration_ms > 0) {
          const stats = document.createElement("span");
          stats.textContent = `${formatDuration(res.duration_ms)} · ${res.engine}`;
          resRow.appendChild(stats);
        }

        if (res.outputs?.length > 0) {
          const links = document.createElement("div");
          links.className = "output-links";
          const first = res.outputs[0];

          const dl = document.createElement("a");
          dl.className = "btn btn-secondary btn-sm";
          dl.href = first.download_url;
          dl.download = first.name;
          dl.textContent = res.outputs.length > 1 ? `Стр. 1 (${res.outputs.length} шт.)` : `Скачать .${first.ext.toUpperCase()}`;
          dl.addEventListener("click", (e) => handleArtifactSaveClick(e, state.currentJob.job_id, first.rel_path, first.name));
          links.appendChild(dl);

          if (first.preview_url) {
            const pv = document.createElement("button");
            pv.type = "button";
            pv.className = "btn btn-ghost btn-sm";
            pv.textContent = "Просмотр";
            pv.addEventListener("click", () => {
              openPreviewModal({
                title: first.name,
                meta: `${formatBytes(first.size_bytes)} · ${res.engine}`,
                url: first.preview_url,
                downloadUrl: first.download_url,
                relPath: first.rel_path,
                isPdf: first.ext === "pdf",
                pdfJobId: state.currentJob.job_id,
                pdfRelPath: first.ext === "pdf" ? first.rel_path : null,
              });
            });
            links.appendChild(pv);
          }
          resRow.appendChild(links);
        }
      } else if (res.status === "error") {
        const pill = document.createElement("span");
        pill.className = "status-pill is-error";
        pill.textContent = "Ошибка";
        const errSpan = document.createElement("span");
        errSpan.className = "file-error-msg";
        errSpan.textContent = res.error || "Не удалось конвертировать";
        resRow.append(pill, errSpan);
      }

      mainDiv.appendChild(resRow);
    }

    // Controls column
    const controlsDiv = document.createElement("div");
    controlsDiv.className = "file-controls";

    if (isMergeMode) {
      const tag = document.createElement("span");
      tag.className = "merge-target-tag";
      tag.textContent = `#${idx + 1} → ${mergeTagSuffix}`;
      controlsDiv.appendChild(tag);
    } else {
      const sel = document.createElement("select");
      sel.className = "file-target-select";
      sel.setAttribute("aria-label", `Целевой формат для ${f.original_name}`);
      for (const t of f.allowed_targets) {
        const opt = document.createElement("option");
        opt.value = t;
        opt.textContent = `→ ${t.toUpperCase()}`;
        if (t === effectiveTarget) opt.selected = true;
        sel.appendChild(opt);
      }
      sel.addEventListener("change", () => {
        const cur = state.overrides.get(f.id) || {};
        cur.target_format = sel.value;
        state.overrides.set(f.id, cur);
        setActivePresetHighlight(null);
      });
      controlsDiv.appendChild(sel);
    }

    // Quick ID Photo Studio trigger for images
    if (f.category === "image") {
      const idBtn = document.createElement("button");
      idBtn.type = "button";
      idBtn.className = "icon-btn";
      idBtn.setAttribute("aria-label", `Фото на документы для ${f.original_name}`);
      idBtn.title = "Открыть в студии «Фото на документы»";
      idBtn.innerHTML = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="3.5" y="2.5" width="13" height="15" rx="2"/><circle cx="10" cy="8" r="2.3"/><path d="M6.3 15c.6-2 2-3.1 3.7-3.1s3.1 1.1 3.7 3.1" stroke-linecap="round"/></svg>`;
      idBtn.addEventListener("click", () => openIdPhotoStudio(f.id));
      controlsDiv.appendChild(idBtn);
    }

    // Quick rotate 90 deg button for images/PDFs
    if (f.category === "image" || f.category === "pdf") {
      const rotBtn = document.createElement("button");
      rotBtn.type = "button";
      rotBtn.className = `icon-btn ${ov.rotation ? "is-active" : ""}`;
      rotBtn.setAttribute("aria-label", `Повернуть ${f.original_name} на 90 градусов`);
      rotBtn.innerHTML = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M15.5 10a5.5 5.5 0 1 1-1.6-3.9L16 8.2M16 4v4.2h-4.2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
      rotBtn.addEventListener("click", () => {
        const cur = state.overrides.get(f.id) || {};
        cur.rotation = ((cur.rotation || 0) + 90) % 360;
        if (cur.rotation === 0) delete cur.rotation;
        if (Object.keys(cur).length === 0) state.overrides.delete(f.id);
        else state.overrides.set(f.id, cur);
        renderFileList();
      });
      controlsDiv.appendChild(rotBtn);
    }

    // Reorder buttons (especially useful for PDF merge order)
    if (state.files.length > 1) {
      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "icon-btn";
      upBtn.disabled = idx === 0;
      upBtn.setAttribute("aria-label", `Поднять ${f.original_name} выше`);
      upBtn.innerHTML = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m6 12 4-4 4 4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
      upBtn.addEventListener("click", () => moveFile(idx, idx - 1));

      const downBtn = document.createElement("button");
      downBtn.type = "button";
      downBtn.className = "icon-btn";
      downBtn.disabled = idx === state.files.length - 1;
      downBtn.setAttribute("aria-label", `Опустить ${f.original_name} ниже`);
      downBtn.innerHTML = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m6 8 4 4 4-4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
      downBtn.addEventListener("click", () => moveFile(idx, idx + 1));

      controlsDiv.append(upBtn, downBtn);
    }

    // Remove button
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "icon-btn is-danger";
    delBtn.setAttribute("aria-label", `Удалить ${f.original_name}`);
    delBtn.innerHTML = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M5.5 5.5 14.5 14.5M14.5 5.5l-9 9" stroke-linecap="round"/></svg>`;
    delBtn.addEventListener("click", () => removeFile(f.id));
    controlsDiv.appendChild(delBtn);

    li.append(thumbBtn, mainDiv, controlsDiv);
    els.fileList.appendChild(li);
  });
}

function buildFileMetaText(f) {
  const parts = [formatBytes(f.size_bytes)];
  if (f.page_count) parts.push(`${f.page_count} стр.`);
  else if (f.width && f.height) parts.push(`${f.width}×${f.height} px`);
  return parts.join(" · ");
}

function clearDragReorderState() {
  state.draggingFileIdx = null;
  for (const item of els.fileList.querySelectorAll(".file-item")) {
    item.classList.remove("is-dragging", "is-drop-before", "is-drop-after");
  }
}

function wireQueueItemDrag(li, idx) {
  li.addEventListener("dragstart", (e) => {
    if (e.target instanceof HTMLElement && e.target.closest("button, select, input, a")) {
      e.preventDefault();
      return;
    }
    state.draggingFileIdx = idx;
    li.classList.add("is-dragging");
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("application/x-copyshift-file-idx", String(idx));
    }
  });

  li.addEventListener("dragover", (e) => {
    if (state.draggingFileIdx === null) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
    const rect = li.getBoundingClientRect();
    const after = e.clientY > rect.top + rect.height / 2;
    for (const item of els.fileList.querySelectorAll(".file-item")) {
      if (item !== li) item.classList.remove("is-drop-before", "is-drop-after");
    }
    li.classList.toggle("is-drop-before", !after);
    li.classList.toggle("is-drop-after", after);
  });

  li.addEventListener("dragleave", (e) => {
    if (state.draggingFileIdx === null) return;
    if (!li.contains(e.relatedTarget)) {
      li.classList.remove("is-drop-before", "is-drop-after");
    }
  });

  li.addEventListener("drop", (e) => {
    if (state.draggingFileIdx === null) return;
    e.preventDefault();
    e.stopPropagation();
    const fromIdx = state.draggingFileIdx;
    const rect = li.getBoundingClientRect();
    const after = e.clientY > rect.top + rect.height / 2;
    let toIdx = after ? idx + 1 : idx;
    if (fromIdx < toIdx) toIdx -= 1;
    clearDragReorderState();
    if (fromIdx !== toIdx) {
      moveFile(fromIdx, toIdx);
    }
  });

  li.addEventListener("dragend", () => {
    clearDragReorderState();
  });
}

function moveFile(fromIdx, toIdx) {
  if (toIdx < 0 || toIdx >= state.files.length) return;
  const [item] = state.files.splice(fromIdx, 1);
  state.files.splice(toIdx, 0, item);
  renderFileList();
}

async function removeFile(fileId) {
  state.files = state.files.filter((f) => f.id !== fileId);
  state.overrides.delete(fileId);
  fetch(`/api/files/${fileId}`, { method: "DELETE" }).catch(() => {});
  if (state.files.length === 0) {
    state.currentJob = null;
    els.resultBanner.hidden = true;
  }
  renderTargetFormatGrid();
  renderFileList();
  syncControlPanelContext();
  updateConvertButton();
}

async function clearQueue() {
  state.files = [];
  state.overrides.clear();
  state.currentJob = null;
  els.resultBanner.hidden = true;
  await fetch("/api/files", { method: "DELETE" }).catch(() => {});
  renderTargetFormatGrid();
  renderFileList();
  syncControlPanelContext();
  updateConvertButton();
}

function updateConvertButton() {
  const count = state.files.length;
  els.btnConvert.disabled = count === 0 || state.isConverting;
  if (state.isConverting) {
    els.btnConvertLabel.textContent = "Конвертируем…";
    return;
  }
  if (count === 0) {
    els.btnConvertLabel.textContent = "Добавьте файлы";
    return;
  }
  const isMerge = isUnifiedPdfMode();
  const layout = els.optSheetLayout.value;
  if (isMerge) {
    if (layout === "passport_a4") {
      els.btnConvertLabel.textContent = `Собрать паспорт на A4 (${count})`;
    } else if (layout === "grid_2x2_a4") {
      els.btnConvertLabel.textContent = `4 фото на лист A4 (${count})`;
    } else if (layout === "grid_2x3_a4") {
      els.btnConvertLabel.textContent = `6 фото на лист A4 (${count})`;
    } else {
      els.btnConvertLabel.textContent = `Склеить в PDF (${count})`;
    }
  } else {
    els.btnConvertLabel.textContent = `Конвертировать (${count}) → ${state.targetFormat.toUpperCase()}`;
  }
}

// ---------- Conversion Execution & SSE Progress ----------

function clampInt(val, min, max) {
  if (val === "" || val === null || val === undefined) return null;
  const n = Math.round(Number(val));
  if (!Number.isFinite(n)) return null;
  return Math.max(min, Math.min(max, n));
}

function collectConversionPayload() {
  const dpiRadio = document.querySelector('input[name="dpi"]:checked');
  const options = {
    target_format: state.targetFormat,
    quality: Number(els.optQuality.value) || 92,
    dpi: Number(dpiRadio?.value) || 300,
    color_mode: els.optColorMode.value,
    rotation: Number(els.optRotation.value) || 0,
    resize_preset: els.optResizePreset.value,
    custom_width: clampInt(els.optCustomW.value, 16, 16000),
    custom_height: clampInt(els.optCustomH.value, 16, 16000),
    page_size: els.optPageSize.value,
    page_margin_mm: Number(els.optMarginMm.value) || 0,
    fit_mode: els.optFitMode.value,
    sheet_layout: state.targetFormat === "pdf" ? els.optSheetLayout.value : "single",
    sheet_gap_mm: Number(els.optSheetGapMm.value) || 0,
    cut_lines: els.optCutLines.checked,
    auto_rotate_layout: els.optAutoRotateLayout.checked,
    repeat_single_on_sheet: els.optRepeatSingle.checked,
    page_range: els.optPageRange.value.trim(),
    split_pdf_pages: els.optSplitPages.checked,
    pdf_compress: els.optPdfCompress.value,
    merge_to_single_pdf: isUnifiedPdfMode(),
    merged_filename: els.optMergedFilename.value.trim() || "Документ_печать",
    fit_excel_width: els.optFitExcel.checked,
    multipage_tiff: els.optMultipageTiff.checked,
  };

  const overrides = {};
  for (const f of state.files) {
    const ov = state.overrides.get(f.id) || {};
    const effTarget = getEffectiveTarget(f);
    if (effTarget !== options.target_format || ov.rotation) {
      overrides[f.id] = {
        file_id: f.id,
        target_format: effTarget,
        rotation: ov.rotation ?? null,
      };
    }
  }

  return {
    file_ids: state.files.map((f) => f.id),
    options,
    overrides,
    preset_label: state.activePresetName || summarizeCurrentOptions(options),
  };
}

async function runConversion(event) {
  if (event) event.preventDefault();
  if (state.files.length === 0 || state.isConverting) return;

  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }

  state.isConverting = true;
  els.resultBanner.hidden = true;
  els.progressWrap.hidden = false;
  els.jobProgress.value = 5;
  els.progressPct.textContent = "5%";
  els.progressText.textContent = "Запуск обработки…";
  updateConvertButton();

  try {
    const payload = collectConversionPayload();
    const res = await fetch("/api/convert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || "Ошибка запуска конвертации");
    }
    const job = await res.json();
    state.currentJob = job;
    listenToJobEvents(job.job_id);
  } catch (err) {
    state.isConverting = false;
    els.progressWrap.hidden = true;
    updateConvertButton();
    showToast(err.message || "Ошибка конвертации", "error");
  }
}

function stopJobTracking() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
}

function applyJobSnapshot(job) {
  state.currentJob = job;
  const processed = job.completed_files + job.failed_files;
  const pct = job.total_files > 0 ? Math.max(8, Math.round((processed / job.total_files) * 100)) : 100;

  els.jobProgress.value = pct;
  els.progressPct.textContent = `${pct}%`;
  els.progressText.textContent = `Обработано ${processed} из ${job.total_files}`;
  renderFileList();

  if (job.status === "done" || job.status === "error") {
    stopJobTracking();
    state.isConverting = false;
    els.progressWrap.hidden = true;
    updateConvertButton();
    renderResultBanner(job);
    return true;
  }
  return false;
}

function pollJobFallback(jobId, attempt = 0) {
  if (!state.isConverting) return;
  fetch(`/api/jobs/${encodeURIComponent(jobId)}`)
    .then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    })
    .then((job) => {
      const finished = applyJobSnapshot(job);
      if (!finished && attempt < 300) {
        state.pollTimer = setTimeout(() => pollJobFallback(jobId, attempt + 1), 400);
      }
    })
    .catch(() => {
      if (attempt < 5 && state.isConverting) {
        state.pollTimer = setTimeout(() => pollJobFallback(jobId, attempt + 1), 800);
      } else {
        stopJobTracking();
        state.isConverting = false;
        els.progressWrap.hidden = true;
        updateConvertButton();
        showToast("Потеряна связь с задачей конвертации", "error");
      }
    });
}

function listenToJobEvents(jobId) {
  stopJobTracking();
  const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
  state.eventSource = es;

  es.onmessage = (evt) => {
    try {
      const job = JSON.parse(evt.data);
      applyJobSnapshot(job);
    } catch {}
  };

  es.onerror = () => {
    es.close();
    state.eventSource = null;
    if (state.isConverting) {
      pollJobFallback(jobId, 0);
    }
  };
}

function renderResultBanner(job) {
  els.resultBanner.hidden = false;
  els.resultBanner.classList.toggle("is-error", job.status === "error" && job.completed_files === 0);

  els.btnDownloadPrimary.hidden = true;
  els.btnOpenPrimaryFile.hidden = true;
  els.btnPreviewPrimary.hidden = true;
  delete els.btnDownloadPrimary.dataset.jobId;
  delete els.btnDownloadPrimary.dataset.relPath;
  delete els.btnDownloadPrimary.dataset.fileName;

  if (job.status === "error" && job.completed_files === 0) {
    els.resultBannerTitle.textContent = "Не удалось сконвертировать файлы";
    els.resultBannerMeta.textContent = job.error || "Проверьте сообщения об ошибках в списке ниже.";
    showToast("Конвертация завершилась с ошибкой", "error");
    return;
  }

  if (job.merged_output) {
    const out = job.merged_output;
    els.resultBannerTitle.textContent = `Собран единый PDF: ${out.name}`;
    els.resultBannerMeta.textContent = `${formatBytes(out.size_bytes)} · ${job.completed_files} файл(ов) · ${formatDuration(job.total_duration_ms)}`;

    els.btnDownloadPrimary.hidden = false;
    els.btnDownloadPrimary.href = out.download_url;
    els.btnDownloadPrimary.download = out.name;
    els.btnDownloadPrimary.dataset.jobId = job.job_id;
    els.btnDownloadPrimary.dataset.relPath = out.rel_path;
    els.btnDownloadPrimary.dataset.fileName = out.name;
    els.btnDownloadPrimary.textContent = hasDesktopApi()
      ? `Сохранить как… (${formatBytes(out.size_bytes)})`
      : `Скачать PDF (${formatBytes(out.size_bytes)})`;

    els.btnOpenPrimaryFile.hidden = false;
    els.btnOpenPrimaryFile.dataset.jobId = job.job_id;
    els.btnOpenPrimaryFile.dataset.relPath = out.rel_path;

    if (out.preview_url) {
      els.btnPreviewPrimary.hidden = false;
      els.btnPreviewPrimary.dataset.previewUrl = out.preview_url;
      els.btnPreviewPrimary.dataset.previewTitle = out.name;
      els.btnPreviewPrimary.dataset.previewMeta = `${formatBytes(out.size_bytes)} · Склеенный PDF`;
      els.btnPreviewPrimary.dataset.previewDownload = out.download_url;
      els.btnPreviewPrimary.dataset.previewIsPdf = "true";
      els.btnPreviewPrimary.dataset.pdfJobId = job.job_id;
      els.btnPreviewPrimary.dataset.pdfRelPath = out.rel_path;
    }
    showToast("Единый PDF готов к печати!", "success");
    return;
  }

  const allOuts = job.results.flatMap((r) => r.outputs || []);
  const totalOutSize = allOuts.reduce((s, o) => s + (o.size_bytes || 0), 0);
  const failPart = job.failed_files > 0 ? ` · Ошибок: ${job.failed_files}` : "";
  els.resultBannerTitle.textContent = `Готово! Сконвертировано файлов: ${job.completed_files}`;
  els.resultBannerMeta.textContent = `Итог: ${allOuts.length} файл(ов), ${formatBytes(totalOutSize)} · ${formatDuration(job.total_duration_ms)}${failPart}`;

  if (job.zip_url) {
    const zipName = `CopyShift_${job.job_id.slice(0, 8)}.zip`;
    els.btnDownloadPrimary.hidden = false;
    els.btnDownloadPrimary.href = job.zip_url;
    els.btnDownloadPrimary.download = zipName;
    els.btnDownloadPrimary.dataset.jobId = job.job_id;
    els.btnDownloadPrimary.dataset.relPath = zipName;
    els.btnDownloadPrimary.dataset.fileName = zipName;
    els.btnDownloadPrimary.textContent = hasDesktopApi()
      ? `Сохранить ZIP… (${allOuts.length} шт.)`
      : `Скачать всё (ZIP · ${allOuts.length} шт.)`;
  } else if (allOuts.length === 1) {
    const only = allOuts[0];
    els.btnDownloadPrimary.hidden = false;
    els.btnDownloadPrimary.href = only.download_url;
    els.btnDownloadPrimary.download = only.name;
    els.btnDownloadPrimary.dataset.jobId = job.job_id;
    els.btnDownloadPrimary.dataset.relPath = only.rel_path;
    els.btnDownloadPrimary.dataset.fileName = only.name;
    els.btnDownloadPrimary.textContent = hasDesktopApi()
      ? `Сохранить как… (${formatBytes(only.size_bytes)})`
      : `Скачать ${only.ext.toUpperCase()} (${formatBytes(only.size_bytes)})`;

    els.btnOpenPrimaryFile.hidden = false;
    els.btnOpenPrimaryFile.dataset.jobId = job.job_id;
    els.btnOpenPrimaryFile.dataset.relPath = only.rel_path;

    if (only.preview_url) {
      els.btnPreviewPrimary.hidden = false;
      els.btnPreviewPrimary.dataset.previewUrl = only.preview_url;
      els.btnPreviewPrimary.dataset.previewTitle = only.name;
      els.btnPreviewPrimary.dataset.previewMeta = formatBytes(only.size_bytes);
      els.btnPreviewPrimary.dataset.previewDownload = only.download_url;
      els.btnPreviewPrimary.dataset.previewIsPdf = only.ext === "pdf" ? "true" : "false";
      els.btnPreviewPrimary.dataset.pdfJobId = job.job_id;
      els.btnPreviewPrimary.dataset.relPath = only.rel_path;
      els.btnPreviewPrimary.dataset.pdfRelPath = only.ext === "pdf" ? only.rel_path : "";
    }
  }

  showToast(`Готово за ${formatDuration(job.total_duration_ms)}`, "success");
}

// ---------- Shift History («Последние заказы») ----------

function updateHistoryBadge(count) {
  if (!els.historyCountBadge) return;
  if (count > 0) {
    els.historyCountBadge.hidden = false;
    els.historyCountBadge.textContent = String(count);
  } else {
    els.historyCountBadge.hidden = true;
    els.historyCountBadge.textContent = "0";
  }
}

function formatHistoryTimestamp(isoStr) {
  try {
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return isoStr;
    const now = new Date();
    const sameDay =
      dt.getFullYear() === now.getFullYear() &&
      dt.getMonth() === now.getMonth() &&
      dt.getDate() === now.getDate();
    const hhmm = dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    if (sameDay) return hhmm;
    const ddmm = dt.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" });
    return `${ddmm} · ${hhmm}`;
  } catch {
    return isoStr || "";
  }
}

async function loadHistory() {
  const res = await fetch("/api/history");
  if (!res.ok) return;
  const items = await res.json();
  state.history = Array.isArray(items) ? items : [];
  updateHistoryBadge(state.history.length);
  renderHistoryList();
}

function renderHistoryList() {
  els.historyList.innerHTML = "";
  const items = state.history || [];
  els.historyEmptyState.hidden = items.length > 0;
  els.btnClearHistory.disabled = items.length === 0;

  for (const item of items) {
    const li = document.createElement("li");
    li.className = `history-card${item.folder_exists ? "" : " is-missing"}`;

    const top = document.createElement("div");
    top.className = "history-card-top";

    const titleWrap = document.createElement("div");
    titleWrap.className = "history-title-wrap";

    const titleRow = document.createElement("div");
    titleRow.className = "history-title-row";

    const titleSpan = document.createElement("span");
    titleSpan.className = "history-title";
    titleSpan.textContent = item.title;
    titleSpan.title = item.title;
    titleRow.appendChild(titleSpan);

    if (item.source === "watch") {
      const badge = document.createElement("span");
      badge.className = "history-source-pill";
      badge.textContent = "Авто";
      titleRow.appendChild(badge);
    }

    const meta = document.createElement("span");
    meta.className = "history-meta";
    const metaParts = [];
    if (item.preset_label) metaParts.push(item.preset_label);
    metaParts.push(`${item.output_count} шт.`);
    metaParts.push(formatBytes(item.total_output_bytes));
    if (item.duration_ms > 0) metaParts.push(formatDuration(item.duration_ms));
    meta.textContent = metaParts.join(" · ");

    titleWrap.append(titleRow, meta);

    const rightBox = document.createElement("div");
    rightBox.className = "modal-header-actions";
    const timeSpan = document.createElement("span");
    timeSpan.className = "history-time";
    timeSpan.textContent = formatHistoryTimestamp(item.timestamp);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "icon-btn is-danger";
    delBtn.setAttribute("aria-label", `Удалить запись ${item.title} из истории`);
    delBtn.title = "Убрать из истории (файлы на диске останутся)";
    delBtn.innerHTML = `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M5.5 5.5 14.5 14.5M14.5 5.5l-9 9" stroke-linecap="round"/></svg>`;
    delBtn.addEventListener("click", () => deleteHistoryItem(item.job_id));

    rightBox.append(timeSpan, delBtn);
    top.append(titleWrap, rightBox);
    li.appendChild(top);

    const actions = document.createElement("div");
    actions.className = "history-actions";

    if (!item.folder_exists) {
      const note = document.createElement("span");
      note.className = "history-missing-note";
      note.textContent = "Файлы перемещены или удалены с диска";
      actions.appendChild(note);
    } else {
      const primary = item.primary_artifact;
      if (primary && item.primary_exists) {
        const openBtn = document.createElement("button");
        openBtn.type = "button";
        openBtn.className = "btn btn-primary btn-sm";
        openBtn.textContent = "Открыть / Печать";
        openBtn.addEventListener("click", () => openConvertedFile(item.job_id, primary.rel_path));
        actions.appendChild(openBtn);

        if (primary.preview_url) {
          const pvBtn = document.createElement("button");
          pvBtn.type = "button";
          pvBtn.className = "btn btn-secondary btn-sm";
          pvBtn.textContent = "Просмотр";
          pvBtn.addEventListener("click", () => {
            openPreviewModal({
              title: primary.name,
              meta: `${formatBytes(primary.size_bytes)} · ${item.preset_label || "История"}`,
              url: primary.preview_url,
              downloadUrl: primary.download_url,
              relPath: primary.rel_path,
              isPdf: primary.ext === "pdf",
              pdfJobId: item.job_id,
              pdfRelPath: primary.ext === "pdf" ? primary.rel_path : null,
            });
          });
          actions.appendChild(pvBtn);
        }

        const saveLink = document.createElement("a");
        saveLink.className = "btn btn-secondary btn-sm";
        saveLink.href = primary.download_url;
        saveLink.download = primary.name;
        saveLink.textContent = hasDesktopApi() ? "Сохранить…" : "Скачать";
        saveLink.addEventListener("click", (e) => handleArtifactSaveClick(e, item.job_id, primary.rel_path, primary.name));
        actions.appendChild(saveLink);
      } else if (item.zip_url) {
        const zipName = `CopyShift_${item.job_id.slice(0, 8)}.zip`;
        const zipLink = document.createElement("a");
        zipLink.className = "btn btn-primary btn-sm";
        zipLink.href = item.zip_url;
        zipLink.download = zipName;
        zipLink.textContent = hasDesktopApi() ? "Сохранить ZIP…" : "Скачать ZIP";
        zipLink.addEventListener("click", (e) => handleArtifactSaveClick(e, item.job_id, zipName, zipName));
        actions.appendChild(zipLink);
      }

      const folderBtn = document.createElement("button");
      folderBtn.type = "button";
      folderBtn.className = "btn btn-ghost btn-sm";
      folderBtn.textContent = "Папка";
      folderBtn.addEventListener("click", async () => {
        try {
          const r = await fetch(`/api/jobs/${encodeURIComponent(item.job_id)}/open-folder`, { method: "POST" });
          if (r.ok) showToast("Папка открыта в Проводнике");
          else showToast("Папка не найдена", "error");
        } catch {
          showToast("Не удалось открыть папку", "error");
        }
      });
      actions.appendChild(folderBtn);
    }

    li.appendChild(actions);
    els.historyList.appendChild(li);
  }
}

async function deleteHistoryItem(jobId) {
  try {
    await fetch(`/api/history/${encodeURIComponent(jobId)}`, { method: "DELETE" });
    await loadHistory();
  } catch {}
}

async function clearAllHistory() {
  try {
    await fetch("/api/history", { method: "DELETE" });
    await loadHistory();
    showToast("История заказов очищена");
  } catch {
    showToast("Не удалось очистить историю", "error");
  }
}

// ---------- Watch Folder («Папка-автомат») ----------

function populateWatchPresetSelect() {
  if (!els.watchPresetSelect) return;
  const currentVal = els.watchPresetSelect.value || state.watchStatus?.preset_id || "photos_to_a4_pdf";
  els.watchPresetSelect.innerHTML = "";

  for (const p of state.presets || []) {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.is_custom ? `★ ${p.name}` : p.name;
    els.watchPresetSelect.appendChild(opt);
  }

  const curOpt = document.createElement("option");
  curOpt.value = "current";
  curOpt.textContent = "Текущие настройки правой панели";
  els.watchPresetSelect.appendChild(curOpt);

  const hasOption = Array.from(els.watchPresetSelect.options).some((o) => o.value === currentVal);
  els.watchPresetSelect.value = hasOption ? currentVal : "photos_to_a4_pdf";
}

function applyWatchStatus(status) {
  if (!status) return;
  state.watchStatus = status;

  const isRunning = Boolean(status.running);
  const hasErr = Boolean(status.last_error);

  els.btnOpenWatch.classList.toggle("is-active", isRunning);
  els.watchDot.classList.toggle("is-active", isRunning && !hasErr);
  els.watchDot.classList.toggle("is-error", hasErr);

  if (isRunning && status.processed_count > 0) {
    els.watchCountBadge.hidden = false;
    els.watchCountBadge.textContent = String(status.processed_count);
  } else {
    els.watchCountBadge.hidden = true;
  }

  // Sync dialog status banner
  els.watchStatusBanner.classList.toggle("is-active", isRunning && !hasErr);
  els.watchStatusBanner.classList.toggle("is-error", hasErr);
  els.watchStatusPill.className = `status-pill ${hasErr ? "is-error" : isRunning ? "is-done" : ""}`;
  els.watchStatusPill.textContent = isRunning ? "Активна" : "Остановлена";
  els.watchStatusStats.textContent = `Обработано: ${status.processed_count || 0}${status.error_count ? ` · Ошибок: ${status.error_count}` : ""}`;

  if (status.last_error) {
    els.watchStatusMeta.textContent = status.last_error;
  } else if (isRunning) {
    const tail = status.last_file
      ? `Последний файл: ${status.last_file} (${status.last_time})`
      : "Ждём новые файлы в выбранной папке…";
    els.watchStatusMeta.textContent = `${status.preset_name || ""} · ${tail}`;
  } else {
    els.watchStatusMeta.textContent = status.watch_dir
      ? `Папка настроена (${status.watch_dir}), отслеживание выключено.`
      : "Выберите входящую папку и включите отслеживание.";
  }
}

async function openWatchModal() {
  populateWatchPresetSelect();
  try {
    const res = await fetch("/api/watch");
    if (res.ok) {
      const status = await res.json();
      applyWatchStatus(status);
      els.watchDirInput.value = status.watch_dir || "";
      els.watchEnabledToggle.checked = Boolean(status.running);
      els.watchAutoStart.checked = Boolean(status.auto_start);
      els.watchRecursive.checked = Boolean(status.recursive);
      const hasOpt = Array.from(els.watchPresetSelect.options).some((o) => o.value === status.preset_id);
      if (hasOpt) els.watchPresetSelect.value = status.preset_id;
    }
  } catch {}
  els.watchDialog.showModal();
}

async function handleWatchFormSubmit(event) {
  event.preventDefault();
  const watchDir = els.watchDirInput.value.trim();
  const enabled = els.watchEnabledToggle.checked;
  const presetId = els.watchPresetSelect.value || "photos_to_a4_pdf";
  const selectedOpt = els.watchPresetSelect.selectedOptions[0];
  const presetName = selectedOpt ? selectedOpt.textContent.replace(/^★\s*/, "") : "";
  const autoStart = els.watchAutoStart.checked;
  const recursive = els.watchRecursive.checked;

  const payload = {
    enabled,
    watch_dir: watchDir,
    preset_id: presetId,
    preset_name: presetName,
    auto_start: autoStart,
    recursive,
    options: presetId === "current" ? collectConversionPayload().options : null,
  };

  els.btnSaveWatch.disabled = true;
  try {
    const res = await fetch("/api/watch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Не удалось применить настройки папки-автомата");
    }
    applyWatchStatus(data);
    closeDialogSmooth(els.watchDialog);
    showToast(
      data.running ? "Папка-автомат запущена!" : "Настройки папки-автомата сохранены",
      data.running ? "success" : "info",
    );
  } catch (err) {
    showToast(err.message || "Ошибка настройки папки-автомата", "error");
  } finally {
    els.btnSaveWatch.disabled = false;
  }
}

// ---------- GitHub Releases Auto-Updater ----------

function applyUpdateStatus(u) {
  if (!u || !els.updateStatusCard) return;

  if (els.optCheckUpdatesOnStart) {
    els.optCheckUpdatesOnStart.checked = Boolean(u.check_on_start);
  }
  if (u.html_url && els.updateReleaseLink) {
    els.updateReleaseLink.href = u.html_url;
  }

  const hasUpdate = Boolean(u.update_available);
  const isDownloading = u.status === "downloading";
  const isInstalling = u.status === "installing";
  const isChecking = u.status === "checking";

  // Subtle header pill appears ONLY when a newer version is actually available
  if (els.btnUpdatePill) {
    els.btnUpdatePill.hidden = !hasUpdate;
    if (hasUpdate && els.updatePillText) {
      els.updatePillText.textContent = isDownloading
        ? `Загрузка ${u.progress_pct || 0}%`
        : `Обновление v${u.latest_version}`;
    }
  }

  els.updateStatusCard.classList.toggle("is-active", hasUpdate || u.status === "up_to_date");
  els.updateStatusCard.classList.toggle("is-error", u.status === "error");

  const pillMap = {
    idle: [`v${u.current_version || "1.1.0"}`, "status-pill"],
    checking: ["Проверка…", "status-pill is-processing"],
    up_to_date: ["Актуальная", "status-pill is-done"],
    available: [`Доступна v${u.latest_version}`, "status-pill is-done"],
    downloading: ["Скачивание…", "status-pill is-processing"],
    installing: ["Установка…", "status-pill is-done"],
    offline: ["Офлайн", "status-pill"],
    error: ["Ошибка", "status-pill is-error"],
  };
  const [pillTxt, pillCls] = pillMap[u.status] || pillMap.idle;
  els.updateStatusPill.textContent = pillTxt;
  els.updateStatusPill.className = pillCls;

  const metaParts = [];
  if (u.published_at) metaParts.push(u.published_at);
  if (u.asset_size > 0 && hasUpdate) metaParts.push(formatBytes(u.asset_size));
  if (u.checked_at) metaParts.push(`проверено в ${u.checked_at}`);
  els.updateCheckedMeta.textContent = metaParts.join(" · ") || "qtatarchikq/CopyShift";

  els.updateStatusMessage.textContent =
    u.message || "Нажмите «Проверить обновления», чтобы сверить версию с GitHub Releases.";

  if (hasUpdate && u.release_notes) {
    els.updateNotesPreview.hidden = false;
    els.updateNotesPreview.textContent = u.release_notes;
  } else {
    els.updateNotesPreview.hidden = true;
    els.updateNotesPreview.textContent = "";
  }

  els.updateProgressWrap.hidden = !(isDownloading || isInstalling);
  if (isDownloading || isInstalling) {
    const pct = u.progress_pct || 0;
    els.updateProgressBar.value = pct;
    els.updateProgressPct.textContent = `${pct}%`;
    els.updateProgressText.textContent = isInstalling
      ? "Запускаем установщик обновления…"
      : u.total_bytes > 0
        ? `Скачано ${formatBytes(u.downloaded_bytes)} из ${formatBytes(u.total_bytes)}`
        : `Скачано ${formatBytes(u.downloaded_bytes)}…`;
  }

  els.btnCheckUpdates.disabled = isChecking || isDownloading || isInstalling;
  els.btnInstallUpdate.hidden = !(hasUpdate && u.can_auto_install);
  els.btnInstallUpdate.disabled = isDownloading || isInstalling;
  if (hasUpdate && u.can_auto_install) {
    els.btnInstallUpdate.textContent = isDownloading
      ? `Загрузка (${u.progress_pct || 0}%)…`
      : isInstalling
        ? "Перезапуск…"
        : `Установить v${u.latest_version}`;
  }
}

async function checkUpdatesManual() {
  if (!els.btnCheckUpdates) return;
  els.btnCheckUpdates.disabled = true;
  els.updateStatusPill.textContent = "Проверка…";
  els.updateStatusPill.className = "status-pill is-processing";
  try {
    const res = await fetch("/api/updates/check", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      applyUpdateStatus(data);
      if (data.update_available) {
        showToast(`Доступно обновление CopyShift v${data.latest_version}!`, "success");
      } else if (data.status === "offline") {
        showToast("Нет интернета — проверка обновлений пропущена");
      } else if (data.status === "up_to_date") {
        showToast("У вас уже установлена последняя версия");
      }
    } else {
      showToast(data.detail || "Не удалось проверить обновления", "error");
    }
  } catch {
    showToast("Не удалось связаться с локальным сервером", "error");
  } finally {
    els.btnCheckUpdates.disabled = false;
  }
}

async function installGitHubUpdate() {
  if (!els.btnInstallUpdate) return;
  els.btnInstallUpdate.disabled = true;
  try {
    const res = await fetch("/api/updates/install", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Не удалось запустить загрузку обновления");
    }
    applyUpdateStatus(data);
    showToast("Загрузка обновления началась — после скачивания CopyShift обновится автоматически");
  } catch (err) {
    showToast(err.message || "Ошибка обновления", "error");
    els.btnInstallUpdate.disabled = false;
  }
}

// ---------- Global Live App SSE Events ----------

function connectAppEvents() {
  if (state.appEventSource) {
    state.appEventSource.close();
    state.appEventSource = null;
  }
  try {
    const es = new EventSource("/api/events");
    state.appEventSource = es;

    es.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "files_added" && Array.isArray(msg.data?.files)) {
          const addedCount = appendUploadedFilesToQueue(msg.data.files, {
            toastText: `Добавлено из Проводника: ${msg.data.files.length}`,
          });
          if (addedCount === 0 && msg.data.skipped > 0) {
            showToast("Переданные файлы не поддерживаются", "error");
          }
        } else if (msg.type === "history_updated") {
          loadHistory().catch(() => {});
        } else if (msg.type === "watch_event") {
          const prevErr = state.watchStatus?.last_error || "";
          if (msg.data?.status) applyWatchStatus(msg.data.status);
          if (msg.data?.entry?.title) {
            showToast(`Автопапка: готов «${msg.data.entry.title}»`, "success");
          } else if (msg.data?.status?.last_error && msg.data.status.last_error !== prevErr) {
            showToast(msg.data.status.last_error, "error");
          }
        } else if (msg.type === "update_event" && msg.data) {
          applyUpdateStatus(msg.data);
          if (msg.data.status === "installing") {
            showToast("Установщик запущен — CopyShift скоро перезапустится", "success");
          } else if (msg.data.status === "error" && msg.data.message) {
            showToast(msg.data.message, "error");
          }
        } else if (msg.type === "ai_model_event" && msg.data) {
          applyAiBgStatus(msg.data);
        }
      } catch {}
    };
  } catch {}
}

// ---------- ID Photo Studio («Фото на документы» + ONNX AI Background) ----------

function getActiveIdPreset() {
  return (
    state.idPhotoPresets.find((p) => p.id === state.idStudio.presetId) ||
    state.idPhotoPresets[1] || {
      id: "35x45",
      name: "3.5×4.5 см",
      subtitle: "Паспорт РФ, загранпаспорт, шенгенская виза",
      width_mm: 35,
      height_mm: 45,
      eye_y: 0.44,
      top_y: 0.11,
      chin_y: 0.81,
    }
  );
}

function renderIdPhotoPresetButtons() {
  if (!els.idPresetGrid) return;
  els.idPresetGrid.innerHTML = "";
  for (const p of state.idPhotoPresets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "id-preset-btn";
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-checked", state.idStudio.presetId === p.id ? "true" : "false");
    btn.textContent = p.name.replace(" см", "");
    btn.addEventListener("click", () => selectIdPhotoPreset(p.id));
    els.idPresetGrid.appendChild(btn);
  }
  const active = getActiveIdPreset();
  if (els.idPresetDesc) {
    els.idPresetDesc.textContent = `${active.subtitle} · ${active.width_mm}×${active.height_mm} мм`;
  }
}

function selectIdPhotoPreset(presetId) {
  state.idStudio.presetId = presetId;
  renderIdPhotoPresetButtons();
  updateIdCanvasAspectAndGuides();
  updateIdSheetPreview(true);
  renderIdPhotoCanvas();
}

function applyAiBgStatus(aiStatus) {
  if (!aiStatus) return;
  state.aiBgStatus = aiStatus;

  if (els.idAiEnginePill) {
    els.idAiEnginePill.textContent = aiStatus.onnx_available ? "ONNX CPU" : "Нет ONNX";
  }

  if (els.idAiModelSelect && Array.isArray(aiStatus.models)) {
    const prev = els.idAiModelSelect.value || state.idStudio.bgModelId || aiStatus.default_model || "silueta";
    els.idAiModelSelect.innerHTML = "";
    for (const m of aiStatus.models) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = `${m.installed ? "✓ " : "↓ "}${m.name}`;
      els.idAiModelSelect.appendChild(opt);
    }
    const valid = aiStatus.models.some((m) => m.id === prev);
    els.idAiModelSelect.value = valid ? prev : (aiStatus.default_model || "silueta");
    state.idStudio.bgModelId = els.idAiModelSelect.value;
  }

  if (els.idAiProgressWrap) {
    const dl = Boolean(aiStatus.downloading);
    els.idAiProgressWrap.hidden = !dl;
    if (dl) {
      const pct = aiStatus.progress_pct || 0;
      els.idAiProgressBar.value = pct;
      els.idAiProgressPct.textContent = `${pct}%`;
      els.idAiProgressText.textContent =
        aiStatus.total_bytes > 0
          ? `Загрузка ИИ-модели: ${formatBytes(aiStatus.downloaded_bytes)} / ${formatBytes(aiStatus.total_bytes)}`
          : "Загрузка ИИ-модели (1 раз, далее 100% офлайн)…";
    }
  }
  syncIdStudioButtons();
}

function populateIdPhotoFileSelect() {
  if (!els.idPhotoFileSelect) return;
  const images = state.files.filter((f) => f.category === "image");
  els.idPhotoFileSelect.innerHTML = "";
  if (images.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "Нет фото в очереди — загрузите ниже";
    els.idPhotoFileSelect.appendChild(opt);
    return;
  }
  for (const f of images) {
    const opt = document.createElement("option");
    opt.value = f.id;
    opt.textContent = `${f.original_name}${f.width ? ` (${f.width}×${f.height})` : ""}`;
    if (f.id === state.idStudio.fileId) opt.selected = true;
    els.idPhotoFileSelect.appendChild(opt);
  }
}

function loadImageElement(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Не удалось загрузить изображение для предпросмотра"));
    img.src = url;
  });
}

async function selectIdStudioFile(fileId) {
  const st = state.idStudio;
  st.fileId = fileId || null;
  st.origImage = null;
  st.nobgImage = null;
  st.nobgModelId = "";
  st.bgReplace = false;
  st.lastResult = null;
  els.idPhotoResultBox.hidden = true;
  syncBgSwatchSelection();
  resetIdStudioPose(false);
  populateIdPhotoFileSelect();

  if (!fileId) {
    els.idPhotoEmptyState.hidden = false;
    els.idCanvasFrame.hidden = true;
    els.idPhotoQualityBadge.className = "status-pill";
    els.idPhotoQualityBadge.textContent = "Ожидание фото";
    syncIdStudioButtons();
    return;
  }

  els.idPhotoEmptyState.hidden = true;
  els.idCanvasFrame.hidden = false;
  els.idPhotoQualityBadge.className = "status-pill is-processing";
  els.idPhotoQualityBadge.textContent = "Загрузка фото…";

  try {
    const img = await loadImageElement(`/api/files/${encodeURIComponent(fileId)}/editor-image`);
    if (state.idStudio.fileId !== fileId) return;
    st.origImage = img;
    updateIdCanvasAspectAndGuides();
    renderIdPhotoCanvas();
    syncIdStudioButtons();
  } catch (err) {
    showToast(err.message || "Не удалось открыть фото в студии", "error");
    els.idPhotoEmptyState.hidden = false;
    els.idCanvasFrame.hidden = true;
    syncIdStudioButtons();
  }
}

function resetIdStudioPose(redraw = true) {
  const st = state.idStudio;
  st.rotation90 = 0;
  st.fineAngle = 0;
  st.zoom = 1;
  st.panX = 0;
  st.panY = 0;
  st.brightness = 1;
  st.contrast = 1;
  els.optIdZoom.value = "1";
  els.idZoomOutput.textContent = "100%";
  els.optIdAngle.value = "0";
  els.idAngleOutput.textContent = "0.0°";
  els.optIdBrightness.value = "1";
  els.idBrightnessOutput.textContent = "100%";
  els.optIdContrast.value = "1";
  els.idContrastOutput.textContent = "100%";
  updateRangeProgress(els.optIdZoom);
  updateRangeProgress(els.optIdAngle);
  updateRangeProgress(els.optIdBrightness);
  updateRangeProgress(els.optIdContrast);
  if (redraw) renderIdPhotoCanvas();
}

function updateIdCanvasAspectAndGuides() {
  const p = getActiveIdPreset();
  const w = p.width_mm;
  const h = p.height_mm;
  els.idCanvasFrame.style.aspectRatio = `${w} / ${h}`;

  const svg = els.idPhotoGuidesSvg;
  svg.hidden = !state.idStudio.showGuides;
  const vbW = 100;
  const vbH = (100 * h) / w;
  svg.setAttribute("viewBox", `0 0 ${vbW} ${vbH.toFixed(2)}`);

  const topY = p.top_y * vbH;
  const eyeY = p.eye_y * vbH;
  const chinY = p.chin_y * vbH;
  const headH = chinY - topY;
  const headCy = topY + headH * 0.5;
  const headRx = Math.min(34, headH * 0.36);
  const headRy = headH * 0.5;
  const shY = Math.min(vbH + 10, chinY + headH * 0.24);

  svg.innerHTML = `
    <line x1="50" y1="0" x2="50" y2="${vbH.toFixed(2)}" stroke="rgba(255,255,255,0.45)" stroke-width="0.45" stroke-dasharray="2 2"/>
    <ellipse cx="50" cy="${headCy.toFixed(2)}" rx="${headRx.toFixed(2)}" ry="${headRy.toFixed(2)}" fill="none" stroke="rgba(255,255,255,0.78)" stroke-width="0.7" stroke-dasharray="2.4 2"/>
    <path d="M 10 ${vbH.toFixed(2)} Q 22 ${shY.toFixed(2)} 50 ${(shY - 2).toFixed(2)} Q 78 ${shY.toFixed(2)} 90 ${vbH.toFixed(2)}" fill="none" stroke="rgba(255,255,255,0.55)" stroke-width="0.65" stroke-dasharray="2.2 2"/>
    <line x1="22" y1="${topY.toFixed(2)}" x2="78" y2="${topY.toFixed(2)}" stroke="rgba(59,130,246,0.9)" stroke-width="0.65" stroke-dasharray="2 1.8"/>
    <line x1="26" y1="${chinY.toFixed(2)}" x2="74" y2="${chinY.toFixed(2)}" stroke="rgba(59,130,246,0.9)" stroke-width="0.65" stroke-dasharray="2 1.8"/>
    <line x1="0" y1="${eyeY.toFixed(2)}" x2="100" y2="${eyeY.toFixed(2)}" stroke="#10b981" stroke-width="0.95" stroke-dasharray="3 1.8"/>
    <rect x="2.5" y="${(eyeY - 6.2).toFixed(2)}" width="21" height="5.4" rx="1.6" fill="rgba(16,185,129,0.92)"/>
    <text x="13" y="${(eyeY - 2.3).toFixed(2)}" text-anchor="middle" fill="#ffffff" font-size="3.4" font-family="Segoe UI, sans-serif" font-weight="700">Глаза</text>
    <text x="97.5" y="${(topY - 1.4).toFixed(2)}" text-anchor="end" fill="#ffffff" stroke="rgba(15,23,42,0.7)" stroke-width="0.4" paint-order="stroke" font-size="3.1" font-family="Segoe UI, sans-serif" font-weight="600">Макушка</text>
  `;
}

function renderIdPhotoCanvas() {
  const st = state.idStudio;
  const img = st.bgReplace && st.nobgImage ? st.nobgImage : st.origImage;
  if (!img || !els.idPhotoCanvas) return;

  const cssW = Math.max(160, Math.round(els.idCanvasFrame.clientWidth || 300));
  const cssH = Math.max(160, Math.round(els.idCanvasFrame.clientHeight || 385));
  const dpr = Math.min(2, window.devicePixelRatio || 1);

  if (els.idPhotoCanvas.width !== Math.round(cssW * dpr) || els.idPhotoCanvas.height !== Math.round(cssH * dpr)) {
    els.idPhotoCanvas.width = Math.round(cssW * dpr);
    els.idPhotoCanvas.height = Math.round(cssH * dpr);
  }

  const ctx = els.idPhotoCanvas.getContext("2d");
  if (!ctx) return;

  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.fillStyle = st.bgReplace ? st.bgColor : "#ffffff";
  ctx.fillRect(0, 0, cssW, cssH);

  // Rotated natural dimensions
  const swap = st.rotation90 === 90 || st.rotation90 === 270;
  const rotW = swap ? img.naturalHeight : img.naturalWidth;
  const rotH = swap ? img.naturalWidth : img.naturalHeight;

  const baseScale = Math.max(cssW / Math.max(1, rotW), cssH / Math.max(1, rotH));
  const effScale = baseScale * st.zoom;
  const cx = cssW * (0.5 + st.panX);
  const cy = cssH * (0.5 + st.panY);
  const totalRad = ((st.rotation90 + st.fineAngle) * Math.PI) / 180;

  const filters = [];
  if (Math.abs(st.brightness - 1) >= 0.01) filters.push(`brightness(${st.brightness.toFixed(2)})`);
  if (Math.abs(st.contrast - 1) >= 0.01) filters.push(`contrast(${st.contrast.toFixed(2)})`);
  if (st.colorMode === "grayscale") filters.push("grayscale(1)");
  ctx.filter = filters.length > 0 ? filters.join(" ") : "none";

  ctx.translate(cx, cy);
  ctx.rotate(totalRad);
  ctx.scale(effScale, effScale);
  ctx.drawImage(img, -img.naturalWidth / 2, -img.naturalHeight / 2);
  ctx.restore();

  // Live soft white corner preview (matches Pillow _apply_corner_fade)
  if (st.cornerCut === "right" || st.cornerCut === "left") {
    ctx.save();
    ctx.scale(dpr, dpr);
    const gx = st.cornerCut === "right" ? cssW : 0;
    const gy = cssH;
    const r = cssW * 0.3;
    const grad = ctx.createRadialGradient(gx, gy, r * 0.45, gx, gy, r);
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(0.75, "rgba(255,255,255,0.92)");
    grad.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, cssW, cssH);
    ctx.restore();
  }

  updateIdQualityBadge(rotW, rotH);
}

function updateIdQualityBadge(rotW, rotH) {
  const fileInfo = state.files.find((f) => f.id === state.idStudio.fileId);
  const swap = state.idStudio.rotation90 === 90 || state.idStudio.rotation90 === 270;
  const srcW = fileInfo?.width && fileInfo?.height ? (swap ? fileInfo.height : fileInfo.width) : rotW;
  const srcH = fileInfo?.width && fileInfo?.height ? (swap ? fileInfo.width : fileInfo.height) : rotH;

  const preset = getActiveIdPreset();
  const targetDpi = Number(els.optIdDpi.value) || 300;
  const targetW = (preset.width_mm * targetDpi) / 25.4;
  const targetH = (preset.height_mm * targetDpi) / 25.4;

  // Source pixels covered across frame width
  const frameAspect = preset.width_mm / preset.height_mm;
  const srcAspect = srcW / Math.max(1, srcH);
  const visibleSrcW = srcAspect > frameAspect ? (srcH * frameAspect) / state.idStudio.zoom : srcW / state.idStudio.zoom;
  const effDpi = Math.round((visibleSrcW / preset.width_mm) * 25.4);

  if (effDpi >= 260) {
    els.idPhotoQualityBadge.className = "status-pill is-done";
    els.idPhotoQualityBadge.textContent = `✓ ~${Math.min(effDpi, 999)} DPI · Отлично`;
  } else if (effDpi >= 170) {
    els.idPhotoQualityBadge.className = "status-pill is-warn";
    els.idPhotoQualityBadge.textContent = `⚠ ~${effDpi} DPI · Норм. (сильный зум)`;
  } else {
    els.idPhotoQualityBadge.className = "status-pill is-error";
    els.idPhotoQualityBadge.textContent = `⚠ ~${effDpi} DPI · Мало пикселей`;
  }
}

function computeClientIdSheetLayout(photoW, photoH, sheetSize, count, gapMm) {
  const grids = { 4: [[2, 2]], 6: [[3, 2], [2, 3]], 8: [[4, 2], [2, 4]] }[count] || [[2, 2]];
  if (sheetSize === "10x15") {
    let best = null;
    for (const [sw, sh] of [[100, 150], [150, 100]]) {
      for (const [cols, rows] of grids) {
        const bw = cols * photoW + (cols - 1) * gapMm;
        const bh = rows * photoH + (rows - 1) * gapMm;
        if (bw <= sw + 0.05 && bh <= sh + 0.05) {
          const score = Math.min(Math.max(0, (sw - bw) / 2), Math.max(0, (sh - bh) / 2));
          if (!best || score > best.score) {
            best = { score, sw, sh, cols, rows, ox: Math.max(0, (sw - bw) / 2), oy: Math.max(0, (sh - bh) / 2) };
          }
        }
      }
    }
    return best;
  }
  const sw = 210, sh = 297;
  for (const [cols, rows] of grids) {
    const bw = cols * photoW + (cols - 1) * gapMm;
    const bh = rows * photoH + (rows - 1) * gapMm;
    if (bw <= sw - 12 && bh <= sh - 16) {
      return { sw, sh, cols, rows, ox: (sw - bw) / 2, oy: Math.min(14, Math.max(8, (sh - bh) / 2)) };
    }
  }
  return null;
}

function updateIdSheetPreview(autoSwitchA4 = false) {
  const p = getActiveIdPreset();
  let sheetSize = els.optIdSheetSize.value;
  const count = Number(els.optIdCount.value) || 6;
  const gapMm = Number(els.optIdGapMm.value) || 0;

  let layout = computeClientIdSheetLayout(p.width_mm, p.height_mm, sheetSize, count, gapMm);
  let noteText = `Масштаб 1:1 (${p.width_mm}×${p.height_mm} мм)`;

  if (!layout && sheetSize === "10x15" && autoSwitchA4) {
    sheetSize = "a4";
    els.optIdSheetSize.value = "a4";
    layout = computeClientIdSheetLayout(p.width_mm, p.height_mm, "a4", count, gapMm);
    noteText = `Авто-переход на A4: ${count} фото ${p.name} не помещаются на 10×15 в масштабе 1:1`;
  } else if (layout && sheetSize === "a4" && !computeClientIdSheetLayout(p.width_mm, p.height_mm, "10x15", count, gapMm)) {
    noteText = `Масштаб 1:1 · для ${count} фото ${p.name} нужен лист A4`;
  }

  const svg = els.idSheetPreviewSvg;
  if (!layout) {
    els.idSheetLayoutTitle.textContent = "Не помещается на лист";
    els.idSheetLayoutNote.textContent = "Выберите лист A4 или уменьшите количество/зазор";
    svg.innerHTML = "";
    syncIdStudioButtons();
    return;
  }

  els.idSheetLayoutTitle.textContent = `Лист ${layout.sw}×${layout.sh} мм · сетка ${layout.cols}×${layout.rows}`;
  els.idSheetLayoutNote.textContent = noteText;

  svg.setAttribute("viewBox", `0 0 ${layout.sw} ${layout.sh}`);
  const parts = [
    `<rect x="0.6" y="0.6" width="${layout.sw - 1.2}" height="${layout.sh - 1.2}" rx="2" fill="#ffffff" stroke="#94a3b8" stroke-width="1.4"/>`,
  ];
  for (let i = 0; i < count; i++) {
    const r = Math.floor(i / layout.cols);
    const c = i % layout.cols;
    const x = layout.ox + c * (p.width_mm + gapMm);
    const y = layout.oy + r * (p.height_mm + gapMm);
    parts.push(
      `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${p.width_mm}" height="${p.height_mm}" fill="#dbeafe" stroke="#2563eb" stroke-width="1.1"/>`,
    );
  }
  svg.innerHTML = parts.join("");
  syncIdStudioButtons();
}

function syncBgSwatchSelection() {
  const st = state.idStudio;
  for (const btn of document.querySelectorAll(".bg-swatch")) {
    const isOrig = btn.dataset.bgMode === "original";
    const active = isOrig
      ? !st.bgReplace
      : st.bgReplace && (btn.dataset.bgColor || "").toUpperCase() === st.bgColor.toUpperCase();
    btn.setAttribute("aria-checked", active ? "true" : "false");
  }
}

function syncIdStudioButtons() {
  const st = state.idStudio;
  const hasImg = Boolean(st.fileId && st.origImage);
  const onnxOk = state.aiBgStatus ? Boolean(state.aiBgStatus.onnx_available) : true;
  const dlBusy = Boolean(state.aiBgStatus?.downloading);

  els.btnIdRemoveBg.disabled = !hasImg || st.isRemovingBg || dlBusy || !onnxOk;
  if (st.isRemovingBg) {
    els.btnIdRemoveBg.textContent = "ИИ вырезает фон…";
  } else if (st.nobgImage && st.nobgModelId === st.bgModelId) {
    els.btnIdRemoveBg.textContent = "✓ Фон вырезан (повторить)";
  } else {
    els.btnIdRemoveBg.textContent = "Убрать и заменить фон (ИИ)";
  }

  const p = getActiveIdPreset();
  const sheetSize = els.optIdSheetSize.value;
  const count = Number(els.optIdCount.value) || 6;
  const gapMm = Number(els.optIdGapMm.value) || 0;
  const fits = Boolean(computeClientIdSheetLayout(p.width_mm, p.height_mm, sheetSize, count, gapMm));

  els.btnIdPhotoGenerate.disabled = !hasImg || !fits || st.isGenerating || st.isRemovingBg;
  if (st.isGenerating) {
    els.btnIdPhotoGenerateLabel.textContent = "Собираем лист…";
  } else if (!hasImg) {
    els.btnIdPhotoGenerateLabel.textContent = "Загрузите фотографию";
  } else if (!fits) {
    els.btnIdPhotoGenerateLabel.textContent = "Выберите лист A4 или меньше фото";
  } else {
    const sheetTxt = sheetSize === "10x15" ? "10×15" : "A4";
    const fmtTxt = els.optIdOutputFormat.value.toUpperCase().replace("BOTH", "PDF+JPG");
    els.btnIdPhotoGenerateLabel.textContent = `Собрать лист (${count} фото ${p.name} · ${sheetTxt} · ${fmtTxt})`;
  }
}

async function runIdStudioRemoveBg(targetBgColor = null) {
  const st = state.idStudio;
  if (!st.fileId || st.isRemovingBg) return;

  const modelId = els.idAiModelSelect.value || st.bgModelId || "silueta";
  st.bgModelId = modelId;
  if (targetBgColor) st.bgColor = targetBgColor;

  if (st.nobgImage && st.nobgModelId === modelId) {
    st.bgReplace = true;
    syncBgSwatchSelection();
    renderIdPhotoCanvas();
    syncIdStudioButtons();
    return;
  }

  st.isRemovingBg = true;
  syncIdStudioButtons();
  try {
    const res = await fetch("/api/id-photo/remove-bg", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_id: st.fileId, model_id: modelId }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Не удалось удалить фон");
    }
    if (data.ai_bg) applyAiBgStatus(data.ai_bg);
    const cutout = await loadImageElement(data.preview_url);
    st.nobgImage = cutout;
    st.nobgModelId = modelId;
    st.bgReplace = true;
    syncBgSwatchSelection();
    renderIdPhotoCanvas();
    showToast(
      data.cached ? "Фон заменён (из кэша)" : `Фон убран ИИ за ${formatDuration(data.duration_ms || 0)}`,
      "success",
    );
  } catch (err) {
    showToast(err.message || "Ошибка удаления фона", "error");
  } finally {
    st.isRemovingBg = false;
    syncIdStudioButtons();
  }
}

async function handleIdPhotoGenerateSubmit(event) {
  event.preventDefault();
  const st = state.idStudio;
  if (!st.fileId || st.isGenerating) return;

  st.isGenerating = true;
  els.idPhotoResultBox.hidden = true;
  syncIdStudioButtons();

  const payload = {
    file_id: st.fileId,
    preset_id: st.presetId,
    rotation_90: st.rotation90,
    fine_angle: Number(st.fineAngle) || 0,
    zoom: Number(st.zoom) || 1,
    pan_x: Number(st.panX) || 0,
    pan_y: Number(st.panY) || 0,
    brightness: Number(st.brightness) || 1,
    contrast: Number(st.contrast) || 1,
    color_mode: st.colorMode,
    corner_cut: st.cornerCut,
    bg_replace: Boolean(st.bgReplace),
    bg_color: st.bgColor,
    bg_model_id: st.bgModelId,
    sheet_size: els.optIdSheetSize.value,
    count: Number(els.optIdCount.value) || 6,
    gap_mm: Number(els.optIdGapMm.value) || 0,
    cut_lines: els.optIdCutLines.checked,
    cut_style: els.optIdCutStyle.value,
    output_format: els.optIdOutputFormat.value,
    dpi: Number(els.optIdDpi.value) || 300,
    include_single_digital: els.optIdIncludeSingle.checked,
  };

  try {
    const res = await fetch("/api/id-photo/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Не удалось собрать лист фото на документы");
    }
    st.lastResult = data;
    els.idResultTitle.textContent = `Готово: ${data.primary.name}`;
    const extraCount = data.outputs.length > 1 ? ` · всего файлов: ${data.outputs.length}` : "";
    els.idResultSummary.textContent = `${data.sheet_summary} · ${formatBytes(data.primary.size_bytes)} · ${formatDuration(data.duration_ms)}${extraCount}`;

    els.btnIdResultSave.href = data.primary.download_url;
    els.btnIdResultSave.download = data.primary.name;
    els.btnIdResultSave.textContent = hasDesktopApi() ? "Сохранить как…" : "Скачать";
    els.idPhotoResultBox.hidden = false;
    els.idPhotoResultBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
    showToast(`Лист готов за ${formatDuration(data.duration_ms)}!`, "success");
  } catch (err) {
    showToast(err.message || "Ошибка генерации листа", "error");
  } finally {
    st.isGenerating = false;
    syncIdStudioButtons();
  }
}

async function openIdPhotoStudio(preferredFileId = null) {
  if (!state.idPhotoPresets.length) {
    showToast("Студия ещё инициализируется, повторите через секунду");
    return;
  }
  renderIdPhotoPresetButtons();
  populateIdPhotoFileSelect();
  updateIdSheetPreview(true);

  if (!els.idPhotoDialog.open) {
    els.idPhotoDialog.showModal();
  }

  const images = state.files.filter((f) => f.category === "image");
  const targetId =
    preferredFileId ||
    (state.idStudio.fileId && images.some((f) => f.id === state.idStudio.fileId)
      ? state.idStudio.fileId
      : images[0]?.id || null);

  if (targetId !== state.idStudio.fileId || !state.idStudio.origImage) {
    await selectIdStudioFile(targetId);
  } else {
    updateIdCanvasAspectAndGuides();
    renderIdPhotoCanvas();
    syncIdStudioButtons();
  }
}

async function uploadAndLoadIntoIdStudio(fileList) {
  const beforeIds = new Set(state.files.map((f) => f.id));
  await uploadFileList(fileList);
  const newestImg = [...state.files].reverse().find((f) => f.category === "image" && !beforeIds.has(f.id));
  if (newestImg) {
    await selectIdStudioFile(newestImg.id);
  }
}

function wireIdPhotoStudioEvents() {
  wireDialogFallbacks(els.idPhotoDialog);

  els.btnOpenIdPhoto.addEventListener("click", () => openIdPhotoStudio());

  els.idPhotoFileSelect.addEventListener("change", () => {
    selectIdStudioFile(els.idPhotoFileSelect.value || null);
  });

  const triggerUpload = () => els.idPhotoFileInput.click();
  els.btnIdPhotoUpload.addEventListener("click", triggerUpload);
  els.btnIdEmptyUpload.addEventListener("click", triggerUpload);
  els.idPhotoFileInput.addEventListener("change", async () => {
    if (els.idPhotoFileInput.files?.length) {
      await uploadAndLoadIntoIdStudio(els.idPhotoFileInput.files);
      els.idPhotoFileInput.value = "";
    }
  });

  els.btnIdPhotoPaste.addEventListener("click", async () => {
    const beforeIds = new Set(state.files.map((f) => f.id));
    await pasteFromClipboardButton();
    const newestImg = [...state.files].reverse().find((f) => f.category === "image" && !beforeIds.has(f.id));
    if (newestImg) await selectIdStudioFile(newestImg.id);
  });

  // Drop image directly onto stage inside studio
  els.idStageWrap.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    e.stopPropagation();
    els.idStageWrap.classList.add("is-dragover");
  });
  els.idStageWrap.addEventListener("dragleave", () => {
    els.idStageWrap.classList.remove("is-dragover");
  });
  els.idStageWrap.addEventListener("drop", async (e) => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    e.stopPropagation();
    state.dragCounter = 0;
    els.globalDropOverlay.hidden = true;
    els.idStageWrap.classList.remove("is-dragover");
    await uploadAndLoadIntoIdStudio(e.dataTransfer.files);
  });

  // Pointer Events drag-to-pan with setPointerCapture (Modern Web Guidance)
  const canvas = els.idPhotoCanvas;
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !state.idStudio.origImage) return;
    state.idStudio.panStartX = e.clientX;
    state.idStudio.panStartY = e.clientY;
    state.idStudio.startPanX = state.idStudio.panX;
    state.idStudio.startPanY = state.idStudio.panY;
    canvas.setPointerCapture(e.pointerId);
    canvas.classList.add("is-panning");
  });

  canvas.addEventListener("pointermove", (e) => {
    if (!canvas.hasPointerCapture(e.pointerId)) return;
    const rect = els.idCanvasFrame.getBoundingClientRect();
    const dx = (e.clientX - state.idStudio.panStartX) / Math.max(1, rect.width);
    const dy = (e.clientY - state.idStudio.panStartY) / Math.max(1, rect.height);
    state.idStudio.panX = Math.max(-1.5, Math.min(1.5, state.idStudio.startPanX + dx));
    state.idStudio.panY = Math.max(-1.5, Math.min(1.5, state.idStudio.startPanY + dy));
    renderIdPhotoCanvas();
  });

  canvas.addEventListener("lostpointercapture", () => {
    canvas.classList.remove("is-panning");
  });

  // Mouse wheel smooth zoom
  canvas.addEventListener(
    "wheel",
    (e) => {
      if (!state.idStudio.origImage) return;
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.08 : -0.08;
      setIdStudioZoom(state.idStudio.zoom + delta);
    },
    { passive: false },
  );

  // Keyboard arrow nudging & +/- zoom accessibility
  canvas.addEventListener("keydown", (e) => {
    if (!state.idStudio.origImage) return;
    const step = e.shiftKey ? 0.04 : 0.012;
    let moved = "";
    if (e.key === "ArrowLeft") { state.idStudio.panX = Math.max(-1.5, state.idStudio.panX - step); moved = "влево"; }
    else if (e.key === "ArrowRight") { state.idStudio.panX = Math.min(1.5, state.idStudio.panX + step); moved = "вправо"; }
    else if (e.key === "ArrowUp") { state.idStudio.panY = Math.max(-1.5, state.idStudio.panY - step); moved = "вверх"; }
    else if (e.key === "ArrowDown") { state.idStudio.panY = Math.min(1.5, state.idStudio.panY + step); moved = "вниз"; }
    else if (e.key === "+" || e.key === "=") { setIdStudioZoom(state.idStudio.zoom + 0.1); moved = "приближено"; }
    else if (e.key === "-") { setIdStudioZoom(state.idStudio.zoom - 0.1); moved = "отдалено"; }
    else return;
    e.preventDefault();
    renderIdPhotoCanvas();
    if (els.idPhotoAnnounce) els.idPhotoAnnounce.textContent = `Фото сдвинуто ${moved}`;
  });

  function setIdStudioZoom(val) {
    const clamped = Math.max(1, Math.min(4.5, Math.round(val * 50) / 50));
    state.idStudio.zoom = clamped;
    els.optIdZoom.value = String(clamped);
    els.idZoomOutput.textContent = `${Math.round(clamped * 100)}%`;
    updateRangeProgress(els.optIdZoom);
    renderIdPhotoCanvas();
  }

  els.optIdZoom.addEventListener("input", () => setIdStudioZoom(Number(els.optIdZoom.value) || 1));
  els.btnIdZoomIn.addEventListener("click", () => setIdStudioZoom(state.idStudio.zoom + 0.12));
  els.btnIdZoomOut.addEventListener("click", () => setIdStudioZoom(state.idStudio.zoom - 0.12));

  els.optIdAngle.addEventListener("input", () => {
    state.idStudio.fineAngle = Number(els.optIdAngle.value) || 0;
    els.idAngleOutput.textContent = `${state.idStudio.fineAngle.toFixed(1)}°`;
    updateRangeProgress(els.optIdAngle);
    renderIdPhotoCanvas();
  });

  els.optIdBrightness.addEventListener("input", () => {
    state.idStudio.brightness = Number(els.optIdBrightness.value) || 1;
    els.idBrightnessOutput.textContent = `${Math.round(state.idStudio.brightness * 100)}%`;
    updateRangeProgress(els.optIdBrightness);
    renderIdPhotoCanvas();
  });

  els.optIdContrast.addEventListener("input", () => {
    state.idStudio.contrast = Number(els.optIdContrast.value) || 1;
    els.idContrastOutput.textContent = `${Math.round(state.idStudio.contrast * 100)}%`;
    updateRangeProgress(els.optIdContrast);
    renderIdPhotoCanvas();
  });

  els.optIdCornerCut.addEventListener("change", () => {
    state.idStudio.cornerCut = els.optIdCornerCut.value;
    renderIdPhotoCanvas();
  });

  els.optIdColorMode.addEventListener("change", () => {
    state.idStudio.colorMode = els.optIdColorMode.value;
    renderIdPhotoCanvas();
  });

  els.btnIdRotLeft.addEventListener("click", () => {
    state.idStudio.rotation90 = (state.idStudio.rotation90 + 270) % 360;
    renderIdPhotoCanvas();
  });

  els.btnIdRotRight.addEventListener("click", () => {
    state.idStudio.rotation90 = (state.idStudio.rotation90 + 90) % 360;
    renderIdPhotoCanvas();
  });

  els.btnIdResetPose.addEventListener("click", () => resetIdStudioPose(true));

  els.optIdShowGuides.addEventListener("change", () => {
    state.idStudio.showGuides = els.optIdShowGuides.checked;
    els.idPhotoGuidesSvg.hidden = !state.idStudio.showGuides;
  });

  // AI model & background color swatches
  els.idAiModelSelect.addEventListener("change", () => {
    state.idStudio.bgModelId = els.idAiModelSelect.value;
    syncIdStudioButtons();
  });

  els.btnIdRemoveBg.addEventListener("click", () => runIdStudioRemoveBg(state.idStudio.bgColor || "#FFFFFF"));

  for (const btn of document.querySelectorAll(".bg-swatch")) {
    btn.addEventListener("click", () => {
      if (btn.dataset.bgMode === "original") {
        state.idStudio.bgReplace = false;
        syncBgSwatchSelection();
        renderIdPhotoCanvas();
      } else {
        const col = btn.dataset.bgColor || "#FFFFFF";
        state.idStudio.bgColor = col;
        if (state.idStudio.nobgImage && state.idStudio.nobgModelId === state.idStudio.bgModelId) {
          state.idStudio.bgReplace = true;
          syncBgSwatchSelection();
          renderIdPhotoCanvas();
        } else {
          runIdStudioRemoveBg(col);
        }
      }
    });
  }

  // Sheet layout reactive preview
  els.optIdSheetSize.addEventListener("change", () => updateIdSheetPreview(false));
  els.optIdCount.addEventListener("change", () => updateIdSheetPreview(true));
  els.optIdGapMm.addEventListener("change", () => updateIdSheetPreview(false));
  els.optIdOutputFormat.addEventListener("change", syncIdStudioButtons);
  els.optIdDpi.addEventListener("change", () => renderIdPhotoCanvas());

  els.idPhotoForm.addEventListener("submit", handleIdPhotoGenerateSubmit);

  // Result buttons inside studio
  els.btnIdResultOpen.addEventListener("click", () => {
    const r = state.idStudio.lastResult;
    if (r?.primary) openConvertedFile(r.job_id, r.primary.rel_path);
  });

  els.btnIdResultPreview.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const r = state.idStudio.lastResult;
    if (!r?.primary) return;
    // Open preview on next animation frame so closedby="any" on #idPhotoDialog never light-dismisses it
    requestAnimationFrame(() => {
      openPreviewModal({
        title: r.primary.name,
        meta: r.sheet_summary,
        url: r.primary.preview_url,
        downloadUrl: r.primary.download_url,
        relPath: r.primary.rel_path,
        isPdf: r.primary.ext === "pdf",
        pdfJobId: r.job_id,
        pdfRelPath: r.primary.ext === "pdf" ? r.primary.rel_path : null,
      });
    });
  });

  els.btnIdResultSave.addEventListener("click", (e) => {
    const r = state.idStudio.lastResult;
    if (r?.primary) handleArtifactSaveClick(e, r.job_id, r.primary.rel_path, r.primary.name);
  });

  els.btnIdResultFolder.addEventListener("click", async () => {
    const r = state.idStudio.lastResult;
    if (!r?.job_id) return;
    try {
      const resp = await fetch(`/api/jobs/${encodeURIComponent(r.job_id)}/open-folder`, { method: "POST" });
      if (resp.ok) showToast("Папка открыта в Проводнике");
    } catch {}
  });
}

// ---------- Preview Modal ----------

async function openPreviewModal({
  title,
  meta,
  url = null,
  downloadUrl = null,
  relPath = null,
  isPdf = false,
  pdfJobId = null,
  pdfRelPath = null,
  pdfUploadId = null,
  pdfPageCount = null,
}) {
  const token = ++state.previewToken;
  els.previewDialogTitle.textContent = title;
  els.previewDialogMeta.textContent = meta || "";

  if (downloadUrl) {
    els.previewDownloadLink.hidden = false;
    els.previewDownloadLink.href = downloadUrl;
    els.previewDownloadLink.download = title;
    els.previewDownloadLink.dataset.jobId = pdfJobId || state.currentJob?.job_id || "";
    els.previewDownloadLink.dataset.relPath = relPath || pdfRelPath || title;
    els.previewDownloadLink.dataset.fileName = title;
  } else {
    els.previewDownloadLink.hidden = true;
  }

  els.previewDialogBody.innerHTML = "";
  if (!els.previewDialog.open) {
    els.previewDialog.showModal();
  }

  if (isPdf) {
    const loading = document.createElement("p");
    loading.className = "preview-loading";
    loading.textContent = "Загружаем листы PDF…";
    els.previewDialogBody.appendChild(loading);

    let totalPages = pdfPageCount || 0;
    if (pdfJobId && pdfRelPath) {
      try {
        const encodedRel = pdfRelPath.split("/").map(encodeURIComponent).join("/");
        const infoRes = await fetch(`/api/jobs/${encodeURIComponent(pdfJobId)}/pdf-info/${encodedRel}`);
        if (infoRes.ok) {
          const data = await infoRes.json();
          totalPages = data.pages || 0;
        }
      } catch {
        totalPages = 0;
      }
    }

    // Abort if dialog was closed or another preview was opened while fetching
    if (token !== state.previewToken || !els.previewDialog.open) return;

    els.previewDialogBody.innerHTML = "";
    if (totalPages <= 0) {
      const msg = document.createElement("p");
      msg.className = "preview-loading";
      msg.textContent = "Не удалось отрендерить страницы PDF.";
      els.previewDialogBody.appendChild(msg);
      return;
    }

    const maxShown = Math.min(totalPages, 25);
    for (let i = 0; i < maxShown; i++) {
      const fig = document.createElement("figure");
      fig.className = "pdf-sheet";

      const img = document.createElement("img");
      if (pdfJobId && pdfRelPath) {
        const encodedRel = pdfRelPath.split("/").map(encodeURIComponent).join("/");
        img.src = `/api/jobs/${encodeURIComponent(pdfJobId)}/pdf-page/${i}/${encodedRel}`;
      } else if (pdfUploadId) {
        img.src = `/api/files/${encodeURIComponent(pdfUploadId)}/pdf-page/${i}`;
      }
      img.alt = `${title} — Страница ${i + 1}`;
      img.loading = i < 2 ? "eager" : "lazy";

      const cap = document.createElement("figcaption");
      cap.textContent = `Страница ${i + 1} из ${totalPages}`;

      fig.append(img, cap);
      els.previewDialogBody.appendChild(fig);
    }

    if (totalPages > maxShown) {
      const note = document.createElement("p");
      note.className = "preview-loading";
      note.textContent = `Показаны первые ${maxShown} из ${totalPages} страниц. Скачайте файл для просмотра целиком.`;
      els.previewDialogBody.appendChild(note);
    }
  } else if (url) {
    const img = document.createElement("img");
    img.src = url;
    img.alt = title;
    els.previewDialogBody.appendChild(img);
  }
}

// ---------- Range fallback helper ----------

function updateRangeProgress(input) {
  if (!CSS.supports("accent-color", "auto")) {
    const min = Number(input.min) || 0;
    const max = Number(input.max) || 100;
    const pct = ((Number(input.value) - min) / (max - min)) * 100;
    input.style.setProperty("--progress", `${pct}%`);
  }
}

// ---------- Event Wiring ----------

function initEvents() {
  // Dialog fallbacks & close buttons
  wireDialogFallbacks(els.previewDialog);
  wireDialogFallbacks(els.settingsDialog);
  wireDialogFallbacks(els.helpDialog);
  wireDialogFallbacks(els.historyDialog);
  wireDialogFallbacks(els.savePresetDialog);
  wireDialogFallbacks(els.watchDialog);
  els.previewDialog.addEventListener("close", () => {
    els.previewDialogBody.innerHTML = "";
  });

  for (const btn of document.querySelectorAll("[data-close-dialog]")) {
    btn.addEventListener("click", () => {
      const target = document.getElementById(btn.dataset.closeDialog);
      closeDialogSmooth(target);
    });
  }

  // Color scheme radios & sync
  applyColorScheme(getStoredColorScheme(), false);
  updateSystemThemeLabel();
  systemDarkMq.addEventListener("change", updateSystemThemeLabel);
  window.addEventListener("storage", (e) => {
    if (e.key === "color-scheme") {
      applyColorScheme(e.newValue ?? "light dark", false);
    }
  });
  for (const r of document.querySelectorAll('input[name="theme_choice"]')) {
    r.addEventListener("change", () => applyColorScheme(r.value, true));
  }

  // File & folder pickers
  els.btnSelectFiles.addEventListener("click", () => els.fileInput.click());
  els.btnSelectFolder.addEventListener("click", selectInputFolder);
  els.btnAddMore.addEventListener("click", () => els.fileInput.click());
  els.btnAddFolder.addEventListener("click", selectInputFolder);
  els.btnPasteClipboard.addEventListener("click", pasteFromClipboardButton);
  els.btnClearQueue.addEventListener("click", clearQueue);

  els.fileInput.addEventListener("change", () => {
    if (els.fileInput.files?.length) {
      uploadFileList(els.fileInput.files);
      els.fileInput.value = "";
    }
  });

  els.folderInput.addEventListener("change", () => {
    if (els.folderInput.files?.length) {
      uploadFileList(els.folderInput.files);
      els.folderInput.value = "";
    }
  });

  // Drop zone + full-window drag-and-drop (ignoring internal queue reorder drags)
  const isExternalFileDrag = (dt) => {
    if (state.draggingFileIdx !== null) return false;
    const types = dt?.types ? Array.from(dt.types) : [];
    return types.includes("Files") && !types.includes("application/x-copyshift-file-idx");
  };

  window.addEventListener("dragenter", (e) => {
    if (!isExternalFileDrag(e.dataTransfer)) return;
    e.preventDefault();
    state.dragCounter += 1;
    els.globalDropOverlay.hidden = false;
  });

  window.addEventListener("dragover", (e) => {
    if (!isExternalFileDrag(e.dataTransfer)) return;
    e.preventDefault();
    els.dropZone.classList.add("is-dragover");
  });

  window.addEventListener("dragleave", (e) => {
    if (!isExternalFileDrag(e.dataTransfer)) return;
    state.dragCounter = Math.max(0, state.dragCounter - 1);
    if (state.dragCounter === 0) {
      els.globalDropOverlay.hidden = true;
      els.dropZone.classList.remove("is-dragover");
    }
  });

  window.addEventListener("drop", (e) => {
    if (state.draggingFileIdx !== null) {
      clearDragReorderState();
      return;
    }
    e.preventDefault();
    state.dragCounter = 0;
    els.globalDropOverlay.hidden = true;
    els.dropZone.classList.remove("is-dragover");

    // Capture entries & files synchronously before dataTransfer is cleared
    const items = e.dataTransfer?.items ? Array.from(e.dataTransfer.items) : [];
    const entries = items
      .map((item) => (typeof item.webkitGetAsEntry === "function" ? item.webkitGetAsEntry() : null))
      .filter(Boolean);
    const fallbackFiles = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
    if (entries.length > 0 || fallbackFiles.length > 0) {
      handleDroppedDataTransfer(entries, fallbackFiles);
    }
  });

  // Global Ctrl+V paste & Ctrl+Enter convert
  window.addEventListener("paste", async (e) => {
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) {
      const hasFile = Array.from(e.clipboardData?.items || []).some((i) => i.kind === "file");
      if (!hasFile) return;
    }
    const beforeIds = new Set(state.files.map((f) => f.id));
    const pasted = await handleClipboardPaste(e.clipboardData);
    if (pasted && els.idPhotoDialog.open) {
      const newestImg = [...state.files].reverse().find((f) => f.category === "image" && !beforeIds.has(f.id));
      if (newestImg) await selectIdStudioFile(newestImg.id);
    }
  });

  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key === "Enter" && !els.btnConvert.disabled) {
      runConversion();
    } else if (e.key === "F1") {
      e.preventDefault();
      if (!els.helpDialog.open) els.helpDialog.showModal();
    }
  });

  els.btnResetOptions.addEventListener("click", resetConversionOptions);
  els.btnToggleMoreFormats.addEventListener("click", () => {
    const nextOpen = els.moreFormatsGrid.hidden;
    els.moreFormatsGrid.hidden = !nextOpen;
    els.btnToggleMoreFormats.setAttribute("aria-expanded", nextOpen ? "true" : "false");
  });

  // Controls
  els.optSheetLayout.addEventListener("change", () => {
    const layout = els.optSheetLayout.value;
    els.sheetLayoutExtras.hidden = layout === "single";
    if (layout !== "single") {
      els.optMergePdf.checked = true;
      els.mergedNameWrap.hidden = false;
      if (layout === "passport_a4") {
        els.optMergedFilename.value = "Паспорт_A4";
        els.optRepeatSingle.checked = false;
      } else if (layout === "grid_2x2_a4") {
        els.optMergedFilename.value = "Фото_4_на_A4";
        els.optRepeatSingle.checked = true;
        els.optCutLines.checked = true;
      } else if (layout === "grid_2x3_a4") {
        els.optMergedFilename.value = "Фото_6_на_A4";
        els.optRepeatSingle.checked = true;
        els.optCutLines.checked = true;
      }
    }
    setActivePresetHighlight(null);
    renderFileList();
    syncControlPanelContext();
    updateConvertButton();
  });

  els.optMergePdf.addEventListener("change", () => {
    if (!els.optMergePdf.checked && els.optSheetLayout.value !== "single") {
      els.optSheetLayout.value = "single";
      els.sheetLayoutExtras.hidden = true;
    }
    els.mergedNameWrap.hidden = !els.optMergePdf.checked;
    setActivePresetHighlight(null);
    renderFileList();
    syncControlPanelContext();
    updateConvertButton();
  });

  els.optQuality.addEventListener("input", () => {
    els.qualityOutput.textContent = `${els.optQuality.value}%`;
    updateRangeProgress(els.optQuality);
    setActivePresetHighlight(null);
    syncControlPanelContext();
  });
  updateRangeProgress(els.optQuality);

  els.optResizePreset.addEventListener("change", () => {
    els.customSizeFields.hidden = els.optResizePreset.value !== "custom";
    setActivePresetHighlight(null);
    syncControlPanelContext();
  });

  // Clear preset highlight when user tweaks any manual parameter
  for (const ctrl of [
    els.optColorMode,
    els.optPageSize,
    els.optMarginMm,
    els.optFitMode,
    els.optPdfCompress,
    els.optPageRange,
    els.optSplitPages,
    els.optFitExcel,
    els.optRotation,
    els.optMultipageTiff,
    els.optSheetGapMm,
    els.optCutLines,
    els.optAutoRotateLayout,
    els.optRepeatSingle,
  ]) {
    ctrl.addEventListener("change", () => {
      setActivePresetHighlight(null);
      syncControlPanelContext();
    });
  }
  for (const r of document.querySelectorAll('input[name="dpi"]')) {
    r.addEventListener("change", () => {
      setActivePresetHighlight(null);
      syncControlPanelContext();
    });
  }
  syncControlPanelContext();

  els.convertForm.addEventListener("submit", runConversion);

  // Primary download & Open/Print buttons
  els.btnDownloadPrimary.addEventListener("click", (e) => {
    const ds = els.btnDownloadPrimary.dataset;
    if (ds.jobId && ds.relPath) {
      handleArtifactSaveClick(e, ds.jobId, ds.relPath, ds.fileName || ds.relPath);
    }
  });

  els.previewDownloadLink.addEventListener("click", (e) => {
    const ds = els.previewDownloadLink.dataset;
    if (ds.jobId && ds.relPath) {
      handleArtifactSaveClick(e, ds.jobId, ds.relPath, ds.fileName || ds.relPath);
    }
  });

  els.btnOpenPrimaryFile.addEventListener("click", () => {
    const ds = els.btnOpenPrimaryFile.dataset;
    if (ds.jobId && ds.relPath) {
      openConvertedFile(ds.jobId, ds.relPath);
    }
  });

  // Preview primary result button
  els.btnPreviewPrimary.addEventListener("click", () => {
    const ds = els.btnPreviewPrimary.dataset;
    if (!ds.previewUrl && !ds.pdfJobId) return;
    openPreviewModal({
      title: ds.previewTitle || "Результат",
      meta: ds.previewMeta || "",
      url: ds.previewUrl || null,
      downloadUrl: ds.previewDownload || null,
      relPath: ds.relPath || ds.pdfRelPath || null,
      isPdf: ds.previewIsPdf === "true",
      pdfJobId: ds.pdfJobId || null,
      pdfRelPath: ds.pdfRelPath || null,
    });
  });

  // Windows Explorer folder openers & Settings
  els.btnOpenJobFolder.addEventListener("click", async () => {
    if (!state.currentJob?.job_id) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(state.currentJob.job_id)}/open-folder`, { method: "POST" });
      if (res.ok) showToast("Папка открыта в Проводнике");
      else showToast("Папка не найдена или уже очищена", "error");
    } catch {
      showToast("Не удалось открыть папку", "error");
    }
  });

  const openRootFolder = async () => {
    try {
      const res = await fetch("/api/open-output-root", { method: "POST" });
      if (res.ok) showToast("Папка выдачи открыта в Проводнике");
      else showToast("Не удалось открыть папку выдачи", "error");
    } catch {
      showToast("Не удалось открыть папку выдачи", "error");
    }
  };
  els.btnOpenOutputRoot.addEventListener("click", openRootFolder);
  els.btnSettingsOpenRoot.addEventListener("click", openRootFolder);

  els.btnChangeOutputRoot.addEventListener("click", async () => {
    if (!hasDesktopApi() || !window.pywebview.api.choose_output_folder) return;
    try {
      const res = await window.pywebview.api.choose_output_folder();
      if (res?.ok && res.path) {
        els.outputRootPath.textContent = res.path;
        showToast(
          res.watch_paused
            ? "Папка выдачи обновлена (автопапка приостановлена из-за пересечения путей)"
            : "Папка выдачи обновлена",
          res.watch_paused ? "info" : "success",
        );
      } else if (res && !res.cancelled && res.error) {
        showToast(res.error, "error");
      }
    } catch {
      showToast("Не удалось изменить папку выдачи", "error");
    }
  });

  window.addEventListener("pywebviewready", syncDesktopModeUi);
  syncDesktopModeUi();

  window.addEventListener("beforeunload", () => {
    stopJobTracking();
    if (state.appEventSource) {
      state.appEventSource.close();
      state.appEventSource = null;
    }
  });

  // Custom presets, Shift History, Watch Folder, Help & Settings triggers
  els.btnSavePreset.addEventListener("click", openSavePresetModal);
  els.savePresetForm.addEventListener("submit", handleSavePresetSubmit);

  els.btnOpenHistory.addEventListener("click", async () => {
    await loadHistory().catch(() => {});
    els.historyDialog.showModal();
  });
  els.btnClearHistory.addEventListener("click", clearAllHistory);

  els.btnOpenWatch.addEventListener("click", openWatchModal);
  els.watchForm.addEventListener("submit", handleWatchFormSubmit);
  els.btnPickWatchDir.addEventListener("click", async () => {
    if (!hasDesktopApi() || !window.pywebview.api.choose_watch_folder) return;
    try {
      const res = await window.pywebview.api.choose_watch_folder();
      if (res?.ok && res.path) {
        els.watchDirInput.value = res.path;
      } else if (res && !res.cancelled && res.error) {
        showToast(res.error, "error");
      }
    } catch {
      showToast("Не удалось выбрать папку", "error");
    }
  });
  els.btnOpenWatchDir.addEventListener("click", async () => {
    try {
      const r = await fetch("/api/watch/open-folder", { method: "POST" });
      if (r.ok) showToast("Входящая папка открыта в Проводнике");
      else {
        const err = await r.json().catch(() => ({}));
        showToast(err.detail || "Сначала выберите и примените папку", "error");
      }
    } catch {
      showToast("Не удалось открыть папку", "error");
    }
  });
  els.btnWatchOpenHistory.addEventListener("click", async () => {
    await closeDialogSmooth(els.watchDialog);
    await loadHistory().catch(() => {});
    els.historyDialog.showModal();
  });

  els.btnOpenHelp.addEventListener("click", () => els.helpDialog.showModal());
  els.btnOpenSettings.addEventListener("click", () => els.settingsDialog.showModal());
  wireIdPhotoStudioEvents();
  els.btnUpdatePill.addEventListener("click", () => {
    els.settingsDialog.showModal();
    els.updateStatusCard?.scrollIntoView({ behavior: "smooth", block: "center" });
  });
  els.btnCheckUpdates.addEventListener("click", checkUpdatesManual);
  els.btnInstallUpdate.addEventListener("click", installGitHubUpdate);
  els.optCheckUpdatesOnStart.addEventListener("change", async () => {
    try {
      const res = await fetch("/api/updates/prefs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ check_on_start: els.optCheckUpdatesOnStart.checked }),
      });
      if (res.ok) {
        const data = await res.json();
        applyUpdateStatus(data);
      }
    } catch {}
  });

  els.btnCleanupOutputs.addEventListener("click", async () => {
    try {
      const res = await fetch("/api/cleanup", { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        showToast(`Очищено папок выдачи: ${data.removed}`, "success");
      } else {
        showToast("Не удалось очистить папку выдачи", "error");
      }
    } catch {
      showToast("Ошибка при очистке папки выдачи", "error");
    }
  });
}

// ---------- Boot ----------

initEvents();
loadCapabilities().catch((err) => {
  els.engineBadgeText.textContent = "Ошибка сервера";
  showToast(err.message || "Ошибка инициализации", "error");
});
