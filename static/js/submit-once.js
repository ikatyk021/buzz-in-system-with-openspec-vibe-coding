/*
 * 帶有 data-submit-once 的表單送出後停用其按鈕，避免連按兩次（question-import spec「確認匯入」）。
 * 伺服器端另有防止重複匯入的檢查，這裡只是減少重複送出。被 data-confirm 取消的送出不會停用。
 */
document.addEventListener('submit', function (event) {
  var form = event.target;
  if (!form.hasAttribute || !form.hasAttribute('data-submit-once')) return;
  window.setTimeout(function () {
    if (event.defaultPrevented) return;
    form.querySelectorAll('button[type="submit"]').forEach(function (button) {
      button.disabled = true;
    });
  }, 0);
});
