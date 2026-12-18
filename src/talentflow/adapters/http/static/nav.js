// On narrow screens the rail is a drawer: the top bar's menu button opens it, and Escape, the
// backdrop or a link inside it closes it. Wide screens never read data-nav-open.
const toggle = document.querySelector(".nav-toggle");
const shell = document.querySelector(".shell");
const rail = document.getElementById("rail");

function setOpen(open) {
  shell.toggleAttribute("data-nav-open", open);
  toggle.setAttribute("aria-expanded", String(open));
  toggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
  if (open) rail.querySelector("a")?.focus();
}

if (toggle && shell && rail) {
  toggle.addEventListener("click", () => setOpen(!shell.hasAttribute("data-nav-open")));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && shell.hasAttribute("data-nav-open")) {
      setOpen(false);
      toggle.focus();
    }
  });
  document.addEventListener("click", (event) => {
    if (!shell.hasAttribute("data-nav-open")) return;
    if (event.target.closest(".nav-toggle")) return;
    if (!rail.contains(event.target) || event.target.closest("a")) setOpen(false);
  });
}
