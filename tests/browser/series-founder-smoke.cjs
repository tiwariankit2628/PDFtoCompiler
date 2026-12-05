/* Synthetic-only HTTPS authoring, private crop and student series workflow. */
const assert = require('assert');
const crypto = require('crypto');
const {chromium} = require('playwright-core');
const data = JSON.parse(process.env.SERIES_BROWSER_DATA);

function totp(secret) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const ch of secret) bits += alphabet.indexOf(ch).toString(2).padStart(5, '0');
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const digest = crypto.createHmac('sha1', Buffer.from(bytes)).update(counter).digest();
  return String((digest.readUInt32BE(digest[19] & 15) & 0x7fffffff) % 1000000).padStart(6, '0');
}

(async () => {
  const args = ['--no-sandbox', '--disable-dev-shm-usage'];
  if (process.env.CHROMIUM_SINGLE_PROCESS === '1') args.push('--single-process', '--no-zygote');
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH, headless: true, args});
  const errors = [];
  const contexts = [];
  async function page() {
    const context = await browser.newContext({ignoreHTTPSErrors: true, viewport: {width: 1280, height: 900}});
    contexts.push(context);
    await context.route('**/*', async (route, request) => {
      if (new URL(request.url()).origin === data.base) return route.fallback();
      errors.push('Unexpected external request: ' + new URL(request.url()).origin);
      return route.abort();
    });
    const result = await context.newPage();
    result.on('pageerror', error => errors.push(error.message));
    result.on('console', message => {
      if (message.type() === 'error' && !message.text().includes('403')) errors.push(message.text());
    });
    return result;
  }
  async function widthCheck(page) {
    await page.waitForLoadState('networkidle');
    await page.evaluate(() => document.fonts.ready);
    for (const width of [320, 390, 768, 1280]) {
      await page.setViewportSize({width, height: 900});
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const dims = await page.evaluate(() => ({scroll:document.documentElement.scrollWidth,
                                                viewport:document.documentElement.clientWidth}));
      if (dims.scroll > dims.viewport + 2) {
        const offenders = await page.evaluate(() => [...document.querySelectorAll('body *')].filter(el => {
          const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
          return (r.right > document.documentElement.clientWidth + 2 || el.scrollWidth > el.clientWidth + 2)
            && r.width > 0;
        }).filter(el => !el.closest('.founder-nav')).slice(0, 30).map(el =>
          [el.tagName, el.id, String(el.className).slice(0,80), Math.round(el.getBoundingClientRect().right), el.clientWidth, el.scrollWidth]));
        assert.fail(`${page.url()} overflows at ${width}: ${JSON.stringify(dims)} ${JSON.stringify(offenders)}`);
      }
    }
  }
  async function login(page, username) {
    await page.goto(data.base + data.login);
    await page.locator('#id_username').fill(username);
    await page.locator('#id_password').fill(data.password);
    await Promise.all([page.waitForURL(url => url.pathname.startsWith('/founder/') || url.pathname.startsWith('/dashboard/')),
                       page.locator(`form[action^="${data.login}"] button[type="submit"]`).click()]);
  }
  async function upload(page, row, title) {
    await row.getByRole('link', {name:'Upload PDF'}).click();
    await widthCheck(page);
    await page.locator('#id_title').fill(title);
    await page.locator('#id_subject').fill('Physics');
    await page.locator('#id_target_type').selectOption('jee_main');
    await page.locator('#id_image_first').uncheck(); // corrected text and choices are used
    await page.locator('#id_pdf_file').setInputFiles(data.pdf);
    await Promise.all([page.waitForURL('**/founder/papers/*/review/'),
                       page.getByRole('button', {name:'Upload & extract locally'}).click()]);
    assert((await page.locator('body').innerText()).includes('5 included questions'));
  }
  async function makeTest(page) {
    await page.locator('#id_duration_minutes').fill('20');
    await page.locator('#id_answer_key_text').fill('1:A, 2:876.25, 3:-2.5, 4:0, 5:B');
    for (const id of ['acknowledge_review', 'acknowledge_unassigned', 'acknowledge_images', 'confirm_review']) {
      await page.locator('#id_' + id).check();
    }
    await Promise.all([page.waitForURL(url => /^\/founder\/series\/\d+\/$/.test(url.pathname)),
                       page.getByRole('button', {name:'Create reviewed test'}).click()]);
  }
  try {
    const owner = await page();
    await login(owner, data.owner);
    assert(new URL(owner.url()).pathname === data.verify);
    await owner.locator('#founder-password').fill(data.password);
    await owner.locator('#founder-code').fill(totp(data.secret));
    await Promise.all([owner.waitForURL(url => url.pathname === '/founder/'),
                       owner.getByRole('button', {name:'Unlock workspace'}).click()]);
    await owner.goto(data.base + data.series_create);
    await widthCheck(owner);
    await owner.locator('#id_title').fill('Synthetic browser chapters');
    await owner.locator('#id_track').selectOption('jee');
    await owner.locator('#id_subject').fill('Physics / Mechanics');
    await owner.locator('#id_expected_tests').fill('2');
    await owner.locator('#id_price').fill('99.00');
    await owner.locator('#id_free_test_count').fill('1');
    await owner.locator('#id_release_mode').selectOption('incremental');
    await Promise.all([owner.waitForURL('**/founder/series/*/'),
                       owner.getByRole('button', {name:'Create draft series'}).click()]);
    const detail = owner.url();
    await widthCheck(owner);
    assert((await owner.locator('body').innerText()).includes('Draft — not visible'));
    await upload(owner, owner.locator('.founder-slot').nth(0), 'Browser paper one');
    await owner.goto(detail);
    // Real browser reorder of an unpublished paper, then put it back.
    let row = owner.locator('.founder-slot').filter({hasText:'Browser paper one'});
    await row.locator('input[name=position]').fill('2');
    await Promise.all([owner.waitForURL(detail), row.getByRole('button', {name:'Move', exact:true}).click()]);
    row = owner.locator('.founder-slot').nth(1);
    assert((await row.innerText()).includes('Browser paper one'));
    await row.locator('input[name=position]').fill('1');
    await Promise.all([owner.waitForURL(detail), row.getByRole('button', {name:'Move', exact:true}).click()]);
    await owner.locator('.founder-slot').nth(0).getByRole('link', {name:'Review paper'}).click();
    await widthCheck(owner);
    await owner.getByRole('link', {name:'Edit & key'}).first().click();
    await widthCheck(owner);
    await owner.locator('#id_question_text').fill(String.raw`Browser reviewed: which value equals $\frac{4}{1}$?`);
    await owner.locator('#id_option_A').fill('Four reviewed');
    await owner.locator('#id_reviewed').check();
    await Promise.all([owner.waitForURL('**/review/'), owner.getByRole('button', {name:'Save question'}).click()]);
    assert((await owner.locator('body').innerText()).includes('Browser reviewed: which value equals'));
    await owner.locator('.founder-question').first().locator('.katex').first().waitFor({state:'attached'});
    await owner.getByRole('link', {name:'Images / recrop'}).first().click();
    await widthCheck(owner);
    const image = owner.locator('#source-preview');
    await image.waitFor({state:'visible'});
    await image.evaluate(el => el.decode());
    await image.scrollIntoViewIfNeeded();
    const box = await image.boundingBox();
    assert(box && box.width > 50 && box.height > 50);
    await owner.mouse.move(box.x + box.width * .2, box.y + box.height * .2);
    await owner.mouse.down();
    await owner.mouse.move(box.x + box.width * .5, box.y + box.height * .4, {steps:5});
    await owner.mouse.up();
    assert(Number(await owner.locator('#x1').inputValue()) > Number(await owner.locator('#x0').inputValue()));
    await Promise.all([owner.waitForURL('**/figures/'), owner.getByRole('button', {name:'Save crop'}).click()]);
    assert((await owner.locator('body').innerText()).includes('Image changes saved'));
    await owner.getByRole('link', {name:'← Review paper'}).click();
    await makeTest(owner);
    await Promise.all([owner.waitForURL(url => url.pathname === new URL(detail).pathname),
                       owner.getByRole('button', {name:'Publish series'}).click()]);
    assert((await owner.locator('body').innerText()).includes('Published to JEE students'));
    await upload(owner, owner.locator('.founder-slot').nth(1), 'Browser paper two');
    await makeTest(owner);
    assert((await owner.locator('body').innerText()).includes('Test-mode sale is available'));

    const student = await page();
    let starts = 0;
    student.on('request', request => { if (request.method() === 'POST' && request.url().includes('/start/')) starts++; });
    await login(student, data.student);
    await student.goto(data.base + data.catalog);
    await widthCheck(student);
    const card = student.locator('.series-card').filter({hasText:'Synthetic browser chapters'});
    assert.strictEqual(await card.count(), 1);
    assert(!(await card.innerText()).includes('Browser paper one'));
    await card.getByRole('link', {name:'View series'}).click();
    await widthCheck(student);
    const detailStudent = student.url();
    assert.strictEqual(await student.locator('.series-card').count(), 2);
    assert((await student.locator('.series-card').nth(1).innerText()).includes('SERIES ACCESS'));
    assert(await student.getByRole('button', {name:'Unlock series in test mode'}).isDisabled());
    assert.strictEqual(starts, 0);
    await student.locator('.series-card').nth(0).getByRole('link', {name:'Start test'}).click();
    assert.strictEqual(starts, 0);
    await student.locator('#declaration-check').check();
    await Promise.all([student.waitForURL('**/session/**'), student.locator('#start-btn').click()]);
    const session = student.url();
    async function csrfMatches() {
      const meta = await student.locator('meta[name="csrf-token"]').getAttribute('content');
      const cookie = (await student.context().cookies()).find(c => c.name === 'csrftoken');
      const chars = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
      let raw = meta;
      if (meta && meta.length === 64) raw = [...meta.slice(32)].map((c, i) => chars[(chars.indexOf(c) - chars.indexOf(meta[i]) + 62) % 62]).join('');
      return Boolean(cookie && raw === cookie.value);
    }
    assert(await csrfMatches(), 'session CSRF token must match its cookie');
    await student.locator('#fs-continue-windowed').click();
    assert((await student.locator('body').innerText()).includes('Browser reviewed: which value equals'));
    await student.goto(detailStudent);
    const resume = student.locator('.series-card').nth(0).getByRole('link', {name:'Resume'});
    assert(await resume.isVisible());
    await resume.click();
    assert.strictEqual(student.url(), session);
    assert(await csrfMatches(), 'resumed session CSRF token must match its cookie');
    await student.locator('#fs-continue-windowed').click();
    await student.locator('.option-card').filter({hasText:'Four reviewed'}).click();
    await student.locator('#sync-indicator').getByText('Saved', {exact:false}).waitFor({timeout:10000});
    await student.locator('#btn-open-submit-modal').click();
    await Promise.all([student.waitForURL('**/completed/'), student.locator('#btn-confirm-submit').click()]);
    await student.goto(detailStudent);
    assert(await student.locator('.series-card').nth(0).getByRole('link', {name:'View result'}).isVisible());

    const neet = await page();
    await login(neet, data.neet);
    await neet.goto(data.base + data.catalog);
    assert(!(await neet.locator('body').innerText()).includes('Synthetic browser chapters'));
    assert.strictEqual((await neet.request.get(detailStudent)).status(), 404);
    assert.deepStrictEqual(errors, [], `Browser errors: ${errors.join('; ')}`);
    console.log('SERIES_BROWSER_OK');
  } finally {
    await Promise.all(contexts.map(context => context.close()));
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
