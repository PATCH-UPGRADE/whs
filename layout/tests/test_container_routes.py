from types import SimpleNamespace as NS

import pytest

from python import container_routes
from python.container_routes import ContainerRoutesMixin


def link(interface, gateway, network_gateway):
    return NS(interface=interface, merged_v4_config=NS(gateway=gateway),
              net=NS(v4_config=NS(gateway=network_gateway)))


class FakeContainer:
    readonly = False
    full_name = 'fake'
    stopped = False

    def __init__(self, pid, *links):
        self.pid = pid
        self.network_links = {l.interface: l for l in links}

    async def start_machine(self):
        pass

    async def stop_machine(self):
        self.stopped = True

    async def podman(self, *args, **kwargs):
        return f'{self.pid}\n'


class Routed(ContainerRoutesMixin, FakeContainer):
    pass


@pytest.fixture
def commands(monkeypatch):
    commands = []
    async def nsenter(*args, **kwargs):
        commands.append(args[5:])
    monkeypatch.setattr(container_routes, 'sh', NS(nsenter=nsenter))
    return commands


def test_network_gateways_need_no_changes(loop, commands):
    loop.run_until_complete(Routed(42, link('eth0', '10.0.0.1', '10.0.0.1')).start_machine())
    assert commands == []


def test_override_and_suppression(loop, commands):
    container = Routed(42, link('eth0', '10.0.0.254', '10.0.0.1'), link('eth1', False, '10.0.1.1'))
    loop.run_until_complete(container.start_machine())
    assert commands == [
        ('route', 'flush', 'default'),
        ('route', 'add', 'default', 'via', '10.0.0.254', 'dev', 'eth0', 'metric', '100')]


def test_failure_stops_container(loop, commands):
    container = Routed(0, link('eth0', False, '10.0.0.1'))
    with pytest.raises(RuntimeError):
        loop.run_until_complete(container.start_machine())
    assert container.stopped
