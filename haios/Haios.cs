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
            string selected=null;
            if (args.Length!=0 && args[0]=="--site")
            {
                if (args.Length<2) throw new ArgumentException("Usage: haios --site public|campus COMMAND");
                selected=args[1];
                SiteProfiles.ValidateName(selected);
                args=args.Skip(2).ToArray();
            }
            if (args.Contains("--site"))
                throw new ArgumentException("Place --site public|campus once, before the command.");
            if (args.Length == 0)
            {
                if (Console.IsInputRedirected || Console.IsOutputRedirected) return Help(args);
                return Menu(selected ?? SiteProfiles.Local.Active);
            }
            if (args.SequenceEqual(new[]{"--version"}) || args.SequenceEqual(new[]{"-V"}))
            { Console.WriteLine("haios 0.1.2+workspace.api-v2.5"); return 0; }
            if (args[0] == "help" || args.Any(s=>s=="--help" || s=="-h")) return Help(args);
            var sites=SiteProfiles.Local;
            if (args[0]=="site")
            {
                if (selected!=null) throw new ArgumentException("Use site commands without --site. See haios site --help.");
                sites.Run(args);
                return 0;
            }
            string site=selected ?? sites.Active;
            var files=sites.For(site);
            if (args.SequenceEqual(new[]{"login"}) || args.SequenceEqual(new[]{"login","--remember"}))
            { Login(args.Length==2,site,selected==null); return 0; }
            if (args.SequenceEqual(new[]{"logout"}) || args.SequenceEqual(new[]{"logout","--forget"}))
            {
                Console.Error.WriteLine("Signing out of "+site+".");
                Api.SignOut(args.Length==2,files);
                return 0;
            }
            if (args.SequenceEqual(new[]{"auth","status"}) || args.SequenceEqual(new[]{"auth","status","--local"}))
                return Api.Status(args.Length==3,files);
            var family = args[0];
            var cmd = args.Length > 1 ? args[1] : "";
            string[] options = args.Skip(2).ToArray();
            if (!Mutations.Handles(family,cmd) && !new[]{"list","usage","log","events"}.Contains(cmd) && !args.SequenceEqual(new[]{"dashboard"}))
                throw new ArgumentException("Unknown or unsupported API v2 command. See haios help.");
            sites.RequireTrust(site);
            using (var api = Api.Load(files))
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
    private static void Login(bool remember,string current,bool chooseSite)
    {
        if (Console.IsInputRedirected)
            throw new InvalidOperationException("Run haios --site "+current+" login in an interactive terminal. Do not pipe credentials.");
        var sites=SiteProfiles.Local;
        string site=current;
        string server=sites.Address(site);
        if (chooseSite || (site=="public" && server==""))
        {
            string input=Prompt(chooseSite ? "Server URL (or public/campus)" : "Public server URL",server);
            site=sites.FromPrompt(input);
            if (!chooseSite && site!=current) throw new ArgumentException("Wrong site for --site "+current+".");
            server=input==site ? sites.RequireAddress(site) : SiteProfiles.NormalizeOrigin(input);
        }
        sites.RequireTrust(site);
        Console.Error.WriteLine("Signing in to "+site+" ("+server+").");
        var files=sites.For(site);
        string user="";
        if (File.Exists(files.FileName))
        {
            try { using(var saved=Api.Load(files)) if (saved.Origin.GetLeftPart(UriPartial.Authority)==server) user=saved.Username; }
            catch (System.Security.Cryptography.CryptographicException) { }
            catch (InvalidDataException) { }
        }
        using (var api = files.Create(server))
        {
            string name=Prompt("Username", user);
            if (name.Length==0) throw new ArgumentException("Username is required.");
            if (remember)
                Console.Error.WriteLine("After verification, replace only the "+site+" login in Windows Credential Manager.");
            string password=Password();
            if (password.Length==0) throw new ArgumentException("Password is required.");
            api.Authenticate(name,password);
            api.SaveLogin(remember, password,files);
            password=null;
            Console.WriteLine("Logged in as " + api.Username + " (" + server + "). Auto-login: " + (remember ? "enabled." : "off."));
            if (chooseSite && site!=current)
            {
                sites.Use(site);
                Console.WriteLine("Default: "+site);
            }
        }
    }
    private static int Help(string[] args)
    {
        var rest = args.Where(s=>s!="help" && s!="-h" && s!="--help").ToArray();
        if (rest.Length == 0)
        {
            Console.WriteLine("HAIOS cluster CLI (local API v2.5)\n\nUsage: haios [--site public|campus] [COMMAND]\n\n  site list | site configure NAME URL [SHA256] | site use NAME | site probe NAME | site trust campus SHA256 | site untrust campus\n  login [--remember] | logout [--forget] | auth status [--local]\n  dashboard\n  node list | node usage [NAME]\n  task list [--all | --pending | --done] [--json]\n  job list [--done] [--json]\n  exp list [-t active|done|paused] [-o] [--json]\n  image list [-t temp|user|public]\n  task log <ID> [--download] | job log <ID> | exp log <ID>\n  task events <ID>\n  task|job|exp create [OPTIONS] | delete <ID>\n  exp stop <ID> | exp start <ID>   (managed checkpoint / restore)\n\nRun haios <COMMAND> --help for options and API availability.");
            return 0;
        }
        if (rest[0]=="site")
        {
            Console.WriteLine("haios site configure public URL          Optional fixed HTTPS origin (Windows TLS)\n"+
                "haios site configure campus URL SHA256   Set a campus HTTPS origin and expected certificate SHA-256\n"+
                "haios site list                    Local session and trust status\n"+
                "haios site probe public|campus     Anonymous CSRF check only\n"+
                "haios site trust campus <SHA256>   Enter the certificate fingerprint independently supplied by the school admin\n"+
                "haios site untrust campus          Remove local confirmation only\n"+
                "haios site use public|campus       Change the default across terminals\n"+
                "haios --site campus login          Use one site for just this command\n"+
                "haios --site public node list      No automatic failover between sites");
            return 0;
        }
        if (rest[0]=="login" || rest[0]=="logout" || rest[0]=="auth")
        {
            Console.WriteLine("Prefix a command with --site public or --site campus for a one-time selection.\n"+
                "haios login [--remember]\n  Without --site, select a site by name or URL. A different selection becomes the default after login.\n  --remember replaces this site's Windows credential and enables one retry on HTTP 401.\n  Plain login disables automatic sign-in for this site. See haios site --help.\n"+
                "haios auth status [--local]\n  Check the server identity without automatic sign-in. --local skips the network.\n  Cookie expiration is a hint, not a guarantee of server validity.\n"+
                "haios logout [--forget]\n  End this site's session and disable automatic sign-in. --forget also deletes only this site's credential.");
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
    private static int Menu(string site)
    {
        var commands=new[]{"dashboard","node list","node usage","task list","task list --done","job list","exp list","image list"};
        while(true)
        {
            Console.WriteLine("\nHAIOS API v2.5 - "+site);
            for(int i=0;i<commands.Length;i++) Console.WriteLine("  "+(i+1)+"  "+commands[i]);
            Console.Write("Choose a view (q to quit): ");
            string s=Console.ReadLine();
            if(s==null || s=="q") return 0;
            int index;
            if(Int32.TryParse(s,out index) && index>0 && index<=commands.Length)
                Main(new[]{"--site",site}.Concat(commands[index-1].Split(' ')).ToArray());
        }
    }
}
