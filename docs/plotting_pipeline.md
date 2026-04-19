# Exile — Landscape & Sprite Plotting Pipeline

End-to-end notes on how the procedural landscape generator and the
sprite plotter combine to produce a pixel on screen. Written after
porting the whole pipeline to Python for the `tools/mapview/`
visualiser — the aspects highlighted here are the ones that
repeatedly bit the port until the output started to match the
reference. Cross-references `docs/landscape.md`, `docs/sprites.md`
and `docs/architecture.md`; read those first for component-level
detail.

## The pipeline, as data

To draw the tile at square coordinate `(sx, sy)`, the game walks
**four lookups** in order:

```
(sx, sy) ──► calculate_background ──► raw byte (sprite | orientation)
                                            │
                                            ▼
                                determine_background authored-override
                                            │
                                            ▼
                              (square_sprite, square_orientation)
                                            │
               ┌────────────────────────────┼────────────────────────────┐
               ▼                            ▼                            ▼
  background_sprite_lookup[sq]   background_palette_lookup[sq]   background_y_offset_lookup[sq]
  = object_sprite | v_bit        = palette scheme 0..6 or raw    = y_low within tile
               │                            │                            │
               ▼                            ▼                            ▼
   sprite_{width,height,                palette resolution      per-tile pixel anchor
    offset_a, offset_b}_lookup    ─► this_object_palette byte    within its 8×8 square
               │                            │
               ▼                            ▼
       atlas (x,y,w,h)              4 colour slots: bg, pair_right,
       per-sprite flip-invert                   pair_left, primary
               │                            │
               └────────────┬───────────────┘
                            ▼
                  2-bpp sprite pixels (2-bit index per pixel)
                            │
                            ▼
                  Mode-2 screen bytes written via per-pixel
                  ZP lookup, with slot-0 acting as transparent
```

Getting *any* of these steps wrong produces a specific kind of
wrong render. I'll work through each in order with the subtleties
that actually bite.

## 1 — Squares, not pixels, are the world unit

The generator operates on the `(sx, sy)` byte coordinate pair
`(0..255, 0..255)`. Those are **square indices**, not pixel
coordinates. One square on screen is 8 BBC Mode-2 pixels wide and
8 tall — derived from `screen_width = 64` bytes per scanline ×
2 pixels/byte ÷ 16 visible squares. So the full world is
`256 × 8 = 2048 pixels` on each side.

Physical objects in the game carry both an integer square position
(`this_object_x`, `this_object_y`) and a fractional sub-square
position (`this_object_x_low`, `this_object_y_low`). The
fractional byte represents `n/256` of a square, and 8 pixels
correspond to 256 sub-units, so the pixel offset within a square
is `low / 32`.

For the map view, every tile's top-left corner lands at pixel
`(sx * 8, sy * 8)`, and its sprite is then positioned *within*
that tile by the per-square `y_low` / `x_low` offsets described
in §6 below.

## 2 — The square sprite is a 6-bit index with a 2-bit orientation

`calculate_background` / `determine_background` return a single
byte per tile. The high 2 bits are the tile's orientation:

| bit | meaning           |
| :-: | ----------------- |
| 7   | horizontal flip   |
| 6   | vertical flip     |

The low 6 bits are the **square sprite** index, in the range
`$00..$3F` (64 types). The comment block at
`exile.6502:820–890` lists what each square sprite represents
(e.g. `$1E = brick wall, solid`, `$26 = spaceship wall, \,
starting top left, ending half top right`).

Square sprites `$00..$08` are **reserved hash slots**: when the
procedural layer returns one of these, `determine_background`
runs a sparse lookup against `background_objects_x_lookup` for an
authored override. The override's handler byte replaces the
square sprite with a real one in `$00..$3F`; if no override
matches, the fallback is `lookup_for_unmatched_hash[slot] EOR
orientation`.

Once `determine_background` returns, `square_sprite` is always a
real tile type in `$00..$3F`, even for procedural tiles.

## 3 — Square sprite → object sprite via `background_sprite_lookup`

`background_sprite_lookup` is a 64-entry table at
`exile.6502:893`. Indexed by `square_sprite`, it yields a byte
whose **low 7 bits** are the *object sprite* index used by the
plotter (range `$00..$7F`, 125 sprites live in the atlas).

> **Gotcha that cost me most of a day**: the comment says
> `& $80 = vertically flipped`, but the plotter drops that bit:
> `exile.6502:6042` does `AND #$7F ; TAX ; STA this_object_sprite`.
> The bit is only read by `get_wall_start_7c_7f` at `exile.6502:6105`
> — i.e. it's a hint to the *wall collision geometry*, not a
> flip applied during plotting. XOR-ing it into the vflip
> decision in `render_world.py` was over-flipping whole sections
> of the map.

The object sprite index then looks up four parallel per-sprite
tables (`sprite_width_lookup`, `sprite_height_lookup`,
`sprite_offset_a_lookup`, `sprite_offset_b_lookup`, all at
`exile.6502:13251–13307`).

## 4 — The sprite atlas is 128 × 81 pixels

`.sprite_data` (`exile.6502:13168`) is **2592 bytes** between its
label and `.sprite_width_lookup`. That's not arbitrary:

- 2592 bytes × 4 pixels/byte = 10368 pixels
- 10368 / 128 = 81 rows
- 2592 / 81 = 32 bytes per row (the atlas stride)

The source comment `;; Sprite data is 128 x 128, 20 bytes per
row` (line 13163) is misleading — the actual layout is 128 pixels
wide × 81 tall, with 32 source bytes per atlas row (not 20). The
plotter's `ADC #$20` row-advance (`exile.6502:2604`) confirms 32.

Each source byte encodes four pixels `ABCDabcd`:

```
bit:  7 6 5 4 3 2 1 0
       A B C D a b c d

pixel 0 (leftmost)  = Aa  = bits (7, 3)  → 2-bit value
pixel 1             = Bb  = bits (6, 2)
pixel 2             = Cc  = bits (5, 1)
pixel 3 (rightmost) = Dd  = bits (4, 0)
```

Each 2-bit pixel is an index into the tile's four-slot palette
(see §7).

## 5 — The canonical atlas-position formula is in `tools/$.EXSPRS2`

The repo ships a BBC BASIC program that renders the full sprite
atlas for visual inspection. Its sprite-geometry formulas (lines
220–250 of that program) are the **source of truth** — they're
what was used to generate the reference `tools/exile_sprites.png`:

```basic
W% = 1 + (WD%?I%) DIV 16          ' width in pixels
H% = 1 + (HD%?I%) DIV 8           ' height in pixels
B% = BD%?I%
Y% = (B% DIV 8) OR ((B% AND 7) * 32)
A% = AD%?I%
X% = (A% DIV 64) OR ((A% AND 7) * 4)
X% = X% * 4
X% = X% + ((A% DIV 16) AND 3)
```

i.e.:

- Atlas Y = `(off_b >> 3) | ((off_b & 7) << 5)`
- Atlas X = the composite:
  `((off_a >> 6) | ((off_a & 7) << 2)) * 4 + ((off_a >> 4) & 3)`

This is the same bit-permutation the plotter reaches via
`ROR A; ADC #0; ROR A; ADC #0` rotate-left-by-2 and the char-row
split (`STA zp_various_9d ; AND #%11100000 ; ORA sprite_row_byte_offset`
at `exile.6502:2370–2378`). Implementing the plotter's math from
scratch is possible but error-prone; reading it off the BASIC
extractor is foolproof and atlas-position-identical.

## 6 — Width and height: two contradictory conventions

The per-sprite width and height bytes are formatted
`wwww000h` and `hhhhh00v`:

- Top 4 (width) or top 5 (height) bits are the pixel dimension
- `h` / `v` in bit 0 are *flip-invert* flags (see §8)

The comment at `exile.6502:13251–13258` says
`1 + %wwww is the sprite width in pixels`, but the plotter's
loops at `exile.6502:2406–2445` compute
`sprite_width_in_pixels = this_sprite_width >> 4 = wwww` (no +1)
and `lines_in_sprite = this_sprite_height >> 3 = hhhhh` (no +1).

- The **BASIC extractor** (`$.EXSPRS2` and `exile_sprites.png`)
  renders with `wwww + 1` / `hhhhh + 1`.
- The **game's plotter** iterates `wwww` / `hhhhh` pixels.

For the map view's rendered region, `wwww` (no +1) matches what
the game actually draws. Using `+1` introduces a 1-pixel bleed
per sprite that manifests as extra overlap artefacts at tile
boundaries.

## 7 — The per-tile 4-slot palette

Each tile's palette is a byte chosen by
`setup_background_sprite_values_from_08_09`
(`exile.6502:5918`). Indexed by `background_palette_lookup[sq]`,
that byte selects one of seven *palette schemes* and optionally
mixes in the tile's Y coordinate (scheme 0), orientation
(schemes 3 and 5), or X+Y (scheme 3):

| base value | scheme | derivation |
| :--------: | ------ | ---------- |
| 0          | 0      | `wall_palette_zero_lookup[(sy-$54) / 16]` |
| 1 or 2     | 1 / 2  | `$B1 + base`, possibly ASLed and $90-offset if `sy >= $80` |
| 3          | 3      | `wall_palette_three_lookup[(orient, sx, sy)-derived]` |
| 4          | 4      | `wall_palette_four_lookup[(sy >> 4) & 7]` |
| 5          | 5      | `$B1` or `$BB`, function of sy & orient |
| 6          | 6      | `$9C` or `$CF` depending on orient |
| ≥ 7        | (raw)  | the base value is used directly |

The resulting byte encodes the four sprite palette slots:

```
palette_byte:  PPPP pppp
                │    │
                │    └─ pair-index (0..15) into palette_value_to_pixel_lookup
                └────── primary logical colour (0..15)

slot 0 (bg)          = logical 0   (always; this is the slot the
                                    game treats as transparent)
slot 3 (primary)     = PPPP
slots 1, 2 (pair)    = palette_value_to_pixel_lookup[pppp], decoded as
                       a BBC Mode 2 pixel pair (see §8)
```

The **palette_value_to_pixel_lookup** entry is a Mode 2 byte, not
a nibble-packed pair. **Two 4-bit logical colours are packed into
one byte with interleaved bits**:

```
byte bit: 7 6 5 4 3 2 1 0
           L R L R L R L R           (L = left pixel, R = right pixel)

left  logical = bits (7, 5, 3, 1) MSB-first   → 4-bit colour
right logical = bits (6, 4, 2, 0) MSB-first   → 4-bit colour
```

The comment at `exile.6502:2237–2240` describes this layout.
Slot 1 (pair right) = right pixel, slot 2 (pair left) = left
pixel.

> **The second multi-hour gotcha**: I originally extracted the
> pair logicals as the byte's high/low nibbles. That silently
> decodes two different (wrong) colour indices whenever the
> Mode-2 bits of the pair colours aren't symmetric — which is
> most of the time. Fixing this was the single largest visual
> improvement between my early renders and the reference.

## 8 — The three sources of flip, XORed

Each tile's rendered sprite can be flipped horizontally,
vertically, or both. The net flip is the XOR of three inputs:

1. **The tile's orientation bits** — top two bits of the byte
   returned by `determine_background`. Bit 7 = H-flip, bit 6 =
   V-flip.
2. **The sprite's intrinsic flip bits** — bit 0 of
   `sprite_width_lookup[obj]` (H-invert) and bit 0 of
   `sprite_height_lookup[obj]` (V-invert). These exist because
   the atlas is space-compressed: some sprites are stored
   pre-flipped and are expected to be un-flipped at plot time.
3. **(Not a flip input)**: the $80 bit of
   `background_sprite_lookup`. Despite the comment claiming it's
   a V-flip bit, the plotter `AND #$7F`s it off
   (`exile.6502:6042`). Do **not** XOR it into the flip.

Net: `hflip = orient_h XOR sprite_h_invert`,
`vflip = orient_v XOR sprite_v_invert`.

The plotter derives the same formula at `exile.6502:1940–1950`:

```
LDA sprite_height_lookup,Y
LSR A                       ; C = v-invert
LDA sprite_width_lookup,Y
ROR A                       ; C = h-invert, A bit 7 = v-invert
AND #$80
ROR A                       ; A = h_invert_bit | v_invert_bit (top 2)
EOR this_object_flipping_flags-2,X
```

`this_object_flipping_flags` for a background square is just
`square_orientation` (`exile.6502:6035`).

## 9 — Per-tile pixel anchor: `y_low` / `x_low`

`background_y_offset_lookup[sq]` gives an 8-bit per-tile
*intended starting pixel row* within the square. The plotter's
code at `exile.6502:6049–6068` does:

```
y_low = background_y_offset_lookup[sq] AND $F0
if orient_v:
    y_low = ((y_low + sprite_height_lookup[obj]) OR $07) XOR $FF

x_low = 0
if orient_h:
    x_low = $F2 - sprite_width_lookup[obj]   (SBC with C=1)
```

`y_low` and `x_low` are 256-scale fractions of a square, so the
in-tile pixel offset is `low / 32` (one pixel = 32 sub-units).

The pixel where the top-left of the sprite lands is therefore

```
px = sx * 8 + (x_low / 32)
py = sy * 8 + (y_low / 32)
```

The V-flip branch produces y_low values up to `$FF`, which look
like large fractions — i.e. the sprite anchor shifts to near the
bottom of the tile when flipped. This is how the plotter keeps
the *visible* edge of the sprite aligned regardless of flip. For
a map render it should be interpreted as an **unsigned** fraction
(0..255), not a signed offset.

## 10 — Adjacent tiles compose through transparency

Sprites in Exile are frequently wider and taller than their 8×8
tile. Sprite `$27`, for instance, is 15×31 — almost two tiles
wide and four tall. When the ship-in-the-sky is drawn, ten or
more adjacent tiles each emit a ≥15-wide sprite that overlaps
its neighbours.

The composition works because **slot 0 is transparent**: sprite
pixel value 0 leaves the screen pixel untouched, and the
plotter's screen-write instruction at `exile.6502:2584–2587`
checks the existing pixel before writing (a stylised "if
empty, draw" using `EOR / BMI / STA`).

In the map renderer, this manifests as a per-pixel mask that
preserves what was already drawn for any sprite pixel whose
2-bit index is 0. Drop the mask and every tile paints its whole
background-colour rectangle over its neighbours; the result is a
chaotic solid red blob where the ship should be.

## 11 — BBC Mode 2 only displays 8 fully saturated primaries

BBC Mode 2 has eight physical colours: black, red, green,
yellow, blue, magenta, cyan, white. Any other hue visible on
screen — brown, orange, purple, olive — is **a texture pattern
of two or three of those primaries** arranged finely enough that
the CRT / eye blends them. It is not a separate physical colour
and is not selectable by palette programming.

Consequences for the renderer:

- `BBC_LOGICAL_RGB` must map logicals 0..7 to the eight
  primaries exactly, without tuning toward "brown-ish" etc.
  Attempting to fake brown as a single RGB triple obscures the
  dither and makes the render look even further from the
  reference.
- Logicals 8..15 are "flashing" — programmed as a pair of
  physicals that alternate at the field rate. For a static
  render pick one of the pair. The choice doesn't matter at
  zoom-out level because the *other pixels around it* supply
  the second colour of the dither; the tile patterns are
  designed so that the final blended colour emerges from spatial
  alternation regardless of which phase of the flash we capture.
- `pixel_table` (`exile.6502:5067`) is a *Mode 2 byte* table,
  not an RGB table. Its entry N is a byte whose two Mode-2
  pixels both render as logical colour N. Useful for
  constructing output bytes in the plotter; purely indirect for
  the map view.

## 12 — The procedural algorithm is a pure hash, not a walker

`calculate_background(sx, sy)` has no state, no seed, no history.
For any `(sx, sy)` it deterministically produces the same byte by:

1. Hashing `(sy, sx)` with four round of
   shift-XOR-add into a byte `f_xy`.
2. Folding `sy` into a canonical range `$0A..$B9` via two
   conditional adds/subtracts.
3. Hashing that folded `sy` with `sx` into `f2_xy` and `f3_xy`.
4. If both `f2_xy < $20` **and** `((f2_xy XOR $2C) + f3_xy) <
   $20`, indexing into the 1024-byte `map_data` table
   (`exile.6502:12967`) with a 10-bit key that splits across the
   low byte (`combined << 3 XOR f2_xy`) and high byte
   (`combined AND 3`). `map_data` supplies the authored *shape*
   bytes for rooms, doors, pipes etc. that aren't expressible
   procedurally.
5. Otherwise dispatching on the raw `sy` band: sky, bushes,
   surface, grass-frond-at-$40$4F, mushroom, hash-point-8,
   lava/rock-detail, or a generic cavern sprite via
   `background_lookup`.

Every square in the world is a deterministic function of its
coordinates plus these read-only tables — no save data reaches
`calculate_background`. That's why the entire world fits in
roughly 2 KB of constant data plus a few hundred bytes of
generator code.

## 13 — End-to-end example: the ship tile at `($9B, $3B)`

Take the authored tile at `(sx, sy) = ($9B, $3B) = (155, 59)`:

1. `calculate_background` returns a procedural byte. Its
   `combined` value is low enough that the map_data path
   triggers; `map_data[index]` happens to fall in the hash-slot
   range `$00..$08`.
2. `determine_background` scans
   `background_objects_x_lookup[slot_range]` for `sx = $9B`
   and finds a match. The corresponding handler byte is `$00`;
   low 6 bits = `$00`, orient = `$00`. Provenance = AUTHORED.
3. `background_sprite_lookup[$00] = $C6`. Drop bit 7:
   `object_sprite = $46`.
4. `sprite_width_lookup[$46] = $00`. Width `= 0`. Height
   similarly.
5. The renderer looks at `(width == 0 or height == 0)` and
   returns — no sprite is drawn. The square is visually empty.

That *empty* is the ship's interior: the large sprite drawn by
`$9B, $3A` (one tile north) supplies the top of the room, and
`$9B, $3C` below supplies the bottom. The interior tile itself
has no sprite and lets the already-painted screen pixels stand.

This trick — authored-override tiles with zero-sized object
sprites forming interior cavities inside structures built from
overlapping neighbour-tile sprites — is used pervasively, not
just for the ship.

## 14 — The bugs that made my render wrong, and why

For anyone trying to replicate this: here are the bugs I hit
and what they looked like.

| Bug | Symptom |
| --- | ------- |
| Treating slot-0 pixels as transparent by RGB compare `(0,0,0)` rather than by palette-index mask | Sprites with logical-0 pixels in non-black positions leaked transparency into wall shapes, producing jagged edges. |
| Extracting pair colours as high/low nibbles of `palette_value_to_pixel_lookup` | Ship outlines rendered in the wrong colours (mostly all red); couldn't tell primary from pair. |
| Using pixel width/height instead of the raw `h_byte & $F8` in the atlas-address math | Sprite atlas slices landed on completely wrong rows; sprites showed as fragments of neighbouring sprites. |
| XOR-ing the `$80` bit of `background_sprite_lookup` into vflip | Random sections of the map appeared vertically flipped. |
| Hand-coding band background colours to "brown" / "orange" etc. as single RGB values | Lost the BBC's texture dithering; bands appeared as solid fills with walls as noise, opposite of the reference. |
| Not applying `background_y_offset_lookup` Y anchor | Sprites all stacked at their tile's top-left instead of their intended sub-tile position; ship structure appeared squashed / jumbled. |
| Sign-extending `y_low` when it exceeded `$7F` | Tiles with V-flip offset wrap jumped up by a tile instead of down. |
| Reading sprite atlas row-stride as 20 bytes (per misleading source comment) rather than 32 | All atlas lookups were off (also evident from the plotter's `ADC #$20`). |

## 15 — What I'd still like to verify

- Palette scheme 5 (lines `exile.6502:6005–6021`) is a function
  of `sy`, orientation, and some ROR-heavy bit-twiddling I
  haven't fully traced. The ship area uses it, so mis-porting
  it likely contributes to residual colour differences.
- The `ADC` inside the V-flip `y_low` branch takes a carry that
  depends on code flow preceding it. I assumed C=0; if it's
  sometimes C=1, affected tiles would be 1 sub-pixel out. Needs
  tracing from the specific call sites.
- The "flashing" colour choice (first vs second of each pair)
  in a static render is somewhat arbitrary. A per-pixel dither
  based on `(px + py) & 1` probably renders closer to what a
  real BBC shows at sub-field-rate timing, and would also make
  the reference-image bands look more accurate than a uniform
  first-primary choice.
- The authored overrides at `(159, 58)`, `(159, 59)` etc. carry
  handler bytes like `$8C` that are above `$3F`, so they're not
  plain square sprites — they dispatch to dynamic-object
  handlers that spawn game objects (the ship's engine flare, for
  example) at level load. The map view should eventually
  synthesise those as static drawings at their spawn positions.
