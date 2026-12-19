using System;
using System.Diagnostics;
using System.IO;

namespace LocalAIHUD
{
    class Program
    {
        [STAThread]
        static void Main()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            
            // Try to find pythonw.exe in the standard location first, fallback to just "pythonw.exe"
            string pythonPath = @"C:\Users\Barnabas\AppData\Local\Programs\Python\Python315\pythonw.exe";
            if (!File.Exists(pythonPath))
            {
                pythonPath = "pythonw.exe";
            }
            
            ProcessStartInfo startInfo = new ProcessStartInfo
            {
                FileName = pythonPath,
                Arguments = "\"" + Path.Combine(baseDir, "monitor.py") + "\"",
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            
            Process.Start(startInfo);
        }
    }
}