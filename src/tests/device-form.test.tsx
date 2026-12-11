// @vitest-environment jsdom

import { zodResolver } from "@hookform/resolvers/zod";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { FC } from "react";
import { useForm } from "react-hook-form";
import { afterEach, describe, expect, it, vi } from "vitest";
import { columns } from "@/components/features/devices/columns";
import {
  DeviceCreateUpdateModal,
  DevicesContainer,
} from "@/components/features/devices/Devices";
import {
  type DeviceFormValues,
  deviceInputSchema,
  type NIC,
} from "@/components/features/devices/types";

const updateDevice = vi.hoisted(() => vi.fn());
const createDevice = vi.hoisted(() => vi.fn());

vi.mock("@/components/features/devices/hooks", () => ({
  useCreateDevice: () => ({ mutate: createDevice, isPending: false }),
  useDeleteDevice: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateDevice: () => ({ mutate: updateDevice, isPending: false }),
}));
vi.mock("entanglement-react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("entanglement-react")>()),
  useEntangledList: () => [],
}));
vi.mock("@tanstack/react-router", () => ({ useNavigate: () => vi.fn() }));
vi.mock("@/components/features/images/hooks", () => ({
  getImages: async () => [],
}));
vi.mock("@/components/features/topologies/hooks", () => ({
  getCurrentTopologyNetworks: async () => ({
    default_network: "hospital_floor",
    networks: ["hospital_floor", "servers"],
  }),
}));

// Radix needs these browser APIs, which jsdom lacks.
Element.prototype.hasPointerCapture = () => false;
Element.prototype.scrollIntoView = () => {};
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  updateDevice.mockReset();
  createDevice.mockReset();
});

const nic = (interface_name: string, extra: Partial<NIC> = {}): NIC => ({
  interface_name,
  description: "",
  dhcp: true,
  mac_address: null,
  ipv4_address: null,
  gateway: null,
  network: null,
  ...extra,
});

function renderForm(
  nics: NIC[],
  deviceType = "vm",
  extra: Partial<DeviceFormValues> = {},
) {
  const onSubmit = vi.fn();

  function Harness() {
    const form = useForm<DeviceFormValues>({
      resolver: zodResolver(deviceInputSchema),
      defaultValues: {
        enabled_for_deployment: true,
        name: "monitor-01",
        description: "",
        type: deviceType as DeviceFormValues["type"],
        architecture: "x86_64",
        cloud_init: false,
        cpus: 2,
        memory: 4096,
        disk: 20480,
        disk_controller: "virtio",
        display: true,
        nics: nics as DeviceFormValues["nics"],
        dns_servers: [],
        ...extra,
      },
    });
    return (
      <DeviceCreateUpdateModal
        form={form}
        open
        setOpen={() => {}}
        handleCreate={onSubmit}
      />
    );
  }

  render(
    <QueryClientProvider client={new QueryClient()}>
      <Harness />
    </QueryClientProvider>,
  );
  return onSubmit;
}

const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

const type = (label: string, value: string, index = 0) =>
  fireEvent.change(screen.getAllByLabelText(label)[index], {
    target: { value },
  });

const interfaceNames = () =>
  screen
    .queryAllByLabelText("Interface Name")
    .map((input) => (input as HTMLInputElement).value);

const submit = () => click("Create Device");

const remove = (index: number) =>
  fireEvent.click(screen.getAllByRole("button", { name: "Remove" })[index]);

// Radix Select is driven by the keyboard because jsdom has no pointer events.
async function chooseNetwork(option: string, index = 0) {
  const trigger = screen.getAllByRole("combobox", { name: "Network" })[index];
  fireEvent.keyDown(trigger, { key: "Enter" });
  const item = await screen.findByRole("option", { name: option });
  fireEvent.keyDown(item, { key: "Enter" });
}

async function expectRejected(onSubmit: ReturnType<typeof vi.fn>) {
  // The form logs validation errors; keep test output quiet.
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  submit();
  await waitFor(() => expect(log).toHaveBeenCalled());
  expect(onSubmit).not.toHaveBeenCalled();
}

async function submittedNics(onSubmit: ReturnType<typeof renderForm>) {
  submit();
  await waitFor(() => expect(onSubmit).toHaveBeenCalled());
  return (onSubmit.mock.calls[0][0] as DeviceFormValues).nics;
}

describe("device form gateway", () => {
  it("offers a gateway for a VM but not a container", () => {
    renderForm([nic("eth0")]);
    expect(screen.queryAllByLabelText("Default Gateway")).toHaveLength(1);
    cleanup();

    renderForm([nic("eth0")], "container");
    expect(screen.queryAllByLabelText("Default Gateway")).toHaveLength(0);
  });
});

describe("creating a device", () => {
  it("saves no gateway on a container whose NIC had one", async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DevicesContainer />
      </QueryClientProvider>,
    );

    click("Add Device");
    type("Name *", "web-01");
    fireEvent.click(screen.getByLabelText("DHCP"));
    type("IPv4 Address", "10.20.100.50");
    type("Default Gateway", "10.20.100.1");
    // Switching to a container hides the gateway field
    fireEvent.click(
      screen
        .getAllByRole("radio")
        .find(
          (radio) => radio.getAttribute("value") === "container",
        ) as Element,
    );
    type("Image *", "nginx:latest");
    click("Create Device");

    await waitFor(() => expect(createDevice).toHaveBeenCalled());
    const [saved] = createDevice.mock.calls[0];
    expect(saved.type).toBe("container");
    expect(saved.nics[0].ipv4_address).toBe("10.20.100.50");
    expect(saved.nics[0].gateway).toBeNull();
  });
});

describe("device form NICs", () => {
  it("adds a NIC using the first unused interface name", () => {
    renderForm([nic("eth0"), nic("eth1")]);

    remove(0);
    click("Add NIC");

    expect(interfaceNames()).toEqual(["eth1", "eth0"]);
  });

  it("preserves existing NICs and their networks when saved", async () => {
    const nics = [
      nic("eth0", { network: "servers" }),
      // A network from another topology must not be reset to the default.
      nic("eth1", { network: "radiology1" }),
    ];
    const onSubmit = renderForm(nics);

    expect(await submittedNics(onSubmit)).toEqual(nics);
  });

  it("submits a static address", async () => {
    const onSubmit = renderForm([nic("eth0")]);

    fireEvent.click(screen.getByLabelText("DHCP"));
    type("IPv4 Address", "10.20.100.50");
    type("Default Gateway", "10.20.100.1");

    expect(await submittedNics(onSubmit)).toEqual([
      nic("eth0", {
        dhcp: false,
        ipv4_address: "10.20.100.50",
        gateway: "10.20.100.1",
      }),
    ]);
  });

  it("submits cleared optional fields as null", async () => {
    const onSubmit = renderForm([
      nic("eth0", { mac_address: "02:00:00:00:00:01" }),
    ]);

    type("MAC Address", "");

    expect(await submittedNics(onSubmit)).toEqual([nic("eth0")]);
  });

  it("keeps the remaining NIC's values when the primary is removed", async () => {
    const second = nic("eth1", {
      network: "servers",
      mac_address: "02:00:00:00:00:02",
    });
    const onSubmit = renderForm([nic("eth0"), second]);

    remove(0);

    expect(await submittedNics(onSubmit)).toEqual([second]);
  });

  it("rejects a device with every NIC removed", async () => {
    const onSubmit = renderForm([nic("eth0")]);

    remove(0);

    expect(screen.getByText(/no network interfaces configured/i)).toBeTruthy();
    await expectRejected(onSubmit);
  });

  it("attaches a NIC to the selected network", async () => {
    const onSubmit = renderForm([nic("eth0"), nic("eth1")]);

    await chooseNetwork("servers", 1);

    expect(await submittedNics(onSubmit)).toEqual([
      nic("eth0"),
      nic("eth1", { network: "servers" }),
    ]);
  });

  it("returns a NIC to the topology default", async () => {
    const onSubmit = renderForm([nic("eth0", { network: "servers" })]);

    await chooseNetwork("Topology default (hospital_floor)");

    expect(await submittedNics(onSubmit)).toEqual([nic("eth0")]);
  });

  it.each([
    [
      "a static NIC without an address",
      [nic("eth0", { dhcp: false })],
      "Required for static addressing",
    ],
    [
      "an address on a DHCP NIC",
      [nic("eth0", { ipv4_address: "10.0.0.5" })],
      "Only used when DHCP is off",
    ],
    [
      "a gateway without an address",
      [nic("eth0", { dhcp: false, gateway: "10.0.0.1" })],
      "Requires a static address",
    ],
    [
      "duplicate interface names",
      [nic("eth0"), nic("eth0")],
      "Interface name must be unique",
    ],
    [
      "duplicate MAC addresses in different case",
      [
        nic("eth0", { mac_address: "02:00:00:00:00:AA" }),
        nic("eth1", { mac_address: "02:00:00:00:00:aa" }),
      ],
      "MAC address must be unique",
    ],
  ])("rejects %s", async (_, nics, message) => {
    const onSubmit = renderForm(nics);

    await expectRejected(onSubmit);

    expect(await screen.findByText(message)).toBeTruthy();
  });

  it.each([
    ["Interface Name", "Eth_0"],
    ["MAC Address", "00-11-22-33-44-55"],
    ["IPv4 Address", "10.0.0.999"],
    ["Default Gateway", "fe80::1"],
  ])("marks a malformed %s as invalid", async (label, value) => {
    const onSubmit = renderForm([
      nic("eth0", { dhcp: false, ipv4_address: "10.0.0.5" }),
    ]);

    type(label, value);
    await expectRejected(onSubmit);

    await waitFor(() =>
      expect(screen.getByLabelText(label).getAttribute("aria-invalid")).toBe(
        "true",
      ),
    );
  });
});

describe("editing a device", () => {
  it("loads its NICs into the form and saves the changes", async () => {
    const nics = [
      nic("eth0", {
        dhcp: false,
        ipv4_address: "10.20.100.50",
        mac_address: "02:00:00:00:00:01",
      }),
      nic("eth1", { network: "servers" }),
    ];
    const device = {
      id: "abc123",
      enabled_for_deployment: true,
      name: "monitor-01",
      description: "",
      type: "vm",
      architecture: "x86_64",
      cloud_init: false,
      cpus: 2,
      memory: 4096,
      disk: 20480,
      disk_controller: "virtio",
      display: true,
      vm_image_id: null,
      container_image_id: null,
      nics,
      dns_servers: [],
    };
    const column = columns.find((c) => c.id === "actions");
    const Actions = column?.cell as unknown as FC<{
      row: { original: typeof device };
    }>;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Actions row={{ original: device }} />
      </QueryClientProvider>,
    );

    click("Update");
    const dialog = await screen.findByRole("dialog");
    expect(interfaceNames()).toEqual(["eth0", "eth1"]);
    type("IPv4 Address", "10.20.100.51");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Update Device" }),
    );

    await waitFor(() => expect(updateDevice).toHaveBeenCalled());
    const [{ id, updateDevice: saved }] = updateDevice.mock.calls[0];
    expect(id).toBe("abc123");
    expect(saved.nics).toEqual([
      { ...nics[0], ipv4_address: "10.20.100.51" },
      nics[1],
    ]);
  });

  it("saves no gateway on an edited container", async () => {
    const device = {
      id: "ctr1",
      enabled_for_deployment: true,
      name: "web-01",
      description: "",
      type: "container",
      architecture: "x86_64",
      cloud_init: false,
      cpus: 2,
      memory: 4096,
      disk: 20480,
      disk_controller: "virtio",
      display: false,
      vm_image_id: null,
      container_image_id: "nginx:latest",
      nics: [
        nic("eth0", {
          dhcp: false,
          ipv4_address: "10.20.100.50",
          gateway: "10.20.100.254",
        }),
      ],
      dns_servers: [],
    };
    const column = columns.find((c) => c.id === "actions");
    const Actions = column?.cell as unknown as FC<{
      row: { original: typeof device };
    }>;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Actions row={{ original: device }} />
      </QueryClientProvider>,
    );

    click("Update");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Update Device" }),
    );

    await waitFor(() => expect(updateDevice).toHaveBeenCalled());
    const [{ updateDevice: saved }] = updateDevice.mock.calls[0];
    expect(saved.nics[0].ipv4_address).toBe("10.20.100.50");
    expect(saved.nics[0].gateway).toBeNull();
  });
});
