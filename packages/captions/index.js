// Work in integer milliseconds so rounding cannot create overlapping output cues.
function milliseconds(seconds) {
  const value = Math.round(seconds * 1000);
  if (!Number.isFinite(seconds) || seconds < 0 || !Number.isSafeInteger(value)) {
    throw new RangeError('Expected a non-negative time in seconds');
  }
  return value;
}

export function wordCues(words) {
  if (!Array.isArray(words)) throw new TypeError('Expected an array of timed words');
  const cues = [];
  for (const token of words) {
    if (typeof token?.word !== 'string') throw new TypeError('Expected a word string');
    const text = token.word.trim();
    if (!text) continue;
    if (/[\s\u0000]/u.test(text)) throw new TypeError('Expected one word per token');
    const startMs = milliseconds(token.start);
    const endMs = milliseconds(token.end);
    if (endMs <= startMs) throw new RangeError('Each word must last at least one millisecond after rounding');
    const previous = cues.at(-1);
    if (previous) {
      if (startMs <= previous.startMs) throw new RangeError('Word starts must increase after rounding');
      previous.endMs = Math.min(previous.endMs, startMs);
    }
    cues.push({ text, startMs, endMs });
  }
  return cues;
}

function timestamp(ms, separator) {
  const pad = n => String(n).padStart(2, '0');
  return [Math.floor(ms / 3600000), Math.floor(ms / 60000) % 60, Math.floor(ms / 1000) % 60]
    .map(pad).join(':') + separator + String(ms % 1000).padStart(3, '0');
}

function serialize(words, vtt) {
  const time = ms => timestamp(ms, vtt ? '.' : ',');
  const blocks = wordCues(words).map(({ text, startMs, endMs }, i) => {
    const escaped = text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
    const index = vtt ? '' : (i + 1) + '\n';
    return index + time(startMs) + ' --> ' + time(endMs) + '\n' + escaped + '\n\n';
  });
  return (vtt ? 'WEBVTT\n\n' : '') + blocks.join('');
}

export const toSrt = words => serialize(words, false);
export const toWebVtt = words => serialize(words, true);
