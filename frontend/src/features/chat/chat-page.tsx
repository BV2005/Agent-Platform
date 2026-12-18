import { useQueryClient } from "@tanstack/react-query";
import { Menu, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";

import { AgentMark } from "@/components/chat/agent-mark";
import { useOpenNav } from "@/components/layout/app-shell";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { ErrorState, errorMessage } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { useAllAgents } from "@/features/agents/api";
import { rememberAgent } from "@/features/chat/api";
import { AgentPicker } from "@/features/chat/agent-picker";
import { ChatGPTPlanNote } from "@/features/providers/plan-note";
import { Composer } from "@/features/chat/composer";
import { Message, PendingMessage } from "@/features/chat/message";
import { isActive, useCreateExecution, useTaskExecutions } from "@/features/executions/api";
import { findModel, useModels } from "@/features/models/api";
import { useDeleteTask, useTask, useUpdateTask } from "@/features/tasks/api";
import { TaskFormDialog } from "@/features/tasks/task-form-dialog";
import { ApiError } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { parseId } from "@/lib/utils/route";
import type { AgentRead } from "@/types/api";

const PAGE = 30;
const MAX_LIMIT = 100; // the list endpoint's largest page

/** Where "New chat" hands over a first message it could not send. */
export interface ChatLocationState {
  draft?: string;
  error?: string;
}

/** A task shown as a conversation: each run is one exchange, oldest at the top. */
export function ChatPage() {
  const id = parseId(useParams().taskId);
  // Keyed by chat, so switching chats starts with fresh state (draft, page size, scroll).
  return <ChatView key={id} id={id} />;
}

function ChatView({ id }: { id: number }) {
  const location = useLocation();
  const navigate = useNavigate();
  const openNav = useOpenNav();
  const qc = useQueryClient();
  const handover = (location.state ?? {}) as ChatLocationState;

  const task = useTask(id);
  const agents = useAllAgents();
  const models = useModels();
  const [limit, setLimit] = useState(PAGE);
  const thread = useTaskExecutions(id, { limit, offset: 0 });
  const create = useCreateExecution(id);
  const update = useUpdateTask(id);
  const remove = useDeleteTask();

  const [draft, setDraft] = useState(handover.draft ?? "");
  const [sendError, setSendError] = useState<string | null>(handover.error ?? null);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const t = task.data;
  const agent: AgentRead | undefined = agents.data?.find((a) => a.id === t?.agent_id);
  const model = agent ? findModel(models.data, agent.provider, agent.model) : undefined;
  const items = thread.data?.items;
  const turns = useMemo(() => (items ? [...items].reverse() : []), [items]);
  const active = items?.find((e) => isActive(e.status));
  const total = thread.data?.total ?? 0;

  // Task status (and the chat list's live dot) follows its runs: refetch tasks whenever the
  // newest run appears or changes status. A fast run can finish between two polls.
  const latest = items?.[0];
  const latestKey = latest ? `${latest.execution_id}:${latest.status}` : "";
  const seenKey = useRef<string | null>(null);
  useEffect(() => {
    if (seenKey.current !== null && seenKey.current !== latestKey) void qc.invalidateQueries({ queryKey: queryKeys.tasks.all });
    if (thread.isSuccess) seenKey.current = latestKey;
  }, [latestKey, thread.isSuccess, qc]);

  // Clear the handed-over draft from history so a reload doesn't bring it back.
  useEffect(() => {
    if (handover.draft || handover.error) navigate(location.pathname, { replace: true, state: null });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const { containerRef, contentRef, onScroll, pin } = useStickToBottom();

  const blockedReason = !t
    ? null
    : t.agent_id === null
      ? "Choose an agent to send messages."
      : active || pendingPrompt
        ? "Wait for this answer to finish before sending another."
        : null;

  const send = () => {
    const prompt = draft;
    setSendError(null);
    setPendingPrompt(prompt);
    setDraft("");
    pin();
    create.mutate(prompt, {
      onError: (error) => {
        setDraft(prompt);
        // 409: a run is already active or the chat has no agent; 429: too many of your runs are
        // active at once. The server's message says which.
        setSendError(error instanceof ApiError && error.status === 404 ? "This chat or its agent no longer exists." : errorMessage(error));
      },
      onSettled: () => setPendingPrompt(null),
    });
  };

  const changeAgent = (next: AgentRead) => {
    if (next.id === t?.agent_id) return;
    update.mutate(
      { agent_id: next.id },
      {
        onSuccess: () => {
          rememberAgent(next.id);
          toast.success(`${next.name} will answer from now on`);
        },
        onError: (error) => toast.error("Could not change the agent", { description: errorMessage(error) }),
      },
    );
  };

  const onDelete = () =>
    remove.mutate(id, {
      onSuccess: () => {
        toast.success(`Deleted “${t?.name ?? "chat"}”`);
        navigate("/");
      },
      onError: (error) => {
        setConfirming(false);
        const busy = error instanceof ApiError && error.status === 409;
        toast.error(busy ? "This chat has an answer in progress" : "Could not delete the chat", {
          description: busy ? "Wait for it to finish, then delete the chat." : errorMessage(error),
        });
      },
    });

  return (
    <div className="flex h-dvh min-h-0 flex-col">
      <header className="flex h-14 shrink-0 items-center gap-2 border-b border-line/70 px-3 sm:px-5">
        <Button variant="ghost" size="icon-sm" className="lg:hidden" onClick={openNav} aria-label="Open navigation">
          <Menu />
        </Button>
        <div className="min-w-0 flex-1">
          {t ? (
            <h1 className="truncate text-[15.5px] font-semibold" title={t.name}>
              {t.name}
            </h1>
          ) : (
            <Skeleton className="h-5 w-56" />
          )}
        </div>
        {t && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Chat options">
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent className="w-52">
              <DropdownMenuItem onSelect={() => setEditing(true)}>
                <Pencil /> Rename or edit
              </DropdownMenuItem>
              {agent && (
                <DropdownMenuItem onSelect={() => navigate(`/agents/${agent.id}`)}>
                  <AgentMark id={agent.id} name={agent.name} size="sm" /> Open {agent.name}
                </DropdownMenuItem>
              )}
              <DropdownMenuSeparator />
              <DropdownMenuItem destructive disabled={!!active} onSelect={() => setConfirming(true)}>
                <Trash2 /> Delete chat
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </header>

      <div ref={containerRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
        <div ref={contentRef} className="mx-auto w-full max-w-[768px] px-4 pt-8 pb-10 sm:px-6">
          {task.isError ? (
            <ErrorState error={task.error} onRetry={() => void task.refetch()} />
          ) : thread.isPending || task.isPending ? (
            <ThreadSkeleton />
          ) : thread.isError ? (
            <ErrorState error={thread.error} onRetry={() => void thread.refetch()} />
          ) : (
            <div className="space-y-10">
              {total > turns.length &&
                (limit < MAX_LIMIT ? (
                  <div className="flex justify-center">
                    <Button variant="ghost" size="sm" loading={thread.isFetching && limit > turns.length} onClick={() => setLimit((n) => Math.min(n + PAGE, MAX_LIMIT))}>
                      Show earlier messages
                    </Button>
                  </div>
                ) : (
                  <p className="text-center text-[13.5px] text-fg-2">
                    Older messages are in <Link to="/executions" className="text-accent underline underline-offset-2">Run history</Link>.
                  </p>
                ))}
              {turns.length === 0 && !pendingPrompt && <EmptyThread agent={agent} hasAgent={t?.agent_id !== null} />}
              {turns.map((summary) => (
                <Message key={summary.execution_id} summary={summary} onReuse={(prompt) => setDraft(prompt)} />
              ))}
              {pendingPrompt !== null && <PendingMessage prompt={pendingPrompt} />}
            </div>
          )}
        </div>
      </div>

      <div className="shrink-0 bg-gradient-to-t from-bg from-70% to-transparent">
        <div className="mx-auto w-full max-w-[768px] px-3 pt-1 pb-2 sm:px-6">
          {model?.access === "chatgpt" && <ChatGPTPlanNote />}
          {model?.provider_configured === false && (
            <p className="mb-2 text-center text-[13px] text-st-pending">
              {agent?.provider} isn’t set up on this server, so answers from {agent?.name} will fail.
            </p>
          )}
          <Composer
            value={draft}
            onChange={(value) => {
              setDraft(value);
              if (sendError) setSendError(null);
            }}
            onSubmit={send}
            placeholder={agent ? `Message ${agent.name}` : "Message"}
            blockedReason={blockedReason}
            pending={create.isPending}
            error={sendError}
            autoFocus
            toolbar={
              <AgentPicker
                agents={agents.data ?? []}
                value={agent}
                onChange={changeAgent}
                disabled={update.isPending || !agents.data}
              />
            }
            footnote="Each message is answered on its own: the agent doesn’t see earlier messages."
          />
        </div>
      </div>

      <TaskFormDialog
        open={editing}
        onOpenChange={setEditing}
        task={t}
        pending={update.isPending}
        onSubmit={async (body) => {
          await update.mutateAsync(body);
          toast.success("Chat saved");
          setEditing(false);
        }}
      />
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Delete “${t?.name ?? "chat"}”?`}
        description={`The chat and its ${total} message${total === 1 ? "" : "s"} are deleted permanently.`}
        confirmLabel="Delete chat"
        pending={remove.isPending}
        onConfirm={onDelete}
      />
    </div>
  );
}

function EmptyThread({ agent, hasAgent }: { agent: AgentRead | undefined; hasAgent: boolean }) {
  return (
    <div className="flex flex-col items-center gap-3 py-16 text-center">
      {agent && <AgentMark id={agent.id} name={agent.name} size="lg" />}
      <p className="text-[17px] font-medium">{hasAgent ? "Send the first message" : "Choose an agent to start"}</p>
      <p className="max-w-sm text-fg-2">
        {hasAgent
          ? `${agent?.name ?? "The agent"} answers each message on its own, using its system prompt and settings.`
          : "Pick who answers with the agent button in the message box."}
      </p>
    </div>
  );
}

function ThreadSkeleton() {
  return (
    <div className="space-y-10" aria-busy="true" aria-label="Loading messages">
      {[0, 1].map((i) => (
        <div key={i} className="space-y-5">
          <div className="flex justify-end">
            <Skeleton className="h-11 w-2/3 rounded-lg" />
          </div>
          <div className="flex gap-3">
            <Skeleton className="size-7 rounded-[8px]" />
            <div className="flex-1 space-y-2.5">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-4 w-11/12" />
              <Skeleton className="h-4 w-4/5" />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Keeps a scroll container pinned to the bottom while its content grows (answers arrive and
 * load asynchronously), unless the reader has scrolled up. `pin()` re-pins, e.g. on send.
 */
function useStickToBottom() {
  const containerRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  const toBottom = () => {
    const el = containerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  };

  useLayoutEffect(() => {
    toBottom();
  }, []);

  useEffect(() => {
    const content = contentRef.current;
    if (!content) return;
    const observer = new ResizeObserver(() => {
      if (stick.current) toBottom();
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, []);

  return {
    containerRef,
    contentRef,
    onScroll: () => {
      const el = containerRef.current;
      if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    },
    pin: () => {
      stick.current = true;
      requestAnimationFrame(toBottom);
    },
  };
}
