// Lanzador de DJ hub: un .exe real para accesos directos, barra de tareas y "Abrir DJ hub" del instalador.
// Abre <carpeta>\.venv\Scripts\pythonw.exe -X utf8 -m djhub --app --auto-cerrar [args] y se cierra enseguida.
// Se compila en crear-instalador.bat con el csc.exe de .NET Framework (viene con Windows).
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

[assembly: AssemblyTitle("DJ hub")]
[assembly: AssemblyProduct("DJ hub")]
[assembly: AssemblyDescription("DJ hub: descargar, analizar y catalogar música")]
[assembly: AssemblyCompany("DJ hub")]
[assembly: AssemblyVersion(DJhubLauncher.Version.Value)]
[assembly: AssemblyFileVersion(DJhubLauncher.Version.Value)]

namespace DJhubLauncher
{
    static class Program
    {
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

        static string Quote(string a)
        {
            if (a.Length > 0 && a.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return a;
            var sb = new StringBuilder("\"");
            int bs = 0;
            foreach (char c in a)
            {
                if (c == '\\') { bs++; continue; }
                if (c == '"') sb.Append('\\', bs * 2 + 1);
                else sb.Append('\\', bs);
                bs = 0;
                sb.Append(c);
            }
            sb.Append('\\', bs * 2).Append('"');
            return sb.ToString();
        }

        [STAThread]
        static int Main(string[] args)
        {
            string dir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            string py = Path.Combine(dir, @".venv\Scripts\pythonw.exe");
            if (!File.Exists(py))
            {
                MessageBoxW(IntPtr.Zero, "DJ hub no está completo. Vuelve a ejecutar el instalador.\n\nFalta: " + py, "DJ hub", 0x10);
                return 1;
            }
            var a = new StringBuilder("-X utf8 -m djhub --app --auto-cerrar");
            foreach (string x in args) a.Append(' ').Append(Quote(x));
            try
            {
                Process.Start(new ProcessStartInfo(py, a.ToString()) { WorkingDirectory = dir, UseShellExecute = false });
                return 0;
            }
            catch (Exception e)
            {
                MessageBoxW(IntPtr.Zero, "No se pudo abrir DJ hub:\n" + e.Message, "DJ hub", 0x10);
                return 1;
            }
        }
    }
}
