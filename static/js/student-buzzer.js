/*
 * 學生作答（student-buzzer spec；buzzer-activity-core design D6、D9）。
 * - 即時字數：去除前後空白後以字元（code point）計，與伺服器相同；超過 500 字標示為錯誤。
 * - 一鍵送出、不跳確認視窗；送出中按鈕停用並顯示「送出中…」。
 * - 失敗時以「原因＋修正方式」顯示並保留輸入；成功後立即輪詢，畫面換成「本組已送出」。
 */
(function () {
  'use strict';

  var MAX_LENGTH = 500;
  var sync = window.LiveSync;
  if (!sync) return;
  var region = sync.region;

  function length(text) {
    return Array.from(text.trim()).length;
  }

  function updateCount(textarea) {
    var field = textarea.closest('.answer-field');
    var counter = field && field.querySelector('[data-answer-count]');
    if (!counter) return;
    var n = length(textarea.value);
    counter.textContent = n + '／' + MAX_LENGTH + ' 字';
    counter.classList.toggle('is-over', n > MAX_LENGTH);
  }

  function updateAllCounts() {
    region.querySelectorAll('textarea[data-answer]').forEach(updateCount);
  }

  region.addEventListener('input', function (event) {
    var target = event.target;
    if (target.matches && target.matches('textarea[data-answer]')) {
      updateCount(target);
      if (target.getAttribute('aria-invalid') === 'true') target.setAttribute('aria-invalid', 'false');
    }
  });

  region.addEventListener('live-sync:replaced', updateAllCounts);

  region.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form.matches || !form.matches('[data-answer-form]')) return;
    event.preventDefault();
    var button = form.querySelector('button[type="submit"]');
    if (!button || button.disabled) return;
    var label = button.textContent;
    button.disabled = true;
    button.textContent = '送出中…';
    sync.showError(null);
    form.querySelectorAll('textarea[data-answer]').forEach(function (el) {
      el.setAttribute('aria-invalid', 'false');
    });

    sync.post(form.getAttribute('action'), new FormData(form)).then(function (result) {
      if (result.ok) {
        // 成功：保持停用，輪詢回來後畫面換成「本組已送出」
        sync.pollNow();
        return;
      }
      if (!document.body.contains(form)) {
        sync.showError(result.data && result.data.error);
        sync.pollNow();
        return;
      }
      button.textContent = label;
      button.disabled = !sync.isConnected();
      var error = result.data && result.data.error;
      var slot = form.querySelector('[data-op-error]');
      sync.showError(error, slot);
      var part = result.data && result.data.details && result.data.details.part;
      if (part !== undefined && part !== null) {
        var target = form.querySelector('textarea[data-part="' + part + '"]');
        if (target) {
          target.setAttribute('aria-invalid', 'true');
          target.focus();
        }
      }
      // 題目已結束、活動已結束等情況：立即取得目前的正確階段
      if (result.status === 409 || result.status === 404) sync.pollNow();
    });
  });

  updateAllCounts();
})();
