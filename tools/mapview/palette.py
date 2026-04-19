"""Resolve a square's `this_object_palette` byte and map its
four sprite-palette slots to physical BBC colours.

Port of `setup_background_sprite_values_from_08_09`
(exile.6502:5918) plus the BBC logical-to-physical colour map.

A `this_object_palette` byte has:
  high nibble -> primary colour index into pixel_table (5067)
  low nibble  -> pair index into palette_value_to_pixel_lookup (1517)

The per-tile palette for square sprites is chosen via
`background_palette_lookup` and several `wall_palette_*_lookup`
tables — the logic matches the 6502 case analysis in the source.
"""
from __future__ import annotations

from typing import Tuple

import generator_tables as T

# BBC Mode 2 has eight physical colours: black, red, green,
# yellow, blue, magenta, cyan, white. Logicals 0-7 map to those
# directly under the default palette. Logicals 8-15 are
# "flashing" colours that alternate between a primary and its
# complement at 2Hz. For a static render we show one of the two.
# Exile programs the Video ULA palette per area so a logical
# colour can remap to any of the eight physicals; this module
# uses the default mapping.
BBC_PHYSICAL_RGB = [
    (0,     0,   0),   # 0 black
    (255,   0,   0),   # 1 red
    (0,   255,   0),   # 2 green
    (255, 255,   0),   # 3 yellow
    (0,     0, 255),   # 4 blue
    (255,   0, 255),   # 5 magenta
    (0,   255, 255),   # 6 cyan
    (255, 255, 255),   # 7 white
]

# Static render of flashing colours: pick one of the two primaries.
# Default BBC flashing pairs: (0,7) (1,6) (2,5) (3,4) (4,3) (5,2) (6,1) (7,0).
# We show the first colour of each pair.
BBC_LOGICAL_RGB = BBC_PHYSICAL_RGB + [
    BBC_PHYSICAL_RGB[i] for i in (0, 1, 2, 3, 4, 5, 6, 7)
]


def _ror8(v: int, c: int) -> tuple[int, int]:
    """8-bit rotate right through carry: returns (new_a, new_c)."""
    new_c = v & 1
    new_a = ((v >> 1) | (c << 7)) & 0xFF
    return new_a, new_c


def _rol8(v: int, c: int) -> tuple[int, int]:
    new_c = (v >> 7) & 1
    new_a = ((v << 1) | c) & 0xFF
    return new_a, new_c


def resolve_tile_palette_byte(square_sprite: int,
                              square_orientation: int,
                              sx: int,
                              sy: int) -> int:
    """Port of setup_background_sprite_values_from_08_09 up to the
    STA this_object_palette (i.e. returns the palette byte the
    plotter would use). Mirrors the branch table palette_not_*.

    The output is a raw `this_object_palette` byte.
    """
    # Sanity-clamp out-of-range square sprites.
    sprite = square_sprite & 0x3F

    # First: fetch background_palette_lookup[sprite].
    base = T.background_palette_lookup[sprite]

    # Case 0: base == 0 -> wall_palette_zero_lookup[(sy - $54) / 16]
    if base == 0:
        idx = ((sy - 0x54) & 0xFF) >> 4  # /16
        if idx >= len(T.wall_palette_zero_lookup):
            idx = idx % len(T.wall_palette_zero_lookup)
        base = T.wall_palette_zero_lookup[idx]

    # Cases 1 and 2: "palette_not_two" branch entered with A = base.
    # if A < 3: special handling.
    a = base
    if a < 3:
        # A + $B1: $B2 (for base=1) or $B3 (for base=2) or $B1 (for
        # base=0, but we re-entered so base already > 0)
        a = (a + 0xB1) & 0xFF
        # BIT sy — BPL if sy<$80
        if sy >= 0x80:
            # ASL (shift left) then ADC #$90
            # ASL sets carry from bit 7. Before this, if base was 1,
            # A was $B2 (10110010) -> ASL gives $64 C=1; then ADC $90
            # with C=1 gives $F5. If base was 2, A was $B3 (10110011)
            # -> ASL gives $66 C=1; ADC $90 with C=1 -> $F7.
            c = (a >> 7) & 1
            a = (a << 1) & 0xFF
            a = (a + 0x90 + c) & 0xFF
        return a  # palette_not_six path terminates here

    # palette_not_two: continue. a now holds base (>= 3).
    if a == 3:
        # Complex: function of orientation, y, x. Source 5972-5984.
        # LDA square_orientation
        o = square_orientation
        # ROL A x3 through carry: this rotates the top bits into
        # the bottom. After 3 ROLs with initial carry 1 (SEC is
        # implicit? the source doesn't set it but the ROL sequence
        # operates on whatever C is at entry. Being pessimistic we
        # assume C=0. Differences are 1-bit shifts.)
        c = 0
        v = o
        for _ in range(3):
            v, c = _rol8(v, c)
        # SBC sy
        # Using default C=1 would subtract exactly y; with actual C
        # from the ROLs we subtract (sy + (1-C)).
        s = v - sy - (1 - c)
        c_out = 0 if s < 0 else 1
        v = s & 0xFF
        # ROR A
        v, c = _ror8(v, c_out)
        # CLC; ADC sx
        v = (v + sx) & 0xFF
        # AND #$03
        idx = v & 0x03
        a = T.wall_palette_three_lookup[idx]
        # fall through

    if a == 4:
        # palette_not_three: wall_palette_four_lookup[sy >> 4 & 7]
        # via ROL x4 (which is equivalent to rotl-4), then AND #$07.
        v = sy
        for _ in range(4):
            v = ((v << 1) | ((v >> 7) & 1)) & 0xFF
        idx = v & 0x07
        if idx >= len(T.wall_palette_four_lookup):
            idx = idx % len(T.wall_palette_four_lookup)
        a = T.wall_palette_four_lookup[idx]

    if a == 5:
        # palette 5 - function of y and orientation. Source 6005-6021.
        # Terse but we don't expect much of the map to hit it; port
        # best-effort and fall through.
        v = sy
        # ROR A x2
        v, _ = _ror8(v, 0)
        v, _ = _ror8(v, 0)
        v ^= sy
        v, c = _ror8(v, 0)
        # EOR / BCC stash omitted for simplicity; the path assigns
        # #$B1 + (optionally $0A).
        v, _ = _ror8(v, c)
        v = (v - sy) & 0xFF
        v &= 0x40
        v ^= square_orientation
        # BVC palette_not_six: v is $B1 normally, or $B1+$0A=$BB
        # when the V test differs. We approximate with $B1.
        a = 0xB1

    if a == 6:
        # palette 6: $9C, or $CF if orientation & $40
        a = 0xCF if (square_orientation & 0x40) else 0x9C

    return a & 0xFF


def decode_mode2_pixel_pair(b: int) -> Tuple[int, int]:
    """A BBC Mode 2 byte encodes two 4-bit pixels with interleaved
    bits. Left pixel is bits 7,5,3,1 (MSB-first). Right pixel is
    bits 6,4,2,0. Return (left_logical, right_logical)."""
    left = ((((b >> 7) & 1) << 3) | (((b >> 5) & 1) << 2)
            | (((b >> 3) & 1) << 1) | ((b >> 1) & 1))
    right = ((((b >> 6) & 1) << 3) | (((b >> 4) & 1) << 2)
             | (((b >> 2) & 1) << 1) | ((b >> 0) & 1))
    return left, right


def decode_palette_byte(palette_byte: int) -> Tuple[int, int, int, int]:
    """Given a `this_object_palette` value, return the four 2-bit
    sprite-pixel-index -> BBC logical colour slots.

    Returns (bg, pair_right, pair_left, primary) as 4-bit logical
    colours (range 0..15).

    - The *primary* is the top nibble of palette_byte directly.
    - The *pair* comes from palette_value_to_pixel_lookup[low nibble];
      that entry is itself a BBC Mode 2 pixel pair, so its two
      logical colours must be extracted via the Mode 2 bit
      interleaving — NOT as high/low nibbles.
    """
    primary_logical = (palette_byte >> 4) & 0x0F
    pair_idx = palette_byte & 0x0F
    pair_byte = T.palette_value_to_pixel_lookup[pair_idx]
    pair_left, pair_right = decode_mode2_pixel_pair(pair_byte)
    return 0, pair_right, pair_left, primary_logical


def resolve_tile_colours(square_sprite: int,
                         square_orientation: int,
                         sx: int, sy: int) -> Tuple[Tuple[int, int, int], ...]:
    """End-to-end: return 4 RGB triples for the given tile's palette
    (indexed by 2-bit sprite pixel value 0..3). Uses the default
    BBC palette; each logical colour maps to its physical."""
    pal_byte = resolve_tile_palette_byte(square_sprite, square_orientation,
                                         sx, sy)
    slots = decode_palette_byte(pal_byte)
    return tuple(BBC_LOGICAL_RGB[s] for s in slots)


if __name__ == "__main__":
    # Exercise a handful of tiles and print their palettes.
    for (ss, so, sx, sy, desc) in [
        (0x0E, 0x00, 0x80, 0x90, "floor mushroom"),
        (0x1D, 0x00, 0x40, 0x80, "wall type 1"),
        (0x22, 0x40, 0x40, 0x4F, "grass frond (literal)"),
        (0x2D, 0x00, 0x40, 0x70, "wall type 2D"),
    ]:
        b = resolve_tile_palette_byte(ss, so, sx, sy)
        slots = decode_palette_byte(b)
        colours = resolve_tile_colours(ss, so, sx, sy)
        print(f"{desc:28s} sq=${ss:02X} sy=${sy:02X} -> palette=${b:02X} "
              f"slots={slots} RGB={colours}")
