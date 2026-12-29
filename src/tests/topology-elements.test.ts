import { describe, expect, it } from "vitest";
import {
  buildCytoscapeElements,
  resolveNicNetwork,
} from "@/components/features/topologies/TopologyCanvasEngine";
import type { Device, EntangledRouter } from "@/models";

const topology = {
  default_network: "hospital_floor",
  networks: ["hospital_floor", "servers"],
};

const router = {
  name: "router.whs.local",
  network_links: {
    lan0: {
      net: "hospital_floor",
      mac: "02:00:00:00:00:01",
      address: "10.0.0.1",
    },
    lan1: { net: "servers", mac: "02:00:00:00:00:02", address: "10.0.1.1" },
  },
} as unknown as EntangledRouter;

const device = (extra: Record<string, unknown> = {}) =>
  ({
    id: "d1",
    name: "monitor-01",
    enabled_for_deployment: true,
    nics: [{ interface_name: "eth0", network: null, ipv4_address: undefined }],
    ...extra,
  }) as unknown as Device;

const edges = (els: ReturnType<typeof buildCytoscapeElements>) =>
  els.filter((e) => e.data.source && e.data.target);

describe("resolveNicNetwork", () => {
  it("uses the NIC's network when it is in the topology", () => {
    expect(resolveNicNetwork("servers", topology)).toBe("servers");
  });
  it("falls back to the default network for null or unknown networks", () => {
    expect(resolveNicNetwork(null, topology)).toBe("hospital_floor");
    expect(resolveNicNetwork("elsewhere", topology)).toBe("hospital_floor");
  });
  it("is undefined while the topology is unknown", () => {
    expect(resolveNicNetwork("servers", undefined)).toBeUndefined();
  });
});

describe("buildCytoscapeElements NIC edges", () => {
  it("draws one labelled edge per NIC from its network to the device", () => {
    const d = device({
      nics: [
        { interface_name: "eth0", network: null },
        {
          interface_name: "eth1",
          network: "servers",
          ipv4_address: "10.0.1.5",
        },
      ],
    });
    const nicEdges = edges(
      buildCytoscapeElements(null, router, [d], topology),
    ).filter((e) => e.data.target === "d1");
    expect(nicEdges.map((e) => [e.data.source, e.data.label])).toEqual([
      ["hospital_floor", "eth0: DHCP"],
      ["servers", "eth1: 10.0.1.5"],
    ]);
    expect(new Set(nicEdges.map((e) => e.data.id)).size).toBe(2);
  });

  it("no longer connects an enabled device to the router", () => {
    const toRouter = edges(
      buildCytoscapeElements(null, router, [device()], topology),
    ).filter((e) => e.data.source === router.name && e.data.target === "d1");
    expect(toRouter).toEqual([]);
  });

  it("attaches disabled devices to the Disabled Devices node only", () => {
    const d = device({ enabled_for_deployment: false });
    const deviceEdges = edges(
      buildCytoscapeElements(null, router, [d], topology),
    ).filter((e) => e.data.target === "d1");
    expect(deviceEdges.map((e) => e.data.source)).toEqual(["disabled"]);
  });

  it("only shows the Disabled Devices node while a device is disabled", () => {
    const has = (devs: ReturnType<typeof device>[]) =>
      buildCytoscapeElements(null, router, devs, topology).some(
        (e) => e.data.id === "disabled",
      );
    expect(has([device()])).toBe(false);
    expect(has([device({ enabled_for_deployment: false })])).toBe(true);
  });

  it("adds a node for a NIC network the router has no link to", () => {
    const wide = { ...topology, networks: [...topology.networks, "dmz"] };
    const d = device({ nics: [{ interface_name: "eth0", network: "dmz" }] });
    const els = buildCytoscapeElements(null, router, [d], wide);
    expect(
      els.some((e) => e.data.id === "dmz" && e.classes === "network"),
    ).toBe(true);
    expect(
      edges(els).some((e) => e.data.source === "dmz" && e.data.target === "d1"),
    ).toBe(true);
  });

  it("draws no NIC edges until the topology is known", () => {
    const els = buildCytoscapeElements(null, router, [device()], undefined);
    expect(edges(els).filter((e) => e.data.target === "d1")).toEqual([]);
  });
});
