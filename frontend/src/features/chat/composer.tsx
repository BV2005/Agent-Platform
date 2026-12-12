import { ArrowUp, Loader2 } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

import { cn } from "@/lib/utils/cn";
import { formatNumber } from "@/lib/utils/format";

export const PROMPT_MAX = 100_000; // ExecutionCreate.input_prompt max length

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  placeholder: string;
  /** Why sending is not possible right now; shown under the box. */
  blockedReason?: string | null;
  pending?: boolean;
  error?: string | null;
  /** Left side of the toolbar, e.g. the agent picker. */
  toolbar?: ReactNode;
  footnote?: ReactNode;
  autoFocus?: boolean;
  className?: string;
}

/** The message box: grows with its text, Enter sends, Shift+Enter starts a new line. */
export function Composer({
  value,
  onChange,
  onSubmit,
  placeholder,
  blockedReason,
  pending = false,
  error,
  toolbar,
  footnote,
  autoFocus,
  className,
}: ComposerProps) {
  const id = useId();
  const ref = useRef<HTMLTextAreaElement>(null);
  const tooLong = value.length > PROMPT_MAX;
  const canSend = !blockedReason && !pending && !tooLong && value.trim().length > 0;

  // Grow with the text up to 40% of the viewport, then scroll inside.
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, window.innerHeight * 0.4)}px`;
  }, [value]);

  useEffect(() => {
    if (autoFocus) ref.current?.focus();
  }, [autoFocus]);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (canSend) onSubmit();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (!event.repeat) submit();
  };

  const status = error ?? blockedReason ?? (tooLong ? `Messages can be up to ${formatNumber(PROMPT_MAX)} characters.` : null);
  const showCount = value.length > PROMPT_MAX * 0.9;

  return (
    <form onSubmit={submit} className={cn("w-full", className)}>
      <div
        className={cn(
          "rounded-xl border bg-surface shadow-[var(--shadow-composer)] transition-colors",
          error || tooLong ? "border-st-failed/50" : "border-line focus-within:border-line-strong",
        )}
      >
        <label htmlFor={id} className="sr-only">
          Message
        </label>
        <textarea
          id={id}
          ref={ref}
          rows={1}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder={placeholder}
          aria-invalid={tooLong || !!error || undefined}
          aria-describedby={status ? `${id}-status` : undefined}
          className="block max-h-[40vh] min-h-[52px] w-full resize-none bg-transparent px-4 pt-3.5 pb-1 text-[15.5px] leading-relaxed text-fg placeholder:text-fg-3 focus:outline-none"
        />
        <div className="flex items-center justify-between gap-3 px-2.5 pb-2.5 pl-3">
          <div className="flex min-w-0 items-center gap-2">{toolbar}</div>
          <div className="flex shrink-0 items-center gap-3">
            {showCount && (
              <span className={cn("text-[12.5px] tabular-nums", tooLong ? "text-st-failed" : "text-fg-3")}>
                {formatNumber(value.length)} / {formatNumber(PROMPT_MAX)}
              </span>
            )}
            <button
              type="submit"
              disabled={!canSend}
              aria-label="Send message"
              className="inline-flex size-9 items-center justify-center rounded-full bg-accent text-accent-fg transition-[background-color,opacity,transform] hover:bg-accent/90 active:scale-95 disabled:cursor-not-allowed disabled:bg-fg-3/30 disabled:text-fg-3"
            >
              {pending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ArrowUp className="size-[18px]" strokeWidth={2.25} aria-hidden />}
            </button>
          </div>
        </div>
      </div>
      <div className="min-h-[22px] px-4 pt-2 text-center text-[12.5px]">
        {status ? (
          <p id={`${id}-status`} role={error ? "alert" : "status"} className={error || tooLong ? "text-st-failed" : "text-fg-2"}>
            {status}
          </p>
        ) : (
          footnote && <p className="text-fg-3">{footnote}</p>
        )}
      </div>
    </form>
  );
}
