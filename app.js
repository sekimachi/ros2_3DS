// ros2_3DS 補助スクリプト。JSが無効でも通常送信で動く。
(function () {
  function $(id) { return document.getElementById(id); }
  var snapMode = document.body.className.indexOf("scroll") < 0;
  function snap() { try { window.scrollTo(40, 220); } catch (e) {} }
  function snapSoon() {
    if (!snapMode) return;
    snap();
    setTimeout(snap, 20);
    setTimeout(snap, 60);
  }
  function fit() {
    if (!snapMode) { return; }
    var b = document.body, lvl = 0;
    b.className = b.className.replace(/\s*t\d/g, "");
    while (lvl < 2 && ($("top").scrollHeight > 220 || $("bottom").scrollHeight > 212)) {
      lvl++; b.className += " t" + lvl;
    }
    snap();
  }
  if (snapMode) { setInterval(snap, 50); snap(); }
  function tags(el, t) { return el.getElementsByTagName(t); }
  function each(list, fn) { for (var i = 0; i < list.length; i++) fn(list[i]); }
  // 送信結果は上画面のログに1行ずつ積む (新しい行は下、古い行は上へ流れる)
  var logLines = [];
  function escHtml(t) {
    return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }
  function renderLog() {
    var el = $("result");
    if (!el) return;
    el.innerHTML = logLines.join("<br>");
    el.style.display = logLines.length ? "" : "none";
    fit();
  }
  function pushLog(text) {
    logLines.push(escHtml(text));
    while (logLines.length > 4) logLines.shift();
    renderLog();
    return logLines.length - 1;
  }
  function replaceLog(i, text) {
    if (i >= 0 && i < logLines.length) logLines[i] = escHtml(text);
    else logLines.push(escHtml(text));
    while (logLines.length > 4) logLines.shift();
    renderLog();
  }
  function setStatus(text, form) { pushLog(text); }
  function formName(form) {
    for (var i = 0; i < form.elements.length; i++) {
      var el = form.elements[i];
      if (el.type === "hidden" && (el.name === "topic" || el.name === "service")) return el.value;
    }
    return "";
  }
  (function () {
    var el = $("result");
    if (el && el.innerHTML) {
      var parts = el.innerHTML.split(/<br\s*\/?>/i);
      for (var i = 0; i < parts.length; i++) if (parts[i]) logLines.push(parts[i]);
    }
  })();
  function setConn(t) { var e = $("conn"); if (e && e.innerHTML !== t) e.innerHTML = t; }
  function isNum(s) {
    s = String(s).replace(/^\s+|\s+$/g, "");
    return s !== "" && !isNaN(Number(s));
  }
  function validate(form) {
    var inputs = tags(form, "input");
    for (var i = 0; i < inputs.length; i++) {
      var kind = inputs[i].getAttribute("data-kind"), v = inputs[i].value;
      var bad = kind === "number" ? !isNum(v)
        : kind === "numbers" && v.split(",").some(function (p) {
            return p.replace(/^\s+|\s+$/g, "") !== "" && !isNum(p);
          });
      if (bad) { setStatus("数字で入れてね: " + inputs[i].name, form); return false; }
    }
    return true;
  }
  function formQuery(form) {
    var parts = [];
    for (var i = 0; i < form.elements.length; i++) {
      var el = form.elements[i];
      if (el.name && el.type !== "submit" && el.type !== "button") {
        parts.push(encodeURIComponent(el.name) + "=" + encodeURIComponent(el.value));
      }
    }
    return parts.join("&");
  }
  function sendPlain(url, form, fallback, done, pending) {
    try {
      var xhr = new XMLHttpRequest();
      xhr.open("GET", url, true);
      xhr.onreadystatechange = function () {
        if (xhr.readyState === 4) {
          if (xhr.status === 200) {
            replaceLog(pending, xhr.responseText || (formName(form) + "を送りました！"));
            if (done) done();
          }
          else fallback();
        }
      };
      xhr.onerror = fallback;
      xhr.send(null);
      return true;
    } catch (e) { return false; }
  }
  function setEnabled(form, on) {
    for (var i = 0; i < form.elements.length; i++) {
      if (form.elements[i].type === "submit") form.elements[i].disabled = !on;
    }
  }
  each(tags(document, "form"), function (form) {
    form.onsubmit = function () {
      if (!validate(form)) return false;
      var pending = pushLog(formName(form) + "を送信中...");
      setEnabled(form, false);
      var sent = sendPlain(form.action + "?" + formQuery(form) + "&plain=1", form,
        function () { setEnabled(form, true); form.submit(); },
        function () { setEnabled(form, true); }, pending);
      if (!sent) setEnabled(form, true);
      return !sent;
    };
  });
  // 選択枠はブラウザ標準のフォーカス枠だけを使う (JS側の枠は持たない)。
  // 3DSブラウザは下画面だけを操作範囲として扱うため、操作する欄は
  // すべて下画面に置く (上画面は表示専用: 名前・種別・送信結果)。
  // プルダウンを変えると操作欄がその場で切り替わる (画面切替は無い)。
  function focusEl(el) {
    if (el) { try { el.focus(); } catch (e) {} }
    snapSoon();
  }
  function switchPanel(id) {
    each(tags(document, "section"), function (p) { p.style.display = p.id === id ? "" : "none"; });
    var ts = $("topicSelect");
    if (ts) {
      ts.value = id;
      for (var i = 0; i < ts.options.length; i++) {
        if (ts.options[i].value === id) { ts.selectedIndex = i; break; }
      }
      var opt = ts.options[ts.selectedIndex];
      if (opt) {
        var k = $("kind"), nm = $("selName");
        if (k) k.innerHTML = opt.getAttribute ? (opt.getAttribute("data-kind") || "") : "";
        if (nm) nm.innerHTML = opt.text || opt.textContent || "";
      }
    }
    fit();
  }
  if ($("topicSelect")) $("topicSelect").onchange = function () { switchPanel(this.value); };
  document.onkeydown = function () { snapSoon(); };
  document.onkeyup = function () { snapSoon(); };
  fit();
  if ($("topicSelect")) {
    switchPanel($("topicSelect").value);
    focusEl($("topicSelect"));
  }
  setInterval(function () {
    try {
      var xhr = new XMLHttpRequest();
      xhr.open("GET", "/mini", true);
      xhr.onreadystatechange = function () {
        if (xhr.readyState === 4) setConn(xhr.status === 200 ? "接続成功" : "切断");
      };
      xhr.onerror = function () { setConn("切断"); };
      xhr.send(null);
    } catch (e) {}
  }, 3000);
})();
