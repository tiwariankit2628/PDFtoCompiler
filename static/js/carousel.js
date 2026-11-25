/* Accessible, dependency-free slide carousel for the PARIKSHARA hero.
 *
 * - autoplays every 5.5s, pauses on hover, focus and when the tab is hidden
 * - arrow keys, dots and swipe move between slides
 * - honours prefers-reduced-motion (no autoplay, no cross-fade animation)
 */
(function () {
  "use strict";

  var INTERVAL = 5500;

  function setup(root) {
    var slides = Array.prototype.slice.call(root.querySelectorAll("[data-slide]"));
    if (slides.length < 2) return;
    var dots = Array.prototype.slice.call(root.querySelectorAll("[data-slide-to]"));
    var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var index = 0;
    var timer = null;
    var paused = false;

    function show(next) {
      index = (next + slides.length) % slides.length;
      slides.forEach(function (slide, position) {
        var active = position === index;
        slide.classList.toggle("is-active", active);
        slide.setAttribute("aria-hidden", active ? "false" : "true");
      });
      dots.forEach(function (dot, position) {
        var active = position === index;
        dot.classList.toggle("is-active", active);
        dot.setAttribute("aria-current", active ? "true" : "false");
      });
    }

    function start() {
      if (reduced || timer) return;
      timer = window.setInterval(function () {
        if (!paused && !document.hidden) show(index + 1);
      }, INTERVAL);
    }

    function stop() {
      if (timer) { window.clearInterval(timer); timer = null; }
    }

    dots.forEach(function (dot, position) {
      dot.addEventListener("click", function () {
        show(position);
        stop(); start();
      });
    });

    root.addEventListener("mouseenter", function () { paused = true; });
    root.addEventListener("mouseleave", function () { paused = false; });
    root.addEventListener("focusin", function () { paused = true; });
    root.addEventListener("focusout", function () { paused = false; });

    root.addEventListener("keydown", function (event) {
      if (event.key === "ArrowRight") { show(index + 1); stop(); start(); }
      if (event.key === "ArrowLeft") { show(index - 1); stop(); start(); }
    });

    var touchX = null;
    root.addEventListener("touchstart", function (event) {
      touchX = event.changedTouches[0].clientX;
    }, { passive: true });
    root.addEventListener("touchend", function (event) {
      if (touchX === null) return;
      var delta = event.changedTouches[0].clientX - touchX;
      if (Math.abs(delta) > 45) { show(index + (delta < 0 ? 1 : -1)); stop(); start(); }
      touchX = null;
    }, { passive: true });

    document.addEventListener("visibilitychange", function () {
      if (document.hidden) { paused = true; } else { paused = false; }
    });

    show(0);
    start();
  }

  function init() {
    Array.prototype.forEach.call(document.querySelectorAll("[data-carousel]"), setup);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
