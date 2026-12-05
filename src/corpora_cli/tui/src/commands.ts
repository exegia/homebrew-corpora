// The `corpora` command lines the app runs, and how it reads their results.
// Everything here is plain data in, plain data out: no process, no UI.

export interface Environment {
  /** Where `corpora tui` was started; relative paths are read against it. */
  cwd: string;
  home: string;
  /** Set inside a Rex terminal: commands can run in a pane of their own. */
  inRex: boolean;
}

/** An absolute path for what was typed: `~` and relative paths are resolved. */
export function resolvePath(typed: string, env: Environment): string {
  const path = typed.trim();
  if (path === "") return "";
  if (path === "~") return env.home || path;
  if (path.startsWith("~/") && env.home) return `${env.home}/${path.slice(2)}`;
  if (path.startsWith("/") || env.cwd === "") return path;
  return `${env.cwd.replace(/\/+$/, "")}/${path.replace(/^\.\//, "")}`;
}

/** The bundle directory a source converts to when none is named: beside it. */
export function defaultOutput(source: string): string {
  const trimmed = source.replace(/\/+$/, "");
  const slash = trimmed.lastIndexOf("/");
  const directory = slash >= 0 ? trimmed.slice(0, slash + 1) : "";
  const name = trimmed.slice(slash + 1).replace(/(\.tei)?\.[A-Za-z0-9]+$/, "");
  return `${directory}${name || "corpus"}-tf`;
}

export interface ConvertRequest {
  source: string;
  output: string;
  repair: boolean;
}

export function convertArgs(request: ConvertRequest, env: Environment): string[] {
  const source = resolvePath(request.source, env);
  const output = resolvePath(request.output, env) || defaultOutput(source);
  const args = ["convert", source, "--output", output];
  if (request.repair) args.push("--repair");
  return args;
}

export function validateArgs(corpus: string, env: Environment): string[] {
  return ["validate", resolvePath(corpus, env), "--json"];
}

export function indexArgs(corpus: string, env: Environment): string[] {
  return ["show", resolvePath(corpus, env), "--json"];
}

export function passagesArgs(corpus: string, ref: string, env: Environment): string[] {
  return ["show", resolvePath(corpus, env), "--ref", ref, "--limit", "20", "--json"];
}

export function nodeArgs(corpus: string, node: number, env: Environment): string[] {
  return ["show", resolvePath(corpus, env), "--node", String(node), "--json"];
}

/** The same command, run in a Rex pane below the app instead of inside it. */
export function inRexPane(args: string[], label: string): string[] {
  return ["rex", "run", "--where", "below", "--label", label, ...args.filter((a) => a !== "--json")];
}

/** The last line of `stdout` that is a JSON object: the commands' result. */
export function lastJson(stdout: string): Record<string, unknown> | null {
  const lines = stdout.split(/\r?\n/);
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i].trim();
    if (!line.startsWith("{")) continue;
    try {
      const value = JSON.parse(line);
      if (value && typeof value === "object" && !Array.isArray(value)) return value;
    } catch {
      // Not JSON after all: keep looking.
    }
  }
  return null;
}

export interface Outcome {
  ok: boolean;
  /** What to tell the user when it did not work. */
  message: string;
  data: Record<string, unknown> | null;
}

/** Reads a finished `--json` command: exit 0 or 1 with a result, or an error. */
export function readOutcome(code: number | null | undefined, stdout: string, stderr: string): Outcome {
  const data = lastJson(stdout);
  if (data && typeof data.error === "string") {
    return { ok: false, message: data.error, data: null };
  }
  if (data && (code === 0 || code === 1)) return { ok: true, message: "", data };
  const lines = stderr.trim().split(/\r?\n/).filter((line) => line.trim() !== "");
  const detail = lines.length > 0 ? lines[lines.length - 1].trim() : "";
  return {
    ok: false,
    message: detail || `corpora exited with status ${code ?? "unknown"}`,
    data: null,
  };
}

export interface Section {
  title: string;
  ref: string;
  depth: number;
}

/** The index's two-level section tree as rows to list. */
export function sectionRows(index: Record<string, unknown> | null): Section[] {
  const sections = (index?.sections ?? null) as { items?: unknown[] } | null;
  const rows: Section[] = [];
  for (const item of (sections?.items ?? []) as Record<string, unknown>[]) {
    rows.push({ title: String(item.title ?? item.ref ?? ""), ref: String(item.ref ?? ""), depth: 0 });
    for (const child of (item.children ?? []) as Record<string, unknown>[]) {
      rows.push({ title: String(child.title ?? child.ref ?? ""), ref: String(child.ref ?? ""), depth: 1 });
    }
  }
  return rows;
}

/** `name: value` lines of a flat record, for stats, checks and features. */
export function recordLines(record: unknown): string[] {
  if (!record || typeof record !== "object") return [];
  return Object.entries(record as Record<string, unknown>).map(([name, value]) => {
    const shown = value === true ? "pass" : value === false ? "FAIL" : value === null ? "n/a" : String(value);
    return `${name}: ${shown}`;
  });
}
