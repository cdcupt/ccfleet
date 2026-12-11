"""Server-rendered, zero-based daily usage curves sharing a UTC date axis."""

from __future__ import annotations

from html import escape

CSS = """
.usage-trend,.usage-trend-fleet{margin:0 0 18px;padding:18px 20px 16px;border:1px solid var(--rule);
border-radius:14px;background:var(--surface-subtle);container-type:inline-size;min-width:0}
.usage-trend-fleet{background:var(--panel);border-color:var(--acc-line);
box-shadow:var(--shadow-sm);margin-bottom:20px}
.usage-trend-head{display:flex;align-items:flex-start;justify-content:space-between;
flex-wrap:wrap;gap:8px 16px;margin-bottom:12px}
.usage-trend-title{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;min-width:0}
.usage-trend-title strong{font-size:13.5px;font-weight:660;color:var(--ink);letter-spacing:-.01em}
.usage-trend-pill{display:inline-flex;align-items:center;padding:2px 8px;border-radius:999px;
background:var(--panel);border:1px solid var(--rule-soft);font-size:11px;font-weight:600;
color:var(--muted);font-variant-numeric:tabular-nums}
.usage-trend-key{display:flex;align-items:center;flex-wrap:wrap;gap:6px 14px;font-size:12px;
font-weight:600}
.usage-trend-key span{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.usage-trend-swatch-bar{width:10px;height:10px;border-radius:3px;background:currentColor;
opacity:.42;border-top:2px solid currentColor;box-sizing:border-box}
.usage-trend-swatch-line{width:16px;height:2.5px;border-radius:99px;background:currentColor;
position:relative}
.usage-trend-swatch-line::after{content:"";position:absolute;left:50%;top:50%;width:6px;
height:6px;border-radius:50%;background:currentColor;transform:translate(-50%,-50%)}
.usage-trend-peak{font-weight:500;color:var(--muted);font-variant-numeric:tabular-nums;
margin-left:2px}
.usage-trend-tokens{color:var(--slot-assigned)}
.usage-trend-usd{color:var(--acc)}
.usage-trend-canvas{position:relative;padding:6px 4px 2px;border-radius:10px;
background:var(--panel);border:1px solid var(--rule-soft)}
.usage-trend-canvas svg{width:100%;height:auto;display:block;overflow:visible}
.usage-trend-grid{stroke:var(--rule-soft);stroke-width:1}
.usage-trend-base{stroke:var(--rule);stroke-width:1.25}
.usage-trend-gap{stroke:var(--rule);stroke-width:2;stroke-dasharray:3 3;stroke-linecap:round}
.usage-trend-days{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px;
margin:10px 0 0;font-size:12px;line-height:1.45;font-variant-numeric:tabular-nums}
.usage-trend-days>div{min-width:0;text-align:center;padding:8px 4px;border-radius:9px;
border:1px solid transparent;background:transparent;transition:background-color .14s var(--ease)}
.usage-trend-days>div:hover{background:var(--panel);border-color:var(--rule-soft)}
.usage-trend-days>div.is-today{background:var(--panel);border-color:var(--acc-line);
box-shadow:var(--shadow-sm)}
.usage-trend-days dt{color:var(--muted);font-size:11px;font-weight:600;margin-bottom:3px;
display:flex;align-items:center;justify-content:center;gap:4px;flex-wrap:wrap}
.usage-trend-today{display:inline-block;padding:0 5px;border-radius:999px;font-size:9.5px;
font-weight:700;letter-spacing:.02em;background:var(--acc-soft);color:var(--acc);
border:1px solid var(--acc-line);line-height:1.5}
.usage-trend-days dd{margin:0;font-weight:640;overflow-wrap:anywhere}
.usage-trend-days dd.usage-trend-usd{font-size:11.5px;margin-top:2px}
.usage-trend-days dd.is-gap{color:var(--muted);font-weight:450}
.usage-trend-note{margin-top:10px;color:var(--muted);font-size:11.5px;line-height:1.55}
.usage-trend-axis{display:none}
@container(max-width:540px){
.usage-trend-axis{display:grid;grid-template-columns:repeat(7,1fr);font-size:10.5px;
color:var(--muted);text-align:center;margin-top:6px;font-variant-numeric:tabular-nums}
.usage-trend-days{display:block;margin-top:10px;border:1px solid var(--rule-soft);
border-radius:10px;background:var(--panel);overflow:hidden}
.usage-trend-days>div{display:grid;
grid-template-columns:minmax(0,1.05fr) minmax(0,1fr) minmax(0,1fr);
align-items:center;gap:6px;padding:7px 10px;text-align:right;border:0;
border-top:1px solid var(--rule-soft);border-radius:0;background:transparent;box-shadow:none}
.usage-trend-days>div:first-child{border-top:0}
.usage-trend-days>div.is-today{background:var(--acc-soft);border-color:var(--rule-soft);
box-shadow:none}
.usage-trend-days dt{text-align:left;justify-content:flex-start;margin:0}
.usage-trend-days dd.usage-trend-usd{margin-top:0}}
@media(max-width:640px){.usage-trend,.usage-trend-fleet{padding:14px 12px}}
"""

_W = 700.0
_H = 160.0
_TOP = 18.0
_BOTTOM = 142.0
_PLOT_H = _BOTTOM - _TOP
_PAD_X = 14.0


def _usd_text(usd):
    if usd is None:
        return "—"
    if 0 < usd < 0.01:
        return "&lt;$0.01"
    return f"${usd:,.2f}"


def _usd_plain(usd):
    if usd is None:
        return "—"
    if 0 < usd < 0.01:
        return "<$0.01"
    return f"${usd:,.2f}"


def _compact_tokens(value):
    if value is None:
        return "—"
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= limit:
            text = f"{value / limit:.2f}".rstrip("0").rstrip(".")
            return text + suffix
    return f"{int(value):,}"


def _x_center(index: int, count: int) -> float:
    span = _W - 2 * _PAD_X
    return _PAD_X + (index + 0.5) * span / count


def _y_pos(value: float, peak: float) -> float:
    ratio = max(0.0, min(1.0, value / peak)) if peak > 0 else 0.0
    return _BOTTOM - ratio * _PLOT_H


def _monotone_path(coords: list[tuple[float, float]]) -> str:
    """Fritsch-Carlson monotone cubic spline so the curve never overshoots zero or peak."""
    n = len(coords)
    if n == 0:
        return ""
    if n == 1:
        return f"M{coords[0][0]:.2f},{coords[0][1]:.2f}"
    if n == 2:
        return f"M{coords[0][0]:.2f},{coords[0][1]:.2f}L{coords[1][0]:.2f},{coords[1][1]:.2f}"
    xs = [p[0] for p in coords]
    ys = [p[1] for p in coords]
    dx = [xs[i + 1] - xs[i] for i in range(n - 1)]
    slopes = [(ys[i + 1] - ys[i]) / dx[i] if dx[i] else 0.0 for i in range(n - 1)]
    tangents = [0.0] * n
    tangents[0] = slopes[0]
    tangents[-1] = slopes[-1]
    for i in range(1, n - 1):
        if slopes[i - 1] * slopes[i] <= 0:
            tangents[i] = 0.0
        else:
            tangents[i] = (3.0 * (dx[i - 1] + dx[i])) / (
                (2.0 * dx[i] + dx[i - 1]) / slopes[i - 1]
                + (dx[i] + 2.0 * dx[i - 1]) / slopes[i]
            )
    parts = [f"M{xs[0]:.2f},{ys[0]:.2f}"]
    for i in range(n - 1):
        step = dx[i] / 3.0
        cx1 = xs[i] + step
        cy1 = max(_TOP, min(_BOTTOM, ys[i] + tangents[i] * step))
        cx2 = xs[i + 1] - step
        cy2 = max(_TOP, min(_BOTTOM, ys[i + 1] - tangents[i + 1] * step))
        parts.append(
            f"C{cx1:.2f},{cy1:.2f} {cx2:.2f},{cy2:.2f} {xs[i + 1]:.2f},{ys[i + 1]:.2f}"
        )
    return "".join(parts)


def _plot_bars(points, token_peak: float) -> str:
    n = len(points)
    bar_w = min(46.0, (_W - 2 * _PAD_X) / n * 0.48)
    bars, caps, gaps = [], [], []
    for i, (day, tokens, usd) in enumerate(points):
        cx = _x_center(i, n)
        if tokens is None:
            gaps.append(
                f'<line class="usage-trend-gap" x1="{cx - 10:.2f}" y1="{_BOTTOM:.2f}" '
                f'x2="{cx + 10:.2f}" y2="{_BOTTOM:.2f}">'
                f'<title>{escape(day)} UTC: no reading</title></line>'
            )
            continue
        y = _y_pos(float(tokens), token_peak)
        h = max(2.0 if tokens > 0 else 0.0, _BOTTOM - y)
        y_draw = _BOTTOM - h
        tip = escape(f"{day} UTC · {_compact_tokens(tokens)} tokens · {_usd_plain(usd)}")
        bars.append(
            f'<rect x="{cx - bar_w / 2:.2f}" y="{y_draw:.2f}" width="{bar_w:.2f}" '
            f'height="{h:.2f}" rx="5"><title>{tip}</title></rect>'
        )
        if h >= 4.0:
            caps.append(
                f'<rect x="{cx - bar_w / 2:.2f}" y="{y_draw:.2f}" width="{bar_w:.2f}" '
                f'height="3" rx="1.5"/>'
            )
    return (
        '<g class="usage-trend-tokens">'
        '<g fill="currentColor" opacity=".18">' + "".join(bars) + "</g>"
        '<g fill="currentColor" opacity=".62">' + "".join(caps) + "</g>"
        + "".join(gaps)
        + "</g>"
    )


def _plot_curve(points, usd_peak: float) -> str:
    n = len(points)
    segments: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    markers = []
    for i, (day, tokens, usd) in enumerate(points):
        if usd is None:
            if current:
                segments.append(current)
                current = []
            continue
        cx = _x_center(i, n)
        cy = _y_pos(float(usd), usd_peak)
        current.append((cx, cy))
        tip = escape(f"{day} UTC · {_usd_plain(usd)} · {_compact_tokens(tokens)} tokens")
        is_last = i == n - 1
        r = "5" if is_last else "4"
        markers.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r}"><title>{tip}</title></circle>'
        )
    if current:
        segments.append(current)
    areas, strokes = [], []
    for seg in segments:
        if len(seg) >= 2:
            d = _monotone_path(seg)
            strokes.append(f'<path d="{d}"/>')
            area_d = (
                d
                + f"L{seg[-1][0]:.2f},{_BOTTOM:.2f}"
                + f"L{seg[0][0]:.2f},{_BOTTOM:.2f}Z"
            )
            areas.append(f'<path d="{area_d}"/>')
    return (
        '<g class="usage-trend-usd">'
        '<g fill="currentColor" opacity=".10">' + "".join(areas) + "</g>"
        '<g fill="none" stroke="currentColor" stroke-width="2.6" '
        'stroke-linecap="round" stroke-linejoin="round">' + "".join(strokes) + "</g>"
        '<g fill="currentColor" stroke="var(--panel)" stroke-width="2">'
        + "".join(markers)
        + "</g></g>"
    )


def render(points, label, token_text, *, title=None, wrapper_class="usage-trend"):
    token_vals = [p[1] for p in points if p[1] is not None]
    usd_vals = [p[2] for p in points if p[2] is not None]
    token_peak = max(token_vals) if token_vals else 0
    usd_peak = max(usd_vals) if usd_vals else 0
    active_days = len(token_vals)

    heading = title or label("Daily usage · UTC", "每日用量 · UTC", inline=True)
    days_badge = label(
        f"{active_days} of {len(points)} days",
        f"{active_days} / {len(points)} 天有记录",
        inline=True,
    )
    tok_peak_lbl = (
        f'<span class="usage-trend-peak">· {label("peak", "峰值", inline=True)} '
        f'{escape(_compact_tokens(token_peak))}</span>'
        if token_vals
        else ""
    )
    usd_peak_lbl = (
        f'<span class="usage-trend-peak">· {label("peak", "峰值", inline=True)} '
        f'{_usd_text(usd_peak)}</span>'
        if usd_vals
        else ""
    )
    header = (
        '<div class="usage-trend-head">'
        '<div class="usage-trend-title">'
        f"<strong>{heading}</strong>"
        f'<span class="usage-trend-pill">{days_badge}</span>'
        "</div>"
        '<div class="usage-trend-key">'
        '<span class="usage-trend-tokens"><i class="usage-trend-swatch-bar" '
        'aria-hidden="true"></i>'
        + label("Tokens", "Token", inline=True)
        + tok_peak_lbl
        + "</span>"
        '<span class="usage-trend-usd"><i class="usage-trend-swatch-line" '
        'aria-hidden="true"></i>'
        + label("Opus 5.5 equivalent · USD", "Opus 5.5 折算 · 美元", inline=True)
        + usd_peak_lbl
        + "</span>"
        "</div></div>"
    )
    axis, cells = [], []
    last_idx = len(points) - 1
    for i, (day, tokens, usd) in enumerate(points):
        date_text = day[5:].replace("-", "/")
        axis.append(f"<span>{date_text}</span>")
        cost = _usd_text(usd)
        today_tag = (
            ' <span class="usage-trend-today">'
            + label("Today", "今天", inline=True)
            + "</span>"
            if i == last_idx
            else ""
        )
        cls = ' class="is-today"' if i == last_idx else ""
        gap_cls = " is-gap" if tokens is None else ""
        cells.append(
            f"<div{cls}><dt><time datetime=\"{escape(day)}\">{escape(date_text)}</time>"
            f"{today_tag}</dt>"
            f'<dd class="usage-trend-tokens{gap_cls}">'
            + token_text(tokens)
            + "</dd>"
            f'<dd class="usage-trend-usd{gap_cls}">{cost}</dd></div>'
        )
    note = label(
        "Bars show daily tokens; the curve shows Opus 5.5 API-equivalent USD. "
        "Each series runs from zero to its own peak. Today is in progress.",
        "柱形表示每日 Token，曲线表示按 Opus 5.5 折算的美元参考值。"
        "两条刻度均从零到各自峰值；今天仍在统计中。",
        inline=True,
    )
    if any(point[1] is None for point in points):
        note += " " + label("Gaps mean no reading.", "断点表示暂无观测。", inline=True)
    mid_y = (_TOP + _BOTTOM) / 2
    svg = (
        f'<svg viewBox="0 0 {int(_W)} {int(_H)}" aria-hidden="true" focusable="false">'
        '<g class="usage-trend-grid">'
        f'<line x1="{_PAD_X:.0f}" x2="{_W - _PAD_X:.0f}" y1="{_TOP:.0f}" y2="{_TOP:.0f}" '
        'stroke-dasharray="3 4"/>'
        f'<line x1="{_PAD_X:.0f}" x2="{_W - _PAD_X:.0f}" y1="{mid_y:.0f}" y2="{mid_y:.0f}" '
        'stroke-dasharray="3 4"/>'
        f'<line class="usage-trend-base" x1="{_PAD_X:.0f}" x2="{_W - _PAD_X:.0f}" '
        f'y1="{_BOTTOM:.0f}" y2="{_BOTTOM:.0f}"/>'
        "</g>"
        + _plot_bars(points, float(token_peak or 1))
        + _plot_curve(points, float(usd_peak or 1))
        + "</svg>"
    )
    return (
        f'<div class="{escape(wrapper_class)}">'
        + header
        + '<div class="usage-trend-canvas">'
        + svg
        + "</div>"
        + '<div class="usage-trend-axis" aria-hidden="true">'
        + "".join(axis)
        + "</div>"
        + '<dl class="usage-trend-days">'
        + "".join(cells)
        + "</dl>"
        + '<div class="usage-trend-note">'
        + note
        + "</div></div>"
    )
