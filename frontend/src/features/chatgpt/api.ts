import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { chatgptApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";

export const MANAGE_USAGE_URL = "https://chatgpt.com/settings/usage";

// Whether this browser has shown a user the one-time "You're using your ChatGPT plan" notice.
const seenKey = (userId: number) => `agent-platform.chatgpt-notice.${userId}`;
export const hasSeenChatGPTNotice = (userId: number) => localStorage.getItem(seenKey(userId)) === "1";
export const markChatGPTNoticeSeen = (userId: number) => localStorage.setItem(seenKey(userId), "1");

/** Sign in with ChatGPT status. Polls every 2 s while a sign-in tab is open. */
export function useChatGPTStatus(enabled = true) {
  return useQuery({
    queryKey: queryKeys.chatgpt,
    queryFn: ({ signal }) => chatgptApi.status(signal),
    enabled,
    refetchInterval: (query) => (query.state.data?.sign_in.state === "pending" ? 2_000 : false),
  });
}

function useRefreshAfter<T>(fn: () => Promise<T>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.chatgpt });
      // ChatGPT-plan models depend on the sign-in.
      void queryClient.invalidateQueries({ queryKey: queryKeys.models });
    },
  });
}

export const useStartChatGPTSignIn = () => useRefreshAfter(() => chatgptApi.signIn());
export const useDisconnectChatGPT = () => useRefreshAfter(() => chatgptApi.disconnect());
