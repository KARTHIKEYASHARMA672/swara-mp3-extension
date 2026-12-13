/**
 * Transcript analysis, Telugu/English script detection, subtitle cleanup,
 * and UTF-8 file ingestion utilities.
 */

const TELUGU_CHAR_REGEX = /[\u0C00-\u0C7F]/g;
const LATIN_CHAR_REGEX = /[A-Za-z]/g;
const TIMESTAMP_LINE_REGEX =
  /^\s*(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}\s*-->\s*(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}(?:[^\n]*)?$/;
const HAS_TIMESTAMP_REGEX =
  /(?:^|\n)\s*(?:WEBVTT(?:\s|$)|(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}\s*-->\s*(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})/i;

export const ALLOWED_EXTENSIONS = Object.freeze([".txt", ".md", ".srt", ".vtt"]);
export const CHUNK_CHAR_ESTIMATE = 1800;
const MAX_FILE_BYTES = 10 * 1024 * 1024; // 10 MB safety ceiling

/**
 * Detect primary script of a transcript.
 * @param {string} text
 * @returns {"telugu" | "english" | "mixed" | "empty"}
 */
export function detectScript(text) {
  if (!text || typeof text !== "string") {
    return "empty";
  }
  const trimmed = text.trim();
  if (!trimmed) {
    return "empty";
  }

  const teluguMatches = trimmed.match(TELUGU_CHAR_REGEX);
  const latinMatches = trimmed.match(LATIN_CHAR_REGEX);
  const teluguCount = teluguMatches ? teluguMatches.length : 0;
  const latinCount = latinMatches ? latinMatches.length : 0;

  if (teluguCount === 0 && latinCount === 0) {
    // Digits or punctuation only
    return "empty";
  }
  if (teluguCount > 0 && latinCount > 0) {
    return "mixed";
  }
  if (teluguCount > 0) {
    return "telugu";
  }
  return "english";
}

/**
 * Strip SRT / WebVTT cue indices, timestamps, metadata headers, and inline cue tags.
 * Preserves Telugu Unicode and genuine numeric content in spoken lines.
 * @param {string} rawText
 * @returns {string}
 */
export function stripSubtitleMarkup(rawText) {
  if (!rawText || typeof rawText !== "string") {
    return "";
  }

  const normalized = rawText.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  const lines = normalized.split("\n");
  const output = [];

  let inHeaderMeta = false;
  let inSkipBlock = false;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const trimmed = line.trim();

    if (i === 0 && /^WEBVTT(?:\s|$)/i.test(trimmed)) {
      inHeaderMeta = true;
      continue;
    }

    if (inHeaderMeta) {
      if (trimmed === "") {
        inHeaderMeta = false;
      }
      continue;
    }

    if (/^(?:NOTE|STYLE|REGION)(?:\s|$)/i.test(trimmed)) {
      inSkipBlock = true;
      continue;
    }

    if (inSkipBlock) {
      if (trimmed === "") {
        inSkipBlock = false;
      }
      continue;
    }

    if (TIMESTAMP_LINE_REGEX.test(line)) {
      continue;
    }

    // Skip numeric SRT cue index only when followed immediately by a timestamp line.
    if (
      /^\d+$/.test(trimmed) &&
      i + 1 < lines.length &&
      TIMESTAMP_LINE_REGEX.test(lines[i + 1])
    ) {
      continue;
    }

    // Remove inline VTT/HTML tags like <i>, <c.color>, <v Speaker>, <00:01:00.000>
    const cleanedLine = line
      .replace(/<\/?(?:i|b|u|c|v|lang|ruby|rt)(?:\.[^>\s]+|\s+[^>]*)?>/gi, "")
      .replace(/<(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}>/g, "")
      .trim();

    output.push(cleanedLine);
  }

  return output
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/**
 * Analyze a transcript for stats, chunk count estimation, script, and subtitle cleanup.
 * @param {string} text
 * @param {boolean} [stripSubtitles=true]
 * @returns {{
 *   cleanedText: string,
 *   chars: number,
 *   words: number,
 *   estimatedChunks: number,
 *   detectedScript: "telugu" | "english" | "mixed" | "empty",
 *   hasTimestamps: boolean
 * }}
 */
export function analyzeTranscript(text, stripSubtitles = true) {
  const raw = typeof text === "string" ? text.replace(/^\uFEFF/, "") : "";
  const hasTimestamps = HAS_TIMESTAMP_REGEX.test(raw.replace(/\r\n?/g, "\n"));

  const cleanedText = stripSubtitles
    ? hasTimestamps
      ? stripSubtitleMarkup(raw)
      : raw.replace(/\r\n?/g, "\n").replace(/\n{3,}/g, "\n\n").trim()
    : raw.replace(/\r\n?/g, "\n").trim();

  const chars = cleanedText.length;
  const words = cleanedText ? cleanedText.split(/\s+/).filter(Boolean).length : 0;
  const estimatedChunks = chars > 0 ? Math.max(1, Math.ceil(chars / CHUNK_CHAR_ESTIMATE)) : 0;
  const detectedScript = detectScript(cleanedText);

  return {
    cleanedText,
    chars,
    words,
    estimatedChunks,
    detectedScript,
    hasTimestamps,
  };
}

/**
 * Read a dropped or uploaded transcript file (.txt, .md, .srt, .vtt) as UTF-8 text.
 * @param {File} file
 * @returns {Promise<{ text: string, fileName: string, extension: string, size: number }>}
 */
export async function parseDroppedFile(file) {
  if (!file || typeof file.name !== "string") {
    throw new Error("No valid file provided.");
  }

  const fileName = file.name;
  const dotIndex = fileName.lastIndexOf(".");
  const extension = dotIndex >= 0 ? fileName.slice(dotIndex).toLowerCase() : "";

  if (!ALLOWED_EXTENSIONS.includes(extension)) {
    throw new Error(
      `Unsupported file type "${extension || "unknown"}". Please drop a .txt, .md, .srt, or .vtt file.`
    );
  }

  if (typeof file.size === "number" && file.size > MAX_FILE_BYTES) {
    throw new Error("File is too large (10 MB maximum).");
  }

  let rawText = "";
  if (typeof file.text === "function") {
    rawText = await file.text();
  } else if (typeof file.arrayBuffer === "function") {
    const buffer = await file.arrayBuffer();
    rawText = new TextDecoder("utf-8").decode(buffer);
  } else {
    throw new Error("Unable to read file contents in this browser.");
  }

  const text = rawText.replace(/^\uFEFF/, "");
  return {
    text,
    fileName,
    extension,
    size: file.size ?? text.length,
  };
}
