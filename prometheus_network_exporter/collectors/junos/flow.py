"""SRX flow sessions, flow forwarding counters and SPU load.

``show security flow session summary`` counts the sessions by kind and gives
the size of the session table. ``show security flow statistics`` counts the
packets the flow module handled, including fragments created before and
after IPsec encryption. ``show security monitoring`` reports CPU, memory and
sessions per SPU; branch SRX report the central point sessions as ``N/A``,
which is no gap.

A chassis cluster answers once per node; every series carries ``node``
(``node0``, ``node1``), empty on a standalone SRX.
"""

from __future__ import annotations

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

from ..base import Collector
from . import base
from .rpcs import RPCS
from .xmlutil import Reader, add, iter_items, label, re_name

SESSION_KINDS = {
    "unicast": "active-unicast-sessions",
    "multicast": "active-multicast-sessions",
    "services_offload": "active-services-offload-sessions",
    "drop": "active-drop-sessions",
    "valid": "active-session-valid",
    "pending": "active-session-pending",
    "invalidated": "active-session-invalidated",
    "other": "active-session-other",
}
PACKET_COUNTERS = {
    "rx": "flow-pkt-count-rx",
    "tx": "flow-pkt-count-tx",
    "fwd": "flow-pkt-count-fwd",
    "copy": "flow-pkt-count-copy",
    "drop": "flow-pkt-count-drop",
    "llf_prd": "flow-llf-pkt-count-prd",
}
FRAGMENT_COUNTERS = {
    "fwd": "flow-frag-count-fwd",
    "tunnel_pre": "tunnel-frag-gen-pre",
    "tunnel_post": "tunnel-frag-gen-post",
}


class FlowCollector(Collector):
    """``show security flow session summary``, ``flow statistics`` and ``monitoring``."""

    name = "flow"

    def __init__(self, device):
        super().__init__(f"{base}_flow", device, config={})
        self.spu_base = f"{base}_spu"
        self.reader = Reader(device.schema, self.name)

    def collect(self):
        yield from self.reader.unique(self._sessions() + self._statistics() + self._spu())

    def _reply(self, key):
        command, args = RPCS[key]
        return self.device.rpc_reply(command, **args)

    def _sessions(self) -> list:
        read = self.reader
        labels = ["node"]
        active = GaugeMetricFamily(f"{self.base_name}_sessions_active", "Active flow sessions", labels=labels)
        maximum = GaugeMetricFamily(f"{self.base_name}_sessions_max", "Size of the flow session table", labels=labels)
        kinds = GaugeMetricFamily(
            f"{self.base_name}_sessions", "Active flow sessions by kind", labels=labels + ["kind"]
        )
        failed = CounterMetricFamily(
            f"{self.base_name}_sessions_failed", "Flow sessions that could not be created", labels=labels
        )
        families = [active, maximum, kinds, failed]
        reply = self._reply("flow_session_summary")
        if reply is None:
            return families
        for summary in iter_items(reply, ("flow-session-summary-information",)):
            node = [re_name(summary)]
            add(active, node, read.number(summary, "active-sessions"))
            add(maximum, node, read.number(summary, "max-sessions"))
            add(failed, node, read.number(summary, "failed-sessions"))
            for kind, field in SESSION_KINDS.items():
                add(kinds, node + [kind], read.number(summary, field, required=False))
        return families

    def _statistics(self) -> list:
        read = self.reader
        packets = CounterMetricFamily(
            f"{self.base_name}_packets", "Packets handled by the flow module", labels=["node", "counter"]
        )
        fragments = CounterMetricFamily(
            f"{self.base_name}_fragments",
            "Fragments forwarded and created before (tunnel_pre) or after (tunnel_post) IPsec encryption",
            labels=["node", "counter"],
        )
        families = [packets, fragments]
        reply = self._reply("flow_statistics")
        if reply is None:
            return families
        for statistics in iter_items(reply, ("flow-statistics-all",)):
            node = [re_name(statistics)]
            for counter, field in PACKET_COUNTERS.items():
                add(packets, node + [counter], read.number(statistics, field, required=False))
            for counter, field in FRAGMENT_COUNTERS.items():
                add(fragments, node + [counter], read.number(statistics, field, required=False))
        return families

    def _spu(self) -> list:
        read = self.reader
        labels = ["node", "fpc", "pic"]
        cpu = GaugeMetricFamily(f"{self.spu_base}_cpu_ratio", "CPU utilization of the SPU", labels=labels)
        memory = GaugeMetricFamily(f"{self.spu_base}_memory_ratio", "Memory utilization of the SPU", labels=labels)
        sessions = GaugeMetricFamily(f"{self.spu_base}_flow_sessions", "Flow sessions on the SPU", labels=labels)
        maximum = GaugeMetricFamily(
            f"{self.spu_base}_flow_sessions_max", "Flow sessions the SPU can hold", labels=labels
        )
        families = [cpu, memory, sessions, maximum]
        reply = self._reply("security_monitoring")
        if reply is None:
            return families
        for spu in iter_items(reply, ("performance-summary-statistics",)):
            spu_labels = [re_name(spu), label(read.text(spu, "fpc-number")), label(read.text(spu, "pic-number"))]
            utilization = read.number(spu, "spu-cpu-utilization")
            add(cpu, spu_labels, None if utilization is None else utilization / 100)
            utilization = read.number(spu, "spu-memory-utilization")
            add(memory, spu_labels, None if utilization is None else utilization / 100)
            add(sessions, spu_labels, read.number(spu, "spu-current-flow-session"))
            add(maximum, spu_labels, read.number(spu, "spu-max-flow-session"))
        return families
