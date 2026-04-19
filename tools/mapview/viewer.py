"""Pygame viewer for the Exile map.

Loads the pre-rendered world.png, provenance.npy and tiles.json
and lets the user pan, zoom and inspect tiles. Controls are listed
in the on-screen help at the bottom of the window.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pygame

import generator_tables as T

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"

TILE_PX = 8
WORLD_TILES = 256
WORLD_PX = TILE_PX * WORLD_TILES
SIDEBAR_W = 320
HELP_H = 32


def water_level_for_x(sx: int) -> int:
    """Port of get_water_level_for_x (exile.6502:7284). Returns the
    Y square at which water sits for the given X column."""
    for i in range(len(T.x_ranges) - 1, -1, -1):
        if sx >= T.x_ranges[i]:
            return T.water_level_by_x_range[i]
    return T.water_level_by_x_range[0]

# Provenance tints (RGBA) — indexed by the enum's int value.
PROV_NAMES = ["procedural", "mapped", "authored", "fallback", "literal"]
PROV_COLOURS = [
    (0, 0, 0, 0),          # procedural: no tint
    (64, 220, 255, 130),   # mapped: cyan
    (255, 64, 220, 150),   # authored: magenta
    (255, 220, 0, 120),    # fallback: yellow
    (255, 32, 32, 200),    # literal: red
]


@dataclass
class View:
    # Pan offset in world pixels (top-left of the viewport).
    ox: float = 0.0
    oy: float = 0.0
    # Integer zoom level. 1 = one screen pixel per world pixel.
    zoom: int = 1
    # Overlay toggles.
    show_provenance: bool = False
    show_gridlines: bool = False
    show_water: bool = False
    # Text-entry state for jump-to-coordinate.
    jump_prompt: str | None = None


class Viewer:
    def __init__(self):
        pygame.init()
        pygame.display.set_caption("Exile map")
        self.screen = pygame.display.set_mode(
            (1280, 800), pygame.RESIZABLE)
        self.clock = pygame.time.Clock()

        # Load assets.
        self.world = pygame.image.load(str(DATA / "world.png")).convert()
        self.world_w, self.world_h = self.world.get_size()
        self.provenance = np.load(DATA / "provenance.npy")
        with open(DATA / "tiles.json") as f:
            self.tiles = json.load(f)

        # Pre-render a provenance tint layer at world scale.
        self.prov_surface = self._build_prov_surface()

        # Runtime state.
        self.view = View()
        # Centre the viewport on the map origin ~(128, 128).
        self.view.ox = (WORLD_PX - self.map_viewport_rect().width) * 0.5
        self.view.oy = (WORLD_PX - self.map_viewport_rect().height) * 0.5
        self.panning = False
        self.pan_start = (0, 0)
        self.hover_tile = None  # (x, y) or None
        self.font = pygame.font.SysFont("consolas", 13)
        self.font_small = pygame.font.SysFont("consolas", 11)

    # --- layout --------------------------------------------------
    def map_viewport_rect(self) -> pygame.Rect:
        w, h = self.screen.get_size()
        return pygame.Rect(0, 0, max(0, w - SIDEBAR_W), max(0, h - HELP_H))

    def sidebar_rect(self) -> pygame.Rect:
        w, h = self.screen.get_size()
        return pygame.Rect(w - SIDEBAR_W, 0, SIDEBAR_W, h)

    def help_rect(self) -> pygame.Rect:
        w, h = self.screen.get_size()
        return pygame.Rect(0, h - HELP_H, w - SIDEBAR_W, HELP_H)

    # --- overlays ------------------------------------------------
    def _build_prov_surface(self) -> pygame.Surface:
        """A WORLD_PX x WORLD_PX RGBA surface with each tile tinted
        by its provenance."""
        # Build a small 256x256 tile-resolution RGBA first, then
        # upscale to world pixels by nearest-neighbour.
        arr = np.zeros((WORLD_TILES, WORLD_TILES, 4), dtype=np.uint8)
        for prov_idx, colour in enumerate(PROV_COLOURS):
            arr[self.provenance == prov_idx] = colour
        # Make a pygame surface and scale.
        small = pygame.Surface((WORLD_TILES, WORLD_TILES), pygame.SRCALPHA)
        pygame.surfarray.blit_array(small, arr.transpose(1, 0, 2)[..., :3])
        # Alpha channel
        alpha = arr.transpose(1, 0, 2)[..., 3]
        small_rgba = pygame.Surface((WORLD_TILES, WORLD_TILES),
                                    pygame.SRCALPHA)
        pxarray = pygame.PixelArray(small_rgba)
        for y in range(WORLD_TILES):
            for x in range(WORLD_TILES):
                r, g, b, a = arr[y, x]
                pxarray[x, y] = (int(r), int(g), int(b), int(a))
        del pxarray
        return pygame.transform.scale(small_rgba, (WORLD_PX, WORLD_PX))

    # --- input ---------------------------------------------------
    def handle_event(self, ev):
        if ev.type == pygame.QUIT:
            pygame.quit()
            sys.exit(0)
        if ev.type == pygame.VIDEORESIZE:
            self.screen = pygame.display.set_mode(
                (ev.w, ev.h), pygame.RESIZABLE)
        if ev.type == pygame.KEYDOWN:
            # Jump-to-coordinate prompt steals keystrokes.
            if self.view.jump_prompt is not None:
                if ev.key == pygame.K_ESCAPE:
                    self.view.jump_prompt = None
                elif ev.key == pygame.K_RETURN:
                    self._apply_jump(self.view.jump_prompt)
                    self.view.jump_prompt = None
                elif ev.key == pygame.K_BACKSPACE:
                    self.view.jump_prompt = self.view.jump_prompt[:-1]
                elif ev.unicode and ev.unicode.isprintable():
                    self.view.jump_prompt += ev.unicode
                return

            if ev.key == pygame.K_ESCAPE:
                pygame.quit()
                sys.exit(0)
            if ev.key == pygame.K_p:
                self.view.show_provenance = not self.view.show_provenance
            if ev.key == pygame.K_g:
                self.view.show_gridlines = not self.view.show_gridlines
            if ev.key == pygame.K_w:
                self.view.show_water = not self.view.show_water
            if ev.key == pygame.K_s:
                self._screenshot()
            if ev.key == pygame.K_j:
                self.view.jump_prompt = ""
            # Arrow key pan (roughly one tile per press at current zoom).
            step = max(1, TILE_PX * 2)
            if ev.key == pygame.K_LEFT:
                self.view.ox -= step
            if ev.key == pygame.K_RIGHT:
                self.view.ox += step
            if ev.key == pygame.K_UP:
                self.view.oy -= step
            if ev.key == pygame.K_DOWN:
                self.view.oy += step
        if ev.type == pygame.MOUSEBUTTONDOWN:
            if ev.button == 2:
                self.panning = True
                self.pan_start = ev.pos
            if ev.button in (4, 5):  # wheel
                self._zoom_at(ev.pos, 1 if ev.button == 4 else -1)
        if ev.type == pygame.MOUSEBUTTONUP:
            if ev.button == 2:
                self.panning = False
        if ev.type == pygame.MOUSEMOTION:
            if self.panning:
                dx = ev.pos[0] - self.pan_start[0]
                dy = ev.pos[1] - self.pan_start[1]
                self.view.ox -= dx / self.view.zoom
                self.view.oy -= dy / self.view.zoom
                self.pan_start = ev.pos
            # Update hover tile.
            vp = self.map_viewport_rect()
            if vp.collidepoint(ev.pos):
                wx = self.view.ox + ev.pos[0] / self.view.zoom
                wy = self.view.oy + ev.pos[1] / self.view.zoom
                tx = int(wx) // TILE_PX
                ty = int(wy) // TILE_PX
                if 0 <= tx < WORLD_TILES and 0 <= ty < WORLD_TILES:
                    self.hover_tile = (tx, ty)
                else:
                    self.hover_tile = None
            else:
                self.hover_tile = None

    def _zoom_at(self, pos, direction):
        """Zoom centred on `pos` (screen coord)."""
        old_zoom = self.view.zoom
        new_zoom = max(1, min(16, old_zoom + direction))
        if new_zoom == old_zoom:
            return
        # World coord under cursor before zoom.
        wx = self.view.ox + pos[0] / old_zoom
        wy = self.view.oy + pos[1] / old_zoom
        self.view.zoom = new_zoom
        # Put that world coord back under the cursor.
        self.view.ox = wx - pos[0] / new_zoom
        self.view.oy = wy - pos[1] / new_zoom

    def _screenshot(self):
        n = 1
        while (DATA / f"screenshot_{n:02d}.png").exists():
            n += 1
        pygame.image.save(self.screen, str(DATA / f"screenshot_{n:02d}.png"))
        print(f"saved screenshot_{n:02d}.png")

    def _apply_jump(self, text):
        """Parse `x,y` or `$XX,$YY` and centre the view on that tile."""
        try:
            parts = text.replace("$", "0x").replace(" ", "").split(",")
            if len(parts) != 2:
                return
            tx = int(parts[0], 0)
            ty = int(parts[1], 0)
            if not (0 <= tx < WORLD_TILES and 0 <= ty < WORLD_TILES):
                return
            vp = self.map_viewport_rect()
            self.view.ox = tx * TILE_PX - vp.width / (2 * self.view.zoom)
            self.view.oy = ty * TILE_PX - vp.height / (2 * self.view.zoom)
        except (ValueError, ZeroDivisionError):
            return

    # --- draw ----------------------------------------------------
    def draw(self):
        self.screen.fill((20, 20, 24))
        vp = self.map_viewport_rect()
        sb = self.sidebar_rect()
        hp = self.help_rect()

        # World area: scaled blit of the sub-rect of world.png.
        if vp.width > 0 and vp.height > 0:
            world_sub = pygame.Rect(
                int(self.view.ox), int(self.view.oy),
                int(vp.width / self.view.zoom),
                int(vp.height / self.view.zoom))
            # Clip src to world bounds for the sub-copy.
            self.screen.set_clip(vp)
            # Use pygame.transform.scale on a sub-surface for nearest-
            # neighbour integer scaling.
            src_rect = world_sub.clip(
                pygame.Rect(0, 0, self.world_w, self.world_h))
            if src_rect.width > 0 and src_rect.height > 0:
                src_surf = self.world.subsurface(src_rect)
                scaled = pygame.transform.scale(
                    src_surf,
                    (src_rect.width * self.view.zoom,
                     src_rect.height * self.view.zoom))
                dst = (vp.x + (src_rect.x - world_sub.x) * self.view.zoom,
                       vp.y + (src_rect.y - world_sub.y) * self.view.zoom)
                self.screen.blit(scaled, dst)

                if self.view.show_provenance:
                    prov_sub = self.prov_surface.subsurface(src_rect)
                    prov_scaled = pygame.transform.scale(
                        prov_sub,
                        (src_rect.width * self.view.zoom,
                         src_rect.height * self.view.zoom))
                    self.screen.blit(prov_scaled, dst)

                if self.view.show_water:
                    self._draw_water(vp, src_rect, dst)

                if self.view.show_gridlines and self.view.zoom >= 4:
                    self._draw_gridlines(dst, src_rect)

            # Cursor outline.
            if self.hover_tile is not None:
                tx, ty = self.hover_tile
                hx = tx * TILE_PX - self.view.ox
                hy = ty * TILE_PX - self.view.oy
                rect = pygame.Rect(
                    int(vp.x + hx * self.view.zoom),
                    int(vp.y + hy * self.view.zoom),
                    TILE_PX * self.view.zoom,
                    TILE_PX * self.view.zoom)
                pygame.draw.rect(self.screen, (255, 255, 255), rect, 1)

            self.screen.set_clip(None)

        # Sidebar.
        pygame.draw.rect(self.screen, (32, 32, 38), sb)
        self._draw_sidebar(sb)

        # Help strip.
        pygame.draw.rect(self.screen, (12, 12, 16), hp)
        self._draw_help(hp)

        pygame.display.flip()

    def _draw_water(self, vp, src_rect, dst):
        """Draw horizontal segments showing water level per X-range."""
        x0, y0 = dst
        # For each X pixel in the visible range, compute square_x and
        # look up the water level Y.
        # Cheaper to iterate x-range boundaries.
        xr = list(T.x_ranges) + [WORLD_TILES]
        for i in range(len(xr) - 1):
            x_start = xr[i]
            x_end = xr[i + 1]
            y_sq = T.water_level_by_x_range[min(i, len(T.water_level_by_x_range) - 1)]
            wy = y_sq * TILE_PX
            if wy < src_rect.y or wy >= src_rect.y + src_rect.height:
                continue
            # Intersect X range with visible src_rect in world px.
            wx_a = max(x_start * TILE_PX, src_rect.x)
            wx_b = min(x_end * TILE_PX, src_rect.x + src_rect.width)
            if wx_a >= wx_b:
                continue
            sx_a = x0 + (wx_a - src_rect.x) * self.view.zoom
            sx_b = x0 + (wx_b - src_rect.x) * self.view.zoom
            sy = y0 + (wy - src_rect.y) * self.view.zoom
            # Draw a 3-pixel thick translucent blue line.
            for off in range(3):
                pygame.draw.line(self.screen, (100, 160, 255),
                                 (sx_a, sy + off), (sx_b, sy + off))

    def _draw_gridlines(self, dst, src_rect):
        # Every 8th world pixel = tile boundary.
        x0, y0 = dst
        for ix in range(src_rect.width + 1):
            wx = src_rect.x + ix
            if wx % TILE_PX == 0:
                sx = x0 + ix * self.view.zoom
                pygame.draw.line(self.screen, (80, 80, 80, 64),
                                 (sx, y0),
                                 (sx, y0 + src_rect.height * self.view.zoom))
        for iy in range(src_rect.height + 1):
            wy = src_rect.y + iy
            if wy % TILE_PX == 0:
                sy = y0 + iy * self.view.zoom
                pygame.draw.line(self.screen, (80, 80, 80, 64),
                                 (x0, sy),
                                 (x0 + src_rect.width * self.view.zoom, sy))

    def _draw_sidebar(self, rect):
        x = rect.x + 12
        y = rect.y + 12

        def line(text, colour=(220, 220, 220)):
            nonlocal y
            self.screen.blit(self.font.render(text, True, colour), (x, y))
            y += 16

        line("Exile map view", (255, 255, 255))
        line(f"zoom: {self.view.zoom}x   provenance: "
             f"{'ON' if self.view.show_provenance else 'off'}")
        line("")
        if self.hover_tile is None:
            line("(hover a tile)")
        else:
            tx, ty = self.hover_tile
            t = self.tiles[f"{tx},{ty}"]
            line(f"Tile ({tx:3d},{ty:3d})  (${tx:02X},${ty:02X})",
                 (255, 255, 160))
            colour = PROV_COLOURS[PROV_NAMES.index(t["provenance"].lower())]
            prov_rgb = colour[:3] if colour[3] > 0 else (180, 180, 180)
            line(f"Provenance: {t['provenance'].lower()}", prov_rgb)
            line(f"Sprite:      ${t['sprite']:02X}  "
                 f"orient ${t['orientation']:02X}")
            line(f"Procedural:  ${t['procedural_byte']:02X} "
                 f"(slot ${t['procedural_sprite']:02X})")
            if t["matched_override_idx"] is not None:
                line(f"Override idx: {t['matched_override_idx']}")
                line(f"Handler:      ${t['handler_byte']:02X}")
            line("")
            line(f"f_xy:  ${t['f_xy']:02X}")
            line(f"f2_xy: ${t['f2_xy']:02X}")
            line(f"f3_xy: ${t['f3_xy']:02X}")

        # Provenance legend at the bottom of the sidebar.
        y = rect.y + rect.height - 110
        line("Legend", (255, 255, 255))
        for idx, name in enumerate(PROV_NAMES):
            colour = PROV_COLOURS[idx]
            swatch = pygame.Rect(x, y + 3, 12, 10)
            pygame.draw.rect(self.screen, colour[:3], swatch)
            pygame.draw.rect(self.screen, (100, 100, 100), swatch, 1)
            self.screen.blit(
                self.font_small.render(name, True, (200, 200, 200)),
                (x + 20, y))
            y += 14

    def _draw_help(self, rect):
        if self.view.jump_prompt is not None:
            text = f"Jump to (x,y or $xx,$yy): {self.view.jump_prompt}_"
            colour = (255, 240, 120)
        else:
            text = ("mid-drag pan | wheel zoom | arrows pan | "
                    "P provenance | W water | G grid | J jump | "
                    "S screenshot | Esc quit")
            colour = (180, 180, 180)
        surf = self.font_small.render(text, True, colour)
        self.screen.blit(surf, (rect.x + 8, rect.y + 8))

    def run(self):
        while True:
            for ev in pygame.event.get():
                self.handle_event(ev)
            self.draw()
            self.clock.tick(60)


def main():
    required = ["world.png", "provenance.npy", "tiles.json"]
    missing = [f for f in required if not (DATA / f).exists()]
    if missing:
        print(f"missing {missing} — run `python render_world.py` first",
              file=sys.stderr)
        return 1
    Viewer().run()


if __name__ == "__main__":
    sys.exit(main())
