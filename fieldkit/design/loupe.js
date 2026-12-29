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
      fold.addEventListener("keydown", (event) => {
        if (
          !fold.open ||
          event.altKey ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey
        )
          return;
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        const focus = event.target.closest(".loupe-strip, .loupe-slide");
        show(current + (event.key === "ArrowRight" ? 1 : -1), focus);
      });
    }
  },
);
