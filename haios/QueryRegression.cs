using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Row = System.Collections.Generic.Dictionary<string,object>;

// Offline regression cases for states which may be absent from a live account.
internal class QueryRegression
{
    private const string Job="00000000-0000-4000-8000-000000000003";
    private static Row Item(int id,string kind,string state)
    {
        return new Row {{"id",id},{"uid","00000000-0000-4000-8000-"+id.ToString("D12")},{"kind",kind},{"name","example-"+id},
            {"status",state},{"result",state=="completed"?"succeeded":null},{"node_names",new[]{"node-1"}},
            {"cpu_milli_total",1500},{"memory_bytes_total",1073741824},{"gpu_total",1},{"duration_minutes",30}};
    }
    private static Row Page(Row[] rows,object next=null) {return new Row{{"items",rows},{"next_after",next}};}
    private sealed class Fixture : HttpMessageHandler
    {
        internal bool RepeatCursor;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req,CancellationToken ct)
        {
            if(req.Method!=HttpMethod.Get) throw new InvalidOperationException("Unexpected write in read-only command.");
            string p=req.RequestUri.AbsolutePath.Substring("/api/v2/".Length), q=req.RequestUri.Query;
            object data;
            if(p=="workloads/" && q.Contains("kind=task"))
            {
                if(q.Contains("lifecycle=completed")) data=Page(new[]{Item(4,"task","completed")});
                else if(q.Contains("after=0&") || RepeatCursor) data=Page(new[]{Item(1,"task","queued")},1);
                else data=Page(new[]{Item(2,"task","running")});
            }
            else if(p=="workloads/"+Job+"/") data=Item(3,"distributed","completed");
            else if(p=="workloads/"+Job+"/runs/")
                data=Page(new[]{new Row{{"id",11},{"state","succeeded"},{"logs_available",true},{"role","worker"},{"ordinal",0}},
                    new Row{{"id",12},{"state","succeeded"},{"logs_available",true},{"role","worker"},{"ordinal",1}}});
            else if(p.EndsWith("/logs/history/"))
                data=new Row{{"items",new[]{new Row{{"text",p.Contains("/11/")?"worker-A":"worker-B"},{"timestamp_ns","123"}}}},{"next_cursor",null},{"state","ready"}};
            else throw new InvalidOperationException("Unexpected fixture path "+p);
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK){Content=new StringContent(Api.Json.Serialize(data),Encoding.UTF8,"application/json")});
        }
    }
    private static void Check(bool condition,string message)
    {if(!condition) throw new Exception(message);}
    private static string Capture(Action action)
    {
        var original=Console.Out;
        using(var output=new StringWriter()) {
            Console.SetOut(output);
            try {action(); return output.ToString();} finally {Console.SetOut(original);}
        }
    }
    private sealed class LoginFixture : HttpMessageHandler
    {
        internal int Step;
        internal bool Mismatch;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req,CancellationToken ct)
        {
            string route = new[]{"GET auth/csrf/","POST auth/login/","GET site/bootstrap/"}[Step++];
            Check(req.Method.Method+" "+req.RequestUri.AbsolutePath.Substring("/api/v2/".Length)==route, "Unexpected auth path");
            var user = new Row {{"username",Mismatch && Step==3 ? "different" : "fixture"}};
            Row data;
            if (Step==1) data=new Row {{"csrf_token","before"}};
            else if (Step==2) {
                Check(req.Headers.GetValues("X-CSRFToken").Single()=="before","Login CSRF missing");
                data=new Row {{"user",user},{"csrf_token","after"}};
            } else data=new Row {{"user",user},{"settings",new Row()},{"enabled_modules",new string[0]}};
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK){Content=new StringContent(Api.Json.Serialize(data),Encoding.UTF8,"application/json")});
        }
    }
    private static void CheckLogin()
    {
        foreach (bool mismatch in new[]{false,true}) {
            var auth=new LoginFixture{Mismatch=mismatch};
            using (var api=new Api("https://fixture.invalid",auth)) {
                try {
                    api.Authenticate("fixture","fixture");
                    Check(!mismatch && api.Username=="fixture","Wrong account accepted");
                } catch (InvalidDataException) {
                    if (!mismatch) throw;
                }
                Check(auth.Step==3,"Session identity was not checked");
            }
        }
    }
    public static int Main()
    {
        CheckLogin(); var f=new Fixture();
        using(var api=new Api("https://fixture.invalid",f))
        {
            foreach(var entry in new[]{new[]{"","2"},new[]{"--pending","1"},new[]{"--done","4"},new[]{"--all","4,2,1"}})
            {
                var flags=entry[0]==""?new[]{"--json"}:new[]{"--json",entry[0]};
                string json=Capture(()=>Lists.Tasks(api,flags));
                var rows=((object[])Api.Json.DeserializeObject(json)).Select(Api.Object).ToArray();
                Check(String.Join(",",rows.Select(r=>Api.Text(r,"container_id")))==entry[1],"Filter or pagination mismatch");
                Check(rows.All(r=>Api.Text(r,"lab_name")==Api.Text(r,"name") && Api.Text(r,"cpu")=="1.5"),"Compatibility fields");
            }
            string logs=Capture(()=>Logs.Print(api,"job",new[]{Job}));
            Check(logs.Contains("worker-A") && logs.Contains("worker-B"),"Missing distributed worker log.");
            f.RepeatCursor=true;
            try {api.Pages("workloads/","kind=task&lifecycle=active");throw new Exception("Stalled cursor accepted.");}
            catch(InvalidDataException){}
        }
        Console.WriteLine("PASS: login bootstrap, account mismatch, four list filters, cursor pagination, compatibility fields, stalled cursor and distributed worker logs.");
        return 0;
    }
}
