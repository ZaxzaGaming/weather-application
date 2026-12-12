using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class Setup : Form
{
    readonly Dictionary<string, TextBox> inputs = new Dictionary<string, TextBox>();
    readonly CheckBox startup = new CheckBox { Text = "Register automatic startup before Windows sign-in", AutoSize = true };
    readonly CheckBox ldaps = new CheckBox { Text = "Check optional Active Directory support (configure groups later)", AutoSize = true };
    readonly CheckBox upgrade = new CheckBox { Text = "Upgrade an existing EXE installation (preserve its HTTPS settings)", AutoSize = true };
    readonly CheckBox desktopShortcut = new CheckBox { Text = "Create a desktop shortcut", AutoSize = true, Checked = true };
    readonly Button install = new Button { Text = "Install", AutoSize = true };
    readonly TextBox log = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Dock = DockStyle.Fill };
    bool busy;

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--test-wizard")
        {
            Application.EnableVisualStyles();
            using (var wizard = new Setup())
            {
                if (wizard.inputs.Count != 8 || wizard.startup.Checked || wizard.upgrade.Checked ||
                    !wizard.desktopShortcut.Checked)
                    throw new InvalidOperationException("Wizard defaults failed validation.");
                wizard.upgrade.Checked = true;
                if (wizard.inputs["certificateFile"].Enabled || wizard.install.Text != "Upgrade")
                    throw new InvalidOperationException("Upgrade controls failed validation.");
                wizard.upgrade.Checked = false;
                if (!wizard.inputs["certificateFile"].Enabled || wizard.install.Text != "Install")
                    throw new InvalidOperationException("Fresh installation controls failed validation.");
                File.WriteAllText(args[1], "Wizard controls verified.");
            }
            return 0;
        }
        if (args.Length == 2 && args[0] == "--verify-payload")
        {
            try { Extract(args[1]); File.WriteAllText(Path.Combine(args[1], "verified.txt"), "Payload checksums verified."); return 0; }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        }
        if (!Environment.Is64BitOperatingSystem)
        {
            MessageBox.Show("This setup requires 64-bit Windows.", "Weather setup"); return 1;
        }
        if (!new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator))
        {
            try
            {
                Process.Start(new ProcessStartInfo(Application.ExecutablePath) { UseShellExecute = true, Verb = "runas" });
                return 0;
            }
            catch (System.ComponentModel.Win32Exception) { return 1; }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Setup());
        return 0;
    }

    Setup()
    {
        Text = "Weather Operations Dashboard Setup";
        Width = 830; Height = 820; MinimumSize = new Size(780, 760);
        StartPosition = FormStartPosition.CenterScreen;
        var panel = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, Padding = new Padding(18), RowCount = 4 };
        panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        panel.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        panel.Controls.Add(new Label {
            Text = "Install the dashboard and bundled Python 3.13.17 (64-bit).\nSelect your organisation-issued PEM certificate and key. Certificate names must include localhost and the client DNS name.\nNo existing users, locations or readings are shipped. No files are downloaded during installation.",
            AutoSize = true, MaximumSize = new Size(750, 0), Margin = new Padding(0, 0, 0, 15)
        });
        var fields = new TableLayoutPanel { AutoSize = true, Dock = DockStyle.Top, ColumnCount = 3 };
        fields.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 170));
        fields.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        fields.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 85));
        AddField(fields, "programDirectory", "Program folder", Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Weather Operations Dashboard"), true);
        AddField(fields, "dataDirectory", "Data folder", Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Weather Operations Dashboard"), true);
        AddField(fields, "certificateFile", "Certificate chain (PEM)", "", false);
        AddField(fields, "privateKeyFile", "Private key (PEM)", "", false);
        AddField(fields, "caFile", "CA chain (optional)", "", false);
        AddField(fields, "serverName", "Client server DNS name", "", null);
        AddField(fields, "hostAddress", "Listen address", "0.0.0.0", null);
        AddField(fields, "port", "HTTPS port", "8000", null);
        foreach (var check in new[] { upgrade, desktopShortcut, startup, ldaps })
        {
            fields.Controls.Add(check, 0, fields.RowCount++);
            fields.SetColumnSpan(check, 3); check.Margin = new Padding(0, 8, 0, 4);
        }
        panel.Controls.Add(fields);
        panel.Controls.Add(log);
        var buttons = new FlowLayoutPanel { AutoSize = true, FlowDirection = FlowDirection.RightToLeft, Dock = DockStyle.Fill };
        var close = new Button { Text = "Close", AutoSize = true };
        var save = new Button { Text = "Save log...", AutoSize = true };
        save.Click += (sender, e) => {
            using (var dialog = new SaveFileDialog { Filter = "Text log|*.txt", FileName = "WeatherSetup.log.txt" })
                if (dialog.ShowDialog(this) == DialogResult.OK)
                    try { File.WriteAllText(dialog.FileName, log.Text); }
                    catch (IOException error) { MessageBox.Show(error.Message, "Could not save log"); }
                    catch (UnauthorizedAccessException error) { MessageBox.Show(error.Message, "Could not save log"); }
        };
        close.Click += (sender, e) => Close();
        install.Click += async (sender, e) => await Install();
        buttons.Controls.Add(close); buttons.Controls.Add(install); buttons.Controls.Add(save);
        panel.Controls.Add(buttons);
        Controls.Add(panel);
        FormClosing += (sender, e) => { if (busy) { e.Cancel = true; MessageBox.Show("Wait for installation to finish before closing."); } };
        upgrade.CheckedChanged += (sender, e) => {
            foreach (var name in new[] { "certificateFile", "privateKeyFile", "caFile", "serverName", "hostAddress", "port" })
                inputs[name].Enabled = !upgrade.Checked;
            install.Text = upgrade.Checked ? "Upgrade" : "Install";
        };
    }

    void AddField(TableLayoutPanel panel, string name, string title, string initial, bool? folder)
    {
        int row = panel.RowCount++;
        var input = new TextBox { Text = initial, Dock = DockStyle.Fill, Margin = new Padding(3, 5, 3, 5) };
        inputs[name] = input;
        panel.Controls.Add(new Label { Text = title, AutoSize = true, Anchor = AnchorStyles.Left }, 0, row);
        panel.Controls.Add(input, 1, row);
        if (folder.HasValue)
        {
            var browse = new Button { Text = "Browse...", AutoSize = true };
            browse.Click += (sender, e) => {
                if (folder.Value)
                {
                    using (var dialog = new FolderBrowserDialog())
                        if (dialog.ShowDialog(this) == DialogResult.OK) input.Text = dialog.SelectedPath;
                }
                else using (var dialog = new OpenFileDialog { Filter = "PEM files|*.pem;*.crt;*.key|All files|*.*", CheckFileExists = true })
                    if (dialog.ShowDialog(this) == DialogResult.OK) input.Text = dialog.FileName;
            };
            panel.Controls.Add(browse, 2, row);
        }
    }

    static string Hash(Stream stream)
    {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static void Extract(string target)
    {
        target = Path.GetFullPath(target);
        if (Directory.Exists(target) || File.Exists(target)) throw new IOException("Extraction destination must not exist.");
        var security = new DirectorySecurity();
        security.SetAccessRuleProtection(true, false);
        foreach (var sid in new[] { WindowsIdentity.GetCurrent().User, new SecurityIdentifier("S-1-5-18"), new SecurityIdentifier("S-1-5-32-544") })
            security.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl, InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        Directory.CreateDirectory(target, security);
        var assembly = Assembly.GetExecutingAssembly();
        string expected;
        using (var reader = new StreamReader(assembly.GetManifestResourceStream("payload.sha256"))) expected = reader.ReadToEnd().Trim();
        using (var resource = assembly.GetManifestResourceStream("payload.zip"))
        {
            if (Hash(resource) != expected) throw new InvalidDataException("Installer payload checksum failed.");
        }
        using (var resource = assembly.GetManifestResourceStream("payload.zip"))
        using (var archive = new ZipArchive(resource, ZipArchiveMode.Read))
        {
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var entry in archive.Entries)
            {
                string path = Path.GetFullPath(Path.Combine(target, entry.FullName));
                if (entry.FullName.Contains(":") || !path.StartsWith(target + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase) || !names.Add(path))
                    throw new InvalidDataException("Invalid or duplicate payload path.");
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (var input = entry.Open())
                using (var output = new FileStream(path, FileMode.CreateNew)) input.CopyTo(output);
            }
        }
    }

    void WriteLog(string text)
    {
        if (IsDisposed) return;
        if (InvokeRequired) { BeginInvoke(new Action<string>(WriteLog), text); return; }
        log.AppendText(text + Environment.NewLine);
    }

    async Task Install()
    {
        int port;
        if (!int.TryParse(inputs["port"].Text, out port) || port < 1 || port > 65535)
        { MessageBox.Show("Choose a port between 1 and 65535."); return; }
        if (!upgrade.Checked)
        {
            foreach (var name in new[] { "certificateFile", "privateKeyFile" })
                if (!File.Exists(inputs[name].Text)) { MessageBox.Show("Select an existing " + name + " PEM file."); return; }
            if (string.IsNullOrWhiteSpace(inputs["serverName"].Text)) { MessageBox.Show("Enter the client server DNS name."); return; }
        }
        if (!Path.IsPathRooted(inputs["programDirectory"].Text) || !Path.IsPathRooted(inputs["dataDirectory"].Text))
        { MessageBox.Show("Program and data folders must be absolute paths."); return; }
        var configuration = inputs.ToDictionary(pair => pair.Key, pair => (object)pair.Value.Text.Trim());
        configuration["port"] = port;
        configuration["upgrade"] = upgrade.Checked;
        configuration["createDesktopShortcut"] = desktopShortcut.Checked;
        configuration["enableStartup"] = startup.Checked;
        configuration["enableLdaps"] = ldaps.Checked;
        string temporary = Path.Combine(Path.GetTempPath(), "WeatherSetup-" + Guid.NewGuid().ToString("N"));
        busy = true; install.Enabled = false; log.Clear();
        try
        {
            WriteLog("Extracting and verifying the bundled release and Python runtime...");
            await Task.Run(() => Extract(temporary));
            string config = Path.Combine(temporary, "configuration.json");
            File.WriteAllText(config, new JavaScriptSerializer().Serialize(configuration), new UTF8Encoding(false));
            var info = new ProcessStartInfo(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe")) {
                Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + Path.Combine(temporary, "setup-runtime.ps1") + "\" -ConfigurationFile \"" + config + "\"",
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                WorkingDirectory = temporary
            };
            using (var process = new Process { StartInfo = info })
            {
                process.OutputDataReceived += (sender, e) => { if (e.Data != null) WriteLog(e.Data); };
                process.ErrorDataReceived += (sender, e) => { if (e.Data != null) WriteLog(e.Data); };
                process.Start(); process.BeginOutputReadLine(); process.BeginErrorReadLine();
                await Task.Run(() => process.WaitForExit());
                if (process.ExitCode != 0) throw new InvalidOperationException("Installation failed. Review the details above; existing data is not reset. Correct the reported problem before retrying.");
            }
            WriteLog("SUCCESS. Setup did not start the server or open firewall ports. Follow RELEASE_GUIDE.md in the program folder to launch and create the first administrator.");
            MessageBox.Show(this, "Installation complete. The server has not been started. See RELEASE_GUIDE.md in the program folder for startup and commissioning.", "Weather setup", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
        catch (Exception error) { WriteLog("ERROR: " + error.Message); MessageBox.Show(this, error.Message, "Setup failed", MessageBoxButtons.OK, MessageBoxIcon.Error); }
        finally
        {
            if (Directory.Exists(temporary))
            {
                try
                {
                    foreach (string file in Directory.GetFiles(temporary, "*", SearchOption.AllDirectories)) File.Delete(file);
                    foreach (string directory in Directory.GetDirectories(temporary, "*", SearchOption.AllDirectories).OrderByDescending(path => path.Length)) Directory.Delete(directory);
                    Directory.Delete(temporary);
                }
                catch (IOException error) { WriteLog("Temporary setup files remain at " + temporary + ": " + error.Message); }
                catch (UnauthorizedAccessException error) { WriteLog("Temporary setup cleanup requires administrator attention: " + error.Message); }
            }
            busy = false; install.Enabled = true;
        }
    }
}
