// IT queue filters (owner: Sifiso).
// Applies the Priority and Assignee dropdowns as soon as they change, so the
// Apply button can be hidden. Without JavaScript the button stays and works.
(function () {
  var form = document.getElementById("queue-filters");
  if (!form) return;
  form.classList.add("filters--live");
  form.querySelectorAll("select").forEach(function (select) {
    select.addEventListener("change", function () { form.submit(); });
  });
})();
