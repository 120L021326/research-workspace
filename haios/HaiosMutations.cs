using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal static class Mutations
{
    internal static bool Handles(string family,string cmd)
    {
        return (family=="task" || family=="job" || family=="exp") &&
            (cmd=="create" || cmd=="delete" || family=="exp" && (cmd=="start" || cmd=="stop" || cmd=="restart"));
    }
    internal static void Run(Api api,string family,string cmd,string[] args,string journalDir=null)
    {
        if(cmd=="create")
        {
            var intent=CreateOptions.Parse(family,args).Intent(api);
            var body=new Row{{"intent",intent}};
            Submit(api,"workloads/",body,null,Api.Text(intent,"name"),Extra.Kind(family),journalDir);
            return;
        }
        bool record=args.Contains("--record");
        var ids=args.Where(a=>a!="--record").ToArray();
        if(ids.Length!=1 || args.Length!=(record?2:1) || (record && (cmd!="delete" || family=="exp")))
            throw new ArgumentException("See haios "+family+" "+cmd+" --help.");
        if(cmd=="restart")
            throw new NotSupportedException("API v2 does not expose an in-place container restart. No request was sent.");
        var selected=Extra.Resolve(api,family,ids[0]);
        string path=Extra.WorkloadPath(selected);
        var current=api.Request("GET",path);
        foreach(string key in new[]{"uid","id","name","kind"})
            if(Api.RequiredText(current,key)!=Api.RequiredText(selected,key)) throw new InvalidDataException("Workload identity changed. No request sent.");
        string state=Api.RequiredText(current,"status");
        if(record)
        {
            if(state!="completed") throw new InvalidOperationException("--record only applies to completed history. No request sent.");
            throw new NotSupportedException("API v2 only exposes GET on an individual history record. Retention is server-managed; the record was kept.");
        }
        string op;
        var payload=new Row();
        if(cmd=="delete")
        {
            if(state=="completed") {Console.WriteLine("Already released: id="+Api.Text(current,"id")+" uid="+Api.Text(current,"uid")+" status=completed.");return;}
            if(Api.Text(current,"desired_state")=="stopped")
            {Console.WriteLine("Release already requested: uid="+Api.Text(current,"uid")+" status="+state);return;}
            if(!Equals(Api.Get(Api.Object(current["capabilities"]),"stop"),true))
                throw new InvalidOperationException("The server does not allow release in this workload's current state.");
            op="stop";
        }
        else
        {
            op=cmd=="stop"?"checkpoint":"restore";
            var snap=Api.Get(current,"snapshot") as Row;
            if(snap==null || !Equals(Api.Get(snap,"enabled"),true))
                throw new InvalidOperationException("This experiment has no managed snapshot. "+cmd+" requires a snapshot-enabled experiment and cluster. No request sent.");
            if(!Equals(Api.Get(snap,cmd=="stop"?"can_checkpoint":"can_restore"),true))
                throw new InvalidOperationException("Server currently disallows "+op+" (phase="+Api.Text(snap,"phase")+"). No request sent.");
            long revision=Convert.ToInt64(snap["lifecycle_revision"]);
            if(revision<1) throw new InvalidDataException("Invalid snapshot lifecycle revision.");
            payload["expected_revision"]=revision;
        }
        Submit(api,path+op+"/",payload,Api.RequiredText(current,"uid"),Api.RequiredText(current,"name"),Extra.Kind(family),journalDir);
    }
    private static string GuidField(Row row,string key)
    {
        Guid id;
        if(!Guid.TryParseExact(Api.RequiredText(row,key),"D",out id) || id==Guid.Empty)
            throw new InvalidDataException("Invalid "+key+" in server acknowledgement.");
        return id.ToString("D");
    }
    private static void Submit(Api api,string path,Row body,string expectedUid,string name,string kind,string journalDir)
    {
        string fingerprint;
        using(var sha=SHA256.Create())
        {
            byte[] bytes=Encoding.UTF8.GetBytes(Api.Json.Serialize(new object[]{api.Origin.AbsoluteUri,api.Username,path,body}));
            fingerprint=BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","");
        }
        var dir=journalDir ?? Path.Combine(Api.Home,"pending-v2");
        Directory.CreateDirectory(dir);
        string file=Path.Combine(dir,fingerprint+".json");
        using(var guard=new Mutex(false,@"Local\HaiosWrite-"+fingerprint))
        {
            bool acquired;
            try{acquired=guard.WaitOne(0);}catch(AbandonedMutexException){acquired=true;}
            if(!acquired) throw new InvalidOperationException("An identical request is in progress. Check the list before retrying.");
            try
            {
                Row token;
                if(File.Exists(file))
                {
                    token=Api.Object(Api.Json.DeserializeObject(File.ReadAllText(file)));
                    Console.Error.WriteLine("Reusing the pending request ID for this exact operation.");
                }
                else
                {
                    token=new Row{{"idempotency_key",Guid.NewGuid().ToString("D")},
                        {"requested_at",DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'",CultureInfo.InvariantCulture)}};
                    string tmp=file+"."+Guid.NewGuid().ToString("N")+".tmp";
                    try {File.WriteAllText(tmp,Api.Json.Serialize(token),new UTF8Encoding(false));File.Move(tmp,file);}
                    finally {if(File.Exists(tmp))File.Delete(tmp);}
                }
                var key=GuidField(token,"idempotency_key");
                body["idempotency_key"]=key;
                body["requested_at"]=Api.RequiredText(token,"requested_at");
                Console.Error.WriteLine("Request ID: "+key);
                Row ack;
                try {ack=api.Request("POST",path,body);}
                catch(ApiError ex)
                {
                    if(new[]{400,401,403,404,405,422}.Contains(ex.Status)) File.Delete(file);
                    throw;
                }
                var uid=GuidField(ack,"workload_uid");
                var operation=GuidField(ack,"operation_uid");
                if(expectedUid!=null && !String.Equals(expectedUid,uid,StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Workload UID mismatch in server acknowledgement. Inspect the list before retrying.");
                // Print the server receipt even if the subsequent read is unavailable.
                Console.WriteLine("Accepted "+kind+" name="+name+" uid="+uid+" operation="+operation);
                var detail=api.Request("GET","workloads/"+uid+"/");
                if(Api.Text(detail,"name")!=name || Api.Text(detail,"kind")!=kind || !String.Equals(Api.Text(detail,"uid"),uid,StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Read-back identity mismatch; inspect the list before retrying.");
                Console.WriteLine("id="+Api.RequiredText(detail,"id")+" uid="+uid+" status="+Api.RequiredText(detail,"status")+
                    " desired_state="+Api.Text(detail,"desired_state"));
                File.Delete(file);
                if(expectedUid==null && Api.Text(detail,"status")=="completed" && Api.Text(detail,"result")!="succeeded")
                    throw new InvalidOperationException("Created workload "+uid+" already ended: result="+Api.Text(detail,"result")+
                        " reason="+Api.Text(detail,"result_reason")+". Inspect this workload before submitting another.");
            }
            finally {guard.ReleaseMutex();}
        }
    }
}
