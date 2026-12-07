// "Copy codes" button on the backup codes page (owner: Sifiso).
// Any <button data-copy-codes="list-id" hidden> becomes visible and copies the list's codes,
// one per line. Without JavaScript (or clipboard access) the button stays hidden and people
// copy the codes by hand. The codes are never sent anywhere or stored by this script.
(function () {
    if (!navigator.clipboard) return;
    document.querySelectorAll("[data-copy-codes]").forEach(function (button) {
        var list = document.getElementById(button.getAttribute("data-copy-codes"));
        if (!list) return;
        var status = button.parentNode.querySelector("[role=status]");
        button.hidden = false;
        button.addEventListener("click", function () {
            var codes = Array.prototype.map.call(list.querySelectorAll("code"), function (code) {
                return code.textContent.trim();
            });
            navigator.clipboard.writeText(codes.join("\n")).then(
                function () {
                    if (status) status.textContent = "Copied. Paste them somewhere safe.";
                },
                function () {
                    if (status) status.textContent = "Couldn't copy. Please copy the codes by hand.";
                }
            );
        });
    });
})();
