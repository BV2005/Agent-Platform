import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from "react";
import { useNavigate } from "react-router-dom";

import { cn } from "@/lib/utils/cn";

/** Dense table: 40px rows, hairline separators, horizontal scroll on narrow screens. */
export function Table({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className={cn("w-full border-collapse text-[13px]", className)}>{children}</table>
    </div>
  );
}

export function THead({ children }: { children: ReactNode }) {
  return (
    <thead className="border-b border-line">
      <tr>{children}</tr>
    </thead>
  );
}

export function Th({ className, align, ...props }: ThHTMLAttributes<HTMLTableCellElement> & { align?: "right" }) {
  return (
    <th
      scope="col"
      className={cn(
        "h-9 px-4 text-left text-[12px] font-medium whitespace-nowrap text-fg-3",
        align === "right" && "text-right",
        className,
      )}
      {...props}
    />
  );
}

export function TBody({ children }: { children: ReactNode }) {
  return <tbody className="[&>tr:last-child]:border-b-0">{children}</tbody>;
}

interface RowProps extends HTMLAttributes<HTMLTableRowElement> {
  /** Makes the whole row navigate on click and Enter, with the link exposed to assistive tech. */
  to?: string;
}

export function Tr({ to, className, children, ...props }: RowProps) {
  const navigate = useNavigate();
  return (
    <tr
      className={cn("h-10 border-b border-line transition-colors", to && "cursor-pointer hover:bg-raised focus-visible:bg-raised", className)}
      onClick={to ? (event) => {
        if ((event.target as HTMLElement).closest("a,button,[role=menuitem]")) return;
        navigate(to);
      } : undefined}
      onKeyDown={to ? (event) => {
        if (event.key === "Enter" && event.target === event.currentTarget) navigate(to);
      } : undefined}
      tabIndex={to ? 0 : undefined}
      {...props}
    >
      {children}
    </tr>
  );
}

export function Td({ className, align, mono, ...props }: TdHTMLAttributes<HTMLTableCellElement> & { align?: "right"; mono?: boolean }) {
  return (
    <td
      className={cn(
        "px-4 py-2 align-middle",
        align === "right" && "text-right",
        mono && "tabular-nums text-[12.5px] whitespace-nowrap text-fg-2",
        className,
      )}
      {...props}
    />
  );
}
