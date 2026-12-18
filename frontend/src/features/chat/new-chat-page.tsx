import { Bot, Menu, Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { AgentMark } from "@/components/chat/agent-mark";
import { useOpenNav } from "@/components/layout/app-shell";
import { EmptyState, ErrorState, errorMessage } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAllAgents } from "@/features/agents/api";
import { lastAgent, rememberAgent, useStartChat } from "@/features/chat/api";
import { AgentPicker } from "@/features/chat/agent-picker";
import type { ChatLocationState } from "@/features/chat/chat-page";
import { ChatGPTPlanNote } from "@/features/providers/plan-note";
import { Composer } from "@/features/chat/composer";
import { findModel, useModels } from "@/features/models/api";
import { useAuth } from "@/lib/auth/auth-context";
import { cn } from "@/lib/utils/cn";
import type { AgentRead } from "@/types/api";

const ROSTER = 6;

/** Home: choose who answers, write the first message, and the chat is created on send. */
export function NewChatPage() {
  const navigate = useNavigate();
  const openNav = useOpenNav();
  const { user } = useAuth();
  const agents = useAllAgents();
  const models = useModels();
  const start = useStartChat();
  const [params] = useSearchParams();
  // ?agent=N (from an agent's page) preselects that agent; otherwise the last one used.
  const [chosenId, setChosenId] = useState<number | null>(() => Number(params.get("agent")) || lastAgent());
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);

  const list = agents.data ?? [];
  const agent: AgentRead | undefined = list.find((a) => a.id === chosenId) ?? list[0];
  const model = agent ? findModel(models.data, agent.provider, agent.model) : undefined;
  // The roster shows recent agents; the chosen one is always visible even if it's older.
  const roster = agent && !list.slice(0, ROSTER).includes(agent) ? [...list.slice(0, ROSTER - 1), agent] : list.slice(0, ROSTER);

  const choose = (next: AgentRead) => {
    setChosenId(next.id);
    rememberAgent(next.id);
  };

  const send = () => {
    if (!agent) return;
    const prompt = draft;
    setError(null);
    start.mutate(
      { agentId: agent.id, prompt },
      {
        onSuccess: ({ task, sendError }) => {
          rememberAgent(agent.id);
          const state: ChatLocationState | undefined = sendError ? { draft: prompt, error: errorMessage(sendError) } : undefined;
          navigate(`/tasks/${task.id}`, { state });
        },
        onError: (err) => setError(errorMessage(err)),
      },
    );
  };

  const firstName = user?.full_name?.trim().split(/\s+/)[0];

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex h-14 shrink-0 items-center px-3 lg:hidden">
        <Button variant="ghost" size="icon-sm" onClick={openNav} aria-label="Open navigation">
          <Menu />
        </Button>
      </header>
      <main className="mx-auto flex w-full max-w-[768px] flex-1 flex-col justify-center px-4 pt-6 pb-[12vh] sm:px-6">
        {agents.isPending ? (
          <div className="space-y-6" aria-busy="true" aria-label="Loading agents">
            <Skeleton className="h-10 w-72" />
            <Skeleton className="h-36 w-full rounded-xl" />
          </div>
        ) : agents.isError ? (
          <ErrorState error={agents.error} onRetry={() => void agents.refetch()} />
        ) : list.length === 0 ? (
          <EmptyState
            icon={Bot}
            title="Create an agent to start chatting"
            description="An agent is a model with your system prompt and settings. Make one, then come back here to talk to it."
            action={
              <Button variant="primary" asChild>
                <Link to="/agents/new">
                  <Plus /> New agent
                </Link>
              </Button>
            }
          />
        ) : (
          <>
            <h1 className="mb-7 text-[34px] leading-[1.1] font-semibold text-balance [font-stretch:85%] sm:text-[40px]">
              {firstName ? `What’s next, ${firstName}?` : "What’s next?"}
            </h1>

            <fieldset className="mb-4">
              <legend className="mb-2.5 text-[13.5px] text-fg-2">Who answers</legend>
              <div className="flex flex-wrap gap-2">
                {roster.map((a) => {
                  const selected = a.id === agent?.id;
                  return (
                    <button
                      key={a.id}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => choose(a)}
                      className={cn(
                        "flex h-11 max-w-[15rem] items-center gap-2.5 rounded-full border py-1 pr-4 pl-1.5 text-left transition-colors",
                        selected ? "border-fg/70 bg-surface" : "border-line hover:border-line-strong hover:bg-surface/60",
                      )}
                    >
                      <AgentMark id={a.id} name={a.name} className="rounded-full" />
                      <span className="min-w-0">
                        <span className="block truncate text-[14px] leading-tight font-medium">{a.name}</span>
                        <span className="block truncate text-[12px] leading-tight text-fg-3">{a.model}</span>
                      </span>
                    </button>
                  );
                })}
              </div>
            </fieldset>

            {model?.access === "chatgpt" && <ChatGPTPlanNote />}
            {model?.provider_configured === false && (
              <p className="mb-2 text-[13px] text-st-pending">
                {agent?.provider} isn’t set up on this server, so answers from {agent?.name} will fail.
              </p>
            )}
            <Composer
              value={draft}
              onChange={(value) => {
                setDraft(value);
                if (error) setError(null);
              }}
              onSubmit={send}
              placeholder={agent ? `Message ${agent.name}` : "Message"}
              pending={start.isPending}
              error={error}
              autoFocus
              toolbar={<AgentPicker agents={list} value={agent} onChange={choose} />}
              footnote="Sending starts a new chat, named from your message."
            />
          </>
        )}
      </main>
    </div>
  );
}
