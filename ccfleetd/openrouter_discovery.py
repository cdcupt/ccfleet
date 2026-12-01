"""Resolve exact model IDs against the Fleet key's catalog and live provider quotes."""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

SLUG = re.compile(r"[A-Za-z0-9~][A-Za-z0-9_.~-]{0,63}/[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z")
TAG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,150}\Z")
MILLION = Decimal(1_000_000)


class DiscoveryError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Offer:
    rates: tuple
    reserve_rates: tuple
    context: int
    output_limit: int
    images: bool
    providers: tuple
    reasoning: bool


def combine(offers):
    """Bound everything an eligible provider can charge for the same request."""
    def ceilings(field):
        return tuple(map(max, zip(*(getattr(o, field) for o in offers))))
    providers = tuple(dict.fromkeys(tag for o in offers for tag in o.providers))
    return Offer(ceilings("rates"), ceilings("reserve_rates"), max(o.context for o in offers),
                 max(o.output_limit for o in offers), offers[0].images, providers,
                 all(o.reasoning for o in offers))


def within_budget(offers, cost, balance):
    combined = combine(offers)
    if balance is None or cost(combined) <= balance:
        return combined
    # Expand from the cheapest route without reserving more than the wallet can cover.
    ranked = sorted(offers, key=cost)
    selected = ranked[0]
    for option in ranked[1:]:
        wider = combine((selected, option))
        if cost(wider) <= balance:
            selected = wider
    return selected  # The existing atomic wallet admission rechecks the final amount.


def rate(prices, key, default=None):
    value = Decimal(str(prices.get(key, default)))
    if not value.is_finite() or not 0 <= value <= Decimal("0.01"):
        raise ValueError("invalid provider rate")
    return value * MILLION


def quote_endpoint(endpoint, model, images):
    tag = endpoint.get("tag")
    if (endpoint.get("model_id") != model["id"] or not isinstance(tag, str)
            or not TAG.fullmatch(tag) or endpoint.get("status") not in (None, 0)
            or endpoint.get("service_tier") not in (None, "standard")
            or "tools" not in (endpoint.get("supported_parameters") or [])):
        return None
    prices = endpoint["pricing"]
    tiers = [prices, *({**prices, **v} for v in prices.get("overrides", []))]
    # The Messages route only emits text and local tools; fixed request/image fees
    # cannot be covered by its token reservation. Apply the worst token tier.
    if any(rate(t, "request", 0) or (images and rate(t, "image", 0)) for t in tiers):
        return None
    prompt = max(rate(t, "prompt") for t in tiers)
    completion = max(rate(t, "completion") for t in tiers)
    input_hold = max(prompt, *(max(rate(t, k, 0) for k in (
        "input_cache_read", "input_cache_write", "input_cache_write_1h")) for t in tiers))
    output_hold = completion + max(rate(t, "internal_reasoning", 0) for t in tiers)
    context = min(endpoint.get("context_length") or 0, model.get("context_length") or 0)
    output = endpoint.get("max_completion_tokens") or context
    if not (type(context) is int and 0 < context <= 100_000_000
            and type(output) is int and output > 0):
        return None
    vision = "image" in (model["architecture"].get("input_modalities") or [])
    return Offer((prompt, completion), (input_hold, output_hold), context,
                 min(context, output), vision, (tag,),
                 bool({"reasoning", "reasoning_effort"} & set(endpoint["supported_parameters"])))


class Catalog:
    def __init__(self, key):
        self.key = key
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        self.fetch_locks = [threading.Lock() for _ in range(16)]

    def fetch(self, path):
        try:
            with closing(http.client.HTTPSConnection("openrouter.ai", timeout=6)) as conn:
                conn.request("GET", path, headers={"Authorization": "Bearer " + self.key})
                res = conn.getresponse()
                if res.status == 404:
                    raise DiscoveryError("OpenRouter has no live provider for this model.")
                if res.status != 200:
                    raise OSError("catalog unavailable")
                raw = res.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ValueError("oversized catalog")
                return json.loads(raw)["data"]
        except DiscoveryError:
            raise
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
            raise DiscoveryError("OpenRouter model lookup is temporarily offline.", 503) from exc

    def cached(self, path, load):
        with self.fetch_locks[hash(path) % len(self.fetch_locks)]:
            with self.lock:
                entry = self.cache.get(path)
                if entry and entry[0] > time.monotonic():
                    return entry[1]
            value = load(self.fetch(path))
            with self.lock:
                self.cache[path] = (time.monotonic() + 90, value)
                self.cache.move_to_end(path)
                if len(self.cache) > 256:
                    self.cache.popitem(last=False)
            return value

    def models(self):
        def by_id(rows):
            if not isinstance(rows, list):
                raise DiscoveryError("Invalid OpenRouter model catalog.", 503)
            return {r["id"]: r for r in rows if isinstance(r, dict)
                    and isinstance(r.get("id"), str) and SLUG.fullmatch(r["id"])}
        return self.cached("/api/v1/models/user", by_id)

    def resolve(self, slug, *, images=False):
        return combine(self.offers(slug, images=images))

    def offers(self, slug, *, images=False):
        if not isinstance(slug, str) or not SLUG.fullmatch(slug):
            raise DiscoveryError("Enter an OpenRouter model ID such as author/model.")
        model = self.models().get(slug)
        if model is None:
            raise DiscoveryError("This model ID is unavailable to Fleet's OpenRouter account.")
        arch = model.get("architecture") or {}
        if slug.endswith(":batch"):
            raise DiscoveryError("This batch model cannot run an interactive coding session.")
        if model.get("endpoints") and "/api/v1/messages" not in model["endpoints"]:
            raise DiscoveryError("This model does not support interactive Messages sessions.")
        if "text" not in (arch.get("output_modalities") or []):
            raise DiscoveryError("This model cannot return text for a coding session.")
        if "tools" not in (model.get("supported_parameters") or []):
            raise DiscoveryError("This model has no provider offering coding tools.")
        vision = "image" in (arch.get("input_modalities") or [])
        if images and not vision:
            raise DiscoveryError("This model does not accept image input.")
        path = "/api/v1/models/" + quote(slug, safe="/:~") + "/endpoints"
        data = self.cached(path, lambda value: value)
        if not isinstance(data, dict) or data.get("id") != slug:
            raise DiscoveryError("OpenRouter could not verify this exact model.", 503)
        offers = []
        for endpoint in data.get("endpoints") or []:
            try:
                offer = quote_endpoint(endpoint, model, images)
            except (InvalidOperation, ValueError, KeyError, TypeError, AttributeError):
                continue
            if offer:
                offers.append(offer)
        if not offers:
            raise DiscoveryError("No live coding-tool provider has usable token pricing for "
                                 "this input mode.")
        return offers
