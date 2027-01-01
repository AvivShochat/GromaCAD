# Let an AI work in Groma

An AI agent such as Claude or ChatGPT can do everything you can do in Groma: sketch and model parts (also from equations, e.g. a propeller blade), build assemblies, set up and run simulations, read the results, take screenshots, and show you things on screen.

1. Open the document menu (☰) → **Connect an AI agent…**
2. Find your AI app in the list (Claude Desktop, Claude Code, ChatGPT desktop app and Codex, Cursor, Windsurf, VS Code, Gemini CLI, LM Studio) and click **Add**. Groma adds itself to that app's settings and keeps everything else (a backup is made).
3. Restart that app. For Claude Desktop, quit it from the tray icon (by the clock) → **Quit**, then open it again.
4. Ask the AI in plain words, e.g. *"Make a 10 mm tube bent into an S and tell me the pressure drop at 5 L/min of water."*

If Groma doesn't show up in Claude Desktop, use **Claude Desktop extension → Download** in the same window, then in Claude: Settings › Extensions › Advanced settings › **Install Extension…** and pick the file. Other apps: **Other AI tools** shows a config to copy, or the address to connect to while Groma runs.

To show it what you mean, select it in the window, or pin comments to the model for later: [Show your AI what to change](#comments).

## ChatGPT and Codex

One **Add** covers the ChatGPT desktop app, Codex in the terminal and Codex in your code editor. Restart the ChatGPT app, or start a new Codex session, then ask it to build something in Groma. ChatGPT in a web browser can't reach Groma, so use the desktop app.

Codex makes ordinary edits without asking each time. It still asks before it deletes something, writes a file or downloads.

## Let it show you things

The agent can work the window as well as the model. Ask for example:

- *"Show me the assembly pulled apart"* or *"Cut it open along the middle."*
- *"Zoom in on the hinge and play its motion."*
- *"Hide everything but the lid."*
- Select a face or edge, then *"Round this"* or *"How far is this from the edge?"* The agent sees what you have selected.

It won't close a dialog or sketch you have open. With several Groma windows open, it uses the one you touched last.

## While it works

You can watch it work in the window, and undo anything it did with **Ctrl+Z**.

> Once Groma is added to an AI app, **Help (?) › Live demos** also has **What your AI agent can do here**: it sends the same tool calls an agent sends and you watch the part being built live, then copy a prompt to try with your own agent.
