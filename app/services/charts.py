"""Tiny server-side SVG chart geometry (no JS, no inline styles — fits the strict CSP).

Mark specs: bars at most 24px thick with a 4px rounded data end and a square baseline, a 2px surface gap between
adjacent bars, recessive grid lines, one y-axis. Colours come from theme tokens via CSS classes, so dark mode uses
its own validated steps.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Bar:
    x: float
    y: float
    w: float
    h: float
    path: str
    cls: str
    value: int
    label: str
    series: str


@dataclass
class BarChart:
    width: int
    height: int
    bars: list[Bar]
    ticks: list[tuple[float, int]]
    xlabels: list[tuple[float, str]]
    legend: list[tuple[str, str]]
    plot_left: int
    plot_right: int
    baseline: float
    end_labels: list[tuple[float, float, int]] = field(default_factory=list)
    empty: bool = False


def _nice_max(v: int) -> int:
    if v <= 4:
        return 4
    mag = 10 ** int(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * mag:
            return int(math.ceil(m * mag))
    return v


def _bar_path(x: float, y: float, w: float, h: float, r: float = 4.0) -> str:
    if h <= 0:
        return ""
    r = min(r, w / 2, h)
    return (
        f"M{x:.1f},{y + h:.1f} L{x:.1f},{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
        f"L{x + w - r:.1f},{y:.1f} Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} L{x + w:.1f},{y + h:.1f} Z"
    )


def grouped_bars(labels: list[str], series: list[tuple[str, str, list[int]]], width: int = 560, height: int = 220) -> BarChart:
    left, right, top, bottom = 34, width - 8, 12, height - 26
    plot_h = bottom - top
    vmax = max([v for _, _, vals in series for v in vals] or [0])
    top_val = _nice_max(vmax)
    n, k = len(labels), max(len(series), 1)
    band = (right - left) / max(n, 1)
    gap = 2.0
    bar_w = min(24.0, (band * 0.7 - gap * (k - 1)) / k)
    group_w = bar_w * k + gap * (k - 1)
    bars: list[Bar] = []
    end_labels: list[tuple[float, float, int]] = []
    for i, lab in enumerate(labels):
        gx = left + band * i + (band - group_w) / 2
        for j, (name, cls, vals) in enumerate(series):
            v = vals[i] if i < len(vals) else 0
            h = plot_h * v / top_val if top_val else 0
            x = gx + j * (bar_w + gap)
            y = bottom - h
            bars.append(Bar(x, y, bar_w, h, _bar_path(x, y, bar_w, h), cls, v, lab, name))
            if i == n - 1 and v:
                end_labels.append((x + bar_w / 2, y - 4, v))
    ticks: list[tuple[float, int]] = (
        [(float(bottom - plot_h * t / top_val), t) for t in (0, top_val // 2, top_val)] if top_val else [(float(bottom), 0)]
    )
    xlabels = [(left + band * i + band / 2, lab) for i, lab in enumerate(labels)]
    return BarChart(
        width=width,
        height=height,
        bars=bars,
        ticks=ticks,
        xlabels=xlabels,
        legend=[(name, cls) for name, cls, _ in series],
        plot_left=left,
        plot_right=right,
        baseline=bottom,
        end_labels=end_labels,
        empty=vmax == 0,
    )
