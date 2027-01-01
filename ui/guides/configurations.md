# One part, several versions

A **configuration** lets one Part Design come in several sizes or variants, such as a short and a long bracket, without copying it.

## Set up the choices

1. Click the configuration button at the top of the **Features** list.
2. Add inputs:
   - **List**: named options such as Short and Long. Each option can carry its own numbers, such as a length L.
   - **Number**: a value, with a smallest and largest if you like.
   - **Checkbox**: something that is there or not.
3. Click **Apply**. A **Configuration** panel appears above the features. Change a value there to see that version.

## Use them

- Type an input's name in any number field, with `=` and `#` in front: `=#L` or `=#L * 2`.
- Right-click a feature → **Suppress when…** to leave it out of some versions, for example `not holes` or `size == "Long"`.

## In an assembly

Right-click a part → **Change configuration…**. Each copy keeps its own version, so a short and a long bracket can sit side by side.

An assembly can have inputs too. They can choose the versions of its parts, leave parts or mates out, and set how far a mate is turned or moved.

> For a single number you use in many places, a **Variable** is enough.
