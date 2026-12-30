using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using Row = System.Collections.Generic.Dictionary<string,object>;

// The command line cannot override these paths or supply a credential name.
// Tests inject an isolated directory, a unique test entry and a simulated server.
internal sealed class SessionStore
{
    internal readonly string FileName;
    internal readonly LoginVault Vault;
    internal readonly Func<string,Api> Create;
    private readonly string expectedOrigin;
    internal readonly string Profile;
    private readonly string excludedOrigin;
    internal string Command { get { return "haios --site "+Profile; } }
    internal SessionStore(string folder, LoginVault vault, Func<string,Api> create,
        string profile="public",string origin=null,string excluded=null)
    {
        FileName=Path.Combine(folder,"v2-session.dpapi");
        Vault=vault;
        Create=create;
        expectedOrigin=origin;
        excludedOrigin=excluded;
        Profile=profile;
    }
    internal void CheckSite(string origin)
    {
        if ((expectedOrigin!=null && origin!=expectedOrigin) || origin==excludedOrigin ||
            (Profile=="campus" && expectedOrigin==null))
            throw new InvalidDataException("Session belongs to another site. Check haios site list and sign in separately.");
    }
    internal T Locked<T>(Func<T> operation)
    {
        return Api.Locked(operation,Profile=="campus" ? "-campus" : "");
    }
}

internal sealed partial class Api
{
    private SessionStore store;
    private bool remember;
    private string cookieSnapshot;
    private DateTime? savedExpiry;
    private void Snapshot(object cookies)
    {
        cookieSnapshot=Json.Serialize(cookies);
        savedExpiry=((object[])cookies).Select(Object).Where(c=>Text(c,"name").IndexOf("csrf",StringComparison.OrdinalIgnoreCase)<0 &&
            Text(c,"expires")!="").Select(c=>(DateTime?)DateTime.Parse(Text(c,"expires"),CultureInfo.InvariantCulture,
                DateTimeStyles.RoundtripKind).ToUniversalTime()).Min();
    }
    private volatile Api replacement;
    private bool recoveryAttempted;
    private string Site { get { return Origin.GetLeftPart(UriPartial.Authority); } }
    private Cookie[] Cookies()
    {
        return jar.GetCookies(new Uri(Origin,"/api/v2/site/bootstrap/")).Cast<Cookie>()
            .Where(c=>!c.Expired).OrderBy(c=>c.Name,StringComparer.Ordinal).ThenBy(c=>c.Path,StringComparer.Ordinal).ToArray();
    }
    private Row[] ExportCookies()
    {
        return Cookies().Select(c=>new Row {{"name",c.Name},{"value",c.Value},{"path",c.Path},
            {"expires",c.Expires==DateTime.MinValue ? "" : c.Expires.ToUniversalTime().ToString("o")}}).ToArray();
    }
    private static Row Decrypt(byte[] bytes)
    {
        byte[] plain=ProtectedData.Unprotect(bytes,null,DataProtectionScope.CurrentUser);
        try { return Object(Json.DeserializeObject(Encoding.UTF8.GetString(plain))); }
        finally { Array.Clear(plain,0,plain.Length); }
    }
    // Caller holds the per-user session mutex. Keep the v2.3 file format, with an opt-in flag.
    private void Commit(Row state)
    {
        byte[] plain=Encoding.UTF8.GetBytes(Json.Serialize(state));
        byte[] encrypted;
        try { encrypted=ProtectedData.Protect(plain,null,DataProtectionScope.CurrentUser); }
        finally { Array.Clear(plain,0,plain.Length); }
        string path=store.FileName;
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        string temp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try
        {
            File.WriteAllBytes(temp,encrypted);
            if (File.Exists(path)) File.Replace(temp,path,null);
            else File.Move(temp,path);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
        loaded=encrypted;
        Snapshot(state["cookies"]);
    }
    private Row State(Row[] cookies)
    {
        return new Row {{"profile",store.Profile},{"server",Site},{"username",Username},{"csrf",csrf},{"cookies",cookies},{"remember",remember}};
    }
    internal void SaveLogin(bool enable, string password, SessionStore destination)
    {
        destination.CheckSite(Site);
        var cookies=ExportCookies();
        if (cookies.Length==0 || String.IsNullOrEmpty(Username) || String.IsNullOrEmpty(csrf))
            throw new InvalidDataException("No verified HAIOS session to save.");
        store=destination;
        remember=enable;
        store.Locked(()=>{
            if (enable) store.Vault.Put(Site,Username,password);
            try { Commit(State(cookies)); }
            catch { if (enable) store.Vault.Forget(); throw; }
            return true;
        });
    }
    private static string ProfileOrigin(SessionStore files,Row state)
    {
        if (state.ContainsKey("profile") && RequiredText(state,"profile")!=files.Profile)
            throw new InvalidDataException("Session belongs to another profile.");
        return SiteProfiles.NormalizeOrigin(RequiredText(state,"server"));
    }
    // Only compare origins while configuring an existing profile. Never construct a client
    // with the old session's cookies before the profile has been bound to that origin.
    internal static string SavedOrigin(SessionStore files)
    {
        return files.Locked(()=>File.Exists(files.FileName) ?
            ProfileOrigin(files,Decrypt(File.ReadAllBytes(files.FileName))) : null);
    }
    internal static Api Load(SessionStore files)
    {
        byte[] bytes=files.Locked(()=>File.Exists(files.FileName) ? File.ReadAllBytes(files.FileName) : null);
        if (bytes==null) throw new InvalidOperationException("No session saved. Run "+files.Command+" login.");
        var state=Decrypt(bytes);
        string server=ProfileOrigin(files,state);
        files.CheckSite(server);
        var api=files.Create(server);
        try
        {
            files.CheckSite(api.Site);
            api.store=files;
            api.loaded=bytes;
            api.Username=RequiredText(state,"username");
            api.csrf=RequiredText(state,"csrf");
            api.remember=Equals(Get(state,"remember"),true);
            foreach (Row item in ((object[])state["cookies"]).Select(Object))
            {
                var cookie=new Cookie(RequiredText(item,"name"),RequiredText(item,"value"),RequiredText(item,"path"));
                cookie.Secure=true;
                if (Text(item,"expires")!="")
                    cookie.Expires=DateTime.Parse(Text(item,"expires"),CultureInfo.InvariantCulture,DateTimeStyles.RoundtripKind);
                if (!cookie.Expired) api.jar.Add(api.Origin,cookie);
            }
            api.Snapshot(state["cookies"]);
            return api;
        }
        catch { api.Dispose(); throw; }
    }
    private bool Current()
    {
        return File.Exists(store.FileName) && File.ReadAllBytes(store.FileName).SequenceEqual(loaded);
    }
    private void PersistRenewal(HttpResponseMessage response)
    {
        if (loaded==null || !response.Headers.Contains("Set-Cookie")) return;
        // Do not repeat successful writes or lose their receipts on a local storage error.
        try
        {
            store.Locked(()=>{
                var cookies=ExportCookies();
                if (cookies.Length!=0 && Json.Serialize(cookies)!=cookieSnapshot && Current())
                    Commit(State(cookies));
                return true;
            });
        }
        catch (Exception) { Console.Error.WriteLine("Warning: could not persist the renewed session. Check "+store.Command+" auth status."); }
    }
    private T WithSession<T>(bool replayable, Func<Api,T> send)
    {
        Api used=replacement ?? this;
        try { return send(used); }
        catch (ApiError e)
        {
            if (!replayable || e.Status!=401 || loaded==null || used!=this) throw;
            var next=store.Locked(()=>{
                if (replacement!=null) return replacement;
                if (recoveryAttempted) return null;
                recoveryAttempted=true;
                if (!Current())
                {
                    // A concurrent logout, account switch, or session renewal wins over this request.
                    if (!File.Exists(store.FileName)) return null;
                    var newer=Load(store);
                    if (newer.Site==Site && newer.Username==Username) return replacement=newer;
                    newer.Dispose();
                    return null;
                }
                if (!remember) return null;
                return replacement=Reauthenticate();
            });
            if (next==null) throw;
            return send(next);
        }
    }
    private Api Reauthenticate()
    {
        // Called under the session mutex. Do not let auth endpoints call this recursively.
        string password=store.Vault.Get(Site,Username);
        if (String.IsNullOrEmpty(password))
        {
            DisableRemember();
            throw new InvalidOperationException("No matching Windows credential. Run "+store.Command+" login --remember.");
        }
        var fresh=store.Create(Site);
        try
        {
            fresh.Authenticate(Username,password);
            if (fresh.Username!=Username || fresh.Site!=Site)
                throw new InvalidDataException("Unexpected account after sign-in.");
            var cookies=fresh.ExportCookies();
            if (cookies.Length==0) throw new InvalidDataException("Sign-in returned no session.");
            fresh.store=store;
            fresh.remember=true;
            fresh.Commit(fresh.State(cookies));
            return fresh;
        }
        catch (ApiError e)
        {
            fresh.Dispose();
            if (e.Status>=400 && e.Status<500)
            {
                DisableRemember();
                throw new InvalidOperationException("Automatic sign-in refused (HTTP "+e.Status+"). Disabled until "+store.Command+" login --remember.");
            }
            throw;
        }
        catch (InvalidDataException)
        {
            fresh.Dispose();
            DisableRemember();
            throw new InvalidDataException("Automatic login could not verify the session. Run "+store.Command+" login --remember.");
        }
        catch { fresh.Dispose(); throw; }
        finally { password=null; }
    }
    private void DisableRemember()
    {
        var state=Decrypt(loaded);
        remember=false;
        state["remember"]=false;
        Commit(state);
    }
    internal static int Status(bool local, SessionStore files)
    {
        if (!File.Exists(files.FileName)) { Console.WriteLine("Signed out. Auto-login: off. To sign in: "+files.Command+" login"); return 1; }
        using (var api=Load(files))
        {
            Console.WriteLine("Server: "+api.Site+"\nAccount: "+api.Username);
            Console.WriteLine("Auto-login: "+(api.remember ? "enabled (on 401)" : "off"));
            int result=0;
            if (local) Console.WriteLine("Session: saved, not checked online.");
            else
            {
                try
                {
                    api.SendJson("GET","site/bootstrap/");
                    Console.WriteLine("Session: verified.");
                }
                catch (ApiError e)
                {
                    if (e.Status!=401) throw;
                    Console.WriteLine("Session: rejected (HTTP 401). No automatic sign-in attempted.");
                    result=1;
                }
            }
            Console.WriteLine("Earliest non-CSRF cookie expiry (hint): "+
                (api.savedExpiry.HasValue ? api.savedExpiry.Value.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss zzz",CultureInfo.InvariantCulture)
                    +(api.savedExpiry.Value<=DateTime.UtcNow ? " (expired)" : "") : "unknown"));
            return result;
        }
    }
    internal static void SignOut(bool forget, SessionStore files)
    {
        using (var api=files.Locked(()=>{
            Api current=null;
            try
            {
                if (File.Exists(files.FileName)) current=Load(files);
            }
            catch (Exception) { Console.Error.WriteLine("Session unreadable. Server logout could not be verified."); }
            try { if (File.Exists(files.FileName)) File.Delete(files.FileName); }
            finally { if (forget) files.Vault.Forget(); }
            return current;
        }))
        {
            Console.WriteLine("Locally signed out. Auto-login: off."+(forget ? " HAIOS credential removed." : ""));
            if (api==null) return;
            api.loaded=null;
            try { api.SendJson("POST","auth/logout/"); }
            catch (ApiError e) { if (e.Status!=401) throw; }
            catch (InvalidOperationException e)
            {
                throw new InvalidOperationException("Local session cleared. Server logout was blocked. "+e.Message,e);
            }
        }
    }
}
