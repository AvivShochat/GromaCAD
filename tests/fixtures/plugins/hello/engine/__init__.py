"""Test plugin: a 'helloBlock' feature (a box of size f["size"]), a ping route and an agent tool."""


def register(groma):
    def build(ctx, f):
        size = float(f.get("size") or 0)
        if size <= 0:
            raise groma.FeatureError("Size must be greater than zero")
        import Part   # FreeCAD only: imported when the feature is built, never at load time
        ctx.add_part(f["id"] + ".1", Part.makeBox(size, size, size))

    def mock(ctx, f):
        size = float(f.get("size") or 0)
        if size <= 0:
            raise groma.FeatureError("Size must be greater than zero")
        ctx.add_box(f["id"] + ".1", (0, 0, 0), (size, size, size))

    groma.feature("helloBlock", build, mock=mock)

    @groma.route("ping")
    def ping(req):
        return {"pong": req.arg("say", "hi"), "plugin": groma.id}

    @groma.agent_tool("hello_block", "Test plugin tool: returns a greeting.", {"name": {"type": "string"}})
    def hello(host, args):
        return {"hello": args.get("name") or "world"}
