// The corpora terminal app: convert, validate and browse through the `corpora`
// command. Run it with `corpora tui` (that is `nsh run App.tsx --target tui`).
import { mount, Scroll, signal, Text, View } from "nsh";
import { Button, Checkbox, Input } from "nsh/base";
import process, { run, spawn } from "process";
import {
  convertArgs,
  defaultOutput,
  type Environment,
  indexArgs,
  inRexPane,
  nodeArgs,
  passagesArgs,
  readOutcome,
  recordLines,
  resolvePath,
  type Section,
  sectionRows,
  validateArgs,
} from "./src/commands";

const TEN_MINUTES = 600_000;

function environment(): Environment {
  let env: Record<string, string> = {};
  try {
    env = process.env;
  } catch {
    // No process access on this platform: paths are used as typed.
  }
  return {
    cwd: env.CORPORA_TUI_CWD ?? "",
    home: env.HOME ?? "",
    inRex: Boolean(env.REX_BLOCK || env.REX_SESSION),
  };
}

type Screen = "convert" | "validate" | "browse";

function ScreenTab(props: { name: Screen; title: string; current: () => Screen; onSelect: (s: Screen) => void }) {
  return (
    <Button
      role="tab"
      selected={props.current() === props.name}
      onPress={() => props.onSelect(props.name)}
      class="px-3 py-1 rounded-(--radius) selected:bg-primary hover:bg-muted"
    >
      <Text
        class="text-foreground"
        classList={{ "text-primary-foreground font-semibold": props.current() === props.name }}
      >
        {props.title}
      </Text>
    </Button>
  );
}

function Field(props: { label: string; value: () => string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <View class="gap-1">
      <Text class="text-muted-foreground">{props.label}</Text>
      <Input
        value={props.value()}
        onChange={({ value }) => props.onChange(value)}
        placeholder={props.placeholder}
        accessibilityLabel={props.label}
        class="border border-border rounded-(--radius) px-2 py-1 text-foreground"
      />
    </View>
  );
}

function Action(props: { title: string; busy: () => boolean; onPress: () => void }) {
  return (
    <Button
      onPress={props.onPress}
      disabled={props.busy()}
      busy={props.busy()}
      class="self-start px-4 py-1 rounded-(--radius) bg-primary disabled:opacity-50"
    >
      <Text class="text-primary-foreground font-semibold">{props.busy() ? "Working…" : props.title}</Text>
    </Button>
  );
}

function Lines(props: { title: string; lines: () => string[] }) {
  return (
    <If when={props.lines().length > 0}>
      <View class="gap-1 border border-border rounded-(--radius) p-3">
        <Text class="font-semibold text-foreground">{props.title}</Text>
        <Each of={props.lines()} key="index">
          {(line) => <Text class="text-foreground">{line()}</Text>}
        </Each>
      </View>
    </If>
  );
}

function App() {
  const env = environment();
  const screen = signal<Screen>("convert");
  const busy = signal(false);
  const status = signal("");
  const failed = signal(false);
  const usePane = signal(false);

  // Convert
  const source = signal("");
  const output = signal("");
  const repair = signal(false);
  const log = signal<string[]>([]);

  // Validate and browse share the corpus: what was just converted is next.
  const corpus = signal("");
  const verdict = signal<Record<string, unknown> | null>(null);
  const sections = signal<Section[]>([]);
  const nodeTypes = signal<string[]>([]);
  const passages = signal<{ node: number; ref: string; text: string }[]>([]);
  const passagesOf = signal("");
  const node = signal<string[]>([]);

  function finish(message: string, isFailure: boolean) {
    busy.set(false);
    failed.set(isFailure);
    status.set(message);
  }

  /** Runs a `--json` command and hands its result to `done`. */
  async function query(args: string[], done: (data: Record<string, unknown>) => string) {
    busy.set(true);
    status.set(`corpora ${args[0]}…`);
    try {
      const result = await run("corpora", args, { timeoutMs: TEN_MINUTES });
      const outcome = readOutcome(result.code, result.stdout, result.stderr);
      if (!outcome.ok || outcome.data === null) return finish(outcome.message, true);
      finish(done(outcome.data), false);
    } catch (error) {
      finish(String((error as Error)?.message ?? error), true);
    }
  }

  /** Runs a command to the end, showing each line it prints as it arrives. */
  function stream(args: string[], done: (code: number, stdout: string[]) => void) {
    busy.set(true);
    log.set([]);
    const printed: string[] = [];
    try {
      const child = spawn("corpora", args, { lines: true });
      child.on("stdout", (line) => {
        printed.push(line);
        log.update((lines) => [...lines, line]);
      });
      child.on("stderr", (line) => log.update((lines) => [...lines.slice(-200), line]));
      child.on("exit", (result) => {
        if (result.error) return finish(result.error, true);
        done(result.code ?? 1, printed);
      });
    } catch (error) {
      finish(String((error as Error)?.message ?? error), true);
    }
  }

  function convert() {
    if (source().trim() === "") return finish("Name a source: an EPUB, TEI or PDF file.", true);
    const args = convertArgs({ source: source(), output: output(), repair: repair() }, env);
    const target = args[3];
    status.set(`Converting to ${target}…`);
    const command = usePane() ? inRexPane(args, "convert") : args;
    stream(command, (code) => {
      if (code !== 0) return finish(`Conversion failed (exit ${code}).`, true);
      corpus.set(target);
      finish(`Converted: ${target}`, false);
    });
  }

  function validate() {
    if (corpus().trim() === "") return finish("Name a corpus: a bundle directory or an archive.", true);
    verdict.set(null);
    if (usePane()) {
      const args = inRexPane(validateArgs(corpus(), env), "validate");
      status.set("Validating in a Rex pane…");
      return stream(args, (code) =>
        finish(code === 0 ? "Valid (see the pane below)." : `Not valid (exit ${code}; see the pane).`, code !== 0),
      );
    }
    query(validateArgs(corpus(), env), (data) => {
      verdict.set(data);
      failed.set(data.valid !== true);
      return data.valid === true ? "Validation: valid" : "Validation: INVALID";
    });
  }

  function browse() {
    if (corpus().trim() === "") return finish("Name a corpus: a bundle directory or an archive.", true);
    passages.set([]);
    node.set([]);
    query(indexArgs(corpus(), env), (data) => {
      const rows = sectionRows(data);
      sections.set(rows);
      nodeTypes.set(
        ((data.node_types ?? []) as Record<string, unknown>[]).map(
          (row) => `${row.type}${row.is_slot ? " (slot)" : ""}: ${row.count}`,
        ),
      );
      return `${rows.length} sections`;
    });
  }

  function open(ref: string) {
    node.set([]);
    query(passagesArgs(corpus(), ref, env), (data) => {
      const rows = ((data.passages ?? []) as Record<string, unknown>[]).map((p) => ({
        node: Number(p.node ?? 0),
        ref: String(p.ref ?? ""),
        text: String(p.text ?? ""),
      }));
      passages.set(rows);
      passagesOf.set(ref);
      return `${rows.length} passages under ${ref}`;
    });
  }

  function inspect(number: number) {
    query(nodeArgs(corpus(), number, env), (data) => {
      node.set([
        `node ${data.node} (${data.otype}), slots ${data.first_slot}–${data.last_slot}`,
        ...recordLines(data.features),
      ]);
      return `Node ${number}`;
    });
  }

  return (
    <View class="flex-1 bg-background p-2 gap-2">
      <View class="flex-row items-center gap-2">
        <Text class="font-bold text-foreground">corpora</Text>
        <ScreenTab name="convert" title="Convert" current={screen} onSelect={screen.set} />
        <ScreenTab name="validate" title="Validate" current={screen} onSelect={screen.set} />
        <ScreenTab name="browse" title="Browse" current={screen} onSelect={screen.set} />
        <If when={env.inRex}>
          <Checkbox
            checked={usePane()}
            onChange={({ checked }) => usePane.set(checked)}
            accessibilityLabel="Run in a Rex pane"
            class="flex-row items-center gap-1 ml-4"
          >
            <Text class="text-muted-foreground">Run in a Rex pane</Text>
          </Checkbox>
        </If>
      </View>

      <Scroll class="flex-1">
        <View class="gap-3 p-1">
          <If when={screen() === "convert"}>
            <View class="gap-3">
              <Field label="Source" value={source} onChange={source.set} placeholder="book.epub, edition.xml or scan.pdf" />
              <Field
                label="Output bundle"
                value={output}
                onChange={output.set}
                placeholder={source().trim() ? defaultOutput(resolvePath(source(), env)) : "beside the source, named <source>-tf"}
              />
              <Checkbox
                checked={repair()}
                onChange={({ checked }) => repair.set(checked)}
                accessibilityLabel="Repair EPUB"
                class="flex-row items-center gap-1"
              >
                <Text class="text-foreground">Repair the EPUB before converting</Text>
              </Checkbox>
              <Action title="Convert" busy={busy} onPress={convert} />
              <Lines title="Converter output" lines={log} />
            </View>
          </If>

          <If when={screen() === "validate"}>
            <View class="gap-3">
              <Field label="Corpus" value={corpus} onChange={corpus.set} placeholder="a bundle directory, or a .zip / .corpus archive" />
              <Action title="Validate" busy={busy} onPress={validate} />
              <If when={verdict()}>
                {(result) => (
                  <View class="gap-2">
                    <Lines title="Checks" lines={() => recordLines(result().checks)} />
                    <Lines title="Stats" lines={() => recordLines(result().stats)} />
                    <Lines title="Reasons" lines={() => ((result().reasons ?? []) as unknown[]).map(String)} />
                  </View>
                )}
              </If>
            </View>
          </If>

          <If when={screen() === "browse"}>
            <View class="gap-3">
              <Field label="Corpus" value={corpus} onChange={corpus.set} placeholder="a bundle directory, or a .zip / .corpus archive" />
              <Action title="Load sections" busy={busy} onPress={browse} />
              <If when={sections().length > 0}>
                <View class="gap-1 border border-border rounded-(--radius) p-3">
                  <Text class="font-semibold text-foreground">Sections</Text>
                  <Each of={sections()} key={(row) => row.ref}>
                    {(row) => (
                      <Button onPress={() => open(row().ref)} class="hover:bg-muted" accessibilityLabel={`Open ${row().ref}`}>
                        <Text class="text-foreground">{`${row().depth > 0 ? "  └ " : ""}${row().title}`}</Text>
                      </Button>
                    )}
                  </Each>
                </View>
              </If>
              <If when={passages().length > 0}>
                <View class="gap-1 border border-border rounded-(--radius) p-3">
                  <Text class="font-semibold text-foreground">{`Passages: ${passagesOf()}`}</Text>
                  <Each of={passages()} key={(row) => row.node}>
                    {(row) => (
                      <Button onPress={() => inspect(row().node)} class="hover:bg-muted" accessibilityLabel={`Inspect node ${row().node}`}>
                        <Text class="text-foreground line-clamp-3">{`${row().ref}  ${row().text}`}</Text>
                      </Button>
                    )}
                  </Each>
                </View>
              </If>
              <Lines title="Node" lines={node} />
              <Lines title="Node types" lines={nodeTypes} />
            </View>
          </If>
        </View>
      </Scroll>

      <Text classList={{ "text-destructive": failed(), "text-muted-foreground": !failed() }}>
        {status() || "Tab moves between controls · Enter presses · Ctrl+C quits"}
      </Text>
    </View>
  );
}

mount(App);
