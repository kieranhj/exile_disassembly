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

    Matches the BBC BASIC unpacker in tools/$.EXSPRS2 which is the
    canonical source for sprite geometry. Lines 220-250 of that
    program:

        W% = 1 + (WD% DIV 16)       ' width = 1 + wwww
        H% = 1 + (HD% DIV 8)        ' height = 1 + hhhhh
        B% = off_b
        Y% = (B% DIV 8) OR ((B% AND 7) * 32)
        A% = off_a
        X% = (A% DIV 64) OR ((A% AND 7) * 4)
        X% = X% * 4 + ((A% DIV 16) AND 3)

    The X% value is in "unpacked" pixel units (the reference
    unpacks to 128 x 81 pixels like our atlas).
    """
    w_byte = T.sprite_width_lookup[sprite_id]
    h_byte = T.sprite_height_lookup[sprite_id]
    off_a = T.sprite_offset_a_lookup[sprite_id]
    off_b = T.sprite_offset_b_lookup[sprite_id]

    # Width/height: the BASIC extractor uses 1 + wwww, but the
    # game's plot loop iterates exactly wwww pixels wide (see
    # exile.6502:2406 where LSR-4 of this_sprite_width gives the
    # column count). Use the game's convention.
    width = (w_byte >> 4) & 0x0F
    height = (h_byte >> 3) & 0x1F
    hflip_default = bool(w_byte & 1)
    vflip_default = bool(h_byte & 1)

    # Atlas Y from off_b:  (B / 8) OR ((B & 7) * 32).
    pixel_y = (off_b >> 3) | ((off_b & 7) << 5)

    # Atlas X from off_a: a composite.
    x_intermediate = ((off_a >> 6) & 0x03) | ((off_a & 7) << 2)
    pixel_x = x_intermediate * 4 + ((off_a >> 4) & 3)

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
