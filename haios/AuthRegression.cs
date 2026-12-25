using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Row=System.Collections.Generic.Dictionary<string,object>;

internal sealed partial class Api
{
    internal void SetTestCookie(string header) { jar.SetCookies(Origin,header); }
    internal Cookie TestCookie() { return jar.GetCookies(Origin)["sessionid"]; }
}

// This executable never connects to a site or uses the installed HAIOS credential.
internal static class AuthRegression
{
    const string Site="https://auth-fixture.invalid";
    const string User="fixture";
    static readonly string Password="test-\u7528\u6237-"+Guid.NewGuid().ToString("N");
    static void Check(bool valid,string text) { if (!valid) throw new Exception(text); }
    static void Expect<T>(Action action) where T:Exception
    {
        try { action(); } catch(T) { return; }
        throw new Exception("Expected "+typeof(T).Name);
    }
    sealed class Server
    {
        internal int Logins, Calls, Deny;
        internal bool Mismatch, Refuse, Rotate, Offline, RejectLogout;
        internal string Valid="initial";
        internal readonly List<string> Writes=new List<string>();
        internal Api NewClient(string site)
        {
            Check(site==Site,"wrong site");
            var handler=new Handler(this);
            return handler.Client=new Api(site,handler);
        }
        internal void Login(SessionStore files,bool save=true)
        {
            using(var api=NewClient(Site))
            {
                api.Authenticate(User,Password);
                api.SaveLogin(save,Password,files);
            }
        }
    }
    sealed class Handler:HttpMessageHandler
    {
        internal Api Client;
        readonly Server server;
        internal Handler(Server parent) { server=parent; }
        string Cookie()
        {
            var c=Client.TestCookie();
            return c==null?"":c.Value;
        }
        HttpResponseMessage Response(int code,object obj,string cookie=null,string type="application/json")
        {
            var result=new HttpResponseMessage((HttpStatusCode)code);
            result.Content=new StringContent(Api.Json.Serialize(obj),Encoding.UTF8,type);
            if(cookie!=null)
            {
                // Simulate the CookieContainer behavior of HttpClientHandler.
                string set="sessionid="+cookie+"; Path=/; Secure; HttpOnly; Max-Age=86400";
                Client.SetTestCookie(set);
                result.Headers.TryAddWithoutValidation("Set-Cookie",set);
            }
            return result;
        }
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req,CancellationToken token)
        {
            Interlocked.Increment(ref server.Calls);
            if(server.Offline) throw new HttpRequestException("Simulated offline");
            string path=req.RequestUri.AbsolutePath.Substring("/api/v2/".Length);
            if(path=="auth/csrf/") return Task.FromResult(Response(200,new {csrf_token="before"}));
            if(path=="auth/login/")
            {
                Interlocked.Increment(ref server.Logins);
                var body=Api.Object(Api.Json.DeserializeObject(req.Content.ReadAsStringAsync().Result));
                Check(Api.Text(body,"username")==User && Api.Text(body,"password")==Password,"login mismatch");
                if(server.Refuse) return Task.FromResult(Response(401,new {}));
                server.Valid="login"+server.Logins;
                return Task.FromResult(Response(200,new {csrf_token="after"+server.Logins},server.Valid));
            }
            if(path=="auth/logout/") return Task.FromResult(Response(server.RejectLogout?401:200,new {}));
            if(path=="workloads/" && req.Method==HttpMethod.Post)
            {
                server.Writes.Add(req.Content.ReadAsStringAsync().Result);
                if(Cookie()==server.Valid)
                    Check(req.Headers.GetValues("X-CSRFToken").Single()=="after"+server.Logins,"stale CSRF");
            }
            if(path!="site/bootstrap/" && server.Deny!=0) return Task.FromResult(Response(server.Deny,new {}));
            if(Cookie()!=server.Valid) return Task.FromResult(Response(401,new {}));
            if(path=="site/bootstrap/")
                return Task.FromResult(Response(200,new {user=new {username=server.Mismatch?"wrong":User}}));
            if(server.Rotate)
            {
                server.Rotate=false;
                server.Valid="renewed"+server.Calls;
                return Task.FromResult(Response(200,new {},server.Valid));
            }
            return Task.FromResult(Response(200,new {},null,path=="stream/"?"text/event-stream":"application/json"));
        }
    }

    public static int Main(string[] args)
    {
        Check(args.Length==1 && !Directory.Exists(args[0]),"Supply a fresh test folder.");
        Directory.CreateDirectory(args[0]);
        var vault=new LoginVault("HAIOS.CLI/test/"+Guid.NewGuid().ToString("N"));
        var server=new Server();
        var files=new SessionStore(args[0],vault,server.NewClient);
        try
        {
            vault.Put(Site,User,Password);
            Check(vault.Get(Site,User)==Password,"Windows credential round trip failed");
            Check(vault.Get(Site+":444",User)==null && vault.Get(Site,"other")==null,"wrong credential scope");
            vault.Forget();
            Check(vault.Get(Site,User)==null,"credential not removed");
            // Existing v2.3 sessions lack the opt-in flag. An expired cookie must not prevent loading.
            var legacy=new Row {{"server",Site},{"username",User},{"csrf","legacy"},{"cookies",new[]{
                new Row {{"name","sessionid"},{"value","old"},{"path","/"},{"expires",DateTime.UtcNow.AddDays(-1).ToString("o")}}}}};
            File.WriteAllBytes(files.FileName,System.Security.Cryptography.ProtectedData.Protect(
                Encoding.UTF8.GetBytes(Api.Json.Serialize(legacy)),null,System.Security.Cryptography.DataProtectionScope.CurrentUser));
            using(var api=Api.Load(files))
            {
                Check(api.TestCookie()==null,"expired cookie was sent");
                Expect<ApiError>(()=>api.Request("GET","items/"));
            }
            Check(server.Logins==0,"legacy session used credentials");
            server.Login(files,false);
            Check(vault.Get(Site,User)==null,"plain login created a credential");
            var initial=File.ReadAllBytes(files.FileName);
            using(var api=Api.Load(files)) api.Request("GET","items/");
            Check(initial.SequenceEqual(File.ReadAllBytes(files.FileName)),"unchanged session rewritten");
            server.Mismatch=true;
            Expect<InvalidDataException>(()=>Api.Status(false,files));
            server.Mismatch=false;
            server.Rotate=true;
            using(var api=Api.Load(files)) api.Request("GET","items/");
            Check(!initial.SequenceEqual(File.ReadAllBytes(files.FileName)),"rotation ignored");
            using(var api=Api.Load(files)) api.Request("GET","items/");
            server.Valid="expired";
            using(var api=Api.Load(files)) Expect<ApiError>(()=>api.Request("GET","items/"));
            Check(server.Logins==1,"plain login renewed with a password");

            server.Login(files);
            server.Valid="expired";
            var calls=server.Calls;
            Check(Api.Status(true,files)==0 && calls==server.Calls,"local status used network");
            Check(Api.Status(false,files)==1 && server.Logins==2,"status signed in");
            using(var first=Api.Load(files))
            using(var second=Api.Load(files))
            {
                Parallel.Invoke(()=>first.Request("GET","items/"),()=>second.Request("GET","items/"));
                Check(server.Logins==3,"parallel requests signed in twice");
                first.Request("GET","items/");
            }
            using(var api=Api.Load(files))
            {
                server.Valid="expired";
                bool read=false;
                api.ReadStream("stream/",true,s=>{read=true;});
                Check(read && server.Logins==4,"stream did not resume");
            }
            server.Valid="expired";
            using(var api=Api.Load(files))
                api.Request("POST","workloads/",new Row{{"idempotency_key","request1"},{"requested_at","time"}});
            Check(server.Writes.Count==2 && server.Writes[0]==server.Writes[1] && server.Logins==5,"changed write on retry");
            server.Valid="expired";
            using(var api=Api.Load(files)) Expect<ApiError>(()=>api.Request("POST","workloads/",new Row()));
            foreach(var status in new[]{403,429,500})
            {
                server.Deny=status;
                using(var api=Api.Load(files)) Expect<ApiError>(()=>api.Request("GET","items/"));
            }
            server.Offline=true;
            using(var api=Api.Load(files)) Expect<HttpRequestException>(()=>api.Request("GET","items/"));
            server.Offline=false;
            Check(server.Logins==5,"unexpected password retry");
            server.Deny=401;
            using(var api=Api.Load(files)) Expect<ApiError>(()=>api.Request("GET","items/"));
            Check(server.Logins==6,"more than one reauthentication");
            server.Deny=0;
            server.Valid="expired";
            server.Mismatch=true;
            using(var api=Api.Load(files)) Expect<InvalidDataException>(()=>api.Request("GET","items/"));
            server.Mismatch=false;
            using(var api=Api.Load(files)) Expect<ApiError>(()=>api.Request("GET","items/"));
            Check(server.Logins==7,"repeated authentication after mismatch");
            server.Login(files);
            server.Valid="expired";
            server.Refuse=true;
            using(var api=Api.Load(files)) Expect<InvalidOperationException>(()=>api.Request("GET","items/"));
            using(var api=Api.Load(files)) Expect<ApiError>(()=>api.Request("GET","items/"));
            Check(server.Logins==9,"repeated rejected credentials");
            server.Refuse=false;
            server.Login(files);
            vault.Forget();
            server.Valid="expired";
            using(var api=Api.Load(files)) Expect<InvalidOperationException>(()=>api.Request("GET","items/"));
            Check(server.Logins==10,"missing credential attempted");
            server.Login(files);
            server.RejectLogout=true;
            using(var stale=Api.Load(files))
            {
                Api.SignOut(false,files);
                server.Rotate=true;
                stale.Request("GET","items/");
                server.Valid="expired";
                Expect<ApiError>(()=>stale.Request("GET","items/"));
                Check(!File.Exists(files.FileName) && server.Logins==11,"stale request resurrected session");
            }
            Check(vault.Get(Site,User)==Password,"plain logout forgot credentials");
            Api.SignOut(true,files);
            Check(vault.Get(Site,User)==null,"forget after logout failed");
            server.Login(files);
            server.Offline=true;
            Expect<HttpRequestException>(()=>Api.SignOut(true,files));
            Check(!File.Exists(files.FileName) && vault.Get(Site,User)==null,"offline logout kept local credentials");
        }
        finally { vault.Forget(); }
        Console.WriteLine("PASS: Windows credential lifecycle, DPAPI, cookie rotation, status, opt-in, 401, concurrency, streams, keyed writes, refusal, logout.");
        return 0;
    }
}
