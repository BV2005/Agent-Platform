import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { setUnauthorizedHandler } from "@/lib/api/client";
import { authApi, usersApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import { tokenStore, type StoredSession } from "@/lib/auth/token-store";
import type { LoginRequest, UserRead } from "@/types/api";

interface AuthState {
  session: StoredSession | null;
  user: UserRead | undefined;
  /** True while a stored token's user is being loaded. */
  loadingUser: boolean;
  login: (credentials: LoginRequest) => Promise<void>;
  logout: () => Promise<void>;
  /** Drop the session locally (after account deletion, password change). */
  endSession: (message?: string) => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [session, setSession] = useState<StoredSession | null>(() => tokenStore.get());

  useEffect(() => tokenStore.subscribe(setSession), []);

  const endSession = useCallback(
    (message?: string) => {
      tokenStore.clear();
      queryClient.clear();
      if (message) toast.info(message);
    },
    [queryClient],
  );

  // A 401 from any request means the token was revoked or expired server-side.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      queryClient.clear();
      toast.info("Your session has ended. Sign in again.");
    });
    return () => setUnauthorizedHandler(null);
  }, [queryClient]);

  // Tokens are short-lived and cannot be refreshed: sign out when this one expires.
  useEffect(() => {
    if (!session) return;
    const remaining = session.expiresAt - Date.now();
    const timer = window.setTimeout(() => endSession("Your session expired. Sign in again."), Math.max(0, remaining));
    return () => window.clearTimeout(timer);
  }, [session, endSession]);

  const userQuery = useQuery({
    queryKey: queryKeys.me,
    queryFn: ({ signal }) => usersApi.me(signal),
    enabled: session !== null,
    staleTime: 60_000,
  });

  const login = useCallback(
    async (credentials: LoginRequest) => {
      const token = await authApi.login(credentials);
      queryClient.clear();
      tokenStore.set(token.access_token, token.expires_in);
    },
    [queryClient],
  );

  const logout = useCallback(async () => {
    try {
      await authApi.logout(); // revokes the token server-side
    } catch {
      // Already invalid; signing out locally is enough.
    }
    endSession();
  }, [endSession]);

  const value = useMemo<AuthState>(
    () => ({
      session,
      user: userQuery.data,
      loadingUser: session !== null && userQuery.isPending,
      login,
      logout,
      endSession,
    }),
    [session, userQuery.data, userQuery.isPending, login, logout, endSession],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>.");
  return ctx;
}
