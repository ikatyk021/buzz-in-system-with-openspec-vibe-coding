/*
 * 即時同步與作答倒數（live-sync、answer-countdown spec；buzzer-activity-core design D9、D10、D12）。
 * 學生搶答頁與老師搶答活動頁共用。
 *
 * - 每 0.5 秒輪詢一次（前一次未完成時不重疊、2 秒逾時），帶上目前的版本；版本改變才替換區塊。
 * - 替換時保留帶有 data-keep 的輸入內容與游標、帶有 data-keep-open 的展開狀態，以及剛顯示的操作錯誤。
 * - 連續 2 次失敗顯示斷線提示列並停用 data-requires-connection 的按鈕；任一次成功即恢復。
 * - 401（登入失效）導向登入頁；分頁切回前景時立即輪詢並重算倒數。
 * - 倒數規則與 activities/countdown.py 相同：URGENT_SEC = 10、不足 1 秒無條件進位、每 250 ms 更新。
 */
(function () {
  'use strict';

  var POLL_MS = 500;
  var TIMEOUT_MS = 2000;
  var TICK_MS = 250;
  var URGENT_SEC = 10;
  var FAILURES_BEFORE_OFFLINE = 2;
  var ERROR_KEEP_MS = 8000;

  var root = document.querySelector('[data-live-sync]');
  if (!root) return;
  var region = root.querySelector('[data-live-region]');
  var banner = document.querySelector('[data-connection-banner]');
  var stateUrl = root.getAttribute('data-state-url');
  var version = root.getAttribute('data-version') || '';
  var csrfToken = root.getAttribute('data-csrf') || '';
  // 伺服器時間與本機時間的差：先以頁面產生時的時間估計，之後以每次輪詢的來回中點修正
  var offset = Number(root.getAttribute('data-server-now')) - Date.now();
  if (!isFinite(offset)) offset = 0;

  var inFlight = false;
  var pollAgain = false;
  var failures = 0;
  var connected = true;
  var lastError = null; // { html, at }

  // ── 倒數 ─────────────────────────────────────────────
  function pad(n) {
    return (n < 10 ? '0' : '') + n;
  }

  function formatMmss(seconds) {
    return pad(Math.floor(seconds / 60)) + ':' + pad(seconds % 60);
  }

  function tickCountdowns() {
    var now = Date.now() + offset;
    document.querySelectorAll('[data-countdown]').forEach(function (el) {
      var endsAt = Number(el.getAttribute('data-ends-at'));
      var remainingMs = Math.max(0, endsAt - now);
      var seconds = Math.ceil(remainingMs / 1000);
      var phase = remainingMs <= 0 ? 'expired' : seconds <= URGENT_SEC ? 'urgent' : 'normal';
      var text = phase === 'expired' ? el.getAttribute('data-expired-text') : formatMmss(seconds);
      var value = el.querySelector('[data-countdown-value]');
      if (el.getAttribute('data-phase') !== phase) el.setAttribute('data-phase', phase);
      if (value && value.textContent !== text) value.textContent = text;
    });
  }

  // ── 連線狀態 ─────────────────────────────────────────
  function setConnected(ok) {
    if (ok === connected) return;
    connected = ok;
    if (banner) banner.hidden = ok;
    document.body.classList.toggle('is-offline', !ok);
    document.querySelectorAll('[data-connection-label]').forEach(function (el) {
      el.textContent = ok ? '已連線' : '連線中斷';
      el.classList.toggle('is-offline', !ok);
    });
    applyConnectionToControls();
  }

  function applyConnectionToControls() {
    document.querySelectorAll('[data-requires-connection]').forEach(function (button) {
      if (!connected) {
        if (!button.disabled) {
          button.disabled = true;
          button.setAttribute('data-offline-disabled', '');
        }
      } else if (button.hasAttribute('data-offline-disabled')) {
        button.disabled = false;
        button.removeAttribute('data-offline-disabled');
      }
    });
  }

  // ── 區塊替換 ─────────────────────────────────────────
  function replaceRegion(html) {
    var kept = {};
    var focusKey = null;
    var selection = null;
    var active = document.activeElement;
    region.querySelectorAll('[data-keep]').forEach(function (el) {
      var key = el.getAttribute('data-keep');
      kept[key] = el.value;
      if (el === active) {
        focusKey = key;
        try {
          selection = [el.selectionStart, el.selectionEnd];
        } catch (e) {
          selection = null;
        }
      }
    });
    var openDetails = {};
    region.querySelectorAll('details[data-keep-open]').forEach(function (el) {
      if (el.open) openDetails[el.getAttribute('data-keep-open')] = true;
    });

    region.innerHTML = html;

    region.querySelectorAll('[data-keep]').forEach(function (el) {
      var key = el.getAttribute('data-keep');
      if (Object.prototype.hasOwnProperty.call(kept, key)) el.value = kept[key];
      if (key === focusKey) {
        el.focus({ preventScroll: true });
        if (selection) {
          try {
            el.setSelectionRange(selection[0], selection[1]);
          } catch (e) {
            /* 不支援選取範圍的欄位 */
          }
        }
      }
    });
    region.querySelectorAll('details[data-keep-open]').forEach(function (el) {
      if (openDetails[el.getAttribute('data-keep-open')]) el.open = true;
    });
    if (lastError && Date.now() - lastError.at < ERROR_KEEP_MS) {
      var slot = region.querySelector('[data-op-error]');
      if (slot) slot.innerHTML = lastError.html;
    } else {
      lastError = null;
    }
    applyConnectionToControls();
    tickCountdowns();
    region.dispatchEvent(new CustomEvent('live-sync:replaced', { bubbles: true }));
  }

  // ── 輪詢 ─────────────────────────────────────────────
  function poll() {
    if (inFlight) {
      pollAgain = true;
      return;
    }
    inFlight = true;
    var controller = typeof AbortController === 'function' ? new AbortController() : null;
    var timer = window.setTimeout(function () {
      if (controller) controller.abort();
    }, TIMEOUT_MS);
    var sentAt = Date.now();
    var url = stateUrl + '?v=' + encodeURIComponent(version);
    var query = window.location.search.replace(/^\?/, '');
    if (query) url += '&' + query;

    fetch(url, {
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal: controller ? controller.signal : undefined,
    })
      .then(function (response) {
        if (response.status === 401) {
          return response.json().then(function (data) {
            window.location.href = (data && data.login_url) || '/';
            throw new Error('unauthorized');
          });
        }
        if (response.status === 403) {
          window.location.reload();
          throw new Error('forbidden');
        }
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      })
      .then(function (data) {
        var receivedAt = Date.now();
        offset = data.server_now - (sentAt + receivedAt) / 2;
        failures = 0;
        setConnected(true);
        if (typeof data.html === 'string' && data.version !== version) {
          version = data.version;
          replaceRegion(data.html);
        } else {
          tickCountdowns();
        }
      })
      .catch(function (error) {
        if (error && (error.message === 'unauthorized' || error.message === 'forbidden')) return; // 正在離開本頁
        failures += 1;
        if (failures >= FAILURES_BEFORE_OFFLINE) setConnected(false);
      })
      .then(function () {
        window.clearTimeout(timer);
        inFlight = false;
        if (pollAgain) {
          pollAgain = false;
          poll();
        }
      });
  }

  // ── 給 student-buzzer.js／teacher-activity.js 使用 ───
  function escapeHtml(text) {
    var div = document.createElement('div');
    div.textContent = text == null ? '' : String(text);
    return div.innerHTML;
  }

  function errorHtml(error) {
    var html = '<div class="error" role="alert"><p class="error__message">' + escapeHtml(error.message) + '</p>';
    if (error.hint) html += '<p class="error__hint">' + escapeHtml(error.hint) + '</p>';
    return html + '</div>';
  }

  function showError(error, slot) {
    var html = error ? errorHtml(error) : '';
    var target = slot || region.querySelector('[data-op-error]');
    // 只記住輪詢區塊內的錯誤（替換區塊後要保留）；區塊外（例如結果對話框）的錯誤不會被替換
    if (!target || region.contains(target)) lastError = error ? { html: html, at: Date.now() } : null;
    if (target) {
      target.innerHTML = html;
      if (error && target.scrollIntoView) target.scrollIntoView({ block: 'nearest' });
    }
  }

  /* 以 fetch POST 送出表單：回傳 Promise，resolve 為 { ok, status, data }。連線中斷時不送出。 */
  function post(url, formData) {
    if (!connected) {
      return Promise.resolve({
        ok: false,
        status: 0,
        data: { error: { message: '連線中斷，正在重新連線', hint: '請稍後再試' } },
      });
    }
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'X-CSRFToken': csrfToken, Accept: 'application/json' },
      body: formData,
    })
      .then(function (response) {
        if (response.status === 401) {
          return response.json().then(function (data) {
            window.location.href = (data && data.login_url) || '/';
            return { ok: false, status: 401, data: data };
          });
        }
        return response
          .json()
          .catch(function () {
            return { error: { message: '操作沒有完成', hint: '請重新整理頁面後再試' } };
          })
          .then(function (data) {
            return { ok: response.ok, status: response.status, data: data };
          });
      })
      .catch(function () {
        return {
          ok: false,
          status: 0,
          data: { error: { message: '無法連線到伺服器，操作沒有完成', hint: '請稍後再試' } },
        };
      });
  }

  window.LiveSync = {
    pollNow: poll,
    post: post,
    showError: showError,
    isConnected: function () {
      return connected;
    },
    region: region,
  };

  tickCountdowns();
  window.setInterval(poll, POLL_MS);
  window.setInterval(tickCountdowns, TICK_MS);
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) {
      tickCountdowns();
      poll();
    }
  });
})();
