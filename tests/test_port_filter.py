"""include_description: per port series only for ports whose description is on the list."""

import shutil

from prometheus_client.core import GaugeMetricFamily

from prometheus_network_exporter.collectors.junos.port_filter import PortAllowlist, physical

from .conftest import SYNTHETIC, make_device, samples, scrape, value

ALLOW = {"include_description": "^(Core|Uplink|Server|WIFI-AP):", "extensive_description": ""}
PORT_TYPES = ["lldp", "poe", "interface_errors"]


def interfaces(found, name):
    return {labels["interface"] for labels, _ in found.get(name, [])}


def test_only_listed_ports_are_exported():
    found = samples(scrape(make_device(SYNTHETIC, types=PORT_TYPES, options=ALLOW)))
    # LLDP: the core uplink stays, the member port with its neighbour is gone.
    assert interfaces(found, "pyez_junos_lldp_neighbor_info") == {"et-0/0/26"}
    # PoE: the AP port stays; COLO, member and undescribed ports are gone.
    assert interfaces(found, "pyez_junos_poe_interface_power_watts") == {"ge-0/0/0"}
    # Error counters: xe-0/0/16 (member) and xe-0/0/23 (no description) are gone.
    assert interfaces(found, "pyez_junos_interface_errors_total") == {"et-0/0/26"}


def test_series_without_interface_label_are_kept():
    found = samples(scrape(make_device(SYNTHETIC, types=PORT_TYPES, options=ALLOW)))
    assert value(found, "pyez_junos_lldp_neighbors") == 2
    assert value(found, "pyez_junos_poe_controller_max_power_watts", controller="0") == 1260


def test_without_option_nothing_is_filtered():
    found = samples(scrape(make_device(SYNTHETIC, types=["lldp"])))
    assert interfaces(found, "pyez_junos_lldp_neighbor_info") == {"et-0/0/26", "xe-0/0/16"}


def test_failed_description_rpc_drops_every_port(tmp_path):
    for name in ("lldp.xml", "poe_interfaces.xml", "poe_controller.xml"):
        shutil.copy(SYNTHETIC / name, tmp_path / name)
    found = samples(scrape(make_device(tmp_path, types=["lldp", "poe"], options=ALLOW)))
    assert "pyez_junos_lldp_neighbor_info" not in found
    assert "pyez_junos_poe_interface_power_watts" not in found
    assert value(found, "pyez_junos_rpc_failed", rpc="interface_descriptions") == 1
    assert value(found, "pyez_junos_lldp_neighbors") == 2


def test_descriptions_are_read_once_per_scrape():
    device = make_device(SYNTHETIC, types=PORT_TYPES, options=ALLOW)
    scrape(device)
    scrape(device)
    assert device.device.rpc.calls.count("interface_descriptions") == 2


def test_logical_unit_counts_as_its_port():
    device = make_device(SYNTHETIC, types=[], options=ALLOW)
    device.begin_scrape()
    family = GaugeMetricFamily("x", "x", labels=["interface"])
    for name in ("et-0/0/26.0", "mge-0/0/3.0", "ge-0/0/0", ""):
        family.add_metric([name], 1.0)
    device.port_allowlist.apply(family, device)
    # mge-0/0/3.0 has a matching unit description, but its port is a member port.
    assert [sample.labels["interface"] for sample in family.samples] == ["et-0/0/26.0", "ge-0/0/0"]


def test_physical():
    assert physical("mge-0/0/1.0") == "mge-0/0/1"
    assert physical("xe-0/1/2:0") == "xe-0/1/2:0"
    assert physical("ae0") == "ae0"


def test_pattern_is_searched_not_matched():
    allowlist = PortAllowlist("Core")
    assert allowlist.pattern.search("Uplink to Core") is not None
