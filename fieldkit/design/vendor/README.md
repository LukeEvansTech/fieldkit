# Vendored map libraries

Published builds from npm, unchanged except that the source map comment is removed and `pmtiles.mjs`
gains `export default pmtiles;` on its last line. `../map.js` is the only file that loads them.

| File                                | Package                   | Licence      |
| ----------------------------------- | ------------------------- | ------------ |
| `maplibre-gl*.mjs`, `maplibre-gl.css` | `maplibre-gl` 6.23.1      | BSD-3-Clause |
| `pmtiles.mjs`                       | `pmtiles` 4.5.0           | BSD-3-Clause |
| `basemaps.mjs`                      | `@protomaps/basemaps` 5.7.2 | BSD-3-Clause |

To update one, copy its `dist` file here and change the version in this table and in `../map.js`: a
browser keeps each file for a year under that version.
