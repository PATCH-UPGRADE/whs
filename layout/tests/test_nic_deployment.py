'''
Brings up a real two-NIC container and reads its addresses and MACs from the
running network namespace.  Requires root and podman. Only the device under test is started.

REQUIRES: Setting WHS_TEST_VM_IMAGE_DIR=/tmp/vm and then placing /tmp/vm/images/debian-13-nocloud-arm64.qcow2

WARNING: removes every podman container and network labelled as part of the
whs layout, before and after the test.  Only runs when WHS_TEST_VM_IMAGE_DIR
is set, as it is in CI.
'''
import json
import os
import subprocess
import xml.etree.ElementTree as ET

import pytest
from carthage import InjectionKey, Machine
from carthage.modeling import CarthageLayout, MachineModel
from carthage.pytest import TestTiming, async_test

from python.models import NIC, Device
from test_deployment import DEPLOYMENT_TEST_TIMEOUT

pytestmark = pytest.mark.skipif(
    not os.environ.get('WHS_TEST_VM_IMAGE_DIR'),
    reason='real deployment test; set WHS_TEST_VM_IMAGE_DIR to run it')

DEVICE_NAME = 'nicprobe'
NGINX_IMAGE_ID = 'ae2ca98222e3461f908accaf9ea7fd1a'  # from the test model store
ETH0_MAC = '02:00:0a:14:64:dc'
ETH1_MAC = '02:00:0a:14:6b:dc'

VM_DEVICE_NAME = 'nicvmprobe'
VM_IMAGE_ID = 'debian_arm'  # debian-13-nocloud-arm64.qcow2, from the test model store
VM_ETH0_MAC = '02:00:0a:14:64:dd'
VM_ETH1_MAC = '02:00:0a:14:6b:dd'


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def remove_whs_resources():
    '''Topologies reuse subnets, so leftovers from other tests would collide.'''
    label = '--filter=label=carthage.layout=whs'
    if containers := run('podman', 'ps', '-aq', label).split():
        run('podman', 'rm', '-f', '-v', *containers)
    if networks := run('podman', 'network', 'ls', '-q', label).split():
        run('podman', 'network', 'rm', '-f', *networks)


@pytest.fixture
def clean_podman():
    remove_whs_resources()
    yield
    remove_whs_resources()


def two_nic_container_device():
    # Addresses are outside the .10-.200 pool.  Both MACs are explicit so the
    # test asserts against known values rather than Carthage's own output.
    return Device(
        name=DEVICE_NAME,
        type='container',
        container_image_id=NGINX_IMAGE_ID,
        nics=[
            NIC(
                interface_name='eth0',
                network='hospital_floor',
                dhcp=False,
                ipv4_address='10.20.100.220',
                mac_address=ETH0_MAC,
            ),
            NIC(
                interface_name='eth1',
                network='servers',
                dhcp=False,
                ipv4_address='10.20.107.220',
                mac_address=ETH1_MAC,
            ),
        ])


def two_nic_vm():
    return Device(
        name=VM_DEVICE_NAME,
        type='vm',
        vm_image_id=VM_IMAGE_ID,
        architecture='aarch64',
        cloud_init=False,
        display=False,
        nics=[
            NIC(
                interface_name='eth0',
                network='hospital_floor',
                dhcp=False,
                ipv4_address='10.20.100.221',
                mac_address=VM_ETH0_MAC,
            ),
            NIC(
                interface_name='eth1',
                network='servers',
                dhcp=False,
                ipv4_address='10.20.107.221',
                mac_address=VM_ETH1_MAC,
            ),
        ])


@async_test
async def test_two_nic_container_addresses(clean_podman, ainjector, model_store):
    model_store.store_synchronize(two_nic_container_device())
    model_store.settings.current_topology = 'Small Hospital'
    model_store.save()

    with TestTiming(DEPLOYMENT_TEST_TIMEOUT):
        layout = await ainjector.get_instance_async(CarthageLayout)
        model = await layout.ainjector.get_instance_async(
            InjectionKey(MachineModel, host=DEVICE_NAME, _ready=False))
        # Start only dependencies declared on this model, i.e. not the
        # layout-wide MachineDependency on the routers and DHCP server.
        model.override_dependencies = True
        machine = await layout.ainjector.get_instance_async(
            InjectionKey(Machine, host=DEVICE_NAME, _ready=True))
        assert machine.model is model
        await machine.start_machine()

    pid = run('podman', 'inspect', '--format', '{{.State.Pid}}', machine.full_name).strip()
    assert int(pid) > 0, 'container is not running'

    # The host's ip binary in the container's namespace; nginx has none.
    links = json.loads(run('nsenter', '--target', pid, '--net', 'ip', '-j', '-4', 'addr', 'show'))
    links = {link['ifname']: link for link in links if link['ifname'] != 'lo'}

    def ip(*args):
        # The host's ip binary in the container's namespace; nginx has none.
        return json.loads(run('nsenter', '--target', pid, '--net', 'ip', '-j', *args))

    addresses = {
        link['ifname']: [f"{a['local']}/{a['prefixlen']}" for a in link['addr_info']]
        for link in ip('-4', 'addr', 'show') if link['ifname'] != 'lo'
    }
    assert addresses == {'eth0': ['10.20.100.220/24'], 'eth1': ['10.20.107.220/24']}

    # MACs come from `ip link`; `ip -4 addr` omits link-layer fields.
    macs = {
        link['ifname']: link['address'].lower()
        for link in ip('link', 'show') if link['ifname'] != 'lo'
    }
    assert macs == {'eth0': ETH0_MAC, 'eth1': ETH1_MAC}

@async_test
async def test_two_nic_vm_libvirt_interfaces(ainjector, model_store):
    '''Renders the VM's libvirt domain XML without booting it.

    Booting would wait for the qemu guest agent to report an address, which
    the nocloud image cannot do without cloud-init or the router's DHCP.  The
    domain XML is where Carthage turns NICs into vNICs, so that is what we check.
    '''
    model_store.store_synchronize(two_nic_vm())
    model_store.settings.current_topology = 'Small Hospital'
    model_store.save()

    layout = await ainjector.get_instance_async(CarthageLayout)
    machine = await layout.ainjector.get_instance_async(
        InjectionKey(Machine, host=VM_DEVICE_NAME, _ready=False))
    try:
        with TestTiming(DEPLOYMENT_TEST_TIMEOUT):
            await machine.write_config()

        domain = ET.parse(machine.config_path).getroot()
        interfaces = [
            (iface.get('type'),
             iface.find('mac').get('address').lower(),
             iface.find('source').get('bridge'))
            for iface in domain.findall('./devices/interface')
        ]
        # Order matters: it decides PCI slot order, and so NIC order in the guest.
        # Topology bridges are named after their networks (topology.py).
        assert interfaces == [
            ('bridge', VM_ETH0_MAC, 'hospital_floor'),
            ('bridge', VM_ETH1_MAC, 'servers'),
        ]
    finally:
        if machine.volume is not None:
            await machine.volume.delete()
        if os.path.exists(machine.config_path):
            os.unlink(machine.config_path)
