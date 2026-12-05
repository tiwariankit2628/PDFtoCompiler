/* Full-screen image viewer for original-PDF question and solution crops.
 *
 * A crop of a printed question is a wide picture: fitted into a phone's
 * question pane its text is a third of its printed size. This viewer opens the
 * crop over the whole screen, starts at a readable magnification, and supports
 * the gestures students already use — pinch to zoom, drag to pan, double-tap to
 * toggle, plus explicit buttons for anyone who prefers them.
 *
 * No dependency, no network request: the same image URL the page already shows.
 */
(function () {
    'use strict';

    var overlay = null;
    var stage = null;
    var img = null;
    var scaleLabel = null;
    var lastTrigger = null;
    var naturalWidth = 0;
    var naturalHeight = 0;
    var fitScale = 1;          // whole picture visible
    var readableScale = 1;     // the magnification we open at
    var currentScale = 1;
    var offsetX = 0;
    var offsetY = 0;
    var pointers = new Map();
    var pinch = null;
    var pinched = false;
    var lastTapAt = 0;
    var lastTapX = 0;
    var lastTapY = 0;

    function clamp(value, low, high) {
        return Math.min(high, Math.max(low, value));
    }

    function build() {
        if (overlay) return;
        overlay = document.createElement('div');
        overlay.className = 'pz-overlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.setAttribute('aria-label', 'Question image');
        overlay.hidden = true;

        var bar = document.createElement('div');
        bar.className = 'pz-bar';

        var out = document.createElement('button');
        out.type = 'button';
        out.className = 'pz-btn';
        out.dataset.pz = 'out';
        out.textContent = '\u2212';
        out.setAttribute('aria-label', 'Zoom out');

        var inn = document.createElement('button');
        inn.type = 'button';
        inn.className = 'pz-btn';
        inn.dataset.pz = 'in';
        inn.textContent = '+';
        inn.setAttribute('aria-label', 'Zoom in');

        scaleLabel = document.createElement('span');
        scaleLabel.className = 'pz-scale';
        scaleLabel.setAttribute('aria-live', 'polite');

        var fit = document.createElement('button');
        fit.type = 'button';
        fit.className = 'pz-btn pz-text';
        fit.dataset.pz = 'fit';
        fit.textContent = 'Fit';

        var closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'pz-btn pz-close';
        closeBtn.dataset.pz = 'close';
        closeBtn.setAttribute('aria-label', 'Close image');
        closeBtn.textContent = '\u00d7';

        bar.append(out, scaleLabel, inn, fit, closeBtn);

        stage = document.createElement('div');
        stage.className = 'pz-stage';
        img = document.createElement('img');
        img.className = 'pz-img';
        img.draggable = false;
        img.decoding = 'async';
        stage.appendChild(img);
        overlay.append(bar, stage);
        document.body.appendChild(overlay);

        overlay.addEventListener('click', function (event) {
            var button = event.target.closest('[data-pz]');
            if (!button) return;
            var action = button.dataset.pz;
            if (action === 'close') close();
            else if (action === 'in') zoomAt(centerX(), centerY(), 1.35);
            else if (action === 'out') zoomAt(centerX(), centerY(), 1 / 1.35);
            else if (action === 'fit') { currentScale = fitScale; centerImage(); apply(); }
        });

        img.addEventListener('load', function () {
            img.style.visibility = '';
            naturalWidth = img.naturalWidth || 1;
            naturalHeight = img.naturalHeight || 1;
            measure();
            currentScale = readableScale;
            offsetX = 0;
            offsetY = 0;
            apply();
        });

        img.addEventListener('error', function () {
            close();
        });

        stage.addEventListener('wheel', function (event) {
            event.preventDefault();
            var factor = Math.exp(-event.deltaY / 350);
            zoomAt(event.clientX, event.clientY, factor);
        }, { passive: false });

        stage.addEventListener('pointerdown', onPointerDown);
        stage.addEventListener('pointermove', onPointerMove);
        stage.addEventListener('pointerup', onPointerUp);
        stage.addEventListener('pointercancel', onPointerUp);
        stage.addEventListener('dblclick', function (event) {
            event.preventDefault();
            toggleReadable(event.clientX, event.clientY);
        });

        document.addEventListener('keydown', function (event) {
            if (overlay.hidden) return;
            if (event.key === 'Escape') { event.preventDefault(); close(); }
            else if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomAt(centerX(), centerY(), 1.35); }
            else if (event.key === '-') { event.preventDefault(); zoomAt(centerX(), centerY(), 1 / 1.35); }
            else if (event.key === '0') { event.preventDefault(); currentScale = fitScale; centerImage(); apply(); }
            else if (event.key === 'Tab') {
                var buttons = Array.prototype.slice.call(overlay.querySelectorAll('button'));
                if (!buttons.length) return;
                var first = buttons[0];
                var last = buttons[buttons.length - 1];
                if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
                else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
            }
        });

        window.addEventListener('resize', function () {
            if (overlay.hidden) return;
            var wasFit = Math.abs(currentScale - fitScale) < 0.001;
            measure();
            if (wasFit) currentScale = fitScale;
            apply();
        });
    }

    function measure() {
        var width = stage.clientWidth || window.innerWidth;
        var height = stage.clientHeight || window.innerHeight;
        var fitWidth = width / naturalWidth;
        var fitWhole = Math.min(fitWidth, height / naturalHeight);
        fitScale = fitWhole;
        // Open at ~2.2x the fitted size (capped at the picture's own pixels),
        // which is where a printed 10 pt question line becomes readable on a
        // phone. Never open smaller than the fitted size.
        readableScale = clamp(fitWidth * 2.2, fitWhole, Math.max(fitWhole, 1));
        if (readableScale < fitWhole) readableScale = fitWhole;
    }

    function stageSize() {
        return { width: stage.clientWidth || window.innerWidth, height: stage.clientHeight || window.innerHeight };
    }

    function centerX() {
        var size = stageSize();
        return size.width / 2;
    }

    function centerY() {
        var size = stageSize();
        return size.height / 2;
    }

    function centerImage() {
        var size = stageSize();
        var width = naturalWidth * currentScale;
        var height = naturalHeight * currentScale;
        offsetX = (size.width - width) / 2;
        offsetY = (size.height - height) / 2;
    }

    function clampOffsets() {
        var size = stageSize();
        var width = naturalWidth * currentScale;
        var height = naturalHeight * currentScale;
        offsetX = width <= size.width ? (size.width - width) / 2 : clamp(offsetX, size.width - width, 0);
        offsetY = height <= size.height ? (size.height - height) / 2 : clamp(offsetY, size.height - height, 0);
    }

    function apply() {
        var minimum = fitScale;
        var maximum = Math.max(4, fitScale * 8, 1);
        currentScale = clamp(currentScale, minimum * 0.9, maximum);
        clampOffsets();
        img.style.transform = 'translate(' + offsetX + 'px,' + offsetY + 'px) scale(' + currentScale + ')';
        if (scaleLabel) {
            scaleLabel.textContent = Math.round((currentScale / fitScale) * 100) + '%';
        }
    }

    function zoomAt(x, y, factor) {
        var previous = currentScale;
        var next = clamp(previous * factor, fitScale * 0.9, Math.max(4, fitScale * 8, 1));
        if (Math.abs(next - previous) < 1e-4) return;
        var ratio = next / previous;
        offsetX = x - (x - offsetX) * ratio;
        offsetY = y - (y - offsetY) * ratio;
        currentScale = next;
        apply();
    }

    function toggleReadable(x, y) {
        var target = Math.abs(currentScale - readableScale) < 0.05 ? fitScale : readableScale;
        var factor = target / currentScale;
        zoomAt(x, y, factor);
    }

    function onPointerDown(event) {
        if (event.button !== undefined && event.button !== 0 && event.pointerType === 'mouse') return;
        stage.setPointerCapture(event.pointerId);
        pointers.set(event.pointerId, { x: event.clientX, y: event.clientY, sx: event.clientX, sy: event.clientY });
        if (pointers.size === 1) pinched = false;
        if (pointers.size === 2) {
            pinched = true;
            var points = Array.from(pointers.values());
            pinch = {
                distance: Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y),
                scale: currentScale,
                cx: (points[0].x + points[1].x) / 2,
                cy: (points[0].y + points[1].y) / 2,
                ox: offsetX,
                oy: offsetY,
            };
        }
    }

    function onPointerMove(event) {
        if (!pointers.has(event.pointerId)) return;
        var previous = pointers.get(event.pointerId);
        pointers.set(event.pointerId, { x: event.clientX, y: event.clientY, sx: previous.sx, sy: previous.sy });

        if (pointers.size >= 2 && pinch) {
            event.preventDefault();
            var points = Array.from(pointers.values());
            var distance = Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y);
            if (pinch.distance > 4) {
                var factor = distance / pinch.distance;
                var next = clamp(pinch.scale * factor, fitScale * 0.9, Math.max(4, fitScale * 8, 1));
                var ratio = next / pinch.scale;
                offsetX = pinch.cx - (pinch.cx - pinch.ox) * ratio;
                offsetY = pinch.cy - (pinch.cy - pinch.oy) * ratio;
                currentScale = next;
                apply();
            }
            return;
        }

        var dx = event.clientX - previous.x;
        var dy = event.clientY - previous.y;
        if (Math.abs(dx) + Math.abs(dy) > 0) {
            offsetX += dx;
            offsetY += dy;
            apply();
        }
    }

    function onPointerUp(event) {
        var released = pointers.get(event.pointerId);
        pointers.delete(event.pointerId);
        if (pointers.size < 2) pinch = null;
        if (event.pointerType === 'mouse' || pointers.size !== 0 || !released) return;

        if (pinched) {           // a pinch is never a tap
            lastTapAt = 0;
            return;
        }
        var drag = Math.hypot(event.clientX - released.sx, event.clientY - released.sy);
        if (drag >= 10) {
            lastTapAt = 0;   // a pan is not half of a double tap
            return;
        }

        var rect = img.getBoundingClientRect();
        var onPicture = event.clientX >= rect.left && event.clientX <= rect.right
            && event.clientY >= rect.top && event.clientY <= rect.bottom;
        if (!onPicture) {
            close();         // tapping the dark surround closes, like any viewer
            return;
        }
        // Double tap toggles between the readable size and the fitted size.
        var now = Date.now();
        var moved = Math.abs(event.clientX - lastTapX) + Math.abs(event.clientY - lastTapY);
        if (now - lastTapAt < 320 && moved < 24) {
            toggleReadable(event.clientX, event.clientY);
            lastTapAt = 0;
        } else {
            lastTapAt = now;
            lastTapX = event.clientX;
            lastTapY = event.clientY;
        }
    }

    function open(url, alt, trigger) {
        if (!url) return;
        build();
        lastTrigger = trigger || null;
        img.alt = alt || 'Question image';
        img.style.visibility = 'hidden';
        img.style.transform = '';
        overlay.hidden = false;
        document.body.classList.add('pz-open');
        var closeButton = overlay.querySelector('[data-pz="close"]');
        if (closeButton) closeButton.focus({ preventScroll: true });
        img.src = url;
        if (img.complete && img.naturalWidth) {
            img.style.visibility = '';
            naturalWidth = img.naturalWidth;
            naturalHeight = img.naturalHeight;
            measure();
            currentScale = readableScale;
            offsetX = 0;
            offsetY = 0;
            apply();
        }
    }

    function close() {
        if (!overlay || overlay.hidden) return;
        overlay.hidden = true;
        img.style.visibility = 'hidden';
        document.body.classList.remove('pz-open');
        img.removeAttribute('src');
        if (lastTrigger && typeof lastTrigger.focus === 'function') {
            lastTrigger.focus({ preventScroll: true });
        }
        lastTrigger = null;
    }

    window.PariksharaZoom = { open: open, close: close };

    // Any element marked as a zoom trigger opens the viewer without extra JS.
    document.addEventListener('click', function (event) {
        if (event.defaultPrevented || event.button > 0
            || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        var trigger = event.target.closest && event.target.closest('[data-zoom-src]');
        if (!trigger) return;
        event.preventDefault();
        open(trigger.dataset.zoomSrc, trigger.dataset.zoomAlt, trigger);
    });
})();
