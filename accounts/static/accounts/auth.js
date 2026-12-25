(function () {
  document.querySelectorAll(".pw button").forEach(function (b) {
    var input = b.parentNode.querySelector("input");
    b.hidden = false;
    b.addEventListener("click", function () {
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      b.textContent = show ? "Hide" : "Show";
      b.setAttribute("aria-label", show ? "Hide password" : "Show password");
      input.focus();
    });
  });

  document.querySelectorAll("form[data-busy]").forEach(function (f) {
    f.addEventListener("submit", function () {
      var b = f.querySelector("button[type=submit]");
      b.disabled = true;
      b.textContent = f.dataset.busy;
    });
  });
  // back button restores the page
  window.addEventListener("pageshow", function (e) { if (e.persisted) location.reload(); });

  var link = document.getElementById("link");
  if (!link) return;
  function show(name) {
    link.querySelectorAll("[data-state]").forEach(function (el) { el.hidden = el.dataset.state !== name; });
  }
  var hash = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  if (hash.get("token") && link.querySelector("[data-state=invite]")) {
    link.querySelector("[name=token]").value = hash.get("token");
    show("invite");
  } else if (link.dataset.start) {
    show(link.dataset.start);
  }
})();
