# Plan — Map Visualisation Tool

Tool to render and inspect the entire Exile world, with pan/zoom and
provenance overlays showing which tiles are procedural, which come
from the `map_data` table, and which are authored overrides.

See `docs/landscape.md` for the generator background and
`docs/sprites.md` for the pixel format.

## Goals

- Render the full `256 × 256` square world to a single pixel-accurate
  image using the game's actual sprite data and palette.
- Let the user pan and zoom smoothly down to individual pixels.
- Colour-code every tile by provenance (procedural / mapped /
  authored / fallback / literal) via a toggleable overlay.
- Surface per-tile metadata on hover: sprite ID, orientation, hash
  intermediates (`f_xy`, `f2_xy`, `f3_xy`), matched handler, water
  level at that X, wall collision profile.
- Toggleable supplementary overlays: water level, wall geometry,
  hash-point candidates, terrain-type bands.

## Non-goals

- Live animation of water/scrolling/objects. Static map only.
- Area-aware palette switching. One fixed palette for v1; if
  landscape visibly depends on area palette we revisit.
- Editing. Read-only.
- Emulator-grade correctness — we rely on the port plus eyeball
  validation against in-game screenshots.

## Tech stack

- Python 3 + pygame (matches `tools/samples.py` and `tools/sounds.py`;
  user preference).
- No web front-end. Everything runs in a native window.
- Sprite and map bytes are read from the assembled ROM
  (`tmp/exileb.new` — produced by `make`). This is cleaner than
  parsing `equb` lines out of the source.
- `requirements.txt` in `tools/mapview/` pins pygame.

## Provenance categories

Each tile is classified into exactly one of:

| # | Label      | When it applies | Overlay colour (proposal) |
| :-: | ------- | --------------- | ----- |
| 1 | Procedural | `not_mapped` / `not_mapped2` path taken; result ≥ `$09` | transparent (no tint) |
| 2 | Mapped     | Both hashes < `$20`; byte came from `map_data` | cyan tint |
| 3 | Authored   | Procedural slot `$00..$08` matched in `background_objects_x_lookup` | magenta tint, handler-name label |
| 4 | Fallback   | Procedural slot `$00..$08` with no match; used `lookup_for_unmatched_hash` | yellow tint |
| 5 | Literal    | The grass frond at `($40, $4F)` | red outline |

The classifier is a side-effect of the algorithm port: we already
compute everything we need in `calculate_background`.

## Components

### 1. Algorithm port — `tools/mapview/generator.py`

Python translation of `calculate_background` (4057) and the
`determine_background` wrapper (3960). Pure function; no I/O.

Inputs: `square_x`, `square_y`.
Outputs: a dataclass with:

```
sprite: int          # $00..$3F
orientation: int     # $00/$40/$80/$C0
provenance: Provenance   # enum
f_xy, f2_xy, f3_xy: int  # hash intermediates, for inspector
matched_override_idx: int | None  # index into background_objects_* arrays
handler_byte: int | None  # from background_objects_handler_lookup
is_literal: bool     # True only for ($40,$4F)
```

Contains Python copies of the constant tables:

- `map_data` (1024 bytes, source lines 12968–13167). Parse the
  `equb` lines once into a `bytes` constant.
- `background_objects_range_minus_one` / `_range` /
  `_data_offset` / `_type_offset` (932–941).
- `background_objects_x_lookup` (942–962).
- `background_objects_handler_lookup` (964–980).
- `lookup_for_unmatched_hash` (2801).
- `background_lookup` (2795) for the procedural fallback paths.

All pulled from the assembly by a small bootstrap script
(`tools/mapview/extract_tables.py`) rather than hand-copied.

### 2. Sprite decoder — `tools/mapview/sprites.py`

Parses sprite pixel data out of the assembled ROM. Two modes:

1. **From the assembled binary** (`tmp/exileb.new`). The sprite
   pixel bytes are at a fixed offset determined by the linker; we
   compute it from the source by parsing the `.sprite_data` label's
   assembled address out of the BeebAsm listing file
   (`tmp/exileb.lst`).
2. **From the source** as a fallback: walk `equb` lines between
   `.sprite_data` and `.sprite_width_lookup`.

Implements the unpack described in `docs/sprites.md §Pixel encoding`:
each `ABCDabcd` byte yields 4 pixels `Aa Bb Cc Dd`, each a 2-bit
index into a per-sprite 4-colour palette. Returns, for each sprite
ID `0..0xC0`-ish, the width and height in pixels (from the width
and height lookups at 13251/13270) and a 2-D `numpy` array of
palette indices.

### 3. Palette resolver — `tools/mapview/palette.py`

Converts a `this_object_palette` byte into four physical colours.

- High nibble is the primary **logical colour** directly (range
  0..15, the full BBC logical space including flashing colours
  8..15). `pixel_table` at 5067 is only used by the plotter when
  building an output byte; for decoding, just take the high
  nibble.
- Low nibble is a pair index into `palette_value_to_pixel_lookup`
  (1517). Each entry is a **BBC Mode 2 pixel pair byte**, not a
  nibble-packed colour pair — the two logicals are extracted
  via bit-interleaving: left = bits (7,5,3,1), right = bits
  (6,4,2,0). See `docs/sprites.md §Pixel encoding` for the bit
  layout. Extracting as high/low nibbles is wrong and silently
  aliases to unrelated colours.
- BBC Mode 2 only has **eight fully-saturated physical colours**.
  Any other perceived colour ("brown", "orange", "purple",
  "olive") is a texture pattern of alternating primaries. Don't
  hand-code mid-tones for logical 0; the dither emerges
  naturally when the palette slots are decoded correctly.
- Logical → physical for v1: the standard BBC default
  palette (logical 0..7 → physical 0..7; 8..15 pick one of the
  flash pair's primaries). Exile programs the Video ULA
  per-area, so a full-fidelity render would need the runtime
  palette — for v1, default mapping is good enough.

Tile palette is a function of `(sprite_sheet_type, square_y)` —
`wall_palette_zero_lookup` (2803), `wall_palette_four_lookup`
(2806), `wall_palette_three_lookup` (2813). Port
`setup_background_sprite_values_from_08_09` (5918) so we get the
same palette the game would have drawn.

### 4. World pre-renderer — `tools/mapview/render_world.py`

One-shot script. For every `(x, y)` in the 256×256 grid:

1. Call `generator.determine_background(x, y)` → metadata.
2. Resolve the sprite to 8×8 palette indices via `sprites.py`.
3. Resolve the palette via `palette.py`.
4. Compose into a `(2048, 2048, 3)` numpy RGB array.

Also produces a parallel `(256, 256)` provenance array (one byte per
tile) and a JSON with per-tile metadata for the inspector.

Output: `tools/mapview/data/world.png`,
`tools/mapview/data/provenance.npy`, `tools/mapview/data/tiles.json`.

These are cached on disk and only regenerated when
`tmp/exileb.new` or the port itself changes (simple mtime check).

### 5. Pygame viewer — `tools/mapview/viewer.py`

Main entry point. Loads the pre-rendered world and runs the
interactive loop.

- **Window**: 1280×800 default, resizable.
- **Pan**: middle-mouse drag, or arrow keys.
- **Zoom**: mouse wheel, centred on cursor. Integer zoom levels
  from 1× to 16× so pixel edges stay sharp.
- **Tile cursor**: a 1-tile outline follows the mouse; the inspector
  panel (right sidebar, 300 px wide) shows the hovered tile's full
  metadata.
- **Overlay toggles**: keyboard shortcuts. `P` = provenance tint,
  `W` = water level line, `C` = collision profile for hovered tile,
  `H` = hash-point-8 candidates, `T` = terrain-type bands.
  Help text in a bottom-left corner.
- **Jump-to-coordinate**: `G` opens a tiny text prompt for
  `(x, y)`; press enter to centre the view on that tile.
- **Screenshot**: `S` saves the current view to a PNG.

Render strategy: one master `pygame.Surface` holding the pre-rendered
world at native 1×. Each frame, blit a scaled sub-rect onto the
screen using `pygame.transform.scale` (nearest-neighbour). Measure
whether blitting 2048² scaled is fast enough; if not, fall back to
blitting only the visible rect before scaling.

### 6. Overlays — `tools/mapview/overlays.py`

Each overlay is a function `(view_state, world_data) -> Surface or
immediate-mode draw calls`. Plain functions, no framework.

- **Provenance tint**: one of 5 translucent fills per tile.
  Pre-rendered to a second 2048² surface so only the final blit
  differs.
- **Water level**: reads `water_level_by_x_range` (1054); draws a
  horizontal line per X segment at the right Y.
- **Wall collision**: reads `wall_base_y_lookup` (258) for the
  hovered tile's sprite ID; draws the walkable floor outline inside
  the tile's bounding box.
- **Hash-point-8 candidates**: highlight tiles whose procedural
  output was slot `$08`, regardless of whether they matched. Useful
  for seeing the raw distribution of authored-override candidates.
- **Terrain-type bands**: colour fills for mushroom, lava, and bush
  zones based on which branch of the procedural fallback returned
  the tile.

### 7. Tile inspector panel

Part of `viewer.py`. Fixed-position sidebar showing, for the hovered
tile:

```
Tile (x, y) = ($A3, $71)
Provenance: mapped
Sprite:     $2D  orientation $80 (H-flip)
Hash:       f_xy=$4A  f2_xy=$1C  f3_xy=$37
Palette:    primary=$3 pair=$6  → [black, yellow, green, red]
Water Y:    $94 (12 tiles below this tile)
Handler:    — (no override)
Wall:       [ascii sparkline of collision profile]
```

For authored tiles, replace "Handler: —" with a symbolic handler
name plus the override-table index.

### 8. Handler-name index — `tools/mapview/handlers.py`

Static dict mapping entries in `background_objects_handler_lookup`
to human names where we can identify them. Starts small — the
obvious ones are teleporters, switches, and keys, which have named
handler labels in the disassembly (`handle_teleport_beam`,
`handle_switch`, etc.) — and can be filled out as we learn more.

For unknown entries, fall back to showing the raw byte. The
inspector should make it visually obvious which category we're in.

## Phases / milestones

1. **Scaffold + extract_tables.py** — `tools/mapview/` dir,
   `requirements.txt`, a script that parses the constant tables out
   of `exile.6502` into a Python module (`generator_tables.py`).
   Unit-test by checking a few known values against hand-read bytes.
2. **Algorithm port** — `generator.py`. Hand-trace three coordinates
   from the assembly, verify the port matches bit-for-bit in a
   small `test_generator.py`.
3. **Sprite + palette decoder** — `sprites.py`, `palette.py`. Decode
   a handful of sprite IDs, save them as PNGs, eyeball against
   `tools/exile_sprites.png`.
4. **World pre-renderer + static output** — `render_world.py`.
   Produces `data/world.png`. Eyeball against an in-game screenshot
   (e.g. the opening-area overground).
5. **Viewer v0** — `viewer.py` with pan/zoom only, no overlays.
   Confirms rendering and navigation feel right.
6. **Provenance overlay + inspector** — the primary ask. Wire in
   the metadata JSON and add the `P` toggle plus sidebar.
7. **Supplementary overlays** — water, wall, hash-point-8, terrain
   bands. Each is its own small pass.
8. **Polish** — jump-to-coordinate, screenshot key, help text,
   README.

Each phase is commit-worthy on its own and leaves a working tool.
Expect 1–3 sessions per phase.

## Directory layout

```
tools/mapview/
├── README.md
├── requirements.txt          # pygame, numpy
├── extract_tables.py         # parses exile.6502 → generator_tables.py
├── generator_tables.py       # generated; do not edit
├── generator.py              # determine_background + calculate_background
├── sprites.py                # sprite pixel decoder
├── palette.py                # palette resolver
├── handlers.py               # handler name index
├── overlays.py               # overlay renderers
├── render_world.py           # one-shot pre-render
├── viewer.py                 # pygame entry point
├── test_generator.py         # hand-traced correctness tests
└── data/                     # generated; gitignored
    ├── world.png
    ├── provenance.npy
    └── tiles.json
```

A `make mapview` target builds the ROM if needed, runs
`extract_tables.py` and `render_world.py`, and invokes `viewer.py`.
Running the viewer with up-to-date data files skips the build.

Add `tools/mapview/data/` and `tools/mapview/generator_tables.py`
to `.gitignore` — both are generated.

## Validation

- **Unit-level**: `test_generator.py` covers hand-traced samples
  for each of the five provenance categories. Run in CI.
- **Visual**: for each phase that produces pixels, compare against
  a screenshot from a known in-game location (the starting room
  above the surface, the first teleporter chamber). No pixel-diff
  tooling — eyeball only.
- **Future**: if the eyeball pass finds discrepancies we can't
  resolve, bring in a headless 6502 emulator (e.g. `py65`) to run
  `determine_background` on the actual ROM for a sample of
  coordinates and diff. Not in scope for v1.

## Open questions (revisit once v1 is running)

- **Area palette switching.** If screenshots show obvious colour
  drift vs the tool, we need to port the per-area palette setup.
  Which handlers write `palette_register_data` and under what
  conditions? `palette.py` is the place to centralise this.
- **Sprite flipping fidelity.** The plotter's H-flip logic
  (`sprites.md §Flipping`) involves pixel-pair swaps and direction
  reversal. For a static tile render, the simpler model — "flip
  the palette-index grid along the appropriate axis" — is usually
  correct, but edge cases around odd widths might diverge. Worth a
  targeted eyeball check.
- **Dynamic objects placement.** Some authored overrides spawn
  objects rather than drawing a static sprite. The tool should
  probably render *where those objects appear at level-load* — but
  the spawn positions depend on `background_objects_data` and
  handler logic. For v1, show the tile as "dynamic spawn: <handler
  name>" and let the user read the handler for details; we can
  render the spawned object sprite in a later pass.
- **Map-data provenance sub-classification.** The 1024-byte
  `map_data` table fetches use a 10-bit index split across 4 pages;
  the four pages likely have distinguishable roles (structural vs
  texture). Colouring the `mapped` category by page might make the
  authored-shape structure jump out visually.
