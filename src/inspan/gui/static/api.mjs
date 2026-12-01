// fetch wrapper: token header, error envelope, 30 s limit, and bounded retry for reads only.

export const RETRY_DELAYS = [500, 1000, 2000, 4000, 8000];
export const RETRY_CODES = new Set(['STORE_BUSY', 'GUI_BUSY']);
export const READ_TIMEOUT = 30000;
export const WRITE_TIMEOUT = 60000; // saving renders a document; a stuck request must not disable the button forever

// `details` is the server's error object as it came ({code, message, ...}): some codes carry more than
// those two (the blocked items of a review batch, the revisions that went stale, a session's state),
// and the screen that sent the request shows them. null for a failure that has no body of the server.
export class ApiError extends Error {
  constructor(status, code, message, details = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

// Reads retry on busy codes with backoff; writes never retry automatically.
export function shouldRetry(method, code, attempt) {
  return method === 'GET' && RETRY_CODES.has(code) && attempt < RETRY_DELAYS.length;
}

export function retryDelay(attempt) {
  return RETRY_DELAYS[Math.min(attempt, RETRY_DELAYS.length - 1)];
}

export function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === '') continue;
    for (const item of Array.isArray(value) ? value : [value]) search.append(key, String(item));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

function token() {
  if (typeof document === 'undefined') return '';
  const meta = document.querySelector('meta[name="inspan-token"]');
  return meta ? meta.content : '';
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Latest-request channels: starting a new request on a channel aborts the previous one, so a
// slow earlier answer (filters, focus, search) can never overwrite a newer one.
const channels = new Map();
export function latest(name) {
  if (channels.has(name)) channels.get(name).abort();
  const controller = new AbortController();
  channels.set(name, controller);
  return controller.signal;
}

export async function api(path, {
  params, method = 'GET', body, onRetry, fetchImpl = fetch, wait = sleep, signal, retry = true,
} = {}) {
  const url = path + query(params);
  for (let attempt = 0; ; attempt += 1) {
    if (signal && signal.aborted) throw new ApiError(0, 'ABORTED', 'superseded by a newer request');
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (signal) signal.addEventListener('abort', abort, { once: true });
    const timer = setTimeout(abort, method === 'GET' ? READ_TIMEOUT : WRITE_TIMEOUT);
    let response;
    try {
      response = await fetchImpl(url, {
        method,
        headers: { 'X-Inspan-Token': token(), ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
        credentials: 'same-origin',
      });
    } catch (error) {
      if (signal && signal.aborted) throw new ApiError(0, 'ABORTED', 'superseded by a newer request');
      if (error && error.name === 'AbortError') throw new ApiError(0, 'TIMEOUT', 'request timed out');
      throw new ApiError(0, 'NETWORK', String(error && error.message ? error.message : error));
    } finally {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', abort);
    }
    let payload = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (signal && signal.aborted) throw new ApiError(0, 'ABORTED', 'superseded by a newer request');
    if (response.ok && payload) return payload;
    const said = payload && payload.error && typeof payload.error === 'object' ? payload.error : null;
    const error = said || { code: 'INTERNAL_ERROR', message: `HTTP ${response.status}` };
    if (retry && shouldRetry(method, error.code, attempt)) {
      if (onRetry) onRetry(attempt + 1, error.code);
      await wait(retryDelay(attempt));
      continue;
    }
    throw new ApiError(response.status, error.code, error.message, said);
  }
}
