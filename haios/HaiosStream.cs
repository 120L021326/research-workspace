using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Text;

internal sealed partial class Api
{
    internal void ReadStream(string route, bool events, Action<Stream> read)
    {
        WithSession(true, api => { api.OpenStream(route,events,read); return true; });
    }
    private void OpenStream(string route, bool events, Action<Stream> read)
    {
        var url = new Uri(Origin, "/api/v2/" + route);
        using (var request = new HttpRequestMessage(HttpMethod.Get, url))
        {
            request.Headers.Accept.Clear();
            request.Headers.Accept.ParseAdd(events ? "text/event-stream" : "*/*");
            using (var response = http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead).GetAwaiter().GetResult())
            {
                if (!response.IsSuccessStatusCode)
                    throw new ApiError((int)response.StatusCode, "GET " + url.AbsolutePath + " returned HTTP " + (int)response.StatusCode);
                string type = response.Content.Headers.ContentType == null ? "" : response.Content.Headers.ContentType.MediaType;
                if ((events && type != "text/event-stream") || (!events && (type == "text/html" || type == "application/json")))
                    throw new InvalidDataException("Unexpected log response: " + type);
                PersistRenewal(response);
                using (var stream=response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()) read(stream);
            }
        }
    }
}
