// Same setup source and embedded resources, with a private destination and no registry writes.
using System;
using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

internal static class InspectSetup
{
    static void Render(Window window, string file)
    {
        var frame = (FrameworkElement)window.Content;
        var size = new Size(660, 496);
        frame.Measure(size);
        frame.Arrange(new Rect(size));
        frame.UpdateLayout();
        var image = new RenderTargetBitmap(660, 496, 96, 96, PixelFormats.Pbgra32);
        image.Render(frame);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(image));
        using (Stream output = File.Create(file)) png.Save(output);
    }

    [STAThread]
    public static int Main(string[] args)
    {
        try { return Inspect(args); }
        catch (Exception failure)
        {
            File.WriteAllText(Path.Combine(args[1], "error.txt"), failure.ToString());
            return 1;
        }
    }

    static int Inspect(string[] args)
    {
        string root = args[0];
        var window = ScreenLingo.BuildWindow(root, true);
        Render(window, Path.Combine(args[1], "install.png"));
        ScreenLingo.ShowGuide();
        Render(window, Path.Combine(args[1], "guide.png"));
        int progress = 0;
        ScreenLingo.Extract(root, p => progress = p);
        if (progress != 97) return 2;
        Console.WriteLine(ScreenLingo.WriteManifest(root));
        ScreenLingo.Shortcut(root, args[1]);
        Console.WriteLine("PASS  installed assembly extraction, guide, manifest, private shortcut");
        return 0;
    }
}
