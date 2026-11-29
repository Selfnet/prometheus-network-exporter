"""Power over Ethernet: per port power and state, per controller budget.

``show poe interface`` lists every PoE capable port with its admin state,
whether it delivers power, the configured limit and the power drawn. The
values carry a ``W`` suffix (``5.2W``). ``show poe controller`` reports the
budget of each PoE controller and the power it delivers in total.
"""

from __future__ import annotations

import re
from typing import Optional

from prometheus_client.core import GaugeMetricFamily, InfoMetricFamily

from ..base import Collector
from . import base
from .rpcs import RPCS
from .xmlutil import Reader, add, iter_items, label, number, text

WATTS = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*W\s*$")


def watts(value: Optional[str]) -> Optional[float]:
    """``5.2W`` becomes 5.2; anything else is unknown."""
    if value is None:
        return None
    match = WATTS.match(value)
    return number(match.group(1)) if match else None


class PoECollector(Collector):
    """``show poe interface`` and ``show poe controller``."""

    name = "poe"

    def __init__(self, device):
        super().__init__(f"{base}_poe", device, config={})
        self.reader = Reader(device.schema, self.name)

    def collect(self):
        yield from self.reader.unique(self._interfaces() + self._controllers())

    def _interfaces(self) -> list:
        read = self.reader
        labels = ["interface"]
        enabled = GaugeMetricFamily(
            f"{self.base_name}_interface_enabled", "1 when PoE is enabled on the port", labels=labels
        )
        delivering = GaugeMetricFamily(
            f"{self.base_name}_interface_delivering",
            "1 when the port delivers power (status ON)",
            labels=labels,
        )
        power = GaugeMetricFamily(
            f"{self.base_name}_interface_power_watts", "Power drawn by the device on the port", labels=labels
        )
        limit = GaugeMetricFamily(
            f"{self.base_name}_interface_power_limit_watts", "Power limit of the port", labels=labels
        )
        info = InfoMetricFamily(
            f"{self.base_name}_interface",
            "PoE class and priority of the port",
            labels=labels + ["class", "priority"],
        )
        families = [enabled, delivering, power, limit, info]
        command, args = RPCS["poe_interfaces"]
        reply = self.device.rpc_reply(command, **args)
        if reply is None:
            return families
        for port in iter_items(reply, ("interface-information",)):
            name = read.text(port, "interface-name")
            if name is None:
                continue
            port_labels = [name]
            state = read.text(port, "interface-enabled")
            if state is not None:
                enabled.add_metric(port_labels, 1.0 if state.lower() == "enabled" else 0.0)
            status = read.text(port, "interface-status")
            if status is not None:
                delivering.add_metric(port_labels, 1.0 if status.upper() == "ON" else 0.0)
            add(power, port_labels, self._watts(port, "interface-power"))
            add(limit, port_labels, self._watts(port, "interface-power-limit"))
            info.add_metric(
                port_labels + [label(text(port, "interface-class")), label(text(port, "interface-priority"))], {}
            )
        return families

    def _controllers(self) -> list:
        labels = ["controller"]
        maximum = GaugeMetricFamily(
            f"{self.base_name}_controller_max_power_watts", "PoE budget of the controller", labels=labels
        )
        power = GaugeMetricFamily(
            f"{self.base_name}_controller_power_watts", "Power the controller delivers in total", labels=labels
        )
        guard_band = GaugeMetricFamily(
            f"{self.base_name}_controller_guard_band_watts",
            "Power held back from the budget as a reserve",
            labels=labels,
        )
        info = InfoMetricFamily(
            f"{self.base_name}_controller",
            "Power management mode, status and LLDP priority of the controller",
            labels=labels + ["management", "status", "lldp_priority"],
        )
        families = [maximum, power, guard_band, info]
        command, args = RPCS["poe_controller"]
        reply = self.device.rpc_reply(command, **args)
        if reply is None:
            return families
        for controller in iter_items(reply, ("controller-information",)):
            controller_labels = [label(self.reader.text(controller, "controller-number"))]
            add(maximum, controller_labels, self._watts(controller, "controller-maxpower"))
            add(power, controller_labels, self._watts(controller, "controller-power"))
            add(guard_band, controller_labels, self._watts(controller, "controller-guardband"))
            info.add_metric(
                controller_labels
                + [
                    label(text(controller, "controller-management")),
                    label(text(controller, "controller-status")),
                    label(text(controller, "controller-lldp-priority")),
                ],
                {},
            )
        return families

    def _watts(self, element, path: str) -> Optional[float]:
        raw = self.reader.text(element, path)
        value = watts(raw)
        if raw is not None and value is None:
            self.reader.unexpected_state(path, raw)
        return value
