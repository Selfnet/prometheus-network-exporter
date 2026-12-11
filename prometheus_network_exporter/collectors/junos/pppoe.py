"""PPPoE client sessions of an SRX.

``show pppoe interfaces extensive`` lists every PPPoE interface with its
session state, uptime and access concentrator. ``show pppoe statistics``
counts the discovery packets since boot: every new session receives one PADS.

A device without PPPoE answers with the warning ``pppoe subsystem not
running``. The RPCs ignore that warning, so such a device reports no series
and no failed RPC.
"""

from __future__ import annotations

import re
from typing import Optional

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, InfoMetricFamily

from ..base import Collector
from . import base
from .rpcs import RPCS
from .xmlutil import Reader, add, iter_items, label, localname, number, text

UPTIME = re.compile(
    r"^\s*(?:(?P<weeks>[0-9]+)w\s*)?(?:(?P<days>[0-9]+)d\s*)?"
    r"(?P<hours>[0-9]+):(?P<minutes>[0-9]{2})(?::(?P<seconds>[0-9]{2}))?\s*$"
)
DISCOVERY = re.compile(r"^(pad[iorst])-(sent|received)$")
SESSION_UP = "session up"


def uptime(value: Optional[str]) -> Optional[float]:
    """``2d 03:04`` (days, hours, minutes) becomes seconds; unknown text is None."""
    if value is None:
        return None
    match = UPTIME.match(value)
    if not match:
        return None
    parts = {key: int(found) if found else 0 for key, found in match.groupdict().items()}
    return float(
        parts["weeks"] * 604800
        + parts["days"] * 86400
        + parts["hours"] * 3600
        + parts["minutes"] * 60
        + parts["seconds"]
    )


def element(reply):
    """The reply element, None for the bare ``True`` PyEZ returns for an empty reply."""
    return reply if hasattr(reply, "iter") else None


class PPPoECollector(Collector):
    """``show pppoe interfaces extensive`` and ``show pppoe statistics``."""

    name = "pppoe"

    def __init__(self, device):
        super().__init__(f"{base}_pppoe", device, config={})
        self.reader = Reader(device.schema, self.name)

    def collect(self):
        yield from self.reader.unique(self._interfaces() + self._statistics())

    def _reply(self, key):
        command, args = RPCS[key]
        return element(self.device.rpc_reply(command, **args))

    def _interfaces(self) -> list:
        read = self.reader
        labels = ["interface"]
        up = GaugeMetricFamily(
            f"{self.base_name}_session_up",
            "1 when the PPPoE session is up",
            labels=labels + ["underlying_interface"],
        )
        session_uptime = GaugeMetricFamily(
            f"{self.base_name}_session_uptime_seconds",
            "Age of the PPPoE session; it drops with every new session",
            labels=labels,
        )
        info = InfoMetricFamily(
            f"{self.base_name}_session",
            "State, underlying interface and access concentrator of the PPPoE session",
            labels=labels + ["underlying_interface", "state", "ac_name", "service_name"],
        )
        families = [up, session_uptime, info]
        reply = self._reply("pppoe_interfaces")
        if reply is None:
            return families
        for interface in iter_items(reply, ("pppoe-interface",)):
            name = read.text(interface, "interface-name")
            if name is None:
                continue
            underlying = label(read.text(interface, "underlying-interface-name"))
            state = read.text(interface, "state")
            is_up = (state or "").lower() == SESSION_UP
            if state is not None:
                up.add_metric([name, underlying], 1.0 if is_up else 0.0)
            raw = read.text(interface, "session-uptime", required=is_up)
            seconds = uptime(raw)
            if raw is not None and seconds is None:
                read.unexpected_state("session-uptime", raw)
            add(session_uptime, [name], seconds)
            info.add_metric(
                [name],
                {
                    "underlying_interface": underlying,
                    "state": label(state),
                    "ac_name": label(text(interface, "ac-name-session")),
                    "service_name": label(text(interface, "service-name")),
                },
            )
        return families

    def _statistics(self) -> list:
        read = self.reader
        active = GaugeMetricFamily(f"{self.base_name}_active_sessions", "PPPoE sessions that are up")
        packets = CounterMetricFamily(
            f"{self.base_name}_packets",
            "PPPoE discovery packets since boot; one PADS received per new session",
            labels=["packet", "direction"],
        )
        errors = CounterMetricFamily(
            f"{self.base_name}_errors", "PPPoE discovery errors and timeouts since boot", labels=["counter"]
        )
        families = [active, packets, errors]
        reply = self._reply("pppoe_statistics")
        if reply is None:
            return families
        # pppoe-statistics and pppoe-counters are siblings.
        for statistics in iter_items(reply, ("pppoe-statistics",)):
            add(active, [], read.number(statistics, "active-sessions"))
        counters = next(iter_items(reply, ("pppoe-counters",)), None)
        if counters is None:
            read.record("pppoe-counters")
        else:
            for child in counters:
                if not isinstance(child.tag, str) or len(child):
                    continue
                name = localname(child)
                value = number(child.text)
                match = DISCOVERY.match(name)
                if match:
                    add(packets, [match.group(1), match.group(2)], value)
                else:
                    add(errors, [name.replace("-", "_")], value)
        return families
