# Vendored map libraries

Published builds from npm, stored and served gzipped. They are unchanged except that the source map comment
is removed and `pmtiles.mjs` gains `export default pmtiles;` on its last line. `../map.js` is the only file
that loads them.

| Package                     | Files                                 | Licence      |
| --------------------------- | ------------------------------------- | ------------ |
| `maplibre-gl` 6.23.1        | `maplibre-gl*.mjs`, `maplibre-gl.css` | BSD-3-Clause |
| `pmtiles` 4.5.0             | `pmtiles.mjs`                         | BSD-3-Clause |
| `@protomaps/basemaps` 5.7.2 | `basemaps.mjs`                        | BSD-3-Clause |

To update one, put its `dist` file here with `gzip -9 -n` and change the version in this table and in
`../map.js`: a browser keeps each file for a year under that version.
