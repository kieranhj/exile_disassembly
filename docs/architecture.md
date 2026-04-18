# Exile — Architecture Notes

Reading notes on the `exile.6502` disassembly. All line numbers are in
`exile.6502` unless otherwise stated. Labels are the disassembler's
best-guess names — informative but not authoritative. Treat this
document as a reader's map, not a spec.

## Scope and caveats

- `exile.6502` is a single ~13.7k-line 6502 source that assembles
  (with `SRAM=0`) to the BBC Model B binaries `B.MAIN` and
  `B.INTRO`, and (with `SRAM=1`) to the BBC Master / sideways-RAM
  binaries `S.RAM`, `S.ROM`, `S.INIT2`, `S.INIT`. The entry point in
  both configurations is the label `.intro` at line 13494, loaded at
  `$1200` (`load_address`).
- Two subsystems worth calling out are *not* in `exile.6502`: the
  loader (`EXILEL`, deposits save data at `$067E` before transferring
  control) and — on the enhanced BBC Master version — the digitised
  sample player (`EXILESR`, see `tools/samples.py`).
- Label names like `handle_sucker`, `process_events`,
  `this_object_flags_lefted` are human-assigned during reverse
  engineering and occasionally misleading. Where the name and the
  behaviour diverge, this document flags it.

## Subsystem inventory

| Subsystem | Purpose | Key entry points | Lines |
|---|---|---|---|
| Boot / init | Set up interrupts, clear RAM, copy save data from loader, kick the main loop. | `.intro`, `.intro2` | 13494–13650, 311–328 |
| Main loop | Per-frame driver: frame-bit derivation, object iteration, events, timers. | `.main_loop`, `.process_objects` | 4432–4462, 4487–5035 |
| Object handler dispatch | Compute a handler address from object type and jump to it via RTS-trick. | `.handle_current_object`, `.handle_background_object` | 4463–4486 |
| Object handlers | ~60 per-type behaviour routines (player, NPCs, projectiles, switches, doors, …). All packed into a single 16 KB window. | `.handlers_start` | 10143–end of handler block |
| Physics / collision | Gravity, wind, wall/floor collisions, support relationships, velocity integration. | `accelerate_object`, `set_object_velocities`, `wall_collision_*` ZP | called from `process_object`, 4910; ZP 18–1E |
| Sprite rendering | Erase-old / draw-new sprite plot, sprite flipping, screen strip plotting. | `.plot_object`, `.redraw_screen`, `.plot_background_strip_from_cache` | 1782, 8770, called 5024 |
| Screen scroll / viewport | Scroll the hardware screen to track the player, re-flow particle state. | `.scroll_screen`, `.particle_evolution`, `.process_screen_background_flash` | 5245, 5445, 5288 |
| Input | Poll 8 game keys in the IRQ; per-frame dispatch through a function table. | IRQ polling at 3191–3205; `.process_keys` | 281–309 |
| Sound | In-IRQ synthesiser: two-channel data walker, SN76489 programming, attenuation. | `.play_sound`, `.play_sound2`, `.process_sound`; IRQ at 3212–3323 | 3411, 3417, 3337 |
| Events / world tick | Water level, earthquake, maggot machine, waterfall noise. | `.process_events` | 6305 |
| Secondary-stack cleanup | Off-screen objects migrated off the 16-slot active list get re-evaluated here. | `.consider_objects_on_secondary_stack`, `copy_object_onto_secondary_stack` | 1654, 4920 |

## Memory model

Three memory regions dominate:

**Zero page (`$00`–`$DF`)** is declared symbolically at the top of
`exile.6502` (lines 35–250). It is organised into semantic blocks
rather than as a free-for-all scratchpad:

- `this_object_*` (roughly `$0E`–`$5E`): a **register file for the
  currently-executing object**. `process_object` copies 20-odd fields
  out of the `object_stack_*` arrays into zero page at the top of each
  iteration (lines 4494–4545), the handler mutates them in place, and
  the values are copied back at the bottom (lines 4965–5003). Many
  fields have `_old` twins — these hold the *previous frame's* value
  of the same field and drive the erase-then-redraw rendering path.
- `this_sprite_*` (`$4B`–`$68`): scratch for the sprite plotter
  itself. Loaded fresh each call to `plot_object` and not persisted
  between frames.
- `wall_collision_*` (`$18`–`$1E`), `acceleration_*` (`$40`, `$42`):
  physics scratch used while a handler is running.
- Game-global state (`$D1`–`$DF`): `object_held`, `player_angle`,
  `player_facing`, the four `timer_*` slots, scroll-direction flags.

**Object stack (16 slots × ~20 fields)**: a set of parallel arrays
(`object_stack_y`, `object_stack_x`, `object_stack_vel_y`, …,
`object_stack_type`, `object_stack_sprite`, `object_stack_data_pointer`,
`object_stack_supporting`, `object_stack_timer`, …). Slot 0 is
reserved for internal use; the player lives at the slot indicated by
`player_object_number` (typically but not always fixed). A slot is
"vacant" when its `y` is zero — this is the gate at line 4491 in
`process_objects`.

**Handler window**: every `handle_*` label lives inside a single
16 KB-aligned region starting at `.handlers_start` (line 10143). The
block of `IF ((handle_X-handlers_start) AND $c000)<>0:ERROR` asserts
at lines ~13673–13738 exists specifically to enforce that invariant,
because the dispatcher only stores a 14-bit offset into the handler
tables (see below).

## Boot path

```
.intro  (13494)       SEI; disable VIAs; zero $00..$DF; init a few ZP
                      slots (sucking_distance, player_angle); set stack
                      to $FF.
       (13520–13547)  Copy the save data the loader left at $067E down
                      into the object stacks, then copy the $1200-based
                      image from its load address into its run address
                      ($100-based).
       (13550–13555)  Push the startup fanfare to the SN76489.
  IF SRAM (13556– )   Sideways-RAM memory test and sprite-bank copy.
.intro2 (311)         CLI; zero the whole screen RAM; set CRTC horiz
                      displayed to `screen_width`; JMP main_loop.
```

The IRQ vector at `$0204` is populated statically at line 339
(`equw irq_routine`), so interrupts start firing as soon as `.intro2`
issues its CLI.

## The main loop — detail

`.main_loop` at **line 4432** is a tight unconditional loop — there is
no "game over" exit; death and restart are handled inside the object
handlers by rewriting state in place. The body, exactly, is:

### Step 1. Frame-bit derivation (4433–4446)

```
LSR whistle1_played        ; clear bit 7 flag set by the whistle NPC
INC loop_counter           ; monotonic frame counter
LDA loop_counter
LDY #$FF
LDX #$05
.L19C0
LSR A
BCC L19C4
INY
.L19C4
STY loop_counter_every_40,X   ; <- 6-entry table of "tick bits"
DEX
BPL L19C0
```

This walks the low 6 bits of `loop_counter` and, for each bit, writes
`$FF` into `loop_counter_every_40+i` iff that bit is set. The output
is a bank of six booleans that handlers poll to throttle work:
"evaluate me every 2 frames", "every 4", "every 8", …, "every 64".
This is the game's primary mechanism for spreading expensive
per-object work across multiple frames.

### Step 2. Background flash (4447)

`JSR process_screen_background_flash` (body at line 5288). Pokes the
Video ULA palette register `$FE21` if
`screen_background_flash_counter` (ZP `$2A`) is non-zero. Used for
hit-flashes and the earthquake effect.

### Step 3. Object pass (4448)

`JSR process_objects` (body at 4487). This is the heart of the frame.
For each of the 16 slots in `object_stack_*`:

1. **Skip vacant slots** (4491–4493). If `object_stack_y,X` is zero,
   fall through to `next_object` and continue.
2. **Load ZP register file** (4494–4545). Copy `y`, `flags`, `x`,
   `x_low`, `vel_y`, `vel_x`, `y_low`, `sprite`, `palette`, `type`,
   `data_pointer`, `target`, `tx`, `energy`, `ty`, `supporting`,
   `extra`, `timer` into the `this_object_*` fields. For the fields
   that have `_old` twins, duplicate into them at the same time —
   this is how "previous-frame state" is preserved for the renderer
   and for collision arbitration.
3. **Derive `flags_lefted`** (4501–4502). Shift `flags` left to
   expose the "facing left" bit for the plotter.
4. **Secondary rotator & data lookup** (4546– ; not shown above):
   compute `current_object_rotator*` from `current_object` (a
   cheap per-slot RNG seed) and read the handler's custom data byte
   out of `background_objects_data`.
5. **Wind and support** (4776–4821). Before the handler runs, the
   engine has already applied global wind and worked out what, if
   anything, this object is resting on.
6. **Call the handler** (4830, `JSR handle_current_object`).
   Handlers receive their type in A (offset by `$14`, see dispatch
   section) and their "supporting" target in Y. They are free to
   read and modify the entire `this_object_*` register file.
7. **Held-object check** (4832–4867). If this object is the one the
   player is carrying (`object_held == current_object`), enforce the
   "held" position constraint: if the object has drifted too far
   from the held position, call `drop_object`; otherwise apply the
   player's velocities to it.
8. **Energy / explode** (4868–4877). If `this_object_energy` reached
   zero, dispatch a second handler — the explosion handler — whose
   index is derived from bits 6–7 of the object's row in
   `object_handler_table_h`. Different object types explode
   differently (plasma, fireball, icer, …); this is the hook.
9. **Timers & invisibility** (4879–4908). Tick the object's own
   timers; maintain "invisible while dazed" logic; mark objects
   offscreen in `background_objects_data` when appropriate.
10. **Physics integration** (4910, `JSR accelerate_object`). Update
    `x`, `y`, `x_low`, `y_low` from the now-settled velocities.
11. **Removal / secondary stack** (4911–4935). If the object has
    been marked for removal (e.g. it went far off screen), copy it
    onto the secondary stack for later consideration and zero its
    entry in the primary stack.
12. **Flip flags and write-back** (4942–5003). Rebuild
    `this_object_flipping_flags` (which XORs old vs new so the
    plotter knows whether the sprite just flipped this frame), then
    copy the whole `this_object_*` block back into
    `object_stack_*,X`.
13. **If this object is the player** (5004–5019):
    - On SRAM builds only, check for a mid-frame player-object
      handover via `M14E1` (5006–5014).
    - `focus_on_player_maybe` → `refocus_on_player` → `redraw_screen`
      (the full-frame backing redraw) (5015–5017).
    - Clear `can_we_scroll_screen` so the per-frame scroll decision
      starts fresh (5018–5019).
14. **Plot the sprite** (5021, `JSR plot_object`).
15. **Player-only post-plot pass** (5022–5027). If this object *is*
    the player:
    - `plot_background_strip_from_cache` (paint the strip that the
      scroll just exposed).
    - `scroll_screen` (perform the hardware scroll if
      `can_we_scroll_screen` is set).
    - `particle_evolution` (advance particle systems — jetpack
      thrust, explosions, muzzle flashes).
    - `consider_objects_on_secondary_stack` (let off-screen objects
      earn their way back into the primary 16-slot list).
16. **Advance** (5029–5033). `INX`, compare against 16, loop.

The player being processed *in order of slot* (not first, not last)
and triggering a large post-handler pipeline is the single most
important architectural fact in the loop: it means the screen redraw
and scroll happen **while the other objects are still being iterated**
in the same frame. Objects after the player in the slot list get
plotted on the post-scroll screen; objects before it get plotted on
the pre-scroll screen and then scrolled *with* the background. There
are probably gameplay-visible consequences to this ordering.

### Step 4. World events (4449)

`JSR process_events` (body at 6305). Not per-object; this is the
per-frame world update — water level rise/fall, maggot-machine
spawn cadence, earthquake damage ticks, waterfall ambience.

### Step 5. Global timers (4450–4461)

Walk `red_mushroom_daze` and `blue_mushroom_daze`, decrementing each
if non-zero. Increment `explosion_timer` if non-zero — this is a
count-**up** timer that other code compares against, not a count-down.

### Step 6. Loop back (4462)

`JMP main_loop`. The loop never exits.

### What's *not* in the main loop

- No explicit VSync wait. Frame pacing is implicit: the loop is
  long enough, and the screen redraw inside `process_objects` is
  slow enough, that the raster naturally catches up between frames.
  Tearing is managed by the ordering choice in step 3 above, not by
  buffer flips.
- No sound tick. Sound advancement happens entirely inside the IRQ
  handler (see next section).
- No input tick. `process_keys` (line 281) exists but the main loop
  does not call it — it's invoked from object handlers (notably the
  player handler) at the point where they *want* to respond to input.

## IRQ handler — line 3146, `.irq_routine`

The IRQ routine is dense; a simplified call graph:

```
irq_routine (3146)
├── check system VIA IFR bit 7 (3153) — bail if not us
├── if VIA bit 6 set (3161): do a short palette flash (the cyan/blue
│     band used to mark the water-surface split) and RTI
├── push the palette register changes the main loop asked for
│     (3181–3185, via push_palette_register_data)
├── scan one keyboard row per IRQ, round-robin through 8 keys
│     (3191–3205). When all 8 are done, set `keys_processed`; the
│     main loop polls this flag.
├── if game_paused, RTI now (3206–3207)
├── increment_game_time_X (3208) — play-time clock
└── per-sound-channel loop (3214–3323):
    ├── process_sound (3216) — read the next byte of channel data
    ├── advance to the "second half" of the channel's packed data
    │     (INX ×4) and process_sound again — this is how pitch and
    │     volume envelopes share one walker
    ├── SN76489 frequency encoding (3243–3304): the comments in the
    │     source document the 8-bit → 10-bit piecewise scale, worth
    │     reading directly
    └── distance attenuation (3307–3322) via
          `sound_channel_distances`
```

The IRQ does not share working state with the main loop via zero page
(`used_in_sound` at `$23` is the only overlap, and it's scratch). It
communicates through `palette_register_data_updated`,
`keys_pressed` / `keys_processed`, `game_paused`, and the sound
command queue (`play_sound` writes data that the IRQ consumes).

## Object handler dispatch — line 4468, `.handle_current_object`

The dispatcher is a piece of "RTS trick" code:

```
.handle_current_object          ; A = type + $14, Y = supporting
    TAX
    LDA object_handler_table_h,X ; 6-bit high byte of offset + flags
    PHA
    LDA object_handler_table,X  ; low byte of offset
    CLC
    ADC #LO(handlers_start-1)   ; -1 because RTS increments
    TAX
    PLA
    AND #$3F                    ; drop the top 2 flag bits
    ADC #HI(handlers_start-1)
    PHA                         ; push real high-1
    TXA
    PHA                         ; push real low-1
    LDX this_object_data
    TXA
    CPY #$00
    RTS                         ; "return" to the handler
```

Two parallel tables define the jump target:

- `object_handler_table` (568): low byte of
  `handler_address - handlers_start`.
- `object_handler_table_h` (691): high byte. Only the low 6 bits are
  used for the address — the top 2 bits (`%CC......`) encode the
  **explosion class** for that object type, which the "energy hit
  zero" branch at line 4871 shifts out, adds `$10` to, and uses as a
  *second* index into the same table to look up the explosion
  handler. This is why the address half is capped at 6 bits: the
  table does double duty.

The handler is entered with:

- `A` = `this_object_data` (the handler's per-object data byte,
  fetched from `background_objects_data`).
- `X` = same as `A`.
- `Y` = `this_object_supporting` (slot of the object this one is
  resting on, or 0).
- `CPY #$00` has just been executed, so Z reflects "am I resting on
  anything". Handlers exploit this.
- Zero page `this_object_*` fully populated.

## Reader's guide — suggested next reads

- `handle_player_object` (find it via `object_handler_table` entry
  for type 20 at line 590) — the only handler that calls
  `process_keys` and therefore the only source of player agency in
  the loop.
- `plot_object` at 1782 — sprite plot, including the erase pass that
  consumes `this_object_*_old`.
- `accelerate_object` — the physics integrator that turns
  `acceleration_*` + `this_object_vel_*` into a new position.
- The `wall_collision_*` ZP block at `$18`–`$1E` — inputs and outputs
  of the tilemap/wall collision routine; names are suggestive but
  the actual geometry semantics reward being read carefully.

## Open questions

- The per-channel sound data format: `sound_data_big_lookup_table`
  is walked by `process_sound` with a state machine whose meaning is
  still partly conjecture (the `BPL L13CC` / "bit 7 set" branch in
  particular).
- `consider_objects_on_secondary_stack` at 1654 handles migration of
  off-screen objects back onto the primary stack, but the heuristic
  for selection — and the size of the secondary stack — aren't
  called out here yet.
- The "two bits but only one checked" anomaly that `disk_conv.py`
  handles in the DFS catalogue (lines 207, 213 of that script)
  suggests there may be analogous unexplored flag bits in the
  `object_handler_table_h` top two bits beyond the explosion-class
  reading.
