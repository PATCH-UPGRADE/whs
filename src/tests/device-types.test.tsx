// @vitest-environment jsdom

import { describe, expect, it } from "vitest";
import {
  DeviceType,
  deviceInputSchema,
  nicSchema,
} from "@/components/features/devices/types";

const nic = (overrides = {}) => ({
  interface_name: "eth0",
  description: "",
  dhcp: true,
  ...overrides,
});

const device = (overrides = {}) => ({
  enabled_for_deployment: true,
  name: "monitor-01",
  description: "",
  type: DeviceType.vm,
  architecture: "x86_64",
  cloud_init: false,
  cpus: 2,
  memory: 4096,
  disk: 20480,
  disk_controller: "virtio",
  display: true,
  nics: [nic()],
  dns_servers: [],
  ...overrides,
});

const messages = (result: {
  success: boolean;
  error?: { issues: { message: string }[] };
}) => result.error?.issues.map((i) => i.message) ?? [];

describe("nicSchema addressing rules", () => {
  it.each([
    ["DHCP with no address", nic()],
    ["static with an address", nic({ dhcp: false, ipv4_address: "10.0.0.5" })],
    [
      "static with address and gateway",
      nic({ dhcp: false, ipv4_address: "10.0.0.5", gateway: "10.0.0.1" }),
    ],
  ])("accepts %s", (_, value) => {
    expect(nicSchema.safeParse(value).success).toBe(true);
  });

  it.each([
    [
      "DHCP with an address",
      nic({ ipv4_address: "10.0.0.5" }),
      "Only used when DHCP is off",
    ],
    [
      "DHCP with a gateway",
      nic({ gateway: "10.0.0.1" }),
      "Only used when DHCP is off",
    ],
    [
      "static without an address",
      nic({ dhcp: false }),
      "Required for static addressing",
    ],
    [
      "a gateway without an address",
      nic({ dhcp: false, gateway: "10.0.0.1" }),
      "Requires a static address",
    ],
  ])("rejects %s", (_, value, message) => {
    expect(messages(nicSchema.safeParse(value))).toContain(message);
  });
});

describe("deviceInputSchema cross-NIC rules", () => {
  it("accepts distinct interface names and MACs", () => {
    const nics = [
      nic({ mac_address: "02:00:00:00:00:01" }),
      nic({ interface_name: "eth1", mac_address: "02:00:00:00:00:02" }),
    ];
    expect(deviceInputSchema.safeParse(device({ nics })).success).toBe(true);
  });

  it("rejects duplicate interface names", () => {
    const nics = [nic(), nic()];
    expect(messages(deviceInputSchema.safeParse(device({ nics })))).toContain(
      "Interface name must be unique",
    );
  });

  it("rejects duplicate MACs regardless of case", () => {
    const nics = [
      nic({ mac_address: "02:00:00:00:00:AA" }),
      nic({ interface_name: "eth1", mac_address: "02:00:00:00:00:aa" }),
    ];
    expect(messages(deviceInputSchema.safeParse(device({ nics })))).toContain(
      "MAC address must be unique",
    );
  });

  it("allows several NICs without a MAC", () => {
    const nics = [nic(), nic({ interface_name: "eth1" })];
    expect(deviceInputSchema.safeParse(device({ nics })).success).toBe(true);
  });

  it("rejects a device with no NICs", () => {
    expect(deviceInputSchema.safeParse(device({ nics: [] })).success).toBe(
      false,
    );
  });
});

describe("deviceInputSchema container image rule", () => {
  it.each([
    undefined,
    null,
    "",
    "   ",
  ])("rejects a container with image %j", (container_image_id) => {
    const result = deviceInputSchema.safeParse(
      device({ type: DeviceType.container, container_image_id }),
    );
    expect(messages(result)).toContain("A container image is required.");
  });

  it("accepts a container with an image", () => {
    const result = deviceInputSchema.safeParse(
      device({
        type: DeviceType.container,
        container_image_id: "nginx:latest",
      }),
    );
    expect(result.success).toBe(true);
  });

  it("does not require an image for a VM", () => {
    expect(deviceInputSchema.safeParse(device()).success).toBe(true);
  });
});
