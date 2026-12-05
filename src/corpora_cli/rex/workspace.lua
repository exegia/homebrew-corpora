-- Opens a "corpora" tab: the terminal app on the left, a shell on the right.
--
--   rex do workspace.lua --args '{"tui": ["corpora", "tui"], "cwd": "/path/to/work"}'
--
-- Arguments:
--   tui    list    the command that starts the terminal app (default: corpora tui)
--   cwd    string  the working directory of both panes
--   ratio  number  the share the terminal app gets, 0 to 1 (default 0.62)
--
-- The tab is brought forward by the Rex Mac app's own `session.select` action;
-- with no app attached the server focuses it instead.
--
-- Prints one JSON object:
--   {"window_id": ..., "tui_block_id": ..., "shell_block_id": ..., "shown_by": "mac"|"server"}

local args = rex.args
local shell = "com.superlogical.terminal.shell"
local tui = args.tui
if type(tui) ~= "table" or #tui == 0 then tui = { "corpora", "tui" } end

local window, err = rex.session.new_window{
  window_label = args.label or "corpora",
  focus        = false,
  layout       = rex.layout.horizontal(args.ratio or 0.62,
    rex.layout.block{
      flavor  = shell,
      options = { command = tui, cwd = args.cwd, exit = { on_completion = false } },
    },
    rex.layout.block{ flavor = shell, options = { cwd = args.cwd } }),
}
if err ~= nil then error(err, 0) end

rex.session.set_block_label{ block_id = window.block_ids[1], label = "corpora" }
rex.session.set_block_label{ block_id = window.block_ids[2], label = "shell" }

local shown_by = "mac"
if not pcall(rex.client.queue, "session.select",
    { session_id = rex.session_id, window_id = window.window_id }) then
  shown_by = "server"
  rex.session.focus_window{ window_id = window.window_id }
end

print(rex.json.encode{
  window_id      = window.window_id,
  tui_block_id   = window.block_ids[1],
  shell_block_id = window.block_ids[2],
  shown_by       = shown_by,
})
