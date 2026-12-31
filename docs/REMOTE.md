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

   https://192.168.1.20:8765/

   Access code:  k7mq-3vxe-p9ta-c2hn
```

On the other computer open that address and type the code (dashes, spaces and capitals don't matter). The
browser stays signed in for 30 days. On the server computer itself http://127.0.0.1:8765/ works without a code.
Typing `http://` on the other computer is fine too: it is sent on to `https://`.

## HTTPS: install the server's certificate once on each other computer

The server makes its own certificate the first time (it needs `openssl`, which Linux and macOS have; on Windows
it comes with Git for Windows). Until the other computer trusts it, the browser says the connection isn't
private. Install it once and that goes away; it also lets full screen keep Esc for GromaCAD (hold Esc to leave).

1. On the other computer open `https://<address>:8765/groma-ca.crt` (the browser warns once: Advanced ›
   Proceed), or use the link on the sign-in page. The server's terminal prints the certificate's SHA-256
   fingerprint if you want to compare.
2. Install it as a trusted root:
   - **Windows** (Chrome, Edge): double-click the file › Install Certificate › Current User › "Place all
     certificates in the following store" › Browse › **Trusted Root Certification Authorities** › Finish › Yes.
   - **macOS** (Chrome, Safari): double-click it (Keychain Access adds it to "login"), double-click
     "GromaCAD on …" in the list › Trust › When using this certificate: **Always Trust**.
   - **Linux Chrome**: Settings › Privacy and security › Security › Manage certificates › Local certificates ›
     Import (older Chrome: Authorities › Import, tick "Trust this certificate for identifying websites").
   - **Firefox**: Settings › Privacy & Security › Certificates › View Certificates › Authorities › Import, tick
     "identify websites".
   - **iPad / iPhone**: open the link in Safari › Allow, then Settings › Profile Downloaded › Install, then
     Settings › General › About › Certificate Trust Settings › turn it on.
3. Close the browser completely and open it again.

The certificate can only vouch for private network addresses (10.x, 172.16–31.x, 192.168.x, …) and local names,
never for a web site, so installing it doesn't let anyone pretend to be your bank. It is kept in
`<settings folder>/tls/` (the CA's key readable by you only); the computer's own certificate is made again
when its addresses change, signed by the same CA, so other computers don't install anything again. Delete the
`tls` folder to start over (then install the new certificate everywhere). `--http` serves plain HTTP as before.

## Phones

A phone that opens the server address gets a touch viewer after the access code: the document list, then the
Part Designs and Assemblies in 3D (one finger turns, two fingers pan and pinch, double tap fits), the feature and
part tree with show/hide, standard views, section view and sheet metal flat patterns, and technical drawings as their
sheet. It is view only: nothing is
changed or saved from the phone. **Desktop** at the top of the document list opens the full window in that tab;
`/mobile.html` opens the viewer on any device. Install the certificate first (above) so the phone trusts the server.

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
- **HTTPS** (see above): the code and your designs are encrypted on the network. Other computers never get
  plain HTTP, only a redirect to HTTPS. Still: don't forward the port on your router to the internet.

## Options

| Option | Meaning |
|--------|---------|
| `--remote` / `GROMA_REMOTE=1` | listen on every network address of this computer (0.0.0.0) |
| `--host <address>` / `GROMA_HOST` | listen on one address only, for example the Wi-Fi one. Then 127.0.0.1 is not served, so the window on the server computer uses that address and the code too |
| `GROMA_PORT=<port>` | another port (default 8765) |
| `--new-code` | make a new access code |
| `--tls-cert`, `--tls-key` | serve HTTPS with your own certificate instead of the one GromaCAD makes |
| `--http` / `GROMA_HTTP=1` | plain HTTP only (no certificate; the code crosses the network unencrypted) |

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

They all use the small connector `groma_mcp.py` (download it from that dialog, or `/api/agent/bridge`; it needs only
Python 3, `python` on Windows) and the server's certificate file (`groma-ca.crt`):

- **Claude Code**: `claude mcp add groma -e GROMA_URL="https://<address>:8765" -e GROMA_ACCESS_CODE="<code>"
  -e GROMA_CA="<path>/groma-ca.crt" -- python3 "<path>/groma_mcp.py"`
- **ChatGPT desktop app and Codex**: `codex mcp add groma --env GROMA_URL="https://<address>:8765" --env GROMA_ACCESS_CODE="<code>"
  --env GROMA_CA="<path>/groma-ca.crt" -- python3 "<path>/groma_mcp.py"`
- **Claude Desktop**: in `claude_desktop_config.json`:
  `"groma": {"command": "python3", "args": ["<path>/groma_mcp.py"], "env": {"GROMA_URL": "https://<address>:8765", "GROMA_ACCESS_CODE": "<code>", "GROMA_CA": "<path>/groma-ca.crt"}}`
- Apps that take an MCP address directly: `https://<address>:8765/mcp` with the header
  `Authorization: Bearer <code>`, if the app trusts the certificate.
- **HTTP API**: `https://<address>:8765/api/agent/call` with the same `Authorization` header.
