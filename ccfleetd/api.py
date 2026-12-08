"""HTTP surface: heartbeat ingestion for agents, dashboard and JSON for the operator."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.client
import json
import logging
import re
import signal
import socket
import threading
import time
import urllib.parse
from dataclasses import dataclass
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional

from . import (
    cli_access,
    client_status,
    consoleslots,
    customer_docs,
    gateway,
    gateway_providers,
    gateway_ui,
    gemini_setup,
    home_mac_routes,
    home_mac_transport,
    home_macs,
    machine_health,
    oauth,
    openrouter,
    openrouter_account,
    private_owner,
    reference_docs,
    sessions,
    slot_inventory,
    statuspage,
    stripe_config,
    stripe_routes,
    subscription_config,
    subscription_routes,
    traffic,
    traffic_ui,
    trial_routes,
    trial_runtime,
    usage,
    usersite,
    wallet_access,
    wallet_routes,
)
from . import slots as slotstates
from .bilingual import (
    ADMIN_PAGES,
    CURRENT_PAGES,
    _slot_search_query,
    admin_form,
    localized_url,
    project_html,
    route_target,
)
from .bilingual import SCRIPT_CSP as LANGUAGE_LINKS_CSP
from .config import Config, _authority_matches
from .desired import desired_state, machine_hostname
from .heartbeat import HeartbeatError, validate_heartbeat
from .monitor import Monitor
from .passwords import verify_password
from .render import (
    ADMIN_QUOTA_POLL_CSP,
    CONSOLE_PATH,
    LOCAL_TIMES_CSP,
    PANEL_ACTION_CSP,
    build_rows,
    render_add_result,
    render_dashboard,
    render_token_result,
    render_usage_dashboard,
)
from .store import Store, StoreError, slot_login_key

log = logging.getLogger("ccfleetd.api")

NODE_TOKEN_RE = re.compile(r"^[0-9a-f]{64}$")
# The operator's way in from the box itself — the SSH tunnel, or a shell on
# it — is the console's side whatever the admin hostname is.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
HTML_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    # Images: data: only, which is the icon in the tab; default-src 'none'
    # blocked it on every page. Small helpers for reset times and retaining
    # the current anchor in language links are allowed by their exact hashes.
    "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline'; "
                                f"img-src data:; script-src {LOCAL_TIMES_CSP} "
                                f"{LANGUAGE_LINKS_CSP} {usersite.QUOTA_POLL_CSP} "
                                f"{PANEL_ACTION_CSP} {ADMIN_QUOTA_POLL_CSP} "
                                f"{trial_routes.GUIDE_COPY_CSP}; "
                                "connect-src 'self'"),
}
TRIAL_HEADERS = {**HTML_HEADERS,
                 "Content-Security-Policy": HTML_HEADERS["Content-Security-Policy"].replace(
                     trial_routes.GUIDE_COPY_CSP, trial_routes.COPY_COMMAND_CSP)}
GEMINI_HEADERS = {**HTML_HEADERS, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                  "Content-Security-Policy": HTML_HEADERS["Content-Security-Policy"].replace(
                      "script-src ", "script-src " + gemini_setup.SCRIPT_CSP + " ")
                  + "; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}
JSON_HEADERS = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}


def partial_account_action(path: str) -> bool:
    """Presentation opt-in only; authorization still runs before every action."""
    return path == "/account/outage-emails" or bool(re.fullmatch(
        r"/account/slots/[^/]{1,128}/(?:quota|rename|update|stable)", path))


def access_log_route(target: Any) -> str:
    """Fixed routes/templates only; unknown targets and dynamic IDs never reach logs."""
    if not isinstance(target, str):
        return "unknown_route"
    routed = route_target(target) or route_target(target, method="POST")
    if routed is None:
        return "unknown_route"
    try:
        path = urllib.parse.urlsplit(routed[0]).path
    except ValueError:
        return "unknown_route"
    if path in {"/", "/healthz", "/slots", "/account", "/account/available", "/privacy", "/status",
                "/account/usage", "/admin/usage",
                "/account/purchase", "/account/renew", "/account/topup",
                "/account/subscribe", "/account/subscriptions",
                "/account/subscriptions/portal", "/account/subscriptions/cancel",
                "/account/subscriptions/resume", "/account/subscriptions/cancel-checkout",
                "/api/payments/stripe/webhook", "/api/payments/stripe/subscriptions/webhook",
                "/auth/basic",
                "/auth/google/start", "/auth/google/callback", "/auth/signout",
                "/api/nodes", "/api/alerts", "/api/heartbeat", "/api/cli/status",
                "/api/cli/connect", "/api/cli/register", "/api/cli/revoke",
                "/account/claim", "/account/outage-emails", "/actions/node/add",
                "/v1/models", "/v1/messages", "/v1/messages/count_tokens", "/api/cli/gateway",
                "/api/cli/gateway/options", "/api/cli/gateway/revoke", "/api/gateway/status",
                gateway.DIAGNOSTIC_PATH,
                "/account/gateway/create", "/account/gateway/update", "/account/gateway/revoke",
                "/account/devin-trial", "/account/devin-trial/create",
                "/account/devin-trial/revoke", "/account/openrouter", "/account/openrouter/create",
                "/account/openrouter/revoke", "/openrouter/v1/messages", "/openrouter/v1/models",
                "/trial/v1/messages", "/trial/v1/messages/count_tokens", "/trial/v1/status"}:
        return path
    if path.rstrip("/") == CONSOLE_PATH:
        return CONSOLE_PATH
    if path.rstrip("/") in customer_docs.PAGES:
        return path.rstrip("/")
    if path in ("/docs/library", "/docs/library/"):
        return "/docs/library"
    if reference_docs.relative_path(path) is not None:
        return path
    parts = path.strip("/").split("/")
    if (len(parts) == 4 and parts[:2] == ["account", "slots"] and parts[2]
            and parts[3] in usersite.SLOT_ACTIONS):
        return "/account/slots/{slot_id}/" + parts[3]
    actions = {
        "node": {"enable", "disable", "rc-on", "rc-off", "pin", "login-start", "token-start",
                 "login-code", "login-cancel", "token-show", "token-done", "rotate-token",
                 "remove"},
        "machine": {"capacity", "slot-add", "reserve", "unreserve"},
        "slot": {"reclaim", "quota", "remove"},
        "account": {"allowance", "payment", "credit"},
        "payment": {"void"},
    }
    if len(parts) == 4 and parts[0] == "actions":
        kind, action = parts[1], parts[3]
        if kind in actions and parts[2] and action in actions[kind]:
            return "/actions/" + kind + "/{" + kind + "_id}/" + action
        if kind == "price" and parts[2] == "slot" and action in {"set", "clear"}:
            return "/actions/price/slot/" + action
    return "unknown_route"


def _browser_page_path(path: str) -> bool:
    return (path in CURRENT_PAGES or customer_docs.page_for(path) is not None
            or reference_docs.relative_path(path) is not None)


def legacy_browser_target(target: str) -> Optional[str]:
    """A fixed UI path with bounded browse controls, never auth/API secrets."""
    if (not isinstance(target, str) or not 0 < len(target) <= 4096
            or any(ord(char) < 32 or ord(char) == 127 for char in target)):
        return None
    try:
        original = urllib.parse.urlsplit(target)
        routed = route_target(target)
        if (routed is None or original.scheme or original.netloc or original.fragment
                or "%" in original.path or "\\" in original.path or "//" in original.path
                or any(part in {".", ".."} for part in original.path.split("/"))):
            return None
        path = urllib.parse.urlsplit(routed[0]).path
        if not _browser_page_path(path):
            return None
        language, localized = routed[1:]
        try:
            pairs = urllib.parse.parse_qsl(original.query, keep_blank_values=True,
                                          max_num_fields=16)
        except ValueError:
            pairs = []
        choices = [value for key, value in pairs if key == "lang"]
        if choices and choices[0] in {"en", "zh"}:
            candidate = "/" + choices[0] + ("/" if path == "/" else path)
            if route_target(candidate) is not None:
                language, localized = choices[0], True
        selected = "/" + language + ("/" if path == "/" else path) if localized else path
        query = (_slot_search_query(original.query)
                 if path in {"/slots", "/account/available"} else "")
        return urllib.parse.urlunsplit(("", "", selected, query, ""))
    except (TypeError, ValueError):
        return None


class Context:
    def __init__(self, store: Store, cfg: Config, monitor: Monitor, *, billing=None,
                 recurring=None, trial=None) -> None:
        self.store = store
        self.home_mac_streams = home_mac_routes.StreamBudget(cfg.gateway_max_connections)
        self.cfg = cfg
        self.monitor = monitor
        self.billing = (None if cfg.broker_only else
                        billing if billing is not None else stripe_config.build_billing(cfg, store))
        self.recurring = (None if cfg.broker_only else recurring if recurring is not None
                          else subscription_config.build_billing(cfg, store))
        if monitor is not None:
            monitor._recurring = self.recurring
        self.trial = (None if cfg.broker_only else trial if trial is not None
                      else trial_runtime.build(cfg, store))
        self.gateway = gateway.GatewayRuntime(cfg, store)
        self.openrouter_reveals = openrouter_account.OneTimeRevealStore()
        self.machine_health = (machine_health.Observer()
                               if cfg.public_machine_metrics_enabled and not cfg.broker_only
                               else None)
        self.traffic_observer = None if cfg.broker_only else traffic.Observer()


@dataclass(frozen=True)
class Identity:
    """Who is asking. ``owner`` is empty for an admin, who sees the whole fleet."""

    role: str
    owner: str
    label: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _admin_ok(header: Optional[str], cfg: Config) -> bool:
    """Accept HTTP Basic (any user name, admin token as password) or a Bearer admin token."""
    if not header or not cfg.admin_token:
        return False
    scheme, _, value = header.partition(" ")
    expected = cfg.admin_token.encode("utf-8")
    if scheme.lower() == "bearer":
        return hmac.compare_digest(value.strip().encode("utf-8"), expected)
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(value.strip(), validate=True)
        except (ValueError, TypeError):
            return False
        _user, _, password = decoded.partition(b":")
        return hmac.compare_digest(password, expected)
    return False


def identify(header: Optional[str], cfg: Config, store: Store) -> Optional[Identity]:
    """Resolve credentials to an Identity, or None.

    The admin token keeps working exactly as before, with any user name, because
    it is the operator's key and existing scripts and bookmarks depend on it. A
    named account is only consulted when the password is not the admin token, so
    a user cannot shadow the operator by choosing a clever name.
    """
    if _admin_ok(header, cfg):
        return Identity("admin", "", "admin token")
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(value.strip(), validate=True)
        username, sep, password = decoded.decode("utf-8", "replace").partition(":")
    except (ValueError, TypeError):
        return None
    if not sep or not username:
        return None
    record = store.get_user(username)
    if record is None:
        # Spend the same work on an unknown user as on a known one, so the
        # response time does not say which names exist.
        verify_password(password, "pbkdf2_sha256$600000$00$00")
        return None
    if not verify_password(password, record["password_hash"]):
        return None
    role = record["role"] if record["role"] in ("admin", "owner") else "owner"
    return Identity(role, "" if role == "admin" else record["owner"], username)


def csrf_token(cfg: Config) -> str:
    """Form token for the console's write actions.

    Derived from the admin token, so it cannot be computed by a third-party page.
    Browsers attach Basic credentials automatically, which is exactly what makes a
    cross-site POST possible, and this is what stops it.
    """
    return hmac.new(cfg.admin_token.encode("utf-8"), b"ccfleet-csrf",
                    hashlib.sha256).hexdigest()


def _safe_next(raw: str) -> str:
    """Where to land after signing in, if it is somewhere on this site.

    Anything with a scheme or a host is dropped, and so is `//evil.example`,
    which a browser reads as protocol-relative and follows off-site. An open
    redirect on a sign-in route is how a link that genuinely starts at our
    domain ends up somewhere else with the person already authenticated.
    """
    if not raw or not raw.startswith("/") or raw.startswith("//"):
        return ""
    if "\\" in raw or "\n" in raw or "\r" in raw:
        return ""
    return raw


def request_host(header: Optional[str]) -> str:
    """The hostname a request was made to: lowercased, without its port."""
    host = (header or "").strip().lower()
    if host.startswith("["):                 # an IPv6 literal, [::1]:8111
        end = host.find("]")
        return host[1:end] if end > 0 else ""
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _bearer_token(header: Optional[str]) -> Optional[str]:
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not NODE_TOKEN_RE.match(value):
        return None
    return value


def _prefixed_bearer(header: Optional[str], prefix: str) -> Optional[str]:
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not cli_access.token_has_prefix(value, prefix):
        return None
    return value


class _HeaderBudgetReader:
    """Count aggregate pre-auth header bytes before http.server parses them."""

    def __init__(self, stream):
        self.stream = stream
        self.remaining = 65536

    def readline(self, size=-1):
        limit = self.remaining + 1
        if size >= 0:
            limit = min(limit, size)
        line = self.stream.readline(limit)
        self.remaining -= len(line)
        if self.remaining < 0:
            raise http.client.LineTooLong("request headers")
        return line

    def __getattr__(self, name):
        return getattr(self.stream, name)


def make_handler(ctx: Context) -> type[BaseHTTPRequestHandler]:
    class FleetHandler(BaseHTTPRequestHandler):
        server_version = "ccfleetd"
        sys_version = ""

        def setup(self) -> None:
            super().setup()
            if ctx.cfg.gateway_enabled or ctx.cfg.devin_trial_enabled or ctx.cfg.openrouter_models:
                self.connection.settimeout(ctx.cfg.gateway_header_timeout_s)
                self.rfile = _HeaderBudgetReader(self.rfile)

        def handle_one_request(self) -> None:
            if isinstance(self.rfile, _HeaderBudgetReader):
                self.rfile.remaining = 65536
            self._header_timer = None
            if ctx.cfg.gateway_enabled or ctx.cfg.devin_trial_enabled or ctx.cfg.openrouter_models:
                def expire_headers():
                    with contextlib.suppress(OSError):
                        self.connection.shutdown(socket.SHUT_RDWR)
                self._header_timer = threading.Timer(ctx.cfg.gateway_header_timeout_s,
                                                     expire_headers)
                self._header_timer.daemon = True
                self._header_timer.start()
            try:
                super().handle_one_request()
            except http.client.LineTooLong:
                gateway.model_error(self, 431, "The request headers are too large.")
            finally:
                if self._header_timer is not None:
                    self._header_timer.cancel()

        def parse_request(self) -> bool:
            try:
                return super().parse_request()
            finally:
                if getattr(self, "_header_timer", None) is not None:
                    self._header_timer.cancel()

        def handle_expect_100(self) -> bool:
            if getattr(self, "path", "").startswith(("/v1/", "/trial/v1/", "/openrouter/v1/")):
                gateway.model_error(self, 417, "Expect requests are not supported.")
                return False
            return super().handle_expect_100()

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401
            # Parser/error messages can contain the raw request line or query.
            # Response codes still reach the structured access log below.
            pass

        def log_request(self, code: Any = "-", size: Any = "-") -> None:
            method = getattr(self, "command", None)
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS",
                              "CONNECT", "TRACE"}:
                method = "-"
            route = access_log_route(getattr(self, "path", None))
            status = int(code) if isinstance(code, int) and not isinstance(code, bool) \
                and 100 <= code <= 599 else "-"
            log.info("%s method=%s path=%s status=%s", self.address_string(), method,
                     json.dumps(route, ensure_ascii=True), status)

        # -- helpers -------------------------------------------------------

        def _page_route(self, method: str) -> Optional[str]:
            """Resolve only authored UI language aliases, freshly for each request."""
            self._page_language = "en"
            self._page_target = self.path
            self._localized_page = False
            if ctx.cfg.public_url_aliases:
                hosts = self.headers.get_all("Host", [])
                host = request_host(hosts[0]) if len(hosts) == 1 else ""
                operator = host in LOOPBACK_HOSTS or bool(
                    ctx.cfg.admin_host and host == ctx.cfg.admin_host)
                if len(hosts) != 1 or not (self._public_url() or operator):
                    self._json(404, {"error": "not found"})
                    return None
            routed = route_target(self.path, method=method)
            if routed is None:
                self._json(404, {"error": "not found"})
                return None
            original = urllib.parse.urlsplit(self.path)
            if original.scheme or original.netloc:
                self._json(404, {"error": "not found"})
                return None
            self._page_target, self._page_language, self._localized_page = routed
            if (self._localized_page and not self._product_site()
                    and not (self._admin_site() and (
                        urllib.parse.urlsplit(self._page_target).path.rstrip("/") in ADMIN_PAGES
                        or admin_form(urllib.parse.urlsplit(self._page_target).path)
                        or urllib.parse.urlsplit(self._page_target).path in {
                            "/auth/google/start", "/auth/signout"}))):
                self._json(404, {"error": "not found"})
                return None
            # Keep the existing canonical request semantics. Only an explicit
            # language alias changes routing; an absolute request target must
            # not acquire the authority of its apparent local path.
            return (urllib.parse.urlsplit(self._page_target).path if self._localized_page
                    else self.path.split("?", 1)[0])

        def _html_page_route(self) -> bool:
            """Current public UI and form results; historical files stay unchanged."""
            path = urllib.parse.urlsplit(getattr(self, "_page_target", self.path)).path
            current = {"/", "/slots", "/account", *home_mac_routes.PAGES, gemini_setup.PATH,
                       "/account/available",
                       "/privacy", "/status",
                       "/account/usage",
                       "/account/purchase", "/account/renew", "/account/topup",
                       "/account/devin-trial", openrouter.PAGE,
                       "/account/openrouter/create", "/account/openrouter/revoke",
                "/account/subscribe", "/account/subscriptions",
                "/account/subscriptions/portal", "/account/subscriptions/cancel",
                "/account/subscriptions/resume", "/account/subscriptions/cancel-checkout",
                       "/docs/library",
                       "/docs/library/", "/docs/library/docs/index.html",
                       "/docs/library/docs/public-gateway.html",
                       "/docs/library/docs/platform-comparison.html"}
            return (path.rstrip("/") in ADMIN_PAGES or admin_form(path)
                    or path in current or customer_docs.page_for(path) is not None
                    or (self.command == "POST" and path.startswith("/account/")))

        def _page_location(self, location: str) -> str:
            if getattr(self, "_localized_page", False):
                return localized_url(location, self._page_language,
                                     canonical_target=self._page_target,
                                     public_origin=ctx.cfg.public_url)
            return location

        def _legacy_language_redirect(self) -> bool:
            """Old bookmarked language queries now select a distinct UI page."""
            if ctx.cfg.broker_only or not self._html_page_route():
                return False
            parts = urllib.parse.urlsplit(self._page_target)
            original = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qsl(original.query, keep_blank_values=True)
            choices = [value for key, value in query if key == "lang"]
            if not choices:
                return False
            language = "zh" if choices[0] == "zh" else "en"
            clean = urllib.parse.urlunsplit(("", "", parts.path,
                urllib.parse.urlencode([(key, value) for key, value in query if key != "lang"]),
                parts.fragment))
            destination = localized_url(clean, language, canonical_target=self._page_target,
                                        public_origin=ctx.cfg.public_url)
            # The explicit old query wins over an alias prefix for this redirect.
            self._localized_page = False
            self._redirect(destination)
            return True

        def _legacy_site_redirect(self) -> bool:
            """Retire alias browser pages while existing clients keep their origin."""
            if (self.command not in {"GET", "HEAD"} or ctx.cfg.broker_only
                    or not ctx.cfg.public_url_aliases or not self._product_site()
                    or self._public_url() not in ctx.cfg.public_url_aliases):
                return False
            target = legacy_browser_target(self.path)
            if target is None:
                if _browser_page_path(urllib.parse.urlsplit(self._page_target).path):
                    self._json(404, {"error": "not found"})
                    return True
                return False
            canonical = ctx.cfg.public_origin_for_host(
                urllib.parse.urlsplit(ctx.cfg.public_url).netloc)
            if not canonical or canonical == self._public_url():
                return False
            self._send(308, b"", {"Location": canonical + target,
                                  "Cache-Control": "no-store",
                                  "Referrer-Policy": "no-referrer"})
            return True

        def _send(self, status: int, body: bytes, headers: dict[str, str]) -> None:
            if (headers.get("Content-Type", "").startswith("text/html")
                    and self._html_page_route()):
                body = project_html(body.decode("utf-8"),
                                    language=getattr(self, "_page_language", "en"),
                                    target=getattr(self, "_page_target", self.path),
                                    public_origin=ctx.cfg.public_url).encode("utf-8")
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: Any, extra: Optional[dict[str, str]] = None) -> None:
            headers = dict(JSON_HEADERS)
            if extra:
                headers.update(extra)
            self._send(status, json.dumps(payload).encode("utf-8"), headers)

        def _identity(self) -> Optional[Identity]:
            """Any valid account. Returns None and answers 401 when there is none."""
            who = (identify(self.headers.get("Authorization"), ctx.cfg, ctx.store)
                   or self._operator_session())
            if who is not None:
                return who
            self._json(401, {"error": "unauthorized"},
                       {"WWW-Authenticate": 'Basic realm="ccfleet", charset="UTF-8"'})
            return None

        # -- which site this is --------------------------------------------

        def _admin_site(self) -> bool:
            """Is this request on the console's side?

            With no admin host configured there is one site and it is both,
            as it always was. With one, only that hostname and loopback are:
            every other hostname is the product, and never shows a console,
            whatever credentials arrive with the request.
            """
            if not ctx.cfg.admin_host:
                return True
            host = request_host(self.headers.get("Host"))
            return host == ctx.cfg.admin_host or host in LOOPBACK_HOSTS

        def _product_site(self) -> bool:
            if ctx.cfg.public_url_aliases and not self._public_url():
                return False
            return not ctx.cfg.admin_host or not self._admin_site()

        def _payment_site(self) -> bool:
            return (not ctx.cfg.broker_only and self._product_site()
                    and len(self.headers.get_all("Host", [])) == 1
                    and any(_authority_matches(self.headers.get("Host"), origin)
                            for origin in (ctx.cfg.public_url, *ctx.cfg.public_url_aliases)))

        def _public_url(self) -> str:
            """Only a root-configured origin may receive a saved CLI credential."""
            return ctx.cfg.public_origin_for_host(self.headers.get("Host"))

        def _redirect_uri(self) -> str:
            """Where Google sends a sign-in started here back to, or "" when
            no sign-in can start on this hostname.

            It has to be the hostname the sign-in left from: the session is a
            cookie only that hostname can set, and a session is bound to its
            site. The admin callback is fixed. During migration, configured
            product origins use their own default callbacks; an explicit product
            override remains exact-host scoped. Every callback must be registered
            with Google. Unconfigured aliases and loopback cannot start a flow.
            """
            host = request_host(self.headers.get("Host"))
            if ctx.cfg.admin_host and host == ctx.cfg.admin_host:
                return ctx.cfg.admin_redirect_uri
            if ctx.cfg.public_url_aliases and not ctx.cfg.google_redirect_uri:
                # Every configured product origin keeps its own host-only flow
                # cookie and callback. Operators register both URIs with Google;
                # an explicit callback override retains its exact-host behavior.
                origin = self._public_url()
                return origin + "/auth/google/callback" if origin else ""
            product = ctx.cfg.redirect_uri
            if product and host == request_host(urllib.parse.urlsplit(product).netloc):
                return product
            return ""

        def _operator_session(self) -> Optional[Identity]:
            """An operator signed in with Google, on the console's side.

            Only an account the operator made an admin, from the server's own
            command line: nothing on either site can grant it. The admin token
            still works beside this, as the way in when Google is the thing
            that is down. Whether this is the console's side at all is settled
            before anything asks: the product answers the console's routes
            with 404 first, and a product session is no session here anyway.
            """
            account, _ = self._signed_in()
            if account is None or account.get("role") != "admin":
                return None
            return Identity("admin", "", str(account.get("email") or "operator"))

        def _console_door(self) -> None:
            """The console's answer to somebody not signed in.

            With Google sign-in configured it is a page, not a password prompt:
            operators sign in the way everybody else does, and the admin token
            is one link away for when that is not possible. Without Google it
            is the prompt it always was.
            """
            if not ctx.cfg.google_ready:
                self._json(401, {"error": "unauthorized"},
                           {"WWW-Authenticate": 'Basic realm="ccfleet", charset="UTF-8"'})
                return
            account, session_id = self._signed_in()
            self._send(401, usersite.console_door(account, session_id, ctx.cfg,
                                                  ctx.store).encode("utf-8"), HTML_HEADERS)

        def _require_admin(self) -> bool:
            """For anything that changes the fleet. An owner gets 403, not 401:
            their credentials were fine, the action is not theirs to take."""
            who = self._identity()
            if who is None:
                return False
            if who.is_admin:
                return True
            self._json(403, {"error": "this account cannot manage nodes"})
            return False

        def _database_admin_actor(self) -> Optional[tuple[str, str]]:
            header = self.headers.get("Authorization")
            if _admin_ok(header, ctx.cfg):
                return None
            basic = identify(header, ctx.cfg, ctx.store)
            if basic is not None:
                return ("console_user", basic.label) if basic.is_admin else None
            account, _ = self._signed_in()
            if account is not None and account.get("role") == "admin":
                return "account", account["id"]
            return None

        # -- signing in with Google ----------------------------------------

        def _signed_in(self) -> tuple[Optional[dict[str, Any]], str]:
            """The account this browser is signed in as, and its session id.

            (None, "") when there is none. Separate from _identity(): that is
            the operator's basic auth, which is the console's own door. These
            are the people who rent slots, and the two must not be able to
            stand in for one another.
            """
            session_id = self._session_cookie()
            if not session_id:
                return None, ""
            account = ctx.store.account_for_session(session_id, now=time.time(),
                                                    site=self._site())
            return (account, session_id) if account is not None else (None, "")

        def _session_cookie(self) -> str:
            """The session id this request's cookie carries, verified; "" if none."""
            if not ctx.cfg.cookie_secret:
                return ""
            raw = sessions.read_cookie(self.headers.get("Cookie"))
            if raw is None:
                return ""
            try:
                return sessions.unsign(raw, ctx.cfg.cookie_secret)
            except sessions.SessionError:
                return ""

        def _peek_signed_in(self) -> tuple[Optional[dict[str, Any]], str]:
            """Who is signed in, for a page that only wants to say who is looking.

            Read-only: no visit is recorded and no expired session is swept, so
            reading a public page writes nothing. Anything that acts on the
            session goes through _signed_in() instead.
            """
            session_id = self._session_cookie()
            if not session_id:
                return None, ""
            account = ctx.store.peek_session(session_id, now=time.time(), site=self._site())
            return (account, session_id) if account is not None else (None, "")

        def _viewer(self) -> Optional[usersite.Viewer]:
            """Who is looking at a public page, as its corner shows them."""
            account, session_id = self._peek_signed_in()
            return usersite.viewer_for(account, session_id, ctx.cfg, ctx.store)

        def _slot_query(self) -> dict[str, str]:
            """Only bounded catalogue controls; never log or echo arbitrary parameters."""
            try:
                parsed = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                              max_num_fields=16)
            except ValueError:
                parsed = {}
            return {key: parsed.get(key, [""])[0] for key in ("q", "brand", "type", "page")}

        def _docs_page(self, page: Callable[..., str]) -> None:
            """A public page of the product, for whoever is looking, with the
            price the operator set, if any. Only the front page also reads
            service health and the bounded public usage ranking."""
            current = ctx.store.get_price()
            now = time.time()
            nodes = ctx.store.list_nodes()
            per_slot = any(node.get("offer") is not None for node in nodes)
            extra = ({"health": statuspage.health(ctx.store, now),
                      "ranking": usage.public_summary(ctx.store, ctx.cfg, now)}
                     if page is customer_docs.overview else {})
            if page is customer_docs.overview:
                from . import offer_ui
                extra.update({"catalogue": offer_ui.catalogue(
                    ctx.store, now, ctx.cfg.heartbeat_max_age_s), "per_slot_pricing": per_slot})
            elif page in (customer_docs.guide, customer_docs.terms):
                extra["per_slot_pricing"] = per_slot
            extra["wallet_enabled"] = ctx.cfg.usd_slot_credit_enabled
            self._send(200, page(ctx.cfg, viewer=self._viewer(),
                                 price=current["price"] if current and not per_slot else None,
                                 **extra).encode("utf-8"),
                       HTML_HEADERS)

        def _console_corner(self) -> str:
            """The console's corner: whoever is signed in with Google on this
            site, as their menu. The admin token and console passwords are basic
            auth, with no session to show or end: the line under the console's
            title already says who they are."""
            account, session_id = self._peek_signed_in()
            viewer = usersite.viewer_for(account, session_id, ctx.cfg, ctx.store,
                                         on_console=True)
            return viewer.menu() if viewer is not None else ""

        def _site(self) -> str:
            """Which site's sessions this request may use. With one hostname
            there is one site; with two, the operator's hostname is the admin
            site and everything else is the product."""
            if ctx.cfg.admin_host and not self._product_site():
                return "admin"
            return "product"

        def _csrf_ok(self, form: dict[str, str], session_id: str) -> bool:
            supplied = form.get("csrf", "")
            return supplied.isascii() and hmac.compare_digest(
                supplied, usersite.csrf_for(session_id, ctx.cfg.cookie_secret))

        def _sign_in_start(self) -> None:
            if not ctx.cfg.google_ready:
                self._json(503, {"error": "sign-in is not configured"})
                return
            if not self._redirect_uri():
                self._not_a_sign_in_host()
                return
            state, verifier = oauth.new_state(), oauth.new_verifier()
            # Only our own paths, and only paths. An open redirect here would
            # let somebody send a ccfleet sign-in link that lands on their site
            # with whatever the browser was carrying.
            wanted = _safe_next(urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).get("next", [""])[0])
            ctx.store.begin_oauth_flow(state, verifier, now=time.time(),
                                       ttl_s=oauth.FLOW_TTL_S, next_url=wanted)
            # The state also goes into a cookie, and that is the half that
            # actually ties the callback to a browser. Held only on the server
            # it proves the flow was started by *somebody* — so an attacker can
            # start one, sign in as themselves, and send the victim the
            # resulting callback URL, which signs the victim into the
            # attacker's account. Requiring the cookie means only the browser
            # that began the flow can finish it.
            self._redirect_with_cookies(
                oauth.authorize_url(client_id=ctx.cfg.google_client_id,
                                    redirect_uri=self._redirect_uri(),
                                    state=state, verifier=verifier),
                [sessions.cookie_header(
                    sessions.sign(state, ctx.cfg.cookie_secret),
                    ttl_s=oauth.FLOW_TTL_S, secure=ctx.cfg.cookie_secure,
                    name=sessions.FLOW_COOKIE_NAME)])

        def _sign_in_callback(self) -> None:
            if not ctx.cfg.google_ready:
                self._json(503, {"error": "sign-in is not configured"})
                return
            if not self._redirect_uri():
                self._not_a_sign_in_host()
                return
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            state = query.get("state", [""])[0]
            # The cookie first: this is the check that makes `state` mean
            # anything. Without it a callback URL works in any browser.
            raw_flow = sessions.read_cookie(self.headers.get("Cookie"),
                                            sessions.FLOW_COOKIE_NAME)
            try:
                from_browser = (sessions.unsign(raw_flow, ctx.cfg.cookie_secret)
                                if raw_flow else "")
            except sessions.SessionError:
                from_browser = ""
            if (not state or not from_browser
                    or not sessions.matches(state, from_browser)):
                self._sign_in_failed("that sign-in did not start in this "
                                     "browser; please start again")
                return
            # Taken exactly once. A callback with no matching flow is either a
            # replay or somebody else's link, and neither may sign anybody in.
            flow = ctx.store.take_oauth_flow(state, now=time.time())
            if flow is None:
                self._sign_in_failed("that sign-in link has expired; start again")
                return
            if query.get("error"):
                # The person pressed cancel on Google's consent screen.
                return_page = route_target(flow["next_url"])
                cancel_home = (CONSOLE_PATH if not self._product_site() else "/")
                cancel_home += "?signin=cancelled"
                cancelled = (localized_url(cancel_home, return_page[1],
                                            public_origin=ctx.cfg.public_url)
                             if return_page is not None and return_page[2]
                             else cancel_home)
                self._redirect_with_cookies(cancelled,
                                            [self._clear_flow_cookie()])
                return
            try:
                token = oauth.exchange_code(
                    code=query.get("code", [""])[0], verifier=flow["verifier"],
                    client_id=ctx.cfg.google_client_id,
                    client_secret=ctx.cfg.google_client_secret,
                    redirect_uri=self._redirect_uri())
                who = oauth.fetch_identity(token)
            except oauth.OAuthError as exc:
                # Logged in full, shown as a sentence. The reasons name our
                # configuration, which is not the visitor's business.
                log.warning("google sign-in failed: %s", exc)
                self._sign_in_failed("Google could not confirm that sign-in. "
                                     "Please try again.", status=502)
                return
            account = ctx.store.upsert_account_from_google(
                who["sub"], who["email"], now=time.time())
            session_id = ctx.store.create_session(
                account["id"], now=time.time(), ttl_s=ctx.cfg.session_ttl_s,
                site=self._site())
            self._redirect_with_cookies(
                flow["next_url"] or "/",
                [sessions.cookie_header(
                    sessions.sign(session_id, ctx.cfg.cookie_secret),
                    ttl_s=ctx.cfg.session_ttl_s, secure=ctx.cfg.cookie_secure),
                 self._clear_flow_cookie()])

        def _not_a_sign_in_host(self) -> None:
            """Refused, and pointed at where signing in does work."""
            where = [u.rsplit("/auth/", 1)[0] for u in (ctx.cfg.redirect_uri,
                                                        ctx.cfg.admin_redirect_uri) if u]
            self._json(404, {"error": "sign in at " + " or ".join(where)})

        def _sign_out(self) -> None:
            """End this browser's session: only when the request proves it
            came from our own page.

            SameSite keeps the cookie off a cross-site POST, but not the
            response's Set-Cookie, so another site's form could still clear it
            — signing people out from anywhere. So a live session is ended
            only with its own form token, and a cookie is cleared only when
            one was actually sent with the request.
            """
            home = "/account" if self._product_site() else CONSOLE_PATH
            if sessions.read_cookie(self.headers.get("Cookie")) is None:
                self._redirect(home)
                return
            account, session_id = self._signed_in()
            if account is not None:
                form = self._form()
                if form is None:
                    return
                if not self._csrf_ok(form, session_id):
                    self._json(403, {"error": "bad or missing csrf token"})
                    return
                ctx.store.end_session(session_id)
                ctx.openrouter_reveals.clear_session(session_id)
            # A cookie that no longer names a session is cleared as it is.
            self._redirect_with_cookies(
                home, [sessions.clearing_header(secure=ctx.cfg.cookie_secure)])

        def _account_action(self, path: str) -> None:
            """A form on the user site. Signed in, with this session's token."""
            account, session_id = self._signed_in()
            if account is None:
                # Their session ended while the page sat open. Back to the
                # page, which offers sign-in, rather than an error.
                self._redirect("/account")
                return
            form = self._form(strict=path in (home_macs.ACTIONS | gemini_setup.ACTIONS) or path in {
                "/account/openrouter/create", "/account/openrouter/revoke",
                "/account/purchase", "/account/renew", "/account/topup",
                "/account/subscribe", "/account/subscriptions", "/account/subscriptions/portal",
                "/account/subscriptions/cancel", "/account/subscriptions/resume",
                "/account/subscriptions/cancel-checkout"})
            if form is None:
                return
            if not self._csrf_ok(form, session_id):
                self._json(403, {"error": "bad or missing csrf token"})
                return
            if path in home_macs.ACTIONS:
                home_mac_routes.account_action(self, ctx, account, session_id, path, form)
                return
            if path in gemini_setup.ACTIONS:
                if ctx.cfg.broker_only or not ctx.gateway.enabled:
                    self._json(404, {"error": "not found"})
                    return
                try:
                    outcome = gemini_setup.act(ctx.store, ctx.cfg, account, session_id,
                        path.rsplit("/", 1)[1], form, time.time())
                except PermissionError:
                    self._json(404, {"error": "not found"})
                    return
                if outcome.location:
                    self._redirect(outcome.location)
                else:
                    self._send(outcome.status, outcome.body.encode("utf-8"), GEMINI_HEADERS)
                return
            if path in {"/account/openrouter/create", "/account/openrouter/revoke"}:
                service = ctx.gateway.openrouter
                if not self._payment_site() or not service.models:
                    self._json(404, {"error": "OpenRouter unavailable"})
                    return
                revoke = path.endswith("/revoke")
                raw_request_id = form.get("request_id", "")
                if not revoke and not openrouter_account.REQUEST_ID_RE.fullmatch(raw_request_id):
                    self._json(400, {"error": "missing or invalid request id"})
                    return
                if (revoke and raw_request_id
                        and not openrouter_account.REQUEST_ID_RE.fullmatch(raw_request_id)):
                    self._json(400, {"error": "invalid request id"})
                    return
                scoped_request_id = (
                    f"{sessions.hash_session_id(session_id)}:"
                    f"{'revoke' if revoke else 'create'}:{raw_request_id}"
                    if raw_request_id
                    else None
                )
                issued = ctx.store.openrouter_key(
                    account["id"], revoke=revoke, request_id=scoped_request_id
                )
                if revoke:
                    has_key, _ = openrouter_account._account_state(ctx.store, account["id"])
                    if not has_key:
                        ctx.openrouter_reveals.clear_account(account["id"])
                elif issued is not None:
                    ctx.openrouter_reveals.clear_account(account["id"])
                    ctx.openrouter_reveals.put(session_id, account["id"], issued)
                self._redirect(
                    openrouter.PAGE,
                    headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
                )
                return
            elif path == "/account/topup":
                outcome = stripe_routes.start(ctx.billing, ctx.cfg, account, form, time.time())
            elif path == "/account/subscribe":
                outcome = subscription_routes.start(ctx.recurring, ctx.store, ctx.cfg,
                                                    account, form, time.time())
            elif path == "/account/subscriptions/portal":
                outcome = subscription_routes.portal(ctx.recurring, ctx.cfg, account, form)
            elif path == "/account/subscriptions/cancel":
                outcome = subscription_routes.cancel(
                    ctx.recurring, ctx.cfg, account, form, now=time.time())
            elif path in {"/account/subscriptions/resume",
                          "/account/subscriptions/cancel-checkout"}:
                outcome = subscription_routes.checkout_action(ctx.recurring, ctx.cfg, account,
                    form, now=time.time(), resume=path.endswith("/resume"))
            else:
                outcome = usersite.act(ctx.store, ctx.cfg, account, path, form, time.time(),
                                       session_id)
            if outcome.location:
                location = outcome.location
                if (form.get("usage_page") == "1"
                        and re.fullmatch(r"/account/slots/[A-Za-z0-9_.:-]+/quota", path)
                        and location.startswith("/account?")):
                    location = "/account/usage" + location[len("/account"):]
                if (self.headers.get("X-Fleet-Partial") == "1"
                        and partial_account_action(path)):
                    self._json(200, {"location": self._page_location(location)})
                else:
                    self._redirect(location)
            else:
                self._send(outcome.status, outcome.body.encode("utf-8"),
                           {**HTML_HEADERS, "Cache-Control": "no-store"})

        def _clear_flow_cookie(self) -> str:
            """The half-finished sign-in is over, however it ended."""
            return sessions.clearing_header(secure=ctx.cfg.cookie_secure,
                                            name=sessions.FLOW_COOKIE_NAME)

        def _sign_in_failed(self, message: str, status: int = 400) -> None:
            """Refuse, and take the flow cookie with it so the next attempt
            starts clean rather than against a state that is already spent."""
            body = json.dumps({"error": message}).encode("utf-8")
            headers = dict(JSON_HEADERS)
            headers["Set-Cookie"] = self._clear_flow_cookie()
            self._send(status, body, headers)

        def _redirect_with_cookies(self, location: str,
                                   cookies: list[str]) -> None:
            self.send_response(303)
            self.send_header("Location", self._page_location(location))
            for cookie in cookies:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _read_body(self) -> Optional[bytes]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None or not raw_len.isdigit():
                self._json(411, {"error": "content-length required"})
                return None
            length = int(raw_len)
            if length > ctx.cfg.max_body_bytes:
                self._json(413, {"error": "body too large"})
                return None
            return self.rfile.read(length)

        # -- routes --------------------------------------------------------

        def _stripe_webhook(self) -> None:
            self.close_connection = True
            if not stripe_routes.enabled(ctx.billing, ctx.cfg):
                self._json(503, {"error": "online top-ups are unavailable"})
                return
            try:
                size, signature = stripe_routes.webhook_frame(self.headers)
            except stripe_routes.WebhookRequestError as exc:
                self._json(exc.status, {"error": "invalid payment notification framing"})
                return

            def expire_body():
                with contextlib.suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)

            timer = threading.Timer(10, expire_body)
            timer.daemon = True
            self.connection.settimeout(10)
            timer.start()
            try:
                body = stripe_routes.read_webhook_body(self.rfile, size)
            except stripe_routes.WebhookRequestError as exc:
                self._json(exc.status, {"error": "invalid payment notification body"})
                return
            finally:
                timer.cancel()
            status_code, answer = stripe_routes.webhook(ctx.billing, ctx.cfg, body, signature,
                                                        time.time())
            self._json(status_code, answer)

        def _stripe_subscription_webhook(self) -> None:
            self.close_connection = True
            if not subscription_routes.managing(ctx.recurring, ctx.cfg):
                self._json(503, {"error": "subscription processing is unavailable"})
                return
            try:
                size, signature = stripe_routes.webhook_frame(self.headers)
            except stripe_routes.WebhookRequestError as exc:
                self._json(exc.status, {"error": "invalid payment notification framing"})
                return

            def expire_body():
                with contextlib.suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)

            timer = threading.Timer(10, expire_body)
            timer.daemon = True
            self.connection.settimeout(10)
            timer.start()
            try:
                body = stripe_routes.read_webhook_body(self.rfile, size)
            except stripe_routes.WebhookRequestError as exc:
                self._json(exc.status, {"error": "invalid payment notification body"})
                return
            finally:
                timer.cancel()
            status_code, answer = subscription_routes.webhook(
                ctx.recurring, ctx.cfg, body, signature, now=time.time())
            self._json(status_code, answer)

        def _paired_gateway_device(self):
            if not ctx.gateway.enabled:
                self._json(503, {"error": "gateway is not configured"})
                return None
            values = self.headers.get_all("Authorization", [])
            token = (_prefixed_bearer(values[0], cli_access.DEVICE_PREFIX)
                     if len(values) == 1 else None)
            device = ctx.store.resolve_cli_device(token or "", now=time.time(), touch=False)
            if device and device.get("workspace_only"):
                device = None
            if device is None:
                self._json(401, {"error": "device is not authorized"})
            return device

        def _gateway_options(self) -> None:
            device = self._paired_gateway_device()
            if device is None:
                return
            slots = ctx.store.list_slots(held_by=device["account_id"])
            slots = [slot for slot in slots
                     if wallet_access.allowed(ctx.store, slot, now=time.time())]
            native = gateway_ui.ready_provider_slots(ctx.store, ctx.cfg, device["account_id"],
                                                     slots, now=time.time())
            self._json(200, {"available": True, "base_url": self._public_url(),
                            "providers": (list(gateway_providers.PROVIDERS)
                                          if native else ["anthropic"]),
                            "modes": ["sticky", "priority"], "slots": [
                {"id": s["id"], "name": s.get("name") or s["id"], "state": s["state"],
                 "providers": ["anthropic", "devin"] if s["id"] in native else ["anthropic"]}
                for s in slots if (s["kind"] == slotstates.MACHINE_SLOT
                                  or s.get("inference_enabled") is True)
                and s["state"] in (slotstates.CLAIMING, slotstates.CLAIMED, slotstates.ACTIVE)]})

        def _gateway_enroll(self, *, revoke: bool = False) -> None:
            device = self._paired_gateway_device()
            if device is None:
                return
            self.close_connection = True
            names = [name.lower() for name in self.headers]
            lengths = self.headers.get_all("Content-Length", [])
            if (len(names) != len(set(names)) or len(lengths) != 1
                    or not lengths[0].isascii() or not lengths[0].isdigit()
                    or len(lengths[0]) > 10 or str(int(lengths[0])) != lengths[0]
                    or any(self.headers.get_all(name) for name in
                           ("Transfer-Encoding", "Content-Encoding", "Expect",
                            "Origin", "x-api-key"))
                    or any(not gateway.wire._header_value(item) for item in self.headers.values())):
                self._json(400, {"error": "invalid endpoint request framing"})
                return
            size = int(lengths[0])
            if not 0 < size <= ctx.cfg.max_body_bytes:
                self._json(413, {"error": "endpoint request is too large"})
                return
            def expire_body():
                with contextlib.suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)
            timer = threading.Timer(10, expire_body)
            timer.daemon = True
            self.connection.settimeout(10)
            timer.start()
            try:
                body = gateway.wire.read_exact(self.rfile, size)
                gateway.check_json_complexity(body)
                value = gateway.wire._json(body)
                if not isinstance(value, dict):
                    raise ValueError("object required")
                if revoke:
                    changed = ctx.store.revoke_gateway_key(
                        value.get("key_id", ""), device["account_id"], now=time.time())
                    self._json(200, {"revoked": bool(changed)})
                    return
                runtime = gateway_providers.runtime_expectations(ctx.cfg)
                selected = value.get("slot_ids", [device["slot_id"]])
                if (not isinstance(selected, list) or not 1 <= len(selected) <= 100
                        or any(not isinstance(identifier, str) for identifier in selected)):
                    raise ValueError("invalid selected slots")
                owned = {slot["id"] for slot in ctx.store.list_slots(
                    held_by=device["account_id"])}
                if any(identifier not in owned for identifier in selected):
                    raise ValueError("selected slot is not held by this account")
                reasons = [wallet_access.target_pause_reason(ctx.store, device["account_id"],
                    {"slot_id": identifier}, now=time.time()) for identifier in selected]
                if any(reasons):
                    self._json(403, {"error": next(reason for reason in reasons if reason)})
                    return
                key = ctx.store.create_gateway_key(
                    device["account_id"], value.get("name", "Claude Code"),
                    selected,
                    value.get("mode", "sticky"), now=time.time(),
                    provider=value.get("provider", "anthropic"),
                    pairing_device_id=device["device_id"],
                    allow_devin=bool(ctx.cfg.gateway_ready
                        and ctx.cfg.gateway_devin_enabled is True and runtime is not None),
                    provider_runtime=runtime)
            except (ValueError, TypeError, UnicodeError, RecursionError, StoreError):
                self._json(400, {"error": "select your own slots and a valid routing mode"})
                return
            except (OSError, EOFError):
                self._json(408, {"error": "endpoint request body did not arrive"})
                return
            finally:
                timer.cancel()
            secret = key.pop("key_token")
            safe = {name: key[name] for name in
                    ("id", "name", "slot_ids", "mode", "generation", "provider")}
            self._json(201, {"secret": secret, "key": safe, "base_url": self._public_url()},
                       {"Referrer-Policy": "no-referrer"})

        def _gateway_status(self) -> None:
            if not ctx.gateway.enabled:
                self._json(503, {"error": "gateway is not configured"})
                return
            key = gateway.authenticate(self.headers, ctx.store, now=time.time(), touch=False)
            if key is None:
                self._json(401, {"error": "endpoint is not authorized"})
                return
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            pins = query.get("slot", [])
            if len(pins) > 1 or (pins and pins[0] not in key["slot_ids"]):
                self._json(403, {"error": "slot is not selected for this endpoint"})
                return
            result = ctx.gateway.status(key, pins[0] if pins else "")
            # Internal targets contain provider identity; only these fields are public.
            safe = {name: result[name] for name in ("ready", "mode", "base_url",
                                                   "billing_paused", "detail") if name in result}
            safe["base_url"] = self._public_url()
            safe["slots"] = [{name: row[name] for name in ("id", "name", "state", "ready")
                              if name in row} for row in result.get("slots", [])
                             if isinstance(row, dict)]
            safe["key"] = {name: result.get("key", {}).get(name) for name in
                           ("id", "name", "slot_ids", "mode", "generation")}
            safe["key"]["provider"] = key["provider"]
            safe["provider"] = key["provider"]
            safe["bridge_contract"] = (gateway_providers.NATIVE_AGENT_CONTRACT
                if key["provider"] == "devin" else gateway_providers.BRIDGE_CONTRACT)
            if "api_models" in result:
                safe["api_models"] = result["api_models"]
            self._json(200, safe)

        def _cli_register(self) -> None:
            header = self.headers.get("Authorization")
            token = (_prefixed_bearer(header, cli_access.PAIR_PREFIX)
                     or _prefixed_bearer(header, cli_access.GEMINI_ENROLL_PREFIX))
            if token is None:
                self._json(401, {"error": "invalid pairing code"})
                return
            public = urllib.parse.urlsplit(self._public_url())
            if public.scheme not in ("http", "https") or not public.netloc:
                self._json(503, {"error": "CLI access is not configured on this server"})
                return
            body = self._read_body()
            if body is None:
                return
            try:
                supplied = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "body must be UTF-8 JSON"})
                return
            if not isinstance(supplied, dict):
                self._json(400, {"error": "body must be a JSON object"})
                return
            payment_failure = []

            def admit(row):
                reason = wallet_access.target_pause_reason(ctx.store, row["account_id"],
                                                          row, now=time.time())
                if reason:
                    payment_failure.append(reason)
                return not reason

            try:
                device = ctx.store.register_cli_device(
                    token, str(supplied.get("public_key") or ""),
                    str(supplied.get("device_name") or ""), now=time.time(),
                    workspace_pairing=supplied.get("purpose") == "antigravity-workspace",
                    admit=admit)
            except StoreError as exc:
                self._json(403 if payment_failure else 400,
                           {"error": payment_failure[0] if payment_failure else str(exc)})
                return
            ws_scheme = "wss" if public.scheme == "https" else "ws"
            self._json(201, {
                "version": 1,
                "device_id": device["device_id"],
                "device_token": device["device_token"],
                **({"workspace_only": True} if device.get("workspace_only") else {}),
                "endpoint": f"{ws_scheme}://{public.netloc}/api/cli/connect",
                "slot_id": device["slot_id"],
                "slot_name": device["name"] or device["slot_id"],
                "user": device["unix_user"],
                "host_key": device["ssh_host_key"],
                "gateway_available": ctx.gateway.enabled,
                "gateway_base_url": self._public_url() if ctx.gateway.enabled else "",
            })

        def _cli_connect(self) -> None:
            """Upgrade to WebSocket, then relay one end-to-end SSH stream."""
            if not self._product_site():
                self._json(404, {"error": "not found"})
                return
            token = _prefixed_bearer(self.headers.get("Authorization"),
                                     cli_access.DEVICE_PREFIX)
            device = ctx.store.resolve_cli_device(token or "", now=time.time())
            if device is not None:
                reason = wallet_access.target_pause_reason(ctx.store, device["account_id"],
                                                          device, now=time.time())
                if reason:
                    self._json(403, {"error": reason})
                    return
            if device is None:
                self._json(401, {"error": "device is not authorized"})
                return
            if (self.headers.get("Upgrade", "").lower() != "websocket"
                    or "upgrade" not in self.headers.get("Connection", "").lower()
                    or self.headers.get("Sec-WebSocket-Version") != "13"):
                self._json(426, {"error": "WebSocket upgrade required"},
                           {"Upgrade": "websocket", "Sec-WebSocket-Version": "13"})
                return
            accept = cli_access.websocket_accept(self.headers.get("Sec-WebSocket-Key", ""))
            if accept is None:
                self._json(400, {"error": "invalid WebSocket key"})
                return
            try:
                registration = home_mac_transport.registration(device["access_host"])
                if registration:
                    upstream = home_mac_transport.open_stream(ctx.cfg.db_path, registration)
                else:
                    upstream = socket.create_connection(
                        (device["access_host"], int(device["access_port"])), timeout=10)
                upstream.settimeout(None)
            except OSError:
                log.warning("CLI broker could not reach node %s", device["node_id"])
                self._json(502, {"error": "slot is temporarily unreachable"})
                return
            try:
                # A direct broker must emit an HTTP/1.1 switching response;
                # the public reverse proxy must not be required to repair it.
                # Scope this to this upgrade only: ordinary REST responses
                # retain their existing HTTP/1.0 connection-close behavior.
                protocol = self.protocol_version
                try:
                    self.protocol_version = "HTTP/1.1"
                    self.send_response(101)
                    self.send_header("Upgrade", "websocket")
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Sec-WebSocket-Accept", accept)
                    self.end_headers()
                    self.wfile.flush()
                finally:
                    self.protocol_version = protocol
                self.close_connection = True
                self.connection.settimeout(None)
                cli_access.relay_websocket(
                    self.connection, upstream,
                    lambda: ctx.store.cli_device_is_active(device["device_id"]))
            finally:
                upstream.close()

        def _cli_revoke(self) -> None:
            token = _prefixed_bearer(self.headers.get("Authorization"),
                                     cli_access.DEVICE_PREFIX)
            if token is None or not ctx.store.revoke_cli_token(token):
                self._json(401, {"error": "device is not authorized"})
                return
            self._json(200, {"ok": True})

        def do_GET(self) -> None:  # noqa: N802
            path = self._page_route("GET")
            if (path is None or self._legacy_site_redirect()
                    or self._legacy_language_redirect()):
                return
            if path.startswith(home_macs.API + "stream/"):
                home_mac_routes.stream(self, ctx, path.rsplit("/", 1)[1])
                return
            if (path in home_mac_routes.PAGES or path in home_mac_routes.DOWNLOADS
                    or path == home_macs.STATUS):
                home_mac_routes.get(self, ctx, path)
                return
            if path == gemini_setup.PATH:
                if not self._product_site() or ctx.cfg.broker_only or not ctx.gateway.enabled:
                    self._json(404, {"error": "not found"})
                    return
                account, session_id = self._signed_in()
                if account is None:
                    self._redirect("/account")
                    return
                try:
                    outcome = gemini_setup.page(ctx.store, ctx.cfg, account, session_id)
                except PermissionError:
                    self._json(404, {"error": "not found"})
                    return
                self._send(outcome.status, outcome.body.encode("utf-8"), GEMINI_HEADERS)
                return
            if path == "/trial/v1/status":
                if (ctx.trial is None or ctx.cfg.broker_only or not self._product_site()
                        or self.path != path):
                    self._json(404, {"error": "not found"})
                    return
                trial_routes.status(ctx.trial, self)
                return
            if path == "/openrouter/v1/models":
                service = ctx.gateway.openrouter
                if not self._payment_site() or not service.models:
                    self._json(404, {"error": "OpenRouter unavailable"})
                    return
                owner = ctx.store.openrouter_principal(openrouter.credential(self.headers))
                if not owner:
                    self._json(401, {"error": "A Fleet OpenRouter key is required."})
                else:
                    try:
                        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                                      max_num_fields=4)
                        result = service.catalog(owner, discover=query.get("discover") == ["1"],
                                                 selected=query.get("model", [""])[0],
                                                 images=query.get("images") == ["1"])
                    except openrouter.DiscoveryError as exc:
                        self._json(exc.status, {"error": str(exc)})
                        return
                    except ValueError:
                        self._json(400, {"error": "Invalid model catalog query."})
                        return
                    self._json(200, result, {"Cache-Control": "no-store"})
                return
            if path == "/v1/models":
                if not self._product_site() or ctx.cfg.broker_only or not ctx.gateway.enabled:
                    self._json(404, {"error": "model catalog unavailable"})
                    return
                key = gateway.authenticate(self.headers, ctx.store, now=time.time(), touch=False)
                if key is None:
                    self._json(401, {"error": "endpoint is not authorized"})
                    return
                pins = self.headers.get_all("X-CCFleet-Slot", [])
                if len(pins) > 1 or (pins and pins[0] not in key["slot_ids"]):
                    self._json(403, {"error": "slot is not selected for this endpoint"})
                    return
                rows = ctx.gateway.api_models(key, pins[0] if pins else "")
                if any(not pins or target["slot_id"] == pins[0]
                       for target in ctx.gateway._new_targets(key)):
                    rows.insert(0, {"type": "model", "id": "claude-opus-5-5",
                                    "display_name": "Devin" if key["provider"] == "devin"
                                    else "Claude Opus"})
                self._json(200, {"data": rows, "has_more": False,
                                 "first_id": rows[0]["id"] if rows else None,
                                 "last_id": rows[-1]["id"] if rows else None},
                           {"Cache-Control": "no-store"})
                return
            inventory = re.fullmatch(r"/api/cli/inventory(?:/([1-9][0-9]{0,2}))?", path)
            if inventory:
                if not self._product_site() or ctx.cfg.broker_only or self.path != path:
                    self._json(404, {"error": "not found"})
                    return
                values = self.headers.get_all("Authorization", [])
                token = (_prefixed_bearer(values[0], cli_access.DEVICE_PREFIX)
                         if len(values) == 1 else None)
                result = slot_inventory.page(ctx.store, ctx.cfg, token or "", time.time(),
                                             int(inventory[1] or 0))
                if result is None:
                    self._json(401, {"error": "device is not authorized"})
                else:
                    self._json(200, result, {"Cache-Control": "private, no-store"})
                return
            if path in ("/api/cli/gateway/options", "/api/gateway/status"):
                if not self._product_site() or ctx.cfg.broker_only:
                    self._json(404, {"error": "not found"})
                elif path == "/api/cli/gateway/options":
                    self._gateway_options()
                else:
                    self._gateway_status()
                return
            if ctx.cfg.broker_only and path not in {
                    "/healthz", "/api/cli/connect", "/api/cli/status"}:
                self._json(404, {"error": "not found"})
                return
            if reference_docs.library_route(path):
                if not self._product_site():
                    self._json(404, {"error": "not found"})
                elif path in ("/docs/library", "/docs/library/"):
                    self._redirect(reference_docs.INDEX_PATH)
                else:
                    name = reference_docs.relative_path(path)
                    document = reference_docs.load_document(name) if name is not None else None
                    if document is None:
                        self._json(404, {"error": "not found"})
                    else:
                        self._send(200, document, HTML_HEADERS)
                return
            if path == "/api/cli/status":
                if not self._product_site():
                    self._json(404, {"error": "not found"})
                    return
                token = _prefixed_bearer(self.headers.get("Authorization"),
                                         cli_access.DEVICE_PREFIX)
                device = ctx.store.resolve_cli_device(token or "", now=time.time(), touch=False)
                if device is None:
                    self._json(401, {"error": "device is not authorized"})
                    return
                reason = wallet_access.target_pause_reason(ctx.store, device["account_id"],
                                                          device, now=time.time())
                if reason:
                    self._json(403, {"error": reason})
                    return
                answer = client_status.device_status(ctx.store, ctx.cfg, device, time.time())
                answer.update({"gateway_available": ctx.gateway.enabled,
                               "gateway_base_url": (self._public_url()
                                                    if ctx.gateway.enabled else "")})
                # Recheck after building the response: release/revocation can
                # occur while the status snapshot is being assembled.
                if not ctx.store.cli_device_is_active(device["device_id"]):
                    self._json(401, {"error": "device is not authorized"})
                    return
                self._json(200, answer)
                return
            if path == "/api/cli/connect":
                self._cli_connect()
                return
            admin_only = (path in ("/api/nodes", "/api/alerts", "/auth/basic", "/admin/usage")
                          or path.rstrip("/") == CONSOLE_PATH)
            if path == "/healthz":
                self._json(200, {"ok": True})
            elif (admin_only and not self._admin_site()) or (
                    (path in ("/slots", "/account", "/account/usage", "/account/available",
                              "/account/purchase",
                              "/account/renew", "/account/topup", "/privacy", "/status")
                     or customer_docs.page_for(path))
                    and not self._product_site()):
                # Each site answers only for its own audience: the product
                # never shows a console, the console never plays product.
                self._json(404, {"error": "not found"})
            elif path == "/auth/basic":
                # The admin token, asked for deliberately: the break-glass way
                # in beside Google, from the link on the console's door.
                if identify(self.headers.get("Authorization"), ctx.cfg, ctx.store):
                    self._redirect(CONSOLE_PATH)
                else:
                    self._json(401, {"error": "unauthorized"},
                               {"WWW-Authenticate": 'Basic realm="ccfleet", charset="UTF-8"'})
            elif path == "/slots":
                self._send(200, usersite.slots_page(
                    ctx.store, ctx.cfg, time.time(), self._slot_query(),
                    viewer=self._viewer()).encode("utf-8"), HTML_HEADERS)
            elif path == "/account":
                account, session_id = self._signed_in()
                try:
                    query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query,
                                                   max_num_fields=16)
                except ValueError:
                    self._json(400, {"error": "too many query fields"})
                    return
                note = query.get("note", [""])[0]
                if query.get("checkout") in (["returned"], ["cancelled"]):
                    note = "checkout-returned"
                self._send(200, usersite.page(ctx.store, ctx.cfg, account, session_id,
                    time.time(), note, topup_ready=stripe_routes.enabled(
                        ctx.billing, ctx.cfg)).encode("utf-8"),
                           HTML_HEADERS)
            elif path == "/account/usage":
                account, session_id = self._signed_in()
                try:
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                                   max_num_fields=16)
                except ValueError:
                    self._json(400, {"error": "too many query fields"})
                    return
                note = query.get("note", [""])[0]
                self._send(200, usersite.usage_page(
                    ctx.store, ctx.cfg, account, session_id, time.time(), note).encode("utf-8"),
                           HTML_HEADERS)
            elif path in {"/account/openrouter/create", "/account/openrouter/revoke"}:
                if not self._payment_site() or not ctx.gateway.openrouter.models:
                    self._json(404, {"error": "not found"})
                    return
                self._redirect(
                    openrouter.PAGE,
                    headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
                )
            elif path == openrouter.PAGE:
                if not self._payment_site():
                    self._json(404, {"error": "not found"})
                    return
                account, session_id = self._signed_in()
                issued = (
                    ctx.openrouter_reveals.pop(session_id, account["id"])
                    if account is not None and session_id
                    else None
                )
                outcome = openrouter_account.page(
                    ctx.gateway.openrouter, ctx.cfg, account, session_id, issued=issued)
                self._send(outcome.status, outcome.body.encode(), {**HTML_HEADERS,
                           "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
            elif path == trial_routes.PAGE:
                if not self._product_site() or ctx.cfg.broker_only or ctx.trial is None:
                    self._json(404, {"error": "not found"})
                    return
                account, session_id = self._signed_in()
                status_code, body = trial_routes.page(ctx.trial, ctx.cfg, account, session_id)
                self._send(status_code, body.encode(), TRIAL_HEADERS)
            elif path == "/account/available":
                account, session_id = self._signed_in()
                self._send(200, usersite.available_page(
                    ctx.store, ctx.cfg, account, session_id, time.time(),
                    self._slot_query()).encode("utf-8"),
                    HTML_HEADERS)
            elif path == "/account/topup":
                if not self._payment_site():
                    self._json(404, {"error": "not found"})
                    return
                account, session_id = self._signed_in()
                outcome = wallet_routes.topup_page(ctx.store, ctx.cfg, account, session_id,
                    topup_ready=stripe_routes.enabled(ctx.billing, ctx.cfg))
                self._send(outcome.status, outcome.body.encode("utf-8"), HTML_HEADERS)
            elif path in ("/account/subscribe", "/account/subscriptions"):
                if not self._payment_site():
                    self._json(404, {"error": "not found"})
                    return
                account, session_id = self._signed_in()
                try:
                    pairs = urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query,
                                                   keep_blank_values=True, max_num_fields=16)
                    if len({key for key, _ in pairs}) != len(pairs):
                        raise ValueError()
                except ValueError:
                    self._json(400, {"error": "invalid subscription query"})
                    return
                outcome = subscription_routes.page(ctx.recurring, ctx.store, ctx.cfg, account,
                    session_id, time.time(), path, dict(pairs))
                self._send(outcome.status, outcome.body.encode("utf-8"), HTML_HEADERS)
            elif path in ("/account/purchase", "/account/renew"):
                account, session_id = self._signed_in()
                try:
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,
                                                   max_num_fields=16)
                except ValueError:
                    self._json(400, {"error": "too many query fields"})
                    return
                outcome = wallet_routes.page(ctx.store, ctx.cfg, account, session_id,
                    time.time(), path.rsplit("/", 1)[1],
                    {name: values[0] for name, values in query.items()})
                self._send(outcome.status, outcome.body.encode("utf-8"), HTML_HEADERS)
            elif path == "/privacy":
                # Public: Google links here from its sign-in screen.
                self._send(200, usersite.privacy_page(ctx.cfg, self._viewer()).encode("utf-8"),
                           HTML_HEADERS)
            elif path == "/status":
                # Public: whether the site and the machines are up, never who is on them.
                now = time.time()
                machine_report = (ctx.machine_health.snapshot(now)
                                  if ctx.machine_health is not None else None)
                self._send(200, statuspage.page(ctx.store, ctx.cfg, self._viewer(),
                                                now, machine_report=machine_report).encode("utf-8"),
                           HTML_HEADERS)
            elif customer_docs.page_for(path):
                # Public, for people deciding whether to buy a slot and then using one.
                self._docs_page(customer_docs.page_for(path))
            elif path == "/auth/google/start":
                self._sign_in_start()
            elif path == "/auth/google/callback":
                self._sign_in_callback()
            elif path == "/":
                # The bare address is the product's front page, the same page
                # for everybody: what ccfleet is, with a way on that suits
                # whoever is looking. Only the console's side of two sites (its
                # own hostname, or loopback for the operator's tunnel) keeps it
                # for the console, since the console is all that side serves.
                if not self._product_site():
                    self._redirect(CONSOLE_PATH)
                    return
                self._docs_page(customer_docs.overview)
            elif path.rstrip("/") == CONSOLE_PATH or path == "/admin/usage":
                who = (identify(self.headers.get("Authorization"), ctx.cfg, ctx.store)
                       or self._operator_session())
                if who is None:
                    self._console_door()
                elif path == "/admin/usage":
                    now = time.time()
                    measured = ""
                    if who.is_admin:
                        measured = usersite.admin_usage_panel(
                            usage.admin_summary(ctx.store, ctx.cfg, now, who))
                    self._send(200, render_usage_dashboard(
                        self._rows(who), now, ctx.cfg, csrf_token(ctx.cfg), who,
                        corner=self._console_corner(), measured=measured,
                        measured_css=usersite.admin_usage_css() if measured else ""
                    ).encode("utf-8"), HTML_HEADERS)
                else:
                    self._send(200, self._dashboard(who).encode("utf-8"), HTML_HEADERS)
            elif path == "/api/nodes":
                who = self._identity()
                if who is not None:
                    self._json(200, {"nodes": self._rows(who)})
            elif path == "/api/alerts":
                who = self._identity()
                if who is not None:
                    self._json(200, {"alerts": self._scope_alerts(ctx.store.open_alerts(), who),
                                     "recent": self._scope_alerts(ctx.store.recent_alerts(), who)})
            else:
                self._json(404, {"error": "not found"})

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def _form(self, *, strict: bool = False) -> Optional[dict[str, str]]:
            if strict:
                lengths = self.headers.get_all("Content-Length", [])
                if (len(lengths) != 1 or not lengths[0].isascii()
                        or not lengths[0].isdigit() or len(lengths[0]) > 10
                        or str(int(lengths[0])) != lengths[0]
                        or any(self.headers.get_all(name) for name in
                               ("Transfer-Encoding", "Content-Encoding", "Expect"))
                        or len(self.headers.get_all("Content-Type", [])) != 1
                        or self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                        != "application/x-www-form-urlencoded"):
                    self.close_connection = True
                    self._json(400, {"error": "invalid credit request framing"})
                    return None
            body = self._read_body()
            if body is None:
                return None
            try:
                parsed = urllib.parse.parse_qs(
                    body.decode("utf-8", "strict" if strict else "replace"),
                    errors="strict" if strict else "replace",
                    keep_blank_values=True, max_num_fields=16 if strict else None)
                if strict and (len(body) != int(self.headers["Content-Length"])
                               or any(len(value) != 1 for value in parsed.values())):
                    raise ValueError("duplicate credit field")
            except (UnicodeError, ValueError):
                self._json(400, {"error": "invalid credit request fields"})
                return None
            return {k: v[0] for k, v in parsed.items()}

        # Which part of the page an action belongs to. A POST redirects to the
        # fleet page, and without a fragment that means the top of it — so every
        # press of a button two screens down sent you back up to scroll to it
        # again, mid-task, with a code in your clipboard.
        ACTION_ANCHORS = {
            "token-start": "device-tokens",
            "token-show": "device-tokens",
            "token-done": "device-tokens",
            "login-start": "sign-in",
            "login-code": "sign-in",
            "login-cancel": "sign-in",
            # The manage card is the furthest down of all of them, and these
            # are the buttons most likely to be pressed several times in a row.
            "enable": "manage",
            "disable": "manage",
            "rc-on": "manage",
            "rc-off": "manage",
            "pin": "manage",
            "remove": "manage",
        }

        def _redirect(self, location: str,
                      *, headers: Optional[dict[str, str]] = None) -> None:
            self.send_response(303)
            self.send_header("Location", self._page_location(location))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            path = self._page_route("POST")
            if path is None:
                return
            if path in home_mac_routes.DEVICE_ACTIONS:
                home_mac_routes.device(self, ctx, path)
                return
            if path in {trial_routes.API, trial_routes.API + "/count_tokens"}:
                if not self._product_site() or ctx.cfg.broker_only or ctx.trial is None:
                    gateway.model_error(self, 404, "This endpoint is not available on this host.")
                elif path.endswith("count_tokens"):
                    gateway.model_error(self, 501, "Native trial token counting is unavailable.")
                else:
                    trial_routes.handle(ctx.trial, self)
                return
            if path in {trial_routes.PAGE + "/create", trial_routes.PAGE + "/revoke"}:
                if not self._product_site() or ctx.cfg.broker_only or ctx.trial is None:
                    self._json(404, {"error": "not found"})
                    return
                account, session_id = self._signed_in()
                if account is None:
                    self._json(401, {"error": "sign in to Fleet first"})
                    return
                form = self._form(strict=True)
                if form is None:
                    return
                if set(form) != {"csrf"} or not self._csrf_ok(form, session_id):
                    self._json(403, {"error": "invalid trial request"})
                    return
                token, failed = "", False
                try:
                    if path.endswith("/create"):
                        token = ctx.trial.create_key(account)
                    else:
                        ctx.trial.revoke(account)
                except Exception:
                    failed = True
                status_code, body = trial_routes.page(
                    ctx.trial, ctx.cfg, account, session_id, token=token, failed=failed,
                    revoked=path.endswith("/revoke") and not failed,
                )
                self._send(status_code, body.encode(), TRIAL_HEADERS)
                return
            if path == "/api/payments/stripe/subscriptions/webhook":
                if not self._payment_site():
                    self._json(404, {"error": "not found"})
                else:
                    self._stripe_subscription_webhook()
                return
            if path == "/api/payments/stripe/webhook":
                if not self._payment_site():
                    self._json(404, {"error": "not found"})
                else:
                    self._stripe_webhook()
                return
            if (path in {"/account/topup", "/account/subscribe", "/account/subscriptions/portal",
                        "/account/subscriptions/cancel", "/account/subscriptions/resume",
                        "/account/subscriptions/cancel-checkout"}
                    and not self._payment_site()):
                self._json(404, {"error": "not found"})
                return
            if path in ("/openrouter/v1/messages", "/openrouter/v1/messages/count_tokens"):
                if not self._payment_site() or not ctx.gateway.openrouter.models:
                    gateway.model_error(self, 404, "OpenRouter is unavailable.")
                else:
                    ctx.gateway.handle(self, routed=True)
                return
            if path in ("/v1/messages", "/v1/messages/count_tokens", gateway.DIAGNOSTIC_PATH):
                if not self._product_site() or ctx.cfg.broker_only:
                    gateway.model_error(self, 404, "This endpoint is not available on this host.")
                else:
                    ctx.gateway.handle(self)
                return
            if path in ("/api/cli/gateway", "/api/cli/gateway/revoke"):
                if not self._product_site() or ctx.cfg.broker_only:
                    self._json(404, {"error": "not found"})
                else:
                    self._gateway_enroll(revoke=path.endswith("/revoke"))
                return
            if ctx.cfg.broker_only and path != "/api/cli/revoke":
                self._json(404, {"error": "not found"})
                return
            if path == "/api/cli/register":
                if not self._product_site():
                    self._json(404, {"error": "not found"})
                else:
                    self._cli_register()
                return
            if path == "/api/cli/revoke":
                if not self._product_site():
                    self._json(404, {"error": "not found"})
                else:
                    self._cli_revoke()
                return
            if path == "/auth/signout":
                self._sign_out()
                return
            if path.startswith("/account/"):
                if not self._product_site():
                    self._json(404, {"error": "not found"})
                    return
                self._account_action(path)
                return
            if path.startswith("/actions/"):
                if not self._admin_site():
                    self._json(404, {"error": "not found"})
                    return
                self._console_action(path)
                return
            if path != "/api/heartbeat":
                self._json(404, {"error": "not found"})
                return
            token = _bearer_token(self.headers.get("Authorization"))
            node = ctx.store.node_for_token(token) if token else None
            if node is None:
                self._json(401, {"error": "unauthorized"})
                return
            body = self._read_body()
            if body is None:
                return
            try:
                payload = validate_heartbeat(json.loads(body.decode("utf-8")), node["id"])
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "body must be UTF-8 JSON"})
                return
            except HeartbeatError as exc:
                self._json(400, {"error": str(exc)})
                return
            now = time.time()
            private = node.get("private_owner") is not None
            if private != (payload.get("mode") == "private_owner"):
                self._json(400, {"error": "heartbeat mode does not match this node"})
                return
            if private:
                # This owner's computer never accepts managed lifecycle actions.
                events = ctx.monitor.record_heartbeat(node, payload, now)
                self._json(200, {"ok": True, "pinned_version": "", "desired": {},
                    "private_owner_access": ctx.store.private_owner_access(
                        node["id"], ctx.cfg.gateway_ssh_public_key if ctx.gateway.enabled else "",
                        workspace_at=(now if self.headers.get("X-CCFleet-Workspace") == "1"
                                      else None)),
                    "private_owner_quota": ctx.store.private_owner_quota(node["id"]),
                    "open_alerts": [a["rule"] for a in ctx.store.open_alerts(node["id"])],
                    "events": len(events)})
                return
            self._record_login((payload.get("reconcile") or {}).get("login"),
                               node["id"], now)
            # Before the alerts are evaluated and before the reply is built, so
            # both see the slots as this report left them: a wipe confirmed
            # here is a free slot in the same reply, not one beat later.
            if "slots" in payload:
                ctx.store.apply_slot_report(node["id"], payload["slots"], now=now)
                for report in payload["slots"]:
                    # Looked up on this machine only: a machine can move the
                    # sign-in of its own slots and nobody else's.
                    slot = ctx.store.slot_on_machine(node["id"], report["unix_user"])
                    if slot is not None:
                        self._record_login(report.get("login"),
                                           slot_login_key(slot["id"]), now)
                        self._record_update(report.get("claude_update"), slot["id"], now)
                        self._record_gateway_provider(report.get("gateway_provider"), slot, now)
            # Somebody's own node, counted as their slot, says what it did about
            # an update asked for on their page under its own reconcile block.
            owned = ctx.store.list_slots(node_id=node["id"], kind=slotstates.OWNER_SLOT)
            for own in owned:
                self._record_update((payload.get("reconcile") or {}).get("claude_update"),
                                    own["id"], now)
            events = ctx.monitor.record_heartbeat(node, payload, now)
            # A machine's own slots only. An owner's node counted as their slot
            # is a record of ours: its agent is never told to provision it.
            slots = ctx.store.list_slots(node_id=node["id"], kind=slotstates.MACHINE_SLOT)
            # A shared machine answers to its slot's name; an owner's node is
            # never told what to call itself.
            hostname = (machine_hostname(node["id"], slots)
                        if payload.get("mode") == slotstates.MACHINE_MODE else None)
            native_runtime = gateway_providers.runtime_expectations(ctx.cfg)
            native_enabled = bool(ctx.gateway.enabled and ctx.cfg.gateway_devin_enabled is True
                                  and native_runtime is not None)
            if ctx.gateway.enabled:
                for slot in slots:
                    if ctx.store.claimed_api_slot(slot):
                        slot["api_model_granted"] = True
            self._json(200, {
                "ok": True,
                # Kept for agents predating the desired block; same value, new home.
                "pinned_version": node["pinned_version"],
                "desired": desired_state(
                    node, ctx.store.get_login(node["id"]), slots,
                    {s["id"]: ctx.store.get_login(slot_login_key(s["id"])) for s in slots},
                    hostname=hostname, channels=ctx.store.get_channel_versions(),
                    slot_updates={s["id"]: ctx.store.get_claude_update(s["id"]) for s in slots},
                    own_update=ctx.store.get_claude_update(owned[0]["id"]) if owned else None,
                    slot_cli_keys={s["id"]: (ctx.store.cli_public_keys(s["id"])
                                   if wallet_access.allowed(ctx.store, s, now=now) else [])
                                   for s in slots},
                    slot_gateway_keys={s["id"]: ctx.store.gateway_public_keys(
                        s["id"], ctx.cfg.gateway_ssh_public_key, allow_devin=native_enabled,
                        provider_runtime=native_runtime, now=now) for s in slots}
                        if ctx.gateway.enabled else None,
                    slot_devin_gateways={s["id"]: value for s in slots
                        if (value := ctx.store.gateway_native_control(s["id"],
                            allow_devin=native_enabled, provider_runtime=native_runtime,
                            now=now)) is not None}),
                "open_alerts": [a["rule"] for a in ctx.store.open_alerts(node["id"])],
                "events": len(events)})

        def _record_gateway_provider(self, value, slot, now) -> None:
            """Only the authenticated machine's root-produced current claim evidence."""
            runtime = gateway_providers.runtime_expectations(ctx.cfg)
            if (not ctx.gateway.enabled or ctx.cfg.gateway_devin_enabled is not True
                    or runtime is None or not isinstance(value, dict)
                    or value.get("claim_id") != slot.get("gateway_claim_id")
                    or value.get("claim_generation") != slot.get("gateway_generation")
                    or not slot.get("held_by")):
                return
            report = value.get("report")
            if (not isinstance(report, dict)
                    or any(report.get(k) != v for k, v in runtime.items())):
                return
            try:
                current = ctx.store.gateway_provider_binding(slot["id"], slot["held_by"], "devin")
                ctx.store.bind_gateway_provider(slot["id"], slot["held_by"], "devin",
                    value["claim_id"], report,
                    expected_generation=current["generation"] if current is not None else 0,
                    now=now)
            except StoreError:
                return

        def _record_update(self, update: Any, slot_id: str, now: float) -> None:
            """What a node says it did about an update asked for on a page. The
            store only lets it close the request it names, if still waiting."""
            if not isinstance(update, dict):
                return
            ctx.store.record_claude_update(
                slot_id, update.get("requested_at"), str(update.get("state") or ""),
                str(update.get("to") or ""), str(update.get("detail") or ""), now)

        def _record_login(self, login: Any, key: str, now: float) -> None:
            """What a node says about a sign-in, filed against `key`: the node
            itself, or one of its slots."""
            if not isinstance(login, dict) or not login.get("state"):
                return
            requested_at = login.get("requested_at")
            ctx.store.record_login_progress(
                key, str(login.get("state")), str(login.get("url") or ""),
                str(login.get("detail") or ""), now,
                requested_at if isinstance(requested_at, (int, float))
                and not isinstance(requested_at, bool) else None,
                secret=str(login.get("secret") or ""))
            # Consumed. The store redacts it before anything is archived,
            # which is the guarantee; dropping it here as well keeps a
            # credential from travelling further through this process than
            # the one call that needed it.
            login.pop("secret", None)

        # -- console actions -----------------------------------------------

        # Signing in is the one thing an owner must be able to do for themselves:
        # the whole point is that they no longer need SSH to reach their node, and
        # routing it through the operator would just move the bottleneck. These
        # act only on a node the caller already owns; everything else stays admin.
        # A device token is the owner's own credential for their own machines,
        # minted from the account their node already holds. Needing an operator
        # to press it would move exactly the bottleneck this removes.
        OWNER_ACTIONS = ("login-start", "login-code", "login-cancel",
                         "token-start", "token-show", "token-done")

        def _may_act_on(self, node_id: str, action: str) -> bool:
            """Authorisation for one action on one node."""
            who = self._identity()
            if who is None:
                return False                       # already answered 401
            node = ctx.store.get_node(node_id)
            if node is not None and node.get("private_owner"):
                account, _ = self._signed_in()
                if (not who.is_admin or account is None or account.get("role") != "admin"
                        or account["id"] != node["private_owner"]["account_id"]):
                    self._json(403, {"error": "this account cannot manage that node"})
                    return False
            if who.is_admin:
                return True
            if action in self.OWNER_ACTIONS and node is not None and node["owner"] == who.owner:
                return True
            # Their credentials were fine; the action is not theirs to take.
            self._json(403, {"error": "this account cannot manage that node"})
            return False

        def _console_action(self, path: str) -> None:
            who = self._identity()
            if who is None:
                return
            form = self._form(strict=bool(re.fullmatch(r"/actions/account/[^/]+/credit", path)))
            if form is None:
                return
            supplied_csrf = form.get("csrf", "")
            if not supplied_csrf.isascii() or not hmac.compare_digest(
                    supplied_csrf, csrf_token(ctx.cfg)):
                self._json(403, {"error": "bad or missing csrf token"})
                return
            parts = path.strip("/").split("/")          # actions/node/<id|add>/<action>
            try:
                if parts[:3] == ["actions", "node", "add"]:
                    if not self._require_admin():
                        return
                    self._action_add(form)
                elif len(parts) == 4 and parts[:2] == ["actions", "node"]:
                    if not self._may_act_on(parts[2], parts[3]):
                        return
                    self._action_on_node(parts[2], parts[3], form)
                elif len(parts) == 4 and parts[1] in ("machine", "slot", "account",
                                                      "payment", "price"):
                    # Slots and the people who hold them are the operator's alone.
                    if not self._require_admin():
                        return
                    if parts[1] in ("machine", "slot"):
                        selected = (ctx.store.get_node(parts[2]) if parts[1] == "machine"
                                    else ctx.store.get_slot(parts[2]))
                        if selected is not None and selected.get("private_owner"):
                            node_id = (selected["id"] if parts[1] == "machine"
                                       else selected["node_id"])
                            if not self._may_act_on(node_id, parts[3]):
                                return
                    if parts[1] == "account" and parts[3] == "credit":
                        if not ctx.cfg.usd_slot_credit_enabled:
                            self._json(404, {"error": "not found"})
                            return
                        actor = self._database_admin_actor()
                        if actor is None:
                            self._json(403, {"error":
                                "Sign in using an admin account to add credit."})
                            return
                        ctx.store.grant_wallet_credit(urllib.parse.unquote(parts[2]),
                            form.get("amount", ""), actor_kind=actor[0], actor_id=actor[1],
                            reason=form.get("reason", ""),
                            idempotency_key=form.get("idempotency_key", ""), now=time.time())
                        self._redirect(f"{CONSOLE_PATH}#accounts")
                        return
                    anchor = consoleslots.act(ctx.store, parts[1], parts[2], parts[3],
                                              form, time.time(), by=who.label)
                    destination = ("/admin/usage" if form.get("usage_page") == "1"
                                   and parts[1] == "slot" and parts[3] == "quota"
                                   else CONSOLE_PATH)
                    if anchor is None:
                        self._json(404, {"error": "not found"})
                    elif (self.headers.get("X-Fleet-Partial") == "1"
                          and parts[1] == "slot" and parts[3] == "quota"):
                        self._json(200, {"location": self._page_location(
                            f"{destination}#{anchor}")})
                    else:
                        self._redirect(f"{destination}#{anchor}")
                else:
                    self._json(404, {"error": "not found"})
            except StoreError as exc:
                page = (f'<!doctype html><p>{html_escape(str(exc))}</p>'
                        f'<p><a href="{CONSOLE_PATH}">back</a></p>')
                self._send(400, page.encode("utf-8"), HTML_HEADERS)

        def _action_add(self, form: dict[str, str]) -> None:
            token = ctx.store.add_node(
                form.get("node_id", "").strip(), form.get("owner", "").strip(),
                form.get("region", "").strip(), form.get("pinned_version", "").strip(),
                form.get("rc_expected") == "1", now=time.time())
            body = render_add_result(form["node_id"].strip(), token, ctx.cfg,
                                     form.get("owner", "").strip(), self._console_corner())
            self._send(200, body.encode("utf-8"), HTML_HEADERS)

        def _shared_machine(self, node_id: str) -> bool:
            """A node with a machine slot, or whose agent says it is a shared machine."""
            if ctx.store.list_slots(node_id=node_id, kind=slotstates.MACHINE_SLOT):
                return True
            beat = ctx.store.latest_heartbeats().get(node_id) or {}
            return (beat.get("payload") or {}).get("mode") == slotstates.MACHINE_MODE

        def _action_on_node(self, node_id: str, action: str, form: dict[str, str]) -> None:
            # Read before acting. `login-code` and `login-cancel` serve both
            # cards and the row is what says which — but a cancel deletes that
            # row, so asking afterwards finds nothing and sends you to the wrong
            # one. Asked here, it is still there to answer.
            kind_before = (ctx.store.get_login(node_id) or {}).get("kind")
            if action in ("login-start", "token-start") and self._shared_machine(node_id):
                # Root on a shared machine runs no Claude Code, and its agent
                # only signs in slots, so this would sit unanswered for fifteen
                # minutes and then fail. A slot's sign-in and tokens are its
                # holder's, from their own page.
                raise StoreError(f"{node_id} is a shared machine: whoever holds its slot "
                                 "signs it in, and gets device tokens, on their own page")
            if action == "enable":
                ctx.store.set_enabled(node_id, True)
            elif action == "disable":
                ctx.store.set_enabled(node_id, False)
            elif action == "rc-on":
                ctx.store.set_rc_expected(node_id, True)
            elif action == "rc-off":
                ctx.store.set_rc_expected(node_id, False)
            elif action == "pin":
                ctx.store.set_pinned_version(node_id, form.get("version", "").strip())
            elif action == "login-start":
                ctx.store.request_login(node_id, form.get("email", ""), time.time())
            elif action == "token-start":
                ctx.store.request_login(node_id, "", time.time(), kind="token")
            elif action == "login-code":
                ctx.store.submit_login_code(node_id, form.get("code", ""), time.time())
            elif action == "login-cancel":
                ctx.store.clear_login(node_id)
            elif action == "token-show":
                # Readable for as long as the attempt lasts, so a second machine
                # can have it without minting another. The expiry bounds how
                # long that is; "token-done" ends it sooner.
                secret = ctx.store.read_secret(node_id)
                node = ctx.store.get_node(node_id) or {}
                self._send(200, render_token_result(node_id, secret, ctx.cfg,
                                                    node.get("owner", ""),
                                                    self._console_corner()).encode("utf-8"),
                           HTML_HEADERS)
                return
            elif action == "token-done":
                # Finished with it. Nothing makes the server forget a credential
                # faster than being told it is no longer needed.
                ctx.store.clear_login(node_id)
            elif action == "rotate-token":
                token = ctx.store.rotate_token(node_id)
                node = ctx.store.get_node(node_id) or {}
                self._send(200, render_add_result(node_id, token, ctx.cfg,
                                                  node.get("owner", ""),
                                                  self._console_corner()).encode("utf-8"),
                           HTML_HEADERS)
                return
            elif action == "remove":
                if form.get("confirm") != node_id:
                    self._json(400, {"error": "confirmation did not match the node id"})
                    return
                ctx.store.remove_node(node_id)
            else:
                self._json(404, {"error": "unknown action"})
                return
            # A login-code or a cancel can belong to either card, and the row
            # itself knows which: the flow's own kind decides where it is shown.
            anchor = self.ACTION_ANCHORS.get(action, "")
            if anchor == "sign-in" and kind_before == "token":
                anchor = "device-tokens"
            self._redirect(f"{CONSOLE_PATH}#{anchor}" if anchor else CONSOLE_PATH)

        # -- views ---------------------------------------------------------

        def _operator_view(self):
            account, _ = self._signed_in()
            owner = account["id"] if account and account.get("role") == "admin" else ""
            return private_owner.OperatorView(ctx.store, owner)

        def _visible_nodes(self, who: Identity) -> list[dict[str, Any]]:
            nodes = self._operator_view().list_nodes()
            if who.is_admin:
                return nodes
            return [n for n in nodes if n.get("owner") == who.owner and not n.get("private_owner")]

        def _scope_alerts(self, alerts: list[dict[str, Any]],
                          who: Identity) -> list[dict[str, Any]]:
            mine = {n["id"] for n in self._visible_nodes(who)}
            return [a for a in alerts if a.get("node_id") in mine]

        def _rows(self, who: Identity) -> list[dict[str, Any]]:
            return build_rows(self._visible_nodes(who), ctx.store.latest_heartbeats(),
                              ctx.store.open_alerts(), time.time(),
                              slots=ctx.store.list_slots(), max_age=ctx.cfg.heartbeat_max_age_s,
                              listening_since=ctx.store.listening_since())

        def _dashboard(self, who: Identity) -> str:
            # An owner now has exactly one thing to submit — their own sign-in —
            # so they get a CSRF token where before they got none. The token is
            # not authorisation: every write still goes through _may_act_on,
            # which refuses an owner any action outside OWNER_ACTIONS and any
            # node that is not theirs. The management forms are still rendered
            # for admins only.
            rows = self._rows(who)
            logins = {r["id"]: ctx.store.get_login(r["id"]) for r in rows}
            now = time.time()
            return render_dashboard(rows,
                                    self._scope_alerts(ctx.store.open_alerts(), who),
                                    now, ctx.cfg, csrf_token(ctx.cfg), who,
                                    logins=logins,
                                    extra=(consoleslots.section(
                                        self._operator_view(), csrf_token(ctx.cfg),
                                                                now, cfg=ctx.cfg,
                                                                credit_actor=bool(
                                                                    self._database_admin_actor()))
                                           if who.is_admin else ""),
                                    corner=self._console_corner(),
                                    traffic_html=(self._admin_traffic(now) if who.is_admin else ""))

        def _admin_traffic(self, now: float) -> str:
            network = (ctx.traffic_observer.snapshot(now)
                       if ctx.traffic_observer is not None else None)
            summary = traffic.controller_summary(ctx.store, ctx.cfg, now, network_report=network)
            enabled = {node["id"] for node in self._operator_view().list_nodes()
                       if node.get("enabled")}
            readings = [(slot["id"], slot.get("name") or slot["id"],
                         traffic.slot_summary(ctx.store, ctx.cfg, slot, now, include_unheld=True))
                        for slot in ctx.store.list_slots()
                        if slot.get("node_id") in enabled and slot.get("state") in (
                            slotstates.FREE, slotstates.CLAIMING, slotstates.CLAIMED,
                            slotstates.ACTIVE)]
            return traffic_ui.controller_panel(summary, readings)

    return FleetHandler


class _BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, maximum: int):
        self.admissions = threading.BoundedSemaphore(maximum)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.admissions.acquire(blocking=False):
            with contextlib.suppress(OSError):
                request.settimeout(1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n"
                                b"Content-Length: 0\r\nRetry-After: 3\r\n\r\n")
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.admissions.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.admissions.release()


def build_server(ctx: Context, host: Optional[str] = None,
                 port: Optional[int] = None) -> ThreadingHTTPServer:
    host = ctx.cfg.bind_host if host is None else host
    port = ctx.cfg.bind_port if port is None else port
    server = (_BoundedHTTPServer((host, port), make_handler(ctx), ctx.cfg.gateway_max_connections)
              if ctx.cfg.gateway_enabled or ctx.cfg.devin_trial_enabled or ctx.cfg.openrouter_models
              else ThreadingHTTPServer((host, port), make_handler(ctx)))
    server.daemon_threads = True
    return server


def serve(ctx: Context) -> None:
    """Run the HTTP server and the periodic monitor until SIGINT/SIGTERM."""
    server = build_server(ctx)
    stop = threading.Event()
    worker = threading.Thread(target=ctx.monitor.run_forever, args=(stop,),
                              name="ccfleet-monitor", daemon=True)
    if not ctx.cfg.broker_only:
        worker.start()
    router_worker = None
    if ctx.gateway.openrouter.models:
        router_worker = threading.Thread(target=ctx.gateway.openrouter.reconcile,
                                         name="ccfleet-openrouter-receipts", daemon=True)
        router_worker.start()
    metrics_worker = None
    if ctx.machine_health is not None:
        metrics_worker = threading.Thread(target=ctx.machine_health.run, args=(stop,),
                                          name="ccfleet-machine-metrics", daemon=True)
        metrics_worker.start()
    traffic_worker = None
    if ctx.traffic_observer is not None:
        traffic_worker = threading.Thread(target=ctx.traffic_observer.run, args=(stop,),
                                          name="ccfleet-private-traffic", daemon=True)
        traffic_worker.start()

    def _shutdown(_signum: int, _frame: Any) -> None:
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    log.info("ccfleetd listening on http://%s:%d", ctx.cfg.bind_host, ctx.cfg.bind_port)
    try:
        server.serve_forever()
    finally:
        stop.set()
        ctx.gateway.close()
        server.server_close()
        if router_worker is not None:
            router_worker.join(timeout=12)
        if metrics_worker is not None:
            metrics_worker.join(timeout=2)
        if traffic_worker is not None:
            traffic_worker.join(timeout=2)
