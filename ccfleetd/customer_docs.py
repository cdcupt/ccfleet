"""The pages a customer is sent: what ccfleet is, how to start, how it works, the terms.

Public, on the product site, beside /privacy. Written for somebody deciding
whether to buy a slot and then using one, not for an operator. The front page
also shows a masked public usage summary; no machine address or private account
identity is disclosed. Every button it quotes is the label
the user site really shows.

Paid private slots use each customer's own provider account. The optional
Fleet-managed daily Devin trial is a separate explicitly gated route.
"""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any, Callable, Optional

from . import agent_guide, pricing, statuspage
from .bilingual import bi, label
from .config import Config
from .render import _quota_panel
from .usersite import NAV, Viewer, _shell, public_usage_panel

#: When these pages last changed in substance. Change it with the words.
DOCS_UPDATED = "2026-12-01"

DOCS_CSS = """
/* A docs page's title block. */
.dochead{margin:8px 0 36px;padding-bottom:24px;border-bottom:1px solid var(--rule);
animation:cf-rise .44s var(--ease) both}
.dochead .lead{margin-bottom:0}
.lead{font-size:17.5px;line-height:1.68;margin:16px 0 26px;max-width:64ch;color:var(--muted)}
.lead strong{color:var(--ink);font-weight:620}

/* The landing page: Anthropic News broadsheet proportions, warm matte framing. */
.hero{position:relative;display:grid;grid-template-columns:minmax(0,1.14fr) minmax(0,.86fr);
gap:52px;align-items:center;padding:30px 0 28px}
.hero>div{animation:cf-rise .52s var(--ease) both}
.eyebrow{display:inline-flex;align-items:center;font-size:12px;font-weight:650;
letter-spacing:.06em;text-transform:uppercase;color:var(--acc);background:var(--acc-soft);
border:1px solid var(--acc-line);border-radius:var(--radius-pill);padding:4px 12px;margin:0 0 18px}
.hero-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:0 0 18px}
.hero-top .eyebrow{margin:0;padding:0;border:0;background:transparent;color:var(--muted)}
.st-pill{font-size:12.5px;padding:4px 12px 4px 10px;text-decoration:none;white-space:nowrap;
transition:border-color .2s var(--ease),transform .2s var(--ease)}
.st-pill:hover{border-color:currentColor;transform:translateY(-1px)}
.hero h1{font-family:var(--serif);font-size:clamp(38px,5vw,58px);line-height:1.06;
letter-spacing:-.028em;font-weight:500;color:var(--ink);text-wrap:balance}
.hero .lead{font-size:17.5px;margin:20px 0 28px;max-width:52ch}
.cta-row{display:flex;flex-wrap:wrap;gap:12px;margin:0 0 14px}
.hero-demo{min-width:0;margin:0;
animation:cf-rise .6s var(--ease) .09s both}
.demo-card{background:var(--panel);border:1px solid var(--rule);border-radius:16px;
overflow:hidden;box-shadow:var(--shadow);
transition:transform .28s var(--ease),box-shadow .28s var(--ease),border-color .22s var(--ease)}
.demo-card:hover{border-color:var(--acc-line);transform:translateY(-2px);box-shadow:var(--shadow-lg)}
.demo-head{display:flex;align-items:center;justify-content:space-between;gap:10px;
padding:14px 20px;background:var(--surface-subtle);color:var(--ink);
border-bottom:1px solid var(--rule-soft)}
.demo-head b{font-family:var(--mono);font-size:16px;letter-spacing:-.01em}
.demo-body{padding:10px 20px 20px}
.demo-meta{font-size:12.5px;color:var(--muted);margin:6px 0 4px}
.demo-body .signed{margin:10px 0 4px;font-size:14.5px}
.demo-body .rc{margin:4px 0 16px;font-size:14px}
.demo-usage{padding:16px;border-radius:var(--radius-md);background:var(--inset);
border:1px solid var(--rule);box-shadow:inset 0 2px 0 var(--acc-brand)}
.hero-demo figcaption{font-size:12.5px;color:var(--muted);margin:12px 4px 0;
line-height:1.55}
.home-trial{display:grid;grid-template-columns:auto minmax(0,1fr) auto;
align-items:center;gap:12px 24px;margin:24px 0 0;padding:18px 24px;border:1px solid var(--rule);
border-radius:14px;background:var(--panel);box-shadow:var(--shadow-sm);
transition:border-color .2s var(--ease),box-shadow .22s var(--ease)}
.home-trial:hover{border-color:var(--acc-line);box-shadow:var(--shadow)}
.home-trial h2{margin:0;font:500 21px/1.25 var(--serif);display:inline-flex;align-items:center;
gap:10px}
.home-trial h2::before{content:'';width:8px;height:8px;border-radius:50%;
background:var(--acc-brand);flex:none}
.home-trial p{margin:0;max-width:68ch;color:var(--muted);font-size:14px;line-height:1.58}
.home-trial .btn{min-height:42px}
.band{margin:64px 0 0;padding-top:38px;border-top:1px solid var(--rule);
animation:cf-rise .52s var(--ease) .14s both}
.band>h2{font-family:var(--serif);font-size:clamp(26px,3vw,34px);font-weight:500;
letter-spacing:-.02em;margin:0 0 10px}
.band-lead{font-size:15.5px;color:var(--muted);margin:0 0 26px;max-width:64ch;line-height:1.65}
.features{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:20px;counter-reset:feat}
.feature{position:relative;counter-increment:feat;background:var(--panel);
border:1px solid var(--rule);border-radius:var(--radius);padding:26px 26px 28px;box-shadow:none;
animation:cf-rise .48s var(--ease) both;
transition:transform .26s var(--ease),border-color .22s var(--ease),
box-shadow .26s var(--ease)}
.feature::after{content:'0' counter(feat);position:absolute;top:24px;right:24px;
font-family:var(--mono);font-size:12px;font-weight:600;color:var(--muted);opacity:.6;
letter-spacing:.04em}
.feature:nth-child(2){animation-delay:.07s}.feature:nth-child(3){animation-delay:.14s}
.feature:hover{border-color:var(--ink);transform:translateY(-3px);box-shadow:var(--shadow)}
.feature h3{margin:18px 0 8px;font-size:17px;letter-spacing:-.012em;font-weight:640}
.feature p{margin:0;color:var(--muted);font-size:14.5px;line-height:1.65}
svg.icon{display:block;width:42px;height:42px;padding:9px;border-radius:var(--radius-md);
background:var(--inset);color:var(--acc);border:1px solid var(--rule);
fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;align-items:stretch}
.two>.card{display:flex;flex-direction:column;padding:26px 30px 28px}
.two>.card+.card{margin-top:0}
.two>.card>h2:first-child{margin-top:0}
.two>.card ul{padding-left:20px;margin:10px 0 14px}
.two>.card ul li{margin:0 0 10px;line-height:1.65}
.two>.card>.bi:last-child,.two>.card>.callout{margin-top:auto}
.callout{margin:18px 0 0;padding:15px 18px;border-radius:var(--radius-md);
background:var(--inset);border:1px solid var(--rule-soft);color:var(--muted);
font-size:13.5px;line-height:1.65}
.callout strong{color:var(--ink);font-weight:640}
.buy{list-style:none;counter-reset:buy;padding:0;margin:14px 0 18px}
.buy>li{counter-increment:buy;position:relative;padding:3px 0 18px 44px;margin:0;line-height:1.65}
.buy>li:last-child{padding-bottom:2px}
.buy>li:not(:last-child)::after{content:'';position:absolute;left:13.5px;top:32px;bottom:4px;
width:1px;background:var(--rule)}
.buy>li::before{content:counter(buy);position:absolute;left:0;top:1px;width:28px;height:28px;
border-radius:50%;background:var(--inset);color:var(--acc);border:1px solid var(--acc-line);
font-weight:680;font-size:13px;display:flex;align-items:center;justify-content:center;
font-variant-numeric:tabular-nums}
.alpha-band{margin:56px 0 0;padding:26px 30px;border:1px solid var(--rule);
border-radius:var(--radius);background:var(--surface-subtle);
display:grid;grid-template-columns:minmax(0,260px) minmax(0,1fr);gap:14px 32px;align-items:start}
.alpha-band h2{margin:0;font-family:var(--serif);font-size:clamp(22px,2.4vw,26px);font-weight:500;
letter-spacing:-.02em;line-height:1.2}
.alpha-band-body p{margin:0;max-width:68ch;font-size:14.5px;line-height:1.7;color:var(--muted)}
.alpha-band-body strong{color:var(--ink)}
.next{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.next a{position:relative;display:block;padding:22px 44px 22px 24px;border:1px solid var(--rule);
border-radius:var(--radius);background:var(--panel);text-decoration:none;color:var(--ink);
box-shadow:none;transition:transform .24s var(--ease),border-color .2s var(--ease),
background-color .2s var(--ease),box-shadow .24s var(--ease)}
.next a::after{content:'→';position:absolute;right:20px;top:24px;color:var(--muted);
font-size:16px;transition:transform .2s var(--ease),color .2s var(--ease)}
.next a:hover{border-color:var(--ink);background:var(--surface-subtle);
transform:translateY(-2px);box-shadow:var(--shadow)}
.next a:hover::after{transform:translateX(3px);color:var(--acc)}
.next b{display:block;font-family:var(--serif);font-size:18px;font-weight:500;
color:var(--ink);margin-bottom:6px;letter-spacing:-.01em;transition:color .2s var(--ease)}
.next a:hover b{color:var(--acc)}
.next span{color:var(--muted);font-size:14px;line-height:1.58}
.home-monthly{margin:32px 0 0}
.home-monthly>summary .summary-sub{font-weight:450;font-size:13px;color:var(--muted);
margin-left:8px}
.doc-foot-note{margin:34px 0 0;padding-top:18px;border-top:1px solid var(--rule-soft);
font-size:13.5px;color:var(--muted)}

/* The guide's steps, in order. */
.steps{list-style:none;counter-reset:step;padding:0;margin:0 0 28px}
.steps>li{counter-increment:step;position:relative;padding:22px 26px 20px 72px;
background:var(--panel);border:1px solid var(--rule);border-radius:var(--radius);
margin:0 0 14px;box-shadow:var(--shadow);animation:cf-rise .46s var(--ease) both;
transition:border-color .2s var(--ease),box-shadow .24s var(--ease)}
.steps>li:nth-child(2){animation-delay:.05s}.steps>li:nth-child(3){animation-delay:.1s}
.steps>li:nth-child(4){animation-delay:.15s}
.steps>li:hover{border-color:var(--acc-line);box-shadow:var(--shadow-lg)}
.steps>li::before{content:counter(step);position:absolute;left:22px;top:22px;width:32px;
height:32px;border-radius:50%;background:var(--cta);color:var(--on-cta);font-weight:680;
font-size:14px;display:flex;align-items:center;justify-content:center}
.steps h3{margin:3px 0 6px;font-size:16.5px}
.steps p{margin:6px 0}

/* A button's label, quoted in the text, looks like the button it names. */
.btnlabel{display:inline-block;border:1px solid var(--rule);border-radius:7px;padding:0 7px;
font-size:.88em;font-weight:620;line-height:1.55;background:var(--surface-subtle);
box-shadow:0 1px 0 var(--rule);white-space:nowrap}

/* Document pages: each section a card, the text at a readable width. */
.doc .card,.how .card{padding:24px 30px 26px}
.doc .card>h2:first-child,.how .card>h2:first-child{margin-top:0}
.card h3{margin:16px 0 6px}
.card[id]{scroll-margin-top:110px}
.guide-jumps{display:flex;flex-wrap:wrap;gap:8px 18px;margin-top:18px;font-size:14px}
.guide-jumps a{font-weight:600}
.connection-choices{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;
margin:18px 0}
.connection-choice{border:1px solid var(--rule);border-radius:var(--radius-md);
padding:6px 18px 14px;background:var(--surface-subtle);min-width:0}
.connection-choice p{font-size:14px;line-height:1.65}
.doc-table-scroll{max-width:100%;min-width:0;overflow-x:auto;margin:18px 0;
border:1px solid var(--rule);border-radius:var(--radius-md);background:var(--panel)}
.doc-table-scroll table{min-width:620px;font-size:14px}
.doc-table-scroll th,.doc-table-scroll td{white-space:normal;overflow-wrap:break-word}
.doc-table-scroll thead th{background:var(--surface-subtle);font-size:12px;color:var(--muted);
white-space:nowrap}
.doc-table-scroll tbody th{background:none;color:var(--ink);font-size:13.5px;font-weight:640;
text-transform:none;letter-spacing:0;white-space:nowrap}
.doc .card .bi h2:first-child,.how .card .bi h2:first-child{margin-top:0}
.doc .bi p,.how .bi p{overflow-wrap:anywhere}
.hero .bi>.copy-en+.copy-zh h1{font-family:var(--sans);font-size:clamp(30px,4vw,44px);
line-height:1.18;font-weight:660}
body[data-language="zh"] .hero h1{font-size:clamp(32px,3.6vw,44px);line-height:1.26;
letter-spacing:-.015em;text-wrap:wrap}
.how .diagram>.bi>.copy-en+.copy-zh{border-top:1px solid var(--rule);padding-top:12px}
.technical-overview{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:20px;
align-items:center;padding:24px 28px;margin:0 0 28px;border:1px solid var(--rule);
border-left:3px solid var(--acc-brand);border-radius:0 var(--radius) var(--radius) 0;
background:var(--inset)}
.technical-overview h2{font-family:var(--serif);font-size:22px;font-weight:500;
margin:0 0 6px;letter-spacing:-.015em}
.technical-overview p{margin:0;max-width:66ch;color:var(--muted);font-size:14.5px}
.technical-overview .technical-links{display:flex;flex-wrap:wrap;gap:8px 18px;margin-top:12px}
.technical-overview .technical-links a{font-weight:600;font-size:14px}
.doc-disclosure{overflow:hidden;border:1px solid var(--rule);border-radius:14px;
background:var(--panel);margin:18px 0;min-width:0;box-shadow:var(--shadow-sm)}
.doc .doc-disclosure,.how .doc-disclosure{padding:0}
.doc-disclosure>summary{cursor:pointer;list-style:none;display:flex;align-items:center;
gap:16px;padding:18px 24px;font-weight:640;font-size:15px;line-height:1.55;color:var(--ink);
transition:background-color .14s var(--ease)}
.doc-disclosure>summary::-webkit-details-marker{display:none}
.doc-disclosure>summary::marker{content:''}
.doc-disclosure>summary::after{content:'+';margin-left:auto;flex:none;color:var(--acc);
font:400 22px/1 var(--mono)}
.doc-disclosure[open]>summary::after{content:'−'}
.doc-disclosure>summary:hover{background:var(--surface-subtle)}
.doc-disclosure>summary:focus-visible{outline:2px solid var(--acc);outline-offset:-3px}
.doc-disclosure[open]>summary{border-bottom:1px solid var(--rule-soft);
background:var(--surface-subtle)}
.doc-disclosure>.disclosure-body,.doc-disclosure>.routing-guide{
padding:6px 24px 24px;min-width:0}
.doc-disclosure .disclosure-body p{max-width:76ch;line-height:1.75}
.doc-disclosure .disclosure-body h2{font-size:20px;margin:24px 0 12px}
.doc-disclosure .disclosure-body h3{font-size:16px;margin:24px 0 8px}
.how-text>.doc-disclosure{margin:0}
#rental-pricing>.doc-disclosure{margin:20px 0 0;box-shadow:none}
.routing-details .routing-guide{padding-top:4px}
.routing-details .routing-guide h2{font-size:20px;margin:20px 0 10px}
.routing-details .connection-choices{grid-template-columns:minmax(0,1fr);gap:10px}
.routing-details .connection-choice{padding:12px 16px}
.routing-details .connection-choice h3{margin:0 0 4px;font-size:15px}
.routing-details .connection-choice p{margin:6px 0;font-size:14px}

/* How it works: the picture beside the words, where there is room for both. */
.how{display:grid;grid-template-columns:minmax(0,380px) minmax(0,1fr);gap:24px;
align-items:start}
.how .diagram{position:sticky;top:88px;margin:0}
.how-text .card+.card{margin-top:20px}
.diag{display:block;width:100%;max-width:420px;height:auto;margin:14px auto 10px}
.diag .box{fill:var(--panel);stroke:var(--rule);stroke-width:1.5}
.diag .you{stroke:var(--acc);stroke-width:2}
.diag .slot{fill:var(--acc-soft);stroke:var(--acc);stroke-width:2}
.diag .side{fill:var(--inset);stroke:var(--muted);stroke-width:1.2;stroke-dasharray:5 4}
.diag text{fill:var(--ink);font:650 15px var(--sans)}
.diag text.sub{fill:var(--muted);font:500 12.5px var(--sans)}
.diag .arrow{stroke:var(--acc);stroke-width:2;fill:none}
.diag .faint{stroke:var(--muted);stroke-width:1.5;stroke-dasharray:4 4;fill:none}
.diag .head{fill:var(--acc)}
.diag .headfaint{fill:var(--muted)}

@media (max-width:980px){.hero{grid-template-columns:minmax(0,1fr);gap:32px}
.how{grid-template-columns:minmax(0,1fr)}.how .diagram{position:static}}
@media (max-width:820px){.home-trial{grid-template-columns:minmax(0,1fr);justify-items:start;
gap:10px}.alpha-band{grid-template-columns:minmax(0,1fr);padding:22px 20px}}
@media (max-width:640px){.features,.two,.next{grid-template-columns:minmax(0,1fr)}
.two>.card{padding:22px 20px}
.hero{padding:8px 0 16px;gap:24px}.hero-top{margin-bottom:12px}
.hero .lead{margin:16px 0 20px}
.home-trial{padding:18px;gap:8px}
.technical-overview{grid-template-columns:minmax(0,1fr);gap:16px;padding:20px}
.doc-disclosure>summary{padding:16px 18px;font-size:14.5px}
.doc-disclosure>.disclosure-body,.doc-disclosure>.routing-guide{padding:4px 18px 20px}
.doc .card,.how .card{padding-left:20px;padding-right:20px}
.doc .doc-disclosure,.how .doc-disclosure{padding:0}
.connection-choices{grid-template-columns:minmax(0,1fr)}
.band{margin-top:44px;padding-top:26px}.band>h2{font-size:24px}
.alpha-band{margin-top:40px}
.steps>li{padding:16px 16px 14px 58px}
.steps>li::before{left:16px;top:16px;width:28px;height:28px}
.lead{font-size:16.5px}.hero .lead{font-size:17px}}
"""

#: The pages, in the order the bar on top links them. The bar lives in the
#: user site's frame, so every page carries the same one.
PAGES_TITLES = NAV


def _cost(price: pricing.Price) -> str:
    """The price in a sentence, bold, escaped."""
    return f"<strong>{escape(pricing.display(price))}</strong> a {pricing.PERIOD}"


def _cost_zh(price: pricing.Price) -> str:
    return f"<strong>{escape(pricing.display(price))}</strong>／月"


def _wallet_rental_details() -> str:
    return bi(
        '<p><strong>Your balance pays for Fleet services (hosted slots and, where enabled, '
        'OpenRouter usage).</strong> On '
        '<a href="/account">Your slots</a>, choose <strong>Add credit</strong>. '
        'Choose $10, $20, $50 or $100, then <strong>Continue to secure payment</strong>. '
        'Complete payment on Stripe, then '
        'check your Fleet balance. Credit appears after payment is confirmed; returning '
        'to Fleet alone does not add credit. Adding credit does not buy or renew a slot; '
        'you confirm that separately. If card top-up is unavailable for your '
        'account, ask the operator for help. Alipay is not available. '
        'Credit cannot be transferred or withdrawn, and does not pay for Claude '
        'or Devin subscriptions.</p><p>Choose a machine, review its price, then confirm '
        'the purchase. The shown price is deducted once for one calendar month in UTC, '
        'starting when you buy. To keep using a paid slot, confirm another month yourself. '
        'For a credit purchase, there is no automatic renewal or automatic top-up. '
        'A separate <strong>Pay monthly</strong> option may be offered for new slots; '
        'it requires your explicit agreement and does not use this balance.</p><p>'
        'When its paid period '
        'ends, new Fleet access pauses until you renew. Expiry does not automatically '
        'return the slot or erase its files. Existing slots from before the credit system '
        'keep their previous arrangement. For a failed setup or a billing mistake, contact '
        'the operator to review a credit correction; returning a slot does not itself '
        'issue a credit or cash refund.</p>',
        '<p><strong>余额用于支付 Fleet 服务（托管槽位以及已启用时的 OpenRouter 用量）。</strong>'
        '在<a href="/account">我的槽位</a>'
        '点击<strong>充值</strong>，选择 10、20、50 或 100 美元，'
        '再点击<strong>前往安全付款页面</strong>。到 Stripe 页面付款后，'
        '返回 Fleet 核对余额；付款确认后才会到账，仅返回页面不会增加余额。'
        '充值不会自动购买或续费槽位，需要另外确认。如果你的账号暂时无法银行卡充值，'
        '请联系运营者。支付宝暂未开通。'
        '余额不能转让或提现，也不支付 Claude 或 Devin 订阅。</p><p>选择主机、核对价格，'
        '再确认购买。系统一次扣除所示金额，服务期从购买时起按 UTC 计算一个日历月。'
        '需要继续使用付费槽位时，请自行确认再买一个月。余额购买不会自动续费或自动充值。'
        '新槽位也可能提供独立的<strong>按月付款</strong>选项；需由你明确同意，不使用这笔余额。</p>'
        '<p>付费期结束后，新的 Fleet 访问会暂停，续费后恢复。到期不会自动归还槽位或删除文件。'
        '余额系统启用前已有的槽位保留原有安排。准备失败或账目有误时，请联系运营者核对并'
        '调整服务余额；归还槽位本身不会自动退回余额或现金。</p>',
    )


def _subscription_rental_details(cfg: Config, *, terms: bool = False) -> str:
    if not cfg.stripe_subscriptions_enabled and not terms:
        return ''
    en_body = (
        '<p>When offered for a new available slot, '
        'choose <strong>Pay monthly</strong> instead of buying one month with Fleet credit. '
        'Review the monthly USD quote and tick the recurring-payment agreement. '
        'Complete the first payment on Stripe. Stripe shows the billing dates. Each slot '
        'has its own subscription; its confirmed rate stays fixed. Fleet credit is not '
        'spent on this option. Two slots mean two independent monthly plans. Existing '
        'slots, balances and prepaid time are not enrolled or converted automatically.</p>'
        '<p>To stop one plan, open <a href="/account/subscriptions">Monthly payments</a> '
        'and choose <strong>Cancel renewal</strong> on that slot. Once confirmed, '
        'renewal stops after Stripe’s current billing period; access is limited to paid time. '
        'An unpaid invoice already issued may still be retried. Cancellation does not '
        'automatically void that invoice or refund money. '
        '<strong>Cancellation pending</strong> means it is not confirmed yet. '
        'Payment review pauses new connections, but you can still request cancellation. '
        'The general Stripe portal is paused while a payment review or cancellation is pending. '
        'Failed payment '
        'does not add more access. When paid time ends, new connections pause without '
        'automatically deleting files. Before explicitly returning a slot, wait until '
        'the monthly plan and its paid time have both ended. Your own Claude or Devin subscription '
        'remains separate.</p><p>Only one unfinished monthly checkout can be open at a time. '
        'Open Monthly payments to <strong>Continue checkout</strong> or '
        '<strong>Cancel checkout</strong> before choosing another slot. This does not limit '
        'your paid plans. An unpaid checkout closes only after Stripe confirms expiry. '
        'If payment already completed, you keep that month and confirmed cancellation stops '
        'future renewal; it does not automatically refund money. If confirmation is pending, '
        'keep checking that same checkout instead of starting a replacement.</p>'
    )
    zh_body = (
        '<p>新的可用槽位提供此选项时，可选择<strong>按月付款</strong>，'
        '而不是用 Fleet 余额购买一个月。先核对美元月费，再勾选同意每月自动付款。'
        '在 Stripe 完成首笔付款，账单日期以 Stripe 显示为准。每个槽位独立订阅，'
        '确认后的价格保持不变。两个槽位就是两份独立的月付计划。此方式不扣 Fleet 余额，'
        '也不会自动转换已有槽位、余额或预付费服务期。</p>'
        '<p>如需停止某一份计划，打开<a href="/account/subscriptions">月付管理</a>，'
        '在对应槽位选择<strong>停止续费</strong>。确认后，续费在 Stripe 当前账期结束后停止，'
        '只能使用已付费的服务时间。已有未付款账单仍可能重试扣款；取消不会自动作废账单或退款。'
        '<strong>正在确认取消</strong>表示结果尚未确认。'
        '付款核查会暂停新连接，但仍可申请取消；核查或取消结果待确认期间，暂停通用 Stripe 管理入口。'
        '付款失败不会增加可用时间；付费期结束后暂停新连接，不会自动删除文件。'
        '如需归还槽位，请等月付计划与已付费服务时间都结束后，再明确确认归还。'
        '你自己的 Claude 或 Devin 订阅仍需另外准备。</p>'
        '<p>一次只能有一笔未完成的月付结账。在“月付管理”选择<strong>继续付款</strong>或'
        '<strong>取消这次付款</strong>，再选择其他槽位；已付费的计划数量不受此限制。'
        '未付款的页面只有在 Stripe 确认过期后才会关闭。若已经付款，已付费的月份仍保留，'
        '取消确认后停止今后的续费，不会自动退款。若结果仍待确认，请继续核对同一笔结账，不要另开一笔。</p>'
    )
    if terms:
        return (
            '<div class="card" id="monthly-payments">'
            + bi('<h2>Optional monthly card payments</h2>' + en_body,
                 '<h2>可选：每月银行卡付款</h2>' + zh_body)
            + '</div>'
        )
    return (
        '<details class="doc-disclosure home-monthly" id="monthly-payments"><summary>'
        + label("Optional monthly card payments", "可选：每月银行卡付款", inline=True)
        + '<span class="summary-sub">'
        + label("Recurring Stripe billing & cancellation terms",
                "Stripe 按月续费与取消规则", inline=True)
        + '</span></summary><div class="disclosure-body">'
        + bi(en_body, zh_body)
        + '</div></details>'
    )


def _rental_pricing_details(wallet_enabled: bool = False) -> str:
    """Current catalogue policy, shared by the guide, explanation and terms."""
    return bi(
        '<p><strong>Alpha pricing.</strong> Each machine has its own monthly USD rate in the '
        '<a href="/slots">public slot catalogue</a>. Alpha pricing passes through recorded '
        'VPS and exit-IP costs, plus a monthly service fee of 10% of resource cost, with a '
        '$2 minimum per slot. Your Claude or Devin subscription and extra usage are billed '
        'separately.</p><p>Recorded costs are normalized to a calendar month. '
        'A 30-day cost is multiplied by 365/360; an annual cost is divided by 12. '
        'For a customer quote, round the normalized USD resource cost to cents, half up; '
        'calculate 10% of that amount, round the service fee half up to cents with a $2 '
        'minimum, then add the two displayed amounts. Resource costs of $8.68, $10.83, '
        '$22.28 and $27.44 therefore give totals of $10.68, $12.83, $24.51 and $30.18 '
        'per month. The fee remains $2 through $20 of resource cost.</p>',
        '<p><strong>Alpha 定价。</strong>每台主机的美元月费分别列于'
        '<a href="/slots">公开槽位目录</a>。按已记录的 VPS 与出口 IP 成本计价，'
        '另收资源成本 10% 的月度服务费，每槽位最低 $2。你自己的 Claude 或 '
        'Devin 订阅及额外用量另行付费。</p><p>已记录成本统一折算为日历月：30 天成本乘以 '
        '365/360，年付成本除以 12。报价先将折算后的美元资源成本四舍五入到美分，再取其 '
        '10% 并将服务费四舍五入到美分，服务费最低 $2，最后将两项显示金额相加。'
        '资源成本 $8.68、$10.83、$22.28 和 $27.44，分别对应月费 $10.68、$12.83、'
        '$24.51 和 $30.18。资源成本不超过 $20 时，服务费为 $2。</p>',
    ) + bi(
        '<p>The public breakdown shows VPS cost, separately recorded exit-IP cost, service '
        'fee and total. When hosting includes the exit IP, it shows the recorded bundled '
        'resource cost without inventing a split. A normalization rounding line explains '
        'any cent-level difference between individually rounded components and the '
        'rounded combined resource cost. Missing costs or costs not converted '
        'to USD make pricing unavailable. The host and IP-provider brands remain visible. '
        'ISP, Residential and Datacenter describe network types, with the same pricing formula and '
        'no separate residential premium; none guarantees quality, speed or Claude '
        'compatibility.</p>',
        '<p>公开明细展示 VPS 成本、单独记录的出口 IP 成本、服务费与总价。'
        '主机包含出口 IP 时，展示已记录的打包资源成本，不虚构拆分金额。若各项单独舍入后'
        '与合计资源成本存在美分差异，会以折算舍入行解释。成本缺失或尚未'
        '转换为美元时，价格暂不可用。主机与 IP 服务商品牌保持可见。ISP、住宅与机房只描述'
        '网络类型，均采用同一公式，不另加住宅溢价；这些类型不保证质量、速度或 '
        'Claude 兼容性。</p>',
    ) + _alpha_stage_details() + (_wallet_rental_details() if wallet_enabled else bi(
        '<p>For operator-managed slots, agree the price and paid period with the operator. '
        'That arrangement does not charge automatically, renew automatically '
        'or rewrite past payments.</p>',
        '<p>由运营方管理的槽位，价格及服务有效期直接与运营者约定；该方式不会自动扣款、自动续费，'
        '也不会改写过去的付款记录。</p>',
    )) + bi(
        '<p>Retired machines are removed from the rental catalogue. A temporarily '
        'offline machine that remains in service still appears on '
        '<a href="/status#slot-machines">Status</a>. Retirement does not release an '
        'existing holder or delete their account and payment history.</p>',
        '<p>已退役主机会从出租目录移除。仍在运营、只是暂时离线的主机继续显示在'
        '<a href="/status#slot-machines">服务状态</a>中。退役不会自动归还已有持有者的'
        '槽位，也不会删除其账号或付款历史。</p>',
    )


def _alpha_stage_details() -> str:
    """Describe the current stage without turning a personal trial into a guarantee."""
    return bi(
        '<p><strong>Alpha — Early Access.</strong> The service is still being tested and '
        'has not launched commercially. The operator has personally used one residential '
        'slot with encouraging results; reliability across providers, configurations and '
        'multiple users is still being evaluated. Alpha pricing is introductory and may '
        'change for future billing periods. You will receive an updated quote before '
        'renewal if pricing changes; an already agreed billing period retains its agreed '
        'price.</p>',
        '<p><strong>Alpha — 早期体验。</strong>服务仍在测试，尚未正式商业发布。运营者'
        '亲自使用过一个住宅槽位，结果令人鼓舞，但不同服务商、配置及多用户场景的可靠性'
        '仍待评估。Alpha 价格为初期价格，未来计费周期可能调整。如有变更，续期前会提供'
        '更新报价；已约定计费周期仍执行原约定价格。</p>',
    )


def _available_slot_browsing(wallet_enabled: bool = False) -> str:
    """Keep choosing an unallocated machine separate from managing held slots."""
    if wallet_enabled:
        return bi(
            '<p>Open <a href="/account/available">Browse available slots</a>. Search by '
            'host provider, IP provider or machine label, and review the monthly USD '
            'price. Choose <strong>Review price</strong>, then confirm the price on '
            'the next page. A successful purchase deducts that amount from your service '
            'balance once and takes you back to <a href="/account">Your slots</a>. '
            'Browsing or opening the confirmation page does not spend credit.</p>',
            '<p>打开<a href="/account/available">浏览可用槽位</a>，按主机服务商、IP 服务商或'
            '主机标签搜索，核对美元月费。选择<strong>确认价格</strong>，在下一页确认价格。'
            '购买成功后，系统只扣一次服务余额，并返回<a href="/account">我的槽位</a>。'
            '浏览列表或打开确认页不会扣费。</p>',
        )
    return bi(
        '<p><a href="/account">Your slots</a> keeps your held slots, controls and usage '
        'together. To add a slot, choose <a href="/account/available">Browse available '
        'slots</a>. This signed-in page lets you search by host provider, IP provider or '
        'public machine label such as Machine 7, and filter by provider and network type '
        '(ISP, Residential or Datacenter). Results appear in pages of up to 20 machines. Review a '
        'machine’s price and cost breakdown, then claim that machine; you return to Your '
        'slots to manage it. Your allowance and the existing eligibility checks still '
        'apply, and claiming does not charge you automatically.</p>',
        '<p><a href="/account">我的槽位</a>集中展示你持有的槽位、操作和用量。'
        '需要增加槽位时，选择<a href="/account/available">浏览可用槽位</a>。此页面需要'
        '登录，可以按主机服务商、IP 服务商或“主机 7”等公开主机标签搜索，并按服务商及'
        '网络类型（ISP、住宅或机房）筛选；每页最多展示 20 台主机。先核对主机价格与成本明细，'
        '再领取该主机，随后返回“我的槽位”管理。原有槽位额度及领取条件仍然适用，'
        '领取不会自动扣款。</p>',
    )


def _public_slot_catalogue(wallet_enabled: bool = False) -> str:
    """Explain public discovery while keeping claims in the signed-in account flow."""
    if wallet_enabled:
        return bi(
            '<p>The <a href="/slots">public slot catalogue</a> shows host and IP providers, '
            'network types, availability and monthly prices. These labels describe the '
            'machine; they do not guarantee model compatibility or speed. Browsing does '
            'not reserve a machine. Sign in to choose a slot and review its purchase.</p>',
            '<p><a href="/slots">公开槽位目录</a>展示主机与 IP 服务商、网络类型、可用状态和月费。'
            '这些标签描述机器，不保证模型兼容性或速度。浏览不会预留主机；购买时请先登录，'
            '再选择槽位并核对价格。</p>',
        )
    return bi(
        '<p>The homepage’s Slots &amp; pricing section shows up to three real configuration '
        'examples. Open the <a href="/slots">full public slot catalogue</a> for machine '
        'providers, network types, current availability and Alpha price breakdowns. Search '
        'host/IP-provider brands or a public label such as Machine 7, filter by provider '
        'and IP type, and browse pages of up to 20 machines. The purple Residential, blue ISP '
        'and gray Datacenter badges name network types; their text and color do not rank '
        'quality or guarantee Claude compatibility. Browsing does not reserve a slot. Sign in and '
        'use <a href="/account/available">Browse available slots</a> to choose and claim '
        'a machine within your allowance.</p>',
        '<p>首页“槽位与价格”展示最多三个实际配置示例。打开<a href="/slots">完整公开槽位目录</a>'
        '可查看主机服务商、网络类型、当前可用状态与 Alpha 报价明细。可按主机／IP 服务商'
        '或“主机 7”等公开标签搜索，按服务商与 IP 类型筛选，每页最多展示 20 台主机。'
        '紫色住宅、蓝色 ISP 与灰色机房 IP 标签描述网络类型；文字与颜色不代表质量排名，'
        '也不保证 Claude 兼容性。浏览不会预留槽位。领取时请先登录，再通过'
        '<a href="/account/available">浏览可用槽位</a>，在自己的额度内选择主机。</p>',
    )


def _contact_zh(cfg: Config) -> str:
    return contact(cfg) if cfg.contact_email else "向你提供此页面的运营者"


def contact(cfg: Config) -> str:
    """How to reach the operator, in the words a sentence needs.

    Slots are sold person to person, so without a published address the right
    answer is the person who sent the link; an address is shown only once the
    operator has chosen to publish one.
    """
    if cfg.contact_email:
        address = escape(cfg.contact_email)
        return f'<a href="mailto:{address}">{address}</a>'
    return "the person who sent you this page"


def _wallet_buy_steps(cfg: Config) -> str:
    if cfg.stripe_subscriptions_enabled:
        return '<ol class="buy"><li>' + bi(
            '<a href="/account">Sign in with Google</a> to create your Fleet account.',
            '<a href="/account">使用 Google 登录</a>，创建 Fleet 用户账号。', inline=True,
        ) + '</li><li>' + bi(
            '<a href="/account/available">Choose a slot</a> and review its USD monthly price.',
            '<a href="/account/available">选择槽位</a>，核对美元月费。', inline=True,
        ) + '</li><li>' + bi(
            'Use Fleet credit for one month, or choose <strong>Pay monthly</strong> when '
            'offered. Agree to recurring payments only if you want them.',
            '可用 Fleet 余额购买一个月，或选择提供的<strong>按月付款</strong>。'
            '只有你明确同意，才会开通每月付款。', inline=True,
        ) + '</li></ol>'
    return '<ol class="buy"><li>' + bi(
        '<a href="/account">Sign in with Google</a> to create your Fleet account.',
        '<a href="/account">使用 Google 登录</a>，创建 Fleet 用户账号。', inline=True,
    ) + '</li><li>' + bi(
        'On Your slots, choose <strong>Add credit</strong>, select a USD amount, '
        'then continue to secure payment on Stripe.',
        '在“我的槽位”点击<strong>充值</strong>，选择美元金额，再前往 Stripe 安全付款。',
        inline=True,
    ) + '</li><li>' + bi(
        '<a href="/account/available">Choose a slot</a>, review its monthly price, then '
        'confirm the purchase. Your balance pays for one month. Renew only when you choose.',
        '<a href="/account/available">选择槽位</a>、核对月费，再确认购买。余额支付一个月，'
        '续费由你自己确认。', inline=True,
    ) + '</li></ol>'


def _page(
    here: str,
    title: str,
    body: str,
    width: str = "doc",
    viewer: Optional[Viewer] = None,
    canonical: str = "",
) -> str:
    """A docs page with its current navigation link marked."""
    body += bi(
        '<p class="sub doc-foot-note"><a href="/docs/library">Documentation</a> &mdash; '
        "the gateway explained simply, account choices and platform comparison.</p>",
        '<p class="sub doc-foot-note"><a href="/docs/library">使用文档</a>：'
        "网关通俗说明、账号选择与平台对比。</p>",
    )
    return _shell(
        title, body, extra_css=DOCS_CSS, here=here, width=width, viewer=viewer, canonical=canonical
    )


# -- the overview -------------------------------------------------------------------


def _icon(paths: str) -> str:
    """A line icon in the text's own colour, so it follows the theme."""
    return (
        f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">{paths}</svg>'
    )


ICONS = {
    "account": _icon(
        '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M7.5 9.5l3 2.5-3 '
        '2.5M12.5 15h4"/>'
    ),
    "machine": _icon(
        '<rect x="3.5" y="4" width="17" height="6.5" rx="2"/><rect x="3.5" y="13.5" '
        'width="17" height="6.5" rx="2"/><path d="M7 7.25h3M7 16.75h3"/><circle '
        'cx="16.5" cy="7.25" r=".9"/><circle cx="16.5" cy="16.75" r=".9"/>'
    ),
    "usage": _icon('<path d="M4 19v-8M9.33 19V6M14.67 19v-5M20 19V9"/>'),
}


def _demo() -> str:
    """The landing page's picture: a slot, as its holder's own page shows it.

    Uses the shared usage meter for an illustrative, Anthropic-verified Ultra
    account. This is not a live reading or a plan-based inference about a user.
    Hidden from screen readers; the caption identifies the example.
    """
    sample_time = 1_800_000_000
    usage, _ = _quota_panel(
        {"checked_at": sample_time, "week": {"used_pct": 41}}, sample_time,
        include_help=False,
    )
    return (
        '<figure class="hero-demo"><div class="demo-card" aria-hidden="true"><div '
        'class="demo-head"><b>slot-4821</b><span class="pill assigned">'
        + label("In use", "使用中", inline=True)
        + "</span></div>"
        '<div class="demo-body">'
        + bi(
            '<p class="demo-meta">machine last heard 12s ago</p>',
            '<p class="demo-meta">机器在 12 秒前报告了状态</p>',
        )
        + bi(
            '<p class="signed">Signed in as <strong>alice@example.com</strong> &middot; '
            "Ultra plan.</p>",
            '<p class="signed">已登录 <strong>alice@example.com</strong> &middot; Ultra '
            "订阅。</p>",
        )
        + bi(
            '<p class="rc on">CC Fleet CLI is ready: run <strong>ccfleet claude</strong>.</p>',
            '<p class="rc on">CC Fleet CLI 已就绪，运行 <strong>ccfleet claude</strong> '
            "即可开始。</p>",
        )
        + '<div class="demo-usage">'
        + usage
        + "</div></div></div>"
        "<figcaption>"
        + bi(
            "Illustrative Ultra account verified by Anthropic: weekly usage, with no "
            "five-hour limit. Your own slot shows the windows Claude reports for your account.",
            "示意：经 Anthropic 验证的 Ultra 账号，显示每周用量，没有五小时限制。"
            "你的槽位只显示 Claude 为你账号上报的用量窗口。",
            inline=True,
        )
        + "</figcaption></figure>"
    )


def overview(
    cfg: Config,
    viewer: Optional[Viewer] = None,
    *,
    price: Optional[pricing.Price] = None,
    health: Optional[str] = None,
    ranking: Optional[Mapping[str, Any]] = None,
    catalogue: str = "",
    per_slot_pricing: bool = False,
    wallet_enabled: bool = False,
) -> str:
    """The site's front page: the bare address and /docs serve it alike, and
    it names the bare address as the one to keep. At its top, whether the
    service is up: ``health`` is the status page's banner level
    (statuspage.health), or None to say only "Status"."""
    # Straight into Google's sign-in when it is set up; otherwise the page that
    # says it is not, rather than a button that goes nowhere. Somebody already
    # signed in is offered their slots instead of a sign-in they have done, and
    # an operator the console too, which checks the role again itself.
    how = '<a class="btn big" href="/docs/how-it-works">How it works</a>'
    if viewer is not None:
        console = (
            f'<a class="btn big" href="{escape(viewer.console_href)}">Console</a>'
            if viewer.operator
            else ""
        )
        way_in = (
            '<div class="cta-row"><a class="btn primary big" '
            f'href="{escape(viewer.slots_href)}">Your slots</a>{console}{how}</di'
            f"v>"
        )
    else:
        sign_in = "/auth/google/start?next=/account" if cfg.google_ready else "/account"
        way_in = (
            f'<div class="cta-row"><a class="btn primary big" href="{sign_in}">'
            f"Sign in "
            f"with Google</a>{how}</div>"
            '<p class="muted small">Already have a slot? '
            '<a href="/account">Go to your slots</a>.</p>'
        )
    how_zh = '<a class="btn big" href="/docs/how-it-works">了解工作方式</a>'
    if viewer is not None:
        console_zh = (
            f'<a class="btn big" href="{escape(viewer.console_href)}">管理控制台</a>'
            if viewer.operator
            else ""
        )
        way_in_zh = (
            '<div class="cta-row"><a class="btn primary big" '
            f'href="{escape(viewer.slots_href)}">我的槽位</a>'
            f"{console_zh}{how_zh}</div>"
        )
    else:
        way_in_zh = (
            f'<div class="cta-row"><a class="btn primary big" href="{sign_in}">'
            f"使用 Google 登录</a>{how_zh}</div>"
            '<p class="muted small">已经有槽位？<a href="/account">'
            "查看我的槽位</a>。</p>"
        )
    way_in = bi(way_in, way_in_zh)
    # A legacy global selling price is not evidence of current resource costs.
    paying = ("Pricing is unavailable until the recorded resource costs support a quote. "
              "Agree the quote and payment directly with the operator.")
    paying_zh = ("已记录的资源成本支持报价前，价格暂不可用。报价与付款方式直接和运营者约定。")
    if per_slot_pricing:
        paying = ('The <a href="#slot-pricing">Slots &amp; pricing</a> section shows up to '
                  'three real configuration examples. The <a href="/slots">full public '
                  'slot catalogue</a> lists providers, IP types, availability and monthly '
                  'USD quotes. Alpha pricing adds a service fee of 10% of '
                  'recorded monthly resource cost, with a $2 minimum per slot. Your Claude '
                  'or Devin subscription and any extra usage are billed separately. Choose a '
                  'machine at its displayed rate and pay the operator directly; this site '
                  'does not charge automatically or renew automatically.')
        paying_zh = ('<a href="#slot-pricing">槽位与价格</a>展示最多三个实际配置示例。'
                     '<a href="/slots">完整公开槽位目录</a>列出服务商、IP 类型、可用状态'
                     '与美元月费。'
                     'Alpha 定价在已记录的美元月度资源成本上，收取 10% 服务费，'
                     '每槽位最低 $2。Claude 或 Devin 订阅及额外用量另计。'
                     '按所示价格选择主机，直接支付给运营者；本站不会自动扣款或自动续费。')
    trial_entry = trial_privacy = ""
    if getattr(cfg, "devin_trial_enabled", False) and not getattr(cfg, "broker_only", False):
        from . import trial_routes

        trial_entry = trial_routes.entry(cfg, compact=True)
        trial_privacy = trial_routes.privacy()
    body = (
        '<section class="hero"><div class="hero-copy"><div class="hero-top">'
        + bi('<p class="eyebrow">Alpha — Early Access</p>',
             '<p class="eyebrow">Alpha — 早期体验</p>')
        + statuspage.pill(health)
        + "</div>"
        + bi(
            "<h1>Local Claude Code, your own account on your slot</h1>",
            "<h1>Claude Code 在本地运行，账号留在你的槽位</h1>",
        )
        + bi(
            '<p class="lead">Keep using Claude Code on your computer. A <strong>slot</strong> '
            "is your private account environment on a dedicated VPS and dedicated exit IP. Fleet "
            "sends supported requests through your selected slot to Anthropic, or to "
            'native Devin when your own slot is verified. Your tools and saved files stay '
            'local.</p>',
            '<p class="lead">继续在自己的电脑使用 Claude Code。<strong>槽位</strong>是在专属 '
            "VPS 与专属出口 IP 上，为你的账号准备的独立环境。Fleet 把支持的请求经由你选定的槽位"
            '发给 Anthropic；自己的槽位通过验证后，也能选择原生 '
            'Devin。工具和保存的文件仍在本机。</p>',
        )
        + way_in
        + "</div>"
        + _demo()
        + '</section>' + trial_entry + '<section class="band">'
        + bi("<h2>What you get</h2>", "<h2>你会获得什么</h2>")
        + bi(
            '<p class="band-lead">One familiar coding tool, with your provider choice saved '
            'on the website. For private slots, Anthropic is the default; Devin is '
            'an own-account pilot.</p>',
            '<p class="band-lead">继续使用熟悉的编程工具，在网页选择模型服务。默认使用 '
            "Anthropic；Devin 目前为自有账号试点。</p>",
        )
        + '<div class="features"><div class="feature">'
        + ICONS["account"]
        + bi("<h3>Your own Linux account</h3>", "<h3>独立的 Linux 用户环境</h3>")
        + bi(
            "<p>A slot home isolated from other slot users, with room for your tools. "
            "Administrators retain root access.</p>",
            "<p>槽位有自己的主目录，与其他槽位用户隔离，你可以安装自己的工具。机器管理员仍"
            "拥有 root 权限。</p>",
        )
        + '</div><div class="feature">'
        + ICONS["machine"]
        + bi("<h3>Your native local workflow</h3>", "<h3>熟悉的本地工作方式</h3>")
        + bi(
            "<p>Original Claude Code, local tools and native history; no project upload or "
            "filesystem mount.</p>",
            "<p>使用原版 Claude Code、本地工具和原生会话记录；无需上传整个项目，也不需要挂"
            "载文件夹。</p>",
        )
        + '</div><div class="feature">'
        + ICONS["usage"]
        + bi("<h3>Connect from your terminal</h3>", "<h3>从本机终端连接</h3>")
        + bi(
            "<p>Use an already paired Fleet client, or connect original Claude Code with "
            'your Fleet address and connection key. '
            '<a href="/docs/library/docs/public-gateway.html#keys">'
            "Connection steps</a>.</p>",
            "<p>使用已配对的 Fleet 客户端，或用 Fleet 地址与连接密钥直接配置原版 Claude Code。"
            '<a href="/docs/library/docs/public-gateway.html#keys">查看连接步骤</a>。</p>',
        )
        + '</div></div></section><section class="band two"><div class="card">'
        + bi("<h2>What you need</h2>", "<h2>开始前需要什么</h2>")
        + "<ul>"
        + "<li>"
        + bi(
            'For Anthropic, your own paid Claude plan that includes Claude Code: '
            '<strong>Pro, Max, Ultra, Team '
            "or Enterprise</strong>. You sign that account in to your slot once; API keys "
            "do not replace that subscription sign-in.",
            '使用 Anthropic 时，需要你自己的 Claude 付费订阅，并且包含 Claude '
            'Code：<strong>Pro、Max、Ultra、Team 或 '
            "Enterprise</strong>。你需要亲自在槽位上登录该账号，普通 API key "
            "不能代替这一步。",
            inline=True,
        )
        + "</li>"
        + '<li>' + bi(
            'For Devin, your own Devin plan and an operator-enabled, verified slot. '
            '<a href="/docs/library/docs/devin.html#connect">Devin setup</a> · '
            '<a href="/docs/library/docs/devin.html#prices">Compare subscription prices</a>.',
            '使用 Devin 时，需要自己的 Devin 订阅，以及运营者开通并验证的槽位。'
            '<a href="/docs/library/docs/devin.html#connect">Devin 设置说明</a> · '
            '<a href="/docs/library/docs/devin.html#prices">订阅价格对比</a>。', inline=True,
        ) + '</li>'
        + "<li>"
        + bi("A Google account, to sign in here.", "一个 Google 账号，用于登录本站。", inline=True)
        + "</li>"
        + "</ul>"
        + bi(
            '<p><strong>Your plan sets your limits.</strong> Max has five-hour and weekly '
            'limits. Ultra (formerly Max 20x) removes the five-hour limit for accounts '
            'verified by Anthropic; weekly and model-specific limits still apply. '
            'Fleet does not increase your Claude allowance. '
            '<a href="https://claude.com/pricing">Current Claude plans</a> · '
            '<a href="https://support.claude.com/en/articles/17728952-what-is-the-ultra-plan">'
            'Ultra limits and verification</a>.</p>',
            '<p><strong>用量限制由你的订阅决定。</strong>Max 有五小时和每周限制。'
            'Ultra（原 Max 20x）仅为经 Anthropic 验证的账号取消五小时限制，每周及特定模型的限制'
            '仍然适用。Fleet 不会增加你的 Claude 额度。'
            '<a href="https://claude.com/pricing">Claude 当前订阅方案</a> · '
            '<a href="https://support.claude.com/en/articles/17728952-what-is-the-ultra-plan">'
            'Ultra 限制与验证说明</a>。</p>',
        )
        + bi(
            '<p class="callout">For paid private slots, ccfleet sells the machine, not Claude '
            'or Devin subscriptions. They use only your own provider sign-in; '
            'your private slot and '
            'sign-in are never assigned to another customer. The optional daily Devin trial '
            'is a separate Fleet-managed service, only when Try Devin is offered.</p>',
            '<p class="callout">付费私人槽位提供托管机器，不包含 Claude 或 Devin 订阅。'
            '私人槽位只使用你自己的服务登录，不会将你的私人槽位或登录分给其他用户。'
            '可选的每日 Devin 试用是独立的 Fleet 管理服务，仅在显示「试用 Devin」时提供。</p>',
        )
        + '</div><div class="card">'
        + bi("<h2>How to buy</h2>", "<h2>如何开通</h2>")
        + (_wallet_buy_steps(cfg) if wallet_enabled or cfg.stripe_subscriptions_enabled
           else '<ol class="buy">'
        + "<li>"
        + bi(
            'First <a href="/account">sign in once</a> with Google, so there is an account '
            "to switch on.",
            '先用 Google <a href="/account">登录一次</a>，创建一个可以开通槽位的用户账号。',
            inline=True,
        )
        + "</li>"
        + "<li>"
        + bi(
            f"Then ask {contact(cfg)} for a slot, and pay them. {paying}",
            f"然后联系 {_contact_zh(cfg)} 购买槽位。{paying_zh}",
            inline=True,
        )
        + "</li>"
        + "<li>"
        + bi(
            'Once they have switched it on, a <span class="btnlabel">Claim a slot</span> '
            "button is waiting on your page.",
            '开通后，你的页面会出现 <span class="btnlabel">领取槽位</span> 按钮。',
            inline=True,
        )
        + "</li>"
        + '</ol>')
        + bi(
            '<p class="callout"><strong>Transparent billing:</strong> Alpha slot rental passes '
            'through recorded VPS and exit-IP costs plus a 10% service fee ($2 minimum per slot). '
            'Credit purchases cover one UTC calendar month with no automatic renewal; monthly '
            'card plans start only after explicit agreement.</p>',
            '<p class="callout"><strong>透明计费：</strong>Alpha 槽位月费按已记录的 VPS 与出口 IP '
            '成本加收 10% 服务费（每槽位最低 $2）。余额购买按 UTC 覆盖一个日历月，不会自动续费；'
            '银行卡月付仅在你明确同意后开通。</p>',
        )
        + '</div></section>'
        + '<section class="alpha-band"><div>'
        + bi('<h2>Alpha — Early Access</h2>', '<h2>Alpha — 早期体验</h2>')
        + '</div><div class="alpha-band-body">'
        + _alpha_stage_details()
        + '</div></section>'
        + catalogue
        + public_usage_panel(ranking)
        + '<section class="band">'
        + bi("<h2>Read next</h2>", "<h2>继续了解</h2>")
        + '<div class="next">'
        '<a href="/docs/guide"><b>'
        + label("Getting started", "开始使用", inline=True)
        + "</b><span>"
        + bi(
            "From buying to your first session, step by step.",
            "从开通槽位到第一次会话，按步骤开始。",
            inline=True,
        )
        + "</span></a>"
        '<a href="/docs/how-it-works"><b>'
        + label("How it works", "工作方式", inline=True)
        + "</b><span>"
        + bi(
            "Where your work runs, who can see what, and how it is kept up to date.",
            "工作在哪里运行、谁能看到内容，以及如何更新。",
            inline=True,
        )
        + '</span></a><a href="/privacy"><b>'
        + label("Privacy", "隐私说明", inline=True)
        + "</b><span>"
        + bi(
            "What we keep about you, why, and for how long.",
            "我们保存哪些信息、为什么保存，以及保存多久。",
            inline=True,
        )
        + '</span></a><a href="/status"><b>'
        + label("Status", "服务状态", inline=True)
        + "</b><span>"
        + bi(
            "Whether this site and the machines are up, now and over the last 90 days.",
            "查看网站和机器的当前状态，以及过去 90 天记录。",
            inline=True,
        )
        + "</span></a></div></section>"
    )
    body += _subscription_rental_details(cfg) + trial_privacy
    return _page("/", "about", body, width="", viewer=viewer, canonical="/")


# -- getting started ----------------------------------------------------------------


def _model_connections(cfg: Config, *, framed: bool = True) -> str:
    """Account choices, shared examples and stable anchors."""
    base_url = escape((cfg.public_url or "https://ccfleet.io").rstrip("/"))
    container_class = "card" if framed else "routing-guide"
    choices = (
        (
            "Only one account",
            "只使用指定账号",
            "Select slot-1234 only",
            "只选 slot-1234",
            "Every request uses slot-1234. Owning slot-5678 does not add it automatically; "
            "if slot-1234 is unavailable, this connection reports the error.",
            "每条请求只使用 slot-1234。即使你还持有 slot-5678，也不会自动使用它；"
            "slot-1234 不可用时，这个连接会报错。",
        ),
        (
            "Priority",
            "按优先级选择",
            "slot-1234 first, slot-5678 second",
            "slot-1234 为第一选择，slot-5678 为备选",
            "Each request prefers the highest-priority eligible slot. A safe failure can "
            "use slot-5678. After slot-1234 recovers and its brief cooldown ends, "
            "a later request may use slot-1234 again.",
            "每条请求优先选可用、排序最前的槽位。遇到可以安全切换的失败时才用 slot-5678；slot-1234 "
            "恢复且短暂等待结束后，后续请求可能重新使用 slot-1234。",
        ),
        (
            "Sticky",
            "保持会话账号",
            "slot-1234 first, slot-5678 second; keep each conversation on one account",
            "slot-1234 优先、slot-5678 备选；同一会话尽量保持同一账号",
            "Once a normal response starts on slot-5678, later requests in that conversation "
            "prefer slot-5678 while the assignment is remembered and slot-5678 remains "
            "eligible. A new conversation starts from your priority order.",
            "如果安全切换后 slot-5678 开始正常回复，这个会话后续会优先使用 "
            "slot-5678，只要服务仍记得这个选择且 slot-5678 仍可用。新会话从你设置的优先顺序开始。",
        ),
    )
    cards = []
    for title, title_zh, selected, selected_zh, description, description_zh in choices:
        cards.append(
            '<div class="connection-choice"><h3>'
            + label(title, title_zh, inline=True)
            + '</h3><p class="muted">'
            + label(selected, selected_zh, inline=True)
            + "</p>"
            + bi(f"<p>{description}</p>", f"<p>{description_zh}</p>")
            + "</div>"
        )
    return (
        f'<div class="{container_class}" id="model-connections">'
        + bi(
            "<h2>Choose the accounts your model connection may use</h2>",
            "<h2>选择模型连接可以使用的账号</h2>",
        )
        + bi(
            "<p>Think of a connection as a saved delivery address plus a key, and a slot "
            "as one signed-in account environment. The website manages these choices; the "
            "CLI is an alternative way to save them. You do not need to configure both.</p>",
            "<p>可以把模型连接理解为“保存的收件地址，加上一把钥匙”，槽位则是已经登录一个账"
            "号的环境。网页用于管理这些选择，CLI 也能完成配置；不需要把两种方式都操作一遍。"
            "</p>",
        )
        + '<div class="connection-choices">'
        + "".join(cards)
        + "</div>"
        + bi(
            '<p><strong>On the website:</strong> open <a href="/account#gateway">Your '
            "slots → Advanced connections</a>. Give slot-1234 priority <code>1</code> and "
            "slot-5678 priority <code>2</code>; leave any excluded slot blank. "
            "Priorities must be unique. "
            "Choose your routing mode, then save. Only your own held slots are selectable, "
            "and each needs a usable Claude sign-in before it can receive requests.</p>",
            '<p><strong>在网页上：</strong>打开<a href="/account#gateway">我的槽位 → 高级连接设置'
            "</a>。只用 slot-1234 时，仅给 slot-1234 填 <code>1</code>；"
            "需要 slot-5678 备选时，再给 slot-5678 填 <code>2</code>。"
            "不想使用的槽位留空，排序数字不能重复。选择路由方式后保存。只能"
            "选择你自己持有的槽位，而且各槽位需要有效的 Claude 登录才能接收请求。</p>",
        )
        + bi(
            "<p><strong>In the CLI:</strong> after pairing, choose one of these examples. "
            "Replace these examples with the names on Your slots. First update the client with "
            "<code>ccfleet update</code>. Explicit <code>--slots</code> selects the configured "
            "pool for future launches after readiness succeeds.</p>",
            "<p><strong>使用 CLI：</strong>完成配对后，先运行 <code>ccfleet update</code>，"
            "再按需求选择下面的一条命令，"
            "把示例名称换成“我的槽位”中的名称。明确指定 <code>--slots</code> 后，"
            "就绪检查通过时，后续启动会使用所配置的槽位池。</p>",
        )
        + "<pre><code>ccfleet gateway setup --slots slot-1234 --provider anthropic\n"
        "ccfleet gateway setup "
        "--slots slot-1234 slot-5678 --routing priority --provider anthropic\n"
        "ccfleet gateway setup --slots slot-1234 slot-5678 --routing sticky "
        "--provider anthropic</code></pre>"
        + bi(
            "<p><strong>Keep sessions together:</strong> use <code>--routing sticky</code>. "
            "The order still matters: slot-1234 is tried first for a new conversation, "
            "with slot-5678 as backup. <code>--routing priority</code> instead checks that "
            "order for every request. These are two distinct policies.</p>",
            "<p><strong>保持会话账号：</strong>使用 <code>--routing sticky</code>。"
            "顺序仍然有效：新会话优先使用 slot-1234，slot-5678 为备选。"
            "<code>--routing priority</code> 则会在每条请求时重新检查顺序；这是两种不同策略。</p>",
        )
        + bi(
            "<p><strong>Return from a fixed slot to the pool:</strong> "
            "<code>ccfleet use slot-5678</code> saves a single-slot override. To clear that "
            "override and follow the gateway policy, run the commands below. This keeps "
            "your pairings and keys. With several selected slots, the check should show "
            "<code>configured slot pool</code>; a slot name means a fixed route "
            "is still active.</p>",
            "<p><strong>从固定槽位回到槽位池：</strong><code>ccfleet use slot-5678</code> "
            "会保存单槽位固定选择。下面的命令清除这个选择，重新遵循网关策略，"
            "保留配对和密钥。选了多个槽位时，检查应显示 <code>configured slot pool</code>；"
            "如果显示具体槽位名称，说明仍在固定使用单槽位。</p>",
        )
        + "<pre><code>ccfleet use --pool\nccfleet gateway status\n"
        "ccfleet claude --check\nccfleet claude</code></pre>"
        + bi(
            "<p><code>ccfleet list</code> shows the saved local routing mode and connection "
            "order. <code>ccfleet list --remote</code> refreshes current slot names and "
            "ownership. Neither list tells you which slot is serving an individual "
            "conversation. Start a new local launch to use a changed connection; existing "
            "launches keep their saved connection key.</p>",
            "<p><code>ccfleet list</code> 显示已保存的本地路由方式和连接顺序；"
            "<code>ccfleet list --remote</code> 刷新当前槽位名称与归属。"
            "列表不会显示某个会话此刻由哪个槽位处理。更改连接后，请重新启动本地会话；"
            "已有进程继续使用启动时保存的连接密钥。</p>",
        )
        + bi(
            "<p>For one launch, <code>ccfleet claude --slot slot-1234</code> pins a slot already "
            "selected for that connection and disables backup switching for that launch. "
            "It cannot add an unselected slot or someone else&#x27;s account.</p>",
            "<p>只想让这次启动固定使用 slot-1234，可以运行 "
            "<code>ccfleet claude --slot slot-1234</code>。slot-1234 "
            "必须已经在这个连接的选择范围内；固定后，这次启动不会切到备选槽位，也不能借此使"
            "用未选中的槽位或其他用户的账号。</p>",
        )
        + bi(
            "<p><strong>Safe switching has limits.</strong> A known failure before "
            "sending, or a supported explicit upstream rejection marked safe to retry, can "
            "try the next selected slot. If sending has begun and the result is uncertain, "
            "the gateway stops instead of guessing. Once public response headers are sent, "
            "a broken stream ends without switching or replay, even before any text "
            "appears. An invalid connection key or malformed request needs correction, not "
            "another account.</p>",
            "<p><strong>切换只发生在确定安全时。</strong>请求发出前已确认的连接失败，或上游"
            "明确返回、且被标为可以重试的特定拒绝，可以尝试下一个已选槽位。如果已经开始发送"
            "，却不知道对方是否收到，网关会停止，不会猜测重发。一旦已向客户端发送回复头，即"
            "使屏幕还没出现文字，流中断时也不会换账号重发。连接密钥错误或请求格式错误，需要"
            "先修正问题，换账号不能解决。</p>",
        )
        + bi(
            "<p>Sticky selection needs a usable conversation identifier. Native Claude "
            "Code supplies supported identifiers; compatible clients can send "
            "<code>X-CCFleet-Session</code>. Without one, priority order applies. The "
            "gateway remembers an assignment in bounded runtime memory for up to 24 hours "
            "after a normal response starts; restarts, configuration changes or eviction "
            "can reset it. Switching does not move files, merge credentials or combine "
            "plan limits. Your conversation history stays local.</p>",
            "<p>保持会话账号需要可识别的会话标识。原版 Claude Code "
            "提供受支持的标识；兼容客户端可发送 <code>X-CCFleet-Session</code>。没有标识时"
            "按优先级选择。网关只在有限的运行时内存中保存选择，从正常回复开始起最多保留 24 "
            "小时；重启、配置变更或缓存淘汰可能重置它。切换不会搬动文件、合并登录凭证或叠加"
            "订阅配额，会话记录仍留在本地。</p>",
        )
        + "<h3>"
        + label("Understand the address", "理解连接地址", inline=True)
        + "</h3>"
        + f"<pre><code>Base URL: {base_url}\nPOST {base_url}/v1/messages</code>"
        f"</pre>"
        + bi(
            "<p>The Base URL is the service address saved by your client; saving it does "
            "not create a local server or store messages there. <code>/v1/messages</code> "
            "is the Messages API-compatible path on our service. The path name does not "
            "mean this hostname is owned by Anthropic. Our gateway receives the HTTPS "
            "request, selects your slot, and that slot connects to Anthropic. The "
            "connection key authenticates you to CC Fleet; it is not a Claude credential "
            "or an Anthropic paid API key.</p>",
            "<p>Base URL 是客户端保存的服务地址。保存地址不会创建本地服务器，也不表示消息存"
            "放在这里。<code>/v1/messages</code> 是我们服务上的 Messages API "
            "兼容路径；路径名称相同，不代表这个域名归 Anthropic 所有。HTTPS 请求先到我们的"
            "网关，由网关选槽位，再由槽位连接 Anthropic。连接密钥用于向 CC Fleet "
            "证明访问权限，不是 Claude 登录凭证，也不是 Anthropic 付费 API key。</p>",
        )
        + bi(
            "<p><strong>Privacy:</strong> your laptop encrypts the connection to the gateway, but "
            "the gateway decrypts it to route the request and can read model messages and replies. "
            "The slot keeps its native Claude credential. Local tools may include file "
            "contents in model context; keeping files local does not mean that no file "
            "content can leave the computer.</p>",
            "<p><strong>隐私边界：</strong>电脑到网关的连接有加密，但网关"
            "为了路由会解密，因此可以读取模型消息和回复。原生 Claude "
            "凭证仍保存在槽位。工具可能把文件内容放入模型上下文；文件留在本地，不等于任何文"
            "件内容都不会离开电脑。</p>",
        )
        + bi(
            "<p>Machine administrators have root access and can inspect your slot. "
            "They may also alter relayed replies, which can influence local tool actions. "
            "Choose local permissions accordingly and keep only data you trust them to handle.</p>",
            "<p>机器管理员拥有 root 权限，能检查你的槽位，也可能修改转发的回复，"
            "进而影响本地工具行为。请选择合适的本地权限，"
            "并只放入你愿意信任服务方处理的数据。</p>",
        )
        + bi(
            '<p>For the architecture, routing comparison and dated evidence, read <a '
            'href="/docs/library/docs/platform-comparison.html">Fleet architecture and '
            'verification</a>. The recorded '
            "verification on October 11, 2026 used one actual live account; multi-slot "
            "routing and faults used controlled peers, not two live accounts. See <a "
            'href="/docs/library/docs/public-gateway.html#verification">verification '
            "scope</a> for the evidence.</p>",
            '<p>架构、路由对比与有日期的验证记录见<a '
            'href="/docs/library/docs/platform-comparison.html'
            '">Fleet 架构与验证</a>。2026 年 10 月 11 日记录的真实线上验证使用了一个实际账号；多槽'
            "位路由和故障使用受控测试，并非两个真实账号的线上实测。证据范围见<a "
            'href="/docs/library/docs/public-gateway.html#verification">验证说明</a>。</p>',
        )
        + "</div>"
    )


def _advanced_model_connections(cfg: Config) -> str:
    """One accessible disclosure, with no nested card or cramped three-column copy."""
    return (
        '<details class="card routing-details doc-disclosure"><summary>'
        + label('Advanced Anthropic account routing', 'Anthropic 账号路由进阶说明', inline=True)
        + '</summary>' + _model_connections(cfg, framed=False) + '</details>'
    )


def _domain_move() -> str:
    return (
        '<div class="card" id="new-domain">'
        + bi("<h2>New address, same account</h2>", "<h2>地址换新，账号不变</h2>")
        + bi(
            '<p>Our address is <strong>https://ccfleet.io</strong>. Fleet client '
            '0.2.6 uses it for HTTPS and secure WebSocket connections, including when '
            'your saved setup still contains the old standard address. Your connection '
            'keys, selected slots and sign-ins stay the same.</p>',
            '<p>新地址是 <strong>https://ccfleet.io</strong>。Fleet 客户端 0.2.6 '
            '通过它建立 HTTPS 和安全 WebSocket 连接；即使已保存的配置仍写着旧标准地址，'
            '新版也会使用新地址。连接密钥、所选槽位和登录保持不变。</p>',
        )
        + bi(
            '<p><strong>Try the fixed 0.2.6 client beside your working one.</strong> '
            'If your current Fleet CLI is already connected, install the separate '
            '<code>ccfleet-next</code> command:</p>',
            '<p><strong>先并排试用固定的 0.2.6 版本。</strong>如果现有 Fleet CLI 已连接好，'
            '可以安装独立的 <code>ccfleet-next</code> 命令：</p>',
        )
        + '<pre><code>curl -fsSL https://raw.githubusercontent.com/cdcupt/ccfleet/main/'
        'laptop/install.sh | bash -s -- --next\n'
        '$HOME/.local/bin/ccfleet-next version --json\n'
        '$HOME/.local/bin/ccfleet-next local --check\n'
        '$HOME/.local/bin/ccfleet-next local</code></pre>'
        + bi(
            '<p>This verifies a signed release and adds a separate launcher. It reuses '
            'your saved connection and local Claude history. It keeps your existing '
            '<code>ccfleet</code> executable and running sessions. The readiness check '
            'does not call a model or upload a project. You do not need to pair again '
            'or create another connection key for this address change.</p>',
            '<p>安装会验证发布签名，并添加独立启动器；它复用已保存的连接和本地 Claude '
            '历史，保留现有 <code>ccfleet</code> 程序与正在运行的会话。就绪检查不调用模型，'
            '也不上传项目。更换这个地址不需要重新配对或创建连接密钥。</p>',
        )
        + bi(
            '<p>To update your usual launcher later, run <code>ccfleet update</code>. '
            '<code>ccfleet update --rollback</code> restores its previous client. '
            'Already running sessions keep their original process. The old API address '
            'remains available during the transition.</p>',
            '<p>以后想更新常用启动器时，运行 <code>ccfleet update</code>；需要回退时，'
            '运行 <code>ccfleet update --rollback</code>。已运行的会话继续使用原进程。'
            '过渡期间，旧 API 地址继续可用。</p>',
        )
        + '</div>'
    )


def _version_choices() -> str:
    return (
        '<div class="card" id="versions">'
        + bi("<h2>Three versions, three different updates</h2>", "<h2>三个版本，分别更新</h2>")
        + bi(
            "<p><strong>CC Fleet on your computer:</strong> run <code>ccfleet "
            "update</code> to update the Fleet launcher and connection helpers. This does "
            "not update either copy of Claude Code.</p>",
            "<p><strong>电脑上的 CC Fleet：</strong>运行 <code>ccfleet update</code>，更新"
            "启动器和连接辅助程序。这不会更新电脑或槽位上的 Claude Code。</p>",
        )
        + bi(
            "<p><strong>Claude Code on your computer:</strong> starting in CLI 0.2.32, "
            "launching <code>ccfleet claude</code> or <code>ccfleet openrouter</code> installs "
            "a missing local executable automatically and asks before updating an existing "
            "older version.</p>",
            "<p><strong>电脑上的 Claude Code：</strong>自 CLI 0.2.32 起，启动 "
            "<code>ccfleet claude</code> 或 <code>ccfleet openrouter</code> 时若缺少本地程序"
            "会自动安装，检测到旧版本时则会先询问再更新。</p>",
        )
        + bi(
            '<p><strong>Claude Code on your slot:</strong> open <a href="/account">Your '
            "slots</a>, find the Claude Code row and choose <strong>Update to</strong> the "
            "offered version. This also selects the Latest channel. <strong>Back to "
            "Stable</strong> selects the stable channel instead. An operator-held version "
            "has no update button. New Claude processes use the new version; existing ones "
            "are not interrupted. Updating the slot does not change your local Claude "
            "Code.</p>",
            '<p><strong>槽位上的 Claude Code：</strong>打开<a href="/account">我的槽位</a>'
            "，在 Claude Code 一栏点击<strong>更新至</strong>提供的新版本，同时会切换为 "
            "Latest 渠道。<strong>返回稳定版</strong>则选择 Stable "
            "渠道。运营者固定的版本没有更新按钮。新 Claude 进程使用新版，已有进程不被打断；"
            "更新槽位不会改变你电脑上的 Claude Code。</p>",
        )
        + "</div>"
    )


def _copy_pre(code_html: str) -> str:
    """Wrap a runnable command block with an optional, zero-JS-safe copy button."""
    return (
        '<div class="code-box" data-code-box><pre><code>'
        + code_html
        + '</code></pre><button type="button" class="copy-cmd" data-copy-code hidden>'
        + label("Copy", "复制", inline=True)
        + "</button></div>"
    )


def _prompt_example(commands: str, prompt_en: str, prompt_zh: str) -> str:
    """Localize sample prompt prose while keeping one shared command example."""
    code = escape(commands, quote=False).replace(
        escape(prompt_en, quote=False), label(prompt_en, prompt_zh, inline=True), 1
    )
    return _copy_pre(code)


def _client_command_reference() -> str:
    rows = (
        ('<code>ccfleet update</code> / <code>ccfleet upgrade</code>',
         'Update Fleet; add --rollback to restore the previous client.',
         '更新 Fleet；加 --rollback 可回退至上一客户端版本。'),
        ('<code>ccfleet -v</code> / <code>ccfleet --version</code>',
         'Show the Fleet version; ccfleet version --json gives the detailed report.',
         '显示 Fleet 版本；ccfleet version --json 提供详细安装报告。'),
        ('<code>ccfleet claude -c</code> / <code>--continue</code>',
         'Continue the last native Claude conversation in this directory.',
         '继续当前目录最近的原生 Claude 会话。'),
        ('<code>ccfleet claude -r</code> / <code>--resume [NAME_OR_ID]</code>',
         'Open native history, or resume a conversation by name or ID.',
         '打开原生历史，或按名称、ID 恢复会话。'),
        ('<code>ccfleet claude --permission-mode plan</code>',
         'Choose native permissions; --mode remains an alias.',
         '选择原生权限模式；--mode 仍为兼容别名。'),
        ('<code>ccfleet claude --slot slot-1234 --project PATH</code>',
         'Fleet-specific: pin an already selected slot and choose the local working directory.',
         'Fleet 专用：固定使用已选中的槽位，并指定本地工作目录。'),
        ('<code>ccfleet use --pool</code>',
         'Clear a saved fixed-slot choice and use the configured gateway policy.',
         '清除已保存的固定槽位选择，使用所配置的网关策略。'),
        ('<code>ccfleet list --remote</code>',
         'Fetch current own-slot names and ownership; plain list shows saved routing and pairings.',
         '从服务器读取当前自有槽位名称与归属；不加参数的 list 显示已保存的路由和配对。'),
        ('<code>ccfleet openrouter</code> / <code>ccfleet openrouter-images</code>',
         'Run compatible OpenRouter models text-only by default; --model accepts exact IDs or '
         'standard OpenRouter model page URLs and --check verifies without inference '
         '(CLI 0.2.41+); openrouter-images enables compatible images for one session.',
         '默认纯文本模式运行兼容的 OpenRouter 模型；--model 支持精确模型 ID 或标准 '
         'OpenRouter 模型页链接，--check 无推理校验（CLI 0.2.41+）；'
         'openrouter-images 为单次会话启用兼容图片输入。'),
        ('<code>ccfleet doctor --connection</code>',
         'Sample HTTPS and Claude route readiness and save a local support JSON '
         'without model calls (CLI 0.2.34+).',
         '采样 HTTPS 与 Claude 路由就绪状态并生成本地诊断 JSON，不调用模型（CLI 0.2.34+）。'),
        ('<code>ccfleet mac add</code> / <code>ccfleet slots</code>',
         'Open personal Mac connector setup or your dedicated slots and service picker '
         '(CLI 0.2.36+; add --print-url to print the link).',
         '打开个人 Mac 连接器设置或专属槽位与服务选择页'
         '（CLI 0.2.36+；加 --print-url 仅打印链接）。'),
        ('<code>ccfleet {herdr,orca,t3} setup</code>',
         'Configure Herdr, Orca or T3 Code launchers automatically for CCFleet '
         '(CLI 0.2.37+; add --slot SLOT for T3 Claude).',
         '自动为 Herdr、Orca 或 T3 Code 配置 CCFleet 启动器'
         '（CLI 0.2.37+；T3 配置 Claude 可加 --slot SLOT）。'),
    )
    return (
        '<h3 id="command-reference">'
        + label('Familiar Claude options, Fleet connections',
                '熟悉的 Claude 选项，Fleet 连接方式', inline=True)
        + '</h3>'
        + bi(
            '<p>Fleet 0.2.7 introduced the familiar Claude spellings below. '
            'Update to the current client for pool selection. Existing clients can install '
            'it with <code>ccfleet update</code>; pairing and local history are preserved.</p>',
            '<p>Fleet 0.2.7 引入了下面这些熟悉的 Claude 写法；槽位池选择需要更新至当前客户端。'
            '旧客户端运行 <code>ccfleet update</code> '
            '即可安装新版；配对与本地历史保持不变。</p>',
        )
        + '<div class="doc-table-scroll" role="region" tabindex="0" '
        + 'aria-labelledby="command-reference"><table><thead><tr><th scope="col">'
        + label('Command', '命令', inline=True)
        + '</th><th scope="col">'
        + label('Meaning', '用途', inline=True)
        + '</th></tr></thead><tbody>'
        + ''.join('<tr><td>' + command + '</td><td>' + label(en, zh, inline=True) + '</td></tr>'
                  for command, en, zh in rows)
        + '</tbody></table></div>'
        + bi(
            '<p>Put other supported Claude options after <code>--</code>, for example '
            '<code>ccfleet claude -- --verbose</code>. Fleet still protects routing and '
            'authentication options. The separate <code>--next</code> trial remains fixed '
            'at 0.2.6 with its original command set.</p>',
            '<p>其他受支持的 Claude 选项放在 <code>--</code> 后，例如 '
            '<code>ccfleet claude -- --verbose</code>。Fleet 仍会保护路由与认证选项。'
            '独立的 <code>--next</code> 试用版仍固定为 0.2.6，命令保持原样。</p>',
        )
    )


def _devin_cli_connection() -> str:
    return (
        '<h3 id="devin-cli">'
        + label('Choose Devin from an already paired computer',
                '在已配对的电脑上选择 Devin', inline=True)
        + '</h3>'
        + bi(
            '<p>Devin works through your own verified slot. Once it says '
            '<strong>Devin ready</strong>, open <a href="/account">Your slots</a> and '
            'choose <strong>Use Devin on my computer</strong>. Follow its three steps '
            'in order: update Fleet, save the connection, then start coding.</p>'
            '<p>For an already paired computer, Fleet 0.2.7 can also save that choice '
            'directly from the CLI. Replace <code>slot-1234</code> '
            'with a working saved pairing that authorizes your account. Replace '
            '<code>slot-5678</code> with the current name or ID from the remote list:</p>',
            '<p>Devin 通过你自己已验证的槽位工作。显示 <strong>Devin 已就绪</strong>后，'
            '打开<a href="/account">我的槽位</a>，选择<strong>在电脑上使用 Devin</strong>，'
            '依次完成三步：更新 Fleet、保存连接、开始编程。</p>'
            '<p>电脑已有配对时，Fleet 0.2.7 也可直接在 CLI 保存这个选择。'
            '把 <code>slot-1234</code> 换成可用的已有配对，用它授权'
            '访问自己的账号；把 <code>slot-5678</code> 换成远程列表中的当前名称或 ID：</p>',
        )
        + '<pre><code>ccfleet update\nccfleet list --remote --slot slot-1234\n'
        'ccfleet gateway setup --slot slot-1234 --slots slot-5678 --provider devin\n'
        'ccfleet claude --transport gateway --slot slot-5678 --model claude-opus-5-5 '
        '--effort max --new -- --safe-mode</code></pre>'
        + bi(
            '<p>Devin requires exactly one verified slot of your own. This setup saves '
            'a Fleet connection key; it does not sign in to Devin. An unready slot is '
            'rejected. Omitting <code>--provider</code> preserves the provider for the same '
            'saved pairing and server; a new connection defaults to Anthropic. Plain '
            '<code>ccfleet list</code> shows saved pairings, which can contain old names. '
            'The first slot authorizes the lookup; the second is where Devin runs. '
            'The first launch above turns off custom plugins and MCP tools for that '
            'session. Use <code>--remote</code> to check current ownership and names. To authorize '
            'the lookup with a specific working pairing, run '
            '<code class="code-wrap">ccfleet list --remote --slot slot-1234</code>.</p>',
            '<p>Devin 只接受一个已验证的自有槽位。这里保存的是 Fleet 连接密钥，不是登录 '
            'Devin；槽位未就绪时会拒绝配置。省略 <code>--provider</code> 时，同一配对和'
            '服务器保留已有服务选择，新连接默认 Anthropic。直接运行 <code>ccfleet list</code> '
            '只显示已保存的配对，其中可能有旧名称。第一个槽位用来授权查询，第二个槽位才是 '
            'Devin 运行的位置。上述首次启动会仅在本次会话关闭自定义插件与 MCP 工具。'
            '加 <code>--remote</code> 查询当前归属'
            '与名称。若要用指定的有效配对查询，运行 '
            '<code class="code-wrap">ccfleet list --remote --slot slot-1234</code>。</p>',
        )
    )


def _openrouter_cli_guide() -> str:
    return (
        '<h3 id="openrouter-cli">'
        + label("OpenRouter in local Claude Code (no slot required)",
                "在本机 Claude Code 中使用 OpenRouter（无需槽位）", inline=True)
        + "</h3>"
        + bi(
            '<p>When OpenRouter is enabled on Fleet, sign in at '
            '<a href="/account/openrouter">OpenRouter</a> to issue a personal Fleet key. '
            'The shared upstream provider key stays on the controller. Regular users pay '
            'actual OpenRouter cost plus 5% from their Fleet wallet; the designated owner '
            'admin has a $0.00 Fleet wallet charge.</p>'
            '<p>Run <code>ccfleet update</code> to install signed stable CLI '
            '<code>0.2.41</code>+, then launch in your project directory and enter your '
            'personal Fleet key once per computer. Fleet verifies it and saves it in an '
            'owner-only file so subsequent sessions and <code>--check</code> reuse it '
            'automatically. If a saved key is revoked, an interactive terminal prompts for '
            'a replacement. Use <code>ccfleet openrouter --forget-key</code> to remove only '
            'the local copy (revocation stays a separate action on '
            '<a href="/account/openrouter">/account/openrouter</a>), or set '
            '<code>CCFLEET_OPENROUTER_TOKEN</code> to override the saved key for that process '
            'only.</p>',
            '<p>Fleet 启用 OpenRouter 后，可登录<a href="/account/openrouter">OpenRouter</a>'
            '生成个人 Fleet 密钥。共享的上游服务商密钥始终留在控制器端。普通用户按 OpenRouter '
            '实际用量费加 5% 从 Fleet 余额扣费，指定的管理员账户 Fleet 余额扣费 $0.00。</p>'
            '<p>运行 <code>ccfleet update</code> 升级至签名稳定版 CLI <code>0.2.41</code>+，'
            '再在项目目录启动并输入一次个人 Fleet 密钥。'
            '每台电脑验证后会保存在仅限本人可读的文件中，后续会话和 <code>--check</code> '
            '自动复用；若已保存的密钥被撤销，交互式终端会提示输入新密钥替换。'
            '<code>ccfleet openrouter --forget-key</code> 仅删除本地副本（撤销密钥请在'
            '<a href="/account/openrouter">/account/openrouter</a> 另行操作），'
            '<code>CCFLEET_OPENROUTER_TOKEN</code> 仅覆盖当前单次进程。</p>',
        )
        + _copy_pre(
            "ccfleet openrouter --model https://openrouter.ai/deepseek/deepseek-v4.1-flash-1017"
        )
        + bi(
            '<p>In CLI <code>0.2.41</code>+, <code>--model</code> accepts both exact '
            'OpenRouter model IDs (such as <code>deepseek/deepseek-v4.1-flash-1017</code>) '
            'and standard OpenRouter model page URLs (such as '
            '<code>https://openrouter.ai/deepseek/deepseek-v4.1-flash-1017</code>), while '
            '<code>--check</code> verifies your key, picker, or a specific <code>--model</code> '
            'without running inference. Without <code>--model</code>, '
            '<code>ccfleet openrouter</code> resumes your last used model, and '
            '<code>/model</code> displays your recent models (up to 10) first followed by '
            'suggested models. Choose OpenRouter models that support <strong>tool calling</strong> '
            'and are currently <strong>available</strong> upstream; models without tool support '
            'or unavailable routes will fail or be rejected. Introduced in <code>0.2.26</code>, '
            'the Flash/Pro catalog has a verified 1,048,576-token context window handled by the '
            'CLI. Starting in <code>0.2.27</code>, fresh local OpenRouter sessions default to '
            'native <code>bypassPermissions</code> mode (local edits and shell commands can '
            'run without approval prompts while native managed policy still applies); use '
            '<code>ccfleet openrouter --permission-mode auto</code> for auto mode. '
            'Starting in <code>0.2.30</code>, <code>ccfleet openrouter</code> defaults to '
            'text-only sessions; run <code>ccfleet openrouter-images</code> to enable inline '
            'PNG, JPEG, GIF or WebP images for one session on image-capable models while '
            'preserving text history. '
            '<a href="/docs/library/docs/public-gateway.html#openrouter">Full OpenRouter '
            'guide &amp; troubleshooting</a>.</p>',
            '<p>在 CLI <code>0.2.41</code>+ 中，<code>--model</code> 同时接受精确 OpenRouter '
            '模型 ID（例如 <code>deepseek/deepseek-v4.1-flash-1017</code>）和标准 OpenRouter '
            '模型页链接（例如 <code>https://openrouter.ai/deepseek/deepseek-v4.1-flash-1017</code>），'
            '<code>--check</code> 可在不调用推理的情况下校验密钥、模型列表或指定的 '
            '<code>--model</code>。不指定 <code>--model</code> 时，<code>ccfleet openrouter</code> '
            '沿用上次使用的模型；会话内 <code>/model</code> 会先显示最近使用的模型（最多 10 个），'
            '再显示推荐模型。请选择支持<strong>工具调用</strong>'
            '且当前在上游<strong>可用</strong>的 '
            'OpenRouter 模型；不支持工具调用或上游不可用的模型会失败或被拒绝。自 '
            '<code>0.2.26</code> 起，Flash/Pro 目录由 CLI 自动处理经验证的 '
            '1,048,576 token 上下文窗口。自 <code>0.2.27</code> 起，新建本地 OpenRouter '
            '会话默认使用原生 <code>bypassPermissions</code> 模式（本地编辑和 shell 命令可'
            '无需逐次批准执行，同时原生托管策略仍生效）；如需 auto 模式请运行 '
            '<code>ccfleet openrouter --permission-mode auto</code>。自 <code>0.2.30</code> 起，'
            '<code>ccfleet openrouter</code> 默认运行纯文本会话；在支持图片的模型上运行 '
            '<code>ccfleet openrouter-images</code> 可为单次会话启用内联 PNG、JPEG、GIF 或 '
            'WebP 图片输入，同时保持文本历史完整。详见'
            '<a href="/docs/library/docs/public-gateway.html#openrouter">完整 OpenRouter '
            '说明与排查</a>。</p>',
        )
    )


def _client_tools() -> str:
    """Current local controls; commands are shared between the language pages."""
    return (
        '<div class="card" id="client-tools">'
        + bi("<h2>Everyday commands</h2>", "<h2>日常操作</h2>")
        + _client_command_reference()
        + _devin_cli_connection()
        + _openrouter_cli_guide()
        + bi(
            "<p>Use the menu to start a new conversation, continue your last one, or "
            "resume a saved conversation. Your native Claude history stays private on this "
            "computer; CC Fleet does not import or synchronize conversations.</p>",
            "<p>通过菜单可以新建会话、继续上一次工作，或恢复保存的会话。原生 Claude "
            "历史留在这台电脑上，CC Fleet 不会导入或同步会话。</p>",
        )
        + "<pre><code>ccfleet start\nccfleet sessions\nccfleet preferences set --model "
        "opus --effort high --permission-mode plan\nccfleet preferences show\nccfleet preferences "
        "clear</code></pre>"
        + bi(
            "<p>Preferences apply to new local sessions in this project, or use "
            "<code>--project PATH</code>. Explicit launch choices win. Resuming keeps the "
            "saved model and effort unless changed deliberately. Clearing preferences does "
            "not clear history.</p>",
            "<p>偏好用于当前项目的新会话，也可用 <code>--project PATH</code> "
            "指定项目。启动时明确选择的选项优先。恢复时保留原有模型和推理强度，除非你主动修"
            "改；清除偏好不会删除历史。</p>",
        )
        + '<h3 id="simple-verification">'
        + label("Check the connection first", "先检查连接", inline=True)
        + "</h3>"
        + bi(
            "<p>With the current native-local client, run this in your normal terminal, "
            "not inside Claude. It checks installation and slot readiness. It does not "
            "scan projects, start a Claude session or make a model request.</p>",
            "<p>使用当前本地客户端时，在普通终端中运行下面的命令，不要在 Claude "
            "会话中输入。它检查安装和槽位是否就绪，不扫描项目、不启动 Claude "
            "会话，也不调用模型。</p>",
        )
        + "<pre><code>ccfleet claude --check\nccfleet status --json\nccfleet doctor "
        "--privacy --json --export ./ccfleet-support.json</code></pre>"
        + bi(
            "<p>Doctor separates installation, pairing, connection and account-health "
            "problems. Starting in CLI <code>0.2.34</code>, <code>ccfleet doctor "
            "--connection</code> samples HTTPS and Claude route readiness (five samples by "
            "default; add <code>--samples 20 --interval 15</code> for intermittent issues and "
            '<code class="code-wrap">--symptom slow-start|stream-stalled|disconnect|other'
            "</code>) and saves a "
            "local connection report JSON file with zero model requests. "
            "The support report is a new local file, not an upload. It omits "
            "prompts, file contents, local paths, tokens and account email; review it "
            "before sharing. Reported readiness is an observation, not proof that "
            "Anthropic will accept the next request. Keep an existing working pairing "
            "while you investigate an error.</p>",
            "<p>Doctor 区分安装、配对、连接和账号状态问题。自 CLI <code>0.2.34</code> 起，"
            "<code>ccfleet doctor --connection</code> 会采样 HTTPS 与 Claude 路由就绪状态"
            "（默认五次；间歇性问题可加 <code>--samples 20 --interval 15</code> 及 "
            '<code class="code-wrap">--symptom slow-start|stream-stalled|disconnect|other'
            "</code>），"
            "在本地保存连接诊断 JSON 报告且不调用模型。"
            "诊断报告只写入新的本地文件，不会"
            "上传，也不包含提示、文件内容、本地路径、token 或账号邮箱；请先检查再分享。显示"
            "“就绪”是一次状态观察，不保证 Anthropic 会接受下一条消息。排查问题时，请保留仍"
            "然有效的配对。</p>",
        )
        + bi(
            "<p>For an optional basic response check, open <code>ccfleet claude</code> and "
            "paste this prompt. It makes a model request and may use your plan "
            "allowance:</p>",
            "<p>如需额外检查基本回复，打开 <code>ccfleet claude</code>，粘贴下面的提示。它会"
            "调用模型，并可能消耗订阅额度：</p>",
        )
        + bi(
            "<blockquote><p>Do not use tools, read files, or inspect my system or "
            "network.<br>Reply only: <code>CCFLEET_OK</code></p></blockquote>",
            "<blockquote><p>不要使用工具、读取文件，或检查我的系统与网络。<br>"
            "只回复：<code>CCFLEET_OK</code></p></blockquote>",
        )
        + bi(
            "<p>A matching reply checks basic responsiveness only. The no-tools "
            "instruction is not an enforced privacy safeguard: native context or hooks can "
            "still exist. Do not ask Claude to print real IPs, locations or environment "
            "values just to check privacy. The gateway can read model requests and replies, and "
            "Anthropic sees the selected slot&#x27;s outbound IP for those requests. Other "
            "tool or native network connections can go directly from the laptop.</p>",
            "<p>收到相同回复，只说明基本响应正常。“不要使用工具”是提示要求，不是强制隔离，"
            "原生上下文或 hooks 仍可能存在。不要为了检查隐私，让 Claude 打印真实 "
            "IP、位置或环境变量。网关可以读取模型消息与回复；对于这些请求，Anthropic "
            "看到的是选中槽位的出口 IP。其他工具或原生服务仍可能从电脑直接联网。</p>",
        )
        + '<h3 id="management-mcp">'
        + label("Optional read-only status tools", "可选的只读状态工具", inline=True)
        + "</h3>"
        + bi(
            "<p>You can explicitly add the local management MCP to Claude. Nothing is "
            "registered automatically. Its tools report cached slot health, quota "
            "percentages/reset times and numeric relay usage with observation age and "
            "sample coverage. Missing observations are unknown, not zero.</p>",
            "<p>可以主动把本地管理 MCP 添加到 Claude；不会自动注册。它提供缓存的槽位状态、"
            "配额百分比与重置时间，以及转发用量数值，并标明观察时间和样本覆盖范围。没有记录"
            "表示未知，不表示零。</p>",
        )
        + "<pre><code>claude mcp add --transport stdio ccfleet -- ccfleet mcp "
        "serve\nclaude mcp remove ccfleet</code></pre>"
        + bi(
            "<p>These fixed health codes and numeric results become available to the "
            "calling AI. They omit account/device identifiers, names, emails, IP "
            "addresses, local paths, prompts, logs and model/session identifiers. The "
            "tools cannot invoke Claude, refresh quota, scan projects, run commands or "
            "change account state. Pairing/account changes require a fresh MCP process. "
            "Usage covers seven UTC calendar days, not billing or just today.</p>",
            "<p>启用后，调用它的 AI 会看到固定状态码与数值。结果不含账号或设备标识、名称、"
            "邮箱、IP、本地路径、提示、日志，以及模型或会话标识。工具不能调用 "
            "Claude、刷新配额、扫描项目、执行命令或修改账号。更换配对或账号后，需要重启 "
            "MCP。用量覆盖七个 UTC 自然日，不是账单，也不只是今天的用量。</p>",
        )
        + "<h3>"
        + label("Update the Fleet client", "更新 Fleet 客户端", inline=True)
        + "</h3>"
        + "<pre><code>ccfleet version --json\nccfleet update\nccfleet update "
        "--rollback</code></pre>"
        + bi(
            "<p>The updater verifies the signed release channel with its pinned Ed25519 "
            "key, then the immutable manifest and every helper before activation. A failed "
            "verification or download leaves the current client in place. Rollback selects "
            "the preserved previous client without changing pairing, local files or native "
            "history. An absent or expired signed channel is an error. These commands "
            "update CC Fleet, not Anthropic&#x27;s original Claude executable.</p>",
            "<p>更新程序先用内置的 Ed25519 公钥验证发布渠道签名，再验证不可变清单和每个辅助"
            "文件，通过后才切换版本。验证或下载失败时保留当前客户端。回退使用保留的上一版，"
            "不改变配对、本地文件或原生历史。签名渠道缺失或过期时会报错。这里更新的是 CC "
            "Fleet，不是 Anthropic 的原版 Claude Code。</p>",
        )
        + '</div><div class="card" id="background-jobs">'
        + bi("<h2>Local background tasks</h2>", "<h2>本地后台任务</h2>")
        + bi(
            "<p>A managed task keeps local Claude print-mode work running after you close "
            "the starting terminal. Your computer must stay running and connected. Copy "
            "the job ID returned by start, then use it to view output or stop the task.</p>",
            "<p>受管理的任务可以在关闭启动终端后继续运行本地 Claude 的 print-mode "
            "工作。你的电脑必须保持开机并联网。保存 start 返回的任务 "
            "ID，用它查看输出或停止任务。</p>",
        )
        + _prompt_example(
            'ccfleet jobs start --prompt "Review this project and summarize findings"\n'
            "ccfleet jobs list\n"
            "ccfleet jobs status JOB_ID\n"
            "ccfleet jobs logs JOB_ID\n"
            "ccfleet jobs stop JOB_ID\n"
            "ccfleet jobs archive JOB_ID",
            "Review this project and summarize findings",
            "检查这个项目并总结发现",
        )
        + bi(
            "<p>For existing context, choose <code>--resume NAME_OR_ID</code> or "
            "<code>--continue</code>. The default timeout is one hour, with a maximum of "
            "24 hours; the default concurrency is four, with at most 16. Prompts and "
            "output stay in private local files. Each log is capped at 4 MiB, can contain "
            "sensitive content, and is not included in support exports. Jobs never "
            "automatically restart or replay failed inference.</p>",
            "<p>要使用已有上下文，明确选择 <code>--resume NAME_OR_ID</code> 或 "
            "<code>--continue</code>。默认超时一小时，最长 24 小时；默认同时运行四个任务，"
            "最多 16 个。提示和输出保存在私有本地文件中，每份日志最多 4 "
            "MiB，可能含敏感内容，不会进入诊断导出。失败后不会自动重启或重发模型请求。</p>",
        )
        + bi(
            "<p>Stop, timeout, revocation or loss of the supervisor ends the owned process "
            "group. Authorization is checked periodically. Only verified cleanup is "
            "reported as confirmed; an unresponsive record is not proof it stopped. Tools "
            "that deliberately detach are not sandbox-contained. Native permissions still "
            "govern local files. Archive an inactive record to preserve its private files "
            "while freeing capacity; archiving never stops an active job.</p>",
            "<p>停止、超时、撤销授权或管理进程丢失时，会结束所管理的进程组；授权按周期检查"
            "。只有清理经过验证才会报告“已确认”，无响应的记录不能证明任务已停止。工具主动脱"
            "离管理时不会因此受到沙箱限制，本地文件仍由原生权限决定。归档已结束的记录可以保"
            "留私有文件并释放名额，不会停止活动任务。</p>",
        )
        + "</div>"
    )


def _additional_slot_setup() -> str:
    """The existing-computer path must be visible before advanced app setup."""
    return (
        '<section class="card" id="add-slot">'
        + bi("<h2>New slot, same computer</h2>", "<h2>新槽位，继续使用这台电脑</h2>")
        + bi(
            '<p>After claiming another slot, wait for setup and complete '
            '<strong>Sign in to Claude</strong> with that slot’s own Claude account. '
            'If this computer already has a valid Fleet pairing for the same Fleet '
            'account, keep it. You do not need another computer or a new pairing for '
            'each slot. Add the new slot to this computer’s model connection instead.</p>',
            '<p>领取另一个槽位后，等待准备完成，再用该槽位绑定的 Claude 账号完成'
            '<strong>登录 Claude</strong>。如果这台电脑已有同一个 Fleet 用户账号的有效配对，'
            '请继续保留。每加一个槽位，无需换电脑，也无需重新配对；把新槽位加入这台电脑的'
            '模型连接即可。</p>',
        )
        + bi(
            '<p><strong>Use only the new slot:</strong> replace <code>slot-5678</code> '
            'with its name on Your slots, then run:</p>',
            '<p><strong>只使用新槽位：</strong>把 <code>slot-5678</code> 换成'
            '“我的槽位”中显示的名称，然后运行：</p>',
        )
        + _copy_pre(
            'ccfleet update\nccfleet list --remote\n'
            'ccfleet gateway setup --slots slot-5678 --provider anthropic\n'
            'ccfleet claude --check\nccfleet claude'
        )
        + bi(
            '<p><code>list --remote</code> only discovers your slots; it does not add '
            'them to the saved connection. <code>gateway setup --slots</code> saves the '
            'complete selected list. To keep an earlier slot as the first choice and '
            'the new slot as backup, follow <a href="#model-connections">Sticky and '
            'priority routing</a> below. Simply rerunning the installer keeps the '
            'existing pairing and does not select newly claimed slots.</p>',
            '<p><code>list --remote</code> 只是查询你的槽位，不会把它们加入已保存的连接。'
            '<code>gateway setup --slots</code> 保存的是完整的槽位选择列表。'
            '如果希望旧槽位优先、新槽位备选，请按下面的<a href="#model-connections">'
            '会话保持与优先级路由</a>配置。重新运行安装器会保留已有配对，'
            '不会自动选中刚领取的槽位。</p>',
        )
        + bi(
            '<p><strong>If the saved pairing no longer works:</strong> on a ready '
            'slot choose <strong>Connect this computer</strong>, run '
            '<code>ccfleet login</code>, and enter that fresh code in the hidden prompt. '
            'Then repeat gateway setup with the slots you want. A released or revoked '
            'pairing cannot authorize a new connection.</p>',
            '<p><strong>如果旧配对已失效：</strong>在就绪槽位上选择<strong>连接这台电脑</strong>，'
            '运行 <code>ccfleet login</code>，在隐藏输入提示中填写新配对码；'
            '然后重新为想使用的槽位执行 gateway setup。已归还槽位或已撤销的配对'
            '不能授权新连接。</p>',
        )
        + '</section>'
    )


def _guide_navigation(*, personal_mac: bool = False) -> str:
    links = (("setup", "First computer", "首次连接电脑"),
             ("add-slot", "Add another slot", "添加另一个槽位"),
             ("model-connections", "Sticky & priority", "会话保持与优先级"),
             ("t3-gemini", "Gemini in T3 Code", "在 T3 Code 中使用 Gemini"),
             ("agent-compatibility", "Claude & Gemini by tool", "各工具订阅支持"),
             ("agent-apps", "Orca, Herdr and T3", "Orca、Herdr 与 T3"),
             ("local-work", "Files & conversations", "文件与会话"),
             ("slot-care", "Slot care", "管理槽位"))

    if personal_mac:
        links = (("personal-mac", "Add your own Mac", "添加自己的 Mac"), *links)

    def navigation(title: str, language: int) -> str:
        return ('<nav class="guide-jumps" aria-label="' + escape(title, quote=True) + '">'
                + ''.join('<a href="#' + row[0] + '">' + escape(row[language]) + '</a>'
                          for row in links) + '</nav>')

    return bi(navigation("On this page", 1), navigation("本页导航", 2))


def _agent_app_guide() -> str:
    """Practical app setup; the linked platform guide owns the detailed limits."""
    return (
        '<section class="card" id="agent-apps" aria-labelledby="agent-apps-title">'
        '<h2 id="agent-apps-title">'
        + label("Use Claude and Gemini in Orca, Herdr or T3 Code",
                "在 Orca、Herdr 或 T3 Code 中使用 Claude 和 Gemini", inline=True)
        + '</h2>'
        + bi(
            '<p>Open the project on the MacBook that holds your files. In Orca and Herdr '
            'desktop you can run <code>ccfleet claude</code> and <code>ccfleet gemini</code> '
            'in project terminals. Gemini uses the personal Antigravity subscription on your '
            'private Mac slot. Pair this Mac once with <code>ccfleet pair gemini</code> '
            'using your <a href="/account/gemini#subscription">saved setup code</a>. '
            'Starting in CLI 0.2.29–0.2.35, interactive <code>ccfleet gemini</code> runs the '
            'native terminal with full local tool access by default (showing the paired slot '
            'and completed reply model); pass <code>--review</code> to require local tool '
            'approvals for that session, or <code>--editor</code> for the workspace-session '
            'flow. T3 Code uses <code>ccfleet gemini --acp</code>; '
            '<a href="#gemini-project-access">enable commands across projects</a>.</p>',
            '<p>在保存项目文件的 MacBook 上打开项目。在 Orca 和 Herdr 桌面应用的项目终端中，'
            '可以运行 <code>ccfleet claude</code> 和 <code>ccfleet gemini</code>。Gemini 使用'
            '专属 Mac 槽位上的 Antigravity 个人订阅。用<a href="/account/gemini#subscription">'
            '已保存的配对码</a>运行 <code>ccfleet pair gemini</code>，每台 Mac 配对一次。'
            '自 CLI 0.2.29–0.2.35 起，交互式 <code>ccfleet gemini</code> 默认以原生终端运行'
            '并开启本地工具完全访问（启动时显示已配对槽位，回复后显示模型）；加 '
            '<code>--review</code> 可在本次会话启用本地工具逐次审批，加 <code>--editor</code> '
            '可切回工作区会话模式。T3 Code 使用 <code>ccfleet gemini --acp</code>；可'
            '<a href="#gemini-project-access">启用跨项目命令</a>。</p>',
        )
        + bi('<p>CLI 0.2.39 introduced <code>ccfleet gemini --desktop</code> for Google’s '
             'Antigravity desktop window. Before switching projects, review the '
             '<a href="/docs/library/docs/public-gateway.html#gemini-desktop">desktop session '
             'limits</a> and <a href="/docs/library/docs/compliance.html#gemini-subscription">'
             'subscription terms</a> before using it.</p>',
             '<p>CLI 0.2.39 新增了 <code>ccfleet gemini --desktop</code>，可启动 Google 的 '
             'Antigravity 桌面窗口。切换项目前，请查看'
             '<a href="/docs/library/docs/public-gateway.html#gemini-desktop-zh">桌面会话限制</a>'
             '和<a href="/docs/library/docs/compliance.html#gemini-subscription">'
             '订阅条款</a>。</p>')
        + bi('<p>For a fixed-slot Claude launcher, finish <a href="#setup">Fleet setup</a>, '
             'select a Claude-backed slot and keep original Claude Code installed. The launcher '
             'works with Fleet 0.2.9 or later on macOS and Linux.</p>',
             '<p>要使用绑定槽位的 Claude 启动器，请先完成 <a href="#setup">Fleet 配置</a>，'
             '选择 Claude 槽位并保留原版 Claude Code。启动器支持 macOS 和 Linux，'
             '需要 Fleet 0.2.9 或更新版本。</p>')
        + '<pre><code>ccfleet update\nccfleet launcher create daily-claude --slot SLOT</code></pre>'
        + bi(
            '<p>Replace <code>SLOT</code> with your slot’s current name or ID. The command '
            'prints an absolute launcher path; use that path in the app below. For a custom '
            'Claude installation, add <code>--claude PATH</code> with its original executable. '
            'The launcher uses your existing Fleet connection and creates no new '
            'connection key.</p>',
            '<p>将 <code>SLOT</code> 替换为槽位的当前名称或 ID。命令会输出启动器的绝对路径，'
            '请在下面的应用中使用该路径。如果 Claude 安装在自定义位置，可追加 '
            '<code>--claude PATH</code>，指定原版可执行程序。启动器使用已有的 Fleet 连接，'
            '不会创建新的连接密钥。</p>',
        )
        + '<div class="connection-choices"><article class="connection-choice"><h3>Orca</h3>'
        + bi(
            '<p>In <strong>Settings → Quick Commands</strong>, add two commands of type '
            '<strong>Terminal</strong>. Enable <strong>Append Enter</strong> to run on selection. '
            'Name one <strong>CCFleet Claude</strong> and enter <code>ccfleet claude</code>. '
            'Name the other <strong>CCFleet Gemini</strong> and enter <code>ccfleet gemini</code>. '
            'Choose Global to reuse them across projects. Click Quick Commands in your local '
            'worktree’s tab bar to launch the selected agent in a fresh terminal.</p>',
            '<p>在 <strong>Settings → Quick Commands</strong> 新增两条 <strong>Terminal</strong>'
            ' 命令。启用 <strong>Append Enter</strong> 可在选择后直接运行。第一条命名为 '
            '<strong>CCFleet Claude</strong>，填写 <code>ccfleet claude</code>。第二条命名为 '
            '<strong>CCFleet Gemini</strong>，填写 <code>ccfleet gemini</code>。选择 Global '
            '即可跨项目使用。在本地工作树的标签栏点击 Quick Commands，所选代理会在新终端打开。</p>',
        )
        + bi('<p>For Claude in Orca’s agent UI, open <strong>Settings → Agents</strong>. '
             'Set Claude’s <strong>Command</strong> to the fixed-slot launcher path printed '
             'above. Put any separate options in <strong>Arguments</strong>.</p>',
             '<p>要在 Orca 的代理界面中使用 Claude，请打开 <strong>Settings → Agents</strong>，'
             '将 Claude 的 <strong>Command</strong> 设为上面输出的固定槽位启动器路径。'
             '额外选项填入 <strong>Arguments</strong>。</p>')
        + '</article><article class="connection-choice"><h3>Herdr</h3>'
        + bi(
            '<p>Use the <a href="https://github.com/cdcupt/ccfleet/blob/main/integrations/herdr/programs.json">'
            'two-program preset</a> for Herdr desktop. In '
            '<code>~/.config/herdr-app/programs.json</code>, add its two entries to '
            '<code>programs</code>. If the file is new, use the full preset. Open the local '
            'project and choose <strong>CCFleet Claude</strong> or <strong>CCFleet Gemini</strong> '
            'from the agent menu. Each opens in its own terminal.</p>',
            '<p>使用 Herdr 桌面版的<a href="https://github.com/cdcupt/ccfleet/blob/main/integrations/herdr/programs.json">'
            '双代理配置</a>。在 <code>~/.config/herdr-app/programs.json</code> 的 '
            '<code>programs</code> 中添加这两个条目；如果是新文件，可直接使用完整配置。'
            '打开本地项目，在代理菜单选择 <strong>CCFleet Claude</strong> 或 '
            '<strong>CCFleet Gemini</strong>，即可在独立终端启动。</p>',
        )
        + bi('<p>If Herdr cannot find <code>ccfleet</code>, use the absolute path printed by '
             '<code>command -v ccfleet</code> as the first item in each <code>run</code> array. '
             'To pin Claude to a slot, use just its launcher path for that program.</p>',
             '<p>如果 Herdr 找不到 <code>ccfleet</code>，将两个条目的 <code>run</code> 数组首项'
             '改为 <code>command -v ccfleet</code> 输出的绝对路径。要让 Claude 始终使用指定槽位，'
             '将该条目的数组设为只包含启动器路径。</p>')
        + bi('<p><a href="/docs/library/docs/platform-comparison.html#orca-herdr">'
             'View both terminal commands and the complete Herdr JSON example</a>.</p>',
             '<p><a href="/docs/library/docs/platform-comparison.html#orca-herdr">'
             '查看两条终端命令及完整的 Herdr JSON 示例</a>。</p>')
        + '</article><article class="connection-choice"><h3>T3 Code</h3>'
        + bi(
            '<p>In <strong>Settings → Providers</strong>, add a Claude instance and set '
            '<strong>Binary path</strong> to the launcher. In the saved Claude instance, open '
            '<strong>Environment → Variables → Add variable</strong>. Set '
            '<code>ANTHROPIC_BASE_URL</code> with value <code>https://ccfleet.io</code> so '
            'T3 recognizes the custom endpoint. Fleet supplies authentication from its '
            'private configuration.</p>',
            '<p>在 <strong>Settings → Providers（设置 → 服务商）</strong> 中新增 Claude 实例，'
            '将 <strong>Binary path</strong> 设为启动器路径。保存后打开该 Claude 实例的 '
            '<strong>Environment → Variables → Add variable</strong>，设置 '
            '<code>ANTHROPIC_BASE_URL</code>，值为 <code>https://ccfleet.io</code>，'
            '让 T3 识别自定义接口。认证信息由 Fleet 从私有配置中提供。</p>',
        )
        + '</article></div>'
        + bi(
            '<p><strong>If Gemini disconnects in Orca or Herdr</strong>, leave '
            '<code>ccfleet gemini</code> running in the same project terminal. Check your local '
            'edits before continuing. Pending approvals expire, and CCFleet never resends the '
            'interrupted request. With 0.2.22 and a compatible slot, send your next '
            'instruction within five minutes to try to resume, or use <code>/reconnect</code> '
            'to check first. If the conversation has expired, use <code>/reconnect</code> '
            'when prompted to start fresh. If 0.2.21 has already returned you to the shell, '
            'run <code>ccfleet update</code> and start <code>ccfleet gemini</code> again in '
            'the same project. <a href="#gemini-recovery">T3 recovery and upgrade details</a>.</p>',
            '<p><strong>如果 Orca 或 Herdr 中的 Gemini 断线</strong>，请保持原项目终端中的 '
            '<code>ccfleet gemini</code> 继续运行。先检查本地已写入的更改。待确认的操作会'
            '失效，CCFleet 不会重发中断的请求。使用 0.2.22 和兼容槽位时，断线后五分钟内'
            '发送下一条指令即可尝试恢复，也可以先输入 <code>/reconnect</code> 检查连接。'
            '若原对话已过期，可按提示输入 <code>/reconnect</code> 重新开始。如果使用 0.2.21 '
            '时已退回命令行，请运行 <code>ccfleet update</code>，再在原项目中启动 '
            '<code>ccfleet gemini</code>。<a href="#gemini-recovery">'
            '查看 T3 的恢复和升级说明</a>。</p>',
        )
        + bi(
            '<p><strong>One launcher, one selected slot.</strong> Changing '
            '<code>ccfleet use</code> or the app’s native account/profile does not switch '
            'this launcher’s Fleet slot. Create and select another launcher for a different '
            'slot. The app keeps control of files, tools, sessions and permission choices; '
            'the launcher adds no default model, effort level or permission bypass.</p>',
            '<p><strong>一个启动器固定一个槽位。</strong>更改 <code>ccfleet use</code> 或应用中的'
            '原生账号／配置不会切换此启动器的 Fleet 槽位；需要其他槽位时，请创建并选择另一个'
            '启动器。文件、工具、会话与权限选择仍由应用控制；启动器不会额外指定默认模型、'
            '思考强度或跳过权限确认。</p>',
        )
        + bi(
            '<p class="callout">Codex keeps its own connection. The experimental Devin '
            'route does not support every request these apps make, including T3’s structured '
            'titles with an empty tool set. Herdr TUI is separate from the desktop app: '
            'run either Fleet command in its local project pane. Resume Claude through the '
            'Fleet launcher, because automatic native restore may invoke '
            '<code>claude --resume</code> directly. Manage hosted sign-in through Fleet and '
            'native Claude updates through its original executable or installer.</p>',
            '<p class="callout">Codex 仍使用自己的连接。Devin 实验路线不支持这些应用的所有请求，'
            '例如 T3 使用空工具集生成结构化标题的请求。Herdr TUI 与桌面应用是不同程序：'
            '可在项目窗格直接运行这两条命令。请通过 Fleet 启动器恢复 Claude 会话，'
            '原生自动恢复可能调用 '
            '<code>claude --resume</code>。托管账号登录由 Fleet 管理，原版 Claude 更新则使用'
            '其原版可执行程序或安装器。</p>',
        )
        + bi(
            '<p>Orca and Herdr launched the released CCFleet client in a local project. '
            'Gemini file access and approval checks used a simulated slot. Full Claude app/model '
            'sessions remain unverified. Start with a small test session, including any '
            'automatic title or helper requests you use. '
            '<a href="/docs/library/docs/platform-comparison.html#agent-apps">'
            'Detailed app settings, compatibility limits and verification scope</a>.</p>',
            '<p>Orca 和 Herdr 已在本地项目中启动正式发布的 CCFleet 客户端。'
            'Gemini 文件访问与审批检查使用模拟槽位。完整的 Claude 应用／模型会话仍未验证。'
            '请先进行一个小型测试会话，也检查自己会用到的自动标题或辅助请求。'
            '<a href="/docs/library/docs/platform-comparison.html#agent-apps">'
            '查看详细应用设置、兼容性限制与验证范围</a>。</p>',
        )
        + '</section>'
    )


def _personal_mac_guide() -> str:
    from .home_mac_ui import APPLE_TOOLS_GUIDE

    return (
        '<section class="card" id="personal-mac">'
        + bi('<h2>Set up a new Mac as a private slot</h2>', '<h2>将新 Mac 添加为专属槽位</h2>')
        + bi(
            '<ol><li>On the Mac mini or MacBook you want to add, install Apple’s Command Line '
            'Tools if they are missing. They provide Python 3 for the connector. '
            f'<a href="{APPLE_TOOLS_GUIDE}">Apple’s graphical installer instructions</a>.</li>'
            '<li>Sign in to Fleet and select <a href="/account/machines/add">Add my Mac</a>. '
            'Download and open the signed connector on that Mac. It may open a Terminal window. '
            'Name and approve the Mac in your browser. The Fleet CLI is optional.</li>'
            '<li>Fleet checks the tunnel. Find your Mac under '
            '<a href="/account/dedicated">Dedicated slots</a> and choose a compatible service. '
            'The Mac connects outbound over HTTPS and WebSockets, so a changing home IP works '
            'without router port forwarding.</li></ol>'
            '<p>To use Claude through this slot, install Claude Code on the Mac and sign in '
            'there. You can register the Mac first.</p>',
            '<ol><li>在要添加的 Mac mini 或 MacBook 上，如果尚未安装 Apple 命令行工具，'
            '请先安装。连接器需要这些工具提供的 Python 3。'
            f'<a href="{APPLE_TOOLS_GUIDE}">查看 Apple 图形安装程序说明</a>。</li>'
            '<li>登录 Fleet，选择<a href="/account/machines/add">添加我的 Mac</a>。'
            '在这台 Mac 上下载并打开已签名的连接器。启动时可能会打开“终端”窗口。'
            '在浏览器中为 Mac 命名并批准连接。Fleet CLI 为可选工具。</li>'
            '<li>Fleet 会检测隧道。打开<a href="/account/dedicated">专属槽位</a>，'
            '选择这台 Mac 及其支持的服务。Mac 通过 HTTPS 和 WebSocket 主动连接，'
            '即使家庭 IP 发生变化，也无需设置路由器端口转发。</li></ol>'
            '<p>可以先注册 Mac。要通过这个槽位使用 Claude，'
            '请在该 Mac 上安装并登录 Claude Code。</p>',
        )
        + '</section>'
    )


def guide(
    cfg: Config, viewer: Optional[Viewer] = None, *, price: Optional[pricing.Price] = None,
    per_slot_pricing: bool = False, wallet_enabled: bool = False,
) -> str:
    price_en = ("Pricing is unavailable until the recorded resource costs support a quote. "
                "Agree the quote and payment directly with the operator.")
    price_zh = "已记录的资源成本支持报价前，价格暂不可用。报价与付款方式直接和运营者约定。"
    if per_slot_pricing:
        price_en = ('Each slot has its own provider, IP type and monthly price in the '
                    '<a href="/slots">public slot catalogue</a>. Alpha pricing passes through '
                    'recorded monthly VPS and exit-IP costs, plus a 10% service fee with '
                    'a $2 minimum per slot, in USD. Your Claude or Devin subscription '
                    'and any extra usage are billed separately. Choose the machine at its '
                    'displayed '
                    'rate in <a href="/account/available">Browse available slots</a> '
                    'and pay the operator directly; this site '
                    'does not charge automatically or renew automatically.')
        price_zh = ('每个槽位的服务商、IP 类型及月费见<a href="/slots">公开槽位目录</a>，'
                    'Alpha 定价按已记录的 VPS 与出口 IP 美元月成本，加 10% 服务费，'
                    '每槽位最低 $2。Claude 或 Devin 订阅及额外用量另计。'
                    '在<a href="/account/available">浏览可用槽位</a>按所示价格选择主机，'
                    '并直接向运营者付款；'
                    '本站不会自动扣款或自动续费。')
    personal_mac = "*" in cfg.home_mac_owners or bool(
        viewer and viewer.account.get("id") in cfg.home_mac_owners
    )
    body = (
        '<div class="dochead">'
        + bi("<h1>Getting started</h1>", "<h1>开始使用</h1>")
        + bi(
            '<p class="lead">Your computer does the work; your own provider account on a '
            "slot handles model access. Follow these steps to get both ready.</p>",
            '<p class="lead">你的电脑负责工作，槽位上你自己的服务商'
            "账号负责模型访问。按下面几步，把两边准备好。</p>",
        )
        + _guide_navigation(personal_mac=personal_mac)
        + "</div>"
        + (_personal_mac_guide() + bi("<h2>Set up a hosted slot</h2>", "<h2>设置托管槽位</h2>")
           if personal_mac else "")
        + '<ol class="steps">'
        + "<li>"
        + bi(
            '<h3>Sign in</h3><p>Open <a href="/account">Your slots</a> and choose <span '
            'class="btnlabel">Continue with Google</span>. This creates your Fleet '
            "account. Seeing no slots yet is expected.</p>",
            '<h3>登录本站</h3><p>打开<a href="/account">我的槽位</a>，选择 <span '
            'class="btnlabel">使用 Google 继续</span>。这会创建 Fleet '
            "用户账号；此时没有槽位是正常的。</p>",
        )
        + "</li>"
        + "<li>"
        + (bi(
            '<h3>Choose how to pay</h3><p>Open '
            '<a href="/account/available">Browse available slots</a> and review a machine. '
            'Use Fleet credit to buy one month, or choose <strong>Pay monthly</strong> when '
            'offered. Monthly payment is a separate card subscription for that slot. '
            'It does not use your Fleet balance.</p>',
            '<h3>选择付费方式</h3><p>打开<a href="/account/available">浏览可用槽位</a>，'
            '查看主机。可用 Fleet 余额购买一个月，或选择提供的<strong>按月付款</strong>。'
            '月付是这个槽位独立的银行卡订阅，不使用 Fleet 余额。</p>',
        ) if cfg.stripe_subscriptions_enabled else bi(
            '<h3>Add service credit</h3><p>On <a href="/account">Your slots</a>, '
            'choose <span class="btnlabel">Add credit</span>. Select $10, $20, $50 or $100, '
            'then <span class="btnlabel">Continue to secure payment</span>. '
            'Pay on Stripe, then return to check your balance. '
            'Credit is added after payment is confirmed. It stays in your balance until '
            'you separately buy or renew a slot; top-up does neither automatically. '
            'If the card button is unavailable '
            'for your account, ask the operator for help. Alipay is not available.</p>',
            '<h3>添加服务余额</h3><p>在<a href="/account">我的槽位</a>点击 '
            '<span class="btnlabel">充值</span>，选择 10、20、50 或 100 美元，'
            '再点击<span class="btnlabel">前往安全付款页面</span>，到 Stripe 页面付款，'
            '再返回核对余额。付款确认后才会到账，随后由你另外确认购买或续费槽位；'
            '充值本身不会自动购买或续费。如果你的账号暂时无法银行卡充值，'
            '请联系运营者。支付宝暂未开通。</p>',
        ) if wallet_enabled else bi(
            f"<h3>Get a slot</h3><p>Ask {contact(cfg)} for a slot using the Google "
            f"address you signed in with. {price_en} The operator enables access "
            "for that account.</p>",
            f"<h3>开通槽位</h3><p>联系 {_contact_zh(cfg)}，提供登录本站所用的 Google "
            f"邮箱。{price_zh} 运营者会为这个用户账号开通领取权限。</p>",
        ))
        + "</li>"
        + "<li>"
        + (bi(
            '<h3>Review and confirm</h3><p>For a credit purchase, confirm the price to pay '
            'for one month; renew it yourself when needed. For <strong>Pay monthly</strong>, '
            'review the USD rate, tick the monthly-payment agreement and complete the first '
            'payment on Stripe. Each slot renews independently until canceled. Then return '
            'to Your slots while your account is prepared.</p>',
            '<h3>核对并确认</h3><p>使用余额时，确认价格后只购买一个月，需要时再自行续费。'
            '选择<strong>按月付款</strong>时，先核对美元月费，勾选同意每月付款，'
            '再到 Stripe 完成首笔付款。每个槽位独立续费，直到取消。随后返回“我的槽位”，'
            '等待账号准备完成。</p>',
        ) if cfg.stripe_subscriptions_enabled else bi(
            '<h3>Choose, review, buy</h3><p>Open '
            '<a href="/account/available">Browse available slots</a>. Choose a machine, '
            'review its monthly price and confirm the purchase. Your balance pays once '
            'for one calendar month. You return to Your slots while the machine prepares '
            'your account. This usually takes a few minutes.</p>',
            '<h3>选择、核对、购买</h3><p>打开<a href="/account/available">浏览可用槽位</a>，'
            '选择主机、核对月费，再确认购买。余额只扣一次，支付一个日历月。随后返回“我的槽位”，'
            '等待主机准备账号，通常需要几分钟。</p>',
        ) if wallet_enabled else bi(
            '<h3>Choose and claim a machine</h3><p>From <a href="/account">Your slots</a>, '
            'choose <a href="/account/available">Browse available slots</a>. Search or '
            'filter the list, review a machine’s price, then choose '
            '<span class="btnlabel">Claim this slot</span> for that machine. You return to '
            'Your slots. The '
            'card shows <span class="pill assigned">Setting up</span> while the machine '
            "creates your separate Linux account and installs Claude Code. This takes a "
            "few minutes; the page updates itself.</p>",
            '<h3>选择并领取主机</h3><p>在<a href="/account">我的槽位</a>选择'
            '<a href="/account/available">浏览可用槽位</a>，搜索或筛选列表、核对主机价格，'
            '再点击该主机的 <span class="btnlabel">领取此槽位</span>。随后返回“我的槽位”。'
            '机器会建立独'
            '立的 Linux 用户环境并安装 Claude Code，此时显示 <span class="pill '
            'assigned">正在准备</span>。通常需要几分钟，页面会自动更新。</p>',
        ))
        + "</li>"
        + "<li>"
        + bi(
            '<h3>Sign in to your Claude account</h3><p><strong>Claude / Anthropic is '
            'the main Fleet connection.</strong> When the slot shows <span '
            'class="pill assigned">Ready to sign '
            'in</span>, choose <span class="btnlabel">Sign in to Claude</span>. Open the '
            "link, sign in with your own paid Claude account, copy its code and paste it "
            'back. Choose <span class="btnlabel">Send code</span>. A completed sign-in '
            'shows <span class="pill assigned">In use</span>.</p>',
            '<h3>登录你自己的 Claude 账号</h3><p><strong>Claude / Anthropic 是 Fleet 的'
            '主要连接方式。</strong>显示 <span class="pill '
            'assigned">可以登录</span> '
            '后，点击 <span class="btnlabel">登录 Claude</span>。打开链接，用你自己的付费 '
            'Claude 账号登录，把提供的代码复制回来，再点击 <span class="btnlabel">提交代码<'
            '/span>。成功后显示 <span class="pill assigned">使用中</span>。</p>',
        )
        + bi(
            '<p><strong>Devin:</strong> open the slot’s <a '
            'href="/docs/library/docs/devin.html#connect">How to connect Devin</a> '
            'guide. The operator prepares the pilot; you sign in to your own account '
            'through the official CLI. Once the card says <strong>Devin ready</strong>, '
            'open <a href="/account#gateway">Connection settings</a> and choose Devin '
            'and that slot for your connection key. Claude sign-in is not required for '
            'this route.</p>',
            '<p><strong>Devin：</strong>打开槽位上的<a '
            'href="/docs/library/docs/devin.html#connect">如何连接 Devin</a>说明。'
            '运营者准备试点环境，你通过官方 CLI 登录自己的账号。显示<strong>Devin 已就绪</strong>'
            '后，在<a href="/account#gateway">连接设置</a>中为连接密钥选择 Devin 和该槽位。'
            '这条路线不要求登录 Claude 账号。</p>',
        )
        + "</li>"
        + "<li>"
        + bi(
            "<h3>Install on your computer</h3><p>For Anthropic or an already paired Fleet "
            "client, run the command below in your normal "
            "terminal. It keeps an existing pairing and local Claude installation; if "
            "Claude is missing, it installs the original local CLI from the fixed vendor "
            'URL. Only if asked, choose <span class="btnlabel">Connect this computer</span>'
            " on your slot and paste a fresh pairing code. Pair this computer once; an "
            "existing valid pairing can authorize your other owned slots.</p>",
            "<h3>在电脑上安装</h3><p>使用 Anthropic 或已配对的 Fleet 客户端时，在普通终端"
            "运行下面的命令。已有配对和本地 Claude "
            "安装会保留；尚未安装 Claude 时，会从固定的官方地址安装原版客户端。只有终端要求"
            '输入配对码时，才点击槽位上的 <span class="btnlabel">连接这台电脑</span>，输入'
            "新生成的配对码。同一台电脑只需配对一次；有效的已有配对可用于授权你持有的其他槽位。</p>",
        )
        + "</li></ol>"
        + bi(
            '<p>For a Devin-only setup, you can connect original Claude Code directly '
            'with the website’s Fleet address and connection key. '
            '<a href="/docs/library/docs/public-gateway.html#keys">Direct Claude Code setup</a> '
            'does not require pairing through a Claude-signed-in slot. '
            '<a href="/docs/library/docs/devin.html#prices">Compare subscription prices</a>.</p>',
            '<p>只使用 Devin 时，也可以用网页提供的 Fleet 地址和连接密钥直接配置原版 Claude Code。'
            '<a href="/docs/library/docs/public-gateway.html#keys">Claude Code 直接连接说明</a>'
            '不要求先通过已登录 Claude 的槽位进行配对。'
            '<a href="/docs/library/docs/devin.html#prices">订阅价格对比</a>。</p>',
        )
        + '<div class="card" id="setup">'
        + bi("<h2>First computer: install, connect, then start</h2>",
             "<h2>首次连接电脑：安装、连接，然后开始</h2>")
        + "<pre><code>curl -fsSL https://raw.githubusercontent.com/cdcupt/ccfleet/main/la"
        "ptop/install.sh | bash -s -- --setup\n\ncd ~/code/my-project\nccfleet claude "
        "--check\nccfleet claude</code></pre>"
        + bi(
            "<p>Open a new terminal after installation if the command is not found. Setup "
            "preserves pairing, configuration and slot sign-in, verifies its digest-pinned "
            "helper, and keeps a backup when it adjusts PATH. Setup and the readiness "
            "check make no model request and upload no project files. The check may wait "
            "for the selected slot to become ready.</p>",
            "<p>安装后若找不到命令，请打开新终端。安装会保留配对、配置和槽位登录，验证固定"
            "摘要的辅助程序；调整 PATH 时会保留备份。安装和就绪检查都不调用模型、不上传项目"
            "文件。检查可能需要等待所选槽位准备好。</p>",
        )
        + bi(
            "<p>When gateway access is enabled, setup saves a separate private connection "
            "key and the HTTPS address. <code>ccfleet claude</code> launches original "
            "Claude Code on your computer. Files, tools, settings and history run locally; "
            "supported model requests go through the gateway and your selected own slot. "
            "If this computer is already paired but has no gateway configuration, run "
            "<code>ccfleet gateway setup</code>. Installing the client alone does not "
            "enable a slot that the operator has not activated.</p>",
            "<p>网关开放时，安装会保存独立的私有连接密钥和 HTTPS 地址。<code>ccfleet "
            "claude</code> 在你的电脑上启动原版 Claude Code，文件、工具、设置和历史在本地；"
            "支持的模型请求经过网关和你选中的自己的槽位。已配对但还没有网关配置的电脑，运行"
            " <code>ccfleet gateway setup</code> 即可。单独安装客户端不会自动开通运营者尚未"
            "启用的槽位。</p>",
        )
        + "</div>"
        + _additional_slot_setup()
        + _model_connections(cfg)
        + agent_guide.t3_gemini()
        + agent_guide.section()
        + _agent_app_guide()
        + '<div class="card" id="local-work">'
        + bi("<h2>Your local files and conversations</h2>", "<h2>本地文件与会话</h2>")
        + bi(
            "<p><code>ccfleet claude</code> launches the original local Claude CLI. It does "
            "not upload a project, mount your filesystem on the slot, or require "
            "push/pull. There are no CC Fleet filesystem count/size caps or Git-ignore "
            "filters. Use <code>cd</code> or <code>--project PATH</code> to choose where "
            "you work.</p>",
            "<p><code>ccfleet claude</code> 启动原版本地 Claude Code，不上传整个项目、不把文"
            "件系统挂载到槽位，也不需要 push/pull。CC Fleet 不对本地文件数量、大小或 "
            "Git-ignore 另设限制。先 <code>cd</code> 进入项目，或用 <code>--project "
            "PATH</code> 指定目录。</p>",
        )
        + _prompt_example(
            "ccfleet claude --new --name work\n"
            "ccfleet claude --new --name research --permission-mode plan "
            "--model opus --effort high\n"
            "ccfleet claude --resume\n"
            "ccfleet claude --resume work\n"
            "ccfleet claude --continue\n"
            "ccfleet claude --resume work --fork-session\n"
            'ccfleet claude --print "Summarize this project"',
            "Summarize this project",
            "总结这个项目",
        )
        + bi(
            "<p>Running <code>ccfleet claude</code> again starts a new conversation; "
            "<code>--new</code> makes that choice explicit. Existing history is kept. "
            "<code>--resume</code> uses Claude&#x27;s native history picker or an ID/name; "
            "<code>--continue</code> selects the last local conversation for this "
            "directory. Quit with <code>/exit</code> and resume later. Native Claude "
            "settings/history, including an existing <code>CLAUDE_CONFIG_DIR</code>, stay "
            "on this computer.</p>",
            "<p>再次运行 <code>ccfleet claude</code> 会新建会话，<code>--new</code> "
            "明确表示新建；已有历史保留。<code>--resume</code> 打开原生历史选择器，或按 "
            "ID/名称恢复；<code>--continue</code> 继续当前目录最近的本地会话。使用 "
            "<code>/exit</code> 退出，以后再恢复。原生 Claude 设置与历史，包括已有的 "
            "<code>CLAUDE_CONFIG_DIR</code>，仍保存在这台电脑上。</p>",
        )
        + bi(
            "<p>The working directory is not a sandbox. Native Claude permissions govern "
            "file and tool access, including outside that directory. New conversations "
            "default to <code>bypassPermissions</code>, Opus and max effort, so tools can "
            "modify, delete or transmit data without individual approval prompts. Choose "
            "<code>--permission-mode plan</code> or another supported mode when appropriate. "
            "Inside "
            "Claude, <code>/model</code> and <code>/effort</code> change your choices. "
            "Higher effort usually uses more of your plan allowance.</p>",
            "<p>工作目录不是沙箱。原生 Claude 权限决定文件与工具访问，也可能涉及目录外的文"
            "件。新会话默认使用 <code>bypassPermissions</code>、Opus 和 max "
            "effort，工具可能不逐次询问就修改、删除或传输数据。需要时，选择 "
            "<code>--permission-mode "
            "plan</code> 或其他受支持的模式。会话内可用 <code>/model</code> 和 "
            "<code>/effort</code> 调整；更高推理强度通常消耗更多额度。</p>",
        )
        + bi(
            "<p>A temporary private settings overlay fixes the gateway route and "
            "authentication, clears conflicting provider overrides and disables supported "
            "optional telemetry. Ordinary customizations remain; native settings files are "
            "not permanently rewritten. Only supported model endpoints use the gateway. "
            "MCP servers, hooks, plugins, shell tools, updates and other native services "
            "can connect directly from the laptop. Optional telemetry controls are not an "
            "all-traffic firewall.</p>",
            "<p>启动时使用临时的私有设置层，固定网关地址和认证信息，清除冲突的供应商设置，"
            "并关闭受支持的可选遥测。常规自定义设置保留，原生设置文件不会被永久改写。只有受"
            "支持的模型接口走网关；MCP、hooks、插件、shell 工具、更新和其他原生服务仍可能从"
            "电脑直接联网。可选遥测控制不是拦截所有流量的防火墙。</p>",
        )
        + "</div>"
        + _domain_move()
        + _version_choices()
        + _client_tools()
        + '<div class="card" id="slot-care">'
        + bi("<h2>Look after your slot</h2>", "<h2>管理你的槽位</h2>")
        + bi(
            '<p>A slot is signed in to one Claude account, your own. <span class="btnlabel"'
            ">Sign in again</span> uses that account only. To bind another Claude account "
            'of yours, choose <span class="btnlabel">Change account</span> (once a week). '
            "To use two accounts at once, hold two slots. Keep each account on one "
            "machine; a duplicate machine sign-in is flagged to you and the operator.</p>",
            '<p>每个槽位绑定你自己的一个 Claude 账号，<span class="btnlabel">重新登录</span'
            '> 只用于这个账号。要换成另一个自己的账号，点击 <span class="btnlabel">更换账号'
            "</span>，每周一次。需要同时保留两个账号，就持有两个槽位。同一账号应保持在一台"
            "机器上；同时在两台机器登录时，会向你和运营者提示。</p>",
        )
        + bi(
            "<p>Account changes keep files and settings but invalidate requests using the "
            "previous binding. CC Fleet does not automatically close your local Claude "
            "process or delete its history. It cancels an in-flight request if that "
            'account changes. Wait for the slot to show <span class="pill assigned">In '
            "use</span> before retrying deliberately; new requests then use its current "
            "bound account. An account change is visible to the operator.</p>",
            "<p>更换账号保留文件与设置，但旧绑定的请求会失效。CC Fleet 不会自动关闭本地 "
            "Claude 进程，也不会删除历史；账号改变时，会取消正在进行的请求。等槽位重新显示 "
            '<span class="pill assigned">使用中</span>，再主动重试；新的请求使用当前绑定账号。运'
            "营者能看到账号更换。</p>",
        )
        + bi(
            "<p>Your slot name is also its hostname, which Anthropic can see: pick "
            "anything but your email address. Other slots on the same machine use separate "
            "Linux accounts. There is no administrator access (sudo) in a slot.</p>",
            "<p>槽位名称也用作 hostname，Anthropic 可能看到它，请不要使用邮箱。同一台机器上"
            "的不同槽位使用独立的 Linux 用户，槽位内没有管理员权限（sudo）。</p>",
        )
        + bi(
            "<p>The usage bars cover the whole Claude account. Weekly usage comes first; "
            "a five-hour session appears only when Claude reports that window. Available "
            "windows depend on your plan: Pro and Max retain five-hour limits. Ultra accounts "
            "verified by Anthropic have no five-hour limit, but weekly "
            "and model-specific limits still apply. A missing reading does not confirm that a "
            "limit has been removed. Check your Claude account for current limits and "
            "verification status. Fleet does not increase your allowance. The token count "
            "covers what Claude Code used on this slot, not complete local-relay usage. "
            'Quota is read every five minutes; <span class="btnlabel">Refresh</span> reads '
            'it now. Pair more devices with <span class="btnlabel">Connect another '
            "computer</span>; each device is independently revocable.</p>",
            "<p>用量进度条表示整个 Claude 账号的用量，优先显示每周用量；只有 Claude 上报"
            "五小时窗口时才显示该项。适用窗口取决于你的订阅：Pro 和 Max 仍有五小时限制。"
            "经 Anthropic 验证的 "
            "Ultra 账号没有五小时限制，但每周及特定模型的限制仍然适用。缺少读数不代表限制已"
            "取消。请在 Claude 账号中确认当前限制和验证状态；Fleet 不会增加额度。token 数表示"
            "这个槽位上的 "
            "Claude Code 使用量，不是完整的本地转发统计。配额每五分钟读取一次，点击 <span "
            'class="btnlabel">刷新</span> 可立即读取。通过 <span class="btnlabel">连接另一'
            "台电脑</span> 添加设备，之后可单独撤销。</p>",
        )
        + bi(
            "<p>Your slot is <strong>not backed up</strong>. Before choosing <span "
            'class="btnlabel">Give this slot back</span>, save any slot files in Git or '
            "storage you own. Giving it back deletes the Linux account and every file in "
            "it; it does not delete your Claude account or local history. For a connection "
            "problem, keep your working pairing, check status and ask your operator.</p>",
            '<p>槽位<strong>没有备份</strong>。点击 <span class="btnlabel">归还这个槽位</sp'
            "an> 之前，请把槽位文件保存在 Git 或自己的存储中。归还会删除 Linux "
            "用户及其中所有文件，不会删除 Claude 账号或本地历史。遇到连接问题，请保留有效配"
            "对、检查状态，再联系运营者。</p>",
        )
        + bi(
            f'<p>Questions: ask {contact(cfg)}. <a href="/privacy">The privacy page</a> '
            "explains what the service processes and stores.</p>",
            f'<p>有问题请联系 {_contact_zh(cfg)}。<a href="/privacy">隐私说明</a>'
            "列出服务处理与保存的信息。</p>",
        )
        + "</div>"
    )
    if per_slot_pricing:
        body += ('<div class="card" id="rental-pricing">'
                 + bi('<h2>Choosing a slot and its rate</h2>', '<h2>选择槽位与价格</h2>')
                 + _public_slot_catalogue(wallet_enabled) + _available_slot_browsing(wallet_enabled)
                 + _rental_pricing_details(wallet_enabled) + '</div>')
    if getattr(cfg, "devin_trial_enabled", False) and not getattr(cfg, "broker_only", False):
        from . import trial_routes

        body += trial_routes.guide()
    body += _subscription_rental_details(cfg)
    return _page("/docs/guide", "getting started", body, viewer=viewer)


# -- how it works -----------------------------------------------------------------------


def _diagram_zh(svg: str, namespace: str, text: dict[str, str]) -> str:
    """Translate a trusted static SVG, including its accessible description.

    Each authored variant has its own IDs and references. The HTTP response
    includes only the selected language's diagram.
    """
    translated = svg.replace(namespace + "-", namespace + "-zh-")
    for english, chinese in sorted(text.items(), key=lambda item: len(item[0]), reverse=True):
        translated = translated.replace(english, chinese)
    return translated


PROVIDER_PICTURE = '''<svg class="diag" viewBox="0 0 360 430" role="img"
aria-labelledby="provider-title provider-desc" xmlns="http://www.w3.org/2000/svg">
<title id="provider-title">One client, your provider choice</title>
<desc id="provider-desc">Local Claude Code sends a request to CC Fleet. Your website setting selects
Anthropic or native Devin CLI on your own slot.
Tools run on your computer; credentials stay on the slot.</desc>
<defs><marker id="provider-arrow" viewBox="0 0 10 10" refX="8" refY="5"
markerWidth="6" markerHeight="6" orient="auto">
<path d="M0 0L10 5L0 10Z" fill="currentColor"/></marker></defs>
<rect class="box" x="35" y="10" width="290" height="76" rx="12"/>
<text x="180" y="40" text-anchor="middle">Your Claude Code</text>
<text class="sub" x="180" y="64" text-anchor="middle">Files and tools on your computer</text>
<path class="arrow" d="M180 90V125" marker-end="url(#provider-arrow)"/>
<rect class="side" x="35" y="130" width="290" height="76" rx="12"/>
<text x="180" y="160" text-anchor="middle">CC Fleet</text>
<text class="sub" x="180" y="184" text-anchor="middle">Your website provider setting</text>
<path class="arrow" d="M180 210V246H87V280" marker-end="url(#provider-arrow)"/>
<path class="arrow" d="M180 246H273V280" marker-end="url(#provider-arrow)"/>
<text class="sub" x="180" y="265" text-anchor="middle">Your selected own slot</text>
<rect class="slot" x="6" y="285" width="168" height="82" rx="12"/>
<text x="90" y="317" text-anchor="middle">Anthropic</text>
<text class="sub" x="90" y="343" text-anchor="middle">Your Claude account</text>
<rect class="slot" x="186" y="285" width="168" height="82" rx="12"/>
<text x="270" y="317" text-anchor="middle">Devin CLI</text>
<text class="sub" x="270" y="343" text-anchor="middle">Your Devin account</text>
<text class="sub" x="180" y="397" text-anchor="middle">The reply comes back to your computer</text>
<text class="sub" x="180" y="419" text-anchor="middle">Provider credentials stay on the slot</text>
</svg>'''

PROVIDER_PICTURE_ZH = _diagram_zh(PROVIDER_PICTURE, 'provider', {
    'One client, your provider choice': '同一个客户端，自选模型服务',
    'Local Claude Code sends a request to CC Fleet.': '本地 Claude Code 向 Fleet 发出请求。',
    'Your website setting selects': '网页设置决定使用',
    'Anthropic or native Devin CLI on your own slot.': '自己槽位上的 Anthropic 或原生 Devin CLI。',
    'Tools run on your computer; credentials stay on the slot.': '工具在本机执行，凭证留在槽位。',
    'Your Claude Code': '电脑上的 Claude Code',
    'Files and tools on your computer': '文件和工具在你的电脑上',
    'Your website provider setting': '按网页上的服务商设置转发',
    'Your selected own slot': '你选定的自有槽位',
    'Your Claude account': '你自己的 Claude 账号',
    'Your Devin account': '你自己的 Devin 账号',
    'The reply comes back to your computer': '回复返回电脑，工具继续在本机执行',
    'Provider credentials stay on the slot': '服务商登录凭证留在槽位',
})


def how_it_works(
    cfg: Config, viewer: Optional[Viewer] = None, *, price: Optional[pricing.Price] = None,
    wallet_enabled: bool = False,
) -> str:
    body = (
        '<div class="dochead">'
        + bi("<h1>How it works</h1>", "<h1>CC Fleet 如何工作</h1>")
        + bi(
            '<p class="lead">Your computer does the file work. Fleet is the reception desk: '
            'for paid private slots it sends your question through your own slot, '
            'using the provider you chose '
            "on the website. The answer comes back to Claude Code.</p>",
            '<p class="lead">电脑负责文件操作，Fleet 像收件前台：按你在网页选择的模型服务，'
            "付费私人槽位会把问题经由自己的槽位发出，再把回答送回 Claude Code。</p>",
        )
        + '</div><section class="technical-overview" id="technical-overview">'
        + '<div>' + bi('<h2>See the architecture. Check the evidence.</h2>',
                       '<h2>看清技术路线，核对验证依据。</h2>')
        + bi('<p>Follow a request from your computer to your own slot, understand account '
             'routing, and see what has been tested and what remains unverified.</p>',
             '<p>跟随请求从电脑到自己的槽位，了解账号路由，并核对已完成的测试与尚未验证的范围。</p>')
        + '<div class="technical-links"><a '
        'href="/docs/library/docs/platform-comparison.html#architecture">'
        + label('Request architecture', '请求架构', inline=True)
        + '</a><a href="/docs/library/docs/platform-comparison.html#verification">'
        + label('Verification records', '验证记录', inline=True)
        + '</a><a href="/docs/library/docs/platform-comparison.html#sources">'
        + label('Technical references', '技术资料', inline=True)
        + '</a></div></div><a class="btn" href="/docs/library/docs/platform-comparison.html">'
        + label('Explore the technical guide', '查看技术指南', inline=True)
        + '</a></section><div class="how"><figure class="card diagram">'
        + bi(PROVIDER_PICTURE, PROVIDER_PICTURE_ZH)
        + "<figcaption>"
        + bi(
            "Model requests go over HTTPS. Your files, tools and history stay local; model "
            "context can contain their contents.",
            "模型请求通过 HTTPS 发送。文件、工具和历史留在本地；模型上下文仍可能包含它们的内容。",
            inline=True,
        )
        + '</figcaption></figure><div class="how-text">'
        + '<div class="card">'
        + bi("<h2>One question, step by step</h2>", "<h2>跟着一个问题走一遍</h2>")
        + bi(
            "<p>Original Claude Code runs on your computer. "
            "Local tools may read a file and include relevant text in the model request. "
            "The request goes over HTTPS to our gateway with a separate Fleet "
            "connection key.</p>",
            "<p>原版 Claude Code 在你的电脑上运行。本地工具可能读取文件，把相关文字放进模型请求，"
            "再带上独立的 Fleet "
            "连接密钥，通过 HTTPS 发给我们的网关。</p>",
        )
        + bi(
            '<p>For paid private slots, Fleet checks your connection key and uses '
            'a slot you selected. '
            "<strong>Anthropic</strong> uses your Claude sign-in. <strong>Devin</strong> "
            "uses its own native CLI and your Devin sign-in on the slot. The reply and "
            "tool requests return to Claude Code. Read, Edit and Bash run on your computer "
            "with its permissions. Credentials are not copied to your laptop or the gateway.</p>",
            '<p>付费私人槽位中，Fleet 验证连接密钥，使用你选定的槽位。<s'
            'trong>Anthropic</strong> 路线使用'
            "你的 Claude 登录；<strong>Devin</strong> 路线使用槽位上的原生 Devin CLI 和"
            "你的 Devin 登录。回复和工具请求返回 Claude Code；Read、Edit、Bash 按本机权限"
            "在电脑执行。服务商凭证不会复制到电脑或网关。</p>",
        )
        + bi(
            '<p>Anthropic is the default. Devin is an operator-enabled own-account pilot: '
            'look for <strong>Devin ready</strong> on your slot, then open '
            '<a href="/account#gateway">Connection settings</a>. '
            '<a href="/docs/library/docs/devin.html#connect">Setup steps</a> · '
            '<a href="/docs/library/docs/devin.html#prices">Compare plan prices</a>.</p>',
            '<p>默认使用 Anthropic。Devin 目前是运营者开通的自有账号试点：槽位显示 '
            '<strong>Devin 已就绪</strong> 后，打开<a href="/account#gateway">连接设置</a>。'
            '<a href="/docs/library/docs/devin.html#connect">设置步骤</a> · '
            '<a href="/docs/library/docs/devin.html#prices">订阅价格对比</a>。</p>',
        )
        + bi(
            '<p>New Devin-only users connect with the Fleet address and connection key '
            'in <a href="/docs/library/docs/public-gateway.html#keys">'
            'direct Claude Code setup</a>. '
            'This does not require signing in to Claude or pairing through an Anthropic slot.</p>',
            '<p>首次只使用 Devin 时，按<a href="/docs/library/docs/public-gateway.html#keys">'
            'Claude Code 直接连接说明</a>使用 Fleet 地址与连接密钥；无需先登录 Claude，'
            '也无需通过 Anthropic 槽位配对。</p>',
        )
        + '</div><div class="card">'
        + bi("<h2>Your seat and your account</h2>", "<h2>你的槽位与你的账号</h2>")
        + bi(
            "<p>Each customer receives a dedicated VPS and dedicated exit IP. The slot "
            'has a private Linux home directory and your own provider sign-in. For '
            'Anthropic, you sign '
            "in yourself through "
            "Anthropic; native Claude owns authentication and renewal. Renewal can fail or "
            "be revoked, so the page may ask you to <strong>Sign in again</strong>.</p>",
            "<p>每位客户获得专属 VPS 与专属出口 IP。槽位有独立的 Linux 主目录，登录自己的"
            "服务商账号。使用 Anthropic 时，你通过 Anthropic "
            "亲自登录，认证与续期由原版 Claude 管理。续期可能失败，登录也可能被撤销，因此页"
            "面仍可能要求<strong>重新登录</strong>。</p>",
        )
        + bi(
            "<p>Your slot card distinguishes reported ready, renewal pending, sign-in "
            "required and account maintenance. Stale observations do not claim readiness. "
            "A heartbeat does not prove provider acceptance. Read-only diagnostics check "
            "connections without a model request or project scan. Machines keep their "
            "clocks on UTC; slot cards display reset times in your own time zone.</p>"
            "<p>Where personal Mac enrollment is enabled, you can also add your own Mac mini "
            "or MacBook as a private slot through the signed outbound connector, without "
            "router port forwarding or macOS Remote Login. Switch between personal Macs and "
            "hosted slots in <a href=\"/account/dedicated\">Dedicated slots</a>.</p>",
            "<p>卡片区分已报告就绪、等待续期、需要登录和账号维护。过期状态不会被当作当前就"
            "绪。机器状态报告不保证服务商会接受下一条消息；只读诊断不调用模型，也不扫描项目"
            "。机器时钟使用 UTC；槽位卡片上的额度重置时间按你所在的时区显示。</p>"
            "<p>开通个人 Mac 注册后，也可以通过已签名连接器将自己的 Mac mini 或 MacBook "
            "主动外连为专属槽位，无需路由器端口转发或开启 macOS 远程登录。可在"
            "<a href=\"/account/dedicated\">专属槽位</a>中切换个人 Mac 与托管槽位。</p>",
        )
        + "</div>"
        + _advanced_model_connections(cfg)
        + '<div class="card">'
        + bi("<h2>Who can read what</h2>", "<h2>谁能看到什么</h2>")
        + bi(
            "<p><strong>The gateway can read model requests and responses.</strong> HTTPS protects "
            "each connection, but the gateway decrypts messages to route them. The gateway, the "
            "selected slot and your chosen provider process model context, including any prompts, "
            "file contents and tool results it contains. Local files stay local as files; "
            "relevant contents can still be sent to the model.</p>",
            "<p><strong>网关可以读取模型请求和回复。</strong>HTTPS "
            "保护每段连接，但网关为路由会解密消息。网关、选中的槽位和你选择的服务商"
            "都会处理模型上下文，包括其中的提示、文件内容和工具结果。文件本身仍在本地，但相"
            "关内容可能发给模型。</p>",
        )
        + bi(
            '<p>For Anthropic, the Fleet server receives slot sign-in state, the bound '
            'Claude email and '
            "plan, quota observations, hourly token counts and paired-device facts. Those "
            "heartbeat reports do not contain prompts, conversations, file contents or the "
            "Claude credential. Separately, the direct HTTPS gateway receives and "
            "processes model requests. The server stores only a hash of your connection "
            "key; the native Claude credential remains on the slot.</p>",
            '<p>使用 Anthropic 时，Fleet 服务收到槽位登录状态、绑定的 Claude '
            '邮箱与订阅、配额观察、按小时的 '
            "token 数和设备配对信息。这样的状态报告不包含提示、会话、文件内容或 Claude "
            "凭证；我们的 HTTPS 网关则另外接收和处理模型消息。服务端只保存连接密钥的哈希"
            "，原生 Claude 凭证留在槽位。</p>",
        )
        + bi(
            "<p>The relay removes selected headers and top-level structured metadata. It "
            "does not redact arbitrary prompts or tool results. Native system prompts may "
            "include local OS, working directory or environment details. This is not "
            "anonymity or a zero-metadata guarantee. MCP servers, hooks, plugins, tools "
            "and updates may connect directly from the laptop.</p>",
            "<p>转发时会移除部分请求头和顶层结构化 metadata，但不会自动删去提示或工具结果中"
            "的任意个人信息。原生系统提示可能包含本地系统、工作目录或环境信息。这不是匿名或"
            "零元数据保证。MCP、hooks、插件、工具和更新仍可能从电脑直接联网。</p>",
        )
        + bi(
            "<p>Machine administrators have root and can technically inspect any slot. The "
            "operator console does not display native credentials or full file contents, "
            'but that does not remove root access. Read <a href="/privacy">Privacy</a> for '
            "the full data scope and retention.</p>",
            "<p>机器管理员拥有 root 权限，技术上能检查任意槽位。管理界面不显示原生凭证或完"
            '整文件，但这不消除 root 访问能力。完整数据范围与保存时长见<a href="/privacy">'
            "隐私说明</a>。</p>",
        )
        + bi(
            '<p>Devin can keep selected context, replies and tool-handoff records on your '
            'slot. They may remain until it is cleared. This is separate from your local '
            'Claude Code history. <a href="/privacy">Read the privacy details</a>.</p>',
            '<p>Devin 可能在槽位保存选定的上下文、回复和工具交接记录，并一直保留到槽位被清理。'
            '它们与本机 Claude Code 历史分开。<a href="/privacy">查看隐私详情</a>。</p>',
        )
        + '</div><details class="card doc-disclosure"><summary>' + label(
            'Updates, outages and returning a slot', '更新、故障与归还', inline=True
        ) + '</summary><div class="disclosure-body">'
        + bi("<h2>Updates, outages and returning a slot</h2>", "<h2>更新、故障与归还</h2>")
        + bi(
            "<p>Local Claude updates separately from the slot and the Fleet client. "
            "Starting in CLI 0.2.32, CCFleet checks the latest local Claude release before "
            "launch: it installs a missing local executable automatically and asks before "
            "updating an existing older version. Machine security "
            "updates install daily; necessary reboots are scheduled by the operator. Check "
            '<a href="/status">Status</a> for website and machine availability, and '
            'the <a href="/status#performance">fleet performance panel</a> for combined '
            "relay measurements. It shows average upstream timing and transfer completion "
            "when enough users contribute data, without listing individual accounts.</p>",
            "<p>电脑上的 Claude、槽位上的 Claude 和 Fleet 客户端分别更新。自 CLI 0.2.32 起，"
            "CC Fleet 会在缺少本地 Claude 程序时自动安装，检测到旧版本时先询问再更新。"
            "机器每天安装安全更新"
            '，需要重启时由运营者安排。网站和机器是否在线，可以查看<a href="/status">服务状'
            '态</a>；<a href="/status#performance">整体性能面板</a>汇总转发统计。'
            "达到参与用户和样本数量要求后，展示上游平均时长及传输完成率，不列出单个账号。</p>",
        )
        + bi(
            '<p>The <a href="/status#gateway-machine">gateway machine resources</a> panel '
            "shows the Fleet gateway VPS and Fleet service resource use. A busy CPU, low available "
            "memory or a nearly full data filesystem can indicate pressure. These readings "
            "alone do not prove where a slow request spends its time.</p>",
            '<p><a href="/status#gateway-machine">网关主机资源</a>面板展示 Fleet 网关 VPS 和 Fleet '
            "服务的资源占用。CPU 繁忙、可用内存少或数据所在文件系统快满，都可能提示资源压力；"
            "这些数值本身不能证明一次慢请求把时间花在了哪里。</p>",
        )
        + bi(
            '<p>The <a href="/status#slot-machines">slot-machine details</a> list each '
            "monitored machine as Operational, Degraded or Down, with the machine-level "
            "reason and last report. Stable labels such as Machine 1 protect holder names; "
            "your slot card links to the matching label. A completed slot release clears "
            "your chosen name; the slot becomes available again only after its files "
            "are wiped.</p>",
            '<p><a href="/status#slot-machines">槽位主机详情</a>逐台展示已监测主机的正常、异常'
            "或离线状态，以及主机层面的原因和最近报告时间。“主机 1”等固定标签保护持有者"
            "的名称；你的槽位卡片链接到对应标签。槽位归还且删除确认完成后，会清除你选择的"
            "名称；只有文件已确认删除，槽位才会重新开放领取。</p>",
        )
        + bi(
            "<p>Model requests need the configured gateway and an eligible slot. A gateway "
            "outage reports an error. Giving a slot back stops its processes and deletes "
            "the Linux account and all slot files. It is offered again only after the "
            "machine confirms deletion; local files and history are not deleted.</p>",
            "<p>模型请求需要网关在线，并有可用的所选槽位。网关故障会报错。归还槽位会停止其"
            "中的进程，删除 Linux 用户与所有槽位文件；只有机器确认删除完成，槽位才会再次开"
            "放领取。本地文件和历史不会因此删除。</p>",
        )
        + "</div></details></div></div>"
    )
    body += '<div class="card" id="rental-pricing">' + bi(
        '<h2>Slot providers, IP types and rates</h2>',
        '<h2>槽位服务商、IP 类型与价格</h2>',
    ) + bi(
        '<p>Your monthly total is the Fleet slot price plus your own provider subscription, '
        'and any extra provider usage or tax. <a href="/slots">See available slot prices</a> · '
        '<a href="/docs/library/docs/devin.html#prices">Compare Claude and Devin plans</a>.</p>',
        '<p>每月总费用是 Fleet 槽位价格，加你自己的服务商订阅，以及额外用量或税费。'
        '<a href="/slots">查看槽位价格</a> · '
        '<a href="/docs/library/docs/devin.html#prices">比较 Claude 与 Devin 套餐</a>。</p>',
    ) + '<details class="doc-disclosure"><summary>' + label(
        'Slot types and price breakdown', '网络类型与费用明细', inline=True
    ) + '</summary><div class="disclosure-body">' + _public_slot_catalogue(
        wallet_enabled
    ) + _rental_pricing_details(
        wallet_enabled
    ) + bi(
        '<p>An ISP slot can use a '
        'separate approved exit proxy; provider HTTPS remains encrypted through that '
        'tunnel. Your account page shows the same labels before you choose a slot.</p>',
        '<p>ISP 槽位可以使用独立获准的出口代理，'
        '与上游的 HTTPS 仍通过隧道保持加密。账号页在选择槽位前展示相同的信息。</p>',
    ) + '</div></details></div>'
    if getattr(cfg, "devin_trial_enabled", False) and not getattr(cfg, "broker_only", False):
        from . import trial_routes

        body += trial_routes.guide()
    body += _subscription_rental_details(cfg)
    return _page("/docs/how-it-works", "how it works", body, width="", viewer=viewer)


# -- terms ------------------------------------------------------------------------------


def terms(
    cfg: Config, viewer: Optional[Viewer] = None, *, price: Optional[pricing.Price] = None,
    per_slot_pricing: bool = False, wallet_enabled: bool = False,
) -> str:
    paying = ("Pricing is unavailable until the recorded resource costs support a quote. "
              "Agree the quote and paid period directly with the operator, who enables "
              "access after payment; this site does not charge or renew automatically.")
    paying_zh = ("已记录的资源成本支持报价前，价格暂不可用。报价及服务有效期直接和运营者约定，"
                 "付款后开通；本站不会自动扣款或自动续费。")
    if per_slot_pricing:
        paying = ('Monthly rates are listed separately for each slot in the '
                  '<a href="/slots">public slot catalogue</a>. Alpha pricing adds a service '
                  'fee of 10% of recorded monthly VPS and exit-IP resource cost, with a '
                  '$2 minimum per slot, in USD. Your Claude or Devin subscription and extra '
                  'usage are billed separately. Agree the price and paid period directly '
                  'with the operator; claiming a slot does not charge you automatically '
                  'or renew automatically.')
        paying_zh = ('各槽位月费分别列于<a href="/slots">公开槽位目录</a>：'
                     'Alpha 定价在已记录的 VPS 与出口 IP 美元月度资源成本上，加 10% 服务费，'
                     '每槽位最低 $2。Claude 或 Devin 订阅及额外用量另计。'
                     '价格及服务有效期直接与运营者约定，领取槽位不会自动扣款或自动续费。')
    if wallet_enabled:
        paying = ('The slot catalogue shows each machine’s monthly USD price. Confirming '
                  'a purchase deducts that price from your Fleet service balance once '
                  'for one calendar month, starting at purchase. Renewals require a new '
                  'confirmation. Provider subscriptions and extra usage are separate.')
        paying_zh = ('槽位目录显示每台主机的美元月费。确认购买后，系统一次扣除所示服务余额，'
                     '从购买时起支付一个日历月。续费需要再次确认；服务商订阅与额外用量另计。')
    if cfg.stripe_subscriptions_enabled:
        paying = ('The slot catalogue shows each machine’s monthly USD price. '
                  'A Fleet-credit purchase pays for one calendar month and needs a new '
                  'confirmation to renew. The separate Pay monthly option starts only '
                  'after your recurring-payment agreement and first Stripe payment. '
                  'Each slot has its own plan; provider subscriptions remain separate.')
        paying_zh = ('槽位目录显示每台主机的美元月费。使用 Fleet 余额只购买一个日历月，'
                     '续费需要再次确认。独立的按月付款选项，只有你同意每月付款并在 Stripe '
                     '完成首笔付款后才会开通。每个槽位各有一份计划，服务商订阅仍需另付。')
    lapse = (" If a payment lapses, the operator may take a slot back, and taking a slot "
             "back deletes everything in it."
             ) if not wallet_enabled and not cfg.stripe_subscriptions_enabled else (
             " When a paid period ends, new Fleet access pauses until renewal. Expiry "
             "does not automatically return the slot or delete its files.")
    lapse_zh = (' 逾期未付款时，运营者可能收回槽位；收回会删除槽位内的所有内容。'
                if not wallet_enabled and not cfg.stripe_subscriptions_enabled else
                ' 付费期结束后，新的 Fleet 访问暂停，续费后恢复。'
                '到期不会自动归还槽位或删除文件。')
    body = (
        '<div class="dochead">'
        + bi("<h1>Terms</h1>", "<h1>服务条款</h1>")
        + bi(
            f'<p class="sub">Last updated {DOCS_UPDATED}</p>',
            f'<p class="sub">最后更新：{DOCS_UPDATED}</p>'
        )
        + '</div><div class="card">'
        + bi("<h2>The service</h2>", "<h2>服务内容</h2>")
        + bi(
            '<p>A paid private slot provides one person with a dedicated VPS and '
            'dedicated exit IP, '
            "with a private Linux account and Claude Code installed. You bring your own "
            "provider plan and sign in to it "
            "yourself; ccfleet does not provide access to Claude. CC Fleet is independent "
            "and is not affiliated with or endorsed by Anthropic or Cognition. Devin is "
            "a verified own-account pilot, not a bundled or shared subscription.</p>",
            '<p>付费私人槽位为一人提供专属 VPS 与专属出口 IP，包含独立 '
            'Linux 用户环境，并安装了 Claude '
            'Code。你自行准备服务商订阅并亲自登录；CC Fleet 不提供 C'
            'laude 或 Devin 订阅或账号。CC '
            "Fleet 独立运营，与 Anthropic 或 Cognition 没有隶属关系，也未获其背书。Devin "
            "仅作为通过验证的自有账号试点，不打包或共享订阅。</p>",
        )
        + '</div><div class="card">'
        + bi("<h2>Your provider account</h2>", "<h2>你的服务商账号</h2>")
        + bi(
            "<p>Use your own provider account in your slot, and only yours. You are "
            "responsible for following your provider&#x27;s terms and usage policy, as you "
            "would on your own computer. Do not share your slot, or your sign-in, with "
            "anybody else.</p>",
            "<p>槽位只能使用你自己的服务商账号。你需要遵守所选服务商"
            "的条款与使用政策，和在自己电脑上使用时一样。不要向他人共享槽位或登录。</p>",
        )
        + '</div><div class="card">'
        + bi("<h2>Paying</h2>", "<h2>费用与付款</h2>")
        + bi(
            f"<p>{paying}{lapse}</p>",
            f"<p>{paying_zh}{lapse_zh}</p>",
        )
        + (_wallet_rental_details() if wallet_enabled else '')
        + '</div><div class="card">'
        + bi("<h2>Your files</h2>", "<h2>文件与备份</h2>")
        + bi(
            "<p>Slots are <strong>not backed up</strong>. Giving a slot back, or having it "
            "taken back, deletes everything in it for good. Keep your work in git, or "
            "anywhere else that is yours.</p>",
            "<p>槽位<strong>没有备份</strong>。归还或被收回时，槽位内所有内容都会永久删除。"
            "请把远程工作保存在 Git 或你自己的存储中。</p>",
        )
        + '</div><div class="card">'
        + bi("<h2>Fair use</h2>", "<h2>合理使用</h2>")
        + bi(
            "<p>Use your slot for your own work with Claude Code. Do not use it to attack "
            "or scan other systems, mine cryptocurrency, send spam, break the law, or "
            "reach other people&#x27;s slots. The operator may take back a slot that is "
            "used this way.</p>",
            "<p>槽位用于你自己的 Claude Code 工作。不得用来攻击或扫描其他系统、挖矿、发垃圾"
            "消息、违法，或访问他人的槽位。出现这些行为时，运营者可能收回槽位。</p>",
        )
        + '</div><div class="card">'
        + bi("<h2>Availability</h2>", "<h2>可用性</h2>")
        + bi(
            "<p>The service is run with care but without a guarantee of uptime. Machines "
            "are updated and occasionally rebooted, and a machine can fail.</p>",
            "<p>我们会认真维护服务，但不保证无中断运行。机器需要更新、偶尔重启，也可能发生"
            "故障。</p>",
        )
        + '</div><div class="card">'
        + bi("<h2>Changes and contact</h2>", "<h2>条款变更与联系</h2>")
        + bi(
            f"<p>If these terms change, this page changes and the date at the "
            f"top says "
            f"when. Questions go to {contact(cfg)}. How your information is "
            f"handled is on "
            f'the <a href="/privacy">privacy page</a>.</p>',
            f"<p>条款变更时会更新本页，并修改顶部日期。有问题请联系 "
            f'{_contact_zh(cfg)}。个人信息的处理方式见<a href="/privacy">'
            f"隐私说明</a>。</p>",
        )
        + "</div>"
    )
    if per_slot_pricing:
        body += ('<div class="card" id="rental-pricing">'
                 + bi('<h2>Per-machine rental rates</h2>', '<h2>逐台主机的出租价格</h2>')
                 + _rental_pricing_details(wallet_enabled) + '</div>')
    if getattr(cfg, "devin_trial_enabled", False) and not getattr(cfg, "broker_only", False):
        from . import trial_routes

        body += trial_routes.guide()
    body += _subscription_rental_details(cfg, terms=True)
    return _page("/docs/terms", "terms", body, viewer=viewer)


PAGES: dict[str, Callable[..., str]] = {
    "/docs": overview,
    "/docs/guide": guide,
    "/docs/how-it-works": how_it_works,
    "/docs/terms": terms,
}


def page_for(path: str) -> Optional[Callable[..., str]]:
    """The page at this path; None when there is none."""
    return PAGES.get(path.rstrip("/") or "/")
