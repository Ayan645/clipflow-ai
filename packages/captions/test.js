import test from 'node:test';
import assert from 'node:assert/strict';
import { wordCues, toSrt, toWebVtt } from './index.js';

const w = (word, start, end) => ({ word, start, end });
const sample = [w(' Hello', 0.01, 0.25), w('दुनिया', 0.65, 1)];

test('preserves silence, Unicode and clip-relative time', () => {
  assert.equal(toSrt(sample), '1\n00:00:00,010 --> 00:00:00,250\nHello\n\n2\n00:00:00,650 --> 00:00:01,000\nदुनिया\n\n');
});

test('trims an overlap without modifying the original tokens', () => {
  const tokens = [w('A', 0, 2), w('B', 1.5, 3)];
  assert.equal(wordCues(tokens)[0].endMs, 1500);
  assert.equal(tokens[0].end, 2);
});

test('WebVTT handles hour rollover and escapes markup', () => {
  assert.equal(toWebVtt([w('<A&B>', 3599.9999, 3601)]), 'WEBVTT\n\n01:00:00.000 --> 01:00:01.000\n&lt;A&amp;B&gt;\n\n');
});

test('skips blank tokens and handles empty documents', () => {
  assert.equal(toSrt([w(' ', 0, 1)]), '');
  assert.equal(toWebVtt([]), 'WEBVTT\n\n');
});

test('rejects multi-word and malformed tokens', () => {
  for (const token of [w('a b', 0, 1), w('a\nb', 0, 1), {}, null]) {
    assert.throws(() => toSrt([token]), TypeError);
  }
});

test('rejects ambiguous order and timestamps', () => {
  for (const words of [[w('a', -1, 2)], [w('a', 0, Infinity)], [w('a', 0, 0.0001)],
    [w('a', 1, 2), w('b', 1.0001, 3)], [w('a', 1, 2), w('b', 0, 1)]]) {
    assert.throws(() => wordCues(words), RangeError);
  }
});
