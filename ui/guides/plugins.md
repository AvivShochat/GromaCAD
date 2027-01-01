# Plugins

A plugin adds tools, features or tabs to Groma. **Drawings**, **Sheet metal**, **Libraries** and **Generative** come with it. Other people can make more.

## Turn a plugin on or off

1. Click the engine status in the top bar → **Plugins…**
2. Use the switch next to the plugin.
3. Click **Restart engine now**. Your document is saved first.

Documents that use a plugin keep everything while it is off. What the plugin made shows red until it is on again.

## Add a plugin someone else made

1. Download the plugin's **.zip** file. Don't unpack it.
2. In **Plugins…**, click **Add a plugin from a file…** and choose it.
3. Read the warning. **Don't run** throws the plugin away, **Run it** keeps it.
4. Click **Restart engine now**.

> Nobody at GromaCAD checked these plugins. One can do anything on your computer that you can do, so run it only if you trust where it came from.

Groma asks again when a plugin's files change. If you didn't change them or update it, choose **Don't run**.

## Update, go back or remove

- **Updates…** in the same window asks each plugin's maker for a newer version. Click **Update…** to download it. You see the warning again before it runs.
- **Back to …** returns to the version before.
- **Remove** takes the plugin out. Its files are kept in Groma's settings folder, under *plugin-installs/removed*.

## When a plugin doesn't work

The list says why. A plugin that keeps Groma from starting is turned off by itself the next time you open Groma; turn it on to try again.

If Groma runs on another computer, plugins other people made can only be added on that computer.

## Make your own

The [plugin guide](https://github.com/AvivShochat/GromaCAD/blob/master/docs/PLUGINS.md) explains how, and has a command that makes a small working plugin to start from.
