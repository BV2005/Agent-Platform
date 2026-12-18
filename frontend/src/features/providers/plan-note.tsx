import { MANAGE_USAGE_URL } from "@/features/providers/api";
import { cn } from "@/lib/utils/cn";

/** Shown by the message box when the agent runs on the user's ChatGPT plan (OpenAI requires it). */
export function ChatGPTPlanNote({ className }: { className?: string }) {
  return (
    <p className={cn("mb-2 flex items-center justify-center gap-2 text-[12.5px] text-fg-2", className)}>
      <span className="inline-flex items-center gap-1.5">
        <span aria-hidden className="size-1.5 rounded-full bg-accent" />
        Using ChatGPT plan
      </span>
      <a href={MANAGE_USAGE_URL} target="_blank" rel="noreferrer" className="underline underline-offset-2 hover:text-fg">
        Manage usage
      </a>
    </p>
  );
}
