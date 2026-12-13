"""SRX IPsec VPNs: IKE security associations, tunnels and their statistics.

``show security ike security-associations detail`` lists one block per IKE
gateway. A hub keeps a block for a gateway whose SA is down; a spoke without
an SA lists nothing.

``show security ipsec security-associations detail`` lists the tunnels that
are up, ``show security ipsec inactive-tunnels detail`` the ones that are not,
both with the latest tunnel events (newest first). The ESP counters come per
tunnel from ``show security ipsec statistics index <tunnel index>``; the
summed statistics without an index are not used.
"""

from __future__ import annotations

import datetime
import re
from types import SimpleNamespace
from typing import Optional

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, InfoMetricFamily

from ..base import Collector
from . import base
from .rpcs import CLI_RPC, RPCS, ipsec_statistics_args
from .xmlutil import Reader, add, find, findall, iter_items, label, localname, number, text

EXPIRES = re.compile(r"^\s*Expires in\s+([0-9]+)\s+seconds?\s*$", re.IGNORECASE)
# The SA a rekey replaced stays listed for a few seconds with this lifetime.
EXPIRED = re.compile(r"^\s*Expired\s*$", re.IGNORECASE)
EVENT_TIME = "%a %b %d %Y %H:%M:%S %z"
NAT_T_PORT = "4500"
ESP_COUNTERS = {
    "esp-encrypted-bytes": ("bytes", "encrypted"),
    "esp-decrypted-bytes": ("bytes", "decrypted"),
    "esp-encrypted-packets": ("packets", "encrypted"),
    "esp-decrypted-packets": ("packets", "decrypted"),
}


def expires_in(value: Optional[str]) -> Optional[float]:
    """``Expires in 900 seconds`` becomes 900, ``Expired`` 0; anything else is unknown."""
    if value is None:
        return None
    if EXPIRED.match(value):
        return 0.0
    match = EXPIRES.match(value)
    return float(match.group(1)) if match else None


def newest(candidates):
    """The candidate with the most lifetime left; unknown counts as least."""
    return max(candidates, key=lambda candidate: -1.0 if candidate[0] is None else candidate[0])


def event_timestamp(value: Optional[str]) -> Optional[float]:
    """``Mon Jan 05 2026 10:00:00 +0100`` as Unix time."""
    if value is None:
        return None
    try:
        return datetime.datetime.strptime(value.strip(), EVENT_TIME).timestamp()
    except ValueError:
        return None


def algorithm(value: Optional[str]) -> str:
    """``(null)`` means none: ESP without encryption reports it that way."""
    value = label(value).strip()
    return "null" if value == "(null)" else value


def latest_event(block):
    """``(time, event, repeats)`` of the newest tunnel event, or None.

    The events element holds flat triples of time, text and repeat count.
    """
    events = find(block, "sa-ipsec-tunnel-events")
    if events is None:
        return None
    current: dict = {}
    for child in events:
        if not isinstance(child.tag, str):
            continue
        name = localname(child)
        value = (child.text or "").strip()
        if name == "sa-tunnel-event-time":
            if current:
                break
            current["time"] = value
        elif name == "sa-tunnel-event":
            current["event"] = re.sub(r"\s+", " ", value)
        elif name == "sa-tunnel-event-num-times":
            current["repeats"] = value
            break
    return current or None


class IPsecCollector(Collector):
    """IKE SAs, IPsec tunnels and per tunnel ESP statistics of an SRX."""

    name = "ipsec"

    def __init__(self, device):
        super().__init__(f"{base}_ipsec", device, config={})
        self.ike_base = f"{base}_ike"
        self.reader = Reader(device.schema, self.name)

    def collect(self):
        families = self._ike()
        tunnels, tunnel_families = self._tunnels()
        families += tunnel_families
        families += self._statistics(tunnels)
        yield from self.reader.unique(families)

    # ------------------------------------------------------------------
    def _ike(self) -> list:
        labels = ["gateway"]
        f = SimpleNamespace(
            up=GaugeMetricFamily(
                f"{self.ike_base}_sa_up", "1 when the IKE SA to the gateway is up", labels=labels + ["remote_address"]
            ),
            lifetime=GaugeMetricFamily(
                f"{self.ike_base}_sa_lifetime_remaining_seconds", "Seconds until the IKE SA expires", labels=labels
            ),
            packets=CounterMetricFamily(
                f"{self.ike_base}_sa_packets", "IKE packets of the current SA", labels=labels + ["direction"]
            ),
            octets=CounterMetricFamily(
                f"{self.ike_base}_sa_bytes", "IKE bytes of the current SA", labels=labels + ["direction"]
            ),
            created=CounterMetricFamily(
                f"{self.ike_base}_sa_ipsec_sas_created", "IPsec SAs negotiated by the current IKE SA", labels=labels
            ),
            deleted=CounterMetricFamily(
                f"{self.ike_base}_sa_ipsec_sas_deleted", "IPsec SAs deleted by the current IKE SA", labels=labels
            ),
            info=InfoMetricFamily(
                f"{self.ike_base}_sa",
                "Addresses, role and algorithms of the IKE SA; nat_traversal is yes on UDP port 4500",
                labels=labels
                + ["remote_address", "remote_port", "local_address", "role", "dh_group", "encryption", "nat_traversal"],
            ),
        )
        command, args = RPCS["ike_sa"]
        reply = self.device.rpc_reply(command, **args)
        if reply is None:
            return list(vars(f).values())
        # While an IKE SA is rekeyed the gateway can be listed twice: keep
        # the SA that is up and has the most lifetime left.
        gateways: dict = {}
        for block in iter_items(reply, ("ike-security-associations-block",)):
            found = self._ike_sa(block)
            if found is not None:
                gateway, rank, sa = found
                gateways.setdefault(gateway, []).append((rank, block, sa))
        for gateway, candidates in sorted(gateways.items()):
            _, block, sa = newest(candidates)
            self._ike_block(f, gateway, block, sa)
        return list(vars(f).values())

    def _ike_sa(self, block):
        """``(gateway, rank, sa)`` of a block, None for one without a gateway."""
        read = self.reader
        if find(block, "ike-gw-name") is not None and text(block, "ike-gw-name") is None:
            # A peer that is no configured gateway opened an exchange: the
            # half-open responder SA has neither name nor lifetime.
            return None
        gateway = read.text(block, "ike-gw-name")
        sa = find(block, "ike-security-associations")
        if sa is None:
            read.record("ike-security-associations")
        if gateway is None or sa is None:
            return None
        is_up = (text(sa, "ike-sa-state") or "").upper() == "UP"
        lifetime = expires_in(text(sa, "ike-sa-lifetime"))
        return gateway, (1.0 if is_up else 0.0) * 1e9 + (lifetime or 0.0), sa

    def _ike_block(self, f, gateway, block, sa):
        read = self.reader
        gateway_labels = [gateway]
        remote = label(read.text(block, "ike-sa-remote-address"))
        state = read.text(sa, "ike-sa-state")
        is_up = (state or "").upper() == "UP"
        if state is not None:
            f.up.add_metric(gateway_labels + [remote], 1.0 if is_up else 0.0)
        raw_lifetime = read.text(sa, "ike-sa-lifetime", required=is_up)
        remaining = expires_in(raw_lifetime)
        if raw_lifetime is not None and remaining is None:
            read.unexpected_state("ike-sa-lifetime", raw_lifetime)
        add(f.lifetime, gateway_labels, remaining)
        stats = find(sa, "ike-sa-traffic-statistics")
        if stats is not None:
            for direction, prefix in (("in", "input"), ("out", "output")):
                add(f.packets, gateway_labels + [direction], read.number(stats, f"ike-sa-{prefix}-packets"))
                add(f.octets, gateway_labels + [direction], read.number(stats, f"ike-sa-{prefix}-bytes"))
        elif is_up:
            read.record("ike-sa-traffic-statistics")
        misc = find(sa, "ike-sa-misc")
        if misc is not None:
            add(f.created, gateway_labels, read.number(misc, "ike-sa-num-ipsec-sas-created"))
            add(f.deleted, gateway_labels, read.number(misc, "ike-sa-num-ipsec-sas-deleted"))
        remote_port = label(read.text(sa, "ike-sa-remote-port"))
        f.info.add_metric(
            gateway_labels,
            {
                "remote_address": remote,
                "remote_port": remote_port,
                "local_address": label(read.text(sa, "ike-sa-local-address", required=False)),
                "role": label(read.text(sa, "ike-sa-role", required=False)),
                "dh_group": label(text(sa, "ike-sa-algorithms/ike-sa-dhgroup")),
                "encryption": algorithm(text(sa, "ike-sa-algorithms/ike-sa-encryption-algorithm")),
                "nat_traversal": "yes" if remote_port == NAT_T_PORT else "no",
            },
        )

    # ------------------------------------------------------------------
    def _tunnels(self):
        labels = ["vpn"]
        f = SimpleNamespace(
            up=GaugeMetricFamily(
                f"{self.base_name}_tunnel_up",
                "1 when the tunnel has its IPsec SAs, 0 when it is listed as inactive",
                labels=labels + ["interface"],
            ),
            info=InfoMetricFamily(
                f"{self.base_name}_tunnel",
                "Bind interface, tunnel index and gateways of the tunnel",
                labels=labels + ["interface", "tunnel_index", "remote_gateway", "local_gateway", "ike_version"],
            ),
            negotiations=CounterMetricFamily(
                f"{self.base_name}_tunnel_negotiations",
                "IPsec SA negotiations of the tunnel, rekeys included",
                labels=labels,
            ),
            deletions=CounterMetricFamily(
                f"{self.base_name}_tunnel_deletions", "IPsec SA deletions of the tunnel", labels=labels
            ),
            event=InfoMetricFamily(
                f"{self.base_name}_tunnel_last_event",
                "Newest tunnel event as Junos words it",
                labels=labels + ["event"],
            ),
            event_time=GaugeMetricFamily(
                f"{self.base_name}_tunnel_last_event_timestamp_seconds",
                "Unix time of the newest tunnel event",
                labels=labels,
            ),
            repeats=GaugeMetricFamily(
                f"{self.base_name}_tunnel_last_event_repeats",
                "How often the newest tunnel event occurred in a row",
                labels=labels,
            ),
            lifetime=GaugeMetricFamily(
                f"{self.base_name}_sa_lifetime_remaining_seconds",
                "Seconds until the IPsec SA reaches its hard lifetime",
                labels=labels + ["direction"],
            ),
            sa_info=InfoMetricFamily(
                f"{self.base_name}_sa",
                "Algorithms of the IPsec SA; encryption null means ESP without encryption",
                labels=labels + ["direction", "encryption", "authentication", "replay_window"],
            ),
        )
        tunnels = {}
        seen = set()
        for key, active in (("ipsec_sa", True), ("ipsec_inactive", False)):
            command, args = RPCS[key]
            reply = self.device.rpc_reply(command, **args)
            if reply is None:
                continue
            for block in iter_items(reply, ("ipsec-security-associations-block",)):
                vpn = self.reader.text(block, "sa-vpn-name")
                # A tunnel coming up between the two RPCs is listed in both.
                if vpn is None or vpn in seen:
                    continue
                seen.add(vpn)
                index = self._tunnel_block(f, vpn, block, active)
                if index is not None:
                    tunnels[vpn] = index
        return tunnels, list(vars(f).values())

    def _tunnel_block(self, f, vpn, block, active) -> Optional[str]:
        """Exports one tunnel; returns its index when it is up and has statistics."""
        read = self.reader
        vpn_labels = [vpn]
        interface = label(read.text(block, "sa-df-bit-policy-name/sa-bind-interface"))
        index = read.text(block, "sa-tunnel-index")
        is_up = active and (read.text(block, "sa-block-state") or "").lower() == "up"
        f.up.add_metric(vpn_labels + [interface], 1.0 if is_up else 0.0)
        f.info.add_metric(
            vpn_labels,
            {
                "interface": interface,
                "tunnel_index": label(index),
                # A dynamic tunnel waiting for its peer lists the element
                # empty; only a missing element is a gap.
                "remote_gateway": label(
                    read.text(block, "sa-remote-gateway", required=find(block, "sa-remote-gateway") is None)
                ),
                "local_gateway": label(read.text(block, "sa-local-gateway", required=False)),
                "ike_version": label(read.text(block, "sa-ike-version", required=False)),
            },
        )
        device_info = find(block, "sa-dev-info")
        if device_info is not None:
            add(f.negotiations, vpn_labels, read.number(device_info, "sa-nego-num"))
            add(f.deletions, vpn_labels, read.number(device_info, "sa-del-num"))
        else:
            read.record("sa-dev-info")
        self._tunnel_event(f, vpn_labels, block)
        # During a rekey the old SA pair stays listed next to the new one
        # until it expires: per direction only the newest SA counts.
        directions: dict = {}
        for sa in findall(block, "ipsec-security-associations"):
            direction = label(read.text(sa, "sa-direction"))
            directions.setdefault(direction, []).append((expires_in(text(sa, "sa-hard-lifetime")), sa))
        for direction, candidates in sorted(directions.items()):
            self._sa(f, vpn_labels, direction, newest(candidates)[1])
        return index if is_up else None

    def _tunnel_event(self, f, vpn_labels, block):
        newest = latest_event(block)
        if newest is None:
            return
        if newest.get("event"):
            f.event.add_metric(vpn_labels, {"event": newest["event"]})
        stamp = event_timestamp(newest.get("time"))
        if newest.get("time") and stamp is None:
            self.reader.unexpected_state("sa-tunnel-event-time", newest.get("time"))
        add(f.event_time, vpn_labels, stamp)
        add(f.repeats, vpn_labels, number(newest.get("repeats")))

    def _sa(self, f, vpn_labels, direction, sa):
        read = self.reader
        raw = read.text(sa, "sa-hard-lifetime")
        remaining = expires_in(raw)
        if raw is not None and remaining is None:
            read.unexpected_state("sa-hard-lifetime", raw)
        add(f.lifetime, vpn_labels + [direction], remaining)
        f.sa_info.add_metric(
            vpn_labels,
            {
                "direction": direction,
                "encryption": algorithm(read.text(sa, "sa-encryption-algorithm")),
                "authentication": algorithm(read.text(sa, "sa-authentication-algorithm")),
                "replay_window": label(text(sa, "sa-replay-window-size")),
            },
        )

    # ------------------------------------------------------------------
    def _statistics(self, tunnels: dict) -> list:
        read = self.reader
        labels = ["vpn", "direction"]
        esp = {
            "bytes": CounterMetricFamily(
                f"{self.base_name}_esp_bytes", "ESP bytes encrypted and decrypted on the tunnel", labels=labels
            ),
            "packets": CounterMetricFamily(
                f"{self.base_name}_esp_packets", "ESP packets encrypted and decrypted on the tunnel", labels=labels
            ),
        }
        errors = CounterMetricFamily(
            f"{self.base_name}_errors",
            "IPsec packets dropped on the tunnel, by Junos error counter",
            labels=["vpn", "counter"],
        )
        families = list(esp.values()) + [errors]
        for vpn, index in sorted(tunnels.items()):
            reply = self.device.rpc_reply(CLI_RPC, **ipsec_statistics_args(index))
            if reply is None:
                continue
            statistics = next(iter_items(reply, ("esp-statistics",)), None)
            if statistics is None:
                read.record("esp-statistics")
            else:
                for field, (kind, direction) in ESP_COUNTERS.items():
                    add(esp[kind], [vpn, direction], read.number(statistics, field))
            error_block = next(iter_items(reply, ("error-statistics",)), None)
            if error_block is None:
                read.record("error-statistics")
                continue
            for child in error_block:
                if not isinstance(child.tag, str) or len(child):
                    continue
                add(errors, [vpn, localname(child).replace("-", "_")], number(child.text))
        return families
