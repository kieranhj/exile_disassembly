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
    """Return (rgb, mask) pair. `rgb` is an (h, w, 3) uint8 image of
    the sprite's resolved object sprite. `mask` is an (h, w) bool
    array: True where a pixel should be drawn (i.e. the sprite's
    2-bit index is not 0, which is the slot reserved as
    transparent in Exile's plotter).
    """
    lookup = T.background_sprite_lookup[square_sprite & 0x3F]
    object_sprite = lookup & 0x7F
    sprite_vflip_from_lookup = bool(lookup & 0x80)

    g = sprite_geometry(object_sprite)
    if g.width == 0 or g.height == 0:
        return None, None

    indices = decode_sprite(object_sprite, atlas)
    if indices.size == 0:
        return None, None

    colours = resolve_tile_colours(square_sprite, square_orientation, sx, sy)
    rgb = np.zeros((indices.shape[0], indices.shape[1], 3), dtype=np.uint8)
    for idx, rgbv in enumerate(colours):
        rgb[indices == idx] = rgbv
    mask = indices != 0

    hflip = bool(g.hflip_default) ^ bool(square_orientation & 0x80)
    vflip = (bool(g.vflip_default) ^ sprite_vflip_from_lookup
             ^ bool(square_orientation & 0x40))
    if hflip:
        rgb = rgb[:, ::-1]
        mask = mask[:, ::-1]
    if vflip:
        rgb = rgb[::-1, :]
        mask = mask[::-1, :]
    return rgb, mask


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
            rgb, mask = _sprite_pixels(tile.sprite, tile.orientation,
                                       sx, sy, atlas)
            if rgb is None:
                continue

            # Anchor at (sx*TILE_PX, sy*TILE_PX) top-left. Clip the
            # sprite if it extends past the world bounds.
            px = sx * TILE_PX
            py = sy * TILE_PX
            h, w = rgb.shape[:2]
            h_eff = min(h, WORLD_PX - py)
            w_eff = min(w, WORLD_PX - px)
            if h_eff <= 0 or w_eff <= 0:
                continue
            sub_rgb = rgb[:h_eff, :w_eff]
            sub_mask = mask[:h_eff, :w_eff]
            world[py:py + h_eff, px:px + w_eff][sub_mask] = sub_rgb[sub_mask]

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
