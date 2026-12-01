import dataclasses
from types import SimpleNamespace
import logging
from ipaddress import IPv4Address

import pytest
from pydantic import ValidationError
from carthage.dependency_injection import AsyncInjector, InjectionKey

from python.models import Device, ModelStore, NIC

'''
Tests for per-device NICs: the NIC/Device models and how python.layout turns
them into network links (segment attachment, static addressing, MAC, naming).
None of these deploy anything; layout tests stop at resolved network links.
'''

TOPOLOGY = 'Small Hospital'
DEFAULT_NET = 'hospital_floor'

def test_nic_defaults_to_dhcp_without_addressing():
    nic = NIC(name='eth0', interface_name='eth0')
    assert nic.dhcp is True
    assert nic.ipv4_address is None
    assert nic.gateway is None
    assert nic.mac_address is None
    assert nic.network is None


def test_nic_static_address_is_accepted():
    nic = NIC(name='eth0', interface_name='eth0', dhcp=False,
              ipv4_address='10.20.100.50', gateway='10.20.100.1')
    assert nic.ipv4_address == IPv4Address('10.20.100.50')
    assert nic.gateway == IPv4Address('10.20.100.1')


@pytest.mark.parametrize('kwargs, message', [
    ({'dhcp': True, 'ipv4_address': '10.20.100.50'}, 'only used when dhcp is False'),
    ({'dhcp': True, 'gateway': '10.20.100.1'}, 'only used when dhcp is False'),
    ({'dhcp': False}, 'ipv4_address is required'),
    ({'dhcp': False, 'gateway': '10.20.100.1'}, 'ipv4_address is required'),
])
def test_nic_rejects_inconsistent_addressing(kwargs, message):
    with pytest.raises(ValidationError, match=message):
        NIC(name='eth0', interface_name='eth0', **kwargs)


@pytest.mark.parametrize('mac', ['not-a-mac', '00:11:22:33:44', '00-11-22-33-44-55', 'zz:11:22:33:44:55'])
def test_nic_rejects_bad_mac(mac):
    with pytest.raises(ValidationError):
        NIC(name='eth0', interface_name='eth0', mac_address=mac)


@pytest.mark.parametrize('interface_name', ['', '0eth', 'Eth0', 'eth_0', 'a' * 16])
def test_nic_rejects_bad_interface_name(interface_name):
    with pytest.raises(ValidationError):
        NIC(name='eth0', interface_name=interface_name)


def test_device_rejects_duplicate_interface_names():
    with pytest.raises(ValidationError, match='duplicate NIC interface names'):
        Device(name='dupnics', type='bareMetal', nics=[
            NIC(name='first', interface_name='eth0'),
            NIC(name='second', interface_name='eth0'),
        ])


def test_device_accepts_multiple_nics_and_round_trips():
    device = Device(name='multinic', type='bareMetal', nics=[
        NIC(name='uplink', interface_name='eth0', network=DEFAULT_NET),
        NIC(name='mgmt', interface_name='eth1', network='servers', dhcp=False,
            ipv4_address='10.20.107.9', mac_address='02:00:00:00:00:09'),
    ])
    again = Device.model_validate(device.model_dump(mode='json'))
    assert [n.interface_name for n in again.nics] == ['eth0', 'eth1']
    assert again.nics[1].network == 'servers'
    assert again.nics[1].ipv4_address == IPv4Address('10.20.107.9')
    assert again.nics[1].mac_address == '02:00:00:00:00:09'


def test_device_defaults_to_no_nics():
    assert Device(name='nonics', type='bareMetal').nics == []


# --------------------------------------------------------------------------
# Legacy (pre-NIC) devices.yml records
# --------------------------------------------------------------------------

def test_legacy_dhcp_fields_migrate_to_single_eth0_nic():
    device = Device.model_validate({
        'id': 'legacy1', 'name': 'legacy-dhcp', 'type': 'container',
        'dhcp': True, 'mac_address': None, 'ipv4_manual': None, 'gateway': None,
        'dns_servers': [],
    })
    assert len(device.nics) == 1
    nic = device.nics[0]
    assert (nic.interface_name, nic.dhcp, nic.ipv4_address, nic.network) == ('eth0', True, None, None)


def test_legacy_static_fields_migrate_to_static_nic():
    device = Device.model_validate({
        'id': 'legacy2', 'name': 'legacy-static', 'type': 'vm',
        'dhcp': False, 'mac_address': '02:00:00:00:00:02',
        'ipv4_manual': '10.20.100.77', 'gateway': '10.20.100.1',
    })
    nic = device.nics[0]
    assert nic.dhcp is False
    assert nic.ipv4_address == IPv4Address('10.20.100.77')
    assert nic.gateway == IPv4Address('10.20.100.1')
    assert nic.mac_address == '02:00:00:00:00:02'


def test_legacy_fields_do_not_overwrite_explicit_nics():
    device = Device.model_validate({
        'id': 'legacy3', 'name': 'legacy-mixed', 'type': 'bareMetal',
        'dhcp': True,
        'nics': [{'name': 'only', 'interface_name': 'ens3', 'network': 'servers'}],
    })
    assert [n.interface_name for n in device.nics] == ['ens3']


def _resolved_links(injector, loop, *devices, topology=TOPOLOGY):
    '''Build the real layout with *devices* added and return ``{device name: network_links}``.'''
    from python.layout import build_layout

    model_store = injector.get_instance(InjectionKey(ModelStore))
    model_store.settings.current_topology = topology
    for device in devices:
        model_store.store_synchronize(device)
    ainjector = AsyncInjector(injector)
    layout = loop.run_until_complete(ainjector(build_layout, load_model_store=False))
    try:
        models = loop.run_until_complete(layout.resolve_networking(force=True))
        wanted = {d.name for d in devices}
        # Closing the layout clears its links, so snapshot plain data first.
        return {
            m.name: {
                interface: SimpleNamespace(
                    net=SimpleNamespace(name=link.net.name),
                    mac=link.mac,
                    dns_name=getattr(link, 'dns_name', None),
                    merged_v4_config=dataclasses.replace(link.merged_v4_config),
                )
                for interface, link in m.network_links.items()
            }
            for m in models if getattr(m, 'name', None) in wanted
        }
    finally:
        layout.injector.close()


def _device(name, device_type, *nics):
    return Device(name=name, type=device_type, nics=list(nics))


@pytest.mark.parametrize('device_type', ['bareMetal', 'container', 'vm'])
def test_device_without_nics_has_no_links(injector, loop, device_type):
    links = _resolved_links(injector, loop, _device('nolinks', device_type))
    assert links['nolinks'] == {}


@pytest.mark.parametrize('device_type', ['bareMetal', 'container', 'vm'])
def test_nic_without_network_uses_default_network(injector, loop, device_type):
    nic = NIC(name='eth0', interface_name='eth0')
    links = _resolved_links(injector, loop, _device('defnet', device_type, nic))['defnet']
    assert set(links) == {'eth0'}
    assert links['eth0'].net.name == DEFAULT_NET


@pytest.mark.parametrize('device_type', ['bareMetal', 'container', 'vm'])
def test_each_nic_attaches_to_its_selected_segment(injector, loop, device_type):
    device = _device(
        'multinet', device_type,
        NIC(name='floor', interface_name='eth0', network='hospital_floor'),
        NIC(name='servers', interface_name='eth1', network='servers'),
        NIC(name='rad', interface_name='eth2', network='radiology1'),
    )
    links = _resolved_links(injector, loop, device)['multinet']
    assert {name: link.net.name for name, link in links.items()} == {
        'eth0': 'hospital_floor', 'eth1': 'servers', 'eth2': 'radiology1'}


def test_nic_on_unknown_segment_falls_back_to_default_and_warns(injector, loop, caplog):
    nic = NIC(name='stray', interface_name='eth0', network='not_in_topology')
    with caplog.at_level(logging.WARNING):
        links = _resolved_links(injector, loop, _device('strayed', 'bareMetal', nic))['strayed']
    assert links['eth0'].net.name == DEFAULT_NET
    assert 'not_in_topology' in caplog.text
    assert 'strayed' in caplog.text


def test_nic_follows_topology_selection(injector, loop):
    '''The same NIC resolves against whichever topology is current.'''
    nic = NIC(name='eth0', interface_name='eth0', network='servers')
    in_hospital = _resolved_links(injector, loop, _device('topo', 'bareMetal', nic))['topo']
    assert in_hospital['eth0'].net.name == 'servers'

    in_flat = _resolved_links(injector, loop, _device('topo', 'bareMetal', nic),
                              topology='Flat /24')['topo']
    assert in_flat['eth0'].net.name == 'whs_lab'  # 'servers' is not in Flat /24


def test_dhcp_nic_inherits_segment_addressing(injector, loop):
    nic = NIC(name='eth0', interface_name='eth0', network='servers')
    link = _resolved_links(injector, loop, _device('dhcpnic', 'bareMetal', nic))['dhcpnic']['eth0']
    v4 = link.merged_v4_config
    assert v4.dhcp is True
    assert v4.address is None


def test_static_nic_gets_address_and_disables_dhcp(injector, loop):
    nic = NIC(name='eth0', interface_name='eth0', network='servers', dhcp=False,
              ipv4_address='10.20.107.42')
    link = _resolved_links(injector, loop, _device('staticnic', 'bareMetal', nic))['staticnic']['eth0']
    v4 = link.merged_v4_config
    assert v4.dhcp is False
    assert v4.address == IPv4Address('10.20.107.42')
    # First NIC without an explicit gateway inherits the segment's gateway.
    assert v4.gateway == IPv4Address('10.20.107.1')


def test_static_nic_explicit_gateway_wins(injector, loop):
    nic = NIC(name='eth0', interface_name='eth0', network='servers', dhcp=False,
              ipv4_address='10.20.107.42', gateway='10.20.107.254')
    v4 = _resolved_links(injector, loop, _device('gwnic', 'bareMetal', nic))['gwnic']['eth0'].merged_v4_config
    assert v4.gateway == IPv4Address('10.20.107.254')


def test_secondary_static_nic_has_no_default_route(injector, loop):
    device = _device(
        'twostatic', 'bareMetal',
        NIC(name='primary', interface_name='eth0', network='hospital_floor', dhcp=False,
            ipv4_address='10.20.100.60'),
        NIC(name='second', interface_name='eth1', network='servers', dhcp=False,
            ipv4_address='10.20.107.60'),
    )
    links = _resolved_links(injector, loop, device)['twostatic']
    assert links['eth0'].merged_v4_config.gateway == IPv4Address('10.20.100.1')
    assert links['eth1'].merged_v4_config.gateway is False


def test_device_dns_servers_apply_to_static_nics(injector, loop):
    device = Device(
        name='dnsnic', type='bareMetal', dns_servers=['10.20.100.250'],
        nics=[NIC(name='eth0', interface_name='eth0', dhcp=False, ipv4_address='10.20.100.61')])
    v4 = _resolved_links(injector, loop, device)['dnsnic']['eth0'].merged_v4_config
    assert [str(s) for s in v4.dns_servers] == ['10.20.100.250']


@pytest.mark.parametrize('device_type', ['bareMetal', 'container', 'vm'])
def test_explicit_mac_address_is_used(injector, loop, device_type):
    device = _device(
        'macnic', device_type,
        NIC(name='eth0', interface_name='eth0', mac_address='02:aa:bb:cc:dd:01'),
        NIC(name='eth1', interface_name='eth1', network='servers', mac_address='02:aa:bb:cc:dd:02'),
    )
    links = _resolved_links(injector, loop, device)['macnic']
    assert links['eth0'].mac == '02:aa:bb:cc:dd:01'
    assert links['eth1'].mac == '02:aa:bb:cc:dd:02'


def test_nics_on_different_devices_may_share_interface_names(injector, loop):
    nic = NIC(name='eth0', interface_name='eth0')
    links = _resolved_links(injector, loop,
                            _device('shared-a', 'bareMetal', nic),
                            _device('shared-b', 'bareMetal', nic))
    assert set(links['shared-a']) == set(links['shared-b']) == {'eth0'}