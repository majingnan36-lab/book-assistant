export function sessionId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, '0')).join('');
}

export function jsonOptions(method, data, signal, session) {
  const headers = { 'Content-Type': 'application/json' };
  if (session) headers['X-Book-Session'] = session;
  return { method, signal, headers, body: JSON.stringify(data) };
}

export async function responseError(response, fallback) {
  const problem = await response.json().catch(() => null);
  return new Error(typeof problem?.detail === 'string' ? problem.detail : fallback);
}

export async function fetchJson(url, options, fallback = '暂时无法读取，请重试。') {
  const response = await fetch(url, options);
  if (!response.ok) throw await responseError(response, fallback);
  return response.json();
}

export function pageLabel([first, last]) {
  return `PDF 第 ${first === last ? first : `${first}–${last}`} 页`;
}
