// IT actions panel on the ticket page (owner: Sifiso).
// Shows the resolution note only when "Resolved" is picked, and the closing
// warning only when "Closed" is picked. Without JavaScript both stay visible,
// and the server still refuses a resolve without a note.
(function () {
    var form = document.querySelector("[data-status-form]");
    if (!form) return;
    var select = form.querySelector("select[name='status']");
    var parts = form.querySelectorAll("[data-show-for]");
    var note = form.querySelector("textarea[name='resolution_note']");

    function update() {
        var chosen = select.value;
        parts.forEach(function (part) {
            part.hidden = part.getAttribute("data-show-for") !== chosen;
        });
        // The browser asks for the note before sending, instead of a round trip
        if (note) note.required = chosen === "RESOLVED";
    }

    select.addEventListener("change", update);
    update();
})();
