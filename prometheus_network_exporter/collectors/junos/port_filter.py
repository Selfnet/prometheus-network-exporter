"""Export per port series only for ports whose description is on a list.

Access switches carry ports of single customers next to the uplinks. With
``include_description`` set, every series with an ``interface`` label is
kept only when the physical port behind it has a description matching the
pattern; a logical unit such as ``mge-0/0/1.0`` counts as its port. Ports
without a description are dropped as well. The descriptions come from one
``show interfaces descriptions`` per scrape. When that RPC fails no port is
known, so every per port series is dropped rather than exported unfiltered.
"""

from __future__ import annotations

import re
from typing import FrozenSet, Optional

from .rpcs import RPCS
from .xmlutil import iter_items, text

INTERFACE_LABEL = "interface"


def physical(name: str) -> str:
    """``mge-0/0/1.0`` becomes ``mge-0/0/1``."""
    return name.split(".", 1)[0]


class PortAllowlist:
    def __init__(self, pattern: str):
        self.pattern = re.compile(pattern)
        self._allowed: Optional[FrozenSet[str]] = None

    def reset(self) -> None:
        self._allowed = None

    def allowed(self, device) -> FrozenSet[str]:
        """Physical ports whose description matches, read once per scrape."""
        if self._allowed is None:
            names = set()
            command, args = RPCS["interface_descriptions"]
            reply = device.rpc_reply(command, **args)
            if reply is not None:
                for port in iter_items(reply, ("physical-interface",)):
                    name = text(port, "name")
                    if name and self.pattern.search(text(port, "description") or ""):
                        names.add(name)
            self._allowed = frozenset(names)
        return self._allowed

    def apply(self, family, device):
        """Drop the samples of ports that are not on the list, in place."""
        if not any(INTERFACE_LABEL in sample.labels for sample in family.samples):
            return family
        allowed = self.allowed(device)
        family.samples = [
            sample
            for sample in family.samples
            if INTERFACE_LABEL not in sample.labels or physical(sample.labels[INTERFACE_LABEL]) in allowed
        ]
        return family
