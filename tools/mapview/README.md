# mapview

Pygame-based map visualiser for Exile. Renders the full 256×256
square world, shows each tile's provenance (procedural, mapped,
authored, fallback, literal), and lets you pan and zoom.

Implementation plan: `docs/plans/mapview.md`.

## Quick start

```sh
pip install -r requirements.txt
python extract_tables.py     # parses exile.6502 → generator_tables.py
python render_world.py       # builds data/world.png (and other assets)
python viewer.py             # the interactive tool
```

Re-run `extract_tables.py` if `exile.6502` changes; re-run
`render_world.py` if the port or sprite data change. The viewer
picks up the regenerated files automatically.

## Files

- `extract_tables.py` — parses constant tables out of `exile.6502`
  into the generated `generator_tables.py`.
- `generator.py` — Python port of `calculate_background` and
  `determine_background`. Pure function of `(square_x, square_y)`.
- `test_generator.py` — hand-traced regression tests.
- `sprites.py` — sprite pixel decoder.
- `palette.py` — palette resolver.
- `dump_atlas.py` — debug script; renders the full sprite atlas
  and a handful of sample sprites to `data/*.png`.
- `render_world.py` — pre-renders the full world to
  `data/world.png` plus provenance and metadata.
- `viewer.py` — pygame UI with pan/zoom, overlays, tile inspector.

## Controls

- **Middle-mouse drag** or **arrow keys** — pan
- **Mouse wheel** — zoom (1×–16×, integer steps, centred on cursor)
- **P** — toggle provenance tint (procedural / mapped / authored /
  fallback / literal)
- **G** — toggle tile gridlines (visible at ≥4× zoom)
- **S** — save a screenshot to `data/screenshot_NN.png`
- **Esc** — quit
