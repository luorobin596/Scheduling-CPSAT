import type {Configuration, EffectivePolicy} from "./configuration";

export type JobState = "QUEUED" | "RUNNING" | "COMPLETED" | "FAILED" | "INTERRUPTED";

export type SolveOutcome =
  | "SOLVED"
  | "NO_SOLUTION_FOUND"
  | "INFEASIBLE"
  | "INVALID_INPUT"
  | "MODEL_ERROR"
  | "INTERNAL_ERROR";

export type MissingStaffItem = {
  staffId: string;
  employeeNumber: number | null;
  name: string;
};

export type MissingConfirmationDetail = {
  configurationId: string | null;
  month: string;
  missingStaffIds: string[];
  missingStaff: MissingStaffItem[];
};

export type QueueTier = "AUTHENTICATED" | "GUEST";

export type CreateRunAccepted = {
  runId: string;
  configurationId: string | null;
  month: string;
  jobState: JobState;
  effectiveBudgetMs?: number;
  statusUrl: string;
};

export type SolverInfo = {
  status?: string;
  stopReason?: string | null;
  proofScope?: string | null;
  backfill?: {status: string};
  provenPrefix?: number;
  saturdayPairProven?: boolean;
  layers?: {layer: number; name: string; status: string; elapsedSeconds: number}[];
};

export type RunDiagnostic = {
  code?: string;
  ruleId?: string;
  message?: string;
  date?: string;
  shiftId?: string;
  roleId?: string;
  staffId?: string;
};

export type RunError = {
  code?: string;
  message?: string;
  details?: Record<string, unknown>[];
};

export type NormalizedDay = {
  date: string;
  weekday: number;
  weekIndex: number;
  inMonth: boolean;
  countsForMonthMetrics: boolean;
  specialClosed: boolean;
  regularClosed: boolean;
  openShifts: string[];
  virtualWeeklyReason: string | null;
};

export type RoleClosureRecord = {
  date: string;
  shiftId: string;
  roleId: string;
  originalStaffId: string;
  reason: string;
};

export type TracedAssignment = {
  staffId: string;
  date: string;
  shiftId: string;
  roleId: string;
  stage: "NORMAL" | "FINAL_EXTRA";
  source: "PERSONAL_REQUIRED" | "FIXED" | "SUBSTITUTE" | "NORMAL_SYSTEM" | "EXTRA_BACKFILL";
  preRestDate: string | null;
  backfillRound: number | null;
};

export type PreRestTrace = {
  staffId: string;
  date: string;
  status: "UNFILLED" | "PARTIALLY_FILLED" | "FULLY_FILLED";
  filledShifts: {staffId: string; date: string; shiftId: string; roleId: string}[];
  source: "SYSTEM_PRE_REST";
};

export type RemainingShortfall = {
  date: string;
  weekday: number;
  shiftId: string;
  roleId: string | null;
  countingMode: "INDEPENDENT" | "SHARED";
  targetCount: number;
  assignedCount: number;
  shortfall: number;
  closedRoles: string[];
};

export type WeeklyTargetsData = {
  weeks: number[];
  staffIds: string[];
  lateTargets: number[][];
  acTargets: number[][];
  earlyTargets: number[][];
  lateOpportunities: number[][];
  acOpportunities: number[][];
  earlyOpportunities: number[][];
};

export type NormalMetricsData = {
  staffIds: string[];
  singles: number[];
  hours: number[];
  capacities: number[];
  weeklySingles: number[][];
  late: number[][];
  ac: number[][];
  early: number[][];
  bc: number[][];
  ab: number[][];
  lateTargets: number[][];
  acTargets: number[][];
  earlyTargets: number[][];
};

export type NormalSnapshotData = {
  normalization: {
    seed: number;
    weekendDayCount: number;
    regularClosureDayCount: number;
    days: NormalizedDay[];
    restPlans: Record<
      string,
      {
        allowanceMinutes: number;
        personalMinutes: number;
        shortfallMinutes: number;
        remainderMinutes: number;
        restDates: string[];
        capacityMinutes: number;
        submissionState: string;
      }
    >;
  };
  tracedAssignments: TracedAssignment[];
  weeklyTargets: WeeklyTargetsData;
  metrics: NormalMetricsData;
  provenPrefix: number;
  saturdayPairCount: number;
  saturdayPairProven: boolean;
  roleClosures: RoleClosureRecord[];
  solverInfo: SolverInfo | null;
};

export type FinalSnapshotData = {
  tracedAssignments: TracedAssignment[];
  preRestTraces: PreRestTrace[];
  remainingShortfalls: RemainingShortfall[];
  staffSummaries: {
    staffId: string;
    capacityMinutes: number;
    normalMinutes: number;
    backfillMinutes: number;
    finalMinutes: number;
    normalRatio: {numerator: string; denominator: string} | null;
    normalSingles: number;
    finalSingles: number;
    normalSaturdayShifts: number;
    finalSaturdayShifts: number;
    normalSaturdayPairs: number;
    finalSaturdayPairs: number;
  }[];
  finalSaturdayPairCount: number;
  solverInfo: SolverInfo | null;
};

export type InputSnapshotData = {
  schemaVersion: number;
  policyVersion: string;
  modelVersion: string;
  configurationId: string | null;
  month: string;
  mode: string;
  configuration: Configuration;
  effectivePolicy: EffectivePolicy;
  missingRequestsConfirmation?: {
    acceptMissingRequests: boolean;
    confirmedMissingStaffIds: string[];
    missingStaffIds: string[];
  };
  solverConfig?: {
    seed: number;
    budgetMs: number;
  };
};

export type RunSummary = {
  runId: string;
  configurationId: string | null;
  month: string;
  mode: string;
  seed: number;
  budgetMs: number;
  effectiveBudgetMs?: number;
  jobState: JobState;
  outcome: SolveOutcome | null;
  phase: string;
  elapsedMs: number;
  attemptNumber: number;
  objectiveStage: string | null;
  provenPrefixLength: number;
  stopReason: string | null;
  solverInfo: SolverInfo | null;
  hasNormalCheckpoint: boolean;
  hasFinalSolution: boolean;
  resultId: string | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  statusUrl: string;
};

export type ReportArtifactState = "PENDING" | "BUILDING" | "READY" | "FAILED";

export type ReportSummary = {
  reportId: string;
  resultId: string;
  runId?: string;
  configurationId?: string | null;
  month?: string;
  templateVersion: string;
  dataState: ReportArtifactState;
  htmlState: ReportArtifactState;
  pdfState?: ReportArtifactState;
  hasHtml?: boolean;
  hasPdf?: boolean;
  pdfSize?: number | null;
  error?: Record<string, {code?: string; message?: string}> | null;
  createdAt?: string | null;
  htmlUrl: string;
  printUrl?: string;
};

export type RunView = RunSummary & {
  queueAhead?: number | null;
  queueTier?: QueueTier | null;
  inputHash: string;
  normalHash: string | null;
  finalHash: string | null;
  finalizedAt: string | null;
  error: RunError | null;
  diagnostics: RunDiagnostic[];
  missingRequestsConfirmation: {
    acceptMissingRequests: boolean;
    confirmedMissingStaffIds: string[];
    missingStaffIds: string[];
  } | null;
  inputSnapshot: InputSnapshotData | null;
  solution: {
    normal: NormalSnapshotData | null;
    final: FinalSnapshotData | null;
    validation: unknown;
  } | null;
  report: ReportSummary | null;
};

export type DeliveryState = "QUEUED" | "SENDING" | "SENT" | "FAILED" | "UNKNOWN";

export type DeliveryItem = {
  deliveryId: string;
  reportId: string;
  resultId: string;
  runId: string;
  configurationId: string | null;
  month: string;
  recipient: string;
  state: DeliveryState;
  error: {code?: string; message?: string} | null;
  createdAt: string;
  sentAt: string | null;
  statusUrl: string;
};

export function artifactStateLabel(state: string): string {
  switch (state) {
    case "PENDING":
      return "準備中（PENDING）";
    case "BUILDING":
      return "產生中（BUILDING）";
    case "READY":
      return "已就緒（READY）";
    case "FAILED":
      return "產生失敗（FAILED）";
    default:
      return state;
  }
}

export function deliveryStateLabel(state: string): string {
  switch (state) {
    case "QUEUED":
      return "排隊中（QUEUED）";
    case "SENDING":
      return "寄送中（SENDING）";
    case "SENT":
      return "已寄出（SENT）";
    case "FAILED":
      return "寄送失敗（FAILED）";
    case "UNKNOWN":
      return "結果不明（UNKNOWN）";
    default:
      return state;
  }
}

export function isTerminalJobState(state: JobState): boolean {
  return state === "COMPLETED" || state === "FAILED" || state === "INTERRUPTED";
}

export function jobStateLabel(state: JobState): string {
  switch (state) {
    case "QUEUED":
      return "排隊中（QUEUED）";
    case "RUNNING":
      return "計算中（RUNNING）";
    case "COMPLETED":
      return "已完成（COMPLETED）";
    case "FAILED":
      return "執行失敗（FAILED）";
    case "INTERRUPTED":
      return "服務中斷（INTERRUPTED）";
  }
}

export function outcomeLabel(outcome: SolveOutcome | null, solverStatus?: string): string {
  if (!outcome) return "尚未產生求解結果";
  if (outcome === "SOLVED") {
    if (solverStatus === "OPTIMAL") return "已證明最優（OPTIMAL）";
    if (solverStatus === "FEASIBLE") return "合法可行解（FEASIBLE，未完全證明最優）";
    return "已求得合法班表（SOLVED）";
  }
  switch (outcome) {
    case "INFEASIBLE":
      return "已證明無解（INFEASIBLE）";
    case "NO_SOLUTION_FOUND":
      return "限時內未取得解（NO_SOLUTION_FOUND）";
    case "INVALID_INPUT":
      return "輸入不合法（INVALID_INPUT）";
    case "MODEL_ERROR":
      return "模型錯誤（MODEL_ERROR）";
    case "INTERNAL_ERROR":
      return "系統內部錯誤（INTERNAL_ERROR）";
  }
}

export function phaseLabel(phase: string): string {
  switch (phase) {
    case "QUEUED":
      return "排隊等待（QUEUED）";
    case "NORMAL":
      return "正常班求解（NORMAL）";
    case "EXTRA":
      return "回補計算（EXTRA）";
    case "VERIFYING":
      return "獨立驗證中（VERIFYING）";
    case "REPORTING":
      return "報告處理中（REPORTING）";
    case "COMPLETED":
      return "已完成（COMPLETED）";
    case "FAILED":
      return "執行失敗（FAILED）";
    case "INTERRUPTED":
      return "服務中斷（INTERRUPTED）";
    default:
      return phase;
  }
}

export function formatElapsedMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "0 ms";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} 秒`;
}

export function parseRetryAfterMs(
  response: Response,
  fallbackMs: number,
  minMs = 2000,
  maxMs = 60000,
): number {
  const clamp = (value: number) => Math.min(maxMs, Math.max(minMs, Math.ceil(value)));
  const raw = response.headers.get("Retry-After")?.trim();
  if (!raw) return clamp(fallbackMs);
  if (/^\d+(\.\d+)?$/.test(raw)) {
    const seconds = Number(raw);
    if (Number.isFinite(seconds) && seconds >= 0) {
      return clamp(seconds * 1000);
    }
  }
  const parsedDate = Date.parse(raw);
  if (!Number.isNaN(parsedDate)) {
    const deltaMs = parsedDate - Date.now();
    if (deltaMs > 0) return clamp(deltaMs);
    return minMs;
  }
  return clamp(fallbackMs);
}
