"""Utility consumption from occupancy intervals.

Water and electrical power are not part of the event loop: after the run, each
recipe is applied to the busy spans of a device. Instantaneous rate is piecewise
constant; the integral is rate times duration. Overlapping pieces add.

Every recipe is shown under a consumer name: its own label, or the Layout label
of the equipment when the label is empty. Recipes of the same utility with the
same name are one consumer and add up; different names stay separate, even on
the same equipment.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    KIND_STAND,
    UTILITY_KINDS,
    UTILITY_POWER,
    UTILITY_WATER,
    WHEN_ROLLING,
    Case,
    UtilityRecipe,
)
from .occupancy import Occupancy
from .simulate import PieceResult


@dataclass(frozen=True)
class UtilityDraw:
    """One recipe applied to one occupancy span of one piece."""

    piece_id: str
    equipment_id: str
    utility: str
    when: str
    t_in: float
    t_out: float
    rate: float
    quantity: float
    """Cubic metres for water, kWh for power."""
    consumer: str = ""
    """Name shown in the output: the recipe label, else the Layout label."""

    @property
    def duration(self) -> float:
        return self.t_out - self.t_in


@dataclass(frozen=True)
class RatePoint:
    t: float
    rate: float


@dataclass(frozen=True)
class ConsumerUsage:
    """One entry of the utilities output: a consumer name and a utility.

    ``series`` shares its instants with the series of the whole utility, so the
    consumers of one utility can be stacked.
    """

    consumer: str
    utility: str
    equipment_ids: tuple[str, ...]
    quantity: float
    peak: float
    series: tuple[RatePoint, ...]


@dataclass(frozen=True)
class UtilityPeak:
    """Maximum simultaneous rate of one utility, and who draws at that instant."""

    utility: str
    rate: float
    t: float | None = None
    contributions: tuple[tuple[str, float], ...] = ()
    """Consumer name and rate at the peak, largest first."""


@dataclass(frozen=True)
class UtilityReport:
    draws: tuple[UtilityDraw, ...]
    water_series: tuple[RatePoint, ...]
    power_series: tuple[RatePoint, ...]
    water_m3: float
    power_kwh: float
    consumers: tuple[ConsumerUsage, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.draws

    def series(self, utility: str) -> tuple[RatePoint, ...]:
        """Summed instantaneous rate of every consumer of ``utility``."""
        if utility == UTILITY_WATER:
            return self.water_series
        if utility == UTILITY_POWER:
            return self.power_series
        return ()

    def total(self, utility: str) -> float:
        """Integrated consumption: m³ (water) or kWh (power)."""
        if utility == UTILITY_WATER:
            return self.water_m3
        if utility == UTILITY_POWER:
            return self.power_kwh
        return 0.0

    def consumers_of(self, utility: str) -> tuple[ConsumerUsage, ...]:
        return tuple(c for c in self.consumers if c.utility == utility)

    def peak(self, utility: str) -> UtilityPeak:
        """Maximum over time of the summed rate, with the consumers drawing then."""
        series = self.series(utility)
        if not series:
            return UtilityPeak(utility, 0.0)
        index = max(range(len(series)), key=lambda i: series[i].rate)
        contributions = sorted(
            (
                (c.consumer, c.series[index].rate)
                for c in self.consumers_of(utility)
                if c.series[index].rate > 0.0
            ),
            key=lambda item: -item[1],
        )
        return UtilityPeak(
            utility, series[index].rate, series[index].t, tuple(contributions)
        )


def quantity_of(utility: str, rate: float, duration: float) -> float:
    """Integrated consumption: m³ (water) or kWh (power).

    Water rate is m³/h, so quantity is ``rate * duration / 3600``.
    Power rate is kW, so quantity is ``rate * duration / 3600``.
    """
    if duration <= 0.0 or rate == 0.0:
        return 0.0
    if utility in (UTILITY_WATER, UTILITY_POWER):
        return rate * duration / 3600.0
    return 0.0


def _matches(recipe: UtilityRecipe, occ: Occupancy, kind: str) -> bool:
    if not occ.working:
        return False
    if occ.equipment_id != recipe.equipment_id:
        return False
    if occ.duration <= 1e-9:
        return False
    if recipe.when == WHEN_ROLLING:
        return kind == KIND_STAND
    return True


def _rate_series(
    draws: list[UtilityDraw], names: list[str]
) -> tuple[tuple[RatePoint, ...], dict[str, tuple[RatePoint, ...]]]:
    """Step series of one utility, in total and per consumer, on shared instants.

    The spans are half open: a draw counts from ``t_in`` and no longer at
    ``t_out``. The number of active draws is counted per rate instead of adding
    and subtracting the rates, so a rate returns exactly to zero.
    """
    if not draws:
        return (), {name: () for name in names}

    changes: dict[float, list[tuple[str, float, int]]] = {}
    for d in draws:
        changes.setdefault(d.t_in, []).append((d.consumer, d.rate, 1))
        changes.setdefault(d.t_out, []).append((d.consumer, d.rate, -1))

    active: dict[str, dict[float, int]] = {name: {} for name in names}
    current = {name: 0.0 for name in names}
    total: list[RatePoint] = []
    per_consumer: dict[str, list[RatePoint]] = {name: [] for name in names}
    for t in sorted(changes):
        for name, rate, step in changes[t]:
            counts = active[name]
            counts[rate] = counts.get(rate, 0) + step
        for name in {name for name, _rate, _step in changes[t]}:
            current[name] = sum(r * n for r, n in sorted(active[name].items()) if n > 0)
        for name in names:
            per_consumer[name].append(RatePoint(t, current[name]))
        total.append(RatePoint(t, sum(current.values())))
    return tuple(total), {name: tuple(points) for name, points in per_consumer.items()}


def analyse_utilities(case: Case, results: list[PieceResult]) -> UtilityReport:
    """Apply the case recipes to occupancy. Does not call the simulator."""
    if not case.utilities:
        return UtilityReport((), (), (), 0.0, 0.0)

    kinds = {e.id: e.kind for e in case.line.equipment}
    by_equipment: dict[str, list[tuple[UtilityRecipe, str]]] = {}
    for recipe in case.utilities:
        by_equipment.setdefault(recipe.equipment_id, []).append(
            (recipe, case.consumer_name(recipe))
        )

    draws: list[UtilityDraw] = []
    for res in results:
        for occ in res.occupancy:
            kind = kinds.get(occ.equipment_id, "")
            for recipe, name in by_equipment.get(occ.equipment_id, ()):
                if not _matches(recipe, occ, kind):
                    continue
                draws.append(
                    UtilityDraw(
                        piece_id=res.piece_id,
                        equipment_id=occ.equipment_id,
                        utility=recipe.utility,
                        when=recipe.when,
                        t_in=occ.t_in,
                        t_out=occ.t_out,
                        rate=recipe.rate,
                        quantity=quantity_of(recipe.utility, recipe.rate, occ.duration),
                        consumer=name,
                    )
                )

    ordered = tuple(sorted(draws, key=lambda d: (d.t_in, d.equipment_id, d.piece_id)))

    # consumers keep the order of the recipes, which is the order of the sheet
    series: dict[str, tuple[RatePoint, ...]] = {}
    consumers: list[ConsumerUsage] = []
    for utility in dict.fromkeys(
        [*UTILITY_KINDS, *(recipe.utility for recipe in case.utilities)]
    ):
        relevant = [d for d in ordered if d.utility == utility]
        drawing = {d.consumer for d in relevant}
        names = [
            name
            for name in dict.fromkeys(
                case.consumer_name(r) for r in case.utilities if r.utility == utility
            )
            if name in drawing
        ]
        series[utility], by_consumer = _rate_series(relevant, names)
        for name in names:
            own = [d for d in relevant if d.consumer == name]
            consumers.append(
                ConsumerUsage(
                    consumer=name,
                    utility=utility,
                    equipment_ids=tuple(dict.fromkeys(d.equipment_id for d in own)),
                    quantity=sum(d.quantity for d in own),
                    peak=max((p.rate for p in by_consumer[name]), default=0.0),
                    series=by_consumer[name],
                )
            )

    return UtilityReport(
        draws=ordered,
        water_series=series.get(UTILITY_WATER, ()),
        power_series=series.get(UTILITY_POWER, ()),
        water_m3=sum(d.quantity for d in ordered if d.utility == UTILITY_WATER),
        power_kwh=sum(d.quantity for d in ordered if d.utility == UTILITY_POWER),
        consumers=tuple(consumers),
    )
