import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ACTIVE_POLL_MS, isActive } from "@/features/executions/api";
import { executionsApi, tasksApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import type { ExecutionRead, TaskRead } from "@/types/api";

/**
 * One message's full prompt and answer. The thread list only carries summaries (a 200-character
 * prompt preview, no output), so each visible message loads its execution once. A finished run
 * never changes, so it is cached for good; an active one polls until it finishes.
 */
export function useMessage(executionId: number) {
  return useQuery({
    queryKey: queryKeys.executions.detail(executionId),
    queryFn: ({ signal }) => executionsApi.get(executionId, signal),
    staleTime: (query) => (query.state.data && !isActive(query.state.data.status) ? Infinity : 0),
    refetchInterval: (query) => (query.state.data && isActive(query.state.data.status) ? ACTIVE_POLL_MS : false),
  });
}

const CHAT_NAME_MAX = 60; // TaskName allows 200; the chat list shows about this much

/** A chat's name from its first prompt: the first line, whitespace collapsed, trimmed to fit. */
export function chatNameFrom(prompt: string): string {
  const firstLine = prompt.trim().split(/\r?\n/).find((line) => line.trim()) ?? "New chat";
  const words = firstLine.replace(/\s+/g, " ").trim();
  if (words.length <= CHAT_NAME_MAX) return words;
  const cut = words.slice(0, CHAT_NAME_MAX);
  const lastSpace = cut.lastIndexOf(" ");
  return `${(lastSpace > 30 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}

export interface StartChatResult {
  task: TaskRead;
  execution: ExecutionRead | null;
  /** Set when the chat was created but its first message could not be sent. */
  sendError: unknown;
}

/** New chat = a task (named from the prompt, using the chosen agent) plus its first run. */
export function useStartChat() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ agentId, prompt }: { agentId: number; prompt: string }): Promise<StartChatResult> => {
      const task = await tasksApi.create({ name: chatNameFrom(prompt), agent_id: agentId });
      try {
        const execution = await executionsApi.create(task.id, { input_prompt: prompt });
        return { task, execution, sendError: null };
      } catch (sendError) {
        return { task, execution: null, sendError };
      }
    },
    onSuccess: ({ task, execution }) => {
      qc.setQueryData(queryKeys.tasks.detail(task.id), task);
      if (execution) qc.setQueryData(queryKeys.executions.detail(execution.execution_id), execution);
      return Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.tasks.all }),
        qc.invalidateQueries({ queryKey: queryKeys.executions.all }),
        qc.invalidateQueries({ queryKey: queryKeys.agents.all }),
      ]);
    },
  });
}

const LAST_AGENT_KEY = "agent-platform.last-agent";

export function rememberAgent(id: number): void {
  localStorage.setItem(LAST_AGENT_KEY, String(id));
}

export function lastAgent(): number | null {
  const value = Number(localStorage.getItem(LAST_AGENT_KEY));
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}
