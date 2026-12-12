import { useQuery } from "@tanstack/react-query";
import { Bot, Boxes, History, LogOut, MessagesSquare, Moon, Search, Settings, SquarePen, Sun } from "lucide-react";
import { useMemo, useState } from "react";
import { NavLink, useNavigate } from "react-router-dom";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { useTasks } from "@/features/tasks/api";
import { healthApi } from "@/lib/api/endpoints";
import { queryKeys } from "@/lib/api/query-keys";
import { useAuth } from "@/lib/auth/auth-context";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils/cn";
import type { TaskRead } from "@/types/api";

const NAV = [
  { to: "/agents", label: "Agents", icon: Bot },
  { to: "/models", label: "Models", icon: Boxes },
  { to: "/executions", label: "Run history", icon: History },
] as const;

const RECENT_CHATS = 50;

export function Brand() {
  return (
    <div className="flex items-center gap-2.5">
      <span aria-hidden className="flex size-7 items-center justify-center rounded-[8px] bg-fg text-[12px] font-semibold text-bg">
        Ap
      </span>
      <span className="text-[15px] font-semibold [font-stretch:90%]">Agent Platform</span>
    </div>
  );
}

function initials(name: string | null | undefined, email: string | undefined): string {
  const source = name?.trim() || email || "?";
  const parts = source.split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts[1]?.[0] ?? "")).toUpperCase();
}

/** Recent chats (tasks), most recently active first, grouped by day. */
function ChatList({ onNavigate }: { onNavigate?: () => void }) {
  const [query, setQuery] = useState("");
  // Poll only while some chat has an answer in progress, so its live dot clears.
  const tasks = useTasks({ limit: RECENT_CHATS, offset: 0 }, { pollWhileLive: 3_000 });

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const items = (tasks.data?.items ?? [])
      .filter((t) => !needle || t.name.toLowerCase().includes(needle))
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    return groupByDay(items);
  }, [tasks.data, query]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="px-3 pb-2">
        <label className="relative block">
          <span className="sr-only">Search chats</span>
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-fg-3" aria-hidden />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search chats"
            className="h-8 w-full rounded-sm border border-transparent bg-raised/70 pr-2 pl-8 text-[13.5px] placeholder:text-fg-3 hover:border-line focus-visible:border-accent focus-visible:bg-surface focus-visible:outline-none"
          />
        </label>
      </div>
      <nav aria-label="Chats" className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        {tasks.isPending ? (
          <div className="space-y-2 px-1 pt-2" aria-busy="true" aria-label="Loading chats">
            {[70, 85, 60, 78].map((w) => (
              <div key={w} style={{ width: `${w}%` }}>
                <Skeleton className="h-4" />
              </div>
            ))}
          </div>
        ) : tasks.isError ? (
          <p className="px-2 pt-2 text-[13px] text-fg-2">Couldn’t load your chats.</p>
        ) : groups.length === 0 ? (
          <p className="px-2 pt-2 text-[13px] text-fg-2">{query ? "No chats match." : "Your chats will appear here."}</p>
        ) : (
          groups.map(([label, items]) => (
            <section key={label} className="mt-3 first:mt-1">
              <h2 className="px-2 pb-1 text-[12.5px] font-medium text-fg-3">{label}</h2>
              <ul>
                {items.map((task) => (
                  <li key={task.id}>
                    <NavLink
                      to={`/tasks/${task.id}`}
                      onClick={onNavigate}
                      className={({ isActive }) =>
                        cn(
                          "flex h-8 items-center gap-2 rounded-sm px-2 text-[13.5px] transition-colors",
                          isActive ? "bg-raised font-medium text-fg" : "text-fg-2 hover:bg-raised/60 hover:text-fg",
                        )
                      }
                    >
                      <span className="min-w-0 flex-1 truncate">{task.name}</span>
                      {task.status === "in_progress" && (
                        <span className="size-1.5 shrink-0 animate-pulse-dot rounded-full bg-st-running" role="img" aria-label="Answer in progress" />
                      )}
                      {task.status === "failed" && <span className="size-1.5 shrink-0 rounded-full bg-st-failed" role="img" aria-label="Last message failed" />}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </section>
          ))
        )}
        {tasks.data && tasks.data.total > RECENT_CHATS && (
          <NavLink to="/tasks" onClick={onNavigate} className="mt-2 block px-2 py-1.5 text-[13px] text-fg-2 hover:text-fg">
            All {tasks.data.total} chats
          </NavLink>
        )}
      </nav>
    </div>
  );
}

function groupByDay(items: TaskRead[]): Array<[string, TaskRead[]]> {
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const day = 86_400_000;
  const buckets: Array<[string, number, TaskRead[]]> = [
    ["Today", startOfToday.getTime(), []],
    ["Yesterday", startOfToday.getTime() - day, []],
    ["Previous 7 days", startOfToday.getTime() - 7 * day, []],
    ["Older", -Infinity, []],
  ];
  for (const item of items) {
    const at = new Date(item.updated_at).getTime();
    buckets.find(([, since]) => at >= since)![2].push(item);
  }
  return buckets.filter(([, , list]) => list.length > 0).map(([label, , list]) => [label, list]);
}

function ApiHealth() {
  const health = useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) => healthApi.ready(signal),
    refetchInterval: 30_000,
    retry: false,
  });
  if (!health.isError) return null; // only worth space when something is wrong
  return (
    <p role="status" className="mx-2 mb-1 flex items-center gap-2 rounded-sm bg-st-failed/10 px-2.5 py-1.5 text-[12.5px] text-st-failed">
      <span aria-hidden className="size-1.5 rounded-full bg-st-failed" />
      Can’t reach the server
    </p>
  );
}

function UserMenu() {
  const { user, logout } = useAuth();
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger className="flex w-full items-center gap-2.5 rounded-sm p-2 text-left transition-colors hover:bg-raised data-[state=open]:bg-raised">
        <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-fg/[0.08] text-[12px] font-semibold">
          {initials(user?.full_name, user?.email)}
        </span>
        <span className="min-w-0">
          <span className="block truncate text-[13.5px] font-medium">{user?.full_name || "Your account"}</span>
          <span className="block truncate text-[12.5px] text-fg-3">{user?.email ?? "…"}</span>
        </span>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="w-60">
        <DropdownMenuLabel>Signed in as {user?.email}</DropdownMenuLabel>
        <DropdownMenuItem onSelect={() => navigate("/settings")}>
          <Settings /> Settings
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={toggle}>
          {theme === "dark" ? <Sun /> : <Moon />} {theme === "dark" ? "Light theme" : "Dark theme"}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => void logout()}>
          <LogOut /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center px-4">
        <Brand />
      </div>
      <div className="space-y-0.5 px-3 pb-3">
        <NavLink
          to="/"
          end
          onClick={onNavigate}
          className="flex h-9 items-center gap-2.5 rounded-sm border border-line bg-surface px-2.5 text-[13.5px] font-medium transition-colors hover:border-line-strong"
        >
          <SquarePen className="size-4 text-accent" aria-hidden />
          New chat
        </NavLink>
      </div>
      <ChatList onNavigate={onNavigate} />
      <nav aria-label="Main" className="space-y-0.5 border-t border-line px-3 py-2.5">
        {[{ to: "/tasks", label: "All chats", icon: MessagesSquare }, ...NAV].map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === "/tasks"}
            onClick={onNavigate}
            className={({ isActive }) =>
              cn(
                "flex h-8 items-center gap-2.5 rounded-sm px-2 text-[13.5px] transition-colors",
                isActive ? "bg-raised font-medium text-fg" : "text-fg-2 hover:bg-raised/60 hover:text-fg",
              )
            }
          >
            <Icon className="size-4" aria-hidden />
            {label}
          </NavLink>
        ))}
      </nav>
      <div className="border-t border-line p-2">
        <ApiHealth />
        <UserMenu />
      </div>
    </div>
  );
}
