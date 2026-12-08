"""Web Dashboard package (lazy exports to keep worker subprocesses lightweight)."""
from __future__ import annotations

__all__ = [
    "APIError",
    "BotFacade",
    "CONFIRMED_ENTRY_CHECK",
    "ConfirmedEntryCheck",
    "Dashboard",
    "DashboardConfig",
    "summon_dashboard_url",
]

_SERVER_EXPORTS = {
    "APIError",
    "CONFIRMED_ENTRY_CHECK",
    "ConfirmedEntryCheck",
    "Dashboard",
    "DashboardConfig",
    "summon_dashboard_url",
}


def __getattr__(name: str):
    if name == "BotFacade":
        from .bot_facade import BotFacade
        return BotFacade
    if name in _SERVER_EXPORTS:
        from . import server
        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
