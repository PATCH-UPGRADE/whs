from carthage import sh

__all__ = ['ContainerRoutesMixin']


class ContainerRoutesMixin:
    '''
    Machine mixin for ``PodmanContainer`` which enforces per-NIC gateways.

    Podman only accepts a gateway for a whole network, so default routes are
    rewritten from the host after Carthage starts the container.  A restart
    made directly through podman restores podman's routes.
    '''

    async def start_machine(self):
        await super().start_machine()
        if self.readonly:
            return
        links = list(self.network_links.values())
        # Nothing to do unless a NIC overrides or suppresses its network's gateway.
        if all(link.merged_v4_config.gateway in (None, link.net.v4_config.gateway) for link in links):
            return
        try:
            result = await self.podman(
                'container', 'inspect', '--format', '{{.State.Pid}}', self.full_name,
                _bg=True, _bg_exc=False, _log=False)
            pid = int(str(result).strip())
            if pid <= 0:
                raise RuntimeError(f'{self.full_name} is not running; cannot set its routes')
            commands = [['flush', 'default']]
            # Earlier NICs get lower (preferred) metrics.
            commands += [
                ['add', 'default', 'via', str(link.merged_v4_config.gateway),
                 'dev', link.interface, 'metric', str(100 + i)]
                for i, link in enumerate(links) if link.merged_v4_config.gateway]
            for command in commands:
                await sh.nsenter('--target', str(pid), '--net', 'ip', '-4', 'route', *command,
                                 _bg=True, _bg_exc=False)
        except Exception:
            # Do not leave a container running with routes it should not have.
            print(f'Unable to set default routes for {self.full_name}; stopping it')
            await self.stop_machine()
            raise
