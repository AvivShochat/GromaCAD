"""Custom features plugin, engine side: the user's own collection of features (collection.py) and the agent tools that
write, check and use them (agent_tools.py, generality.py). The language itself is engine/featlang.py and the "custom"
feature type is built by the core, so documents with custom features rebuild without this plugin too."""


def register(groma):
    from . import agent_tools
    from .collection import Collection
    saved = Collection(groma)

    groma.tab_kind("customFeatures", "Custom Features")

    @groma.route("describe", methods=("POST",))
    def describe(req):
        from groma_sdk import describe_script
        return describe_script(str(req.json().get("code") or ""))

    @groma.route("saved", methods=("GET",))
    def listing(req):
        return {"features": saved.entries()}

    @groma.route("save", methods=("POST",))
    def save(req):
        r = req.json()
        return saved.save(r.get("code"), r.get("name"), r.get("description") or "", r.get("author") or "", replace=bool(r.get("replace")))

    @groma.route("remove", methods=("POST",))
    def remove(req):
        return {"removed": saved.remove(str(req.json().get("id") or ""))}

    for name, description, props, required, fn in agent_tools.make(saved, groma):
        groma.agent_tool(name, description, props, required, fn=fn)
