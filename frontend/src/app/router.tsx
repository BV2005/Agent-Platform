import { FileQuestion, Loader2 } from "lucide-react";
import { lazy, Suspense, type ComponentType, type ReactNode } from "react";
import { createBrowserRouter, Link, Navigate, Outlet, useLocation, useParams } from "react-router-dom";

import { AppShell, PageBody, TopBar } from "@/components/layout/app-shell";
import { EmptyState } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { RegisterPage, SignInPage } from "@/features/auth/auth-pages";
import { ChatPage } from "@/features/chat/chat-page";
import { NewChatPage } from "@/features/chat/new-chat-page";
import { useAuth } from "@/lib/auth/auth-context";
import { parseId } from "@/lib/utils/route";

// The chat screens load with the app; everything else loads when first opened.
function page<K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) {
  const Lazy = lazy(async (): Promise<{ default: ComponentType }> => ({ default: (await load())[name] }));
  return function LazyPage() {
    return (
      <Suspense
        fallback={
          <div className="flex flex-1 items-center justify-center py-24 text-fg-3" aria-busy="true">
            <Loader2 className="size-4 animate-spin" aria-label="Loading" />
          </div>
        }
      >
        <Lazy />
      </Suspense>
    );
  };
}

const AgentsListPage = page(() => import("@/features/agents/agents-list-page"), "AgentsListPage");
const AgentDetailPage = page(() => import("@/features/agents/agent-detail-page"), "AgentDetailPage");
const NewAgentPage = page(() => import("@/features/agents/agent-editor-page"), "NewAgentPage");
const EditAgentPage = page(() => import("@/features/agents/agent-editor-page"), "EditAgentPage");
const TasksListPage = page(() => import("@/features/tasks/tasks-list-page"), "TasksListPage");
const ExecutionsPage = page(() => import("@/features/executions/executions-page"), "ExecutionsPage");
const ExecutionDetailPage = page(() => import("@/features/executions/execution-detail-page"), "ExecutionDetailPage");
const ModelsPage = page(() => import("@/features/models/models-page"), "ModelsPage");
const DisconnectProviderPage = page(() => import("@/features/providers/disconnect-page"), "DisconnectProviderPage");
const SettingsPage = page(() => import("@/features/settings/settings-page"), "SettingsPage");

function RequireAuth() {
  const { session, user, loadingUser } = useAuth();
  const location = useLocation();
  if (!session) return <Navigate to="/sign-in" replace state={{ from: location.pathname + location.search }} />;
  if (loadingUser && !user) {
    return (
      <div className="flex h-full items-center justify-center text-fg-3" aria-busy="true">
        <Loader2 className="size-4 animate-spin" aria-label="Loading" />
      </div>
    );
  }
  return <Outlet />;
}

function GuestOnly() {
  const { session } = useAuth();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/";
  return session ? <Navigate to={from} replace /> : <Outlet />;
}

/** Renders the page only for a positive integer id param. */
function WithId({ param, children }: { param: string; children: ReactNode }) {
  const value = useParams()[param];
  return parseId(value) ? children : <NotFoundPage />;
}

function NotFoundPage() {
  return (
    <>
      <TopBar crumbs={[{ label: "Not found" }]} />
      <PageBody>
        <EmptyState
          icon={FileQuestion}
          title="Page not found"
          description="This page doesn't exist or the link is malformed."
          action={<Button asChild><Link to="/">Start a new chat</Link></Button>}
        />
      </PageBody>
    </>
  );
}

export const router = createBrowserRouter([
  {
    element: <GuestOnly />,
    children: [
      { path: "/sign-in", element: <SignInPage /> },
      { path: "/register", element: <RegisterPage /> },
    ],
  },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppShell />,
        children: [
          { index: true, element: <NewChatPage /> },
          { path: "agents", element: <AgentsListPage /> },
          { path: "agents/new", element: <NewAgentPage /> },
          { path: "agents/:agentId", element: <WithId param="agentId"><AgentDetailPage /></WithId> },
          { path: "agents/:agentId/edit", element: <WithId param="agentId"><EditAgentPage /></WithId> },
          { path: "tasks", element: <TasksListPage /> },
          { path: "tasks/:taskId", element: <WithId param="taskId"><ChatPage /></WithId> },
          { path: "executions", element: <ExecutionsPage /> },
          { path: "executions/:executionId", element: <WithId param="executionId"><ExecutionDetailPage /></WithId> },
          { path: "models", element: <ModelsPage /> },
          { path: "models/:provider/disconnect", element: <DisconnectProviderPage /> },
          { path: "settings", element: <SettingsPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
]);
