from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Iterator, Literal

import matplotlib
import numpy as np

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402


Theme = Literal["light", "dark"]

BASE_DPI = 100
PNG_DPI = BASE_DPI * 2
HAIRLINE_WIDTH = 0.5


@dataclass(frozen=True)
class FigurePalette:
    bg_primary: str
    bg_secondary: str
    bg_tertiary: str
    label_primary: str
    label_secondary: str
    separator: str
    accent: str
    sig_pos: str
    sig_neg: str
    null: str
    conditional: str
    cannot_identify: str
    oracle_pass: str
    oracle_fail: str


PALETTES: dict[Theme, FigurePalette] = {
    "light": FigurePalette(
        bg_primary="#FFFFFF",
        bg_secondary="#F2F2F7",
        bg_tertiary="#FFFFFF",
        label_primary="#262628",
        label_secondary="#74747A",
        separator="#B7B7BA",
        accent="#007AFF",
        sig_pos="#007AFF",
        sig_neg="#5856D6",
        null="#8E8E93",
        conditional="#FF9500",
        cannot_identify="#AF52DE",
        oracle_pass="#34C759",
        oracle_fail="#FF3B30",
    ),
    "dark": FigurePalette(
        bg_primary="#000000",
        bg_secondary="#1C1C1E",
        bg_tertiary="#2C2C2E",
        label_primary="#D9D9DB",
        label_secondary="#A2A2A7",
        separator="#66666A",
        accent="#0A84FF",
        sig_pos="#0A84FF",
        sig_neg="#5E5CE6",
        null="#98989D",
        conditional="#FF9F0A",
        cannot_identify="#BF5AF2",
        oracle_pass="#30D158",
        oracle_fail="#FF453A",
    ),
}

FIVE_VALUE_COLORS: dict[Theme, dict[str, str]] = {
    theme: {
        "sig_pos": palette.sig_pos,
        "sig_neg": palette.sig_neg,
        "null": palette.null,
        "conditional": palette.conditional,
        "cannot_identify": palette.cannot_identify,
    }
    for theme, palette in PALETTES.items()
}


def figure_rc_params(theme: Theme = "light") -> dict[str, Any]:
    """Return the complete matplotlib style for one report color scheme."""
    palette = PALETTES[theme]
    return {
        "figure.facecolor": palette.bg_tertiary,
        "figure.dpi": BASE_DPI,
        "savefig.facecolor": palette.bg_tertiary,
        "savefig.edgecolor": palette.bg_tertiary,
        "savefig.dpi": PNG_DPI,
        "savefig.transparent": False,
        "axes.facecolor": palette.bg_tertiary,
        "axes.edgecolor": palette.separator,
        "axes.labelcolor": palette.label_primary,
        "axes.titlecolor": palette.label_primary,
        "axes.linewidth": HAIRLINE_WIDTH,
        "axes.grid": False,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.bottom": True,
        "axes.spines.left": True,
        "grid.alpha": 0.0,
        "xtick.color": palette.label_secondary,
        "ytick.color": palette.label_secondary,
        "xtick.major.width": HAIRLINE_WIDTH,
        "ytick.major.width": HAIRLINE_WIDTH,
        "xtick.minor.width": HAIRLINE_WIDTH,
        "ytick.minor.width": HAIRLINE_WIDTH,
        "text.color": palette.label_primary,
        "font.family": "sans-serif",
        # DejaVu Sans ships with matplotlib and uses tabular-width numerals.
        "font.sans-serif": [
            "DejaVu Sans",
            "Noto Sans CJK SC",
            "Microsoft YaHei",
            "sans-serif",
        ],
        "font.size": 10.0,
        "axes.titlesize": 11.0,
        "axes.titleweight": "bold",
        "axes.labelsize": 10.0,
        "xtick.labelsize": 9.0,
        "ytick.labelsize": 9.0,
        "legend.fontsize": 9.0,
        "legend.frameon": False,
        "lines.linewidth": 1.25,
        "lines.markersize": 4.5,
        "mathtext.default": "regular",
    }


@contextmanager
def figure_style(theme: Theme = "light") -> Iterator[FigurePalette]:
    """Apply report tokens without mutating process-wide matplotlib state."""
    with matplotlib.rc_context(rc=figure_rc_params(theme)):
        yield PALETTES[theme]


def _value(point: Any, key: str, default: Any = None) -> Any:
    if isinstance(point, Mapping):
        return point.get(key, default)
    return getattr(point, key, default)


def _save_png(figure: Any) -> bytes:
    buffer = BytesIO()
    figure.savefig(
        buffer,
        format="png",
        dpi=PNG_DPI,
        metadata={"Software": "SHIJIE"},
        bbox_inches="tight",
        pad_inches=0.12,
    )
    plt.close(figure)
    return buffer.getvalue()


def _use_tabular_ticks(axis: Any) -> None:
    for label in (*axis.get_xticklabels(), *axis.get_yticklabels()):
        label.set_fontfamily("DejaVu Sans")


def render_spec_curve_png(
    estimates: Sequence[Any],
    *,
    theme: Theme = "light",
    main_spec_id: str | None = None,
) -> bytes:
    """Render ordered specification estimates using report figure tokens."""
    points = [
        point
        for point in estimates
        if _value(point, "beta") is not None and _value(point, "se") is not None
    ]
    if not points:
        raise ValueError("specification curve requires at least one estimate")

    ordered = sorted(points, key=lambda point: float(_value(point, "beta")))
    effects = np.asarray([float(_value(point, "beta")) for point in ordered])
    errors = 1.96 * np.asarray([float(_value(point, "se")) for point in ordered])
    p_values = np.asarray([float(_value(point, "p", 1.0)) for point in ordered])
    positions = np.arange(len(ordered))
    significant = p_values < 0.05
    positive = significant & (effects >= 0)
    negative = significant & (effects < 0)
    main = np.asarray(
        [
            main_spec_id is not None
            and str(_value(point, "spec_id", "")) == main_spec_id
            for point in ordered
        ]
    )

    with figure_style(theme) as palette:
        figure, axis = plt.subplots(
            figsize=(8.0, 4.2),
            constrained_layout=True,
        )
        axis.errorbar(
            positions,
            effects,
            yerr=errors,
            fmt="none",
            ecolor=palette.separator,
            elinewidth=HAIRLINE_WIDTH,
            alpha=0.9,
            capsize=0,
            zorder=1,
        )
        if np.any(~significant):
            axis.scatter(
                positions[~significant],
                effects[~significant],
                color=palette.null,
                s=22,
                label="p >= 0.05",
                zorder=3,
            )
        if np.any(positive):
            axis.scatter(
                positions[positive],
                effects[positive],
                color=palette.sig_pos,
                s=25,
                label="positive, p < 0.05",
                zorder=3,
            )
        if np.any(negative):
            axis.scatter(
                positions[negative],
                effects[negative],
                color=palette.sig_neg,
                s=25,
                label="negative, p < 0.05",
                zorder=3,
            )
        if np.any(main):
            axis.scatter(
                positions[main],
                effects[main],
                facecolors="none",
                edgecolors=palette.accent,
                linewidths=1.4,
                s=70,
                label="registered main spec",
                zorder=4,
            )
        axis.axhline(
            0.0,
            color=palette.label_secondary,
            linewidth=HAIRLINE_WIDTH,
            zorder=0,
        )
        axis.set_title("Specification curve")
        axis.set_xlabel("Specification rank")
        axis.set_ylabel("Estimate with 95% CI")
        axis.set_xlim(-1, max(len(ordered), 1))
        axis.legend(loc="best")
        _use_tabular_ticks(axis)
        return _save_png(figure)


def _event_study_points(points: Mapping[str, float] | Sequence[Any]) -> list[dict[str, float]]:
    if isinstance(points, Mapping):
        normalized: list[dict[str, float]] = []
        for term, estimate in points.items():
            try:
                period = float(str(term).rsplit("::", 1)[-1])
                normalized.append({"period": period, "beta": float(estimate)})
            except (TypeError, ValueError):
                continue
        return normalized

    normalized = []
    for point in points:
        period = _value(point, "period", _value(point, "rel_year"))
        beta = _value(point, "beta", _value(point, "estimate"))
        if period is None or beta is None:
            continue
        item = {"period": float(period), "beta": float(beta)}
        se = _value(point, "se")
        if se is not None:
            item["se"] = float(se)
        ci_low = _value(point, "ci_low")
        ci_high = _value(point, "ci_high")
        if ci_low is not None and ci_high is not None:
            item["ci_low"] = float(ci_low)
            item["ci_high"] = float(ci_high)
        normalized.append(item)
    return normalized


def render_event_study_png(
    points: Mapping[str, float] | Sequence[Any],
    *,
    theme: Theme = "light",
    confidence_band: bool = False,
    title: str = "Event-study pre-trend",
    xlabel: str = "Relative period",
    ylabel: str = "Estimate",
    policy_period: float = 0.0,
    prefer_cjk: bool = False,
) -> bytes:
    """Render event-study points or ledger pre-trend lead estimates."""
    normalized = sorted(_event_study_points(points), key=lambda point: point["period"])
    if not normalized:
        raise ValueError("event study requires at least one estimate")

    periods = np.asarray([point["period"] for point in normalized])
    effects = np.asarray([point["beta"] for point in normalized])
    has_errors = all("se" in point for point in normalized)

    with figure_style(theme) as palette:
        if prefer_cjk:
            sans_serif = list(matplotlib.rcParams["font.sans-serif"])
            matplotlib.rcParams["font.sans-serif"] = [
                "Noto Sans CJK SC",
                *(font for font in sans_serif if font != "Noto Sans CJK SC"),
            ]
        figure, axis = plt.subplots(
            figsize=(8.0, 3.6),
            constrained_layout=True,
        )
        if has_errors:
            errors = 1.96 * np.asarray([point["se"] for point in normalized])
            if confidence_band:
                has_intervals = all(
                    "ci_low" in point and "ci_high" in point
                    for point in normalized
                )
                lower = (
                    np.asarray([point["ci_low"] for point in normalized])
                    if has_intervals
                    else effects - errors
                )
                upper = (
                    np.asarray([point["ci_high"] for point in normalized])
                    if has_intervals
                    else effects + errors
                )
                axis.fill_between(
                    periods,
                    lower,
                    upper,
                    color=palette.accent,
                    alpha=0.14,
                    linewidth=0,
                    zorder=1,
                )
                axis.plot(
                    periods,
                    effects,
                    color=palette.accent,
                    marker="o",
                    zorder=3,
                )
            else:
                axis.errorbar(
                    periods,
                    effects,
                    yerr=errors,
                    color=palette.accent,
                    ecolor=palette.separator,
                    elinewidth=HAIRLINE_WIDTH,
                    marker="o",
                    capsize=0,
                    zorder=3,
                )
        else:
            axis.plot(
                periods,
                effects,
                color=palette.accent,
                marker="o",
                zorder=3,
            )
        axis.axhline(
            0.0,
            color=palette.label_secondary,
            linewidth=HAIRLINE_WIDTH,
            zorder=0,
        )
        axis.axvline(
            policy_period,
            color=palette.separator,
            linewidth=HAIRLINE_WIDTH,
            linestyle="--",
            zorder=0,
        )
        axis.set_title(title)
        axis.set_xlabel(xlabel)
        axis.set_ylabel(ylabel)
        axis.set_xticks(periods)
        _use_tabular_ticks(axis)
        return _save_png(figure)


__all__ = [
    "BASE_DPI",
    "FIVE_VALUE_COLORS",
    "FigurePalette",
    "HAIRLINE_WIDTH",
    "PALETTES",
    "PNG_DPI",
    "Theme",
    "figure_rc_params",
    "figure_style",
    "render_event_study_png",
    "render_spec_curve_png",
]
