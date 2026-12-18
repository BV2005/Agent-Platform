/**
 * Types mirroring the backend's Pydantic schemas (app/schemas/*). Keep field names and
 * nullability identical to the API; timestamps arrive as ISO-8601 strings.
 */

// ---------------------------------------------------------------- common (schemas/common.py)
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ErrorBody {
  code: string;
  message: string;
  details?: unknown;
  request_id?: string | null;
}

export interface ErrorResponse {
  error: ErrorBody;
}

// ----------------------------------------------------------------------- enums (models/enums.py)
export const TASK_STATUSES = ["pending", "in_progress", "completed", "failed", "cancelled"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

export const EXECUTION_STATUSES = ["created", "running", "completed", "failed", "cancelled"] as const;
export type ExecutionStatus = (typeof EXECUTION_STATUSES)[number];

/** Executions in these states block a new run and the task's deletion. */
export const ACTIVE_EXECUTION_STATUSES: readonly ExecutionStatus[] = ["created", "running"];

// ------------------------------------------------------------------------ auth (schemas/auth.py)
export interface RegisterRequest {
  email: string;
  password: string;
  full_name?: string | null;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  /** Token lifetime in seconds. */
  expires_in: number;
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

// ------------------------------------------------------------------------ user (schemas/user.py)
export interface UserRead {
  id: number;
  email: string;
  full_name: string | null;
  /** Which server credential runs this user's Anthropic requests. */
  anthropic_auth: AnthropicAuth;
  /** How this user connected OpenAI: their own API key or their ChatGPT plan. Set on the Models page. */
  openai_auth: OpenAIAuth;
  created_at: string;
  updated_at: string;
}

export interface UserUpdate {
  email?: string;
  /** `null` clears the name. */
  full_name?: string | null;
  anthropic_auth?: AnthropicAuth;
}

// ---------------------------------------------------------------------- agent (schemas/agent.py)
/** Runtime parameters. Which keys a model accepts comes from its parameter rules. */
export interface AgentConfig {
  max_tokens?: number | null;
  [parameter: string]: ParameterValue | null | undefined;
}

export interface AgentCreate {
  name: string;
  description?: string | null;
  provider: string;
  model: string;
  system_prompt?: string | null;
  config: AgentConfig;
}

export type AgentUpdate = Partial<AgentCreate> & {
  /** The agent's updated_at as loaded; the server refuses (409) if it has changed since. */
  expected_updated_at?: string;
};

export interface AgentRead {
  id: number;
  user_id: number;
  name: string;
  description: string | null;
  provider: string;
  model: string;
  system_prompt: string | null;
  config: AgentConfig;
  created_at: string;
  updated_at: string;
}

// ------------------------------------------------------------------------ task (schemas/task.py)
export interface TaskCreate {
  name: string;
  description?: string | null;
  agent_id?: number | null;
}

/** Task status is read-only: executions set it. */
export type TaskUpdate = Partial<TaskCreate>;

export interface TaskRead {
  id: number;
  user_id: number;
  agent_id: number | null;
  name: string;
  description: string | null;
  status: TaskStatus;
  created_at: string;
  updated_at: string;
}

// -------------------------------------------------------------- execution (schemas/execution.py)
export interface Conversation {
  input_prompt: string;
  output_prompt: string;
}

export interface ExecutionContext {
  execution_id: number;
  conversation_history: Conversation[];
}

export interface ExecutionError {
  code: string;
  message: string;
  error_type?: string | null;
  retryable?: boolean | null;
  details?: Record<string, unknown> | null;
}

export interface AgentSnapshot {
  name: string;
  description?: string | null;
  provider: string;
  model: string;
  system_prompt?: string | null;
  config: AgentConfig;
}

export interface ExecutionCreate {
  input_prompt: string;
}

export interface ExecutionRead {
  execution_id: number;
  task_id: number;
  agent_id: number | null;
  agent_config: AgentSnapshot;
  input_prompt: string;
  status: ExecutionStatus;
  final_output: string | null;
  error: ExecutionError | null;
  execution_context: ExecutionContext | null;
  input_tokens: number | null;
  output_tokens: number | null;
  stop_reason: string | null;
  response_model: string | null;
  provider_request_id: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** One execution in a list: no prompt, output, agent snapshot or context (get the execution for those). */
export interface ExecutionSummary {
  execution_id: number;
  task_id: number;
  task_name: string;
  agent_id: number | null;
  agent_name: string | null;
  model: string | null;
  status: ExecutionStatus;
  /** The first 200 characters of the input prompt. */
  input_preview: string;
  error: ExecutionError | null;
  input_tokens: number | null;
  output_tokens: number | null;
  stop_reason: string | null;
  response_model: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** A page of execution summaries, newest first. `status_counts` ignores the status filter. */
export interface ExecutionPage extends Page<ExecutionSummary> {
  status_counts: Record<ExecutionStatus, number>;
}

export interface ExecutionListParams extends PageParams {
  status?: readonly ExecutionStatus[];
}

// ---------------------------------------------------------------------- model (schemas/model.py)
export type AnthropicAuth = "api_key" | "console";
export type OpenAIAuth = "api_key" | "chatgpt";
export type Credential = "api_key" | "console" | "chatgpt";
export type ParameterType = "integer" | "number" | "string" | "string_list" | "choice" | "boolean";
export type ParameterValue = number | string | boolean | string[];

/** What one agent config parameter may hold for a model, and where it goes in the request. */
export interface ParameterRule {
  type: ParameterType;
  min?: number | null;
  max?: number | null;
  choices?: string[] | null;
  max_items?: number | null;
  /** Dotted path in the provider request body, e.g. "output_config.effort". */
  send_as?: string | null;
}

export interface ModelRead {
  id: number;
  provider: string;
  model: string;
  display_name: string | null;
  context_window: number | null;
  max_output_tokens: number | null;
  supports_tools: boolean | null;
  supports_vision: boolean | null;
  /** Capability tree from the provider's models API; empty for manual models. */
  capabilities: Record<string, unknown>;
  /** Agent config parameters the model accepts. max_tokens needs no rule. */
  parameters: Record<string, ParameterRule>;
  source: "manual" | "discovered";
  /** api: reached through the provider's API; chatgpt: runs on the user's ChatGPT plan. */
  access: "api" | "chatgpt";
  synced_at: string | null;
  created_at: string;
  updated_at: string;
  agents_using: number;
  provider_configured: boolean;
}

export interface ModelUpdate {
  display_name?: string | null;
  context_window?: number | null;
  max_output_tokens?: number | null;
  supports_tools?: boolean | null;
  supports_vision?: boolean | null;
  parameters?: Record<string, ParameterRule>;
}

export interface SyncResult {
  provider: string;
  added: number;
  updated: number;
  models: ModelRead[];
}

// ------------------------------------------------------ providers (schemas/connection.py)
export type ConnectionMethod = "api_key" | "chatgpt";
/** expired: signed in with ChatGPT before, but that sign-in stopped working. */
export type ConnectionState = "not_connected" | "connected" | "expired";

export interface ProviderStatus {
  name: "openai";
  label: string;
  /** Whether this server can store connections (TOKEN_ENCRYPTION_KEY is set). */
  available: boolean;
  state: ConnectionState;
  method: ConnectionMethod | null;
  /** Last 4 characters of the saved API key. */
  key_hint: string | null;
  account_email: string | null;
  sign_in: { state: "idle" | "pending" | "failed"; message: string | null };
  /** Your agents on this provider: they stop working if you disconnect. */
  agents: Array<{ id: number; name: string; model: string }>;
}

// -------------------------------------------------------------------- health (api/v1/health.py)
export interface HealthResponse {
  status: string;
  version: string;
  environment: string;
}

// ------------------------------------------------------------------------------- list queries
export interface PageParams {
  limit?: number;
  offset?: number;
}

export interface TaskListParams extends PageParams {
  status?: TaskStatus;
  agent_id?: number;
}
