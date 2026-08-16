from __future__ import annotations

from shijie.report.figure_style import (
    FIVE_VALUE_COLORS,
    HAIRLINE_WIDTH,
    PNG_DPI,
    figure_rc_params,
)


def test_report_figure_tokens() -> None:
    light = figure_rc_params("light")
    dark = figure_rc_params("dark")

    assert light["axes.grid"] is False
    assert dark["axes.grid"] is False
    assert light["axes.linewidth"] == HAIRLINE_WIDTH == 0.5
    assert light["savefig.dpi"] == dark["savefig.dpi"] == PNG_DPI == 200
    assert FIVE_VALUE_COLORS["light"]["sig_pos"] == "#007AFF"
    assert FIVE_VALUE_COLORS["dark"]["conditional"] == "#FF9F0A"
