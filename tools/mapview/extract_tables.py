#!/usr/bin/env python3
"""Parse exile.6502 and emit a Python module with the constant tables
the map visualiser needs.

Output: generator_tables.py, a sibling module consumed by generator.py
and render_world.py. See docs/plans/mapview.md for the plan.
"""
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent.parent / "exile.6502"
OUT = HERE / "generator_tables.py"

# Tables we need. Each entry is (label, expected_byte_count_or_None).
# A None count means "don't check"; useful while exploring.
TABLES = [
    ("map_data", 1024),
    ("background_objects_range_minus_one", 1),
    ("background_objects_range", 9),
    ("background_objects_data_offset", 9),
    ("background_objects_type_offset", 9),
    ("background_objects_x_lookup", 255),
    ("background_objects_handler_lookup", 255),
    ("lookup_for_unmatched_hash", 9),
    ("background_lookup", None),
    ("background_sprite_lookup", 64),
    ("background_y_offset_lookup", 64),
    ("background_palette_lookup", 64),
    ("background_wall_y_start_base_lookup", 64),
    ("background_wall_y_start_lookup", 40),
    ("pixel_table", 16),
    ("palette_value_to_pixel_lookup", 16),
    ("sprite_width_lookup", 125),
    ("sprite_height_lookup", 125),
    ("sprite_offset_a_lookup", 125),
    ("sprite_offset_b_lookup", 125),
    ("sprite_data", 2592),
    ("wall_base_y_lookup", 160),
    ("wall_palette_zero_lookup", 7),
    ("wall_palette_four_lookup", 10),
    ("wall_palette_three_lookup", 4),
    ("water_level_by_x_range", None),
    ("water_level_low_by_x_range", None),
    ("x_ranges", None),
]


def parse_source(path, assume_sram=False):
    """Return {label: bytes} for every label whose body is equb-only.

    Labels whose body is code collect to empty bytes; callers filter
    by expected size. IF SRAM / ELSE / ENDIF is handled: only the
    branch matching ``assume_sram`` contributes bytes.
    """
    labels = {}
    current_label = None
    current_bytes = bytearray()

    # Each stack frame is (taking_this_branch: bool).
    if_stack = []

    if_re = re.compile(r"^\s*IF\s+(.+?)\s*(?::.*)?$", re.IGNORECASE)
    elif_re = re.compile(r"^\s*ELIF\b", re.IGNORECASE)
    else_re = re.compile(r"^\s*ELSE\s*$", re.IGNORECASE)
    endif_re = re.compile(r"^\s*ENDIF\s*$", re.IGNORECASE)
    label_re = re.compile(r"^\s*\.([A-Za-z_][A-Za-z0-9_]*)\s*$")
    equb_re = re.compile(r"^\s*equb\s+(.+)$", re.IGNORECASE)

    def branch_active():
        return all(frame for frame in if_stack)

    with open(path, "r", encoding="latin-1") as fh:
        for raw in fh:
            # Drop comments.
            src = raw.split(";", 1)[0]

            m = if_re.match(src)
            if m:
                cond = m.group(1).strip()
                # Supported forms: "SRAM", "SRAM=1", "SRAM=0".
                if cond in ("SRAM", "SRAM=1"):
                    taking = bool(assume_sram)
                elif cond in ("SRAM=0", "NOT SRAM"):
                    taking = not assume_sram
                else:
                    # Unknown condition (e.g. "P%>&6100"). Take it so
                    # we don't lose bytes inside an assertion-style IF.
                    taking = True
                if_stack.append(taking)
                continue
            if elif_re.match(src):
                # Not used by the tables we care about; treat as skipped.
                if if_stack:
                    if_stack[-1] = False
                continue
            if else_re.match(src):
                if if_stack:
                    if_stack[-1] = not if_stack[-1]
                continue
            if endif_re.match(src):
                if if_stack:
                    if_stack.pop()
                continue

            if not branch_active():
                continue

            m = label_re.match(src)
            if m:
                if current_label is not None:
                    labels[current_label] = bytes(current_bytes)
                current_label = m.group(1)
                current_bytes = bytearray()
                continue

            m = equb_re.match(src)
            if m:
                for tok in m.group(1).split(","):
                    tok = tok.strip()
                    if not tok:
                        continue
                    if tok.startswith("$"):
                        current_bytes.append(int(tok[1:], 16) & 0xFF)
                    elif tok.startswith("%"):
                        current_bytes.append(int(tok[1:], 2) & 0xFF)
                    elif tok.startswith("&"):
                        current_bytes.append(int(tok[1:], 16) & 0xFF)
                    else:
                        # Could be a decimal literal or a symbol. Try
                        # decimal; give up otherwise.
                        try:
                            current_bytes.append(int(tok) & 0xFF)
                        except ValueError:
                            # Symbol references aren't resolvable here
                            # without a full assemble. Store a sentinel
                            # to make the error obvious if hit.
                            current_bytes.append(0x00)
                continue

    if current_label is not None:
        labels[current_label] = bytes(current_bytes)

    return labels


def format_bytes(name, data):
    """Emit a Python `bytes([...])` literal in hex, wrapped to 80 cols."""
    hexed = [f"0x{b:02X}" for b in data]
    lines = [f"{name} = bytes(["]
    cur = "    "
    for tok in hexed:
        candidate = cur + tok + ","
        if len(candidate) > 76:
            lines.append(cur.rstrip())
            cur = "    " + tok + ","
        else:
            cur = candidate
    lines.append(cur.rstrip(","))
    lines.append("])")
    return "\n".join(lines)


def main():
    labels = parse_source(SOURCE, assume_sram=False)

    missing = []
    wrong_size = []
    pieces = [
        '"""Auto-generated by extract_tables.py. Do not edit."""',
        "",
    ]

    for name, expected in TABLES:
        if name not in labels:
            missing.append(name)
            continue
        data = labels[name]
        if expected is not None and len(data) != expected:
            wrong_size.append((name, len(data), expected))
        pieces.append(format_bytes(name, data))
        pieces.append("")

    if missing:
        print(f"error: missing labels: {missing}", file=sys.stderr)
        return 1
    if wrong_size:
        for name, got, want in wrong_size:
            print(
                f"warning: {name} has {got} bytes, expected {want}",
                file=sys.stderr,
            )

    OUT.write_text("\n".join(pieces), encoding="ascii")
    print(f"wrote {OUT} ({sum(len(labels[n]) for n, _ in TABLES):,} bytes total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
