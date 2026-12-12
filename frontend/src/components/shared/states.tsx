import { AlertTriangle, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";
import { cn } from "@/lib/utils/cn";

/** Small line icon, one sentence, at most one action. */
export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
}: {
  icon: LucideIcon;
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center gap-2 px-6 py-14 text-center", className)}>
      <div className="mb-1 flex size-9 items-center justify-center rounded-md border border-line bg-raised text-fg-2">
        <Icon className="size-4" aria-hidden />
      </div>
      <p className="font-medium">{title}</p>
      {description && <p className="max-w-sm text-fg-2">{description}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}

export function ErrorState({ error, onRetry, className }: { error: unknown; onRetry?: () => void; className?: string }) {
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <div role="alert" className={cn("flex flex-col items-center gap-2 px-6 py-12 text-center", className)}>
      <AlertTriangle className="size-5 text-st-failed" aria-hidden />
      <p className="font-medium">Couldn’t load this</p>
      <p className="max-w-md text-fg-2">{errorMessage(error)}</p>
      {requestId && <p className="tabular-nums text-[11.5px] text-fg-3">request {requestId}</p>}
      {onRetry && (
        <Button size="sm" className="mt-2" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function TableSkeleton({ rows = 6, columns = 5 }: { rows?: number; columns?: number }) {
  return (
    <div className="divide-y divide-line" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, row) => (
        <div key={row} className="flex h-10 items-center gap-6 px-4">
          {Array.from({ length: columns }, (_, col) => (
            <Skeleton key={col} className={cn("h-3", col === 0 ? "w-48" : "w-20", col === columns - 1 && "ml-auto")} />
          ))}
        </div>
      ))}
    </div>
  );
}

/** Inline notice row (info / warning) used for capability notes. */
export function Notice({ tone = "info", children, className }: { tone?: "info" | "warning"; children: ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        "flex items-start gap-2 rounded-sm border px-3 py-2 text-[12.5px]",
        tone === "warning" ? "border-st-pending/35 bg-st-pending/10 text-st-pending" : "border-line bg-raised text-fg-2",
        className,
      )}
    >
      {tone === "warning" && <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />}
      <div>{children}</div>
    </div>
  );
}
