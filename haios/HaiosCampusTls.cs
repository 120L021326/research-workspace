using System;
using System.Net.Http;
using System.Net.Security;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;

// Only the campus HttpClientHandler gets a callback. Never change process-wide trust.
internal sealed class CampusTls
{

    internal readonly string Origin, Pin;
    internal CampusTls(string origin,string pin)
    {
        Origin=SiteProfiles.NormalizeOrigin(origin);
        Pin=NormalizePin(pin);
    }
    internal static string NormalizePin(string pin)
    {
        string hex=(pin ?? "").Replace(":","").Replace("-","").Replace(" ","").ToUpperInvariant();
        if (hex.Length!=64 || !System.Text.RegularExpressions.Regex.IsMatch(hex,@"\A[0-9A-F]{64}\z"))
            throw new ArgumentException("Expected a SHA-256 fingerprint (64 hex digits). Do not pass the Read-Host prompt text.");
        return hex;
    }

    private bool IsCampus(Uri uri)
    {
        return uri != null && uri.IsAbsoluteUri && uri.UserInfo.Length == 0 &&
            uri.GetLeftPart(UriPartial.Authority) == Origin;
    }

    internal void Configure(HttpClientHandler handler, Uri origin)
    {
        handler.AllowAutoRedirect = false;
        if (IsCampus(origin)) handler.ServerCertificateCustomValidationCallback = Validate;
    }

    private bool Validate(HttpRequestMessage request, X509Certificate2 leaf, X509Chain chain,
        SslPolicyErrors errors)
    {
        if (request == null || leaf == null || chain == null || chain.ChainElements.Count == 0)
            return false;
        X509ChainStatusFlags flags = X509ChainStatusFlags.NoError;
        foreach (var status in chain.ChainStatus) flags |= status.Status;
        if (flags==X509ChainStatusFlags.UntrustedRoot && chain.ChainElements.Count!=1) return false;
        string digest;
        using (var sha = SHA256.Create())
            digest = BitConverter.ToString(sha.ComputeHash(leaf.RawData)).Replace("-", "");
        return Accepts(request.RequestUri, digest, leaf.NotBefore.ToUniversalTime(),
            leaf.NotAfter.ToUniversalTime(), DateTime.UtcNow, errors, flags);
    }

    // Require the exact leaf even if Windows starts trusting the issuer.
    internal bool Accepts(Uri uri, string digest, DateTime fromUtc, DateTime untilUtc,
        DateTime nowUtc, SslPolicyErrors errors, X509ChainStatusFlags flags)
    {
        if (!IsCampus(uri) || digest != Pin || nowUtc < fromUtc || nowUtc > untilUtc)
            return false;
        return (errors == SslPolicyErrors.None && flags == X509ChainStatusFlags.NoError) ||
            (errors == SslPolicyErrors.RemoteCertificateChainErrors && flags == X509ChainStatusFlags.UntrustedRoot);
    }
}
