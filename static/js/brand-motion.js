/* PARIKSHARA — light motion layer.
 *
 * Goal: the page should feel alive the moment it opens, without becoming a
 * slideshow. Everything here is progressive: with JavaScript off, or with
 * prefers-reduced-motion, every element is simply visible and static.
 *
 *  - body.is-ready           staggered entrance for the first viewport
 *  - [data-reveal]           one-time fade/rise as a block scrolls in
 *  - .navbar-cbt.is-scrolled elevated header after the first scroll
 *  - .stat-value/.metric-value  numbers count up once, from real values
 */
(function () {
  "use strict";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  var REVEAL_SELECTOR = [
    ".landing-hero .hero-copy",
    ".landing-hero .hero-art",
    ".benefit-strip",
    ".launch-stage",
    ".section-space .section-heading",
    ".showcase-slide .showcase-content",
    ".process-card",
    ".audience-panel",
    ".closing-card",
    ".auth-shell",
    ".welcome-banner",
    ".workspace-section-label",
    ".tile-3d",
    ".surface-card",
    ".founder-content .page-heading",
    ".founder-content .metric-card",
    ".founder-content .surface",
    ".footer-cta"
  ].join(",");

  function markReady() {
    // Two frames so the browser paints the "before" state first.
    requestAnimationFrame(function () {
      requestAnimationFrame(function () { document.body.classList.add("is-ready"); });
    });
  }

  function initReveal() {
    if (reduced.matches || !("IntersectionObserver" in window)) return;
    var items = Array.prototype.slice.call(document.querySelectorAll(REVEAL_SELECTOR));
    if (!items.length) return;
    items.forEach(function (item, index) {
      item.classList.add("reveal");
      item.style.transitionDelay = Math.min(index % 6, 5) * 60 + "ms";
    });
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("reveal--in");
        observer.unobserve(entry.target);
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
    items.forEach(function (item) { observer.observe(item); });
  }

  function initHeaderState() {
    var nav = document.querySelector(".navbar-cbt");
    if (!nav) return;
    var frame = 0;
    var update = function () {
      var y = window.scrollY;
      nav.classList.toggle("is-scrolled", y > 12);
      var span = document.documentElement.scrollHeight - window.innerHeight;
      var share = span > 0 ? Math.min(1, Math.max(0, y / span)) : 0;
      nav.style.setProperty("--pk-progress", share.toFixed(4));
    };
    var onScroll = function () {
      if (frame) return;
      frame = requestAnimationFrame(function () { frame = 0; update(); });
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
  }

  function initCounters() {
    if (reduced.matches || !("IntersectionObserver" in window)) return;
    var nodes = Array.prototype.slice.call(
      document.querySelectorAll(".stat-value, .metric-value"));
    var targets = nodes.filter(function (node) {
      var raw = node.textContent.replace(/,/g, "").trim();
      return /^\d{1,7}$/.test(raw) && Number(raw) > 0;
    });
    if (!targets.length) return;

    var animate = function (node) {
      var raw = Number(node.textContent.replace(/,/g, "").trim());
      var start = performance.now();
      var duration = 720;
      var step = function (now) {
        var progress = Math.min(1, (now - start) / duration);
        var eased = 1 - Math.pow(1 - progress, 3);
        var value = Math.round(raw * eased);
        node.textContent = value.toLocaleString("en-IN");
        if (progress < 1) requestAnimationFrame(step);
        else node.textContent = raw.toLocaleString("en-IN");
      };
      requestAnimationFrame(step);
    };

    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        animate(entry.target);
        observer.unobserve(entry.target);
      });
    }, { threshold: 0.4 });
    targets.forEach(function (node) { observer.observe(node); });
  }

  function init() {
    document.documentElement.classList.add("has-motion");
    markReady();
    initReveal();
    initHeaderState();
    initCounters();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
