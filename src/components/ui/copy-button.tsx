import { Check, Copy, X } from "lucide-react";
import type * as React from "react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";

const copyText = async (text: string) => {
  // navigator.clipboard only exists on HTTPS and localhost
  if (navigator.clipboard) {
    await navigator.clipboard.writeText(text);
    return;
  }

  const previousFocus = document.activeElement as HTMLElement | null;
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  previousFocus?.focus();

  if (!copied) {
    throw new Error("Copy failed");
  }
};

const ICONS = { idle: Copy, copied: Check, failed: X };

type CopyButtonProps = Omit<
  React.ComponentProps<typeof Button>,
  "value" | "onClick" | "children" | "asChild"
> & {
  /** Text written to the clipboard */
  value: string;
  /** What is being copied, for screen readers: "Copy {label}" */
  label: string;
};

function CopyButton({ value, label, ...props }: CopyButtonProps) {
  const [status, setStatus] = useState<keyof typeof ICONS>("idle");

  useEffect(() => {
    if (status === "idle") {
      return;
    }
    const timeout = setTimeout(() => setStatus("idle"), 2000);
    return () => clearTimeout(timeout);
  }, [status]);

  const onClick = () =>
    copyText(value).then(
      () => setStatus("copied"),
      () => setStatus("failed"),
    );

  const Icon = ICONS[status];

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        aria-label={`Copy ${label}`}
        onClick={onClick}
        {...props}
      >
        <Icon aria-hidden="true" />
      </Button>
      <span role="status" className="sr-only">
        {status === "copied" && `Copied ${label}`}
        {status === "failed" && `Could not copy ${label}`}
      </span>
    </>
  );
}

export { CopyButton };
