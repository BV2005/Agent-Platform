import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from "react";
import { ChevronDown } from "lucide-react";

import { cn } from "@/lib/utils/cn";

const control =
  "w-full rounded-sm border border-line bg-surface text-fg placeholder:text-fg-3 transition-colors hover:border-line-strong focus-visible:border-accent focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-accent/20 disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-st-failed/60";

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cn(control, "h-9 px-3", className)} {...props} />;
}

export function Textarea({ className, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cn(control, "min-h-16 resize-y px-3 py-2 leading-relaxed", className)} {...props} />;
}

/** A styled native select: fully keyboard- and screen-reader accessible. */
export function Select({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div className={cn("relative", className)}>
      <select className={cn(control, "h-9 appearance-none pr-8 pl-3")} {...props}>
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-fg-3" aria-hidden />
    </div>
  );
}

export function Label({ className, ...props }: React.LabelHTMLAttributes<HTMLLabelElement>) {
  return <label className={cn("text-[13px] font-medium text-fg", className)} {...props} />;
}

interface FieldProps {
  label: ReactNode;
  htmlFor: string;
  hint?: ReactNode;
  error?: string | undefined;
  counter?: ReactNode;
  className?: string;
  children: ReactNode;
}

/** Label + control + hint/error line. Errors replace the hint and are announced. */
export function Field({ label, htmlFor, hint, error, counter, className, children }: FieldProps) {
  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {(error || hint || counter) && (
        <div className="flex items-start justify-between gap-3 text-[12px]">
          {error ? (
            <p id={`${htmlFor}-error`} role="alert" className="text-st-failed">
              {error}
            </p>
          ) : (
            <p id={`${htmlFor}-hint`} className="text-fg-3">
              {hint}
            </p>
          )}
          {counter && <span className="shrink-0 tabular-nums text-fg-3">{counter}</span>}
        </div>
      )}
    </div>
  );
}
