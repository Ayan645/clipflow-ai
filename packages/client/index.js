/** A read-only client for a local ClipFlow workstation. */
export class ClipFlowError extends Error {
  constructor(status, message) {
    super(message);
    this.name = 'ClipFlowError';
    this.status = status;
  }
}

function positiveId(id) {
  if (!Number.isSafeInteger(id) || id <= 0) {
    throw new RangeError('Expected a positive integer ID');
  }
  return String(id);
}

export function createClient({ baseUrl = 'http://127.0.0.1:8742', timeoutMs = 10000 } = {}) {
  const url = new URL(baseUrl);
  if (!['http:', 'https:'].includes(url.protocol) ||
      !['127.0.0.1', 'localhost'].includes(url.hostname) ||
      url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new TypeError('Use a local ClipFlow origin such as http://127.0.0.1:8742');
  }
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 2147483647) {
    throw new RangeError('Invalid timeout in milliseconds');
  }

  async function read(path) {
    const response = await fetch(new URL('/api/' + path, url), {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(timeoutMs),
      redirect: 'error',
      credentials: 'omit'
    });
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      const detail = typeof body?.detail === 'string' ? body.detail : 'ClipFlow request failed';
      throw new ClipFlowError(response.status, detail);
    }
    return response.json();
  }

  return Object.freeze({
    health: () => read('system/health'),
    clips: () => read('clips'),
    clip: id => read('clips/' + positiveId(id)),
    jobs: () => read('jobs'),
    job: id => read('jobs/' + positiveId(id)),
    moments({ sourceId, campaignId } = {}) {
      const query = new URLSearchParams();
      if (sourceId !== undefined) query.set('source_id', positiveId(sourceId));
      if (campaignId !== undefined) query.set('campaign_id', positiveId(campaignId));
      return read('moments' + (query.size ? '?' + query : ''));
    }
  });
}
