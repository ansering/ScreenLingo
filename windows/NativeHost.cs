// Binary relay for Chrome's Windows Native Messaging protocol. No shell or user commands.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;

internal static class NativeHost
{
    // A short "open" must reach Python immediately, before Chrome sends another block.
    private static void Forward(Stream source, Stream destination)
    {
        byte[] buffer = new byte[8192];
        int n;
        while ((n = source.Read(buffer, 0, buffer.Length)) != 0)
        {
            destination.Write(buffer, 0, n);
            destination.Flush();
        }
    }

    public static int Main(string[] args)
    {
        if (args.Length == 0 || args[0] != "chrome-extension://jadjjlbomfgimifhgficgmgpanpicdjl/")
            return 2;
        string root = Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\')).FullName;
        var info = new ProcessStartInfo {
#if SCREENLINGO_DESKTOP
            FileName = Path.Combine(root, @"runtime\python.exe"),
            Arguments = @"-I -B -X utf8 windows\desktop\bridge.py",
#else
            FileName = Path.Combine(root, @".venv\Scripts\python.exe"),
            Arguments = @"-I -B -X utf8 host\main.py",
#endif
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true
        };
        using (var host = Process.Start(info))
        {
            Task.Run(() => {
                using (Stream input = host.StandardInput.BaseStream)
                    Forward(Console.OpenStandardInput(), input);
            });
            Forward(host.StandardOutput.BaseStream, Console.OpenStandardOutput());
            host.WaitForExit();
            return host.ExitCode;
        }
    }
}
