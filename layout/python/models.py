from __future__ import annotations # At least until python3.14
from functools import wraps
from ipaddress import IPv4Address
from typing import Any, Callable, Literal, Optional, ClassVar, TypeVar
from pydantic import  ConfigDict, Field, IPvAnyAddress, field_serializer, model_serializer, model_validator, BaseModel
from pathlib import Path
import yaml
from uuid import uuid4
from entanglement.pydantic import SynchronizableBaseModel, PydanticSyncStoreRegistry, class_store_property
from entanglement.javascript_schema import javascript_registry
from entanglement.memory import StoreInSyncStoreMixin, SyncStore, SyncOwner
from entanglement.interface import register_synchronizables
from carthage.entanglement import carthage_registry
''' Models representing objects that have been statically added to a
topology layout in the WHS. These are things that ultimately come from
the API users.
'''
ModelType = TypeVar('ModelType', bound='IdentifiedModel')

default_model_config = ConfigDict(
        str_strip_whitespace=True,
        extra='forbid',
        validate_assignment=True,
    )

class GlobalSettings(BaseModel):
    '''Settings that are not tied to any individual model object.

    Deliberately a plain :class:`~pydantic.BaseModel` rather than a
    :class:`StoredBaseModel`: these settings are not synchronized as their
    own entangled objects. Instead they are carried as a single field on
    :class:`ModelStore` and persisted to ``settings.yml``.
    '''
    model_config = default_model_config

    current_topology: str = Field(
        description='Name of the topology (as named in topology.yml) whose networks the layout defines.',
        default='Flat /24',
    )


class ModelStore(PydanticSyncStoreRegistry):
    model_config = default_model_config

    vm_images = class_store_property('VmImage')
    container_images = class_store_property('ContainerImage')
    devices = class_store_property('Device')
    pcaps = class_store_property('Pcap')
    model_dir: Path = Field(default=Path(__file__).with_name('models'))
    settings: GlobalSettings = Field(default_factory=GlobalSettings)

    def _load_model_file(self, path: Path, model_class: type[ModelType]) -> dict[str, ModelType]:
        if not path.exists():
            return {}

        with path.open('r', encoding='utf-8') as f:
            raw_data = yaml.safe_load(f)

        if raw_data is None:
            return {}
        if not isinstance(raw_data, dict):
            raise ValueError(f'Expected a mapping of id -> record in {path}')

        records: dict[str, ModelType] = {}
        for record_id, item in raw_data.items():
            if not isinstance(item, dict):
                raise ValueError(f'Expected record {record_id} in {path} to be a mapping')

            payload = {'id': record_id, **item}
            record = model_class.model_validate(payload)
            records[record_id] = record

        return records

    def _save_model_file(self, path: Path, records: dict[str, ModelType]) -> None:
        with path.open('w', encoding='utf-8') as f:
            yaml.safe_dump(
                {
                    record_id: {
                        key: value
                        for key, value in record.model_dump(mode='json', by_alias=True).items()
                        if key != 'id'
                    }
                    for record_id, record in records.items()
                },
                f,
                sort_keys=False,
                default_flow_style=False,
            )

    def find_vm_image(self, name: str, image_type: str) -> Optional[VmImage]:
        for vm_image in self.vm_images.values():
            if vm_image.name == name and vm_image.type == image_type:
                return vm_image
        return None

    def resolve_image(self, device_type: str, image: Any) -> VmImage | ContainerImage:
        if device_type == 'container':
            if not isinstance(image, str):
                raise ValueError(f'Container device image must be a name string, got {type(image).__name__}')
            for container_image in self.container_images.values():
                if container_image.name == image:
                    return container_image
            synthesized_image = ContainerImage(name=image)
            self.store_synchronize(synthesized_image)
            return synthesized_image

        if device_type != 'vm':
            raise ValueError(f'Unsupported device type {device_type!r}')

        if not isinstance(image, dict):
            raise ValueError(f'VM device image must be a mapping, got {type(image).__name__}')

        image_id = image.get('id')
        if image_id is not None:
            if image_id in self.vm_images:
                return self.vm_images[image_id]

        image_name = image.get('name')
        image_type = image.get('type')
        if image_name is not None and image_type is not None:
            vm_image = self.find_vm_image(name=image_name, image_type=image_type)
            if vm_image is not None:
                return vm_image
        elif image_id is None:
            raise ValueError('VM image import requires id or both name and type')

        payload = {
            key: image[key]
            for key in ('name', 'description', 'version', 'type')
            if key in image
        }
        synthesized_image = VmImage(id=image_id if image_id is not None else uuid4().hex, **payload)
        self.store_synchronize(synthesized_image)
        return synthesized_image

    def load(self) -> 'ModelStore':
        '''Loads models from yaml'''
        self.store_synchronize_multiple(self._load_model_file(self.model_dir / 'vm_images.yml', VmImage))
        self.store_synchronize_multiple(self._load_model_file(self.model_dir / 'container_images.yml', ContainerImage))
        self.store_synchronize_multiple(self._load_model_file(self.model_dir / 'devices.yml', Device))
        self.store_synchronize_multiple(self._load_model_file(self.model_dir / 'pcaps.yml', Pcap))
        self.settings = self._load_settings(self.model_dir / 'settings.yml')
        return self

    def _load_settings(self, path: Path) -> GlobalSettings:
        if not path.exists():
            return GlobalSettings()

        with path.open('r', encoding='utf-8') as f:
            raw_data = yaml.safe_load(f)

        if raw_data is None:
            return GlobalSettings()
        if not isinstance(raw_data, dict):
            raise ValueError(f'Expected a mapping of settings in {path}')

        return GlobalSettings.model_validate(raw_data)

    def save(self) -> 'ModelStore':
        '''Saves all models off to yaml'''
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.validate_references()

        self._save_model_file(self.model_dir / 'vm_images.yml', self.vm_images)
        self._save_model_file(self.model_dir / 'container_images.yml', self.container_images)
        self._save_model_file(self.model_dir / 'devices.yml', self.devices)
        self._save_model_file(self.model_dir / 'pcaps.yml', self.pcaps)
        self._save_settings(self.model_dir / 'settings.yml', self.settings)
        return self

    def _save_settings(self, path: Path, settings: GlobalSettings) -> None:
        with path.open('w', encoding='utf-8') as f:
            yaml.safe_dump(
                settings.model_dump(mode='json', by_alias=True),
                f,
                sort_keys=False,
                default_flow_style=False,
            )

    def export_yaml(self) -> str:
        self.validate_references()
        return yaml.safe_dump(
            self.model_dump(
                mode='json',
                context={'format': 'export', 'store': self},
                include={'vm_images', 'devices', 'pcaps', 'settings'},
            ),
            sort_keys=False,
            default_flow_style=False,
        )

    def apply_import_yaml(self, yaml_data: str) -> 'ModelStore':
        raw_data = yaml.safe_load(yaml_data)
        if raw_data is None:
            return self
        if not isinstance(raw_data, dict):
            raise ValueError('Expected exported model store YAML to be a mapping')

        settings = raw_data.get('settings')
        if settings is not None:
            if not isinstance(settings, dict):
                raise ValueError('Expected settings to be a mapping')
            self.settings = GlobalSettings.model_validate(settings)

        vm_images = raw_data.get('vm_images', {})
        if not isinstance(vm_images, dict):
            raise ValueError('Expected vm_images to be a mapping')
        for image_id, payload in vm_images.items():
            if not isinstance(payload, dict):
                raise ValueError(f'Expected vm_images[{image_id!r}] to be a mapping')
            record = VmImage.model_validate(
                {'id': image_id, **payload},
                context={'format': 'export', 'store': self},
            )
            self.store_synchronize(record)

        container_images = raw_data.get('container_images', {})
        if not isinstance(container_images, dict):
            raise ValueError('Expected container_images to be a mapping')
        for image_id, payload in container_images.items():
            if not isinstance(payload, dict):
                raise ValueError(f'Expected container_images[{image_id!r}] to be a mapping')
            self.store_synchronize(ContainerImage.model_validate(
                {'id': image_id, **payload},
                context={'format': 'export', 'store': self},
            ))

        devices = raw_data.get('devices', {})
        if not isinstance(devices, dict):
            raise ValueError('Expected devices to be a mapping')
        for device_id, payload in devices.items():
            if not isinstance(payload, dict):
                raise ValueError(f'Expected devices[{device_id!r}] to be a mapping')
            record = Device.model_validate(
                {'id': device_id, **payload},
                context={'format': 'export', 'store': self},
            )
            self.store_synchronize(record)

        pcaps = raw_data.get('pcaps', {})
        if not isinstance(pcaps, dict):
            raise ValueError('Expected pcaps to be a mapping')
        for pcap_id, payload in pcaps.items():
            if not isinstance(payload, dict):
                raise ValueError(f'Expected pcaps[{pcap_id!r}] to be a mapping')
            self.store_synchronize(Pcap.model_validate(
                {'id': pcap_id, **payload},
                context={'format': 'export', 'store': self},
            ))

        self.validate_references()
        return self

    def import_yaml(self, yaml_data: str) -> 'ModelStore':
        '''
        Import exported YAML into this store, all or nothing.

        The import is first applied to a scratch copy of the saved store, so a
        rejected import (bad data, duplicate MAC/IP, missing image) leaves this
        store untouched instead of half-merged.
        '''
        ModelStore(model_dir=self.model_dir).load().apply_import_yaml(yaml_data)
        return self.apply_import_yaml(yaml_data)

    def get_device_vm_image(self, device: Device) -> Optional[VmImage]:
        '''Helper to get the actual VM image for a specific device.'''
        if not device.vm_image_id:
            return None
        return self.vm_images.get(device.vm_image_id)

    def get_device_container_image(self, device: Device) -> Optional[ContainerImage]:
        '''Helper to get the actual container image for a specific device.'''
        if not device.container_image_id:
            return None
        return self.container_images.get(device.container_image_id)
    
    def get_device_images(self, device: Device) -> tuple[Optional[VmImage], Optional[ContainerImage]]:
        '''Helper to get actual images for a specific device.'''
        return self.get_device_vm_image(device), self.get_device_container_image(device)
    

    @staticmethod
    def _raise_on_nic_conflicts(devices) -> None:
        '''Raise ValueError if two NICs share a MAC address or a static IPv4 address.'''
        owners: dict[tuple[str, str], str] = {}
        problems = []
        for device in devices:
            for nic in device.nics:
                owner = f"{device.name} {nic.interface_name}"
                for kind, value in (('MAC address', nic.mac_address and nic.mac_address.lower()),
                                    ('IPv4 address', nic.ipv4_address and str(nic.ipv4_address))):
                    if not value:
                        continue
                    if (kind, value) in owners:
                        problems.append(f"{kind} {value} is used by both {owners[kind, value]} and {owner}")
                    else:
                        owners[kind, value] = owner
        if problems:
            raise ValueError('; '.join(problems))

    def check_device(self, candidate: 'Device') -> None:
        '''Raise ValueError if *candidate* would collide with another stored device.'''
        others = [d for d in self.devices.values() if d.id != candidate.id]
        self._raise_on_nic_conflicts([*others, candidate])

    def validate_references(self):
        '''
        Ensures any referenced VM images actually exist.
        Container image models are synthesized if provided on device creation.
        '''
        for device in self.devices.values():
            if device.vm_image_id and not self.get_device_vm_image(device):
                raise ValueError(f"Device {device.name} references a VM missing image: {device.vm_image_id}")
            if device.container_image_id and device.container_image_id not in self.container_images:
                image = self.resolve_image(device_type="container", image=device.container_image_id)
                device.container_image_id = image.id

        # avoid NIC IP or MAC collisions
        self._raise_on_nic_conflicts(self.devices.values())


register_synchronizables(ModelStore, SyncOwner)
javascript_registry(ModelStore, 'whs_models')

# The carthage entanglement registry carries carthage's own models
# (InjectorInfo, ProviderInfo, TaskInfo, ...) as well as the WHS-specific
# WhsEntangledNetwork produced by the WhsNetworkModel instrumentation.
# Register it for javascript schema output so the frontend can construct
# objects of those types.
javascript_registry(carthage_registry, 'carthage_entanglement')

    
__all__ = [
    'IdentifiedModel',
    'VmImage',
    'ContainerImage',
    'Device',
    'DeviceWithImage',
    'NIC',
    'Pcap',
    'GlobalSettings',
    'ModelStore',
]

class StoredBaseModel(StoreInSyncStoreMixin, SynchronizableBaseModel):
    sync_primary_keys: ClassVar[tuple] = tuple()
    sync_registry = ModelStore



def export_serializer(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    @wraps(fn)
    def wrapped(self, handler, info):
        data = handler(self)
        context = getattr(info, 'context', None) or {}
        store = context.get('store')
        if context.get('format') != 'export' or store is None:
            return data
        return fn(self, data, store)

    return wrapped


def export_validator(fn: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(fn)
    def wrapped(cls, obj, info):
        context = getattr(info, 'context', None) or {}
        store = context.get('store')
        if context.get('format') != 'export' or store is None:
            return obj
        return fn(cls, obj, store)

    return wrapped

class IdentifiedModel(StoredBaseModel):
    id: str
    sync_primary_keys: ClassVar[tuple] = ('id',)


class VmImage(IdentifiedModel):
    model_config = default_model_config
    id: str = Field(default_factory=lambda: uuid4().hex)

    name: str = Field(description='Name of the image', min_length=1, max_length=64)
    description: str = Field(description='Description or tags', default='')
    version: str = Field(description='Version name or number or both', default='', max_length=24)
    type: Literal['qcow2', 'raw'] = Field(description='Type of image being used, qcow2 or raw', default='raw')
    pending: bool = Field(default=True, description='Has the image been uploaded yet')

    @model_serializer(mode='wrap')
    @export_serializer
    def serialize_for_export(self, data, store):
        del store
        data.pop('id', None)
        return data

    def check_pending(self, directory: Path, model_store: 'ModelStore') -> bool:
        is_pending = not (Path(directory) / self.name).exists()
        if self.pending != is_pending:
            self.pending = is_pending
            model_store.save()
        return self.pending

    @model_validator(mode='before')
    @classmethod
    @export_validator
    def import_from_yaml(cls, obj, store):
        if not isinstance(obj, dict):
            return obj

        data = dict(obj)
        image_id = data.get('id')
        image_name = data.get('name')
        image_type = data.get('type')

        existing = None
        if image_id is not None:
            existing = store.vm_images.get(image_id)
        if existing is None and image_name is not None and image_type is not None:
            existing = store.find_vm_image(name=image_name, image_type=image_type)

        if existing is not None:
            data['id'] = existing.id
            data['pending'] = existing.pending
        else:
            data['pending'] = True
        return data

class ContainerImage(IdentifiedModel):
    model_config = default_model_config
    id: str = Field(default_factory=lambda: uuid4().hex)

    name: str = Field(description='Name of the image. This should take the shape of an image:tag or image URI.', min_length=1, max_length=64)
    description: str = Field(description='Description or tags', default='')
    version: str = Field(description='Version name or number or both', default='', max_length=24)


class NIC(BaseModel):
    model_config = default_model_config

    interface_name: str = Field(pattern=r'^[a-z][a-z0-9]{0,14}$')
    description: str = Field(description='Description or tags', default='')
    mac_address: Optional[str] = Field(default=None, pattern=r'^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$')
    dhcp: bool = Field(description='Leave True to use DHCP. If a static is desired, set this to False and set ipv4_address, gateway, and device.dns_servers.', default=True)
    ipv4_address: Optional[IPv4Address] = Field(description='Static IP address', default=None)
    gateway: Optional[IPv4Address] = Field(description='Default gateway', default=None)

    network: Optional[str] = Field(
        default=None,
        description=(
            'Name of the network segment this NIC attaches to, as listed under '
            '"networks" for the current topology in topology.yml. '
            "If unset, the topology's default network is used."
        ),
    )

    @model_validator(mode='after')
    def check_addressing(self):
        if self.dhcp:
            if self.ipv4_address is not None or self.gateway is not None:
                raise ValueError(
                    'ipv4_address and gateway are only used when dhcp is False; '
                    'clear them or set dhcp to False')
        else:
            if self.ipv4_address is None:
                raise ValueError('ipv4_address is required when dhcp is False')

        if self.gateway is not None and self.ipv4_address is None:
            raise ValueError('gateway requires ipv4_address')

        return self
    
    @field_serializer('ipv4_address', 'gateway')
    def serialize_ip(self, value):
        return None if value is None else str(value)

def _default_nic():
    return [NIC(interface_name='eth0', description='Default eth0 NIC')]

class Device(IdentifiedModel):
    model_config = default_model_config
    id: str = Field(default_factory=lambda: uuid4().hex)

    enabled_for_deployment: bool = Field(description='Whether this device will be deployed', default=True)

    name: str = Field(description='Name of the device', min_length=3, max_length=20)
    description: str = Field(description='Description or tags', default='')
    type: Literal['vm', 'container', 'bareMetal'] = Field(description='Type of device: vm, container, or bare metal', default='vm')
    cloud_init: bool = Field(description='Use cloud init', default=True)

    architecture: Literal['x86_64', 'aarch64', 'native'] = Field(description='Architecture of the device, x86_64 or aarch64. Native may also be selected for a container.', default='x86_64')
    cpus: int = Field(description='Number of CPUs assigned', default=2)
    memory: int = Field(description='System memory (in MB) assigned', default=4096)
    disk: int = Field(description='Disk size (in MB)', default=20*1024)
    disk_controller: Literal['virtio', 'sata'] = Field(description='Controller used for disk', default='virtio')
    display: bool = Field(description='Display needed', default=False)

    vm_image_id: Optional[str] = Field(description='The id of an existing VM image', default=None)
    container_image_id: Optional[str] = Field(description='The id of an existing container image. Alternatively, specifying an image:tag or image URI will create the image for you.', default=None)

    nics: list[NIC] = Field(default_factory=_default_nic, description='Network interface card. Defaults to one DHCP NIC (eth0) on the default network when omitted.')
    dns_servers: list[IPvAnyAddress] = Field(default_factory=list)

    @model_serializer(mode='wrap')
    @export_serializer
    def serialize_for_export(self, data, store):
        data.pop('id', None)
        vm_image, container_image = store.get_device_images(self)
        if vm_image:
            data.pop('vm_image_id', None)
            data['vm_image'] = {
                'id': vm_image.id,
                'name': vm_image.name,
                'type': vm_image.type
            }
        if container_image:
            data.pop('container_image_id', None)
            data['container_image'] = container_image.name
        return data

    @model_validator(mode='before')
    @classmethod
    @export_validator
    def import_from_yaml(cls, obj, store):
        if not isinstance(obj, dict):
            return obj

        data = dict(obj)
        if 'vm_image' in data:
            data['vm_image_id'] = store.resolve_image(device_type='vm', image=data['vm_image']).id
            del data['vm_image']
        if 'container_image' in data:
            data['container_image_id'] = store.resolve_image(device_type='container', image=data['container_image']).id
            del data['container_image']
        return data

    @model_validator(mode='after')
    def enforce_unique_nic_fields(self):
        names = [nic.interface_name for nic in self.nics]
        mac_addresses = [nic.mac_address.lower() for nic in self.nics if nic.mac_address]

        name_dupes = sorted({n for n in names if names.count(n) > 1})
        mac_dupes = sorted({m for m in mac_addresses if mac_addresses.count(m) > 1})

        if name_dupes:
            raise ValueError(f"Device '{self.name}' has duplicate NIC interface names: {name_dupes}")
        if mac_dupes:
            raise ValueError(f"Device '{self.name}' has duplicate NIC mac addresses: {mac_dupes}")

        return self

    @field_serializer('dns_servers')
    def serialize_dns_servers(self, value):
        return [str(v) for v in value]

# Frontend will basically always want the device with image so this is the intermediate class to faciliate that
class DeviceWithImage(Device):
    model_config = default_model_config

    vm_image: Optional[VmImage] = None
    container_image: Optional[ContainerImage] = None

    @classmethod
    def from_store(cls, device: Device, store: 'ModelStore') -> 'DeviceWithImage':
        vm_image, container_image = store.get_device_images(device)
        return cls(
            **device.model_dump(),
            vm_image=vm_image,
            container_image=container_image,
        )

class Pcap(IdentifiedModel):
    model_config = default_model_config
    id: str = Field(default_factory=lambda: uuid4().hex)

    name: str = Field(description='Name of the pcap', min_length=3, max_length=20)
    description: str = Field(description='Description or tags', default='')


    @model_serializer(mode='wrap')
    @export_serializer
    def serialize_for_export(self, data, store):
        del store
        data.pop('id', None)
        return data


# For testing purposes
if __name__ == '__main__':
    test_image = VmImage(
        name = 'sdr_img',
        description = 'Siemens Digital Radiography',
        version = "v13.37",
        type = 'qcow2',
    )
    test_device = Device(
        name = 'tester01',
        description = 'Test device information',
        cpus = 4,
        vm_image_id = test_image.id,
    )
    test_pcap = Pcap(
        name='test_pcap',
        description = 'Test pcap'
    )
    test_store = ModelStore(
        vm_images = {test_image.id: test_image},
        devices = {test_device.id: test_device},
    )
    test_store.save()
    loaded_store = ModelStore().load()
    print(loaded_store.model_dump())
