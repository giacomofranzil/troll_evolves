# Algorithm specification

Implementation independent description of the calculation core, sufficient to rewrite it in C++ or C#
for the Level 2 system. The Python code under `src/hsmpace/core/` is the reference implementation and
uses standard arithmetic only: no numerical library, no global state, no dependency on Excel or Plotly.

Units: metres, seconds, m/s and m/s2 for motion; millimetres for thicknesses and widths.

The JSON contract (`contract_version` `"1"`) carries `mill_type`. When the field is absent the
value is `hsm`. This specification describes the Hot Strip Mill adapter; other mill types add
layout kinds and validation without changing the head/tail kinematics.

## 1. Representation of motion

Each extremity of a piece is described by a contiguous sequence of uniformly accelerated segments:

```
Segment { t0, t1, x0, v0, a }
x(t) = x0 + v0*(t - t0) + 0.5*a*(t - t0)^2
v(t) = v0 + a*(t - t0)
```

Position is continuous between consecutive segments; velocity may be discontinuous, which is
physically correct at bites and tail-outs. There is no integration step: trajectories are exact.

Crossing of a position: solve `0.5*a*tau^2 + v0*tau + (x0 - X) = 0` and discard the roots outside
`[t0, t1]` and those whose velocity sign differs from the one required. With `a = 0` the root is
`tau = (X - x0)/v0`, and with `v0 = 0` there is no crossing.

## 2. State of a piece

```
t            current time
x_head       position of the material head, always >= x_tail
x_tail       position of the material tail
direction    +1 forward, -1 backward
v_lead       magnitude of the speed of the extremity leading in the current direction
lam          product of the lambdas of the engaged passes, initially 1
engaged      list of engaged passes, each with the position of its stand
next_pass    index of the next pass to engage
target       target speed of the leading extremity
zoom_factor  cumulated zoom rolling multiplier, initially 1
ramp_accel   acceleration of the ramp under way, when the event declares its own
stand_accel  acceleration of the stand that bit last
armed        identifier of the event whose ramp is under way, if any
deferred     section event postponed to disengagement, if any
reversing    true while heading for the reversal stop
coiler_brake true once the final slowdown towards the coiler has started
```

Leading and trailing extremity:

```
direction = +1  ->  leading = head,  trailing = tail
direction = -1  ->  leading = tail,  trailing = head
```

Signed velocities and accelerations:

```
v_leading    = direction * v_lead
v_trailing   = direction * v_lead / lam
a_leading    = direction * a_lead
a_trailing   = direction * a_lead / lam
```

where `a_lead` is `+accel` when `target > v_lead`, `-accel` when `target < v_lead`, and 0 otherwise,
and `target` is `nominal_target * zoom_factor`.

The acceleration in force follows one precedence, evaluated at every iteration:

```
accel = ramp_accel            if a ramp declaring its own acceleration is under way
      = stand_accel           else, while at least one pass is engaged
      = section acceleration  else, from the section holding the leading extremity
      = table_accel           else, the global default from the settings
```

Acceleration is therefore read from the layout on stand rows, where it governs the piece while it
is gripped; on the coiler row, where it governs the final slowdown (as `ramp_accel = a_c * lam`,
including while the mill is still rolling); and on the coilbox row, where it governs the threading,
coiling and uncoiling ramps (`ramp_accel = coilbox.accel`). It is ignored on start and marker rows.

The `lambda` of a pass is `(h_in * w_in) / (h_out * w_out)`. Length grows by itself, because the
extremity downstream of every engaged stand is faster than the upstream one; it must not be imposed.

## 3. Initialisation

* `t = t_release`, `direction = +1`, `v_lead = 0`, `lam = 1`, `zoom_factor = 1`
* Tunnel furnace (default): `x_head = x_start`, `x_tail = x_start - slab_length`. The start
  row is the furnace exit.
* Walking beam: `x_head = x_start + slab_length / 2`, `x_tail = x_start - slab_length / 2`.
  The start row is the furnace centre (slab midpoint at rest there).
* `nominal_target` = approach speed of the first pass, that is the `approach_v` field when present,
  otherwise `v_exit / lambda` of the first pass
* `stand_accel` is seeded from the starting equipment and overwritten at the first bite. Until then
  nothing is engaged, so free motion uses the section acceleration or `table_accel`. The start row
  acceleration itself is ignored.

## 4. Event loop

At every iteration the acceleration is constant, so all crossings are solved in closed form. The
candidates are computed, the nearest in time is taken, the two segments up to that instant are emitted
and the event is applied.

Candidates:

1. **end of ramp**: `t + (target - v_lead) / a_lead`, when `a_lead != 0`
2. **bite** of the next pass: crossing of the stand position by the leading extremity, in the direction
   of the pass. Only when the direction of the pass matches the current one, no reversal is in
   progress, and the stand is **still ahead**: `direction * (x_stand - x_leading) > tolerance`.
   Without that last condition, right after a bite the leading extremity sits exactly on the stand and
   a second pass on the same stand would bite at the very same instant. One exception: when the
   leading extremity is within `tolerance` of the stand and no engaged pass is on that stand, the bite
   is immediate. That is what a ramp ending on the stand leaves behind.
3. **tail-out** of every engaged pass: crossing of the stand position by the trailing extremity
4. **arming of a speed event**, see below
5. **speed event**: crossing of the trigger position by the leading extremity, in the direction
   declared by the event. An event does not re-arm at the same instant at which it fired; section
   events are ignored while a reversal is in progress. A section event whose position is within
   `tolerance` (1e-6 m) of the stand of the next pass is not a candidate of its own: it is settled at
   that bite, see below.
6. **braking point** of a reversal, see below
7. **braking point** of the final slowdown towards the coiler, see below
8. **end of run**: crossing of the coiler position by the trailing extremity, only once no pass is
   left and no stand is engaged
9. **coilbox**, when a `coilbox` row is present: head arrival at the axis; virtual-head travel equal
   to `coilbox_thread_length_m` (switch from threading to coiling speed); tail arrival (store, then
   hold `coilbox_delay_s`); payout of the stored length (tail leaves the axis)

If no candidate exists the simulation is ill posed: when passes are left, the next one is not
reachable in the direction given; otherwise a speed command is missing at the end of the route. Either
way it terminates with an explicit error, never with an infinite loop.

### Applying the events

**End of ramp**: `v_lead = target`. If braking towards a reversal and the target was zero, the piece is
at rest: the wait for the `reversing_delay` of the next pass begins.

**Bite** of pass `p`:

```
lam     = lam * lambda(p)
v_lead  = v_lead * lambda(p)      // the trailing extremity stays continuous
engaged = engaged + p
nominal_target = v_exit(p)
accel   = acceleration of the stand
```

Before those assignments, with `v_arrival` the lead speed just before the bite:

* **Speed commands that end on the stand.** If the pass has an approach command (see *Approach speed*
  below) and `|v_arrival - approach_v|` exceeds the reach tolerance `max(0.02 * max(v, 1), 0.05)` m/s,
  a warning is emitted: "not applied" when a pass was still engaged, "not enough distance" otherwise.
  Every section event within `tolerance` of the stand, in the current direction, is consumed here: if
  it was never armed while a pass was engaged and it is not valid while rolling, it is deferred as
  usual; otherwise it is checked against the same reach tolerance and reported as a `speed_change`
  event. A consumed event is not a crossing candidate again until the next reversal, so it is never
  applied a second time at disengagement.
* **Bite check.** The entry speed of the pass is `v_exit / lambda`, times `zoom_factor` when that is
  above 1. If `v_arrival` exceeds it by more than `BITE_SPEED_TOLERANCE = 0.10` a warning is emitted,
  once per run of engaged stands: the flag is set at the first offending bite and cleared when the
  last engaged pass tails out. Only an arrival that is too fast is reported. A slower one is ordinary
  threading: the stand accelerates the piece to the pass speed after the bite. The check does not
  change the motion.

If the pass defines a zoom, a relative speed event is registered with trigger at
`x_stand + zoom_trigger`, forward direction, valid while rolling as well. That offset is
**independent of which coiler takes the strip**. TRoll does not treat the downcoilers, so the same
virtual travel is used for every assigned mandrel: it is not recomputed as table plus wraps. Pinning
and the tail slowdown use that mandrel; the zoom trigger does not. `zoom_pct` is a relative change
of the commanded speed:

```
zoom_factor = zoom_factor * (1 + zoom_pct / 100)
```

so `+10` speeds up by ten per cent and `-20` slows down by twenty. Values of `-100` or below are
rejected at validation.

**Tail-out** of pass `p`:

```
lam = lam / lambda(p)             // the leading extremity stays continuous
engaged = engaged - p
```

If nothing is left engaged: the deferred event, if any, is applied; then, when the next pass has the
opposite direction, the reversal begins with `zoom_factor = 1`, the acceleration of the stand just
released, and stop point

```
x_stop = x_stand + direction * reversing_clearance
```

where `reversing_clearance` and `reversing_delay` belong to the pass **just completed**, because they
describe the reversal that follows it. At tail-out the trailing extremity sits exactly on the stand, so
the clearance is measured from there. The approach speed used after the wait belongs instead to the
pass being approached.

**Reversing clearance is the stop position.** Empty means stop as soon as possible after tail-out, at
`v^2/(2a)` of the table. When a distance `C` is written, the required lead speed at tail-out is

```
v* = sqrt(2 * a_table * C)
```

with `a_table` the acceleration of the section that contains the stop. `v*` is reported on the
`reverse_slowdown` and `tail_out` events; it is not written back into the pass speed. If the current
pass speed already sits at or below `v*`, the mill does not slow and the table brakes after tail-out
so as to stop exactly at `C`. If it is higher, the mill decelerates as late as possible at the stand
acceleration while the tail is still gripped (`a_trail = a_stand / lambda`), so that `v_lead = v*` at
tail-out; the table then uses the whole of `C` from `v*` down to rest. If even starting from the bite
is not enough, braking is applied at the available accelerations and the overrun is reported.

**Targeted braking.** While braking has not started yet, at every iteration the braking distance
`d = v^2 / (2a)` is computed together with the point at which braking must begin,
`x_brake = x_stop - direction * d`. If the trailing extremity has not reached it yet a crossing
candidate is added; if it has already passed it, braking starts immediately.

After tail-out the body is rigid, `lam = 1`, so both extremities translate together and the braking
distance is the same for either of them.

**Speed event**: if stands are engaged and the event is not marked valid while rolling, it is set aside
as deferred, the last one arriving replacing the previous. Otherwise, a relative event multiplies
`zoom_factor` by `(1 + rel_pct/100)` and an absolute one assigns `nominal_target` and resets
`zoom_factor` to 1.

A section event that is never applied is reported with a warning, in three cases: a deferred event
replaced by a later one; a deferred event still pending at the last tail-out once the coiler slowdown
has started; an event crossed after the coiler slowdown has started.

### Coilbox

At most one `coilbox` in the layout, mandrel-less: the axis is the station. Use of the box is
per product: `use_coilbox` true or empty sends the bar through it, false bypasses it (the station
is then only a point on the line). Speeds live on the
product (`coilbox_v_thread`, `coilbox_v_coil`, `coilbox_v_uncoil`, `coilbox_thread_length`,
`coilbox_delay`) and are ignored on bypass. Empty thread length switches to coiling as soon as the head is in; empty delay
starts uncoiling as soon as the tail is in.

While the head is in and the tail has not yet arrived, the physical head is pinned at the axis and
a virtual head continues past it (that travel is `coilbox_thread_length`). Finishing-mill bites
downstream of the box are blocked until uncoiling. If the rougher still holds the tail, the mill
remains master and a warning is emitted: overlap with the box is not a standard cycle.

At tail-in the piece is a point on the axis. After the hold, the original tail leaves first toward
the finishing mill (LIFO): the downstream extremity travels from the axis at uncoil speed, the
upstream extremity stays until the stored length has been paid out. Stored length is in metres of
transfer bar; it is paid out at mill *entry* speed (`v_lead / lambda`), so a finishing bite during
uncoiling does not empty the box too early. Uncoil speed is overwritten by
any section event further downstream and then by the F1 bite.

### Anticipated ramps

The distance written for a speed event is the position where the target must be **reached**, not where
the ramp begins. Only the nearest event ahead in the current direction is armed, and it is armed at the
instant when the distance still to run equals the distance the ramp needs:

```
remaining(t) = direction * (x_trigger - x_leading(t))
required(t)  = |v_target^2 - v_leading(t)^2| / (2 * a_ramp)
```

Both sides are quadratic in time, so the arming instant is a root of a quadratic and is exact. With
`sigma = +1` when decelerating and `-1` when accelerating, and writing `w0` for the current speed and
`alpha` for the acceleration currently in force,

```
c0 = remaining(0) - sigma * (w0^2 - v_target^2) / (2 * a_ramp)
c1 = -w0 * (1 + sigma * alpha / a_ramp)
c2 = -(alpha / 2) * (1 + sigma * alpha / a_ramp)
```

and the arming time is the smallest non negative root of `c0 + c1 t + c2 t^2 = 0`. A non positive `c0`
means the point has already gone by and the ramp must start at once.

An event is **not** armed, and falls back to the plain behaviour at its trigger, when its target
position falls inside a rolling zone: either a pass is engaged and will still be engaged there, or a
stand still to be engaged lies between the leading extremity and the target position, more than
`tolerance` before it. A target position on the stand itself is the speed at the bite and is armed. A
ramp cannot be planned across a pass, because the bite reassigns the speed anyway. When only the anticipation reaches
back into the rolling zone while the target position is already in free running, the ramp does start
during the pass and the fact is reported.

Zoom rolling is deliberately excluded from this rule: its trigger is the point where the acceleration
starts, following the convention of the offline model TRoll.

### Approach speed

`approach_v` of a pass is the speed of the leading extremity when it reaches the stand.

* First pass, and a pass that follows a reversal: `nominal_target` is assigned `approach_v` at release
  or at the end of the reversal wait, `v_exit / lambda` when the field is empty. No ramp is planned.
* A pass that follows another pass in the same direction (F1 after the last roughing pass): when the
  field is filled, an approach command is created with target position `x_stand` and target speed
  `approach_v`. While that pass is the next one and its bite is possible, the command competes for
  arming with the section events as the nearest event ahead, and wins over a section event on the
  same stand. It is armed exactly like an anticipated ramp, at the prevailing acceleration, so it
  starts as late as possible and ends on the stand. It is never a crossing candidate: it is settled
  at the bite. It is not armed when the commanded speed already equals `approach_v`, nor when a pass
  will still be engaged as the leading extremity reaches the stand: while rolling the mill commands.
  If a section event or a deferred event assigns the speed while the approach ramp is under way, the
  ramp is dropped and planned again from the new speed. When the field is empty there is no command
  and the piece keeps the speed it has.

### Final slowdown towards the coiler

Once the last pass has bitten (`next_pass` past the end of the schedule) and the piece is travelling
forward, the slowdown is planned on the **tail** so that it meets `coiler_v_final` at the assigned
coiler, using the acceleration `a_c` declared on that coiler row. It starts as late as possible,
including while stands are still engaged.

The remaining stands the tail has not yet cleared are walked **backward** from the mandrel. At each
stand the tail will speed up by that pass's lambda, so the speed required just before tail-out is
the speed required just after it, divided by lambda. Between stands the tail is held at deceleration
`a_c`. The walk yields a waypoint `(x_wp, v_wp)`: the first remaining stand at the tail speed it
must have there, or the coiler itself at `v_final` when nothing is left engaged. Targeted braking
is then applied to the tail toward that waypoint, exactly as for a reversal.

When braking starts the command is put on the leading extremity:

```
ramp_accel      = a_c * lam
nominal_target  = coiler_v_final * lam
zoom_factor     = 1
```

so the tail decelerates at `a_c` toward `coiler_v_final`. At every later tail-out `lam` falls and
the same assignment is repeated: the commanded rate steps down, the tail deceleration stays
constant. Section events are ignored once this slowdown has started. Zoom is not: it is commanded on
the virtual head at `x_stand + zoom_trigger`, the same position whichever mandrel is assigned, so it
must not be suppressed just because the nearer coiler started braking earlier.

### Several coilers

The layout may list up to three coilers, in line, each at its own `x`. Assignment is a repeating
cycle of their ids: `coiler_pattern` when it is filled in, otherwise every coiler of the layout in
Layout order. Piece `i` takes `cycle[i mod length]`. The default is not an error; the app and the
CLI state that it is in use when it picks among two or three coilers. A pattern that is filled in
is validated: only coiler ids, and at least two distinct ones when the layout has several. A piece
assigned to a downstream coiler does not stop at the one upstream:
the physical head is pinned at the assigned mandrel only. Gap remains one-dimensional on the whole
table.

In open-loop mode the cache key is `(product, assigned coiler)`, not the product alone.

If the tail has already passed the latest start, braking begins at once. The speed it would then
have at the mandrel, including the jumps at the remaining tail-outs, is reported when it exceeds
`coiler_v_final`.

**Reversal wait**: two zero velocity segments are emitted for the duration of the `reversing_delay`,
then `direction` is flipped, the approach speed of the next pass is assigned together with the
acceleration of its stand.

## 5. Post-processing

* **virtual head**: the head trajectory exactly as integrated, unconstrained by the coiler. This is the
  one driving the zoom rolling trigger.
* **physical head**: the virtual head capped at the coiler position. The capping introduces a new knot
  at the crossing instant, computed in closed form.
* **conservation check**: the integrated final length must match
  `L_slab * (h_slab * w_slab) / (h_final * w_final)`. With this model they match by construction: a
  deviation signals an input or implementation error.
* **occupancy**: a device is busy when the piece interval `[tail, head]` overlaps
  `[x - occupy_before, x + occupy_after]`. Default occupy is yes for stand, coiler and coilbox, no
  for marker and start. Empty footprints on a stand reduce to bite → tail-out. A reversing bar can
  occupy the same device twice. After the geometric spans are stamped with the piece id, each span
  is classified once: `working` defaults to true; if the device `kind` is `coiler` and its
  `equipment_id` is not the piece's assigned `coiler_id`, `working` is false (the strip occupies
  the mandrel — e.g. DC1 while coiling on DC2 — so it cannot be booked, but it is not coiling).
* **utilities**: after occupancy, each recipe (`equipment_id`, `water` or `power`, rate, `occupy` or
  `rolling`) is applied to matching **working** busy spans (`working=false` is skipped). Instantaneous
  rate is piecewise constant; overlapping pieces add. Water rate is m³/h (integral in m³:
  `rate * duration / 3600`); power rate is kW (integral in kWh). `rolling` is
  valid on stands only. This is not part of the event loop.
* **utility consumers**: every recipe has a consumer name, its optional `label` with the spaces at
  both ends removed or, when that is empty, the Layout label of its equipment (the id when the label
  is empty too). The output is grouped by `(utility, name)`: recipes of the same utility with the
  same name are one consumer whose rate is the sum of the active recipes and whose total is the sum
  of the totals, whatever equipment they sit on; recipes with different names stay separate, also on
  the same equipment. The comparison is exact. The step series of a consumer and of the whole
  utility share their instants, the union of the span ends of that utility. Spans are half open:
  a span counts from `t_in` and no longer at `t_out`. The active spans are counted per rate and the
  rate is recomputed from the counts at every instant, so it returns exactly to zero.
* **intermediate material points**: not part of the event loop. After the run, `n` traces
  (`n ∈ {2, 3, 5, …, 21}`, default 2) are fixed material coordinates, equally spaced by
  volume along the released slab. For every event-loop interval the local point speed is the
  leading speed divided by the elongations of the engaged stands still ahead of that point;
  crossing a stand therefore changes its speed instantaneously by that stand's `lambda`. At the
  coilbox each coordinate stays on the axis from its arrival until its LIFO payout turn, and at
  the assigned coiler it is pinned only when that coordinate reaches the mandrel.

## 6. Mass flow balance in the tandem

In the finishing mill the strip between two stands has a fixed length, so the mass flow balance is not
a check but a constraint: inconsistent input speeds would describe an impossible motion. For every
group of stands carrying the same group label and containing a pass marked as master:

```
flux      = v_exit(master) * h_out(master) * w_out(master)
v_exit(i) = flux / (h_out(i) * w_out(i))
```

Deviations from the entered values are reported, not silenced.

## 7. Gap between pieces

The rear extremity of a piece is `min(head, tail)` and the front one `max(head, tail)`. Since the
material head always remains the extremity furthest downstream, including during reverse passes, those
two expressions reduce respectively to the tail of the piece in front and the head of the one behind.
The invariant `x_head >= x_tail` must be verified, not assumed.

```
gap(t) = obstacle_front(t) - head_rear(t)
```

`obstacle_front` is the tail of the piece in front, except while that piece occupies a coilbox:
then it is `min(tail_front(t), x_coilbox)`, so the follower sees the gap to the box axis or to the
tail still on the roller tables, whichever is closer. Open-loop: the tool reports the gap, it does
not interlock.

The difference between two segmented trajectories is a **piecewise quadratic** function: the knots of
the two trajectories are merged and on each interval

```
f(t) = c0 + c1*(t - t0) + c2*(t - t0)^2
c0 = xA(t0) - xB(t0)      c1 = vA(t0) - vB(t0)      c2 = (aA - aB) / 2
```

The minimum is searched at the ends of each piece and at the vertex, when it falls inside. The first
instant at which the gap drops below a threshold is obtained by solving `f(t) = threshold` on each
piece. Both are exact: there is no sampling.

The time gap at the critical point is the interval between the tail of the piece in front passing a
position and the head of the one behind reaching it, obtained by looking for the last crossing of the
critical position by the tail of the front piece before the critical instant.

Every pair of pieces that coexists on the line must be compared, not only the adjacent ones: with a
reversing roughing mill the constraint often falls between piece N and N+2.

## 8. Pacing studies

In open-loop mode the pieces are decoupled: every `(product, assigned coiler)` pair is simulated once
and the copies are obtained by shifting the trajectories in time by `i * pacing`.

* **gap versus pacing curve**: for every value of the scan the sequence is built and the minimum over
  all pairs is taken.
* **minimum feasible pacing**: with reverse passes the minimum gap is **not monotonic** in the pacing,
  so a blind bisection does not apply. The curve is scanned, the last infeasible point is taken and the
  interval immediately after it is refined by bisection.
* **robustness**: pass speeds are perturbed within a tolerance, dead times and release instants with a
  Gaussian dispersion, the tandem mass flow balance is re-applied, every piece is re-simulated
  independently and the fraction of runs violating the threshold is counted. The perturbation must be
  applied **before** the mass flow balance, so that in the tandem only the perturbation of the master
  stand matters and the schedule stays physical.

* **peak simultaneous consumption versus pacing**: for each utility with at least one recipe and for
  each pacing of a scan, the maximum over time of the summed instantaneous rate of all its consumers.
  The lower bound of the scan is the minimum feasible pacing above, the upper bound and the number
  of points default to those of the gap scan. No new simulation is run: the cached single-piece
  results are shifted and the recipes applied to their occupancy, so `working=false` spans do not
  consume. The value sought is the peak of steady production, not of the first few pieces, so the
  sequence is extended: the product cycle and the coiler cycle are repeated over

  ```
  n = period + floor(busy / pacing) + 1
  period = lcm(len(product_cycle), len(coiler_cycle))
  busy   = max(t_out) - min(t_in) over the occupancy of the single-piece results in use
  ```

  pieces. At any instant no more than `floor(busy / pacing) + 1` consecutive pieces are on the line
  and the pattern repeats every `period` pieces, so `n` pieces contain one full period with every
  earlier piece still present. Rates are not negative, so the start and the end of the sequence,
  where some pieces are missing, cannot exceed that value. The consumers drawing at the peak are
  reported with it. The curve is a staircase sampled at the scan points: a jump is located only to
  within one step.

## 9. Costs

A complete simulation of a mill with thirteen passes costs about 0.4 ms and produces roughly fifty
segments per extremity. A scan of a hundred pacing values costs a few tens of milliseconds, a Monte
Carlo of ten thousand runs a few seconds. The bottleneck is not the computation but the drawing:
sampling the trajectories at a fixed step would produce millions of points and make the interface
unusable, whereas segments are drawn using their knots alone, subdividing only the accelerated
stretches.
