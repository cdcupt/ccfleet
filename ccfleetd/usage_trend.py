"""Server-rendered, zero-based daily plots sharing a UTC date axis."""

from __future__ import annotations

CSS = """
.usage-trend{margin:0 0 14px;padding:14px 16px;border:1px solid var(--rule-soft);
border-radius:12px;background:var(--surface-subtle);container-type:inline-size}
.usage-trend-head,.usage-trend-key{display:flex;align-items:center;flex-wrap:wrap;gap:6px 16px}
.usage-trend-head{justify-content:space-between;margin-bottom:10px;font-size:12px}
.usage-trend-key{font-weight:600}.usage-trend-key span{display:inline-flex;align-items:center}
.usage-trend-key i{width:8px;height:8px;margin-right:6px;background:currentColor;border-radius:1px}
.usage-trend-tokens{color:var(--slot-assigned)}
.usage-trend-usd{color:var(--acc)}
.usage-trend-key .usage-trend-usd i{border-radius:50%}
.usage-trend svg{width:100%;display:block;height:92px;overflow:visible}
.usage-trend-grid{stroke:var(--rule-soft);stroke-width:1}
.usage-trend-days{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));margin:4px 0 0;
font-size:12px;line-height:1.6;font-variant-numeric:tabular-nums}
.usage-trend-days>div{min-width:0;text-align:center;padding:5px 0;border-radius:6px}
.usage-trend-days>div:last-child{background:var(--panel)}
.usage-trend-days dt{color:var(--muted);font-size:11px;font-weight:500}
.usage-trend-days dd{margin:0;font-weight:620;overflow-wrap:anywhere}
.usage-trend-note{color:var(--muted);font-size:11.5px;line-height:1.5}
.usage-trend-axis{display:none}
@container(max-width:510px){
.usage-trend-axis{display:grid;grid-template-columns:repeat(7,1fr);font-size:10px;
color:var(--muted);text-align:center;margin-top:4px}
.usage-trend-days{display:block;margin-top:8px}
.usage-trend-days>div{display:grid;grid-template-columns:1fr 1fr 1.2fr;
padding:3px 5px;text-align:right;border-top:1px solid var(--rule-soft);border-radius:0}
.usage-trend-days dt{text-align:left}
.usage-trend svg{height:74px}}
@media(max-width:640px){.usage-trend{padding:12px 9px}}
"""


def _plot(values, kind):
    """Use percentages so markers stay round as the containing row resizes."""
    peak = max(v for v in values if v is not None) or 1
    lines = []
    marks, bars = [], []
    last = None
    for i, value in enumerate(values):
        if value is None:
            last = None
            continue
        center = (i + .5) * 100 / len(values)
        height = 80 * value / peak
        x, y = f"{center:.3f}%", f"{90 - height:.3f}%"
        if last:
            lines.append(f'<line x1="{last[0]}" y1="{last[1]}" x2="{x}" y2="{y}"/>')
        if kind == "tokens":
            bars.append(f'<rect x="{center - 3.5:.3f}%" y="{y}" width="7%" '
                        f'height="{height:.3f}%" rx="2"/>')
            marks.append(f'<rect x="{x}" y="{y}" width="8" height="8" rx="1" '
                         'transform="translate(-4 -4)"/>')
        else:
            marks.append(f'<circle cx="{x}" cy="{y}" r="3"/>')
        last = (x, y)
    stroke = ' stroke-dasharray="4 3"' if kind == "tokens" else ''
    return (f'<g class="usage-trend-{kind}"><g fill="currentColor" opacity=".14">'
            + ''.join(bars) + f'</g><g stroke="currentColor" stroke-width="2"{stroke}>'
            + ''.join(lines) + '</g><g fill="currentColor" stroke="var(--panel)" '
            'stroke-width="1">' + ''.join(marks) + '</g></g>')


def render(points, label, token_text):
    header = ('<div class="usage-trend-head"><strong>'
              + label("Daily usage · UTC", "每日用量 · UTC", inline=True)
              + '</strong><div class="usage-trend-key">'
              '<span class="usage-trend-tokens"><i></i>' + label("Tokens", "Token", inline=True)
              + '</span><span class="usage-trend-usd"><i></i>'
              + label("Opus 5.5 equivalent · USD", "Opus 5.5 折算 · 美元", inline=True)
              + '</span></div></div>')
    axis, cells = [], []
    for day, tokens, usd in points:
        date_text = day[5:].replace("-", "/")
        axis.append(f'<span>{day[-2:]}</span>')
        cost = "—" if usd is None else "&lt;$0.01" if 0 < usd < .01 else f"${usd:,.2f}"
        cells.append(f'<div><dt><time datetime="{day}">{date_text}</time></dt>'
                     '<dd class="usage-trend-tokens">' + token_text(tokens) + '</dd>'
                     f'<dd class="usage-trend-usd">{cost}</dd></div>')
    note = label("Each scale runs from zero to its own peak. Today is in progress.",
                 "两条线均从零刻度到各自峰值。今天仍在统计中。", inline=True)
    if any(point[1] is None for point in points):
        note += label(" Gaps mean no reading.", "断点表示暂无观测。", inline=True)
    return ('<div class="usage-trend">' + header
            + '<svg aria-hidden="true" focusable="false"><g class="usage-trend-grid">'
            '<line x2="100%" y1="90%" y2="90%"/>'
            '<line x2="100%" y1="50%" y2="50%" stroke-dasharray="3 4"/></g>'
            + _plot([p[1] for p in points], "tokens") + _plot([p[2] for p in points], "usd")
            + '</svg>'
            + '<div class="usage-trend-axis" aria-hidden="true">' + ''.join(axis) + '</div>'
            + '<dl class="usage-trend-days">' + ''.join(cells) + '</dl>'
            + '<div class="usage-trend-note">' + note + '</div></div>')
