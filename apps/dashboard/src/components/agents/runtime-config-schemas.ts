/**
 * Per-runtime config field schemas for the AgentForm UI.
 *
 * Every runtime below is implemented in the engine. The schemas mirror
 * the adapters' real `validate_config`: required fields here match what
 * the adapter rejects.
 *
 * Adding a runtime: drop a new entry below. The form picks it up
 * automatically and renders the right inputs.
 */

export type RuntimeFieldKind =
  | "text"
  | "number"
  | "boolean"
  | "select"
  | "json"
  | "kv";

export interface RuntimeFieldOption {
  value: string;
  label: string;
}

export interface RuntimeField {
  key: string;
  label: string;
  kind: RuntimeFieldKind;
  /** Required for submit. Empty string / undefined fails validation. */
  required?: boolean;
  /** Default value populated when the runtime is first selected. */
  default?: string | number | boolean | Record<string, unknown> | unknown[];
  /** Hint text shown below the input. */
  description?: string;
  /** Options for `kind === "select"`. */
  options?: RuntimeFieldOption[];
  /** Placeholder for text/json/number inputs. */
  placeholder?: string;
  /**
   * Show only when this predicate over the current config returns true.
   * Used by api-call to gate `base_url` on `provider === "openai-compat"`.
   */
  visible?: (config: Record<string, unknown>) => boolean;
  /**
   * Shape check for a set value (skipped when empty). Returns an error
   * message, or null when the value is fine. Used by agent to check `tools`.
   */
  validate?: (value: unknown) => string | null;
}

export interface RuntimeConfigSchema {
  /** runtime_id this schema applies to. */
  runtime_id: string;
  fields: RuntimeField[];
}

const API_CALL_PROVIDERS: RuntimeFieldOption[] = [
  { value: "anthropic", label: "Anthropic (Claude)" },
  { value: "openai", label: "OpenAI (GPT-5, o-series)" },
  { value: "glm", label: "Z.AI GLM (no base_url needed)" },
  {
    value: "openrouter",
    label: "OpenRouter (multi-model gateway, no base_url needed)",
  },
  {
    value: "openai-compat",
    label: "OpenAI-compatible custom (Together, llama.cpp, internal proxies, …)",
  },
  { value: "gemini", label: "Google Gemini" },
];

const EFFORT_OPTIONS: RuntimeFieldOption[] = [
  { value: "low", label: "low" },
  { value: "medium", label: "medium" },
  { value: "high", label: "high" },
  { value: "xhigh", label: "xhigh (Opus 4.7)" },
  { value: "max", label: "max (Opus only)" },
];

const isProvider =
  (...wanted: string[]) =>
  (config: Record<string, unknown>): boolean =>
    wanted.includes(String(config.provider ?? "anthropic"));

/** github runtime (#920, #921): show a field only for the ops that take it. */
const forOps =
  (...ops: string[]) =>
  (config: Record<string, unknown>): boolean =>
    ops.includes(String(config.op ?? "read_issue"));

/** agent runtime (#813): providers the adapter's SUPPORTED_PROVIDERS accepts. */
const AGENT_PROVIDERS: RuntimeFieldOption[] = [
  { value: "anthropic", label: "Anthropic (Claude)" },
  { value: "openai", label: "OpenAI" },
  { value: "openrouter", label: "OpenRouter" },
  { value: "gemini", label: "Google Gemini" },
];

/**
 * Mirrors the adapter's ``_prepare_tools``: ``tools`` is a list and every
 * entry is an object with a non-empty string ``runtime_id``.
 */
const validateAgentTools = (value: unknown): string | null => {
  if (!Array.isArray(value)) return "Tools must be a JSON list";
  for (const [i, entry] of value.entries()) {
    const id =
      entry !== null && typeof entry === "object" && !Array.isArray(entry)
        ? (entry as Record<string, unknown>).runtime_id
        : undefined;
    if (typeof id !== "string" || id.trim() === "") {
      return `Tools entry ${i + 1} needs a non-empty runtime_id`;
    }
  }
  return null;
};

const hasBranch = (config: Record<string, unknown>): boolean =>
  typeof config.branch === "string" && config.branch.trim() !== "";

/**
 * Declarative git workspace (#922), shared by every CLI runtime built on the
 * backend's ``_BaseCliAdapter``. No field has a default: an agent that never
 * sets them runs exactly as before, and the backend treats ``false`` / ``""``
 * left behind by a cleared input as unset too.
 */
const GIT_WORKSPACE_FIELDS: RuntimeField[] = [
  {
    key: "workspace",
    label: "Workspace",
    kind: "text",
    placeholder: "repo",
    description:
      "Directory the CLI runs in: absolute, or relative to the project's working directory. Defaults to the project's working directory.",
  },
  {
    key: "branch",
    label: "Branch",
    kind: "text",
    placeholder: "feat/my-change",
    description:
      "Checked out before the CLI runs: an existing branch as is, otherwise created from Base. The run is refused if the workspace has uncommitted changes.",
  },
  {
    key: "base",
    label: "Base branch",
    kind: "text",
    placeholder: "develop",
    description: "Start point for a new Branch (origin/<base> preferred). Defaults to develop.",
    visible: hasBranch,
  },
  {
    key: "push",
    label: "Push after run",
    kind: "boolean",
    description:
      "Push Branch to origin after a successful run. Fast-forward only unless force-with-lease is on. Nothing is pushed if the CLI fails.",
    visible: hasBranch,
  },
  {
    key: "force_with_lease",
    label: "Force with lease",
    kind: "boolean",
    description:
      "Allow replacing a rewritten Branch, but only if origin still points where it did at checkout. Never a plain --force.",
    visible: (config) => hasBranch(config) && config.push === true,
  },
  {
    key: "require_nonempty_diff",
    label: "Require a change",
    kind: "boolean",
    description:
      "Fail the run if it added no commit to Branch (with Push on, uncommitted changes don't count: they wouldn't be pushed). Catches the run that looks green but did nothing.",
    visible: hasBranch,
  },
  {
    key: "append_only",
    label: "Append-only history",
    kind: "boolean",
    description:
      "Fail the run if it amended, rebased or reset commits that were on Branch before it started. Rewriting the run's own new commits is fine.",
    visible: hasBranch,
  },
  {
    key: "ancestry_guard",
    label: "Never drop others' commits",
    kind: "boolean",
    description:
      "Before pushing, fail if origin's Branch has commits this run doesn't, including ones already there at checkout, which force-with-lease can't see.",
    visible: (config) => hasBranch(config) && config.push === true,
  },
  {
    key: "token_env",
    label: "Token env var name",
    kind: "text",
    placeholder: "GH_TOKEN",
    description:
      "Name of the env var (engine, instance or project env) holding the GitHub token for fetch and push. Enter the variable's name, never the token itself.",
  },
];

/**
 * Ordered list of runtime ids the form / Test panel surface in
 * dropdowns. Single source of truth — both ``AgentForm`` and the
 * compare-mode editor in ``AgentTestPanel`` import this so they
 * can't drift if a runtime is added or removed.
 */
export const AGENT_RUNTIME_IDS = [
  "api-call",
  "claude-code",
  "gemini-cli",
  "codex",
  "aider",
  "bash",
  "http",
  "python-func",
  "github",
] as const;

export type AgentRuntimeId = (typeof AGENT_RUNTIME_IDS)[number];

export const RUNTIME_SCHEMAS: Record<string, RuntimeConfigSchema> = {
  "api-call": {
    runtime_id: "api-call",
    fields: [
      {
        key: "provider",
        label: "Provider",
        kind: "select",
        required: true,
        default: "anthropic",
        options: API_CALL_PROVIDERS,
        description:
          "Selects the SDK call path. Each provider reads its own env var for the API key.",
      },
      {
        key: "model_id",
        label: "Model ID",
        kind: "text",
        required: true,
        placeholder: "claude-haiku-4-5",
        description:
          "Provider-specific model identifier (e.g. claude-opus-4-7, gpt-5-mini, gemini-3.0-pro, glm-5-flash).",
      },
      {
        key: "max_tokens",
        label: "Max tokens",
        kind: "number",
        default: 4096,
        description: "Per-call output token limit.",
      },
      {
        key: "base_url",
        label: "Base URL",
        kind: "text",
        required: true,
        placeholder: "https://api.z.ai/api/coding/paas/v4",
        description:
          "OpenAI-compatible endpoint. Required for openai-compat (GLM, Together, OpenRouter, …).",
        visible: isProvider("openai-compat"),
      },
      {
        key: "api_key_env",
        label: "API key env var name",
        kind: "text",
        required: true,
        placeholder: "GLM_API_KEY",
        description:
          "Name of the env var holding the API key — engine reads the value at call time, never persisted in DB.",
        visible: isProvider("openai-compat"),
      },
      {
        key: "effort",
        label: "Reasoning effort",
        kind: "select",
        options: [{ value: "", label: "(default)" }, ...EFFORT_OPTIONS],
        description: "Anthropic only. Controls reasoning depth + token spend.",
        visible: isProvider("anthropic"),
      },
      {
        key: "enable_thinking",
        label: "Enable adaptive thinking",
        kind: "boolean",
        default: false,
        description: "Anthropic only. Enables thinking blocks for Claude 4.x.",
        visible: isProvider("anthropic"),
      },
      {
        key: "prompt_cache",
        label: "Enable prompt caching",
        kind: "boolean",
        default: false,
        description: "Anthropic only. Adds ephemeral cache_control to the system prompt.",
        visible: isProvider("anthropic"),
      },
      {
        key: "temperature",
        label: "Temperature",
        kind: "number",
        description: "Optional. OpenAI / Gemini.",
        visible: isProvider("openai", "openai-compat", "gemini"),
      },
      {
        key: "thinking_budget",
        label: "Thinking budget",
        kind: "number",
        description: "Gemini only. Max tokens spent on internal reasoning.",
        visible: isProvider("gemini"),
      },
      {
        key: "system_prompt",
        label: "Extra system prompt",
        kind: "text",
        description:
          "Optional. Prepended to the rendered XML in the system message.",
      },
    ],
  },

  agent: {
    runtime_id: "agent",
    fields: [
      {
        key: "provider",
        label: "Provider",
        kind: "select",
        required: true,
        default: "anthropic",
        options: AGENT_PROVIDERS,
        description:
          "Model provider for the tool-use loop. Each provider reads its own env var for the API key.",
      },
      {
        key: "model_id",
        label: "Model ID",
        kind: "text",
        required: true,
        placeholder: "claude-haiku-4-5",
        description: "Required. Provider-specific model identifier.",
      },
      {
        key: "system_prompt",
        label: "System prompt",
        kind: "text",
        placeholder: "You are a code-review agent.",
        description: "Optional. Sent as the system message on every turn.",
      },
      {
        key: "max_turns",
        label: "Max turns",
        kind: "number",
        default: 20,
        description: "Positive int. The run halts when the model is still asking for tools after this many turns.",
      },
      {
        key: "budget_usd",
        label: "Budget (USD)",
        kind: "number",
        description: "Optional positive number. The run halts once its spend reaches it.",
      },
      {
        key: "tools",
        label: "Tools",
        kind: "json",
        default: [],
        placeholder: '[{"runtime_id": "github", "description": "Read GitHub issues", "config": {"repo": "owner/name"}}]',
        description:
          "JSON list of tools, each another DAP runtime: {runtime_id, description, config?, input_schema?}. config is the tool's static base config; input_schema limits what the model may set.",
        validate: validateAgentTools,
      },
    ],
  },

  bash: {
    runtime_id: "bash",
    fields: [
      {
        key: "command",
        label: "Command",
        kind: "text",
        placeholder: "echo hello",
        description:
          "Shell command. If empty, the engine extracts the first <command>...</command> from the prompt template.",
      },
      {
        key: "shell",
        label: "Shell",
        kind: "text",
        default: "/bin/bash",
        description:
          "Shell binary (also overridable via DAP_BASH_SHELL env). Defaults to /bin/bash.",
      },
      {
        key: "env",
        label: "Environment overrides",
        kind: "kv",
        description:
          "Extra env vars merged into the subprocess environment (after engine env, before the agent's own values).",
      },
    ],
  },

  "claude-code": {
    runtime_id: "claude-code",
    fields: [
      {
        key: "model_id",
        label: "Model ID",
        kind: "text",
        required: true,
        placeholder: "claude-opus-4-7",
        description:
          "Required. Anthropic model name. Reads ANTHROPIC_API_KEY from the engine's environment.",
      },
      {
        key: "binary_path",
        label: "Binary path",
        kind: "text",
        placeholder: "/opt/homebrew/bin/claude",
        description: "Defaults to `claude` on PATH. Override if you have multiple installs.",
      },
      {
        key: "extra_args",
        label: "Extra CLI args",
        kind: "json",
        description:
          'JSON array of strings appended to the claude CLI invocation. Example: ["--allowed-tools","Read,Edit,Bash"]',
        placeholder: '["--allowed-tools", "Read,Edit"]',
      },
      ...GIT_WORKSPACE_FIELDS,
    ],
  },

  "gemini-cli": {
    runtime_id: "gemini-cli",
    fields: [
      {
        key: "model_id",
        label: "Model ID",
        kind: "text",
        required: true,
        placeholder: "gemini-3.0-pro",
        description:
          "Required. Gemini model name. CLI reads GEMINI_API_KEY (or GOOGLE_API_KEY) from the engine's environment.",
      },
      {
        key: "binary_path",
        label: "Binary path",
        kind: "text",
        placeholder: "/opt/homebrew/bin/gemini",
        description: "Defaults to `gemini` on PATH.",
      },
      {
        key: "thinking_budget",
        label: "Thinking budget",
        kind: "number",
        description: "Optional. Max tokens spent on internal reasoning.",
      },
      ...GIT_WORKSPACE_FIELDS,
    ],
  },

  codex: {
    runtime_id: "codex",
    fields: [
      {
        key: "model_id",
        label: "Model ID",
        kind: "text",
        required: true,
        placeholder: "gpt-5-codex",
        description:
          "Required. OpenAI model name. CLI reads OPENAI_API_KEY from the engine's environment.",
      },
      {
        key: "binary_path",
        label: "Binary path",
        kind: "text",
        placeholder: "/opt/homebrew/bin/codex",
        description: "Defaults to `codex` on PATH.",
      },
      {
        key: "extra_args",
        label: "Extra CLI args",
        kind: "json",
        description:
          'JSON array of strings appended to the codex CLI invocation. Example: ["--sandbox", "workspace-write"]',
        placeholder: '["--sandbox", "workspace-write"]',
      },
      ...GIT_WORKSPACE_FIELDS,
    ],
  },

  http: {
    runtime_id: "http",
    fields: [
      {
        key: "url",
        label: "URL",
        kind: "text",
        required: true,
        placeholder: "http://localhost:11434/api/generate",
        description:
          "Required. Endpoint URL. Must start with http:// or https://.",
      },
      {
        key: "method",
        label: "Method",
        kind: "select",
        default: "POST",
        options: [
          { value: "POST", label: "POST" },
          { value: "PUT", label: "PUT" },
        ],
      },
      {
        key: "request_template",
        label: "Request body template",
        kind: "json",
        required: true,
        description:
          'Required. JSON template rendered with prompt_xml in scope. Example: {"model": "{{ runtime_config.model_id }}", "prompt": "{{ prompt_xml }}", "stream": false}',
      },
      {
        key: "response_extractor",
        label: "Response extractor",
        kind: "json",
        required: true,
        description:
          'Required. JSONPath map; must include "output". Example: {"output": "$.response", "tokens_used": "$.eval_count"}',
      },
      {
        key: "auth",
        label: "Auth",
        kind: "json",
        description:
          'Optional. {"type": "bearer", "env": "OLLAMA_API_KEY"} | {"type": "header", "name": "X-API-Key", "env": "..."} | {"type": "basic", "user_env": "...", "pass_env": "..."}',
      },
      {
        key: "headers",
        label: "Static headers",
        kind: "json",
        description: "Optional dict of static headers sent with every request.",
      },
    ],
  },

  "python-func": {
    runtime_id: "python-func",
    fields: [
      {
        key: "callable_path",
        label: "Callable path",
        kind: "text",
        required: true,
        placeholder: "my_package.nodes.mockup:run",
        description:
          "Required. Python import path in 'module.path:func_name' format. "
          + "The package must be installed in the engine's venv. "
          + "Resolved at call time — no engine restart needed after install.",
      },
      {
        key: "pass_prompt",
        label: "Pass prompt_xml in state",
        kind: "boolean",
        default: true,
        description:
          "When enabled, state['prompt_xml'] is set to the rendered prompt template "
          + "before calling the function. Disable if the function ignores the prompt.",
      },
      {
        key: "pass_context",
        label: "Pass runtime context in state",
        kind: "boolean",
        default: false,
        description:
          "When enabled, state['context'] is set to the task's RuntimeContext dict "
          + "(run_id, pipeline_id, node_id, …). Useful for functions that need "
          + "to write back to DAP or correlate logs.",
      },
    ],
  },

  aider: {
    runtime_id: "aider",
    fields: [
      {
        key: "model_id",
        label: "Model ID",
        kind: "text",
        required: true,
        placeholder: "claude-sonnet-4-5",
        description:
          "Required. Any model aider accepts (e.g. claude-sonnet-4-5, gpt-5, gemini/gemini-2.5-pro, openrouter/…). Aider reads the provider's key (ANTHROPIC_API_KEY, OPENAI_API_KEY, …) from the environment.",
      },
      {
        key: "binary_path",
        label: "Binary path",
        kind: "text",
        placeholder: "/home/me/.local/bin/aider",
        description: "Defaults to `aider` on PATH.",
      },
      {
        key: "auto_commits",
        label: "Auto-commit edits",
        kind: "boolean",
        default: true,
        description:
          "Aider commits each edit it applies. Keep on with push or require_nonempty_diff: with it off the edits stay uncommitted, so push is refused.",
      },
      {
        key: "extra_args",
        label: "Extra CLI args",
        kind: "json",
        description:
          'JSON array of strings appended to the aider invocation. Example: ["--edit-format", "whole"]',
        placeholder: '["--edit-format", "whole"]',
      },
      ...GIT_WORKSPACE_FIELDS,
    ],
  },

  github: {
    runtime_id: "github",
    fields: [
      {
        key: "op",
        label: "Operation",
        kind: "select",
        required: true,
        default: "read_issue",
        options: [
          { value: "read_issue", label: "Read issue" },
          { value: "read_pr", label: "Read pull request (incl. changed files)" },
          { value: "comment", label: "Comment on issue / PR" },
          { value: "update_issue_section", label: "Update a marked section of an issue" },
          { value: "create_branch", label: "Create branch" },
          { value: "open_pr", label: "Open pull request" },
          { value: "merge_pr", label: "Merge pull request (pinned head)" },
        ],
      },
      {
        key: "repo",
        label: "Repository",
        kind: "text",
        required: true,
        placeholder: "owner/name or {{ state.repo }}",
        description: "owner/name. Every text field accepts Jinja over the run's state, e.g. {{ state.repo }}.",
      },
      {
        key: "issue",
        label: "Issue number",
        kind: "text",
        placeholder: "42 or {{ state.extensions.issue_number }}",
        description: "An issue or PR number (PRs accept issue comments too).",
        visible: forOps("read_issue", "comment", "update_issue_section"),
      },
      {
        key: "pr",
        label: "Pull request number",
        kind: "text",
        placeholder: "12 or {{ state.extensions.pr_number }}",
        visible: forOps("read_pr", "merge_pr"),
      },
      {
        key: "body",
        label: "Body",
        kind: "text",
        placeholder: "Markdown, or Jinja over the run's state",
        description: "Comment text, or the PR description.",
        visible: forOps("comment", "open_pr"),
      },
      {
        key: "section",
        label: "Section name",
        kind: "text",
        placeholder: "plan",
        description:
          "Replaces the text between <!-- dap:section:NAME --> and <!-- /dap:section:NAME --> in the issue body. Fails if the markers are missing or duplicated; writes nothing if the text is already there.",
        visible: forOps("update_issue_section"),
      },
      {
        key: "content",
        label: "Section content",
        kind: "text",
        visible: forOps("update_issue_section"),
      },
      {
        key: "branch",
        label: "New branch",
        kind: "text",
        placeholder: "feat/my-change",
        description: "Already existing at Base is a no-op; existing elsewhere fails.",
        visible: forOps("create_branch"),
      },
      {
        key: "head",
        label: "Head branch",
        kind: "text",
        placeholder: "feat/my-change (or owner:branch from a fork)",
        description: "If an open PR already exists for it, that PR is returned instead.",
        visible: forOps("open_pr"),
      },
      {
        key: "base",
        label: "Base",
        kind: "text",
        placeholder: "develop",
        description: "Branch name, or a full commit sha for New branch.",
        visible: forOps("create_branch", "open_pr"),
      },
      {
        key: "title",
        label: "PR title",
        kind: "text",
        visible: forOps("open_pr"),
      },
      {
        key: "draft",
        label: "Open as draft",
        kind: "boolean",
        visible: forOps("open_pr"),
      },
      {
        key: "expected_head_sha",
        label: "Expected head sha",
        kind: "text",
        placeholder: "{{ state.extensions.github_pr.head.sha }}",
        description:
          "Required. The full sha of the head that was reviewed (e.g. from a read_pr node: {{ state.extensions.github_pr.head.sha }}). GitHub refuses the merge if the PR has moved since.",
        visible: forOps("merge_pr"),
      },
      {
        key: "method",
        label: "Merge method",
        kind: "select",
        options: [
          { value: "squash", label: "squash (default)" },
          { value: "merge", label: "merge commit" },
          { value: "rebase", label: "rebase" },
        ],
        visible: forOps("merge_pr"),
      },
      {
        key: "token_env",
        label: "Token env var name",
        kind: "text",
        placeholder: "GH_TOKEN",
        description:
          "Name of the env var (engine, instance or project env) holding the GitHub token. Defaults to GH_TOKEN. Enter the variable's name, never the token itself.",
      },
      {
        key: "state_key",
        label: "State key",
        kind: "text",
        placeholder: "github_issue / github_pr / github_comment / …",
        description: "Where the result is written in the run's state.",
      },
      {
        key: "api_url",
        label: "API URL",
        kind: "text",
        placeholder: "https://api.github.com",
        description: "Set only for GitHub Enterprise (https only).",
      },
    ],
  },
};

/**
 * Compute defaults for a runtime — used when user switches runtime in the
 * form so required fields aren't left undefined.
 */
export function defaultRuntimeConfig(
  runtime_id: string,
): Record<string, unknown> {
  const schema = RUNTIME_SCHEMAS[runtime_id];
  if (!schema) return {};
  const out: Record<string, unknown> = {};
  for (const field of schema.fields) {
    if (field.default !== undefined) {
      out[field.key] = field.default;
    }
  }
  return out;
}

/**
 * Strip keys that the schema doesn't declare — applied at submit time so
 * stale fields from a previous runtime selection don't leak into the
 * payload. Unknown runtimes pass through unchanged.
 */
export function pruneRuntimeConfig(
  runtime_id: string,
  config: Record<string, unknown>,
): Record<string, unknown> {
  const schema = RUNTIME_SCHEMAS[runtime_id];
  if (!schema) return config;
  const allowed = new Set(schema.fields.map((f) => f.key));
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(config)) {
    if (allowed.has(k)) {
      // Skip empty strings / nulls so we don't ship "" for optional text fields.
      if (v === "" || v == null) continue;
      out[k] = v;
    }
  }
  return out;
}

/**
 * Validate the user's input against the runtime's required fields. Returns
 * a list of field-level error strings (empty when valid).
 */
export function validateRuntimeConfig(
  runtime_id: string,
  config: Record<string, unknown>,
): { key: string; message: string }[] {
  const schema = RUNTIME_SCHEMAS[runtime_id];
  if (!schema) return [];
  const errors: { key: string; message: string }[] = [];
  for (const field of schema.fields) {
    const visible = field.visible ? field.visible(config) : true;
    if (!visible) continue;
    const value = config[field.key];
    if (value === undefined || value === null || value === "") {
      if (field.required) {
        errors.push({ key: field.key, message: `${field.label} is required` });
      }
      continue;
    }
    const message = field.validate?.(value);
    if (message) errors.push({ key: field.key, message });
  }
  return errors;
}
