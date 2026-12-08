'''
Deploys a real two-NIC container and reads its addresses and routes from the
running network namespace.  Requires root and podman.

WARNING: removes every podman container and network labelled as part of the
whs layout, before and after the test.  Only runs when WHS_TEST_VM_IMAGE_DIR
is set, as it is in CI.
'''
import json
import os
import subprocess

import pytest
from carthage import InjectionKey, Machine
from carthage.pytest import TestTiming, async_test
from httpx import ASGITransport, AsyncClient

from python.models import NIC, Device
from test_deployment import DEPLOYMENT_TEST_TIMEOUT, wait_for_completed_deployment

pytestmark = pytest.mark.skipif(
    not os.environ.get('WHS_TEST_VM_IMAGE_DIR'),
    reason='real deployment test; set WHS_TEST_VM_IMAGE_DIR to run it')

DEVICE_NAME = 'nicprobe'
NGINX_IMAGE_ID = 'ae2ca98222e3461f908accaf9ea7fd1a'  # from the test model store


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


def two_nic_device():
    # Addresses are outside the .10-.200 pool.  The .254 gateway differs from
    # the network's .1, so podman's own routes cannot satisfy the assertion.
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
                gateway='10.20.100.254'
            ),
            NIC(
                interface_name='eth1',
                network='servers',
                dhcp=False,
                ipv4_address='10.20.107.220'
            ),
        ])


@async_test
async def test_two_nic_container_addresses_and_default_route(clean_podman, app, model_store):
    for device in list(model_store.devices.values()):
        model_store.store_synchronize(device.model_copy(update={'enabled_for_deployment': False}))
    model_store.store_synchronize(two_nic_device())
    model_store.settings.current_topology = 'Small Hospital'
    model_store.save()

    with TestTiming(DEPLOYMENT_TEST_TIMEOUT):
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/api/v1/deploy')
            assert response.status_code == 200
            status = await wait_for_completed_deployment(client)

    assert status['failures'] == []
    assert status['dependency_failures'] == []

    machine = await app.state.layout.ainjector.get_instance_async(
        InjectionKey(Machine, host=DEVICE_NAME, _ready=False))
    pid = run('podman', 'inspect', '--format', '{{.State.Pid}}', machine.full_name).strip()
    assert int(pid) > 0, 'container is not running'

    def ip(*args):
        # The host's ip binary in the container's namespace; nginx has none.
        return json.loads(run('nsenter', '--target', pid, '--net', 'ip', '-j', '-4', *args))

    addresses = {
        link['ifname']: [f"{a['local']}/{a['prefixlen']}" for a in link['addr_info']]
        for link in ip('addr', 'show') if link['ifname'] != 'lo'
    }
    assert addresses == {'eth0': ['10.20.100.220/24'], 'eth1': ['10.20.107.220/24']}

    defaults = [(r['gateway'], r['dev']) for r in ip('route', 'show', 'default')]
    assert defaults == [('10.20.100.254', 'eth0')]
