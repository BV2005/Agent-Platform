/** One function per backend operation. Components never build URLs themselves. */
import { api } from "@/lib/api/client";
import type {
  AgentCreate,
  AgentRead,
  AgentUpdate,
  ChangePasswordRequest,
  ExecutionCreate,
  ExecutionListParams,
  ExecutionPage,
  ExecutionRead,
  HealthResponse,
  LoginRequest,
  ModelRead,
  ModelUpdate,
  ProviderStatus,
  SyncResult,
  Page,
  PageParams,
  RegisterRequest,
  TaskCreate,
  TaskListParams,
  TaskRead,
  TaskUpdate,
  TokenResponse,
  UserRead,
  UserUpdate,
} from "@/types/api";

export const healthApi = {
  ready: (signal?: AbortSignal) => api.get<HealthResponse>("/health/ready", { anonymous: true, signal }),
};

export const authApi = {
  register: (body: RegisterRequest) => api.post<UserRead>("/auth/register", body, { anonymous: true }),
  login: (body: LoginRequest) => api.post<TokenResponse>("/auth/login", body, { anonymous: true }),
  logout: () => api.post<void>("/auth/logout"),
};

export const usersApi = {
  me: (signal?: AbortSignal) => api.get<UserRead>("/users/me", { signal }),
  update: (body: UserUpdate) => api.patch<UserRead>("/users/me", body),
  remove: () => api.delete("/users/me"),
  changePassword: (body: ChangePasswordRequest) => api.post<void>("/users/me/password", body),
};

export const agentsApi = {
  list: (params: PageParams, signal?: AbortSignal) =>
    api.get<Page<AgentRead>>("/agents", { query: { ...params }, signal }),
  get: (id: number, signal?: AbortSignal) => api.get<AgentRead>(`/agents/${id}`, { signal }),
  create: (body: AgentCreate) => api.post<AgentRead>("/agents", body),
  update: (id: number, body: AgentUpdate) => api.patch<AgentRead>(`/agents/${id}`, body),
  remove: (id: number) => api.delete(`/agents/${id}`),
  tasks: (id: number, params: TaskListParams, signal?: AbortSignal) =>
    api.get<Page<TaskRead>>(`/agents/${id}/tasks`, { query: { ...params }, signal }),
};

export const tasksApi = {
  list: (params: TaskListParams, signal?: AbortSignal) =>
    api.get<Page<TaskRead>>("/tasks", { query: { ...params }, signal }),
  get: (id: number, signal?: AbortSignal) => api.get<TaskRead>(`/tasks/${id}`, { signal }),
  create: (body: TaskCreate) => api.post<TaskRead>("/tasks", body),
  update: (id: number, body: TaskUpdate) => api.patch<TaskRead>(`/tasks/${id}`, body),
  remove: (id: number) => api.delete(`/tasks/${id}`),
};

export const executionsApi = {
  list: (params: ExecutionListParams, signal?: AbortSignal) =>
    api.get<ExecutionPage>("/executions", { query: { ...params }, signal }),
  listForTask: (taskId: number, params: PageParams, signal?: AbortSignal) =>
    api.get<ExecutionPage>(`/tasks/${taskId}/executions`, { query: { ...params }, signal }),
  get: (id: number, signal?: AbortSignal) => api.get<ExecutionRead>(`/executions/${id}`, { signal }),
  create: (taskId: number, body: ExecutionCreate) =>
    api.post<ExecutionRead>(`/tasks/${taskId}/executions`, body),
};

export const modelsApi = {
  list: (signal?: AbortSignal) => api.get<ModelRead[]>("/models", { signal }),
  update: (id: number, body: ModelUpdate) => api.patch<ModelRead>(`/models/${id}`, body),
  remove: (id: number) => api.delete<void>(`/models/${id}`),
};

export const providersApi = {
  list: (signal?: AbortSignal) => api.get<ProviderStatus[]>("/providers", { signal }),
  saveApiKey: (provider: string, apiKey: string) =>
    api.put<ProviderStatus>(`/providers/${provider}/api-key`, { api_key: apiKey }),
  signIn: (provider: string) => api.post<{ authorize_url: string }>(`/providers/${provider}/sign-in`, {}),
  sync: (provider: string) => api.post<SyncResult>(`/providers/${provider}/sync`, {}),
  disconnect: (provider: string) => api.delete<void>(`/providers/${provider}/connection`),
};
