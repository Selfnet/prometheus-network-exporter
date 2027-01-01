"""The PyEZ table based IGMP and environment collectors."""

from importlib.resources import read_text
from unittest.mock import Mock

import pytest
import yaml

from prometheus_network_exporter.devices.junosdevice import JuniperNetworkDevice
from prometheus_network_exporter.collectors import junos
from prometheus_network_exporter.collectors.junos.environment import EnvironmentCollector
from prometheus_network_exporter.collectors.junos.igmp import IGMPCollector

from .conftest import SYNTHETIC, make_device, samples, scrape, value

IGMP_CONFIG = """
IGMP_NETWORKS:
  ignore:
    "233.252.0.255/32": list
    "233.252.0.96/27": test
  allow:
    "233.252.0.0/25": first
    "233.252.0.128/25": second
METRICS:
  Gauge:
    - metric: broadcasts
      key: broadcasts
      description: subscribers
LABELS:
  - label: broadcaster
    key: broadcaster
"""


def collect(collector):
    return {
        (s.name, tuple(sorted(s.labels.items()))): s.value for family in collector.collect() for s in family.samples
    }


def device(**values):
    device = Mock(spec=JuniperNetworkDevice)
    for name, result in values.items():
        getattr(device, name).return_value = result
    return device


def test_igmp_counts_each_group_once_outside_ignored_networks(tmp_path):
    config = tmp_path / "igmp.yaml"
    config.write_text(IGMP_CONFIG)
    igmp = {
        "irb.100": {"mgm_addresses": ["233.252.0.1", "233.252.0.2", "233.252.0.97", "233.252.0.255"]},
        "irb.200": {"mgm_addresses": ["233.252.0.135", "224.0.0.251"]},
    }
    collector = IGMPCollector(device(get_igmp=igmp), config_path=str(config))
    data = collect(collector)
    assert data[("pyez_junos_igmp_broadcasts", (("broadcaster", "first"),))] == 2
    assert data[("pyez_junos_igmp_broadcasts", (("broadcaster", "second"),))] == 1
    # The families are flushed after each scrape: a second scrape does not add up.
    assert collect(collector) == data


def test_igmp_without_ignore_list_still_counts(tmp_path):
    config = yaml.safe_load(IGMP_CONFIG)
    del config["IGMP_NETWORKS"]["ignore"]
    path = tmp_path / "igmp.yaml"
    path.write_text(yaml.safe_dump(config))
    collector = IGMPCollector(device(get_igmp={"irb.1": {"mgm_addresses": ["233.252.0.1"]}}), config_path=str(path))
    assert collect(collector)[("pyez_junos_igmp_broadcasts", (("broadcaster", "first"),))] == 1


def test_default_igmp_config_loads():
    collector = IGMPCollector(device(get_igmp={}))
    assert all(value == 0 for value in collect(collector).values())
    assert len(collector.allowed_networks) == 5


ENVIRONMENT = {
    "version": "21.4R3-S5.4",
    "model": "ex4600-40f",
    "re_loads": {
        "re0": {
            "cpu_idle": "90",
            "memory_dram_size": "2048 MB",
            "memory_buffer_utilization": "25",
            "uptime": 86400,
            "last_reboot_reason": "Router rebooted after a normal shutdown.",
        }
    },
    "Temp": {"CPU": {"status": "OK", "temperature": 41}},
    "Fans": {"Fan 1": {"status": "OK"}, "Fan 2": {"status": "Failed"}},
    "Power": {"PSU 0": {"status": "OK"}},
}


def test_environment_metrics():
    data = collect(EnvironmentCollector(device(get_environment=ENVIRONMENT)))
    assert data[("pyez_junos_device_uptime_seconds", (("routing_engine", "re0"),))] == 86400
    assert data[("pyez_junos_device_fan_status", (("sensorname", "Fan 2"),))] == 0
    assert data[("pyez_junos_device_power_status", (("sensorname", "PSU 0"),))] == 1
    assert data[("pyez_junos_device_temp_celsius", (("sensorname", "CPU"),))] == 41
    assert data[("pyez_junos_device_temp_status", (("sensorname", "CPU"),))] == 1
    assert data[("pyez_junos_device_cpu_usage_ratio", (("cpu", "re0"),))] == 10
    assert data[("pyez_junos_device_ram_bytes_total", (("routing_engine", "re0"),))] == 2048 * 1049000
    assert (
        data[("pyez_junos_device_reboot_status", (("reboot_reason", "Router rebooted after a normal shutdown."),))] == 1
    )
    assert data[("pyez_junos_device_software_version_info", (("software_version", "21.4R3-S5.4"),))] == 1
    assert data[("pyez_junos_device_hardware_model_info", (("hardware_model", "ex4600-40f"),))] == 1


def test_environment_custom_gauge_config_and_repeated_scrapes(tmp_path):
    config = tmp_path / "environment.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "LABELS": [{"label": "model", "key": "model"}],
                "METRICS": {"Gauge": [{"metric": "custom", "key": "reading", "description": "Custom sensor"}]},
            }
        )
    )
    dev = device(get_environment={"model": "ex4600-40f", "reading": "12.5"})
    collector = EnvironmentCollector(dev, config_path=str(config))
    assert collect(collector) == {("pyez_junos_device_custom", (("model", "ex4600-40f"),)): 12.5}
    dev.get_environment.return_value["reading"] = "7"
    assert collect(collector) == {("pyez_junos_device_custom", (("model", "ex4600-40f"),)): 7}


VIRTUAL_CHASSIS_SOFTWARE = """
      <multi-routing-engine-results xmlns="urn:test">
        <multi-routing-engine-item><re-name>re0</re-name><software-information>
          <host-name>switch.example.com</host-name><product-model>ex4600-40f</product-model>
          <junos-version>21.4R3-S5.4</junos-version>
        </software-information></multi-routing-engine-item>
      </multi-routing-engine-results>"""
# A standalone device such as an SRX has no multi-routing-engine wrapper.
STANDALONE_SOFTWARE = """
      <rpc-reply xmlns:junos="urn:junos"><software-information xmlns="urn:test">
          <host-name>switch.example.com</host-name><product-model>ex4600-40f</product-model>
          <junos-version>21.4R3-S5.4</junos-version>
      </software-information></rpc-reply>"""


@pytest.mark.parametrize("software", [VIRTUAL_CHASSIS_SOFTWARE, STANDALONE_SOFTWARE], ids=["vc", "standalone"])
@pytest.mark.parametrize("strip", [False, True])
def test_environment_reads_real_pyez_tables(tmp_path, strip, software):
    (tmp_path / "probe.xml").write_text(software)
    (tmp_path / "route_engine.xml").write_text("""
      <route-engine-information xmlns="urn:test" xmlns:junos="urn:junos">
        <route-engine><slot>0</slot><model>RE-EX4600</model><cpu-idle>90</cpu-idle>
          <memory-dram-size>2048 MB</memory-dram-size><memory-buffer-utilization>25</memory-buffer-utilization>
          <up-time junos:seconds="86400">1 day</up-time>
          <last-reboot-reason>Normal shutdown</last-reboot-reason>
        </route-engine>
      </route-engine-information>""")
    (tmp_path / "get_environment_information.xml").write_text("""
      <environment-information xmlns="urn:test" xmlns:junos="urn:junos">
        <environment-item><name>CPU</name><class>Temp</class><status>OK</status>
          <temperature junos:celsius="41">41 degrees C</temperature></environment-item>
        <environment-item><name>Fan 1</name><class>Fans</class><status>Failed</status></environment-item>
        <environment-item><name>PSU 0</name><class>Power</class><status>OK</status></environment-item>
        <environment-item><name>Unclassified</name><temperature junos:celsius="42"/></environment-item>
        <environment-item><name>Other</name><class>Other</class><status>OK</status></environment-item>
      </environment-information>""")
    dev = make_device(tmp_path, types=["environment"], strip=strip)
    found = samples(scrape(dev))
    assert value(found, "pyez_junos_device_uptime_seconds", routing_engine="0") == 86400
    assert value(found, "pyez_junos_device_cpu_usage_ratio", cpu="0") == 10
    assert value(found, "pyez_junos_device_temp_celsius", sensorname="CPU") == 41
    assert value(found, "pyez_junos_device_fan_status", sensorname="Fan 1") == 0
    assert value(found, "pyez_junos_device_power_status", sensorname="PSU 0") == 1
    assert value(found, "pyez_junos_device_software_version_info", software_version="21.4R3-S5.4") == 1
    assert value(found, "pyez_junos_device_hardware_model_info", hardware_model="ex4600-40f") == 1
    states = {
        (labels["component_class"], labels["sensorname"]): labels["status"]
        for labels, _ in found["pyez_junos_device_environment_info"]
    }
    assert states == {("Temp", "CPU"): "OK", ("Fans", "Fan 1"): "Failed", ("Power", "PSU 0"): "OK"}
    assert all("node" not in labels for labels, _ in found["pyez_junos_device_environment_info"])
    assert dev.device.rpc.calls == ["probe", "route_engine", "get_environment_information"]
    assert not found.get("pyez_junos_collector_failed")


def test_environment_of_a_chassis_cluster(tmp_path):
    (tmp_path / "probe.xml").write_text(STANDALONE_SOFTWARE)
    (tmp_path / "route_engine.xml").write_text((SYNTHETIC / "route_engine.xml").read_text())

    def node(name, power_status, cpu):
        fans = "".join(
            f"<environment-item><name>Fan {i}</name><class>Fans</class><status>OK</status></environment-item>"
            for i in range(4)
        )
        return f"""
          <multi-routing-engine-item><re-name>{name}</re-name>
            <environment-information xmlns="urn:chassis">
              {fans}
              <environment-item><name>Power Supply 0</name><class>Power</class>
                <status>{power_status}</status></environment-item>
              <environment-item><name>Power Supply 1</name><class>Power</class><status>OK</status></environment-item>
              <environment-item><name>Routing Engine</name><class>Temp</class><status>OK</status>
                <temperature junos:celsius="38">38 degrees C</temperature></environment-item>
              <environment-item><name>CPU</name><status>OK</status>
                <temperature junos:celsius="{cpu}">{cpu} degrees C</temperature></environment-item>
            </environment-information>
          </multi-routing-engine-item>"""

    (tmp_path / "get_environment_information.xml").write_text(
        '<rpc-reply xmlns:junos="urn:junos"><multi-routing-engine-results>'
        + node("node1", "Failed", 52)
        + node("node0", "OK", 41)
        + "</multi-routing-engine-results></rpc-reply>"
    )
    dev = make_device(tmp_path, types=["environment"], strip=False)
    found = samples(scrape(dev))
    assert dev.device.rpc.calls == ["probe", "route_engine", "get_environment_information"]
    assert not found.get("pyez_junos_collector_failed")
    info = "pyez_junos_device_environment_info"
    assert len(found[info]) == 16
    for name, status, cpu in (("node0", "OK", 41), ("node1", "Failed", 52)):
        for i in range(4):
            assert value(found, info, node=name, component_class="Fans", sensorname=f"Fan {i}", status="OK") == 1
            assert value(found, "pyez_junos_device_fan_status", node=name, sensorname=f"Fan {i}") == 1
        for sensor, state in (("Power Supply 0", status), ("Power Supply 1", "OK")):
            assert value(found, info, node=name, component_class="Power", sensorname=sensor, status=state) == 1
            assert value(found, "pyez_junos_device_power_status", node=name, sensorname=sensor) == int(state == "OK")
        for sensor, temp in (("Routing Engine", 38), ("CPU", cpu)):
            assert value(found, info, node=name, component_class="Temp", sensorname=sensor, status="OK") == 1
            assert value(found, "pyez_junos_device_temp_status", node=name, sensorname=sensor) == 1
            assert value(found, "pyez_junos_device_temp_celsius", node=name, sensorname=sensor) == temp


def environment(**classes):
    """A full environment reply whose Power, Fans and Temp are replaced by ``classes``."""
    return {**ENVIRONMENT, "Power": {}, "Fans": {}, "Temp": {}, **classes}


def states(data):
    return {
        (dict(labels)["component_class"], dict(labels)["sensorname"]): dict(labels)["status"]
        for (name, labels), sample in data.items()
        if name == "pyez_junos_device_environment_info" and sample == 1
    }


def test_environment_states_keep_the_reported_status_next_to_the_legacy_metrics():
    reply = environment(
        Power={"PSU 0": {"status": "OK"}, "PSU 1": {"status": "Absent"}, "PSU 2": {"status": "Failed"}},
        Fans={"Fan 0": {"status": "OK"}},
        Temp={"Board": {"status": "Testing", "temperature": 35}},
    )
    dev = device(get_environment=reply)
    data = collect(EnvironmentCollector(dev))
    assert states(data) == {
        ("Power", "PSU 0"): "OK",
        ("Power", "PSU 1"): "Absent",
        ("Power", "PSU 2"): "Failed",
        ("Fans", "Fan 0"): "OK",
        ("Temp", "Board"): "Testing",
    }
    # Absent and Failed both stay 0 in the old status metric.
    assert data[("pyez_junos_device_power_status", (("sensorname", "PSU 1"),))] == 0
    assert data[("pyez_junos_device_power_status", (("sensorname", "PSU 2"),))] == 0
    dev.get_environment.assert_called_once_with()


def test_environment_states_without_status_are_unknown():
    reply = environment(Power={"PSU 0": {}, "PSU 1": {"status": None}, "PSU 2": {"status": "  "}})
    data = collect(EnvironmentCollector(device(get_environment=reply)))
    assert states(data) == {("Power", "PSU 0"): "unknown", ("Power", "PSU 1"): "unknown", ("Power", "PSU 2"): "unknown"}


def test_environment_state_change_replaces_the_previous_series():
    reply = environment(Power={"PSU 0": {"status": "Absent"}})
    collector = EnvironmentCollector(device(get_environment=reply))
    assert states(collect(collector)) == {("Power", "PSU 0"): "Absent"}
    reply["Power"]["PSU 0"]["status"] = "OK"
    assert states(collect(collector)) == {("Power", "PSU 0"): "OK"}


def test_environment_states_follow_the_configured_classes(tmp_path):
    reply = environment(Power={"PSU 0": {"status": "OK"}}, Fans={"Fan 0": {"status": "Failed"}})
    config = yaml.safe_load(read_text(junos, "environment.yaml"))
    config["COMPONENT_STATES"] = ["Fans"]
    path = tmp_path / "environment.yaml"
    path.write_text(yaml.safe_dump(config))
    data = collect(EnvironmentCollector(device(get_environment=reply), config_path=str(path)))
    assert states(data) == {("Fans", "Fan 0"): "Failed"}

    del config["COMPONENT_STATES"]
    path.write_text(yaml.safe_dump(config))
    data = collect(EnvironmentCollector(device(get_environment=reply), config_path=str(path)))
    assert not any(name == "pyez_junos_device_environment_info" for name, _ in data)


def test_igmp_pyez_normalizes_single_groups_and_ignores_local_memberships(tmp_path):
    (tmp_path / "get_igmp_group_information.xml").write_text("""
      <igmp-group-information>
        <mgm-interface-groups><interface-name>irb.100</interface-name>
          <mgm-group><multicast-group-address>233.252.0.1</multicast-group-address></mgm-group>
        </mgm-interface-groups>
        <mgm-interface-groups><interface-name>irb.200</interface-name>
          <mgm-group><multicast-group-address>233.252.0.129</multicast-group-address></mgm-group>
          <mgm-group><multicast-group-address>233.252.0.130</multicast-group-address></mgm-group>
        </mgm-interface-groups>
        <mgm-interface-groups><interface-name>local</interface-name>
          <mgm-group><multicast-group-address>233.252.0.2</multicast-group-address></mgm-group>
        </mgm-interface-groups>
      </igmp-group-information>""")
    dev = make_device(tmp_path, types=[])
    assert dev.get_igmp() == {
        "irb.100": {"mgm_addresses": ["233.252.0.1"]},
        "irb.200": {"mgm_addresses": ["233.252.0.129", "233.252.0.130"]},
    }
    config = tmp_path / "igmp.yaml"
    config.write_text(IGMP_CONFIG)
    data = collect(IGMPCollector(dev, config_path=str(config)))
    assert data[("pyez_junos_igmp_broadcasts", (("broadcaster", "first"),))] == 1
    assert data[("pyez_junos_igmp_broadcasts", (("broadcaster", "second"),))] == 2
