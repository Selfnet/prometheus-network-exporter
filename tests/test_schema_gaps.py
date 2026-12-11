"""Reply layouts that were counted as schema gaps without being one."""

from .conftest import make_device, samples, scrape, value

NTP_STATUS_23_4 = """<rpc-reply xmlns:junos="http://xml.juniper.net/junos/23.4R2-S8.13/junos">
    <ntp-status>
        <associd>0</associd>
        <statusinfo>0615 leap_none, sync_ntp, 1 event, clock_sync</statusinfo>
        <version>"ntpd 4.2.8p15-a Fri Sep 11 03:11:58  2026 (1)"</version>
        <leap>00</leap>
        <stratum>3</stratum>
        <precision>-22</precision>
        <rootdelay>3.357</rootdelay>
        <rootdisp>82.254</rootdisp>
        <refid>192.0.2.2</refid>
        <peer>51980</peer>
        <tc>10</tc>
        <mintc>3</mintc>
        <offset>-0.816162</offset>
        <frequency>+2.920</frequency>
    </ntp-status>
    <cli><banner>{master:0}</banner></cli>
</rpc-reply>
"""


def test_ntp_status_as_xml(tmp_path):
    (tmp_path / "ntp_status.xml").write_text(NTP_STATUS_23_4)
    device = make_device(tmp_path, types=["system"])
    found = samples(scrape(device))
    assert value(found, "pyez_junos_ntp_synced") == 1
    assert value(found, "pyez_junos_ntp_offset_seconds") == -0.000816162
    assert value(found, "pyez_junos_ntp_stratum") == 3
    assert not [key for key in device.schema.missing if key[0] == "ntp"]


def test_ntp_status_xml_without_offset_is_a_gap(tmp_path):
    (tmp_path / "ntp_status.xml").write_text(NTP_STATUS_23_4.replace("<offset>-0.816162</offset>", ""))
    device = make_device(tmp_path, types=["system"])
    found = samples(scrape(device))
    assert "pyez_junos_ntp_offset_seconds" not in found
    assert ("ntp", "offset") in device.schema.missing


def test_ntp_text_with_signed_offset(tmp_path):
    (tmp_path / "ntp_status.xml").write_text(
        "<rpc-reply><output>status=0615 leap_none, sync_ntp, stratum=2, offset=+0.250</output></rpc-reply>"
    )
    device = make_device(tmp_path, types=["system"])
    found = samples(scrape(device))
    assert value(found, "pyez_junos_ntp_offset_seconds") == 0.00025
    assert not [key for key in device.schema.missing if key[0] == "ntp"]


def test_vxlan_not_configured_is_no_gap(tmp_path):
    (tmp_path / "vxlan_remote_vteps.xml").write_text("<rpc-reply><output>\n</output></rpc-reply>")
    device = make_device(tmp_path, types=["vxlan"])
    found = samples(scrape(device))
    assert "pyez_junos_vxlan_remote_vteps" not in found
    assert ("vxlan", "remote-vtep-address") not in device.schema.missing


def test_bgp_not_running_is_no_gap(tmp_path):
    (tmp_path / "bgp_summary.xml").write_text(
        "<rpc-reply><output>\n        BGP is not running</output><cli><banner></banner></cli></rpc-reply>"
    )
    device = make_device(tmp_path, types=["bgp_details"])
    found = samples(scrape(device))
    assert "pyez_junos_bgp_peers" not in found
    assert not [key for key in device.schema.missing if key[0] == "bgp_overview"]


def _engine(slot: str, cpu: str) -> str:
    return (
        f"<route-engine><slot>{slot}</slot><cpu-user>{cpu}</cpu-user><cpu-background>0</cpu-background>"
        "<cpu-system>0</cpu-system><cpu-interrupt>0</cpu-interrupt><cpu-idle>90</cpu-idle>"
        "<load-average-one>0.1</load-average-one><load-average-five>0.1</load-average-five>"
        "<load-average-fifteen>0.1</load-average-fifteen>"
        "<memory-buffer-utilization>40</memory-buffer-utilization></route-engine>"
    )


def _cluster(inner: str, node0: str, node1: str) -> str:
    items = "".join(
        f"<multi-routing-engine-item><re-name>{name}</re-name>{inner.format(body)}</multi-routing-engine-item>"
        for name, body in (("node0", node0), ("node1", node1))
    )
    return f"<rpc-reply><multi-routing-engine-results>{items}</multi-routing-engine-results></rpc-reply>"


def test_chassis_cluster_nodes_are_told_apart(tmp_path):
    (tmp_path / "route_engine.xml").write_text(
        _cluster("<route-engine-information>{}</route-engine-information>", _engine("0", "7"), _engine("0", "9"))
    )
    fpc = "<fpc><slot>0</slot><state>Online</state><cpu-total>{}</cpu-total></fpc>"
    (tmp_path / "fpc.xml").write_text(_cluster("<fpc-information>{}</fpc-information>", fpc.format(11), fpc.format(13)))
    device = make_device(tmp_path, types=["routing_engine", "fpc"])
    found = samples(scrape(device))
    cpu = "pyez_junos_re_cpu_ratio"
    assert value(found, cpu, node="node0", slot="0", mode="user", window="current") == 0.07
    assert value(found, cpu, node="node1", slot="0", mode="user", window="current") == 0.09
    assert value(found, "pyez_junos_fpc_cpu_ratio", node="node1", slot="0", window="current") == 0.13
    assert value(found, "pyez_junos_fpc_state", node="node0", slot="0", state="Online") == 1
    assert not [key for key in device.schema.missing if key[1].startswith("duplicate:")]


def test_fpc_without_cpu_counters_is_no_gap(tmp_path):
    # SRX branch FPCs report state and temperature, no CPU.
    (tmp_path / "fpc.xml").write_text(
        "<rpc-reply><fpc-information><fpc><slot>0</slot><state>Online</state>"
        "<temperature celsius='40'>40</temperature></fpc></fpc-information></rpc-reply>"
    )
    device = make_device(tmp_path, types=["fpc"])
    found = samples(scrape(device))
    assert value(found, "pyez_junos_fpc_state", slot="0", state="Online") == 1
    assert "pyez_junos_fpc_cpu_ratio" not in found
    assert not device.schema.missing


def test_fpc_with_partial_cpu_counters_is_a_gap(tmp_path):
    (tmp_path / "fpc.xml").write_text(
        "<rpc-reply><fpc-information><fpc><slot>0</slot><state>Online</state>"
        "<cpu-1min-avg>20</cpu-1min-avg></fpc></fpc-information></rpc-reply>"
    )
    device = make_device(tmp_path, types=["fpc"])
    samples(scrape(device))
    assert ("fpc", "cpu-total") in device.schema.missing


def test_tunnel_matching_the_port_pattern_is_skipped(tmp_path):
    # mt-0/0/0 matches "[gmxe]*[et]-*" but is a GRE tunnel without error lists.
    (tmp_path / "interface_extensive.xml").write_text(
        "<rpc-reply><interface-information>"
        "<physical-interface><name>ge-0/0/8</name><description>Core: a</description>"
        "<link-level-type>Ethernet</link-level-type>"
        "<input-error-list><input-errors>2</input-errors></input-error-list>"
        "<output-error-list><output-errors>0</output-errors></output-error-list></physical-interface>"
        "<physical-interface><name>mt-0/0/0</name><description>Core: b</description>"
        "<link-level-type>GRE</link-level-type></physical-interface>"
        "</interface-information></rpc-reply>"
    )
    device = make_device(tmp_path, types=["interface_errors"])
    found = samples(scrape(device))
    assert value(found, "pyez_junos_interface_errors_total", interface="ge-0/0/8", counter="input_errors") == 2
    assert not [labels for labels, _ in found["pyez_junos_interface_errors_total"] if labels["interface"] == "mt-0/0/0"]
    assert not device.schema.missing
