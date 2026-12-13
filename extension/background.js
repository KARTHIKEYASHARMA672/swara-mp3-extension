/**
 * SwaraMP3 Manifest V3 Background Service Worker
 * Coordinates local bridge wake-up via Native Messaging, active-tab text capture,
 * side-panel behavior, and full Studio tab launch.
 */

const DEFAULT_BRIDGE_URL = "http://127.0.0.1:18765";
const NATIVE_HOST_NAME = "com.swaramp3.bridge";

/**
 * Configure action click to open the compact popup while keeping Side Panel available.
 */
function configureSidePanelBehavior() {
  if (chrome?.sidePanel?.setPanelBehavior) {
    chrome.sidePanel
      .setPanelBehavior({ openPanelOnActionClick: false })
      .catch(() => {
        // Ignore on browsers/versions where sidePanel behavior API is restricted.
      });
  }
}

configureSidePanelBehavior();
chrome.runtime.onInstalled.addListener(() => {
  configureSidePanelBehavior();
});

/**
 * Sanitize and restrict bridge URL to local loopback origins.
 * @param {string} [rawUrl]
 * @returns {string}
 */
function resolveBridgeBaseUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== "string") {
    return DEFAULT_BRIDGE_URL;
  }
  try {
    const parsed = new URL(rawUrl.trim());
    if (
      parsed.protocol === "http:" &&
      (parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost")
    ) {
      return `${parsed.protocol}//${parsed.host}`;
    }
  } catch {
    // Fall back to default loopback bridge URL.
  }
  return DEFAULT_BRIDGE_URL;
}

/**
 * Probe the local Python bridge /health endpoint with a short timeout.
 * @param {string} baseUrl
 * @returns {Promise<{ ok: boolean, data?: object, error?: string }>}
 */
async function probeHealth(baseUrl) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2000);
  try {
    const res = await fetch(`${baseUrl}/health`, {
      method: "GET",
      cache: "no-store",
      signal: controller.signal,
    });
    if (!res.ok) {
      return { ok: false, error: `HTTP ${res.status}` };
    }
    const data = await res.json().catch(() => ({}));
    return { ok: true, data };
  } catch (err) {
    return {
      ok: false,
      error: err instanceof Error ? err.message : "Bridge unreachable",
    };
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Send a native messaging request to wake the local bridge process.
 * @param {object} payload
 * @returns {Promise<{ ok: boolean, response?: any, error?: string }>}
 */
function sendNativeEnsure(payload) {
  return new Promise((resolve) => {
    if (!chrome?.runtime?.sendNativeMessage) {
      resolve({ ok: false, error: "Native Messaging API unavailable." });
      return;
    }
    try {
      chrome.runtime.sendNativeMessage(NATIVE_HOST_NAME, payload, (response) => {
        const lastError = chrome.runtime.lastError;
        if (lastError) {
          resolve({ ok: false, error: lastError.message || "Native host error." });
          return;
        }
        resolve({ ok: true, response });
      });
    } catch (err) {
      resolve({
        ok: false,
        error: err instanceof Error ? err.message : "Failed to invoke native host.",
      });
    }
  });
}

/**
 * Sleep helper for brief readiness polling after native wake.
 * @param {number} ms
 * @returns {Promise<void>}
 */
function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Ensure the local bridge server is running, invoking native host if needed.
 * @param {string} [rawBaseUrl]
 */
async function handleEnsureBridge(rawBaseUrl) {
  const baseUrl = resolveBridgeBaseUrl(rawBaseUrl);
  const initial = await probeHealth(baseUrl);
  if (initial.ok) {
    return { ok: true, status: "ready", health: initial.data, baseUrl };
  }

  const nativeResult = await sendNativeEnsure({ action: "ensure_server" });
  if (!nativeResult.ok) {
    return {
      ok: false,
      status: "offline",
      baseUrl,
      error: nativeResult.error,
    };
  }

  // Poll briefly so the caller gets immediate confirmation once the server binds.
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await delay(450);
    const check = await probeHealth(baseUrl);
    if (check.ok) {
      return {
        ok: true,
        status: "ready",
        health: check.data,
        nativeResponse: nativeResult.response,
        baseUrl,
      };
    }
  }

  return {
    ok: false,
    status: "waking",
    nativeResponse: nativeResult.response,
    baseUrl,
    error: "Bridge wake signal sent; waiting for server health check.",
  };
}

/**
 * Extract selected text or clean body text from the active browser tab.
 */
async function handleGrabActiveTabText() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || typeof tab.id !== "number") {
    return { ok: false, error: "No active tab found." };
  }

  const url = tab.url || "";
  if (
    !url ||
    url.startsWith("chrome://") ||
    url.startsWith("edge://") ||
    url.startsWith("about:") ||
    url.startsWith("chrome-extension://")
  ) {
    return {
      ok: false,
      error: "Cannot read text from browser system pages. Open a normal webpage first.",
    };
  }

  const injectionResults = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: () => {
      const selection = window.getSelection ? window.getSelection().toString().trim() : "";
      if (selection) {
        return { text: selection, source: "selection" };
      }
      const rawBody = document.body ? document.body.innerText || "" : "";
      const cleaned = rawBody
        .replace(/\r\n/g, "\n")
        .replace(/[ \t]+\n/g, "\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim();
      return { text: cleaned, source: "page" };
    },
  });

  const payload = injectionResults?.[0]?.result;
  if (!payload || !payload.text) {
    return { ok: false, error: "No readable text found on the active tab." };
  }

  return {
    ok: true,
    text: payload.text,
    source: payload.source,
    title: tab.title || "",
    url,
  };
}

/**
 * Open or focus the full-page SwaraMP3 Studio tab.
 */
async function handleOpenStudioTab() {
  const studioUrl = chrome.runtime.getURL("studio.html");
  const existingTabs = await chrome.tabs.query({ url: studioUrl });
  if (existingTabs && existingTabs.length > 0 && typeof existingTabs[0].id === "number") {
    const target = existingTabs[0];
    await chrome.tabs.update(target.id, { active: true });
    if (typeof target.windowId === "number") {
      await chrome.windows.update(target.windowId, { focused: true });
    }
    return { ok: true, tabId: target.id, reused: true };
  }

  const created = await chrome.tabs.create({ url: studioUrl });
  return { ok: true, tabId: created.id, reused: false };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message.type !== "string") {
    return false;
  }

  if (message.type === "ensure_bridge") {
    handleEnsureBridge(message.baseUrl)
      .then(sendResponse)
      .catch((err) =>
        sendResponse({
          ok: false,
          status: "offline",
          error: err instanceof Error ? err.message : "Bridge check failed.",
        })
      );
    return true;
  }

  if (message.type === "grab_active_tab_text") {
    handleGrabActiveTabText()
      .then(sendResponse)
      .catch((err) =>
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : "Could not capture active tab text.",
        })
      );
    return true;
  }

  if (message.type === "open_studio_tab") {
    handleOpenStudioTab()
      .then(sendResponse)
      .catch((err) =>
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : "Could not open Studio tab.",
        })
      );
    return true;
  }

  return false;
});
