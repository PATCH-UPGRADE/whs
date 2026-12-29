import type { Core, ElementDefinition, EventObject } from "cytoscape";
import type { Device, EntangledRouter } from "@/models";

class TopologyCanvasEngine {
  cy: Core;

  constructor(cy: Core) {
    this.cy = cy;

    this.init();
  }

  init(): void {
    this.cy.on("tap", this.onHandleBackgroundTap);
    // this.cy.on("zoom", this.onHandleZoom);
    // this.cy.on("pan", this.onHandlePan);
  }

  dispose(): void {
    this.cy.off("tap", this.onHandleBackgroundTap);
    // this.cy.off("zoom", this.onHandleZoom);
    // this.cy.off("pan", this.onHandlePan);

    this.cy.destroy();
  }

  onHandleBackgroundTap = (e: EventObject): void => {
    if (e.target !== this.cy) {
      return;
    }
  };

  onHandleZoom = (_e: EventObject): void => {
    // cytoscape handles mouse wheel zoom logic
  };

  onHandlePan = (_e: EventObject): void => {
    // cytoscape handles hold-to-pan mouse logic
  };
}

/** Network info for the current topology (GET /current_topology/networks). */
interface TopologyNetworks {
  default_network: string | null;
  networks: string[];
}

/**
 * Resolve the network a NIC attaches to, mirroring the layout backend: the
 * NIC's own network if it is in the current topology, otherwise the
 * topology's default network. Returns undefined while the topology is unknown.
 */
const resolveNicNetwork = (
  nicNetwork: string | null | undefined,
  topology: TopologyNetworks | undefined,
): string | undefined => {
  if (!topology) {
    return undefined;
  }
  if (nicNetwork && topology.networks.includes(nicNetwork)) {
    return nicNetwork;
  }
  return topology.default_network ?? undefined;
};

const buildCytoscapeElements = (
  _engine: TopologyCanvasEngine | null,
  router: EntangledRouter | undefined,
  devices: Device[] | undefined,
  topology?: TopologyNetworks,
): ElementDefinition[] => {
  if (!router) {
    return [];
  }

  const networkLinks = Object.keys(router.network_links);
  if (networkLinks.length === 0) {
    return [];
  }

  const elements: ElementDefinition[] = [];
  const routerAddresses: string[] = [];
  const networkNodeIds = new Set<string>();

  networkLinks.forEach((linkKey) => {
    const link = router.network_links[linkKey];

    // tier 1 network link nodes
    networkNodeIds.add(link.net);
    elements.push({
      data: {
        id: link.net,
        label: link.net,
        type: "network",
      },
      classes: "network",
    });

    // network link edges
    elements.push({
      data: {
        id: `${link.net}-${link.mac}-${link.address}`,
        source: link.net,
        target: router.name,
        mac: link.mac,
        address: link.address,
        label: "",
      },
      classes: "to-router",
    });

    routerAddresses.push(link.address ?? "undefined");
  });

  // tier 2 router node
  elements.push({
    data: {
      id: router.name,
      label: `Router [${routerAddresses}]`,
      type: "router",
    },
    classes: "router",
  });

  if (devices && devices.length > 0) {
    devices.forEach((device, i) => {
      // tier 3 device nodes
      elements.push({
        data: {
          id: device.id,
          label: device.name,
          type: "device",
        },
        classes: `device ${device.enabled_for_deployment ? "" : "disabled"}`,
      });

      // device node edges
      if (!device.enabled_for_deployment) {
        elements.push({
          data: {
            id: `${device.id}-${i}`,
            source: "disabled",
            target: device.id,
            label: "",
          },
          classes: "to-device disabled",
        });
        return;
      }

      // one edge per NIC, from the NIC's network to the device
      (device.nics ?? []).forEach((nic, nicIndex) => {
        if (!nic) {
          return;
        }
        const network = resolveNicNetwork(nic.network, topology);
        if (!network) {
          return;
        }
        // A network the router has no link to still needs a node to attach to
        if (!networkNodeIds.has(network)) {
          networkNodeIds.add(network);
          elements.push({
            data: { id: network, label: network, type: "network" },
            classes: "network",
          });
        }
        const address = nic.ipv4_address || "DHCP";
        elements.push({
          data: {
            id: `${device.id}-nic-${nicIndex}`,
            source: network,
            target: device.id,
            label: `${nic.interface_name ?? `nic${nicIndex}`}: ${address}`,
          },
          classes: "to-device",
        });
      });
    });
  }

  // separate Disabled Devices node, only shown while a device is disabled
  if (devices?.some((device) => !device.enabled_for_deployment)) {
    elements.push({
      data: {
        id: "disabled",
        label: "Disabled Devices",
        type: "network",
      },
      classes: "message disabled",
      selectable: false,
    });
  }

  return elements;
};

export {
  buildCytoscapeElements,
  resolveNicNetwork,
  TopologyCanvasEngine,
  type TopologyNetworks,
};
