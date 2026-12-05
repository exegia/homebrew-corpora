import { expect, open, test } from "nsh/test";
import {
  convertArgs,
  defaultOutput,
  inRexPane,
  lastJson,
  readOutcome,
  recordLines,
  resolvePath,
  sectionRows,
} from "./src/commands";

const env = { cwd: "/work", home: "/home/me", inRex: false };

test("paths are read against where corpora tui was started", () => {
  expect(resolvePath("book.epub", env)).toBe("/work/book.epub");
  expect(resolvePath("./tei/", env)).toBe("/work/tei/");
  expect(resolvePath("~/books/a.pdf", env)).toBe("/home/me/books/a.pdf");
  expect(resolvePath("/abs/a.epub", env)).toBe("/abs/a.epub");
  expect(resolvePath("  ", env)).toBe("");
});

test("a conversion without an output lands beside its source", () => {
  expect(defaultOutput("/work/book.epub")).toBe("/work/book-tf");
  expect(defaultOutput("/work/edition.tei.xml")).toBe("/work/edition-tf");
  expect(convertArgs({ source: "book.epub", output: "", repair: true }, env)).toEqual([
    "convert",
    "/work/book.epub",
    "--output",
    "/work/book-tf",
    "--repair",
  ]);
});

test("a Rex pane runs the same command without --json", () => {
  expect(inRexPane(["validate", "/work/book-tf", "--json"], "validate")).toEqual([
    "rex", "run", "--where", "below", "--label", "validate", "validate", "/work/book-tf",
  ]);
});

test("results are the last JSON line; errors keep their message", () => {
  expect(lastJson('chatter\n{"valid": true}\n')).toEqual({ valid: true });
  expect(readOutcome(1, '{"valid": false, "reasons": ["x"]}', "").ok).toBe(true);
  expect(readOutcome(2, '{"error": "not installed", "code": "core_unavailable"}', "").message).toBe("not installed");
  expect(readOutcome(2, "", "boom\n").message).toBe("boom");
  expect(recordLines({ a: true, b: false, c: null, d: 3 })).toEqual(["a: pass", "b: FAIL", "c: n/a", "d: 3"]);
});

test("the section tree becomes rows", () => {
  const rows = sectionRows({
    sections: { items: [{ title: "Chapter 1", ref: "ch 1", children: [{ title: "1:1", ref: "ch 1 1" }] }] },
  });
  expect(rows).toEqual([
    { title: "Chapter 1", ref: "ch 1", depth: 0 },
    { title: "1:1", ref: "ch 1 1", depth: 1 },
  ]);
});

const fakes = {
  process: {
    run: (_command: string, args: string[]) => {
      if (args[0] === "validate") {
        return {
          code: 0,
          stdout: JSON.stringify({ valid: true, checks: { text_fabric_load: true }, stats: { max_slot: 103 }, reasons: [] }),
          stderr: "",
        };
      }
      if (args.includes("--node")) {
        return {
          code: 0,
          stdout: JSON.stringify({ node: 7, otype: "word", first_slot: 1, last_slot: 1, features: { lemma: "in" } }),
          stderr: "",
        };
      }
      if (args.includes("--ref")) {
        return { code: 0, stdout: JSON.stringify({ passages: [{ node: 7, ref: "ch 1 1", text: "In the beginning" }] }), stderr: "" };
      }
      return {
        code: 0,
        stdout: JSON.stringify({
          sections: { items: [{ title: "Chapter 1", ref: "ch 1", children: [] }] },
          node_types: [{ type: "word", count: 3, is_slot: true }],
        }),
        stderr: "",
      };
    },
  },
};

const viewport = { width: 800, height: 600 };

/** The app with `corpora` faked, or `null` on a real target (`--target tui`),
 * where stand-ins are not available and the app would run the real command. */
async function openFaked() {
  try {
    return await open("./App.tsx", { platform: "macos", ...viewport, modules: fakes });
  } catch (error) {
    if ((error as { code?: string }).code === "ERR_NSH_TEST_UNSUPPORTED") return null;
    if (String((error as Error).message).includes("unsupported on --target")) return null;
    throw error;
  }
}

test("the three screens are reachable (also on a real terminal)", async () => {
  const app = (await openFaked()) ?? (await open("./App.tsx"));
  expect(app.texts()).toContain("Source");
  await app.press("Validate");
  await app.waitFor("text:Corpus");
  expect(app.texts()).not.toContain("Source");
  await app.press("Browse");
  await app.waitFor("text:Load sections");
});

test("validating shows the verdict and the checks", async () => {
  const app = await openFaked();
  if (app === null) return; // needs the faked command: headless only
  await app.press("Validate");
  await app.type("label:Corpus", "book-tf");
  await app.press("text:Validate >> nth=1");
  await app.waitFor("text:Validation: valid");
  expect(app.texts()).toContain("text_fabric_load: pass");
  expect(app.texts()).toContain("max_slot: 103");
});

test("browsing lists sections, opens passages and inspects a node", async () => {
  const app = await openFaked();
  if (app === null) return; // needs the faked command: headless only
  await app.press("Browse");
  await app.type("label:Corpus", "book-tf");
  await app.press("Load sections");
  await app.waitFor("text:Chapter 1");
  expect(app.texts()).toContain("word (slot): 3");
  await app.press("Chapter 1");
  await app.waitFor("text:ch 1 1  In the beginning");
  await app.press("text:ch 1 1  In the beginning");
  await app.waitFor("text:lemma: in");
});
