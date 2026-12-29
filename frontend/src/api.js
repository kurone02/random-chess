async function request(path, { method = 'GET', body, signal } = {}) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch {
    throw new Error('Could not reach the server. Check your connection and try again.');
  }
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(
      typeof data?.detail === 'string' ? data.detail : 'That did not work. Check what you entered and try again.',
    );
  }
  return response;
}

export async function api(path, options) {
  const response = await request(path, options);
  return response.status === 204 ? null : response.json().catch(() => null);
}

/** For answers that arrive one by one, as a line of JSON each. */
export async function apiStream(path, options, onAnswer) {
  const response = await request(path, options);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let text = '';
  for (;;) {
    let part;
    try {
      part = await reader.read();
    } catch {
      throw new Error('The connection to the server was lost.');
    }
    if (part.done) return;
    const lines = (text + part.value).split('\n');
    text = lines.pop();
    for (const line of lines) onAnswer(JSON.parse(line));
  }
}
