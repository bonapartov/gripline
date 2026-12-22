// Виджет «Обратная связь»: открыть/закрыть окно, форма на сайте, цели Яндекс.Метрики
// (только если Метрика загружена — т.е. посетитель дал согласие на аналитику, см. cookie-consent.js).
(function () {
  var root = document.getElementById('glFeedback');
  if (!root) return;
  var toggle = document.getElementById('glFeedbackToggle');
  var panel = document.getElementById('glFeedbackPanel');
  var channels = panel.querySelector('[data-fb-channels]');
  var formWrap = panel.querySelector('[data-fb-form]');
  var telegramWrap = panel.querySelector('[data-fb-telegram]');
  var form = panel.querySelector('[data-fb-form-element]');
  var openFormBtn = panel.querySelector('[data-fb-open-form]');
  var openTelegramBtn = panel.querySelector('[data-fb-open-telegram]');
  var backBtn = panel.querySelector('[data-fb-back]');
  var telegramBackBtn = panel.querySelector('[data-fb-telegram-back]');
  var lead = panel.querySelector('[data-fb-lead]');
  var leadTelegram = panel.querySelector('[data-fb-lead-telegram]');
  var result = panel.querySelector('[data-fb-result]');
  var submitBtn = form ? form.querySelector('[type="submit"]') : null;
  var csrfInput = form ? form.querySelector('input[name="csrfmiddlewaretoken"]') : null;
  var csrfToken = '';
  var COUNTER = 108405016;

  function goal(name, params) {
    try { if (typeof window.ym === 'function') window.ym(COUNTER, 'reachGoal', name, params); } catch (e) {}
  }

  // Страница рейтинга меняет класс без перезагрузки (pushState ?class=ID) — пересобираем ссылки
  // с контекстом в момент открытия, иначе они указывали бы на класс, открытый при загрузке.
  function refreshLinks() {
    var m = location.search.match(/[?&]class=(\d+)/);
    if (!m) return;
    panel.querySelectorAll('[data-fb-template]').forEach(function (a) {
      a.href = a.getAttribute('data-fb-template').replace('{id}', m[1]);
    });
  }

  function setOpen(open) {
    if (open) refreshLinks();
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) goal('feedback_widget_open');
  }

  function setScreen(screen) {
    if (channels) channels.hidden = screen !== 'channels';
    if (formWrap) formWrap.hidden = screen !== 'form';
    if (telegramWrap) telegramWrap.hidden = screen !== 'telegram';
    if (lead) lead.hidden = screen !== 'channels';
    if (leadTelegram) leadTelegram.hidden = screen !== 'telegram';
  }

  function showChannels(focusEl) {
    setScreen('channels');
    if (focusEl) focusEl.focus();
  }

  function showForm() {
    if (!formWrap || !channels) return;
    setScreen('form');
    ensureCsrf();
    var first = form.querySelector('select, textarea');
    if (first) first.focus();
  }

  function showTelegram() {
    if (!telegramWrap || !channels) return;
    refreshLinks();
    setScreen('telegram');
    var first = telegramWrap.querySelector('.gl-fb__item');
    if (first) first.focus();
  }

  function ensureCsrf() {
    if (csrfToken && csrfInput && csrfInput.value) return Promise.resolve(csrfToken);
    var url = root.getAttribute('data-csrf-url') || '/feedback/csrf/';
    return fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { if (!r.ok) throw new Error('csrf'); return r.json(); })
      .then(function (data) {
        csrfToken = data.token || '';
        if (csrfInput) csrfInput.value = csrfToken;
        return csrfToken;
      })
      .catch(function () { return ''; });
  }

  function showResult(text, isError) {
    if (!result) return;
    result.textContent = text || '';
    result.classList.toggle('is-error', !!isError);
  }

  toggle.addEventListener('click', function () { setOpen(panel.hidden); });
  root.querySelector('[data-fb-close]').addEventListener('click', function () { setOpen(false); toggle.focus(); });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !panel.hidden) { setOpen(false); toggle.focus(); }
  });
  document.addEventListener('click', function (e) {
    if (!panel.hidden && !root.contains(e.target)) setOpen(false);
  });
  panel.addEventListener('click', function (e) {
    var link = e.target.closest('[data-fb-category]');
    if (link) goal('feedback_widget_click', { category: link.getAttribute('data-fb-category') });
  });

  if (openFormBtn) openFormBtn.addEventListener('click', showForm);
  if (backBtn) backBtn.addEventListener('click', function () { showChannels(openFormBtn); });
  if (openTelegramBtn) openTelegramBtn.addEventListener('click', showTelegram);
  if (telegramBackBtn) telegramBackBtn.addEventListener('click', function () { showChannels(openTelegramBtn); });

  if (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (submitBtn) submitBtn.disabled = true;
      showResult('', false);
      var pageInput = form.querySelector('input[name="page_url"]');
      if (pageInput) pageInput.value = location.href;
      ensureCsrf().then(function (token) {
        var data = new FormData(form);
        if (token) data.set('csrfmiddlewaretoken', token);
        var headers = { 'X-Requested-With': 'XMLHttpRequest' };
        if (token) headers['X-CSRFToken'] = token;
        return fetch(form.action, {
          method: 'POST', body: data, credentials: 'same-origin', headers: headers,
        });
      }).then(function (r) {
        return r.json().then(function (data) { return data; }).catch(function () {
          return { ok: false, message: 'Не удалось отправить обращение. Попробуйте позже.' };
        });
      }).then(function (data) {
        if (data && data.ok) {
          showResult(data.message || 'Спасибо! Обращение принято.', false);
          form.reset();
          if (csrfInput) csrfInput.value = '';
          var fields = form.querySelectorAll('.gl-fb__label, .gl-fb__input, .gl-fb__check, .gl-fb__submit');
          fields.forEach(function (el) { el.hidden = true; });
        } else {
          showResult((data && data.message) || 'Не удалось отправить обращение.', true);
        }
      }).catch(function () {
        showResult('Нет соединения. Попробуйте позже.', true);
      }).finally(function () {
        if (submitBtn) submitBtn.disabled = false;
      });
    });
  }
})();
