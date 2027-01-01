# Groma Script

The small language custom features are written in. It can only make and change shapes. It is not Python or JavaScript: only what is listed here exists.

## A feature

```
# Corner block: a block with a rounded top edge
feature "Corner block" icon part {
    size:    length  "Size" = 20 mm, min 1
    rounded: boolean "Round an edge" = true
    radius:  length  "Radius" = 2 mm, min 0.1, shown if rounded == true

    build {
        let block = box(size, size, size)
        step("Block", block)
        let part = new_part(block, "Block")
        if rounded { fillet(edges_of(part)[0], radius) }
        step("Rounded")
    }
}
```

A script holds `feature "Name" icon name { inputs, build { ... } }` and, outside it, helper functions: `define name(a, b) { return a + b }`. `icon` is optional. Comments start with `#`.

## Inputs

One line each: `key: type "Label" = default`, then options separated by commas.

* Values: `length`, `angle`, `number`, `integer`, `boolean`, `text`, and `choice` with its options: `= "A" | "B"`.
* Picked on the model: `face`, `faces`, `edge`, `edges`, `part`, `parts`, `region`, `regions` (of a sketch), `plane`, `axis`. They have no default.
* Options: `min 2`, `max 64`, `shown if other == "Blind"` (or `!=`), `help "..."`, and `optional` for picked ones (the value is `none` when empty).

An input's key can't be the name of a function below (`path`, `round`, `sweep` ...).

## Make it a tool, not one shape

* Everything someone could want to change is an input: sizes, counts, angles, options. Every input must change the model.
* Compute shapes from the inputs. Don't paste a table of points.
* Use `check` with a plain message for values that can't work: `check wire < pitch, "The wire is thicker than the pitch"`.
* Call `step("Name", things...)` after each stage of the build, with what was made in it: points, profiles, paths, solids or lists of them. People can look at each step. Changes to parts show by themselves: `step("Holes")`.

## Numbers and units

`5 mm`, `2 in`, `30 deg` are literals. A length and an angle can't be added. A plain number given to a shape function means mm, or degrees for an angle. Length × length is an area; length / length is a plain number.

`+ - * / %`, `== != < <= > >=`, `and or not`, `a ? b : c`.

`sin cos tan asin acos atan atan2 sqrt abs min max pow(x, n) sum`, `round(x)`, `floor`, `ceil` (with a step for lengths: `round(x, 0.5 mm)`), `pi`, `mm(length)` and `degrees(angle)` give plain numbers.

## Statements

`let x = 1`, `x = 2`, `x += 1`, `if a { } else if b { } else { }`, `for i in 0 ..< n { }` (without n) or `0 .. n` (with n), `for p in list { }`, `while a { }`, `break`, `continue`, `return`.

`check condition, "message"` and `fail("message")` stop the feature with that message. `warn("...")` shows a note. `print(...)` is for finding mistakes.

* Lists: `[1, 2]`, `l[0]`, `l.add(x)`, `l.join(other)` (adds the other's items to l), `l.length`, `l.first`, `l.last`, `reversed(l)`, `contains(l, x)`, `len(l)`.
* Records: `{a: 1, b: 2}`, `r.a`.

## Points and planes

* `vec(x, y, z)` (z may be left out), `polar(radius, angle)`. `X`, `Y`, `Z`, `origin`. Vectors: `+ - *`, `.x .y .z .length .unit .dot(v) .cross(v) .angle_to(v) .distance_to(v)`, `distance(a, b)`, `lerp(a, b, t)`, `rotate(v, axis, angle)`.
* Planes: `top`, `front`, `right`, `frame(origin, normal, x_direction)`, `plane_of(face)`. `.origin .normal .x .y`, `.point(vec)` (from plane to world coordinates), `.dir(vec)`, `.offset(distance)`, `.flipped`.

## Solids

* `box(width, depth, height)` (on top, centred; `at: plane`, `centered: false`), `cylinder(base, direction, radius, height)`, `cone(base, direction, r1, r2, height)`, `sphere(centre, radius)`, `torus(centre, direction, ring_radius, tube_radius)`, `prism(points, plane, height)`.
* Outlines: `profile(plane)`, then `.move(p).line(p).arc(through, end).spline(points).close()`, or `.circle(centre, r)`, `.rect(a, b)`, `.polygon(points)`. Points are 2D in the plane. An outline inside another is a hole.
* `extrude(profile, height)` (`symmetric: true`), `revolve(profile, point, direction, angle)`, `loft([profile, profile, ...])` (`ruled: true` for straight), `sweep(profile, path)`. `extrude` and `revolve` also take a region or a flat face.
* Paths: `path(points)` (smooth; `smooth: false` for straight pieces), `helix(base, direction, radius, pitch, height)`. Draw the swept profile on `the_path.start_frame`.
* Combine: `unite(list)`, `cut(a, tools)`, `common(a, b)`. Place: `move(s, vec)`, `rotate_solid(s, point, direction, angle)`, `mirror(s, plane)`, or `s.moved(v)`, `s.rotated(point, direction, angle)`, `s.mirrored(plane)`. `s.volume`, `s.bbox.min`, `.max`, `.size`, `.center`.

## The model

* `new_part(solid, "Name")` makes a part. A solid that is not made a part, added or subtracted is not in the model.
* `add(part, solids)`, `subtract(part, solids)`, `intersect(part, solids)`, `delete_part(part)`, `parts()`.
* `fillet(edges, r)`, `chamfer(edges, d)`, `shell(part, faces_to_remove, thickness)`: on parts, not on solids.
* `faces_of(part, normal: Z)` (also `planar: true`, `kind: "cylinder"`), `edges_of(part, circle: true)` (also `line: true`), `edges_of(face)`, `nearest_face(part, point)`, `nearest_edge(part, point)`. Ask for them again after the part changed.
* A face: `.normal .center .area .planar .part .edges .frame`. An edge: `.length .mid .start .end .radius .center .axis .part`. A part: `.volume .bbox .faces .edges .solid .name`. An axis: `.origin .dir`. `through` is a depth that goes through everything.
