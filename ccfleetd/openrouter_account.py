"""Self-service keys, models, and usage receipts for the Fleet OpenRouter gateway."""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from typing import Any, Optional

from . import sessions, usersite, wallet, wallet_routes
from .bilingual import bi, label
from .openrouter import IMAGE_CONTEXT, PAGE

REQUEST_ID_RE = re.compile(r"[A-Za-z0-9_-]{16,64}\Z")
EXAMPLE_MODEL_ID = "deepseek/deepseek-v4.1-flash-1017"
EXAMPLE_MODEL_URL = f"https://openrouter.ai/{EXAMPLE_MODEL_ID}"


class OneTimeRevealStore:
    """Process-memory-only, session-bound one-time reveal buffer for newly issued keys."""

    def __init__(self, *, ttl_s: float = 120.0, max_entries: int = 512) -> None:
        self._lock = threading.Lock()
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._entries: dict[tuple[str, str], tuple[str, float]] = {}

    def _prune(self, now: float) -> None:
        expired = [k for k, (_, exp) in self._entries.items() if exp <= now]
        for k in expired:
            self._entries.pop(k, None)
        while len(self._entries) > self._max_entries:
            self._entries.pop(next(iter(self._entries)), None)

    def put(self, session_id: str, account_id: str, token: str,
            *, now: Optional[float] = None) -> None:
        if not session_id or not account_id or not token:
            return
        ts = time.monotonic() if now is None else now
        key = (sessions.hash_session_id(session_id), account_id)
        with self._lock:
            self._prune(ts)
            self._entries.pop(key, None)
            self._entries[key] = (token, ts + self._ttl_s)
            self._prune(ts)

    def pop(self, session_id: str, account_id: str,
            *, now: Optional[float] = None) -> Optional[str]:
        if not session_id or not account_id:
            return None
        ts = time.monotonic() if now is None else now
        key = (sessions.hash_session_id(session_id), account_id)
        with self._lock:
            self._prune(ts)
            entry = self._entries.pop(key, None)
        if entry is None or entry[1] <= ts:
            return None
        return entry[0]

    def clear_account(self, account_id: str) -> None:
        if not account_id:
            return
        with self._lock:
            for key in [k for k in self._entries if k[1] == account_id]:
                self._entries.pop(key, None)

    def clear_session(self, session_id: str) -> None:
        if not session_id:
            return
        sh = sessions.hash_session_id(session_id)
        with self._lock:
            for key in [k for k in self._entries if k[0] == sh]:
                self._entries.pop(key, None)

ENTRY_CSS = """
.or-entry{margin:20px 0;padding:24px 28px;border:1px solid var(--rule);border-radius:var(--radius);
background:var(--panel);box-shadow:var(--shadow);display:grid;gap:12px;
animation:cf-rise .42s var(--ease) both}
.or-entry-top{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px}
.or-eyebrow{margin:0;color:var(--acc);font-size:11.5px;font-weight:700;letter-spacing:.09em;
text-transform:uppercase}
.or-badges{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.or-entry h2{margin:0;font-family:var(--serif);font-size:22px;font-weight:500;line-height:1.25;
letter-spacing:-.018em}
.or-entry p{margin:0;font-size:14px;line-height:1.7;color:var(--muted);max-width:68ch}
.or-entry-actions{display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin-top:4px}
.or-entry-actions .btn{min-height:40px}
.or-link{font-size:13.5px;font-weight:560;color:var(--acc);text-decoration:none}
.or-link:hover{text-decoration:underline;text-underline-offset:3px}
@media(max-width:640px){.or-entry{padding:20px 18px}}
"""

PAGE_CSS = ENTRY_CSS + """
.or-page{display:grid;gap:22px;min-width:0}
.or-page p{overflow-wrap:anywhere}
.or-head{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;
gap:14px 20px;margin:0}
.or-head h1{margin:6px 0 8px;font-family:var(--serif);font-size:clamp(32px,4.4vw,44px);
font-weight:500;line-height:1.1;letter-spacing:-.028em}
.or-head .sub{margin:0;font-size:15px;line-height:1.68;color:var(--muted);max-width:64ch}
.or-issued{padding:22px 26px;border:1px solid var(--ok-line);border-radius:var(--radius);
background:var(--ok-bg);box-shadow:var(--shadow-sm);display:grid;gap:12px;
animation:cf-rise .36s var(--ease) both}
.or-issued-head{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.or-issued h2{margin:0;font-family:var(--serif);font-size:21px;font-weight:500;
letter-spacing:-.015em;color:var(--ink)}
.or-issued p{margin:0;font-size:13.5px;line-height:1.68;color:var(--muted);max-width:72ch}
.or-grid{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:22px;align-items:start}
.or-main{display:grid;gap:20px;min-width:0}
.or-rail{display:grid;gap:18px;min-width:0;position:sticky;top:84px}
.or-card{background:var(--panel);border:1px solid var(--rule);border-radius:var(--radius);
box-shadow:var(--shadow);padding:24px 26px;min-width:0;display:grid;gap:14px;
animation:cf-rise .44s var(--ease) both}
.or-main>.or-card:nth-child(2){animation-delay:.05s}
.or-main>.or-card:nth-child(3){animation-delay:.1s}
.or-main>.or-card:nth-child(4){animation-delay:.14s}
.or-card-head{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;
gap:8px 14px}
.or-card h2{margin:0;font-family:var(--serif);font-size:22px;font-weight:500;line-height:1.25;
letter-spacing:-.018em}
.or-card-sub{margin:0;font-size:13.5px;line-height:1.68;color:var(--muted)}
.or-key-actions{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:4px}
.or-key-actions form{margin:0}
.or-key-actions .btn{min-height:42px;white-space:normal;text-align:center}
.or-btn-revoke{color:var(--bad);border-color:var(--bad-line);background:var(--panel)}
.or-btn-revoke:hover{background:var(--bad-bg);border-color:var(--bad)}
.or-card[id],.or-balance-card[id],.or-details[id]{scroll-margin-top:88px}
.or-note{margin:0;font-size:12.5px;line-height:1.68;color:var(--muted)}
.or-code-box{border:1px solid var(--rule);border-radius:12px;overflow:hidden;
background:var(--inset);min-width:0}
.or-code-box.featured{border-color:var(--acc-line);box-shadow:var(--shadow-sm)}
.or-code-bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;
gap:8px 12px;padding:9px 14px;border-bottom:1px solid var(--rule);
font:11.5px/1.45 var(--mono);color:var(--muted)}
.or-code-box.featured .or-code-bar{background:var(--acc-soft);border-bottom-color:var(--acc-line);
color:var(--ink)}
.or-code-title{min-width:0;flex:1 1 180px;overflow-wrap:anywhere}
.or-code-box.featured .or-code-title{font-weight:620;color:var(--ink)}
.or-code-box pre{margin:0;padding:14px 16px;background:transparent;border:0;border-radius:0;
font-size:12.5px;line-height:1.7;white-space:pre-wrap;overflow-wrap:anywhere;
word-break:break-word;user-select:all;-webkit-user-select:all}
.or-code-box.featured pre{font-size:13px}
.or-code-box pre code{background:transparent;padding:0;border:0;white-space:pre-wrap;
overflow-wrap:anywhere;word-break:break-word}
.or-copy{min-height:34px;padding:5px 12px;font:600 12px/1.3 var(--sans);flex:none}
.or-copy:focus-visible,.or-group-head:focus-visible,.or-details>summary:focus-visible,
.or-more-models>summary:focus-visible,.or-sheet:focus-visible{outline:2px solid var(--acc);
outline-offset:2px}
.or-copy[hidden]{display:none}
.or-cmd-stack{display:grid;grid-template-columns:minmax(0,1fr);gap:10px;min-width:0}
.or-cmd-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;min-width:0}
.or-cmd-span{grid-column:1/-1;min-width:0}
.or-steps{list-style:none;margin:0;padding:0;counter-reset:or-step;display:grid;gap:18px}
.or-step{padding-top:18px;border-top:1px solid var(--rule-soft);counter-increment:or-step;
display:grid;gap:12px;min-width:0}
.or-card,.or-step{grid-template-columns:minmax(0,1fr)}
.or-step,.or-card-sub,.or-note{min-width:0;overflow-wrap:anywhere}
.or-card p code{white-space:normal;overflow-wrap:anywhere}
.or-step:first-child{padding-top:0;border-top:0}
.or-step h3{margin:0;display:flex;align-items:center;gap:10px;font-size:15px;font-weight:620;
line-height:1.45;letter-spacing:-.01em}
.or-step h3::before{content:counter(or-step);display:grid;place-items:center;flex:none;
width:25px;height:25px;border-radius:50%;background:var(--cta);color:var(--on-cta);
font-size:12px;font-weight:650;font-variant-numeric:tabular-nums}
.or-step p{margin:0;font-size:13.5px;line-height:1.68;color:var(--muted)}
.or-callout{padding:15px 17px;border-radius:12px;border:1px solid var(--acc-line);
background:var(--acc-soft);font-size:13px;line-height:1.68;color:var(--ink);display:grid;gap:8px}
.or-callout strong{color:var(--ink)}
.or-callout p{margin:0;font-size:13px;line-height:1.68;color:var(--ink)}
.or-callout-title{font-size:13.5px;font-weight:650;color:var(--ink)}
.or-guidance-list{margin:0;padding-left:18px;display:grid;gap:8px;font-size:13px;
line-height:1.68;color:var(--ink)}
.or-guidance-list li{margin:0}
.or-sheet{overflow-x:auto;max-width:100%;min-width:0;border:1px solid var(--rule-soft);
border-radius:12px}
.or-table{width:100%;min-width:440px;border-collapse:collapse;font-size:13px}
.or-table.or-receipt-table{min-width:580px}
.or-table th,.or-table td{padding:11px 14px;text-align:left;vertical-align:top;
border-bottom:1px solid var(--rule-soft);white-space:normal}
.or-table th{font-size:12px;font-weight:620;color:var(--muted);background:var(--surface-subtle);
white-space:nowrap}
.or-table tr:last-child td{border-bottom:0}
.or-table th.num,.or-table td.num{text-align:right;font-variant-numeric:tabular-nums;
white-space:nowrap}
.or-table td.or-col-time{white-space:nowrap;font-variant-numeric:tabular-nums;
color:var(--muted);font-size:12.5px}
.or-table td.or-col-req{min-width:180px}
.or-table td.or-col-status{white-space:nowrap}
.or-table td.or-col-charge{white-space:normal}
.or-table .pill{white-space:nowrap}
.or-model-cell{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px}
.or-model-cell code{font-size:12.5px;overflow-wrap:anywhere}
.or-tag{display:inline-flex;align-items:center;padding:2px 8px;border-radius:99px;
font-size:11px;font-weight:620;line-height:1.4;white-space:nowrap;border:1px solid var(--rule);
background:var(--inset);color:var(--muted)}
.or-tag.default{background:var(--acc-soft);border-color:var(--acc-line);color:var(--acc)}
.or-tag.recent{background:var(--slot-assigned-bg);border-color:var(--slot-assigned-line);
color:var(--slot-assigned)}
.or-tag.covered{background:var(--ok-bg);border-color:var(--ok-line);color:var(--ok)}
.or-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.or-stat{padding:13px 14px;border:1px solid var(--rule-soft);border-radius:12px;
background:var(--surface-subtle);min-width:0}
.or-stat-label{display:block;font-size:11.5px;color:var(--muted);margin-bottom:4px}
.or-stat-value{display:block;font-family:var(--serif);font-size:24px;font-weight:500;
line-height:1.15;letter-spacing:-.02em;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.or-req-id{display:inline-block;font-size:11.5px;color:var(--muted);background:transparent;
padding:0;border:0;font-family:var(--mono);overflow-wrap:anywhere}
.or-billing-detail{display:grid;gap:2px;justify-items:end;text-align:right;
font-variant-numeric:tabular-nums}
.or-billing-detail strong{white-space:nowrap}
.or-billing-detail small{font-size:11.5px;color:var(--muted);line-height:1.45;
white-space:normal}
.or-usage-groups{display:grid;gap:10px}
.or-usage-group{border:1px solid var(--rule-soft);border-radius:12px;background:var(--panel);
overflow:hidden}
.or-group-head{list-style:none;display:flex;flex-wrap:wrap;align-items:center;
justify-content:space-between;gap:10px 16px;padding:13px 16px;cursor:pointer;
transition:background-color .15s var(--ease)}
.or-group-head::-webkit-details-marker{display:none}
.or-group-head::marker{content:""}
.or-group-head:hover{background:var(--surface-subtle)}
.or-group-head-static{cursor:default}
.or-group-head-static:hover{background:transparent}
.or-usage-group[open]>.or-group-head{background:var(--surface-subtle);
border-bottom:1px solid var(--rule-soft)}
.or-group-main{display:grid;gap:6px;min-width:0;flex:1 1 280px}
.or-group-top{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;min-width:0}
.or-group-top code{font-size:12.5px;overflow-wrap:anywhere}
.or-group-day{display:inline-flex;align-items:center;font-size:12px;font-weight:650;
color:var(--ink);font-variant-numeric:tabular-nums;white-space:nowrap}
.or-group-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;
font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.or-group-right{display:flex;align-items:center;gap:12px;margin-left:auto}
.or-group-chevron{color:var(--muted);font-size:16px;line-height:1;
transition:transform .18s var(--ease);flex:none}
.or-usage-group[open] .or-group-chevron{transform:rotate(90deg);color:var(--acc)}
.or-group-note{margin:0;padding:10px 14px;font-size:12px;line-height:1.55;color:var(--muted);
background:var(--surface-subtle);border-bottom:1px solid var(--rule-soft)}
.or-group-body .or-sheet{border:0;border-radius:0}
.or-empty{padding:26px 20px;border:1px dashed var(--rule);border-radius:12px;
background:var(--surface-subtle);text-align:center;display:grid;gap:6px;justify-items:center}
.or-empty strong{font-size:14.5px;color:var(--ink)}
.or-empty p{margin:0;font-size:13px;color:var(--muted);max-width:46ch}
.or-balance-card{padding:24px;border:1px solid var(--rule);border-radius:var(--radius);
background:var(--panel);box-shadow:var(--shadow);display:grid;gap:14px;
animation:cf-rise .44s var(--ease) both}
.or-balance-card.admin-covered{border-color:var(--ok-line)}
.or-figure{margin:0;font-family:var(--serif);font-size:clamp(34px,4vw,44px);font-weight:500;
line-height:1.08;letter-spacing:-.03em;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.or-figure-sub{margin:-8px 0 0;font-size:13px;color:var(--muted)}
.or-hold-note{margin:0;padding:10px 12px;border-radius:10px;border:1px solid var(--warn-line);
background:var(--warn-bg);color:var(--warn);font-size:12.5px;line-height:1.55}
.or-topup-btn{width:100%;min-height:44px;justify-content:center}
.or-meta{display:grid;gap:10px;margin:2px 0 0;padding-top:14px;
border-top:1px solid var(--rule-soft)}
.or-meta div{display:flex;justify-content:space-between;align-items:baseline;gap:12px;min-width:0}
.or-meta dt{font-size:12.5px;color:var(--muted);flex:none}
.or-meta dd{margin:0;font-size:12.5px;font-weight:600;text-align:right;overflow-wrap:anywhere;
font-variant-numeric:tabular-nums}
.or-trust{padding:20px 22px;border:1px solid var(--rule);border-radius:var(--radius);
background:var(--surface-subtle);display:grid;gap:10px}
.or-trust h3{margin:0;font-size:13.5px;font-weight:650;color:var(--ink)}
.or-trust ul{margin:0;padding-left:18px;display:grid;gap:8px;font-size:12.5px;line-height:1.65;
color:var(--muted)}
.or-details{border:1px solid var(--rule);border-radius:var(--radius);background:var(--panel)}
.or-details>summary{padding:16px 20px;font-size:13.5px;font-weight:600;cursor:pointer}
.or-details[open]>summary{border-bottom:1px solid var(--rule-soft)}
.or-details-body{padding:14px 20px 18px;display:grid;gap:10px;font-size:13px;line-height:1.7;
color:var(--muted)}
.or-details-body p{margin:0}
.or-details-body strong{color:var(--ink)}
.or-more-models{margin-top:4px;border:1px solid var(--rule-soft);border-radius:12px;
background:var(--surface-subtle)}
.or-more-models>summary{padding:12px 16px;font-size:13px;font-weight:600;cursor:pointer}
.or-more-models[open]>summary{border-bottom:1px solid var(--rule-soft)}
.or-more-models .or-sheet{border:0;border-radius:0 0 12px 12px}
@media(max-width:960px){.or-grid{grid-template-columns:minmax(0,1fr)}
.or-rail{position:static}}
@media(max-width:760px){.or-cmd-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:640px){.or-card,.or-balance-card,.or-issued{padding:20px 16px}
.or-head .btn{min-height:44px}
.or-code-bar{padding:10px 12px}
.or-code-box pre{padding:12px 14px}
.or-copy{min-height:44px;padding:8px 14px;font-size:13px}
.or-callout{padding:14px 14px}
.or-stats{grid-template-columns:minmax(0,1fr)}
.or-key-actions{align-items:stretch}
.or-key-actions form,.or-key-actions .btn{width:100%}
.or-table{min-width:380px}
.or-table.or-receipt-table{min-width:540px}
.or-table th,.or-table td{padding:10px 10px}
.or-group-head{padding:12px 14px}
.or-group-right{width:100%;justify-content:space-between;margin-left:0}
.or-group-right .or-billing-detail{justify-items:start;text-align:left}}
@media(prefers-reduced-motion:reduce){.or-entry,.or-issued,.or-card,.or-balance-card{
animation:none!important}}
"""


def _is_admin_covered(cfg: Any, account: Optional[Mapping[str, Any]]) -> bool:
    admin_id = getattr(cfg, "openrouter_admin_account_id", "") or ""
    return bool(account and admin_id and account.get("id") == admin_id
                and account.get("role") == "admin")


def _account_state(store: Any, owner: str) -> tuple[Optional[bool], Decimal]:
    """Read key presence (never hash/secret) and fractional-cent carry safely."""
    lock = getattr(store, "_lock", None)
    conn = getattr(store, "_conn", None)
    if lock is None or conn is None:
        return None, Decimal(0)
    try:
        with lock:
            row = conn.execute(
                "SELECT token_hash IS NOT NULL, remainder_usd "
                "FROM openrouter_accounts WHERE account_id=?",
                (owner,),
            ).fetchone()
    except Exception:
        return None, Decimal(0)
    if row is None:
        return False, Decimal(0)
    try:
        carry = Decimal(str(row[1] or "0"))
    except Exception:
        carry = Decimal(0)
    return bool(row[0]), carry


def _usd_exact(amount: Decimal) -> str:
    """Format exact Decimal USD without scientific notation and with at least 2 decimals."""
    sign = "-" if amount < 0 else ""
    normalized = format(abs(amount).normalize(), "f")
    if normalized == "0":
        return "$0.00"
    if "." not in normalized:
        return f"{sign}${int(normalized):,}.00"
    whole, frac = normalized.split(".", 1)
    if len(frac) < 2:
        frac = frac.ljust(2, "0")
    return f"{sign}${int(whole):,}.{frac}"


def _usd(amount: Decimal, *, max_decimals: Optional[int] = None) -> str:
    """Format USD cleanly for UI display while keeping sub-cent values readable."""
    if amount == 0:
        return "$0.00"
    sign = "-" if amount < 0 else ""
    abs_amt = abs(amount)
    if max_decimals is None:
        if abs_amt >= Decimal("1"):
            max_decimals = 2
        elif abs_amt >= Decimal("0.01"):
            max_decimals = 4
        else:
            max_decimals = 6
    if max_decimals >= 6 and abs_amt < Decimal("0.000001"):
        return "<$0.000001" if amount > 0 else ">-$0.000001"
    quant = Decimal(10) ** -max_decimals
    rounded = abs_amt.quantize(quant, rounding=ROUND_HALF_UP)
    if rounded == 0 and abs_amt > 0:
        return f"<${format(quant, 'f')}" if amount > 0 else f">-${format(quant, 'f')}"
    text = format(rounded, "f")
    if "." in text:
        whole, frac = text.split(".", 1)
        frac = frac.rstrip("0")
        if len(frac) < 2:
            frac = frac.ljust(2, "0")
        return f"{sign}${int(whole):,}.{frac}"
    return f"{sign}${int(text):,}.00"


def _usd_html(amount: Decimal, *, max_decimals: Optional[int] = None) -> str:
    """Render USD with full exact precision in a title tooltip when rounded."""
    shown = _usd(amount, max_decimals=max_decimals)
    exact = _usd_exact(amount)
    if shown == exact:
        return escape(shown)
    return f'<span title="{escape(exact, quote=True)}">{escape(shown)}</span>'


def _rate_usd(amount: Decimal) -> str:
    """Format a per-million-token USD price ceiling compactly."""
    normalized = format(amount.normalize(), "f")
    if "." in normalized:
        whole, frac = normalized.split(".", 1)
        if len(frac) == 1:
            return f"${whole}.{frac}0"
    return f"${normalized}"


def _utc_moment(ts: Any) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _utc_time(ts: Any) -> str:
    moment = _utc_moment(ts)
    if moment is None:
        return "—"
    iso = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    text = moment.strftime("%Y-%m-%d %H:%M UTC")
    return f'<time data-local="datetime" datetime="{iso}" title="{text}">{text}</time>'


def _code_box(title_en: str, title_zh: str, content: str, *,
              copy_en: str = "Copy", copy_zh: str = "复制",
              featured: bool = False, box_id: str = "", span: bool = False) -> str:
    classes = ["or-code-box"]
    if featured:
        classes.append("featured")
    if span:
        classes.append("or-cmd-span")
    id_attr = f' id="{escape(box_id, quote=True)}"' if box_id else ""
    desc_attr = f' aria-describedby="{escape(box_id, quote=True)}"' if box_id else ""
    return (
        f'<div class="{" ".join(classes)}" data-code-box>'
        f'<div class="or-code-bar"><span class="or-code-title"{id_attr}>'
        + label(title_en, title_zh, inline=True)
        + '</span><button type="button" class="btn quiet '
        f'or-copy" data-copy-code{desc_attr} hidden>'
        + label(copy_en, copy_zh, inline=True)
        + "</button></div>"
        + "<pre><code>"
        + escape(content)
        + "</code></pre></div>"
    )


def entry(cfg: Any, account: Optional[Mapping[str, Any]], store: Any) -> str:
    """Account-dashboard entry card linking signed-in holders to /account/openrouter."""
    if not getattr(cfg, "openrouter_models", "") or getattr(cfg, "broker_only", False) is True:
        return ""
    covered = _is_admin_covered(cfg, account)
    has_key: Optional[bool] = None
    if account is not None:
        has_key, _ = _account_state(store, account["id"])
    pricing_badge = (
        '<span class="pill ok">'
        + label("Admin covered · $0.00 Fleet charge", "管理员覆盖 · Fleet 扣费 $0.00", inline=True)
        + "</span>"
        if covered
        else '<span class="pill">'
        + label("OpenRouter + 5% · Fleet credit", "OpenRouter + 5% · Fleet 余额", inline=True)
        + "</span>"
    )
    key_badge = (
        '<span class="pill assigned">'
        + label("Key active", "密钥已启用", inline=True)
        + "</span>"
        if has_key
        else ""
    )
    topup = (
        '<a class="or-link" href="/account/topup">'
        + label("Add Fleet credit", "充值 Fleet 余额", inline=True)
        + "</a>"
        if not covered and wallet_routes.enabled(cfg)
        else ""
    )
    return (
        '<section class="or-entry" id="openrouter">'
        '<div class="or-entry-top">'
        '<p class="or-eyebrow">OPENROUTER · /openrouter</p>'
        f'<div class="or-badges">{pricing_badge}{key_badge}</div></div>'
        "<h2>"
        + label(
            "OpenRouter models in local Claude Code",
            "在本地 Claude Code 中使用 OpenRouter 模型",
            inline=True,
        )
        + "</h2><p>"
        + label(
            "Use compatible OpenRouter models directly from your computer with a personal Fleet "
            "key—no slot or Claude subscription required. CLI 0.2.41+ accepts exact model IDs and "
            "standard OpenRouter model page URLs with --model, verifies without inference via "
            "--check, shows recent and suggested models in /model, defaults fresh sessions to "
            "bypassPermissions (--permission-mode auto for auto mode), and uses "
            "ccfleet openrouter-images for compatible image inputs.",
            "使用个人 Fleet 密钥在本机直接调用兼容的 OpenRouter 模型，无需槽位或 Claude 订阅。"
            "CLI 0.2.41+ 支持用 --model 传入精确模型 ID 或标准 OpenRouter 模型页链接，可通过 "
            "--check 无推理校验，在 /model 中展示最近与推荐模型，新建会话默认使用 "
            "bypassPermissions（加 --permission-mode auto 切换 auto 模式），并可用 "
            "ccfleet openrouter-images 启用兼容的图片输入。",
            inline=True,
        )
        + '</p><div class="or-entry-actions">'
        '<a class="btn" href="' + PAGE + '">'
        + label("OpenRouter models & usage", "OpenRouter 模型与用量", inline=True)
        + f"</a>{topup}</div></section>"
    )


def _signed_out_page(cfg: Any) -> usersite.Outcome:
    api_base = (getattr(cfg, "public_url", "") or "https://ccfleet.io").rstrip("/") + "/openrouter"
    code_base = f"<code>{escape(api_base)}</code>"
    body = (
        f'<div class="card door">{usersite.MARK}<h1>'
        + label("Sign in for OpenRouter", "登录以使用 OpenRouter", inline=True)
        + "</h1><p>"
        + bi(
            "Use local Claude Code with compatible OpenRouter models through your own personal "
            f"Fleet credential at {code_base}—no slot or Claude subscription required. "
            "In CLI 0.2.41+, pass exact model IDs or standard OpenRouter model page URLs with "
            "<code>--model</code>, verify without inference via <code>--check</code>, and enter "
            "your key once per computer so Fleet saves it in an owner-only file. Regular accounts "
            "pay actual OpenRouter cost plus 5% from their Fleet wallet; the designated owner "
            "admin has a $0.00 Fleet wallet charge. The "
            "shared provider key stays on the controller.",
            "通过你自己的个人 Fleet 密钥在本地 Claude "
            "Code 中使用兼容的 OpenRouter 模型，接口地址为 "
            f"{code_base}，无需槽位或 Claude 订阅。在 CLI 0.2.41+ 中，可用 <code>--model</code> "
            "传入精确模型 ID 或标准 OpenRouter 模型页链接，通过 <code>--check</code> 无推理校验，"
            "每台电脑只需输入一次密钥即可由 Fleet "
            "保存在仅限本人可读的文件中。普通账户按 OpenRouter "
            "实际用量费加 5% 从 Fleet 余额扣费，指定的管理员账户 Fleet 余额扣费 $0.00；"
            "共享上游服务商密钥始终留在控制器端。",
            inline=True,
        )
        + '</p><div class="sign-in-action">'
        '<a class="btn primary big" href="/auth/google/start?next=/account/openrouter">'
        + label("Continue with Google", "使用 Google 登录", inline=True)
        + '</a></div><p class="muted small">'
        '<a href="/docs/library/docs/public-gateway.html#openrouter">'
        + label("Read how OpenRouter works on Fleet", "查看 Fleet OpenRouter 使用说明", inline=True)
        + "</a></p></div>"
    )
    return usersite.Outcome(200, body=usersite._shell("OpenRouter", body, door=True))


def _model_rows(ordered_models: list[str], recent_set: set[str],
                models: Mapping[str, tuple[Decimal, Decimal]],
                *, labelled_by: str = "") -> str:
    rows = []
    for idx, slug in enumerate(ordered_models):
        rates = models.get(slug)
        tags = ""
        if idx == 0:
            if slug in recent_set:
                tags += (
                    '<span class="or-tag default">'
                    + label("Last used · Default", "上次使用 · 默认", inline=True)
                    + "</span>"
                )
            else:
                tags += (
                    '<span class="or-tag default">'
                    + label("Default", "默认", inline=True)
                    + "</span>"
                )
        elif slug in recent_set:
            tags += (
                '<span class="or-tag recent">'
                + label("Recent", "最近使用", inline=True)
                + "</span>"
            )
        if slug not in recent_set:
            tags += (
                '<span class="or-tag">'
                + label("Suggested", "推荐", inline=True)
                + "</span>"
            )
        if slug in IMAGE_CONTEXT:
            tags += (
                '<span class="or-tag">'
                + label("Images", "支持图片", inline=True)
                + "</span>"
            )
        if rates is None:
            ceiling = label("OpenRouter live pricing", "OpenRouter 实时计费", inline=True)
        else:
            prompt, completion = rates
            if prompt == 0 and completion == 0:
                ceiling = label("Free ($0)", "免费 ($0)", inline=True)
            else:
                ceiling = (
                    label("In ≤ ", "输入 ≤ ", inline=True)
                    + _rate_usd(prompt)
                    + " · "
                    + label("Out ≤ ", "输出 ≤ ", inline=True)
                    + _rate_usd(completion)
                )
        rows.append(
            '<tr><td><div class="or-model-cell"><code>'
            + escape(slug)
            + f"</code>{tags}</div></td>"
            + f'<td class="num">{ceiling}</td></tr>'
        )
    region_attr = (
        f' role="region" tabindex="0" aria-labelledby="{escape(labelled_by, quote=True)}"'
        if labelled_by
        else ' role="region" tabindex="0"'
    )
    return (
        f'<div class="or-sheet"{region_attr}><table class="or-table"><thead><tr><th scope="col">'
        + label("Model ID", "模型 ID", inline=True)
        + '</th><th scope="col" class="num">'
        + label("Provider ceiling / 1M tokens", "服务商上限 / 1M tokens", inline=True)
        + "</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _receipt_table(receipts: list[dict[str, Any]]) -> str:
    rows = []
    for row in receipts:
        cost = row["cost_usd"]
        state = row["state"]
        if cost is None:
            if state == "released":
                badge = (
                    '<span class="pill disabled">'
                    + label("Released", "已解除预留", inline=True)
                    + "</span>"
                )
                billing = (
                    '<div class="or-billing-detail"><strong>$0.00</strong><small>'
                    + label("Hold released", "预留已退回", inline=True)
                    + "</small></div>"
                )
            else:
                badge = (
                    '<span class="pill warn">'
                    + label("Reserved", "已预留", inline=True)
                    + "</span>"
                )
                if row["wallet_exempt"]:
                    billing = (
                        '<div class="or-billing-detail"><strong>$0.00</strong><small>'
                        + label("Admin covered · pending", "管理员覆盖 · 结算中", inline=True)
                        + "</small></div>"
                    )
                else:
                    hold_txt = wallet.display(row["hold_cents"])
                    billing = (
                        '<div class="or-billing-detail"><strong>'
                        + label("Reserved ", "已预留 ", inline=True)
                        + hold_txt
                        + "</strong><small>"
                        + label("Awaiting final cost", "等待最终费用结算", inline=True)
                        + "</small></div>"
                    )
        elif row["wallet_exempt"]:
            cost_fmt = _usd_html(Decimal(cost))
            badge = (
                '<span class="pill ok">'
                + label("Settled", "已结算", inline=True)
                + "</span>"
            )
            billing = (
                '<div class="or-billing-detail"><strong>$0.00</strong><small>'
                + label("Usage ", "用量费 ", inline=True)
                + cost_fmt
                + " · "
                + label("Admin covered", "管理员覆盖", inline=True)
                + "</small></div>"
            )
        else:
            cost_dec = Decimal(cost)
            fee_dec = Decimal(row["fee_usd"])
            total_dec = cost_dec + fee_dec
            sub_dec = 2 if total_dec >= Decimal("1") else None
            badge = (
                '<span class="pill ok">'
                + label("Settled", "已结算", inline=True)
                + "</span>"
            )
            billing = (
                '<div class="or-billing-detail"><strong>'
                + _usd_html(total_dec)
                + "</strong><small>"
                + label("Usage ", "用量费 ", inline=True)
                + _usd_html(cost_dec, max_decimals=sub_dec)
                + " + "
                + label("5% fee ", "5% 服务费 ", inline=True)
                + _usd_html(fee_dec, max_decimals=sub_dec)
                + "</small></div>"
            )
        rows.append(
            '<tr><td class="or-col-time">'
            + _utc_time(row.get("created_at"))
            + '</td><td class="or-col-req"><code class="or-req-id">'
            + escape(row["id"])
            + '</code></td><td class="or-col-status">'
            + badge
            + '</td><td class="num or-col-charge">'
            + billing
            + "</td></tr>"
        )
    return (
        '<div class="or-sheet"><table class="or-table or-receipt-table"><thead><tr>'
        '<th scope="col">'
        + label("Time", "时间", inline=True)
        + '</th><th scope="col">'
        + label("Request", "请求 ID", inline=True)
        + '</th><th scope="col">'
        + label("Status", "状态", inline=True)
        + '</th><th scope="col" class="num">'
        + label("Charge", "费用", inline=True)
        + "</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _overview_from_receipts(receipts: list[dict[str, Any]]) -> dict[str, Any]:
    """Fallback overview builder when a minimal store only exposes openrouter_receipts()."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    settled_count = 0
    pending_count = 0
    released_count = 0
    upstream_cost_usd = Decimal(0)
    fee_usd = Decimal(0)
    wallet_debited_cents = 0
    pending_hold_cents = 0
    for row in receipts:
        state = row["state"]
        exempt = bool(row["wallet_exempt"])
        debit_c = int(row.get("debit_cents") or 0)
        hold_c = int(row.get("hold_cents") or 0)
        cost_dec = Decimal(row["cost_usd"]) if row.get("cost_usd") is not None else None
        fee_dec = (
            Decimal(row["fee_usd"])
            if cost_dec is not None and not exempt and row.get("fee_usd") is not None
            else Decimal(0)
        )
        if state == "settled":
            settled_count += 1
            if not exempt:
                wallet_debited_cents += debit_c
        elif state in ("held", "submitted"):
            pending_count += 1
            if not exempt:
                pending_hold_cents += hold_c
        elif state == "released":
            released_count += 1
        if cost_dec is not None:
            upstream_cost_usd += cost_dec
            if not exempt:
                fee_usd += fee_dec
        created = row.get("created_at")
        moment = _utc_moment(created)
        day = moment.strftime("%Y-%m-%d") if moment is not None else "—"
        key = (day, row["model"])
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "day": day,
                "model": row["model"],
                "count": 0,
                "settled_count": 0,
                "pending_count": 0,
                "released_count": 0,
                "exempt_count": 0,
                "usage_usd": Decimal(0),
                "paid_usage_usd": Decimal(0),
                "fee_usd": Decimal(0),
                "debit_cents": 0,
                "hold_cents": 0,
                "first_at": created,
                "last_at": created,
                "receipts": [],
            }
            grouped[key] = bucket
        bucket["count"] += 1
        if state == "settled":
            bucket["settled_count"] += 1
            if not exempt:
                bucket["debit_cents"] += debit_c
        elif state in ("held", "submitted"):
            bucket["pending_count"] += 1
            if not exempt:
                bucket["hold_cents"] += hold_c
        elif state == "released":
            bucket["released_count"] += 1
        if exempt:
            bucket["exempt_count"] += 1
        if cost_dec is not None:
            bucket["usage_usd"] += cost_dec
            if not exempt:
                bucket["paid_usage_usd"] += cost_dec
                bucket["fee_usd"] += fee_dec
        if created is not None:
            if bucket["first_at"] is None or created < bucket["first_at"]:
                bucket["first_at"] = created
            if bucket["last_at"] is None or created > bucket["last_at"]:
                bucket["last_at"] = created
        bucket["receipts"].append(row)
    groups = list(grouped.values())
    return {
        "summary": {
            "total_requests": len(receipts),
            "settled_count": settled_count,
            "pending_count": pending_count,
            "released_count": released_count,
            "upstream_cost_usd": upstream_cost_usd,
            "fee_usd": fee_usd,
            "wallet_debited_cents": wallet_debited_cents,
            "pending_hold_cents": pending_hold_cents,
        },
        "groups": groups,
        "total_groups": len(groups),
        "recent_receipts": receipts,
    }


def _receipt_groups(
    groups: list[dict[str, Any]], *, total_requests: int, total_groups: int
) -> str:
    """Render daily-by-model rollups with expandable recent individual receipts."""
    blocks = []
    auto_open_first = total_requests <= 5
    for idx, group in enumerate(groups):
        day = group["day"]
        model = group["model"]
        count = int(group["count"])
        settled_n = int(group["settled_count"])
        pending_n = int(group["pending_count"])
        released_n = int(group["released_count"])
        exempt_n = int(group["exempt_count"])
        usage_usd = Decimal(group["usage_usd"])
        paid_usage_usd = Decimal(group["paid_usage_usd"])
        fee_usd = Decimal(group["fee_usd"])
        hold_cents = int(group.get("hold_cents") or 0)
        all_exempt = exempt_n == count
        items = group.get("receipts") or []

        first_m = _utc_moment(group.get("first_at"))
        last_m = _utc_moment(group.get("last_at"))
        if count == 1 and last_m is not None:
            span_html = _utc_time(group.get("last_at"))
        elif first_m is not None and last_m is not None:
            first_t = first_m.strftime("%H:%M")
            last_t = last_m.strftime("%H:%M")
            span_text = f"{first_t}–{last_t} UTC" if first_t != last_t else f"{last_t} UTC"
            span_html = f"<span>{escape(span_text)}</span>"
        else:
            span_html = "<span>—</span>"

        pills = []
        if settled_n == count:
            pills.append(
                '<span class="pill ok">'
                + label("Settled", "已结算", inline=True)
                + "</span>"
            )
        else:
            if settled_n:
                pills.append(
                    '<span class="pill ok">'
                    + label(f"{settled_n:,} settled", f"{settled_n:,} 已结算", inline=True)
                    + "</span>"
                )
            if pending_n:
                pills.append(
                    '<span class="pill warn">'
                    + label(f"{pending_n:,} reserved", f"{pending_n:,} 已预留", inline=True)
                    + "</span>"
                )
            if released_n:
                pills.append(
                    '<span class="pill disabled">'
                    + label(f"{released_n:,} released", f"{released_n:,} 已解除", inline=True)
                    + "</span>"
                )

        if all_exempt:
            if settled_n:
                sub_html = (
                    label("Usage ", "用量费 ", inline=True)
                    + _usd_html(usage_usd)
                    + " · "
                    + label("Admin covered", "管理员覆盖", inline=True)
                )
            elif pending_n:
                sub_html = label("Admin covered · pending", "管理员覆盖 · 结算中", inline=True)
            else:
                sub_html = label("Hold released", "预留已退回", inline=True)
            charge_html = (
                '<div class="or-billing-detail"><strong>$0.00</strong>'
                f"<small>{sub_html}</small></div>"
            )
        elif settled_n:
            billed_total = paid_usage_usd + fee_usd
            sub_dec = 2 if billed_total >= Decimal("1") else None
            if exempt_n == 0:
                sub_html = (
                    label("Usage ", "用量费 ", inline=True)
                    + _usd_html(usage_usd, max_decimals=sub_dec)
                    + " + "
                    + label("5% fee ", "5% 服务费 ", inline=True)
                    + _usd_html(fee_usd, max_decimals=sub_dec)
                )
            else:
                sub_html = (
                    label("Usage ", "用量费 ", inline=True)
                    + _usd_html(usage_usd, max_decimals=sub_dec)
                    + " · "
                    + label("Billed ", "计费 ", inline=True)
                    + _usd_html(paid_usage_usd, max_decimals=sub_dec)
                    + " + "
                    + label("5% fee ", "5% 服务费 ", inline=True)
                    + _usd_html(fee_usd, max_decimals=sub_dec)
                )
            if hold_cents:
                sub_html += (
                    " · "
                    + label("Reserved ", "已预留 ", inline=True)
                    + wallet.display(hold_cents)
                )
            charge_html = (
                f'<div class="or-billing-detail"><strong>{_usd_html(billed_total)}'
                f"</strong><small>{sub_html}</small></div>"
            )
        elif pending_n:
            charge_html = (
                '<div class="or-billing-detail"><strong>'
                + label("Reserved ", "已预留 ", inline=True)
                + wallet.display(hold_cents)
                + "</strong><small>"
                + label("Awaiting final cost", "等待最终费用结算", inline=True)
                + "</small></div>"
            )
        else:
            charge_html = (
                '<div class="or-billing-detail"><strong>$0.00</strong><small>'
                + label("Hold released", "预留已退回", inline=True)
                + "</small></div>"
            )

        day_label = f"{day} UTC" if day != "—" else "—"
        count_tag = label(
            f"{count:,} request" if count == 1 else f"{count:,} requests",
            f"{count:,} 次请求",
            inline=True,
        )
        summary_tag = (
            ""
            if items
            else '<span class="or-tag">'
            + label("Summary", "汇总", inline=True)
            + "</span>"
        )
        head_inner = (
            '<div class="or-group-main">'
            '<div class="or-group-top">'
            f'<span class="or-group-day">{escape(day_label)}</span>'
            f"<code>{escape(model)}</code>"
            f'<span class="or-tag">{count_tag}</span>'
            f"{summary_tag}"
            "</div>"
            '<div class="or-group-meta">'
            f"{span_html}{''.join(pills)}"
            "</div></div>"
            '<div class="or-group-right">'
            f"{charge_html}"
        )
        if items:
            open_attr = " open" if (auto_open_first and idx == 0) else ""
            partial_note = ""
            if len(items) < count:
                partial_note = (
                    '<p class="or-group-note">'
                    + label(
                        f"Showing the {len(items):,} most recent requests out of {count:,} "
                        f"in this group; group totals above include all {count:,}.",
                        f"以下仅显示本组最近 {len(items):,} 条明细（共 {count:,} 条请求）；"
                        f"上方汇总已包含全部 {count:,} 条。",
                        inline=True,
                    )
                    + "</p>"
                )
            blocks.append(
                f'<details class="or-usage-group"{open_attr}>'
                '<summary class="or-group-head">'
                + head_inner
                + '<span class="or-group-chevron" aria-hidden="true">▸</span>'
                "</div></summary>"
                f'<div class="or-group-body">{partial_note}{_receipt_table(items)}</div>'
                "</details>"
            )
        else:
            blocks.append(
                '<div class="or-usage-group">'
                '<div class="or-group-head or-group-head-static">'
                + head_inner
                + "</div></div></div>"
            )

    more_note = ""
    if total_groups > len(groups):
        more_note = (
            '<p class="or-note">'
            + label(
                f"Showing the {len(groups):,} most recent daily model groups out of "
                f"{total_groups:,}; the totals above include all {total_requests:,} requests.",
                f"当前展示最近 {len(groups):,} 个按日模型分组（共 {total_groups:,} 组）；"
                f"上方总计已包含全部 {total_requests:,} 条请求。",
                inline=True,
            )
            + "</p>"
        )
    return '<div class="or-usage-groups">' + "".join(blocks) + "</div>" + more_note


def page(service: Any, cfg: Any, account: Optional[Mapping[str, Any]],
         session_id: str, *, issued: Optional[str] = None) -> usersite.Outcome:
    if not service.models:
        return usersite.not_found()
    if account is None:
        return _signed_out_page(cfg)

    owner = account["id"]
    csrf = escape(usersite.csrf_for(session_id, cfg.cookie_secret), quote=True)
    covered = service.admin_covered(account)
    has_key, carry = _account_state(service.store, owner)
    if issued:
        has_key = True

    balance_cents = service.store.wallet_balance(owner)
    balance = wallet.display(balance_cents)
    overview_fn = getattr(service.store, "openrouter_usage_overview", None)
    if callable(overview_fn):
        overview = overview_fn(owner)
    else:
        overview = _overview_from_receipts(service.store.openrouter_receipts(owner))
    summary = overview["summary"]
    groups = overview["groups"]
    total_groups = int(overview["total_groups"])
    recent_receipts = overview["recent_receipts"]

    recent_models = service.store.openrouter_recent_models(owner, None)
    recent_set = set(recent_models)
    ordered_models = list(dict.fromkeys([*recent_models, *service.models]))
    default_model = ordered_models[0]
    example_model = ordered_models[1] if len(ordered_models) > 1 else ordered_models[0]
    api_base = (getattr(cfg, "public_url", "") or "https://ccfleet.io").rstrip("/") + "/openrouter"
    has_paid_models = any(p > 0 or c > 0 for p, c in service.models.values())

    total_requests = int(summary["total_requests"])
    settled_count = int(summary["settled_count"])
    upstream_total = Decimal(summary["upstream_cost_usd"])
    wallet_debited_cents = int(summary["wallet_debited_cents"])
    pending_hold_cents = int(summary["pending_hold_cents"])

    def _action_form(action: str, en: str, zh: str, btn_cls: str) -> str:
        req_id = secrets.token_urlsafe(18)
        return (
            f'<form method="post" action="{PAGE}/{action}">'
            f'<input type="hidden" name="csrf" value="{csrf}">'
            f'<input type="hidden" name="request_id" value="{req_id}">'
            f'<button class="btn {btn_cls}" type="submit">'
            + label(en, zh, inline=True)
            + "</button></form>"
        )

    nav = usersite._account_nav(
        PAGE,
        monthly=usersite._monthly_management(service.store, cfg, account),
        openrouter=True,
        home_macs=usersite._home_macs_nav(cfg, account),
    )

    # One-time credential reveal banner (key appears EXACTLY ONCE in the HTML body).
    issued_banner = ""
    if issued:
        issued_banner = (
            '<section class="or-issued" role="status" aria-live="polite">'
            '<div class="or-issued-head">'
            '<span class="pill ok">'
            + label("Shown once", "仅显示一次", inline=True)
            + "</span><h2>"
            + label("Save your private Fleet key now", "请立即保存你的个人 Fleet 密钥", inline=True)
            + "</h2></div><p>"
            + label(
                "This key is shown once on this non-cached page. Refreshing or leaving this "
                "page hides it while keeping the key valid. Any previous OpenRouter key for "
                "this account has already been replaced.",
                "此密钥仅在本次不缓存的页面中显示一次。刷新或离开此页面后会隐藏密钥，但密钥仍然有效。"
                "此账户先前的 OpenRouter 密钥已立即失效。",
                inline=True,
            )
            + "</p>"
            + _code_box(
                "Private Fleet OpenRouter key · Shown once",
                "个人 Fleet OpenRouter 密钥 · 仅显示一次",
                issued,
                copy_en="Copy key",
                copy_zh="复制密钥",
                box_id="or-issued-key",
            )
            + '<p class="or-note">'
            + bi(
                "Next: run <code>ccfleet update</code>, then <code>ccfleet openrouter</code> "
                "in your project and enter this personal Fleet key once at the hidden prompt. "
                "Fleet verifies it and saves it in an owner-only file so subsequent sessions "
                "and <code>--check</code> reuse it automatically. "
                "<code>CCFLEET_OPENROUTER_TOKEN</code> overrides the saved key for that "
                "process only.",
                "下一步：先运行 <code>ccfleet update</code>，再在项目目录运行 "
                "<code>ccfleet openrouter</code> 并在隐藏提示中输入一次此个人 Fleet 密钥。"
                "Fleet 验证后会将其保存在仅限本人可读的文件中，后续会话和 "
                "<code>--check</code> 会自动复用。<code>CCFLEET_OPENROUTER_TOKEN</code> "
                "仅覆盖当前单次进程。",
                inline=True,
            )
            + "</p></section>"
        )

    # Credential management card
    if issued:
        key_pill = (
            '<span class="pill ok">'
            + label("New key issued", "已生成新密钥", inline=True)
            + "</span>"
        )
    elif has_key is True:
        key_pill = (
            '<span class="pill assigned">'
            + label("Active key on file", "密钥已启用", inline=True)
            + "</span>"
        )
    elif has_key is False:
        key_pill = (
            '<span class="pill disabled">'
            + label("No active key", "尚无有效密钥", inline=True)
            + "</span>"
        )
    else:
        key_pill = ""

    create_en = (
        "Rotate key (replace previous)" if has_key else "Issue a private Fleet key"
    )
    create_zh = "更换密钥（替换旧密钥）" if has_key else "生成个人 Fleet 密钥"
    key_hint = (
        '<p class="or-note">'
        + label(
            "Fleet stores only a SHA-256 hash of your key. If you misplaced it, rotate to "
            "issue a replacement key immediately.",
            "Fleet 仅保存密钥的 SHA-256 哈希。如遗失，请直接更换以立即生成新密钥。",
            inline=True,
        )
        + "</p>"
        if has_key and not issued
        else ""
    )

    code_base = f"<code>{escape(api_base)}</code>"
    local_vs_revoke = (
        '<p class="or-note">'
        + bi(
            "Local removal vs. revocation: <code>ccfleet openrouter --forget-key</code> "
            "removes only the saved owner-only file on that computer. Revoking or rotating "
            "on this page is a separate server-side action; if a saved key is revoked, an "
            "interactive terminal prompts for a replacement automatically.",
            "删除本地副本与撤销密钥相互独立：<code>ccfleet openrouter --forget-key</code> "
            "只删除该电脑上仅限本人可读的本地文件；在此页面撤销或更换会立即令旧密钥在服务端失效。"
            "在交互式终端中遇到已撤销的本地密钥时，CLI 会自动提示输入新密钥替换。",
            inline=True,
        )
        + "</p>"
    )
    credential_card = (
        '<section class="or-card" id="openrouter-key">'
        '<div class="or-card-head"><h2>'
        + label("Private Fleet credential", "个人 Fleet 密钥", inline=True)
        + f"</h2>{key_pill}</div>"
        '<p class="or-card-sub">'
        + bi(
            f"Each signed-in user gets a personal credential scoped strictly to {code_base}. "
            "The shared upstream OpenRouter provider key stays on the controller and is never "
            "sent to your browser or computer. This key cannot access Claude slots.",
            f"每位登录用户都有独立的个人密钥，仅限访问 {code_base}。"
            "共享的上游 OpenRouter 服务商密钥始终留在控制器端，绝不会发送到你的浏览器或电脑。"
            "此密钥无法访问 Claude 槽位。",
            inline=True,
        )
        + '</p><div class="or-key-actions">'
        + _action_form("create", create_en, create_zh, "primary")
        + _action_form("revoke", "Revoke access", "撤销密钥", "or-btn-revoke")
        + f"</div>{key_hint}{local_vs_revoke}</section>"
    )

    # CLI 0.2.41+ Project Launch & OpenRouter Model Discovery card
    flash_pro_window = set(ordered_models) <= {
        "deepseek/deepseek-v4.1-flash",
        "deepseek/deepseek-v4-pro",
    }
    cli_card = (
        '<section class="or-card" id="openrouter-cli">'
        '<div class="or-card-head"><h2>'
        + label("Run in local Claude Code", "在本机 Claude Code 中运行", inline=True)
        + '</h2><span class="or-tag default">CLI 0.2.41+</span></div>'
        '<p class="or-card-sub">'
        + bi(
            "No slot or Claude subscription needed. Enter your personal Fleet key once per "
            "computer—Fleet verifies it and saves it in an owner-only file so subsequent "
            "sessions and <code>--check</code> reuse it. <code>CCFLEET_OPENROUTER_TOKEN</code> "
            "overrides the saved key for that process only. Commands never include your key.",
            "无需槽位或 Claude 订阅。每台电脑只需输入一次个人 Fleet 密钥，Fleet 验证后会将其保存在"
            "仅限本人可读的文件中，后续会话与 <code>--check</code> 会自动复用。"
            "<code>CCFLEET_OPENROUTER_TOKEN</code> 仅覆盖当前单次进程，命令中绝不包含密钥。",
            inline=True,
        )
        + '</p><ol class="or-steps">'
        '<li class="or-step"><h3>'
        + label(
            "Update to signed stable CLI 0.2.41+",
            "升级至签名稳定版 CLI 0.2.41+",
            inline=True,
        )
        + "</h3>"
        + _code_box(
            "Terminal · Upgrade CLI",
            "终端 · 升级 CLI",
            "ccfleet update",
            box_id="or-cmd-update",
        )
        + '<p class="or-note">'
        + bi(
            "CLI <code>0.2.41</code> adds OpenRouter model discovery so <code>--model</code> "
            "accepts both exact model IDs and standard OpenRouter model page URLs, while "
            "<code>--check</code> verifies availability without inference. Also includes saved "
            "owner-only credentials and the verified 1,048,576-token Flash/Pro window "
            "(<code>0.2.26+</code>), default native <code>bypassPermissions</code> "
            "(<code>0.2.27+</code>), and <code>ccfleet openrouter-images</code> for compatible "
            "images (<code>0.2.30+</code>).",
            "CLI <code>0.2.41</code> 新增 OpenRouter 模型发现，<code>--model</code> 同时接受"
            "精确模型 ID 与标准 OpenRouter 模型页链接，<code>--check</code> 可无推理校验可用性。"
            "同时包含每台电脑私有保存密钥与 Flash/Pro 经验证的 1,048,576 token 上下文窗口"
            "（<code>0.2.26+</code>）、默认原生 <code>"
            "bypassPermissions</code>（<code>0.2.27+</code>）"
            "以及供兼容图片模型使用的 <code>ccfleet "
            "openrouter-images</code>（<code>0.2.30+</code>）。",
            inline=True,
        )
        + "</p>"
        + '</li><li class="or-step"><h3>'
        + label(
            "Launch in your project (URL, exact model ID, or /model picker)",
            "在项目目录启动（模型页链接、精确 ID 或 /model 选择器）",
            inline=True,
        )
        + "</h3>"
        + '<div class="or-cmd-stack">'
        + _code_box(
            "Terminal · Ready to copy · Launch by OpenRouter model URL (CLI 0.2.41+)",
            "终端 · 直接复制 · 通过 OpenRouter 模型页链接启动（CLI 0.2.41+）",
            f"ccfleet openrouter --model {EXAMPLE_MODEL_URL}",
            copy_en="Copy command",
            copy_zh="复制命令",
            featured=True,
            box_id="or-cmd-launch-url",
        )
        + _code_box(
            "Terminal · Verify model availability & pricing (no inference)",
            "终端 · 校验模型可用性与计费（不调用推理）",
            f"ccfleet openrouter --check --model {EXAMPLE_MODEL_URL}",
            box_id="or-cmd-check-url",
        )
        + _code_box(
            "Terminal · Launch last used model or /model picker (text-only default)",
            "终端 · 启动上次使用的模型或 /model 选择器（默认纯文本）",
            "ccfleet openrouter",
            box_id="or-cmd-launch-default",
        )
        + "</div><p>"
        + bi(
            "Run in your project folder. On first run, paste your personal Fleet key at the "
            "hidden prompt—Fleet verifies it against <code>/openrouter/v1/models</code> and "
            "saves it in an owner-only file (mode 0600) so subsequent runs and "
            "<code>--check</code> reuse it automatically. You can pass either a standard "
            "OpenRouter model page URL (such as <code>"
            + escape(EXAMPLE_MODEL_URL)
            + "</code>) or an exact model ID (such as <code>"
            + escape(EXAMPLE_MODEL_ID)
            + "</code>). If a saved key is revoked, an interactive terminal prompts for a "
            "replacement.",
            "在项目目录中运行。首次运行时在隐藏提示中粘贴个人 Fleet 密钥，Fleet 会通过 "
            "<code>/openrouter/v1/models</code> 验证并保存到仅限本人可读的文件（0600），"
            "后续启动与 <code>--check</code> 均会自动复用。<code>--model</code> 可传入标准 "
            "OpenRouter 模型页链接（如 <code>"
            + escape(EXAMPLE_MODEL_URL)
            + "</code>）或精确模型 ID（如 <code>"
            + escape(EXAMPLE_MODEL_ID)
            + "</code>）。若已保存的密钥被撤销，交互式终端会直接提示输入新密钥替换。",
            inline=True,
        )
        + "</p>"
        + '<div class="or-callout" role="note" aria-labelledby="or-launch-guidance">'
        + '<p class="or-callout-title" id="or-launch-guidance">'
        + label(
            "Tool support, availability & session defaults",
            "工具支持、可用性与会话默认设置",
            inline=True,
        )
        + "</p>"
        + '<ul class="or-guidance-list"><li>'
        + bi(
            "<strong>Tool support &amp; availability:</strong> Local Claude Code relies on "
            "tool calling to read/edit files and run commands. Choose OpenRouter models that "
            "support <strong>tool calling</strong> and are currently <strong>available</strong> "
            "upstream; models without tool support, offline routes, or incompatible endpoints "
            "will fail or be rejected. Run <code>ccfleet openrouter --check</code> (alone or "
            "with <code>--model</code>) to verify availability and pricing without inference.",
            "<strong>工具支持与可用性：</strong>本地 Claude Code 依赖工具调用来读写文件和执行命令。"
            "请选择支持<strong>工具调用（Tool calling）</strong>"
            "且当前在上游<strong>可用</strong>的 "
            "OpenRouter 模型；不支持工具调用、已下线或接口不兼容的模型会失败或被拒绝。运行 "
            "<code>ccfleet openrouter --check</code>"
            "（单独或配合 <code>--model</code>）可在不调用推理、"
            "不产生费用的情况下先校验可用性与计费。",
            inline=True,
        )
        + "</li><li>"
        + bi(
            f"<strong>Recent &amp; suggested picker + 1M context:</strong> "
            f"<code>ccfleet openrouter</code> resumes your <strong>last used model</strong> "
            f"(next default: <code>{escape(default_model)}</code>). Inside a session, "
            f"<code>/model</code> displays your <strong>recent models</strong> (up to 10) first, "
            f"followed by <strong>suggested models</strong>, while <code>--model</code> accepts "
            f"any compatible exact ID or standard OpenRouter model page URL. The Flash/Pro "
            f"catalog uses a verified <strong>1,048,576-token</strong> context window handled "
            f"by the CLI.",
            f"<strong>最近与推荐模型选择器及 1M 上下文：</strong><code>ccfleet openrouter</code> "
            f"默认沿用你<strong>上次使用的模型</strong>（下次默认：<code>{escape(default_model)}</code>）。"
            f"会话内 <code>/model</code> 会优先列出<strong>最近使用的模型</strong>（最多 10 个），"
            f"随后显示<strong>推荐模型</strong>；<code>--model</code> 则接受任意兼容的精确模型 ID "
            f"或标准 OpenRouter 模型页链接。Flash/Pro 目录由 CLI 自动配置经验证的 "
            f"<strong>1,048,576 token</strong> 上下文窗口。",
            inline=True,
        )
        + "</li><li>"
        + bi(
            "<strong>Permissions &amp; compatible images:</strong> Fresh sessions start in "
            "native <code>bypassPermissions</code> mode by default (local edits and shell "
            "commands run without approval prompts; native managed policy still applies—pass "
            "<code>--permission-mode auto</code> for auto mode) and run text-only by default. "
            "Run <code>ccfleet openrouter-images</code> (optionally with <code>--model</code>) "
            "to enable inline PNG, JPEG, GIF or WebP images for one session on image-capable "
            "models while keeping text history intact.",
            "<strong>权限与兼容图片输入：</strong>新建会话默认以原生 "
            "<code>bypassPermissions</code> 模式启动（本地文件编辑与 shell 命令无需逐次确认，"
            "原生托管策略仍生效；如需 auto 模式请加 <code>"
            "--permission-mode auto</code>），且默认纯文本。"
            "在支持图片的模型上运行 <code>ccfleet "
            "openrouter-images</code>（可配合 <code>--model</code>）"
            "可为单次会话启用 PNG、JPEG、GIF 或 WebP 内联图片输入，同时保持文本历史完整。",
            inline=True,
        )
        + "</li></ul></div>"
        + '</li><li class="or-step"><h3>'
        + label(
            "Images, verification, permissions, exact IDs & local key",
            "图片输入、无推理校验、权限模式、精确 ID 与清除本地密钥",
            inline=True,
        )
        + "</h3>"
        + '<div class="or-cmd-grid">'
        + _code_box(
            "Images · Compatible models (CLI 0.2.30+)",
            "图片 · 支持图片的模型（CLI 0.2.30+）",
            "ccfleet openrouter-images",
            box_id="or-cmd-images",
        )
        + _code_box(
            "Verify · Key & picker (no inference)",
            "校验 · 密钥与模型列表（不调用推理）",
            "ccfleet openrouter --check",
            box_id="or-cmd-check",
        )
        + _code_box(
            "Permissions · Auto mode (CLI 0.2.27+)",
            "权限 · auto 模式（CLI 0.2.27+）",
            "ccfleet openrouter --permission-mode auto",
            box_id="or-cmd-auto",
        )
        + _code_box(
            "Exact ID · Direct model launch",
            "精确 ID · 直接指定模型启动",
            f"ccfleet openrouter --model {example_model}",
            box_id="or-cmd-exact-id",
        )
        + _code_box(
            "Terminal · Remove saved local key on this computer",
            "终端 · 删除本机保存的密钥副本",
            "ccfleet openrouter --forget-key",
            box_id="or-cmd-forget",
            span=True,
        )
        + '</div><p class="or-note">'
        + bi(
            "<code>--forget-key</code> removes only the saved local file on this computer; "
            "use <strong>Revoke access</strong> above to invalidate the key on Fleet. "
            "Use <code>ccfleet claude</code> for your private Claude subscription slots. "
            "OpenRouter supports text, local Claude Code tools, and (with "
            "<code>ccfleet openrouter-images</code> on image-capable models) inline images; "
            "choose models with tool-calling support.",
            "<code>--forget-key</code> 仅删除本机保存的密钥文件；如需在 Fleet 服务端立即作废，"
            "请使用上方的<strong>撤销密钥</strong>。自有 Claude 订阅槽位请继续使用 "
            "<code>ccfleet claude</code>。OpenRouter 支持文本、本地 Claude Code 工具，"
            "并在支持图片的模型上通过 <code>ccfleet openrouter-images</code> 支持内联图片；"
            "请选择兼容工具调用的模型。",
            inline=True,
        )
        + "</p></li></ol></section>"
    )

    # Recent & suggested models picker card
    visible_models = ordered_models[:10]
    overflow_models = ordered_models[10:]
    recent_summary = (
        label(
            f"{len(ordered_models)} in picker · {len(recent_models)} recent",
            f"选择器共 {len(ordered_models)} 个 · {len(recent_models)} 个最近使用",
            inline=True,
        )
        if recent_models
        else label(
            f"{len(ordered_models)} suggested",
            f"共 {len(ordered_models)} 个推荐模型",
            inline=True,
        )
    )
    window_badge = (
        '<span class="or-tag covered">'
        + label("1,048,576 context", "1,048,576 上下文", inline=True)
        + "</span>"
        if flash_pro_window
        else ""
    )
    overflow_html = ""
    if overflow_models:
        overflow_html = (
            '<details class="or-more-models"><summary>'
            + label(
                f"Show {len(overflow_models)} more suggested models",
                f"展开其余 {len(overflow_models)} 个推荐模型",
                inline=True,
            )
            + "</summary>"
            + _model_rows(
                overflow_models, recent_set, service.models, labelled_by="or-models-heading"
            )
            + "</details>"
        )
    models_card = (
        '<section class="or-card" id="openrouter-models">'
        '<div class="or-card-head"><h2 id="or-models-heading">'
        + label("Recent & suggested models", "最近与推荐模型", inline=True)
        + f'</h2><div class="or-badges"><span class="or-tag">{recent_summary}</span>'
        + f"{window_badge}</div></div>"
        '<p class="or-card-sub">'
        + bi(
            "Ordered like the <code>/model</code> picker in CLI 0.2.41+: up to 10 recently used "
            "models appear first, followed by suggested models. You are not limited to this list—"
            "pass any compatible OpenRouter exact model ID or standard model page URL (such as "
            f"<code>{escape(EXAMPLE_MODEL_URL)}</code>) to <code>--model</code>, and verify "
            "availability without inference using <code>--check</code>. The Flash/Pro catalog "
            "uses a verified 1,048,576-token context window handled by the CLI. Ceilings cap "
            "upstream provider pricing; actual billing uses OpenRouter’s reported generation cost.",
            "排序与 CLI 0.2.41+ 的 <code>/model</code>"
            " 选择器一致：最近使用的最多 10 个模型排在最前，"
            "随后列出推荐模型。可用范围不仅限于此表——可向 <code>--model</code> 传入任意兼容的 "
            "OpenRouter 精确模型 ID 或标准模型页链接（例如 <code>"
            f"{escape(EXAMPLE_MODEL_URL)}</code>），"
            "并先用 <code>--check</code> 无推理校验可用性。Flash/Pro 目录由 CLI 自动处理经验证的 "
            "1,048,576 token 上下文窗口。价格上限用于限制上游服务商最高单价；实际按 OpenRouter "
            "报告的生成费用结算。",
            inline=True,
        )
        + "</p>"
        + _model_rows(
            visible_models, recent_set, service.models, labelled_by="or-models-heading"
        )
        + overflow_html
        + '<p class="or-note">'
        + bi(
            'Browse additional models on the <a href="https://openrouter.ai/models" '
            'rel="noopener noreferrer">OpenRouter models directory</a>; pick models with '
            "<strong>tool calling</strong> support (and image input when launching "
            "<code>ccfleet openrouter-images</code>).",
            '可在 <a href="https://openrouter.ai/models" '
            'rel="noopener noreferrer">OpenRouter 模型目录</a> '
            "发现更多模型；请选择支持<strong>工具调用</strong>的模型（使用 "
            "<code>ccfleet openrouter-images</code> 时还需支持图片输入）。",
            inline=True,
        )
        + "</p></section>"
    )

    # Usage & receipts card
    if total_requests:
        if covered and wallet_debited_cents == 0:
            charged_stat = "$0.00"
            charged_lbl = label("Fleet wallet charge", "Fleet 余额扣费", inline=True)
        else:
            charged_stat = wallet.display(wallet_debited_cents)
            charged_lbl = label("Fleet wallet debited", "Fleet 余额实扣", inline=True)
        grouped_html = _receipt_groups(
            groups, total_requests=total_requests, total_groups=total_groups
        )
        req_word = "request" if total_requests == 1 else "requests"
        grp_word = "group" if total_groups == 1 else "groups"
        shown_receipts = len(recent_receipts)
        if total_requests > shown_receipts:
            receipts_meta = label(
                f"{total_requests:,} {req_word} · {total_groups:,} {grp_word} "
                f"(all-time totals; latest {shown_receipts:,} expandable)",
                f"共 {total_requests:,} 条请求 · 已归为 {total_groups:,} 组"
                f"（总计覆盖全部；最近 {shown_receipts:,} 条可展开）",
                inline=True,
            )
        else:
            receipts_meta = label(
                f"{total_requests:,} {req_word} · {total_groups:,} {grp_word}",
                f"共 {total_requests:,} 条请求 · 已归为 {total_groups:,} 组",
                inline=True,
            )
        receipts_inner = (
            '<div class="or-stats">'
            '<div class="or-stat"><span class="or-stat-label">'
            + label("Settled requests", "已结算请求", inline=True)
            + f'</span><strong class="or-stat-value">{settled_count:,}</strong></div>'
            '<div class="or-stat"><span class="or-stat-label">'
            + label("OpenRouter usage", "OpenRouter 用量", inline=True)
            + f'</span><strong class="or-stat-value">{_usd_html(upstream_total)}</strong></div>'
            '<div class="or-stat"><span class="or-stat-label">'
            + charged_lbl
            + f'</span><strong class="or-stat-value">{charged_stat}</strong></div>'
            "</div>"
            + grouped_html
        )
    else:
        receipts_meta = label("All-time account totals", "账户累计用量", inline=True)
        receipts_inner = (
            '<div class="or-empty"><strong>'
            + label("No OpenRouter requests yet", "暂无 OpenRouter 请求记录", inline=True)
            + "</strong><p>"
            + label(
                "Issue your private Fleet key above and run ccfleet openrouter in a project "
                "to see live reservations and settled generation receipts here.",
                "在上方生成个人 Fleet 密钥，并在项目目录运行 ccfleet openrouter 后，"
                "此处将显示预留与已结算的用量明细。",
                inline=True,
            )
            + "</p></div>"
        )

    receipts_card = (
        '<section class="or-card" id="openrouter-receipts">'
        '<div class="or-card-head"><h2>'
        + label("Usage & receipts", "用量与明细", inline=True)
        + f'</h2><span class="or-note">{receipts_meta}</span></div>'
        + receipts_inner
        + "</section>"
    )

    # Right sticky rail: Account-specific pricing & Fleet credit summary
    if covered:
        billing_card = (
            '<section class="or-balance-card admin-covered" id="openrouter-pricing">'
            '<p class="or-eyebrow">'
            + label("Account pricing · Admin covered", "账户计费 · 管理员覆盖", inline=True)
            + '</p><p class="or-figure">$0.00</p>'
            '<p class="or-figure-sub">'
            + label(
                "Fleet wallet charge for OpenRouter",
                "OpenRouter 的 Fleet 余额扣费",
                inline=True,
            )
            + '</p><p class="or-card-sub">'
            + label(
                "Fleet covers this admin account’s OpenRouter usage. Requests use the same "
                "upstream OpenRouter service with no Fleet wallet charge or credit hold.",
                "Fleet 承担此管理员账户的 OpenRouter 用量费用。请求使用相同的 OpenRouter "
                "上游服务，不从 Fleet 余额扣费，也无需预留额度。",
                inline=True,
            )
            + '</p><dl class="or-meta">'
            "<div><dt>"
            + label("Pricing tier", "计费方式", inline=True)
            + '</dt><dd><span class="or-tag covered">'
            + label("Admin covered · $0.00", "管理员覆盖 · $0.00", inline=True)
            + "</span></dd></div>"
            "<div><dt>"
            + label("API base", "API 地址", inline=True)
            + "</dt><dd><code>/openrouter</code></dd></div>"
            "<div><dt>"
            + label("Upstream credential", "上游凭证", inline=True)
            + "</dt><dd>"
            + label("Server-side only", "仅限服务器端", inline=True)
            + "</dd></div>"
            "<div><dt>"
            + label("Fleet credit (uncharged)", "Fleet 余额（不扣费）", inline=True)
            + f"</dt><dd>{balance}</dd></div>"
            "</dl></section>"
        )
    else:
        hold_note = (
            '<p class="or-hold-note">'
            + label(
                f"{wallet.display(pending_hold_cents)} is currently reserved for in-flight "
                "OpenRouter requests and already excluded from the available balance above.",
                f"当前有 {wallet.display(pending_hold_cents)} 正被进行中的 OpenRouter 请求预留，"
                "上述可用余额已扣除该预留金额。",
                inline=True,
            )
            + "</p>"
            if pending_hold_cents > 0
            else ""
        )
        low_note = (
            '<p class="or-note">'
            + label(
                "Add Fleet credit to start using paid OpenRouter models.",
                "充值 Fleet 余额后即可开始使用付费 OpenRouter 模型。",
                inline=True,
            )
            + "</p>"
            if balance_cents == 0 and has_paid_models
            else ""
        )
        carry_row = (
            "<div><dt>"
            + label("Carried fraction", "结转零头", inline=True)
            + f"</dt><dd>{_usd_html(carry)}</dd></div>"
            if carry > 0
            else ""
        )
        billing_card = (
            '<section class="or-balance-card" id="openrouter-pricing">'
            '<p class="or-eyebrow">'
            + label("Available Fleet credit", "可用 Fleet 余额", inline=True)
            + f'</p><p class="or-figure">{balance}</p>'
            '<p class="or-figure-sub">'
            + label(
                "OpenRouter usage + 5% service fee",
                "OpenRouter 用量费 + 5% 服务费",
                inline=True,
            )
            + f"</p>{hold_note}{low_note}"
            '<a class="btn primary or-topup-btn" href="/account/topup">'
            + label("Add credit", "充值余额", inline=True)
            + '</a><p class="or-card-sub">'
            + label(
                "Your Fleet balance pays the OpenRouter usage cost plus a 5% service fee "
                "(for example, $1.00 of upstream usage totals $1.05).",
                "Fleet 余额支付 OpenRouter 的实际用量费及 5% 服务费"
                "（例如 $1.00 上游用量费合计 $1.05）。",
                inline=True,
            )
            + '</p><dl class="or-meta">'
            "<div><dt>"
            + label("Rate", "费率", inline=True)
            + "</dt><dd>OpenRouter + 5%</dd></div>"
            "<div><dt>"
            + label("API base", "API 地址", inline=True)
            + "</dt><dd><code>/openrouter</code></dd></div>"
            "<div><dt>"
            + label("Upstream credential", "上游凭证", inline=True)
            + "</dt><dd>"
            + label("Server-side only", "仅限服务器端", inline=True)
            + "</dd></div>"
            "<div><dt>"
            + label("Fractional cents", "不足一美分", inline=True)
            + "</dt><dd>"
            + label("Carried forward", "自动结转", inline=True)
            + f"</dd></div>{carry_row}"
            "</dl></section>"
        )

    trust_card = (
        '<aside class="or-trust"><h3>'
        + label("Security & data boundary", "安全与数据边界", inline=True)
        + "</h3><ul><li>"
        + label(
            "Shared provider key stays on the controller: Fleet authenticates upstream "
            "OpenRouter requests server-side; your computer only saves your verified personal "
            "Fleet key in an owner-only file (mode 0600).",
            "共享服务商密钥留在控制器端：Fleet 在服务器端向 OpenRouter 发起认证，"
            "你的电脑仅在仅限本人可读的文件（0600）中保存已验证的个人 Fleet 密钥。",
            inline=True,
        )
        + "</li><li>"
        + label(
            "OpenRouter and the selected provider receive the conversation and tool results.",
            "OpenRouter 和所选服务商会收到对话和工具结果。",
            inline=True,
        )
        + "</li><li>"
        + bi(
            "Tool execution and saved files stay on your computer. Starting in CLI "
            "<code>0.2.27</code>, fresh sessions default to <code>bypassPermissions</code> "
            "(local edits and shell commands can run without prompts; native managed policy "
            "still applies; pass <code>--permission-mode auto</code> for auto mode). "
            "Provider-hosted web tools are disabled on this route.",
            "工具执行和已保存的文件都留在你的电脑上。自 CLI <code>0.2.27</code> 起，新建会话"
            "默认使用 <code>bypassPermissions</code>（本地编辑与 shell 命令可无需逐次确认执行，"
            "原生托管策略仍生效；加 <code>--permission-mode auto</code> 可启用 auto 模式）。"
            "此路由不启用服务商托管的网页工具。",
            inline=True,
        )
        + "</li></ul></aside>"
    )

    details_card = (
        '<details class="or-details"><summary>'
        + label(
            "How holds, settlement & recent models work",
            "预留、结算与最近模型说明",
            inline=True,
        )
        + '</summary><div class="or-details-body"><p>'
        + label(
            "Pre-dispatch holds: before forwarding a paid request, Fleet reserves an estimated "
            "ceiling from your available balance. When OpenRouter returns the final generation "
            "cost, Fleet settles to the exact cost plus 5% and releases any unused hold. If a "
            "stream is interrupted, Fleet reconciles the upstream generation receipt in the "
            "background.",
            "请求前预留：在转发付费请求前，Fleet 会按预估上限暂时预留余额；"
            "OpenRouter 返回最终生成费用后，按实际费用加 5% 精确结算并退回多余预留。"
            "若流式连接中断，Fleet 会在后台核对上游生成账单。",
            inline=True,
        )
        + "</p><p>"
        + bi(
            "Personal model recency &amp; discovery: only settled requests for your own Fleet "
            "account update your 10-model recent list. CLI <code>0.2.41</code>+ starts with your "
            "last used model, displays recent and suggested models in <code>/model</code>, "
            "accepts exact model IDs and standard OpenRouter model page URLs via "
            "<code>--model</code>, and configures the verified 1,048,576-token context window "
            "for the Flash/Pro catalog.",
            "个人最近模型与发现：只有你自己账户的已结算请求会更新最近 10 个模型列表。"
            "CLI <code>0.2.41</code>+ 会自动以上次使用的模型启动，在 <code>/model</code> "
            "中展示最近与推荐模型，支持用 <code>--model</code> 传入精确模型 ID 或标准 "
            "OpenRouter 模型页链接，并为 Flash/Pro 目录自动配置经验证的 1,048,576 token "
            "上下文窗口。",
            inline=True,
        )
        + '</p><p><a href="/docs/library/docs/public-gateway.html#openrouter">'
        + label(
            "Read the full OpenRouter gateway guide",
            "阅读完整的 OpenRouter 网关说明",
            inline=True,
        )
        + "</a></p></div></details>"
    )

    troubleshooting_card = (
        '<details class="or-details" id="openrouter-troubleshooting"><summary>'
        + label("Troubleshooting OpenRouter", "OpenRouter 常见问题排查", inline=True)
        + '</summary><div class="or-details-body"><p>'
        + bi(
            "<strong>Saved key rejected (HTTP 401):</strong> If you revoked or rotated your "
            "key here, CLI <code>0.2.26</code>+ detects the 401 in an interactive terminal "
            "and prompts immediately for a replacement key to update your local file.",
            "<strong>本地密钥被拒绝（HTTP 401）：</strong>在此页面撤销或更换密钥后，"
            "CLI <code>0.2.26</code>+ 在交互式终端检测到 401 时会直接提示输入新密钥"
            "并更新本地文件。",
            inline=True,
        )
        + "</p><p>"
        + bi(
            "<strong>Non-interactive shell or script:</strong> Run "
            "<code>ccfleet openrouter --check</code> once in an interactive terminal to save "
            "your verified key privately, or set <code>CCFLEET_OPENROUTER_TOKEN</code> for "
            "that process only (it is never written to disk).",
            "<strong>非交互终端或脚本：</strong>先在交互式终端运行一次 "
            "<code>ccfleet openrouter --check</code> 以私有保存已验证密钥，"
            "或仅为当前进程设置 <code>CCFLEET_OPENROUTER_TOKEN</code>（不会写入磁盘）。",
            inline=True,
        )
        + "</p><p>"
        + bi(
            "<strong>Forget local copy vs. revoke:</strong> Run "
            "<code>ccfleet openrouter --forget-key</code> to delete the owner-only file on "
            "this computer. Revoking access on this page is a separate action that invalidates "
            "the key on Fleet across all computers.",
            "<strong>清除本地副本与服务端撤销：</strong>运行 "
            "<code>ccfleet openrouter --forget-key</code> 仅删除本机保存的文件；"
            "在此页面点击“撤销密钥”才会让该密钥在所有电脑的 Fleet 服务端立即失效。",
            inline=True,
        )
        + "</p><p>"
        + bi(
            "<strong>Approval prompts (CLI 0.2.27+):</strong> Fresh OpenRouter sessions start "
            "in native <code>bypassPermissions</code> mode by default (native managed policy "
            "still applies). Run <code>ccfleet openrouter --permission-mode auto</code> to "
            "use auto mode for a session.",
            "<strong>权限审批提示（CLI 0.2.27+）：</strong>新建 OpenRouter 会话默认使用原生 "
            "<code>bypassPermissions</code> 模式（原生托管策略仍生效）。如需在会话中使用 "
            "auto 模式，请运行 <code>ccfleet openrouter --permission-mode auto</code>。",
            inline=True,
        )
        + "</p><p>"
        + bi(
            "<strong>Image input omitted or rejected (CLI 0.2.30+):</strong> "
            "<code>ccfleet openrouter</code> runs text-only and replaces pasted or historical "
            "images with a text placeholder so your conversation stays usable. Run "
            "<code>ccfleet openrouter-images</code> with an image-enabled model to send "
            "inline PNG, JPEG, GIF or WebP images for that session.",
            "<strong>图片输入被省略或拒绝（CLI 0.2.30+）：</strong>"
            "<code>ccfleet openrouter</code> 默认以纯文本运行，会将粘贴或历史中的图片替换为"
            "文本占位符，保持对话可继续。如需发送内联 PNG、JPEG、GIF 或 WebP 图片，"
            "请配合支持图片的模型运行 <code>ccfleet openrouter-images</code>。",
            inline=True,
        )
        + "</p><p>"
        + bi(
            "<strong>Insufficient credit (HTTP 402) or model unavailable / rejected:</strong> "
            "Regular accounts need enough available Fleet credit to cover the pre-dispatch hold "
            "(actual cost + 5%; top up via <a href=\"/account/topup\">Add credit</a>). If a "
            "discovered model fails or is rejected, verify that it supports tool calling and is "
            "currently available upstream by running "
            "<code>ccfleet openrouter --check --model &lt;id-or-url&gt;</code> (no inference) "
            "or <code>ccfleet openrouter --check</code>.",
            "<strong>余额不足（HTTP 402）或模型不可用／被拒绝：</strong>普通账户需有足够的可用 "
            "Fleet 余额以覆盖请求前预留（实际费用 + 5%，可通过"
            "<a href=\"/account/topup\">充值余额</a>充值）。若指定的模型失败或被拒绝，请运行 "
            "<code>ccfleet openrouter --check --model &lt;id-or-url&gt;</code>（不调用推理）"
            "或 <code>ccfleet openrouter --check</code>，确认模型支持工具调用且当前在上游可用。",
            inline=True,
        )
        + "</p></div></details>"
    )

    body = (
        '<section class="or-page">'
        '<div class="or-head"><div>'
        '<p class="or-eyebrow">OPENROUTER GATEWAY · /openrouter</p>'
        "<h1>OpenRouter</h1>"
        '<p class="sub">'
        + label(
            "Run compatible OpenRouter models in local Claude Code with your private Fleet "
            "credential—no slot required.",
            "使用个人 Fleet 密钥在本机 Claude Code 中调用兼容的 OpenRouter 模型，无需槽位。",
            inline=True,
        )
        + '</p></div><a class="btn quiet" href="/docs/library/docs/public-gateway.html#openrouter">'
        + label("Guide", "使用说明", inline=True)
        + "</a></div>"
        + nav
        + issued_banner
        + '<div class="or-grid">'
        + f'<div class="or-main">{credential_card}{cli_card}{models_card}{receipts_card}</div>'
        + f'<div class="or-rail">{billing_card}{trust_card}{details_card}'
        + f"{troubleshooting_card}</div>"
        + "</div></section>"
    )

    viewer = usersite.viewer_for(account, session_id, cfg, service.store)
    return usersite.Outcome(
        200,
        body=usersite._shell("OpenRouter", body, viewer=viewer, width="wide", extra_css=PAGE_CSS),
    )
