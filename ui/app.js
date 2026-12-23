/* Интерфейс. Все расчёты делает Python; здесь только показ и действия пользователя. */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var S = { mode: 'universal', ufmt: 'auto', uview: 'table', itab: 'details', report: null, files: {}, ufiles: [], history: [], settings: {}, filter: 'all', reason: 'all', picked: {}, query: '', selected: null, activeSrcKey: '', busy: false, dropped: 0, poll: null, timer: null, startedAt: 0,
    edit: { queueOpen: true, qfilter: 'all', issueId: null, leftDocId: '', rightDocId: '', leftSheet: '', rightSheet: '', leftPage: 1, rightPage: 1, leftQuote: '', rightQuote: '', leftData: null, rightData: null, leftReq: 0, rightReq: 0, loading: { left: false, right: false }, editingCell: null, changelogOpen: false, roles: {}, pdfModes: {}, pdfZoom: { left: 100, right: 100 }, docZoom: { left: 100, right: 100 }, splitPct: 50 } };
  // почему позиция ушла на ручную проверку (то же, что считает программа в engine.reason)
  var REASON = { nodata: 'Нет данных в одном из документов', pairing: 'Сопоставление не очевидно', unread: 'Количество не прочитано или не сравнить',
    doc: 'Файлы и листы', agent: 'Заключение агента', other: 'Требует решения специалиста' };
  // строки отчёта не о позициях: что именно подтверждает человек
  var ACK = {
    doc: { button: 'Файлы выбраны верно', title: 'Файлы выбраны верно?', quick: ['Это один объект, названия записаны по-разному', 'Смета составлена по этой редакции проекта'] },
    sheet: { button: 'Лист не нужен для сверки', title: 'Лист не нужен для сверки?', quick: ['Это старый вариант сметы', 'Лист справочный, в объём не входит'] },
    page: { button: 'На странице нет позиций', title: 'На этой странице нет позиций спецификации?', note: 'После подтверждения позиции, которых нет в спецификации, будут показаны как расхождения. Сначала откройте страницу и убедитесь, что таблицы позиций на ней нет.', quick: ['Это чертёж или схема', 'Это титульный или служебный лист'] },
    column: { button: 'Столбец не нужен для сверки', title: 'Этот столбец не нужен для сверки?', quick: ['Справочный столбец'] }
  };
  var LABEL = { diff: 'Расхождение', manual: 'Проверить вручную', match: 'Совпадает', info: 'Справочно' };
  var ICON = { diff: '≠', manual: '?', match: '✓', info: 'i' };

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmtMd(v) {
    return esc(v).replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  }
  function toast(text, isError) {
    var t = $('toast');
    // всплывающее сообщение должно быть видно и поверх открытого окна
    (document.querySelector('dialog[open]') || document.body).appendChild(t);
    t.textContent = text; t.className = 'show' + (isError ? ' error' : '');
    clearTimeout(t.timer); t.timer = setTimeout(function () { t.className = ''; }, isError ? 8000 : 4000);
  }
  function api(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    return window.pywebview.api[name].apply(null, args).then(function (r) {
      if (!r.ok) throw new Error(r.error);
      return r.data;
    });
  }
  function fail(error) { toast(error.message || String(error), true); }
  function withBtnBusy(btn, busyText, fn) {
    if (!btn) return fn();
    if (btn.dataset.busy === '1') return;
    var origHtml = btn.innerHTML;
    btn.dataset.busy = '1';
    btn.disabled = true;
    if (busyText) btn.innerHTML = '<span class="spin" aria-hidden="true"></span> ' + esc(busyText);
    var reset = function () {
      btn.dataset.busy = '';
      btn.innerHTML = origHtml;
      btn.disabled = false;
    };
    try {
      var p = fn();
      if (p && typeof p.then === 'function') {
        return p.then(function (v) { reset(); return v; }, function (e) { reset(); throw e; });
      }
      reset();
      return p;
    } catch (e) {
      reset();
      throw e;
    }
  }
  function tag(status) { return '<span class="tag tag-' + status + '"><i aria-hidden="true">' + ICON[status] + '</i>' + LABEL[status] + '</span>'; }
  function screen(name) { document.body.dataset.screen = name; }

  /* ---------- выбор файлов и ход проверки ---------- */
  function drawFiles() {
    if ($('key-warn')) {
      $('key-warn').hidden = !(S.settings.provider === 'gigachat' && !S.settings.gigachat_key_configured);
    }
    drawUniversalFiles();
  }
  function setStartMode() {
    S.mode = 'universal';
    if ($('mode-universal')) $('mode-universal').hidden = false;
    drawUniversalFiles();
  }
  function extBadge(name) {
    var m = String(name || '').toLowerCase().match(/\.([a-z0-9]+)$/);
    var ext = m ? m[1] : '';
    var cls = ext === 'xlsx' || ext === 'xlsm' || ext === 'xls' ? 'ext-xlsx' : ext === 'pdf' ? 'ext-pdf' : ext === 'docx' ? 'ext-docx' : 'ext-other';
    return '<span class="ext-badge ' + cls + '">' + esc((ext || 'FILE').toUpperCase()) + '</span>';
  }
  function renderSourceBody(v) {
    if (v.type === 'missing') return '<p>Файл переместили. Прежнее место: ' + esc(v.path) + '</p><button type="button" class="btn btn-main" data-relocate="' + esc(v.kind || '') + '">Указать новое место файла</button>';
    if (v.type === 'docx') {
      return '<div class="docx-doc">' + (v.blocks || []).map(function (b) {
        return '<div class="docx-para' + (b.hit ? ' hit' : '') + '"><small class="muted">[' + esc(b.location) + ']</small> ' + esc(b.text) + '</div>';
      }).join('') + '</div>';
    }
    if (v.type === 'excel') {
      return '<div class="doc"><table><tr><th>№</th>' + v.headers.map(function (h) { return '<th>' + esc(h) + '</th>'; }).join('') + '</tr>' + v.rows.map(function (r) {
        return '<tr class="' + (r.hit ? 'hit' : '') + '"><td class="num">' + r.n + '</td>' + r.cells.map(function (c) { return '<td>' + esc(c) + '</td>'; }).join('') + '</tr>';
      }).join('') + '</table></div>';
    }
    return '<div class="doc"><img alt="Страница ' + v.page + ', нужная строка выделена жёлтым" src="' + v.image + '"></div>';
  }
  function setInspectorTab(tab) {
    var isUni = S.report && S.report.kind === 'universal';
    if (!isUni && tab === 'source') tab = 'details';
    S.itab = tab || 'details';
    document.querySelectorAll('[data-itabs]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.dataset.itabs === S.itab));
    });
    if ($('context')) $('context').hidden = S.itab !== 'details';
    if ($('insp-source')) $('insp-source').hidden = S.itab !== 'source';
    if ($('chat')) $('chat').hidden = S.itab !== 'chat';
    if ($('assistant-foot')) $('assistant-foot').hidden = S.itab !== 'chat';
  }
  function renderInlineSource(container, fileId, loc) {
    if (!container) return;
    S.activeSrcKey = fileId + '|' + (loc || '');
    container.innerHTML = '<div class="muted" style="padding:12px">Загружаю фрагмент документа…</div>';
    api('universal_source', fileId, loc || '').then(function (v) {
      var sub = v.type === 'docx' ? 'Word · ' + esc(v.location || '') : v.type === 'excel' ? 'Лист «' + esc(v.sheet) + '»' : 'Страница ' + v.page + ' из ' + v.pages;
      container.innerHTML = '<div class="pane-head"><div style="display:flex;align-items:center;gap:8px;min-width:0">' + extBadge(v.file) +
        '<div style="min-width:0"><strong style="display:block;font-size:0.88rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(v.file || v.place) + '</strong>' +
        '<small class="muted">' + sub + '</small></div></div>' +
        '<button type="button" class="btn btn-ghost" style="min-height:28px;padding:2px 8px;font-size:0.8rem" data-usource-modal="' + esc(fileId) + '" data-uloc="' + esc(loc || '') + '">Крупнее</button></div>' +
        '<div class="u-source-body">' + (v.changed ? '<p class="notice" style="margin-bottom:8px">Файл изменился после проверки.</p>' : '') + renderSourceBody(v) + '</div>';
      var hit = container.querySelector('.hit');
      if (hit && hit.scrollIntoView) hit.scrollIntoView({ block: 'center' });
    }).catch(function (err) {
      container.innerHTML = '<div class="notice" style="margin:12px">' + esc(err.message || String(err)) + '</div>';
    });
  }
  function drawRailHistory() {
    var box = $('rail-history');
    if (!box) return;
    var curId = S.report && S.report.id;
    var list = (S.history || []).slice(0, 8);
    box.innerHTML = list.map(function (h) {
      var rawDt = String(h.created || '').replace('T', ' ');
      var dt = /^\d{4}-\d{2}-\d{2}/.test(rawDt) ? rawDt.slice(5, 16) : rawDt.slice(0, 16);
      return '<button type="button" class="rail-hist-item' + (h.id === curId ? ' current' : '') + '" data-open="' + esc(h.id) + '" title="' + esc(h.object) + ' (ПКМ — удалить)">' +
        '<strong>' + esc(h.object) + '</strong><small>' + esc(dt) + (h.kind === 'universal' ? ' · ИИ' : ' · ЭОМ') + '</small></button>';
    }).join('') || '<div class="rail-hist-empty">Пока нет проверок</div>';
  }
  function refreshRailHistory() {
    api('history').then(function (list) { S.history = list || []; drawRailHistory(); }).catch(function () {});
  }
  function drawUniversalFiles() {
    var box = $('u-files');
    if (!box) return;
    box.innerHTML = S.ufiles.map(function (f) {
      return '<div class="u-file-row" title="' + esc(f.path) + '">' + extBadge(f.name) +
        '<span class="u-file-name">' + esc(f.name) + '</span>' +
        '<button type="button" class="u-file-rm" data-uremove="' + esc(f.path) + '" aria-label="Убрать файл">×</button></div>';
    }).join('');
    $('start-file-list').hidden = !S.ufiles.length;
    $('u-clear-btn').hidden = !S.ufiles.length;
    var taskText = ($('u-task') ? $('u-task').value : '').trim();
    $('u-start-btn').disabled = !(S.ufiles.length && taskText);
    $('u-hint').textContent = !S.ufiles.length ? 'Добавьте хотя бы один файл.' : !taskText ? 'Напишите, что нужно проверить.' : 'Файлов: ' + S.ufiles.length + '. Готово к запуску.';
    var uPrivacy = S.settings.provider === 'local'
      ? 'Локальная модель: ' + (S.settings.local_model || '(не указана)') + '.'
      : 'GigaChat API · модель GigaChat-3-Ultra (авто). Расчёты выполняются локально в Python-песочнице.';
    $('u-privacy').textContent = uPrivacy;
  }
  function fmtElapsed(sec) {
    var m = Math.floor(sec / 60), s = sec % 60;
    return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
  }
  function stopProgressTimers() {
    clearInterval(S.poll); S.poll = null;
    clearInterval(S.timer); S.timer = null;
  }
  function watch() {
    screen('progress');
    stopProgressTimers();
    S.startedAt = Date.now();
    if ($('progress-timer')) $('progress-timer').textContent = '00:00';
    if ($('progress-pct')) $('progress-pct').textContent = '2%';
    if ($('bar')) $('bar').style.width = '2%';
    if ($('cancel-btn')) $('cancel-btn').disabled = false;
    S.timer = setInterval(function () {
      if ($('progress-timer')) $('progress-timer').textContent = fmtElapsed(Math.max(0, Math.floor((Date.now() - S.startedAt) / 1000)));
    }, 1000);
    S.poll = setInterval(function () {
      api('progress').then(function (p) {
        $('stage').textContent = p.stage || 'Проверяю документы';
        var pct = Math.max(0, Math.min(100, Number(p.percent) || 0));
        $('bar').style.width = pct + '%';
        if ($('progress-pct')) $('progress-pct').textContent = pct + '%';
        if (p.running) return;
        stopProgressTimers();
        if (p.error) { screen(S.report ? 'report' : 'start'); toast(p.error, true); return; }
        api('report').then(function (r) { S.selected = null; S.filter = 'all'; show(r); refreshRailHistory(); toast('Проверка закончена.'); }).catch(fail);
      }).catch(function (e) { stopProgressTimers(); screen('start'); fail(e); });
    }, 700);
  }

  /* ---------- отчёт ---------- */
  function visible() {
    var q = S.query.toLowerCase();
    return S.report.groups.filter(function (g) {
      if (S.filter !== 'all' && g.status !== S.filter) return false;
      if (S.filter === 'manual' && S.reason !== 'all' && g.reason !== S.reason) return false;
      if (!q) return true;
      var text = g.title + ' ' + g.spec.concat(g.est).map(function (u) { var i = S.report.items[u]; return i.name + ' ' + i.mark; }).join(' ');
      return text.toLowerCase().indexOf(q) > -1;
    });
  }
  // строки не о позиции: страница без таблицы, разные объекты или редакции, скрытый лист
  function service(g) { return g.category === 'page' || g.category === 'column' || g.category === 'doc' || g.category === 'sheet'; }
  function places(g) {
    if (service(g) && g.category !== 'page' && g.category !== 'column') return '<small>' + (g.category === 'doc' ? 'Оба документа целиком' : 'Эталонная смета') + '</small>';
    var out = [];
    var rows = g.est.map(function (u) { return S.report.items[u].row; });
    var pages = g.spec.map(function (u) { var i = S.report.items[u]; return 'стр. ' + i.page + (i.pos ? ', поз. ' + i.pos : ''); });
    out.push(rows.length ? 'Смета: строка ' + rows.join(', ') : g.category === 'page' ? '' : 'В смете нет');
    out.push(pages.length ? 'Спецификация: ' + pages.join('; ') : g.category === 'page' ? '' : 'В спецификации нет');
    return out.filter(Boolean).map(function (t) { return '<small>' + esc(t) + '</small>'; }).join('');
  }
  function show(report) {
    S.report = report;
    screen('report');
    document.body.dataset.reportKind = report.kind || 'eom';
    $('object').textContent = report.object;
    if ($('rail-report-nav')) $('rail-report-nav').hidden = false;
    drawRailHistory();
    if (report.kind === 'universal') return showUniversal(report);
    document.querySelectorAll('[data-uview]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.dataset.uview === (S.uview === 'edit' ? 'edit' : 'table')));
    });
    updateEditTopbar(report);
    if (S.uview === 'edit') {
      $('banner').hidden = true;
      $('work').hidden = true;
      $('u-chat-view').hidden = true;
      $('u-memo-view').hidden = true;
      $('u-edit-view').hidden = false;
      openEditView(report);
      return;
    }
    $('banner').hidden = false;
    $('u-edit-view').hidden = true;
    $('work').hidden = false;
    $('u-chat-view').hidden = true;
    $('u-memo-view').hidden = true;
    $('tabs').hidden = false;
    $('find').hidden = false;
    $('panel-btn').hidden = false;
    $('sheet-head').innerHTML = '<tr><th>Наименование</th><th>По смете</th><th>По спецификации</th><th>Разница<small>смета → проект</small></th><th>Результат</th></tr>';
    $('estimate-btn').hidden = false;
    document.querySelector('.assistant-foot .chips').hidden = false;
    if (!report.groups.some(function (g) { return g.id === S.selected; })) S.selected = null;
    var c = report.counts, agent = report.agent;
    if ($('rail-count')) $('rail-count').textContent = String(c.all || 0);
    var pill = $('top-status-pill');
    if (pill) {
      pill.hidden = false;
      pill.textContent = report.agreed ? 'Расхождений нет' : 'Расхождений: ' + (c.diff || 0) + ' · Проверить: ' + (c.manual || 0);
    }
    $('banner').className = 'banner' + (agent.state === 'ok' ? '' : ' bad');
    var missing = Object.keys(report.files).filter(function (k) { return !report.files[k].exists; });
    $('banner').innerHTML = '<span><span class="mode-badge eom">Точная сверка ЭОМ</span><b>' + (report.agreed ? 'Расхождений нет, смету можно скачать. ' : 'Есть замечания. ') + '</b>' + esc(agent.message) +
      (agent.state === 'ok' ? '' : ' Пока агент не проверил пару, она не считается совпавшей.') + '</span><span class="row">' +
      missing.map(function (k) { return '<button type="button" class="btn" data-relocate="' + k + '">Указать, где теперь ' + (k === 'est' ? 'смета' : 'спецификация') + '</button>'; }).join('') +
      (report.reading ? '<button type="button" class="btn' + (report.reading.attention ? ' btn-warn' : '') + '" data-act="reading">' + (report.reading.attention ? 'Часть документов не прочитана: подробности' : 'Как прочитаны документы') + '</button>' : '') +
      (agent.state === 'ok' ? '' : '<button type="button" class="btn btn-main" data-act="retry">Повторить проверку агентом</button>') + '</span>';
    $('estimate-btn').disabled = !report.agreed;
    $('estimate-btn').title = report.agreed ? '' : 'Доступно, когда нет расхождений и неразобранных позиций';
    $('tabs').innerHTML = [['all', 'Все'], ['diff', 'Расхождения'], ['manual', 'Проверить вручную'], ['match', 'Совпадает']].map(function (f) {
      return '<button type="button" class="btn" data-filter="' + f[0] + '" aria-pressed="' + (S.filter === f[0]) + '">' + f[1] + ': ' + c[f[0]] + '</button>';
    }).join('');
    S.picked = {};
    setInspectorTab(S.itab === 'chat' ? 'chat' : 'details');
    drawReasons(); drawRows(); drawContext(); drawChat();
  }
  function drawReasons() {
    var box = $('reasons'), bulk = $('bulk');
    if (S.filter !== 'manual') { S.reason = 'all'; box.hidden = true; bulk.hidden = true; return; }
    var counts = {};
    S.report.groups.forEach(function (g) { if (g.status === 'manual') counts[g.reason || 'other'] = (counts[g.reason || 'other'] || 0) + 1; });
    var keys = Object.keys(REASON).filter(function (k) { return counts[k]; });
    if (S.reason !== 'all' && !counts[S.reason]) S.reason = 'all';
    box.hidden = !keys.length;
    box.innerHTML = '<span class="muted">Причина:</span>' + [['all', 'Все']].concat(keys.map(function (k) { return [k, REASON[k] + ': ' + counts[k]]; })).map(function (f) {
      return '<button type="button" class="btn chip" data-reason="' + f[0] + '" aria-pressed="' + (S.reason === f[0]) + '">' + esc(f[1]) + '</button>';
    }).join('');
    drawBulk();
  }
  function bulkMode() { return S.filter === 'manual' && S.reason === 'nodata'; }
  function bulkRows() { return visible().filter(function (g) { return g.spec.length && g.est.length; }); }
  function drawBulk() {
    var bulk = $('bulk');
    bulk.hidden = !bulkMode();
    if (bulk.hidden) return;
    var rows = bulkRows(), picked = Object.keys(S.picked).length;
    bulk.innerHTML = '<label class="pickall"><input type="checkbox" id="pick-all"' + (rows.length && picked === rows.length ? ' checked' : '') + '> Отметить все (' + rows.length + ')</label>' +
      '<button type="button" class="btn btn-main" data-act="bulk"' + (picked ? '' : ' disabled') + '>Подтвердить отмеченные: ' + picked + '</button>' +
      '<span class="muted">Это позиции, где в одном из документов нет значения характеристики. Решение и причина запишутся в отчёт по каждой позиции.</span>';
  }
  function showUniversal(report) {
    if (!S._uviewFor || S._uviewFor !== report.id) {
      S.uview = report.recommended_view || 'table';
      S._uviewFor = report.id;
    }
    document.querySelectorAll('[data-uview]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.dataset.uview === S.uview));
    });
    updateEditTopbar(report);
    var isEdit = S.uview === 'edit';
    var isTable = S.uview === 'table';
    $('banner').hidden = isEdit;
    $('work').hidden = !isTable;
    $('u-chat-view').hidden = S.uview !== 'chat';
    $('u-memo-view').hidden = S.uview !== 'memo';
    $('u-edit-view').hidden = !isEdit;
    if (isEdit) {
      openEditView(report);
      return;
    }
    $('tabs').hidden = !isTable;
    $('find').hidden = !isTable;
    $('panel-btn').hidden = !isTable;
    $('sheet-head').innerHTML = '<tr><th>Находка / Позиция</th><th>Подробности</th><th>Источники</th><th>Результат</th></tr>';
    $('estimate-btn').hidden = true;
    $('reasons').hidden = true;
    $('bulk').hidden = true;
    document.querySelector('.assistant-foot .chips').hidden = true;
    var list = report.findings || [];
    if (!list.some(function (f) { return f.id === S.selected; })) S.selected = list[0] ? list[0].id : null;
    var c = report.counts || { all: 0, diff: 0, manual: 0, match: 0, info: 0 };
    var v = report.verification_stats || {};
    if ($('rail-count')) $('rail-count').textContent = String(c.all || list.length || 0);
    var pill = $('top-status-pill');
    if (pill) {
      pill.hidden = false;
      pill.textContent = (v.verified || 0) + '/' + (v.total || list.length) + ' ссылок подтверждены';
    }
    var traceHtml = (report.trace || []).map(function (t) {
      return '<div>Шаг ' + esc(t.step) + ': <b>' + esc(t.action) + '</b> (' + esc(t.sec) + ' с) — ' + (t.ok ? 'OK' : 'Ошибка: ' + esc(t.error || t.detail || '')) +
        (t.code ? '<pre>' + esc(t.code) + '</pre>' : '') + '</div>';
    }).join('');
    var missed = (report.coverage && report.coverage.uncovered) || [];
    var coverageHtml = missed.map(function (part) {
      var label = { table: part.reason || 'строки', text: 'символы текста', graphic: 'схема или изображение не проверены',
        unreadable: 'нет извлекаемого содержимого', llm_batch: part.reason || 'сбой пакетного запроса ИИ' }[part.kind] || (part.reason || '');
      return '<li>' + esc(part.name + ' · ' + part.location + (label ? ' · ' + label : '') +
        (part.start == null ? '' : ' ' + part.start + '–' + part.end)) + '</li>';
    }).join('');
    var passports = report.reading_passport || (report.coverage && report.coverage.passports) || [];
    var passportHtml = passports.map(function (p) {
      return '<li>' + esc(p.human_note || (p.name)) + '</li>';
    }).join('');
    $('banner').className = 'banner';
    $('banner').innerHTML = '<div style="width:100%"><div><span class="mode-badge universal">ИИ-анализ</span><b>' + esc(report.summary || 'Анализ завершён.') + '</b></div>' +
      '<p class="muted" style="margin:4px 0 0;font-size:0.83rem">' + esc(report.agent && report.agent.message || '') +
      ' · Подтверждено ссылок кодом: ' + esc(v.verified || 0) + ' из ' + esc(v.total || list.length) + '.</p>' +
      (coverageHtml ? '<details open class="trace-box"><summary>Непроверенные части (' + missed.length +
        ')</summary><ul>' + coverageHtml + '</ul></details>' : '') +
      (passportHtml ? '<details class="trace-box"><summary>Как прочитаны документы</summary><ul>' + passportHtml + '</ul></details>' : '') +
      (traceHtml ? '<details class="trace-box"><summary>Как программа это посчитала (' + (report.trace || []).length + ' шагов)</summary>' + traceHtml + '</details>' : '') + '</div>';
    $('tabs').innerHTML = [['all', 'Все'], ['diff', 'Расхождения'], ['manual', 'Проверить'], ['match', 'Совпадает'], ['info', 'Справочно']].map(function (f) {
      return '<button type="button" class="btn" data-filter="' + f[0] + '" aria-pressed="' + (S.filter === f[0]) + '">' + f[1] + ': ' + (c[f[0]] || 0) + '</button>';
    }).join('');
    if (S.uview === 'chat') drawUniversalChatView(report);
    else if (S.uview === 'memo') drawUniversalMemoView(report);
    else { setInspectorTab(S.itab || 'details'); drawRows(); drawContext(); drawChat(); }
  }
  function uSourceButtons(findings, fileNames) {
    var seen = {}, btns = [];
    (findings || []).forEach(function (f) {
      (f.evidence || []).forEach(function (e) {
        var key = e.file_id + '|' + e.location;
        if (seen[key]) return;
        seen[key] = true;
        btns.push('<button type="button" class="cite-btn' + (S.activeSrcKey === key ? ' active' : '') + '" data-usource="' + esc(e.file_id) + '" data-uloc="' + esc(e.location) + '">' +
          esc((fileNames[e.file_id] || e.file_id) + ' · ' + e.location) + '</button>');
      });
    });
    return btns.slice(0, 12).join('');
  }
  function firstEvidence(findings) {
    for (var i = 0; i < (findings || []).length; i++) {
      var ev = findings[i].evidence || [];
      if (ev.length) return ev[0];
    }
    return null;
  }
  function drawUniversalChatView(report) {
    var fileNames = {};
    (report.universal_files || []).forEach(function (x) { fileNames[x.id] = x.name; });
    var srcHtml = uSourceButtons(report.findings, fileNames);
    var msgs = '<div class="u-chat-bubble user"><small>Ваш запрос</small><br>' + esc(report.task || '') + '</div>' +
      '<div class="u-chat-bubble ai"><small class="muted">ИИ-аналитик</small><br>' + fmtMd(report.answer_text || report.summary || '') +
      (srcHtml ? '<div class="u-chat-sources">' + srcHtml + '</div>' : '') + '</div>';
    (report.chat || []).forEach(function (m) {
      msgs += '<div class="u-chat-bubble ' + (m.role === 'user' ? 'user' : 'ai') + '"><small class="' + (m.role === 'user' ? '' : 'muted') + '">' +
        (m.role === 'user' ? 'Вы' : 'ИИ-аналитик') + '</small><br>' + (m.role === 'user' ? esc(m.text) : fmtMd(m.text)) + '</div>';
    });
    var fileListHtml = (report.universal_files || []).map(function (f) {
      return '<button type="button" class="cite-btn" data-usource="' + esc(f.id) + '" data-uloc="">' + esc(f.name) + '</button>';
    }).join('');
    $('u-chat-view').innerHTML =
      '<div class="u-chat-pane">' +
        '<div class="pane-head"><strong>Диалог с документами (' + (report.universal_files || []).length + ')</strong><small class="muted">Нажмите на ссылку — документ откроется справа</small></div>' +
        '<div class="u-chat-stream" id="u-chat-stream">' + msgs + '</div>' +
        '<form id="u-ask-form" class="u-chat-form"><input id="u-ask-input" type="text" placeholder="Задайте уточняющий вопрос по документам…" maxlength="2000" autocomplete="off"><button class="btn btn-main">Отправить</button></form>' +
      '</div>' +
      '<div class="u-source-pane" id="u-chat-source">' +
        '<div class="pane-head"><strong>Документ-источник</strong></div>' +
        '<div class="u-source-body"><p class="muted" style="margin-bottom:10px">Выберите цитату в ответе слева или откройте любой загруженный файл:</p><div class="u-chat-sources">' + fileListHtml + '</div></div>' +
      '</div>';
    var ev0 = firstEvidence(report.findings);
    if (ev0) renderInlineSource($('u-chat-source'), ev0.file_id, ev0.location);
  }
  function drawUniversalMemoView(report) {
    var fileNames = {};
    (report.universal_files || []).forEach(function (x) { fileNames[x.id] = x.name; });
    var c = report.counts || {};
    var kpis = (report.kpi && report.kpi.length) ? report.kpi : [
      { label: 'Расхождения', value: String(c.diff || 0) },
      { label: 'Проверить', value: String(c.manual || 0) },
      { label: 'Совпадает', value: String(c.match || 0) },
      { label: 'Справочно', value: String(c.info || 0) }
    ];
    var kpiHtml = '<div class="card start-card"><h3>Ключевые показатели</h3><div class="kpi-grid">' + kpis.map(function (k) {
      return '<div class="kpi-card"><small>' + esc(k.label) + '</small><strong>' + esc(k.value) + '</strong></div>';
    }).join('') + '</div></div>';
    var filesCard = '<div class="card start-card"><h3>Проверенные файлы (' + (report.universal_files || []).length + ')</h3><div class="u-file-table">' +
      (report.universal_files || []).map(function (f) {
        return '<div class="u-file-row">' + extBadge(f.name) + '<span class="u-file-name" title="' + esc(f.name) + '">' + esc(f.name) + '</span></div>';
      }).join('') + '</div></div>';
    var listHtml = (report.findings || []).map(function (f) {
      var btns = (f.evidence || []).map(function (e) {
        return '<button type="button" class="cite-btn" data-usource-modal="' + esc(e.file_id) + '" data-uloc="' + esc(e.location) + '">' +
          esc((fileNames[e.file_id] || e.file_id) + ' · ' + e.location) + '</button>';
      }).join('');
      return '<div class="memo-finding"><div class="row" style="justify-content:space-between"><b>' + esc(f.title) + '</b>' + tag(f.status || 'info') + '</div>' +
        '<p style="color:#2a3d34;font-size:0.88rem;line-height:1.5">' + esc(f.details) + '</p>' + (btns ? '<div class="u-chat-sources">' + btns + '</div>' : '') + '</div>';
    }).join('');
    var mainCard = '<article class="memo-card"><div class="row" style="justify-content:space-between"><h2 style="font-size:1.22rem">Аналитическая записка</h2><button type="button" class="btn" data-act="u-copy-memo">Скопировать текст</button></div>' +
      '<div class="memo-text">' + fmtMd(report.answer_text || report.summary || '') + '</div>' +
      (listHtml ? '<h3 style="margin-top:6px">Детализация и источники</h3>' + listHtml : '') + '</article>';
    $('u-memo-view').innerHTML = '<div class="u-memo-grid">' + mainCard + '<aside class="memo-side">' + kpiHtml + filesCard + '</aside></div>';
  }
  function drawRows() {
    if (S.report && S.report.kind === 'universal') {
      var q = S.query.toLowerCase();
      var fileNames = {};
      (S.report.universal_files || []).forEach(function (f) { fileNames[f.id] = f.name; });
      var statusRank = { diff: 0, manual: 1, info: 2, match: 3 };
      var list = (S.report.findings || []).filter(function (f) {
        if (S.filter !== 'all' && f.status !== S.filter) return false;
        if (!q) return true;
        return ((f.title || '') + ' ' + (f.details || '')).toLowerCase().indexOf(q) > -1;
      }).slice().sort(function (a, b) {
        var ra = statusRank[a.status] != null ? statusRank[a.status] : 1;
        var rb = statusRank[b.status] != null ? statusRank[b.status] : 1;
        return ra - rb;
      });
      $('rows').innerHTML = list.map(function (f) {
        var evs = (f.evidence || []).map(function (e) {
          return '<small>' + esc((fileNames[e.file_id] || e.file_id) + ' (' + e.location + ')') + '</small>';
        }).join('') || '<small class="muted">нет ссылок</small>';
        return '<tr tabindex="0" data-row="' + esc(f.id) + '" aria-selected="' + (f.id === S.selected) + '">' +
          '<td class="name"><b>' + esc(f.title) + '</b></td>' +
          '<td>' + esc((f.details || '').slice(0, 180)) + ((f.details || '').length > 180 ? '…' : '') + '</td>' +
          '<td>' + evs + '</td>' +
          '<td>' + tag(f.status || 'manual') + '<small>' + ((f.verified || ((f.evidence || []).length > 0 && (f.evidence || []).every(function (e) { return e.verified; }))) ? 'ссылки подтверждены' : 'проверьте источник') + '</small></td></tr>';
      }).join('') || '<tr><td colspan="4" class="empty">Ничего не найдено.</td></tr>';
      return;
    }
    var list = visible();
    $('rows').innerHTML = list.map(function (g) {
      var pick = bulkMode() && g.spec.length && g.est.length ? '<label class="pickrow"><input type="checkbox" data-pickrow="' + esc(g.id) + '" aria-label="Отметить позицию"' + (S.picked[g.id] ? ' checked' : '') + '></label>' : '';
      return '<tr tabindex="0" data-row="' + esc(g.id) + '" aria-selected="' + (g.id === S.selected) + '"><td class="name">' + pick + '<b>' + esc(g.title) + '</b>' + places(g) + '</td>' +
        '<td class="num">' + esc(g.qty_est || '—') + (g.qty_note ? '<small>' + esc(g.qty_note) + '</small>' : '') + '</td>' +
        '<td class="num">' + esc(g.qty_spec || '—') + '</td><td class="delta">' + esc(g.short) + '</td><td>' + tag(g.status) +
        (g.status === 'manual' && g.reason ? '<small>' + esc(REASON[g.reason] || '') + '</small>' : '') +
        (g.origin === 'user' ? '<span class="by-user">решено вами</span>' : '') + '</td></tr>';
    }).join('') || '<tr><td colspan="5" class="empty">Ничего не найдено. Измените поиск или выберите «Все».</td></tr>';
  }
  function group() { return S.report && S.report.groups.filter(function (g) { return g.id === S.selected; })[0]; }
  function side(g, k) {
    var qty = k === 'est' ? g.qty_est : g.qty_spec;
    var items = g[k].map(function (u) { return S.report.items[u]; });
    return '<div class="' + (items.length ? '' : 'none') + '"><b>' + (k === 'est' ? 'По смете' : 'По спецификации') + '</b><strong>' + esc(items.length ? qty : 'нет') + '</strong>' +
      (k === 'est' && g.qty_note ? '<small>' + esc(g.qty_note) + '</small>' : '') +
      '<div class="src">' + items.map(function (i) {
        return '<button type="button" class="btn" data-source="' + esc(i.uid) + '">' + (k === 'est' ? 'Открыть строку ' + i.row : 'Открыть стр. ' + i.page + (i.pos ? ', поз. ' + esc(i.pos) : '')) + '</button>' +
          '<small>' + esc((i.mark ? i.mark + '. ' : '') + i.name) + ' (' + esc(i.raw) + ')' + (i.formula ? '<br>' + esc(i.formula) : '') + '</small>';
      }).join('') + '</div></div>';
  }
  function actions(g) {
    var out = '';
    g.spec.forEach(function (u) {
      var i = S.report.items[u];
      if (i.unreadable) out += '<form class="box" data-qty="' + esc(u) + '"><label class="field">Количество по спецификации, ' + esc(i.unit) + ' (посмотрите на странице ' + i.page + ')<input type="number" min="0" step="any" required></label><button class="btn btn-main">Сохранить количество</button></form>';
    });
    if (g.proposal) out += '<div class="box"><b>Предлагаемая пара</b>' + pairList(g.proposal.spec, g.proposal.est) + '<p>' + esc(g.proposal.reason) + '</p><button type="button" class="btn btn-main" data-act="accept">Связать эти позиции</button></div>';
    var both = g.spec.length && g.est.length, buttons = '';
    if (!service(g)) {
      if (both && g.status !== 'match') buttons += '<button type="button" class="btn btn-main" data-decide="confirm">Всё верно, совпадает</button>';
      if (g.status !== 'diff') buttons += '<button type="button" class="btn" data-decide="reject">Это расхождение</button>';
      buttons += '<button type="button" class="btn" data-act="link">' + (both ? 'Выбрать другую позицию' : 'Подобрать пару вручную') + '</button>';
      if (both) buttons += '<button type="button" class="btn" data-decide="split">Это разные изделия</button>';
    }
    if (service(g) && !g.decision) {
      buttons += '<button type="button" class="btn btn-main" data-act="ack">' + ACK[g.category].button + '</button>';
    }
    if (g.category === 'sheet') buttons += '<button type="button" class="btn" data-openfile="est">Открыть смету</button>';
    if (g.decision) buttons += '<button type="button" class="btn" data-undo="' + esc(g.decision) + '">Отменить моё решение</button>';
    var byHand = g.spec.some(function (u) { return S.report.items[u].raw === 'вписано вручную'; });
    if (byHand && !g.decision) buttons += '<span class="muted">Количество вписано вручную.</span>';
    return out + '<div class="row">' + buttons + '</div>';
  }
  function pairList(spec, est) {
    return '<ul class="facts">' + spec.concat(est).map(function (u) { var i = S.report.items[u]; return i ? '<li><small>' + esc(i.place) + '</small><br>' + esc((i.mark ? i.mark + '. ' : '') + i.name) + ' — ' + esc(i.qty) + '</li>' : ''; }).join('') + '</ul>';
  }
  function readingDialog() {
    var r = S.report && S.report.reading;
    if (!r) return;
    var part = function (p) {
      return '<div><h3>' + esc(p.title) + '</h3><table class="attrs">' + p.rows.map(function (x) { return '<tr><th>' + esc(x[0]) + '</th><td>' + esc(x[1]) + '</td></tr>'; }).join('') + '</table>' +
        (p.notes.length ? '<ul class="facts">' + p.notes.map(function (n) { return '<li class="check">' + esc(n) + '</li>'; }).join('') + '</ul>' : '') + '</div>';
    };
    openDialog($('reading'), '<div class="stack"><div class="row" style="justify-content:space-between"><h2>Как программа прочитала документы</h2><button type="button" class="btn" data-close>Закрыть</button></div>' +
      '<p>' + esc(r.summary) + '</p>' + (r.attention ? '<p class="notice">Часть страниц или листов не прочитана. Эти места попали в «Проверить вручную».</p>' : '') +
      '<div class="reading-grid">' + part(r.est) + part(r.spec) + '</div>' +
      '<p class="muted">Сверьте подписи столбцов с вашими файлами. Если столбец определён неверно, результаты по нему нельзя использовать.</p></div>');
  }
  function setup() {
    var curScope = (S.settings && S.settings.gigachat_scope) || 'GIGACHAT_API_PERS';
    var hasKey = !!(S.settings && S.settings.gigachat_key_configured);
    openDialog($('setup'), '<div class="stack">' +
      '<h2>Подключение GigaChat (пошагово за 2 минуты)</h2>' +
      '<p class="muted" style="margin:0">Для работы ИИ-анализа нужен <b>Ключ авторизации (Authorization Key)</b> от Сбера. ' +
      'Модель <b>GigaChat-3-Ultra</b> выбирается автоматически — ничего дополнительно настраивать не нужно.</p>' +
      '<ol class="guide-steps">' +
        '<li><strong>Откройте личный кабинет Сбер Developers Studio</strong> и войдите по Сбер ID (по номеру телефона или QR-коду в приложении СберБанк Онлайн).' +
          '<div class="guide-link-row"><button type="button" class="btn btn-main" data-open-url="https://developers.sber.ru/studio/workspaces">Открыть Сбер Studio в браузере ↗</button>' +
          '<span class="muted" style="font-size:0.8rem">developers.sber.ru/studio</span></div></li>' +
        '<li><strong>Создайте проект GigaChat API:</strong> нажмите «Создать проект» → выберите <b>GigaChat API</b>. ' +
          'Для личного кабинета выберите <b>«Физическое лицо»</b> (даются бесплатные токены), для организации — <b>«Юрлицо / ИП»</b>.</li>' +
        '<li><strong>Скопируйте ключ:</strong> откройте созданный проект → слева раздел <b>«Настройки API»</b> → нажмите <b>«Получить ключ»</b> (или «Сгенерировать новый ключ»). ' +
          'Нажмите кнопку копирования рядом с полем <b>Authorization Key</b> (длинная строка из букв и цифр).</li>' +
        '<li><strong>Вставьте ключ ниже и нажмите «Проверить и сохранить»:</strong> ключ сохранится на этом компьютере, повторно вводить его при каждом запуске не придётся.</li>' +
      '</ol>' +
      '<div class="setup-key-box">' +
        '<label class="field">Ключ авторизации (Authorization Key)' +
          '<div class="key-input-row">' +
            '<input id="setup-key-inp" type="password" autocomplete="off" placeholder="' + (hasKey ? 'Ключ уже сохранён (вставьте новый, чтобы заменить)' : 'Вставьте скопированный ключ сюда') + '">' +
            '<button type="button" class="btn" data-act="paste-key" data-target="setup">Вставить из буфера</button>' +
          '</div>' +
        '</label>' +
        '<label class="field">Тип доступа (как выбрали на шаге 2)' +
          '<select id="setup-scope-sel">' +
            '<option value="GIGACHAT_API_PERS"' + (curScope === 'GIGACHAT_API_PERS' ? ' selected' : '') + '>Физическое лицо (личный кабинет)</option>' +
            '<option value="GIGACHAT_API_B2B"' + (curScope === 'GIGACHAT_API_B2B' ? ' selected' : '') + '>ИП или юрлицо — платный пакет</option>' +
            '<option value="GIGACHAT_API_CORP"' + (curScope === 'GIGACHAT_API_CORP' ? ' selected' : '') + '>ИП или юрлицо — оплата по факту</option>' +
          '</select>' +
        '</label>' +
        '<div id="setup-status" class="setup-status-line" role="status">' + (hasKey ? 'Ключ уже указан. Можете нажать «Проверить и сохранить».' : '') + '</div>' +
        '<div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:8px">' +
          '<div class="row" style="gap:8px">' +
            '<button type="button" class="btn btn-main" data-act="setup-save-test" id="setup-save-btn">Проверить и сохранить</button>' +
            '<button type="button" class="btn" data-act="setup-settings">Другие настройки</button>' +
          '</div>' +
          '<div class="row" style="gap:8px">' +
            '<button type="button" class="btn btn-ghost" data-act="setup-never">Позже</button>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<details class="adv-provider"><summary>Если появилась ошибка сертификата (SSL)</summary>' +
        '<div class="adv-provider-body" style="font-size:0.84rem">' +
          '<span>На некоторых компьютерах нужно установить российские сертификаты Минцифры (или указать их PEM-файл в «Настройках ИИ»).</span>' +
          '<div><button type="button" class="btn" data-open-url="https://www.gosuslugi.ru/crt">Открыть страницу сертификатов на Госуслугах ↗</button></div>' +
        '</div>' +
      '</details>' +
    '</div>');
  }
  function drawContext() {
    if (S.report && S.report.kind === 'universal') {
      var f = (S.report.findings || []).filter(function (x) { return x.id === S.selected; })[0];
      if (!f) {
        $('context').innerHTML = '<h2>Помощник</h2><p>Выберите находку в таблице слева, чтобы увидеть подробности, цитаты и открыть исходные документы.</p>';
        return;
      }
      var fileNames = {};
      (S.report.universal_files || []).forEach(function (x) { fileNames[x.id] = x.name; });
      var evHtml = (f.evidence || []).map(function (e) {
        return '<div class="box"><button type="button" class="cite-btn" data-usource="' + esc(e.file_id) + '" data-uloc="' + esc(e.location) + '">Открыть: ' + esc(fileNames[e.file_id] || e.file_id) + ' · ' + esc(e.location) + '</button>' +
          (e.quote ? '<p style="margin:2px 0 0;font-size:0.84rem;color:#2a3d34">«' + esc(e.quote) + '»</p>' : '') +
          '<small class="muted">' + (e.verified ? 'Подтверждено кодом' : esc(e.verify_note || 'Проверьте источник')) + '</small></div>';
      }).join('') || '<p class="muted">Ссылки на источники не указаны.</p>';
      $('context').innerHTML = '<div>' + tag(f.status || 'manual') + '</div><h2>' + esc(f.title) + '</h2>' +
        '<p style="line-height:1.55">' + esc(f.details) + '</p>' +
        (f.user_note ? '<p class="notice">Пометка: ' + esc(f.user_note) + '</p>' : '') +
        '<h3>Источники (откроются во вкладке «Цитата»)</h3>' + evHtml +
        '<div class="row" style="margin-top:6px">' +
        '<button type="button" class="btn btn-main" data-udecide="match">Подтвердить</button>' +
        '<button type="button" class="btn" data-udecide="diff">Расхождение</button>' +
        '<button type="button" class="btn" data-udecide="manual">На проверку</button></div>';
      if (f.evidence && f.evidence.length && $('insp-source')) {
        renderInlineSource($('insp-source'), f.evidence[0].file_id, f.evidence[0].location);
      } else if ($('insp-source')) {
        $('insp-source').innerHTML = '<p class="muted">Для этой позиции не указаны ссылки на исходные файлы.</p>';
      }
      return;
    }
    var g = group();
    if (!g) {
      $('context').innerHTML = '<h2>Помощник</h2><p>Нажмите на строку в таблице: здесь появятся значения из обоих документов, причина замечания и кнопки решения.</p>';
      return;
    }
    var main = g.findings.filter(function (f) { return f.level !== 'info'; });
    var other = g.findings.filter(function (f) { return f.level === 'info'; });
    var facts = function (list) { return '<ul class="facts">' + list.map(function (f) { return '<li class="' + f.level + '">' + esc(f.text) + '</li>'; }).join('') + '</ul>'; };
    $('context').innerHTML = '<div>' + tag(g.status) + '</div><h2>' + esc(g.title) + '</h2>' +
      (g.category === 'page' ? '<button type="button" class="btn" data-page="' + g.page + '">Открыть страницу ' + g.page + '</button>' : service(g) ? '' : '<div class="cmp">' + side(g, 'est') + side(g, 'spec') + '</div>') +
      (main.length ? facts(main) : '<p>' + esc(g.summary) + '</p>') + actions(g) +
      (g.agent ? '<details' + (g.agent.verdict === 'check' ? ' open' : '') + '><summary>Заключение агента: ' + (g.agent.verdict === 'ok' ? 'замечаний нет' : 'стоит проверить') + '</summary><p>' + esc(g.agent.explanation) + '</p>' + (g.agent.differences.length ? '<ul>' + g.agent.differences.map(function (d) { return '<li>' + esc(d) + '</li>'; }).join('') + '</ul>' : '') + '</details>' : '') +
      (other.length ? '<details><summary>Пояснения к расчёту (' + other.length + ')</summary>' + facts(other) + '</details>' : '') +
      (g.attrs.length ? '<details><summary>Характеристики</summary><table class="attrs"><tr><th>Характеристика</th><th>Смета</th><th>Спецификация</th></tr>' + g.attrs.map(function (a) { return '<tr class="' + esc(a.state) + '"><td>' + esc(a.label) + '</td><td>' + esc(a.est) + '</td><td>' + esc(a.spec) + '</td></tr>'; }).join('') + '</table></details>' : '');
  }
  function drawChat() {
    $('chat').innerHTML = S.report.chat.map(function (m, n) {
      var extra = '';
      if (m.proposal && m.proposal.type === 'copy') extra = '<button type="button" class="btn" data-copy="' + n + '">Скопировать письмо</button>';
      else if (m.proposal) {
        var what = { link: 'Связать эти позиции', confirm: 'Считать совпадающей', reject: 'Считать расхождением' }[m.proposal.type];
        extra = '<div class="box"><b>Предлагаемое изменение: ' + what.toLowerCase() + '</b>' + pairList(m.proposal.spec, m.proposal.est) + '<button type="button" class="btn btn-main" data-apply="' + n + '">' + what + '</button><small>Отчёт изменится только после нажатия кнопки.</small></div>';
      }
      return '<div class="msg msg-' + m.role + '"><small>' + (m.role === 'user' ? 'Вы' + (m.about ? ' о позиции: ' + esc(m.about.slice(0, 70)) : '') : 'Помощник') + '</small><div class="body">' + esc(m.text) + '</div>' + extra + '</div>';
    }).join('');
  }
  function select(id) {
    S.selected = id;
    document.querySelectorAll('#rows tr').forEach(function (r) { r.setAttribute('aria-selected', String(r.dataset.row === id)); });
    drawContext();
    $('scroll').scrollTop = 0;
  }
  function panel(open) {
    $('work').classList.toggle('collapsed', !open);
    $('panel-btn').textContent = open ? 'Скрыть панель' : 'Показать панель';
    $('panel-btn').setAttribute('aria-expanded', String(open));
  }

  /* ---------- помощник ---------- */
  function waiting(question, promise) {
    if (S.busy) return;
    S.busy = true; $('send').disabled = true;
    panel(true);
    setInspectorTab('chat');
    $('chat').insertAdjacentHTML('beforeend', '<div class="msg msg-user"><small>Вы</small><div class="body">' + esc(question) + '</div></div><div class="msg"><small>Помощник</small><div class="body thinking">Думаю, это может занять до минуты…</div></div>');
    $('scroll').scrollTop = $('scroll').scrollHeight;
    var done = function () { S.busy = false; $('send').disabled = false; };
    var id = S.report.id;
    promise().then(function (r) {
      done();
      if (!S.report || S.report.id !== id || document.body.dataset.screen !== 'report') return;
      show(r);
      var replies = $('chat').querySelectorAll('.msg-user');
      if (replies.length) $('scroll').scrollTop += replies[replies.length - 1].getBoundingClientRect().top - $('scroll').getBoundingClientRect().top - 8;
    }).catch(function (e) { done(); if (S.report) drawChat(); fail(e); });
  }
  function chip(kind) {
    var g = group();
    if (kind === 'letter') return waiting('Письмо проектировщику', function () { return api('local_answer', null, 'letter'); });
    if (!g) return toast('Сначала выберите строку в таблице.');
    if (kind === 'values') return waiting('Покажи исходные значения', function () { return api('local_answer', g.id, 'values'); });
    var q = kind === 'explain' ? 'Объясни простыми словами, что не так с этой позицией и что мне проверить.'
      : 'Предложи сопоставление для этой позиции: какая строка подходит лучше всего и чем отличается.';
    waiting(q, function () { return api('ask', g.id, q); });
  }

  /* ---------- окна ---------- */
  function openDialog(d, html) { d.innerHTML = html; if (!d.open) d.showModal(); }
  function ask(title, options) {
    var d = $('prompt');
    openDialog(d, '<form><h2>' + esc(title) + '</h2>' + (options.note ? '<p>' + esc(options.note) + '</p>' : '') +
      (options.quick ? '<div class="row">' + options.quick.map(function (t) { return '<button type="button" class="btn chip" data-fill>' + esc(t) + '</button>'; }).join('') + '</div>' : '') +
      (options.input === false ? '' : '<label class="field">' + esc(options.label) + '<textarea maxlength="500"' + (options.required ? ' required' : '') + '>' + esc(options.value || '') + '</textarea></label>') +
      '<div class="row"><button class="btn btn-main">' + esc(options.ok) + '</button><button type="button" class="btn" data-close>Отмена</button></div></form>');
    d.querySelectorAll('[data-fill]').forEach(function (b) { b.onclick = function () { d.querySelector('textarea').value = b.textContent; }; });
    d.querySelector('form').onsubmit = function (e) {
      e.preventDefault();
      var t = d.querySelector('textarea');
      if (t && options.required && !t.value.trim()) return toast('Напишите причину.', true);
      d.close(); options.done(t ? t.value.trim() : '');
    };
  }
  function decide(data, message) { api('decide', data).then(function (r) { follow(r, data); toast(message || 'Решение сохранено, отчёт пересчитан.'); }).catch(fail); }
  function follow(report, data) {
    // после решения группа может получить новый номер: находим её по строкам
    var uids = (data.spec || []).concat(data.est || [], data.uid ? [data.uid] : []);
    var old = group();
    if (!uids.length && old) uids = old.spec.concat(old.est);
    var next = report.groups.filter(function (g) { return uids.some(function (u) { return g.spec.indexOf(u) > -1 || g.est.indexOf(u) > -1; }); })[0];
    S.selected = next ? next.id : null;
    show(report);
  }
  function decision(kind) {
    var g = group();
    if (!g) return;
    var data = { type: kind, group: g.id, spec: g.spec, est: g.est };
    if (kind === 'confirm') return ask('Почему это совпадение?', { label: 'Причина (попадёт в отчёт)', required: true, ok: 'Подтвердить совпадение',
      quick: ['Проверено по документам: это то же изделие', 'Допустимый аналог, согласован', 'Отличие только в описании расценки'],
      done: function (t) { data.reason = t; decide(data); } });
    if (kind === 'reject') return ask('Отметить как расхождение', { label: 'Комментарий (необязательно)', ok: 'Отметить', done: function (t) { data.reason = t; decide(data); } });
    ask('Разделить позиции?', { input: false, note: 'Строки сметы и спецификации будут показаны как отсутствующие друг у друга.', ok: 'Разделить', done: function () { decide(data); } });
  }
  function linker() {
    var g = group();
    if (!g) return;
    var d = $('linker');
    function column(k, title) {
      var chosen = g[k];
      var list = Object.keys(S.report.items).map(function (u) { return S.report.items[u]; }).filter(function (i) { return i.doc === k; });
      list.sort(function (a, b) { return (chosen.indexOf(b.uid) > -1) - (chosen.indexOf(a.uid) > -1); });
      return '<div><h3>' + title + '</h3><input type="search" data-search="' + k + '" placeholder="Найти по названию"><div class="options" data-list="' + k + '">' + list.map(function (i) {
        return '<label><input type="checkbox" name="' + k + '" value="' + esc(i.uid) + '"' + (chosen.indexOf(i.uid) > -1 ? ' checked' : '') + '><span>' + esc((i.mark ? i.mark + '. ' : '') + i.name) + '<br><small>' + esc(i.qty) + '. ' + esc(k === 'est' ? 'строка ' + i.row : 'стр. ' + i.page + ', поз. ' + (i.pos || '—')) + '</small></span></label>';
      }).join('') + '</div></div>';
    }
    openDialog(d, '<form><h2>Какие строки относятся к одной позиции?</h2><div class="picker">' + column('est', 'Смета') + column('spec', 'Спецификация') + '</div>' +
      '<label class="field">Причина (попадёт в отчёт)<textarea name="reason" maxlength="500" required></textarea></label>' +
      '<div class="row"><button class="btn btn-main">Связать отмеченные строки</button><button type="button" class="btn" data-close>Отмена</button></div></form>');
    d.querySelectorAll('[data-search]').forEach(function (input) {
      input.oninput = function () {
        var q = input.value.toLowerCase();
        d.querySelectorAll('[data-list="' + input.dataset.search + '"] label').forEach(function (l) { l.hidden = l.textContent.toLowerCase().indexOf(q) < 0; });
      };
      input.onkeydown = function (e) { if (e.key === 'Enter') e.preventDefault(); };
    });
    d.querySelector('form').onsubmit = function (e) {
      e.preventDefault();
      var pick = function (k) { return Array.prototype.map.call(d.querySelectorAll('input[name="' + k + '"]:checked'), function (c) { return c.value; }); };
      var data = { type: 'link', spec: pick('spec'), est: pick('est'), reason: d.querySelector('[name="reason"]').value.trim() };
      if (!data.spec.length || !data.est.length) return toast('Отметьте хотя бы по одной строке слева и справа.', true);
      if (!data.reason) return toast('Напишите причину.', true);
      d.close(); decide(data, 'Позиции связаны, отчёт пересчитан.');
    };
  }
  function viewer(promise) {
    promise.then(function (v) {
      var d = $('viewer');
      var top = '<div class="row" style="justify-content:space-between"><h2>' + esc(v.type === 'missing' ? 'Файл переместили' : v.place) + '</h2><button type="button" class="btn" data-close>Закрыть</button></div>';
      if (v.type === 'missing') return openDialog(d, '<div class="stack">' + top + '<p>Прежнее место: ' + esc(v.path) + '</p><button type="button" class="btn btn-main" data-relocate="' + v.kind + '">Указать новое место файла</button></div>');
      var body = v.type === 'docx'
        ? '<div class="docx-doc">' + (v.blocks || []).map(function (b) { return '<div class="docx-para' + (b.hit ? ' hit' : '') + '"><small class="muted">[' + esc(b.location) + ']</small> ' + esc(b.text) + '</div>'; }).join('') + '</div>'
        : v.type === 'excel'
        ? '<div class="doc"><table><tr><th>Строка</th>' + v.headers.map(function (h) { return '<th>' + esc(h) + '</th>'; }).join('') + '</tr>' + v.rows.map(function (r) {
            return '<tr class="' + (r.hit ? 'hit' : '') + '"><td>' + r.n + '</td>' + r.cells.map(function (c) { return '<td>' + esc(c) + '</td>'; }).join('') + '</tr>';
          }).join('') + '</table></div>'
        : '<div class="doc"><img alt="Страница ' + v.page + ' спецификации, нужная строка выделена жёлтым" src="' + v.image + '"></div>';
      var subtitle = v.type === 'docx' ? ', Word (' + esc(v.location || '') + ')' : v.type === 'excel' ? ', лист «' + esc(v.sheet) + '»' : ', страница ' + v.page + ' из ' + v.pages;
      openDialog(d, '<div class="stack">' + top + '<p class="muted">' + esc(v.file) + subtitle + '</p>' +
        (v.changed ? '<p class="notice">Файл изменился после проверки: номера строк могли сместиться.</p>' : '') + body +
        (v.kind && (v.kind === 'est' || v.kind === 'spec') ? '<div class="row"><button type="button" class="btn" data-openfile="' + v.kind + '">Открыть файл в ' + (v.kind === 'spec' ? 'программе для PDF' : S.system === 'linux' ? 'программе для таблиц' : 'Excel') + '</button></div>' : '') + '</div>');
      var img = d.querySelector('img');
      if (img) img.onload = function () { img.parentNode.scrollTop = Math.max(0, img.height * v.focus - 120); };
    }).catch(fail);
  }
  function history(list) {
    screen('history');
    $('object').textContent = 'Последние проверки на этом компьютере';
    $('history').innerHTML = list.map(function (h) {
      var c = h.counts || {};
      var badge = h.kind === 'universal' ? '<span class="mode-badge universal">ИИ-анализ</span>' : '<span class="mode-badge eom">ЭОМ</span>';
      var filesHtml = Object.keys(h.files || {}).map(function (k) { return '<small>' + esc(h.files[k]) + '</small>'; }).join('');
      return '<tr><td>' + badge + '<b>' + esc(h.object) + '</b></td><td class="num">' + esc(h.created.replace('T', ' ').slice(0, 16)) + '</td><td>' + filesHtml + '</td>' +
        '<td>расхождений ' + (c.diff || 0) + ', вручную ' + (c.manual || 0) + ', совпадает ' + (c.match || 0) + '<small>ваших решений: ' + (h.decisions || 0) + '</small></td>' +
        '<td><span class="row"><button type="button" class="btn btn-main" data-open="' + esc(h.id) + '">Открыть</button><button type="button" class="btn" data-delete="' + esc(h.id) + '">Удалить</button></span></td></tr>';
    }).join('') || '<tr><td colspan="5" class="empty">Проверок ещё не было.</td></tr>';
  }
  function settingsForm() {
    var form = $('settings-form');
    var curProvider = S.settings.provider === 'local' ? 'local' : 'gigachat';
    Array.prototype.forEach.call(form.elements, function (el) {
      if (!el.name) return;
      if (el.type === 'radio') el.checked = el.value === curProvider;
      else el.value = S.settings[el.name] || '';
    });
    if (form.elements.gigachat_key) {
      form.elements.gigachat_key.value = '';
      form.elements.gigachat_key.placeholder = S.settings.gigachat_key_configured
        ? 'Ключ сохранён на этом компьютере. Введите новый для замены'
        : 'Вставьте ключ из Сбер Developers Studio';
    }
    if ($('adv-provider')) $('adv-provider').open = curProvider === 'local';
    $('settings-status').textContent = '';
    toggleProvider();
    $('settings').showModal();
  }
  function formValues() {
    var out = {};
    new FormData($('settings-form')).forEach(function (v, k) { out[k] = v; });
    if (!out.provider) out.provider = 'gigachat';
    return out;
  }
  function toggleProvider() {
    var chosen = formValues().provider || 'gigachat';
    document.querySelectorAll('#settings [data-for]').forEach(function (f) {
      if (f.dataset.for === 'local') f.hidden = chosen !== 'local';
      else if (f.dataset.for === 'gigachat') f.hidden = chosen === 'local';
    });
  }
  /* ---------- режим редактирования ---------- */
  function editIssues(report) {
    var files = report.editable_files || [];
    var edits = report.edits || [];
    var editedByIssue = {};
    edits.forEach(function (e) { if (e.issue_id) editedByIssue[e.issue_id] = true; });
    var defLeft = (files.find(function (f) { return f.editable; }) || files[0] || {}).id || '';
    var defRight = (files.find(function (f) { return f.id !== defLeft; }) || {}).id || '';

    if (report.kind === 'universal') {
      return (report.findings || []).filter(function (f) {
        return f.status === 'diff' || f.status === 'manual' || !!f.orig_status || !!editedByIssue[f.id];
      }).map(function (f) {
        var evs = f.evidence || [];
        var e1 = evs[0] || null;
        var e2 = evs.find(function (x) { return e1 && x.file_id !== e1.file_id; }) || null;
        var lId = (e1 && e1.file_id) || defLeft;
        var rId = (e2 && e2.file_id) || (defRight && defRight !== lId ? defRight : (defLeft !== lId ? defLeft : ''));
        var lFile = files.find(function (x) { return x.id === lId; });
        var rFile = files.find(function (x) { return x.id === rId; });
        if (lFile && lFile.default_role === 'ref' && rFile && rFile.default_role !== 'ref') {
          var tmp = lId; lId = rId; rId = tmp;
          var te = e1; e1 = e2; e2 = te;
        }
        return {
          id: f.id,
          status: f.status,
          fixed: !!editedByIssue[f.id] || f.status === 'match',
          title: f.title || 'Замечание',
          desc: f.details || '',
          note: f.user_note || '',
          leftDoc: lId,
          leftLoc: (e1 && e1.location) || '',
          leftQuote: (e1 && e1.quote) || f.title || '',
          rightDoc: rId,
          rightLoc: (e2 && e2.location) || '',
          rightQuote: (e2 && e2.quote) || f.title || ''
        };
      });
    }
    return (report.groups || []).filter(function (g) {
      return g.status === 'diff' || g.status === 'manual' || !!editedByIssue[g.id];
    }).map(function (g) {
      var estItem = g.est && g.est[0] ? report.items[g.est[0]] : null;
      var specItem = g.spec && g.spec[0] ? report.items[g.spec[0]] : null;
      return {
        id: g.id,
        status: g.status,
        fixed: !!editedByIssue[g.id] || g.status === 'match',
        title: g.title || 'Позиция',
        desc: g.short || g.summary || '',
        note: '',
        leftDoc: 'est',
        leftRow: (estItem && estItem.row) || 1,
        leftLoc: estItem ? ('стр. ' + estItem.row) : '',
        leftQuote: (estItem && (estItem.mark || estItem.name)) || g.title || '',
        rightDoc: 'spec',
        rightPage: (specItem && specItem.page) || 1,
        rightLoc: specItem ? ('стр. ' + specItem.page) : '',
        rightQuote: (specItem && (specItem.mark || specItem.name)) || g.title || ''
      };
    });
  }
  function editRole(fileId, files) {
    if (fileId && S.edit.roles[fileId]) return S.edit.roles[fileId];
    var f = (files || []).find(function (x) { return x.id === fileId; });
    if (f && f.default_role) return f.default_role;
    return (f && f.ext === 'pdf') ? 'ref' : 'edit';
  }
  function editPdfMode(fileId) {
    return (fileId && S.edit.pdfModes[fileId]) || 'table';
  }
  function updateEditTopbar(report) {
    var issues = editIssues(report);
    var todo = issues.filter(function (i) { return !i.fixed; }).length;
    var badge = $('rail-edit-count');
    if (badge) {
      badge.hidden = !issues.length;
      badge.textContent = todo ? String(todo) : '✓';
      badge.classList.toggle('warn', todo > 0);
    }
    var isEdit = S.uview === 'edit';
    var edits = report.edits || [];
    if ($('edit-top-bar')) $('edit-top-bar').hidden = !isEdit;
    if ($('top-copy-btn')) $('top-copy-btn').style.display = isEdit ? 'none' : '';
    if ($('top-report-btn')) $('top-report-btn').style.display = isEdit ? 'none' : '';
    if ($('estimate-btn')) $('estimate-btn').style.display = isEdit ? 'none' : '';
    if ($('edit-count-pill')) {
      $('edit-count-pill').textContent = 'Правок: ' + edits.length;
      $('edit-count-pill').classList.toggle('zero', !edits.length);
    }
    if ($('edit-clear-btn')) $('edit-clear-btn').disabled = !edits.length;
    if ($('edit-save-btn')) $('edit-save-btn').disabled = !edits.length;
    if ($('edit-queue-btn')) $('edit-queue-btn').textContent = S.edit.queueOpen ? 'Скрыть список' : 'Список замечаний';
    var pop = $('edit-changelog-pop');
    if (pop) {
      pop.hidden = !isEdit || !S.edit.changelogOpen;
      if (!pop.hidden) {
        pop.innerHTML = '<div style="display:flex;justify-content:space-between;align-items:center"><strong>Журнал правок (' + edits.length + ')</strong><button type="button" class="btn btn-ghost" style="min-height:26px;padding:2px 8px" data-act="edit-changelog">Закрыть</button></div>' +
          (edits.length ? edits.map(function (e) {
            var loc = e.kind === 'docx' ? ('абз. ' + e.para)
              : (e.kind === 'pdf_para' ? ('PDF стр. ' + (e.page || 1) + ', абз. ' + e.para)
              : (e.kind === 'pdf_cell' ? ('PDF стр. ' + (e.page || 1) + ', стр. ' + e.row + ', кол. ' + e.col)
              : ((e.sheet ? e.sheet + ', ' : '') + 'стр. ' + e.row + ', кол. ' + e.col)));
            return '<div class="chg-row"><div style="display:flex;justify-content:space-between;gap:6px"><strong>' + esc(e.file_name) + ' · ' + esc(loc) + '</strong><button type="button" class="undo-mini" data-eundo="' + esc(e.id) + '">вернуть</button></div>' +
              '<div><s style="color:#74877e">' + esc(e.old_value) + '</s> → <b style="color:var(--good)">' + esc(e.new_value) + '</b></div></div>';
          }).join('') : '<div class="muted" style="font-size:0.84rem;padding:6px 0">Правок пока нет. Исходные файлы на диске не изменяются.</div>');
      }
    }
  }
  function setPaneLoadingOverlay(side, on) {
    S.edit.loading[side] = !!on;
    var pane = document.querySelector('[data-edit-pane="' + side + '"]');
    if (!pane) return;
    var existing = pane.querySelector('.doc-loading-ov');
    if (on && !existing) {
      pane.insertAdjacentHTML('beforeend', '<div class="doc-loading-ov"><span class="spin" aria-hidden="true"></span>Загружаю документ…</div>');
    } else if (!on && existing) {
      existing.remove();
    }
  }
  function loadEditPane(side, fileId, opts) {
    if (!fileId) {
      S.edit.loading[side] = false;
      S.edit[side + 'Data'] = null;
      drawEditView();
      return;
    }
    opts = opts || {};
    var pdfMode = opts.pdfMode || editPdfMode(fileId);
    var quote = opts.quote !== undefined ? opts.quote : (S.edit[side + 'Quote'] || '');
    S.edit[side + 'Quote'] = quote;
    var reqId = ++S.edit[side + 'Req'];
    setPaneLoadingOverlay(side, true);
    api('edit_doc', fileId, opts.sheet || '', opts.row || 1, opts.loc || '', opts.page || 1, pdfMode, quote).then(function (data) {
      if (S.edit[side + 'Req'] !== reqId) return;
      S.edit.loading[side] = false;
      S.edit[side + 'Data'] = data;
      if (data.sheet) S.edit[side + 'Sheet'] = data.sheet;
      if (data.page) S.edit[side + 'Page'] = data.page;
      if (data.type === 'pdf' && data.pdf_mode === 'image' && !opts.keepZoom) {
        S.edit.pdfZoom[side] = (data.page_width && data.page_height && data.page_width > data.page_height) ? 150 : 100;
      }
      drawEditView();
      if (!opts.keepScroll) {
        var hitEl = document.querySelector('[data-edit-pane="' + side + '"] .hit');
        if (hitEl && hitEl.scrollIntoView) hitEl.scrollIntoView({ block: 'center', inline: 'nearest' });
        if (data.type === 'pdf' && data.pdf_mode === 'image' && data.focus > 0) {
          var stage = document.querySelector('[data-edit-pane="' + side + '"] .pdf-img-stage');
          var img = stage && stage.querySelector('img');
          if (stage && img) {
            var scrollToFocus = function () {
              stage.scrollTop = Math.max(0, Math.round(stage.scrollHeight * data.focus - stage.clientHeight * 0.35));
            };
            if (img.complete) scrollToFocus(); else img.addEventListener('load', scrollToFocus, { once: true });
          }
        }
      }
    }).catch(function (err) {
      if (S.edit[side + 'Req'] !== reqId) return;
      S.edit.loading[side] = false;
      S.edit[side + 'Data'] = { type: 'error', message: err.message || String(err), file_id: fileId };
      drawEditView();
    });
  }
  function openEditView(report) {
    if (window.innerWidth <= 1500 && $('rail')) $('rail').classList.add('collapsed');
    var issues = editIssues(report);
    var files = report.editable_files || [];
    var cur = issues.find(function (i) { return i.id === S.edit.issueId; }) || issues[0] || null;
    S.edit.issueId = cur ? cur.id : null;
    if (!S.edit.leftDocId || !files.some(function (f) { return f.id === S.edit.leftDocId; })) {
      S.edit.leftDocId = (cur && cur.leftDoc) || (files[0] && files[0].id) || '';
    }
    if (!S.edit.rightDocId || !files.some(function (f) { return f.id === S.edit.rightDocId; })) {
      S.edit.rightDocId = (cur && cur.rightDoc) || (files[1] && files[1].id) || '';
    }
    drawEditView();
    loadEditPane('left', S.edit.leftDocId, { sheet: S.edit.leftSheet, row: cur && cur.leftRow, loc: cur && cur.leftLoc, page: S.edit.leftPage, quote: (cur && cur.leftQuote) || '' });
    if (S.edit.rightDocId) loadEditPane('right', S.edit.rightDocId, { sheet: S.edit.rightSheet, loc: cur && cur.rightLoc, page: (cur && cur.rightPage) || S.edit.rightPage, quote: (cur && cur.rightQuote) || '' });
  }
  function selectEditIssue(issueId) {
    if (!S.report) return;
    var issues = editIssues(S.report);
    var cur = issues.find(function (i) { return i.id === issueId; });
    if (!cur) return;
    S.edit.issueId = cur.id;
    S.edit.editingCell = null;
    S.edit.leftDocId = cur.leftDoc;
    S.edit.rightDocId = cur.rightDoc;
    S.edit.leftSheet = '';
    S.edit.rightSheet = '';
    S.edit.leftPage = 1;
    S.edit.rightPage = cur.rightPage || 1;
    S.edit.leftQuote = cur.leftQuote || '';
    S.edit.rightQuote = cur.rightQuote || '';
    drawEditView();
    loadEditPane('left', cur.leftDoc, { row: cur.leftRow || 1, loc: cur.leftLoc || '', quote: cur.leftQuote || '' });
    if (cur.rightDoc) loadEditPane('right', cur.rightDoc, { loc: cur.rightLoc || '', page: cur.rightPage || 1, quote: cur.rightQuote || '' });
  }
  function openPdfFullscreen(side) {
    var data = S.edit[side + 'Data'];
    if (!data || data.type !== 'pdf' || !data.image) return;
    var dlg = $('viewer');
    var zoomPct = S.edit.pdfZoom[side] || 150;
    function renderFull() {
      dlg.className = 'wide pdf-full';
      dlg.innerHTML = '<div class="stack">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">' +
        '<div><strong>' + esc(data.file) + '</strong> <span class="muted">· стр. ' + data.page + ' из ' + data.pages + '</span></div>' +
        '<div class="pdf-zoom-grp">' +
        '<button type="button" class="pdf-zoom-btn" data-fullzoom="-25">−</button>' +
        [100, 150, 200, 250].map(function (z) {
          return '<button type="button" class="pdf-zoom-btn' + (zoomPct === z ? ' active' : '') + '" data-fullzoom-set="' + z + '">' + z + '%</button>';
        }).join('') +
        '<button type="button" class="pdf-zoom-btn" data-fullzoom="25">+</button>' +
        '<button type="button" class="btn" style="min-height:28px;padding:2px 10px;margin-left:8px" data-close>Закрыть</button>' +
        '</div></div>' +
        '<div class="pdf-full-stage"><img alt="Страница ' + data.page + '" src="' + data.image + '" style="width:' + zoomPct + '%"></div></div>';
      dlg.querySelectorAll('[data-fullzoom]').forEach(function (btn) {
        btn.addEventListener('click', function () { zoomPct = Math.max(75, Math.min(300, zoomPct + Number(btn.dataset.fullzoom))); renderFull(); });
      });
      dlg.querySelectorAll('[data-fullzoom-set]').forEach(function (btn) {
        btn.addEventListener('click', function () { zoomPct = Number(btn.dataset.fullzoomSet); renderFull(); });
      });
    }
    renderFull();
    if (!dlg.open) dlg.showModal();
  }
  function renderEditTableHtml(side, fileId, data, canEdit, cellKind) {
    var ec = S.edit.editingCell;
    return '<table class="ed-table"><thead><tr><th class="rn">№</th>' + data.headers.map(function (h) { return '<th>' + esc(h) + '</th>'; }).join('') + '</tr></thead><tbody>' +
      data.rows.map(function (r) {
        return '<tr class="' + (r.hit ? 'hit' : '') + '"><td class="rn">' + r.n + '</td>' + r.cells.map(function (c) {
          var active = canEdit && ec && ec.side === side && ec.fileId === fileId && ec.row === r.n && ec.col === c.col;
          if (active) {
            return '<td class="ed-editing"><textarea class="ed-textarea" id="active-ed-input" rows="1" data-ekind="' + esc(cellKind) + '" data-efid="' + esc(fileId) + '" data-esheet-val="' + esc(data.sheet || '') + '" data-epage-val="' + esc(data.page || 1) + '" data-erow="' + r.n + '" data-ecol="' + c.col + '" data-eorig="' + esc(c.orig) + '">' + esc(c.value) + '</textarea></td>';
          }
          var changed = !!c.edit_id;
          var cls = (canEdit ? 'ed-cell-edit' : 'ed-cell-ro') + (changed ? ' changed' : '');
          var attrs = canEdit
            ? ' data-ecell="' + side + '" data-ekind="' + esc(cellKind) + '" data-efid="' + esc(fileId) + '" data-erow="' + r.n + '" data-ecol="' + c.col + '"'
            : '';
          return '<td class="' + cls + '"' + attrs + '>' +
            '<div>' + esc(c.value) + '</div>' +
            (changed ? '<span class="was-tag"><s>' + esc(c.orig) + '</s><button type="button" class="undo-mini" data-eundo="' + esc(c.edit_id) + '">вернуть</button></span>' : '') + '</td>';
        }).join('') + '</tr>';
      }).join('') + '</tbody></table>';
  }
  function renderEditDocPane(side, fileId, data, files, twoDocs, panePct) {
    var fInfo = files.find(function (f) { return f.id === fileId; });
    var role = editRole(fileId, files);
    var canEdit = role === 'edit';
    var isPdfImg = data && data.type === 'pdf' && (data.pdf_mode || editPdfMode(fileId)) === 'image';
    var curZoom = isPdfImg ? (S.edit.pdfZoom[side] || 100) : (S.edit.docZoom[side] || 100);
    var optsHtml = files.map(function (f) {
      return '<option value="' + esc(f.id) + '"' + (f.id === fileId ? ' selected' : '') + '>' + esc(f.name) + '</option>';
    }).join('');
    var bodyHtml = '<div class="muted" style="padding:14px">Загружаю документ…</div>';
    var extraCtrl = '';
    if (data && data.type === 'error') {
      bodyHtml = '<div class="notice">' + esc(data.message) + '</div>';
    } else if (data && data.type === 'excel') {
      if (data.sheets && data.sheets.length > 1) {
        extraCtrl = '<select data-esheet="' + side + '" style="min-height:28px;padding:2px 6px;font-size:0.8rem">' +
          data.sheets.map(function (sn) { return '<option value="' + esc(sn) + '"' + (sn === data.sheet ? ' selected' : '') + '>' + esc(sn) + '</option>'; }).join('') + '</select>';
      }
      var hintTxt = canEdit ? 'Кликните по любой ячейке для правки' : 'Эталон: только чтение (можно выделять и копировать)';
      var hasWin = data.total_rows && (data.start_row > 1 || data.end_row < data.total_rows);
      var rangeTxt = hasWin ? (' · строки ' + data.start_row + '–' + data.end_row + ' из ' + data.total_rows) : '';
      var navTop = (hasWin && data.start_row > 1)
        ? '<div class="doc-nav-bar"><span>Показаны строки ' + data.start_row + '–' + data.end_row + ' из ' + data.total_rows + '</span>' +
          '<button type="button" class="btn" data-enav-row="' + side + '" data-target-row="' + Math.max(1, data.start_row - 50) + '">↑ Показать строки выше</button></div>'
        : '';
      var navBot = (hasWin && data.end_row < data.total_rows)
        ? '<div class="doc-nav-bar"><span>Дальше есть ещё ' + (data.total_rows - data.end_row) + ' строк</span>' +
          '<button type="button" class="btn" data-enav-row="' + side + '" data-target-row="' + Math.min(data.total_rows, data.end_row + 50) + '">↓ Показать строки ниже</button></div>'
        : '';
      bodyHtml = '<div class="muted" style="font-size:0.78rem;margin-bottom:8px;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><span>Лист «' + esc(data.sheet) + '»' + rangeTxt + '</span><span>' + hintTxt + '</span></div>' +
        navTop + '<div class="doc-scale-wrap" style="font-size:' + curZoom + '%">' +
        renderEditTableHtml(side, fileId, data, canEdit, 'excel') + '</div>' + navBot;
    } else if (data && data.type === 'docx') {
      var dHint = canEdit
        ? 'Текст Word редактируется прямо в абзацах (изменения сохраняются в копию)'
        : 'Эталон Word: защита от случайных правок (текст можно копировать)';
      var hasDWin = data.total_paras && (data.start_para > 1 || data.end_para < data.total_paras);
      var dNavTop = (hasDWin && data.start_para > 1)
        ? '<div class="doc-nav-bar"><span>Абзацы ' + data.start_para + '–' + data.end_para + ' из ' + data.total_paras + '</span>' +
          '<button type="button" class="btn" data-enav-para="' + side + '" data-target-para="' + Math.max(1, data.start_para - 80) + '">↑ Абзацы выше</button></div>'
        : '';
      var dNavBot = (hasDWin && data.end_para < data.total_paras)
        ? '<div class="doc-nav-bar"><span>Дальше ещё ' + (data.total_paras - data.end_para) + ' абзацев</span>' +
          '<button type="button" class="btn" data-enav-para="' + side + '" data-target-para="' + Math.min(data.total_paras, data.end_para + 80) + '">↓ Абзацы ниже</button></div>'
        : '';
      bodyHtml = '<div class="doc-scale-wrap" style="font-size:' + curZoom + '%"><div class="docx-sheet"><div class="muted" style="font-size:0.78rem">' + dHint + '</div>' +
        dNavTop +
        (data.paragraphs || []).map(function (p) {
          var changed = !!p.edit_id;
          return '<div class="docx-block' + (p.hit ? ' hit' : '') + (changed ? ' changed' : '') + '">' +
            '<div class="docx-block-head"><span>Абзац §' + p.n + '</span>' +
            (changed ? '<span style="color:var(--good);font-weight:600">Изменено <button type="button" class="undo-mini" data-eundo="' + esc(p.edit_id) + '">вернуть</button></span>' : '') + '</div>' +
            (canEdit
              ? '<textarea class="docx-editable" data-epara-kind="docx" data-epara-fid="' + esc(fileId) + '" data-epara="' + p.n + '" data-eorig="' + esc(p.orig) + '">' + esc(p.value) + '</textarea>'
              : '<div class="docx-readonly">' + esc(p.value) + '</div>') +
            '</div>';
        }).join('') + dNavBot + '</div></div>';
    } else if (data && data.type === 'pdf') {
      var pMode = data.pdf_mode || editPdfMode(fileId);
      var zoomPct = S.edit.pdfZoom[side] || 100;
      var modeSeg = '<div class="pdf-seg">' +
        '<button type="button" class="' + (pMode === 'table' ? 'active' : '') + '" data-epdfmode="' + side + '" data-pmode="table">Таблица / Текст</button>' +
        '<button type="button" class="' + (pMode === 'image' ? 'active' : '') + '" data-epdfmode="' + side + '" data-pmode="image">Страница</button></div>';
      var pager = '<span class="row" style="gap:4px">' +
        '<button type="button" class="pdf-zoom-btn" data-epage="' + side + '" data-pnum="' + Math.max(1, data.page - 1) + '"' + (data.page <= 1 ? ' disabled' : '') + '>←</button>' +
        '<span>Стр. ' + data.page + ' / ' + data.pages + '</span>' +
        '<button type="button" class="pdf-zoom-btn" data-epage="' + side + '" data-pnum="' + Math.min(data.pages, data.page + 1) + '"' + (data.page >= data.pages ? ' disabled' : '') + '>→</button></span>';
      var zoomCtrls = pMode === 'image'
        ? '<span class="pdf-zoom-grp">' +
          '<button type="button" class="pdf-zoom-btn" data-epdfzoom="' + side + '" data-delta="-25" title="Уменьшить">−</button>' +
          [100, 150, 200].map(function (z) {
            return '<button type="button" class="pdf-zoom-btn' + (zoomPct === z ? ' active' : '') + '" data-epdfzoom="' + side + '" data-set="' + z + '">' + z + '%</button>';
          }).join('') +
          '<button type="button" class="pdf-zoom-btn" data-epdfzoom="' + side + '" data-delta="25" title="Увеличить">+</button>' +
          '<button type="button" class="pdf-zoom-btn" data-epdffull="' + side + '" title="Открыть страницу на весь экран">На весь экран</button></span>'
        : '';
      var pdfTopHint = canEdit
        ? '<div class="muted" style="font-size:0.76rem;margin-bottom:6px">Правки извлечённой ' + (data.pdf_content === 'table' ? 'таблицы' : 'текстовой версии') + ' PDF сохранятся в новую копию ' + (data.pdf_content === 'table' ? '.xlsx' : '.docx') + '</div>'
        : (pMode === 'image' && data.boxes_count ? '<div class="muted" style="font-size:0.76rem;margin-bottom:6px">Найдена и подсвечена строка по замечанию (масштаб ' + zoomPct + '%)</div>' : '');

      var pdfContentHtml = '';
      if (pMode === 'image') {
        pdfContentHtml = '<div class="pdf-img-stage"><img alt="Страница ' + data.page + '" src="' + data.image + '" style="width:' + zoomPct + '%"></div>';
      } else if (data.pdf_content === 'table' && data.rows && data.rows.length) {
        pdfContentHtml = '<div class="doc-scale-wrap" style="font-size:' + curZoom + '%">' +
          renderEditTableHtml(side, fileId, data, canEdit, 'pdf_cell') + '</div>';
      } else if (data.paragraphs && data.paragraphs.length) {
        pdfContentHtml = '<div class="doc-scale-wrap" style="font-size:' + curZoom + '%"><div class="docx-sheet">' + data.paragraphs.map(function (p) {
          var changed = !!p.edit_id;
          return '<div class="docx-block' + (p.hit ? ' hit' : '') + (changed ? ' changed' : '') + '">' +
            '<div class="docx-block-head"><span>Абзац ' + p.n + ' (стр. ' + data.page + ')</span>' +
            (changed ? '<span style="color:var(--good);font-weight:600">Изменено <button type="button" class="undo-mini" data-eundo="' + esc(p.edit_id) + '">вернуть</button></span>' : '') + '</div>' +
            (canEdit
              ? '<textarea class="docx-editable" data-epara-kind="pdf_para" data-epara-page="' + data.page + '" data-epara-fid="' + esc(fileId) + '" data-epara="' + p.n + '" data-eorig="' + esc(p.orig) + '">' + esc(p.value) + '</textarea>'
              : '<div class="docx-readonly">' + esc(p.value) + '</div>') +
            '</div>';
        }).join('') + '</div></div>';
      } else {
        pdfContentHtml = '<div class="notice">На этой странице PDF нет распознаваемого текста (вероятно, скан). Переключитесь на «Страница», чтобы посмотреть изображение с масштабом.</div>';
      }
      bodyHtml = '<div class="pdf-bar">' + modeSeg + pager + zoomCtrls + '</div>' + pdfTopHint + pdfContentHtml;
    }
    var zoomWidget = isPdfImg ? '' : ('<div class="doc-zoom-grp" title="Масштаб этого документа">' +
      '<button type="button" data-edoczoom="' + side + '" data-delta="-10" aria-label="Уменьшить документ">−</button>' +
      '<button type="button" data-edoczoom="' + side + '" data-set="100" title="Сбросить масштаб до 100%">' + curZoom + '%</button>' +
      '<button type="button" data-edoczoom="' + side + '" data-delta="10" aria-label="Увеличить документ">+</button></div>');
    var isExpanded = twoDocs && ((side === 'left' && S.edit.splitPct >= 88) || (side === 'right' && S.edit.splitPct <= 12));
    var expandBtn = twoDocs
      ? '<button type="button" class="doc-expand-btn' + (isExpanded ? ' active' : '') + '" data-eexpand="' + side + '" title="' + (isExpanded ? 'Вернуть 50 / 50' : 'Растянуть окно на 90% (10% останется под второе)') + '">' + (isExpanded ? '⤡' : '⤢') + '</button>'
      : '';
    var roleSeg = '<div class="role-seg" role="group" aria-label="Роль документа">' +
      '<button type="button" class="' + (canEdit ? 'active-edit' : '') + '" data-erole-side="' + side + '" data-erole-fid="' + esc(fileId) + '" data-erole="edit">Редактируемый</button>' +
      '<button type="button" class="' + (!canEdit ? 'active-ref' : '') + '" data-erole-side="' + side + '" data-erole-fid="' + esc(fileId) + '" data-erole="ref">Эталон</button></div>';
    var paneStyle = twoDocs
      ? (' style="flex:' + (side === 'left' ? '0 0' : '1 1') + ' calc(' + panePct + '% - 5px)"')
      : '';
    return '<section class="doc-pane' + (canEdit ? '' : ' is-ref') + '" data-edit-pane="' + side + '"' + paneStyle + '>' +
      '<div class="doc-pane-head"><div class="doc-picker">' + extBadge(fInfo ? fInfo.name : '') +
      '<select data-epick="' + side + '" aria-label="Выбрать документ">' + optsHtml + '</select>' + extraCtrl + '</div>' +
      '<div class="doc-pane-ctrls">' + zoomWidget + roleSeg +
      (side === 'left' && files.length > 1 ? '<button type="button" class="btn btn-ghost" style="min-height:26px;padding:2px 7px" data-act="edit-swap" title="Поменять документы местами">⇄</button>' : '') +
      expandBtn + '</div>' +
      '</div><div class="doc-body">' + bodyHtml + '</div>' +
      (S.edit.loading[side] ? '<div class="doc-loading-ov"><span class="spin" aria-hidden="true"></span>Загружаю документ…</div>' : '') +
      '</section>';
  }
  function drawEditView() {
    if (!S.report || S.uview !== 'edit') return;
    updateEditTopbar(S.report);
    var issues = editIssues(S.report);
    var files = S.report.editable_files || [];
    var fixed = issues.filter(function (i) { return i.fixed; }).length;
    var todo = issues.length - fixed;
    var visibleList = issues.filter(function (i) {
      if (S.edit.qfilter === 'todo') return !i.fixed;
      if (S.edit.qfilter === 'fixed') return i.fixed;
      return true;
    });
    var cur = issues.find(function (i) { return i.id === S.edit.issueId; }) || issues[0] || null;
    var idx = cur ? issues.indexOf(cur) : -1;

    var queueHtml = '<aside class="edit-queue' + (S.edit.queueOpen ? '' : ' hidden') + '">' +
      '<div class="queue-head"><div class="queue-top"><strong>Очередь замечаний</strong><span class="queue-prog">' + fixed + ' / ' + issues.length + '</span></div>' +
      '<div class="queue-bar"><div style="width:' + (issues.length ? Math.round((fixed / issues.length) * 100) : 100) + '%"></div></div>' +
      '<div class="queue-filters">' +
      '<button type="button" class="' + (S.edit.qfilter === 'all' ? 'active' : '') + '" data-eqfilter="all">Все (' + issues.length + ')</button>' +
      '<button type="button" class="' + (S.edit.qfilter === 'todo' ? 'active' : '') + '" data-eqfilter="todo">Осталось (' + todo + ')</button>' +
      '<button type="button" class="' + (S.edit.qfilter === 'fixed' ? 'active' : '') + '" data-eqfilter="fixed">Готово (' + fixed + ')</button></div></div>' +
      '<div class="queue-list">' + (visibleList.map(function (it) {
        return '<button type="button" class="q-item' + (cur && it.id === cur.id ? ' active' : '') + '" data-eissue="' + esc(it.id) + '">' +
          '<div class="q-item-top">' + tag(it.fixed ? 'match' : it.status) + '</div>' +
          '<div class="q-item-title">' + esc(it.title) + '</div>' +
          '<div class="q-item-sub">' + esc(it.note || it.desc) + '</div></button>';
      }).join('') || '<div class="empty" style="padding:16px;font-size:0.84rem">Замечаний в этом фильтре нет.</div>') + '</div>' +
      '<div class="queue-foot"><button type="button" class="btn" style="min-height:28px;padding:3px 9px;font-size:0.8rem" data-estep="-1"' + (idx <= 0 ? ' disabled' : '') + '>← Назад</button>' +
      '<span class="muted" style="font-size:0.78rem">' + (idx >= 0 ? (idx + 1) + ' из ' + issues.length : '0') + '</span>' +
      '<button type="button" class="btn" style="min-height:28px;padding:3px 9px;font-size:0.8rem" data-estep="1"' + (idx < 0 || idx >= issues.length - 1 ? ' disabled' : '') + '>Далее →</button></div></aside>';

    var issueBar = cur ? '<div class="issue-bar"><div class="issue-bar-info"><div class="issue-bar-head">' + tag(cur.fixed ? 'match' : cur.status) + '<strong>' + esc(cur.title) + '</strong></div>' +
      '<div class="issue-bar-desc">' + esc(cur.note || cur.desc) + '</div></div>' +
      '<div class="row">' + (S.report.kind === 'universal' && !cur.fixed ? '<button type="button" class="btn" style="min-height:30px;font-size:0.82rem" data-ekeep="' + esc(cur.id) + '">Оставить как есть</button>' : '') +
      (idx >= 0 && idx < issues.length - 1 ? '<button type="button" class="btn btn-main" style="min-height:30px;font-size:0.82rem" data-estep="1">Следующее →</button>' : '') + '</div></div>' : '';

    var twoDocs = files.length > 1 && S.edit.rightDocId;
    var leftPct = Math.max(10, Math.min(90, Number(S.edit.splitPct) || 50));
    var rightPct = 100 - leftPct;
    var panesHtml = '<div class="docs-split' + (twoDocs ? '' : ' single') + '">' +
      renderEditDocPane('left', S.edit.leftDocId, S.edit.leftData, files, twoDocs, leftPct) +
      (twoDocs ? '<div class="split-handle" data-split-drag title="Потяните для изменения ширины (10–90%, двойной клик — 50/50)"></div>' : '') +
      (twoDocs ? renderEditDocPane('right', S.edit.rightDocId, S.edit.rightData, files, twoDocs, rightPct) : '') + '</div>';

    var root = $('u-edit-view');
    var savedScroll = {
      queue: root.querySelector('.queue-list') ? root.querySelector('.queue-list').scrollTop : 0,
      leftBodyT: root.querySelector('[data-edit-pane="left"] .doc-body') ? root.querySelector('[data-edit-pane="left"] .doc-body').scrollTop : 0,
      leftBodyL: root.querySelector('[data-edit-pane="left"] .doc-body') ? root.querySelector('[data-edit-pane="left"] .doc-body').scrollLeft : 0,
      rightBodyT: root.querySelector('[data-edit-pane="right"] .doc-body') ? root.querySelector('[data-edit-pane="right"] .doc-body').scrollTop : 0,
      rightBodyL: root.querySelector('[data-edit-pane="right"] .doc-body') ? root.querySelector('[data-edit-pane="right"] .doc-body').scrollLeft : 0,
      leftPdfT: root.querySelector('[data-edit-pane="left"] .pdf-img-stage') ? root.querySelector('[data-edit-pane="left"] .pdf-img-stage').scrollTop : 0,
      leftPdfL: root.querySelector('[data-edit-pane="left"] .pdf-img-stage') ? root.querySelector('[data-edit-pane="left"] .pdf-img-stage').scrollLeft : 0,
      rightPdfT: root.querySelector('[data-edit-pane="right"] .pdf-img-stage') ? root.querySelector('[data-edit-pane="right"] .pdf-img-stage').scrollTop : 0,
      rightPdfL: root.querySelector('[data-edit-pane="right"] .pdf-img-stage') ? root.querySelector('[data-edit-pane="right"] .pdf-img-stage').scrollLeft : 0
    };

    root.innerHTML = queueHtml + '<div class="edit-area">' + issueBar + panesHtml + '</div>';

    var qEl = root.querySelector('.queue-list');
    if (qEl) qEl.scrollTop = savedScroll.queue;
    var lb = root.querySelector('[data-edit-pane="left"] .doc-body');
    if (lb) { lb.scrollTop = savedScroll.leftBodyT; lb.scrollLeft = savedScroll.leftBodyL; }
    var rb = root.querySelector('[data-edit-pane="right"] .doc-body');
    if (rb) { rb.scrollTop = savedScroll.rightBodyT; rb.scrollLeft = savedScroll.rightBodyL; }
    var lp = root.querySelector('[data-edit-pane="left"] .pdf-img-stage');
    if (lp) { lp.scrollTop = savedScroll.leftPdfT; lp.scrollLeft = savedScroll.leftPdfL; }
    var rp = root.querySelector('[data-edit-pane="right"] .pdf-img-stage');
    if (rp) { rp.scrollTop = savedScroll.rightPdfT; rp.scrollLeft = savedScroll.rightPdfL; }

    var inp = $('active-ed-input');
    if (inp) {
      autosizeEditTextarea(inp);
      requestAnimationFrame(function () { autosizeEditTextarea($('active-ed-input')); });
      inp.focus({ preventScroll: true });
      if (inp.select) inp.select();
    }
  }
  function autosizeEditTextarea(el) {
    if (!el || el.tagName !== 'TEXTAREA') return;
    el.style.height = 'auto';
    el.style.height = Math.max(26, el.scrollHeight) + 'px';
  }
  function submitCellEdit(inp) {
    if (!inp || !S.report) return;
    var cur = editIssues(S.report).find(function (i) { return i.id === S.edit.issueId; });
    var cellKind = inp.dataset.ekind || 'excel';
    var pnum = Number(inp.dataset.epageVal || 1);
    S.edit.editingCell = null;
    api('edit_apply', {
      file_id: inp.dataset.efid,
      kind: cellKind,
      sheet: inp.dataset.esheetVal || '',
      page: pnum,
      row: Number(inp.dataset.erow),
      col: Number(inp.dataset.ecol),
      old_value: inp.dataset.eorig || '',
      new_value: inp.value,
      issue_id: cur ? cur.id : '',
      issue_title: cur ? cur.title : ''
    }).then(function (r) {
      S.report = r;
      if (S.edit.leftDocId === inp.dataset.efid) loadEditPane('left', S.edit.leftDocId, { sheet: S.edit.leftSheet, row: Number(inp.dataset.erow), page: S.edit.leftPage, keepScroll: true });
      if (S.edit.rightDocId === inp.dataset.efid) loadEditPane('right', S.edit.rightDocId, { sheet: S.edit.rightSheet, row: Number(inp.dataset.erow), page: S.edit.rightPage, keepScroll: true });
      toast('Ячейка обновлена в черновике.');
    }).catch(fail);
  }

  function zoom() {
    var pct = S.settings.zoom || 100;
    document.documentElement.style.fontSize = pct + '%';
    if ($('zoom-pct')) $('zoom-pct').textContent = pct + '%';
  }

  /* ---------- действия ---------- */
  var ACT = {
    'rail-toggle': function () {
      var rail = $('rail');
      if (!rail) return;
      rail.classList.toggle('collapsed');
      try { localStorage.setItem('sverka_rail_collapsed', rail.classList.contains('collapsed') ? '1' : '0'); } catch (_) {}
    },
    'edit-toggle-queue': function () { S.edit.queueOpen = !S.edit.queueOpen; drawEditView(); },
    'edit-changelog': function () { S.edit.changelogOpen = !S.edit.changelogOpen; if (S.report) updateEditTopbar(S.report); },
    'edit-swap': function () {
      var tmp = S.edit.leftDocId; S.edit.leftDocId = S.edit.rightDocId; S.edit.rightDocId = tmp;
      var ts = S.edit.leftSheet; S.edit.leftSheet = S.edit.rightSheet; S.edit.rightSheet = ts;
      var td = S.edit.leftData; S.edit.leftData = S.edit.rightData; S.edit.rightData = td;
      S.edit.editingCell = null;
      drawEditView();
    },
    'edit-clear': function () {
      api('edit_clear').then(function (r) {
        S.report = r; S.edit.changelogOpen = false;
        openEditView(r);
        toast('Все правки отменены.');
      }).catch(fail);
    },
    'edit-save': function (btn) {
      withBtnBusy(btn, 'Сохраняю…', function () {
        return api('edit_save').then(function (paths) {
          if (paths && paths.length) toast('Сохранено: ' + paths.join(', '));
        });
      }).catch(fail);
    },
    'u-pick': function () { api('pick_universal_files').then(function (list) { S.ufiles = list; drawUniversalFiles(); }).catch(fail); },
    'u-clear': function () { api('clear_universal_files').then(function (list) { S.ufiles = list; drawUniversalFiles(); }).catch(fail); },
    'u-start': function (btn) {
      withBtnBusy(btn, 'Запускаю…', function () {
        return api('start_universal', $('u-task').value, $('u-object-input').value, S.ufmt).then(function () { S.report = null; S._uviewFor = null; watch(); });
      }).catch(fail);
    },
    'u-copy-memo': function () {
      var text = (S.report && (S.report.answer_text || S.report.summary)) || '';
      navigator.clipboard.writeText(text).then(function () { toast('Текст сводки скопирован.'); }, function () { toast('Не удалось скопировать.', true); });
    },
    check: function (btn) {
      withBtnBusy(btn, 'Запускаю…', function () {
        return api('start_check', $('object-input').value).then(function () { S.report = null; watch(); });
      }).catch(fail);
    },
    cancel: function (btn) {
      if (btn) btn.disabled = true;
      api('cancel_check').then(function () {
        stopProgressTimers();
        screen(S.report ? 'report' : 'start');
        toast('Проверка отменена.');
      }).catch(fail);
    },
    retry: function () { api('retry_agent').then(watch).catch(fail); },
    history: function () { api('history').then(history).catch(fail); },
    settings: settingsForm,
    'new': function () { api('new_check').then(function (d) { S.report = null; S.files = d.files; S.ufiles = d.universal_files || []; $('object').textContent = 'Новая проверка'; if ($('u-object-input')) $('u-object-input').value = ''; if ($('rail-report-nav')) $('rail-report-nav').hidden = true; drawRailHistory(); screen('start'); drawFiles(); }).catch(fail); },
    report: function (btn) {
      withBtnBusy(btn, 'Выгружаю…', function () {
        return api('export_report').then(function (p) { if (p) toast('Отчёт сохранён: ' + p); });
      }).catch(fail);
    },
    estimate: function (btn) {
      withBtnBusy(btn, 'Выгружаю…', function () {
        return api('export_estimate').then(function (p) { if (p) toast('Смета сохранена: ' + p); });
      }).catch(fail);
    },
    rename: function () { ask('Название объекта', { label: 'Название', value: S.report.object, required: true, ok: 'Сохранить', done: function (t) { api('rename', t).then(show).catch(fail); } }); },
    panel: function () { panel($('work').classList.contains('collapsed')); },
    reading: readingDialog,
    example: function () {
      api('load_example').then(function (f) {
        S.files = f; $('object-input').value = 'Учебный пример'; drawFiles();
        toast('Пример загружен. Нажмите «Проверить»: документы вымышленные.');
      }).catch(fail);
    },
    setup: function () { if ($('settings').open) $('settings').close(); setup(); },
    'setup-settings': function () { $('setup').close(); settingsForm(); },
    'paste-key': function (btn) {
      var target = btn && btn.dataset.target;
      var inp = target === 'setup' ? $('setup-key-inp') : ($('settings-form') && $('settings-form').elements.gigachat_key);
      if (!inp) return;
      if (navigator.clipboard && navigator.clipboard.readText) {
        navigator.clipboard.readText().then(function (txt) {
          var clean = String(txt || '').trim().replace(/^basic\s+/i, '').replace(/\s+/g, '');
          if (!clean) { toast('Буфер обмена пуст.', true); return; }
          inp.value = clean;
          inp.focus();
          toast('Ключ вставлен из буфера.');
        }, function () {
          inp.focus();
          toast('Нажмите Ctrl+V в поле ключа.');
        });
      } else {
        inp.focus();
        toast('Нажмите Ctrl+V в поле ключа.');
      }
    },
    'setup-save-test': function (btn) {
      var key = ($('setup-key-inp') ? $('setup-key-inp').value : '').trim().replace(/^basic\s+/i, '').replace(/\s+/g, '');
      var scope = ($('setup-scope-sel') ? $('setup-scope-sel').value : 'GIGACHAT_API_PERS');
      var st = $('setup-status');
      if (!key && !(S.settings && S.settings.gigachat_key_configured)) {
        if (st) { st.className = 'setup-status-line bad'; st.textContent = 'Сначала вставьте ключ авторизации (Authorization Key).'; }
        return;
      }
      if (st) { st.className = 'setup-status-line'; st.textContent = 'Сохраняю и проверяю связь с GigaChat-3-Ultra…'; }
      var payload = { provider: 'gigachat', gigachat_scope: scope, gigachat_model: 'GigaChat-3-Ultra' };
      if (key) payload.gigachat_key = key;
      withBtnBusy(btn, 'Проверяю…', function () {
        return api('save_settings', payload).then(function (s) {
          S.settings = s;
          return api('test_agent', payload);
        }).then(function (t) {
          S.settings.setup_done = true;
          drawFiles();
          if (st) { st.className = 'setup-status-line ok'; st.textContent = t + ' Ключ сохранён.'; }
          toast('GigaChat-3-Ultra подключён.');
          setTimeout(function () { if ($('setup').open) $('setup').close(); }, 650);
        });
      }).catch(function (e) {
        if (st) { st.className = 'setup-status-line bad'; st.textContent = e.message || String(e); }
      });
    },
    'setup-never': function () { api('save_settings', { setup_done: true }).then(function (v) { S.settings = v; $('setup').close(); }).catch(fail); },
    bulk: function () {
      var ids = Object.keys(S.picked);
      if (!ids.length) return;
      var names = S.report.groups.filter(function (g) { return S.picked[g.id]; }).map(function (g) { return g.title.slice(0, 60); });
      ask('Подтвердить отмеченные позиции?', { label: 'Причина (попадёт в отчёт по каждой позиции)', required: true, ok: 'Подтвердить: ' + ids.length,
        note: 'Отмечено позиций: ' + ids.length + '. В одном из документов у них нет значения характеристики, всё остальное совпадает. Вы подтверждаете, что это допустимо. ' +
          names.slice(0, 5).join('; ') + (names.length > 5 ? ' и ещё ' + (names.length - 5) : '') + '.',
        quick: ['Проверено по документам: недостающие значения не влияют на выбор', 'Недостающие значения не требуются по проекту'],
        done: function (t) { api('decide_many', ids, t).then(function (r) { S.selected = null; show(r); toast('Подтверждено позиций: ' + ids.length + '. Отчёт пересчитан.'); }).catch(fail); } });
    },
    link: linker,
    ack: function () {
      var g = group(), a = ACK[g.category];
      ask(a.title, { label: 'Причина (попадёт в отчёт)', required: true, ok: 'Подтвердить', note: a.note, quick: a.quick,
        done: function (t) { api('decide', { type: 'ack', group: g.id, reason: t }).then(function (r) { S.selected = g.id; show(r); toast('Решение сохранено, отчёт пересчитан.'); }).catch(fail); } });
    },
    accept: function () { var g = group(); decide({ type: 'link', spec: g.proposal.spec, est: g.proposal.est, reason: 'Принята предложенная пара. ' + g.proposal.reason.slice(0, 400) }, 'Позиции связаны. Проверьте отличия.'); },
    'gigachat-models': function (button) {
      var status = $('settings-status');
      button.disabled = true;
      status.textContent = 'Загружаю список моделей…';
      api('gigachat_models', formValues()).then(function (models) {
        var choices = $('gigachat-models');
        choices.replaceChildren();
        models.forEach(function (name) {
          var option = document.createElement('option');
          option.value = name;
          choices.appendChild(option);
        });
        status.textContent = models.length ? 'Модели загружены. Выберите модель в поле выше.' : 'Доступных моделей для чата нет.';
      }).catch(function (e) { status.textContent = e.message; })
        .finally(function () { button.disabled = false; });
    },
    test: function (btn) {
      $('settings-status').textContent = 'Проверяю связь…';
      withBtnBusy(btn, 'Проверяю…', function () {
        return api('test_agent', formValues()).then(function (t) { $('settings-status').textContent = t; });
      }).catch(function (e) { $('settings-status').textContent = e.message; });
    }
  };
  document.addEventListener('click', function (e) {
    var cb = e.target.closest('input[data-pickrow]');
    if (cb) { if (cb.checked) S.picked[cb.dataset.pickrow] = true; else delete S.picked[cb.dataset.pickrow]; drawBulk(); return; }
    if (e.target.id === 'pick-all') {
      S.picked = {};
      if (e.target.checked) bulkRows().forEach(function (g) { S.picked[g.id] = true; });
      drawRows(); drawBulk(); return;
    }
    var undoEl = e.target.closest('[data-eundo]');
    if (undoEl) {
      e.stopPropagation();
      api('edit_undo', undoEl.dataset.eundo).then(function (r) {
        S.report = r;
        loadEditPane('left', S.edit.leftDocId, { sheet: S.edit.leftSheet, page: S.edit.leftPage, keepScroll: true });
        if (S.edit.rightDocId) loadEditPane('right', S.edit.rightDocId, { sheet: S.edit.rightSheet, page: S.edit.rightPage, keepScroll: true });
        toast('Исходное значение восстановлено.');
      }).catch(fail);
      return;
    }
    var cellEl = e.target.closest('td[data-ecell]');
    if (cellEl && !e.target.closest('input, textarea')) {
      S.edit.editingCell = { side: cellEl.dataset.ecell, fileId: cellEl.dataset.efid, row: Number(cellEl.dataset.erow), col: Number(cellEl.dataset.ecol) };
      drawEditView();
      return;
    }
    var dz = e.target.closest('#u-dropzone');
    if (dz && !e.target.closest('button')) { ACT['u-pick'](); return; }
    var row = e.target.closest('#rows tr[data-row]');
    if (row) { select(row.dataset.row); panel(true); return; }
    var b = e.target.closest('button');
    if (!b || b.disabled) return;
    var d = b.dataset;
    if ('close' in d) b.closest('dialog').close();
    else if (d.openUrl) api('open_url', d.openUrl).catch(fail);
    else if (d.mode) setStartMode(d.mode);
    else if (d.ufmt) {
      S.ufmt = d.ufmt;
      document.querySelectorAll('[data-ufmt]').forEach(function (x) { x.setAttribute('aria-pressed', String(x.dataset.ufmt === S.ufmt)); });
    }
    else if (d.uview) { S.uview = d.uview; S.edit.changelogOpen = false; if (S.report) { screen('report'); show(S.report); } }
    else if (d.eissue) selectEditIssue(d.eissue);
    else if (d.eqfilter) { S.edit.qfilter = d.eqfilter; drawEditView(); }
    else if (d.estep) {
      var list = editIssues(S.report);
      var i = list.findIndex(function (x) { return x.id === S.edit.issueId; });
      var nxt = list[i + Number(d.estep)];
      if (nxt) selectEditIssue(nxt.id);
    }
    else if (d.ekeep) api('decide_universal', d.ekeep, 'match', 'Оставлено без изменений').then(function (r) { S.report = r; drawEditView(); toast('Помечено «Оставить как есть».'); }).catch(fail);
    else if (d.epage) {
      var side = d.epage, pnum = Number(d.pnum);
      S.edit[side + 'Page'] = pnum;
      loadEditPane(side, S.edit[side + 'DocId'], { page: pnum, keepZoom: true });
    }
    else if (d.erole) {
      var rFid = d.eroleFid, rSide = d.eroleSide;
      S.edit.roles[rFid] = d.erole;
      S.edit.editingCell = null;
      var paneData = S.edit[rSide + 'Data'];
      if (d.erole === 'edit' && paneData && paneData.type === 'pdf' && paneData.pdf_mode !== 'table') {
        S.edit.pdfModes[rFid] = 'table';
        loadEditPane(rSide, rFid, { page: S.edit[rSide + 'Page'] });
      } else {
        drawEditView();
      }
      toast(d.erole === 'ref' ? 'Документ закреплён как эталон (только чтение).' : 'Редактирование документа включено.');
    }
    else if (d.epdfmode) {
      var mSide = d.epdfmode, mFid = S.edit[mSide + 'DocId'];
      S.edit.pdfModes[mFid] = d.pmode;
      S.edit.editingCell = null;
      loadEditPane(mSide, mFid, { page: S.edit[mSide + 'Page'], pdfMode: d.pmode });
    }
    else if (d.epdfzoom) {
      var zSide = d.epdfzoom;
      var curZ = S.edit.pdfZoom[zSide] || 100;
      var nextZ = d.set ? Number(d.set) : Math.max(75, Math.min(300, curZ + Number(d.delta || 0)));
      S.edit.pdfZoom[zSide] = nextZ;
      drawEditView();
    }
    else if (d.epdffull) {
      openPdfFullscreen(d.epdffull);
    }
    else if (d.edoczoom) {
      var dzSide = d.edoczoom;
      var dzData = S.edit[dzSide + 'Data'];
      var dzIsImg = dzData && dzData.type === 'pdf' && dzData.pdf_mode === 'image';
      if (dzIsImg) {
        var curPz = S.edit.pdfZoom[dzSide] || 100;
        var stepPz = Number(d.delta || 0) * 2.5;
        S.edit.pdfZoom[dzSide] = d.set ? Number(d.set) : Math.max(75, Math.min(300, Math.round(curPz + stepPz)));
      } else {
        var curDz = S.edit.docZoom[dzSide] || 100;
        S.edit.docZoom[dzSide] = d.set ? Number(d.set) : Math.max(60, Math.min(200, curDz + Number(d.delta || 0)));
      }
      drawEditView();
    }
    else if (d.eexpand) {
      if (d.eexpand === 'left') {
        S.edit.splitPct = S.edit.splitPct >= 88 ? 50 : 90;
      } else {
        S.edit.splitPct = S.edit.splitPct <= 12 ? 50 : 10;
      }
      drawEditView();
    }
    else if (d.enavRow) {
      var nrSide = d.enavRow, nrRow = Number(d.targetRow || 1);
      loadEditPane(nrSide, S.edit[nrSide + 'DocId'], { sheet: S.edit[nrSide + 'Sheet'], row: nrRow, quote: '' });
    }
    else if (d.enavPara) {
      var npSide = d.enavPara, npIdx = Number(d.targetPara || 1);
      loadEditPane(npSide, S.edit[npSide + 'DocId'], { row: npIdx, quote: '' });
    }
    else if (d.itabs) setInspectorTab(d.itabs);
    else if (d.prompt) { $('u-task').value = d.prompt; drawUniversalFiles(); $('u-task').focus(); }
    else if (d.uremove) api('remove_universal_file', d.uremove).then(function (list) { S.ufiles = list; drawUniversalFiles(); }).catch(fail);
    else if (d.usourceModal) viewer(api('universal_source', d.usourceModal, d.uloc || ''));
    else if (d.usource) {
      if (S.report && S.report.kind === 'universal' && S.uview === 'chat' && $('u-chat-source')) {
        renderInlineSource($('u-chat-source'), d.usource, d.uloc || '');
        document.querySelectorAll('#u-chat-view .cite-btn').forEach(function (x) {
          x.classList.toggle('active', x.dataset.usource === d.usource && (x.dataset.uloc || '') === (d.uloc || ''));
        });
      } else if (S.report && S.report.kind === 'universal' && S.uview === 'table' && $('insp-source')) {
        panel(true);
        setInspectorTab('source');
        renderInlineSource($('insp-source'), d.usource, d.uloc || '');
      } else {
        viewer(api('universal_source', d.usource, d.uloc || ''));
      }
    }
    else if (d.udecide) api('decide_universal', S.selected, d.udecide, '').then(function (r) { show(r); toast('Статус обновлён.'); }).catch(fail);
    else if (d.act) ACT[d.act](b);
    else if (d.pick) api('pick_file', d.pick).then(function (f) { S.files = f; drawFiles(); }).catch(fail);
    else if (d.filter) { S.filter = d.filter; S.reason = 'all'; show(S.report); }
    else if (d.reason) { S.reason = d.reason; S.picked = {}; drawReasons(); drawRows(); }
    else if (d.source) viewer(api('source', d.source));
    else if (d.page) viewer(api('page', Number(d.page)));
    else if (d.openfile) api('open_file', d.openfile).catch(fail);
    else if (d.relocate) api('relocate', d.relocate).then(function (r) { if ($('viewer').open) $('viewer').close(); show(r); }).catch(fail);
    else if (d.decide) decision(d.decide);
    else if (d.undo) { var g = group(); api('undo', d.undo).then(function (r) { follow(r, { spec: g.spec, est: g.est }); toast('Решение отменено.'); }).catch(fail); }
    else if (d.chip) chip(d.chip);
    else if (d.copy) navigator.clipboard.writeText(S.report.chat[d.copy].text).then(function () { toast('Письмо скопировано.'); }, function () { toast('Не удалось скопировать. Выделите текст мышью.', true); });
    else if (d.apply) {
      var p = S.report.chat[d.apply].proposal;
      var target = S.report.groups.filter(function (x) { return x.spec.join() === p.spec.join() && x.est.join() === p.est.join(); })[0];
      if (p.type !== 'link' && !target) return toast('Эта позиция уже изменилась, предложение устарело.', true);
      decide({ type: p.type, group: target && target.id, spec: p.spec, est: p.est, reason: 'По предложению помощника: ' + (p.reason || 'без пояснения') });
    }
    else if (d.open) {
      withBtnBusy(b, b.classList.contains('btn') ? 'Открываю…' : '', function () {
        return api('history_open', d.open).then(function (r) { S.selected = null; S.filter = 'all'; show(r); });
      }).catch(fail);
    }
    else if (d['delete']) ask('Удалить проверку из истории?', { input: false, note: 'Отчёт и ваши решения по нему будут удалены. Исходные файлы останутся.', ok: 'Удалить', done: function () { api('history_delete', d['delete']).then(function (list) { S.history = list || []; drawRailHistory(); history(list); }).catch(fail); } });
    else if (d.zoom) { S.settings.zoom = Math.max(90, Math.min(140, (S.settings.zoom || 100) + Number(d.zoom))); zoom(); api('save_settings', { zoom: S.settings.zoom }).catch(fail); }
  });
  document.addEventListener('change', function (e) {
    var t = e.target;
    if (t.matches && t.matches('select[data-epick]')) {
      var side = t.dataset.epick;
      S.edit[side + 'DocId'] = t.value;
      S.edit[side + 'Sheet'] = '';
      S.edit[side + 'Page'] = 1;
      S.edit.editingCell = null;
      loadEditPane(side, t.value, {});
    } else if (t.matches && t.matches('select[data-esheet]')) {
      var sSide = t.dataset.esheet;
      S.edit[sSide + 'Sheet'] = t.value;
      S.edit.editingCell = null;
      loadEditPane(sSide, S.edit[sSide + 'DocId'], { sheet: t.value });
    } else if (t.matches && t.matches('textarea[data-epara-fid]')) {
      var cur = S.report ? editIssues(S.report).find(function (i) { return i.id === S.edit.issueId; }) : null;
      var pKind = t.dataset.eparaKind || 'docx';
      var pPage = Number(t.dataset.eparaPage || 1);
      api('edit_apply', {
        file_id: t.dataset.eparaFid,
        kind: pKind,
        page: pPage,
        para: Number(t.dataset.epara),
        old_value: t.dataset.eorig || '',
        new_value: t.value,
        issue_id: cur ? cur.id : '',
        issue_title: cur ? cur.title : ''
      }).then(function (r) {
        S.report = r;
        if (S.edit.leftDocId === t.dataset.eparaFid) loadEditPane('left', S.edit.leftDocId, { page: S.edit.leftPage, keepScroll: true });
        if (S.edit.rightDocId === t.dataset.eparaFid) loadEditPane('right', S.edit.rightDocId, { page: S.edit.rightPage, keepScroll: true });
        toast(pKind === 'pdf_para' ? 'Абзац PDF обновлён в черновике (сохранится в .docx).' : 'Абзац Word обновлён в черновике.');
      }).catch(fail);
    }
  });
  document.addEventListener('focusout', function (e) {
    if (e.target && e.target.id === 'active-ed-input') submitCellEdit(e.target);
  });
  document.addEventListener('mousedown', function (e) {
    var handle = e.target.closest && e.target.closest('[data-split-drag]');
    if (!handle) return;
    var split = handle.closest('.docs-split');
    if (!split) return;
    e.preventDefault();
    var leftPane = split.querySelector('[data-edit-pane="left"]');
    var rightPane = split.querySelector('[data-edit-pane="right"]');
    if (!leftPane || !rightPane) return;
    handle.classList.add('dragging');
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    function onMove(ev) {
      var rect = split.getBoundingClientRect();
      if (!rect.width) return;
      var pct = Math.max(10, Math.min(90, Math.round(((ev.clientX - rect.left) / rect.width) * 100)));
      S.edit.splitPct = pct;
      leftPane.style.flex = '0 0 calc(' + pct + '% - 5px)';
      rightPane.style.flex = '1 1 calc(' + (100 - pct) + '% - 5px)';
    }
    function onUp() {
      handle.classList.remove('dragging');
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      drawEditView();
    }
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  });
  document.addEventListener('dblclick', function (e) {
    if (e.target.closest && e.target.closest('[data-split-drag]')) {
      S.edit.splitPct = 50;
      drawEditView();
    }
  });
  document.addEventListener('input', function (e) {
    if (e.target && e.target.id === 'active-ed-input') autosizeEditTextarea(e.target);
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeCtxMenu();
    if (e.target && e.target.id === 'active-ed-input') {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitCellEdit(e.target); }
      else if (e.key === 'Escape') { S.edit.editingCell = null; drawEditView(); }
      return;
    }
    var row = e.target.closest && e.target.closest('#rows tr[data-row]');
    if (!row || (e.target.matches && e.target.matches('input'))) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(row.dataset.row); panel(true); }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      var next = e.key === 'ArrowDown' ? row.nextElementSibling : row.previousElementSibling;
      if (next && next.dataset.row) { next.focus(); select(next.dataset.row); }
    }
  });
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (f.dataset && f.dataset.qty) { e.preventDefault(); decide({ type: 'qty', uid: f.dataset.qty, value: f.querySelector('input').value }, 'Количество сохранено, отчёт пересчитан.'); }
    else if (f.id === 'u-ask-form') {
      e.preventDefault();
      var uInp = $('u-ask-input');
      var uBtn = f.querySelector('button');
      var uq = uInp.value.trim();
      if (!uq || S.busy) return;
      uInp.value = '';
      S.busy = true;
      uInp.disabled = true;
      if (uBtn) { uBtn.disabled = true; uBtn.innerHTML = '<span class="spin" aria-hidden="true"></span>'; }
      var stream = $('u-chat-stream');
      if (stream) {
        stream.insertAdjacentHTML('beforeend',
          '<div class="u-chat-bubble user"><small>Вы</small><br>' + esc(uq) + '</div>' +
          '<div class="u-chat-bubble ai" id="u-chat-thinking"><small class="muted">ИИ-аналитик</small><br><span class="spin" aria-hidden="true" style="margin-right:6px"></span>Ищу в документах и готовлю ответ…</div>');
        stream.scrollTop = stream.scrollHeight;
      }
      api('ask', null, uq).then(function (r) {
        S.busy = false;
        show(r);
        var st = $('u-chat-stream');
        if (st) st.scrollTop = st.scrollHeight;
      }).catch(function (err) {
        S.busy = false;
        uInp.disabled = false;
        if (uBtn) { uBtn.disabled = false; uBtn.textContent = 'Отправить'; }
        var th = $('u-chat-thinking');
        if (th) th.remove();
        fail(err);
      });
    } else if (f.id === 'ask') {
      e.preventDefault();
      var q = $('question').value.trim();
      if (!q || S.busy) return;
      $('question').value = '';
      var id = S.selected;
      waiting(q, function () { return api('ask', id, q); });
    } else if (f.id === 'settings-form') {
      e.preventDefault();
      api('save_settings', formValues()).then(function (s) { S.settings = s; $('settings').close(); drawFiles(); toast('Настройки сохранены.'); }).catch(fail);
    }
  });
  $('settings-form').addEventListener('change', toggleProvider);
  $('find').addEventListener('input', function () { S.query = this.value.trim(); drawRows(); });
  if ($('u-task')) $('u-task').addEventListener('input', drawUniversalFiles);

  var _dragDepth = 0;
  var _dropTimer = null;
  function closeCtxMenu() {
    var m = $('ctx-menu');
    if (m) { m.hidden = true; m.innerHTML = ''; }
  }
  function openHistCtxMenu(x, y, id, title) {
    var m = $('ctx-menu');
    if (!m) return;
    m.innerHTML =
      '<button type="button" class="ctx-item" data-ctx-open="' + esc(id) + '">Открыть проверку</button>' +
      '<button type="button" class="ctx-item danger" data-ctx-del="' + esc(id) + '" data-ctx-title="' + esc(title || '') + '">Удалить из истории</button>';
    m.hidden = false;
    var vw = window.innerWidth || 1280, vh = window.innerHeight || 720;
    var rect = m.getBoundingClientRect();
    m.style.left = Math.max(8, Math.min(x, vw - rect.width - 8)) + 'px';
    m.style.top = Math.max(8, Math.min(y, vh - rect.height - 8)) + 'px';
  }
  document.addEventListener('contextmenu', function (e) {
    var item = e.target.closest && e.target.closest('.rail-hist-item[data-open]');
    if (!item) { closeCtxMenu(); return; }
    e.preventDefault();
    openHistCtxMenu(e.clientX, e.clientY, item.dataset.open, item.querySelector('strong') ? item.querySelector('strong').textContent : '');
  });
  document.addEventListener('click', function (e) {
    var m = $('ctx-menu');
    if (!m || m.hidden) return;
    var openBtn = e.target.closest && e.target.closest('[data-ctx-open]');
    if (openBtn) {
      var oid = openBtn.dataset.ctxOpen;
      closeCtxMenu();
      api('history_open', oid).then(function (r) { S.selected = null; S.filter = 'all'; show(r); }).catch(fail);
      return;
    }
    var delBtn = e.target.closest && e.target.closest('[data-ctx-del]');
    if (delBtn) {
      var did = delBtn.dataset.ctxDel;
      var wasCurrent = S.report && S.report.id === did;
      closeCtxMenu();
      api('history_delete', did).then(function (list) {
        S.history = list || [];
        if (wasCurrent) {
          S.report = null;
          $('object').textContent = 'Новая проверка';
          if ($('rail-report-nav')) $('rail-report-nav').hidden = true;
          screen('start');
          drawFiles();
        }
        drawRailHistory();
        if (document.body.dataset.screen === 'history') history(S.history);
        toast('Проверка удалена из истории.');
      }).catch(fail);
      return;
    }
    if (!e.target.closest('#ctx-menu')) closeCtxMenu();
  }, true);
  window.addEventListener('scroll', closeCtxMenu, true);
  window.addEventListener('resize', closeCtxMenu);

  function setDropVisual(state) {
    var dz = $('u-dropzone');
    var title = $('u-drop-title');
    var st = $('u-drop-status');
    if (dz) {
      dz.classList.toggle('drag-over', state === 'over');
      dz.classList.toggle('dropping', state === 'dropping');
    }
    if (title) title.textContent = state === 'over' ? 'Отпустите файлы, чтобы добавить их' : 'Перетащите документы';
    if (st) st.hidden = state !== 'dropping';
  }
  function syncDroppedFiles() {
    if (document.body.dataset.screen !== 'start') return;
    api('files').then(function (r) {
      if (r.dropped !== S.dropped) {
        S.dropped = r.dropped;
        S.files = r.files;
        S.ufiles = r.universal_files || [];
        clearTimeout(_dropTimer);
        setDropVisual('idle');
        drawFiles();
        var note = r.drop_note || {};
        if (note.rejected && note.rejected.length) {
          toast('Не поддерживается: ' + note.rejected.join(', ') + ' (нужны Excel, PDF или Word).', true);
        } else if (note.added > 0) {
          toast(note.added === 1 ? 'Файл добавлен.' : 'Добавлено файлов: ' + note.added + '.');
        } else if (note.duplicates && note.duplicates.length) {
          toast('Файл уже в списке: ' + note.duplicates.join(', ') + '.');
        }
      }
    }).catch(function () {});
  }
  window.__onNativeDrop = syncDroppedFiles;

  function initDragAndDrop() {
    var hasFiles = function (ev) {
      var dt = ev.dataTransfer;
      if (!dt || !dt.types) return true;
      for (var i = 0; i < dt.types.length; i++) {
        if (dt.types[i] === 'Files' || dt.types[i] === 'application/x-moz-file') return true;
      }
      return false;
    };
    document.addEventListener('dragenter', function (e) {
      if (document.body.dataset.screen !== 'start' || !hasFiles(e)) return;
      e.preventDefault();
      _dragDepth++;
      setDropVisual('over');
    });
    document.addEventListener('dragover', function (e) {
      if (document.body.dataset.screen !== 'start') return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    });
    document.addEventListener('dragleave', function (e) {
      if (document.body.dataset.screen !== 'start') return;
      _dragDepth = Math.max(0, _dragDepth - 1);
      if (_dragDepth === 0) setDropVisual('idle');
    });
    document.addEventListener('drop', function (e) {
      if (document.body.dataset.screen !== 'start') return;
      e.preventDefault();
      _dragDepth = 0;
      setDropVisual('dropping');
      clearTimeout(_dropTimer);
      _dropTimer = setTimeout(function () {
        syncDroppedFiles();
        setDropVisual('idle');
      }, 2500);
    });
  }

  function start() {
    try {
      if (localStorage.getItem('sverka_rail_collapsed') === '1' && $('rail')) $('rail').classList.add('collapsed');
    } catch (_) {}
    initDragAndDrop();
    api('bootstrap').then(function (d) {
      S.system = d.system; S.settings = d.settings; S.files = d.files; S.ufiles = d.universal_files || []; zoom(); setStartMode(S.mode); drawFiles(); refreshRailHistory();
      if (S.settings.provider === 'gigachat' && !S.settings.gigachat_key_configured && !S.settings.setup_done && !d.progress.running && !d.report) setup();
      if (S.system === 'linux') $('wait-note').textContent = 'о конце проверки придёт уведомление.';
      panel(true);
      if (d.progress.running) watch(); else if (d.report) show(d.report); else screen('start');
      // Редкий резервный опрос на случай, если событие от Python пришло до загрузки коллбэка
      setInterval(syncDroppedFiles, 1500);
    }).catch(fail);
  }
  if (window.pywebview && window.pywebview.api && window.pywebview.api.bootstrap) start();
  else window.addEventListener('pywebviewready', start);
})();
