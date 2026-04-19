"""Dump the sprite atlas and a handful of known sprites to PNG so we
can eyeball whether the decoder has the pixels in the right place."""
import os
from pathlib import Path

import numpy as np
import pygame

from sprites import decode_atlas, decode_sprite, sprite_geometry, num_sprites

HERE = Path(__file__).resolve().parent
OUT = HERE / "data"
OUT.mkdir(exist_ok=True)


# Debug palette: one distinct colour per 2-bit index. Not
# pixel-accurate; the eyeball test is about shapes, not colours.
DEBUG_PALETTE = [
    (0, 0, 0),          # 0 = background (black)
    (160, 90, 40),      # 1 = pair right (brown-ish)
    (230, 230, 230),    # 2 = pair left (pale)
    (255, 220, 60),     # 3 = primary (yellow)
]


def indices_to_rgb(arr: np.ndarray, palette=DEBUG_PALETTE,
                   scale: int = 4) -> pygame.Surface:
    h, w = arr.shape
    surface = pygame.Surface((w * scale, h * scale))
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    for i, color in enumerate(palette):
        rgb[arr == i] = color
    # pygame wants (width, height, 3) arrays...
    small = pygame.surfarray.make_surface(np.transpose(rgb, (1, 0, 2)))
    return pygame.transform.scale(small, (w * scale, h * scale))


def main():
    pygame.init()

    atlas = decode_atlas()
    atlas_surface = indices_to_rgb(atlas, scale=4)
    pygame.image.save(atlas_surface, OUT / "atlas_debug.png")
    print(f"saved {OUT / 'atlas_debug.png'}  ({atlas.shape[1]}x{atlas.shape[0]})")

    # Save a tile strip: one sprite per row, labelled by id.
    sprite_ids = [0x00, 0x0E, 0x19, 0x1B, 0x22, 0x2B, 0x2D, 0x5A, 0x62]
    tiles = []
    for sid in sprite_ids:
        g = sprite_geometry(sid)
        if g.width == 0 or g.height == 0:
            continue
        sprite = decode_sprite(sid, atlas)
        tiles.append((sid, g, sprite))
        pygame.image.save(indices_to_rgb(sprite, scale=8),
                          OUT / f"sprite_{sid:02X}.png")
        print(f"sprite {sid:#04x}: {g.width}x{g.height} "
              f"@({g.pixel_x},{g.pixel_y}) -> "
              f"sprite_{sid:02X}.png")


if __name__ == "__main__":
    main()
