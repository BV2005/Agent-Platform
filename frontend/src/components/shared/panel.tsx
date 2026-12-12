import type { ReactNode } from "react";

import { cn } from "@/lib/utils/cn";

interface PanelProps {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  footer?: ReactNode;
  className?: string;
  bodyClassName?: string;
  children: ReactNode;
}

/** A hairline-bordered section with an optional header row. The console's main container. */
export function Panel({ title, description, actions, footer, className, bodyClassName, children }: PanelProps) {
  return (
    <section className={cn("rounded-md border border-line bg-surface", className)}>
      {(title || actions) && (
        <header className="flex min-h-12 items-center justify-between gap-3 border-b border-line px-4 py-2.5">
          <div className="min-w-0">
            {title && <h2 className="truncate text-sm font-semibold">{title}</h2>}
            {description && <p className="mt-0.5 text-[12px] text-fg-3">{description}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={bodyClassName}>{children}</div>
      {footer && <footer className="border-t border-line px-4 py-2.5">{footer}</footer>}
    </section>
  );
}

/** Label/value row used in summary side panels. */
export function KeyValue({ label, children, mono = true }: { label: ReactNode; children: ReactNode; mono?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-4 border-b border-line px-4 py-2.5 last:border-b-0">
      <dt className="shrink-0 text-fg-2">{label}</dt>
      <dd className={cn("min-w-0 truncate text-right text-fg", mono && "tabular-nums text-[12.5px]")}>{children}</dd>
    </div>
  );
}

/** Bordered grid of metric cells (label above a mono value). */
export function MetricGrid({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <dl
      className={cn(
        "grid overflow-hidden rounded-md border border-line bg-surface [&>div]:border-line max-sm:[&>div]:border-b sm:[&>div]:border-r",
        className,
      )}
    >
      {children}
    </dl>
  );
}

export function Metric({ label, children, sub }: { label: ReactNode; children: ReactNode; sub?: ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <dt className="text-[12px] text-fg-3">{label}</dt>
      <dd className="mt-1 truncate tabular-nums text-[13px] text-fg">{children}</dd>
      {sub && <dd className="mt-0.5 truncate tabular-nums text-[11.5px] text-fg-3">{sub}</dd>}
    </div>
  );
}
