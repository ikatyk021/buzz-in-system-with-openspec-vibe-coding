/*
 * 老師側邊選單（teacher-navigation spec、design D13）。
 * 打開時焦點移到第一個項目，Tab／Shift+Tab 只在選單內循環；
 * Esc、點遮罩或按「關閉選單」都會收起選單，並把焦點還給三條線按鈕。
 */
(function () {
  'use strict';

  var root = document.querySelector('[data-side-menu]');
  var toggle = document.querySelector('[data-side-menu-toggle]');
  if (!root || !toggle) return;

  var panel = root.querySelector('[role="dialog"]');
  var closeButton = root.querySelector('[data-side-menu-close]');
  var backdrop = root.querySelector('[data-side-menu-backdrop]');

  function isOpen() {
    return !root.hidden;
  }

  function setToggleState(open) {
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    toggle.setAttribute('aria-label', open ? '關閉選單' : '開啟選單');
  }

  function openMenu() {
    root.hidden = false;
    setToggleState(true);
    var firstLink = panel.querySelector('a[href]');
    if (firstLink) firstLink.focus();
  }

  function closeMenu() {
    if (!isOpen()) return;
    root.hidden = true;
    setToggleState(false);
    toggle.focus();
  }

  toggle.addEventListener('click', function () {
    if (isOpen()) closeMenu();
    else openMenu();
  });
  closeButton.addEventListener('click', closeMenu);
  backdrop.addEventListener('click', closeMenu);

  root.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') {
      event.preventDefault();
      closeMenu();
      return;
    }
    if (event.key !== 'Tab') return;
    var focusables = panel.querySelectorAll('button, a[href]');
    if (focusables.length === 0) return;
    var first = focusables[0];
    var last = focusables[focusables.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });

  // 從瀏覽器的上一頁快取回到本頁時，選單一律是關閉的
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) {
      root.hidden = true;
      setToggleState(false);
    }
  });
})();
