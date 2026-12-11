import os
import socket
from types import SimpleNamespace
import pytest

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse

from carthage import InjectionKey
from carthage.modeling import MachineModel
import yaml

from python import web_backend
from python.models import NIC, Device

'''
Web backend tests that tend to mock resources and do not require sudo to run.
Instantiating Carthage objects is fine, but causing Networks or Machines to be async_ready directly or indirectly is inappropriate for this series of tests.
'''


class FakeDomain:
    def __init__(self, backend_socket: socket.socket):
        self.backend_socket = backend_socket
        self.calls: list[tuple[int, int]] = []

    def openGraphicsFD(self, idx: int, flags: int = 0) -> int:
        self.calls.append((idx, flags))
        return os.dup(self.backend_socket.fileno())


class FakeLibvirtConnection:
    def __init__(self, domain: FakeDomain):
        self.domain = domain
        self.lookups: list[str] = []

    def lookupByName(self, name: str) -> FakeDomain:
        self.lookups.append(name)
        return self.domain


def test_vnc_websocket_proxies_bytes_for_seeded_device(app):
    backend_socket, peer_socket = socket.socketpair()
    backend_socket.settimeout(1.0)
    peer_socket.settimeout(1.0)
    fake_domain = FakeDomain(backend_socket)
    fake_conn = FakeLibvirtConnection(fake_domain)
    app.dependency_overrides[web_backend.get_libvirt_connection] = lambda: fake_conn
    client = TestClient(app)

    try:
        with client.websocket_connect("/api/v1/vnc_websocket/tester01", subprotocols=["binary"]) as websocket:
            websocket.send_bytes(b"client-to-vnc")
            assert peer_socket.recv(1024) == b"client-to-vnc"

            peer_socket.sendall(b"vnc-to-client")
            assert websocket.receive_bytes() == b"vnc-to-client"

        assert fake_conn.lookups == ["whs-tester01"]
        assert fake_domain.calls == [(0, web_backend.libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)]
    finally:
        app.dependency_overrides.clear()
        backend_socket.close()
        peer_socket.close()


def test_vnc_websocket_missing_device_fails_handshake(app):
    client = TestClient(app)

    try:
        with client.websocket_connect("/api/v1/vnc_websocket/does-not-exist", subprotocols=["binary"]):
            raise AssertionError("websocket handshake unexpectedly succeeded")
    except WebSocketDenialResponse as exc:
        assert exc.status_code == 404
        assert exc.content == b'{"detail":"Device not found"}'


def test_models_import_merges_uploaded_yaml(app, model_store, monkeypatch):
    def discard_background_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(web_backend.asyncio, "ensure_future", discard_background_task)
    client = TestClient(app)

    response = client.post(
        "/api/v1/models/import",
        files={
            "file": (
                "whs-models.yaml",
                """
vm_images:
  imported_vm:
    name: imported-image.qcow2
    description: Imported image
    version: "2026.06"
    type: qcow2
devices:
  imported_device:
    name: imported01
    description: Imported device
    type: vm
    vm_image:
      id: imported_vm
      name: imported-image.qcow2
      type: qcow2
""",
                "application/x-yaml",
            )
        },
    )

    assert response.status_code == 200
    assert response.json() == {"message": "Success"}
    assert "imported_vm" in model_store.vm_images
    assert "imported_device" in model_store.devices
    assert model_store.devices["imported_device"].vm_image_id == "imported_vm"


def test_models_import_invalid_yaml_returns_400(app, monkeypatch):
    def discard_background_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(web_backend.asyncio, "ensure_future", discard_background_task)
    client = TestClient(app)

    response = client.post(
        "/api/v1/models/import",
        files={
            "file": (
                "whs-models.yaml",
                "devices: []\n",
                "application/x-yaml",
            )
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Expected devices to be a mapping"


def test_models_import_regenerates_layout_with_new_machine(app, loop, monkeypatch):
    original_ensure_future = web_backend.asyncio.ensure_future

    def discard_background_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(web_backend.asyncio, "ensure_future", discard_background_task)
    client = TestClient(app)

    response = client.post(
        "/api/v1/models/import",
        files={
            "file": (
                "whs-models.yaml",
                """
devices:
  imported_device:
    name: tester-import
    description: Imported device
    type: vm
    vm_image:
      id: debian_arm
      name: debian-13-nocloud-arm64.qcow2
      type: qcow2
""",
                "application/x-yaml",
            )
        },
    )

    assert response.status_code == 200
    monkeypatch.setattr(web_backend.asyncio, "ensure_future", original_ensure_future)

    loop.run_until_complete(web_backend.regenerate_layout(SimpleNamespace(app=app)))
    machine_keys = app.state.layout.injector.filter(MachineModel, ["host"])
    imported_machine_key = next(
        (
            key
            for key in machine_keys
            if key.constraints.get("host") in {"tester-import", "tester-import.whs.local"}
        ),
        None,
    )

    assert imported_machine_key is not None
    imported_machine = loop.run_until_complete(
        app.state.layout.ainjector.get_instance_async(
            imported_machine_key
        )
    )

    assert imported_machine.name == "tester-import"


def test_get_current_topology_returns_setting(app, model_store):
    client = TestClient(app)

    response = client.get("/api/v1/current_topology")

    assert response.status_code == 200
    assert response.json() == {
        "current_topology": model_store.settings.current_topology
    }


def test_put_current_topology_updates_setting(app, model_store, monkeypatch):
    def discard_background_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(web_backend.asyncio, "ensure_future", discard_background_task)
    client = TestClient(app)

    response = client.put(
        "/api/v1/current_topology",
        json={"current_topology": "Small Hospital"},
    )

    assert response.status_code == 200
    assert response.json() == {"message": "Success"}
    assert model_store.settings.current_topology == "Small Hospital"

    get = client.get("/api/v1/current_topology")
    assert get.status_code == 200
    assert get.json() == {"current_topology": "Small Hospital"}


def test_put_current_topology_rejects_missing_field(app, monkeypatch):
    def discard_background_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(web_backend.asyncio, "ensure_future", discard_background_task)
    client = TestClient(app)

    response = client.put("/api/v1/current_topology", json={})

    assert response.status_code == 422


@pytest.fixture
def device_client(app, monkeypatch):
    '''A TestClient whose device mutations do not rebuild the layout in the background.'''
    def discard_background_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(web_backend.asyncio, "ensure_future", discard_background_task)
    return TestClient(app)


def _static_device(name, address, mac):
    return Device(
        name=name,
        type="bareMetal",
        nics=[NIC(interface_name="eth0", dhcp=False, ipv4_address=address, mac_address=mac)],
    )


def _body(name, address, mac, description=""):
    '''Request body as the frontend sends it: no ``id``.'''
    return {
        "name": name,
        "type": "bareMetal",
        "description": description,
        "nics": [{
            "interface_name": "eth0",
            "dhcp": False,
            "ipv4_address": address,
            "mac_address": mac,
        }],
    }


def _devices_named(model_store, name):
    return [d for d in model_store.devices.values() if d.name == name]


def test_update_device_without_id_updates_in_place(device_client, model_store):
    device = _static_device("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6")
    model_store.store_synchronize(device)
    count = len(model_store.devices)

    # The NIC is unchanged, so this also checks the device does not conflict with itself.
    response = device_client.put(
        f"/api/v1/devices/{device.id}",
        json=_body("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6", description="edited"),
    )

    assert response.status_code == 200, response.text
    assert len(model_store.devices) == count
    assert [d.id for d in _devices_named(model_store, "apiprobe")] == [device.id]
    assert model_store.devices[device.id].description == "edited"


def test_update_device_body_id_is_ignored(device_client, model_store):
    device = _static_device("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6")
    model_store.store_synchronize(device)

    body = _body("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6", description="edited")
    body["id"] = "not-the-url-id"
    response = device_client.put(f"/api/v1/devices/{device.id}", json=body)

    assert response.status_code == 200, response.text
    assert "not-the-url-id" not in model_store.devices
    assert model_store.devices[device.id].description == "edited"


def test_update_unknown_device_is_404(device_client, model_store):
    count = len(model_store.devices)

    response = device_client.put(
        "/api/v1/devices/does-not-exist",
        json=_body("ghost", "10.20.100.231", "02:00:0a:14:64:e7"),
    )

    assert response.status_code == 404
    assert len(model_store.devices) == count


@pytest.mark.parametrize("address, mac, conflict", [
    ("10.20.100.230", "02:00:0a:14:64:e7", "IPv4 address 10.20.100.230"),
    ("10.20.100.231", "02:00:0A:14:64:E6", "MAC address 02:00:0a:14:64:e6"),  # case-insensitive
])
def test_create_device_conflict_is_409(device_client, model_store, address, mac, conflict):
    model_store.store_synchronize(_static_device("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6"))
    count = len(model_store.devices)

    response = device_client.post("/api/v1/devices", json=_body("apiprobe2", address, mac))

    assert response.status_code == 409
    assert conflict in response.json()["detail"]
    assert len(model_store.devices) == count
    assert _devices_named(model_store, "apiprobe2") == []


@pytest.mark.parametrize("address, mac, conflict", [
    ("10.20.100.230", "02:00:0a:14:64:e7", "IPv4 address 10.20.100.230"),
    ("10.20.100.231", "02:00:0a:14:64:e6", "MAC address 02:00:0a:14:64:e6"),
])
def test_update_device_conflict_is_409(device_client, model_store, address, mac, conflict):
    model_store.store_synchronize(_static_device("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6"))
    other = _static_device("apiprobe2", "10.20.100.231", "02:00:0a:14:64:e7")
    model_store.store_synchronize(other)

    response = device_client.put(f"/api/v1/devices/{other.id}", json=_body("apiprobe2", address, mac))

    assert response.status_code == 409
    assert conflict in response.json()["detail"]
    stored = model_store.devices[other.id]
    assert str(stored.nics[0].ipv4_address) == "10.20.100.231"
    assert stored.nics[0].mac_address == "02:00:0a:14:64:e7"

def test_import_with_conflicting_address_is_rejected_cleanly(device_client, model_store):
    existing = _static_device("apiprobe", "10.20.100.230", "02:00:0a:14:64:e6")
    model_store.store_synchronize(existing)
    model_store.save()
    count = len(model_store.devices)
    topology = model_store.settings.current_topology
    other_topology = "Flat /24" if topology == "Small Hospital" else "Small Hospital"

    exported = yaml.safe_dump({
        "settings": {"current_topology": other_topology},
        "devices": {
            "importedprobe": {
                "name": "importedprobe",
                "type": "bareMetal",
                "nics": [{
                    "interface_name": "eth0",
                    "dhcp": False,
                    "ipv4_address": "10.20.100.230",
                    "mac_address": "02:00:0a:14:64:e7",
                }],
            },
        },
    })
    response = device_client.post(
        "/api/v1/models/import",
        files={"file": ("import.yml", exported, "application/x-yaml")},
    )

    assert response.status_code == 400
    assert "IPv4 address 10.20.100.230" in response.json()["detail"]
    # Nothing from the rejected import was applied.
    assert len(model_store.devices) == count
    assert "importedprobe" not in model_store.devices
    assert model_store.settings.current_topology == topology

    # The store is still usable afterwards.
    response = device_client.post(
        "/api/v1/devices", json=_body("apiprobe2", "10.20.100.231", "02:00:0a:14:64:e8"))
    assert response.status_code == 200, response.text
