/*
 * 標註編輯器（sheets-question-import design D10；question-annotation spec）。
 *
 * 原生 JavaScript、不引入套件。行為對照 SpecKit 的 AnnotationPanel／SheetGrid（003＋006）：
 * - 格子：合併格、隱藏列欄淡色、縮放 50～200%、角標（題1、答1、題1-2、幹3），目前這一題的角標加外框。
 * - 標註區一次只顯示一題：題號總覽、上一題／下一題、步驟提示、選取格資訊、目前這一題的編輯卡片。
 * - 規則只在伺服器實作一份：每次自動儲存後，以伺服器回傳的驗證結果更新錯誤與「⚠」。
 *   點格子當下的即時拒絕（格子已有角色、題目格沒有文字或為公式錯誤值）只用到格子內容，在這裡判斷。
 */
(function () {
  'use strict';

  var dataEl = document.getElementById('annotation-draft');
  var app = document.getElementById('annotation-app');
  if (!dataEl || !app) return;

  var data = JSON.parse(dataEl.textContent);
  var ZOOM_LEVELS = [0.5, 0.75, 1, 1.5, 2];
  var ROLE_TEXT = { question: '題目格', answer: '作答格', stem: '共同題幹' };
  var NARROW = window.matchMedia ? window.matchMedia('(max-width: 639.98px)') : null;

  // ---------------------------------------------------------------- 格子快照
  var grid = data.grid;
  var cells = {};
  grid.cells.forEach(function (c) { cells[c.ref] = c; });
  var hiddenRows = new Set(grid.hiddenRows);
  var hiddenCols = new Set(grid.hiddenColumns);

  function colLetters(col) {
    var out = '';
    while (col > 0) {
      var rem = (col - 1) % 26;
      out = String.fromCharCode(65 + rem) + out;
      col = Math.floor((col - 1) / 26);
    }
    return out;
  }
  function lettersToCol(letters) {
    var n = 0;
    for (var i = 0; i < letters.length; i++) n = n * 26 + (letters.charCodeAt(i) - 64);
    return n;
  }
  function toRef(row, col) { return colLetters(col) + row; }
  function parseRef(ref) {
    var m = /^([A-Z]{1,2})([1-9][0-9]{0,2})$/.exec(ref || '');
    return m ? { row: Number(m[2]), col: lettersToCol(m[1]) } : null;
  }

  var merges = grid.merges.map(function (m) {
    var s = parseRef(m.start);
    var e = parseRef(m.end);
    return { start: m.start, r1: s.row, c1: s.col, r2: e.row, c2: e.col };
  });
  function mergeOf(ref) {
    var p = parseRef(ref);
    if (!p) return null;
    for (var i = 0; i < merges.length; i++) {
      var m = merges[i];
      if (p.row >= m.r1 && p.row <= m.r2 && p.col >= m.c1 && p.col <= m.c2) return m;
    }
    return null;
  }
  function normalize(ref) { var m = mergeOf(ref); return m ? m.start : ref; }
  function cellAt(ref) { return cells[normalize(ref)] || { text: '', error: false }; }

  // ---------------------------------------------------------------- 狀態
  var doc = data.annotations;
  var validation = data.validation;
  var revision = data.revision;
  var rawKey = null; // 006：目前這一題的 key；不在 doc 中時回到第 1 題
  var target = null; // { key, role: 'question'|'answer'|'stem', part }
  var selected = null;
  var message = null;
  var zoomIndex = 2;
  var panelOpen = true;
  var saveState = 'saved'; // saved | pending | saving | error | conflict | expired | auth
  var saveError = null;
  var saveTimer = null;
  var inFlight = false;
  var dirty = false;
  var afterSave = [];

  function currentKey() {
    var exists = doc.questions.some(function (q) { return q.key === rawKey; });
    if (exists) return rawKey;
    return doc.questions.length ? doc.questions[0].key : null;
  }
  function currentIndex() {
    var key = currentKey();
    return doc.questions.findIndex(function (q) { return q.key === key; });
  }
  function partLabel(i) { return '（' + (i + 1) + '）'; }
  function titleOf(q, qi, pi) {
    var base = '第 ' + (q.label.trim() || String(qi + 1)) + ' 題';
    return q.kind === 'GROUP' && pi !== undefined && pi !== null ? base + partLabel(pi) : base;
  }

  /** 某格目前的角色（排除 except 指定的那一格位置）。 */
  function ownerOf(cell, except) {
    for (var qi = 0; qi < doc.questions.length; qi++) {
      var q = doc.questions[qi];
      var base = { key: q.key, questionTitle: titleOf(q, qi) };
      if (q.stemCell === cell && !(except && except.key === q.key && except.role === 'stem')) {
        return Object.assign({ title: titleOf(q, qi), role: 'stem' }, base);
      }
      for (var pi = 0; pi < q.parts.length; pi++) {
        var p = q.parts[pi];
        var same = function (role) {
          return except && except.key === q.key && except.part === pi && except.role === role;
        };
        if (p.questionCell === cell && !same('question')) {
          return Object.assign({ title: titleOf(q, qi, pi), role: 'question' }, base);
        }
        if (p.answerCell === cell && !same('answer')) {
          return Object.assign({ title: titleOf(q, qi, pi), role: 'answer' }, base);
        }
      }
    }
    return null;
  }

  function newKey() {
    var chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
    var used = new Set(doc.questions.map(function (q) { return q.key; }));
    for (;;) {
      var bytes = new Uint8Array(8);
      window.crypto.getRandomValues(bytes);
      var key = Array.prototype.map.call(bytes, function (b) { return chars[b % chars.length]; }).join('');
      if (!used.has(key)) return key;
    }
  }
  function emptyPart() { return { questionCell: null, answerCell: null }; }

  /** 未經手動修改的題號依目前順序重編（伺服器也做同樣的事）。 */
  function autoNumber() {
    doc.questions.forEach(function (q, i) { if (!q.labelManual) q.label = String(i + 1); });
  }
  function findQuestion(key) {
    return doc.questions.find(function (q) { return q.key === key; });
  }

  function changed() {
    autoNumber();
    scheduleSave();
    render();
  }

  // ---------------------------------------------------------------- 操作（SpecKit useAnnotationEditor）
  function goTo(key) {
    if (!findQuestion(key)) return;
    target = null; // 006 FR-019：先取消進行中的步驟
    message = null;
    rawKey = key;
    render();
  }
  function goPrev() {
    var i = currentIndex();
    if (i > 0) goTo(doc.questions[i - 1].key);
  }
  function goNext() {
    var i = currentIndex();
    if (i >= 0 && i < doc.questions.length - 1) goTo(doc.questions[i + 1].key);
  }

  function handleCellClick(ref) {
    var cell = normalize(ref);
    selected = cell;
    if (!target) {
      message = null;
      render();
      return;
    }
    var q = findQuestion(target.key);
    if (!q) {
      target = null;
      render();
      return;
    }
    var owner = ownerOf(cell, target);
    if (owner) {
      message = cell + ' 已是' + owner.title + '的' + ROLE_TEXT[owner.role] + '，請先移除原本的標註';
      render();
      return;
    }
    if (target.role !== 'answer') {
      var content = cellAt(cell);
      if (content.error) {
        message = cell + ' 的內容是公式錯誤值，請點選其他格子';
        render();
        return;
      }
      if (content.text.trim() === '') {
        message = cell + ' 沒有文字，' + ROLE_TEXT[target.role] + '必須有' + (target.role === 'stem' ? '內容' : '題目內容');
        render();
        return;
      }
    }
    message = null;
    if (target.role === 'stem') {
      q.stemCell = cell;
      target = null;
      changed();
      return;
    }
    var part = q.parts[target.part];
    if (target.role === 'question') part.questionCell = cell;
    else part.answerCell = cell;
    // 題目格完成後接著點作答格（若作答格尚未指定）
    target = target.role === 'question' && part.answerCell === null
      ? { key: target.key, role: 'answer', part: target.part }
      : null;
    changed();
  }

  function addQuestion() {
    if (doc.questions.length >= data.maxQuestions) {
      message = '題目數已達上限 ' + data.maxQuestions + ' 題';
      render();
      return;
    }
    var key = newKey();
    doc.questions.push({ key: key, label: '', labelManual: false, kind: 'SINGLE', stemCell: null, parts: [emptyPart()] });
    message = null;
    rawKey = key; // 006 FR-016：切到新題並進入指定題目格的步驟
    target = { key: key, role: 'question', part: 0 };
    changed();
  }

  function setKind(key, kind) {
    var q = findQuestion(key);
    if (!q) return;
    if (kind === 'SINGLE' && (q.parts.length > 1 || q.stemCell !== null)) {
      message = '題組有多個小題或共同題幹時不能改為單題，請先刪除多餘的小題與共同題幹';
      render();
      return;
    }
    if (q.parts.length === 0) q.parts.push(emptyPart());
    q.kind = kind;
    message = null;
    if (q.parts[0].questionCell === null) target = { key: key, role: 'question', part: 0 };
    changed();
  }

  function addPart(key) {
    var q = findQuestion(key);
    if (!q) return;
    if (q.parts.length >= data.maxParts) {
      message = '每題最多 ' + data.maxParts + ' 個小題';
      render();
      return;
    }
    q.parts.push(emptyPart());
    message = null;
    target = { key: key, role: 'question', part: q.parts.length - 1 };
    changed();
  }

  function removePart(key, part) {
    var q = findQuestion(key);
    if (!q) return;
    q.parts.splice(part, 1);
    if (target && target.key === key) target = null;
    changed();
  }

  function setLabel(key, label) {
    var q = findQuestion(key);
    if (!q) return;
    q.label = label;
    q.labelManual = true;
    changed();
  }

  function move(key, delta) {
    var i = doc.questions.findIndex(function (q) { return q.key === key; });
    var j = i + delta;
    if (i < 0 || j < 0 || j >= doc.questions.length) return;
    var tmp = doc.questions[i];
    doc.questions[i] = doc.questions[j];
    doc.questions[j] = tmp;
    changed(); // 006 FR-018：key 跟著移動，目前這一題不變
  }

  function removeQuestion(key) {
    var i = doc.questions.findIndex(function (q) { return q.key === key; });
    if (i < 0) return;
    if (key === currentKey()) {
      // 006 FR-017：顯示原本的後一題；刪的是最後一題則顯示新的最後一題
      var neighbor = doc.questions[i + 1] || doc.questions[i - 1];
      rawKey = neighbor ? neighbor.key : null;
    }
    doc.questions.splice(i, 1);
    if (target && target.key === key) target = null;
    changed();
  }

  function reassign(key, part, role) {
    message = null;
    target = { key: key, part: part, role: role };
    render();
  }
  function targetStem(key) {
    message = null;
    target = { key: key, role: 'stem', part: 0 };
    render();
  }
  function removeStem(key) {
    var q = findQuestion(key);
    if (!q) return;
    q.stemCell = null;
    changed();
  }
  function clearAll() {
    doc.questions = [];
    rawKey = null;
    target = null;
    message = null;
    changed();
  }
  function cancelStep() {
    target = null;
    message = null;
    render();
  }

  // ---------------------------------------------------------------- 自動儲存（design D10）
  function csrfToken() {
    var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  function scheduleSave() {
    if (saveState === 'conflict' || saveState === 'expired' || saveState === 'auth') return;
    dirty = true;
    saveState = 'pending';
    window.clearTimeout(saveTimer);
    saveTimer = window.setTimeout(flush, 400);
  }

  function flush() {
    window.clearTimeout(saveTimer);
    if (inFlight || !dirty) {
      if (!inFlight && !dirty) runAfterSave(true);
      return;
    }
    inFlight = true;
    dirty = false;
    saveState = 'saving';
    renderSaveStatus();
    var body = JSON.stringify({ revision: revision, annotations: doc });
    fetch(data.saveUrl, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken(), Accept: 'application/json' },
      body: body,
    })
      .then(function (response) {
        var type = response.headers.get('Content-Type') || '';
        if (response.redirected || type.indexOf('application/json') < 0) {
          return { auth: true };
        }
        return response.json().then(function (json) { return { status: response.status, json: json }; });
      })
      .then(function (result) {
        inFlight = false;
        if (result.auth) {
          saveState = 'auth';
          saveError = { message: '登入已失效或沒有權限，標註無法儲存', hint: '請重新整理頁面並以老師帳號登入' };
        } else if (result.status === 200) {
          revision = result.json.revision;
          validation = result.json.validation;
          saveError = null;
          saveState = dirty ? 'pending' : 'saved';
        } else {
          var err = result.json.error || {};
          saveError = { message: err.message || '儲存失敗', hint: err.hint || '' };
          saveState = result.status === 409 ? 'conflict' : result.status === 410 ? 'expired' : 'error';
        }
        render();
        if (saveState === 'pending') flush();
        else runAfterSave(saveState === 'saved');
      })
      .catch(function () {
        inFlight = false;
        dirty = true;
        saveState = 'error';
        saveError = { message: '儲存失敗', hint: '請確認網路連線後按「重試」' };
        render();
        runAfterSave(false);
      });
  }

  function runAfterSave(ok) {
    var callbacks = afterSave;
    afterSave = [];
    callbacks.forEach(function (fn) { fn(ok); });
  }

  // 離開頁面前送出尚未儲存的變更（30 分鐘內回來可續作）
  window.addEventListener('pagehide', function () {
    if (!dirty || saveState === 'conflict' || saveState === 'expired') return;
    try {
      fetch(data.saveUrl, {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({ revision: revision, annotations: doc }),
      });
    } catch (e) { /* 關閉頁面時無法送出就算了，30 分鐘內的進度以最後一次儲存為準 */ }
  });

  function goPreview(event) {
    if (saveState === 'saved' && !dirty && !inFlight) return; // 直接前往
    event.preventDefault();
    if (saveState === 'conflict' || saveState === 'expired' || saveState === 'auth') return;
    afterSave.push(function (ok) {
      if (ok) window.location.href = data.previewUrl;
    });
    flush();
  }
  document.querySelectorAll('[data-preview-link]').forEach(function (link) {
    link.addEventListener('click', goPreview);
  });

  // ---------------------------------------------------------------- DOM 小工具
  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (name) {
        var value = attrs[name];
        if (value === null || value === undefined || value === false) return;
        if (name === 'onClick') el.addEventListener('click', value);
        else if (name === 'onInput') el.addEventListener('input', value);
        else if (name === 'text') el.textContent = value;
        else if (name === 'className') el.className = value;
        else el.setAttribute(name, value === true ? '' : value);
      });
    }
    for (var i = 2; i < arguments.length; i++) {
      var child = arguments[i];
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) child.forEach(function (c) { if (c) el.appendChild(c); });
      else el.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    }
    return el;
  }
  function button(label, onClick, opts) {
    opts = opts || {};
    return h('button', {
      type: 'button',
      className: 'btn ' + (opts.variant || 'btn--ghost') + (opts.small ? ' btn--sm' : ''),
      onClick: onClick,
      disabled: opts.disabled,
      'aria-label': opts.ariaLabel,
      'data-focus': opts.focus,
    }, label);
  }
  function errorBox(err) {
    return h('div', { className: 'error', role: 'alert' },
      h('p', { className: 'error__message', text: err.message }),
      err.hint ? h('p', { className: 'error__hint', text: err.hint }) : null);
  }
  function issueList(items, tone) {
    if (!items.length) return null;
    return h('ul', { className: 'issue-list issue-list--' + tone },
      items.map(function (i) {
        return h('li', { text: (tone === 'issue' ? '⚠ ' : '提醒：') + i.message + (i.hint ? '（' + i.hint + '）' : '') });
      }));
  }

  // ---------------------------------------------------------------- 格子（只建立一次，之後只更新角標）
  var gridArea = app.querySelector('[data-grid-area]');
  var panelArea = app.querySelector('[data-panel-area]');
  var cellEls = {};
  var zoomLabel;
  var zoomOut;
  var zoomIn;
  var gridEl;

  function buildGrid() {
    zoomOut = button('−', function () { setZoom(zoomIndex - 1); }, { ariaLabel: '縮小' });
    zoomIn = button('＋', function () { setZoom(zoomIndex + 1); }, { ariaLabel: '放大' });
    zoomLabel = h('span', { className: 'sheet-zoom__value', 'aria-live': 'polite' });
    gridEl = h('div', { className: 'sheet-grid', role: 'grid', 'aria-label': '學習單格子' });
    gridEl.style.gridTemplateColumns = 'var(--head-w) repeat(' + grid.columnCount + ', var(--cell-w))';
    gridEl.style.gridTemplateRows = 'var(--head-h) repeat(' + grid.rowCount + ', var(--cell-h))';

    var corner = h('div', { className: 'sheet-head sheet-head--corner', 'aria-hidden': 'true' });
    corner.style.gridRow = '1';
    corner.style.gridColumn = '1';
    gridEl.appendChild(corner);
    for (var c = 1; c <= grid.columnCount; c++) {
      var colHead = h('div', { className: 'sheet-head sheet-head--col' + (hiddenCols.has(c) ? ' is-hidden' : ''), text: colLetters(c) });
      colHead.style.gridRow = '1';
      colHead.style.gridColumn = String(c + 1);
      gridEl.appendChild(colHead);
    }
    var covered = new Set();
    merges.forEach(function (m) {
      for (var r = m.r1; r <= m.r2; r++) {
        for (var cc = m.c1; cc <= m.c2; cc++) if (r !== m.r1 || cc !== m.c1) covered.add(toRef(r, cc));
      }
    });
    for (var r = 1; r <= grid.rowCount; r++) {
      var rowHead = h('div', { className: 'sheet-head sheet-head--row' + (hiddenRows.has(r) ? ' is-hidden' : ''), text: String(r) });
      rowHead.style.gridRow = String(r + 1);
      rowHead.style.gridColumn = '1';
      gridEl.appendChild(rowHead);
      for (var col = 1; col <= grid.columnCount; col++) {
        var ref = toRef(r, col);
        if (covered.has(ref)) continue;
        var merge = mergeOf(ref);
        var info = cells[ref];
        var text = info ? info.text : '';
        var el = h('button', {
          type: 'button',
          className: 'sheet-cell' + (hiddenRows.has(r) || hiddenCols.has(col) ? ' is-hidden' : ''),
          'data-ref': ref,
          'aria-label': ref + (text ? '：' + text.slice(0, 60) : '（空白）'),
        }, h('span', { className: 'sheet-cell__text', text: text }));
        el.style.gridRow = (r + 1) + (merge ? ' / span ' + (merge.r2 - merge.r1 + 1) : '');
        el.style.gridColumn = (col + 1) + (merge ? ' / span ' + (merge.c2 - merge.c1 + 1) : '');
        cellEls[ref] = el;
        gridEl.appendChild(el);
      }
    }
    gridEl.addEventListener('click', function (event) {
      var cellButton = event.target.closest('.sheet-cell');
      if (cellButton) handleCellClick(cellButton.getAttribute('data-ref'));
    });
    gridArea.appendChild(h('div', { className: 'sheet-zoom' }, zoomOut, zoomLabel, zoomIn));
    gridArea.appendChild(h('div', { className: 'sheet-scroll', 'data-sheet-scroll': '' }, gridEl));
    setZoom(zoomIndex);
  }

  function setZoom(index) {
    zoomIndex = Math.max(0, Math.min(ZOOM_LEVELS.length - 1, index));
    var zoom = ZOOM_LEVELS[zoomIndex];
    gridEl.style.setProperty('--zoom', String(zoom));
    zoomLabel.textContent = Math.round(zoom * 100) + '%';
    zoomOut.disabled = zoomIndex === 0;
    zoomIn.disabled = zoomIndex === ZOOM_LEVELS.length - 1;
  }

  var markedRefs = [];
  function renderMarks() {
    markedRefs.forEach(function (ref) {
      var el = cellEls[ref];
      if (!el) return;
      el.classList.remove('is-question', 'is-answer', 'is-stem', 'is-current');
      var badge = el.querySelector('.sheet-mark');
      if (badge) badge.remove();
    });
    markedRefs = [];
    var current = currentKey();
    function mark(ref, label, tone, isCurrent) {
      var el = cellEls[ref];
      if (!el) return;
      el.classList.add('is-' + tone);
      if (isCurrent) el.classList.add('is-current');
      el.appendChild(h('span', { className: 'sheet-mark sheet-mark--' + tone, 'data-current': isCurrent ? 'true' : null, text: label }));
      markedRefs.push(ref);
    }
    doc.questions.forEach(function (q, qi) {
      var label = q.label.trim() || String(qi + 1);
      var isCurrent = q.key === current;
      if (q.stemCell) mark(q.stemCell, '幹' + label, 'stem', isCurrent);
      q.parts.forEach(function (p, pi) {
        var suffix = q.kind === 'GROUP' ? label + '-' + (pi + 1) : label;
        if (p.questionCell) mark(p.questionCell, '題' + suffix, 'question', isCurrent);
        if (p.answerCell) mark(p.answerCell, '答' + suffix, 'answer', isCurrent);
      });
    });
    var previous = gridEl.querySelector('.sheet-cell.is-selected');
    if (previous) previous.classList.remove('is-selected');
    if (selected && cellEls[selected]) cellEls[selected].classList.add('is-selected');
  }

  // ---------------------------------------------------------------- 標註區
  function stepText() {
    if (!target) return '';
    var qi = doc.questions.findIndex(function (q) { return q.key === target.key; });
    var q = doc.questions[qi];
    if (!q) return '';
    return '請點選' + titleOf(q, qi, target.role === 'stem' ? undefined : target.part) + '的' + ROLE_TEXT[target.role];
  }

  function issuesFor(key) {
    return validation.issues.filter(function (i) { return i.questionKey === key; });
  }

  function renderOverview(current) {
    if (!doc.questions.length) return null;
    return h('nav', { className: 'overview', 'aria-label': '題目總覽' },
      doc.questions.map(function (q, qi) {
        var hasIssue = issuesFor(q.key).length > 0;
        var label = q.label.trim() || String(qi + 1);
        return h('button', {
          type: 'button',
          className: 'overview__item' + (hasIssue ? ' has-issue' : ''),
          'aria-current': q.key === current ? 'true' : null,
          'aria-label': '第 ' + label + ' 題' + (hasIssue ? '，有錯誤' : ''),
          'data-focus': 'overview-' + q.key,
          onClick: function () { goTo(q.key); },
        }, hasIssue ? h('span', { className: 'overview__warn', 'aria-hidden': 'true', text: '⚠' }) : null, label);
      }));
  }

  function renderPager(index) {
    var total = doc.questions.length;
    if (!total) return null;
    return h('div', { className: 'pager' },
      button('上一題', goPrev, { disabled: index <= 0, focus: 'prev' }),
      h('p', { className: 'pager__position', 'aria-live': 'polite', text: '第 ' + (index + 1) + ' 題／共 ' + total + ' 題' }),
      button('下一題', goNext, { disabled: index < 0 || index >= total - 1, focus: 'next' }));
  }

  function cellDescription(ref) {
    if (!ref) return '（未指定）';
    var text = cellAt(ref).text;
    return data.sheetTitle + '!' + ref + (text ? '（' + text + '）' : '');
  }

  function renderCard(q, qi) {
    var title = titleOf(q, qi);
    var issues = issuesFor(q.key);
    var warnings = validation.warnings.filter(function (i) { return i.questionKey === q.key; });
    var isGroup = q.kind === 'GROUP';

    var labelInput = h('input', {
      className: 'input label-input',
      value: q.label,
      'aria-label': title + '的題號',
      'data-focus': 'label-' + q.key,
      maxlength: '40',
      onInput: function (event) { setLabel(q.key, event.target.value); },
    });

    var stem = null;
    if (isGroup) {
      stem = h('div', { className: 'q-card__stem' },
        h('p', { className: 'text-sm break-all', text: q.stemCell ? '共同題幹 ' + cellDescription(q.stemCell) : '（沒有共同題幹）' }),
        h('div', { className: 'question-row' },
          button(q.stemCell ? '重新指定共同題幹' : '設定共同題幹', function () { targetStem(q.key); },
            { small: true, ariaLabel: title + (q.stemCell ? '重新指定共同題幹' : '設定共同題幹'), focus: 'stem-' + q.key }),
          q.stemCell ? button('移除共同題幹', function () { removeStem(q.key); }, { small: true, ariaLabel: title + '移除共同題幹' }) : null));
    }

    var parts = h('ul', { className: 'q-card__parts' }, q.parts.map(function (p, pi) {
      var partTitle = titleOf(q, qi, isGroup ? pi : undefined);
      return h('li', { className: 'q-card__part' },
        isGroup ? h('p', { className: 'part-label', text: partLabel(pi) }) : null,
        h('p', { className: 'text-sm break-all', text: '題目格 ' + cellDescription(p.questionCell) }),
        h('p', { className: 'text-sm break-all', text: '作答格 ' + (p.answerCell ? data.sheetTitle + '!' + p.answerCell : '（未指定）') }),
        h('div', { className: 'question-row' },
          button('指定題目格', function () { reassign(q.key, pi, 'question'); },
            { small: true, ariaLabel: partTitle + '指定題目格', focus: 'q-' + q.key + '-' + pi }),
          button('指定作答格', function () { reassign(q.key, pi, 'answer'); },
            { small: true, ariaLabel: partTitle + '指定作答格', focus: 'a-' + q.key + '-' + pi }),
          isGroup ? button('刪除小題', function () { removePart(q.key, pi); }, { small: true, ariaLabel: partTitle + '刪除小題' }) : null));
    }));

    var index = currentIndex();
    return h('div', { className: 'subcard q-card', 'aria-label': title },
      h('div', { className: 'question-row' },
        h('label', { className: 'label-field' }, h('span', { text: '第' }), labelInput, h('span', { text: '題' })),
        h('span', { className: 'text-sm', text: isGroup ? '題組' : '單題' }),
        button('改為' + (isGroup ? '單題' : '題組'), function () { setKind(q.key, isGroup ? 'SINGLE' : 'GROUP'); },
          { small: true, ariaLabel: title + '改為' + (isGroup ? '單題' : '題組'), focus: 'kind-' + q.key })),
      h('div', { className: 'question-row' },
        button('上移', function () { move(q.key, -1); }, { small: true, disabled: index === 0, ariaLabel: title + '上移', focus: 'up-' + q.key }),
        button('下移', function () { move(q.key, 1); }, { small: true, disabled: index === doc.questions.length - 1, ariaLabel: title + '下移', focus: 'down-' + q.key }),
        button('刪除', function () { removeQuestion(q.key); }, { small: true, variant: 'btn--danger', ariaLabel: title + '刪除' })),
      stem,
      parts,
      isGroup ? button('新增小題', function () { addPart(q.key); }, { variant: 'btn--secondary', small: true, ariaLabel: title + '新增小題', focus: 'addpart-' + q.key }) : null,
      issueList(issues, 'issue'),
      issueList(warnings, 'warning'));
  }

  function renderPanel() {
    var current = currentKey();
    var index = currentIndex();
    var total = doc.questions.length;
    var selectedOwner = selected ? ownerOf(selected) : null;
    // 沒有題目時已顯示空狀態訊息，不再重複列出「尚未標註任何題目」
    var general = validation.issues.filter(function (i) { return !i.questionKey && i.code !== 'NO_QUESTIONS'; });

    var header = h('div', { className: 'question-row question-row--between' },
      h('h4', { className: 'subcard__title', id: 'annotation-heading', text: '標註題目（' + total + ' 題）' }),
      h('div', { className: 'question-row' },
        button('新增題目', addQuestion, { variant: 'btn--primary', disabled: total >= data.maxQuestions, focus: 'add' }),
        total > 0 ? button('清除所有標註重新開始', function () {
          if (window.confirm('確定要清除所有標註、從頭開始嗎？（試算表上的舊標註會在下次確認匯入時被取代）')) clearAll();
        }) : null));

    var step = h('div', { className: 'step' },
      h('p', { className: 'step__text', 'aria-live': 'polite', 'data-annotation-step': '', text: stepText() || '點選格子可查看內容與目前的角色' }),
      target ? button('取消', cancelStep, { small: true, focus: 'cancel' }) : null);

    var selectedInfo = null;
    if (selected) {
      var text = cellAt(selected).text;
      selectedInfo = h('p', {
        className: 'selected-cell text-sm break-all',
        text: '選取格 ' + selected + '：' + (text || '（空白）') + ' — ' + (selectedOwner ? selectedOwner.title + '的' + ROLE_TEXT[selectedOwner.role] : '未標註'),
      });
    }
    var goOwner = null;
    if (selectedOwner && !target && selectedOwner.key !== current) {
      goOwner = button('前往' + selectedOwner.questionTitle, function () { goTo(selectedOwner.key); },
        { variant: 'btn--secondary', focus: 'go-owner' });
    }

    var body;
    if (!total) {
      body = h('p', { text: '尚未標註任何題目，請按「新增題目」開始' });
    } else {
      body = renderCard(doc.questions[index], index); // 006 FR-014：一次只顯示目前這一題
    }

    var toggle = null;
    var collapsedBar = null;
    if (NARROW && NARROW.matches) {
      toggle = button(panelOpen ? '收合' : '展開標註面板', function () { panelOpen = !panelOpen; render(); },
        { small: true, focus: 'toggle' });
      if (!panelOpen) {
        var previewLink = h('a', { className: 'btn btn--primary btn--sm', href: data.previewUrl, text: '預覽匯入' });
        previewLink.addEventListener('click', goPreview);
        collapsedBar = h('div', { className: 'panel-bar' },
          h('p', { className: 'step__text text-sm', 'aria-live': 'polite', text: stepText() || ('第 ' + (index + 1) + ' 題／共 ' + total + ' 題') }),
          h('div', { className: 'question-row' }, toggle, previewLink, target ? button('取消', cancelStep, { small: true }) : null));
      }
    }

    panelArea.toggleAttribute('data-collapsed', !!collapsedBar);
    if (collapsedBar) return [collapsedBar];
    return [
      toggle ? h('div', { className: 'panel-bar panel-bar--open' }, toggle) : null,
      header,
      renderOverview(current),
      renderPager(index),
      step,
      message ? errorBox({ message: message }) : null,
      selectedInfo,
      goOwner,
      issueList(general, 'issue'),
      body,
    ];
  }

  var saveStatusEl = document.querySelector('[data-save-status]');
  var saveErrorEl = document.querySelector('[data-save-error]');
  var SAVE_TEXT = { saved: '已自動儲存', pending: '尚未儲存的變更…', saving: '儲存中…', error: '儲存失敗', conflict: '儲存失敗', expired: '儲存失敗', auth: '儲存失敗' };

  function renderSaveStatus() {
    if (saveStatusEl) saveStatusEl.textContent = SAVE_TEXT[saveState];
    if (!saveErrorEl) return;
    saveErrorEl.textContent = '';
    if (!saveError || saveState === 'saved' || saveState === 'pending' || saveState === 'saving') return;
    var box = errorBox(saveError);
    if (saveState === 'conflict') {
      box.appendChild(button('重新載入', function () { window.location.reload(); }, { small: true }));
    } else if (saveState === 'error') {
      box.appendChild(button('重試', function () { dirty = true; flush(); }, { small: true }));
    }
    saveErrorEl.appendChild(box);
  }

  // ---------------------------------------------------------------- 繪製
  var lastTargetActive = false;
  function render() {
    // 窄螢幕：開始點選格子的步驟時自動收合面板、步驟完成後展開（SpecKit 人工驗證時發現的遮擋問題）
    var targetActive = !!target;
    if (NARROW && NARROW.matches && targetActive !== lastTargetActive) panelOpen = !targetActive;
    lastTargetActive = targetActive;

    var active = document.activeElement;
    var focusKey = active && active.getAttribute ? active.getAttribute('data-focus') : null;
    var selection = focusKey && active.selectionStart !== undefined ? [active.selectionStart, active.selectionEnd] : null;

    renderMarks();
    panelArea.textContent = '';
    renderPanel().forEach(function (el) { if (el) panelArea.appendChild(el); });
    renderSaveStatus();

    if (focusKey) {
      var next = panelArea.querySelector('[data-focus="' + focusKey + '"]');
      if (next && !next.disabled) {
        next.focus();
        if (selection && next.setSelectionRange) next.setSelectionRange(selection[0], selection[1]);
      }
    }
  }

  if (NARROW && NARROW.addEventListener) NARROW.addEventListener('change', function () { panelOpen = true; render(); });

  buildGrid();
  render();
})();
