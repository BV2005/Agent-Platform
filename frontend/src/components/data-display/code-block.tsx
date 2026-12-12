import { Check, Copy, WrapText } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils/cn";

export function useCopy(timeout = 1500) {
  const [copied, setCopied] = useState(false);
  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), timeout);
    } catch {
      setCopied(false);
    }
  };
  return { copied, copy };
}

export function CopyButton({ value, label = "Copy", iconOnly }: { value: string; label?: string; iconOnly?: boolean }) {
  const { copied, copy } = useCopy();
  return (
    <Button
      size={iconOnly ? "icon-sm" : "sm"}
      variant={iconOnly ? "ghost" : "secondary"}
      onClick={() => void copy(value)}
      aria-label={iconOnly ? label : undefined}
    >
      {copied ? <Check className="text-st-completed" /> : <Copy />}
      {!iconOnly && (copied ? "Copied" : label)}
    </Button>
  );
}

interface CodeBlockProps {
  value: string;
  meta?: ReactNode;
  className?: string;
  maxHeight?: string;
  emptyText?: string;
}

/** Monospace output block with wrap toggle and copy, per the console's code style. */
export function CodeBlock({ value, meta, className, maxHeight = "32rem", emptyText = "Empty." }: CodeBlockProps) {
  const [wrap, setWrap] = useState(true);
  return (
    <div className={cn("overflow-hidden rounded-md border border-line bg-code", className)}>
      <div className="flex h-10 items-center justify-between gap-2 border-b border-line px-3">
        <span className="truncate font-mono text-[11.5px] text-fg-3">{meta}</span>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant={wrap ? "secondary" : "ghost"} aria-pressed={wrap} onClick={() => setWrap((w) => !w)}>
            <WrapText />
            Wrap
          </Button>
          <CopyButton value={value} />
        </div>
      </div>
      {value ? (
        <pre
          className={cn("overflow-auto p-4 font-mono text-[12.5px] leading-relaxed text-fg", wrap ? "whitespace-pre-wrap break-words" : "whitespace-pre")}
          style={{ maxHeight }}
        >
          {value}
        </pre>
      ) : (
        <p className="p-4 text-fg-3">{emptyText}</p>
      )}
    </div>
  );
}
