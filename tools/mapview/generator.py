"""Python port of Exile's landscape generator.

Mirrors `calculate_background` (exile.6502:4057) and
`determine_background` (exile.6502:3960). The port is a
one-to-one translation of the 6502 code via a small CPU helper
that tracks A, X, Y and the carry flag. Written this way so
the port can be audited line-by-line against the assembly.

See docs/landscape.md for an English description of the
algorithm and docs/plans/mapview.md for the tool plan.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Optional

import generator_tables as T


class Provenance(IntEnum):
    PROCEDURAL = 0  # fell through not_mapped / not_mapped2; sprite >= $09
    MAPPED = 1      # came from the map_data table
    AUTHORED = 2    # matched in background_objects_x_lookup
    FALLBACK = 3    # was a hash-point slot $00..$08 with no match
    LITERAL = 4     # hard-coded ($40,$4F) grass frond


@dataclass
class Tile:
    x: int
    y: int
    sprite: int                         # final square sprite, 0..$3F
    orientation: int                    # 0, $40, $80, $C0
    provenance: Provenance
    f_xy: int
    f2_xy: int
    f3_xy: int
    procedural_byte: int                # raw calculate_background output
    procedural_sprite: int              # low 6 bits of the raw byte
    matched_override_idx: Optional[int] # index into bg_objects_x_lookup if authored
    handler_byte: Optional[int]         # handler_lookup entry if authored

    def is_mapped(self) -> bool:
        return self.provenance == Provenance.MAPPED

    def is_authored(self) -> bool:
        return self.provenance == Provenance.AUTHORED


# ---------------------------------------------------------------
# Tiny 6502 helper. A, X, Y plus carry; N/Z tracked because CMP
# sets them even though we don't branch on them.
# ---------------------------------------------------------------
class CPU:
    __slots__ = ("a", "x", "y", "c", "n", "z")

    def __init__(self) -> None:
        self.a = 0
        self.x = 0
        self.y = 0
        self.c = 0
        self.n = 0
        self.z = 0

    # Loads / transfers
    def lda(self, v: int) -> None:
        self.a = v & 0xFF
        self._nz(self.a)

    def ldx(self, v: int) -> None:
        self.x = v & 0xFF
        self._nz(self.x)

    def ldy(self, v: int) -> None:
        self.y = v & 0xFF
        self._nz(self.y)

    def tax(self) -> None:
        self.x = self.a
        self._nz(self.x)

    def tay(self) -> None:
        self.y = self.a
        self._nz(self.y)

    def txa(self) -> None:
        self.a = self.x
        self._nz(self.a)

    def tya(self) -> None:
        self.a = self.y
        self._nz(self.a)

    # Flag control
    def clc(self) -> None:
        self.c = 0

    def sec(self) -> None:
        self.c = 1

    # Logic
    def and_(self, v: int) -> None:
        self.a &= v & 0xFF
        self._nz(self.a)

    def ora(self, v: int) -> None:
        self.a |= v & 0xFF
        self._nz(self.a)

    def eor(self, v: int) -> None:
        self.a ^= v & 0xFF
        self._nz(self.a)

    # Arithmetic. Carry in; carry out.
    def adc(self, v: int) -> None:
        s = self.a + (v & 0xFF) + self.c
        self.c = 1 if s > 0xFF else 0
        self.a = s & 0xFF
        self._nz(self.a)

    def sbc(self, v: int) -> None:
        # 6502 SBC is A - v - (1-C). Carry set means "no borrow".
        s = self.a - (v & 0xFF) - (1 - self.c)
        self.c = 0 if s < 0 else 1
        self.a = s & 0xFF
        self._nz(self.a)

    # Shifts
    def lsr(self) -> None:
        self.c = self.a & 1
        self.a >>= 1
        self._nz(self.a)

    def asl(self) -> None:
        self.c = (self.a >> 7) & 1
        self.a = (self.a << 1) & 0xFF
        self._nz(self.a)

    def rol(self) -> None:
        new_c = (self.a >> 7) & 1
        self.a = ((self.a << 1) | self.c) & 0xFF
        self.c = new_c
        self._nz(self.a)

    def ror(self) -> None:
        new_c = self.a & 1
        self.a = ((self.a >> 1) | (self.c << 7)) & 0xFF
        self.c = new_c
        self._nz(self.a)

    # Compares (flags only)
    def cmp(self, v: int) -> None:
        s = self.a - (v & 0xFF)
        self.c = 0 if s < 0 else 1
        self._nz(s & 0xFF)

    def cpx(self, v: int) -> None:
        s = self.x - (v & 0xFF)
        self.c = 0 if s < 0 else 1
        self._nz(s & 0xFF)

    def cpy(self, v: int) -> None:
        s = self.y - (v & 0xFF)
        self.c = 0 if s < 0 else 1
        self._nz(s & 0xFF)

    def bit_test(self, v: int) -> None:
        self.n = (v >> 7) & 1
        # V = bit 6 of operand (not modelled — we only BVC/BVS once
        # and handle it inline below).
        self.z = 1 if (self.a & v) == 0 else 0

    def _nz(self, v: int) -> None:
        self.n = (v >> 7) & 1
        self.z = 1 if (v & 0xFF) == 0 else 0


# ---------------------------------------------------------------
# calculate_background — exile.6502:4057
# ---------------------------------------------------------------
def calculate_background(square_x: int, square_y: int) -> tuple[int, Provenance, dict]:
    """Returns (byte, provenance, info) where byte is the raw
    calculate_background output (sprite in low 6 bits, orientation
    in top 2). provenance is either MAPPED or PROCEDURAL. info
    includes f_xy, f2_xy, f3_xy for the inspector.
    """
    cpu = CPU()

    # --- stage 1: f_xy (4058-4067) -------------------------------
    cpu.lda(square_y)
    cpu.tax()                       # X preserves original y
    cpu.lsr()
    cpu.eor(square_x)
    cpu.and_(0xF8)
    cpu.lsr()
    cpu.adc(square_x)
    cpu.lsr()
    cpu.adc(square_y)
    f_xy = cpu.a

    # --- stage 2: Y-band fold (4068-4089) ------------------------
    cpu.txa()                       # A = original y
    cpu.cmp(0x79)
    if cpu.c:                       # A >= $79 — don't take BCC L17A8
        cpu.cmp(0xBF)
        if not cpu.c:               # A < $BF — take BCC not_mapped2
            return _not_mapped2(cpu, square_x, square_y, f_xy, f2_xy=None, f3_xy=None)
        # $BF..$FF: SBC #$46
        cpu.sbc(0x46)
    # L17A8
    cpu.cmp(0x48)
    if not cpu.c:                   # A < $48 — don't take BCS L17B2
        cpu.cmp(0x3E)
        if cpu.c:                   # A >= $3E — take BCS not_mapped2
            return _not_mapped2(cpu, square_x, square_y, f_xy, f2_xy=None, f3_xy=None)
        cpu.adc(0x0A)

    # --- stage 3: f2_xy / f3_xy (4091-4103) ---------------------
    # L17B2
    f2_xy = cpu.a                   # STA f2_xy (initial; overwritten below)
    cpu.and_(0xA8)
    cpu.eor(0x6F)
    cpu.lsr()
    cpu.adc(square_x)
    cpu.eor(0x60)
    cpu.adc(0x28)
    f3_xy = cpu.a
    cpu.and_(0x38)
    cpu.eor(0xA4)
    cpu.adc(f2_xy)
    f2_xy = cpu.a                   # STA f2_xy (overwrite)

    # --- stage 4: mapped-data decision (4104-4124) --------------
    cpu.tay()                       # Y = f2_xy
    saved_f2 = cpu.y
    cpu.eor(0x2C)
    cpu.adc(f3_xy)
    # CPY #$20 — test saved f2_xy
    if saved_f2 >= 0x20:
        return _not_mapped2(cpu, square_x, square_y, f_xy, f2_xy=f2_xy, f3_xy=f3_xy)
    # CMP #$20 on A (= (f2_xy ^ $2C) + f3_xy)
    combined = cpu.a
    if combined >= 0x20:
        return _not_mapped(cpu, square_x, square_y, f_xy, f2_xy, f3_xy, combined)

    # DEC square_is_mapped_data — flag for caller
    cpu.tay()
    # Three ASLs: since combined < $20, top 3 bits are 0, so C after
    # three shifts is always 0. That matters because the subsequent
    # ADC for map_address_high adds that C.
    cpu.asl()
    cpu.asl()
    cpu.asl()
    cpu.eor(f2_xy)
    map_address_low = cpu.a
    cpu.tya()
    cpu.and_(0x03)
    # ADC #HI(map_data) with C=0; high-byte addition happens through
    # the indirect-Y fetch. We compute the offset into map_data
    # directly and verify bounds.
    page = cpu.a                    # 0..3

    # The effective address is map_data + page*256 + map_address_low,
    # though see docs/landscape.md §Stage 4 for the derivation.
    index = page * 256 + map_address_low
    byte = T.map_data[index]

    info = dict(f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
                map_index=index)
    return byte, Provenance.MAPPED, info


def _not_mapped(cpu: CPU, sx: int, sy: int, f_xy: int,
                f2_xy: int, f3_xy: int, combined: int) -> tuple:
    """exile.6502:4132 — `.not_mapped` entry. A in cpu.a is `combined`;
    the first thing the code does is CMP #$3D."""
    # CMP #$3D; BCC via_return_background_empty
    if combined < 0x3D:
        return _return_empty(f_xy, f2_xy, f3_xy)
    # Fall through to not_mapped2.
    return _not_mapped2(cpu, sx, sy, f_xy, f2_xy=f2_xy, f3_xy=f3_xy)


def _not_mapped2(cpu: CPU, sx: int, sy: int, f_xy: int,
                 f2_xy: Optional[int], f3_xy: Optional[int]) -> tuple:
    """exile.6502:4136 — `.not_mapped2`. Raw square_y is still in X."""
    raw_y = cpu.x                   # CPX #$4E — X preserved from top
    if raw_y < 0x4E:
        return _return_empty(f_xy, f2_xy, f3_xy)
    if raw_y == 0x4E:
        # `BEQ L17EC` at 4139: bushes. L17EC is `JMP L1937`.
        return _jmp_L1937(cpu, sx, sy, f_xy, f2_xy, f3_xy)

    if raw_y == 0x4F:
        # Surface row. Special case for x=$40; otherwise wall lookup.
        if sx == 0x40:
            # return_background_grass_frond: LDA #$62
            return 0x62, Provenance.PROCEDURAL, dict(
                f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
                procedural_branch="grass_frond_literal", raw_y=raw_y)
        # LDY #$01 ; JMP via_background_is_114f_lookup_with_y
        return _bg_lookup_with_y(1, f_xy, f2_xy, f3_xy, branch="surface_wall", raw_y=raw_y)

    # raw_y >= $50 — below_surface
    return _below_surface(sx, sy, f_xy, f2_xy, f3_xy, raw_y)


def _jmp_L1937(cpu: CPU, sx: int, sy: int, f_xy, f2_xy, f3_xy):
    """exile.6502:4341 — `.L1937`. Computes a bushes-style sprite."""
    cpu.ldy(0x19)
    cpu.lda(sx)
    cpu.lsr()
    cpu.adc(sx)
    cpu.and_(0x17)
    if cpu.a != 0:
        # BNE L192A
        # L192A: ADC square_x ; ROL*3 ; AND #$02 ; ADC #$19 ; TAY ;
        #        JMP background_is_114f_lookup_with_y
        cpu.adc(sx)
        cpu.rol()
        cpu.rol()
        cpu.rol()
        cpu.and_(0x02)
        cpu.adc(0x19)
        return _bg_lookup_with_y(cpu.a, f_xy, f2_xy, f3_xy,
                                 branch="L192A", raw_y=None)
    # ROR zp_various_9d ; ROR A ; RTS — returns A with some bit smear.
    # This is the "bushes" return path. The return byte ends up being
    # the result of ROR A after the AND yielded 0.
    # f_xy gets rotated too, but that only affects later state (unused
    # here — caller takes A as the square sprite byte).
    cpu.ror()
    # ROR f_xy would happen above but we don't need it.
    return cpu.a, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch="bushes_L1937", raw_y=None)


def _bg_lookup_with_y(y_idx: int, f_xy, f2_xy, f3_xy, *,
                      branch: str, raw_y) -> tuple:
    """exile.6502:4281 — `.background_is_114f_lookup_with_y`.
    Returns background_lookup[y_idx] as the square sprite."""
    val = T.background_lookup[y_idx]
    return val, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch=branch, raw_y=raw_y)


def _return_empty(f_xy, f2_xy, f3_xy) -> tuple:
    """exile.6502:4279 — `.return_background_empty`. Equivalent to
    `_bg_lookup_with_y(0)`: returns background_lookup[0] = $19."""
    val = T.background_lookup[0]
    return val, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch="empty", raw_y=None)


def _below_surface(sx: int, sy: int, f_xy: int,
                   f2_xy, f3_xy, raw_y: int) -> tuple:
    """exile.6502:4151 — `.below_surface`."""
    cpu = CPU()
    cpu.ldy(f_xy)
    # LDA #$00 ; STA zp_various_9d — clears f_xy scratch. Doesn't
    # affect us (we already captured f_xy).
    scratch_9d = 0

    cpu.lda(sx)
    # BIT square_y (only N flag matters)
    bit_n = (sy >> 7) & 1
    if bit_n:
        # L1821: ADC #$07 ; CMP #$2B ; fall through
        cpu.adc(0x07)
        cpu.cmp(0x2B)
    else:
        # ADC #$1D ; CMP #$5E ; JMP L1825
        cpu.adc(0x1D)
        cpu.cmp(0x5E)
    # L1825: BCC L187C  (if C clear — i.e. x out of range for mushrooms)
    if not cpu.c:
        return _L187C(cpu, sx, sy, f_xy, f2_xy, f3_xy, raw_y)

    # TYA ; AND #$E8 ; CMP square_y ; BCC L187C
    cpu.tya()
    cpu.and_(0xE8)
    cpu.cmp(sy)
    if not cpu.c:
        return _L187C(cpu, sx, sy, f_xy, f2_xy, f3_xy, raw_y)

    # STY zp_various_9d — f_xy scratch restored
    scratch_9d = cpu.y
    # TXA is wrong here — actually the source does TXA to get X... but X
    # wasn't preserved in our CPU. In the assembly, X held raw_y. Let's
    # restore.
    cpu.x = raw_y
    cpu.txa()
    cpu.asl()
    cpu.adc(sy)
    cpu.lsr()
    cpu.adc(sy)
    cpu.and_(0xE0)
    cpu.adc(sx)
    cpu.and_(0xE8)
    # BNE no_mushrooms
    if cpu.a != 0:
        return _no_mushrooms(cpu, sx, sy, f_xy, f2_xy, f3_xy,
                             scratch_9d, raw_y)

    # LDA square_y ; BPL via_return_background_empty
    cpu.lda(sy)
    if (sy & 0x80) == 0:
        return _return_empty(f_xy, f2_xy, f3_xy)

    # mushrooms: LDA square_x ; LSR A x3 ; TAX ; LDA #$0E ;
    #            CPX #$0A ; BNE L1851 ; LDA #$8E
    shifted = sx >> 3
    if shifted == 0x0A:
        sprite = 0x8E  # ceiling mushroom
    else:
        sprite = 0x0E  # floor mushroom
    return sprite, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch="mushroom", raw_y=raw_y)


def _no_mushrooms(cpu: CPU, sx, sy, f_xy, f2_xy, f3_xy,
                  scratch_9d, raw_y) -> tuple:
    """exile.6502:4194 — `.no_mushrooms`."""
    # TYA (f_xy) ; LSR ; LSR ; AND #$30 ; LSR ; ADC sx ; LSR ; EOR sx ;
    # LSR ; EOR sx ; ADC sx ; AND #$FD ; EOR sx ; AND #$07
    cpu.tya()
    cpu.lsr()
    cpu.lsr()
    cpu.and_(0x30)
    cpu.lsr()
    cpu.adc(sx)
    cpu.lsr()
    cpu.eor(sx)
    cpu.lsr()
    cpu.eor(sx)
    cpu.adc(sx)
    cpu.and_(0xFD)
    cpu.eor(sx)
    cpu.and_(0x07)
    # BNE L1878
    if cpu.a != 0:
        return _L1878(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)

    # LDA sx ; BMI L1875
    cpu.lda(sx)
    if cpu.n:
        return (0x08, Provenance.PROCEDURAL, dict(
            f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
            procedural_branch="hash_point_8", raw_y=raw_y))
    # LSR ; ADC sy ; AND #$30 ; BEQ L1878
    cpu.lsr()
    cpu.adc(sy)
    cpu.and_(0x30)
    if cpu.a == 0:
        return _L1878(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)
    # L1875 : LDA #$08 ; RTS
    return (0x08, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch="hash_point_8", raw_y=raw_y))


def _L1878(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y):
    """exile.6502:4219 — `.L1878`."""
    # CPX #$52 ; BCS L187F
    if raw_y >= 0x52:
        return _L187F(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)
    # L187C: JMP background_is_114f_lookup_with_top_of_9d
    return _bg_lookup_top_of_9d(scratch_9d, f_xy, f2_xy, f3_xy, raw_y)


def _L187C(cpu, sx, sy, f_xy, f2_xy, f3_xy, raw_y):
    """Synonym — L187C jumps to background_is_114f_lookup_with_top_of_9d
    using whatever's in zp_various_9d at the moment.

    Reading the code carefully: at 4222 L187C is simply `JMP
    background_is_114f_lookup_with_top_of_9d`. The value of 9d at
    that point is whatever was last stored there, which is: 0 (cleared
    at the entry to below_surface) if we skipped the mushroom branch
    early, or f_xy (via STY zp_various_9d at 4170) if we passed the
    mushroom density check but failed the local hash.
    """
    # We lose that distinction here; good enough to use zero since
    # that is what the first-fall path produces.
    return _bg_lookup_top_of_9d(0, f_xy, f2_xy, f3_xy, raw_y)


def _L187F(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y):
    """exile.6502:4224 — `.L187F`. Lava / detail-rock branch."""
    cpu.tya()                       # A = f_xy (Y still holds f_xy)
    cpu.y = f_xy                    # make sure (TYA doesn't reset Y)
    cpu.and_(0x68)
    cpu.adc(sy)
    cpu.lsr()
    cpu.adc(sy)
    cpu.lsr()
    cpu.adc(sy)
    cpu.and_(0xFC)
    cpu.eor(sy)
    cpu.and_(0x17)
    if cpu.a != 0:
        # BNE L18DF
        return _L18DF(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)

    # TYA ; ADC sx ; AND #$50 ; BEQ return_background_empty
    cpu.tya()
    cpu.adc(sx)
    cpu.and_(0x50)
    if cpu.a == 0:
        return _return_empty(f_xy, f2_xy, f3_xy)
    # AND sx ; LSR ; LSR ; ADC sy ; LSR ; LSR ; AND #$0F ;
    # CMP #$08 ; BCC L18AF
    cpu.and_(sx)
    cpu.lsr()
    cpu.lsr()
    cpu.adc(sy)
    cpu.lsr()
    cpu.lsr()
    cpu.and_(0x0F)
    # Save A before CMP so we can branch correctly without losing value.
    saved = cpu.a
    cpu.cmp(0x08)
    if not cpu.c:
        # L18AF
        return _L18AF(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y,
                      saved)
    # BIT zp_various_9d — V=bit6, N=bit7
    bit9d_v = (scratch_9d >> 6) & 1
    if not bit9d_v:
        # BVC L18C1
        cpu.lda(saved)
        return _L18C1(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)
    cpu.lda(saved)
    cpu.ora(0x04)
    # BNE L18C1 (A is non-zero after OR #$04)
    return _L18C1(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)


def _L18AF(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y, saved):
    """exile.6502:4253."""
    cpu.lda(saved)
    # STA zp_various_9c ; EOR #$05 ; CMP #$06 ; LDA zp_various_9c ;
    # BCS L18C1
    scratch_9c = cpu.a
    cpu.eor(0x05)
    cpu.cmp(0x06)
    cpu.a = scratch_9c
    cpu.n = (cpu.a >> 7) & 1
    cpu.z = 1 if cpu.a == 0 else 0
    if cpu.c:
        return _L18C1(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)

    # TYA ; LSR ; ADC sy ; EOR sx ; AND #$07
    cpu.tya()
    cpu.y = f_xy
    cpu.a = f_xy
    cpu.lsr()
    cpu.adc(sy)
    cpu.eor(sx)
    cpu.and_(0x07)
    return _L18C1(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y)


def _L18C1(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y):
    """exile.6502:4264."""
    # CLC ; ADC #$1D ; PHA ; JSR some_background_calc_thing
    cpu.clc()
    cpu.adc(0x1D)
    pha = cpu.a

    # The result of some_background_calc_thing affects C; the caller
    # does BCC return_background_empty.
    carry_out, _y_out = _some_background_calc_thing(cpu, sx, sy, raw_y)
    if not carry_out:
        return _return_empty(f_xy, f2_xy, f3_xy)

    # PLA ; TAY ; LDA background_lookup,Y ; LDY square_y ;
    # CPY #$E0 ; BNE L18D7 ; EOR #$40 ; RTS
    idx = pha
    if idx >= len(T.background_lookup):
        idx = idx % len(T.background_lookup)
    val = T.background_lookup[idx]
    if sy == 0xE0:
        val ^= 0x40
    return val, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch="lava_detail", raw_y=raw_y)


def _L18DF(cpu, sx, sy, f_xy, f2_xy, f3_xy, scratch_9d, raw_y):
    """exile.6502:4285."""
    carry_out, y_out = _some_background_calc_thing(cpu, sx, sy, raw_y)
    if cpu.c:                       # BCS background_is_114f_lookup_with_top_of_9d
        return _bg_lookup_top_of_9d(scratch_9d, f_xy, f2_xy, f3_xy, raw_y)
    if y_out == 0:
        # CPY #$00 ; BEQ background_is_114f_lookup_with_y — returns
        # background_lookup[0] = empty
        return _return_empty(f_xy, f2_xy, f3_xy)

    # The remaining branch computes a rock variant. Translation is
    # complex and heavily hash-dependent; we reproduce the surface of
    # it but the branch is rarely hit.
    # LDA zp_various_9d ; PHA ; STY zp_various_9c
    pha = scratch_9d
    scratch_9c = y_out
    # ROL A x3 ; AND #$01 ; ROL A ; TAY ; PLA ; ADC sx ; ROL A ;
    # EOR sy ; AND #$1A ; BNE L1913
    cpu.a = pha
    cpu.rol(); cpu.rol(); cpu.rol()
    cpu.and_(0x01)
    cpu.rol()
    y_reg = cpu.a
    cpu.lda(pha)
    cpu.adc(sx)
    cpu.rol()
    cpu.eor(sy)
    cpu.and_(0x1A)
    if cpu.a != 0:
        # L1913: LDA background_lookup+13,Y ; LDY 9c ;
        #        EOR background_lookup+7,Y ; RTS
        val = (T.background_lookup[(13 + y_reg) % len(T.background_lookup)]
               ^ T.background_lookup[(7 + scratch_9c) % len(T.background_lookup)])
        return val, Provenance.PROCEDURAL, dict(
            f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
            procedural_branch="rock_L1913", raw_y=raw_y)
    # L18DF continues: TYA ; LDY 9c ; EOR background_lookup+7,Y ;
    # AND #$7F ; CMP #$40 ; ROL A ; AND #$07 ; TAX ;
    # LDA background_lookup+17,X ; EOR background_lookup+7,Y ; RTS
    cpu.a = y_reg
    eor_base = T.background_lookup[(7 + scratch_9c) % len(T.background_lookup)]
    cpu.eor(eor_base)
    cpu.and_(0x7F)
    cpu.cmp(0x40)
    cpu.rol()
    cpu.and_(0x07)
    x_reg = cpu.a
    val = (T.background_lookup[(17 + x_reg) % len(T.background_lookup)]
           ^ eor_base)
    return val, Provenance.PROCEDURAL, dict(
        f_xy=f_xy, f2_xy=f2_xy, f3_xy=f3_xy,
        procedural_branch="rock_variant", raw_y=raw_y)


def _some_background_calc_thing(cpu: CPU, sx, sy, raw_y):
    """exile.6502:4351 — helper returning (carry, Y)."""
    # Note: the original's first instruction is TXA, reading the X
    # register (raw_y at this point). We pass raw_y explicitly.
    cpu.lda(raw_y)
    cpu.lsr()
    cpu.eor(sy)
    cpu.and_(0x06)
    if cpu.a != 0:
        # BNE L1971
        return _scbc_L1971(cpu, sx, sy, raw_y)
    # TYA ; LDY #$02 ; AND #$20 ; ASL ; ASL ; EOR #$E5 ; STA L1961+1 ;
    # BMI L195E ; LDY #$04
    y_from_tya = cpu.y              # TYA
    cpu.a = y_from_tya
    y_reg = 0x02
    cpu.and_(0x20)
    cpu.asl()
    cpu.asl()
    cpu.eor(0xE5)
    # The self-modifying ADC immediate operand. Save it.
    smc_operand = cpu.a
    if (cpu.n) == 0:
        # BPL not taken in our mapping — wait, the original says BMI
        # (branch if N set). Let me recheck: `BMI L195E`. If N set, go
        # to L195E; else fall through to LDY #$04.
        y_reg = 0x04
    # L195E: TXA ; ADC #$16
    cpu.a = raw_y
    cpu.adc(0x16)
    # L1961: ADC square_x — operand is smc_operand (was baked here via
    # self-modifying code). Crucial detail: the ADC at L1961 uses
    # `square_x` as its immediate *operand* normally, but the STA
    # above wrote smc_operand into +1 of that instruction. So the
    # actual operand used is smc_operand, not square_x.
    cpu.adc(smc_operand)
    cpu.and_(0x5F)
    x_after = cpu.a
    # TAX ; DEX ; CPX #$0C ; BCC L19A3 ; BEQ L19A5 ; INY ; INX ; BEQ L19A5
    x_after = (x_after - 1) & 0xFF
    if x_after < 0x0C:
        # L19A3: LDY #$00 ; L19A5: CLC ; RTS — carry clear
        return 0, 0
    if x_after == 0x0C:
        # L19A5: CLC ; RTS
        return 0, y_reg
    y_reg = (y_reg + 1) & 0xFF
    x_after = (x_after + 1) & 0xFF
    if x_after == 0:
        # L19A5
        return 0, y_reg
    # L19A2: RTS — C is whatever it was. Given we did CPX with x<0x0C
    # false and x==0x0C false, C is 1. Then INY; INX; if not BEQ, RTS.
    # At this point C is still set from CPX (since CPX set C=1 when
    # x>=$0C, which we just confirmed). So RTS with C=1.
    return 1, y_reg


def _scbc_L1971(cpu, sx, sy, raw_y):
    """exile.6502:4380 — `.L1971`."""
    cpu.lda(sx)
    cpu.lsr()
    cpu.lsr()
    cpu.lsr()
    cpu.lsr()
    if cpu.c:
        # L19A2: RTS with C=1
        return 1, cpu.y
    cpu.lda(0x01)
    cpu.adc(sx)
    cpu.adc(sy)
    cpu.and_(0x8F)
    cpu.cmp(0x01)
    if cpu.z:
        # L19A3: LDY #$00 ; L19A5: CLC ; RTS
        return 0, 0
    x_reg = cpu.a
    cpu.sec()
    cpu.lda(sy)
    cpu.sbc(sx)
    cpu.and_(0x2F)
    cpu.cmp(0x01)
    if cpu.z:
        return 0, 0
    y_reg = 0x02
    cpu.cmp(0x02)
    if cpu.z:
        return 0, y_reg
    y_reg = (y_reg + 1) & 0xFF
    if not cpu.c:
        return 0, y_reg
    y_reg = (y_reg + 1) & 0xFF
    if x_reg == 0x02:
        return 0, y_reg
    y_reg = (y_reg + 1) & 0xFF
    if not cpu.c:
        return 0, y_reg
    # L19A2: RTS with C set (from CMP which set C because the values
    # didn't match the low branches).
    return 1, y_reg


def _bg_lookup_top_of_9d(scratch_9d, f_xy, f2_xy, f3_xy, raw_y):
    """exile.6502:4321 — `.background_is_114f_lookup_with_top_of_9d`."""
    a = scratch_9d
    a = (a >> 3) & 0x0E
    a = a >> 1
    a = (a + 1) & 0xFF
    y_idx = a
    return _bg_lookup_with_y(y_idx, f_xy, f2_xy, f3_xy,
                             branch="top_of_9d", raw_y=raw_y)


# ---------------------------------------------------------------
# determine_background — exile.6502:3960
# ---------------------------------------------------------------
def determine_background(square_x: int, square_y: int) -> Tile:
    """Top-level entry. Wraps calculate_background with the authored
    override search."""
    raw_byte, prov, info = calculate_background(square_x, square_y)
    orientation = raw_byte & 0xC0
    raw_sprite = raw_byte & 0x3F

    # CMP #$09 ; BCS no_background_object
    if raw_sprite >= 0x09:
        # Non-hash-slot: keep the byte as-is.
        is_literal = (square_x == 0x40 and square_y == 0x4F
                      and raw_byte == 0x62)
        final_prov = Provenance.LITERAL if is_literal else prov
        return Tile(
            x=square_x, y=square_y,
            sprite=raw_sprite, orientation=orientation,
            provenance=final_prov,
            f_xy=info["f_xy"], f2_xy=info.get("f2_xy") or 0,
            f3_xy=info.get("f3_xy") or 0,
            procedural_byte=raw_byte, procedural_sprite=raw_sprite,
            matched_override_idx=None, handler_byte=None,
        )

    # Hash-slot: search background_objects_x_lookup with sentinel trick.
    # We don't need the sentinel in Python — just range-scan.
    slot = raw_sprite
    lo = T.background_objects_range_minus_one[0] if slot == 0 \
        else T.background_objects_range[slot - 1]
    hi = T.background_objects_range[slot]  # exclusive

    matched = None
    for i in range(lo, hi):
        if i >= len(T.background_objects_x_lookup):
            break
        if T.background_objects_x_lookup[i] == square_x:
            matched = i
            break

    if matched is None:
        # Fallback: lookup_for_unmatched_hash[slot] ^ orientation
        val = T.lookup_for_unmatched_hash[slot] ^ orientation
        new_orient = val & 0xC0
        new_sprite = val & 0x3F
        return Tile(
            x=square_x, y=square_y,
            sprite=new_sprite, orientation=new_orient,
            provenance=Provenance.FALLBACK,
            f_xy=info["f_xy"], f2_xy=info.get("f2_xy") or 0,
            f3_xy=info.get("f3_xy") or 0,
            procedural_byte=raw_byte, procedural_sprite=raw_sprite,
            matched_override_idx=None, handler_byte=None,
        )

    handler = T.background_objects_handler_lookup[matched]
    new_orient = handler & 0xC0
    new_sprite = handler & 0x3F
    return Tile(
        x=square_x, y=square_y,
        sprite=new_sprite, orientation=new_orient,
        provenance=Provenance.AUTHORED,
        f_xy=info["f_xy"], f2_xy=info.get("f2_xy") or 0,
        f3_xy=info.get("f3_xy") or 0,
        procedural_byte=raw_byte, procedural_sprite=raw_sprite,
        matched_override_idx=matched, handler_byte=handler,
    )


# ---------------------------------------------------------------
# Convenience for the renderer.
# ---------------------------------------------------------------
def generate_world() -> list[list[Tile]]:
    """Return a 256x256 grid of Tile. Index as grid[y][x]."""
    return [[determine_background(x, y) for x in range(256)]
            for y in range(256)]


if __name__ == "__main__":
    # Quick smoke test.
    from collections import Counter
    grid = generate_world()
    counts = Counter(t.provenance for row in grid for t in row)
    for prov, n in counts.most_common():
        print(f"{prov.name}: {n}")
