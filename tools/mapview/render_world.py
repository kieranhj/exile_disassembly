"""Pre-render the 256x256 square world to data/ for the viewer.

Outputs:
  data/world.png       RGB image, TILE_PX * 256 on a side
  data/provenance.npy  uint8, (256, 256), provenance per tile
  data/tiles.json      per-tile metadata keyed by "x,y"

Run once before the viewer. Not fast — the whole map takes a few
seconds — but only needs rerunning when the generator or sprite
data changes.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np

import generator_tables as T
from generator import determine_background, Provenance
from sprites import decode_atlas, decode_sprite, sprite_geometry
from palette import resolve_tile_colours

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
DATA.mkdir(exist_ok=True)

TILE_PX = 8
WORLD_TILES = 256
WORLD_PX = TILE_PX * WORLD_TILES  # 2048


def _sprite_pixels(square_sprite: int, square_orientation: int,
                   sx: int, sy: int,
                   atlas: np.ndarray):
    """Return (rgb, mask, x_ofs, y_ofs). `rgb` is an (h, w, 3)
    uint8 image of the sprite's resolved object sprite; `mask`
    is the per-pixel draw mask. `x_ofs` and `y_ofs` are pixel
    offsets WITHIN the tile at which the sprite should land,
    computed via the game's setup_background_sprite_values_from_08_09
    logic (exile.6502:5918).
    """
    sq = square_sprite & 0x3F
    lookup = T.background_sprite_lookup[sq]
    # Bit 7 of the lookup is NOT a flip for plotting — the game
    # ANDs it off when writing this_object_sprite (exile.6502:6042).
    # That bit is used only by the wall collision code at 6105.
    object_sprite = lookup & 0x7F

    g = sprite_geometry(object_sprite)
    if g.width == 0 or g.height == 0:
        return None, None, 0, 0

    indices = decode_sprite(object_sprite, atlas)
    if indices.size == 0:
        return None, None, 0, 0

    colours = resolve_tile_colours(square_sprite, square_orientation, sx, sy)
    rgb = np.zeros((indices.shape[0], indices.shape[1], 3), dtype=np.uint8)
    for idx, rgbv in enumerate(colours):
        rgb[indices == idx] = rgbv
    mask = indices != 0

    # Orientation decoding: bit 6 = V-flip, bit 7 = H-flip.
    hflip = bool(g.hflip_default) ^ bool(square_orientation & 0x80)
    vflip = bool(g.vflip_default) ^ bool(square_orientation & 0x40)
    if hflip:
        rgb = rgb[:, ::-1]
        mask = mask[:, ::-1]
    if vflip:
        rgb = rgb[::-1, :]
        mask = mask[::-1, :]

    # Per-square Y offset: background_y_offset_lookup[sq] & $F0.
    # If V-flipped, the game applies:
    #   y_low = ((y_offset & $F0) + sprite_height_lookup[obj]) | $07 ^ $FF
    y_offset_byte = T.background_y_offset_lookup[sq] & 0xF0
    if square_orientation & 0x40:
        # V-flip: ADC sprite_height_lookup ; ORA #$07 ; EOR #$FF
        # (C into ADC is uncertain in the assembly; we take C=0.)
        h_byte = T.sprite_height_lookup[object_sprite]
        y_low = (y_offset_byte + h_byte) & 0xFF
        y_low = (y_low | 0x07) ^ 0xFF
    else:
        y_low = y_offset_byte

    # Per-square X offset: 0 if not H-flipped; else ($F2 - width_byte),
    # using SBC with C=1 (standard SEC convention).
    if square_orientation & 0x80:
        w_byte = T.sprite_width_lookup[object_sprite]
        x_low = (0xF2 - w_byte) & 0xFF
    else:
        x_low = 0

    # Convert 256-scale fractional square position to pixel offset.
    # 1 square = 8 pixels; y_low/x_low are unsigned fractions of a
    # square (0..<1), yielding a pixel offset 0..7 within the tile.
    x_ofs = x_low // 32
    y_ofs = y_low // 32

    return rgb, mask, x_ofs, y_ofs


def render_world(verbose: bool = True) -> dict:
    """Produce the world image and metadata. Returns a stats dict."""
    t0 = time.time()
    atlas = decode_atlas()

    world = np.zeros((WORLD_PX, WORLD_PX, 3), dtype=np.uint8)
    provenance = np.zeros((WORLD_TILES, WORLD_TILES), dtype=np.uint8)
    tiles = {}

    prov_counts = {p.name: 0 for p in Provenance}

    for sy in range(WORLD_TILES):
        for sx in range(WORLD_TILES):
            tile = determine_background(sx, sy)
            provenance[sy, sx] = int(tile.provenance)
            prov_counts[tile.provenance.name] += 1

            key = f"{sx},{sy}"
            tiles[key] = {
                "sprite": tile.sprite,
                "orientation": tile.orientation,
                "provenance": tile.provenance.name,
                "f_xy": tile.f_xy,
                "f2_xy": tile.f2_xy,
                "f3_xy": tile.f3_xy,
                "procedural_byte": tile.procedural_byte,
                "procedural_sprite": tile.procedural_sprite,
                "matched_override_idx": tile.matched_override_idx,
                "handler_byte": tile.handler_byte,
            }

            # Compose the object-sprite RGB into the world image.
            rgb, mask, x_ofs, y_ofs = _sprite_pixels(
                tile.sprite, tile.orientation, sx, sy, atlas)
            if rgb is None:
                continue

            # Anchor at (sx*TILE_PX + x_ofs, sy*TILE_PX + y_ofs).
            px = sx * TILE_PX + x_ofs
            py = sy * TILE_PX + y_ofs
            h, w = rgb.shape[:2]
            # Clip against world bounds.
            src_x0 = max(0, -px)
            src_y0 = max(0, -py)
            dst_x0 = max(0, px)
            dst_y0 = max(0, py)
            dst_x1 = min(WORLD_PX, px + w)
            dst_y1 = min(WORLD_PX, py + h)
            if dst_x1 <= dst_x0 or dst_y1 <= dst_y0:
                continue
            cw = dst_x1 - dst_x0
            ch = dst_y1 - dst_y0
            sub_rgb = rgb[src_y0:src_y0 + ch, src_x0:src_x0 + cw]
            sub_mask = mask[src_y0:src_y0 + ch, src_x0:src_x0 + cw]
            world[dst_y0:dst_y1, dst_x0:dst_x1][sub_mask] = sub_rgb[sub_mask]

        if verbose and (sy + 1) % 32 == 0:
            print(f"  row {sy + 1}/{WORLD_TILES}")

    # Save outputs.
    import pygame
    pygame.init()
    surf = pygame.surfarray.make_surface(np.transpose(world, (1, 0, 2)))
    pygame.image.save(surf, str(DATA / "world.png"))
    np.save(DATA / "provenance.npy", provenance)
    (DATA / "tiles.json").write_text(json.dumps(tiles, separators=(",", ":")))

    elapsed = time.time() - t0
    stats = {
        "elapsed_sec": elapsed,
        "world_px": WORLD_PX,
        "provenance_counts": prov_counts,
    }
    return stats


if __name__ == "__main__":
    print("rendering world…")
    stats = render_world()
    print(f"done in {stats['elapsed_sec']:.1f}s; {stats['world_px']}px square")
    for name, count in stats["provenance_counts"].items():
        print(f"  {name}: {count}")
    print(f"outputs under: {DATA}")
