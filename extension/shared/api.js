/**
 * SwaraMP3 API client for the local Python TTS Bridge and optional Cloud API fallback.
 * Default mode is "local_bridge" (http://127.0.0.1:18765) requiring zero API keys.
 */

export const DEFAULT_BRIDGE_URL = "http://127.0.0.1:18765";

/**
 * Normalize a bridge base URL, removing trailing slashes and enforcing valid http/https URLs.
 * @param {string} [baseUrl]
 * @returns {string}
 */
export function normalizeBaseUrl(baseUrl) {
  if (!baseUrl || typeof baseUrl !== "string") {
    return DEFAULT_BRIDGE_URL;
  }
  const trimmed = baseUrl.trim().replace(/\/+$/, "");
  if (!trimmed) {
    return DEFAULT_BRIDGE_URL;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return `${parsed.protocol}//${parsed.host}`;
    }
  } catch {
    // Fall back to default URL on malformed input.
  }
  return DEFAULT_BRIDGE_URL;
}

/**
 * Parse a JSON or text error message from a failed HTTP response.
 * @param {Response} response
 * @returns {Promise<string>}
 */
async function extractErrorMessage(response) {
  try {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const data = await response.json();
      return data.detail || data.error || data.message || `HTTP ${response.status}`;
    }
    const text = (await response.text()).trim();
    return text || `HTTP ${response.status}`;
  } catch {
    return `HTTP ${response.status}`;
  }
}

/**
 * Fetch helper with an AbortController timeout.
 * @param {string} url
 * @param {RequestInit & { timeoutMs?: number }} [options]
 * @returns {Promise<Response>}
 */
async function fetchWithTimeout(url, options = {}) {
  const { timeoutMs = 10000, ...init } = options;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {
      ...init,
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Check if the local SwaraMP3 bridge server is healthy.
 * @param {string} [baseUrl=DEFAULT_BRIDGE_URL]
 * @returns {Promise<{ ok: boolean, status: "ready" | "offline", data?: object, error?: string }>}
 */
export async function checkHealth(baseUrl = DEFAULT_BRIDGE_URL) {
  const base = normalizeBaseUrl(baseUrl);
  try {
    const response = await fetchWithTimeout(`${base}/health`, {
      method: "GET",
      cache: "no-store",
      timeoutMs: 2500,
    });
    if (!response.ok) {
      return {
        ok: false,
        status: "offline",
        error: await extractErrorMessage(response),
      };
    }
    const data = await response.json().catch(() => ({}));
    return { ok: true, status: "ready", data };
  } catch (err) {
    return {
      ok: false,
      status: "offline",
      error: err instanceof Error ? err.message : "Bridge offline",
    };
  }
}

/**
 * Ensure the local bridge is running. If offline, requests the extension background worker
 * to launch/wake it via Native Messaging (`com.swaramp3.bridge`).
 * @param {string} [baseUrl=DEFAULT_BRIDGE_URL]
 * @returns {Promise<{ ok: boolean, status: "ready" | "waking" | "offline", health?: object, error?: string }>}
 */
export async function ensureBridgeRunning(baseUrl = DEFAULT_BRIDGE_URL) {
  const base = normalizeBaseUrl(baseUrl);
  const direct = await checkHealth(base);
  if (direct.ok) {
    return { ok: true, status: "ready", health: direct.data };
  }

  if (typeof chrome !== "undefined" && chrome?.runtime?.sendMessage) {
    try {
      const response = await chrome.runtime.sendMessage({
        type: "ensure_bridge",
        baseUrl: base,
      });
      if (response && typeof response === "object") {
        return response;
      }
    } catch (err) {
      return {
        ok: false,
        status: "offline",
        error: err instanceof Error ? err.message : "Failed to wake local bridge.",
      };
    }
  }

  return {
    ok: false,
    status: "offline",
    error: direct.error || "Local bridge is offline.",
  };
}

/**
 * Fetch a short audio preview for the specified voice and return an Object URL
 * ready to play in an HTML5 <audio> element.
 * Caller should revoke the returned blob URL when done.
 * @param {string} voiceId
 * @param {string} [baseUrl=DEFAULT_BRIDGE_URL]
 * @returns {Promise<string>}
 */
export async function fetchVoicePreviewUrl(voiceId, baseUrl = DEFAULT_BRIDGE_URL) {
  if (!voiceId) {
    throw new Error("Voice ID is required for preview.");
  }

  const base = normalizeBaseUrl(baseUrl);
  const candidates = [
    { url: `${base}/preview/${encodeURIComponent(voiceId)}`, method: "GET" },
    { url: `${base}/voices/${encodeURIComponent(voiceId)}/preview`, method: "GET" },
    { url: `${base}/preview?voice=${encodeURIComponent(voiceId)}`, method: "GET" },
    {
      url: `${base}/preview`,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice: voiceId }),
    },
  ];

  let lastError = "Preview endpoint unavailable.";
  for (const candidate of candidates) {
    try {
      const response = await fetchWithTimeout(candidate.url, {
        method: candidate.method,
        headers: candidate.headers,
        body: candidate.body,
        timeoutMs: 12000,
      });

      if (response.status === 404 || response.status === 405) {
        lastError = `Preview route returned ${response.status}.`;
        continue;
      }

      if (!response.ok) {
        throw new Error(await extractErrorMessage(response));
      }

      const blob = await response.blob();
      if (!blob || blob.size === 0) {
        throw new Error("Preview returned empty audio.");
      }
      return URL.createObjectURL(blob);
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        throw new Error("Voice preview timed out.");
      }
      lastError = err instanceof Error ? err.message : "Unable to load preview.";
      // If connection refused / network error, stop trying further routes.
      if (/failed to fetch|networkerror|err_connection/i.test(lastError)) {
        throw new Error("Local bridge is offline. Click Wake Bridge first.");
      }
    }
  }

  throw new Error(lastError);
}

/**
 * Start an asynchronous transcript-to-MP3 job on the local bridge.
 * @param {{
 *   text: string,
 *   voice: string,
 *   speed?: number,
 *   normalize?: boolean,
 *   strip_subtitles?: boolean,
 *   filename?: string
 * }} payload
 * @param {string} [baseUrl=DEFAULT_BRIDGE_URL]
 * @returns {Promise<{ jobId: string, status: string, totalChunks: number, raw: object }>}
 */
export async function startJob(payload, baseUrl = DEFAULT_BRIDGE_URL) {
  const base = normalizeBaseUrl(baseUrl);
  const body = {
    text: payload.text,
    voice_id: payload.voice,
    speed: typeof payload.speed === "number" ? payload.speed : 1.0,
    normalize_audio: payload.normalize !== false,
    strip_subtitles: payload.strip_subtitles !== false,
    filename: payload.filename ? String(payload.filename).trim() : undefined,
  };

  const response = await fetchWithTimeout(`${base}/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    timeoutMs: 15000,
  });

  if (!response.ok) {
    throw new Error(await extractErrorMessage(response));
  }

  const data = await response.json();
  const jobId = data.job_id || data.jobId || data.id;
  if (!jobId) {
    throw new Error("Bridge did not return a job ID.");
  }

  return {
    jobId: String(jobId),
    status: String(data.status || "queued"),
    totalChunks: Number(data.total_chunks ?? data.totalChunks ?? 0),
    raw: data,
  };
}

/**
 * Poll job progress and completion status from the local bridge.
 * @param {string} jobId
 * @param {string} [baseUrl=DEFAULT_BRIDGE_URL]
 * @returns {Promise<{
 *   jobId: string,
 *   status: string,
 *   progress: number,
 *   completedChunks: number,
 *   totalChunks: number,
 *   filename: string,
 *   downloadUrl: string,
 *   error: string | null,
 *   raw: object
 * }>}
 */
export async function pollJob(jobId, baseUrl = DEFAULT_BRIDGE_URL) {
  const base = normalizeBaseUrl(baseUrl);
  const response = await fetchWithTimeout(`${base}/jobs/${encodeURIComponent(jobId)}`, {
    method: "GET",
    cache: "no-store",
    timeoutMs: 8000,
  });

  if (!response.ok) {
    throw new Error(await extractErrorMessage(response));
  }

  const data = await response.json();
  const completedChunks = Number(data.completed_chunks ?? data.completedChunks ?? 0);
  const totalChunks = Number(data.total_chunks ?? data.totalChunks ?? 0);
  const statusStr = String(data.status || "processing").toLowerCase();
  let computedProgress = 0;
  if (statusStr === "completed" || statusStr === "done") {
    computedProgress = 100;
  } else if (typeof data.progress === "number") {
    computedProgress = data.progress <= 1 ? data.progress * 100 : data.progress;
  } else if (totalChunks > 0) {
    computedProgress = (completedChunks / totalChunks) * 100;
  }

  return {
    jobId: String(data.job_id || data.jobId || jobId),
    status: String(data.status || "processing").toLowerCase(),
    progress: Math.max(0, Math.min(100, Math.round(computedProgress))),
    completedChunks,
    totalChunks,
    filename: data.filename || "",
    downloadUrl: data.download_url
      ? data.download_url.startsWith("http")
        ? data.download_url
        : `${base}${data.download_url.startsWith("/") ? "" : "/"}${data.download_url}`
      : getDownloadUrl(jobId, base),
    error: data.error || null,
    raw: data,
  };
}

/**
 * Build the direct MP3 download URL for a completed job.
 * @param {string} jobId
 * @param {string} [baseUrl=DEFAULT_BRIDGE_URL]
 * @returns {string}
 */
export function getDownloadUrl(jobId, baseUrl = DEFAULT_BRIDGE_URL) {
  const base = normalizeBaseUrl(baseUrl);
  return `${base}/jobs/${encodeURIComponent(jobId)}/download`;
}

/**
 * Optional Cloud API fallback when the user supplies their own Sarvam AI or OpenAI-compatible key.
 * Default extension mode uses the free local bridge without any API key.
 * @param {{
 *   provider: "openai" | "sarvam",
 *   apiKey: string,
 *   endpointUrl?: string,
 *   text: string,
 *   voice?: string,
 *   speed?: number
 * }} options
 * @returns {Promise<{ audioUrl: string, filename: string }>}
 */
export async function synthesizeWithCloudApi(options) {
  const { provider, apiKey, endpointUrl, text, voice, speed = 1.0 } = options || {};
  if (!apiKey || !String(apiKey).trim()) {
    throw new Error("Cloud API key is required when Cloud Fallback mode is active.");
  }
  const cleanKey = String(apiKey).trim();

  if (provider === "sarvam") {
    const targetUrl =
      endpointUrl && endpointUrl.trim()
        ? endpointUrl.trim()
        : "https://api.sarvam.ai/text-to-speech";
    const isTelugu = /[\u0C00-\u0C7F]/.test(text);
    const response = await fetchWithTimeout(targetUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "api-subscription-key": cleanKey,
      },
      body: JSON.stringify({
        inputs: [text.slice(0, 2500)],
        target_language_code: isTelugu ? "te-IN" : "en-IN",
        speaker: voice && voice.includes("Mohan") ? "arvind" : "meera",
        pace: speed,
        model: "bulbul:v1",
      }),
      timeoutMs: 30000,
    });

    if (!response.ok) {
      throw new Error(await extractErrorMessage(response));
    }

    const data = await response.json();
    const base64Audio = data?.audios?.[0];
    if (!base64Audio) {
      throw new Error("Sarvam API did not return audio data.");
    }
    const binary = atob(base64Audio);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    const blob = new Blob([bytes], { type: "audio/wav" });
    return { audioUrl: URL.createObjectURL(blob), filename: "swaramp3-sarvam.wav" };
  }

  // OpenAI-compatible /v1/audio/speech fallback
  const targetUrl =
    endpointUrl && endpointUrl.trim()
      ? endpointUrl.trim()
      : "https://api.openai.com/v1/audio/speech";
  const mappedVoice = voice && /Mohan|Prabhat|Andrew/i.test(voice) ? "onyx" : "nova";
  const response = await fetchWithTimeout(targetUrl, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${cleanKey}`,
    },
    body: JSON.stringify({
      model: "tts-1",
      input: text.slice(0, 4096),
      voice: mappedVoice,
      response_format: "mp3",
      speed,
    }),
    timeoutMs: 30000,
  });

  if (!response.ok) {
    throw new Error(await extractErrorMessage(response));
  }

  const blob = await response.blob();
  return { audioUrl: URL.createObjectURL(blob), filename: "swaramp3-cloud.mp3" };
}
