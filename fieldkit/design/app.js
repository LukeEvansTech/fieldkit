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

// A click on an enlarged picture zooms in on that spot, and the next shows it whole again.
// Zoomed in, it scrolls, and a mouse drags it. With no script the click shuts it.
document.addEventListener(
  "beforetoggle", // does not bubble
  (event) => {
    const button = event.target.querySelector(".zoom-pop > .zoom-out");
    if (button) {
      button.setAttribute("aria-pressed", "false");
      button.setAttribute(
        "aria-label",
        button.getAttribute("aria-label").replace(/^Close /, "Zoom in on "),
      );
    }
  },
  true,
);
let drag = null;
document.addEventListener("pointerdown", (event) => {
  const pop = event.target.closest(".zoom-out[aria-pressed=true]")?.parentNode;
  drag = pop &&
    event.pointerType === "mouse" &&
    event.button === 0 && {
      pop,
      x: event.clientX + pop.scrollLeft,
      y: event.clientY + pop.scrollTop,
      from: [event.clientX, event.clientY],
      moved: false,
    };
});
document.addEventListener("pointermove", (event) => {
  if (!drag || !(event.buttons & 1)) {
    return;
  }
  const [x, y] = drag.from;
  drag.moved ||= Math.hypot(event.clientX - x, event.clientY - y) > 4;
  if (drag.moved) {
    drag.pop.scrollTo(drag.x - event.clientX, drag.y - event.clientY);
  }
});
document.addEventListener("dragstart", (event) => {
  if (event.target.closest?.(".zoom-out")) {
    event.preventDefault(); // the browser would drag the image file
  }
});
document.addEventListener("click", (event) => {
  const button = event.target.closest(".zoom-out[aria-pressed]");
  if (!button) {
    return;
  }
  event.preventDefault();
  if (event.detail && drag?.moved) {
    return; // the end of a drag
  }
  // A key press has no position (detail 0): zoom in on the middle.
  const box = button.getBoundingClientRect();
  const x = event.detail ? (event.clientX - box.left) / box.width : 0.5;
  const y = event.detail ? (event.clientY - box.top) / box.height : 0.5;
  const pop = button.parentNode;
  button.setAttribute(
    "aria-pressed",
    String(button.getAttribute("aria-pressed") === "false"),
  );
  pop.scrollTo(
    pop.scrollWidth * x - pop.clientWidth / 2,
    pop.scrollHeight * y - pop.clientHeight / 2,
  );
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

// Keep the selected page in view without moving the document or taking focus.
function showTabs(tabs) {
  const current = tabs.querySelector("[aria-current]");
  const earlier = document.createElement("button");
  const later = document.createElement("button");
  const bar = document.createElement("div");
  bar.className = "tab-bar";
  tabs.before(bar);
  bar.append(earlier, tabs, later);
  for (const button of [earlier, later]) {
    const back = button === earlier;
    button.type = "button";
    button.className = "tab-step";
    button.textContent = back ? "‹" : "›";
    button.setAttribute("aria-label", back ? "Earlier tabs" : "Later tabs");
    button.addEventListener("click", () => {
      tabs.scrollLeft += (back ? -1 : 1) * tabs.clientWidth * 0.8;
    });
  }
  function edges() {
    earlier.disabled = tabs.scrollLeft < 1;
    later.disabled = tabs.scrollWidth - tabs.clientWidth - tabs.scrollLeft < 1;
  }
  let manual = tabs.scrollLeft !== 0;
  const moved = () => {
    manual = true;
  };
  for (const event of ["pointerdown", "wheel", "keydown", "focusin"]) {
    bar.addEventListener(event, moved);
  }
  function fit() {
    const last = tabs.lastElementChild;
    const width = last
      ? last.getBoundingClientRect().right -
        tabs.firstElementChild.getBoundingClientRect().left
      : 0;
    const fits = width <= bar.clientWidth;
    earlier.hidden = later.hidden = fits;
    if (current && !manual && !fits) {
      const link = current.getBoundingClientRect();
      const box = tabs.getBoundingClientRect();
      if (link.left < box.left || link.right > box.right) {
        tabs.scrollLeft += link.left - box.left - (box.width - link.width) / 2;
      }
    }
    edges();
  }
  tabs.addEventListener("scroll", edges);
  fit();
  window.addEventListener("resize", fit);
  if (window.ResizeObserver) {
    const sizes = new ResizeObserver(fit);
    sizes.observe(bar);
    for (const link of tabs.children) {
      sizes.observe(link);
    }
  }
}
document.querySelectorAll(".top > .tabs").forEach(showTabs);

// A click on a column's name sorts the table by it, and a second click reverses it. Only the rows
// on the page move, each inside its own group.
const UNITS = { s: 1, m: 60, min: 60, h: 3600, d: 86400, b: 1 };
["kb", "mb", "gb", "tb"].forEach((unit, n) => {
  UNITS[unit] = 1000 ** (n + 1);
  UNITS[unit[0] + "ib"] = 1024 ** (n + 1);
});

// What a cell's text is worth as a date, a length of time, a size or a leading number; else NaN.
// A plain number before a word ("12 bids", but also "3 Body Problem") is one only with counts.
function worth(shown, counts = false) {
  const text = shown.replace(/(\d),(?=\d{3})/g, "$1");
  const day = text.match(
    /^(?:[A-Z][a-z]{2},? )?(\d{1,2} [A-Z][a-z]{2,8} \d{4})(?:, (\d{2}:\d{2}))?/,
  );
  if (day) {
    return Date.parse(day[1] + " " + (day[2] || "00:00") + " UTC");
  }
  if (
    /^(?:\d+(?:\.\d+)?\s*(?:d|h|min|m|s|b|[kmgt]i?b)\b\s*)+(?:ago|left)?$/i.test(
      text,
    )
  ) {
    let sum = 0;
    for (const [, n, unit] of text.matchAll(/(\d+(?:\.\d+)?)\s*([a-z]+)/gi)) {
      sum += n * UNITS[unit.toLowerCase()];
    }
    return sum;
  }
  const clock = text.match(/^(?:(\d+):)?(\d{1,2}):(\d{2})$/);
  if (clock) {
    return (clock[1] || 0) * 3600 + clock[2] * 60 + Number(clock[3]);
  }
  const number = text.match(
    /^[~≈<>≤≥]?\s*([-−+]?)\s*(?:[A-Z]{0,3}[$£€¥])?([-−+]?)(\d+(?:\.\d+)?|\.\d+)(?=$|[\s%+),;–])/,
  );
  if (
    !number ||
    (!counts &&
      !/[$£€¥]/.test(number[0]) &&
      /^\s+\p{L}/u.test(text.slice(number[0].length)))
  ) {
    return NaN;
  }
  const size = Number(number[3]);
  return /[-−]/.test(number[1] + number[2]) ? -size : size;
}

// The words a reader sees in a cell, without its controls.
function words(cell) {
  const copy = cell.cloneNode(true);
  copy
    .querySelectorAll(
      "form, button, input, select, textarea, details, [popover], .acts, .btn, .no-ph, .visually-hidden",
    )
    .forEach((el) => el.remove());
  return copy.textContent.replace(/\s+/g, " ").trim();
}

const byText = new Intl.Collator(undefined, { numeric: true }).compare;

// In order, from { text, at }: numbers when most cells are one, else words. A cell with no value
// goes last both ways, and equal cells keep their order.
function inOrder(items, down) {
  const known = items.filter(
    (i) => !/^(?:[-–—?]?|unknown|none|n\/a)$/i.test(i.text),
  );
  const counted = known.map((i) =>
    Number.isNaN(i.at) ? worth(i.text, true) : i.at,
  );
  if (!counted.some(Number.isNaN)) {
    known.forEach((i, n) => (i.at = counted[n]));
  }
  const numbers = known.filter((i) => !Number.isNaN(i.at));
  const numeric = numbers.length * 2 > known.length;
  const sorted = (numeric ? numbers : known).sort(
    (a, b) =>
      ((numeric && a.at - b.at) || byText(a.text, b.text)) * (down ? -1 : 1),
  );
  const placed = new Set(sorted);
  return [...sorted, ...items.filter((i) => !placed.has(i))];
}

function sortBy(th, down) {
  for (const body of th.closest("table").tBodies) {
    const items = [];
    for (const row of body.rows) {
      if (row.querySelector(':scope > th[scope="rowgroup"]')) {
        continue;
      }
      // A cell across the columns belongs to the row above it.
      if (items.length && row.querySelector(":scope > td[colspan]")) {
        items.at(-1).rows.push(row);
        continue;
      }
      const cell = row.cells[th.cellIndex];
      const text = cell ? words(cell) : "";
      const time = cell?.querySelector("time[datetime]");
      const dated = time && text.startsWith(words(time));
      items.push({
        rows: [row],
        text,
        at: dated ? Date.parse(time.dateTime) : worth(text),
      });
    }
    body.append(...inOrder(items, down).flatMap((i) => i.rows));
  }
  for (const other of th.parentElement.cells) {
    other.removeAttribute("aria-sort");
  }
  th.setAttribute("aria-sort", down ? "descending" : "ascending");
}

// Every table with a head, except a form's, one the server sorts (its heads are links) and one
// with spanning cells the columns cannot be read from. A column of buttons has nothing to sort.
function sortable(root) {
  for (const table of root.querySelectorAll("table:not(.form-table)")) {
    if (
      table.tHead?.rows.length !== 1 ||
      table.querySelector("thead a, thead button, thead [colspan], [rowspan]")
    ) {
      continue;
    }
    const rows = Array.from(table.tBodies, (body) => [...body.rows]).flat();
    for (const th of table.tHead.rows[0].cells) {
      if (
        !words(th) ||
        !rows.some((r) => r.cells[th.cellIndex] && words(r.cells[th.cellIndex]))
      ) {
        continue;
      }
      const button = document.createElement("button");
      button.type = "button";
      button.className = "sort";
      // The head keeps its name where a narrow page hides the button.
      th.setAttribute("aria-label", words(th));
      button.append(...th.childNodes);
      button.addEventListener("click", () =>
        sortBy(th, th.getAttribute("aria-sort") === "ascending"),
      );
      th.append(button);
    }
  }
}
sortable(document);

// Only read the server's Runs page. Editable fields stay in the
// document. Delay replacing results being read, including during a slow GET.
function followRuns(link) {
  const message = link.nextElementSibling;
  // Keep the same control (and its focus and listener) throughout polling,
  // even when a detail page included it inside its status section.
  const section = "[data-runs-panel]";
  const control = "[data-runs-refresh]";
  const row = link.closest(".row");
  const container = row.closest(section);
  if (container) {
    let outer = container;
    while (outer.parentElement.closest(section)) {
      outer = outer.parentElement.closest(section);
    }
    outer.before(row);
  }
  let busy = false;
  let timer;
  function say(text) {
    if (message.textContent !== text) {
      message.textContent = text;
    }
  }
  function reading(panel) {
    const active = document.activeElement;
    return (
      (panel.contains(active) && !active.matches("th > .sort")) ||
      panel.querySelector("details[open]")
    );
  }
  async function refresh() {
    if (busy) {
      return;
    }
    clearTimeout(timer);
    busy = true;
    let again = true;
    try {
      const answer = await fetch(link.dataset.runsRefresh, {
        cache: "no-store",
        mode: "same-origin",
        redirect: "error",
        signal: AbortSignal.timeout(15000),
      });
      if (!answer.ok) {
        throw new Error();
      }
      const next = new DOMParser().parseFromString(
        await answer.text(),
        "text/html",
      );
      const marker = next.querySelector(control);
      const running = Boolean(marker);
      marker?.closest(".row")?.remove();
      const updates = [];
      let paused = false;
      const selection = window.getSelection();
      for (const panel of document.querySelectorAll(section)) {
        // A parent's replacement already includes its children. A protected
        // parent may still have separate read-only regions we can update.
        if (updates.some(([parent]) => parent.contains(panel))) {
          continue;
        }
        const key = panel.dataset.runsPanel;
        if (
          panel.querySelector(
            'input:not([type="hidden"], [type="submit"], [type="button"]), textarea, select, [contenteditable]',
          )
        ) {
          continue;
        }
        if (
          reading(panel) ||
          (selection &&
            !selection.isCollapsed &&
            selection.containsNode(panel, true))
        ) {
          paused = true;
          continue;
        }
        const fresh = next.querySelector('[data-runs-panel="' + key + '"]');
        if (!fresh) {
          throw new Error();
        }
        updates.push([panel, fresh]);
      }
      // A completed read can add or clear an attention count. Match the
      // destination, not the tab position, and keep the original link focused.
      const tabs = new Map(
        Array.from(next.querySelectorAll(".tabs a"), (tab) => [
          tab.getAttribute("href"),
          tab,
        ]),
      );
      for (const tab of document.querySelectorAll(".tabs a")) {
        const fresh = tabs.get(tab.getAttribute("href"));
        if (
          !fresh ||
          fresh.textContent === tab.textContent ||
          !(fresh.querySelector("b.num") || tab.querySelector("b.num"))
        ) {
          continue;
        }
        if (
          selection &&
          !selection.isCollapsed &&
          selection.containsNode(tab, true)
        ) {
          paused = true;
          continue;
        }
        updates.push([tab, fresh]);
      }
      for (const [panel, fresh] of updates) {
        const positions = Array.from(
          panel.querySelectorAll(".scroll"),
          (el) => el.scrollLeft,
        );
        // The new rows take the order, and the focus, the old ones had.
        const heads = Array.from(panel.querySelectorAll("th"), (th) => [
          th.querySelector(":scope > .sort") && th.getAttribute("aria-sort"),
          th.contains(document.activeElement),
        ]);
        panel.replaceChildren(...fresh.childNodes);
        sortable(panel);
        panel.querySelectorAll("th").forEach((th, i) => {
          const [order, focused] = heads[i] || [];
          const button = th.querySelector(":scope > .sort");
          if (button && order) {
            sortBy(th, order === "descending");
          }
          if (button && focused) {
            button.focus({ preventScroll: true });
          }
        });
        panel.querySelectorAll(".scroll").forEach((el, i) => {
          el.scrollLeft = positions[i] || 0;
        });
      }
      const address = new URL(location.href);
      if (
        address.searchParams.has("run") &&
        !new URL(link.href).searchParams.has("run")
      ) {
        address.searchParams.delete("run");
        history.replaceState(history.state, "", address);
      }
      again = paused || running;
      if (paused) {
        say("Some updates paused while you read.");
      } else {
        say(again ? "Updates every 5 seconds." : "Up to date.");
      }
    } catch {
      say("Could not refresh. Trying again in 5 seconds.");
    } finally {
      busy = false;
      if (again) {
        timer = setTimeout(refresh, 5000);
      }
    }
  }
  link.addEventListener("click", (event) => {
    event.preventDefault();
    refresh();
  });
  say("Updates every 5 seconds.");
  timer = setTimeout(refresh, 5000);
}
const liveRuns = document.querySelector("[data-runs-refresh]");
if (liveRuns && window.fetch && window.AbortSignal?.timeout) {
  followRuns(liveRuns);
}

// A failed illustration leaves the story the full width. A cached failure may precede this script.
for (const image of document.querySelectorAll("img.story-photo")) {
  if (image.complete && !image.naturalWidth) {
    image.hidden = true;
  }
}
document.addEventListener(
  "error",
  (event) => {
    if (
      event.target instanceof HTMLImageElement &&
      event.target.matches(".story-photo")
    ) {
      event.target.hidden = true;
    }
  },
  true,
);
