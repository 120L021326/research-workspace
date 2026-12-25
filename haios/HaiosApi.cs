using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal sealed class ApiError : Exception
{
    internal readonly int Status;
    internal ApiError(int status, string message) : base(message) { Status = status; }
}

internal sealed partial class Api : IDisposable
{
    [ThreadStatic] private static JavaScriptSerializer json;
    internal static JavaScriptSerializer Json
    {
        get { return json ?? (json = new JavaScriptSerializer { MaxJsonLength = 16777216 }); }
    }
    internal static string Home { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".haios"); } }
    internal readonly Uri Origin;
    internal string Username;
    private readonly CookieContainer jar = new CookieContainer();
    private readonly HttpClient http;
    private string csrf;
    private byte[] loaded;

    internal Api(string site, HttpMessageHandler transport = null)
    {
        Uri uri;
        if (!Uri.TryCreate(site, UriKind.Absolute, out uri) || uri.Scheme != "https" ||
            uri.UserInfo.Length != 0 || uri.Query.Length != 0 || uri.Fragment.Length != 0 || uri.AbsolutePath != "/")
            throw new ArgumentException("Enter an HTTPS server origin, for example https://cluster.example.org");
        Origin = uri;
        var handler = transport ?? new HttpClientHandler { AllowAutoRedirect = false, CookieContainer = jar,
            AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate };
        http = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(35) };
        http.DefaultRequestHeaders.Accept.ParseAdd("application/json");
        http.DefaultRequestHeaders.UserAgent.ParseAdd("haios-local/0.1.2-v2");
    }
    internal void Authenticate(string username, string password)
    {
        csrf = RequiredText(SendJson("GET", "auth/csrf/"), "csrf_token");
        var response = SendJson("POST", "auth/login/", new Row {{"username", username}, {"password", password}});
        csrf = RequiredText(response, "csrf_token");
        var user = Object(SendJson("GET", "site/bootstrap/")["user"]);
        Username = RequiredText(user, "username");
        if (!String.Equals(Username, username, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Unexpected authenticated account; session was not saved.");
    }
    internal Row Request(string method, string route, Row body = null)
    {
        // Only retry an explicitly rejected request. A write must already carry its request ID.
        bool safe = method=="GET" || (method=="POST" && route.StartsWith("workloads/",StringComparison.Ordinal) &&
            body!=null && Text(body,"idempotency_key")!="" && Text(body,"requested_at")!="");
        return WithSession(safe, api => api.SendJson(method,route,body));
    }
    private Row SendJson(string method, string route, Row body = null)
    {
        var url = new Uri(Origin, "/api/v2/" + route);
        using (var req = new HttpRequestMessage(new HttpMethod(method), url))
        {
            if (method != "GET")
            {
                req.Headers.Add("Origin", Origin.GetLeftPart(UriPartial.Authority));
                req.Headers.Referrer = Origin;
                req.Headers.Add("X-CSRFToken", csrf);
                req.Content = new StringContent(Json.Serialize(body ?? new Row()), Encoding.UTF8, "application/json");
            }
            using (var res = http.SendAsync(req).GetAwaiter().GetResult())
            {
                var status = (int)res.StatusCode;
                string data = res.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                string type = res.Content.Headers.ContentType == null ? "" : res.Content.Headers.ContentType.MediaType;
                if (!res.IsSuccessStatusCode)
                {
                    var code = "";
                    if (type == "application/json")
                        try { var info = Object(Json.DeserializeObject(data)); code = Text(Object(info["error"]), "code"); }
                        catch (Exception) { }
                    throw new ApiError(status, method + " " + url.AbsolutePath + " returned HTTP " + status +
                        (Regex.IsMatch(code, @"^[a-zA-Z0-9_.-]+$") ? " (" + code + ")" : "") +
                        (status == 401 ? ". Run haios login." : ""));
                }
                if (status == 204) { PersistRenewal(res); return new Row(); }
                if (type != "application/json") throw new InvalidDataException("Expected JSON at " + url.AbsolutePath + "; received " + type);
                var result = Object(Json.DeserializeObject(data));
                if (route=="site/bootstrap/" && loaded!=null &&
                    Text(Object(Get(result,"user")),"username")!=Username)
                    throw new InvalidDataException("Server account does not match this session.");
                PersistRenewal(res);
                return result;
            }
        }
    }
    internal List<Row> Pages(string route, string query = "", int pageSize = 100)
    {
        var rows = new List<Row>();
        long after = 0;
        while (true)
        {
            var page = Request("GET", route + "?after=" + after.ToString(CultureInfo.InvariantCulture) +
                "&limit=" + pageSize.ToString(CultureInfo.InvariantCulture) + (query == "" ? "" : "&" + query));
            var items = page.ContainsKey("items") ? page["items"] as object[] : null;
            if (items == null || !page.ContainsKey("next_after"))
                throw new InvalidDataException("Invalid list response from " + route);
            rows.AddRange(items.Select(Object));
            if (page["next_after"] == null) return rows;
            long next;
            if (items.Length == 0 || !Int64.TryParse(Text(page, "next_after"), out next) || next <= after)
                throw new InvalidDataException("Invalid pagination cursor from " + route);
            after = next;
        }
    }
    internal static Row Object(object value)
    {
        var row = value as Row;
        if (row == null) throw new InvalidDataException("Expected a JSON object.");
        return row;
    }
    internal static object Get(Row row, string key) { object value; return row.TryGetValue(key, out value) ? value : null; }
    internal static string Text(Row row, string key) { return Convert.ToString(Get(row, key), CultureInfo.InvariantCulture); }
    internal static string RequiredText(Row row, string key)
    {
        string text = Text(row, key);
        if (String.IsNullOrWhiteSpace(text)) throw new InvalidDataException("Missing response field: " + key);
        return text;
    }
    private static T Locked<T>(Func<T> operation)
    {
        using (var mutex = new Mutex(false, @"Local\HaiosV2SessionStore"))
        {
            try { mutex.WaitOne(); } catch (AbandonedMutexException) { }
            try { return operation(); } finally { mutex.ReleaseMutex(); }
        }
    }
    public void Dispose() { http.Dispose(); if (replacement != null) replacement.Dispose(); }
}
