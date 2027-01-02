# Let an AI work in Groma

An AI agent such as Claude or ChatGPT can do everything you can do in Groma: sketch and model parts (also from equations, e.g. a propeller blade), build assemblies, set up and run simulations, read the results, take screenshots, and show you things on screen.

1. Open the document menu (☰) → **Connect an AI agent…**
2. Find your AI app in the list (Claude Desktop, Claude Code, ChatGPT desktop app and Codex, Cursor, Windsurf, VS Code, Antigravity, Gemini CLI, LM Studio) and click **Add**. Groma adds itself to that app's settings and keeps everything else (a backup is made).
3. Restart that app. For Claude Desktop, quit it from the tray icon (by the clock) → **Quit**, then open it again.
4. Ask the AI in plain words, e.g. *"Make a 10 mm tube bent into an S and tell me the pressure drop at 5 L/min of water."*

If Groma doesn't show up in Claude Desktop, use **Claude Desktop extension → Download** in the same window, then in Claude: Settings › Extensions › Advanced settings › **Install Extension…** and pick the file. Other apps: **Other AI tools** shows a config to copy, or the address to connect to while Groma runs.

To show it what you mean, select it in the window, or pin comments to the model for later: [Show your AI what to change](#comments).

## ChatGPT and Codex

One **Add** covers the ChatGPT desktop app, Codex in the terminal and Codex in your code editor. Restart the ChatGPT app, or start a new Codex session, then ask it to build something in Groma. ChatGPT in a web browser can't reach Groma, so use the desktop app.

Codex makes ordinary edits without asking each time. It still asks before it deletes something, writes a file or downloads.

## Antigravity

One **Add** covers the Antigravity app, its code editor and its command line (agy). Restart it, then ask it to build something in Groma. Antigravity asks before it uses a tool it doesn't know yet, and you can let it use all of Groma's.

Gemini CLI is a different app from Google with its own **Add**. If you only have Antigravity, the list says Gemini CLI wasn't found.

## Decide what it may change

The first time an AI app connects, Groma asks you, and shows which program it is. After that, **☰ → AI agent permissions…** sets what it asks about:

| Setting | Groma asks before |
|---|---|
| **Ask before every change** | anything that changes a design, a project or a file |
| **Ask before big steps** | new or renamed projects, deleting tabs, versions, comments and saved features, going back to an older version, files, downloads and other programs |
| **Ask only about files, downloads and other programs** | saving a file, reading one by its location, downloading from the internet, opening your slicer. This is how it starts |
| **Allow everything** | nothing |

Looking at your designs never asks. **Choose for each kind of change** mixes these, and each app you allowed can have its own setting. **Remove** an app and Groma asks about it again.

When a question comes, **Allow for an hour** covers the same kind of change by that app, so a long job doesn't stop at every step. If you don't answer within two minutes, or no Groma window is open, a change Groma has to ask about is refused. The AI can't change these settings.

> These settings cover what an AI does through Groma's tools. They can't stop a harmful program that already runs on your computer.

## Let it show you things

The agent can work the window as well as the model. Ask for example:

- *"Show me the assembly pulled apart"* or *"Cut it open along the middle."*
- *"Zoom in on the hinge and play its motion."*
- *"Hide everything but the lid."*
- Select a face or edge, then *"Round this"* or *"How far is this from the edge?"* The agent sees what you have selected.

It won't close a dialog or sketch you have open. With several Groma windows open, it uses the one you touched last.

## Work on something else meanwhile

Your window stays where you are. While an agent works in one project, you can build in another, or in another tab of the same one. Several agents can work at the same time, each in its own project.

- The tabs at the top are your open projects. A dot on one shows that an agent is working there.
- Click the dot to **go to its tab**, or to **follow it as it works**. Following ends as soon as you go somewhere else.
- Ask the agent to show you something and your window does go there: *"Show me the lid."*
- If you and an agent change the same project, both changes are kept. Where you both changed the same value, yours stays. **Ctrl+Z** takes back your own step and leaves what agents did in other tabs.

> Chats in one app can count as a single agent. If two of them get in each other's way, name the project in your request: *"In Gearbox, …"*

## While it works

You can watch it work in its tab, and undo what it did there with **Ctrl+Z**.

> Once Groma is added to an AI app, **Help (?) › Live demos** also has **What your AI agent can do here**: it sends the same tool calls an agent sends and you watch the part being built live, then copy a prompt to try with your own agent.
