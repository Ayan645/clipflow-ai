// Trusted frame program. Untrusted caption strings enter the page exclusively as text nodes.
const fs = require('node:fs');
const path = require('node:path');
// Fixed asset names only. A timeline can select a family, never a file path or URL.
const families = new Map(Object.entries({
  'Inter': 'Inter.ttf',
  'Playfair Display': 'PlayfairDisplay.ttf',
  'Manrope': 'Manrope.ttf',
  'Montserrat': 'Montserrat.ttf',
  'DM Sans': 'DMSans.ttf',
  'Bebas Neue': 'BebasNeue-Regular.ttf',
  'Cormorant Garamond': 'CormorantGaramond.ttf',
}));
const { once } = require('node:events');
const { chromium } = require('playwright-core');

function selectEmphasisIndex(words) {
  let bestIdx = Math.max(0, words.length - 1);
  let bestScore = -1;
  words.forEach((w, idx) => {
    const clean = String(w.word || '').replace(/[^a-zA-Z0-9\u0900-\u097F?!]/g, '');
    let score = clean.length * 0.4;
    if (/[?!]$/.test(String(w.word || '')) || (clean.length >= 2 && clean === clean.toUpperCase())) {
      score += 4.5;
    }
    if (idx === words.length - 1) score += 2.2;
    if (score > bestScore) {
      bestScore = score;
      bestIdx = idx;
    }
  });
  return bestIdx;
}

async function main() {
  const spec = JSON.parse(fs.readFileSync(0, 'utf8'));
  const browser = await chromium.launch({
    channel: 'chrome',
    chromiumSandbox: true,
    headless: true,
    env: { HOME: process.env.HOME, TMPDIR: process.env.TMPDIR, LANG: 'en_US.UTF-8' },
    args: ['--disable-background-networking', '--disable-component-update', '--disable-sync'],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: spec.width, height: spec.height },
      offline: true,
      serviceWorkers: 'block',
    });
    await page.route('**/*', (route) => route.abort());
    await page.setContent(`
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'">
      <style>
        * { box-sizing: border-box; }
        body { margin: 0; background: transparent; overflow: hidden; }
        #hook, #captions-wrap {
          position: absolute;
          left: 50%;
          transform: translateX(-50%);
          width: max-content;
          max-width: 82%;
          text-align: center;
          color: #FFFFFF;
          overflow-wrap: anywhere;
          text-wrap: balance;
        }
        #hook {
          top: 12.5%;
          font: 600 6.2vw/1.08 ClipFont1, Georgia, serif;
          text-shadow: 0 3px 16px rgba(0, 0, 0, 0.72), 0 1px 3px rgba(0, 0, 0, 0.9);
          padding: 0.2em 0.55em;
          border-radius: 0.24em;
        }
        #hook:empty { display: none; }
        #hook.hook-title_card {
          background: rgba(12, 16, 24, 0.74);
          border: 1px solid rgba(255, 255, 255, 0.16);
          box-shadow: 0 12px 34px rgba(0, 0, 0, 0.45);
          letter-spacing: 0.02em;
        }
        #captions-wrap {
          transform: translate(-50%, -50%);
          display: flex;
          flex-direction: column;
          align-items: center;
        }
        #captions {
          line-height: 1.2;
          text-shadow: 0 3px 14px rgba(0, 0, 0, 0.78), 0 1px 2px rgba(0, 0, 0, 0.92);
        }
        #captions:empty { display: none; }
        .word {
          display: inline-block;
          max-width: 100%;
          padding: 0 0.055em;
          transition: none;
        }
        .lead {
          font-size: 0.76em;
          font-weight: 500;
          letter-spacing: 0.09em;
          text-transform: uppercase;
          opacity: 0.9;
        }
        .editorial-serif {
          font-family: ClipFont1, Georgia, serif !important;
          font-style: italic;
          font-weight: 600;
          font-size: 1.12em;
        }
        .active {
          color: var(--accent);
        }
        /* Style presets — clean editorial hierarchy without generic dark pill boxes */
        .style-cinematic_editorial #captions {
          text-shadow: 0 4px 18px rgba(0, 0, 0, 0.85), 0 1px 2px rgba(0, 0, 0, 0.95);
        }
        .style-luxury_editorial #captions {
          text-shadow: 0 3px 14px rgba(24, 18, 12, 0.72);
        }
        .style-vintage_film #captions {
          color: #F6EFE2;
          text-shadow: 0 2px 12px rgba(20, 12, 6, 0.82);
        }
        .style-documentary #captions {
          font-weight: 500;
          text-shadow: 0 2px 10px rgba(0, 0, 0, 0.82);
        }
        .style-minimalist #captions {
          font-weight: 400;
          text-shadow: 0 1px 8px rgba(0, 0, 0, 0.68);
        }
        .style-streamer_reaction .active {
          text-shadow: 0 0 18px rgba(249, 115, 22, 0.45), 0 3px 10px rgba(0, 0, 0, 0.9);
          transform-origin: center bottom;
        }
        .style-gaming #captions {
          background: rgba(11, 15, 25, 0.72);
          border: 1px solid rgba(56, 189, 248, 0.24);
          border-radius: 0.22em;
          padding: 0.16em 0.42em;
          box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
        }
        .style-kinetic_typography #captions {
          text-transform: uppercase;
          letter-spacing: 0.04em;
          text-shadow: 0 4px 16px rgba(0, 0, 0, 0.88);
        }
        .style-vox_editorial #captions {
          background: #F4EFE6F5;
          color: #18181B;
          border: 1px solid #D4CCBE;
          border-radius: 6px;
          padding: 0.18em 0.48em;
          box-shadow: 5px 7px 0 rgba(12, 14, 18, 0.45);
          text-shadow: none;
        }
        .style-vox_editorial .active {
          color: #18181B;
          background: #FACC15C8;
          border-radius: 3px;
          padding: 0 0.14em;
        }
        .single-word-mode #captions {
          display: inline-flex;
          align-items: baseline;
          justify-content: center;
          font-size: 1.24em;
          font-weight: 800;
          letter-spacing: 0.01em;
        }
        .style-emotional_storytelling #captions {
          text-shadow: 0 3px 16px rgba(15, 10, 5, 0.78);
        }
        #underline-bar {
          display: none;
          margin-top: 0.24em;
          height: 4px;
          border-radius: 999px;
          background: linear-gradient(90deg, transparent 0%, var(--accent) 18%, var(--accent) 82%, transparent 100%);
        }
        .has-underline #underline-bar {
          display: block;
        }
      </style>
      <div id="hook"></div>
      <div id="captions-wrap">
        <div id="captions"></div>
        <div id="underline-bar"></div>
      </div>
    `);

    const fonts = [spec.font_family || 'Inter', spec.secondary_font_family || 'Playfair Display'];
    for (const [index, family] of fonts.entries()) {
      const file = families.get(family) || (index ? 'PlayfairDisplay.ttf' : 'Inter.ttf');
      const data = fs.readFileSync(path.join(__dirname, '../assets/fonts', file)).toString('base64');
      await page.evaluate(
        async ({ index, data }) => {
          const face = new FontFace('ClipFont' + index, 'url(data:font/ttf;base64,' + data + ')', {
            weight: '100 900',
          });
          await face.load();
          document.fonts.add(face);
        },
        { index, data }
      );
    }

    const subtitleStyle = String(spec.subtitle_style || 'modern_podcast');
    const hookStyle = String(spec.hook_style || 'animated_headline');

    await page.evaluate(
      (s) => {
        const wrap = document.querySelector('#captions-wrap');
        wrap.className = 'style-' + s.subtitle_style;
        if (s.subtitle_style === 'luxury_editorial' || s.subtitle_style === 'kinetic_typography') {
          wrap.classList.add('has-underline');
        }
        if (
          s.caption_mode === 'single_word' ||
          (s.caption_mode === 'auto' &&
            [
              'modern_podcast',
              'studio_podcast',
              'cinematic_editorial',
              'emotional_storytelling',
              'luxury_editorial',
              'documentary',
              'minimalist',
              'streamer_reaction',
              'gaming',
              'kinetic_typography',
            ].includes(s.subtitle_style))
        ) {
          wrap.classList.add('single-word-mode');
        }
        const captions = document.querySelector('#captions');
        captions.style.fontFamily = 'ClipFont0, "Kohinoor Devanagari", Arial, sans-serif';
        captions.style.fontWeight = String(s.font_weight || 600);
        captions.style.fontSize = ((s.subtitle_font_size || 56) * s.width) / 1080 + 'px';
        captions.style.color = s.subtitle_style === 'vox_editorial' ? '#18181B' : (s.subtitle_primary_color || '#FFFFFF');
        captions.style.letterSpacing = (s.letter_spacing || 0) + 'px';
        captions.style.lineHeight = String(s.line_spacing || 1.2);
        const hookEl = document.querySelector('#hook');
        hookEl.className = s.hook_style === 'title_card' ? 'hook-title_card' : '';
        hookEl.style.top = ((s.hook_position_y_pct ?? 0.125) * 100) + '%';
        hookEl.style.fontFamily =
          s.subtitle_style === 'cinematic_editorial' || s.subtitle_style === 'luxury_editorial'
            ? 'ClipFont1, Georgia, serif'
            : 'ClipFont0, "Kohinoor Devanagari", sans-serif';
        document.documentElement.style.setProperty('--accent', s.subtitle_highlight_color || '#EAB308');
      },
      {
        width: spec.width,
        subtitle_style: subtitleStyle,
        caption_mode: String(spec.caption_mode || 'auto'),
        hook_style: hookStyle,
        hook_position_y_pct: spec.hook_position_y_pct ?? 0.125,
        font_weight: spec.font_weight,
        subtitle_font_size: spec.subtitle_font_size,
        subtitle_primary_color: spec.subtitle_primary_color,
        subtitle_highlight_color: spec.subtitle_highlight_color,
        letter_spacing: spec.letter_spacing || 0,
        line_spacing: spec.line_spacing || 1.2,
      }
    );

    const allText =
      String(spec.hook_text || '') +
      spec.groups.flatMap((g) => g.words.map((w) => w.word)).join(' ');
    const missing = await page.evaluate((text) => {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 64;
      const ctx = canvas.getContext('2d');
      function signature(ch) {
        ctx.clearRect(0, 0, 64, 64);
        ctx.font = '32px ClipFont0, "Kohinoor Devanagari", "Apple Color Emoji", Arial, sans-serif';
        ctx.fillText(ch, 2, 43);
        return canvas.toDataURL();
      }
      const tofu = signature(String.fromCodePoint(0x10ffff));
      return [...new Set(text)]
        .filter((ch) => !/\s/u.test(ch) && signature(ch) === tofu)
        .map((ch) => 'U+' + ch.codePointAt(0).toString(16).toUpperCase());
    }, allText);
    if (missing.length) {
      throw Error('Missing glyphs in local browser fonts: ' + missing.join(', '));
    }

    let cursor = 0;
    let previousState = null;
    let lastPng = null;
    const mixedSerifStyles = new Set([
      'cinematic_editorial',
      'luxury_editorial',
      'vintage_film',
      'emotional_storytelling',
    ]);

    for (const frame of spec.frames) {
      const time = frame / spec.fps;
      while (cursor < spec.groups.length) {
        const gEnd = Math.max(spec.groups[cursor].end, spec.groups[cursor].start + 0.12);
        if (time >= gEnd) cursor++;
        else break;
      }
      const group = spec.groups[cursor];
      const visible = Boolean(group && time >= group.start);
      const titleVisible = Boolean(spec.hook_text) && time < spec.hook_duration_sec;
      const moving = (visible && time - group.start < 0.24) || (titleVisible && time < 0.34);
      const active = visible ? group.words.map((w) => time >= w.start && time < Math.max(w.end, w.start + 0.12)) : [];
      const state = JSON.stringify([visible ? cursor : -1, active, titleVisible, moving ? frame : null]);
      if (state === previousState) {
        if (!process.stdout.write(lastPng)) await once(process.stdout, 'drain');
        continue;
      }

      const emphIdx = visible ? selectEmphasisIndex(group.words) : -1;
      await page.evaluate(
        ({ group, time, hook, hookEnd, y, styleName, emphIdx, useMixedSerif, strictQc }) => {
          const wrap = document.querySelector('#captions-wrap');
          const captions = document.querySelector('#captions');
          const underline = document.querySelector('#underline-bar');
          captions.replaceChildren();
          wrap.style.top = y * 100 + '%';
          wrap.style.maxWidth = '82%';

          if (group && time >= group.start) {
            const p = Math.min(1, Math.max(0, (time - group.start) / 0.22));
            const ease = 1 - Math.pow(1 - p, 3);
            const nWords = group.words.length;

            group.words.forEach((word, idx) => {
              const span = document.createElement('span');
              span.textContent = word.word;
              span.classList.add('word');
              const wEnd = Math.max(word.end, word.start + 0.12);
              const isActive = time >= word.start && time < wEnd;
              if (nWords === 1 && ['studio_podcast', 'modern_podcast', 'minimalist', 'cinematic_editorial', 'emotional_storytelling', 'luxury_editorial', 'documentary'].includes(styleName)) {
                const phase = Math.min(1, Math.max(0, (time - word.start) / Math.max(.001, Math.min(.085, (wEnd - word.start) / 3))));
                span.style.opacity = String(.88 + .12 * phase);
                span.style.whiteSpace = 'nowrap';
                if (styleName === 'cinematic_editorial' || styleName === 'emotional_storytelling') {
                  span.style.fontFamily = 'ClipFont1, "Cormorant Garamond", Georgia, serif';
                  span.style.fontStyle = 'italic';
                  span.style.color = '#FAF6EE';
                  span.style.fontWeight = '700';
                } else if (styleName === 'luxury_editorial') {
                  span.style.fontFamily = 'ClipFont1, "Playfair Display", Georgia, serif';
                  span.style.fontStyle = 'italic';
                  span.style.color = '#FFFDF9';
                  span.style.fontWeight = '700';
                } else if (styleName === 'documentary') {
                  span.style.color = '#F8F6F0';
                  span.style.fontWeight = '700';
                } else if (styleName === 'minimalist') {
                  span.style.color = '#F8F6F0';
                  span.style.fontWeight = '600';
                  span.style.transform = `translateY(${(1-phase)*.02}em)`;
                } else if (styleName === 'modern_podcast') {
                  span.style.color = '#F8F6F0';
                  span.style.fontWeight = '700';
                  span.style.transform = `translateY(${(1-phase)*.02}em)`;
                } else {
                  span.style.color = '#FBF7EE';
                  span.style.fontWeight = '800';
                  span.style.opacity = String(.93 + .07 * phase);
                  span.style.transform = `translateY(${(1-phase)*.025}em)`;
                }
                captions.append(span);
                if (span.scrollWidth > wrap.clientWidth) {
                  const size = parseFloat(getComputedStyle(span).fontSize);
                  span.style.fontSize = `${size * (wrap.clientWidth - 2) / span.scrollWidth}px`;
                }
                return;
              }
              if (useMixedSerif) {
                if (nWords >= 3 && idx === 0) {
                  span.classList.add('lead');
                } else if (idx === emphIdx || idx === nWords - 1) {
                  span.classList.add('editorial-serif');
                }
              }
              if (idx === emphIdx || isActive) {
                span.classList.add('active');
              }
              const staggerP = Math.min(1, Math.max(0, (time - group.start - idx * 0.018) / 0.20));
              const staggerEase = 1 - Math.pow(1 - staggerP, 3);
              const popScale =
                isActive && (styleName === 'streamer_reaction' || styleName === 'kinetic_typography')
                  ? ' scale(1.06)'
                  : '';
              span.style.opacity = String(0.15 + 0.85 * staggerEase);
              span.style.transform = `translateY(${(1 - staggerEase) * 0.36}em)${popScale}`;
              span.style.clipPath = `inset(0 0 ${(1 - staggerEase) * 88}% 0)`;
              span.style.filter = `blur(${(1 - staggerEase) * 1.8}px)`;
              captions.append(span, ' ');
            });

            underline.style.width = Math.round(ease * 86) + '%';
            underline.style.opacity = String(ease * 0.92);

            // Prevent isolated single orphan word when > 2 lines unless strict QA requests throwing
            for (const candWidth of ['82%', '74%', '66%']) {
              wrap.style.maxWidth = candWidth;
              const lines = new Map();
              for (const node of captions.children) {
                const row = node.offsetTop;
                lines.set(row, (lines.get(row) || 0) + 1);
              }
              if (!(lines.size > 2 && [...lines.values()].at(-1) === 1)) {
                break;
              }
              if (strictQc && candWidth === '82%') {
                throw Error('Caption wraps to an isolated last word; split this phrase.');
              }
            }
          } else {
            underline.style.width = '0%';
          }

          const title = document.querySelector('#hook');
          const hookP = Math.min(1, Math.max(0, time / 0.30));
          const hookEase = 1 - Math.pow(1 - hookP, 3);
          title.textContent = time < hookEnd ? hook : '';
          title.style.opacity = time < hookEnd ? String(hookEase) : '0';
          title.style.transform = `translate(-50%, ${(1 - hookEase) * 14}px)`;
          title.style.clipPath = `inset(0 ${100 * Math.pow(1 - hookP, 2)}% 0 0)`;

          for (const el of [title, wrap]) {
            const r = el.getBoundingClientRect();
            if (el.textContent && (el.scrollWidth > el.clientWidth + 2 || r.top < 0 || r.bottom > innerHeight)) {
              if (strictQc) {
                throw Error('Text exceeds the safe area; shorten the hook or captions.');
              }
            }
          }
        },
        {
          group: group || null,
          time,
          hook: spec.hook_text,
          hookEnd: spec.hook_duration_sec,
          y: group?.anchor_y ?? spec.subtitle_position_y_pct,
          styleName: subtitleStyle,
          emphIdx,
          useMixedSerif: mixedSerifStyles.has(subtitleStyle),
          strictQc: Boolean(spec.strict_qc),
        }
      );

      lastPng = await page.screenshot({ omitBackground: true, timeout: 15000 });
      previousState = state;
      if (!process.stdout.write(lastPng)) await once(process.stdout, 'drain');
    }
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
