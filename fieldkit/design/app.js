// A filter form applies itself when a choice changes; typed fields wait for Apply or Enter,
// unless the form has data-live (followLive).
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

// A button with data-share opens the device's share sheet with its text. The style sheet hides it
// until the browser is known to have one.
if (globalThis.navigator?.share) {
  document.documentElement.classList.add("can-share");
}
document.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-share]");
  if (button) {
    navigator.share({ text: button.dataset.share }).catch(() => {}); // closed without sharing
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

// One enlarged view for all the photos of a gallery (p.gallery). Its controls hold the addresses
// and the place it is at; the style sheet hides them while the photo is zoomed in. Controls with no
// data-photos are an app's own, from before the macro, and are left to its script.
function showPhoto(controls, to) {
  const photos = JSON.parse(controls.dataset.photos);
  const at = (to + photos.length) % photos.length;
  const count = `${at + 1} of ${photos.length}`;
  const button = controls.parentNode.querySelector(".zoom-out");
  const full = button.querySelector(".zoom-full");
  controls.dataset.at = at;
  controls.hidden = false;
  const said = controls.querySelector("[aria-live]");
  said.textContent = count;
  // As wide as its longest, in a face whose figures are one width: the buttons stay put.
  said.style.minWidth = `${`${photos.length} of ${photos.length}`.length}ch`;
  button.setAttribute("aria-pressed", "false"); // a new photo opens whole
  button.setAttribute("aria-label", `Zoom in on photo ${count}`);
  full.alt = `Photo ${count}`;
  full.src = photos[at];
}
const stepPhoto = (controls, step) =>
  showPhoto(controls, Number(controls.dataset.at) + step);
document.addEventListener("click", (event) => {
  const step = event.target.closest(".photo-controls [data-step]");
  if (step) {
    stepPhoto(step.closest(".photo-controls"), Number(step.dataset.step));
    return;
  }
  // The photo and each button beside it open the view at their own place.
  const opener = event.target.closest(
    "button[popovertarget]:not([popovertargetaction])",
  );
  const controls =
    opener &&
    document
      .getElementById(opener.getAttribute("popovertarget"))
      ?.querySelector(".photo-controls[data-photos]");
  if (controls) {
    showPhoto(controls, Number(opener.dataset.photo ?? 0));
  }
});
document.addEventListener("keydown", (event) => {
  const step = arrowStep(event);
  // Zoomed in, the arrows scroll the picture.
  const controls =
    step &&
    document.querySelector(
      ".zoom-pop:popover-open > .zoom-out[aria-pressed=false] ~ .photo-controls[data-photos]",
    );
  if (controls) {
    event.preventDefault();
    stepPhoto(controls, step);
  }
});
// Zoomed in, a finger pans the photo.
onSwipe(
  (target) =>
    target
      .closest(".zoom-out[aria-pressed=false]")
      ?.parentNode.querySelector(".photo-controls[data-photos]"),
  stepPhoto,
);

// One finger swept sideways steps what it began on: find(target) gives that, or nothing, and
// act(found, by) moves it on (1) or back (-1). loupe.js uses it too.
function onSwipe(find, act) {
  let swipe = null;
  document.addEventListener(
    "touchstart",
    (event) => {
      // Two fingers are a pinch.
      const found = event.touches.length === 1 && find(event.target);
      swipe = found && {
        found,
        x: event.touches[0].clientX,
        y: event.touches[0].clientY,
      };
    },
    { passive: true },
  );
  document.addEventListener(
    "touchend",
    (event) => {
      if (!swipe || event.touches.length) {
        return;
      }
      const { found, x, y } = swipe;
      const across = event.changedTouches[0].clientX - x;
      const down = event.changedTouches[0].clientY - y;
      if (Math.abs(across) > 44 && Math.abs(across) > Math.abs(down)) {
        // Or the tap that follows would zoom in or open a link. Once the browser has taken the
        // finger as a scroll, no tap follows and the event cannot be cancelled.
        if (event.cancelable) {
          event.preventDefault();
        }
        act(found, across < 0 ? 1 : -1);
      }
      swipe = null;
    },
    { passive: false },
  );
}

// With one picture of a gallery enlarged, Left and Right step through the rest, round both ends.
function arrowStep(event) {
  if (
    (event.key !== "ArrowLeft" && event.key !== "ArrowRight") ||
    event.defaultPrevented ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.target.closest?.("input, textarea, select, [contenteditable]")
  ) {
    return 0;
  }
  return event.key === "ArrowRight" ? 1 : -1;
}
document.addEventListener("keydown", (event) => {
  const step = arrowStep(event);
  if (!step) {
    return;
  }
  // Zoomed in, the arrows scroll the picture.
  const open = document.querySelector(
    ".zoom-pop[data-gallery]:popover-open:not(:has(> .zoom-out[aria-pressed=true]))",
  );
  if (!open) {
    return;
  }
  // A picture with a place (data-gallery-at) repeats one of the stops and is not one itself.
  const stops = [
    ...document.querySelectorAll(
      ".zoom-pop[data-gallery]:not([data-gallery-at])",
    ),
  ].filter((pop) => pop.dataset.gallery === open.dataset.gallery);
  const at = open.dataset.galleryAt
    ? open.dataset.galleryAt - 1
    : stops.indexOf(open);
  if (!stops.length || at < 0) {
    return;
  }
  event.preventDefault();
  stops[(at + step + stops.length) % stops.length].showPopover(); // shuts the open one
});

// A page that opens a link in an app on a phone (fieldkit.reddit): an iPad says it is a Mac,
// so a screen with touch goes to the app and any other to the web address.
const opening = document.querySelector("[data-open]");
if (opening) {
  location.replace(
    navigator.maxTouchPoints > 1 ? opening.dataset.open : opening.dataset.else,
  );
}

// A form with data-send (the newsletter toggle) sends itself as its box is ticked.
document.addEventListener("change", (event) => {
  event.target.closest("form[data-send]")?.requestSubmit();
});

// A rating on the page of a mail's items (fieldkit.verdict.rate_page) is recorded in place: the
// page stays and the buttons show what is recorded. Anything else (a verdict changed elsewhere,
// a lapsed sign-in, no network) posts the form itself, as it would with no script. So does a
// form with Bad reasons: its fold's label names them, and the page draws it again. And so does a
// button with data-plain (rating's plain=): a choice the page must be drawn again for.
let votes = 0;
let saving = Promise.resolve(); // every vote on its way, for followLive to wait for
// Where a form sends. form.action is a field of that name when the form has one.
const address = (form) =>
  new URL(form.getAttribute("action") ?? "", document.baseURI);
document.addEventListener("submit", (event) => {
  const form = event.target;
  const button = event.submitter;
  if (
    !form.matches("[data-live] form.rating:not([data-plain])") ||
    form.querySelector("button[value^='bad:']") ||
    !button ||
    button.hasAttribute("data-plain") ||
    !window.fetch
  ) {
    return;
  }
  event.preventDefault();
  votes += 1;
  saving = Promise.allSettled([saving, vote(form, button)]);
});
async function vote(form, button) {
  const body = new URLSearchParams(new FormData(form));
  body.set(button.name, button.value);
  const buttons = form.querySelectorAll("button[name=rating]");
  buttons.forEach((b) => (b.disabled = true));
  let got = null;
  try {
    const answer = await fetch(address(form), {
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
}

// The line under a search box that says what it found, and says it to a screen reader.
function searchStatus(bar) {
  const said = document.createElement("p");
  said.className = "small muted";
  said.setAttribute("role", "status");
  bar.append(said);
  return said;
}

// A search box over rows that are all on the page (the finder macro, or a form with data-find).
// data-find names their lists by id. A row shows while its words hold every word typed, ignoring
// case, accents and curly quotes. Its words are what it shows, image descriptions and title text;
// data-q on a row replaces them.
const FOUND_ROWS =
  "tbody > tr:not(:has(> th[scope=rowgroup])), .item, .cell, .plain > li";
function followFinder(bar) {
  const box = bar.querySelector("input[type=search]");
  const lists = bar.dataset.find
    .split(" ")
    .map((id) => document.getElementById(id))
    .filter(Boolean);
  if (!box || !lists.length) {
    return;
  }
  const said = searchStatus(bar);
  const opened = new Set(); // the folds a search opened, to close again
  const fold = (text) =>
    text
      .normalize("NFKD")
      .replace(/\p{M}/gu, "")
      .replace(/[‘’]/g, "'")
      .replace(/[“”]/g, '"')
      .toLowerCase();
  const wordsOf = (row) =>
    row.dataset.q ??
    [
      row.textContent,
      // A time's title is its date in full, which would match a typed "sun" or "mar".
      ...Array.from(
        row.querySelectorAll("img, [title]:not(time)"),
        (el) => `${el.alt ?? ""} ${el.title}`,
      ),
    ].join(" ");
  function apply() {
    const words = fold(box.value).split(/\s+/).filter(Boolean);
    const parts = new Map(); // what holds rows, and whether any of them shows
    const folds = new Map(); // the same for the folds around them
    let shown = 0;
    const items = [];
    for (const list of lists) {
      for (const row of list.querySelectorAll(FOUND_ROWS)) {
        const outer = row.parentElement.closest(FOUND_ROWS);
        if (outer && list.contains(outer)) {
          continue; // a list inside a row goes with its row
        }
        // A cell across the columns belongs to the row above it, as it does when sorted.
        const above = items.at(-1);
        if (
          above?.[0].parentElement === row.parentElement &&
          row.querySelector(":scope > td[colspan]")
        ) {
          above.push(row);
        } else {
          items.push([row]);
        }
      }
    }
    for (const rows of items) {
      const text = fold(rows.map(wordsOf).join(" "));
      const hit = words.every((word) => text.includes(word));
      rows.forEach((row) => (row.hidden = !hit));
      shown += hit;
      for (const part of [
        rows[0].parentElement,
        rows[0].closest("[data-find-group]"),
      ]) {
        if (part && !part.contains(bar)) {
          parts.set(part, parts.get(part) || hit);
        }
      }
      const around = rows[0].parentElement.closest("details");
      if (around) {
        folds.set(around, folds.get(around) || hit);
      }
    }
    // A match in a closed fold opens it, or it is counted and never seen.
    for (const [around, hit] of folds) {
      if (words.length && hit) {
        if (!around.open) {
          around.open = true;
          opened.add(around);
        }
      } else if (opened.delete(around)) {
        around.open = false;
      }
    }
    // A group goes with its last row, heading and all.
    for (const [part, hit] of parts) {
      part.hidden = !hit;
      const head = part.previousElementSibling;
      if (part.matches(".grid") && head?.matches(".page-head")) {
        head.hidden = !hit;
      }
    }
    said.textContent = !words.length
      ? ""
      : shown
        ? `${shown} of ${items.length} shown`
        : `Nothing matches “${box.value.trim()}”`;
  }
  // The address keeps the search, so Back, a reload and the page's own filter and sort links do.
  function keep() {
    const words = box.value.trim();
    const kept = (href) => {
      const url = new URL(href);
      if (words) {
        url.searchParams.set(box.name, words);
      } else {
        url.searchParams.delete(box.name);
      }
      return url.href;
    };
    history.replaceState(history.state, "", kept(location.href));
    for (const link of document.querySelectorAll(
      ".filter-links a, .chips a, thead a",
    )) {
      if (
        link.origin === location.origin &&
        link.pathname === location.pathname
      ) {
        link.href = kept(link.href);
      }
    }
  }
  let timer;
  box.addEventListener("input", () => {
    apply();
    clearTimeout(timer);
    timer = setTimeout(keep, 300); // Safari refuses an address changed on every letter
  });
  box.addEventListener("change", keep);
  box.value ||= new URL(location.href).searchParams.get(box.name) ?? "";
  bar.hidden = false;
  if (box.value) {
    apply();
    keep();
  }
}
document.querySelectorAll("[data-find]").forEach(followFinder);

// A filter form with data-live searches the server as you type, for a list in pages. It reads the
// page its own submit would open and swaps the parts data-live names by id. The form stays, so the
// box keeps its focus. A newer letter drops the answer to an older one. A list read while a vote was
// being saved may not hold it, and swapping it in takes away the form the vote may fall back on.
const LIVE = "form.filters[method=get][data-live]";
const CLEAR = "button[type=submit] + a.btn"; // as the buttons macro writes it
function followLive(form) {
  const ids = form.dataset.live.split(" ");
  const said = searchStatus(form);
  let timer;
  let asking;
  async function read(typed) {
    const turn = new AbortController();
    asking = turn;
    const late = setTimeout(() => turn.abort(), 15000);
    const stopped = new Promise((_, stop) => {
      turn.signal.addEventListener("abort", stop);
    });
    const url = address(form);
    url.search = new URLSearchParams(new FormData(form));
    try {
      let text;
      let before;
      do {
        before = votes;
        await Promise.race([saving, stopped]);
        const answer = await fetch(url, {
          mode: "same-origin",
          redirect: "error",
          signal: turn.signal,
        });
        if (!answer.ok) {
          throw new Error();
        }
        text = await answer.text();
      } while (before !== votes);
      const next = new DOMParser().parseFromString(text, "text/html");
      turn.signal.throwIfAborted();
      const parts = ids.map((id) => [
        document.getElementById(id),
        next.getElementById(id),
      ]);
      if (parts.some(([old, fresh]) => !old || !fresh)) {
        throw new Error();
      }
      // Clear is there only while a filter is in force, so it follows the answer's form. A copy,
      // because a part swapped below may hold the link too.
      const theirs =
        next.querySelectorAll(LIVE)[
          Array.from(document.querySelectorAll(LIVE)).indexOf(form)
        ];
      if (theirs) {
        const clear = theirs.querySelector(CLEAR)?.cloneNode(true);
        const old = form.querySelector(CLEAR);
        if (old && clear) {
          old.replaceWith(clear);
        } else if (clear) {
          form.querySelector("button[type=submit]")?.after(clear);
        } else {
          old?.remove();
        }
      }
      parts.forEach(([old, fresh]) => swap(old, fresh));
      history.replaceState(history.state, "", url);
      said.textContent = typed ? `Results for “${typed}”` : "";
    } catch {
      if (asking === turn) {
        said.textContent = "Could not search. Press Enter to try again.";
      }
    } finally {
      clearTimeout(late);
    }
  }
  form.addEventListener("input", (event) => {
    if (!event.target.matches("input[type=search], input[type=text]")) {
      return;
    }
    clearTimeout(timer);
    const older = asking;
    asking = undefined;
    older?.abort();
    timer = setTimeout(read, 300, event.target.value.trim());
  });
}
document.querySelectorAll(LIVE).forEach(followLive);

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
const UNITS = {
  s: 1,
  m: 60,
  min: 60,
  h: 3600,
  d: 86400,
  day: 86400,
  days: 86400,
  b: 1,
};
["kb", "mb", "gb", "tb"].forEach((unit, n) => {
  UNITS[unit] = 1000 ** (n + 1);
  UNITS[unit[0] + "ib"] = 1024 ** (n + 1);
});

// What a cell's first line is worth as a date, a length of time, a size, a share ("8/12") or a
// leading number; else NaN.
// A plain number before a word ("12 bids", but also "3 Body Problem") is one only with counts.
function worth(shown, counts = false) {
  const text = shown.split("\n")[0].replace(/(\d),(?=\d{3})/g, "$1");
  if (/^(?:just )?now$/i.test(text)) {
    return 0;
  }
  const day = text.match(
    /^(?:[A-Z][a-z]{2},? )?(\d{1,2} [A-Z][a-z]{2,8} \d{4})(?:, (\d{2}:\d{2}))?/,
  );
  if (day) {
    return Date.parse(day[1] + " " + (day[2] || "00:00") + " UTC");
  }
  if (
    /^(?:in )?(?:\d+(?:\.\d+)?\s*(?:days?|d|h|min|m|s|b|[kmgt]i?b)\b\s*)+(?:ago|left)?$/i.test(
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
  const share = text.match(/^(\d+)\/(\d+)(?![\d/])/);
  if (share) {
    return share[1] / share[2];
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

// The words a reader sees in a cell, a line each, without its controls. A time is its ISO form,
// which sorts wherever it stands.
function words(cell) {
  const copy = cell.cloneNode(true);
  copy
    .querySelectorAll(
      "form, button, input, select, textarea, details, [popover], .acts, .btn, .no-ph, .visually-hidden",
    )
    .forEach((el) => el.remove());
  copy.querySelectorAll("time[datetime]").forEach((el) => {
    el.textContent = el.dateTime;
  });
  copy.querySelectorAll("br, div, p, li").forEach((el) => {
    el.before("\0");
    el.after("\0");
  });
  return copy.textContent
    .split("\0")
    .map((line) => line.replace(/\s+/g, " ").trim())
    .filter(Boolean)
    .join("\n");
}

// By the first line, so what is under a title never decides between two titles.
const { compare } = new Intl.Collator(undefined, { numeric: true });
const byText = (a, b) =>
  compare(a.split("\n")[0], b.split("\n")[0]) || compare(a, b);
const EMPTY =
  /^(?:[-–—?]?|never|unknown|none|n\/a|not (?:known|set|yet)|no (?:bids|date|price|price shown))(?:\n|$)/i;

// In order, from { text, at }: numbers when most cells are one, else words. A cell with no value
// goes last both ways, and equal cells keep their order.
function inOrder(items, down) {
  const known = items.filter((i) => !EMPTY.test(i.text));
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
      const time = cell?.querySelector("time[datetime]")?.dateTime;
      const dated = time && text.startsWith(time);
      let at = dated ? Date.parse(time) : worth(text);
      if (th.dataset.sort === "words") {
        at = 0; // all equal, so their words decide
      }
      items.push({ rows: [row], text, at });
    }
    body.append(...inOrder(items, down).flatMap((i) => i.rows));
  }
  for (const other of th.parentElement.cells) {
    other.removeAttribute("aria-sort");
  }
  th.setAttribute("aria-sort", down ? "descending" : "ascending");
}

// Every table with a head, except a form's, one in written content, one the server sorts (its
// heads are links) and one with spanning cells the columns cannot be read from. A column of
// buttons has nothing to sort.
function sortable(root) {
  for (const table of root.querySelectorAll("table:not(.form-table)")) {
    if (
      table.tHead?.rows.length !== 1 ||
      table.closest('.prose, [data-sort="off"]') ||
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

// Put a fresh read of a part of the page in its place, sorted and scrolled as the reader left it.
const orders = new WeakMap(); // each part's sorts, kept while an answer lacks their table
// A part's column heads, each under a name a fresh read gives it again: its table's id, else the
// table's heads and its place among tables with the same ones, then the column.
function heads(panel) {
  const named = new Map();
  const met = new Map();
  for (const table of panel.querySelectorAll("table")) {
    const cells = Array.from(table.querySelectorAll("thead th"));
    // A sortable head's words are in its label: its button holds them, and words() drops buttons.
    const name = table.id
      ? `#${table.id}`
      : cells
          .map((th) => th.getAttribute("aria-label") ?? words(th))
          .join("\0");
    const nth = met.get(name) ?? 0;
    met.set(name, nth + 1);
    cells.forEach((th, i) => named.set(`${name}\0${nth}\0${i}`, th));
  }
  return named;
}
function swap(panel, fresh) {
  const positions = Array.from(
    panel.querySelectorAll(".scroll"),
    (el) => el.scrollLeft,
  );
  // The new rows take the order, and the focus, the old ones had.
  const kept = orders.get(panel) ?? new Map();
  orders.set(panel, kept);
  let focus;
  for (const [name, th] of heads(panel)) {
    kept.set(
      name,
      th.querySelector(":scope > .sort") && th.getAttribute("aria-sort"),
    );
    if (th.contains(document.activeElement)) {
      focus = name;
    }
  }
  panel.replaceChildren(...fresh.childNodes);
  // A select swapped by its own id: Chrome leaves it on an option the answer did not choose.
  for (const option of panel.options ?? []) {
    option.selected = option.defaultSelected;
  }
  sortable(panel);
  for (const [name, th] of heads(panel)) {
    const order = kept.get(name);
    const button = th.querySelector(":scope > .sort");
    if (button && order) {
      sortBy(th, order === "descending");
    }
    if (button && name === focus) {
      button.focus({ preventScroll: true });
    }
  }
  panel.querySelectorAll(".scroll").forEach((el, i) => {
    el.scrollLeft = positions[i] || 0;
  });
}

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
    const asked = location.href;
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
      // A live search moved the page on meanwhile: this answer is to the old address.
      if (location.href !== asked) {
        return;
      }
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
      updates.forEach(([panel, fresh]) => swap(panel, fresh));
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

// One set of destinations. Counts and titles can change during a live refresh.
function indexNavigation(rail) {
  const dialog = rail.nextElementSibling;
  if (!dialog?.showModal || !window.ResizeObserver) return;
  const tabs = rail.querySelector(".tabs");
  const pages = [...tabs.querySelectorAll("[data-page]")];
  const find = rail.querySelector(".find-pages");
  const all = rail.querySelector(".all-pages");
  const fold = rail.querySelector(".fold-rail");
  // Keep this browser-only search out of the app's server-rendered fields.
  const box = document.createElement("input");
  box.type = "search";
  box.className = "input";
  box.placeholder = "Find a page or item";
  box.setAttribute("aria-label", box.placeholder);
  box.autocomplete = "off";
  box.autofocus = true;
  dialog.querySelector(".row").prepend(box);
  const matches = dialog.querySelector("nav");
  const summary = searchStatus(dialog);
  matches.before(summary);
  const icons = {
    search: "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0 M15 15l6 6",
    needs: "M2 13l4-9h12l4 9v7H2z M2 13h6l2 3h4l2-3h6",
    history: "M3 4v6h6 M3 10a9 9 0 1 1 1 7 M12 7v5l4 2",
    deals: "M3 3h9l10 10-9 9L3 12z M8 8h1v1H8z",
    homes: "M2 11l10-9 10 9 M5 9v12h5v-7h4v7h5V9",
    wants: "M12 21 3 12C-2 5 7 0 12 7 17 0 26 5 21 12z",
    saved: "M5 3h14v18l-7-5-7 5z",
    reports: "M3 3v18h18 M8 15V8m5 7V4m5 11v-5",
    runs: "M1 12h5l3-9 6 18 3-9h5",
    notifications: "M3 17h18l-3-4V9a6 6 0 0 0-12 0v4z M10 20q2 3 4 0",
    prs: "M6 9a3 3 0 1 1 0-6 3 3 0 1 1 0 6v12 M18 15a3 3 0 1 1 0 6 3 3 0 1 1 0-6V9q0-3-3-3h-4l3-3m-3 3 3 3",
    news: "M2 5h20v14H2z M2 5l10 8L22 5",
    lessons: "M2 4q6-2 10 1 4-3 10-1v15q-6-2-10 1-4-3-10-1z M12 5v15",
    recs: "M12 2l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z",
    snipes:
      "M3 8V3h5m8 0h5v5m0 8v5h-5m-8 0H3v-5 M8 12a4 4 0 1 0 8 0 4 4 0 1 0-8 0",
    owned: "M2 3h20v5H2z M4 8v13h16V8 M9 12h6",
    ended: "M3 3l18 18M3 8v13h13M8 4h13v13M12 8h9",
    grading: "M8 5H4v16h16V5h-4M8 3h8v4H8z M8 14l3 3 5-6",
    export: "M12 2v13l5-5m-5 5-5-5M3 15v6h18v-6",
    summary: "M3 6l2 2 4-5M3 16l2 2 4-5M13 6h8m-8 5h8m-8 5h8",
    today: "M3 5h18v16H3z M3 10h18 M8 3v4m8-4v4 M7 14h3v3H7z",
    profile: "M8 7a4 4 0 1 1 8 0 4 4 0 1 1-8 0 M4 21v-2q0-5 8-5t8 5v2",
    domains:
      "M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0h20 M12 2q-9 10 0 20 9-10 0-20",
    clips: "M2 5h14v14H2z M16 10l6-4v12l-6-4",
    settings: "M3 7h7m4 0h7M3 17h11m4 0h3 M10 4h4v6h-4z M14 14h4v6h-4z",
    signout: "M11 3H3v18h8 M9 12h12l-5-5m5 5-5 5",
  };
  for (const [type, keys] of Object.entries({
    news: ["inbox"],
    history: ["days", "week", "loops"],
    needs: ["now", "buys"],
    saved: ["kept"],
    owned: ["shelf", "catalogue", "files"],
    wants: ["likes"],
    search: ["searches", "sources"],
    snipes: ["matches", "cameras"],
    summary: ["contracts", "orders", "exams", "updates"],
    settings: ["tuning", "ops"],
    profile: ["owners"],
    ended: ["silences", "deleted"],
  })) {
    for (const name of keys) icons[name] = icons[type];
  }
  function icon(target, path) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const line = document.createElementNS(svg.namespaceURI, "path");
    line.setAttribute("d", path);
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.append(line);
    target.prepend(svg);
  }
  icon(find, icons.search);
  icon(all, "M3 5h18M3 12h18M3 19h18");
  for (const page of pages) {
    icon(
      page,
      Object.hasOwn(icons, page.dataset.page)
        ? icons[page.dataset.page]
        : "M3 4h18v16H3z M3 10h18 M9 10v10",
    );
  }
  // Keep the registered order. Separate only a trailing group of utility pages.
  const utility = ["runs", "notifications", "settings", "signout"];
  let end = pages.length;
  while (end && utility.includes(pages[end - 1].dataset.page)) end--;
  if (end) pages[end]?.classList.add("secondary");
  const primary = pages.filter((p) => p.dataset.page !== "signout").slice(0, 3);
  const current = tabs.querySelector("[aria-current]")?.parentElement;
  if (current && !primary.includes(current)) primary.splice(2, 1, current);
  primary.forEach((p) => p.classList.add("primary"));

  if (primary.length === 3) {
    (current === primary[2] ? primary[1] : primary[2]).classList.add(
      "optional",
    );
  }

  const key = "index:" + document.documentElement.dataset.app;
  function collapse(hidden) {
    rail.classList.toggle("collapsed", hidden);
    fold.setAttribute("aria-expanded", String(!hidden));
    fold.textContent = hidden ? "Show sidebar" : "Hide sidebar";
    icon(fold, "M2 3h20v18H2z M9 3v18");
  }
  fold.addEventListener("click", () => {
    collapse(!rail.classList.contains("collapsed"));
    try {
      localStorage.setItem(key, String(rail.classList.contains("collapsed")));
    } catch {
      // Storage is optional.
    }
  });

  function visible(link) {
    // A closed details element can still give its descendants layout boxes.
    if (link.closest("details:not([open]) > :not(summary)")) return false;
    return link.checkVisibility
      ? link.checkVisibility({ visibilityProperty: true })
      : link.getClientRects().length &&
          getComputedStyle(link).visibility === "visible";
  }

  function filter() {
    const query = box.value.trim().toLowerCase();
    const signOut = tabs.querySelector('[data-page="signout"] a');
    const links = [...tabs.querySelectorAll("a")].filter((a) => a !== signOut);
    if (query) {
      for (const a of document.querySelectorAll(
        "main :is(a.cell-link, .title a, a.title, h2 a, td:first-child a, td.key a)[href]",
      )) {
        if (
          a.origin === location.origin &&
          visible(a) &&
          !a.matches(".btn, [download], [data-confirm]")
        )
          links.push(a);
      }
    }
    // A matching record should come before a sign-out link Enter cannot open.
    if (signOut) links.push(signOut);
    matches.replaceChildren();
    const seen = new Set();
    for (const a of links) {
      const words = a.textContent.trim().replace(/\s+/g, " ");
      // A picture grid can have just a title and image, or a caption below it.
      const name =
        a.getAttribute("aria-label") || a.title || a.querySelector("img")?.alt;
      const title =
        name && !words.includes(name)
          ? [name, words].filter(Boolean).join(" · ")
          : words;
      if (!title || seen.has(a.href) || !title.toLowerCase().includes(query))
        continue;
      seen.add(a.href);
      const result = document.createElement("a");
      result.href = a.href;
      result.textContent = title;
      if (a.hasAttribute("aria-current"))
        result.setAttribute("aria-current", "page");
      matches.append(result);
    }
    // Announce the Enter target without reading out the entire list on each edit.
    summary.className = seen.size ? "visually-hidden" : "small muted";
    if (!seen.size) {
      summary.textContent = "No matches";
    } else if (query) {
      const count = seen.size === 1 ? "1 match" : seen.size + " matches";
      summary.textContent =
        count + ". First match is " + matches.firstElementChild.textContent;
    } else {
      summary.textContent = "";
    }
  }
  function open() {
    box.value = "";
    filter();
    dialog.showModal();
    dialog.scrollTop = 0;
  }
  find.addEventListener("click", open);
  all.addEventListener("click", open);
  dialog
    .querySelector("button")
    .addEventListener("click", () => dialog.close());
  matches.addEventListener("click", (event) => {
    if (event.target.closest("a")) dialog.close();
  });
  window.addEventListener("pagehide", () => dialog.close());
  box.addEventListener("input", filter);
  dialog.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    const targets = [box, ...matches.children];
    const at = targets.indexOf(event.target);
    if (at < 0) return;
    if (event.key === "Enter" && !at && box.value.trim() && targets[1]) {
      event.preventDefault();
      if (
        targets[1].href !== tabs.querySelector('[data-page="signout"] a')?.href
      ) {
        targets[1].click();
      }
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      targets[at + (event.key === "ArrowDown" ? 1 : -1)]?.focus();
    }
  });
  document.addEventListener("keydown", (event) => {
    const command = event.metaKey || event.ctrlKey;
    if (
      event.defaultPrevented ||
      event.altKey ||
      event.isComposing ||
      (command
        ? event.shiftKey || event.key.toLowerCase() !== "k"
        : event.key !== "/") ||
      event.target.isContentEditable ||
      event.target.closest?.("input, textarea, select") ||
      document.querySelector("dialog[open]") ||
      (CSS.supports("selector(:popover-open)") &&
        document.querySelector(":popover-open"))
    )
      return;
    event.preventDefault();
    open();
  });

  rail.classList.add("ready");
  let hidden = false;
  try {
    hidden = localStorage.getItem(key) === "true";
  } catch {
    // Use the expanded layout.
  }
  collapse(hidden);
  new ResizeObserver(() => {
    current?.scrollIntoView({ block: "nearest" });
    document.documentElement.style.setProperty(
      "--dock",
      tabs.offsetHeight + "px",
    );
  }).observe(tabs);
}
document.querySelectorAll(".top > .rail").forEach(indexNavigation);
