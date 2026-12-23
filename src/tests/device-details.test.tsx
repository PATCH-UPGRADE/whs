// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { DeviceDetails } from "@/components/features/devices/DeviceDetails";
import type { Device } from "@/components/features/devices/types";
import { CopyButton } from "@/components/ui/copy-button";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const fields = {
  cpus: 2,
  architecture: "x86_64",
  vm_image: { name: "a.qcow2" },
  container_image: { name: "nginx" },
  nics: [{ gateway: "10.0.0.1" }],
  dns_servers: [],
};

const rowNames = (type: Device["type"]) => {
  render(<DeviceDetails device={{ ...fields, type } as unknown as Device} />);
  return screen.getAllByRole("rowheader").map((row) => row.textContent);
};

test.each([
  [
    "vm",
    [
      "cpus",
      "architecture",
      "vm_image.name",
      "nics[0].gateway",
      "dns_servers",
      "type",
    ],
  ],
  [
    "container",
    ["architecture", "container_image.name", "dns_servers", "type"],
  ],
  ["bareMetal", ["nics[0].gateway", "dns_servers", "type"]],
] as const)("shows only the fields relevant to a %s", (type, expected) => {
  expect(rowNames(type)).toEqual(expected);
});

test("copies a value", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });

  render(<CopyButton value="pump-01" label="name" />);
  fireEvent.click(screen.getByRole("button", { name: "Copy name" }));

  expect(writeText).toHaveBeenCalledWith("pump-01");
  expect(await screen.findByText("Copied name")).toBeDefined();
});
