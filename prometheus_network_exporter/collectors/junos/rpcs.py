"""Every Junos RPC the lxml based collectors use, with the exact arguments.

:func:`fixture_name` gives every call a stable name that labels the status
metrics, such as ``pyez_junos_rpc_failed{rpc=...}``.

Commands whose RPC name or XML schema could not be checked against a device
run through ``rpc.cli(command=..., format="xml")``. Junos translates the CLI
command itself, so a wrong RPC name cannot break them; a command without an
XML schema answers with an ``<output>`` text element, which the collectors
parse as text.
"""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

from .xmlutil import RPC_DECORATOR_ARGS

OSPF_PROTOCOLS = ("ospf", "ospf3")
CLI_RPC = "cli"

# Arguments that only narrow down which interfaces a reply covers. They do
# not change the reply schema and are left out of the fixture name.
FILTER_ARGS = ("interface", "interface_name")


def cli(command: str, **decorator_args) -> Tuple[str, dict]:
    return (CLI_RPC, {"command": command, "format": "xml", **decorator_args})


# Junos answers a show command for a daemon the configuration does not need
# with a warning instead of XML; PyEZ raises that as RpcError unless told to
# ignore it. Such a device simply has nothing to report.
NOT_RUNNING_WARNING = "subsystem not running"
IPSEC_STATISTICS_COMMAND = "show security ipsec statistics index {}"


RPCS: Dict[str, Tuple[str, dict]] = {
    # routing protocols
    "bgp_neighbor": ("get_bgp_neighbor_information", {}),
    "bgp_summary": ("get_bgp_summary_information", {}),
    "bgp_group": ("get_bgp_group_information", {}),
    "bfd_session": ("get_bfd_session_information", {"extensive": True}),
    "route_summary": ("get_route_summary_information", {}),
    "ldp_session": ("get_ldp_session_information", {"detail": True}),
    "ldp_neighbor": ("get_ldp_neighbor_information", {}),
    "l2circuit": ("get_l2ckt_connection_information", {}),
    "pim_neighbors": ("get_pim_neighbors_information", {}),
    "fib_summary": ("get_forwarding_table_information", {"summary": True}),
    "krt_queue": cli("show krt queue"),
    "krt_state": cli("show krt state"),
    "task_memory": cli("show task memory"),
    "arp_table": ("get_arp_table_information", {"no_resolve": True}),
    "nd_table": ("get_ipv6_nd_information", {}),
    # control plane
    "probe": ("get_software_information", {}),
    "route_engine": ("get_route_engine_information", {}),
    "processes": cli("show system processes extensive"),
    "fpc": ("get_fpc_information", {}),
    "chassis_alarms": ("get_alarm_information", {}),
    "system_alarms": ("get_system_alarm_information", {}),
    "core_dumps": cli("show system core-dumps"),
    "uptime": ("get_system_uptime_information", {}),
    "storage": ("get_system_storage", {}),
    "ntp_status": cli("show ntp status"),
    # forwarding plane
    "pfe_traffic": ("get_pfe_statistics", {}),
    "pfe_exceptions": cli("show pfe statistics exceptions"),
    "pfe_hw_routes": cli("show pfe route summary hw"),
    "ddos_statistics": cli("show ddos-protection protocols statistics terse"),
    "ddos_violations": cli("show ddos-protection protocols violations"),
    # interfaces and layer 2
    "interface_extensive": ("get_interface_information", {"extensive": True}),
    "optics": ("get_interface_optics_diagnostics_information", {}),
    "transceiver_pic": ("get_pic_detail", {}),
    "transceivers": ("get_chassis_inventory", {}),
    "interface_addresses": ("get_interface_information", {"terse": True}),
    "interfaces_brief": ("get_interface_information", {}),
    "interface_descriptions": ("get_interface_information", {"descriptions": True}),
    "lacp": ("get_lacp_interface_information", {}),
    "lldp": ("get_lldp_neighbors_information", {}),
    "poe_interfaces": cli("show poe interface"),
    "poe_controller": cli("show poe controller"),
    "vxlan_remote_vteps": cli("show ethernet-switching vxlan-tunnel-end-point remote"),
    "mac_table_summary": cli("show ethernet-switching table summary"),
    # SRX
    "ike_sa": cli("show security ike security-associations detail"),
    "ipsec_sa": cli("show security ipsec security-associations detail"),
    "ipsec_inactive": cli("show security ipsec inactive-tunnels detail"),
    "flow_session_summary": cli("show security flow session summary"),
    "flow_statistics": cli("show security flow statistics"),
    "security_monitoring": cli("show security monitoring"),
    "pppoe_interfaces": cli("show pppoe interfaces extensive", ignore_warning=NOT_RUNNING_WARNING),
    "pppoe_statistics": cli("show pppoe statistics", ignore_warning=NOT_RUNNING_WARNING),
    # Text: Juniper documents this summary line, but no XML schema for it.
    "dhcp_server_summary": (
        CLI_RPC,
        {
            "command": "show dhcp server binding summary",
            "format": "text",
            "ignore_warning": NOT_RUNNING_WARNING,
        },
    ),
}
for _protocol in OSPF_PROTOCOLS:
    RPCS[f"{_protocol}_neighbor"] = (
        f"get_{_protocol}_neighbor_information",
        {"extensive": True},
    )
    RPCS[f"{_protocol}_interface"] = (
        f"get_{_protocol}_interface_information",
        {"detail": True},
    )
    RPCS[f"{_protocol}_overview"] = (f"get_{_protocol}_overview_information", {})
    RPCS[f"{_protocol}_database"] = (f"get_{_protocol}_database_information", {})
    RPCS[f"{_protocol}_route"] = (
        f"get_{_protocol}_route_information",
        {"detail": True},
    )
    RPCS[f"{_protocol}_statistics"] = (
        f"get_{_protocol}_statistics_information",
        {},
    )

ROUTE_TABLE_RPC = "get_route_information"
INTERFACE_RPC = "get_interface_information"
PIC_DETAIL_RPC = "get_pic_detail"
LOGICAL_INTERFACE_ARGS = {"statistics": True, "detail": True}


def route_table_args(table: str) -> dict:
    return {"table": table, "active_path": True}


def route_destination_args(prefix: str, table: str) -> dict:
    return {"destination": prefix, "table": table, "exact": True, "active_path": True}


def logical_interface_args(name: str) -> dict:
    return {**LOGICAL_INTERFACE_ARGS, "interface_name": name}


def ipsec_statistics_args(index: str) -> dict:
    return cli(IPSEC_STATISTICS_COMMAND.format(index))[1]


def ospf_neighbor_args(instance: Optional[str] = None) -> dict:
    """Arguments of the neighbour RPC, for the default instance without ``instance``."""
    args: Dict[str, object] = {"extensive": True}
    if instance and instance not in DEFAULT_INSTANCES:
        args["instance"] = instance
    return args


DEFAULT_INSTANCES = ("master", "default")
_IPSEC_STATISTICS = re.compile(r"^show security ipsec statistics index (\d+)$")


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "_", value).strip("_")


def _is_logical_interface_call(rpc: str, args: dict) -> bool:
    return (
        rpc == INTERFACE_RPC
        and "interface_name" in args
        and {k: v for k, v in args.items() if k != "interface_name"} == LOGICAL_INTERFACE_ARGS
    )


def _plain(args: dict) -> dict:
    """The arguments that select what an RPC returns, without filters and PyEZ options."""
    return {key: value for key, value in args.items() if key not in FILTER_ARGS and key not in RPC_DECORATOR_ARGS}


def _named_by_argument(rpc: str, args: dict) -> Optional[str]:
    """One name per routing instance or IPsec tunnel, so one failure blocks only that one."""
    if rpc.endswith("_neighbor_information") and "instance" in args:
        return "{}_neighbor_{}".format(rpc[len("get_") : -len("_neighbor_information")], _slug(args["instance"]))
    if rpc == CLI_RPC:
        match = _IPSEC_STATISTICS.match(args.get("command", ""))
        if match:
            return "ipsec_statistics_{}".format(match.group(1))
    return None


def fixture_name(rpc: str, args: dict) -> str:
    """Logical name of an RPC call, used as the rpc label of the status metrics."""
    rpc = rpc.replace("-", "_")
    if rpc == ROUTE_TABLE_RPC:
        if "destination" in args:
            prefix = args["destination"].replace(":", "x").replace("/", "_")
            return "route_destination_{}_{}".format(args.get("table", "default"), _slug(prefix))
        return "route_table_{}".format(args.get("table", "default"))
    if _is_logical_interface_call(rpc, args):
        return "logical_interfaces_{}".format(_slug(args["interface_name"]))
    if rpc == PIC_DETAIL_RPC and "fpc_slot" in args and "pic_slot" in args:
        # One name per PIC: a PIC that rejects the RPC must not block the others.
        return "transceiver_pic_{}_{}".format(_slug(str(args["fpc_slot"])), _slug(str(args["pic_slot"])))
    named = _named_by_argument(rpc, args)
    if named:
        return named
    plain = _plain(args)
    for name, (spec_rpc, spec_args) in RPCS.items():
        if spec_rpc == rpc and _plain(spec_args) == plain:
            return name
    if rpc == CLI_RPC:
        return "cli_{}".format(_slug(args.get("command", "")))
    return rpc
