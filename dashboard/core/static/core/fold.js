// Long Kanban cells fold behind a button. An opened cell is remembered in localStorage, keyed by app row and column,
// and reapplied right after each htmx swap (before paint) and on load.
(function () {
  var PREFIX = "fold:";
  function get(key) { try { return localStorage.getItem(PREFIX + key) === "1"; } catch (e) { return false; } }
  function put(key, open) {
    try { if (open) localStorage.setItem(PREFIX + key, "1"); else localStorage.removeItem(PREFIX + key); } catch (e) {}
  }
  function show(button, open) {
    var cell = document.getElementById(button.getAttribute("aria-controls"));
    if (!cell) return;
    var cards = cell.querySelectorAll("article[data-folded]");
    for (var i = 0; i < cards.length; i++) cards[i].hidden = !open;
    button.setAttribute("aria-expanded", open ? "true" : "false");
    if (!button.hasAttribute("data-label")) button.setAttribute("data-label", button.textContent);
    button.textContent = open ? "Show fewer" : button.getAttribute("data-label");
  }
  function apply(root) {
    var buttons = (root || document).querySelectorAll("button[data-fold]");
    for (var i = 0; i < buttons.length; i++) if (get(buttons[i].dataset.fold)) show(buttons[i], true);
  }
  document.addEventListener("click", function (e) {
    var button = e.target.closest && e.target.closest("button[data-fold]");
    if (!button) return;
    var open = button.getAttribute("aria-expanded") !== "true";
    show(button, open);
    put(button.dataset.fold, open);
  });
  document.addEventListener("htmx:afterSwap", function (e) { apply(); });
  apply();
})();
