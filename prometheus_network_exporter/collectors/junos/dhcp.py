"""Clients of the DHCP local server (jdhcpd), for example on a SRX.

``show dhcp server binding summary`` counts the DHCPv4 clients by state::

    3 clients, (2 init, 1 bound, 0 selecting, 0 requesting, 0 renewing, 0 releasing)

The reply is read as text, the format Juniper documents; the command lists
no client, so neither addresses nor names reach the metrics. It is asked
without a routing instance.

A device without a DHCP server answers with the warning ``subsystem not
running``, which the RPC ignores: no series and no failed RPC.
"""

from __future__ import annotations

import re

from prometheus_client.core import GaugeMetricFamily

from ..base import Collector
from . import base
from .rpcs import RPCS
from .xmlutil import Reader, all_text, iter_items, re_name

SUMMARY = re.compile(r"^\s*(?P<node>node\d+):\s*$|^\s*\d+ clients?,\s*\((?P<states>[^)]*)\)", re.MULTILINE)
STATE = re.compile(r"(\d+)\s+([a-z]+)")


class DHCPServerCollector(Collector):
    """``show dhcp server binding summary``."""

    name = "dhcp_server"

    def __init__(self, device):
        super().__init__(f"{base}_dhcp_server", device, config={})
        self.reader = Reader(device.schema, self.name)

    def collect(self):
        command, args = RPCS["dhcp_server_summary"]
        reply = self.device.rpc_reply(command, **args)
        # PyEZ returns a bare True for an ignored warning.
        if not hasattr(reply, "iter"):
            return
        clients = GaugeMetricFamily(
            f"{self.base_name}_clients",
            "DHCPv4 clients of the local DHCP server by state; bound clients hold a lease",
            labels=["node", "state"],
        )
        for output in iter_items(reply, ("output",)):
            node = re_name(output)
            for match in SUMMARY.finditer(all_text(output)):
                if match["node"]:
                    node = match["node"]
                    continue
                for count, state in STATE.findall(match["states"]):
                    clients.add_metric([node, state], float(count))
        if not clients.samples:
            self.reader.record("summary")
        yield from self.reader.unique([clients])
