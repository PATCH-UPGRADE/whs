import os
from carthage import *
import carthage.libvirt
from carthage.modeling import *
from carthage.podman import *
from carthage.oci import *
from carthage.network import V4Config, persistent_random_mac
from carthage.systemd import SystemdNetworkModelMixin
from carthage.modeling import NetworkConfigModel, injector_access
from carthage.dependency_injection import inject, InjectionKey
from carthage_base import *
from .models import ModelStore, VmImage
from .topology import build_routers, current_topology, load_topologies, load_topology

from pathlib import Path
from typing import Optional


root_path = Path(__file__).parent.parent
assignments_path = root_path/"assignments.yml"

class AlreadyRunningMachine(Machine):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.running = True

def build_net_config(device, networks):
    '''
    Build a NetworkConfigModel with one link per NIC of *device*.

    *networks* is the current topology's ``networks`` mapping.  A NIC whose
    ``network`` is unset is attached to ``default_network``.  A NIC whose
    ``network`` names a segment missing from the current topology gets no
    link and ``build_layout`` will exclude that device
    '''
    fqdn = device.name if '.' in device.name else f'{device.name}.whs.local'

    class net_config(NetworkConfigModel):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            for i, nic in enumerate(device.nics):
                if nic.network and nic.network not in networks:
                    continue  # device is excluded from deployment
                static = not nic.dhcp and nic.ipv4_address
                if device.type == 'container':
                    # Podman takes a gateway per network, never per container.
                    gateway = None
                else:
                    # None inherits the segment's gateway; False = no default route
                    gateway = str(nic.gateway) if nic.gateway else (None if i == 0 else False)
                self.add(
                    nic.interface_name,
                    net=InjectionKey(nic.network or 'default_network'),
                    mac=nic.mac_address or persistent_random_mac,
                    dns_name=fqdn if i == 0 else '',
                    v4_config=V4Config(
                        dhcp=not static,
                        address=str(nic.ipv4_address) if static else None,
                        gateway=gateway,
                        dns_servers=tuple(str(s) for s in device.dns_servers) or None,
                    ),
                )

    return net_config

@inject(model_store=ModelStore, ainjector=AsyncInjector)
async def build_layout(model_store, ainjector, *, load_model_store=True) -> CarthageLayout:
    injector = ainjector.injector
    config = injector(ConfigLayout)
    if load_model_store:
        # Loading re-reads the persisted models, including settings.yml, so
        # ``settings.current_topology`` reflects what the user saved.
        model_store.load()
    # Point the layout at the topology the user has selected.  When
    # ``load_model_store`` is False the store is used as-is (e.g. a test that
    # mutated ``settings`` in memory without persisting it).
    ainjector.replace_provider(current_topology, model_store.settings.current_topology)
    plugin = injector.get_instance(InjectionKey(CarthagePlugin, name='whs'))
    topology = next(t for t in load_topologies(plugin) if t['name'] == model_store.settings.current_topology)
    served_network_keys = tuple(InjectionKey(name) for name in topology['networks'])
    model_store.validate_references()

    def deployable(d):
        if not d.enabled_for_deployment:
            return False
        if not d.nics:
            print(f"Device '{d.name}' has no NICs and will not be deployed")
            return False
        for nic in d.nics:
            if nic.network and nic.network not in topology['networks']:
                print(f"Device '{d.name}' NIC '{nic.interface_name}' references network "
                      f"'{nic.network}', which is not in the current topology; it will not be deployed")
                return False
        if d.type == 'container':
            for nic in d.nics:
                if nic.gateway:
                    print(f"Device '{d.name}' NIC '{nic.interface_name}' sets a gateway, which is "
                          "ignored for containers; the network's gateway is used")
        return True

    devices = model_store.devices.values()
    include_device_names = [d.name for d in devices if deployable(d)]
    exclude_device_names = [d.name for d in devices if d.name not in include_device_names]
    
    os.environ['CARTHAGE_DEPLOY_INCLUDE'] = ' '.join(include_device_names)
    os.environ['CARTHAGE_DEPLOY_EXCLUDE'] = ' '.join(exclude_device_names)

    class layout(CarthageLayout):
        layout_name = 'whs'
        domain = 'whs.local'
        # Importing the image class into the modeling namespace registers the
        # WhsRouter image (PodmanImage.__init_subclass__ marks its
        # oci_image_tag key for propagation), so the image is built and
        # available to the routers that reference it via
        # injector_access(WhsRouter).  A module-level import alone does not
        # register it: the name must be assigned in the class body.
        from .images import WhsRouter
        add_provider(podman_container_host, LocalPodmanContainerHost)
        add_provider(persistent_seed_path, assignments_path)

        #: Define a WhsNetworkModel for each network of the current topology.
        injector(load_topology, locals())

        class dhcp_server(DhcpRole, SystemdNetworkModelMixin, MachineModel):
            '''
            Single source of truth DHCP server that all routers in the selected network topology relay towards
            Not published as an entangled router 
            '''
            name = 'dhcp.whs.local'
            add_provider(machine_implementation_key, dependency_quote(PodmanContainer))
            add_provider(oci_container_image, injector_access(WhsRouter))
            served_networks = served_network_keys

            dnsmasq_replace_resolv_conf = False
            podman_options = [
                '--cap-add=NET_ADMIN',
                '--cap-add=NET_RAW',
                '--network=podman',
            ]

            class dhcp_customization(DhcpRole.dhcp_customization):
                @setup_task('Expose dnsmasq on the lab interface', before=DhcpRole.dhcp_customization.restart_dnsmasq)
                async def expose_dnsmasq_on_lan(self):
                    async with self.filesystem_access() as fs:
                        conf = Path(fs) / 'etc/dnsmasq.d/whs-listen.conf'
                        conf.parent.mkdir(parents=True, exist_ok=True)
                        conf.write_text('interface=lan0\n')

            class net_config(NetworkConfigModel):
                add(
                    'lan0',
                    mac=persistent_random_mac,
                    net=injector_access('default_network'),
                    v4_config=V4Config(
                        address='10.20.100.250',
                        dhcp=False,
                        dns_servers=(),
                    ),
                )

        #: Register a RouterModel for each router of the current topology.
        injector(build_routers, locals())

        add_provider(MachineDependency('dhcp.whs.local'))
        for router_name in topology.get('routers', {}):
            add_provider(MachineDependency(router_name))

        def build_container(device):
            device_name = device.name
            device_image = model_store.get_device_container_image(device)
            # Fallback DNS server is the layout-wide DHCP server (10.20.100.250)
            device_dns_servers = device.dns_servers or ('10.20.100.250',)
            device_dns_options = [f'--dns={server}' for server in device_dns_servers]

            if device_image is None:
                @inject()
                def container_image():
                    raise AttributeError(f"Device '{device_name}' has no container image set.")
            else:
                container_image = device_image.name

            @dynamic_name(device.name)
            class whs_container(MachineModel):
                device_model = device
                add_provider(machine_implementation_key, dependency_quote(PodmanContainer))
                add_provider(oci_container_image, container_image)
                name = device_name
                podman_options = [
                    *device_dns_options,
                    '--dns-search=whs.local',
                ]
                net_config = build_net_config(device, topology['networks'])   # NEW

            return whs_container

        def build_bare_metal(device):
            @dynamic_name(device.name)
            class whs_bare_metal(MachineModel):
                device_model = device
                name = device.name
                add_provider(machine_implementation_key, dependency_quote(BareMetalMachine))
                machine_mixins = (AlreadyRunningMachine,)
                net_config = build_net_config(device, topology['networks'])   # NEW

            return whs_bare_metal

        def build_vm(device):
            device_image = model_store.get_device_vm_image(device)
            image_dir = Path(config.vm_image_dir) / "images"
            if isinstance(device_image, VmImage) and not device_image.check_pending(image_dir, model_store):
                vm_image = dependency_quote(image_dir / device_image.name)
            else:
                missing_name = device_image.name if device_image else f'{device.name} image'

                @inject()
                def vm_image():
                    raise FileNotFoundError(f'VM image not present: {missing_name}')

            @dynamic_name(device.name) # TODO: Should we do something to prevent duplicate machine names?
            class whs_vm(MachineModel):
                device_model = device
                name = device.name
                architecture = device.architecture
                cloud_init = device.cloud_init
                cpus = device.cpus
                memory_mb = device.memory
                disk_config = [{'size': device.disk}]

                console_needed = 'vnc' if device.display==True else False
                add_provider(machine_implementation_key, dependency_quote(carthage.libvirt.Vm))
                add_provider(carthage.libvirt.vm_image_key, vm_image)
                net_config = build_net_config(device, topology['networks'])   # NEW

            return whs_vm

        for id, device in model_store.devices.items():
            if device.type == 'vm':
                new_vm = build_vm(device)
            elif device.type == 'container':
                new_container = build_container(device)
            elif device.type == 'bareMetal':
                new_bare_metal = build_bare_metal(device)

    layout_inst = await ainjector(layout)
    await layout_inst.generate()
    return layout_inst
