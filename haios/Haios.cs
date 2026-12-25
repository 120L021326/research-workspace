using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;

internal static class Haios
{
    internal static int Main(string[] args)
    {
        CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
        Console.OutputEncoding = new UTF8Encoding(false);
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12 | (SecurityProtocolType)12288; // TLS 1.3 on Windows Schannel
        try
        {
            if (args.Length == 0)
            {
                if (Console.IsInputRedirected || Console.IsOutputRedirected) return Help(args);
                return Menu();
            }
            if (args.SequenceEqual(new[]{"--version"}) || args.SequenceEqual(new[]{"-V"}))
            { Console.WriteLine("haios 0.1.2+workspace.api-v2.4"); return 0; }
            if (args[0] == "help" || args.Any(s=>s=="--help" || s=="-h")) return Help(args);
            if (args.SequenceEqual(new[]{"login"}) || args.SequenceEqual(new[]{"login","--remember"}))
            { Login(args.Length==2); return 0; }
            if (args.SequenceEqual(new[]{"logout"}) || args.SequenceEqual(new[]{"logout","--forget"}))
            { Api.SignOut(args.Length==2); return 0; }
            if (args.SequenceEqual(new[]{"auth","status"}) || args.SequenceEqual(new[]{"auth","status","--local"}))
                return Api.Status(args.Length==3);
            var family = args[0];
            var cmd = args.Length > 1 ? args[1] : "";
            string[] options = args.Skip(2).ToArray();
            if (!Mutations.Handles(family,cmd) && !new[]{"list","usage","log","events"}.Contains(cmd) && !args.SequenceEqual(new[]{"dashboard"}))
                throw new ArgumentException("Unknown or unsupported API v2 command. See haios help.");
            using (var api = Api.Load())
            {
                if (Mutations.Handles(family,cmd)) Mutations.Run(api,family,cmd,options);
                else if (args.SequenceEqual(new[]{"dashboard"})) Extra.Dashboard(api);
                else if (args.SequenceEqual(new[]{"node","list"})) Lists.Nodes(api);
                else if (family=="task" && cmd=="list") Lists.Tasks(api, options);
                else Extra.Dispatch(api, family, cmd, options);
            }
            return 0;
        }
        catch (Exception e)
        {
            string message = e.Message;
            if (e is HttpRequestException && e.InnerException != null) message += " " + e.InnerException.Message;
            Console.Error.WriteLine("haios: " + message); return 1;
        }
    }
    private static string Prompt(string label, string fallback)
    {
        Console.Error.Write(label + (fallback=="" ? "" : " ["+fallback+"]") + ": ");
        string input = Console.ReadLine();
        if (input == null) throw new EndOfStreamException("Login input ended.");
        return input.Trim().Length == 0 ? fallback : input.Trim();
    }
    private static string Password()
    {
        Console.Error.Write("Password: ");
        var buffer = new StringBuilder();
        while (true)
        {
            var key = Console.ReadKey(true);
            if (key.Key == ConsoleKey.Enter) { Console.Error.WriteLine(); return buffer.ToString(); }
            if (key.Key == ConsoleKey.Backspace) { if (buffer.Length != 0) buffer.Length--; }
            else if (!Char.IsControl(key.KeyChar)) buffer.Append(key.KeyChar);
        }
    }
    private static void Login(bool remember)
    {
        if (Console.IsInputRedirected)
            throw new InvalidOperationException("Run haios login in an interactive terminal. Do not pipe credentials.");
        string server="", user="";
        if (Api.HasSession())
        {
            try { using(var saved=Api.Load()) { server=saved.Origin.GetLeftPart(UriPartial.Authority); user=saved.Username; } }
            catch (System.Security.Cryptography.CryptographicException) { }
            catch (InvalidDataException) { }
        }
        using (var api = new Api(Prompt("Server URL (https://host)", server)))
        {
            string name=Prompt("Username", user);
            if (name.Length==0) throw new ArgumentException("Username is required.");
            if (remember)
                Console.Error.WriteLine("After verification, save this login on this PC in Windows Credential Manager (replaces the previous HAIOS login).");
            string password=Password();
            if (password.Length==0) throw new ArgumentException("Password is required.");
            api.Authenticate(name,password);
            api.SaveLogin(remember, password);
            password=null;
            Console.WriteLine("Logged in as " + api.Username + " (" + api.Origin.Host + "). Auto-login: " + (remember ? "enabled." : "off."));
        }
    }
    private static int Help(string[] args)
    {
        var rest = args.Where(s=>s!="help" && s!="-h" && s!="--help").ToArray();
        if (rest.Length == 0)
        {
            Console.WriteLine("HAIOS cluster CLI (local API v2)\n\nUsage: haios [COMMAND]\n\n  login [--remember] | logout [--forget] | auth status [--local]\n  dashboard\n  node list | node usage [NAME]\n  task list [--all | --pending | --done] [--json]\n  job list [--done] [--json]\n  exp list [-t active|done|paused] [-o] [--json]\n  image list [-t temp|user|public]\n  task log <ID> [--download] | job log <ID> | exp log <ID>\n  task events <ID>\n  task|job|exp create [OPTIONS] | delete <ID>\n  exp stop <ID> | exp start <ID>   (managed checkpoint / restore)\n\nRun haios <COMMAND> --help for options and API availability.");
            return 0;
        }
        if (rest[0]=="login" || rest[0]=="logout" || rest[0]=="auth")
        {
            Console.WriteLine("haios login [--remember]\n  Save the session. --remember also replaces the single HAIOS credential on this PC\n  and enables one automatic sign-in on HTTP 401. Interactive terminal only.\n  Plain login disables automatic sign-in for this session.\n"+
                "haios auth status [--local]\n  Check the server identity without automatic sign-in. --local skips the network.\n  Cookie expiration is a hint, not a guarantee of server validity.\n"+
                "haios logout [--forget]\n  End the session and disable automatic sign-in. --forget also deletes the HAIOS credential.");
            return 0;
        }
        // Built-in help works offline, including on a clean Windows installation.
        string family=rest[0];
        string topic=String.Join(" ",rest);
        string[] usage={
            "dashboard", "node list", "node usage [NAME]", "image list [-t temp|user|public]",
            "task list [--all | --pending | --done] [--json]", "task events <ID>",
            "task log <ID> [--download]", "job list [--done] [--json]", "job log <ID>",
            "exp list [-t active|paused|done] [-o|--oport] [--json]", "exp log <ID>",
            "exp stop <ID>     Create a managed checkpoint if enabled.",
            "exp start <ID>    Restore the checkpoint of the same experiment."
        };
        var lines=new List<string>(usage);
        if (new[]{"task","job","exp"}.Contains(family))
        {
            lines.Add(family+" delete <ID>    Release this workload. This does not pause it.");
            lines.Add(family+" create --name NAME (--image NAME:TAG | --image-id ID)"+
                (family=="exp" ? "" : " --command COMMAND")+" [OPTIONS]");
        }
        var matches=lines.Where(line=>line==topic || line.StartsWith(topic+" ",StringComparison.Ordinal)).ToList();
        if (matches.Count==0) throw new ArgumentException("Unsupported help topic. Run haios --help.");
        foreach (string line in matches) Console.WriteLine("  haios "+line);
        if (rest.Length==2 && rest[1]=="create")
        {
            Console.WriteLine("  --cluster-id ID   Required when multiple clusters are visible");
            Console.WriteLine("  --hour 8          Duration in hours (whole minutes)");
            Console.WriteLine("  --gpu-type NAME   Required for GPU workloads; omit for CPU only");
            Console.WriteLine("  --gpu-memory MiB  Required for a vGPU configuration");
            Console.WriteLine("  --use-ib          Request InfiniBand");
            if (family=="job")
            {
                Console.WriteLine("  --workers 1 --gpu-per-worker 1 --cpu-per-worker 4 --memory-per-worker 32 --shm-per-worker 1");
                Console.WriteLine("  --launch-mode centralized|distributed   Separate distributed commands with ;;");
                Console.WriteLine("  CPU only: --gpu-per-worker 0");
            }
            else
            {
                Console.WriteLine("  --gpu 1 --cpu 4 --memory 32 --shm 1   Memory and shared memory in GiB");
                Console.WriteLine("  CPU only: --gpu 0");
                if (family=="exp")
                {
                    Console.WriteLine("  --outer-ssh       Request external SSH using account settings");
                    Console.WriteLine("  --snapshot        Opt in to checkpoints (zero shared memory, no IB, CPU or one whole GPU)");
                }
            }
        }
        return 0;
    }
    private static int Menu()
    {
        var commands=new[]{"dashboard","node list","node usage","task list","task list --done","job list","exp list","image list"};
        while(true)
        {
            Console.WriteLine("\nHAIOS API v2");
            for(int i=0;i<commands.Length;i++) Console.WriteLine("  "+(i+1)+"  "+commands[i]);
            Console.Write("Choose a view (q to quit): ");
            string s=Console.ReadLine();
            if(s==null || s=="q") return 0;
            int index;
            if(Int32.TryParse(s,out index) && index>0 && index<=commands.Length) Main(commands[index-1].Split(' '));
        }
    }
}
