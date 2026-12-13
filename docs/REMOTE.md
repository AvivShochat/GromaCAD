# Server mode: use GromaCAD from another computer

GromaCAD normally serves its window to the computer it runs on only (http://127.0.0.1:8765). In server mode the
engine also listens on the network, so any computer, tablet or phone on the same network opens GromaCAD in a
browser while the engine and your documents stay on the computer that runs it.

## Start it

| System  | How |
|---------|-----|
| Linux / macOS | `gromacad --server` in a terminal, or **GromaCAD Server** in the app menu (Linux) |
| Windows | **GromaCAD Server** in the Start menu, or `scripts\server.bat` |
| From source | `python engine/server.py --remote` (FreeCAD's Python; `--mock` works too) |

Close any open GromaCAD window first: a normal GromaCAD engine listens on this computer only, and the server
needs the same port. The server keeps running until you close its terminal (or press Ctrl+C); it does not stop
by itself when no window is open.

It prints where to connect and the access code:

```
 GromaCAD server mode: other computers can open GromaCAD in a browser.

   http://192.168.1.20:8765/

   Access code:  k7mq-3vxe-p9ta-c2hn
```

On the other computer open that address and type the code (dashes, spaces and capitals don't matter). The
browser stays signed in for 30 days. On the server computer itself http://127.0.0.1:8765/ works without a code.

## Security

- **Off unless you start it.** A normal start listens on 127.0.0.1 only, exactly as before.
- **Every request from another computer needs the access code**: browsers sign in once and get a cookie
  (HttpOnly, SameSite=Strict, holding a value derived from the code, not the code); scripts and AI agents send
  `Authorization: Bearer <code>`. There is no way to turn the code off.
- The code is made once (80 random bits) and kept in your settings folder (`~/.config/gromacad/remote.json`,
  `%APPDATA%\GromaCAD\remote.json`, `~/Library/Application Support/GromaCAD/remote.json`), readable by you only.
  `--new-code` makes a new one and signs every browser out. `GROMA_ACCESS_CODE=<at least 8 characters>` uses
  your own.
- After 10 wrong codes from one address within 5 minutes, that address is refused for 5 minutes.
- Requests that change things must come from GromaCAD's own page (Origin check), so another web site open in the
  same browser can't act on your documents.
- **Anyone with the code can do what you can in GromaCAD**: open, change and delete documents, export, run
  simulations, install an update. Give it only to people you trust.
- **Plain HTTP**: the code and your designs cross the network unencrypted. That is fine on your own home
  network; don't use it on public Wi-Fi, and don't forward the port on your router to the internet. For HTTPS
  give a certificate: `--tls-cert cert.pem --tls-key key.pem` (or `GROMA_TLS_CERT` / `GROMA_TLS_KEY`).

## Options

| Option | Meaning |
|--------|---------|
| `--remote` / `GROMA_REMOTE=1` | listen on every network address of this computer (0.0.0.0) |
| `--host <address>` / `GROMA_HOST` | listen on one address only, for example the Wi-Fi one. Then 127.0.0.1 is not served, so the window on the server computer uses that address and the code too |
| `GROMA_PORT=<port>` | another port (default 8765) |
| `--new-code` | make a new access code |
| `--tls-cert`, `--tls-key` | serve HTTPS with this certificate |

## If the other computer can't connect

- Both computers must be on the same network (the same router / Wi-Fi).
- A firewall on the server computer may block the port.
  - Ubuntu with ufw: `sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp` (use your network's range).
  - Windows asks the first time whether Python may accept connections: allow **Private networks**.
  - macOS asks whether "python" may accept incoming connections: allow.
- If the computer's address changes (DHCP), the printed address changes too; a fixed address in the router
  ("DHCP reservation") keeps it the same.

## AI agents on another computer

An AI app on the other computer can use the GromaCAD server too. In GromaCAD's window on that computer open
**☰ › Connect an AI agent…**: it shows the exact commands with the address and code filled in.

- **Claude Code** (and any app that takes an MCP address and a header):
  `claude mcp add --transport http groma http://<address>:8765/mcp --header "Authorization: Bearer <code>"`
- **Claude Desktop** (apps that start a local MCP program): download `groma_mcp.py` from that dialog (or
  `/api/agent/bridge`), then add to `claude_desktop_config.json`:
  `"groma": {"command": "python3", "args": ["<path>/groma_mcp.py"], "env": {"GROMA_URL": "http://<address>:8765", "GROMA_ACCESS_CODE": "<code>"}}`.
  It needs only Python 3 on that computer (`python` on Windows).
- **HTTP API**: `http://<address>:8765/api/agent/call` with the same `Authorization` header.
