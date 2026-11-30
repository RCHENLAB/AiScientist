// Capture helpers for the user-guide screenshots (docs/user_guide/), for the Playwright MCP server.
//
// The MCP tool that runs Playwright code cannot read files, so this file is loaded into the page with
// page.addScriptTag and hands the helpers back as source text. In a browser_run_code call:
//
//   async (page) => {
//     await page.addScriptTag({ path: '<repo>/scripts/user_guide/capture_helpers.js' });
//     const { prep, shot } = eval(await page.evaluate(() => window.__captureSrc))({
//       overlay: '<repo>/scripts/user_guide/capture_overlay.js',
//       out: '<repo>/.playwright-mcp/raw',              // inside the checkout: the MCP writes nowhere else
//       redact: [['<capturing UCInetID>', 'panteater']],
//       account: 'panteater',                            // shown as the signed-in account
//     });
//     await shot('20-connect-form', [['#userInput', '1'], ['#connectBtn', '2']], { el: '#loginSection', margin: 90 });
//   }
//
// prep() makes a 2x capture: a 2880 x 1800 viewport with the page zoomed to 200 %, so the console
// lays out at 1440 x 900 and every screenshot is sharp on a high-resolution screen. (Playwright's
// viewport setting resets the device pixel ratio to 1, so the zoom is how 2x is reached.) The app
// places a few pop-ups (the chat menu, the dataset list under "@") from screen coordinates, which the
// zoom doubles; move them back by hand before such a shot.
//
// shot(name, marks, opts) draws the numbered boxes (see capture_overlay.js), applies the redaction and
// the regular-user view, and saves <out>/<name>.png. opts.el = an element to crop to, with
// opts.margin (default 24, raw pixels; 90 leaves room for the badges); opts.clip = a crop rectangle;
// opts.tall = a taller viewport for this one shot (a dialog longer than the screen); opts.admin = keep
// what only admins see. build_images.py turns the PNGs into the guide's images.
window.__captureSrc = String.raw`(cfg) => {
  const W = 2880, H = 1800;
  const prep = async () => {
    if (await page.evaluate(() => document.documentElement.style.zoom !== '2')) {
      await page.setViewportSize({ width: W, height: H });
      await page.evaluate(() => { document.documentElement.style.zoom = '2'; });
    }
    await page.addScriptTag({ path: cfg.overlay });
  };
  const shot = async (name, marks, o = {}) => {
    await prep();
    if (o.tall) { await page.setViewportSize({ width: W, height: o.tall }); await page.waitForTimeout(300); }
    await page.evaluate(([m, redact, account, admin]) => {
      __clearMarks(); __redact(redact); if (!admin) __userView(account);
      for (const [s, l, op] of m) __mark(s, l, op);
    }, [marks || [], cfg.redact || [], cfg.account || '', !!o.admin]);
    await page.waitForTimeout(o.wait || 250);
    const opt = { path: cfg.out + '/' + name + '.png' };
    if (o.el) opt.clip = await page.evaluate(([t, m]) => __rect(t, m), [o.el, o.margin == null ? 24 : o.margin]);
    if (o.clip) opt.clip = o.clip;
    if (opt.clip) {
      opt.clip.width = Math.min(opt.clip.width, W - opt.clip.x);
      opt.clip.height = Math.min(opt.clip.height, (o.tall || H) - opt.clip.y);
    }
    await page.screenshot(opt);
    await page.evaluate(() => __clearMarks());
    if (o.tall) { await page.setViewportSize({ width: W, height: H }); await page.waitForTimeout(200); }
  };
  return { prep, shot };
}`;
