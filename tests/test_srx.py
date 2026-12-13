"""SRX: IPsec VPNs, flow sessions, SPU load, PPPoE and OSPF in routing instances."""

import datetime

import pytest

from prometheus_network_exporter.collectors.junos.ipsec import event_timestamp, expires_in
from prometheus_network_exporter.collectors.junos.pppoe import uptime

from .conftest import SYNTHETIC, make_device, samples, scrape, value

SRX_TYPES = ["ipsec", "flow", "pppoe"]
NOT_RUNNING = """<rpc-reply xmlns:junos="http://xml.juniper.net/junos/23.4R2/junos">
    <xnm:warning xmlns="http://xml.juniper.net/xnm/1.1/xnm" xmlns:xnm="http://xml.juniper.net/xnm/1.1/xnm">
        <message>pppoe subsystem not running - not needed by configuration.</message>
        <reason><daemon>pppoe</daemon><process-not-configured/></reason>
    </xnm:warning>
    <cli><banner></banner></cli>
</rpc-reply>"""


@pytest.fixture
def found():
    return samples(scrape(make_device(SYNTHETIC, types=SRX_TYPES)))


def copy(tmp_path, *names):
    for name in names:
        (tmp_path / f"{name}.xml").write_bytes((SYNTHETIC / f"{name}.xml").read_bytes())


def test_parsers():
    assert expires_in("Expires in 900 seconds") == 900
    assert expires_in("") is None
    assert expires_in("Expired") == 0
    stamp = datetime.datetime(2026, 1, 5, 9, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
    assert event_timestamp("Mon Jan 05 2026 10:00:00 +0100") == stamp
    assert event_timestamp("yesterday") is None
    assert uptime("2d 03:04") == 2 * 86400 + 3 * 3600 + 4 * 60
    assert uptime("1w 2d 00:01:05") == 9 * 86400 + 65
    assert uptime("19:06") == 19 * 3600 + 6 * 60
    assert uptime("soon") is None


def test_ike_sa_per_gateway(found):
    assert value(found, "pyez_junos_ike_sa_up", gateway="example-spoke-a", remote_address="198.51.100.10") == 1
    assert value(found, "pyez_junos_ike_sa_up", gateway="example-spoke-b", remote_address="203.0.113.20") == 0
    assert value(found, "pyez_junos_ike_sa_lifetime_remaining_seconds", gateway="example-spoke-a") == 900
    # A down SA has no lifetime; unknown is not exported as zero.
    assert not [
        s for s in found["pyez_junos_ike_sa_lifetime_remaining_seconds"] if s[0]["gateway"] == "example-spoke-b"
    ]
    assert value(found, "pyez_junos_ike_sa_packets_total", gateway="example-spoke-b", direction="out") == 1
    assert value(found, "pyez_junos_ike_sa_packets_total", gateway="example-spoke-b", direction="in") == 0
    assert value(found, "pyez_junos_ike_sa_ipsec_sas_created_total", gateway="example-spoke-a") == 2
    info = "pyez_junos_ike_sa_info"
    assert value(found, info, gateway="example-spoke-a", nat_traversal="yes", encryption="aes256-cbc") == 1
    assert value(found, info, gateway="example-spoke-b", nat_traversal="no", dh_group="unknown") == 1


def test_tunnels_up_and_down(found):
    assert value(found, "pyez_junos_ipsec_tunnel_up", vpn="example-spoke-a", interface="st0.1") == 1
    assert value(found, "pyez_junos_ipsec_tunnel_up", vpn="example-spoke-b", interface="st0.2") == 0
    assert value(found, "pyez_junos_ipsec_tunnel_info", vpn="example-spoke-b", tunnel_index="131074") == 1
    assert value(found, "pyez_junos_ipsec_tunnel_negotiations_total", vpn="example-spoke-a") == 500
    assert value(found, "pyez_junos_ipsec_tunnel_deletions_total", vpn="example-spoke-a") == 3


def test_newest_tunnel_event(found):
    event = "No response from peer. Negotiation failed"
    assert value(found, "pyez_junos_ipsec_tunnel_last_event_info", vpn="example-spoke-b", event=event) == 1
    assert value(found, "pyez_junos_ipsec_tunnel_last_event_repeats", vpn="example-spoke-b") == 40
    stamp = event_timestamp("Mon Jan 05 2026 10:30:00 +0100")
    assert value(found, "pyez_junos_ipsec_tunnel_last_event_timestamp_seconds", vpn="example-spoke-b") == stamp
    assert len(found["pyez_junos_ipsec_tunnel_last_event_info"]) == 2


def test_sa_lifetime_and_null_encryption(found):
    lifetime = "pyez_junos_ipsec_sa_lifetime_remaining_seconds"
    assert value(found, lifetime, vpn="example-spoke-a", direction="inbound") == 3000
    info = "pyez_junos_ipsec_sa_info"
    assert value(found, info, vpn="example-spoke-a", direction="outbound", encryption="null") == 1
    assert value(found, info, vpn="example-spoke-a", direction="inbound", authentication="hmac-sha256-128") == 1


def test_esp_statistics_per_tunnel(found):
    assert value(found, "pyez_junos_ipsec_esp_packets_total", vpn="example-spoke-a", direction="decrypted") == 6000
    assert value(found, "pyez_junos_ipsec_esp_bytes_total", vpn="example-spoke-a", direction="encrypted") == 500000
    assert value(found, "pyez_junos_ipsec_errors_total", vpn="example-spoke-a", counter="replay_errors") == 12
    errors = "pyez_junos_ipsec_errors_total"
    assert value(found, errors, vpn="example-spoke-a", counter="esp_authentication_failures") == 2
    # Only tunnels that are up are asked for statistics.
    assert not [s for s in found["pyez_junos_ipsec_esp_packets_total"] if s[0]["vpn"] == "example-spoke-b"]


def test_statistics_are_asked_by_tunnel_index():
    device = make_device(SYNTHETIC, types=["ipsec"])
    scrape(device)
    assert "ipsec_statistics_131073" in device.device.rpc.calls
    assert device.rpc_failed == set()


def test_tunnel_listed_twice_counts_once(tmp_path):
    copy(tmp_path, "ipsec_sa", "ipsec_statistics_131073")
    # The tunnel came up between the two RPCs: still in the inactive list.
    inactive = (SYNTHETIC / "ipsec_inactive.xml").read_text().replace("example-spoke-b", "example-spoke-a")
    (tmp_path / "ipsec_inactive.xml").write_text(inactive)
    found = samples(scrape(make_device(tmp_path, types=["ipsec"])))
    assert value(found, "pyez_junos_ipsec_tunnel_up", vpn="example-spoke-a") == 1
    assert not found.get("pyez_junos_xml_missing_fields")


def test_spoke_without_inactive_tunnels_or_ike_sa(tmp_path):
    copy(tmp_path, "ipsec_sa", "ipsec_statistics_131073")
    empty = '<rpc-reply><ipsec-security-associations-information style="detail"/></rpc-reply>'
    (tmp_path / "ipsec_inactive.xml").write_text(empty)
    (tmp_path / "ike_sa.xml").write_text(
        '<rpc-reply><ike-security-associations-information style="detail"/></rpc-reply>'
    )
    device = make_device(tmp_path, types=["ipsec"])
    found = samples(scrape(device))
    assert value(found, "pyez_junos_ipsec_tunnel_up", vpn="example-spoke-a") == 1
    assert "pyez_junos_ike_sa_up" not in found
    assert not found.get("pyez_junos_xml_missing_fields")
    assert device.rpc_failed == set()


def test_flow_sessions(found):
    assert value(found, "pyez_junos_flow_sessions_active") == 910
    assert value(found, "pyez_junos_flow_sessions_max") == 100000
    assert value(found, "pyez_junos_flow_sessions_failed_total") == 7
    assert value(found, "pyez_junos_flow_sessions", kind="invalidated") == 5
    assert value(found, "pyez_junos_flow_sessions", kind="drop") == 2


def test_flow_packets_and_tunnel_fragments(found):
    assert value(found, "pyez_junos_flow_packets_total", counter="drop") == 200
    assert value(found, "pyez_junos_flow_fragments_total", counter="tunnel_post") == 100
    assert value(found, "pyez_junos_flow_fragments_total", counter="tunnel_pre") == 1000
    # The session gauge in the statistics duplicates the summary.
    assert not [s for s in found["pyez_junos_flow_packets_total"] if s[0]["counter"] == "session_count_valid"]


def test_spu_load_without_central_point(found):
    assert value(found, "pyez_junos_spu_cpu_ratio", fpc="0", pic="0") == 0.25
    assert value(found, "pyez_junos_spu_memory_ratio", fpc="0", pic="0") == 0.5
    assert value(found, "pyez_junos_spu_flow_sessions_max", fpc="0", pic="0") == 100000
    assert not found.get("pyez_junos_xml_missing_fields")


def test_pppoe_session(found):
    assert value(found, "pyez_junos_pppoe_session_up", interface="pp0.0", underlying_interface="ge-0/0/0.0") == 1
    assert value(found, "pyez_junos_pppoe_session_uptime_seconds", interface="pp0.0") == 2 * 86400 + 3 * 3600 + 4 * 60
    assert value(found, "pyez_junos_pppoe_session_info", interface="pp0.0", ac_name="example-bng") == 1
    assert value(found, "pyez_junos_pppoe_active_sessions") == 1
    assert value(found, "pyez_junos_pppoe_packets_total", packet="pads", direction="received") == 2000
    assert value(found, "pyez_junos_pppoe_errors_total", counter="pado_recv_err") == 500


def test_pppoe_not_configured_is_no_failure(tmp_path):
    (tmp_path / "pppoe_interfaces.xml").write_text(NOT_RUNNING)
    (tmp_path / "pppoe_statistics.xml").write_text(NOT_RUNNING)
    device = make_device(tmp_path, types=["pppoe"])
    found = samples(scrape(device))
    assert "pyez_junos_pppoe_session_up" not in found
    assert device.rpc_failed == set()
    assert device.collector_failed == set()
    assert not found.get("pyez_junos_xml_missing_fields")


def test_ospf_neighbors_of_routing_instances(tmp_path):
    copy(tmp_path, "ospf_neighbor", "ospf3_neighbor")
    uplink = (SYNTHETIC / "ospf_neighbor.xml").read_text()
    # Same reply shape; a neighbour on another interface.
    interface = uplink.split("<interface-name>", 1)[1].split("</interface-name>", 1)[0]
    (tmp_path / "ospf_neighbor_uplink.xml").write_text(uplink.replace(interface, "ge-0/0/8.0"))
    device = make_device(tmp_path, types=["ospf_neighbors"], options={"ospf_instances": ["master", "uplink"]})
    found = samples(scrape(device))
    assert "ospf_neighbor_uplink" in device.device.rpc.calls
    interfaces = {labels["interface"] for labels, _ in found["pyez_junos_ospf_neighbor_up_seconds"]}
    assert interface in interfaces and "ge-0/0/8.0" in interfaces
    # ospf3 has no uplink instance here: reported as a failed RPC, the rest stays.
    assert device.rpc_failed == {"ospf3_neighbor_uplink"}
    # Only the neighbours: no database, routes or statistics.
    assert "pyez_junos_ospf_database_lsa_count" not in found
    assert not [name for name in device.device.rpc.calls if "database" in name or "statistics" in name]


def test_ospf_neighbors_default_instance_only():
    device = make_device(SYNTHETIC, types=["ospf_neighbors"])
    scrape(device)
    assert sorted(device.device.rpc.calls) == ["ospf3_neighbor", "ospf_neighbor"]


def cluster(inner: str) -> str:
    """A chassis cluster reply: the same answer from node0 and node1."""
    items = "".join(
        f"<multi-routing-engine-item><re-name>{node}</re-name>{inner.format(node=n)}</multi-routing-engine-item>"
        for n, node in enumerate(("node0", "node1"))
    )
    return (
        '<rpc-reply xmlns:junos="http://xml.juniper.net/junos/23.4R2/junos">'
        f"<multi-routing-engine-results>{items}</multi-routing-engine-results>"
        "<cli><banner>{primary:node0}</banner></cli></rpc-reply>"
    )


def test_flow_of_a_chassis_cluster_per_node(tmp_path):
    # Each node of an SRX chassis cluster answers in its own
    # multi-routing-engine-item; without the node label they collided.
    flow = (
        '<security-flow-information xmlns="http://xml.juniper.net/junos/23.4R0/junos-flow">'
        "{0}</security-flow-information>"
    )
    (tmp_path / "flow_session_summary.xml").write_text(
        cluster(
            flow.format(
                "<flow-session-information><flow-session-summary-information>"
                "<active-unicast-sessions>30{node}</active-unicast-sessions><failed-sessions>0</failed-sessions>"
                "<active-sessions>34{node}</active-sessions><max-sessions>384000</max-sessions>"
                "</flow-session-summary-information></flow-session-information>"
            )
        )
    )
    (tmp_path / "flow_statistics.xml").write_text(
        cluster(
            flow.format(
                "<flow-statistics-all><flow-pkt-count-rx>100{node}</flow-pkt-count-rx>"
                "<flow-frag-count-fwd>4{node}</flow-frag-count-fwd></flow-statistics-all>"
            )
        )
    )
    (tmp_path / "security_monitoring.xml").write_text(
        cluster(
            "<performance-summary-information><performance-summary-statistics>"
            "<fpc-number>0</fpc-number><pic-number>0</pic-number>"
            "<spu-cpu-utilization>{node}</spu-cpu-utilization><spu-memory-utilization>59</spu-memory-utilization>"
            "<spu-current-flow-session>405</spu-current-flow-session>"
            "<spu-max-flow-session>384000</spu-max-flow-session>"
            "</performance-summary-statistics></performance-summary-information>"
        )
    )
    found = samples(scrape(make_device(tmp_path, types=["flow"])))
    assert value(found, "pyez_junos_flow_sessions_active", node="node0") == 340
    assert value(found, "pyez_junos_flow_sessions_active", node="node1") == 341
    assert value(found, "pyez_junos_flow_fragments_total", node="node1", counter="fwd") == 41
    assert value(found, "pyez_junos_spu_cpu_ratio", node="node1", fpc="0", pic="0") == 0.01
    assert not found.get("pyez_junos_xml_missing_fields")


def test_dynamic_tunnel_without_remote_gateway_is_no_gap(tmp_path):
    # A dynamic tunnel waiting for a peer lists sa-remote-gateway empty.
    copy(tmp_path, "ike_sa", "ipsec_sa")
    inactive = (SYNTHETIC / "ipsec_inactive.xml").read_text()
    remote = inactive.split("<sa-remote-gateway>", 1)[1].split("</sa-remote-gateway>", 1)[0]
    (tmp_path / "ipsec_inactive.xml").write_text(
        inactive.replace(f"<sa-remote-gateway>{remote}</sa-remote-gateway>", "<sa-remote-gateway></sa-remote-gateway>")
    )
    found = samples(scrape(make_device(tmp_path, types=["ipsec"])))
    assert value(found, "pyez_junos_ipsec_tunnel_info", vpn="example-spoke-b")
    labels = [labels for labels, _ in found["pyez_junos_ipsec_tunnel_info"] if labels["vpn"] == "example-spoke-b"]
    assert labels[0]["remote_gateway"] == ""
    assert not [
        labels for labels, v in found.get("pyez_junos_xml_missing_fields", []) if labels["field"] == "sa-remote-gateway"
    ]


def gaps(found):
    return {labels["field"] for labels, v in found.get("pyez_junos_xml_missing_fields", []) if v}


@pytest.mark.parametrize("old_lifetime", ["Expires in 40 seconds", "Expired"])
def test_rekey_keeps_the_newest_sa_per_direction(tmp_path, old_lifetime):
    # During a rekey the replaced SA pair stays listed next to the new one,
    # first with a few seconds left, then as "Expired".
    copy(tmp_path, "ike_sa", "ipsec_inactive")
    reply = (SYNTHETIC / "ipsec_sa.xml").read_text()
    first = reply.index("<ipsec-security-associations>")
    last = reply.index("</ipsec-security-associations-block>")
    new_pair = reply[first:last]
    old_pair = new_pair.replace("Expires in 3000 seconds", old_lifetime).replace(
        "<sa-encryption-algorithm>(null)", "<sa-encryption-algorithm>aes-256-cbc"
    )
    (tmp_path / "ipsec_sa.xml").write_text(reply[:first] + old_pair + new_pair + reply[last:])
    found = samples(scrape(make_device(tmp_path, types=["ipsec"])))
    for direction in ("inbound", "outbound"):
        lifetimes = [
            v
            for labels, v in found["pyez_junos_ipsec_sa_lifetime_remaining_seconds"]
            if labels["vpn"] == "example-spoke-a" and labels["direction"] == direction
        ]
        assert lifetimes == [3000]
    encryption = {
        labels["encryption"] for labels, _ in found["pyez_junos_ipsec_sa_info"] if labels["vpn"] == "example-spoke-a"
    }
    assert encryption == {"null"}
    assert gaps(found) == set()


HALF_OPEN = """
        <ike-security-associations-block>
            <ike-sa-remote-address>203.0.113.99</ike-sa-remote-address>
            <ike-sa-index>2001</ike-sa-index>
            <ike-gw-name></ike-gw-name>
            <ike-security-associations>
                <ike-sa-role>responder</ike-sa-role>
                <ike-sa-state>DOWN</ike-sa-state>
                <ike-sa-exchange-type>IKEv2</ike-sa-exchange-type>
                <ike-sa-authentication-method>Unknown</ike-sa-authentication-method>
                <ike-sa-remote-address>203.0.113.99</ike-sa-remote-address>
                <ike-sa-remote-port>50000</ike-sa-remote-port>
                <ike-sa-local-address></ike-sa-local-address>
                <ike-sa-local-port>500</ike-sa-local-port>
                <ike-sa-lifetime></ike-sa-lifetime>
                <ike-sa-traffic-statistics>
                    <ike-sa-input-bytes>500</ike-sa-input-bytes>
                    <ike-sa-output-bytes>40</ike-sa-output-bytes>
                    <ike-sa-input-packets>1</ike-sa-input-packets>
                    <ike-sa-output-packets>1</ike-sa-output-packets>
                </ike-sa-traffic-statistics>
            </ike-security-associations>
        </ike-security-associations-block>"""


def test_half_open_ike_sa_of_an_unknown_peer_is_skipped(tmp_path):
    # A peer that is no configured gateway opened an IKE exchange: Junos
    # lists a responder SA with an empty gateway name and no lifetime.
    copy(tmp_path, "ipsec_sa", "ipsec_inactive")
    reply = (SYNTHETIC / "ike_sa.xml").read_text()
    at = reply.index("<ike-security-associations-block>")
    (tmp_path / "ike_sa.xml").write_text(reply[:at] + HALF_OPEN.strip() + "\n        " + reply[at:])
    found = samples(scrape(make_device(tmp_path, types=["ipsec"])))
    assert {labels["gateway"] for labels, _ in found["pyez_junos_ike_sa_up"]} == {"example-spoke-a", "example-spoke-b"}
    assert gaps(found) == set()


def test_ike_gateway_listed_twice_keeps_the_newest_sa(tmp_path):
    # While the IKE SA is rekeyed the gateway can appear in two blocks.
    copy(tmp_path, "ipsec_sa", "ipsec_inactive")
    reply = (SYNTHETIC / "ike_sa.xml").read_text()
    start = reply.index("<ike-security-associations-block>")
    end = reply.index("</ike-security-associations-block>") + len("</ike-security-associations-block>")
    old = (
        reply[start:end]
        .replace("Expires in 900 seconds", "Expires in 5 seconds")
        .replace("<ike-sa-input-packets>150", "<ike-sa-input-packets>7")
    )
    (tmp_path / "ike_sa.xml").write_text(reply[:end] + "\n        " + old + reply[end:])
    found = samples(scrape(make_device(tmp_path, types=["ipsec"])))
    assert value(found, "pyez_junos_ike_sa_lifetime_remaining_seconds", gateway="example-spoke-a") == 900
    assert value(found, "pyez_junos_ike_sa_packets_total", gateway="example-spoke-a", direction="in") == 150
    assert gaps(found) == set()
