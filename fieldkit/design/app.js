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
    const byHand = () => window.prompt(button.textContent, text);
    if (!navigator.clipboard) {
      byHand();
      return;
    }
    navigator.clipboard.writeText(text).then(() => {
      button.textContent = button.dataset.done;
    }, byHand);
  }
});
