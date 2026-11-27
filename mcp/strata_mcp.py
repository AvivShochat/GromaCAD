"""Old name of groma_mcp.py, kept so MCP configs made before the rename keep working."""
import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "groma_mcp.py"), run_name="__main__")
