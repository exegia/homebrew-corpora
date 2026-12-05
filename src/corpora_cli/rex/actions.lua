-- Rex actions for corpora: command palette entries and bindable names.
--
-- Load it from your Rex configuration file, then `rex config reload`:
--
--   dofile("<the path `corpora rex scripts` prints>/actions.lua")
--   rex.bind("shift+cmd+k", "corpora_workspace")
--
-- Each action opens a pane and returns at once; the pane keeps the output.
--
-- The panes run `corpora` from the shell's PATH. To use another one, set
-- `corpora_command` before loading this file:
--
--   corpora_command = "/opt/homebrew/bin/corpora"

local shell = "com.superlogical.terminal.shell"
local corpora = rawget(_G, "corpora_command") or "corpora"

local function pane(argv, label, cwd)
  local split, err = rex.session.new_split{
    direction = "vertical",
    side      = "after",
    ratio     = 0.6,
    focus     = false,
    layout    = rex.layout.block{
      flavor  = shell,
      options = { command = argv, cwd = cwd, exit = { on_completion = false } },
    },
  }
  if err ~= nil then error(err, 0) end
  rex.session.set_block_label{ block_id = split.block_ids[1], label = label }
  return { block_id = split.block_ids[1] }
end

rex.action{
  name        = "corpora_workspace",
  title       = "Corpora: Open Workspace",
  description = "A tab with the corpora terminal app beside a shell.",
  category    = "Corpora",
  keywords    = "corpus text-fabric tui",
  args        = { cwd = "string?" },
  run         = function(ctx, args)
    local window, err = rex.session.new_window{
      window_label = "corpora",
      layout       = rex.layout.horizontal(0.62,
        rex.layout.block{
          flavor  = shell,
          options = { command = { corpora, "tui" }, cwd = args.cwd,
                      exit = { on_completion = false } },
        },
        rex.layout.block{ flavor = shell, options = { cwd = args.cwd } }),
    }
    if err ~= nil then error(err, 0) end
    return { window_id = window.window_id }
  end,
}

rex.action{
  name        = "corpora_convert",
  title       = "Corpora: Convert Source",
  description = "Convert an EPUB, TEI or PDF source to a Text-Fabric bundle in a pane below.",
  category    = "Corpora",
  keywords    = "epub tei pdf text-fabric",
  args        = { source = "string", output = "string?", cwd = "string?" },
  run         = function(ctx, args)
    local argv = { corpora, "convert", args.source }
    if args.output ~= nil then
      argv[#argv + 1] = "--output"
      argv[#argv + 1] = args.output
    end
    return pane(argv, "convert", args.cwd)
  end,
}

rex.action{
  name        = "corpora_validate",
  title       = "Corpora: Validate Corpus",
  description = "Check a Text-Fabric bundle or archive in a pane below.",
  category    = "Corpora",
  keywords    = "validate text-fabric context-fabric",
  args        = { corpus = "string", cwd = "string?" },
  run         = function(ctx, args)
    return pane({ corpora, "validate", args.corpus }, "validate", args.cwd)
  end,
}

rex.action{
  name        = "corpora_show",
  title       = "Corpora: Browse Corpus",
  description = "Print a corpus's sections and node types in a pane below.",
  category    = "Corpora",
  keywords    = "browse sections context-fabric",
  args        = { corpus = "string", ref = "string?", cwd = "string?" },
  run         = function(ctx, args)
    local argv = { corpora, "show", args.corpus }
    if args.ref ~= nil then
      argv[#argv + 1] = "--ref"
      argv[#argv + 1] = args.ref
    end
    return pane(argv, "show", args.cwd)
  end,
}
