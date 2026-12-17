import { cva, type VariantProps } from "class-variance-authority";
import type * as React from "react";

import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex w-fit shrink-0 items-center justify-center gap-1 overflow-hidden whitespace-nowrap rounded-lg border border-transparent px-2 py-0.5 text-sm font-medium",
  {
    variants: {
      variant: {
        red: "bg-red-200 text-red-800",
        orange: "bg-orange-200 text-orange-800",
        green: "bg-green-200 text-green-800",
        disabled: "bg-neutral-300 text-black",
      },
    },
  },
);

function Badge({
  className,
  variant,
  ...props
}: React.ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return (
    <span className={cn(badgeVariants({ variant }), className)} {...props} />
  );
}

export { Badge };
