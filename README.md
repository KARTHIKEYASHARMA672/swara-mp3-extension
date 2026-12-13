# 🎙️ SwaraMP3 — Telugu & English Transcript-to-MP3 Chrome Extension

> 📌 **Summary:** A Manifest V3 Chrome Extension (`Popup` + `Side Panel` + `Full Studio Tab`) paired with a zero-API-key Local Neural Bridge (`FastAPI` + `edge-tts` + `FFmpeg`) that converts full Telugu and English transcripts (`.txt`, `.md`, `.srt`, `.vtt`, pasted text, or active browser tab text) into broadcast-mastered (`-16 LUFS`, `48 kHz`, `192 kbps`) MP3 files using 6 curated Male & Female voices.

> 🚀 **LinkedIn Publication Schedule:**
> - **Approval:** Yes
> - **Pushed to GitHub:** `2026-12-13`
> - **Scheduled LinkedIn Release:** `2026-12-14` at 23:00 IST (24h post-push showcase)
> - **Publication Status:** Pending

<!-- linkedin-automation: {"status": "approved", "pushed_date": "2026-12-13", "scheduled_date": "2026-12-14", "published": false} -->

---

## 📋 Project Properties

| Property | Value |
| :--- | :--- |
| **Project Name** | `swara-mp3-extension` |
| **Pinned Chrome Extension ID** | `noohiebiflegfffgnajjfdheedlgbldb` |
| **Extension Standard** | Chrome Manifest V3 (`Popup`, `Side Panel`, `Full Studio Tab`) |
| **Voice Roster** | **2 Telugu** (`Mohan` Male, `Shruti` Female) + **4 English** (`Prabhat IN` Male, `Neerja IN` Female, `Andrew US` Male, `Ava US` Female) |
| **Synthesis & Mastering Stack** | Python `3.13` · `FastAPI` · `edge-tts 7.4.2` · `FFmpeg 8.1.1` (`loudnorm -16 LUFS`) |
| **Auto-Wake Local Bridge** | `http://127.0.0.1:18765` + Windows Chrome Native Messaging (`com.swaramp3.bridge`) |
| **Aesthetic Palette** | **Wine & Sandal** (`#76283B` Primary · `#F4E7D7` Background · `#FFF9F2` Surface · `#321922` Ink · `#B78A63` Accent) |
| **Optional Cloud Fallback** | OpenAI-compatible (`/v1/audio/speech`) & Sarvam AI (`bulbul:v2`) key slot in Settings |

---

## 🧭 Quick Navigation

- [1. Curated Voices (Telugu & English)](#-1-curated-voices-telugu--english)
- [2. Architecture & Auto-Wake Bridge](#-2-architecture--auto-wake-bridge)
- [3. Quick Start & Chrome Installation](#-3-quick-start--chrome-installation)
- [4. Verified Visual UI Gallery](#-4-verified-visual-ui-gallery)
- [5. Verification & Test Commands](#-5-verification--test-commands)

---

## 1. 🗣️ Curated Voices (Telugu & English)

| Language | Gender | Voice Name | Voice ID | Clarity & Use Case |
| :--- | :--- | :--- | :--- | :--- |
| **Telugu (`te-IN`)** | **Male** | **Mohan** | `te-IN-MohanNeural` | Clear, resonant studio narration for full Telugu transcripts |
| **Telugu (`te-IN`)** | **Female** | **Shruti** | `te-IN-ShrutiNeural` | Crisp, natural Telugu pronunciation across clauses & sandhi |
| **English (`en-IN`)** | **Male** | **Prabhat IN** | `en-IN-PrabhatNeural` | Articulate Indian English male narrator |
| **English (`en-IN`)** | **Female** | **Neerja IN** | `en-IN-NeerjaNeural` | Warm, balanced Indian English female voice |
| **English (`en-US`)** | **Male** | **Andrew US** | `en-US-AndrewMultilingualNeural` | Studio US male (also handles mixed multilingual terms) |
| **English (`en-US`)** | **Female** | **Ava US** | `en-US-AvaMultilingualNeural` | Expressive US female (multilingual-capable) |

---

## 2. 🏗️ Architecture & Auto-Wake Bridge

- **Chunking & Script Safety (`server/text_chunker.py`):** Long transcripts are cleaned (optional SRT/VTT timestamp & tag removal) and split strictly at paragraph, Telugu danda (`।`), and sentence punctuation boundaries (`<= 1,600` chars) without breaking Unicode grapheme clusters or losing words.
- **Audio Mastering (`server/tts_engine.py`):** Each chunk is synthesized via `edge-tts` with exponential-backoff retries, concatenated cleanly via `FFmpeg`, and loudness-normalized (`loudnorm=I=-16:TP=-1.5:LRA=11`, `48 kHz`, `192 kbps` MP3).
- **Zero-Friction Auto-Wake (`native_host/`):** When the Chrome extension opens and `http://127.0.0.1:18765/health` is unreachable, `background.js` invokes `chrome.runtime.sendNativeMessage("com.swaramp3.bridge", { action: "ensure_server" })` to silently launch the local FastAPI bridge in the background.

---

## 3. 🚀 Quick Start & Chrome Installation

1. **Install Python dependencies (one time):**
   ```powershell
   pip install -r server/requirements.txt
   ```
2. **Enable persistent auto-start & Chrome/Comet Native Messaging:**
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install_native_host.ps1
   powershell -ExecutionPolicy Bypass -File .\install_autostart.ps1
   ```
3. **Load the Extension in Google Chrome:**
   - Open `chrome://extensions/`
   - Enable **Developer mode** (top right)
   - Click **Load unpacked** and select:
     `L:\pr 38 (edit)\swara-mp3-extension\extension`
4. **Use SwaraMP3:**
   - Click the SwaraMP3 toolbar icon for the quick **Popup**, or click **Side Panel** / **Full Studio** for drag-and-drop file uploads (`.txt`, `.md`, `.srt`, `.vtt`).
   - Paste or drop a Telugu or English transcript, click **Preview** on any voice to audition it, select a voice, and click **Convert Transcript to MP3**.

---

## 4. 🖼️ Verified Visual UI Gallery

> ✅ Captured in headless Chromium with the unpacked MV3 extension loaded (`chrome-extension://noohiebiflegfffgnajjfdheedlgbldb`) against the live local FastAPI bridge (`0` console errors, `0` page errors, `0` horizontal overflow).

| Studio View — Telugu Transcript Converted (`Mohan · Male`) | Studio View — English Voices & Settings (`Prabhat IN · Male`) |
| :---: | :---: |
| ![Studio Telugu Conversion](./screenshots/studio_telugu_converted.png) | ![Studio English & Settings](./screenshots/studio_english_voices.png) |

| Compact Toolbar Popup (`440×640`) |
| :---: |
| ![Compact Popup View](./screenshots/popup_compact.png) |

---

## 5. ✅ Verification & Test Commands

```powershell
# Backend + Native Messaging unit & live integration tests (19/19 passed)
pytest server/tests/test_server.py native_host/tests/test_native_host.py -v

# Manual start/stop bridge helpers
.\start_bridge.bat
.\stop_bridge.bat
```
