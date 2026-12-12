import { AlertCircle, Check, ChevronDown, Copy, CornerDownLeft, ExternalLink } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Link } from "react-router-dom";

import { AgentMark } from "@/components/chat/agent-mark";
import { useCopy } from "@/components/data-display/code-block";
import { Skeleton } from "@/components/ui/skeleton";
import { useMessage } from "@/features/chat/api";
import { isActive } from "@/features/executions/api";
import { executionDuration, useNow } from "@/features/executions/execution-bits";
import { cn } from "@/lib/utils/cn";
import { formatDateTime, formatDuration, formatNumber } from "@/lib/utils/format";
import type { ExecutionRead, ExecutionSummary } from "@/types/api";

const STOPPED_BECAUSE: Record<string, string> = {
  end_turn: "Finished its answer",
  stop_sequence: "Reached a stop sequence",
  max_tokens: "Reached the token limit",
  context_window_exceeded: "Ran out of context",
  refusal: "Declined to answer",
  tool_use: "Asked to use a tool",
  pause_turn: "Paused",
  other: "Other reason",
};

const LONG_PROMPT_CHARS = 900;

// The Markdown renderer is the largest dependency; load it with the first answer, showing the
// plain text meanwhile so nothing jumps.
const LazyMarkdown = lazy(() => import("@/components/chat/markdown").then((m) => ({ default: m.Markdown })));

function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <Suspense fallback={<p className={cn("prose-answer whitespace-pre-wrap", className)}>{children}</p>}>
      <LazyMarkdown className={className}>{children}</LazyMarkdown>
    </Suspense>
  );
}

/** One exchange: your prompt, then the agent's answer (or its progress, or what went wrong). */
export function Message({ summary, onReuse }: { summary: ExecutionSummary; onReuse: (prompt: string) => void }) {
  const detail = useMessage(summary.execution_id);
  // The summary is polled with the thread; prefer whichever is fresher for status.
  const run: ExecutionSummary | ExecutionRead = detail.data && detail.data.updated_at >= summary.updated_at ? detail.data : summary;
  const prompt = detail.data?.input_prompt;

  return (
    <article className="animate-turn-in space-y-5" aria-label={`Message ${summary.execution_id}`}>
      <PromptBubble text={prompt ?? summary.input_preview} truncated={!prompt && summary.input_preview.length >= 200} />
      <Answer run={run} detail={detail.data} loading={detail.isPending} onReuse={() => onReuse(prompt ?? summary.input_preview)} />
    </article>
  );
}

/** A provisional bubble for a message that is still being sent. */
export function PendingMessage({ prompt }: { prompt: string }) {
  return (
    <article className="animate-turn-in space-y-5" aria-busy="true">
      <PromptBubble text={prompt} />
      <div className="flex items-center gap-3 pl-0.5 text-fg-2">
        <span className="size-7 rounded-[8px] bg-raised" aria-hidden />
        <Working label="Sending" />
      </div>
    </article>
  );
}

function PromptBubble({ text, truncated = false }: { text: string; truncated?: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const long = text.length > LONG_PROMPT_CHARS || text.split("\n").length > 14;
  return (
    <div className="flex justify-end pl-10 sm:pl-24">
      <div className="max-w-full rounded-lg rounded-br-[6px] border border-line bg-surface px-4 py-2.5">
        <p
          className={cn(
            "text-[15.5px] leading-relaxed break-words whitespace-pre-wrap",
            long && !expanded && "line-clamp-[12]",
          )}
        >
          {text}
          {truncated && "…"}
        </p>
        {long && (
          <button
            type="button"
            onClick={() => setExpanded((value) => !value)}
            aria-expanded={expanded}
            className="mt-1.5 text-[13px] font-medium text-fg-2 hover:text-fg"
          >
            {expanded ? "Show less" : "Show all"}
          </button>
        )}
      </div>
    </div>
  );
}

function Answer({
  run,
  detail,
  loading,
  onReuse,
}: {
  run: ExecutionSummary | ExecutionRead;
  detail: ExecutionRead | undefined;
  loading: boolean;
  onReuse: () => void;
}) {
  const [open, setOpen] = useState(false);
  const active = isActive(run.status);
  const now = useNow(active);
  const agentName = detail?.agent_config.name ?? ("agent_name" in run ? run.agent_name : null);
  const output = detail?.final_output ?? null;
  const duration = executionDuration(run, now);

  return (
    <div className="flex gap-3">
      <AgentMark id={run.agent_id} name={agentName} className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <div className="flex h-7 items-center gap-2 text-[13.5px]">
          <span className="truncate font-medium">{agentName ?? "Deleted agent"}</span>
          <time dateTime={run.created_at} title={formatDateTime(run.created_at)} className="shrink-0 text-fg-3 tabular-nums">
            {timeOfDay(run.created_at)}
          </time>
        </div>

        <div className="mt-1">
          {run.status === "created" ? (
            <Working label="Waiting to start" />
          ) : run.status === "running" ? (
            <Working label={`Working ${clock(duration)}`} />
          ) : loading ? (
            <div className="space-y-2.5 pt-1.5" aria-busy="true" aria-label="Loading answer">
              <Skeleton className="h-4 w-11/12" />
              <Skeleton className="h-4 w-4/5" />
              <Skeleton className="h-4 w-2/3" />
            </div>
          ) : run.status === "completed" ? (
            output?.trim() ? <Markdown>{output}</Markdown> : <p className="text-fg-2 italic">The model returned an empty answer.</p>
          ) : (
            <Problem run={run} output={output} />
          )}
        </div>

        {!active && !loading && (
          <>
            <div className="mt-3 -ml-2 flex flex-wrap items-center gap-0.5 text-fg-2">
              {output && <CopyAction text={output} />}
              <Action onClick={onReuse} icon={<CornerDownLeft />} label="Send again" />
              <Action
                onClick={() => setOpen((value) => !value)}
                aria-expanded={open}
                icon={<ChevronDown className={cn("transition-transform", open && "rotate-180")} />}
                label="Details"
              />
              <Link
                to={`/executions/${run.execution_id}`}
                className="inline-flex h-8 items-center gap-1.5 rounded-sm px-2 text-[13px] transition-colors hover:bg-raised hover:text-fg [&_svg]:size-3.5"
              >
                <ExternalLink aria-hidden /> Open run
              </Link>
            </div>
            {open && <Details run={run} duration={duration} />}
          </>
        )}
      </div>
    </div>
  );
}

/** A failed or stopped run: what happened in plain words, then any partial answer. */
function Problem({ run, output }: { run: ExecutionSummary | ExecutionRead; output: string | null }) {
  const cancelled = run.status === "cancelled";
  const message = cancelled
    ? run.error?.code === "interrupted"
      ? "This message was stopped before it finished, because the server restarted."
      : "This message was stopped before it finished."
    : run.error?.message ?? "This message failed.";
  return (
    <div className="space-y-3">
      <div
        className={cn(
          "flex gap-2.5 rounded-md border px-3.5 py-2.5 text-[14.5px]",
          cancelled ? "border-line bg-raised/60 text-fg-2" : "border-st-failed/30 bg-st-failed/[0.06] text-fg",
        )}
      >
        <AlertCircle className={cn("mt-0.5 size-4 shrink-0", cancelled ? "text-fg-3" : "text-st-failed")} aria-hidden />
        <p>
          {message}
          {!cancelled && run.error?.retryable && <span className="text-fg-2"> You can send it again.</span>}
        </p>
      </div>
      {output?.trim() && (
        <div>
          <p className="mb-1.5 text-[13px] font-medium text-fg-2">Partial answer</p>
          <Markdown className="opacity-90">{output}</Markdown>
        </div>
      )}
    </div>
  );
}

function Details({ run, duration }: { run: ExecutionSummary | ExecutionRead; duration: number | null }) {
  const model = run.response_model ?? ("model" in run ? run.model : run.agent_config.model);
  const rows: Array<[string, string]> = [
    ["Model", model ?? "Unknown"],
    ["Tokens in", formatNumber(run.input_tokens)],
    ["Tokens out", formatNumber(run.output_tokens)],
    ["Time taken", formatDuration(duration)],
    ["Stopped because", run.stop_reason ? (STOPPED_BECAUSE[run.stop_reason] ?? run.stop_reason) : "Not reported"],
    ["Sent", formatDateTime(run.created_at)],
  ];
  return (
    <dl className="mt-2 grid max-w-xl grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 rounded-md border border-line bg-surface px-4 py-3 text-[13.5px] sm:grid-cols-[auto_1fr_auto_1fr]">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-fg-2">{label}</dt>
          <dd className="min-w-0 truncate tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Working({ label }: { label: string }) {
  return (
    <p className="flex h-7 items-center gap-2.5 text-[14.5px] text-fg-2" role="status">
      <span className="flex gap-1" aria-hidden>
        {[0, 1, 2].map((i) => (
          <span key={i} className="size-1.5 animate-pulse-dot rounded-full bg-accent" style={{ animationDelay: `${i * 0.18}s` }} />
        ))}
      </span>
      {label}
    </p>
  );
}

function Action({ icon, label, ...props }: { icon: React.ReactNode; label: string } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      className="inline-flex h-8 items-center gap-1.5 rounded-sm px-2 text-[13px] transition-colors hover:bg-raised hover:text-fg [&_svg]:size-3.5"
      {...props}
    >
      {icon}
      {label}
    </button>
  );
}

function CopyAction({ text }: { text: string }) {
  const { copied, copy } = useCopy();
  return <Action onClick={() => void copy(text)} icon={copied ? <Check /> : <Copy />} label={copied ? "Copied" : "Copy"} />;
}

function timeOfDay(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

function clock(ms: number | null): string {
  const seconds = Math.floor((ms ?? 0) / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
