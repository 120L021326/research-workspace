using System;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

// Resolve the selected site once. Only these two names can select a file or vault key.
internal sealed class SiteProfiles
{
    private static readonly Lazy<SiteProfiles> local =
        new Lazy<SiteProfiles>(()=>new SiteProfiles(Api.Home,LoginVault.Target,null));
    internal static SiteProfiles Local { get { return local.Value; } }
    private readonly string activeFile, publicFile, campusFile, confirmationFile, publicOrigin;
    private readonly SessionStore web, campus;
    internal readonly CampusTls Campus;

    internal SiteProfiles(string home,string credentialPrefix,Func<string,Api> create)
    {
        string folder=Path.Combine(home,"campus");
        activeFile=Path.Combine(home,"active-site");
        publicFile=Path.Combine(home,"public-origin");
        campusFile=Path.Combine(folder,"endpoint");
        confirmationFile=Path.Combine(folder,"confirmed-endpoint");
        string url=Read(publicFile), pair=Read(campusFile);
        if (url!=null) publicOrigin=NormalizeOrigin(url);
        if (pair!=null)
        {
            var parts=pair.Split('\n');
            if (parts.Length!=2) throw new InvalidDataException("Invalid campus endpoint file.");
            Campus=new CampusTls(parts[0].TrimEnd('\r'),parts[1]);
            if (Campus.Origin==publicOrigin) throw new InvalidDataException("The two HTTPS origins must differ.");
        }
        if (create==null) create=site=>new Api(site,null,this);
        web=new SessionStore(home,new LoginVault(credentialPrefix),create,"public",publicOrigin,
            Campus==null ? null : Campus.Origin);
        campus=new SessionStore(folder,new LoginVault(credentialPrefix+"/campus"),create,"campus",
            Campus==null ? null : Campus.Origin);
    }
    internal static string NormalizeOrigin(string input)
    {
        Uri uri;
        if (String.IsNullOrWhiteSpace(input) || !Uri.TryCreate(input,UriKind.Absolute,out uri) ||
            uri.Scheme!="https" || uri.UserInfo.Length!=0 || uri.Host.Length==0 || uri.Port<1 ||
            uri.AbsolutePath!="/" || uri.Query.Length!=0 || uri.Fragment.Length!=0 ||
            !System.Text.RegularExpressions.Regex.IsMatch(input,@"\Ahttps://[^\s/?#@\\]+/?\z",
                System.Text.RegularExpressions.RegexOptions.IgnoreCase))
            throw new ArgumentException("Expected an HTTPS origin such as https://cluster.example.org:8443 without credentials or an API path.");
        return uri.GetLeftPart(UriPartial.Authority);
    }
    internal static void ValidateName(string name)
    {
        if (name!="public" && name!="campus") throw new ArgumentException("Expected public or campus. See haios site --help.");
    }
    internal SessionStore For(string name)
    {
        ValidateName(name);
        return name=="public" ? web : campus;
    }
    // Without an explicit public configuration, v2.4 sessions supply their own origin.
    internal string Address(string name)
    {
        ValidateName(name);
        if (name=="campus") return Campus==null ? "" : Campus.Origin;
        if (publicOrigin!=null) return publicOrigin;
        string saved=Api.SavedOrigin(web);
        if (saved!=null) web.CheckSite(saved);
        return saved ?? "";
    }
    internal string RequireAddress(string name)
    {
        string origin=Address(name);
        if (origin=="") throw new InvalidOperationException("Configure "+name+" first. See haios site --help.");
        return origin;
    }
    internal string FromPrompt(string value)
    {
        if (value=="public" || value=="campus") return value;
        string origin=NormalizeOrigin(value);
        if (Campus!=null && origin==Campus.Origin) return "campus";
        if (publicOrigin==null || publicOrigin==origin) return "public";
        throw new ArgumentException("Unknown address. Check haios site list.");
    }
    private static string Read(string path)
    {
        try { return File.ReadAllText(path,Encoding.UTF8).Trim(); }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }
    // Caller holds the settings lock. Replacement keeps concurrent readers from seeing partial data.
    private static void Write(string path,string value)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        string temp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try
        {
            File.WriteAllText(temp,value+"\n",new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temp,path,null);
            else File.Move(temp,path);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
    }
    internal string Active
    {
        get
        {
            string name=Read(activeFile) ?? "public";
            if (name!="public" && name!="campus")
                throw new InvalidDataException("Invalid active site. Run haios site use public or haios site use campus.");
            return name;
        }
    }
    internal void Use(string name)
    {
        ValidateName(name);
        if (name=="campus") RequireAddress(name);
        Api.Locked(()=>{ Write(activeFile,name); return true; },"-sites");
    }
    private string Binding { get { return Campus==null ? null : Campus.Origin+"\n"+Campus.Pin; } }
    internal bool IsConfirmed
    {
        get { return Campus!=null && Read(campusFile)==Binding && Read(confirmationFile)==Binding; }
    }
    private void Configure(string name,string address,string pin)
    {
        string origin=NormalizeOrigin(address);
        var files=For(name);
        string value=name=="public" ? origin : origin+"\n"+CampusTls.NormalizePin(pin);
        if (name=="campus" && publicOrigin==null && Api.SavedOrigin(web)==origin)
            throw new ArgumentException("The public session already uses this origin.");
        files.Locked(()=>{
            string saved=Api.SavedOrigin(files);
            if (saved!=null && saved!=origin)
                throw new InvalidOperationException("A session for another origin exists. Check "+files.Command+" auth status --local before changing sites.");
            return Api.Locked(()=>{
                string other=Read(name=="public" ? campusFile : publicFile);
                if (other!=null && other.Split('\n')[0].Trim()==origin)
                    throw new ArgumentException("Public and campus origins must differ.");
                if (name=="public") Write(publicFile,value);
                else if (Read(campusFile)!=value)
                {
                    if (File.Exists(confirmationFile)) File.Delete(confirmationFile);
                    Write(campusFile,value);
                }
                return true;
            },"-sites");
        });
        Console.WriteLine("Configured "+name+" ("+origin+"). Check haios site list.");
    }
    internal void Confirm(string fingerprint)
    {
        RequireAddress("campus");
        if (CampusTls.NormalizePin(fingerprint)!=Campus.Pin)
            throw new ArgumentException("SHA-256 mismatch. Verify the campus certificate with your administrator.");
        Api.Locked(()=>{
            if (Read(campusFile)!=Binding) throw new InvalidOperationException("Campus settings changed. Recheck the endpoint.");
            Write(confirmationFile,Binding);
            return true;
        },"-sites");
    }
    internal void Untrust()
    {
        Api.Locked(()=>{ if (File.Exists(confirmationFile)) File.Delete(confirmationFile); return true; },"-sites");
    }
    internal void RequireTrust(string name)
    {
        ValidateName(name);
        if (name=="campus" && !IsConfirmed)
            throw new InvalidOperationException("Configure the campus endpoint and independently verify its certificate SHA-256 before login. See haios site --help.");
    }
    internal void Run(string[] args)
    {
        if (args.Length==2 && args[1]=="list")
        {
            Console.WriteLine("Default: "+Active+" (local settings only)");
            foreach (var name in new[]{"public","campus"})
            {
                var address=name=="public" ? publicOrigin : (Campus==null ? null : Campus.Origin);
                Console.WriteLine("{0,-7} {1,-32} session={2}  TLS={3}",name,
                    address ?? (name=="public" ? "(from login)" : "(not configured)"),
                    File.Exists(For(name).FileName) ? "saved" : "none ",
                    name=="public" ? "Windows" : IsConfirmed ? "pin confirmed" : "confirmation required");
            }
            return;
        }
        if ((args.Length==4 && args[1]=="configure" && args[2]=="public") ||
            (args.Length==5 && args[1]=="configure" && args[2]=="campus"))
        {
            Configure(args[2],args[3],args.Length==5 ? args[4] : null);
            return;
        }
        if (args.Length==3 && args[1]=="use")
        {
            Use(args[2]);
            Console.WriteLine("Default: "+args[2]+". Sessions unchanged.");
            return;
        }
        if (args.Length==3 && args[1]=="probe")
        {
            string origin=RequireAddress(args[2]);
            Console.WriteLine("Anonymous GET "+origin+"/api/v2/auth/csrf/");
            Api.Probe(origin,this);
            Console.WriteLine("OK: JSON with csrf_token. No session used or saved.");
            if (args[2]=="campus") Console.WriteLine("Certificate matched the configured SHA-256. Local confirmation: "+(IsConfirmed?"recorded.":"still required."));
            return;
        }
        if (args.Length==4 && args[1]=="trust" && args[2]=="campus")
        {
            Confirm(args[3]);
            Console.WriteLine("Campus SHA-256 confirmation saved for this CLI. Windows trust store unchanged.");
            return;
        }
        if (args.Length==3 && args[1]=="untrust" && args[2]=="campus")
        {
            Untrust();
            Console.WriteLine("Campus confirmation removed. Sessions and saved credentials unchanged.");
            return;
        }
        throw new ArgumentException("Unknown site command or invalid arguments. See haios site --help.");
    }
}

// Shared by JSON requests, retries, streamed logs and logout, before cookies go on the wire.
internal sealed class SiteRequestGuard : DelegatingHandler
{
    private readonly string origin;
    private readonly bool probe;
    private readonly SiteProfiles profiles;
    internal SiteRequestGuard(HttpMessageHandler transport, Uri site, bool probeOnly, SiteProfiles sites)
        : base(transport)
    {
        origin=site.GetLeftPart(UriPartial.Authority);
        probe=probeOnly;
        profiles=sites;
    }
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellation)
    {
        Uri target=request.RequestUri;
        if (target.UserInfo.Length!=0 || target.GetLeftPart(UriPartial.Authority)!=origin ||
            target.Scheme!="https" || request.Headers.Host!=null)
            throw new InvalidOperationException("Request outside the selected HAIOS origin.");
        if (probe)
        {
            if (request.Method!=HttpMethod.Get || target.PathAndQuery!="/api/v2/auth/csrf/" ||
                request.Content!=null || request.Headers.Contains("Cookie") || request.Headers.Contains("Authorization") ||
                request.Headers.Contains("X-CSRFToken"))
                throw new InvalidOperationException("Only an anonymous CSRF probe is allowed.");
        }
        else if (profiles.Campus!=null && origin==profiles.Campus.Origin) profiles.RequireTrust("campus");
        return base.SendAsync(request,cancellation);
    }
}
