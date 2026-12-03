// Types of @evo-lms/activity-sdk. The runtime is plain ES modules in src/*.js.

export declare const CONTRACT_VERSION: "1.0";
export declare const PROTOCOL_VERSION: 1;

export type Theme = "light" | "dark";
export type ContractErrorCode =
  | "invalid_request" | "invalid_manifest" | "type_key_invalid" | "type_key_reserved"
  | "invalid_credential" | "service_suspended" | "scope_forbidden" | "launch_token_not_found"
  | "launch_token_expired" | "launch_token_consumed" | "activity_not_in_tenant"
  | "learner_not_in_session" | "package_version_revoked" | "activity_locked" | "type_not_scored"
  | "score_out_of_range" | "idempotency_conflict" | "upstream_unavailable" | "internal_error"
  | "self_approve_forbidden" | "reason_required" | "version_not_submitted" | "credential_not_found"
  | "credential_revoked" | "tenant_not_bound" | "invalid_scope"
  | "permission_denied" | "upload_not_found" | "version_not_draft" | "review_pending"
  | "version_not_approved" | "no_previous_version"
  | "invalid_config" | "package_not_available" | "class_ended";
export type LocalErrorCode = "not_embedded" | "init_timeout" | "read_only" | "destroyed" | "invalid_option";

export declare const ERROR_CODES: Readonly<Record<ContractErrorCode, number>>;
export declare const LOCAL_ERROR_CODES: readonly LocalErrorCode[];
export declare const THEMES: readonly Theme[];
export declare const MESSAGE: Readonly<{
  INIT: "evo:init"; THEME: "evo:theme"; READ_ONLY: "evo:read_only";
  HELLO: "evo:hello"; READY: "evo:ready"; RESIZE: "evo:resize"; PROGRESS: "evo:progress";
  COMPLETE: "evo:complete"; ERROR: "evo:error"; DRAFT: "evo:draft";
}>;
export declare const PAGE_TO_PACKAGE: readonly string[];
export declare const PACKAGE_TO_PAGE: readonly string[];
export declare const SERVICE_ROUTES: Readonly<Record<"launch" | "state" | "submit", { method: string; path: string }>>;
export declare const DEFAULTS: Readonly<{ initTimeoutMs: number; requestTimeoutMs: number; retryDelaysMs: readonly number[] }>;

export declare class ActivitySdkError extends Error {
  code: ContractErrorCode | LocalErrorCode;
  status: number | undefined;
  retryable: boolean;
}

/** ActivityContextOut of contract v1, as the school's service returns it from /launch. */
export interface ActivityContext {
  launch_session_id: string;
  read_only: boolean;
  activity: {
    id: string; type_key: string; package_version: string; title: string;
    config: Record<string, unknown>; is_graded: boolean; max_score?: string | number | null;
  };
  learner: { id: string; display_name: string };
  course_class: { id: string; code: string };
  attempt: { index: number; remaining?: number | null; deadline_at?: string | null };
}

export interface ActivitySdkOptions {
  /** Exact origins of the LMS class page, such as https://school.example.edu. */
  parentOrigins: string[];
  /** Base URL of the school's service (https; http only on localhost). */
  serviceBaseUrl: string;
  initTimeoutMs?: number;
  requestTimeoutMs?: number;
  retryDelaysMs?: number[];
  /** Set data-evo-theme and color-scheme on <html> (default true). */
  applyTheme?: boolean;
  /** Report the document height on every layout change (default true). */
  autoResize?: boolean;
  /** Storage of the bundle's own origin for the draft; null keeps it in memory. */
  storage?: Storage | null;
  window?: Window;
  fetch?: typeof fetch;
}

export type WriteOutcome<T> =
  | { status: "saved"; result: T }
  | { status: "pending" }
  | { status: "superseded" };

export interface SubmitResult {
  progress: number;
  completed?: boolean;
  state?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ActivitySession {
  readonly context: ActivityContext;
  readonly state: Record<string, unknown>;
  readonly progress: number;
  /** true when state and progress come from a draft an earlier launch could not send. */
  readonly restoredDraft: boolean;
  readonly locale: string;
  readonly theme: Theme;
  readonly readOnly: boolean;
  readonly pending: boolean;
  saveState(state: Record<string, unknown>, options?: { progress?: number }): Promise<WriteOutcome<Record<string, unknown>>>;
  submit(payload: Record<string, unknown>, options?: { submissionId?: string }): Promise<WriteOutcome<SubmitResult> & { submission_id: string }>;
  flush(): Promise<boolean>;
  reportProgress(progress: number): void;
  complete(): void;
  reportError(code: ContractErrorCode, detail?: string): void;
  resize(height?: number): void;
  on(event: "theme", fn: (theme: Theme) => void): () => void;
  on(event: "readonly", fn: (readOnly: true) => void): () => void;
  on(event: "pending", fn: (pending: boolean) => void): () => void;
  destroy(): void;
}

export interface ActivitySdk {
  start(): Promise<ActivitySession>;
  destroy(): void;
}

export declare function createActivitySdk(options: ActivitySdkOptions): ActivitySdk;
export declare function decodeLaunchClaims(launchToken: string): Record<string, unknown> | null;
