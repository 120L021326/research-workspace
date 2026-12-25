using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal static class Logs
{
    internal static void Events(Api api,string id)
    {
        var w=Extra.Resolve(api,"task",id);
        var basePath=Extra.WorkloadPath(w);
        var emitted=new HashSet<string>();
        PrintEvents(api,basePath,emitted);
        foreach(var run in Extra.Runs(api,w))
            PrintEvents(api,basePath+"runs/"+Convert.ToInt64(run["id"])+"/",emitted);
        if(emitted.Count==0) Console.WriteLine("No events reported.");
    }
    private static void PrintEvents(Api api,string prefix,HashSet<string> emitted)
    {
        string path=prefix+"events/?limit=30",cursor="";
        var cursors=new HashSet<string>();
        do
        {
            var page=api.Request("GET",path+(cursor==""?"":"&cursor="+Uri.EscapeDataString(cursor)));
            foreach(var site in ((object[])page["site_items"]).Select(Api.Object))
                if(emitted.Add("site:"+Api.RequiredText(site,"uid")))
                    Console.WriteLine("{0}  {1}  {2}  {3} {4}",Api.Text(site,"requested_at"),Api.Text(site,"kind"),Api.Text(site,"status"),Api.Text(site,"code"),Api.Text(site,"message"));
            foreach(var ev in ((object[])page["items"]).Select(Api.Object))
                if(emitted.Add("pod:"+Api.RequiredText(ev,"uid")))
                    Console.WriteLine("{0}  {1}  {2}  {3}",Api.Text(ev,"last_seen"),Api.Text(ev,"type"),Api.Text(ev,"reason"),Api.Text(ev,"message"));
            cursor=Api.Text(page,"next_cursor");
            if(cursor!="" && !cursors.Add(cursor)) throw new InvalidDataException("Repeated events cursor.");
        }while(cursor!="");
    }
    internal static void Print(Api api,string family,string[] args)
    {
        var opts=args.ToList(); bool download=opts.Remove("--download");
        if(opts.Count!=1 || (download && family!="task")) throw new ArgumentException("Expected one workload ID.");
        var workload=Extra.Resolve(api,family,opts[0]);
        var runs=Extra.Runs(api,workload).Where(r=>Equals(Api.Get(r,"logs_available"),true))
            .OrderByDescending(r=>Convert.ToInt64(r["id"])).ToList();
        if(runs.Count==0) {Console.Error.WriteLine("No run has logs available for this workload.");return;}
        if(family!="job") runs=runs.Take(1).ToList();
        string prefix=Extra.WorkloadPath(workload)+"runs/";
        if(download)
        {
            string path=Path.GetFullPath("container-"+Convert.ToInt64(workload["id"])+".log");
            string staging=path+"."+Guid.NewGuid().ToString("N")+".partial";
            try
            {
                api.ReadStream(prefix+Convert.ToInt64(runs[0]["id"])+"/logs/download/",false,stream=>{
                    using(var output=new FileStream(staging,FileMode.CreateNew,FileAccess.Write,FileShare.None)) stream.CopyTo(output);
                });
                if(File.Exists(path)) File.Replace(staging,path,null); else File.Move(staging,path);
            }
            finally { if(File.Exists(staging)) File.Delete(staging); }
            Console.WriteLine("Log saved to "+path);return;
        }
        var readers=runs.Select(run=>Task.Run(()=>{
            string route=prefix+Convert.ToInt64(run["id"])+"/logs/";
            string label=runs.Count==1?"":"["+Api.Text(run,"role")+" "+Api.Text(run,"ordinal")+" / "+Api.Text(run,"id")+"] ";
            if(Api.Text(run,"state")=="running") Tail(api,route,label);
            else History(api,route,label);
        })).ToArray();
        Task.WhenAll(readers).GetAwaiter().GetResult();
    }
    private static void History(Api api,string route,string label)
    {
        var seen=new HashSet<string>(); string cursor="";
        var entries=new List<Row>(); string state;
        do
        {
            var page=api.Request("GET",route+"history/?limit=200"+(cursor==""?"":"&cursor="+Uri.EscapeDataString(cursor)));
            state=Api.Text(page,"state");
            entries.AddRange(((object[])page["items"]).Select(Api.Object));
            cursor=Api.Text(page,"next_cursor");
            if(cursor!="" && !seen.Add(cursor)) throw new InvalidDataException("Repeated log cursor.");
        }while(cursor!="");
        if(entries.Count==0) Console.Error.WriteLine(label+"Log history: "+state);
        foreach(var item in entries.OrderBy(r=>Decimal.Parse(Api.RequiredText(r,"timestamp_ns"))))
            Console.WriteLine(label+Api.Text(item,"text"));
    }
    private static void Tail(Api api,string route,string label)
    {
        api.ReadStream(route+"stream/?tail=200",true,stream=>{
            using(var reader=new StreamReader(stream,Encoding.UTF8))
            {
                string line,eventName=""; var data=new List<string>();
                while((line=reader.ReadLine())!=null)
                {
                    if(line=="")
                    {
                        if(eventName=="end") return;
                        if(eventName=="gap") Console.Error.WriteLine(label+"Log stream reported a gap.");
                        if(eventName=="error") throw new IOException(label+"Server reported a log stream error.");
                        if(eventName=="log" && data.Count>0)
                        {
                            var obj=Api.Object(Api.Json.DeserializeObject(String.Join("\n",data)));
                            Console.WriteLine(label+Api.Text(obj,"text"));
                        }
                        data.Clear(); eventName=""; continue;
                    }
                    if(line.StartsWith("event:",StringComparison.Ordinal)) eventName=line.Substring(6).Trim();
                    if(line.StartsWith("data:",StringComparison.Ordinal)) data.Add(line.Substring(5).TrimStart(' '));
                }
                throw new EndOfStreamException("Log stream closed without an end event.");
            }
        });
    }
}
