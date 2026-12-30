using System;
using System.Net;
using System.Net.Http;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;

// Pure policy tests. No TLS connections, user files, or credentials.
internal static class CampusTlsRegression
{
    private const string CampusUrl="https://192.0.2.15:9090";
    private const string TestPin="0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF";
    private static readonly CampusTls policy=new CampusTls(CampusUrl,TestPin);
    private const string Path = CampusUrl + "/api/v2/auth/csrf/";
    private const SslPolicyErrors ChainError = SslPolicyErrors.RemoteCertificateChainErrors;
    private const X509ChainStatusFlags Untrusted = X509ChainStatusFlags.UntrustedRoot;

    private static void Check(bool ok, string description)
    {
        if (!ok) throw new Exception(description);
    }

    private static bool Accepted(string url = Path, string hash = TestPin, int day = 1,
        SslPolicyErrors errors = ChainError, X509ChainStatusFlags flags = Untrusted)
    {
        var start = new DateTime(2025, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        return policy.Accepts(new Uri(url), hash, start, start.AddYears(1), start.AddDays(day), errors, flags);
    }

    public static int Main()
    {
        var global = ServicePointManager.ServerCertificateValidationCallback;
        using (var handler = new HttpClientHandler())
        using (var req = new HttpRequestMessage(HttpMethod.Get, Path))
        {
            policy.Configure(handler, new Uri(CampusUrl + "/"));
            var callback = handler.ServerCertificateCustomValidationCallback;
            Check(!handler.AllowAutoRedirect && callback != null, "campus handler");
            Check(!callback(req, null, null, SslPolicyErrors.None), "missing leaf");
        }
        foreach (var other in new[] { "https://haios.example.org", "https://192.0.2.15",
            "https://192.0.2.15:9091", "http://192.0.2.15:9090", "https://192.0.2.16:9090",
            "https://user@192.0.2.15:9090", "https://192.0.2.15.example.org:9090" })
        {
            using (var handler = new HttpClientHandler())
            {
                policy.Configure(handler, new Uri(other));
                Check(handler.ServerCertificateCustomValidationCallback == null, "other handler: " + other);
            }
            Check(!Accepted(other), "wrong request authority: " + other);
        }
        Check(global == ServicePointManager.ServerCertificateValidationCallback, "global callback changed");
        Check(Accepted(), "pinned self-signed certificate");
        Check(Accepted(errors:SslPolicyErrors.None, flags:X509ChainStatusFlags.NoError), "trusted pin");
        string otherHash = new string('0', 64);
        Check(!Accepted(hash:otherHash) &&
            !Accepted(hash:otherHash, errors:SslPolicyErrors.None, flags:X509ChainStatusFlags.NoError), "wrong pin");
        Check(!Accepted(day:-1) && !Accepted(day:366), "outside validity");
        Check(!Accepted(errors:ChainError | SslPolicyErrors.RemoteCertificateNameMismatch), "name mismatch");
        Check(!Accepted(errors:ChainError | SslPolicyErrors.RemoteCertificateNotAvailable), "missing certificate");
        Check(!Accepted(errors:SslPolicyErrors.None) && !Accepted(flags:X509ChainStatusFlags.NoError),
            "inconsistent chain flags");
        foreach (X509ChainStatusFlags flag in Enum.GetValues(typeof(X509ChainStatusFlags)))
            if (flag != X509ChainStatusFlags.NoError && flag != Untrusted)
                Check(!Accepted(flags:flag) && !Accepted(flags:Untrusted | flag), "extra chain error: " + flag);
        Console.WriteLine("PASS: campus TLS scope, strict pin, validity, name, chain errors, public default trust.");
        return 0;
    }
}
