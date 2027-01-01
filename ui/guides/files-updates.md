# Saving, sharing and updates

## Your work saves itself

Documents are saved on this computer as you work. To keep one somewhere else, such as a USB stick or a synced folder:

1. Open the document menu (☰) → **Save as project file…** (**Ctrl+Shift+S**) and choose the place.
2. Go on working. Every change is written to that **.groma** file too.

**Open project file…** (**Ctrl+O**) opens one, and so does double-clicking it. If the file was changed on another computer meanwhile, yours is saved next to it as a *conflict* copy, so nothing is lost.

## Send it to someone

- **Send a copy (export .groma)…** makes one file with everything in it. They use **Import a copy of a project file…**, or double-click it.
- For a 3D printer or another program, right-click a part in the **Parts** list and export it, for example as STL.

Simulation results are left out unless you ask for them, because they can be large.

## Updates

When a new version is out, a button at the top offers it. Nothing is installed until you confirm.

**Drawings**, **Sheet metal**, **Libraries** and **Generative** are plugins and can be updated on their own. Click the engine status in the top bar → **Updates…** to see what is new. **Back to …** returns a plugin to the version before. You can also [add plugins other people made](#plugins).

## Open it from another computer or your phone

1. Close Groma, then start **GromaCAD Server** from the Start menu (Windows) or the app menu (Linux). On a Mac, run `gromacad --server` in a terminal.
2. It shows an address and an access code. Open the address in a browser on the other device, on the same network, and type the code.

A computer gets the full app. A phone gets a viewer for parts, assemblies and drawings: one finger turns a model or moves a sheet, two fingers zoom, a double tap fits.

> The browser may warn about the connection the first time. The [server guide](https://github.com/AvivShochat/GromaCAD/blob/master/docs/REMOTE.md) shows how to install the certificate that stops this.
