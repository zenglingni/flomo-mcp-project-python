/* 交互脚本（原生 JS，无构建）：搜索防抖、批量勾选、删除确认、结果轮询、行展开 */
(function () {
  "use strict";

  /* 1) 搜索框：输入即过滤，300ms 防抖后提交表单 */
  var search = document.querySelector("input[data-debounce]");
  if (search) {
    var timer = null;
    search.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var form = search.form;
        if (form) form.submit();
      }, 300);
    });
  }

  /* 2) 勾选联动「批量执行（N）」 */
  var all = document.querySelector("[data-check-all]");
  var boxes = Array.prototype.slice.call(document.querySelectorAll(".ck"));
  var bulk = document.getElementById("bulkBtn");
  function syncBulk() {
    var n = boxes.filter(function (b) { return b.checked; }).length;
    if (bulk) {
      bulk.textContent = "批量执行（" + n + "）";
      bulk.disabled = n === 0;
    }
    boxes.forEach(function (b) {
      var tr = b.closest("tr");
      if (tr) tr.classList.toggle("sel", b.checked);
    });
  }
  boxes.forEach(function (b) { b.addEventListener("change", syncBulk); });
  if (all) {
    all.addEventListener("change", function () {
      boxes.forEach(function (b) { b.checked = all.checked; });
      syncBulk();
    });
  }
  if (bulk) syncBulk();

  /* 3) 破坏性操作二次确认：文案由模板写在 data-confirm 上 */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute && form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  /* 3.5) 执行模式：给所有提交到 /runs 的表单补上当前选择的 mode */
  var modeSel = document.getElementById("modeSel");
  var modeHint = document.getElementById("modeHint");
  function paintMode() {
    if (!modeSel || !modeHint) return;
    var real = modeSel.value === "real";
    modeHint.textContent = real ? "将调用真实模型，产生 token 消耗" : "结果可复现，不调用模型";
    modeHint.style.color = real ? "var(--warn)" : "";
  }
  if (modeSel) {
    modeSel.addEventListener("change", paintMode);
    paintMode();
  }
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.getAttribute) return;
    if ((form.getAttribute("action") || "").indexOf("/runs") !== 0) return;
    var field = form.querySelector('input[name="mode"]');
    if (!field) {
      field = document.createElement("input");
      field.type = "hidden";
      field.name = "mode";
      form.appendChild(field);
    }
    field.value = modeSel ? modeSel.value : "offline";
  }, true);

  /* 4) 执行中页面轮询：终态时刷新一次即停 */
  var holder = document.querySelector("[data-run-id]");
  if (holder) {
    var runId = holder.getAttribute("data-run-id");
    var status = holder.getAttribute("data-status");
    if (status === "queued" || status === "running") {
      var tick = setInterval(function () {
        fetch("/api/runs/" + runId)
          .then(function (r) { return r.json(); })
          .then(function (data) {
            var bar = document.querySelector(".progress i");
            if (bar && data.total) bar.style.width = Math.round((data.done / data.total) * 100) + "%";
            var label = document.querySelector("[data-progress-text]");
            if (label) label.textContent = "已完成 " + data.done + " / " + data.total;
            var cur = document.querySelector("[data-current]");
            if (cur) cur.textContent = data.current ? "正在执行：" + data.current.case_id + " " + data.current.name : "收尾中…";
            if (data.status !== "running" && data.status !== "queued") {
              clearInterval(tick);
              location.reload();
            }
          })
          .catch(function () { /* 网络抖动忽略，下一次轮询继续 */ });
      }, 1000);
    }
  }

  /* 5) 结果行展开：同一时间只展开一条 */
  document.addEventListener("click", function (e) {
    var row = e.target.closest("tr[data-acc]");
    if (!row) return;
    var panel = row.nextElementSibling;
    if (!panel || !panel.classList.contains("detail-row")) return;
    var opening = panel.hidden;
    document.querySelectorAll(".detail-row").forEach(function (p) { p.hidden = true; });
    document.querySelectorAll("tr[data-acc]").forEach(function (r) { r.classList.remove("sel"); });
    if (opening) {
      panel.hidden = false;
      row.classList.add("sel");
    }
  });
})();
