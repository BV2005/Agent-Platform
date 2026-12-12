import type { ReactNode } from "react";

import { cn } from "@/lib/utils/cn";

/** Settings-style section: heading + help on the left, fields on the right (stacked on mobile). */
export function FormSection({
  title,
  description,
  children,
  footer,
  tone,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  tone?: "danger";
}) {
  return (
    <section className={cn("rounded-md border bg-surface", tone === "danger" ? "border-st-failed/35" : "border-line")}>
      <div className="grid gap-5 p-5 md:grid-cols-[220px_1fr] md:gap-8">
        <div>
          <h2 className={cn("text-sm font-semibold", tone === "danger" && "text-st-failed")}>{title}</h2>
          {description && <p className="mt-1 text-[12.5px] leading-relaxed text-fg-2">{description}</p>}
        </div>
        <div className="min-w-0 space-y-4">{children}</div>
      </div>
      {footer && <div className="flex items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
    </section>
  );
}
