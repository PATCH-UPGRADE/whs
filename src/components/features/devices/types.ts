import { z } from "zod";

export const DeviceArchitectureType = {
  x86_64: "x86_64",
  aarch64: "aarch64",
  native: "native",
} as const;

export const DeviceType = {
  vm: "vm",
  container: "container",
  bareMetal: "bareMetal",
} as const;

export const DiskControllerType = {
  virtio: "virtio",
  sata: "sata",
} as const;

export const DEVICE_TYPE_TO_DISPLAY_TEXT = {
  [DeviceType.vm]: "Virtual Machine",
  [DeviceType.container]: "Container",
  [DeviceType.bareMetal]: "Bare Metal",
};

export const DEVICE_ARCHITECTURE_TYPE_TO_DISPLAY_TEXT = {
  [DeviceArchitectureType.x86_64]: "x86_64",
  [DeviceArchitectureType.aarch64]: "aarch64",
  [DeviceArchitectureType.native]: "Native",
};

export const nicSchema = z
  .object({
    name: z.string().min(3).max(20),
    description: z.string(),
    interface_name: z.string().regex(/^[a-z][a-z0-9]{0,14}$/),
    dhcp: z.boolean(),
    mac_address: z
      .string()
      .regex(/^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$/)
      .nullish(),
    ipv4_address: z.ipv4().nullish(),
    gateway: z.ipv4().nullish(),
    network: z.string().nullish(),
  })
  .superRefine((n, ctx) => {
    if (n.dhcp) {
      for (const field of ["ipv4_address", "gateway"] as const)
        if (n[field])
          ctx.addIssue({
            code: "custom",
            path: [field],
            message: "Only used when DHCP is off",
          });
    } else if (!n.ipv4_address) {
      ctx.addIssue({
        code: "custom",
        path: ["ipv4_address"],
        message: "Required for static addressing",
      });
    }
    if (n.gateway && !n.ipv4_address)
      ctx.addIssue({
        code: "custom",
        path: ["gateway"],
        message: "Requires a static address",
      });
  });

export const deviceInputSchema = z
  .object({
    enabled_for_deployment: z.boolean(),
    name: z.string().min(3),
    description: z.string(),
    type: z.enum(DeviceType),
    architecture: z.enum(DeviceArchitectureType),
    cloud_init: z.boolean(),
    cpus: z.number(),
    memory: z.number(),
    disk: z.number(),
    disk_controller: z.enum(DiskControllerType),
    display: z.boolean(),
    vm_image_id: z.string().nullish(),
    container_image_id: z.string().nullish(),
    nics: z.array(nicSchema).nonempty(),
    dns_servers: z.array(z.string()),
  })
  .superRefine((device, ctx) => {
    const seenNames = new Set<string>();
    const seenMacs = new Set<string>();
    device.nics.forEach((nic, i) => {
      if (seenNames.has(nic.interface_name))
        ctx.addIssue({
          code: "custom",
          path: ["nics", i, "interface_name"],
          message: "Interface name must be unique",
        });
      seenNames.add(nic.interface_name);
      const mac = nic.mac_address?.toLowerCase();
      if (mac) {
        if (seenMacs.has(mac))
          ctx.addIssue({
            code: "custom",
            path: ["nics", i, "mac_address"],
            message: "MAC address must be unique",
          });
        seenMacs.add(mac);
      }
    });
    if (
      device.type === DeviceType.container &&
      !device.container_image_id?.trim()
    ) {
      ctx.addIssue({
        code: "custom",
        path: ["container_image_id"],
        message: "A container image is required.",
      });
    }
  });

export const deviceOutputSchema = z.object({
  id: z.string(),
  enabled_for_deployment: z.boolean(),
  name: z.string().min(3),
  description: z.string(),
  type: z.enum(DeviceType),
  architecture: z.enum(DeviceArchitectureType),
  cloud_init: z.boolean(),
  cpus: z.number(),
  memory: z.number(),
  disk: z.number(),
  disk_controller: z.enum(DiskControllerType),
  display: z.boolean(),
  vm_image_id: z.string().nullish(),
  vm_image: z.object(Image).nullish(),
  container_image_id: z.string().nullish(),
  container_image: z.object(Image).nullish(),
  nics: z.array(nicSchema).nonempty(),
  dns_servers: z.array(z.string()),
});

export const devicesSchema = z.array(deviceInputSchema);
export const createDeviceSchema = z.object({});
export const updateDeviceSettingsSchema = z.object({});
export const typologyResponseSchema = z.object({});

export type NIC = z.infer<typeof nicSchema>;
export type DeviceFormValues = z.infer<typeof deviceInputSchema>;
export type Device = z.infer<typeof deviceOutputSchema>;
