# Exile — Landscape Generation

Reading notes on how Exile assembles its game world out of a
procedural terrain algorithm plus a sparse layer of authored data.
All line numbers are in `exile.6502`. Label names are human-assigned
during reverse engineering; they are descriptive, not canonical.

## Overview

The Exile world is laid out on a 2-D grid of **squares** — 8×8-pixel
tiles, in an effectively `256 × 256` coordinate space. For each
square, the engine has to answer two questions:

1. **What does it look like?** — a sprite ID and an orientation
   (0°/horizontal flip / vertical flip / both).
2. **Is there anything special about it?** — a per-square override
   that can inject hand-authored objects (teleporters, switches, key
   blocks, named locations) on top of the procedural output.

Both answers are computed on demand, when the square is about to
become visible. There is no "loaded map" in RAM; there is a 1024-byte
lookup table of pre-baked bytes for patches the algorithm can't
produce on its own, plus two sparse tables of authored-object
coordinates, plus the code of `calculate_background` itself.

Combined, that's enough data to describe the entire world in a few
kilobytes. This document walks through how.

## Coordinate system

- Square coordinates are 8-bit, with `square_x` in zero page at `$95`
  and `square_y` at `$97`. This gives a nominal `256 × 256` grid;
  much of the edges are not playable.
- The viewport tracks its top-left corner in
  `screen_start_square_x` / `_y` (high bytes of square coordinates,
  pixels-within-square in the `_low` companions). When the player
  moves far enough for a new tile to enter view, `refocus_on_player`
  (3790) updates the screen-start variables and sets
  `scroll_x_direction` / `scroll_y_direction` to tell the renderer
  which edge needs new tile data.
- The world wraps in Y in the range `$C0..$FF` (treated as
  `$7A..$B9`, see the `SBC #$46` at 4077) and the range `$00..$3D`
  (treated as `$0A..$47`, see `ADC #$0A` at 4089). In X there is no
  wrapping; nothing in `calculate_background` transforms `square_x`
  before use.
- Inside a square, sub-pixel position is tracked separately (the
  `this_object_x_low` family in zero page); the landscape generator
  is called only with integer square coordinates.

## Two-layer architecture

`determine_background` (3960) is the top-level entry point. Given
`square_x` and `square_y`, it runs the two layers in sequence:

1. **Procedural layer.** Call `calculate_background` (4057), which
   returns a single byte. The top two bits are orientation flags
   (`$C0` mask); the low six bits are a sprite ID in the range
   `$00..$3F`.

2. **Authored-data layer.** If the sprite ID is in `$00..$08`, those
   nine IDs are reserved as **hash slots** for authored overrides.
   `determine_background` searches a sparse table keyed on
   `square_x` for an entry belonging to this slot; if one is found,
   the override's handler and data are applied. If none is found,
   the slot falls back to a default sprite from
   `lookup_for_unmatched_hash` (2801).

   Sprite IDs `$09..$3F` skip the override search entirely — they
   are pure procedural output, representing ordinary terrain.

The output of `determine_background` is a square sprite in
`square_sprite` (`$08`) and an orientation in `square_orientation`
(`$09`). A later call to `setup_background_sprite_values_from_08_09`
(5918) converts those into the final sprite ID and palette used by
the plotter.

## The procedural algorithm

`calculate_background` (4057) is one of the densest pieces of code
in the game. It implements a multi-stage noise function that
computes three intermediate values — `f_xy`, `f2_xy`, `f3_xy` — and
uses them both to decide **whether** a square should use the
pre-baked `map_data` table and, if not, to pick the terrain type
procedurally.

All three values are single bytes. The generator does not use
multiplication; the 6502 has no multiply instruction and the
rendering budget is scarce. Every operation is a shift, add, AND,
EOR or ADC, and the entire routine is straight-line code with no
loops.

### Stage 1 — the `f_xy` hash (4058–4067)

```
A = square_y
X = square_y                ; X preserves original for later
A = A >> 1                  ; LSR A
A = A ^ square_x            ; EOR square_x
A = A & $F8                 ; AND #$F8     (mask out low 3 bits)
A = A >> 1                  ; LSR A
A = A + square_x + C        ; ADC square_x
A = A >> 1                  ; LSR A
A = A + square_y + C        ; ADC square_y
f_xy = A
```

Written as a scalar hash:

```
f_xy = (((((y>>1) ^ x) & $F8) >> 1) + x + C0) >> 1 + y + C1
```

where `C0` is the carry left over from the `LSR A` at step 4 (i.e.
the low bit of `(y>>1) ^ x`) and `C1` is the carry left over from
the `LSR A` at step 7. In effect, this is a 4-round shift–XOR–add
mixer that folds both coordinates together. The `AND #$F8` in the
middle is the only mask — it throws away the low three bits of the
XOR so that neighbouring squares in X or Y don't produce
near-identical hashes at the low end.

`f_xy` ends up at `zp_various_9d`. It is used later as a source of
"localised randomness" inside the below-surface procedural terrain
(4152, and throughout the mushroom / lava branches).

### Stage 2 — Y-band normalisation (4068–4089)

Before computing `f2_xy`, the algorithm folds the Y coordinate into
a canonical working range:

```
if square_y < $79:
    if square_y < $48:
        if square_y >= $3E:
            goto not_mapped2           ; square is in "surface" band
        else:
            square_y += $0A            ; fold $00..$3D into $0A..$47
elif square_y < $BF:
    # already in $79..$BE: pass through
else:
    square_y -= $46                    ; fold $C0..$FF into $7A..$B9
```

The surface band `$3E..$47` (ten rows) is the only part of the Y
axis that is *never* considered mapped — `calculate_background`
always falls through to the procedural surface logic for those
values. Everything above and below is folded into a single working
range `$0A..$B9` which is what `f2_xy` will then hash.

### Stage 3 — `f2_xy` and `f3_xy` (4091–4103)

```
A = normalised square_y                ; from stage 2
STA f2_xy                              ; initial value (just y for now)

A = A & $A8                            ; keep only bits 3, 5, 7
A = A ^ $6F                            ; flip bits 0-3, 5, 6
A = A >> 1                             ; LSR A
A = A + square_x + C                   ; ADC square_x
A = A ^ $60                            ; flip bits 5, 6
A = A + $28 + C                        ; ADC #$28
STA f3_xy                              ; f3_xy = the above

A = A & $38                            ; keep only bits 3, 4, 5
A = A ^ $A4                            ; flip bits 2, 5, 7
A = A + f2_xy + C                      ; ADC f2_xy  (f2_xy still = y)
STA f2_xy                              ; f2_xy = the above  (overwrites y)
```

So the final `f2_xy` is a function of both `square_x` and the
Y-folded `square_y`, and `f3_xy` is a different function of the same
two inputs. Both are byte-valued.

### Stage 4 — the mapped-data decision (4104–4124)

```
A = Y = f2_xy                          ; TAY
A = A ^ $2C                            ; EOR #$2C
A = A + f3_xy + C                      ; ADC f3_xy
                                       ; A is now a joint function
                                       ;    of f2_xy and f3_xy

CPY #$20: BCS not_mapped2               ; if f2_xy >= $20, skip
CMP #$20: BCS not_mapped                ; if A     >= $20, skip

DEC square_is_mapped_data              ; flag: this square came
                                       ; from the map_data table
TAY
A = A << 3                             ; ASL x3
A = A ^ f2_xy                          ; EOR f2_xy
STA map_address                        ; low byte of pointer
TYA
A = A & $03
A = A + HI(map_data) + C               ; ADC #HI(map_data)
STA map_address_high                   ; high byte of pointer

LDY #LO(map_data)
LDA (map_address),Y                    ; the actual fetch
RTS
```

Two independent cutoffs gate the map-data path. If **either**
`f2_xy` or the combined `A = (f2_xy ^ $2C) + f3_xy` spills above
`$20`, the procedural generator takes over (`not_mapped` or
`not_mapped2`). Only squares for which *both* hashes happen to fall
in the low 32 of the byte range get their terrain from the
`map_data` table.

When they do, the fetch is built from a 10-bit index packed into
two bytes: the low byte is `((A << 3) ^ f2_xy) + LO(map_data)` and
the high byte is `(A & 3) + HI(map_data)`. The 6502 indirect-Y
addressing mode resolves the full address as
`pointer + Y = pointer + LO(map_data)`, which simplifies to
`map_data[((A & 3) << 8) | ((A << 3) ^ f2_xy)]`.

`map_data` (12967) is **exactly 1024 bytes** — 4 pages × 256 bytes,
matching the 10-bit index. Its size and position in the source file
are fixed: it lives at the very end of the main code segment,
immediately before the sprite data (13168).

The table holds pre-baked square values (sprite + orientation). It
exists because the procedural-only layer cannot produce certain
specific shapes — pre-baked walls for rooms, pipe fragments,
doorways — in sufficient density or at specific locations. Roughly
speaking, the low-hash regions are where Exile's hand-sculpted
*shape* data lives, while the high-hash regions are where the
algorithm-driven *texture* lives.

### Stage 5 — procedural fallbacks (4132–4350)

If the square is not mapped, the generator branches on the raw
(pre-normalised) Y coordinate held in X since line 4059:

```
if square_y <  $4E:  return EMPTY_SPACE    ; above the surface
if square_y == $4E:  return BUSHES         ; surface vegetation row
if square_y == $4F:
    if square_x == $40:
        return GRASS_FROND                 ; one specific landmark
    else:
        return WALL_SURFACE                ; via background_lookup[1]
else:
    fall through to below_surface
```

The surface layer (`$4E`/`$4F`) is effectively two rows high. The
`(square_x, square_y) = ($40, $4F)` cell is hard-coded to the grass
frond sprite — a tiny bit of authored content baked straight into
the terrain algorithm. This is the *only* per-coordinate literal in
the whole generator.

Below the surface (`square_y >= $50`), the generator enters its
most elaborate region (4151–4350). It considers, in order:

#### Mushrooms (4151–4193)

The decision of whether a square becomes a mushroom is gated by
three checks:

1. A sign-dependent X-range check:
   `if (square_y bit 7 clear): valid = square_x + $1D < $5E`
   else `valid = square_x + $07 < $2B`. This restricts mushrooms to
   certain X bands, different on upper vs lower halves of the world.

2. `f_xy & $E8` must not exceed `square_y` — a density filter that
   makes mushrooms rarer as `f_xy` grows.

3. A second per-square hash must resolve to zero:
   `((((2*y + y) >> 1) + y) & $E0) + x) & $E8 == 0`. This is the
   local-placement mask — only roughly one square in a few dozen
   qualifies.

If all three pass, the generator emits sprite `$0E` (floor
mushroom), unless `(square_x >> 3) == $0A` in which case it emits
`$8E` (ceiling mushroom). The shift-divide by 8 on X is how the
"ceiling variant" is given its own X signature.

The mushroom branch also requires `square_y >= $80`
(`BPL via_return_background_empty` at 4181): no mushrooms in the
upper half of the world.

#### Hash points (4194–4218)

If the square didn't qualify as a mushroom, another hash is
computed:

```
A = ((f_xy >> 2) & $30) >> 1           ; keep bits 4, 5
A = A + square_x + C
A = A >> 1
A = A ^ square_x
A = A >> 1
A = A ^ square_x
A = A + square_x + C
A = A & $FD                            ; clear bit 1
A = A ^ square_x
A = A & $07
```

If the result is zero and a further `(x >> 1) + y) & $30 == 0`
check passes, the generator emits sprite `$08` — which, because
`$00..$08` are authored-override slots, means "run the
background-objects hash lookup on this square". Hash-point eight is
therefore where authored objects can be placed in the deep world;
the procedural noise sparsely nominates candidate squares, and the
authored-override table decides whether any particular candidate
gets specialised.

#### Lava and rock (4219–4350)

The remaining branch (`L187F` onwards) computes yet another hash,
this time an EOR-heavy one:

```
A = (((f_xy & $68) + y) >> 1 + y) >> 1 + y & $FC) ^ y & $17
```

If that resolves to zero, the generator is in "detail lava"
territory — it does further arithmetic against `square_x` to pick
between a half-dozen sprite variants (returning via
`background_lookup`, 2795, which is the palette of base-terrain
sprites `$19,$2D,$ED,$6D,$AD,$2D,$ED,...`). If non-zero, it falls
through to `background_is_114f_lookup_with_top_of_9d` (4321), which
returns one of the ambient cavern-rock sprites indexed by the top
bits of `f_xy`.

A small auxiliary routine, `some_background_calc_thing` (4351), is
called from two places in this branch (4268, 4286) to produce
additional per-square flags — specifically, it folds `f_xy` bits
against `square_y` and `square_x` to yield a carry and a Y register
value that the caller uses to select the sprite variant. The
self-modifying `ADC` at `L1961` (4369) takes its immediate operand
from the previous line (`EOR #$E5 ; STA L1961+1`), which is the
algorithm adjusting its own behaviour based on the specific bit
pattern of the current square.

There is no global "biome" switch. What looks like biome variation —
cavern here, mushroom forest there, lava pools elsewhere — is
entirely a consequence of which hash buckets `(square_x, square_y)`
happen to fall into. Two squares far apart that happen to share a
hash signature will look identical; two squares right next to each
other that land in different buckets will look very different.

## The authored-data overlay

`determine_background` (3960) wraps `calculate_background` with a
lookup that only fires on the nine special sprite IDs `$00..$08`.
Any procedural output in that range is treated as "this square *may*
have an authored override; check the table."

The table itself is a sparse array:

```
background_objects_range_minus_one    (932)   ;  1 byte sentinel
background_objects_range              (934)   ;  9 bytes
background_objects_data_offset        (937)   ;  9 bytes
background_objects_type_offset        (940)   ;  9 bytes
background_objects_x_lookup           (942) ; ~256 bytes
background_objects_handler_lookup     (964) ; ~256 bytes
```

Each of the nine slots occupies a contiguous range of indices in
`background_objects_x_lookup`. The ranges are cumulative: slot 0
runs from `0` (from `background_objects_range_minus_one`) to `$1D`
(exclusive, from `background_objects_range[0]`); slot 1 runs from
`$1D` to `$39`; and so on up to slot 8 at `$F6..$FE`. Each byte in
that range is an **X coordinate** at which this slot has an
authored override.

### The sentinel search (3987–4000)

The lookup is implemented as a linear scan with a sentinel — a
classic technique from pre-cached-branch-prediction micro-optimisa­
tion. Given a slot `Y` in `$00..$08` and an X coordinate to look up:

1. Backup the byte at `background_objects_x_lookup[range[Y]]` (the
   first byte of the *next* slot).
2. Write `square_x` to that slot, turning it into a sentinel.
3. Linear-scan the slot from `range[Y-1]` upward for a byte equal
   to `square_x`.
4. The loop always terminates — at worst it hits the sentinel.
5. If the match position equals `range[Y]` (the sentinel slot), the
   scan found *only* the sentinel, meaning the authored table has
   no entry for this square. Fall through to the
   `lookup_for_unmatched_hash` path.
6. Otherwise the position is the real match index `X`. Use it to
   read:
   - `background_objects_data_offset[Y] + X` → index into
     `background_objects_data` (1435) for the override's data byte.
   - `background_objects_type_offset[Y] + X` → index into
     `background_objects_type` (1452) for its type.
   - `background_objects_handler_lookup[X]` (964) → the sprite (or
     handler-index) the square becomes.
7. Restore the backed-up byte.

The sentinel-search is important for the game: since every
procedurally-generated "hash-point eight" (the most common slot by
far) goes through this routine, the routine has to be fast and
robust. Without the sentinel the loop would need a per-iteration
bounds check; the sentinel turns the inner loop into a tight
`INX / CMP / BNE` on three instructions.

### Where the authored data lives

- **The "X grid"** — `background_objects_x_lookup` — is just a
  scrambled permutation of X coordinates, grouped by slot. The
  order within a group is a memory-layout artefact; the search
  doesn't care.
- **The handlers** — `background_objects_handler_lookup` — are
  mostly sprite IDs `$00..$3F` (with orientation bits). Where the
  top two bits are non-orientation, the entry is actually a
  handler-table offset, dispatched via `handle_background_object`
  (4050), which can spawn dynamic objects (teleporters, switches,
  etc.) rather than just draw a static tile. This is how the
  landscape engine plants seeds for the object system — when a
  player moves into view of a tile with a dynamic handler, the
  handler runs and (via the main loop's object dispatch) creates
  the actual interactive object in an empty slot.
- **The types and data bytes** — `background_objects_data` (1435)
  and `background_objects_type` (1452) — parameterise those
  handlers. Together they spell out specifics like "this is the
  red key door" or "this teleporter sends you to position
  (X, Y)".

### The fallback sprite

If no authored entry matches, the procedural slot ID `$00..$08`
falls back to one of nine generic sprites from
`lookup_for_unmatched_hash` (2801):

```
$1B,$5A,$19,$19,$1E,$13,$24,$2C,$19
```

These are the "ordinary" appearances for squares that the
procedural noise marked as candidate slots but that the authored
table had no opinion on: most hash-point-eights become sprite
`$19` (empty space), a few become sprite `$1B` (bush/rock),
etc. The nine-element array makes the fallback depend on *which*
slot the procedural layer nominated — different hash buckets
produce different default scenery.

## The strip cache and walker

The generator is driven by the scrolling system. It runs only when
the player's motion exposes a new strip of screen, and only for the
newly-exposed squares — never the whole screen, never all at once.

`redraw_screen` (8770) is the strip-redraw entry point, called from
the main loop's per-player pass at line 5017. Its behaviour
depends on which axis scrolled:

- **Scrolling X** (8773–8837): set `square_x` to the leading edge,
  `square_y` to the top of the screen. The strip length is 4
  (Model B) or 8 (Master/SRAM) squares, plus one extra if
  `screen_start_square_x_low` is non-zero (8915–8918). Arrange for
  the strip loop to `INC square_y` between squares.
- **Scrolling Y** (8839–8907): set `square_y` to the leading edge,
  `square_x` to the left of the screen. Strip length is always 8,
  plus the same fractional-extra adjustment. Arrange for the strip
  loop to `INC square_x` between squares.

Either way, control arrives at the strip loop (8910–8939) with:

- `square_x` and `square_y` holding the starting coordinate;
- `plotter_x` (= `strip_length`) holding the count;
- A self-modified `INC` instruction at `L378A` (8938) that advances
  whichever axis is perpendicular to the scroll.

Each iteration:

```
JSR determine_background                 ; compute sprite + orientation
STA background_strip_cache_sprite,X       ; into the 9-entry cache
LDA square_orientation
STA background_strip_cache_orientation,X
INC square_x   -or-   INC square_y        ; self-modified
```

Only nine bytes of cache (`background_strip_cache_sprite` at 983
and `_orientation` at 981) are needed because the maximum strip
length is 8 squares + 1 fractional extra. The cache is transient —
it lives only between the strip-redraw pass and the corresponding
`plot_background_strip_from_cache` call (2695, main loop line
5024). Once drawn, it's thrown away.

The strip approach is why the landscape generator can afford to be
expensive. `calculate_background` runs at most eight or nine times
per frame in the worst case (fast scrolling), not once per visible
square. A player standing still calls it zero times. Most objects
that come into view arrive at the rate of at most one row per
frame.

A second piece of state, `call_object_handlers_when_redrawing_screen`
(computed at 3791–3803), tells the strip loop whether to invoke
authored-object handlers this pass. It's set to `$80` only when a
new square is actually exposed; mid-square scrolling leaves it
zero, so the override handlers don't re-fire on every pixel of
motion.

## Resolving a square to a sprite and palette

After the strip cache is populated, the values in it are still
logical square sprites in the range `$00..$3F` plus orientation
bits. These are translated to actual plot-time sprite IDs and
palette values by `setup_background_sprite_values_from_08_09`
(5918), which the plotter calls via
`plot_background_strip_from_cache` → `plot_background_square`
(2726) on its way to the standard sprite pipeline.

The conversion reads `square_sprite` (`$08`) and
`square_orientation` (`$09`) from the cache, looks up per-type
palettes (the `wall_palette_*_lookup` tables at 2803, 2806, 2813),
and produces:

- a `this_object_sprite` value (bottom 7 bits of
  `background_sprite_lookup[sq]`; top bit of that lookup is for
  wall-collision geometry only, *not* for plot flipping — the
  plotter masks it off with `AND #$7F` at 6042),
- a `this_object_palette` value. Its high nibble is the primary
  logical colour (0–15, direct) and low nibble is a pair index
  into `palette_value_to_pixel_lookup` whose entry is a Mode 2
  pixel pair — see `docs/sprites.md §Pixel encoding` for the
  bit-interleaving that extracts the two pair logicals,
- `this_object_flipping_flags` from the orientation bits.
- per-tile sub-square anchor coordinates
  `this_object_x_low = 0` or `$F2 - sprite_width_byte` (H-flip)
  and `this_object_y_low = bg_y_off & $F0` or a V-flip variant
  involving `sprite_height_lookup[obj] + y_off | $07 ^ $FF`. In
  256-scale-per-square units; `/ 32` gives the pixel offset
  within the tile.

The square system therefore uses the same plot pipeline as every
other object in the game; it differs only in *how* the sprite and
palette get chosen.

## Wall collision geometry

Although the *plotter* only cares about sprite IDs and orientation,
the *physics* side of the engine needs to know, for each square
type, what the walkable floor profile looks like — a square can
contain a ramp, a ceiling spike, a flat floor, a diagonal wedge, or
be entirely solid. This information lives in `wall_base_y_lookup`
(258), a 168-byte table addressed by `(square_type, sub_x)` where
the type index is the sprite ID masked down to a small set and the
sub-x is one of eight positions within the square.

Physics handlers read the table directly via `wall_collision_*`
zero-page slots (`$18..$1E`). The table is completely separate from
the sprite data: there is no mechanism for authored squares to
provide custom collision geometry, so every possible authored
handler eventually reduces to one of the 16-or-so wall-base
profiles defined in the lookup.

The effect is that collision is a pure function of sprite ID:
changing a square's sprite (by the procedural generator choosing a
different variant in a neighbouring region) automatically changes
its walkable surface, with no extra data.

## Water and lava

Water is **not** placed by the procedural generator. There is no
"water tile" in the square vocabulary; water is a global state
variable.

`water_level_by_x_range` (1054) holds a per-X-region water height.
`get_water_level_for_x` (7284) reads it, and every object
processed by the main loop gets a `this_object_water_level` (`$20`)
derived from its current X position. The sprite plotter, and the
physics code, use that value — not the square grid — to decide
what happens at a given `(x, y)`. This is how water can rise and
fall over gameplay time (it's a single variable being mutated) even
though the landscape itself is a static, deterministic function of
coordinates.

Lava, in contrast, *is* procedural — the lava/rock branch at 4219
onwards produces sprite variants that look like lava and have
lava-typed collision behaviour. There is no dynamic lava level; a
square is lava because of its hash signature, forever.

## Summary — putting it all together

To draw the square at `(x, y)`:

1. **Stage 1.** Compute `f_xy` from a 4-round shift–XOR–add mix of
   `x` and `y`.
2. **Stage 2.** Fold `y` into a canonical range (handling the
   $C0-$FF and $00-$3D wraps).
3. **Stage 3.** Compute `f2_xy` and `f3_xy` from the folded `y` and
   `x`.
4. **Stage 4.** If both `f2_xy` and `(f2_xy ^ $2C) + f3_xy` are
   below `$20`, fetch the square from the 1024-byte `map_data`
   table. Otherwise fall through.
5. **Stage 5.** Branch on raw `y`:
   - Above `$4E`: empty.
   - `$4E`: bushes.
   - `$4F`: grass frond if `x == $40`, otherwise wall surface.
   - `>= $50`: try mushrooms, then authored-slot hash points, then
     lava/rock detail, then generic cavern sprite.
6. **Authored layer.** If the result is in `$00..$08`, run the
   sparse `background_objects_x_lookup` sentinel search. If it
   finds `x`, use the matched handler; otherwise use the slot's
   fallback sprite from `lookup_for_unmatched_hash`.
7. **Render.** Cache the result in the 9-entry strip cache and let
   the object plotter deal with it.

The whole thing is driven by a single function of two bytes — no
game state, no RNG, no save-file data touches
`calculate_background`. Every byte of the world is a pure function
of its coordinates plus the fixed bytes of `map_data` and the
authored-objects tables. That is why Exile can fit 16 KB.

## Reader's guide — where to go next

- **`handle_background_object`** (4463, called from the dispatcher
  at 4050) is the entry point through which authored overrides
  promote themselves to real interactive objects. Reading it
  alongside the handler table gives the full picture of how a
  teleporter tile becomes a working teleporter.
- **The map_data bytes** are not meaningless. Each byte encodes a
  `(sprite, orientation)` pair in the same format as the procedural
  output. A short BeebAsm-free script could turn the 1024 bytes
  into a 32×32 preview image showing exactly what shape data the
  authors hand-painted.
- **`some_background_calc_thing`** (4351) is the least-understood
  piece of the generator. It has at least two calling conventions
  (one in `L18C1` returning a sprite delta, another in `L18DF`
  returning a branch direction), and its self-modifying `ADC #imm`
  at 4369 makes naive tracing misleading — the immediate operand
  changes depending on bit 5 of `f_xy`.

## Open questions

- The specific semantic of the four pages of `map_data`. A
  byte-count bucket analysis would show whether particular `(A & 3)`
  pages are sprite-oriented vs layout-oriented.
- The reason for the specific constants `$0A`, `$46`, `$4E`, `$4F`
  that define the Y bands. They are almost certainly tied to the
  water-level variable's natural range and the vertical span of
  the visible play area, but the mapping isn't documented in the
  disassembly comments.
- Whether the `$40, $4F` grass frond is the *only* hard-coded
  per-coordinate literal, or whether there are more hiding in the
  below-surface branches as magic-number comparisons
  (`CMP #$xx` values that only ever match one specific `square_x`).
