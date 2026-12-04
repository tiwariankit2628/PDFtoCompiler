/* The normalized selection is submitted to server-side crop validation. */
(() => {
  const stage = document.getElementById('crop-stage');
  const page = document.getElementById('crop-page');
  const img = document.getElementById('source-preview');
  const box = document.getElementById('crop-box');
  if (!stage || !page || !img || !box) return;
  const inputs = ['x0', 'y0', 'x1', 'y1'].map(id => document.getElementById(id));
  page.addEventListener('change', () => {
    img.src = stage.dataset.pageUrl.replace('/0/', '/' + encodeURIComponent(page.value) + '/');
    box.hidden = true; inputs.forEach(input => { input.value = ''; });
  });
  let start = null;
  function position(event) {
    const r = img.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (event.clientX - r.left) / r.width)),
            Math.min(1, Math.max(0, (event.clientY - r.top) / r.height))];
  }
  function show(a, b) {
    const left = Math.min(a[0], b[0]), top = Math.min(a[1], b[1]);
    const right = Math.max(a[0], b[0]), bottom = Math.max(a[1], b[1]);
    box.hidden = false;
    box.style.left = (left * 100) + '%'; box.style.top = (top * 100) + '%';
    box.style.width = ((right - left) * 100) + '%'; box.style.height = ((bottom - top) * 100) + '%';
    [left, top, right, bottom].forEach((value, i) => { inputs[i].value = value.toFixed(4); });
  }
  stage.addEventListener('pointerdown', event => {
    if (!img.complete || !img.naturalWidth) return;
    start = position(event); stage.setPointerCapture(event.pointerId); show(start, start);
  });
  stage.addEventListener('pointermove', event => { if (start) show(start, position(event)); });
  stage.addEventListener('pointerup', event => { if (start) { show(start, position(event)); start = null; } });
  stage.addEventListener('pointercancel', () => { start = null; });
})();
