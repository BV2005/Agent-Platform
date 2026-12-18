import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { providersApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import type { ProviderStatus } from "@/types/api";

export const MANAGE_USAGE_URL = "https://chatgpt.com/settings/usage";

// Whether this browser has shown a user the one-time "You're using your ChatGPT plan" notice.
const seenKey = (userId: number) => `agent-platform.chatgpt-notice.${userId}`;
export const hasSeenChatGPTNotice = (userId: number) => localStorage.getItem(seenKey(userId)) === "1";
export const markChatGPTNoticeSeen = (userId: number) => localStorage.setItem(seenKey(userId), "1");

/** The providers you can connect and your connection to each. Polls every 2 s while a ChatGPT sign-in tab is open. */
export function useProviders() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.providers,
    queryFn: ({ signal }) => providersApi.list(signal),
    refetchInterval: (q) => (q.state.data?.some((p) => p.sign_in.state === "pending") ? 2_000 : false),
  });
  // A sign-in finishing in the other tab changes the connection (seen by the poll above): the
  // models it retrieved, and the user's connection method, are then stale.
  const connections = query.data?.map((p) => `${p.name}:${p.state}:${p.method}`).join("|");
  const previous = useRef(connections);
  useEffect(() => {
    if (previous.current !== undefined && connections !== previous.current) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.models });
      void queryClient.invalidateQueries({ queryKey: queryKeys.me });
    }
    previous.current = connections;
  }, [connections, queryClient]);
  return query;
}

export function useProvider(name: string | undefined): ProviderStatus | undefined {
  return useProviders().data?.find((p) => p.name === name);
}

/** Connection changes change which models are listed: refetch both after each one. */
function useConnectionMutation<TArgs, TResult>(fn: (args: TArgs) => Promise<TResult>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.providers });
      void queryClient.invalidateQueries({ queryKey: queryKeys.models });
      void queryClient.invalidateQueries({ queryKey: queryKeys.me });
    },
  });
}

export const useSaveApiKey = () =>
  useConnectionMutation(({ provider, apiKey }: { provider: string; apiKey: string }) => providersApi.saveApiKey(provider, apiKey));
export const useStartSignIn = () => useConnectionMutation((provider: string) => providersApi.signIn(provider));
export const useSyncProvider = () => useConnectionMutation((provider: string) => providersApi.sync(provider));
export const useDisconnect = () => useConnectionMutation((provider: string) => providersApi.disconnect(provider));

/** One line on how a provider is connected, e.g. "API key ending 9876". */
export function connectionSummary(p: ProviderStatus): string {
  if (p.state === "not_connected") return "Not connected";
  if (p.method === "chatgpt") {
    const who = p.account_email ?? "ChatGPT account";
    return p.state === "expired" ? `ChatGPT sign-in expired (${who})` : `ChatGPT plan, ${who}`;
  }
  return p.key_hint ? `API key ending ${p.key_hint}` : "API key";
}
