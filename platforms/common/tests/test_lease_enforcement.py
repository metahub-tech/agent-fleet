"""Tests for enforced, lease-token-bound device leases and the FastMCP gate."""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from _device_state import DeviceStateRegistry
from _lease_gate import EXEMPT_TOOLS, LeaseGate, ctx_session_id, deny_payload


class _ManualClock:
    _BASE = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self._BASE + timedelta(seconds=self.t)

    def advance(self, secs):
        self.t += secs


def _registry():
    return DeviceStateRegistry(clock=_ManualClock())


def _acquired(reg, name="alice", session="session-A"):
    result = reg.acquire("serial-1", name, session_id=session)
    assert result["acquired"] is True
    return result["lease_token"]


# --------------------------- registry: token binding ---------------------------

def test_free_device_allows_anyone_without_token_and_without_auto_acquire():
    reg = _registry()
    decision = reg.guard("serial-1", "session-A")
    assert decision == {"ok": True, "leased": False}
    assert reg.status("serial-1")["in_use"] is False


def test_acquire_returns_private_token_and_status_never_leaks_it():
    reg = _registry()
    token = _acquired(reg)
    assert isinstance(token, str) and len(token) >= 16
    st = reg.status("serial-1")
    assert st["lease_token_required"] is True
    assert st["lease_binding"] == "lease_token"
    assert token not in str(st)
    assert st["holder_session_hash"] and len(st["holder_session_hash"]) == 8
    assert st["holder_session_hash"] != "session-A"


def test_token_holder_allowed_and_renewed():
    reg = _registry()
    token = _acquired(reg)
    reg._clock.advance(60)  # type: ignore[attr-defined]

    decision = reg.guard("serial-1", "session-A", lease_token=token)

    assert decision["ok"] is True and decision["renewed"] is True
    assert reg.status("serial-1")["idle_seconds"] == 0


def test_other_session_without_token_denied_with_backoff_info():
    reg = _registry()
    _acquired(reg)
    reg._clock.advance(90)  # type: ignore[attr-defined]

    decision = reg.guard("serial-1", "session-B")

    assert decision["ok"] is False
    assert decision["current_holder"] == "alice"
    assert decision["lease_token_required"] is True
    assert decision["auto_release_in_seconds"] == 600 - 90


def test_shared_mcp_session_without_token_is_denied():
    """Report 2026-12-19: two agents share one MCP session (DSH). Session identity alone
    must never authorize; only the lease token returned by acquire() does."""
    reg = _registry()
    _acquired(reg, session="482c1011")

    # A different agent on the SAME shared MCP session, without the token.
    decision = reg.guard("serial-1", "482c1011")
    assert decision["ok"] is False
    assert decision["reason"] == "device_leased"


def test_sessionless_caller_is_denied_when_held():
    """session_id=None must fail closed, not be treated as the holder."""
    reg = _registry()
    _acquired(reg)

    assert reg.guard("serial-1", None)["ok"] is False
    assert reg.guard("serial-1", None, lease_token="wrong")["ok"] is False


def test_token_works_across_mcp_reconnect():
    reg = _registry()
    token = _acquired(reg, session="session-old")

    assert reg.guard("serial-1", "session-new", lease_token=token)["ok"] is True


def test_denied_call_does_not_renew_the_holders_lease():
    reg = _registry()
    _acquired(reg)
    reg._clock.advance(300)  # type: ignore[attr-defined]

    reg.guard("serial-1", "session-B")

    assert reg.status("serial-1")["idle_seconds"] == 300


def test_idle_expiry_frees_the_device_for_others():
    reg = _registry()
    _acquired(reg)
    reg._clock.advance(601)  # type: ignore[attr-defined]

    assert reg.guard("serial-1", "session-B")["ok"] is True
    assert reg.acquire("serial-1", "bob", session_id="session-B")["acquired"] is True


def test_reacquire_same_name_requires_existing_token():
    reg = _registry()
    token = _acquired(reg, session="session-A")

    # Knowing holder_name (or sharing the session) is not proof.
    assert reg.acquire("serial-1", "alice", session_id="session-A")["acquired"] is False
    assert reg.acquire("serial-1", "alice", session_id="session-B")["acquired"] is False
    assert reg.acquire("serial-1", "alice", session_id="session-A",
                       lease_token="wrong")["acquired"] is False

    # The real holder can re-acquire with the token from a new session and keeps it.
    ok = reg.acquire("serial-1", "alice", session_id="session-B", lease_token=token)
    assert ok["acquired"] is True and ok["lease_token"] == token
    assert reg.guard("serial-1", "session-B", lease_token=token)["ok"] is True


def test_release_requires_matching_token():
    reg = _registry()
    token = _acquired(reg)

    assert reg.release("serial-1", "alice")["released"] is False
    assert reg.release("serial-1", "alice",
                       lease_token="wrong")["released"] is False
    assert reg.status("serial-1")["in_use"] is True

    result = reg.release("serial-1", "alice", lease_token=token)
    assert result["released"] is True
    assert reg.status("serial-1")["in_use"] is False


def test_touch_preserves_token_binding():
    """`@with_touch` runs before every win/mac tool body; it must not unbind the lease."""
    reg = _registry()
    token = _acquired(reg)

    reg.touch("serial-1")  # what the with_touch decorator does before the tool body

    assert reg.guard("serial-1", "session-B")["ok"] is False
    assert reg.guard("serial-1", "session-B", lease_token=token)["ok"] is True


# --------------------------- FastMCP gate policy ---------------------------

def _gate():
    reg = _registry()
    gate = LeaseGate(reg, serial_for=lambda _ctx, _args: "serial-1")
    return reg, gate


def test_gate_exempts_lease_and_discovery_tools():
    reg, gate = _gate()
    assert "acquire" in EXEMPT_TOOLS and "get_status" in EXEMPT_TOOLS
    assert gate.check("acquire", "serial-1", "session-B") is None  # free anyway
    _acquired(reg)
    assert gate.check("get_status", "serial-1", "session-B") is None
    assert gate.check("list_capabilities", "serial-1", "session-B") is None


def test_gate_blocks_shared_session_without_token_and_explains_token():
    reg, gate = _gate()
    _acquired(reg, session="482c1011")

    denial = gate.check("tap", "serial-1", "482c1011")

    assert denial is not None
    assert denial["reason"] == "device_leased"
    assert denial["current_holder"] == "alice"
    assert denial["lease_token_required"] is True
    assert denial["tool"] == "tap" and denial["device"] == "serial-1"
    assert "lease_token" in denial["next_step"]


def test_gate_allows_token_holder_and_auto_renews_for_capability_tools():
    reg, gate = _gate()
    token = _acquired(reg)
    reg._clock.advance(500)  # type: ignore[attr-defined]

    # capability tools go through the same gate -> they renew the lease
    assert gate.check("human_dom_fill", "serial-1", "session-A",
                      lease_token=token) is None
    assert reg.status("serial-1")["idle_seconds"] == 0


def test_gate_skips_unknown_device():
    reg, gate = _gate()
    _acquired(reg)
    gate_unresolved = LeaseGate(reg, serial_for=lambda _ctx, _args: None)

    assert gate_unresolved.check("tap", None, "session-B") is None


def test_deny_payload_shape():
    payload = deny_payload({"current_holder": "alice", "idle_seconds": 5,
                            "auto_release_in_seconds": 595}, tool="tap", device="d1")
    assert payload["ok"] is False and payload["reason"] == "device_leased"
    assert payload["lease_token_required"] is True
    assert payload["auto_release_in_seconds"] == 595


def test_ctx_session_id_handles_missing_session():
    assert ctx_session_id(None) is None
    assert ctx_session_id(SimpleNamespace(session_id="s1")) == "s1"

    class _Boom:
        @property
        def session_id(self):
            raise RuntimeError("no session")

    assert ctx_session_id(_Boom()) is None


def test_on_call_tool_denial_returns_payload_without_calling_the_tool():
    reg, gate = _gate()
    _acquired(reg)
    called = []

    async def call_next(_ctx):
        called.append(True)
        return "TOOL-RAN"

    ctx = SimpleNamespace(
        message=SimpleNamespace(name="tap", arguments={"x": 1, "y": 2}),
        fastmcp_context=SimpleNamespace(session_id="482c1011"),
    )
    try:
        result = asyncio.run(gate.on_call_tool(ctx, call_next))
    except RuntimeError as exc:  # fastmcp absent in stripped test envs
        assert "device_leased" in str(exc)
    else:
        payload = getattr(result, "structured_content", None)
        if payload is None:
            payload = getattr(result, "structuredContent", None)
        assert isinstance(payload, dict) and payload.get("reason") == "device_leased", payload
    assert called == []


def test_on_call_tool_allows_token_holder_and_strips_token_before_tool():
    reg, gate = _gate()
    token = _acquired(reg)
    seen = {}

    async def call_next(ctx):
        seen["args"] = dict(ctx.message.arguments or {})
        return "TOOL-RAN"

    ctx = SimpleNamespace(
        message=SimpleNamespace(name="tap",
                                arguments={"x": 1, "lease_token": token}),
        fastmcp_context=SimpleNamespace(session_id="session-A"),
    )
    assert asyncio.run(gate.on_call_tool(ctx, call_next)) == "TOOL-RAN"
    assert seen["args"] == {"x": 1}  # token consumed by the gate, not passed to tool body


def test_on_list_tools_advertises_optional_lease_token_on_gated_tools_only():
    reg, gate = _gate()

    class _FakeTool:
        def __init__(self, name, params):
            self.name = name
            self.parameters = params

        def model_copy(self, update=None):
            return _FakeTool(self.name, (update or {}).get("parameters", self.parameters))

    tools = [
        _FakeTool("tap", {"type": "object", "properties": {"x": {"type": "number"}}}),
        _FakeTool("acquire", {"type": "object", "properties": {"holder_name": {"type": "string"}}}),
    ]

    async def call_next(_ctx):
        return tools

    out = asyncio.run(gate.on_list_tools(SimpleNamespace(), call_next))
    tap, acquire = out
    assert "lease_token" in tap.parameters["properties"]
    assert tap.parameters["properties"]["lease_token"]["type"] == "string"
    assert "lease_token" not in acquire.parameters["properties"]
    assert "lease_token" not in tools[0].parameters["properties"]  # original not mutated
