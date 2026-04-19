# Exile — Sprite Rendering

Reading notes on the sprite plotter in `exile.6502`. Line numbers are
into that file; all code references have been read, not inferred.
Label names are human-assigned during reverse engineering — treat
them as descriptive, not canonical.

## One-paragraph summary

Every frame, for each of the sixteen active object slots, the main
loop calls `plot_object` (1782). That wrapper runs the sprite through
**two passes** — the *old* sprite at its previous position, and the
*new* sprite at its current position — using the same code path, the
same lookup tables and the same drawing loop for both. The old pass
erases; the new pass draws. Sprite data is 2 bits per pixel, packed
four pixels per byte, with a per-sprite four-colour palette assembled
on the fly from a pair of 16-entry lookup tables. Flipping is free:
the plotter uses self-modifying code to flip the iteration direction
of the byte and the row strides. Clipping is partial — the vertical
axis is clipped properly via the calculation phase, the horizontal
axis isn't really clipped at all, and the one hard boundary that *is*
respected is the RAM end at `$8000`, because writing past it would
corrupt the operating system. That last case is handled by
retargeting the plotter mid-line at the screen's wrap page.

## Objects, backgrounds, and the two plotting modes

Before getting into the plot path: there are two kinds of thing the
plotter draws, and they differ only in how much of the sprite data
byte they let through.

`plot_object` (1782) is ten instructions long:

```asm
LDA #%00111111    ; sprite_and = $3F
STA sprite_and
JSR plot_sprite
...
LDA #%11111111    ; sprite_and = $FF
STA sprite_and
RTS
```

`sprite_and` (declared at 1515, default `$FF`) is AND-ed into the
"pair" half of the pixel-colour lookup inside the inner loop (line
2291). At `$3F`, the top two bits of the pair colour are zeroed —
which, in BBC Mode 2 pixel encoding, erases the leftmost pixel of
each byte's left/right half — yielding the object appearance.
At `$FF`, the pair colour passes through unchanged, which is how the
background tile plotter calls the same routine (see
`plot_background_square` at 2726, which jumps into `plot_sprite`
directly).

A second mode switch, orthogonal to `sprite_and`, controls **what to
do with the target screen byte**. The inner plot loop at lines
2584–2587 is:

```asm
.L1064 EOR (screen_address),Y   ; read existing pixels
.L1066 BMI L106A                ; skip write if top bit set
       STA (screen_address),Y   ; write
.L106A
```

`change_display_mode` at 2711 swaps the first two opcodes. In the
default order `EOR / BMI`, the write is skipped when the existing
screen byte has the top bit set — i.e. the sprite only draws onto
"empty" pixels (colour 0). In the swapped order `BMI / EOR`, the
store is unconditional (the plotter overwrites whatever was there).
The swapped mode is used by `plot_background_strip_from_cache`
(2695), which sets it, plots its run of strips, and restores it on
exit. The sprite plotter uses the if-empty mode, which is how the
game avoids clobbering background geometry that happens to sit
behind a sprite.

## `plot_sprite` — two-phase structure

`plot_sprite` (1928) is logically two phases glued together:

1. **Calculation phase** (1929–2090). Loops `X` from 3 down to 2,
   computing the screen address, clipping bounds, flip direction and
   sprite data offsets for the *old* sprite (`X=3`, reading fields
   like `this_sprite_*_old`) and the *new* sprite (`X=2`, reading
   `this_sprite_*`). Writes its results into the same family of
   `_old`/non-`_old` zero-page slots. No screen writes yet.
2. **Plot phase** (2185–2690). Loops `plotter_x` from 1 down to 0,
   plotting the *old* sprite (erase pass, `plotter_x=1`) and then the
   *new* sprite (draw pass, `plotter_x=0`). This is where pixels
   reach the screen.

The two phases use different X ranges because the calculation-phase
`_old` slots live at addresses 2 bytes higher than their non-`_old`
twins (`this_sprite_width` at `$4B`, `this_sprite_width_old` at
`$4C`, etc.), so `X,X-1,X-2,...` indexing with `-2,X` at `X=3` lands
on the `_old` field.

### The short-circuit — `consider_whether_object_has_changed`

Between the two phases, at 2084, the plotter checks whether the new
sprite is actually different from the old one. The check
(`consider_whether_object_has_changed`, 2095) EORs each of `y_low`
(fractional bits), `x_low` (fractional bits), `y`, `x`, `sprite`,
`palette`, `flipping_flags`, `flags & $10` (teleporting) with its
`_old` twin. If nothing has changed, the plotter returns early and
nothing is drawn — the screen pixels from last frame stay as they
are. This is the single biggest perf optimisation in the renderer:
stationary furniture (switches, pods, scenery) costs essentially
zero to render after its first frame on screen.

If something *has* changed, the plotter branches to
`object_needs_redrawing` (2150), which sets up `plotter_x = 2` (2186)
and decrements it into the plot phase.

There is also a more subtle path, `redraw_object_resized_sprite`
(2152): if only the width or height changed (and the object didn't
move), the plotter tries to redraw only the *delta* strip rather
than the full rectangle. Lines 2126–2182 work out which side of the
sprite grew or shrank and adjust `this_sprite_a` / `this_sprite_b`
and the width/height to plot only the newly-exposed region.

### What each of the two passes actually does

`plot_sprite_when_to_flags_and` at 1580 is the table that decides,
per pass, whether to run at all:

```
equb $05   ; plotter_x = 0 (new sprite)
equb $0A   ; plotter_x = 1 (old sprite)
```

At 2205, `AND plot_sprite_when_to_flags_and,X` masks
`skip_sprite_calculation_flags` with either `$05` or `$0A`, and the
pass is skipped entirely if the result is non-zero. The bit
assignments in `skip_sprite_calculation_flags` are paired: bits 0 and
2 gate the new-sprite pass, bits 1 and 3 gate the old-sprite pass.
The plotter sets these bits during the calculation phase when it
decides the sprite is entirely off-screen (2012, 2039, 2080 — any
branch to `plot_sprite_skip_calculations` at 2030 ROLs a 1 into
the flags), which lets the plot phase silently skip the pass.

So the pass matrix is:

| `plotter_x` | role       | source fields            | effect |
| :---------: | ---------- | ------------------------ | ------ |
| `1`         | erase old  | `this_sprite_*_old`      | draws the sprite the object had last frame at its last-frame position, which undoes last frame's draw |
| `0`         | draw new   | `this_sprite_*`          | draws the sprite the object has this frame at its current position |

Both passes use the same drawing code — in particular both pass
through the `sprite_and = $3F` mask — so the erase pass restores
whatever the draw pass deposited. This works because the "if empty"
mode only writes to pixels with the top bit clear, and the sprite
pixel bit patterns are designed so that XORing a drawn sprite's
bytes with the original byte pattern yields zero for sprite-covered
pixels. The plotter is, in effect, a symmetric draw/erase
combination — and the background underneath never needed to be
remembered, because it's re-plotted separately by the background
strip cache on the player's pass (main loop line 5024).

## Sprite data format

### Four lookup tables, one sprite ID

`this_object_sprite` is an 8-bit ID. The calculation phase reads four
parallel tables at 13251–13307 to get the sprite's geometry:

| Table                     | Line  | Encoding          | Meaning |
| ------------------------- | ----- | ----------------- | ------- |
| `sprite_width_lookup`     | 13251 | `%wwww000h`       | Width in pixels. The source comment at 13253–13255 says "1 + %wwww"; the plotter's loop at 2406 actually iterates only `%wwww` pixels (`LSR A` ×4 with no +1). Both interpretations are in the codebase — use `%wwww` if you're matching the plotter's drawn region; the BBC BASIC extractor at `tools/$.EXSPRS2` uses `1 + %wwww` to lay out its preview grid. Bit 0 (`h`) inverts the sprite's horizontal flip. |
| `sprite_height_lookup`    | 13270 | `%hhhhh00v`       | Height in pixels, same `+1` ambiguity. `lines_in_sprite` at 2441 is set from `this_sprite_height >> 3` with no +1. Bit 0 (`v`) inverts vertical flip. |
| `sprite_offset_a_lookup`  | 13287 | bits packed       | Used to compute the sprite's atlas-X coordinate via a bit-permutation; see *Atlas layout* below. |
| `sprite_offset_b_lookup`  | 13298 | bits packed       | Used to compute the sprite's atlas-Y coordinate via a bit-permutation; see *Atlas layout* below. |

Bundling the flip-invert bits into the geometry bytes is a tight
pack: the 6502 can extract them with a single `LSR` or `ROR` off the
end of the byte and feed them straight into the existing flip logic
without a branch. See lines 1940–1950:

```asm
LDA sprite_height_lookup,Y
LSR A                    ; C = v (vertical-invert bit)
LDA sprite_width_lookup,Y
ROR A                    ; C = h, A = v w7..w1
AND #$80                 ; keep only the h-shifted-in bit
ROR A                    ; now A holds w0 h0 in top two bits
EOR this_object_flipping_flags-2,X
STA this_sprite_flipping_flags-2,X
```

The final `EOR` with `this_object_flipping_flags` is how per-sprite
facing combines with per-object facing: the sprite's table says
"draw me mirrored by default if possible", the object's
`flipping_flags` says "I am facing left this frame", and the XOR
resolves whether the net flip is on or off. Bit 7 ends up carrying
the horizontal flip decision and bit 6 the vertical flip, written
to `this_sprite_flipping_flags` (`$63`/`$64`) and used throughout the
plot phase.

### Atlas layout

`.sprite_data` (13168) is **2592 bytes** long, ending at
`.sprite_width_lookup`. Each byte encodes four pixels, so the
unpacked atlas is 10368 pixel values arranged as 81 rows × 128
pixels (32 source bytes per row; row advance is +32, matching
the plotter's `ADC #$20` between scanlines at 2604). The source
comment at 13163 — "Sprite data is 128 x 128, 20 bytes per row"
— is misleading; the real shape is 128 × 81 with a 32-byte
stride.

For a given sprite ID, its top-left position in the atlas is
given by the formulas used in `tools/$.EXSPRS2` (the BBC BASIC
program that produced `tools/exile_sprites.png`). Lines 240–250
of that program:

```basic
B% = BD%?I%
Y% = (B% DIV 8) OR ((B% AND 7) * 32)
A% = AD%?I%
X% = (A% DIV 64) OR ((A% AND 7) * 4)
X% = X% * 4
X% = X% + ((A% DIV 16) AND 3)
```

I.e.:

- `atlas_y = (off_b >> 3) | ((off_b & 7) << 5)`
- `atlas_x = ( ((off_a >> 6) | ((off_a & 7) << 2)) * 4 )
             + ((off_a >> 4) & 3)`

The plotter derives the same positions via `ROR A; ADC #$00`
rotate-left-by-2 sequences and bit splits (`AND #%11100000`
and `AND #%00001111` on the rotated byte) at 2370–2378, but
reading the BASIC formulas is dramatically less error-prone.

### Pixel encoding

Each sprite data byte encodes four 2-bit pixels. Bit layout:

```
Bit position:  7 6 5 4 3 2 1 0
Labels:        A B C D a b c d

Pixel 0 (leftmost)  = Aa = (bit 7, bit 3)  → 2-bit value A*2 + a
Pixel 1             = Bb = (bit 6, bit 2)
Pixel 2             = Cc = (bit 5, bit 1)
Pixel 3 (rightmost) = Dd = (bit 4, bit 0)
```

The two bits for each pixel are *interleaved across the byte's
halves* — top and bottom nibble. This matches the BBC Mode 2
pixel layout (Mode 2 pixels are also split across nibbles). See
the comment at 2243 which describes the byte as `ABCDabcd`.

The two bits are an index 0..3 into a *per-sprite* four-colour
palette:

```
0 = background (always colour 0, i.e. transparent)
1 = pair right  (from palette_value_to_pixel_lookup, low pixel)
2 = pair left   (from palette_value_to_pixel_lookup, high pixel)
3 = primary     (from pixel_table, high nibble of this_object_palette)
```

The renderer never works with the 2-bit indices directly. Instead,
before the inner loop, it dumps four ready-made Mode 2 byte values
into zero page. The full setup is at 2272–2301; the key loads are:

```asm
LDA this_object_palette,X
LSR A: LSR A: LSR A: LSR A    ; Y = high nibble (primary colour index)
TAY
LDA pixel_table,Y             ; 2-pixel block in that colour
AND #$55: STA $11             ; primary, right pixel only
ASL A:    STA $22             ; primary, left pixel only

LDA this_object_palette,X
AND #$0F                      ; Y = low nibble (pair index)
TAY
LDA palette_value_to_pixel_lookup,Y
AND sprite_and                ; $3F (object) or $FF (background)
TAY
AND #$55: STA $01             ; pair, right pixel only
ASL A:    STA $02             ; pair, left pixel only
TYA
AND #$AA: STA $20             ; other pair pixel, left
LSR A:    STA $10             ; other pair pixel, right
```

After this, zero page looks like:

| ZP address | Content                                      |
| :--------: | -------------------------------------------- |
| `$00`      | (always 0 — background)                      |
| `$01`      | pair, right-pixel-only                       |
| `$02`      | pair, left-pixel-only                        |
| `$10`      | the other pair colour, right-pixel-only      |
| `$11`      | primary, right-pixel-only                    |
| `$20`      | the other pair colour, left-pixel-only       |
| `$22`      | primary, left-pixel-only                     |

These addresses are significant: the unpack loop at 2530–2553 masks
the incoming sprite byte into one of `$00 $01 $02 $10 $11 $20 $22`
(any bit pattern with only one set nibble from `ABCDabcd`) and uses
it as a **direct address** to fetch the pre-baked pixel byte. It is
a perfect-hash dispatch implemented as a zero-page layout. The
commentary block at 2260–2269 is worth reading directly.

`pixel_table` (5067) is a 16-entry map from a logical colour
0–15 to a Mode 2 byte whose two pixels both show that colour.
Useful to the plotter for constructing output bytes; for a
decoder wanting the logical colour, just take the palette byte's
high nibble directly.

`palette_value_to_pixel_lookup` (1517) is a 16-entry map from a
"pair index" to a **BBC Mode 2 pixel pair** encoding two
logical colours. The two 4-bit colours are packed into one byte
with **interleaved bits, not high/low nibbles**:

```
byte bit: 7 6 5 4 3 2 1 0
           L R L R L R L R

left logical  = bits (7, 5, 3, 1) MSB-first  → 4-bit colour
right logical = bits (6, 4, 2, 0) MSB-first  → 4-bit colour
```

E.g. entry 0 = `$CA = %11001010`. Left = `1,0,1,1 = 11`; right =
`1,0,0,0 = 8`. The source comment "yellow bg, black bg" refers
to how those two logicals render *in the game's default
palette* — yellow (logical 3 of the flash pair on 11) and black
(logical 0 of the flash pair on 8).

Slot 1 (sprite pixel value 1) = pair-right = right logical.
Slot 2 (sprite pixel value 2) = pair-left = left logical.
Slot 3 (sprite pixel value 3) = primary = top nibble of palette
byte (4-bit logical 0..15 directly, no Mode 2 decoding).

Decoding the pair colours as high/low nibbles of the lookup byte
will produce *different* wrong logicals in most cases — in
particular, entries like `$CA` or `$C9` split into nibbles give
only 4 of the 8 bits of each logical and silently alias onto the
wrong colours. This bug produced a correctly-shaped but
miscoloured render in the `mapview` tool.

There is **no run-length or row-skip compression** in the sprite
data itself. The size savings come from the four-index palette (each
sprite uses only 4 of the machine's 8 colours, stored in 2 bpp
instead of 4) and from `sprite_offset_a_lookup` /
`sprite_offset_b_lookup` shifting the drawing window into a shared
data block.

## Screen address calculation

The BBC screen in this game's mode is laid out with 64 bytes per
scanline and 8 scanlines per character row (one character row is
therefore `64 * 8 = 512 = $200` bytes). Columns are contiguous in
RAM within a row; rows are stacked. The screen buffer starts at
`screen_base_page` = `$80 - screen_size_pages`, i.e. `$6000` on BBC
Model B (`screen_size_pages = $20`, so 8 KB screen) and `$4000` on
Master/SRAM (`$40`, so 16 KB screen). It always ends at `$8000`.

Address computation happens in two stages.

**Stage 1 — vertical placement** (2451–2458). The plotter computes
the *bottom-of-sprite* scanline coordinate as
`(this_object_screen_y_low + this_sprite_height)` (with a bit of
high-byte plumbing into `screen_address+1`). This is a 16-bit count
of scanlines from the top of the screen, multiplied by 8 from the
low-byte fractional bits.

**Stage 2 — scanline → address** (2465–2500). Three `LSR
screen_address+1 : ROR A` pairs divide the value by 8, leaving an
actual scanline index. The bottom 3 bits of that index pick the
scanline *within* the character row (0–7); the upper bits pick the
character row. Then:

```asm
AND #$07              ; scanline within row
ORA zp_various_a0     ; pre-computed X-width offset into row
STA sprite_dest_offset
ORA #$07              ; saturate to scanline 7 (bottom of row)
STA sprite_initial_dest_offset
```

`sprite_dest_offset` is the *byte offset within a character row*
where the sprite's bottom-right corner lands. The rest of the
computation at 2477–2500 builds the character-row base address using
the X coordinate, does another `ROR` / `ROR screen_address` pair to
divide by 4 (completing the `$200` bytes-per-row scaling), then
`ORA #screen_base_page` to produce a final address in
`screen_address`.

**Scanline iteration inside a character row** (2589–2592) is done
by subtracting 8 from Y each step:

```asm
TYA
SBC #$08
TAY
BCS plot_screen_loop
```

Going from `Y = sprite_dest_offset` downwards by 8 walks the
*previous* scanline in the same character row (scanline 7 → 6 → 5 →
...). When `Y` falls below zero (specifically below `$F9`, line
2616), the plotter is done with this character row and needs the
previous one up.

**Moving to the previous character row** (2618–2626): reset `Y` to
`sprite_initial_dest_offset` (which has the bottom-7 bits set, the
bottom scanline of a row), subtract 2 from the high byte of
`screen_address` (which is 512 bytes = one character row, and the
carry is known to be clear), then `ORA #screen_base_page` to
re-assert the buffer base and re-enter the plot loop.

The direction of iteration is *upwards* through the screen — the
plotter starts at the bottom of the sprite and works up. This is
fine for BBC Mode 2 because scanlines within a character row are
adjacent in RAM, so working bottom-to-top is no more expensive than
top-to-bottom; it just happens to be what the carry convention in
the row-advance code produces.

## Flipping

Horizontal and vertical flip are implemented entirely with
self-modifying code — no bit-reversal table, no separate "flipped"
sprite data, no run-time reversal.

**Horizontal flip**. After deciding the final flip direction (2303,
after the EOR of sprite-intrinsic and object flip bits), the plotter
does two things:

1. **Swaps the pair ZP slots** if necessary (2316–2333). The swap is
   gated by a combination of: the stored flip bit, the width's
   parity, the screen-X parity and `this_sprite_a`'s low bits. Those
   four XORs (2316–2326) compute "do we land on the opposite-parity
   pixel boundary if I flip this sprite?" — the answer determines
   whether the left-pair and right-pair colours should be swapped:

   ```asm
   LDA $02: LDY $01: STA $01: STY $02
   LDA $20: LDY $10: STA $10: STY $20
   LDA $22: LDY $11: STA $11: STY $22
   ```

   `$00` is unchanged (it's always 0).

2. **Flips the inner-loop iteration direction** (2423–2438, 2569,
   2571). The opcodes at `L105C` and `L1060` in the inner loop are
   either `DEX` (`$CA`) or `INX` (`$E8`):

   ```asm
   LDY #$CA                  ; default: DEX (right-facing)
   BIT this_sprite_partflip
   BPL L0FAF
     LDY #$E8                ; flipped: INX (left-facing)
   ...
   STY L105C
   STY L1060
   ```

   The plotter unpacks the sprite bytes onto the 6502 hardware stack
   in 2530–2555 and then reads them back out with indexed-indirect
   addressing `$100,X`. Flipping horizontally means reading that
   stack in reverse order, which is exactly the `INX` vs `DEX`
   choice.

**Vertical flip**. Rows are 32 bytes apart in sprite data (width is
capped at 32 bytes = 128 pixels, more than enough). The plotter
has a self-modifying `ADC #imm` at `L107C` that advances the sprite
pointer by one row between scanlines (2604–2608):

```asm
.L107C ADC #$20   ; +32 normally
```

At 2339–2346, before the plot loop starts, either `#$20` (forward)
or `#$E0` (which, with the matching `#$FF` on the high byte at
`L1084`, produces -32) is patched in:

```asm
LDA #$20: LDY #$00        ; +32 / +0
BIT this_sprite_partflip
BVS L0F41                 ; keep positive if V-flip clear
LDA #$E0: DEY             ; -32 / -1
.L0F41
STA L107C+1
STY L1084+1
```

The starting Y within the sprite data is also flipped (2353–2355):
start at `this_sprite_height` (bottom) if flipping, or 0 (top) if
not. From there, stepping through rows with `+32` vs `-32` walks the
sprite top-to-bottom or bottom-to-top.

**Where the flip bits come from**. The object's facing direction is
encoded in `this_object_flags` (player handler and others write it);
during the object-iteration writeback (main loop 4951–4963), the
facing bit is rotated into `this_object_flipping_flags` ($71) and
`this_object_flipping_flags_old` ($72). The sprite lookup
contributes its own H/V inversion bits (low bit of `sprite_width`
and `sprite_height` entries). The two are XORed at 1946 and the
result lives in `this_sprite_flipping_flags` for the rest of the
pipeline.

## Clipping and the `$8000` edge

The plotter does not clip uniformly on all four edges. Its behaviour
differs per axis and per mode.

**Vertical clipping** — proper, done in the calculation phase.
After computing `screen_address` (= bottom-of-sprite scanline
position) at 1997–2001, the plotter compares the high byte against
the end-of-screen limit in `plot_sprite_screen_address_offsets`
(1566) and either:

- clamps the height and advances `this_sprite_b` (the Y offset into
  sprite data) to skip the rows that fall off the top (`L0DD3`,
  2035–2056), or
- clips to the bottom and stops after the partial area (`L0DF0`,
  2057–2077), or
- marks the pass as entirely off-screen via `BCS
  plot_sprite_skip_calculations` (2012), setting the skip bit in
  `skip_sprite_calculation_flags` so the plot phase doesn't try to
  draw it at all.

The `plot_sprite_screen_address_offsets` table (1566) differs
between SRAM and non-SRAM builds at entry 2 — `$04` on BBC B, `$08`
on Master. This reflects the different screen memory sizes.

**Horizontal clipping** — essentially absent. There is no
comparison of the sprite's right edge against a screen-width limit.
A sprite drawn past the right-hand end of a scanline will wrap into
the next scanline's bytes (because the screen is a flat byte array
with no row-end protection in Mode 2). The game avoids the problem
in two ways: the sprite's X position is clamped to sensible values
by the object/physics code before the plotter ever runs, and — more
importantly — the game world scrolls so the player's sprite is
usually well away from the screen edges. No explicit horizontal clip
code exists.

**The `$8000` wrap** — this is the interesting one, and the most
load-bearing piece of defensive code in the plotter. Screen RAM ends
at `$8000`. Writing past it would land in the MOS / language ROM
area. Because the screen buffer is scrolled by moving `screen_base_page`
*downwards* and letting content that would land above `$8000` wrap
around to the buffer's own base page, a sprite sitting near the
bottom-of-screen in buffer coordinates may straddle the `$8000`
boundary, and its bottom portion needs to end up back at
`screen_base_page` rather than at `$8000`.

The handling is in `plot_lines_loop` (2501) and `L109C` (2628).
Before each scanline:

```asm
CMP #$7F                    ; is screen_address+1 about to write $7Fxx?
BNE plot_sprite_line
LDA screen_address
CLC
ADC sprite_dest_offset
BCC plot_sprite_line        ; line stays within $7Fxx
STA something_plot_var
LDA #$50: STA L1070         ; patch L1070: A6 xx (LDX $xx) -> 50 xx (BVC xx)
LDA #L109C-(L1070+2): STA L1070+1
```

So if the plotter is about to write a line whose end falls past
`$8000`, it **patches the single instruction at `L1070`** from
`LDX copy_of_stack_pointer_6a` into `BVC L109C`. The BVC is always
taken (V is stable), so at the usual end-of-line check it jumps into
the wrap handler at `L109C` (2628) instead of falling through. The
wrap handler:

- toggles `screen_address+1` between `$7F` and the screen base page
  (2640: `EOR #screen_size_pages-1` gives `$7F ↔ $60` on BBC B or
  `$7F ↔ $40` on Master),
- on pass 1 (the "bogus" half above `$8000`, which was written
  before the code realised it would wrap), drops the low byte to
  `$00` and rewrites that portion of the line starting at
  `$6000`/`$4000`, then
- on pass 2, unpatches the `L1070` instruction back to its normal
  `LDX` form (2683–2687) and rejoins the regular flow.

The comment at 2630–2635 describes this as "two passes: pass 1, just
let the data get written to `$8000+`. Pass 2, redraw the bogus part
of the line at the low address." This is an instance of
deliberately-corrupt-then-fix: because writing past `$8000` is
benign (it hits the unused-ROM area, not paged-in RAM), the plotter
can afford to let pass 1 happen and clean up afterwards.

## Palette — per-sprite, global, and the IRQ

The game uses both per-sprite and global palette state, and they
don't interact directly.

**Per-sprite palette** is encoded in `this_object_palette` ($73):

```
Bits 7..4: primary colour index (0..15)
Bits 3..0: pair index (0..15)
```

This is decoded fresh for every plot call at 2272–2301 (see
*Pixel encoding* above). The primary index feeds `pixel_table`
(5067), giving the colour of all pixels with 2-bit index 3 in the
sprite. The pair index feeds `palette_value_to_pixel_lookup` (1517),
giving two further colours (one for 2-bit index 1, one for index 2).
Different objects can — and do — have different palettes; two
objects with the same sprite ID will look different if their
`this_object_palette` values differ.

**Global palette** is what the BBC hardware actually honours. The
Video ULA palette register at `$FE21` maps logical colours onto
physical ones. Four pieces of game code poke it:

- `process_screen_background_flash` (5288), called every frame
  from `main_loop` (4447), flashes background colours for damage
  and earthquake feedback.
- `push_palette_register_data` (10129), called from the IRQ handler
  at 3184 when `palette_register_data_updated` is set. This lets
  gameplay code request palette changes that are then applied at
  the next IRQ rather than mid-frame.
- The IRQ itself (3162–3163 and 3179–3180) pokes colour 0 directly
  to produce the horizontal cyan/blue band seen at the water
  surface — a raster-timed split using the CRTC row-compare
  interrupt (`$FE44`/`$FE45`, 3176–3177). That split is the only
  per-frame raster palette effect the game uses.
- Handlers that change scene (different areas of the world have
  different palettes) update `palette_register_data` at `$0B71`
  (referenced throughout; canonical at 2871 in the source) and set
  the dirty flag.

The sprite plotter itself never writes to `$FE21`. There are no
per-scanline palette changes driven from the plot loop. A sprite
drawn halfway down the screen with its own `this_object_palette` is
only translating its 2-bit pixel indices into *logical* colour 0–7
values; the mapping from logical to physical is set once per IRQ by
the global-palette pipeline above.

## Paint order and overlap

Objects are plotted in slot order (0..15) inside `process_objects`
(4487), each via its own `plot_object` call at 5021. There is no
z-sorting. Later slots overwrite earlier ones where they overlap —
meaning the slot a game object occupies is, incidentally, its
z-order relative to other objects. The player's slot
(`player_object_number`, typically a mid-range slot) is also where
the screen redraw / scroll / background cache pass happens
(5017–5027), so the set of objects that will appear *in front of*
the player is exactly the set whose slot numbers are higher than
the player's — a subtle but real gameplay-visible consequence of
the loop structure.

Because each object's `plot_object` erases and redraws its own
rectangle, overlap resolution is "last draw wins on the pixels that
intersect". The if-empty display mode prevents a static sprite from
eating background pixels it should not, but two moving sprites
intersecting will still overwrite each other.

## Special cases

**Teleporting** (`plot_sprite_resize_if_teleporting`, 1852). Objects
with bit 4 of `this_object_flags` set get their sprite height (and
separately, their X offset) pulsed based on `this_object_timer`.
This produces the teleport "squash" animation without needing
dedicated sprite frames. The routine runs once per calculation
pass, mutating `this_sprite_height`, `this_sprite_b` and
`this_object_y_low` on the fly.

**Invisibility / daze** (4886–4887 in the main loop). An invisible
object has `object_is_invisible` bit 7 set, which feeds into the
flags the plot phase checks at 4938–4939. The plot pass is skipped
for invisible objects unless the object is also dazed
(`red_mushroom_daze`), in which case the invisibility is overridden
(4880–4887) — the daze reveals otherwise-invisible objects by
flipping the invisibility bit every few frames.

**Background tile plotting** (`plot_background_strip_from_cache`,
2695). Not a sprite path per se — it reads from
`background_strip_cache_sprite` / `background_strip_cache_orientation`
(a ring of tile geometry remembered from terrain changes that
happened off-screen) and draws each tile using the same
`plot_sprite` machinery, but with `sprite_and = $FF` (no mask) and
the display mode in *overwrite* rather than *if-empty*. This is how
freshly-scrolled-in terrain arrives on screen.

## A worked trace — one object, one frame

To tie the pieces together, the sequence for a single already-on-
screen, already-plotted-last-frame moving object is:

1. Main loop (4487) iterates to this object's slot. ZP register file
   is loaded (4494–4545), including `this_object_sprite`,
   `this_object_palette`, positions and their `_old` twins (the
   previous frame's values).
2. Object handler runs (4830), possibly changing position, sprite,
   palette, facing. Write-back (4965–5003) happens.
3. `plot_object` (1782) is called. Sets `sprite_and = $3F`.
4. Calculation phase (1928+): width/height/flip decoded for old and
   new versions. Screen address computed. Y-clip applied. Off-screen
   passes are marked to skip.
5. Short-circuit check (2084): did anything visible change? If no,
   return. If only sprite dimensions changed, compute a delta strip.
6. Plot phase enters at `object_needs_redrawing_in` (2185).
   `plotter_x = 1`: replay the old sprite at its old position, which
   in if-empty mode effectively erases the pixels the previous draw
   deposited. `plotter_x = 0`: draw the new sprite. Both passes
   share the inner `line_loop` (2527) and `plot_screen_loop` (2568).
7. `plot_object` restores `sprite_and = $FF` and returns.
8. If this object is the player, the main loop then runs
   `plot_background_strip_from_cache`, `scroll_screen`,
   `particle_evolution` and `consider_objects_on_secondary_stack`
   (5024–5027) before moving to the next slot.

Objects in slots after the player see the state of the screen
*after* scroll. Objects in slots before the player see it *before*.
Both see the cached background strip, because it's plotted on the
player's pass regardless of order.

## Known unknowns

- The `this_sprite_partflip` name (zp `$65`) is the rendering-time
  name for a two-bit flip register (`X` flip in bit 7, `Y` flip in
  bit 6). `_vertflip_old` at `$66` is its old-sprite twin. The
  names read as if they're separate concepts, but they aren't —
  `this_sprite_partflip` holds both bits, and the "old" half holds
  both old bits.
- The `redraw_object_resized_sprite` path (2152) handles only
  growth/shrink in one axis at a time. If both width and height
  change in the same frame, behaviour would be non-trivial to
  predict from a reading alone; it likely falls through to the
  full redraw.
- The `setup_background_sprite_values_from_08_09` call (referenced
  at 2705) writes to `this_object_sprite` and `this_object_palette`
  from square-orientation data; the exact encoding of
  `square_sprite`/`square_orientation` (zp `$08`, `$09`) in that
  context is a separate topic not covered here.
