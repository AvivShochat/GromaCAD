// The two programs Windows starts in the Microsoft Store package. A package can only register .exe files, without
// fixed arguments on older Windows, so these run the bundled Python:
//   GromaCAD.exe         (built with /define:APP)  the app: engine/storeapp.py, no console window
//   gromacad-cli.exe                               the command "gromacad" (app execution alias), in the caller's console:
//       gromacad mcp                 what AI apps start: mcp/groma_mcp.py on this program's own stdin and stdout
//       gromacad [FILE.groma]        opens the app; gromacad --server is server mode (docs/REMOTE.md)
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
        bool mcp = args.Length > 0 && args[0] == "mcp";
        var line = new StringBuilder(Quote(mcp ? Path.Combine(root, "mcp", "groma_mcp.py") : Path.Combine(root, "engine", "storeapp.py")));
        for (int i = mcp ? 1 : 0; i < args.Length; i++) line.Append(' ').Append(Quote(args[i]));
        var info = new ProcessStartInfo(Path.Combine(root, "freecad", "bin", "python.exe"), line.ToString());
        info.UseShellExecute = false;    // the child gets this program's stdin, stdout and stderr
        info.EnvironmentVariables["GROMA_ROOT"] = root.TrimEnd('\\');
#if APP
        info.CreateNoWindow = true;
#endif
        using (var p = Process.Start(info)) { p.WaitForExit(); return p.ExitCode; }
    }
}
