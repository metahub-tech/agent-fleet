"""Per-device holder registry with enforced, lease-token-bound leases — thread-safe, no IO.

Semantics (enforced by `_lease_gate.LeaseGate` on every device-touching tool):

* a device with **no holder** is free — any caller may use it without a token;
* once a holder acquires a lease, it gets a secret ``lease_token``; **every
  device-touching call must present that token** while the lease is held
  (``acquire`` / ``release`` too). The token — not the MCP transport session —
  is the caller identity, so multiple agents sharing one MCP connection (e.g.
  DSH's single MCP client) can no longer use each other's lease; a missing or
  wrong token is denied, never fail-open;
* the MCP session id is recorded only as a diagnostic (``holder_session_hash``
  in status / audit), never as authorization; reconnecting keeps the token
  valid, and knowing ``holder_name`` alone never grants or releases the lease;
* every allowed call refreshes ``last_used_at`` (**auto-renew**), including
  capability tools such as browser / human_dom / vision;
* 10 idle minutes release the lease lazily (no background thread).
"""
import hashlib
import os
import secrets
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

IDLE_TIMEOUT = timedelta(minutes=10)


def _new_lease_token() -> str:
    """Opaque, unguessable caller token (never derived from holder_name/session)."""
    return secrets.token_urlsafe(18)


def _token_matches(expected: str, supplied: Optional[str]) -> bool:
    """Constant-time token comparison; missing/non-string/empty never matches."""
    if not expected or not isinstance(supplied, str) or not supplied:
        return False
    return secrets.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


def _session_fingerprint(session_id: Optional[str]) -> Optional[str]:
    """Short non-reversible session fingerprint for status/audit (never a credential)."""
    if not session_id:
        return None
    return hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:8]


@dataclass(frozen=True)
class Holder:
    name: str
    acquired_at: datetime
    last_used_at: datetime
    lease_token: str = ""               # secret token required for every call while held
    session_id: Optional[str] = None    # MCP transport session (diagnostic only; not authorization)
    expires_at: Optional[datetime] = None   # ttl 硬上限（None=只受 idle 超时约束）


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


class DeviceStateRegistry:
    """Per-device advisory holder registry, thread-safe.

    One shared lock covers the whole registry — operations on different
    devices serialize at the lock but never block on each other's WORK
    (the lock is only held during state mutation, not during ADB calls).
    """

    def __init__(
        self,
        idle_timeout: timedelta = IDLE_TIMEOUT,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self._idle_timeout = idle_timeout
        self._clock: Callable[[], datetime] = clock if clock is not None else _default_clock
        self._lock = threading.Lock()
        # serial -> Holder
        self._holders: dict[str, Holder] = {}

    # ------------------------------------------------------------------
    # Internal helpers (must be called with _lock held)
    # ------------------------------------------------------------------

    def _now(self) -> datetime:
        return self._clock()

    def _is_idle_locked(self, holder: Holder) -> bool:
        now = self._now()
        # ttl 是**硬上限**：到点即过期，与有没有活动无关（短租约靠它兑现）
        if holder.expires_at is not None and now >= holder.expires_at:
            return True
        return (now - holder.last_used_at) > self._idle_timeout

    def _maybe_expire_locked(self, serial: str) -> None:
        """Drop holder for serial if idle-expired."""
        h = self._holders.get(serial)
        if h is not None and self._is_idle_locked(h):
            del self._holders[serial]

    def _expire_all_locked(self) -> None:
        expired = [s for s, h in self._holders.items() if self._is_idle_locked(h)]
        for s in expired:
            del self._holders[s]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def acquire(self, serial: str, holder_name: str, session_id: Optional[str] = None,
                ttl_s: int = 0, lease_token: Optional[str] = None) -> dict:
        """Try to claim `serial` for `holder_name`.

        On success returns the secret ``lease_token``; the caller must present it
        as ``lease_token`` on **every** device-touching tool call while the lease
        is held (including ``release`` and re-``acquire``).

        Re-acquiring with the same holder name **requires the existing token** and
        is idempotent (keeps the token, renews idle/ttl). Knowing ``holder_name``
        alone — or sharing the same MCP session — never lets another agent re-bind
        or steal the lease; a missing/wrong token is refused.

        `ttl_s` 给"短租约"：>0 时租约在 `acquired_at + ttl_s` **硬过期**（不管有没有活动）。
        用途：连续多步操作（导航→滚动→点击）被别的 agent 抢断就前功尽弃；拿 60–120s 独占
        跑完一段更划算。0（默认）= 只受 10 分钟 idle 约束。
        """
        if not serial:
            raise ValueError("serial must not be empty")
        supplied = lease_token if isinstance(lease_token, str) else ""
        with self._lock:
            self._maybe_expire_locked(serial)
            now = self._now()
            existing = self._holders.get(serial)
            if existing is None:
                token = _new_lease_token()
                self._holders[serial] = Holder(
                    name=holder_name,
                    acquired_at=now,
                    last_used_at=now,
                    lease_token=token,
                    session_id=session_id,
                    expires_at=(now + timedelta(seconds=int(ttl_s))) if ttl_s else None,
                )
                out = {
                    "acquired": True,
                    "holder": holder_name,
                    "lease_token": token,
                    "lease_token_required": True,
                    "note": "Keep this token private and pass lease_token=<token> on "
                            "every device-touching tool call while you hold the lease.",
                }
                if ttl_s:
                    out["ttl_seconds"] = int(ttl_s)
                return out
            if existing.name == holder_name:
                if not supplied:
                    return self._token_denial(existing, reason="lease_token_required")
                if not _token_matches(existing.lease_token, supplied):
                    return self._token_denial(existing, reason="invalid_lease_token")
                # Same holder + valid token: idempotent, keep the same token.
                self._holders[serial] = Holder(
                    name=existing.name,
                    acquired_at=existing.acquired_at,
                    last_used_at=now,
                    lease_token=existing.lease_token,
                    session_id=session_id if session_id is not None else existing.session_id,
                    expires_at=(now + timedelta(seconds=int(ttl_s))) if ttl_s else existing.expires_at,
                )
                out = {
                    "acquired": True,
                    "holder": holder_name,
                    "lease_token": existing.lease_token,
                    "lease_token_required": True,
                    "note": "already yours",
                }
                if ttl_s:
                    out["ttl_seconds"] = int(ttl_s)
                return out
            idle = int((now - existing.last_used_at).total_seconds())
            return {
                "acquired": False,
                "current_holder": existing.name,
                "since": existing.acquired_at.isoformat(),
                "idle_seconds": idle,
                "auto_release_in_seconds": max(
                    0, int(self._idle_timeout.total_seconds()) - idle
                ),
                "lease_token_required": True,
            }

    @staticmethod
    def _token_denial(holder: Holder, reason: str) -> dict:
        """Refusal when a lease exists but the caller did not prove token ownership."""
        return {
            "acquired": False,
            "reason": reason,
            "current_holder": holder.name,
            "lease_token_required": True,
            "note": "The holder_name matches but the lease_token is missing or wrong. "
                    "Knowing holder_name is not enough to re-acquire or release; "
                    "use the token returned by the original acquire().",
        }

    def release(self, serial: str, holder_name: str, session_id: Optional[str] = None,
                lease_token: Optional[str] = None) -> dict:
        """Release the claim if held by `holder_name` **and** the caller presents its token.

        Neither `holder_name` alone nor sharing the MCP session is sufficient: the
        lease is bound to the secret token returned by `acquire()`.
        """
        if not serial:
            raise ValueError("serial must not be empty")
        with self._lock:
            existing = self._holders.get(serial)
            if existing is None:
                return {"released": False, "note": "no holder"}
            if existing.name != holder_name:
                return {
                    "released": False,
                    "current_holder": existing.name,
                    "you_provided": holder_name,
                    "note": "holder_name mismatch -- only the holder can release",
                }
            if not isinstance(lease_token, str) or not lease_token:
                return {
                    "released": False,
                    "reason": "lease_token_required",
                    "current_holder": existing.name,
                    "lease_token_required": True,
                    "note": "release requires the lease_token returned by acquire()",
                }
            if not _token_matches(existing.lease_token, lease_token):
                return {
                    "released": False,
                    "reason": "invalid_lease_token",
                    "current_holder": existing.name,
                    "lease_token_required": True,
                    "note": "lease_token does not match the current holder",
                }
            held = int((self._now() - existing.acquired_at).total_seconds())
            del self._holders[serial]
            return {"released": True, "held_for_seconds": held}

    def guard(self, serial: str, session_id: Optional[str] = None,
              lease_token: Optional[str] = None) -> dict:
        """Enforced access check + auto-renew, called before every device-touching tool.

        A free device allows anyone (no token needed). While a lease is held, only
        a caller presenting the holder's ``lease_token`` is allowed; the MCP
        session id (shared by multiple agents in DSH) and ``holder_name`` are
        **never** accepted as proof, and a missing token is denied (fail closed).
        Allowed calls refresh ``last_used_at``; denied calls never renew.
        """
        if not serial:
            raise ValueError("serial must not be empty")
        with self._lock:
            self._maybe_expire_locked(serial)
            existing = self._holders.get(serial)
            if os.environ.get("FLEET_LEASE_DEBUG") == "1":
                holder = existing.name if existing else None
                tok_fp = _session_fingerprint(lease_token) if lease_token else None
                print(f"[lease] guard serial={serial} session={_session_fingerprint(session_id)} "
                      f"holder={holder} token_fp={tok_fp}",
                      file=sys.stderr, flush=True)
            if existing is None:
                return {"ok": True, "leased": False}
            if _token_matches(existing.lease_token, lease_token):
                self._holders[serial] = Holder(
                    name=existing.name,
                    acquired_at=existing.acquired_at,
                    last_used_at=self._now(),
                    lease_token=existing.lease_token,
                    session_id=existing.session_id,
                    expires_at=existing.expires_at,   # **续租不得延长 ttl 硬上限**
                )
                return {"ok": True, "leased": True, "holder": existing.name, "renewed": True}
            idle = int((self._now() - existing.last_used_at).total_seconds())
            return {
                "ok": False,
                "leased": True,
                "reason": "device_leased",
                "current_holder": existing.name,
                "lease_token_required": True,
                "idle_seconds": idle,
                "auto_release_in_seconds": max(
                    0, int(self._idle_timeout.total_seconds()) - idle
                ),
            }

    def touch(self, serial: str) -> None:
        """Refresh last_used_at if `serial` is held (called after the gate allowed the call)."""
        if not serial:
            raise ValueError("serial must not be empty")
        with self._lock:
            self._maybe_expire_locked(serial)
            existing = self._holders.get(serial)
            if existing is not None:
                self._holders[serial] = Holder(
                    name=existing.name,
                    acquired_at=existing.acquired_at,
                    last_used_at=self._now(),
                    # MUST preserve both the token and session id; dropping either
                    # used to demote the lease -> fail-open (found on canary).
                    lease_token=existing.lease_token,
                    session_id=existing.session_id,
                    expires_at=existing.expires_at,
                )

    def status(self, serial: str) -> dict:
        """Snapshot of holder state for `serial` (never exposes the lease token)."""
        if not serial:
            raise ValueError("serial must not be empty")
        with self._lock:
            self._maybe_expire_locked(serial)
            existing = self._holders.get(serial)
            if existing is None:
                return {"in_use": False, "note": "free for acquire"}
            now = self._now()
            idle = int((now - existing.last_used_at).total_seconds())
            return {
                "in_use": True,
                "holder": existing.name,
                "acquired_at": existing.acquired_at.isoformat(),
                "last_used_at": existing.last_used_at.isoformat(),
                "idle_seconds": idle,
                "auto_release_in_seconds": max(
                    0, int(self._idle_timeout.total_seconds()) - idle
                ),
                "lease_token_required": True,
                "lease_binding": "lease_token",
                "holder_session_hash": _session_fingerprint(existing.session_id),
            }

    def all_status(self) -> dict[str, dict]:
        """{serial: status_dict} for every currently-held device (tokens never exposed)."""
        with self._lock:
            self._expire_all_locked()
            result = {}
            now = self._now()
            for serial, h in self._holders.items():
                idle = int((now - h.last_used_at).total_seconds())
                result[serial] = {
                    "in_use": True,
                    "holder": h.name,
                    "acquired_at": h.acquired_at.isoformat(),
                    "last_used_at": h.last_used_at.isoformat(),
                    "idle_seconds": idle,
                    "auto_release_in_seconds": max(
                        0, int(self._idle_timeout.total_seconds()) - idle
                    ),
                    "lease_token_required": True,
                    "lease_binding": "lease_token",
                    "holder_session_hash": _session_fingerprint(h.session_id),
                }
            return result
