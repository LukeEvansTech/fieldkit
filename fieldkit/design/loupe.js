// A fresh result set replaces the whole element. Keep the fold, never an
// index from another search. Without this upgrade each thumbnail is a link.
window.customElements.define(
  "fk-loupe",
  class extends window.HTMLElement {
    connectedCallback() {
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
      this.step = (by, from) => {
        if (fold.open)
          show(current + by, from?.closest(".loupe-strip, .loupe-slide"));
        return fold.open;
      };
    }
  },
);

// Left and Right step the preview from anywhere on its page. One listener for the page, as a
// fresh result set replaces the element. app.js says which presses count (arrowStep).
document.addEventListener("keydown", (event) => {
  const by = window.arrowStep(event);
  if (!by || document.querySelector(":popover-open, dialog[open]")) return;
  // A focused table too wide for the page scrolls sideways instead.
  const wide = event.target.closest(".scroll");
  if (wide && wide.scrollWidth > wide.clientWidth) return;
  const loupe =
    event.target.closest("fk-loupe") ?? document.querySelector("fk-loupe");
  if (loupe?.step?.(by, event.target)) event.preventDefault();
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
