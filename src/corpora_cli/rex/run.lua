-- Runs one command in a Rex pane and reports how it ended.
--
--   rex do run.lua --args '{"argv": ["corpora", "validate", "book-tf"]}'
--
-- Arguments:
--   argv     list    the program and its arguments (required)
--   where    string  "below" (default), "right", or "window" for a new tab
--   label    string  the pane's label
--   cwd      string  the working directory
--   ratio    number  the share the existing pane keeps, 0 to 1 (default 0.6)
--   wait     boolean wait for the command to exit (default true)
--   timeout  number  seconds to wait before giving up
--
-- Prints one JSON object: {"block_id": ..., "exit_code": ..., "mac": {...}}.
-- With `wait` the script exits with the command's status.
--
-- The Rex Mac app is driven through its own actions: a new tab is brought
-- forward with `session.select`, and a failed command's tab is flagged with
-- `client.tab.unread` (its pane is zoomed too). `mac` records each action the
-- app accepted. With no app attached the server does the focusing instead.

local args = rex.args
local argv = args.argv
if type(argv) ~= "table" or #argv == 0 then
  error("argv is required: a list with the program and its arguments", 0)
end

local where = args.where or "below"
local label = args.label or argv[1]

local block = rex.layout.block{
  flavor  = "com.superlogical.terminal.shell",
  options = {
    command = argv,
    cwd     = args.cwd,
    exit    = { on_completion = false },  -- keep the output on screen
  },
}

local mac_actions = {}

-- Asks the Mac app to perform one of its actions; false when there is no app
-- attached or it refuses. Never fails the run.
local function mac(name, action_args)
  local ok = pcall(rex.client.queue, name, action_args)
  mac_actions[name] = ok
  return ok
end

local created, err
if where == "window" then
  created, err = rex.session.new_window{ layout = block, window_label = label, focus = false }
  if err == nil and not mac("session.select",
      { session_id = rex.session_id, window_id = created.window_id }) then
    rex.session.focus_window{ window_id = created.window_id }
  end
elseif where == "below" or where == "right" then
  created, err = rex.session.new_split{
    anchor_id = rex.block_id,
    direction = where == "right" and "horizontal" or "vertical",
    side      = "after",
    ratio     = args.ratio or 0.6,
    focus     = false,
    layout    = block,
  }
else
  error('where must be "below", "right" or "window"', 0)
end
if err ~= nil then error(err, 0) end

local block_id = created.block_ids[1]
rex.session.set_block_label{ block_id = block_id, label = label }

local result = { block_id = block_id, window_id = created.window_id, mac = mac_actions }

if args.wait ~= false then
  local ev = rex.wait("terminal.child_exited", { block_id = block_id }, args.timeout)
  if ev == nil then
    result.timed_out = true
    print(rex.json.encode(result))
    rex.stop(124)
  end
  result.exit_code = ev.exit_code
  if ev.exit_code ~= 0 then
    if where ~= "window" then
      rex.session.zoom_block{ block_id = block_id, zoom = true }
    end
    -- Flag the tab in the Mac app so a failure in the background is seen.
    mac("client.tab.unread", { block_id = block_id, unread = true })
  end
end

print(rex.json.encode(result))
if result.exit_code ~= nil and result.exit_code ~= 0 then
  rex.stop(result.exit_code)
end
