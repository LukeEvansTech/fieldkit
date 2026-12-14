// A filter form applies itself when a choice changes; typed fields still wait for Apply or Enter.
document.addEventListener("change", (event) => {
  const form = event.target.closest("form.filters");
  if (
    form &&
    form.method === "get" &&
    event.target.matches("select, input[type=checkbox], input[type=radio]")
  ) {
    form.requestSubmit();
  }
});

// A button with data-confirm asks first; one with data-copy puts its text on the clipboard.
document.addEventListener("click", (event) => {
  const button = event.target.closest(
    "button[data-confirm], button[data-copy]",
  );
  if (!button) {
    return;
  }
  if (button.dataset.confirm && !window.confirm(button.dataset.confirm)) {
    event.preventDefault();
  }
  if (button.dataset.copy !== undefined) {
    const text = button.dataset.copy;
    // Without the clipboard API: select the text in a field of its own, which keeps its lines.
    const byHand = () => {
      const shown = button.nextElementSibling;
      if (shown && shown.matches("textarea.copied")) {
        shown.select(); // a second press does not add a second field
        return;
      }
      const field = document.createElement("textarea");
      field.className = "input copied";
      field.readOnly = true;
      field.value = text;
      field.setAttribute("aria-label", button.textContent);
      button.after(field);
      field.select();
      if (document.execCommand("copy")) {
        field.remove();
        button.textContent = button.dataset.done;
      }
    };
    if (!navigator.clipboard) {
      byHand();
      return;
    }
    navigator.clipboard.writeText(text).then(() => {
      button.textContent = button.dataset.done;
    }, byHand);
  }
});

// A page that opens a link in an app on a phone (fieldkit.reddit): an iPad says it is a Mac,
// so a screen with touch goes to the app and any other to the web address.
const opening = document.querySelector("[data-open]");
if (opening) {
  location.replace(
    navigator.maxTouchPoints > 1 ? opening.dataset.open : opening.dataset.else,
  );
}
