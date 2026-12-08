# Using photos-toolkit from Claude

The toolkit's server (`photos-toolkit-server`) speaks the Model Context Protocol, so Claude can call its
tools: scan a folder, find duplicates, preview groups, plan albums, write reports. Claude Desktop and
Claude Code start the server on **your computer**, so it can read your photo folders. Chat on the web
cannot reach your computer's files, so use one of the two apps below.

The server never deletes or changes your photos. Creating albums still needs `dry_run=false` and `confirm=true`.

## Before you start (once)

```bash
cd ~/projects/photos-toolkit
uv sync                      # installs everything now, so Claude does not wait for it on first start
uv run photos-toolkit-client setup
```

Find the **full path** of `uv` and of the project; both are needed below:

| System | uv path | project path |
|---|---|---|
| macOS / Linux | `which uv` | `pwd` (inside the project) |
| Windows PowerShell | `(Get-Command uv).Source` | `(Get-Location).Path` |

## Claude Code

Run this once, from any folder (`--scope user` makes it available in every project):

```bash
claude mcp add --scope user photos-toolkit -- uv run --directory /FULL/PATH/TO/photos-toolkit photos-toolkit-server
```

Everything after `--` is the server command. Put Claude's own options (`--scope`, `--env`) before the name.
Optional settings go in with `--env`, and another option must sit between `--env ...` and the name:

```bash
claude mcp add --scope user --env PHOTOS_TOOLKIT_ALBUMS_DIR=/Users/you/Pictures/albums --transport stdio photos-toolkit -- uv run --directory /FULL/PATH/TO/photos-toolkit photos-toolkit-server
```

Check it:

```bash
claude mcp list              # photos-toolkit should show as connected
claude mcp get photos-toolkit
claude mcp remove photos-toolkit --scope user      # to undo
```

Inside a Claude Code session, `/mcp` shows the server and lets you reconnect it. If `claude mcp list` says
the folder is not trusted, run `claude` once in a normal folder and accept the trust prompt.

## Claude Desktop

1. Open **Claude menu, Settings, Developer, Edit Config**. That opens `claude_desktop_config.json`
   (macOS `~/Library/Application Support/Claude/`, Windows `%APPDATA%\Claude\`).
2. Add the server. Use the **full path to `uv`**: a desktop app does not see the PATH of your terminal, so a
   bare `uv` often fails with "spawn uv ENOENT".

macOS / Linux:

```json
{
  "mcpServers": {
    "photos-toolkit": {
      "command": "/Users/YOU/.local/bin/uv",
      "args": ["run", "--directory", "/Users/YOU/projects/photos-toolkit", "photos-toolkit-server"]
    }
  }
}
```

Windows (double every backslash):

```json
{
  "mcpServers": {
    "photos-toolkit": {
      "command": "C:\\Users\\YOU\\.local\\bin\\uv.exe",
      "args": ["run", "--directory", "C:\\Users\\YOU\\projects\\photos-toolkit", "photos-toolkit-server"]
    }
  }
}
```

If the file already has other servers, add `photos-toolkit` next to them inside the same `mcpServers`.
To set a default albums or reports folder, add `"env": {"PHOTOS_TOOLKIT_ALBUMS_DIR": "/Users/YOU/Pictures/albums"}`
next to `args`.

3. **Quit Claude Desktop completely and open it again.**
4. Open the connectors list in the chat box (the "+" button, then Connectors). `photos-toolkit` should be there with its tools.

Logs, when something is wrong: macOS `~/Library/Logs/Claude/mcp-server-photos-toolkit.log` and `mcp.log`;
Windows `%APPDATA%\Claude\logs`.

## Try it

Ask Claude, in your own words, for example:

> Scan `/Users/YOU/Pictures/holiday-2024`, then find duplicate and similar photos and show me the biggest group.

> Plan album folders for the similar photos in `~/Pictures/albums-test`. Only a dry run.

The ready-made prompts `match_review_groups`, `albums_organize_by_similarity`, `library_monthly_cleanup` and `edit_crop_screenshots`
are listed by the app next to the tools.

## Common errors

- **Server not listed (Desktop):** the JSON is invalid (a missing comma is the usual cause), or Claude was not fully
  quit. Paste the file into a JSON checker, save, quit from the menu (not just the window), reopen.
- **`spawn uv ENOENT`:** `command` is not the full path to `uv`.
- **Connects, then drops after a few seconds:** the first start was still installing packages. Run `uv sync` in the project, restart.
- **`No such file or directory` / project not found:** the `--directory` path is wrong or relative. Use the full path.
- **Claude says it cannot read your folder:** you are using the web chat, not Desktop or Code, or the folder path is misspelled.
  Tools only read folders you name.
- **Works in the terminal but not in Claude:** run exactly the registered command in a terminal.
  It must wait silently for input. Press Ctrl+C. Any error text printed there is what Claude sees too.