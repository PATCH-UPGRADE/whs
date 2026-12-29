import { zodResolver } from "@hookform/resolvers/zod";
import type { ColumnDef, Row } from "@tanstack/react-table";
import { useEntangledObject, useEntangledValue } from "entanglement-react";
import { SquarePen, TrashIcon } from "lucide-react";
import { useCallback, useState } from "react";
import { useForm } from "react-hook-form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { type Device, VmImage } from "@/models";
import { DeviceCreateUpdateModal } from "./Devices";
import { useDeleteDevice, useUpdateDevice } from "./hooks";
import {
  DEVICE_TYPE_TO_DISPLAY_TEXT,
  type DeviceFormValues,
  DeviceType,
  deviceInputSchema,
} from "./types";

const VM_IMAGE_STATUS = {
  missing: { label: "Image field not set", variant: "red" },
  pending: { label: "Pending Upload", variant: "orange" },
  uploaded: { label: "Uploaded", variant: "green" },
} as const;

const useLiveDevice = (row: Row<Device>): Device =>
  useEntangledObject(row.original) ?? row.original;

export const columns: ColumnDef<Device>[] = [
  // {
  //   accessorKey: "id",
  //   meta: { title: "id" },
  //   header: "ID",
  // },
  {
    accessorKey: "name",
    meta: { title: "name" },
    header: "Device Name",
    cell: ({ row }) => useLiveDevice(row).name,
  },
  {
    accessorKey: "description",
    meta: { title: "description" },
    header: "Description",
    cell: ({ row }) => useLiveDevice(row).description,
  },
  {
    accessorKey: "type",
    meta: { title: "type" },
    header: "Device Type",
    cell: ({ row }) => {
      return DEVICE_TYPE_TO_DISPLAY_TEXT[useLiveDevice(row).type];
    },
  },
  // {
  //   accessorKey: "architecture",
  //   meta: { title: "architecture" },
  //   header: "Architecture Type",
  // },
  // {
  //   accessorKey: "cloud_init",
  //   meta: { title: "cloud_init" },
  //   header: "Cloud Init?",
  // },
  // {
  //   accessorKey: "cpus",
  //   meta: { title: "cpus" },
  //   header: "CPU Cores",
  // },
  // {
  //   accessorKey: "memory",
  //   meta: { title: "memory" },
  //   header: "Memory",
  // },
  // {
  //   accessorKey: "disk",
  //   meta: { title: "disk" },
  //   header: "Disk",
  // },
  // {
  //   accessorKey: "disk_controller",
  //   meta: { title: "disk_controller" },
  //   header: "Disk Controller",
  // },
  // {
  //   accessorKey: "display",
  //   meta: { title: "display" },
  //   header: "Display?",
  // },
  // {
  //   accessorKey: "vm_image_id",
  //   meta: { title: "vm_image_id" },
  //   header: "VM Image ID",
  // },
  // {
  //   accessorKey: "container_image_id",
  //   meta: { title: "container_image_id" },
  //   header: "Container Image ID",
  // },
  // {
  //   accessorKey: "mac_address",
  //   meta: { title: "mac_address" },
  //   header: "MAC Address",
  // },
  // {
  //   accessorKey: "ipv4_manual",
  //   meta: { title: "ipv4_manual" },
  //   header: "IPV4 Manual?",
  // },
  // {
  //   accessorKey: "gateway",
  //   meta: { title: "gateway" },
  //   header: "Gateway",
  // },
  // {
  //   accessorKey: "dns_servers",
  //   meta: { title: "dns_servers" },
  //   header: "DNS Servers",
  // },
  {
    meta: { title: "pending" },
    header: "VM Image Status",
    cell: ({ row }) => {
      const device = useLiveDevice(row);
      const imageId = device.vm_image_id;

      // Return a string: the image is updated in place, so comparing objects would miss changes
      const selectStatus = useCallback(
        (images: typeof VmImage.syncStorageMap) => {
          const image = imageId
            ? (images.get(imageId) as VmImage | undefined)
            : undefined;

          if (!image) {
            return "missing";
          }

          return image.pending ? "pending" : "uploaded";
        },
        [imageId],
      );

      const status = useEntangledValue(VmImage, selectStatus);
      if (device.type !== DeviceType.vm || !status) {
        return null;
      }

      const { label, variant } = VM_IMAGE_STATUS[status];
      return <Badge variant={variant}>{label}</Badge>;
    },
  },
  {
    accessorKey: "enabled_for_deployment",
    meta: { title: "enabled_for_deployment" },
    header: "Enabled",
    cell: ({ row }) =>
      useLiveDevice(row).enabled_for_deployment ? (
        <Badge variant="green">Enabled</Badge>
      ) : (
        <Badge variant="disabled">Disabled</Badge>
      ),
  },
  {
    id: "actions",
    enableHiding: false,
    header: "Actions",
    cell: ({ row }) => {
      const data = useLiveDevice(row);

      const deleteDevice = useDeleteDevice();
      const updateDevice = useUpdateDevice();
      // const uploadImage = useUploadImage();

      const handleRemove = () => {
        deleteDevice.mutate({ id: data.id });
      };

      const handleDeviceUpdate = (item: DeviceFormValues) => {
        // enforce no gateway on container nics
        if (item.type === "container") {
          item.nics.forEach((nic) => {
            nic.gateway = null;
          });
        }

        updateDevice.mutate(
          { id: data.id, updateDevice: item },
          {
            onSuccess: () => {
              deviceForm.reset();
              setEditModalOpen(false);
            },
            onError: () => {
              setEditModalOpen(true);
            },
          },
        );
      };

      // const handleUploadImage = (item: ImageUploadFormValues) => {
      //   // repack data as FormData so the browser auto sets the header to
      //   // Content-Type: multipart/form-data. the browser has to do it itself
      //   const formData = new FormData();
      //   formData.append("file", item.file);
      //   formData.append("description", item.description);
      //   formData.append("version", item.version);

      //   uploadImage.mutate(formData, {
      //     onSuccess: () => {
      //       setUploadImageModalOpen(false);
      //     },
      //     onError: () => {
      //       setUploadImageModalOpen(true);
      //     },
      //   });
      // };

      const [editModalOpen, setEditModalOpen] = useState(false);
      // const [pendingImage, _setPendingImage] = useState<null>(null);
      // const [uploadImageModalOpen, setUploadImageModalOpen] = useState(false);

      const deviceForm = useForm<DeviceFormValues>({
        resolver: zodResolver(deviceInputSchema),
        defaultValues: {
          enabled_for_deployment: data.enabled_for_deployment,
          name: data.name,
          description: data.description ?? "",
          type: data.type,
          architecture: data.architecture ?? undefined,
          cloud_init: data.cloud_init,
          cpus: data.cpus,
          memory: data.memory,
          disk: data.disk,
          disk_controller: data.disk_controller ?? undefined,
          display: data.display,
          vm_image_id: data.vm_image_id,
          container_image_id:
            data.container_image?.name ?? data.container_image_id,
          nics: data.nics,
          dns_servers: data.dns_servers,
        },
      });

      // const uploadImageForm = useForm<ImageUploadFormValues>({
      //   resolver: zodResolver(imageUploadInputSchema),
      //   defaultValues: {
      //     file: undefined,
      //     description: "",
      //     version: "",
      //   },
      // });

      return (
        <div className="flex justify-between">
          <div className="flex">
            {/* {data.vm_image?.pending ||
            (data.container_image?.pending && (
              <>
                <Button
                  type="button"
                  size="sm"
                  onClick={(e) => {
                    e.stopPropagation();
                    setUploadImageModalOpen(true);
                  }}
                >
                  Upload
                </Button>
                <ImageUploadModal
                  form={uploadImageForm}
                  open={uploadImageModalOpen}
                  pendingImage={pendingImage}
                  setOpen={setUploadImageModalOpen}
                  handleCreate={handleUploadImage}
                />
              </>
            ))
          } */}
            <Button
              className=""
              onClick={(e) => {
                e.stopPropagation();
                setEditModalOpen(true);
              }}
              disabled={updateDevice.isPending}
            >
              <SquarePen />
              {updateDevice.isPending ? "Updating..." : "Update"}
            </Button>
          </div>

          <Button
            className="self-end"
            onClick={(e) => {
              e.stopPropagation();
              handleRemove();
            }}
            disabled={deleteDevice.isPending}
            variant="destructive"
          >
            <TrashIcon />
            Delete
          </Button>

          {editModalOpen && (
            <DeviceCreateUpdateModal
              form={deviceForm}
              open={editModalOpen}
              setOpen={setEditModalOpen}
              handleCreate={handleDeviceUpdate}
              isUpdate={true}
            />
          )}
        </div>
      );
    },
  },
];
