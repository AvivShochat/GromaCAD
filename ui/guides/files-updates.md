# Saving, sharing and updates

## Your work saves itself

Documents are saved on this computer as you work. To keep one somewhere else, such as a USB stick or a synced folder:

1. Open the document menu (☰) → **Save as project file…** (**Ctrl+Shift+S**) and choose the place.
2. Go on working. Every change is written to that **.groma** file too.

**Open project file…** (**Ctrl+O**) opens one, and so does double-clicking it. If the file was changed on another computer meanwhile, yours is saved next to it as a *conflict* copy, so nothing is lost.

## Several projects at once

Each project you open gets a tab at the top. Click one to go back to it: the view, the tab and your undo steps are as you left them. They are there again the next time you start Groma.

- **+** opens or creates another project.
- **×** closes a tab. The project itself stays saved.
- Drag a tab to move it. **Alt+Page Down** and **Alt+Page Up** go through them, **Alt+W** closes the one you see.

## Send it to someone

- **Send a copy (export .groma)…** makes one file with everything in it. They use **Import a copy of a project file…**, or double-click it.
- For a 3D printer or another program, click **Export / 3D print** at the top right. See [3D print a part](#print).

Simulation results are left out unless you ask for them, because they can be large.

## Updates

When a new version is out, a button at the top offers it. Nothing is installed until you confirm.

**Drawings**, **Sheet metal**, **Libraries** and **Generative** are plugins and can be updated on their own. Click the engine status in the top bar → **Updates…** to see what is new. **Back to …** returns a plugin to the version before.

## Open it from another computer or your phone

1. Close Groma, then start **GromaCAD Server** from the Start menu (Windows) or the app menu (Linux). On a Mac, run `gromacad --server` in a terminal.
2. It shows an address and an access code. Open the address in a browser on the other device, on the same network, and type the code.

A computer gets the full app. A phone gets a viewer for parts, assemblies and drawings: one finger turns a model or moves a sheet, two fingers zoom, a double tap fits.

> The browser may warn about the connection the first time. The [server guide](https://github.com/AvivShochat/GromaCAD/blob/master/docs/REMOTE.md) shows how to install the certificate that stops this.
