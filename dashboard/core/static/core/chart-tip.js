// Chart tooltips: builds the DOM with textContent from each mark's data-tip JSON. Focus shows what hover shows.
(function () {
  var tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  document.body.appendChild(tip);
  function el(tag, text, parent) {
    var e = document.createElement(tag);
    if (text) e.textContent = text;
    parent.appendChild(e);
    return e;
  }
  function show(e) {
    var g = e.target.closest && e.target.closest("[data-tip]");
    if (!g) return;
    var d = JSON.parse(g.getAttribute("data-tip"));
    tip.replaceChildren();
    el("b", d.t, tip);
    d.r.forEach(function (r) {
      var row = el("div", "", tip);
      var sw = el("i", "", row);
      if (r[2]) sw.style.background = r[2];
      el("span", r[0] + " " + r[1], row);
    });
    var b = g.getBoundingClientRect();
    tip.hidden = false;
    tip.style.left = Math.max(4, Math.min(innerWidth - tip.offsetWidth - 4, b.left + b.width / 2 - tip.offsetWidth / 2)) + "px";
    tip.style.top = Math.max(4, b.top + scrollY - tip.offsetHeight - 6) + "px";
  }
  function hide() { tip.hidden = true; }
  document.addEventListener("mouseover", show);
  document.addEventListener("focusin", show);
  document.addEventListener("mouseout", hide);
  document.addEventListener("focusout", hide);
})();
