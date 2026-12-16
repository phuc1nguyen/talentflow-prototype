const bar = document.querySelector("[data-proto-bar]");
const typing = "input, textarea, select, [contenteditable]:not([contenteditable='false'])";

document.addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.target.closest?.(typing)) return;
  const link = {
    ArrowLeft: bar?.querySelector("[data-proto-prev]"),
    ArrowRight: bar?.querySelector("[data-proto-next]"),
    Escape: document.querySelector("[data-drawer-close]"),
  }[event.key];
  if (link) location.assign(link.href);
});

const account = bar?.querySelector("[data-proto-account]");
if (account) {
  account.addEventListener("change", () => account.form.submit());
  bar.querySelector("[data-proto-go]").hidden = true;
}
