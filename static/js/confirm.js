/*
 * 需要確認的操作（例如重設學生密碼）：表單帶有 data-confirm 時，先跳出確認視窗。
 * 確認文字放在 data 屬性中，不寫進行內 JavaScript，學生姓名含引號也不會出錯。
 */
document.addEventListener('submit', function (event) {
  var form = event.target;
  var message = form.getAttribute && form.getAttribute('data-confirm');
  if (message && !window.confirm(message)) {
    event.preventDefault();
  }
});
