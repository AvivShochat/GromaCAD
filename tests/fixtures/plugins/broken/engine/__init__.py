def register(groma):
    groma.feature("brokenThing", lambda ctx, f: None)
    raise RuntimeError("deliberate failure")
