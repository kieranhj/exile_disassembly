"""Render every sprite to its own image grid for comparison against
the reference at tools/exile_sprites.png. Each sprite labelled
with its ID; uses a simple 2-bpp colour debug palette."""
import numpy as np
import pygame
from pathlib import Path

from sprites import decode_atlas, decode_sprite, sprite_geometry, num_sprites

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "sprites_grid.png"

# 2-bpp debug palette: black, red, green, white (matches the
# reference's colour mapping shown in exile_sprites.png).
PALETTE = [(0, 0, 0), (255, 0, 0), (0, 255, 0), (255, 255, 255)]


def render_grid():
    pygame.init()
    pygame.font.init()
    font = pygame.font.SysFont("consolas", 10)

    atlas = decode_atlas()
    nper_row = 16
    cell_w = 40
    cell_h = 48
    n = num_sprites()
    rows = (n + nper_row - 1) // nper_row
    surface = pygame.Surface((cell_w * nper_row, cell_h * rows))
    surface.fill((32, 32, 32))

    for sid in range(n):
        gx = (sid % nper_row) * cell_w
        gy = (sid // nper_row) * cell_h
        g = sprite_geometry(sid)
        label = f"{sid:02X}"
        surface.blit(font.render(label, True, (200, 200, 200)),
                     (gx + 2, gy + 2))
        if g.width == 0 or g.height == 0:
            continue
        s = decode_sprite(sid, atlas)
        if s.size == 0:
            continue
        # v-flip default so the as-drawn appearance matches the game
        if g.vflip_default:
            s = s[::-1, :]
        rgb = np.zeros((s.shape[0], s.shape[1], 3), dtype=np.uint8)
        for i, c in enumerate(PALETTE):
            rgb[s == i] = c
        sprite_surf = pygame.surfarray.make_surface(
            np.transpose(rgb, (1, 0, 2)))
        # Scale each sprite to fit cell (up to 2x)
        scale = min(2, max(1, min((cell_w - 4) // max(1, s.shape[1]),
                                  (cell_h - 14) // max(1, s.shape[0]))))
        sprite_surf = pygame.transform.scale(
            sprite_surf,
            (s.shape[1] * scale, s.shape[0] * scale))
        surface.blit(sprite_surf, (gx + 2, gy + 14))

    pygame.image.save(surface, str(OUT))
    print(f"saved {OUT}")


if __name__ == "__main__":
    render_grid()
