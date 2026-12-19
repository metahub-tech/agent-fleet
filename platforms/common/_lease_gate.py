"""Enforced device leases bound to a per-acquire lease token — FastMCP tool-call gate.

Enforcement model (see `_device_state.py`):

* **free device** → any caller may use it (claiming stays explicit: no auto-acquire);
* **held device** → only a caller presenting the ``lease_token`` returned by
  ``acquire`` may use it; a missing or wrong token — including a caller on the
  *same shared MCP session* (DSH multiplexes agents onto one connection) —
  gets a structured denial ``{ok: false, reason: "device_leased", ...}``;
* **auto-renew** → every allowed call refreshes the holder's idle timer, including
  capability tools (browser / human_dom / vision), so long browser work never
  expires a lease it is actively using;
* **10 idle minutes** release the lease (lazy, on the next call).

The gate lives at the tool-call entry point so no individual tool signature has to
change (and capability modules are covered automatically). It also advertises an
optional ``lease_token`` argument on every gated tool and strips it before the
underlying function runs (``acquire`` / ``release`` declare it directly).
"""
from __future__ import annotations

import copy
import json
import os
import sys
from typing import Any, Callable, FrozenSet, Optional

try:  # the pure-logic tests run without fastmcp installed
    from fastmcp.server.middleware import Middleware, MiddlewareContext  # noqa: F401
    from fastmcp.tools.base import ToolResult
    from mcp.types import TextContent
except Exception:  # pragma: no cover - exercised only in stripped test envs
    class Middleware:  # type: ignore[no-redef]
        """Stand-in base class when fastmcp is unavailable (tests)."""

    MiddlewareContext = Any  # type: ignore[assignment,misc]
    ToolResult = None  # type: ignore[assignment]
    TextContent = None  # type: ignore[assignment]

#: Set FLEET_LEASE_DEBUG=1 to log every gated call (tool / device / session / decision)
#: to stderr — which the Windows launcher appends to platforms/windows/logs/win-device.log.
_DEBUG = os.environ.get("FLEET_LEASE_DEBUG") == "1"


def _log(message: str) -> None:
    if _DEBUG:
        print(f"[lease] {message}", file=sys.stderr, flush=True)


#: Tools that never touch the device and must stay callable by anyone:
#: lease bookkeeping + discovery. Everything else (core device tools and every
#: optional capability tool) is gated and auto-renews.
EXEMPT_TOOLS: FrozenSet[str] = frozenset({
    "acquire",
    "release",
    "get_status",
    "list_devices",
    "get_default_device",
    "set_default_device",
    "list_capabilities",
})


def ctx_session_id(ctx: Any) -> Optional[str]:
    """Best-effort MCP session id for a fastmcp Context (None when unavailable)."""
    if ctx is None:
        return None
    try:
        return ctx.session_id
    except Exception:
        return None


def deny_payload(decision: dict, *, tool: str, device: str) -> dict:
    """Structured body returned when the caller cannot prove lease ownership."""
    return {
        "ok": False,
        "reason": "device_leased",
        "tool": tool,
        "device": device,
        "current_holder": decision.get("current_holder"),
        "lease_token_required": True,
        "auto_release_in_seconds": decision.get("auto_release_in_seconds"),
        "idle_seconds": decision.get("idle_seconds"),
        "next_step": (
            "Pass lease_token=<the token returned by acquire()> if you are the holder. "
            "Otherwise wait auto_release_in_seconds, ask the holder to release (with its "
            "token), or call acquire with a different holder_name once the device is free. "
            "A shared MCP session or knowing holder_name is not accepted as proof."
        ),
    }


def _denial_result(payload: dict):
    """Wrap the payload as a normal (non-error) tool result carrying JSON text.

    Must be FastMCP's own ``ToolResult`` (it knows how to convert itself into an
    MCP wire result); a raw ``mcp.types.CallToolResult`` breaks serialization with
    "'CallToolResult' object has no attribute 'to_mcp_result'".
    """
    text = json.dumps(payload, ensure_ascii=False)
    if ToolResult is None or TextContent is None:  # pragma: no cover - stripped test env
        raise RuntimeError(text)
    # - structured_content: FastMCP validates tool output against the tool's declared
    #   outputSchema (these tools return dict), so a text-only result is rejected with
    #   "outputSchema defined but no structured output returned".
    # - no `is_error` kwarg: fastmcp 3.2.x does not accept it (3.4.x defaults it False).
    # Never raise from this helper: an exception inside on_call_tool makes FastMCP
    # FAIL OPEN and run the tool (observed on the canary build).
    return ToolResult(content=[TextContent(type="text", text=text)], structured_content=payload)


_LEASE_TOKEN_PARAM = "lease_token"
_LEASE_TOKEN_SCHEMA = {
    "type": "string",
    "description": (
        "Secret returned by acquire(). Required on every device-touching tool call "
        "while a lease is held; omit it when the device is free. The same token works "
        "after an MCP reconnect because the lease is bound to it, not to the session."
    ),
}


class LeaseGate(Middleware):
    """FastMCP middleware enforcing lease-token-bound device leases."""

    def __init__(
        self,
        registry: Any,
        serial_for: Callable[[Any, dict], Optional[str]],
        exempt: FrozenSet[str] = EXEMPT_TOOLS,
    ) -> None:
        self._registry = registry
        self._serial_for = serial_for
        self._exempt = frozenset(exempt)

    def _resolve(self, context: Any, arguments: dict) -> Optional[str]:
        try:
            return self._serial_for(context, arguments)
        except Exception:
            # unknown/ambiguous device: let the tool itself produce the precise error
            return None

    def check(self, name: str, serial: Optional[str], session_id: Optional[str] = None,
              lease_token: Optional[str] = None) -> Optional[dict]:
        """Pure decision: None = allow, dict = denial payload.

        Kept separate from ``on_call_tool`` so the policy is testable without a
        running FastMCP server. ``session_id`` is diagnostic only; authorization
        requires the lease token whenever the device is held.
        """
        if not name or name in self._exempt or serial is None:
            return None
        decision = self._registry.guard(serial, session_id, lease_token=lease_token)
        if decision.get("ok"):
            return None
        return deny_payload(decision, tool=name, device=serial)

    async def on_list_tools(self, context: Any, call_next: Callable):
        """Advertise the optional ``lease_token`` argument on every gated tool."""
        tools = await call_next(context)
        out = []
        for tool in tools:
            name = getattr(tool, "name", "") or ""
            if name in self._exempt:
                out.append(tool)
                continue
            params = getattr(tool, "parameters", None)
            if not isinstance(params, dict):
                out.append(tool)
                continue
            props = params.get("properties")
            if not isinstance(props, dict):
                props = {}
            if _LEASE_TOKEN_PARAM in props:
                out.append(tool)
                continue
            new_params = copy.deepcopy(params)
            new_params.setdefault("properties", {})[_LEASE_TOKEN_PARAM] = dict(_LEASE_TOKEN_SCHEMA)
            try:
                if hasattr(tool, "model_copy"):
                    tool = tool.model_copy(update={"parameters": new_params})
                elif hasattr(tool, "copy"):
                    tool = tool.copy(update={"parameters": new_params})
            except Exception:
                pass
            out.append(tool)
        return out

    @staticmethod
    def _without_token(context: Any, arguments: dict) -> Any:
        """Return a context whose tool arguments no longer carry ``lease_token``."""
        msg = getattr(context, "message", None)
        if msg is not None:
            try:
                if hasattr(msg, "model_copy"):
                    msg = msg.model_copy(update={"arguments": arguments})
                elif hasattr(msg, "copy"):
                    msg = msg.copy(update={"arguments": arguments})
                else:
                    msg = copy.copy(msg)
                    msg.arguments = arguments
            except Exception:
                pass
        try:
            if hasattr(context, "copy"):
                return context.copy(message=msg)
            ctx = copy.copy(context)
            ctx.message = msg
            return ctx
        except Exception:
            return context

    async def on_call_tool(self, context: Any, call_next: Callable):
        params = context.message
        name = getattr(params, "name", "") or ""
        if name in self._exempt:
            return await call_next(context)

        raw_arguments = getattr(params, "arguments", None)
        arguments = dict(raw_arguments) if isinstance(raw_arguments, dict) else {}
        lease_token = arguments.pop(_LEASE_TOKEN_PARAM, None)
        if not isinstance(lease_token, str):
            lease_token = None
        call_context = self._without_token(context, arguments) if isinstance(raw_arguments, dict) else context

        serial = self._resolve(context, arguments)
        if serial is None:
            return await call_next(call_context)

        session_id = ctx_session_id(getattr(context, "fastmcp_context", None))
        denial = self.check(name, serial, session_id, lease_token=lease_token)
        _log(f"tool={name} device={serial} session={session_id} "
             f"token={'yes' if lease_token else 'no'} -> {'DENY' if denial else 'ALLOW'}")
        if denial is None:
            return await call_next(call_context)
        return _denial_result(denial)
