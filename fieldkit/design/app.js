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

// A rating on the page of a mail's items (fieldkit.verdict.rate_page) is recorded in place: the
// page stays and the buttons show what is recorded. Anything else (a verdict changed elsewhere,
// a lapsed sign-in, no network) posts the form itself, as it would with no script. So does a
// form with Bad reasons: its fold's label names them, and the page draws it again.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  const button = event.submitter;
  if (
    !form.matches("[data-live] form.rating:not([data-plain])") ||
    form.querySelector("button[value^='bad:']") ||
    !button ||
    !window.fetch
  ) {
    return;
  }
  event.preventDefault();
  const body = new URLSearchParams(new FormData(form));
  body.set(button.name, button.value);
  const buttons = form.querySelectorAll("button[name=rating]");
  buttons.forEach((b) => (b.disabled = true));
  let got = null;
  try {
    const answer = await fetch(form.action, {
      method: "POST",
      body,
      headers: { Accept: "application/json" },
      redirect: "error",
    });
    // A verdict changed elsewhere (409) reloads the page through the form, so the whole
    // item is drawn again, never only its buttons.
    const said = [200, 404].includes(answer.status)
      ? await answer.json()
      : null;
    if (
      said &&
      typeof said.rating === "string" &&
      typeof said.version === "string" &&
      typeof said.said === "string"
    ) {
      got = said;
    }
  } catch {
    got = null;
  }
  buttons.forEach((b) => (b.disabled = false));
  if (!got) {
    form.dataset.plain = "1";
    form.requestSubmit(button);
    return;
  }
  form.elements.seen.value = got.version;
  buttons.forEach((b) =>
    b.setAttribute("aria-pressed", String(b.value === got.rating)),
  );
  form.closest(".item").querySelector("[data-said]").textContent = got.said;
});
