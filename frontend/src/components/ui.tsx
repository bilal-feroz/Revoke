import { Ban, Check, CircleCheck, CircleDashed, CircleHelp, Copy, FileClock, Layers, Send, TriangleAlert, type LucideIcon } from "lucide-react";
import { useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import type { DeliveryState, EvidenceState, ReviewState } from "../api";

export const ICON = { size: 16, strokeWidth: 1.5 } as const;

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

// ---------------------------------------------------------------------------------------- vocabulary
// One place decides how every state is worded, coloured and drawn. Colour never carries meaning alone.
type Tone = "current" | "hold" | "stale" | "quiet" | "accent";
const TONE_TEXT: Record<Tone, string> = {
  current: "text-current", hold: "text-hold", stale: "text-stale", quiet: "text-text-3", accent: "text-maroon-300",
};

export const EVIDENCE: Record<EvidenceState, { label: string; tone: Tone; icon: LucideIcon; meaning: string }> = {
  CURRENT: { label: "Current", tone: "current", icon: CircleCheck, meaning: "Every record this draft rests on still matches the source" },
  STALE: { label: "Stale", tone: "stale", icon: TriangleAlert, meaning: "A record this draft rests on has changed at the source" },
  UNVERIFIED: { label: "Unverified", tone: "hold", icon: CircleHelp, meaning: "The source could not be checked, so nothing is assumed" },
  SUPERSEDED: { label: "Superseded", tone: "quiet", icon: Layers, meaning: "Replaced by a newer revision" },
};
export const REVIEW: Record<ReviewState, { label: string; tone: Tone; icon: LucideIcon }> = {
  DRAFT: { label: "Not reviewed", tone: "quiet", icon: CircleDashed },
  REVIEW_REQUIRED: { label: "Review required", tone: "hold", icon: FileClock },
  APPROVED: { label: "Approved", tone: "current", icon: Check },
  REJECTED: { label: "Rejected", tone: "stale", icon: Ban },
};
export const DELIVERY: Record<DeliveryState, { label: string; tone: Tone; icon: LucideIcon }> = {
  NOT_DELIVERED: { label: "Not delivered", tone: "quiet", icon: CircleDashed },
  DELIVERED: { label: "Delivered", tone: "accent", icon: Send },
  ACTED_UPON: { label: "Acted upon", tone: "accent", icon: Send },
};

const REASONS: Record<string, string> = {
  EVIDENCE_STALE: "Evidence is stale",
  EVIDENCE_SUPERSEDED: "A source record was corrected or amended",
  EVIDENCE_WITHDRAWN: "A source record was withdrawn",
  QUERY_RESULT_SET_CHANGED: "A search it was built from now returns different records",
  UPSTREAM_ARTIFACT_STALE: "A draft it was built on is stale",
  UPSTREAM_SUPERSEDED: "A draft it was built on was replaced",
  SOURCE_UNAVAILABLE: "The source could not be reached",
  SCOPE_UNVERIFIABLE: "The source returned the record under a different patient",
  DEPENDENCY_MISSING: "A dependency is missing",
  EVIDENCE_UNVERIFIED: "Evidence could not be verified",
  ARTIFACT_SUPERSEDED: "A newer revision exists",
  REVIEW_NOT_APPROVED: "No human approval for this revision",
  REVIEW_REJECTED: "A reviewer rejected this revision",
};
export const reason = (code: string): string => REASONS[code] ?? code.toLowerCase().replaceAll("_", " ");

const TYPE_TITLES: Record<string, string> = {
  discharge_documentation_draft: "Discharge documentation",
  handover_draft: "Shift handover",
  lab_summary_note: "Hematology note",
};
export const draftTitle = (artifactType: string): string =>
  TYPE_TITLES[artifactType] ?? artifactType.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export function clock(iso: string | null | undefined): string {
  if (!iso) return "–";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleTimeString("en-GB", { hour12: false });
}
export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined) return "N/A";
  return value < 10 ? `${value.toFixed(1)} ms` : `${Math.round(value)} ms`;
}
export function fieldValue(fields: { value?: unknown; unit?: string | null; clinical_status?: string | null; source_status?: string | null; conclusion?: string | null }): string {
  if (fields.value !== undefined && fields.value !== null) return `${fields.value}${fields.unit ? ` ${fields.unit}` : ""}`;
  if (fields.clinical_status) return fields.clinical_status;
  if (fields.conclusion) return "report";
  return fields.source_status ?? "";
}

// ---------------------------------------------------------------------------------------- pieces
export function State({ kind, value, quiet = false }: { kind: "evidence" | "review" | "delivery"; value: string; quiet?: boolean }) {
  const spec = kind === "evidence" ? EVIDENCE[value as EvidenceState] : kind === "review" ? REVIEW[value as ReviewState] : DELIVERY[value as DeliveryState];
  if (!spec) return <span className="text-text-3">{value}</span>;
  const Icon = spec.icon;
  return (
    <span className={cx("inline-flex items-center gap-1.5 whitespace-nowrap", quiet ? "text-text-2" : TONE_TEXT[spec.tone])} title={"meaning" in spec ? (spec.meaning as string) : undefined}>
      <Icon size={14} strokeWidth={1.75} className={TONE_TEXT[spec.tone]} aria-hidden />
      <span className="text-xs font-medium">{spec.label}</span>
    </span>
  );
}

/** The signature detail: a short stamp of a fingerprint the gateway computed. */
export function Seal({ hash, label = "sha" }: { hash: string | null | undefined; label?: string }) {
  if (!hash) return null;
  return (
    <span className="mono inline-flex items-center gap-1 rounded-[4px] border border-line px-1.5 py-px text-2xs text-text-3" title={`${label}256 ${hash}`}>
      <span className="text-maroon-300">#</span>
      {hash.slice(0, 8)}
    </span>
  );
}

export function Id({ children }: { children: ReactNode }) {
  return <span className="mono text-2xs text-text-3">{children}</span>;
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "quiet" | "ghost"; icon?: LucideIcon; size?: "md" | "sm" };
export function Button({ variant = "quiet", icon: Icon, size = "md", className, children, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      {...rest}
      className={cx(
        "inline-flex shrink-0 items-center justify-center gap-2 rounded-control font-medium whitespace-nowrap",
        "transition-[background-color,border-color,color,opacity,transform] duration-150 ease-out active:scale-[0.98]",
        "disabled:cursor-not-allowed disabled:opacity-45 disabled:active:scale-100",
        size === "md" ? "h-9 px-3.5 text-sm" : "h-8 px-3 text-xs",
        variant === "primary" && "border border-maroon-500 bg-maroon-600 text-text hover:bg-maroon-500",
        variant === "quiet" && "border border-line-strong bg-[rgb(255_236_238/0.05)] text-text hover:bg-[rgb(255_236_238/0.1)]",
        variant === "ghost" && "border border-transparent text-text-2 hover:bg-[rgb(255_236_238/0.06)] hover:text-text",
        className,
      )}
    >
      {Icon && <Icon {...ICON} aria-hidden />}
      {children}
    </button>
  );
}

export function Panel({ className, children, raised = false }: { className?: string; children: ReactNode; raised?: boolean }) {
  return <section className={cx(raised ? "glass-raised" : "glass", "rounded-panel", className)}>{children}</section>;
}

export function PanelHead({ title, meta, children }: { title: string; meta?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4">
      <h2 className="text-sm font-medium text-text">{title}</h2>
      {meta && <span className="text-xs text-text-3">{meta}</span>}
      <div className="ml-auto flex items-center gap-2">{children}</div>
    </header>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[112px_1fr] items-baseline gap-3 py-1.5">
      <dt className="text-xs text-text-3">{label}</dt>
      <dd className="min-w-0 text-sm text-text">{children}</dd>
    </div>
  );
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 px-8 py-10 text-center">
      <Icon size={20} strokeWidth={1.5} className="text-text-3" aria-hidden />
      <p className="text-sm text-text-2">{title}</p>
      {children && <div className="max-w-sm text-xs text-text-3">{children}</div>}
    </div>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      icon={done ? Check : Copy}
      onClick={() => {
        void navigator.clipboard.writeText(text).then(() => {
          setDone(true);
          window.setTimeout(() => setDone(false), 1600);
        });
      }}
    >
      {done ? "Copied" : label}
    </Button>
  );
}

/** Old value struck through, new value beside it: a corrected lab slip. */
export function DiffRow({ label, before, after }: { label: string; before: unknown; after: unknown }) {
  const show = (value: unknown) => (value === null || value === undefined || value === "" ? "none" : String(value));
  return (
    <div className="grid grid-cols-[112px_1fr] items-baseline gap-3 border-t border-line py-2 first:border-t-0">
      <span className="text-xs text-text-3">{label}</span>
      <span className="mono flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
        <span className="text-text-3 line-through decoration-stale/70">{show(before)}</span>
        <span className="text-text">{show(after)}</span>
      </span>
    </div>
  );
}
