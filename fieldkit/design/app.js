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
