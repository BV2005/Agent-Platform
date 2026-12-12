import type { CSSProperties } from "react";

import { cn } from "@/lib/utils/cn";

/**
 * An agent's monogram: one or two letters on a tile whose hue is derived from the agent's id,
 * so the same agent looks the same everywhere (answers, composer, chat list). A task's agent
 * can change between runs, so this is how you tell who answered each message.
 */
export function AgentMark({
  id,
  name,
  size = "md",
  className,
}: {
  id: number | null | undefined;
  name: string | null | undefined;
  size?: "sm" | "md" | "lg";
  className?: string;
}) {
  const known = id !== null && id !== undefined;
  // Golden-angle spacing keeps neighbouring ids far apart on the colour wheel.
  const hue = known ? Math.round((id * 137.508) % 360) : 0;
  const style = known ? ({ "--mark-h": hue } as CSSProperties) : undefined;
  return (
    <span
      aria-hidden
      style={style}
      className={cn(
        "inline-flex shrink-0 select-none items-center justify-center font-semibold",
        known
          ? "bg-[oklch(0.92_0.045_var(--mark-h))] text-[oklch(0.40_0.09_var(--mark-h))] dark:bg-[oklch(0.34_0.055_var(--mark-h))] dark:text-[oklch(0.89_0.07_var(--mark-h))]"
          : "bg-raised text-fg-3",
        size === "sm" && "size-5 rounded-[6px] text-[10px]",
        size === "md" && "size-7 rounded-[8px] text-[12px]",
        size === "lg" && "size-10 rounded-[11px] text-[15px]",
        className,
      )}
    >
      {monogram(name)}
    </span>
  );
}

export function monogram(name: string | null | undefined): string {
  const [first = "", second = ""] = (name ?? "").trim().split(/[\s_\-./]+/).filter(Boolean);
  if (!first) return "?";
  const letters = second ? first.charAt(0) + second.charAt(0) : first.slice(0, 2);
  return letters.charAt(0).toUpperCase() + letters.slice(1).toLowerCase();
}
