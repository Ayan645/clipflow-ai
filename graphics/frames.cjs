// Trusted frame program. Untrusted caption strings enter the page exclusively as text nodes.
const fs = require('node:fs');
const path = require('node:path');
// Fixed asset names only. A timeline can select a family, never a file path or URL.
const families = new Map(Object.entries({
  'Inter':'Inter.ttf', 'Playfair Display':'PlayfairDisplay.ttf', 'Manrope':'Manrope.ttf',
  'Montserrat':'Montserrat.ttf', 'DM Sans':'DMSans.ttf', 'Bebas Neue':'BebasNeue-Regular.ttf',
  'Cormorant Garamond':'CormorantGaramond.ttf',
}));
const { once } = require('node:events');
const { chromium } = require('playwright-core');

async function main() {
  const spec = JSON.parse(fs.readFileSync(0, 'utf8'));
  const browser = await chromium.launch({
    channel: 'chrome', chromiumSandbox: true, headless: true,
    env: { HOME: process.env.HOME, TMPDIR: process.env.TMPDIR, LANG: 'en_US.UTF-8' },
    args: ['--disable-background-networking', '--disable-component-update', '--disable-sync'],
  });
  try {
    const page = await browser.newPage({viewport: {width: spec.width, height: spec.height},
      offline: true, serviceWorkers: 'block'});
    await page.route('**/*', route => route.abort());
    await page.setContent(`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'">
      <style>
      * {box-sizing:border-box} body {margin:0;background:transparent}
      #hook,#captions {position:absolute;left:9%;width:82%;text-align:center;color:white;
        overflow-wrap:anywhere;text-wrap:balance;line-height:1.12;text-shadow:0 1px 4px #111}
      #hook {top:13%;font:italic 600 8vw/1.02 Georgia,serif}
      #captions {font:700 6.4vw/1.2 Helvetica,Arial,sans-serif;transform:translateY(-50%)}
      span {display:inline-block;max-width:100%;padding:0 .045em}
      #captions {background:#131821ed;border-radius:.26em;padding:.12em .36em;width:max-content;max-width:82%;left:50%;transform:translate(-50%,-50%)}
      #captions:empty {display:none}
      .accent {font-family:ClipFont1,Georgia,serif;font-style:italic}
      .active {color:var(--accent)}
      </style><div id="hook"></div><div id="captions"></div>`);
    const fonts = [spec.font_family || 'Inter', spec.secondary_font_family || 'Playfair Display'];
    for (const [index,family] of fonts.entries()) {
      const file = families.get(family) || (index ? 'PlayfairDisplay.ttf' : 'Inter.ttf');
      const data = fs.readFileSync(path.join(__dirname, '../assets/fonts', file)).toString('base64');
      await page.evaluate(async ({index,data}) => {
        const face = new FontFace('ClipFont' + index, 'url(data:font/ttf;base64,'+data+')',
          {weight:'100 900'});
        await face.load();
        document.fonts.add(face);
      }, {index,data});
    }
    await page.evaluate(s => {
      const captions = document.querySelector('#captions');
      captions.style.fontFamily = 'ClipFont0, sans-serif';
      captions.style.fontWeight = String(s.font_weight || 700);
      captions.style.fontSize = ((s.subtitle_font_size || 64)*s.width/1080)+'px';
      captions.style.color = s.subtitle_primary_color || '#ffffff';
      document.querySelector('#hook').style.fontFamily = 'ClipFont1, serif';
      document.documentElement.style.setProperty('--accent',s.subtitle_highlight_color || '#ffe99c');
    }, {width:spec.width,font_weight:spec.font_weight,subtitle_font_size:spec.subtitle_font_size,
        subtitle_primary_color:spec.subtitle_primary_color,subtitle_highlight_color:spec.subtitle_highlight_color});
    const missing = await page.evaluate(text => {
      // Compare painted glyphs with Chromium's missing-character drawing on this host.
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 64;
      const ctx = canvas.getContext('2d');
      function signature(ch) {
        ctx.clearRect(0, 0, 64, 64);
        ctx.font = '32px ClipFont0, Arial, sans-serif';
        ctx.fillText(ch, 2, 43);
        return canvas.toDataURL();
      }
      const tofu = signature(String.fromCodePoint(0x10ffff));
      return [...new Set(text)].filter(ch => !/\s/u.test(ch) && signature(ch) === tofu)
        .map(ch => 'U+' + ch.codePointAt(0).toString(16).toUpperCase());
    }, spec.hook_text + spec.groups.flatMap(g => g.words.map(w => w.word)).join(' '));
    if (missing.length) throw Error('Missing glyphs in local browser fonts: ' + missing.join(', '));
    let cursor = 0;
    let previousState = null;
    let lastPng = null;
    for (const frame of spec.frames) {
      const time = frame / spec.fps;
      while (cursor < spec.groups.length && time >= spec.groups[cursor].end) cursor++;
      const group = spec.groups[cursor];
      const visible = group && time >= group.start;
      const titleVisible = Boolean(spec.hook_text) && time < spec.hook_duration_sec;
      const moving = (visible && time-group.start < .22) || (titleVisible && time < .30);
      const active = visible ? group.words.map(w => time >= w.start && time < w.end) : [];
      const state = JSON.stringify([visible ? cursor : -1, active, titleVisible, moving ? frame : null]);
      if (state === previousState) {
        if (!process.stdout.write(lastPng)) await once(process.stdout, 'drain');
        continue;
      }
      await page.evaluate(({group,time,hook,hookEnd,y}) => {
        const captions = document.querySelector('#captions');
        captions.replaceChildren();
        captions.style.top = y * 100 + '%';
        if (group && time >= group.start) {
          for (const word of group.words) {
            const span = document.createElement('span');
            span.textContent = word.word;
            if (word === group.words.at(-1)) span.classList.add('accent');
            if (time >= word.start && time < word.end) span.classList.add('active');
            const ease = 1 - (1 - Math.min(1, Math.max(0, (time-group.start)/.22))) ** 3;
            span.style.transform = 'translateY('+ ((1-ease)*.45) +'em)';
            span.style.clipPath = 'inset(0 0 '+ ((1-ease)*90) +'% 0)';
            span.style.filter = 'blur('+ ((1-ease)*2.4) +'px)';
            captions.append(span, ' ');
          }
        }
        const lines = new Map();
        for (const word of captions.children) {
          const row = word.offsetTop;
          lines.set(row, (lines.get(row) || 0) + 1);
        }
        if (lines.size > 2 && [...lines.values()].at(-1) === 1)
          throw Error('Caption wraps to an isolated last word; split this phrase.');
        const title = document.querySelector('#hook');
        title.textContent = time < hookEnd ? hook : '';
        title.style.clipPath = 'inset(0 '+ (100*Math.max(0, 1-time/.30)**2) +'% 0 0)';
        for (const el of [title,captions]) {
          const r = el.getBoundingClientRect();
          if (el.textContent && (el.scrollWidth > el.clientWidth+1 || r.top < 0 || r.bottom > innerHeight))
            throw Error('Text exceeds the safe area; shorten the hook or captions.');
        }
      }, {group: group || null, time, hook:spec.hook_text, hookEnd:spec.hook_duration_sec, y:spec.subtitle_position_y_pct});
      lastPng = await page.screenshot({omitBackground:true, timeout:15000});
      previousState = state;
      if (!process.stdout.write(lastPng)) await once(process.stdout,'drain');
    }
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error.message); process.exitCode=1; });
