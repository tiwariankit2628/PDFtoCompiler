/*
 * Analytics only after a yes.
 *
 * Under India's DPDP Act a visitor has to agree before a measurement cookie is
 * set, so gtag.js is not injected until they press "Allow analytics". The choice
 * lives in localStorage; "No thanks" is remembered just as firmly as a yes, and
 * the privacy page has a reset button for anyone who changes their mind.
 *
 * The script tag carries the measurement id in data-ga4 so no inline script has
 * to be built in the template, and so a missing id simply does nothing.
 */
(function () {
  'use strict';

  var tag = document.currentScript;
  var id = tag && tag.getAttribute('data-ga4');
  if (!id) {
    return;
  }

  var KEY = 'parikshara-analytics-consent';
  var banner = document.getElementById('analytics-consent');
  var loaded = false;

  function read() {
    try {
      return window.localStorage.getItem(KEY);
    } catch (error) {
      return null;
    }
  }

  function write(value) {
    try {
      window.localStorage.setItem(KEY, value);
    } catch (error) {
      /* Private mode: the banner simply asks again next visit. */
    }
  }

  function load() {
    if (loaded) {
      return;
    }
    loaded = true;
    var script = document.createElement('script');
    script.async = true;
    script.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(id);
    document.head.appendChild(script);
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () {
      window.dataLayer.push(arguments);
    };
    window.gtag('js', new Date());
    window.gtag('config', id, { anonymize_ip: true });
  }

  function hide() {
    if (banner) {
      banner.hidden = true;
      banner.setAttribute('data-shown', 'false');
    }
  }

  function choose(value) {
    write(value);
    hide();
    if (value === 'granted') {
      load();
    }
  }

  if (read() === 'granted') {
    load();
    hide();
  } else if (read() !== 'denied') {
    if (banner) {
      banner.hidden = false;
      banner.setAttribute('data-shown', 'true');
      var allow = banner.querySelector('[data-consent-allow]');
      var deny = banner.querySelector('[data-consent-deny]');
      if (allow) {
        allow.addEventListener('click', function () {
          choose('granted');
        });
      }
      if (deny) {
        deny.addEventListener('click', function () {
          choose('denied');
        });
      }
    }
  }

  var reset = document.getElementById('reset-analytics-consent');
  if (reset) {
    reset.addEventListener('click', function (event) {
      event.preventDefault();
      try {
        window.localStorage.removeItem(KEY);
      } catch (error) {
        /* nothing to clear */
      }
      window.location.reload();
    });
  }
})();
