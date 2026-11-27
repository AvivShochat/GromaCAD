# Make your own features

A **Custom Features** tab holds a small program in **Groma Script**. Every `feature` in it appears in the Part Design toolbar under **Custom**, with a dialog made from its parameters, and it rebuilds like any other feature when you change something earlier in the history.

1. Click **+** at the bottom → **Create Custom Features**. The tab opens with a working example (a bolt circle).
2. Edit the code. Press **Ctrl+S** to check it: errors show their line in red.
3. Go to a Part Design tab, open **Custom** in the toolbar and pick your feature. Fill in the dialog and press OK.

## A feature

```
feature "Corner block" icon part {
    size:  length  "Size" = 20 mm, min 1
    rounded: boolean "Round the top"
    build {
        let b = new_part(box(size, size, size), "Block")
        if rounded { fillet(edges_of(b)[0], 2 mm) }
    }
}
```

Each line before `build` is a dialog field: `name: type "Label" = default`, then options such as `min 2`, `max 64`, `shown if other == "Blind"`, `help "..."` and `optional` (for selections).

Types: `length`, `angle`, `number`, `integer`, `boolean`, `choice` (`= "A" | "B"`), `text`, and selections `face`, `faces`, `edge`, `edges`, `part`, `parts`, `region`, `regions`, `plane`, `axis`.

## Numbers have units

Write `5 mm`, `2 in`, `30 deg`. Groma checks you don't add a length to an angle. A plain number given to a CAD function means mm (or degrees for angles).

## What you can use

* **Language:** `let`, `if / else`, `for i in 0 ..< n`, `while`, `define name(a, b) { ... return ... }`, lists `[1, 2]` with `.add()`, records `{a: 1}`, `check condition, "message"`, `fail("message")`, `warn(...)`, `print(...)`.
* **Points and planes:** `vec(x, y, z)`, `polar(r, angle)`, `frame(origin, normal)`, `plane_of(face)`, `top`, `front`, `right`, `X`, `Y`, `Z`, `origin`. A frame has `.point(vec)`, `.normal`, `.offset(d)`.
* **Solids:** `box`, `cylinder(base, direction, r, h)`, `cone`, `sphere`, `torus`, `prism`, and `profile(frame)` drawn with `.move .line .arc .close .circle .rect .polygon`, then `extrude`, `revolve` or `loft`. Combine with `unite`, `cut`, `common`, `move`, `mirror`.
* **The model:** `new_part(solid, "name")`, `add(part, tools)`, `subtract(part, tools)`, `intersect`, `fillet(edges, r)`, `chamfer`, `shell`, `faces_of(part, normal: Z)`, `edges_of(part, circle: true)`, `nearest_face`, `nearest_edge`.

## Safe by design

Groma Script is not Python. It can only make and change geometry in the current Part Design. It can't open files, use the network or run programs, and a script that loops forever or uses too much memory is stopped with a message.

## Sharing

In a Custom Features tab, **Export package** saves a `.groma-feature` file. **Import package** (or dropping the file on Groma) adds it as a locked tab; choose **Make editable copy** to change it. An AI agent can also write, test and share features for you.
