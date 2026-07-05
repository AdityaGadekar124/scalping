// Thin fetch wrapper. The dashboard secret is entered by the operator at
// login and kept in localStorage — no backend secrets ever ship in the bundle.

export function getToken() {
  return localStorage.getItem('dashboard_token') || '';
}

export function setToken(token) {
  localStorage.setItem('dashboard_token', token);
}

export function clearToken() {
  localStorage.removeItem('dashboard_token');
}

async function request(method, path, body) {
  const resp = await fetch(`/api${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${getToken()}`,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (resp.status === 401) {
    const err = new Error('unauthorized');
    err.unauthorized = true;
    throw err;
  }
  if (!resp.ok) {
    let detail = `${resp.status}`;
    try {
      const data = await resp.json();
      detail = data.detail || detail;
    } catch { /* not json */ }
    throw new Error(detail);
  }
  return resp.json();
}

export const api = {
  get: (path) => request('GET', path),
  post: (path, body) => request('POST', path, body ?? {}),
  put: (path, body) => request('PUT', path, body),
};

export function wsUrl() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${proto}://${location.host}/ws?token=${encodeURIComponent(getToken())}`;
}
