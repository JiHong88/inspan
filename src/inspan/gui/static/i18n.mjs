// UI language: English by default, Korean on request. The choice is a per-viewer preference
// (localStorage `inspan:lang`); switching reloads the page so every module reads one table.
import * as en from './strings.en.mjs';
import * as ko from './strings.ko.mjs';

export const LANGUAGES = { en: 'English', ko: '한국어' }; // each name in its own language
const TABLES = { en, ko };
const KEY = 'inspan:lang';

export function pickLanguage(stored) {
  return Object.hasOwn(TABLES, stored) ? stored : 'en';
}

function stored() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export const LANG = pickLanguage(stored());
export const S = TABLES[LANG].S;

// How the GUI reacts to each error code; only the message text depends on the language.
// The editing phase adds write codes with the same shape.
const POLICY = {
  STORE_BUSY: { retry: true, action: 'wait' },
  GUI_BUSY: { retry: true, action: 'wait' },
  RECOVERY_REQUIRED: { retry: false, action: 'recover' },
  NOT_FOUND: { retry: false, action: 'reload' },
  INVALID_INPUT: { retry: false, action: 'fix' },
  INVALID_QUERY: { retry: false, action: 'fix' },
  INVALID_HISTORY: { retry: false, action: 'report' },
  INVALID_MODEL: { retry: false, action: 'fix' },
  SOURCE_CHANGED: { retry: false, action: 'fix' },
  FOLDER_MISSING: { retry: false, action: 'fix' },
  STORE_ERROR: { retry: false, action: 'report' },
  FORBIDDEN_ORIGIN: { retry: false, action: 'reload' },
  OUTPUT_EXISTS: { retry: false, action: 'fix' },
  OUTPUT_WRITE_FAILED: { retry: false, action: 'fix' },
  PAYLOAD_TOO_LARGE: { retry: false, action: 'fix' },
  NETWORK: { retry: false, action: 'reload' },
  TIMEOUT: { retry: false, action: 'retry' },
  INTERNAL_ERROR: { retry: false, action: 'report' },
};

export function errorPolicy(messages) {
  return Object.fromEntries(Object.entries(POLICY).map(([code, row]) => [code, { message: messages[code], ...row }]));
}

export const ERROR_POLICY = errorPolicy(TABLES[LANG].MESSAGES);

export function errorMessage(code, fallback) {
  return (ERROR_POLICY[code] && ERROR_POLICY[code].message) || fallback || code;
}

export function setLanguage(lang) {
  try {
    localStorage.setItem(KEY, pickLanguage(lang));
  } catch {
    // storage blocked: the page stays in the current language
  }
  location.reload();
}
