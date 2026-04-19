"""Decode Exile sprite pixel data into palette-index arrays.

The sprite atlas (`sprite_data`, exile.6502:13168) is stored as a
stream of `ABCDabcd` bytes at 32-byte stride per row. Each byte
encodes four pixels `Aa Bb Cc Dd` left-to-right, where each pixel
is a 2-bit index into the per-sprite palette (0=bg, 1=pair-right,
2=pair-left, 3=primary). See `docs/sprites.md §Pixel encoding`.

Per-sprite geometry comes from the width/height/offset_a/offset_b
lookup tables at exile.6502:13251.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

import generator_tables as T

ATLAS_BYTES_PER_ROW = 32
ATLAS_ROWS = len(T.sprite_data) // ATLAS_BYTES_PER_ROW
ATLAS_PIXELS_WIDE = ATLAS_BYTES_PER_ROW * 4


@dataclass(frozen=True)
class SpriteGeometry:
    """Where a sprite lives in the atlas and how big it is."""
    id: int
    pixel_x: int      # atlas X offset in pixels
    pixel_y: int      # atlas Y offset in pixels (row index)
    width: int        # pixels
    height: int       # pixels
    hflip_default: bool  # the "h" bit: orientation comes inverted
    vflip_default: bool  # the "v" bit: orientation comes inverted


def decode_atlas() -> np.ndarray:
    """Return the full atlas as a (rows, cols) array of 2-bit palette
    indices. Each byte produces 4 pixels in the documented order."""
    data = np.frombuffer(T.sprite_data, dtype=np.uint8)
    # Reshape into (row, byte-in-row)
    rows = data.reshape(ATLAS_ROWS, ATLAS_BYTES_PER_ROW)

    # For each byte ABCDabcd, extract the four 2-bit pixels:
    #   pixel 0 (Aa) = bit7, bit3 -> value A<<1|a
    #   pixel 1 (Bb) = bit6, bit2 -> value B<<1|b
    #   pixel 2 (Cc) = bit5, bit1 -> value C<<1|c
    #   pixel 3 (Dd) = bit4, bit0 -> value D<<1|d
    # Left-to-right on screen: pixel0, pixel1, pixel2, pixel3.
    b = rows
    p0 = (((b >> 7) & 1) << 1) | ((b >> 3) & 1)
    p1 = (((b >> 6) & 1) << 1) | ((b >> 2) & 1)
    p2 = (((b >> 5) & 1) << 1) | ((b >> 1) & 1)
    p3 = (((b >> 4) & 1) << 1) | ((b >> 0) & 1)

    # Interleave along the column axis: [p0,p1,p2,p3] per byte.
    atlas = np.stack([p0, p1, p2, p3], axis=-1)  # (rows, bytes, 4)
    atlas = atlas.reshape(ATLAS_ROWS, ATLAS_PIXELS_WIDE)
    return atlas


def sprite_geometry(sprite_id: int) -> SpriteGeometry:
    """Decode the four lookup tables for a single sprite ID.

    Reproduces the plotter's address math at exile.6502:2207-2377.
    The y-coordinate derivation is non-trivial: the stored byte
    `stored = rotl(height_or_0 + off_b, 2)` is split into a low
    nibble (address MSB contribution) and top 3 bits (LSB
    contribution), and the two combine to give a byte offset into
    the sprite atlas.
    """
    w_byte = T.sprite_width_lookup[sprite_id]
    h_byte = T.sprite_height_lookup[sprite_id]
    off_a = T.sprite_offset_a_lookup[sprite_id]
    off_b = T.sprite_offset_b_lookup[sprite_id]

    # Width: top nibble of w_byte, raw bit 0 is the h-flip-invert.
    # The plotter stores `this_sprite_width = w_byte & $F0` (i.e.
    # width in 1/16-pixel units; divide by 16 for pixel count).
    width = (w_byte >> 4) & 0x0F
    hflip_default = bool(w_byte & 1)

    # Height: top 5 bits of h_byte, bit 0 is the v-flip-invert.
    # The plotter stores `this_sprite_height = h_byte & $F8` in
    # 1/8-pixel units; divide by 8 for pixel count.
    height = (h_byte >> 3) & 0x1F
    vflip_default = bool(h_byte & 1)
    height_raw = h_byte & 0xF8    # as stored by the plotter

    # --- X: byte offset within an atlas row -----------------
    # Reproduce lines 2213-2219: two ASL+ADC-#$00 (rotate-left-1
    # each), mask with $1F.
    a = off_a
    a = ((a << 1) | ((a >> 7) & 1)) & 0xFF
    a = ((a << 1) | ((a >> 7) & 1)) & 0xFF
    byte_offset = a & 0x1F
    # Sub-byte pixel X (bits 4-5 of the un-rotated off_a, per 2390).
    extra_x = (off_a >> 4) & 0x03
    pixel_x = byte_offset * 4 + extra_x

    # --- Y: char-row-interleaved address, see comment block -
    # Plotter: A = this_sprite_height (raw, not shifted) if not
    # V-flipped, else A = 0. The `v` bit from height_lookup inverts
    # the default: for vflip_default=False we render the sprite
    # data as stored; the address calc starts from height_raw.
    start_a = 0 if vflip_default else height_raw
    # CLC; ADC this_sprite_b; ADC #$00.  C enters as 0.
    y = (start_a + off_b) & 0xFF
    # Two ASL + ADC-#$00 pairs = rotate-left-by-2.
    y = ((y << 1) | ((y >> 7) & 1)) & 0xFF
    y = ((y << 1) | ((y >> 7) & 1)) & 0xFF
    # Split: top 3 bits feed the LSB of the address, low 4 bits
    # feed the MSB.
    lsb_y = y & 0xE0                 # YYY * 32
    msb_y = y & 0x0F                 # MSB contribution (this is
                                     # the part ADC'd with
                                     # HI(sprite_data))
    # Full offset into sprite_data:
    offset = msb_y * 256 + lsb_y + byte_offset
    # Byte rows are 32 bytes wide in the atlas.
    pixel_y = offset // ATLAS_BYTES_PER_ROW

    return SpriteGeometry(
        id=sprite_id,
        pixel_x=pixel_x,
        pixel_y=pixel_y,
        width=width,
        height=height,
        hflip_default=hflip_default,
        vflip_default=vflip_default,
    )


def decode_sprite(sprite_id: int,
                  atlas: np.ndarray | None = None) -> np.ndarray:
    """Return a (height, width) array of palette indices for the
    given sprite. Rows clip against the atlas bounds."""
    if atlas is None:
        atlas = decode_atlas()
    geom = sprite_geometry(sprite_id)
    if geom.width == 0 or geom.height == 0:
        return np.zeros((0, 0), dtype=np.uint8)

    rows = atlas.shape[0]
    cols = atlas.shape[1]
    y0 = geom.pixel_y % rows
    x0 = geom.pixel_x % cols
    y1 = min(y0 + geom.height, rows)
    x1 = min(x0 + geom.width, cols)
    return atlas[y0:y1, x0:x1].copy()


def num_sprites() -> int:
    """Number of sprites addressable by the lookup tables."""
    return min(
        len(T.sprite_width_lookup),
        len(T.sprite_height_lookup),
        len(T.sprite_offset_a_lookup),
        len(T.sprite_offset_b_lookup),
    )


if __name__ == "__main__":
    atlas = decode_atlas()
    print(f"atlas: {atlas.shape} ({atlas.size} pixels)")
    print(f"sprite count: {num_sprites()}")
    # Print the geometry of a couple of known sprites
    for sid in (0, 1, 0x0E, 0x19, 0x22, 0x2D, 0x62):
        g = sprite_geometry(sid)
        print(f"sprite {sid:#04x}: {g.width}x{g.height} at "
              f"atlas ({g.pixel_x}, {g.pixel_y}), "
              f"hflip={g.hflip_default} vflip={g.vflip_default}")
