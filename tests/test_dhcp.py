"""DHCP local server: clients per state from the text summary."""

import pytest

from .conftest import SYNTHETIC, make_device, samples, scrape, value

CLIENTS = "pyez_junos_dhcp_server_clients"
REPLY = '<rpc-reply xmlns:junos="http://xml.juniper.net/junos/23.4R0/junos">{}</rpc-reply>'
SUMMARY = "{} clients, (0 init, {} bound, 0 selecting, 0 requesting, 0 renewing, 0 releasing)"


def scrape_reply(tmp_path, body):
    (tmp_path / "dhcp_server_summary.xml").write_text(REPLY.format(body))
    device = make_device(tmp_path, types=["dhcp_server"])
    return device, samples(scrape(device))


def test_clients_per_state():
    found = samples(scrape(make_device(SYNTHETIC, types=["dhcp_server"])))
    assert {labels["state"]: count for labels, count in found[CLIENTS]} == {
        "init": 1,
        "bound": 38,
        "selecting": 0,
        "requesting": 1,
        "renewing": 2,
        "releasing": 0,
    }
    assert {labels["node"] for labels, _ in found[CLIENTS]} == {""}
    assert not found.get("pyez_junos_xml_missing_fields")


def test_no_leases_is_zero(tmp_path):
    _, found = scrape_reply(tmp_path, f"<output>{SUMMARY.format(0, 0)}</output>")
    assert value(found, CLIENTS, state="bound") == 0


@pytest.mark.parametrize(
    "body",
    [
        "<multi-routing-engine-results>"
        f"<multi-routing-engine-item><re-name>node0</re-name><output>{SUMMARY.format(7, 7)}</output>"
        "</multi-routing-engine-item>"
        f"<multi-routing-engine-item><re-name>node1</re-name><output>{SUMMARY.format(5, 5)}</output>"
        "</multi-routing-engine-item></multi-routing-engine-results>",
        f"<output>\nnode0:\n-----\n{SUMMARY.format(7, 7)}\n\nnode1:\n-----\n{SUMMARY.format(5, 5)}\n</output>",
    ],
    ids=["wrapped", "text"],
)
def test_cluster_nodes_stay_apart(tmp_path, body):
    _, found = scrape_reply(tmp_path, body)
    assert value(found, CLIENTS, node="node0", state="bound") == 7
    assert value(found, CLIENTS, node="node1", state="bound") == 5


def test_unknown_text_is_a_gap_and_not_zero(tmp_path):
    device, found = scrape_reply(tmp_path, "<output>something else</output>")
    assert CLIENTS not in found
    assert value(found, "pyez_junos_xml_missing_fields", collector="dhcp_server") == 1
    assert device.collector_failed == set()


def test_server_not_configured_is_no_failure(tmp_path):
    warning = (
        '<xnm:warning xmlns:xnm="http://xml.juniper.net/xnm/1.1/xnm">'
        "<message>dhcp-service subsystem not running - not needed by configuration.</message></xnm:warning>"
    )
    device, found = scrape_reply(tmp_path, warning)
    assert CLIENTS not in found
    assert device.rpc_failed == set()
    assert device.collector_failed == set()
    assert not found.get("pyez_junos_xml_missing_fields")


def test_rejected_command_is_reported(tmp_path):
    device = make_device(tmp_path, types=["dhcp_server"])
    assert CLIENTS not in samples(scrape(device))
    assert device.rpc_failed == {"dhcp_server_summary"}
