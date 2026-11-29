"""Power over Ethernet per port and per controller."""

import pytest

from prometheus_network_exporter.collectors.junos.poe import watts

from .conftest import SYNTHETIC, make_device, samples, scrape, value


@pytest.fixture
def found():
    return samples(scrape(make_device(SYNTHETIC, types=["poe"])))


def test_port_power_and_limit(found):
    assert value(found, "pyez_junos_poe_interface_power_watts", interface="mge-0/0/3") == 5.2
    assert value(found, "pyez_junos_poe_interface_power_limit_watts", interface="ge-0/0/1") == 15.4
    assert value(found, "pyez_junos_poe_interface_power_watts", interface="mge-0/0/2") == 0


def test_port_state(found):
    assert value(found, "pyez_junos_poe_interface_enabled", interface="ge-0/0/1") == 1
    assert value(found, "pyez_junos_poe_interface_delivering", interface="ge-0/0/1") == 0
    assert value(found, "pyez_junos_poe_interface_delivering", interface="ge-0/0/0") == 1
    assert value(found, "pyez_junos_poe_interface_enabled", interface="mge-0/0/2") == 0


def test_port_class_and_priority(found):
    name = "pyez_junos_poe_interface_info"
    assert value(found, name, interface="mge-0/0/3", **{"class": "3/-"}, priority="High") == 1
    assert value(found, name, interface="ge-0/0/1", **{"class": "not-applicable"}) == 1


def test_controller_budget(found):
    assert value(found, "pyez_junos_poe_controller_max_power_watts", controller="0") == 1260
    assert value(found, "pyez_junos_poe_controller_power_watts", controller="0") == 9.5
    assert value(found, "pyez_junos_poe_controller_guard_band_watts", controller="0") == 0
    info = "pyez_junos_poe_controller_info"
    assert value(found, info, controller="0", management="Class", status="BT_MODE", lldp_priority="Enabled") == 1


def test_switch_without_poe_exports_nothing(tmp_path):
    found = samples(scrape(make_device(tmp_path, types=["poe"])))
    assert "pyez_junos_poe_interface_power_watts" not in found
    assert value(found, "pyez_junos_rpc_failed", rpc="poe_interfaces") == 1
    assert value(found, "pyez_junos_rpc_failed", rpc="poe_controller") == 1


def test_missing_and_odd_controller_fields_are_reported(tmp_path):
    (tmp_path / "poe_controller.xml").write_text(
        "<rpc-reply><poe><controller-information><controller-number>0</controller-number>"
        "<controller-maxpower>n/a</controller-maxpower></controller-information></poe></rpc-reply>"
    )
    found = samples(scrape(make_device(tmp_path, types=["poe"])))
    missing = "pyez_junos_xml_missing_fields"
    assert value(found, missing, collector="poe", field="controller-power") == 1
    assert value(found, missing, collector="poe", field="controller-maxpower:unexpected-value") == 1
    assert "pyez_junos_poe_controller_max_power_watts" not in found


@pytest.mark.parametrize(
    "raw, expected",
    [("5.2W", 5.2), ("0W", 0.0), (" 30.0W ", 30.0), ("  ", None), ("n/a", None), (None, None), ("12", None)],
)
def test_watts(raw, expected):
    assert watts(raw) == expected
