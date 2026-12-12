// Client-side filter + sort for the openings table. No dependencies / CDN so
// the dashboard works fully offline.
(function () {
  "use strict";

  var table = document.getElementById("openings");
  if (!table) return;
  var tbody = table.tBodies[0];
  var rows = Array.prototype.slice.call(tbody.rows);
  var search = document.getElementById("search");
  var selects = Array.prototype.slice.call(
    document.querySelectorAll("select[data-filter]")
  );
  var toggleNew = document.getElementById("toggle-new");
  var toggleClosing = document.getElementById("toggle-closing");
  var togglePay = document.getElementById("toggle-pay");
  var countEl = document.getElementById("visible-count");
  var emptyEl = document.getElementById("empty");

  function applyFilters() {
    var q = (search.value || "").trim().toLowerCase();
    var visible = 0;
    rows.forEach(function (row) {
      var show = true;
      if (q && row.dataset.search.indexOf(q) === -1) show = false;
      selects.forEach(function (sel) {
        var want = sel.value;
        if (show && want && row.dataset[sel.dataset.filter] !== want) show = false;
      });
      if (show && toggleNew.checked && row.dataset.is_new !== "1") show = false;
      if (show && toggleClosing.checked && row.dataset.closing_soon !== "1") show = false;
      if (show && togglePay && togglePay.checked && row.dataset.pay !== "1") show = false;
      row.hidden = !show;
      if (show) visible++;
    });
    if (countEl) countEl.textContent = visible;
    if (emptyEl) emptyEl.hidden = visible !== 0;
  }

  var sortState = { key: null, dir: 1 };

  function cmp(a, b, key) {
    var av = a.dataset[key] || "";
    var bv = b.dataset[key] || "";
    // Empty values always sort to the bottom regardless of direction.
    if (av === "" && bv !== "") return 1;
    if (bv === "" && av !== "") return -1;
    return av < bv ? -1 : av > bv ? 1 : 0;
  }

  function sortBy(key, th) {
    sortState.dir = sortState.key === key ? -sortState.dir : 1;
    sortState.key = key;
    rows.sort(function (a, b) {
      return cmp(a, b, key) * sortState.dir;
    });
    rows.forEach(function (row) {
      tbody.appendChild(row);
    });
    Array.prototype.forEach.call(table.tHead.rows[0].cells, function (c) {
      c.classList.remove("sorted-asc", "sorted-desc");
    });
    th.classList.add(sortState.dir === 1 ? "sorted-asc" : "sorted-desc");
  }

  search.addEventListener("input", applyFilters);
  selects.forEach(function (s) { s.addEventListener("change", applyFilters); });
  toggleNew.addEventListener("change", applyFilters);
  toggleClosing.addEventListener("change", applyFilters);
  if (togglePay) togglePay.addEventListener("change", applyFilters);

  Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th) {
    var key = th.dataset.sort;
    if (!key) return;
    th.addEventListener("click", function () { sortBy(key, th); });
  });

  applyFilters();
})();
