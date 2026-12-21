export type Status = "pending" | "accepted" | "rejected";

export interface Dataset {
  id: string;
  name: string;
  original_filename: string;
  file_type: string;
  size_bytes: number;
  status: "processing" | "ready" | "failed";
  error: string | null;
  n_rows: number | null;
  n_cols: number | null;
  clean_stale: boolean;
  clean_version: number;
  created_at: string;
}

export interface ColumnMeta { name: string; label: string; type: string }

export interface ColumnProfile {
  name: string;
  type: string;
  n: number;
  missing: number;
  missing_pct: number;
  distinct: number;
  numeric?: { min: number; max: number; mean: number; median: number; std: number; histogram: { edges: number[]; counts: number[] } };
  date?: { min: string | null; max: string | null; formats: Record<string, number> };
  top_values?: { value: string; count: number }[];
}

export interface Quality {
  rows_total: number;
  rows_after_dedup: number;
  quality_score: number;
  score_formula: string;
  headlines: string[];
  issue_counts: Record<string, number>;
  columns: ColumnProfile[];
}

export interface KindSummary {
  kind: string; label: string; total: number; pending: number; accepted: number; rejected: number; text: string;
}

export interface Summary {
  by_kind: KindSummary[];
  totals: Record<Status, number>;
  clean_version: number;
  unresolved: Record<string, number>;
}

export interface SchemaInfo { table: string; row_count: number; columns: SchemaColumn[]; unresolved: Record<string, number> }

export interface DatasetDetail extends Dataset {
  columns: ColumnMeta[] | null;
  quality: Quality | null;
  schema_info: SchemaInfo | null;
  summary: Summary | null;
}

export interface Change {
  id: number; kind: string; action: "replace" | "drop_row"; row_id: number; sheet_row: number; column: string;
  old_value: string | null; new_value: string | null; confidence: number; reason: string; group_key: string | null;
  status: Status; updated_at: string;
}

export interface ChangeEvent { id: number; from_status: Status; to_status: Status; actor_id: number; note: string | null; at: string }

export interface RowDetail {
  row_id: number;
  raw: Record<string, string | null> | null;
  clean: Record<string, string | number | null> | null;
  removed: boolean;
  changes: Change[];
}

export interface ChartSpec {
  type: "kpi" | "bar" | "line" | "empty";
  label?: string;
  value?: number;
  x?: string[];
  series?: { name: string; y: (number | null)[] }[];
  x_title?: string;
  y_title?: string;
}

export interface PlanFilter { column: string; op: string; value: unknown }
export interface Plan {
  metric: { agg: string; column: string | null };
  group_by: { column: string; grain: string | null }[];
  filters: PlanFilter[];
  order: string;
  limit: number | null;
  compare: { column: string; periods: { label: string; start: string; end: string }[] } | null;
}

export interface Option { label: string; value: string }

export type Answer =
  | {
      status: "ok"; question: string | null; interpretation: string; answer: string; notes: string[]; plan: Plan;
      plan_hash: string; sql: string; sql_params: Record<string, unknown>; columns: string[]; rows: (string | number | null)[][];
      truncated: boolean; chart: ChartSpec; elapsed_ms: number; data_version: number;
    }
  | { status: "clarify"; slot: string; message: string; options: Option[]; question: string }
  | { status: "refused"; code: string; message: string; suggestions: string[]; question?: string }
  | { status: "error"; code: string; message: string };

export type OkAnswer = Extract<Answer, { status: "ok" }>;

export interface SavedReport { id: number; dataset_id: string; title: string; question: string; plan: Plan; created_at: string }

export interface SchemaColumn { name: string; label: string; type: string; values?: string[]; min?: string | number; max?: string | number }
