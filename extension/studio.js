import {
  CURATED_VOICES,
  DEFAULT_VOICE_ID,
  getGroupedVoices,
  getVoiceById,
} from "./shared/voices.js";
import { analyzeTranscript, parseDroppedFile } from "./shared/transcript.js";
import {
  DEFAULT_BRIDGE_URL,
  checkHealth,
  ensureBridgeRunning,
  fetchVoicePreviewUrl,
  getDownloadUrl,
  normalizeBaseUrl,
  pollJob,
  startJob,
  synthesizeWithCloudApi,
} from "./shared/api.js";

const STORAGE_KEYS = {
  SETTINGS: "swaramp3_settings_v1",
  RECENT: "swaramp3_recent_v1",
  SELECTED_VOICE: "swaramp3_voice_v1",
  DRAFT_TEXT: "swaramp3_draft_v1",
};

const SAMPLE_TELUGU =
  "నమస్కారం! స్వర ఎంపీ3 వాయిస్ స్టూడియోకు స్వాగతం. మీరు తెలుగు లేదా ఇంగ్లీష్ ట్రాన్స్‌క్రిప్ట్‌ను ఇక్కడ ఉంచి, స్పష్టమైన స్టూడియో వాయిస్‌లో ఎంపీ3 ఆడియోగా సులభంగా మార్చుకోవచ్చు.";

const SAMPLE_ENGLISH =
  "Welcome to SwaraMP3 Voice Press Studio. Paste any lecture notes, article, or subtitle transcript here to render natural, broadcast-ready MP3 audio in seconds.";

const DEFAULT_SETTINGS = {
  mode: "local_bridge",
  bridgeUrl: DEFAULT_BRIDGE_URL,
  cloudProvider: "openai",
  cloudApiKey: "",
  cloudEndpoint: "",
};

const state = {
  mode: document.body?.dataset?.mode === "popup" ? "popup" : "studio",
  selectedVoiceId: DEFAULT_VOICE_ID,
  bridgeState: "waking",
  isConverting: false,
  settings: { ...DEFAULT_SETTINGS },
  recentExports: [],
  activePreview: {
    voiceId: null,
    audio: null,
    objectUrl: null,
    loadingVoiceId: null,
  },
  currentOutput: {
    url: null,
    filename: "swaramp3-output.mp3",
    isBlob: false,
  },
};

const el = {
  bridgeStatusBtn: document.getElementById("bridgeStatusBtn"),
  bridgeStatusText: document.getElementById("bridgeStatusText"),
  grabPageBtn: document.getElementById("grabPageBtn"),
  openSidePanelBtn: document.getElementById("openSidePanelBtn"),
  openStudioTabBtn: document.getElementById("openStudioTabBtn"),

  dropZone: document.getElementById("dropZone"),
  browseFileBtn: document.getElementById("browseFileBtn"),
  fileInput: document.getElementById("fileInput"),
  transcriptInput: document.getElementById("transcriptInput"),
  sampleTeluguBtn: document.getElementById("sampleTeluguBtn"),
  sampleEnglishBtn: document.getElementById("sampleEnglishBtn"),
  clearTextBtn: document.getElementById("clearTextBtn"),

  wordCount: document.getElementById("wordCount"),
  charCount: document.getElementById("charCount"),
  chunkCount: document.getElementById("chunkCount"),
  scriptBadge: document.getElementById("scriptBadge"),
  stripSubtitlesChk: document.getElementById("stripSubtitlesChk"),

  mismatchNotice: document.getElementById("mismatchNotice"),
  mismatchText: document.getElementById("mismatchText"),
  errorNotice: document.getElementById("errorNotice"),

  speedRange: document.getElementById("speedRange"),
  speedValue: document.getElementById("speedValue"),
  filenameInput: document.getElementById("filenameInput"),
  normalizeChk: document.getElementById("normalizeChk"),

  teluguVoiceGrid: document.getElementById("teluguVoiceGrid"),
  englishVoiceGrid: document.getElementById("englishVoiceGrid"),
  convertBtn: document.getElementById("convertBtn"),

  progressBox: document.getElementById("progressBox"),
  progressLabel: document.getElementById("progressLabel"),
  progressPercent: document.getElementById("progressPercent"),
  progressFill: document.getElementById("progressFill"),

  outputPanel: document.getElementById("outputPanel"),
  outputFilenameLabel: document.getElementById("outputFilenameLabel"),
  resultAudio: document.getElementById("resultAudio"),
  downloadMp3Btn: document.getElementById("downloadMp3Btn"),

  recentList: document.getElementById("recentList"),
  recentEmpty: document.getElementById("recentEmpty"),
  clearRecentBtn: document.getElementById("clearRecentBtn"),

  settingsDrawer: document.getElementById("settingsDrawer"),
  modeSelect: document.getElementById("modeSelect"),
  bridgeUrlInput: document.getElementById("bridgeUrlInput"),
  cloudFields: document.getElementById("cloudFields"),
  cloudProviderSelect: document.getElementById("cloudProviderSelect"),
  cloudApiKeyInput: document.getElementById("cloudApiKeyInput"),
  cloudEndpointInput: document.getElementById("cloudEndpointInput"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),
  resetSettingsBtn: document.getElementById("resetSettingsBtn"),
  settingsFeedback: document.getElementById("settingsFeedback"),
};

/**
 * Storage helper supporting chrome.storage.local with localStorage fallback.
 */
async function readStorage(key, fallback) {
  try {
    if (typeof chrome !== "undefined" && chrome?.storage?.local) {
      const result = await chrome.storage.local.get(key);
      return result[key] !== undefined ? result[key] : fallback;
    }
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

async function writeStorage(key, value) {
  try {
    if (typeof chrome !== "undefined" && chrome?.storage?.local) {
      await chrome.storage.local.set({ [key]: value });
      return;
    }
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore quota or storage restriction errors cleanly.
  }
}

function showError(message) {
  if (!el.errorNotice) return;
  if (!message) {
    el.errorNotice.textContent = "";
    el.errorNotice.classList.add("hidden");
    return;
  }
  el.errorNotice.textContent = message;
  el.errorNotice.classList.remove("hidden");
}

function setBridgePill(status) {
  state.bridgeState = status;
  if (!el.bridgeStatusBtn || !el.bridgeStatusText) return;
  el.bridgeStatusBtn.dataset.state = status;
  if (status === "ready") {
    el.bridgeStatusText.textContent = "Engine Ready";
  } else if (status === "waking") {
    el.bridgeStatusText.textContent = "Waking Bridge...";
  } else {
    el.bridgeStatusText.textContent = "Offline — Click Wake";
  }
}

async function refreshBridgeStatus(autoWake = false) {
  const baseUrl = normalizeBaseUrl(state.settings.bridgeUrl);
  const direct = await checkHealth(baseUrl);
  if (direct.ok) {
    setBridgePill("ready");
    return true;
  }

  if (!autoWake) {
    setBridgePill("offline");
    return false;
  }

  setBridgePill("waking");
  const wakeResult = await ensureBridgeRunning(baseUrl);
  if (wakeResult.ok) {
    setBridgePill("ready");
    return true;
  }

  setBridgePill(wakeResult.status === "waking" ? "waking" : "offline");
  return false;
}

/**
 * Sanitize user-provided filename into a clean .mp3 filename.
 */
function buildOutputFilename(customName, voiceId) {
  const voice = getVoiceById(voiceId);
  const defaultStem = `swaramp3-${(voice?.name || "voice").toLowerCase()}`;
  const rawStem = (customName || "").trim() || defaultStem;
  const safeStem = rawStem
    .replace(/\.mp3$/i, "")
    .replace(/[<>:"/\\|?*\x00-\x1F]/g, "-")
    .replace(/\s+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
  return `${safeStem || defaultStem}.mp3`;
}

function formatScriptLabel(script) {
  switch (script) {
    case "telugu":
      return "Telugu";
    case "english":
      return "English";
    case "mixed":
      return "Mixed";
    default:
      return "Empty";
  }
}

function updateTranscriptStats() {
  const raw = el.transcriptInput?.value || "";
  const stripSubtitles = Boolean(el.stripSubtitlesChk?.checked);
  const analysis = analyzeTranscript(raw, stripSubtitles);

  el.wordCount.textContent = analysis.words.toLocaleString();
  el.charCount.textContent = analysis.chars.toLocaleString();
  el.chunkCount.textContent = analysis.estimatedChunks.toLocaleString();
  el.scriptBadge.dataset.script = analysis.detectedScript;
  el.scriptBadge.textContent = formatScriptLabel(analysis.detectedScript);

  updateMismatchNotice(analysis.detectedScript);
  return analysis;
}

function updateMismatchNotice(detectedScript) {
  if (!el.mismatchNotice || !el.mismatchText) return;
  const voice = getVoiceById(state.selectedVoiceId);
  if (
    voice &&
    !voice.supportsTelugu &&
    (detectedScript === "telugu" || detectedScript === "mixed")
  ) {
    el.mismatchText.textContent =
      "Telugu script detected — Mohan or Shruti recommended for crystal-clear Telugu pronunciation.";
    el.mismatchNotice.classList.remove("hidden");
  } else {
    el.mismatchNotice.classList.add("hidden");
  }
}

function createPlayIconSvg(isPlaying) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("width", "11");
  svg.setAttribute("height", "11");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "currentColor");
  svg.setAttribute("aria-hidden", "true");

  if (isPlaying) {
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    rect.setAttribute("x", "5");
    rect.setAttribute("y", "5");
    rect.setAttribute("width", "14");
    rect.setAttribute("height", "14");
    rect.setAttribute("rx", "2");
    svg.appendChild(rect);
  } else {
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    poly.setAttribute("points", "6 4 20 12 6 20 6 4");
    svg.appendChild(poly);
  }
  return svg;
}

function stopActivePreview() {
  if (state.activePreview.audio) {
    state.activePreview.audio.pause();
    state.activePreview.audio.src = "";
  }
  if (state.activePreview.objectUrl) {
    URL.revokeObjectURL(state.activePreview.objectUrl);
  }
  state.activePreview.voiceId = null;
  state.activePreview.audio = null;
  state.activePreview.objectUrl = null;
  state.activePreview.loadingVoiceId = null;
}

async function toggleVoicePreview(voiceId) {
  showError("");
  const wasPlayingSame = state.activePreview.voiceId === voiceId;
  stopActivePreview();

  if (wasPlayingSame) {
    renderVoiceCards();
    return;
  }

  state.activePreview.loadingVoiceId = voiceId;
  renderVoiceCards();

  try {
    const previewUrl = await fetchVoicePreviewUrl(voiceId, state.settings.bridgeUrl);
    // Guard against user cancelling/switching while fetch was in flight.
    if (state.activePreview.loadingVoiceId !== voiceId) {
      URL.revokeObjectURL(previewUrl);
      return;
    }

    const audio = new Audio(previewUrl);
    state.activePreview.loadingVoiceId = null;
    state.activePreview.voiceId = voiceId;
    state.activePreview.audio = audio;
    state.activePreview.objectUrl = previewUrl;

    audio.addEventListener("ended", () => {
      stopActivePreview();
      renderVoiceCards();
    });
    audio.addEventListener("error", () => {
      stopActivePreview();
      renderVoiceCards();
      showError("Unable to play voice preview audio.");
    });

    renderVoiceCards();
    await audio.play();
  } catch (err) {
    stopActivePreview();
    renderVoiceCards();
    showError(err instanceof Error ? err.message : "Could not preview voice.");
  }
}

function renderVoiceGroup(container, voices) {
  if (!container) return;
  container.replaceChildren();

  for (const voice of voices) {
    const isSelected = voice.id === state.selectedVoiceId;
    const isPlaying = state.activePreview.voiceId === voice.id;
    const isLoading = state.activePreview.loadingVoiceId === voice.id;

    const card = document.createElement("div");
    card.className = `voice-card${isSelected ? " is-selected" : ""}`;
    card.dataset.voiceId = voice.id;
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");
    card.setAttribute("aria-pressed", String(isSelected));
    card.title = voice.description;

    const selectHandler = () => {
      state.selectedVoiceId = voice.id;
      writeStorage(STORAGE_KEYS.SELECTED_VOICE, voice.id);
      renderVoiceCards();
      updateTranscriptStats();
    };

    card.addEventListener("click", selectHandler);
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectHandler();
      }
    });

    const top = document.createElement("div");
    top.className = "voice-card-top";

    const nameBlock = document.createElement("div");
    const nameEl = document.createElement("div");
    nameEl.className = "voice-name";
    nameEl.textContent = voice.label;

    const regionEl = document.createElement("div");
    regionEl.className = "voice-region";
    regionEl.textContent = voice.tag;

    nameBlock.append(nameEl, regionEl);

    const genderEl = document.createElement("span");
    genderEl.className = "gender-badge";
    genderEl.textContent = voice.gender;

    top.append(nameBlock, genderEl);

    const bottom = document.createElement("div");
    bottom.className = "voice-card-bottom";

    const previewBtn = document.createElement("button");
    previewBtn.type = "button";
    previewBtn.className = `preview-btn${isPlaying ? " is-playing" : ""}`;
    previewBtn.disabled = isLoading;
    previewBtn.append(
      createPlayIconSvg(isPlaying),
      document.createTextNode(isLoading ? "Loading..." : isPlaying ? "Stop" : "Preview")
    );
    previewBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleVoicePreview(voice.id);
    });

    const selectedLabel = document.createElement("span");
    selectedLabel.className = "voice-selected-label";
    selectedLabel.textContent = isSelected ? "Selected" : "";

    bottom.append(previewBtn, selectedLabel);
    card.append(top, bottom);
    container.appendChild(card);
  }
}

function renderVoiceCards() {
  const grouped = getGroupedVoices();
  renderVoiceGroup(el.teluguVoiceGrid, grouped.telugu);
  renderVoiceGroup(el.englishVoiceGrid, grouped.english);
}

function triggerDownload(url, filename) {
  if (!url) return;
  if (typeof chrome !== "undefined" && chrome?.downloads?.download) {
    chrome.downloads.download(
      {
        url,
        filename,
        saveAs: true,
      },
      () => {
        if (chrome.runtime?.lastError) {
          fallbackAnchorDownload(url, filename);
        }
      }
    );
    return;
  }
  fallbackAnchorDownload(url, filename);
}

function fallbackAnchorDownload(url, filename) {
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename || "swaramp3-output.mp3";
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

function setOutputAudio(url, filename, isBlob = false) {
  if (state.currentOutput.isBlob && state.currentOutput.url && state.currentOutput.url !== url) {
    URL.revokeObjectURL(state.currentOutput.url);
  }
  state.currentOutput = { url, filename, isBlob };
  el.resultAudio.src = url;
  el.outputFilenameLabel.textContent = filename;
  el.outputPanel.classList.remove("hidden");
}

function renderRecentExports() {
  if (!el.recentList || !el.recentEmpty) return;
  el.recentList.replaceChildren();

  if (!state.recentExports.length) {
    el.recentEmpty.classList.remove("hidden");
    return;
  }

  el.recentEmpty.classList.add("hidden");
  for (const item of state.recentExports) {
    const li = document.createElement("li");
    li.className = "recent-item";

    const meta = document.createElement("div");
    meta.className = "recent-meta";

    const name = document.createElement("span");
    name.className = "recent-name";
    name.textContent = item.filename;

    const sub = document.createElement("span");
    sub.className = "recent-sub";
    const timeStr = new Date(item.createdAt).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
    sub.textContent = `${item.voiceLabel} · ${timeStr}`;

    meta.append(name, sub);

    const dlBtn = document.createElement("button");
    dlBtn.type = "button";
    dlBtn.className = "btn btn-xs";
    dlBtn.textContent = "Download";
    dlBtn.addEventListener("click", () => {
      const url = item.downloadUrl || getDownloadUrl(item.jobId, state.settings.bridgeUrl);
      triggerDownload(url, item.filename);
    });

    li.append(meta, dlBtn);
    el.recentList.appendChild(li);
  }
}

async function addRecentExport(entry) {
  const next = [entry, ...state.recentExports.filter((item) => item.jobId !== entry.jobId)].slice(
    0,
    5
  );
  state.recentExports = next;
  await writeStorage(STORAGE_KEYS.RECENT, next);
  renderRecentExports();
}

function setProgress(label, percent, visible = true) {
  if (!el.progressBox) return;
  if (!visible) {
    el.progressBox.classList.add("hidden");
    return;
  }
  el.progressBox.classList.remove("hidden");
  el.progressLabel.textContent = label;
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  el.progressPercent.textContent = `${clamped}%`;
  el.progressFill.style.width = `${clamped}%`;
}

function setConvertingBusy(busy) {
  state.isConverting = busy;
  if (!el.convertBtn) return;
  el.convertBtn.disabled = busy;
  el.convertBtn.textContent = busy ? "Synthesizing MP3..." : "Convert Transcript to MP3";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function handleConvert() {
  if (state.isConverting) return;
  showError("");

  const analysis = updateTranscriptStats();
  if (!analysis.cleanedText) {
    showError("Please paste or drop a Telugu or English transcript first.");
    el.transcriptInput?.focus();
    return;
  }

  const voice = getVoiceById(state.selectedVoiceId) || CURATED_VOICES[0];
  const speed = Number(el.speedRange?.value || 1.0);
  const normalize = Boolean(el.normalizeChk?.checked);
  const stripSubtitles = Boolean(el.stripSubtitlesChk?.checked);
  const filename = buildOutputFilename(el.filenameInput?.value, voice.id);

  setConvertingBusy(true);
  setProgress("Starting synthesis...", 5, true);

  try {
    if (state.settings.mode === "cloud_api") {
      setProgress("Sending transcript to Cloud API...", 35, true);
      const cloudResult = await synthesizeWithCloudApi({
        provider: state.settings.cloudProvider,
        apiKey: state.settings.cloudApiKey,
        endpointUrl: state.settings.cloudEndpoint,
        text: analysis.cleanedText,
        voice: voice.id,
        speed,
      });
      setProgress("Completed", 100, true);
      setOutputAudio(cloudResult.audioUrl, filename, true);
      return;
    }

    const baseUrl = normalizeBaseUrl(state.settings.bridgeUrl);
    const bridgeReady = await refreshBridgeStatus(true);
    if (!bridgeReady) {
      throw new Error(
        "Local SwaraMP3 bridge is offline. Start the bridge or check Engine Settings."
      );
    }

    const started = await startJob(
      {
        text: analysis.cleanedText,
        voice: voice.id,
        speed,
        normalize,
        strip_subtitles: stripSubtitles,
        filename,
      },
      baseUrl
    );

    const totalEst = started.totalChunks || analysis.estimatedChunks || 1;
    setProgress(`Queued (${totalEst} chunk${totalEst > 1 ? "s" : ""})`, 8, true);

    while (true) {
      await sleep(650);
      const job = await pollJob(started.jobId, baseUrl);

      if (job.status === "failed" || job.status === "error") {
        throw new Error(job.error || "Audio synthesis failed on the local bridge.");
      }

      if (job.status === "completed" || job.status === "done") {
        setProgress("Mastering complete", 100, true);
        const downloadUrl = job.downloadUrl || getDownloadUrl(started.jobId, baseUrl);
        const finalName = job.filename || filename;
        setOutputAudio(downloadUrl, finalName, false);
        await addRecentExport({
          jobId: started.jobId,
          filename: finalName,
          voiceId: voice.id,
          voiceLabel: voice.label,
          downloadUrl,
          createdAt: Date.now(),
        });
        break;
      }

      const chunksTotal = job.totalChunks || totalEst;
      const chunksDone = job.completedChunks;
      const chunkText =
        chunksTotal > 0
          ? `Chunk ${Math.min(chunksDone + 1, chunksTotal)} of ${chunksTotal}`
          : "Synthesizing audio...";
      setProgress(chunkText, job.progress || 15, true);
    }
  } catch (err) {
    setProgress("", 0, false);
    showError(err instanceof Error ? err.message : "Conversion failed.");
  } finally {
    setConvertingBusy(false);
  }
}

async function handleFileLoad(file) {
  showError("");
  try {
    const parsed = await parseDroppedFile(file);
    el.transcriptInput.value = parsed.text;
    writeStorage(STORAGE_KEYS.DRAFT_TEXT, parsed.text);
    if (el.filenameInput && !el.filenameInput.value.trim()) {
      const stem = parsed.fileName.replace(/\.[^.]+$/, "");
      el.filenameInput.value = stem;
    }
    updateTranscriptStats();
  } catch (err) {
    showError(err instanceof Error ? err.message : "Could not read transcript file.");
  }
}

async function handleGrabPageText() {
  showError("");
  if (!chrome?.runtime?.sendMessage) {
    showError("Active-tab capture is available when running inside Chrome.");
    return;
  }

  try {
    const response = await chrome.runtime.sendMessage({ type: "grab_active_tab_text" });
    if (!response?.ok) {
      showError(response?.error || "Could not grab text from active tab.");
      return;
    }
    el.transcriptInput.value = response.text;
    writeStorage(STORAGE_KEYS.DRAFT_TEXT, response.text);
    if (el.filenameInput && !el.filenameInput.value.trim() && response.title) {
      el.filenameInput.value = response.title.slice(0, 48);
    }
    updateTranscriptStats();
  } catch (err) {
    showError(err instanceof Error ? err.message : "Could not capture active tab text.");
  }
}

async function handleOpenSidePanel() {
  if (typeof chrome !== "undefined" && chrome?.sidePanel?.open && chrome?.windows?.getCurrent) {
    try {
      const win = await chrome.windows.getCurrent();
      await chrome.sidePanel.open({ windowId: win.id });
      window.close();
      return;
    } catch {
      // Fall back to opening Studio tab if Side Panel is unavailable.
    }
  }
  handleOpenStudioTab();
}

async function handleOpenStudioTab() {
  if (typeof chrome !== "undefined" && chrome?.runtime?.sendMessage) {
    await chrome.runtime.sendMessage({ type: "open_studio_tab" }).catch(() => {});
    if (state.mode === "popup") {
      window.close();
    }
    return;
  }
  window.open("studio.html", "_blank", "noopener");
}

function syncSettingsUi() {
  el.modeSelect.value = state.settings.mode;
  el.bridgeUrlInput.value = state.settings.bridgeUrl;
  el.cloudProviderSelect.value = state.settings.cloudProvider;
  el.cloudApiKeyInput.value = state.settings.cloudApiKey;
  el.cloudEndpointInput.value = state.settings.cloudEndpoint;

  const isCloud = state.settings.mode === "cloud_api";
  el.cloudFields.classList.toggle("hidden", !isCloud);

  const summaryBadge = el.settingsDrawer?.querySelector(".settings-summary .voice-group-note");
  if (summaryBadge) {
    summaryBadge.textContent = isCloud ? "Cloud Fallback" : "Local Bridge (Free)";
  }
}

function bindEvents() {
  el.bridgeStatusBtn?.addEventListener("click", () => {
    refreshBridgeStatus(true);
  });

  el.grabPageBtn?.addEventListener("click", handleGrabPageText);
  el.openSidePanelBtn?.addEventListener("click", handleOpenSidePanel);
  el.openStudioTabBtn?.addEventListener("click", handleOpenStudioTab);

  el.transcriptInput?.addEventListener("input", () => {
    writeStorage(STORAGE_KEYS.DRAFT_TEXT, el.transcriptInput.value);
    updateTranscriptStats();
  });

  el.stripSubtitlesChk?.addEventListener("change", updateTranscriptStats);

  el.sampleTeluguBtn?.addEventListener("click", () => {
    showError("");
    el.transcriptInput.value = SAMPLE_TELUGU;
    writeStorage(STORAGE_KEYS.DRAFT_TEXT, SAMPLE_TELUGU);
    state.selectedVoiceId = "te-IN-ShrutiNeural";
    writeStorage(STORAGE_KEYS.SELECTED_VOICE, state.selectedVoiceId);
    renderVoiceCards();
    updateTranscriptStats();
  });

  el.sampleEnglishBtn?.addEventListener("click", () => {
    showError("");
    el.transcriptInput.value = SAMPLE_ENGLISH;
    writeStorage(STORAGE_KEYS.DRAFT_TEXT, SAMPLE_ENGLISH);
    state.selectedVoiceId = "en-IN-PrabhatNeural";
    writeStorage(STORAGE_KEYS.SELECTED_VOICE, state.selectedVoiceId);
    renderVoiceCards();
    updateTranscriptStats();
  });

  el.clearTextBtn?.addEventListener("click", () => {
    showError("");
    el.transcriptInput.value = "";
    writeStorage(STORAGE_KEYS.DRAFT_TEXT, "");
    updateTranscriptStats();
  });

  el.browseFileBtn?.addEventListener("click", () => {
    el.fileInput?.click();
  });

  el.fileInput?.addEventListener("change", async (event) => {
    const file = event.target?.files?.[0];
    if (file) {
      await handleFileLoad(file);
      el.fileInput.value = "";
    }
  });

  el.dropZone?.addEventListener("dragover", (event) => {
    event.preventDefault();
    el.dropZone.classList.add("is-dragover");
  });

  el.dropZone?.addEventListener("dragleave", () => {
    el.dropZone.classList.remove("is-dragover");
  });

  el.dropZone?.addEventListener("drop", async (event) => {
    event.preventDefault();
    el.dropZone.classList.remove("is-dragover");
    const file = event.dataTransfer?.files?.[0];
    if (file) {
      await handleFileLoad(file);
    }
  });

  document.querySelectorAll("[data-quick-voice]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetVoice = btn.getAttribute("data-quick-voice");
      if (targetVoice && getVoiceById(targetVoice)) {
        state.selectedVoiceId = targetVoice;
        writeStorage(STORAGE_KEYS.SELECTED_VOICE, targetVoice);
        renderVoiceCards();
        updateTranscriptStats();
      }
    });
  });

  el.speedRange?.addEventListener("input", () => {
    el.speedValue.textContent = `${Number(el.speedRange.value).toFixed(2)}×`;
  });

  el.convertBtn?.addEventListener("click", handleConvert);

  el.downloadMp3Btn?.addEventListener("click", () => {
    if (state.currentOutput.url) {
      triggerDownload(state.currentOutput.url, state.currentOutput.filename);
    }
  });

  el.clearRecentBtn?.addEventListener("click", async () => {
    state.recentExports = [];
    await writeStorage(STORAGE_KEYS.RECENT, []);
    renderRecentExports();
  });

  el.modeSelect?.addEventListener("change", () => {
    el.cloudFields.classList.toggle("hidden", el.modeSelect.value !== "cloud_api");
  });

  el.saveSettingsBtn?.addEventListener("click", async () => {
    state.settings = {
      mode: el.modeSelect.value === "cloud_api" ? "cloud_api" : "local_bridge",
      bridgeUrl: normalizeBaseUrl(el.bridgeUrlInput.value),
      cloudProvider: el.cloudProviderSelect.value === "sarvam" ? "sarvam" : "openai",
      cloudApiKey: el.cloudApiKeyInput.value.trim(),
      cloudEndpoint: el.cloudEndpointInput.value.trim(),
    };
    syncSettingsUi();
    await writeStorage(STORAGE_KEYS.SETTINGS, state.settings);
    el.settingsFeedback.textContent = "Saved";
    setTimeout(() => {
      el.settingsFeedback.textContent = "";
    }, 2200);
    refreshBridgeStatus(false);
  });

  el.resetSettingsBtn?.addEventListener("click", async () => {
    state.settings = { ...DEFAULT_SETTINGS };
    syncSettingsUi();
    await writeStorage(STORAGE_KEYS.SETTINGS, state.settings);
    el.settingsFeedback.textContent = "Reset to Local Bridge";
    setTimeout(() => {
      el.settingsFeedback.textContent = "";
    }, 2200);
    refreshBridgeStatus(false);
  });
}

async function init() {
  const [savedSettings, savedRecent, savedVoice, savedDraft] = await Promise.all([
    readStorage(STORAGE_KEYS.SETTINGS, DEFAULT_SETTINGS),
    readStorage(STORAGE_KEYS.RECENT, []),
    readStorage(STORAGE_KEYS.SELECTED_VOICE, DEFAULT_VOICE_ID),
    readStorage(STORAGE_KEYS.DRAFT_TEXT, ""),
  ]);

  state.settings = { ...DEFAULT_SETTINGS, ...(savedSettings || {}) };
  state.recentExports = Array.isArray(savedRecent) ? savedRecent.slice(0, 5) : [];
  state.selectedVoiceId = getVoiceById(savedVoice) ? savedVoice : DEFAULT_VOICE_ID;

  if (el.transcriptInput && typeof savedDraft === "string" && savedDraft) {
    el.transcriptInput.value = savedDraft;
  }

  syncSettingsUi();
  renderVoiceCards();
  renderRecentExports();
  updateTranscriptStats();
  bindEvents();

  // Check bridge health on startup (and auto-wake via Native Messaging if offline).
  await refreshBridgeStatus(true);
}

init();
