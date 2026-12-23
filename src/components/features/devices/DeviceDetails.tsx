import { CopyButton } from "@/components/ui/copy-button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { type Device, DeviceType } from "./types";

const VM_ONLY = [
  "vm_image_id",
  "vm_image",
  "cpus",
  "memory",
  "disk",
  "disk_controller",
  "display",
  "cloud_init",
];
const CONTAINER_ONLY = ["container_image_id", "container_image"];

// map of fields to hide by type
const HIDDEN_BY_TYPE: Record<Device["type"], string[]> = {
  [DeviceType.vm]: CONTAINER_ONLY,
  [DeviceType.container]: [...VM_ONLY, "nics.gateway"],
  [DeviceType.bareMetal]: [...VM_ONLY, ...CONTAINER_ONLY, "architecture"],
};

type FieldRow = [name: string, value: string];

// one row per value, named by its path e.g. `nics[0].ipv4_address`
const flattenFields = (value: unknown, path = ""): FieldRow[] => {
  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value);
    if (entries.length > 0) {
      return entries.flatMap(([key, child]) => {
        const childPath = Array.isArray(value)
          ? `${path}[${key}]`
          : path
            ? `${path}.${key}`
            : key;
        return flattenFields(child, childPath);
      });
    }
    // Empty arrays and objects have nothing to show or copy
    return [[path, ""]];
  }

  return [[path, value === null || value === undefined ? "" : String(value)]];
};

const isRelevant = (name: string, type: Device["type"]) => {
  // regex will match "vm_image" to "vm_image.name" etc
  const path = name.replace(/\[\d+\]/g, "");
  return !HIDDEN_BY_TYPE[type]?.some(
    (hidden) => path === hidden || path.startsWith(`${hidden}.`),
  );
};

export const DeviceDetails = ({ device }: { device: Device }) => (
  <div className="max-w-4xl overflow-hidden rounded border border-gray-300">
    <Table>
      <TableHeader className="bg-blue-200">
        <TableRow className="hover:bg-transparent">
          <TableHead
            scope="col"
            className="w-1/2 px-4 py-3 font-bold uppercase tracking-wide"
          >
            Field
          </TableHead>
          <TableHead
            scope="col"
            className="w-1/2 px-4 py-3 font-bold uppercase tracking-wide"
          >
            Value
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {flattenFields(device)
          .filter(([name]) => isRelevant(name, device.type))
          .map(([name, value]) => (
            <TableRow
              key={name}
              className="odd:bg-white even:bg-blue-50 hover:bg-gray-200"
            >
              <TableHead scope="row" className="px-4 font-bold">
                {name}
              </TableHead>
              <TableCell className="whitespace-normal px-4">
                {value ? (
                  <div className="flex items-center gap-2">
                    <code className="break-all rounded bg-zinc-100 px-1.5 py-0.5 font-mono">
                      {value}
                    </code>
                    <CopyButton value={value} label={name} />
                  </div>
                ) : (
                  <span className="text-gray-600">Not set</span>
                )}
              </TableCell>
            </TableRow>
          ))}
      </TableBody>
    </Table>
  </div>
);
