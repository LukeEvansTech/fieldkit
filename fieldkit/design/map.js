// A map drawn from the shared maps service. DESIGN.md, "Map", is the specification.
//
//   import { bounds, draw, gl, line } from "/design/map.js?v=1.4";
//   const map = await draw(document.getElementById("where"), { bounds: bounds(points) });
//
// Points are [longitude, latitude], the order MapLibre and GeoJSON use.
import * as gl from "./vendor/maplibre-gl.mjs?v=6.23.1";
import pmtiles from "./vendor/pmtiles.mjs?v=4.5.0";
import { layers, namedFlavor } from "./vendor/basemaps.mjs?v=5.7.2";

export { gl };

const here = (path) => new URL(path, import.meta.url).href;
const dark = window.matchMedia("(prefers-color-scheme: dark)");

gl.setWorkerUrl(here("./vendor/maplibre-gl-worker.mjs?v=6.23.1"));
gl.addProtocol("pmtiles", new pmtiles.Protocol().tile);

const sheet = new Promise((done) => {
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = here("./vendor/maplibre-gl.css?v=6.23.1");
  link.onload = link.onerror = done;
  document.head.prepend(link); // before app.css, which restyles it
});

// A colour token as #rrggbb: MapLibre reads neither oklch() nor light-dark().
function colour(token) {
  const probe = document.createElement("i");
  probe.style.color = `var(${token})`;
  document.body.append(probe);
  const pen = document.createElement("canvas").getContext("2d");
  pen.fillStyle = getComputedStyle(probe).color;
  probe.remove();
  pen.fillRect(0, 0, 1, 1);
  const parts = [...pen.getImageData(0, 0, 1, 1).data].slice(0, 3);
  return `#${parts.map((n) => n.toString(16).padStart(2, "0")).join("")}`;
}

// The dark flavour as published is too faint to read a road or a village by.
const BRIGHTER = {
  buildings: "#a0a0a0",
  highway: "#6b6b6b",
  major: "#5a5a5a",
  link: "#5a5a5a",
  minor_a: "#454545",
  minor_b: "#454545",
  roads_label_major: "#b4b4b4",
  roads_label_minor: "#969696",
  subplace_label: "#bdbdbd",
  city_label: "#dcdcdc",
};

function style(maps) {
  const flavour = dark.matches ? "dark" : "light";
  const colours = {
    ...namedFlavor(flavour),
    // Buildings are drawn at half strength, and a page may ask a reader to find a house.
    ...(dark.matches ? BRIGHTER : { buildings: "#808080" }),
  };
  return {
    version: 8,
    glyphs: `${maps}/assets/fonts/{fontstack}/{range}.pbf`,
    sprite: `${maps}/assets/sprites/v4/${flavour}`,
    sources: {
      basemap: {
        type: "vector",
        url: `pmtiles://${maps}/gb.pmtiles`,
        attribution:
          '<a href="https://protomaps.com">Protomaps</a> © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      },
    },
    layers: layers("basemap", colours, { lang: "en" }),
  };
}

// Switching appearance replaces the basemap and keeps what the page drew, `line`s in their new colours.
function repaint(before, next) {
  const basemap = new Set(next.layers.map((layer) => layer.id));
  const own = before.layers
    .filter((layer) => !basemap.has(layer.id))
    .map((layer) =>
      layer.type === "line" && layer.metadata?.token
        ? {
            ...layer,
            paint: {
              ...layer.paint,
              "line-color": colour(layer.metadata.token),
            },
          }
        : layer,
    );
  return {
    ...next,
    sources: { ...before.sources, ...next.sources },
    layers: [...next.layers, ...own],
  };
}

// Draws the map in a box from the `map` page macro and gives back MapLibre's own Map once it is
// ready. `options` are MapLibre's. When it cannot be drawn, the box says so and this throws.
export async function draw(box, options = {}) {
  const words = box.firstElementChild;
  const canvas = document.createElement("div");
  canvas.className = "map-canvas";
  box.append(canvas);
  words.textContent = "Loading the map…";
  let map;
  let shown;
  try {
    if (!box.dataset.maps) {
      throw new Error("No maps address");
    }
    await sheet;
    shown = dark.matches;
    map = new gl.Map({
      container: canvas,
      style: style(box.dataset.maps),
      cooperativeGestures: true, // a page still scrolls past it
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
      fitBoundsOptions: { padding: 40, maxZoom: 15 },
      ...options,
    });
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new gl.NavigationControl({ showCompass: false }));
    await new Promise((done, failed) => {
      const missing = (event) => {
        // One lost tile is a gap MapLibre fills later; without the map file or the worker there is no map.
        const worker = event.error?.message?.startsWith("Worker failed");
        if (worker || (event.sourceId === "basemap" && !event.tile)) {
          failed(event.error);
        }
      };
      map.on("error", missing);
      map.once("load", () => {
        map.off("error", missing); // from here MapLibre logs its own
        done();
      });
    });
  } catch (error) {
    map?.remove();
    canvas.remove();
    words.textContent = "The map is not available.";
    throw error;
  }
  words.remove();
  const change = () =>
    map.setStyle(style(box.dataset.maps), { transformStyle: repaint });
  dark.addEventListener("change", change);
  map.once("remove", () => dark.removeEventListener("change", change));
  if (dark.matches !== shown) {
    change(); // it switched while the map was loading
  }
  return map;
}

// The smallest box holding every point, for `bounds` and `fitBounds`; null with no points.
export function bounds(points) {
  return points.length
    ? points.reduce((box, point) => box.extend(point), new gl.LngLatBounds())
    : null;
}

// A line in a colour token, from GeoJSON. Again with the same id, it replaces the points only.
export function line(map, id, data, { token = "--accent", width = 4 } = {}) {
  const source = map.getSource(id);
  if (source) {
    source.setData(data);
    return;
  }
  map.addSource(id, { type: "geojson", data });
  map.addLayer({
    id,
    type: "line",
    source: id,
    metadata: { token },
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": colour(token), "line-width": width },
  });
}
