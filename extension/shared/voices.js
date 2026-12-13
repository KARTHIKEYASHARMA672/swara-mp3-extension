/**
 * Curated Telugu & English Studio Voices supported by SwaraMP3.
 * IDs match the Edge-TTS backend voice identifiers verbatim.
 */

export const CURATED_VOICES = Object.freeze([
  {
    id: "te-IN-MohanNeural",
    name: "Mohan",
    label: "Mohan",
    language: "Telugu",
    languageGroup: "telugu",
    region: "India",
    locale: "te-IN",
    gender: "Male",
    tag: "Telugu · India",
    supportsTelugu: true,
    description: "Warm, articulate Telugu male studio narrator.",
  },
  {
    id: "te-IN-ShrutiNeural",
    name: "Shruti",
    label: "Shruti",
    language: "Telugu",
    languageGroup: "telugu",
    region: "India",
    locale: "te-IN",
    gender: "Female",
    tag: "Telugu · India",
    supportsTelugu: true,
    description: "Clear, expressive Telugu female studio narrator.",
  },
  {
    id: "en-IN-PrabhatNeural",
    name: "Prabhat",
    label: "Prabhat IN",
    language: "English",
    languageGroup: "english",
    region: "India",
    locale: "en-IN",
    gender: "Male",
    tag: "English · India",
    supportsTelugu: false,
    description: "Balanced Indian English male voice for explainers & notes.",
  },
  {
    id: "en-IN-NeerjaNeural",
    name: "Neerja",
    label: "Neerja IN",
    language: "English",
    languageGroup: "english",
    region: "India",
    locale: "en-IN",
    gender: "Female",
    tag: "English · India",
    supportsTelugu: false,
    description: "Crisp Indian English female voice for briefings & lectures.",
  },
  {
    id: "en-US-AndrewMultilingualNeural",
    name: "Andrew",
    label: "Andrew US",
    language: "English",
    languageGroup: "english",
    region: "US",
    locale: "en-US",
    gender: "Male",
    tag: "English · US (Multilingual)",
    supportsTelugu: true,
    description: "Rich US English male multilingual narrator.",
  },
  {
    id: "en-US-AvaMultilingualNeural",
    name: "Ava",
    label: "Ava US",
    language: "English",
    languageGroup: "english",
    region: "US",
    locale: "en-US",
    gender: "Female",
    tag: "English · US (Multilingual)",
    supportsTelugu: true,
    description: "Natural US English female multilingual narrator.",
  },
]);

export const DEFAULT_VOICE_ID = "te-IN-ShrutiNeural";

/**
 * Look up a curated voice object by its backend ID.
 * @param {string} voiceId
 * @returns {object | undefined}
 */
export function getVoiceById(voiceId) {
  return CURATED_VOICES.find((voice) => voice.id === voiceId);
}

/**
 * Return voices grouped into Telugu and English arrays.
 * @returns {{ telugu: object[], english: object[] }}
 */
export function getGroupedVoices() {
  return {
    telugu: CURATED_VOICES.filter((v) => v.languageGroup === "telugu"),
    english: CURATED_VOICES.filter((v) => v.languageGroup === "english"),
  };
}
