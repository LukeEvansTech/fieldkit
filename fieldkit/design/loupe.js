// A fresh result set replaces the whole element. Keep the fold, never an
// index from another search. Without this upgrade each thumbnail is a link.
window.customElements.define(
  "fk-loupe",
  class extends window.HTMLElement {
    connectedCallback() {
      // The whole-photo preview is no taller than the window leaves under what is above it.
      // A page's head varies (a search, a note), so loupe.css reads the measure taken here,
      // and again whenever the page changes size: a search's status line, the sidebar folded.
      if (this.matches(".loupe-whole")) {
        const measure = () =>
          this.style.setProperty(
            "--loupe-above",
            `${Math.round(this.getBoundingClientRect().top + window.scrollY)}px`,
          );
        measure();
        // Every box around it: the body keeps the window's height while the page fits in it,
        // so a change above the preview may only show in a nearer one.
        // In the next frame: the write resizes the boxes being reported on.
        this.fit ??= new ResizeObserver(() =>
          window.requestAnimationFrame(measure),
        );
        for (let box = this.parentElement; box; box = box.parentElement)
          this.fit.observe(box);
      }
      if (this.ready) return;
      const fold = this.querySelector("details");
      const links = Array.from(this.querySelectorAll(".loupe-strip a"));
      const slides = this.querySelectorAll(".loupe-slide");
      const key = "fk-loupe:" + window.location.pathname;
      try {
        fold.open = window.sessionStorage.getItem(key) !== "closed";
      } catch {
        // Browsing without storage still works.
      }
      fold.addEventListener("toggle", () => {
        if (!this.isConnected) return;
        try {
          window.sessionStorage.setItem(key, fold.open ? "open" : "closed");
        } catch {
          // The browser may refuse storage writes independently of reads.
        }
      });
      // A broken front image must never expose another record's art as its own.
      for (const image of this.querySelectorAll("img")) {
        const discard = () => {
          const target = image.matches(".loupe-photo")
            ? image.parentElement
            : image;
          target.hidden = true;
        };
        if (image.complete && !image.naturalWidth) discard();
        else image.addEventListener("error", discard, { once: true });
      }
      // G and B press the open record's Good and Bad, and Enter opens it.
      this.press = (key) => {
        if (!fold.open) return false;
        const target = this.querySelector(
          ".loupe-slide:not([hidden]) " +
            ({ g: "button[value=good]", b: "button[value=bad]" }[key] ??
              "h2 a"),
        );
        target?.click();
        return Boolean(target);
      };
      // A rating sends the record's place and comes back to it (#at3), once: a later search
      // must open on its own first result, so the place goes even when one record is left.
      // A preview that takes no rating leaves it for the one that does.
      const at =
        this.querySelector("form.rating") &&
        /^#at(\d+)$/.exec(window.location.hash);
      if (at) {
        window.history.replaceState(
          null,
          "",
          window.location.pathname + window.location.search,
        );
      }
      this.ready = true;
      if (links.length < 2) return;

      let current = 0;
      const show = (next, focus) => {
        slides[current].hidden = true;
        links[current].removeAttribute("aria-current");
        current = (next + links.length) % links.length;
        slides[current].hidden = false;
        const link = links[current];
        link.setAttribute("aria-current", "true");
        this.querySelector(".loupe-position").textContent = current + 1;
        if (focus) link.focus({ preventScroll: true });
        const strip = link.parentElement;
        strip.scrollLeft =
          link.offsetLeft - (strip.clientWidth - link.offsetWidth) / 2;
      };

      links.forEach((link, index) => {
        link.addEventListener("click", (event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
            return;
          event.preventDefault();
          show(index, false);
        });
      });
      this.querySelectorAll("[data-step]").forEach((button) => {
        button.addEventListener("click", () => {
          show(current + Number(button.dataset.step), false);
        });
      });
      if (at) show(Math.min(Number(at[1]), links.length - 1), false);
      this.step = (by, from) => {
        if (fold.open)
          show(current + by, from?.closest(".loupe-strip, .loupe-slide"));
        return fold.open;
      };
    }

    disconnectedCallback() {
      this.fit?.disconnect();
    }
  },
);

// The place a rating came back to is for the page as it loaded. With no preview left to take it
// (the last record was rated away) it must not wait for the next search.
if (/^#at\d+$/.test(window.location.hash)) {
  window.history.replaceState(
    null,
    "",
    window.location.pathname + window.location.search,
  );
}

// Left and Right step the preview from anywhere on its page. One listener for the page, as a
// fresh result set replaces the element. app.js says which presses count (arrowStep).
document.addEventListener("keydown", (event) => {
  const by = window.arrowStep(event);
  if (!by || elsewhere(event.target)) return;
  const loupe =
    event.target.closest("fk-loupe") ?? document.querySelector("fk-loupe");
  if (loupe?.step?.(by, event.target)) event.preventDefault();
});

// Where the preview's keys are not its own: under an open photo or dialog, and in a focused
// table too wide for the page, which scrolls sideways instead.
function elsewhere(target) {
  const wide = target.closest(".scroll");
  return Boolean(
    document.querySelector(":popover-open, dialog[open]") ||
    (wide && wide.scrollWidth > wide.clientWidth),
  );
}

// The keys of loupe's whole=, which shows them. A key typed in a field, with a modifier or held
// down is left alone, and Enter on a link or button stays that control's own.
document.addEventListener("keydown", (event) => {
  const key = { g: "g", G: "g", b: "b", B: "b", Enter: "Enter" }[event.key];
  if (
    !key ||
    event.repeat ||
    event.defaultPrevented ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.target.closest(
      "input, textarea, select, [contenteditable]" +
        (key === "Enter" ? ", a, button, summary" : ""),
    ) ||
    elsewhere(event.target)
  ) {
    return;
  }
  // The preview the arrows step: the keys are that one's, and a plain one has none.
  const loupe =
    event.target.closest("fk-loupe") ?? document.querySelector("fk-loupe");
  if (loupe?.matches(".loupe-whole") && loupe.press?.(key))
    event.preventDefault();
});

// A swipe across the open record steps it. The strip scrolls by itself, and on a page pinched
// larger the finger pans.
window.onSwipe(
  (target) => {
    const loupe = target.closest(".loupe-slide")?.closest("fk-loupe");
    return loupe?.step && !(window.visualViewport?.scale > 1) && loupe;
  },
  (loupe, by) => loupe.step(by),
);
