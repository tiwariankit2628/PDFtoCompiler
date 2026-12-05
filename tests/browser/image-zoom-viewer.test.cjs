/* Smoke test for static/js/image-zoom.js under jsdom (npm i jsdom, then
   node tests/browser/image-zoom-viewer.test.cjs) (no layout engine, so
   geometry is stubbed). Verifies the viewer opens, zooms, fits, pans,
   double-taps, closes and restores focus. */
const fs = require('fs');
const { JSDOM } = require('jsdom');

const source = fs.readFileSync(require('path').join(__dirname, '..', '..', 'static', 'js', 'image-zoom.js'), 'utf8');

const html = `<!doctype html><html><body>
<button type="button" class="crop-zoom-trigger" id="btn-trigger" data-zoom-src="/crop.png" data-zoom-alt="Question 7">
  <img id="thumb" alt="crop" src="/crop.png">
</button>
<a id="anchor" href="/crop.png" target="_blank" data-zoom-src="/crop.png">picture</a>
</body></html>`;

const dom = new JSDOM(html, { runScripts: 'outside-only', pretendToBeVisual: true });
const win = dom.window;
const doc = win.document;

// --- stubs jsdom lacks -------------------------------------------------------
Object.defineProperty(win, 'innerWidth', { value: 390, configurable: true });
Object.defineProperty(win, 'innerHeight', { value: 760, configurable: true });
win.Element.prototype.setPointerCapture = function () {};
win.Element.prototype.releasePointerCapture = function () {};
win.HTMLElement.prototype.focus = function (opts) { this.__focused = true; doc.__active = this; };
Object.defineProperty(doc, 'activeElement', { get() { return doc.__active || null; }, configurable: true });

win.eval(source);

let failures = 0;
function check(name, condition, extra) {
    if (condition) console.log('  ok   ' + name);
    else { failures += 1; console.log('  FAIL ' + name + (extra === undefined ? '' : '  -> ' + extra)); }
}

const zoom = win.PariksharaZoom;
check('window.PariksharaZoom exported', !!zoom && typeof zoom.open === 'function');

const overlayOf = () => doc.querySelector('.pz-overlay');
const stageOf = () => doc.querySelector('.pz-stage');
const imgOf = () => doc.querySelector('.pz-img');
const label = () => doc.querySelector('.pz-scale').textContent;
const transform = () => imgOf().style.transform;
const scaleOf = () => {
    const m = /scale\(([\d.]+)\)/.exec(transform());
    return m ? parseFloat(m[1]) : NaN;
};

// The thumbnail click must open the viewer and must not follow the link.
const anchor = doc.getElementById('anchor');
let suppressed = false;
win.addEventListener('click', (e) => { suppressed = e.defaultPrevented; });
anchor.dispatchEvent(new win.MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
check('anchor trigger opens the viewer', !!overlayOf() && overlayOf().hidden === false);
check('anchor navigation is suppressed', suppressed === true);
check('viewer is modal dialog', overlayOf().getAttribute('role') === 'dialog' && overlayOf().getAttribute('aria-modal') === 'true');
check('body scroll locked while open', doc.body.classList.contains('pz-open'));
check('image src set to the crop', imgOf().getAttribute('src') === '/crop.png');
check('image hidden until decoded', imgOf().style.visibility === 'hidden');
check('close button receives focus', doc.activeElement === doc.querySelector('[data-pz="close"]'));

// A decoded crop: 1200 x 500 px of printed question.
Object.defineProperty(imgOf(), 'naturalWidth', { value: 1200, configurable: true });
Object.defineProperty(imgOf(), 'naturalHeight', { value: 500, configurable: true });
imgOf().dispatchEvent(new win.Event('load'));

const fit = Math.min(390 / 1200, 760 / 500);           // 0.325
check('opens at a readable magnification', Math.abs(scaleOf() - fit * 2.2) < 1e-3, scaleOf());
check('label reports 220%', label() === '220%', label());
check('image visible after load', imgOf().style.visibility === '');
const t0 = transform();
// A wide crop opens at its left edge (the start of the question) and is
// centred vertically; either way it must never sit off-screen.
const t0x = parseFloat(/translate\((-?[\d.]+)px/.exec(t0)[1]);
const t0y = parseFloat(/translate\(-?[\d.]+px,\s*(-?[\d.]+)px/.exec(t0)[1]);
check('opens on screen', t0x <= 0 && t0x >= 390 - 1200 * fit * 2.2 && Math.abs(t0y - (760 - 500 * fit * 2.2) / 2) < 1, t0);

doc.querySelector('[data-pz="in"]').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
check('zoom-in button magnifies', scaleOf() > fit * 2.2, scaleOf());
check('label follows the zoom', parseInt(label(), 10) > 220, label());

doc.querySelector('[data-pz="out"]').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
check('zoom-out button returns near 220%', Math.abs(parseInt(label(), 10) - 220) <= 2, label());

doc.querySelector('[data-pz="fit"]').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
check('fit button shows the whole crop', Math.abs(scaleOf() - fit) < 1e-3 && label() === '100%', label());

// --- pointer gestures --------------------------------------------------------
function pointer(target, type, id, x, y, kind) {
    const event = new win.MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y });
    Object.defineProperty(event, 'pointerId', { value: id });
    Object.defineProperty(event, 'pointerType', { value: kind || 'touch' });
    target.dispatchEvent(event);
    return event;
}
const rect = { left: 10, top: 10, right: 380, bottom: 700, width: 370, height: 690 };
imgOf().getBoundingClientRect = () => rect;

// Drag to pan at a zoomed-in scale.
doc.querySelector('[data-pz="in"]').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
const before = transform();
pointer(stageOf(), 'pointerdown', 1, 200, 300);
pointer(stageOf(), 'pointermove', 1, 160, 260);
pointer(stageOf(), 'pointerup', 1, 160, 260);
check('drag pans the crop', transform() !== before, before + ' -> ' + transform());
check('a pan is not a double tap', label() !== '100%');

// Pinch out with two fingers.
const pinchBefore = scaleOf();
pointer(stageOf(), 'pointerdown', 2, 150, 300);
pointer(stageOf(), 'pointerdown', 3, 250, 300);
pointer(stageOf(), 'pointermove', 3, 330, 300);
pointer(stageOf(), 'pointermove', 2, 70, 300);
const pinchAfter = scaleOf();
pointer(stageOf(), 'pointerup', 2, 70, 300);
pointer(stageOf(), 'pointerup', 3, 330, 300);
check('pinch magnifies', pinchAfter > pinchBefore, pinchBefore + ' -> ' + pinchAfter);

// Double tap toggles between fit and readable.
doc.querySelector('[data-pz="fit"]').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
pointer(stageOf(), 'pointerdown', 4, 200, 300);
pointer(stageOf(), 'pointerup', 4, 200, 300);
pointer(stageOf(), 'pointerdown', 5, 200, 300);
pointer(stageOf(), 'pointerup', 5, 200, 300);
check('double tap zooms in to readable', label() === '220%', label());
pointer(stageOf(), 'pointerdown', 6, 200, 300);
pointer(stageOf(), 'pointerup', 6, 200, 300);
pointer(stageOf(), 'pointerdown', 7, 200, 300);
pointer(stageOf(), 'pointerup', 7, 200, 300);
check('double tap again returns to fit', label() === '100%', label());

// A tap on the dark surround closes.
pointer(stageOf(), 'pointerdown', 8, 5, 5);
pointer(stageOf(), 'pointerup', 8, 5, 5);
check('tap outside the picture closes', overlayOf().hidden === true);

// --- keyboard ---------------------------------------------------------------
zoom.open('/crop.png', 'Question 8', doc.getElementById('btn-trigger'));
imgOf().dispatchEvent(new win.Event('load'));
doc.dispatchEvent(new win.KeyboardEvent('keydown', { key: '+', bubbles: true }));
check('+ key magnifies', parseInt(label(), 10) > 220, label());
doc.dispatchEvent(new win.KeyboardEvent('keydown', { key: '0', bubbles: true }));
check('0 key fits', label() === '100%', label());
doc.dispatchEvent(new win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
check('Escape closes', overlayOf().hidden === true);
check('body scroll restored', !doc.body.classList.contains('pz-open'));
check('focus returns to the trigger', doc.getElementById('btn-trigger').__focused === true);
check('src released on close', !imgOf().getAttribute('src'));

// A missing image must not leave the screen dark.
zoom.open('/missing.png', 'Question 9', null);
imgOf().dispatchEvent(new win.Event('error'));
check('broken image closes the viewer', overlayOf().hidden === true);

// The overlay is built once and reused.
check('single overlay instance', doc.querySelectorAll('.pz-overlay').length === 1);

console.log(failures === 0 ? '\nall viewer checks passed' : '\n' + failures + ' check(s) failed');
process.exit(failures === 0 ? 0 : 1);
