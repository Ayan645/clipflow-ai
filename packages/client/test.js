import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createClient, ClipFlowError } from './index.js';

async function localApi(t, handler, timeoutMs) {
  const server = createServer(handler);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { server.close(); server.closeAllConnections(); });
  return createClient({ baseUrl: 'http://127.0.0.1:' + server.address().port, timeoutMs });
}

test('read-only paths and filters match the workstation API', async t => {
  const client = await localApi(t, (req, res) => res.end(JSON.stringify([req.method, req.url])));
  for (const [request, path] of [
    [() => client.health(), 'system/health'],
    [() => client.clips(), 'clips'],
    [() => client.clip(12), 'clips/12'],
    [() => client.jobs(), 'jobs'],
    [() => client.job(9), 'jobs/9'],
    [() => client.moments(), 'moments'],
    [() => client.moments({ sourceId: 7, campaignId: 3 }), 'moments?source_id=7&campaign_id=3']
  ]) assert.deepEqual(await request(), ['GET', '/api/' + path]);
});

test('does not accept remote origins or embedded credentials', () => {
  for (const baseUrl of ['https://example.org', 'http://localhost/path', 'http://user@localhost']) {
    assert.throws(() => createClient({ baseUrl }), TypeError);
  }
});

test('rejects malformed inputs before network access', () => {
  assert.throws(() => createClient({ timeoutMs: 0 }), RangeError);
  for (const id of [0, 1.2, NaN, '1', -1]) assert.throws(() => createClient().clip(id), RangeError);
  assert.throws(() => createClient().moments({ sourceId: 0 }), RangeError);
});

test('exposes FastAPI error details', async t => {
  const client = await localApi(t, (_, res) => res.writeHead(404).end('{"detail":"Clip not found"}'));
  await assert.rejects(client.clip(7), e => e instanceof ClipFlowError && e.status === 404 && e.message === 'Clip not found');
});

test('handles non-JSON errors', async t => {
  const client = await localApi(t, (_, res) => res.writeHead(503).end('offline'));
  await assert.rejects(client.jobs(), { status: 503, message: 'ClipFlow request failed' });
});

test('does not follow redirects', async t => {
  const client = await localApi(t, (_, res) => res.writeHead(302, { Location: '/redirect' }).end());
  await assert.rejects(client.health(), TypeError);
});

test('times out unresponsive requests', async t => {
  const client = await localApi(t, () => {}, 60);
  await assert.rejects(client.health(), { name: 'TimeoutError' });
});
