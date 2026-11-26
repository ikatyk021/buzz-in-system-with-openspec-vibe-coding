/*
 * 老師搶答活動頁的操作（activity-control、activity-monitor spec；buzzer-activity-core design D9）。
 * - data-activity-op 表單以 fetch 送出；有 data-op-confirm 時先以確認視窗詢問（取消則不送出）。
 *   確認文字由伺服器依當下狀態產生，隨輪詢區塊更新。（不用 data-confirm，以免與 confirm.js 重複詢問。）
 * - 送出期間按鈕停用並顯示「處理中…」；失敗時以「原因＋修正方式」顯示並保留輸入；完成後立即輪詢。
 * - 「查看結果」以對話框顯示已結束題目的結果（唯讀），關閉後回到原本的畫面。
 * - 結果對話框中的「重新開放」表單也以同樣方式送出（activity-extras design D2）：錯誤顯示在對話框內，
 *   成功後關閉對話框。
 */
(function () {
  'use strict';

  var sync = window.LiveSync;
  if (!sync) return;
  var region = sync.region;
  var dialog = document.querySelector('[data-result-dialog]');

  function closeDialog() {
    if (!dialog) return;
    if (typeof dialog.close === 'function') dialog.close();
    else {
      dialog.removeAttribute('open');
      dialog.dispatchEvent(new Event('close'));
    }
  }

  function handleOperation(event) {
    var form = event.target;
    if (!form.matches || !form.matches('[data-activity-op]')) return;
    event.preventDefault();
    var button = form.querySelector('button[type="submit"]');
    if (!button || button.disabled) return;
    var question = form.getAttribute('data-op-confirm');
    if (question && !window.confirm(question)) return;

    var inDialog = !!(dialog && dialog.contains(form));
    var slot = inDialog ? dialog.querySelector('[data-op-error]') : null;
    var label = button.textContent;
    button.disabled = true;
    button.textContent = '處理中…';
    sync.showError(null, slot);
    form.querySelectorAll('input[aria-invalid]').forEach(function (input) {
      input.setAttribute('aria-invalid', 'false');
    });

    sync.post(form.getAttribute('action'), new FormData(form)).then(function (result) {
      button.textContent = label;
      button.disabled = !sync.isConnected();
      if (!result.ok) {
        sync.showError(result.data && result.data.error, slot);
        var field = result.data && result.data.field;
        if (field) {
          var input = form.querySelector('[name="' + field + '"]');
          if (input) {
            input.setAttribute('aria-invalid', 'true');
            input.focus();
          }
        }
      } else if (inDialog) {
        closeDialog();
      }
      sync.pollNow();
    });
  }

  region.addEventListener('submit', handleOperation);

  // ── 已結束題目的結果對話框 ───────────────────────────
  if (!dialog) return;
  dialog.addEventListener('submit', handleOperation);
  var dialogTitle = dialog.querySelector('[data-result-dialog-title]');
  var dialogBody = dialog.querySelector('[data-result-dialog-body]');
  var opener = null;

  document.addEventListener('click', function (event) {
    var trigger = event.target.closest && event.target.closest('[data-show-result]');
    if (!trigger) return;
    event.preventDefault();
    opener = trigger;
    fetch(trigger.getAttribute('data-show-result'), {
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    })
      .then(function (response) {
        return response.json().then(function (data) {
          return { ok: response.ok, status: response.status, data: data };
        });
      })
      .then(function (result) {
        if (result.status === 401 && result.data.login_url) {
          window.location.href = result.data.login_url;
          return;
        }
        if (!result.ok) {
          sync.showError(result.data && result.data.error);
          return;
        }
        dialogTitle.textContent = result.data.title;
        dialogBody.innerHTML = result.data.html;
        if (!sync.isConnected()) {
          dialogBody.querySelectorAll('[data-requires-connection]').forEach(function (button) {
            button.disabled = true;
            button.setAttribute('data-offline-disabled', '');
          });
        }
        if (typeof dialog.showModal === 'function') dialog.showModal();
        else dialog.setAttribute('open', '');
      })
      .catch(function () {
        sync.showError({ message: '無法取得這一題的結果', hint: '請確認連線後再試' });
      });
  });

  dialog.querySelector('[data-result-dialog-close]').addEventListener('click', closeDialog);

  dialog.addEventListener('close', function () {
    dialogBody.innerHTML = '';
    if (opener && document.body.contains(opener)) opener.focus();
    opener = null;
  });
})();
