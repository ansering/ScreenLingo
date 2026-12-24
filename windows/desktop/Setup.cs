// Build as the installed guide and, with SETUP defined, as the self-contained installer.
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Markup;
using Microsoft.Win32;
using Forms = System.Windows.Forms;

internal static class ScreenLingo
{
    const string Host = "com.screenlingo.desktop";
    const string Origin = "chrome-extension://jadjjlbomfgimifhgficgmgpanpicdjl/";
    const string Redist = "https://aka.ms/vc14/vc_redist.x64.exe";
    const string GuideFile = "使用说明.txt";
    static readonly Assembly Self = Assembly.GetExecutingAssembly();
    static Window window;
    static string root;

    static T Element<T>(string name) where T : FrameworkElement
    {
        return (T)window.FindName(name);
    }

    static void ChoosePath(string command)
    {
        string path = "";
        if (command == "--gguf")
        {
            var picker = new OpenFileDialog {
                Title = "选择与清单匹配的翻译模型",
                Filter = "GGUF 模型 (*.gguf)|*.gguf|全部文件 (*.*)|*.*"
            };
            if (picker.ShowDialog() == true) path = picker.FileName;
        }
        else
        {
            using (var picker = new Forms.FolderBrowserDialog())
            {
                bool models = command == "--speech";
                picker.Description = models ? "选择包含听写模型和配置文件的文件夹" : "选择下载模型的位置";
                picker.ShowNewFolderButton = !models;
                if (picker.ShowDialog() == Forms.DialogResult.OK) path = picker.SelectedPath;
            }
        }
        byte[] output = Encoding.UTF8.GetBytes(path);
        using (Stream pipe = Console.OpenStandardOutput()) pipe.Write(output, 0, output.Length);
    }

    static void Copy(string value, string message)
    {
        Clipboard.SetText(value);
        Element<TextBlock>("Footer").Text = message;
    }

    internal static void ShowGuide()
    {
        window.Title = "ScreenLingo · 使用引导";
        Element<StackPanel>("Welcome").Visibility = Visibility.Collapsed;
        Element<StackPanel>("Guide").Visibility = Visibility.Visible;
        Element<Button>("Primary").Content = "完成";
        Element<Button>("Primary").IsEnabled = true;
        Element<Button>("Help").Visibility = Visibility.Visible;
        Element<TextBlock>("Footer").Text = "可从开始菜单再次打开本引导。";
    }

    internal static Window BuildWindow(string directory, bool needsRuntime)
    {
        root = directory;
        using (Stream xaml = Self.GetManifestResourceStream("setup.xaml"))
            window = (Window)XamlReader.Load(xaml);
        Element<TextBlock>("Version").Text = "Windows x64  ·  v" + Self.GetName().Version.ToString(3);
        Element<TextBlock>("Location").Text = root;
        Element<TextBlock>("Location").ToolTip = root;
        Element<TextBlock>("RuntimeStatus").Text = needsRuntime ?
            "本机听写需要 Visual C++ x64 运行库。请从微软下载安装后再使用听写功能。" :
            "已找到 Visual C++ x64 运行库。无需另外安装 Python 或 Ollama。";
        Element<Button>("GetRuntime").Visibility = needsRuntime ? Visibility.Visible : Visibility.Collapsed;
        Element<Button>("GetRuntime").Click += (s, e) => Process.Start(Redist);
        Element<Button>("Chrome").Click += (s, e) => Copy("chrome://extensions/", "已复制。请在 Chrome 的地址栏粘贴后回车。");
        Element<Button>("Edge").Click += (s, e) => Copy("edge://extensions/", "已复制。请在 Edge 的地址栏粘贴后回车。");
        Element<Button>("Copy").Click += (s, e) => Copy(Path.Combine(root, "extension"), "已复制目录。请在选择文件夹的路径框中粘贴。");
        Element<Button>("Help").Click += (s, e) => Process.Start(Path.Combine(root, GuideFile));
        Element<Button>("Primary").Click += (s, e) =>
        {
#if SETUP
            if (Element<StackPanel>("Guide").Visibility != Visibility.Visible) StartInstall();
            else window.Close();
#else
            window.Close();
#endif
        };
        return window;
    }

    [STAThread]
    public static void Main(string[] args)
    {
#if SETUP
        string directory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                        "Programs", "ScreenLingo");
        bool needsRuntime = !File.Exists(Path.Combine(Environment.SystemDirectory, "msvcp140_1.dll")) ||
                            !File.Exists(Path.Combine(Environment.SystemDirectory, "msvcp140.dll"));
        BuildWindow(directory, needsRuntime);
#else
        if (args.Length == 1 && (args[0] == "--speech" || args[0] == "--gguf" || args[0] == "--directory"))
        {
            ChoosePath(args[0]);
            return;
        }
        BuildWindow(AppDomain.CurrentDomain.BaseDirectory, false);
        Element<TextBlock>("GuideTitle").Text = "连接 Chrome 或 Edge";
        ShowGuide();
#endif
        new Application().Run(window);
    }

#if SETUP
    internal static void Extract(string folder, Action<int> report)
    {
        using (Stream data = Self.GetManifestResourceStream("app.zip"))
        using (var archive = new ZipArchive(data, ZipArchiveMode.Read))
        {
            long size = 0, done = 0;
            int percent = 0;
            foreach (var entry in archive.Entries) size += entry.Length;
            foreach (var entry in archive.Entries)
            {
                string path = Path.Combine(folder, entry.FullName);
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                entry.ExtractToFile(path);
                done += entry.Length;
                int progress = (int)(done * 97 / size);
                if (progress != percent)
                {
                    percent = progress;
                    report(percent);
                }
            }
        }
    }

    internal static string WriteManifest(string folder)
    {
        string hostDir = Path.Combine(folder, ".runtime");
        string path = Path.Combine(hostDir, Host + ".json");
        var manifest = new {
            name = Host, description = "ScreenLingo Windows", type = "stdio",
            path = Path.Combine(hostDir, "ScreenLingoHost.exe"),
            allowed_origins = new[] {Origin}
        };
        File.WriteAllText(path, new JavaScriptSerializer().Serialize(manifest), new UTF8Encoding(false));
        return path;
    }

    internal static void Register(string manifest, string prefix)
    {
        foreach (var browser in new[] { @"Google\Chrome", @"Microsoft\Edge" })
        {
            Registry.SetValue(prefix + @"\" + browser + @"\NativeMessagingHosts\" + Host,
                              "", manifest, RegistryValueKind.String);
        }
    }

    internal static void Shortcut(string folder, string menu)
    {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(Path.Combine(menu, "ScreenLingo.lnk"));
        link.TargetPath = Path.Combine(folder, "ScreenLingo.exe");
        link.WorkingDirectory = folder;
        link.Description = "ScreenLingo 使用引导";
        link.Save();
    }

    static async void StartInstall()
    {
        Element<Button>("Primary").IsEnabled = false;
        Element<Button>("Primary").Content = "正在安装…";
        Element<DockPanel>("Prerequisite").Visibility = Visibility.Collapsed;
        Element<StackPanel>("Working").Visibility = Visibility.Visible;
        Element<TextBlock>("Footer").Text = "正在安装到当前账户，不会下载任何模型。";
        var bar = Element<ProgressBar>("Progress");
        var status = Element<TextBlock>("StepStatus");
        status.Text = "正在展开本机运行环境…";
        IProgress<int> progress = new Progress<int>(p => {
            bar.Value = p;
            status.Text = "正在安装助手和扩展文件  ·  " + p + "%";
        });
        try
        {
            await Task.Run(() => Extract(root, progress.Report));
            Register(WriteManifest(root), @"HKEY_CURRENT_USER\Software");
            Shortcut(root, Environment.GetFolderPath(Environment.SpecialFolder.Programs));
            ShowGuide();
        }
        catch (Exception ex)
        {
            status.Text = "安装未完成。";
            Element<TextBlock>("Footer").Text = "此安装包仅用于全新安装。";
            MessageBox.Show(window, ex.Message, "ScreenLingo · 安装未完成", MessageBoxButton.OK, MessageBoxImage.Error);
            Element<Button>("Primary").Content = "安装未完成";
        }
    }
#endif
}
