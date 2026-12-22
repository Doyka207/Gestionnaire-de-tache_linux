"""Graphiques temps réel en Cairo (courbes lisses et sparklines épurées)."""

from collections.abc import Sequence
import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


class SparklineChart(Gtk.DrawingArea):
    """Minimalist live sparkline for performance sidebar cards."""

    def __init__(self, color_hex: str = "#3584e4", max_value: float = 100.0) -> None:
        super().__init__()
        self.color = _hex_to_rgb(color_hex)
        self.max_value = max_value
        self.values: list[float] = []
        self.auto_scale = max_value <= 0
        self.set_size_request(66, 36)
        self.set_draw_func(self._on_draw)

    def set_data(self, values: Sequence[float], max_value: float | None = None) -> None:
        self.values = list(values)
        if max_value is not None:
            self.max_value = max_value
            self.auto_scale = max_value <= 0
        self.queue_draw()

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
        r, g, b = self.color
        pad = 2.0
        uw = max(1.0, w - pad * 2)
        uh = max(1.0, h - pad * 2)

        # Subtle container background
        cr.set_source_rgba(r, g, b, 0.08)
        cr.rectangle(pad, pad, uw, uh)
        cr.fill()

        cr.set_source_rgba(r, g, b, 0.25)
        cr.set_line_width(1.0)
        cr.rectangle(pad + 0.5, pad + 0.5, uw - 1.0, uh - 1.0)
        cr.stroke()

        if len(self.values) < 2:
            return

        vmax = self.max_value
        if self.auto_scale:
            vmax = max(max(self.values), 1.0) * 1.15
        vmax = max(vmax, 1e-6)

        pts: list[tuple[float, float]] = []
        n = len(self.values)
        for i, val in enumerate(self.values):
            x = pad + (i / (n - 1)) * uw
            clamped = max(0.0, min(val, vmax))
            y = pad + uh - (clamped / vmax) * uh
            pts.append((x, y))

        # Fill
        cr.move_to(pts[0][0], pad + uh)
        for x, y in pts:
            cr.line_to(x, y)
        cr.line_to(pts[-1][0], pad + uh)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 0.24)
        cr.fill()

        # Stroke
        cr.move_to(pts[0][0], pts[0][1])
        for x, y in pts[1:]:
            cr.line_to(x, y)
        cr.set_source_rgba(r, g, b, 0.95)
        cr.set_line_width(1.5)
        cr.stroke()


class LiveAreaChart(Gtk.DrawingArea):
    """Windows Task Manager-inspired grid chart with primary + optional secondary series."""

    def __init__(
        self,
        primary_color: str = "#3584e4",
        secondary_color: str = "#e66100",
        max_value: float = 100.0,
        unit_label: str = "%",
    ) -> None:
        super().__init__()
        self.primary_rgb = _hex_to_rgb(primary_color)
        self.secondary_rgb = _hex_to_rgb(secondary_color)
        self.max_value = max_value
        self.auto_scale = max_value <= 0
        self.unit_label = unit_label
        self.primary_values: list[float] = []
        self.secondary_values: list[float] = []
        self.hover_x: float | None = None
        self.value_formatter = None

        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_size_request(320, 180)
        self.set_draw_func(self._on_draw)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

    def configure(
        self,
        primary_color: str | None = None,
        secondary_color: str | None = None,
        max_value: float | None = None,
        unit_label: str | None = None,
        formatter=None,
    ) -> None:
        if primary_color:
            self.primary_rgb = _hex_to_rgb(primary_color)
        if secondary_color:
            self.secondary_rgb = _hex_to_rgb(secondary_color)
        if max_value is not None:
            self.max_value = max_value
            self.auto_scale = max_value <= 0
        if unit_label is not None:
            self.unit_label = unit_label
        if formatter is not None:
            self.value_formatter = formatter

    def set_series(
        self,
        primary: Sequence[float],
        secondary: Sequence[float] | None = None,
    ) -> None:
        self.primary_values = list(primary)
        self.secondary_values = list(secondary) if secondary else []
        self.queue_draw()

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, _y: float) -> None:
        self.hover_x = x
        self.queue_draw()

    def _on_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        self.hover_x = None
        self.queue_draw()

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
        pad_l, pad_r, pad_t, pad_b = 8.0, 8.0, 10.0, 8.0
        gw = max(10.0, w - pad_l - pad_r)
        gh = max(10.0, h - pad_t - pad_b)

        pr, pg, pb = self.primary_rgb
        sr, sg, sb = self.secondary_rgb

        # Compute y scale
        vmax = self.max_value
        if self.auto_scale:
            peak = max(
                max(self.primary_values, default=0.0),
                max(self.secondary_values, default=0.0),
            )
            vmax = max(peak * 1.2, 1.0)
        vmax = max(vmax, 1e-6)

        # Subtle background
        cr.set_source_rgba(pr, pg, pb, 0.035)
        cr.rectangle(pad_l, pad_t, gw, gh)
        cr.fill()

        # Windows Task Manager style 10x5 grid
        cr.set_line_width(1.0)
        for i in range(1, 5):
            y = pad_t + (i / 5.0) * gh
            cr.set_source_rgba(pr, pg, pb, 0.14)
            cr.move_to(pad_l, y)
            cr.line_to(pad_l + gw, y)
            cr.stroke()
        for i in range(1, 10):
            x = pad_l + (i / 10.0) * gw
            cr.set_source_rgba(pr, pg, pb, 0.10)
            cr.move_to(x, pad_t)
            cr.line_to(x, pad_t + gh)
            cr.stroke()

        # Outer border
        cr.set_source_rgba(pr, pg, pb, 0.38)
        cr.rectangle(pad_l + 0.5, pad_t + 0.5, gw - 1.0, gh - 1.0)
        cr.stroke()

        def draw_series(vals: list[float], rgb: tuple[float, float, float], dashed: bool) -> list[tuple[float, float]]:
            if len(vals) < 2:
                return []
            r, g, b = rgb
            n = len(vals)
            pts: list[tuple[float, float]] = []
            for i, val in enumerate(vals):
                x = pad_l + (i / (n - 1)) * gw
                clamped = max(0.0, min(val, vmax))
                y = pad_t + gh - (clamped / vmax) * gh
                pts.append((x, y))

            # Gradient area fill
            grad = cairo.LinearGradient(0, pad_t, 0, pad_t + gh)
            grad.add_color_stop_rgba(0.0, r, g, b, 0.30 if not dashed else 0.12)
            grad.add_color_stop_rgba(1.0, r, g, b, 0.03)
            cr.move_to(pts[0][0], pad_t + gh)
            for x, y in pts:
                cr.line_to(x, y)
            cr.line_to(pts[-1][0], pad_t + gh)
            cr.close_path()
            cr.set_source(grad)
            cr.fill()

            # Stroke line
            cr.save()
            if dashed:
                cr.set_dash([5.0, 4.0])
            cr.move_to(pts[0][0], pts[0][1])
            for x, y in pts[1:]:
                cr.line_to(x, y)
            cr.set_source_rgba(r, g, b, 0.95)
            cr.set_line_width(2.0 if not dashed else 1.7)
            cr.stroke()
            cr.restore()
            return pts

        pts_primary = draw_series(self.primary_values, self.primary_rgb, dashed=False)
        pts_secondary = draw_series(self.secondary_values, self.secondary_rgb, dashed=True)

        # Hover vertical marker & readout
        if self.hover_x is not None and pts_primary and pad_l <= self.hover_x <= pad_l + gw:
            idx = round(((self.hover_x - pad_l) / gw) * (len(self.primary_values) - 1))
            idx = max(0, min(idx, len(self.primary_values) - 1))
            hx, hy = pts_primary[idx]

            cr.set_source_rgba(pr, pg, pb, 0.45)
            cr.set_line_width(1.0)
            cr.move_to(hx, pad_t)
            cr.line_to(hx, pad_t + gh)
            cr.stroke()

            cr.arc(hx, hy, 4.0, 0, 6.283185)
            cr.set_source_rgb(pr, pg, pb)
            cr.fill()

            val = self.primary_values[idx]
            label = (
                self.value_formatter(val)
                if self.value_formatter
                else f"{val:.1f} {self.unit_label}".strip()
            )
            if pts_secondary and idx < len(pts_secondary):
                sval = self.secondary_values[idx]
                slabel = (
                    self.value_formatter(sval)
                    if self.value_formatter
                    else f"{sval:.1f} {self.unit_label}".strip()
                )
                label = f"{label}  |  {slabel}"

            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11.0)
            ext = cr.text_extents(label)
            bw = ext.width + 14.0
            bh = 22.0
            bx = min(max(hx - bw / 2.0, pad_l + 4.0), pad_l + gw - bw - 4.0)
            by = max(pad_t + 4.0, hy - bh - 10.0)

            cr.set_source_rgba(0.12, 0.13, 0.16, 0.88)
            cr.rectangle(bx, by, bw, bh)
            cr.fill()
            cr.set_source_rgb(1.0, 1.0, 1.0)
            cr.move_to(bx + 7.0, by + 15.0)
            cr.show_text(label)
