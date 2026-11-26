/*
 * 寫回 Google 試算表與匯出結果 CSV（answer-writeback、result-export spec；sheets-writeback-csv-export design D11）。
 * - 入口按鈕在輪詢區塊內（會被替換），所以一律以事件委派處理。
 * - 寫回對話框不在輪詢區塊內：開啟即 POST 預覽；確認時帶覆蓋選項與勾選的「寫入匯入時的位置」。
 *   內容都是伺服器產生的片段（已跳脫），這裡不自行組字串。
 * - 匯出以 fetch 下載：成功時轉成 Blob 觸發下載，失敗時在按鈕下方顯示「原因＋修正方式」。
 */
(function () {
  'use strict';

  var sync = window.LiveSync;
  var dialog = document.querySelector('[data-writeback-dialog]');
  if (!sync || !dialog) return;
  var body = dialog.querySelector('[data-writeback-body]');
  var writing = false;
  var opener = null;

  function show(html) {
    body.innerHTML = html;
    updateConfirm();
  }

  function errorHtml(error) {
    var wrap = document.createElement('div');
    wrap.className = 'error';
    wrap.setAttribute('role', 'alert');
    var message = document.createElement('p');
    message.className = 'error__message';
    message.textContent = (error && error.message) || '操作沒有完成';
    wrap.appendChild(message);
    if (error && error.hint) {
      var hint = document.createElement('p');
      hint.className = 'error__hint';
      hint.textContent = error.hint;
      wrap.appendChild(hint);
    }
    return wrap;
  }

  function openDialog() {
    if (typeof dialog.showModal === 'function') {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute('open', '');
    }
  }

  function closeDialog() {
    if (writing) return;
    if (typeof dialog.close === 'function') dialog.close();
    else dialog.removeAttribute('open');
  }

  // ── 預覽 ─────────────────────────────────────────
  function loadPreview() {
    var loading = document.createElement('p');
    loading.setAttribute('role', 'status');
    loading.textContent = '正在讀取學習單…';
    body.innerHTML = '';
    body.appendChild(loading);
    openDialog();
    sync.post(dialog.getAttribute('data-preview-url'), new FormData()).then(function (result) {
      if (result.status === 401) return;
      if (result.data && result.data.html) {
        show(result.data.html);
      } else {
        body.innerHTML = '';
        body.appendChild(errorHtml(result.data && result.data.error));
      }
    });
  }

  // 有「將覆蓋」的項目，或勾選了會覆蓋的匯入時位置時，必須先選擇覆蓋方式
  function updateConfirm() {
    var preview = body.querySelector('[data-writeback-preview]');
    if (!preview) return;
    var mode = preview.querySelector('[data-writeback-mode]');
    var needsMode =
      preview.hasAttribute('data-needs-mode') ||
      preview.querySelector('input[name="fallback"][data-overwrite]:checked') !== null;
    if (mode) mode.hidden = !needsMode;
    var chosen = preview.querySelector('input[name="mode"]:checked') !== null;
    var button = preview.querySelector('[data-writeback-confirm]');
    if (button && !writing) button.disabled = needsMode && !chosen;
  }

  function setWriting(preview, value) {
    writing = value;
    preview.querySelectorAll('input, button').forEach(function (el) {
      el.disabled = value;
    });
    var button = preview.querySelector('[data-writeback-confirm]');
    if (button) button.textContent = value ? '寫回中…' : '確認寫回';
    if (!value) updateConfirm();
  }

  function confirmWriteback(preview) {
    var form = new FormData();
    form.append('preview', preview.getAttribute('data-preview'));
    var mode = preview.querySelector('input[name="mode"]:checked');
    var modeBox = preview.querySelector('[data-writeback-mode]');
    if (mode && modeBox && !modeBox.hidden) form.append('mode', mode.value);
    preview.querySelectorAll('input[name="fallback"]:checked').forEach(function (box) {
      form.append('fallback', box.value);
    });
    var slot = preview.querySelector('[data-writeback-error]');
    slot.innerHTML = '';
    setWriting(preview, true);
    sync.post(dialog.getAttribute('data-confirm-url'), form).then(function (result) {
      setWriting(preview, false);
      if (result.status === 401) return;
      var data = result.data || {};
      if (result.ok && data.html) {
        show(data.html);
      } else if (data.keep_preview || !data.html) {
        // 預覽保留可重試：錯誤顯示在預覽上方
        if (data.html) slot.innerHTML = data.html;
        else slot.appendChild(errorHtml(data.error));
        slot.scrollIntoView({ block: 'nearest' });
      } else {
        show(data.html);
      }
    });
  }

  // ── 事件 ─────────────────────────────────────────
  document.addEventListener('click', function (event) {
    var target = event.target.closest ? event.target : null;
    if (!target) return;
    var open = target.closest('[data-writeback-open]');
    if (open && !open.disabled) {
      opener = open;
      loadPreview();
      return;
    }
    var exportButton = target.closest('[data-export-csv]');
    if (exportButton && !exportButton.disabled) {
      exportCsv(exportButton);
      return;
    }
    if (!dialog.contains(target)) return;
    if (target.closest('[data-writeback-close]')) closeDialog();
    else if (target.closest('[data-writeback-retry]')) loadPreview();
    else if (target.closest('[data-writeback-confirm]')) {
      var preview = target.closest('[data-writeback-preview]');
      var button = target.closest('[data-writeback-confirm]');
      if (preview && !button.disabled && !writing) confirmWriteback(preview);
    }
  });

  dialog.addEventListener('change', function () {
    updateConfirm();
  });

  // 寫入期間不可關閉（Esc）
  dialog.addEventListener('cancel', function (event) {
    if (writing) event.preventDefault();
  });

  dialog.addEventListener('close', function () {
    body.innerHTML = '';
    if (opener && document.body.contains(opener)) opener.focus();
    opener = null;
  });

  // ── 匯出 CSV ─────────────────────────────────────
  function filenameOf(response) {
    var header = response.headers.get('Content-Disposition') || '';
    var match = /filename\*=UTF-8''([^;]+)/i.exec(header);
    if (match) {
      try {
        return decodeURIComponent(match[1]);
      } catch (e) {
        /* 退回 ASCII 檔名 */
      }
    }
    match = /filename="([^"]+)"/i.exec(header);
    return match ? match[1] : 'activity-results.csv';
  }

  function exportCsv(button) {
    var tools = button.closest('[data-result-tools]');
    var slot = tools ? tools.querySelector('[data-export-error]') : null;
    if (slot) slot.innerHTML = '';
    var label = button.textContent;
    button.disabled = true;
    button.textContent = '匯出中…';
    function done() {
      button.disabled = false;
      button.textContent = label;
    }
    fetch(button.getAttribute('data-url'), {
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'text/csv, application/json' },
    })
      .then(function (response) {
        var type = response.headers.get('Content-Type') || '';
        if (response.ok && type.indexOf('text/csv') === 0) {
          return response.blob().then(function (blob) {
            var url = URL.createObjectURL(blob);
            var link = document.createElement('a');
            link.href = url;
            link.download = filenameOf(response);
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(function () {
              URL.revokeObjectURL(url);
            }, 1000);
            done();
          });
        }
        return response.json().then(function (data) {
          done();
          if (response.status === 401 && data.login_url) {
            window.location.href = data.login_url;
            return;
          }
          if (slot) slot.appendChild(errorHtml(data.error));
        });
      })
      .catch(function () {
        done();
        if (slot) slot.appendChild(errorHtml({ message: '匯出失敗，請稍後再試', hint: '請確認連線後再試' }));
      });
  }
})();
