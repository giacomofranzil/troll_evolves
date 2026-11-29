# hsmpace

Space-time diagram and pacing analysis for a **Hot Strip Mill**. This repository is **TRoll Evolves**:
the `hsmpace` package is the first mill type of a shared physics core (offline tool and future Level 2
engine). Other mill types plug in later; the calculation core stays free of Excel, Plotly and Streamlit.

The tool draws the head and tail position of the pieces travelling along the line, checks that a
sufficient gap always remains between the tail of one piece and the head of the next, and determines
the minimum cadence at which pieces can enter the process.

![space-time diagram](docs/img/space-time-diagram.png)

## What it does

* **Space-time diagram**: position on the horizontal axis, like the plant layout, and time on the
  vertical axis increasing downwards. Every piece is a band between head and tail, so a collision
  reads as two bands touching rather than as four lines crossing.
* **Gap between pieces**, in metres and in seconds, with the critical point located by instant,
  position and section of the line. Every pair of pieces that coexists on the line is compared, not
  only the adjacent ones: with a reversing roughing mill the constraint often falls between piece N
  and N+2.
* **Minimum gap versus pacing curve**, from which the minimum feasible cadence and the margin being
  worked with are read directly.

  ![pacing curve](docs/img/pacing-curve.png)

* **Monte Carlo robustness**: probability of a violation once pass speeds, dead times and release
  instants have the dispersion they have in the plant.
* **Occupancy** as a Gantt chart of every device marked busy (stands, coilers, coilbox, descalers)
  and a full event log. Optional **utilities**: instantaneous water (m³/h) and electrical power (kW)
  on those busy intervals, with totals in m³ and kWh over the simulated sequence. Every consumer
  shows under its own name (see [Utilities](#utilities)). On the Occupancy
  Gantt a full bar is the machine working on that piece; slight transparency is the strip occupying
  the space (for example DC1 while coiling on DC2), so that mandrel cannot be booked but it does not
  consume as if coiling.
* **Peak simultaneous consumption versus pacing**: for each utility, the maximum over time of the
  summed rate of all its consumers, scanned from the minimum feasible pacing upwards. It is the
  number that sizes a pump station or a feeder.
* **Coilbox**, one per line, used or bypassed per product: when used, the piece shrinks to the axis,
  the original tail leaves first toward the finishing mill, and the gap while the box is busy is
  taken to the axis (or to the tail still on the roller tables, if that is closer).
* **Comparison against measured tracking**, to validate the model on real data.

## How to use it

### Web interface

```bash
pip install -e .
hsmpace app                      # opens http://127.0.0.1:8731
```

The same application runs in two ways, and the choice can be deferred:

* **locally** on the machine of whoever uses it, as a process serving `127.0.0.1`: no server, no
  network, no port to open towards the outside;
* **on an office server**, with `hsmpace app --address 0.0.0.0`, with colleagues opening a URL.

In the sidebar, **Product** starts on *Workbook sequence*, the `piece_products` cycle of the
Simulation sheet (empty = the first product). Choosing a product there runs every piece of the
sequence with it, without editing the workbook. `hsmpace run` always follows the workbook.

On the diagram, **Show the virtual head** keeps the unconstrained head after the coiler (the
zoom trigger), and **Material points** draws 2, 3, 5, … or 21 fixed coordinates along the strip,
with their speed changes through the stands, coilbox and coiler.

If Python cannot be installed on the machine, the package can be bundled into a single executable with
PyInstaller and the behaviour stays identical.

Without installing Python: on GitHub open **Actions → Windows app → Run workflow** on `main`, then
download the `hsmpace-windows` artifact from the completed run. Extract the whole ZIP to a local
folder (do not run inside the ZIP or move only the `.exe`), double-click `hsmpace.exe`, leave its
console window open, and browse to http://127.0.0.1:8731. The artifact includes the Python runtime,
Streamlit assets, and `WINDOWS-README.txt`; no installation or administrator access is required.
Close the console window to stop the app. The executable is not committed or code-signed.

### Command line

```bash
hsmpace template input.xlsx                  # empty template to fill in
hsmpace template example.xlsx --with-example # example already filled in
hsmpace run input.xlsx --scan --monte-carlo 2000 --excel results.xlsx
hsmpace to-json input.xlsx -o case.json      # contract for the Level 2 system
hsmpace run case.json --json report.json
hsmpace import dump.xml case.xlsx            # TRoll ProcessData XML → workbook
hsmpace run case.xlsx                        # simulate the edited workbook
```

A TRoll dump is mapped onto a workbook, not simulated (`hsmpace import`, or upload `.xml` in the app and download the `.xlsx`). Predicted head exit speed in m/s and predicted thickness/width become the pass schedule. SpeedHead/Tail and roll rpm are ignored. Cooling banks are omitted. Coilers are not in TRoll: add `coiler` rows with `x_m` in the workbook. If a coilbox is present, coiling speed defaults to the last rougher exit and uncoiling to F1 entry. Without a coilbox the F1 entry speed predicted by TRoll is written as `approach_v_mps` on the first finishing pass of each product, so the transfer bar is slowed to it before the bite. Products are a catalogue; set `piece_products` on the Simulation sheet. Then load the `.xlsx` to simulate.

`hsmpace run` returns 2 when the minimum gap drops below the threshold, so it can be used in checking
scripts.

## The model in two lines

**The head commands, the tail follows.** The user describes the speed changes of the extremity leading
in the current direction of travel; the speed of the other extremity follows from the mass flow balance
of the engaged stands:

```
v_trailing = v_leading / product of the lambdas        lambda = (h_in * w_in) / (h_out * w_out)
```

The discontinuities at engagement changes are physically correct: at **bite** the trailing extremity
stays continuous, because the body of the bar has mass and cannot change speed instantly, while the
leading one jumps by a factor lambda because it is gripped by the rolls; at **tail-out** the opposite
happens. With a schedule consistent with the mass flow balance, the jump at bite lands exactly on the
pass speed and produces no spurious ramps.

Motion is represented by **analytic segments** of uniform acceleration: trajectories are exact, the
chart has dozens of points instead of hundreds of thousands, and the instant at which the gap touches
the threshold is found by solving a quadratic equation rather than by sampling. A complete simulation
costs about 0.4 ms, which makes the pacing scan and the Monte Carlo essentially free. Details are in
[docs/algorithm-spec.md](docs/algorithm-spec.md).

Other conventions worth knowing:

* **Speed changes**: the distance written in a section is where the new speed must be **reached**, not
  where the ramp starts. The tool anticipates the ramp so that the piece is at speed exactly there, and
  reports the shortfall when there is not enough room. An event whose target position falls while a
  pass is engaged, or beyond a stand still to be engaged, is deferred to disengagement: a ramp cannot
  be planned across a pass because the bite resets the speed anyway. A distance that ends exactly on a
  stand is the speed at the bite of that stand and is not applied again afterwards. A deferred change
  that is never applied, because the coiler slowdown has started or a later change replaced it, is
  reported.
* **Speed at the bite**: a stand takes the piece at the entry speed of its pass, `v_exit / lambda`. A
  bar that arrives faster leaves the stand faster by the same factor, and a tandem multiplies the
  excess at every stand. `approach_v_mps` on a pass reached in the same direction from another stand
  (F1 after the last roughing pass) makes the tool ramp as late as possible so that the leading end
  has that speed exactly on the stand, per product. Empty means no command. A bite more than 10 %
  above the entry speed is reported, once per run of engaged stands; a slower one is ordinary
  threading and is not.
* **Accelerations**, in order of precedence: the one written next to a speed change applies to that
  ramp only; while the piece is gripped, the one of the stand rolling it; while it is free, the one of
  the section it is in, or the global `table_accel_mps2` default.
* **Reversals**: the `reversing_delay_s` and `reversing_clearance_m` on a row describe the reversal
  that **follows** that pass, so the schedule reads downwards as "finish this pass, back off, wait,
  then go the other way". The `approach_v_mps` instead stays on the row of the pass it approaches:
  after a reversal it is the speed the piece is sent back at, and empty means the pass entry speed.
  The clearance is the **stop position**, measured from the stand (increase it if the real constraint
  is the edger). It is master: the piece stops there. The model derives the tail-out speed
  `v* = sqrt(2 a_table C)` that lets the table finish the stop; if the pass is faster, the mill
  decelerates as late as possible at the stand acceleration while the tail is still gripped. `v*`
  is written on the `reverse_slowdown` and `tail_out` events, not back into `v_exit_mps`. Leaving
  the cell empty keeps the shortest stop after tail-out, at `v^2/(2a)`. If even starting from the
  bite is not enough, the tool reports the clearance actually achieved rather than faking an
  impossible braking.
* **Zoom rolling**: keeps the opposite convention on purpose, the one of the offline model TRoll, so its
  trigger is where the acceleration **starts**. It uses the **virtual head**, that is it ignores the
  fact that the head stops at the coiler: if it falls beyond the coiler the zoom starts after a few
  wraps. The trigger is the virtual travel past the stand, **the same for every assigned coiler**:
  TRoll does not treat the downcoilers, so the number is not recomputed as table plus wraps on that
  mandrel. Pinning and the tail slowdown use the assigned coiler; the zoom ramp does not.
  `zoom_pct` is signed: `+10` speeds up by ten per cent, `-20` slows down by twenty.
  Values of `-100` or below are rejected.
* **Arrival at the coiler**: the slowdown starts as late as possible so that the tail reaches the
  coiler at `coiler_v_final_mps`, using the acceleration on the coiler row, including while the
  finishing mill is still rolling. The constraint is on the tail; the command is on the leading
  extremity, scaled by the remaining elongation chain. If even that is not enough, the tool reports
  the speed the tail actually arrives at.
* **Several coilers**: up to three in-line downcoilers, each at its own `x`. `coiler_pattern` on the
  Simulation sheet is a repeating cycle of their ids, the same idea as `piece_products`
  (`DC1,DC2` alternates; `DC1,DC2,DC3` is a round robin). An empty pattern uses all the coilers in
  turn, in Layout order, and the app and `hsmpace run` say so in a short note. A pattern that is
  filled in is checked: with two or three coilers it must name at least two of them, and only
  coiler ids. A piece assigned to a downstream coiler does not stop
  at the one upstream. Do not put the coiler on the product row: the same product often alternates.
* **Coiler**: on gripping, the physical head is pinned and the length on the line decreases, while the
  virtual head carries on.
* **Origin of the axis**: at release the head sits at the furnace exit and the tail one slab length
  further upstream, so the first few tens of metres of tail at negative values represent the slab still
  being extracted.

## The input file

An `.xlsx` without macros, read only: results always go to a separate file. Units are fixed in the
template and there is no unit column to fill in: **positions and lengths in m, thicknesses and widths
in mm, speeds in m/s, times in s, accelerations in m/s2, water in m³/h, electrical power in kW**.

| Sheet | Content |
|---|---|
| `Info` | `schema_version`, mill name, notes |
| `Layout` | equipment with position, kind (`start`, `stand`, `coiler`, `coilbox`, `marker`), acceleration, tandem group, occupancy (`occupy`, `occupy_before_m`, `occupy_after_m`) |
| `Sections` | line sections with their own acceleration and up to 7 speed changes each, given as a distance from the section start plus a speed |
| `Products` | slab dimensions, and coilbox use (`YES` / `NO` / empty) plus threading, coiling, uncoiling speeds, `coilbox_thread_length_m` and `coilbox_delay_s` |
| `PassSchedule` | per pass: stand, direction, reduction, widths, speed, reversing delay and clearance, approach speed, tandem master, zoom |
| `Simulation` | pacing, number of pieces, product sequence, coiler cycle, minimum gap, roller table acceleration, final speed at the coiler, scan and Monte Carlo parameters |
| `Utilities` | optional recipes: `equipment_id`, `utility` (`water` \| `power`), `rate` (m³/h or kW), `when` (`occupy` \| `rolling`), and an optional `label` naming the consumer. Older workbooks without the sheet, or without the `label` column, still load |

The `kind` column decides what the model does with a row, and `group` is functional rather than
informative: stands sharing a group label form a tandem, and inside it the pass flagged as `master`
sets the mass flow while the other speeds are recomputed from it. Acceleration is only read on `stand`
rows, where it applies while the piece is gripped, on the `coiler` row, where it sets the final
slowdown, and on the `coilbox` row, where it sets the threading, coiling and uncoiling ramps. It is
ignored on `start` and `marker`. Empty `occupy` includes stands, coilers and the coilbox; markers
and start are omitted unless ticked. The `Guide` sheet inside the workbook explains all of this in
place.

Sections need not match the spacing between stands: a physical section can be split into sub-sections
at any notable point. An event that would fire while a pass is engaged is **deferred to
disengagement**, because while rolling it is the mill that commands, not the roller table; putting
`YES` in `during_pass` makes it apply anyway.

### Utilities

Each row of the `Utilities` sheet attaches one consumer to an item of equipment of the Layout. The
optional `label` is the name that consumer gets in the utilities output: the stacked rate charts and
their hover text, the per-consumer table, the list of draws and the Excel results.

| `equipment_id` | `utility` | `rate` | `when` | `label` | shown as |
|---|---|---|---|---|---|
| `DS1` | `water` | 432 | `occupy` | | Primary descaler (the Layout label) |
| `R1` | `water` | 180 | `rolling` | On-board descaler | On-board descaler |
| `R2` | `water` | 180 | `rolling` | On-board descaler | On-board descaler (same entry as the row above) |
| `R1` | `power` | 8000 | `rolling` | R1 main drive | R1 main drive |
| `R1` | `power` | 600 | `rolling` | Edger E1 drive | Edger E1 drive |

* An empty `label` keeps the Layout label of the equipment (or its id when that is empty too), so a
  workbook written before the column existed gives the same result.
* Rows of the same utility that end up with the **same name are one consumer**: their rates add
  while the condition of each row holds and their totals add, also when the rows sit on different
  equipment. The two on-board descalers above are one entry.
* Rows with **different names stay separate**, also on the same equipment: R1 carries three entries
  above, one of water and two of power.
* Names are compared exactly, after removing the spaces at both ends. Water and power never merge:
  the same name on both gives one entry for each.

![peak simultaneous consumption versus pacing](docs/img/utility-peak-curve.png)

The **peak simultaneous consumption versus pacing** sits below the utility charts on the Occupancy
tab, one panel per utility because the units differ. At every pacing the cached single-piece
simulations are shifted in time, the recipes are applied, and the maximum over time of the summed
rate is taken. The scan starts at the minimum feasible pacing found by the gap scan and ends at
`pacing_scan_max_s`, in `pacing_scan_steps` points; both can be changed next to the chart. It follows
the **Product** choice of the sidebar and, like every utility result, ignores a coiler that is only a
passage. The product and coiler cycles are repeated for as many pieces as steady production needs,
so the curve does not depend on the number of pieces of the sequence. `hsmpace run --scan` computes
the same study, and the Excel results carry it as a table on the `UtilityPeaks` sheet and as one
chart per utility on the `UtilityPeakCharts` sheet.

Every input error is reported with sheet, cell and reason:

```
Invalid input (2 problems):
  - Layout!C5: x_m: 'twenty five' is not a number
  - PassSchedule!B4: product P1 pass 3: invalid reduction (135.0 -> 200.0 mm)
```

## Comparison against measured tracking

The **Measurements** tab accepts a CSV in the format

```
piece_id,time_s,head_m,tail_m
A1234,0.00,0.0,-10.5
A1234,0.50,0.6,-9.9
```

with `tail_m` optional and positions referred to the same origin as the layout. The measurements are
overlaid on the simulation, with an adjustable time shift to align the starting instants.

## What the tool does not do

Explicit choices, not oversights:

* **no interlocks and no hold points**: the pieces follow their nominal profiles and the tool reports
  where the gap drops below the threshold, without stopping the piece behind as the plant logic would;
* roller slip neglected, infinite jerk, acceleration equal to deceleration;
* no speed constraint tied to a position window: that is expressed with sections and events;
* no thermal, roll force or spread model;
* furnace cadence out of scope, to be assessed separately. The coiler cycle (`coiler_pattern`) is
  in scope.

## Project structure

```
src/hsmpace/
  core/        calculation core in pure arithmetic, no external dependency
    kinematics.py   analytic segments, quadratic roots, difference of trajectories
    model.py        layout, sections, events, pass schedule, validation
    occupancy.py    busy intervals from [tail, head] vs station footprints
    utilities.py    water and power from occupancy, per named consumer (post-process)
    coilbox.py      commanded speeds of the box (state stays in the event loop)
    coiler.py       tail waypoints for coiler slowdown and reversing stop
    simulate.py     event-driven simulator
    analysis.py     gap, geometric extremities, mass balance
    studies.py      gap versus pacing curve, minimum pacing, Monte Carlo, utility peak versus pacing
    contract.py     JSON contract for input and output
    tracking.py     import of measured tracking
  plants/      mill-type adapters (HSM today)
  io/          Excel and TRoll XML adapters (not imported by core)
  io_excel/    compatibility shim → io.excel
  viz/         charts (plotly)
  app/         web interface (streamlit)
  cli.py       command line
```

The `core` package does not import openpyxl, plotly or streamlit, has no global state and is
deterministic: it is meant to be rewritten in C++ or C# for the Level 2 system following
[docs/algorithm-spec.md](docs/algorithm-spec.md). In the meantime a Level 2 system can already invoke
the executable passing a case as JSON.

## Development

```bash
pip install -e ".[dev]"
pytest
```

## Documents

* [docs/algorithm-spec.md](docs/algorithm-spec.md) - specification of the algorithm for the porting
* [docs/grill-review-hsm-pacing.md](docs/grill-review-hsm-pacing.md) - critical review of the project,
  open points and decisions taken
