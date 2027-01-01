// The two programs Windows starts in the Microsoft Store package. A package can only register .exe files, without
// fixed arguments on older Windows, so these run the bundled Python:
//   GromaCAD.exe         (built with /define:APP)  the app: engine/storeapp.py, no console window
//   gromacad-agent.exe                             what AI apps start: mcp/groma_mcp.py on this program's own stdin/stdout
// Built by make_msix.ps1 with the C# compiler that is part of Windows.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;

static class Start {
    static string Quote(string s) {      // the rules of CommandLineToArgvW
        var b = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in s) {
            if (c == '\\') { slashes++; continue; }
            b.Append('\\', c == '"' ? slashes * 2 + 1 : slashes).Append(c);
            slashes = 0;
        }
        return b.Append('\\', slashes * 2).Append('"').ToString();
    }

    static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
#if APP
        string script = Path.Combine(root, "engine", "storeapp.py");
#else
        string script = Path.Combine(root, "mcp", "groma_mcp.py");
#endif
        var line = new StringBuilder(Quote(script));
        foreach (string a in args) line.Append(' ').Append(Quote(a));
        var info = new ProcessStartInfo(Path.Combine(root, "freecad", "bin", "python.exe"), line.ToString());
        info.UseShellExecute = false;    // the child gets this program's stdin, stdout and stderr
        info.EnvironmentVariables["GROMA_ROOT"] = root.TrimEnd('\\');
#if APP
        info.CreateNoWindow = true;
#endif
        using (var p = Process.Start(info)) { p.WaitForExit(); return p.ExitCode; }
    }
}
