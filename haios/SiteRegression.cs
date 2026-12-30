using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

internal sealed partial class Api
{
    internal string SiteTestCookie
    {
        get { var c=jar.GetCookies(Origin)["sessionid"]; return c==null ? "" : c.Value; }
        set { jar.SetCookies(Origin,value); }
    }
}

// Both servers have the same account name but independent passwords, sessions and CSRF tokens.
// All requests use injected handlers. The test uses only a fresh directory and unique vault names.
internal static class SiteRegression
{
    private const string CampusUrl="https://192.0.2.15:9090";
    private const string TestPin="0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF";
    private const string PublicUrl="https://haios.example.org";
    const string User="same-user";
    static void Check(bool ok,string why) { if (!ok) throw new Exception(why); }
    static void Expect<T>(Action operation) where T:Exception
    {
        try { operation(); } catch(T) { return; }
        throw new Exception("Expected "+typeof(T).Name);
    }
    sealed class Server
    {
        internal readonly string Site, Tag;
        internal readonly string Secret=Guid.NewGuid().ToString("N");
        internal string Valid="";
        internal int Calls, Logins, Logouts;
        internal bool Rotate;
        internal SiteProfiles Guard;
        internal Server(string origin,string tag) { Site=origin; Tag=tag; }
        internal Api Client()
        {
            var handler=new Handler(this);
            return handler.Client=new Api(Site,new SiteRequestGuard(handler,new Uri(Site),false,Guard));
        }
        internal void Login(SessionStore store)
        {
            using (var api=Client())
            {
                api.Authenticate(User,Secret);
                api.SaveLogin(true,Secret,store);
            }
        }
        internal void Verify(SessionStore store)
        {
            using (var api=Api.Load(store))
            {
                Check(api.Origin.GetLeftPart(UriPartial.Authority)==Site && api.Username==User,"profile changed");
                Check(api.SiteTestCookie==Valid,"wrong or stale cookie");
                Check(store.Vault.Get(Site,User)==Secret,"missing or overwritten credential");
            }
        }
    }
    sealed class Handler:HttpMessageHandler
    {
        readonly Server server;
        internal Api Client;
        internal Handler(Server value) { server=value; }
        Task<HttpResponseMessage> Reply(int status,object body,bool rotate=false)
        {
            var response=new HttpResponseMessage((HttpStatusCode)status);
            response.Content=new StringContent(Api.Json.Serialize(body),Encoding.UTF8,"application/json");
            if (rotate)
            {
                server.Valid=server.Tag+"-"+server.Calls;
                string header="sessionid="+server.Valid+"; Secure; HttpOnly; Path=/";
                Client.SiteTestCookie=header;
                response.Headers.TryAddWithoutValidation("Set-Cookie",header);
            }
            return Task.FromResult(response);
        }
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req,CancellationToken token)
        {
            server.Calls++;
            Check(req.RequestUri.GetLeftPart(UriPartial.Authority)==server.Site,"request crossed origins");
            string path=req.RequestUri.AbsolutePath;
            string cookie=Client.SiteTestCookie;
            Check(cookie=="" || cookie.StartsWith(server.Tag+"-",StringComparison.Ordinal),"foreign cookie");
            if (path=="/api/v2/auth/csrf/") return Reply(200,new {csrf_token="before-"+server.Tag});
            if (req.Method==HttpMethod.Post)
            {
                string expected=path=="/api/v2/auth/login/" ? "before-" : "after-";
                Check(req.Headers.GetValues("X-CSRFToken").Single()==expected+server.Tag,"foreign CSRF token");
                Check(req.Headers.GetValues("Origin").Single()==server.Site,"wrong origin header");
            }
            if (path=="/api/v2/auth/login/")
            {
                var body=Api.Object(Api.Json.DeserializeObject(req.Content.ReadAsStringAsync().Result));
                Check(Api.Text(body,"username")==User && Api.Text(body,"password")==server.Secret,"foreign credential");
                server.Logins++;
                return Reply(200,new {csrf_token="after-"+server.Tag},true);
            }
            if (cookie.Length==0 || cookie!=server.Valid) return Reply(401,new {});
            if (path=="/api/v2/site/bootstrap/") return Reply(200,new {user=new {username=User}});
            if (path=="/api/v2/auth/logout/") { server.Logouts++; return Reply(200,new {}); }
            Check(path=="/api/v2/items/","unexpected route");
            bool rotate=server.Rotate;
            server.Rotate=false;
            return Reply(200,new {},rotate);
        }
    }
    sealed class Counter : HttpMessageHandler
    {
        internal int Calls;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req,CancellationToken cancellation)
        {
            Calls++;
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK));
        }
    }
    static void Send(HttpMessageInvoker client,string address,string header=null,bool post=false)
    {
        using (var req=new HttpRequestMessage(post ? HttpMethod.Post : HttpMethod.Get,address))
        {
            if (header!=null) req.Headers.TryAddWithoutValidation(header,"fixture");
            using (var res=client.SendAsync(req,CancellationToken.None).GetAwaiter().GetResult())
                Check(res.IsSuccessStatusCode,"mock request failed");
        }
    }
    static void GuardChecks(SiteProfiles profiles)
    {
        var lan=new Counter();
        var web=new Counter();
        var anon=new Counter();
        string csrf=CampusUrl+"/api/v2/auth/csrf/";
        string boot=CampusUrl+"/api/v2/site/bootstrap/";
        string other=PublicUrl+"/api/v2/auth/csrf/";
        using(var guarded=new HttpMessageInvoker(new SiteRequestGuard(lan,new Uri(CampusUrl),false,profiles)))
        using(var probe=new HttpMessageInvoker(new SiteRequestGuard(anon,new Uri(CampusUrl),true,profiles)))
        using(var normal=new HttpMessageInvoker(new SiteRequestGuard(web,new Uri(PublicUrl),false,profiles)))
        {
            Send(normal,other);
            Send(probe,csrf);
            foreach (string header in new[]{"Cookie","Authorization","X-CSRFToken"})
                Expect<InvalidOperationException>(()=>Send(probe,csrf,header));
            Expect<InvalidOperationException>(()=>Send(probe,boot));
            Expect<InvalidOperationException>(()=>Send(probe,other));
            Expect<InvalidOperationException>(()=>Send(probe,csrf,null,true));
            Expect<InvalidOperationException>(()=>Send(normal,csrf));
            Expect<InvalidOperationException>(()=>Send(guarded,boot,"Cookie"));
            profiles.Run(new[]{"site","trust","campus",TestPin.ToLowerInvariant()});
            Send(guarded,boot,"Cookie");
            Expect<InvalidOperationException>(()=>Send(guarded,other));
            profiles.Run(new[]{"site","untrust","campus"});
            Expect<InvalidOperationException>(()=>Send(guarded,boot,"Cookie"));
            Check(!profiles.IsConfirmed && lan.Calls==1 && web.Calls==1 && anon.Calls==1,"request guard bypassed");
        }
    }
    public static int Main(string[] args)
    {
        Check(args.Length==1 && !Directory.Exists(args[0]),"Supply a fresh test folder.");
        string home=Directory.CreateDirectory(args[0]).FullName;
        string prefix="HAIOS.CLI/test/"+Guid.NewGuid().ToString("N");
        var web=new Server(PublicUrl,"web");
        var lan=new Server(CampusUrl,"lan");
        var servers=new Dictionary<string,Server>{{web.Site,web},{lan.Site,lan}};
        Func<SiteProfiles> reopen=()=>new SiteProfiles(home,prefix,origin=>servers[origin].Client());
        var sites=reopen();
        Check(sites.Address("public")=="" && sites.Address("campus")=="","unconfigured site");
        Check(sites.FromPrompt(PublicUrl)=="public","legacy URL prompt failed");
        Expect<InvalidOperationException>(()=>sites.RequireTrust("campus"));
        Expect<ArgumentException>(()=>sites.Run(new[]{"site","configure","campus","http://192.0.2.15",TestPin}));
        Expect<ArgumentException>(()=>sites.Run(new[]{"site","configure","campus",CampusUrl,""}));
        Expect<ArgumentException>(()=>sites.Run(new[]{"site","configure","campus",CampusUrl,"not-a-hash"}));
        sites.Run(new[]{"site","configure","public",PublicUrl+"/"});
        sites=reopen();
        Expect<ArgumentException>(()=>sites.Run(new[]{"site","configure","campus",PublicUrl,TestPin}));
        sites.Run(new[]{"site","configure","campus",CampusUrl,TestPin});
        sites=reopen();
        web.Guard=lan.Guard=sites;
        Check(sites.Active=="public" && !sites.IsConfirmed,"unexpected initial settings");
        GuardChecks(sites);
        Check(sites.FromPrompt(CampusUrl+"/")=="campus" &&
            sites.FromPrompt(PublicUrl)=="public","server prompt mapping");
        Expect<ArgumentException>(()=>sites.FromPrompt(CampusUrl+"/other"));
        Expect<ArgumentException>(()=>sites.FromPrompt("https://192.0.2.15:9091"));
        Expect<ArgumentException>(()=>sites.FromPrompt("https://haios.example.org.other.invalid"));
        sites.RequireTrust("public");
        Expect<InvalidOperationException>(()=>sites.RequireTrust("campus"));
        Expect<ArgumentException>(()=>sites.Confirm(new string('0',64)));
        Check(!reopen().IsConfirmed,"accepted wrong pin");
        sites.Confirm(TestPin);
        sites=reopen();
        Check(sites.IsConfirmed,"confirmation was not persisted");
        sites.RequireTrust("campus");
        sites.Run(new[]{"site","configure","campus",CampusUrl,new string('A',64)});
        sites=reopen();
        Check(!sites.IsConfirmed,"rotated pin retained trust");
        sites.Run(new[]{"site","configure","campus",CampusUrl,TestPin});
        sites=reopen();
        Check(!sites.IsConfirmed,"old confirmation reused after rotation");
        sites.Confirm(TestPin);
        sites.Run(new[]{"site","use","campus"});
        Check(reopen().Active=="campus","selection was not persisted");
        Expect<ArgumentException>(()=>sites.For("../public"));
        Expect<ArgumentException>(()=>sites.Use("unknown"));
        Check(reopen().Active=="campus","invalid selection changed default");
        File.WriteAllText(Path.Combine(home,"active-site"),"unexpected");
        Expect<InvalidDataException>(()=>{string ignored=sites.Active;});
        sites.Use("campus");
        var pub=sites.For("public");
        var net=sites.For("campus");
        Check(pub.FileName==Path.Combine(home,"v2-session.dpapi"),"public session path changed");
        Check(net.FileName!=pub.FileName && Path.GetFullPath(net.FileName).StartsWith(
            home+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase),"campus session path");
        try
        {
            web.Login(pub);
            Expect<InvalidOperationException>(()=>sites.Run(new[]{"site","configure","public","https://other.example.org"}));
            File.Delete(Path.Combine(home,"public-origin"));
            Check(reopen().Address("public")==PublicUrl,"implicit public origin lost");
            Expect<ArgumentException>(()=>reopen().Run(new[]{"site","configure","campus",PublicUrl,TestPin}));
            sites.Run(new[]{"site","configure","public",PublicUrl});
            Expect<InvalidOperationException>(()=>Api.Load(net));
            lan.Login(net);
            File.Delete(Path.Combine(home,"campus","endpoint"));
            Expect<InvalidDataException>(()=>Api.Load(reopen().For("campus")));
            reopen().Run(new[]{"site","configure","campus",CampusUrl,TestPin});
            Check(!reopen().IsConfirmed,"configuration restored without confirmation");
            reopen().Confirm(TestPin);
            web.Verify(pub);
            lan.Verify(net);
            Check(pub.Vault.Get(lan.Site,User)==null && net.Vault.Get(web.Site,User)==null,"wrong vault scope");
            var savedWeb=File.ReadAllBytes(pub.FileName);
            var savedLan=File.ReadAllBytes(net.FileName);
            int calls=web.Calls+lan.Calls;
            using (var api=Api.Load(pub))
                Expect<InvalidDataException>(()=>api.SaveLogin(true,web.Secret,net));
            Check(savedLan.SequenceEqual(File.ReadAllBytes(net.FileName)),"wrong save overwrote campus file");
            lan.Verify(net);
            // Both files are valid DPAPI payloads for this user. Reject before any HTTP or vault operations.
            File.WriteAllBytes(pub.FileName,savedLan);
            File.WriteAllBytes(net.FileName,savedWeb);
            Expect<InvalidDataException>(()=>Api.Status(false,pub));
            Expect<InvalidDataException>(()=>Api.Status(false,net));
            Check(calls==web.Calls+lan.Calls,"swapped sessions sent a request");
            File.WriteAllBytes(pub.FileName,savedWeb);
            File.WriteAllBytes(net.FileName,savedLan);

            var restarted=reopen();
            lan.Rotate=true;
            using (var api=Api.Load(restarted.For(restarted.Active))) api.Request("GET","items/");
            Check(!savedLan.SequenceEqual(File.ReadAllBytes(net.FileName)),"campus renewal not saved");
            Check(savedWeb.SequenceEqual(File.ReadAllBytes(pub.FileName)),"campus renewal modified public file");
            lan.Verify(net);
            using (var api=Api.Load(net))
            {
                restarted.Use("public");
                lan.Valid="expired";
                api.Request("GET","items/");
            }
            Check(reopen().Active=="public" && lan.Logins==2 && web.Logins==1,"401 used new default");
            lan.Verify(net);
            web.Verify(pub);
            savedLan=File.ReadAllBytes(net.FileName);
            web.Valid="expired";
            using (var api=Api.Load(pub)) api.Request("GET","items/");
            Check(web.Logins==2 && lan.Logins==2 && savedLan.SequenceEqual(File.ReadAllBytes(net.FileName)),
                "public recovery modified campus");
            web.Verify(pub);
            savedWeb=File.ReadAllBytes(pub.FileName);
            Api.SignOut(true,net);
            Check(!File.Exists(net.FileName) && net.Vault.Get(lan.Site,User)==null && lan.Logouts==1,
                "campus logout did not clear its state");
            Check(web.Logouts==0 && savedWeb.SequenceEqual(File.ReadAllBytes(pub.FileName)),"campus logout hit public");
            web.Verify(pub);
            lan.Login(net);
            Api.SignOut(true,pub);
            Check(!File.Exists(pub.FileName) && pub.Vault.Get(web.Site,User)==null && web.Logouts==1,
                "public logout did not clear its state");
            lan.Verify(net);
            Check(Api.Status(false,net)==0 && lan.Logouts==1,"public logout hit campus");
            calls=lan.Calls;
            sites.Untrust();
            Check(Api.Status(true,net)==0,"unconfirmed site lost local status");
            Expect<InvalidOperationException>(()=>Api.Status(false,net));
            using (var api=Api.Load(net))
                Expect<InvalidOperationException>(()=>api.ReadStream("stream/",true,s=>{}));
            Expect<InvalidOperationException>(()=>Api.SignOut(false,net));
            Check(calls==lan.Calls && !File.Exists(net.FileName) && net.Vault.Get(lan.Site,User)==lan.Secret,
                "untrusted client leaked a request or changed credentials");
        }
        finally { try { pub.Vault.Forget(); } finally { net.Vault.Forget(); } }
        Console.WriteLine("PASS: site selection, pin confirmation, DPAPI origin binding, isolated renewal, 401, vault and logout.");
        return 0;
    }
}
