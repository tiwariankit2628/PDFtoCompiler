/* Extraction wait screen.
 *
 * Reading a PDF and building questions happens on the server for a few
 * minutes, and the browser shows nothing while it waits. On every upload form
 * that posts a PDF this shows a clear "working, please wait" screen, disables
 * the button so a second click cannot start a duplicate job, and keeps an
 * elapsed timer so a long paper does not look frozen.
 */
(function () {
  "use strict";

  var STYLE_ID = "upload-progress-style";
  var CSS =
    ".up-overlay{position:fixed;inset:0;z-index:2000;display:flex;align-items:center;justify-content:center;" +
    "background:rgba(23,26,25,.72);backdrop-filter:blur(3px);padding:20px}" +
    ".up-card{width:min(560px,100%);background:#fffdfa;color:#332b26;border-radius:18px;padding:30px 28px;" +
    "box-shadow:0 24px 70px rgba(0,0,0,.32);text-align:left}" +
    ".up-head{display:flex;align-items:center;gap:14px}" +
    ".up-spinner{width:34px;height:34px;flex:0 0 34px;border-radius:50%;border:3px solid #f1d9cd;" +
    "border-top-color:#e24b23;animation:up-spin .9s linear infinite}" +
    "@keyframes up-spin{to{transform:rotate(360deg)}}" +
    "@media (prefers-reduced-motion:reduce){.up-spinner{animation-duration:3s}}" +
    ".up-card h2{margin:0;font-size:19px;letter-spacing:-.02em}" +
    ".up-card p{margin:10px 0 0;font-size:13px;line-height:1.6;color:#5c5148}" +
    ".up-file{font-weight:700;color:#332b26;word-break:break-all}" +
    ".up-steps{margin:16px 0 0;padding:0;list-style:none;font-size:12.5px;color:#5c5148}" +
    ".up-steps li{display:flex;gap:8px;margin:6px 0}" +
    ".up-steps li::before{content:'›';color:#e24b23;font-weight:700}" +
    ".up-foot{margin-top:18px;padding-top:14px;border-top:1px solid #f0e6dc;display:flex;" +
    "justify-content:space-between;align-items:center;gap:12px;font-size:12px;color:#786d63;flex-wrap:wrap}" +
    ".up-timer{font-variant-numeric:tabular-nums;font-weight:700;color:#332b26}" +
    ".up-slow{display:none;margin-top:10px;font-size:12.5px;color:#8a4b1f}" +
    ".up-slow.is-visible{display:block}";

  function injectStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = CSS;
    document.head.appendChild(style);
  }

  function isPdf(form) {
    var inputs = form.querySelectorAll('input[type="file"]');
    for (var i = 0; i < inputs.length; i++) {
      var input = inputs[i];
      var name = (input.getAttribute("name") || "").toLowerCase();
      var accept = (input.getAttribute("accept") || "").toLowerCase();
      if (name.indexOf("pdf") !== -1 || accept.indexOf("pdf") !== -1) return true;
    }
    return false;
  }

  function isExtractingForm(form) {
    if (!form || form.nodeType !== 1 || form.tagName !== "FORM") return false;
    if (form.dataset.extracting === "true") return true;
    return isPdf(form);
  }

  function fileName(form) {
    var input = form.querySelector('input[type="file"]');
    if (input && input.files && input.files.length) return input.files[0].name;
    return "";
  }

  function buildOverlay(form) {
    var overlay = document.createElement("div");
    overlay.className = "up-overlay";
    overlay.setAttribute("role", "status");
    overlay.setAttribute("aria-live", "polite");

    var name = fileName(form);
    overlay.innerHTML =
      '<div class="up-card">' +
      '<div class="up-head"><span class="up-spinner" aria-hidden="true"></span>' +
      "<h2>Building your test from the PDF…</h2></div>" +
      "<p>The PDF is read locally on this server, page by page, and every question and " +
      "its original image is saved for review.</p>" +
      (name ? '<p class="up-file">' + name.replace(/[<>&"]/g, "") + "</p>" : "") +
      '<ul class="up-steps">' +
      "<li>A short paper (10–20 pages) usually takes about 1–3 minutes.</li>" +
      "<li>A full 180-question paper can take up to 5 minutes.</li>" +
      "<li>Please wait — this screen closes by itself when the review page is ready.</li>" +
      "<li>Do not close the tab, refresh, or press the upload button again.</li>" +
      "</ul>" +
      '<p class="up-slow" id="up-slow">Still working. Long papers take the most time — nothing is wrong.</p>' +
      '<div class="up-foot"><span>Please be patient, your test is being prepared.</span>' +
      '<span class="up-timer" id="up-timer">Elapsed 0:00</span></div>' +
      "</div>";
    return overlay;
  }

  function lock(overlay, form) {
    var seconds = 0;
    var timer = overlay.querySelector("#up-timer");
    var slow = overlay.querySelector("#up-slow");
    var tick = window.setInterval(function () {
      seconds += 1;
      var minutes = Math.floor(seconds / 60);
      var rest = seconds % 60;
      timer.textContent = "Elapsed " + minutes + ":" + (rest < 10 ? "0" : "") + rest;
      if (seconds >= 90) slow.classList.add("is-visible");
    }, 1000);
    overlay.dataset.timer = String(tick);

    var buttons = form.querySelectorAll('button[type="submit"], input[type="submit"]');
    for (var i = 0; i < buttons.length; i++) {
      var button = buttons[i];
      if (button.tagName === "INPUT") {
        button.value = "Working…";
      } else {
        if (!button.dataset.originalLabel) button.dataset.originalLabel = button.innerHTML;
        button.innerHTML = "Working…";
      }
      button.disabled = true;
    }
    form.querySelectorAll("a.button, a.btn").forEach(function (link) {
      link.setAttribute("aria-disabled", "true");
      link.style.pointerEvents = "none";
      link.style.opacity = ".5";
    });
  }

  function attach() {
    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (!isExtractingForm(form)) return;
      if (form.dataset.uploading === "1") {
        // Second click while the first request is still running.
        event.preventDefault();
        return;
      }
      form.dataset.uploading = "1";
      injectStyles();
      var overlay = buildOverlay(form);
      document.body.appendChild(overlay);
      lock(overlay, form);
    }, true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", attach);
  } else {
    attach();
  }
})();
