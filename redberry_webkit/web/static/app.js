/* redberry-webkit-ui — shared behaviour of the page chrome. Served at /ui/_assets/app.js and loaded
   at the end of <body> by every webkit (Go, Java, Python), so it runs after the DOM it touches.
   The anti-flash theme boot script is NOT here: it must stay inline in <head> to run before paint. */

(function () {
  // Dark/light toggle: persisted in localStorage ("dark_mode"), applied via <html data-theme>.
  var b = document.getElementById('wk-theme-toggle');
  if (!b) return;
  b.addEventListener('click', function () {
    var d = document.documentElement.getAttribute('data-theme') !== 'dark';
    document.documentElement.setAttribute('data-theme', d ? 'dark' : 'light');
    try { localStorage.setItem('dark_mode', String(d)); } catch (e) {}
  });
})();

(function () {
  // Relocate a project's auto-refresh status line into the shared footer. An
  // auto-refreshing page renders <label class="refresh-lbl"> at the tail of
  // #live ("Aggiornato: HH:MM:SS · auto-refresh Ns"); we copy its text into
  // #wk-live-status on the app-name row and keep it in sync on every HTMX swap.
  var slot = document.getElementById('wk-live-status');
  if (!slot) return;
  function sync() {
    // Clear (not bail) when the label is gone: a fragment swap can bring in a
    // template without #live .refresh-lbl, and a stale timestamp frozen in the
    // footer would never update again.
    var src = document.querySelector('#live .refresh-lbl');
    slot.textContent = src ? src.textContent : '';
    if (src) document.documentElement.classList.add('wk-has-live-status');
  }
  document.addEventListener('htmx:afterSwap', sync);
  sync();
})();

(function () {
  // Request tables: upgrade an error status badge from its native title=
  // tooltip to a click-to-open popover holding the full, selectable message.
  // Progressive enhancement — with no JS the title tooltip still works.
  var pop = null;
  function close() { if (pop) { pop.remove(); pop = null; } }
  document.addEventListener('click', function (e) {
    var badge = e.target.closest ? e.target.closest('.wk-status.err[data-error]') : null;
    if (!badge) { close(); return; }
    e.preventDefault();
    if (pop && pop._for === badge) { close(); return; }
    close();
    pop = document.createElement('div');
    pop.className = 'wk-status-pop';
    pop.textContent = badge.getAttribute('data-error');
    pop._for = badge;
    document.body.appendChild(pop);
    var r = badge.getBoundingClientRect();
    pop.style.top = Math.max(8, Math.min(r.bottom + 6, window.innerHeight - pop.offsetHeight - 8)) + 'px';
    pop.style.left = Math.max(8, Math.min(r.left, window.innerWidth - pop.offsetWidth - 8)) + 'px';
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
  document.addEventListener('htmx:beforeSwap', close);
})();

/* Components (COMPONENTS.md v1): a form with data-wk-confirm asks for confirmation before it is
   submitted; cancelling stops the submit. Delegated on document, so it also works on content
   inserted by an htmx swap. */
(function () {
  document.addEventListener('submit', function (e) {
    var text = e.target.getAttribute && e.target.getAttribute('data-wk-confirm');
    if (text && !window.confirm(text)) e.preventDefault();
  });
})();

/* Double-submit guard: after a plain POST form (no hx-post) is submitted, its submit buttons are
   disabled so a second click cannot send it twice. Runs after the confirm handler above has had
   its chance (setTimeout 0, skipped when the submit was cancelled). Buttons are re-enabled on
   pageshow, because a back/forward cache restore keeps the disabled state. */
(function () {
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form || !form.matches || !form.matches('form[method="post" i]')) return;
    if (form.hasAttribute('hx-post')) return;
    setTimeout(function () {
      if (e.defaultPrevented) return;
      Array.prototype.forEach.call(form.querySelectorAll('button[type="submit"]'), function (b) {
        b.disabled = true;
      });
    }, 0);
  });
  window.addEventListener('pageshow', function () {
    Array.prototype.forEach.call(
      document.querySelectorAll('form[method="post" i] button[type="submit"]:disabled'),
      function (b) { b.disabled = false; });
  });
})();

/* Components: charts. A [data-wk-chart] element holds the ECharts option as JSON. ECharts is
   loaded once, only when the page has at least one chart. Charts are (re)initialised after every
   htmx swap and on a theme change, disposed before a swap, resized on window resize, and
   initialised when their closed <details> opens (a hidden chart would stay 0x0). */
(function () {
  var SRC = '/ui/_assets/echarts.min.js';
  var MIN_HEIGHT = 120;
  var MAX_HEIGHT = 1200;
  var loading = null;
  var resizeTimer = null;

  function load() {
    if (window.echarts) return Promise.resolve();
    if (!loading) {
      loading = new Promise(function (resolve, reject) {
        var s = document.createElement('script');
        s.src = SRC;
        s.onload = resolve;
        s.onerror = function () {
          loading = null;
          reject(new Error('cannot load ' + SRC));
        };
        document.head.appendChild(s);
      });
    }
    return loading;
  }

  function isDark() {
    return document.documentElement.getAttribute('data-theme') === 'dark';
  }

  function describe(el, index) {
    return el.id ? '#' + el.id : 'chart #' + index;
  }

  function hidden(el) {
    var d = el.closest('details');
    return d !== null && !d.open;
  }

  function dispose(el) {
    if (el.wkChart) {
      el.wkChart.dispose();
      el.wkChart = null;
    }
  }

  function init(el, index) {
    if (el.wkChart || hidden(el)) return;
    var option;
    try {
      option = JSON.parse(el.getAttribute('data-wk-chart'));
    } catch (err) {
      console.error('wk-chart: invalid JSON in ' + describe(el, index), err);
      return;
    }
    var h = Number(el.getAttribute('data-wk-height'));
    if (Number.isInteger(h) && h >= MIN_HEIGHT && h <= MAX_HEIGHT) {
      el.style.height = h + 'px';
    }
    if (option && option.backgroundColor === undefined) option.backgroundColor = 'transparent';
    try {
      el.wkChart = window.echarts.init(el, isDark() ? 'dark' : null);
      el.wkChart.setOption(option);
    } catch (err) {
      dispose(el);
      console.error('wk-chart: cannot draw ' + describe(el, index), err);
    }
  }

  function scan() {
    var els = document.querySelectorAll('[data-wk-chart]');
    if (!els.length) return;
    load().then(function () {
      Array.prototype.forEach.call(document.querySelectorAll('[data-wk-chart]'), init);
    }).catch(function (err) {
      console.error('wk-chart:', err);
    });
  }

  function each(root, fn) {
    if (!root || !root.querySelectorAll) return;
    if (root.matches && root.matches('[data-wk-chart]')) fn(root);
    Array.prototype.forEach.call(root.querySelectorAll('[data-wk-chart]'), fn);
  }

  document.addEventListener('htmx:beforeSwap', function (e) {
    each(e.detail && e.detail.target, dispose);
  });
  document.addEventListener('htmx:afterSwap', scan);

  /* Theme change (the toggle flips data-theme): redraw with the matching ECharts theme. */
  new MutationObserver(function () {
    each(document, dispose);
    scan();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  /* toggle does not bubble: capture it. */
  document.addEventListener('toggle', function (e) {
    if (!e.target.open) return;
    each(e.target, function (el) { if (el.wkChart) el.wkChart.resize(); });
    scan();
  }, true);

  window.addEventListener('resize', function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      each(document, function (el) { if (el.wkChart) el.wkChart.resize(); });
    }, 150);
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', scan);
  } else {
    scan();
  }
})();

/* Components: dependent fields. A wrapper with data-wk-show-when-field / -value is shown only
   while the field of that name in the same form has that value (checkbox: its value when ticked,
   else empty; radio: the checked one). Hidden = hidden attribute + disabled controls, so the field
   is not submitted. Runs on load, on change/input and after every htmx swap. Without JavaScript the
   field stays visible and submitted. */
(function () {
  function current(form, name) {
    var found = [];
    Array.prototype.forEach.call(form.elements, function (el) {
      if (el.name === name) found.push(el);
    });
    if (!found.length) return null;
    if (found[0].type === 'radio') {
      var checked = found.filter(function (el) { return el.checked; })[0];
      return checked ? checked.value : '';
    }
    if (found[0].type === 'checkbox') return found[0].checked ? found[0].value : '';
    return found[0].value;
  }

  function apply(wrapper) {
    var form = wrapper.closest('form');
    if (!form) return;
    var value = current(form, wrapper.getAttribute('data-wk-show-when-field'));
    if (value === null) return;
    var show = value === wrapper.getAttribute('data-wk-show-when-value');
    wrapper.hidden = !show;
    Array.prototype.forEach.call(wrapper.querySelectorAll('input, select, textarea'), function (c) {
      c.disabled = !show;
    });
  }

  function scan() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-wk-show-when-field]'), apply);
  }

  document.addEventListener('change', scan);
  document.addEventListener('input', scan);
  document.addEventListener('htmx:afterSwap', scan);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', scan);
  } else {
    scan();
  }
})();

/* Footer slot #wk-live-status: mirrors the text of #wk-live .wk-refresh (live component) and
   refreshes after every htmx swap; an absent label empties the slot. No page without a live
   component (#wk-live, with or without a .wk-refresh label) is touched, so the sync above —
   which copies #live .refresh-lbl into the same slot — is never cleared here. */
(function () {
  function sync() {
    var slot = document.getElementById('wk-live-status');
    if (!slot) return;
    var label = document.querySelector('#wk-live .wk-refresh');
    if (!label && !document.getElementById('wk-live')) return;
    slot.textContent = label ? label.textContent : '';
  }
  document.addEventListener('htmx:afterSwap', sync);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', sync);
  } else {
    sync();
  }
})();
