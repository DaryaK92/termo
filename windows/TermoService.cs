// Self-contained .NET Framework Windows service supervising the bundled Python server.
// This file intentionally uses the C# compiler shipped with Windows / .NET Framework.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Threading;

internal static class Entry
{
    internal const string Name = "TermoCatalogServer";
    private const uint SC_MANAGER_CONNECT = 0x0001;
    private const uint SC_MANAGER_CREATE_SERVICE = 0x0002;
    private const uint SERVICE_CHANGE_CONFIG = 0x0002;
    private const uint SERVICE_QUERY_STATUS = 0x0004;
    private const uint DELETE = 0x00010000;
    private const uint SERVICE_ALL_ACCESS = 0x000F01FF;
    private const uint SERVICE_WIN32_OWN_PROCESS = 0x10;
    private const uint SERVICE_AUTO_START = 2;
    private const uint SERVICE_ERROR_NORMAL = 1;
    private const uint SERVICE_NO_CHANGE = 0xffffffff;
    private const int ERROR_SERVICE_DOES_NOT_EXIST = 1060;

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenSCManager(string machine, string database, uint access);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenService(IntPtr manager, string name, uint access);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateService(IntPtr manager, string name, string displayName, uint access,
        uint type, uint start, uint errorControl, string binary, string group, IntPtr tag,
        string dependencies, string account, string password);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool ChangeServiceConfig(IntPtr service, uint type, uint start, uint errorControl,
        string binary, string group, IntPtr tag, string dependencies, string account, string password, string displayName);
    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool DeleteService(IntPtr service);
    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool CloseServiceHandle(IntPtr handle);

    private static int Main(string[] args)
    {
        try
        {
            if (args.Length > 0)
            {
                if (args[0] == "--install") { Install(); return 0; }
                if (args[0] == "--start") { StartInstalled(); return 0; }
                if (args[0] == "--stop") { StopIfInstalled(); return 0; }
                if (args[0] == "--status") { Console.WriteLine(Status()); return 0; }
                if (args[0] == "--remove") { Remove(); return 0; }
                if (args[0] == "--open-manager-as-admin") { OpenManagerAsAdmin(); return 0; }
                return 2;
            }
            ServiceBase.Run(new TermoService());
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    private static void OpenManagerAsAdmin()
    {
        // Keep the Electron executable's manifest at asInvoker: its sandboxed
        // Chromium children cannot launch with a requireAdministrator manifest.
        string manager = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "..", "..", "TermoServer.exe"));
        if (!File.Exists(manager)) throw new FileNotFoundException("Server manager not found", manager);
        Process.Start(new ProcessStartInfo(manager) {
            UseShellExecute = true,
            Verb = "runas",
            WorkingDirectory = Path.GetDirectoryName(manager)
        });
    }

    private static int Status()
    {
        try { using (var service = new ServiceController(Name)) return (int)service.Status; }
        catch (InvalidOperationException error)
        {
            var inner = error.InnerException as Win32Exception;
            if (inner != null && inner.NativeErrorCode == ERROR_SERVICE_DOES_NOT_EXIST) return 0;
            throw;
        }
    }

    private static void StartInstalled()
    {
        using (var service = new ServiceController(Name))
        {
            var status = service.Status;
            if (status == ServiceControllerStatus.StopPending)
            {
                service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(35));
                status = service.Status;
            }
            if (status == ServiceControllerStatus.Stopped) service.Start();
            service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(35));
        }
    }

    private static void StopIfInstalled()
    {
        try
        {
            using (var service = new ServiceController(Name))
            {
                var status = service.Status;
                if (status == ServiceControllerStatus.StartPending)
                {
                    service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(30));
                    status = service.Status;
                }
                if (status != ServiceControllerStatus.Stopped && status != ServiceControllerStatus.StopPending)
                    service.Stop();
                service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(35));
            }
        }
        catch (InvalidOperationException error)
        {
            var inner = error.InnerException as Win32Exception;
            if (inner == null || inner.NativeErrorCode != ERROR_SERVICE_DOES_NOT_EXIST) throw;
        }
    }

    private static void Install()
    {
        IntPtr manager = OpenSCManager(null, null, SC_MANAGER_CONNECT | SC_MANAGER_CREATE_SERVICE);
        if (manager == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
        try
        {
            string binary = "\"" + Assembly.GetExecutingAssembly().Location + "\"";
            IntPtr service = OpenService(manager, Name, SERVICE_CHANGE_CONFIG | SERVICE_QUERY_STATUS);
            if (service == IntPtr.Zero)
            {
                int error = Marshal.GetLastWin32Error();
                if (error != ERROR_SERVICE_DOES_NOT_EXIST) throw new Win32Exception(error);
                service = CreateService(manager, Name, "Termo Catalog Server", SERVICE_ALL_ACCESS,
                    SERVICE_WIN32_OWN_PROCESS, SERVICE_AUTO_START, SERVICE_ERROR_NORMAL, binary,
                    null, IntPtr.Zero, null, null, null);
                if (service == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            else if (!ChangeServiceConfig(service, SERVICE_NO_CHANGE, SERVICE_AUTO_START, SERVICE_NO_CHANGE,
                binary, null, IntPtr.Zero, null, null, null, "Termo Catalog Server"))
            {
                int error = Marshal.GetLastWin32Error();
                CloseServiceHandle(service);
                throw new Win32Exception(error);
            }
            CloseServiceHandle(service);
        }
        finally { CloseServiceHandle(manager); }

        StartInstalled();
        // Ask the service manager to restart the supervisor after an unexpected crash.
        try
        {
            using (var process = Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "sc.exe"),
                "failure " + Name + " reset= 86400 actions= restart/5000/restart/15000/restart/30000")
                { UseShellExecute = false, CreateNoWindow = true }))
                process.WaitForExit(10000);
        }
        catch { /* The service remains functional even if recovery policy cannot be set. */ }
    }

    private static void Remove()
    {
        StopIfInstalled();
        IntPtr manager = OpenSCManager(null, null, SC_MANAGER_CONNECT);
        if (manager == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
        try
        {
            IntPtr service = OpenService(manager, Name, DELETE);
            if (service == IntPtr.Zero)
            {
                int error = Marshal.GetLastWin32Error();
                if (error != ERROR_SERVICE_DOES_NOT_EXIST) throw new Win32Exception(error);
                return;
            }
            try { if (!DeleteService(service)) throw new Win32Exception(Marshal.GetLastWin32Error()); }
            finally { CloseServiceHandle(service); }
        }
        finally { CloseServiceHandle(manager); }
    }
}

internal sealed class TermoService : ServiceBase
{
    private readonly ManualResetEvent stopping = new ManualResetEvent(false);
    private readonly object childLock = new object();
    private readonly object logLock = new object();
    private Process child;
    private Thread worker;

    public TermoService()
    {
        ServiceName = Entry.Name;
        CanStop = true;
        CanShutdown = true;
        AutoLog = false;
    }

    protected override void OnStart(string[] args)
    {
        stopping.Reset();
        worker = new Thread(Supervise) { IsBackground = true, Name = "Termo backend supervisor" };
        worker.Start();
    }

    private void Supervise()
    {
        string executable = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "..", "backend", "TermoBackend.exe"));
        while (!stopping.WaitOne(0))
        {
            try
            {
                using (var process = new Process())
                {
                    process.StartInfo = new ProcessStartInfo(executable) {
                        WorkingDirectory = Path.GetDirectoryName(executable),
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardOutput = true,
                        RedirectStandardError = true
                    };
                    process.StartInfo.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
                    process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) WriteLog(e.Data); };
                    process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) WriteLog(e.Data); };
                    process.Start();
                    lock (childLock)
                    {
                        child = process;
                        if (stopping.WaitOne(0) && !process.HasExited) process.Kill();
                    }
                    process.BeginOutputReadLine();
                    process.BeginErrorReadLine();
                    WriteLog("Backend started");
                    process.WaitForExit();
                    WriteLog("Backend exited with code " + process.ExitCode);
                    lock (childLock) { child = null; }
                }
            }
            catch (Exception error)
            {
                WriteLog("Backend could not start: " + error.Message);
                lock (childLock) { child = null; }
            }
            if (stopping.WaitOne(TimeSpan.FromSeconds(5))) break;
        }
    }

    protected override void OnStop()
    {
        stopping.Set();
        lock (childLock)
        {
            try { if (child != null && !child.HasExited) child.Kill(); }
            catch (InvalidOperationException) { }
            catch (Win32Exception) { }
        }
        if (worker != null) worker.Join(TimeSpan.FromSeconds(20));
    }
    protected override void OnShutdown() { OnStop(); }

    private void WriteLog(string text)
    {
        try
        {
            lock (logLock)
            {
                string directory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "TermoCatalog", "logs");
                Directory.CreateDirectory(directory);
                string file = Path.Combine(directory, "server.log");
                string old = Path.Combine(directory, "server.previous.log");
                if (File.Exists(file) && new FileInfo(file).Length > 5 * 1024 * 1024)
                {
                    if (File.Exists(old)) File.Delete(old);
                    File.Move(file, old);
                }
                File.AppendAllText(file, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + text + Environment.NewLine, Encoding.UTF8);
            }
        }
        catch { /* A logging problem must not take down the service. */ }
    }
}
