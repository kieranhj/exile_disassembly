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
- `sprites.py` — sprite pixel decoder *(not yet implemented)*.
- `palette.py` — palette resolver *(not yet implemented)*.
- `render_world.py` — pre-renders the full world to
  `data/world.png` *(not yet implemented)*.
- `viewer.py` — pygame UI *(not yet implemented)*.
