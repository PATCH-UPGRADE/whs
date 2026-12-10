import dataclasses
import json
import os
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
 
def _dev(name, mac=None, ip=None):
    return Device(name=name, type='vm', nics=[NIC(
        interface_name='eth0', mac_address=mac, dhcp=ip is None, ipv4_address=ip)])


@pytest.mark.parametrize('first, second, message', [
    # same MAC, differing only in case
    (dict(mac='02:00:00:00:00:01'), dict(mac='02:00:00:00:00:01'.upper()), 'MAC address'),
    # same static IPv4
    (dict(ip='10.20.100.50'), dict(ip='10.20.100.50'), 'IPv4 address'),
])
def test_colliding_mac_or_ip_is_rejected(model_store, first, second, message):
    model_store.store_synchronize(_dev('dev-a', **first))
    with pytest.raises(ValueError, match=message):
        model_store.check_device(_dev('dev-b', **second))


def test_distinct_mac_and_ip_are_accepted(model_store):
    model_store.store_synchronize(_dev('dev-a', mac='02:00:00:00:00:01', ip='10.20.100.50'))
    model_store.check_device(_dev('dev-b', mac='02:00:00:00:00:02', ip='10.20.100.51'))


def test_device_does_not_collide_with_itself(model_store):
    stored = _dev('dev-a', mac='02:00:00:00:00:01', ip='10.20.100.50')
    model_store.store_synchronize(stored)
    model_store.check_device(stored.model_copy(update={'description': 'edited'}))


def test_save_refuses_a_store_with_colliding_nics(model_store):
    model_store.store_synchronize(_dev('dev-a', mac='02:00:00:00:00:01'))
    model_store.store_synchronize(_dev('dev-b', mac='02:00:00:00:00:01'))
    with pytest.raises(ValueError, match='MAC address'):
        model_store.save()


def test_nic_defaults_to_dhcp_without_addressing():
    nic = NIC(interface_name='eth0')
    assert nic.dhcp is True
    assert nic.ipv4_address is None
    assert nic.gateway is None
    assert nic.mac_address is None
    assert nic.network is None


def test_nic_static_address_is_accepted():
    nic = NIC(interface_name='eth0', dhcp=False,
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
        NIC(interface_name='eth0', **kwargs)


@pytest.mark.parametrize('mac', ['not-a-mac', '00:11:22:33:44', '00-11-22-33-44-55', 'zz:11:22:33:44:55'])
def test_nic_rejects_bad_mac(mac):
    with pytest.raises(ValidationError):
        NIC(interface_name='eth0', mac_address=mac)


@pytest.mark.parametrize('interface_name', ['', '0eth', 'Eth0', 'eth_0', 'a' * 16])
def test_nic_rejects_bad_interface_name(interface_name):
    with pytest.raises(ValidationError):
        NIC(interface_name=interface_name)


def test_device_rejects_duplicate_interface_names():
    with pytest.raises(ValidationError, match='duplicate NIC interface names'):
        Device(name='dupnics', type='bareMetal', nics=[
            NIC(interface_name='eth0'),
            NIC(interface_name='eth0'),
        ])


def test_device_accepts_multiple_nics_and_round_trips():
    device = Device(name='multinic', type='bareMetal', nics=[
        NIC(interface_name='eth0', network=DEFAULT_NET),
        NIC(interface_name='eth1', network='servers', dhcp=False,
            ipv4_address='10.20.107.9', mac_address='02:00:00:00:00:09'),
    ])
    again = Device.model_validate(device.model_dump(mode='json'))
    assert [n.interface_name for n in again.nics] == ['eth0', 'eth1']
    assert again.nics[1].network == 'servers'
    assert again.nics[1].ipv4_address == IPv4Address('10.20.107.9')
    assert again.nics[1].mac_address == '02:00:00:00:00:09'


def test_device_defaults_to_single_dhcp_eth0():
    nics = Device(name='defaultnic', type='bareMetal').nics
    assert len(nics) == 1
    assert (nics[0].interface_name, nics[0].dhcp, nics[0].network) == ('eth0', True, None)


def test_device_default_nics_are_not_shared_between_instances():
    first = Device(name='first-dev', type='bareMetal')
    second = Device(name='second-dev', type='bareMetal')
    assert first.nics[0] is not second.nics[0]


def test_device_explicit_empty_nics_is_respected():
    assert Device(name='nonics', type='bareMetal', nics=[]).nics == []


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
    nic = NIC(interface_name='eth0')
    links = _resolved_links(injector, loop, _device('defnet', device_type, nic))['defnet']
    assert set(links) == {'eth0'}
    assert links['eth0'].net.name == DEFAULT_NET


@pytest.mark.parametrize('device_type', ['bareMetal', 'container', 'vm'])
def test_each_nic_attaches_to_its_selected_segment(injector, loop, device_type):
    device = _device(
        'multinet', device_type,
        NIC(interface_name='eth0', network='hospital_floor'),
        NIC(interface_name='eth1', network='servers'),
        NIC(interface_name='eth2', network='radiology1'),
    )
    links = _resolved_links(injector, loop, device)['multinet']
    assert {name: link.net.name for name, link in links.items()} == {
        'eth0': 'hospital_floor', 'eth1': 'servers', 'eth2': 'radiology1'}


def test_nic_follows_topology_selection(injector, loop):
    '''The same NIC resolves against whichever topology is current.'''
    nic = NIC(interface_name='eth0', network='servers')
    in_hospital = _resolved_links(injector, loop, _device('topo', 'bareMetal', nic))['topo']
    assert in_hospital['eth0'].net.name == 'servers'


def test_device_with_unknown_network_is_not_deployed(injector, loop):
    bad = _device('badnet', 'bareMetal', NIC(interface_name='eth0', network='servers'))
    good = _device('goodnet', 'bareMetal', NIC(interface_name='eth0'))
    links = _resolved_links(injector, loop, bad, good, topology='Flat /24')
    assert 'badnet' in os.environ['CARTHAGE_DEPLOY_EXCLUDE'].split()
    assert 'goodnet' in os.environ['CARTHAGE_DEPLOY_INCLUDE'].split()
    assert 'eth0' not in links['badnet']


def test_secondary_dhcp_nic_has_no_default_route_and_keeps_dns(injector, loop):
    device = Device(
        name='dhcptwo', type='bareMetal', dns_servers=['10.20.100.250'],
        nics=[NIC(interface_name='eth0'),
              NIC(interface_name='eth1', network='servers')])
    links = _resolved_links(injector, loop, device)['dhcptwo']
    assert links['eth0'].merged_v4_config.gateway == IPv4Address('10.20.100.1')
    assert links['eth1'].merged_v4_config.gateway is False
    assert links['eth1'].merged_v4_config.dhcp is True
    assert [str(s) for s in links['eth1'].merged_v4_config.dns_servers] == ['10.20.100.250']


def test_dhcp_nic_inherits_segment_addressing(injector, loop):
    nic = NIC(interface_name='eth0', network='servers')
    link = _resolved_links(injector, loop, _device('dhcpnic', 'bareMetal', nic))['dhcpnic']['eth0']
    v4 = link.merged_v4_config
    assert v4.dhcp is True
    assert v4.address is None


def test_static_nic_gets_address_and_disables_dhcp(injector, loop):
    nic = NIC(interface_name='eth0', network='servers', dhcp=False,
              ipv4_address='10.20.107.42')
    link = _resolved_links(injector, loop, _device('staticnic', 'bareMetal', nic))['staticnic']['eth0']
    v4 = link.merged_v4_config
    assert v4.dhcp is False
    assert v4.address == IPv4Address('10.20.107.42')
    # First NIC without an explicit gateway inherits the segment's gateway.
    assert v4.gateway == IPv4Address('10.20.107.1')


def test_static_nic_explicit_gateway_wins(injector, loop):
    nic = NIC(interface_name='eth0', network='servers', dhcp=False,
              ipv4_address='10.20.107.42', gateway='10.20.107.254')
    v4 = _resolved_links(injector, loop, _device('gwnic', 'bareMetal', nic))['gwnic']['eth0'].merged_v4_config
    assert v4.gateway == IPv4Address('10.20.107.254')

def test_secondary_static_nic_has_no_default_route(injector, loop):
    device = _device(
        'twostatic', 'bareMetal',
        NIC(interface_name='eth0', network='hospital_floor', dhcp=False,
            ipv4_address='10.20.100.60'),
        NIC(interface_name='eth1', network='servers', dhcp=False,
            ipv4_address='10.20.107.60'),
    )
    links = _resolved_links(injector, loop, device)['twostatic']
    assert links['eth0'].merged_v4_config.gateway == IPv4Address('10.20.100.1')
    assert links['eth1'].merged_v4_config.gateway is False

def test_device_dns_servers_apply_to_static_nics(injector, loop):
    device = Device(
        name='dnsnic', type='bareMetal', dns_servers=['10.20.100.250'],
        nics=[NIC(interface_name='eth0', dhcp=False, ipv4_address='10.20.100.61')])
    v4 = _resolved_links(injector, loop, device)['dnsnic']['eth0'].merged_v4_config
    assert [str(s) for s in v4.dns_servers] == ['10.20.100.250']

@pytest.mark.parametrize('device_type', ['bareMetal', 'container', 'vm'])
def test_explicit_mac_address_is_used(injector, loop, device_type):
    device = _device(
        'macnic', device_type,
        NIC(interface_name='eth0', mac_address='02:aa:bb:cc:dd:01'),
        NIC(interface_name='eth1', network='servers', mac_address='02:aa:bb:cc:dd:02'),
    )
    links = _resolved_links(injector, loop, device)['macnic']
    assert links['eth0'].mac == '02:aa:bb:cc:dd:01'
    assert links['eth1'].mac == '02:aa:bb:cc:dd:02'

def test_nics_on_different_devices_may_share_interface_names(injector, loop):
    nic = NIC(interface_name='eth0')
    links = _resolved_links(injector, loop,
                            _device('shared-a', 'bareMetal', nic),
                            _device('shared-b', 'bareMetal', nic))
    assert set(links['shared-a']) == set(links['shared-b']) == {'eth0'}

def test_devices_without_nics_are_not_deployed(injector, loop):
    _resolved_links(injector, loop, _device('nonet', 'container'),
                    _device('hasnet', 'container', NIC(interface_name='eth0')))
    assert 'nonet' in os.environ['CARTHAGE_DEPLOY_EXCLUDE'].split()
    assert 'nonet' not in os.environ['CARTHAGE_DEPLOY_INCLUDE'].split()
    assert 'hasnet' in os.environ['CARTHAGE_DEPLOY_INCLUDE'].split()

def test_device_with_nic_to_sync_is_json_serializable():
    '''Entanglement JSON-encodes to_sync() output, so IP addresses must be strings.'''
    device = Device(
        name='syncdev', type='bareMetal', dns_servers=['10.20.100.250'],
        nics=[NIC(interface_name='eth0', dhcp=False,
                  ipv4_address='10.20.100.50', gateway='10.20.100.1'),
              NIC(interface_name='eth1')])

    synced = json.loads(json.dumps(device.to_sync()))

    assert synced['dns_servers'] == ['10.20.100.250']
    assert synced['nics'][0]['ipv4_address'] == '10.20.100.50'
    assert synced['nics'][0]['gateway'] == '10.20.100.1'
    assert synced['nics'][1]['ipv4_address'] is None
    assert synced['nics'][1]['gateway'] is None

def test_container_nic_gateway_is_ignored(injector, loop):
    device = _device(
        'ctrgw', 'container',
        NIC(interface_name='eth0', network='hospital_floor', dhcp=False,
            ipv4_address='10.20.100.62', gateway='10.20.100.254'),
        NIC(interface_name='eth1', network='servers'))
    links = _resolved_links(injector, loop, device)['ctrgw']
    # Containers always use their network's gateway; nothing is overridden or suppressed.
    assert links['eth0'].merged_v4_config.gateway == IPv4Address('10.20.100.1')
    assert links['eth1'].merged_v4_config.gateway == IPv4Address('10.20.107.1')
