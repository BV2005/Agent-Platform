/**
 * Access-token storage. The backend issues a short-lived bearer token (no refresh endpoint), so
 * we keep it in sessionStorage: it survives reloads but not a closed tab, and is dropped once
 * expired.
 */

const KEY = "agent-platform.session";

export interface StoredSession {
  accessToken: string;
  /** Epoch milliseconds. */
  expiresAt: number;
}

type Listener = (session: StoredSession | null) => void;
const listeners = new Set<Listener>();

function read(): StoredSession | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredSession;
    if (typeof parsed.accessToken !== "string" || typeof parsed.expiresAt !== "number") return null;
    return parsed;
  } catch {
    return null;
  }
}

export const tokenStore = {
  get(): StoredSession | null {
    const session = read();
    if (session && session.expiresAt <= Date.now()) {
      tokenStore.clear();
      return null;
    }
    return session;
  },

  set(accessToken: string, expiresInSeconds: number): void {
    const session = { accessToken, expiresAt: Date.now() + expiresInSeconds * 1000 };
    sessionStorage.setItem(KEY, JSON.stringify(session));
    listeners.forEach((listener) => listener(session));
  },

  clear(): void {
    if (sessionStorage.getItem(KEY) === null) return;
    sessionStorage.removeItem(KEY);
    listeners.forEach((listener) => listener(null));
  },

  subscribe(listener: Listener): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
};
