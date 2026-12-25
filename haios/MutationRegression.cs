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
using Row=System.Collections.Generic.Dictionary<string,object>;

internal class MutationRegression
{
    const string Uid="00000000-0000-4000-8000-000000000048";
    const string Op="00000000-0000-4000-8000-000000000049";
    sealed class Fixture : HttpMessageHandler
    {
        internal string Kind="experiment", Name="smoke", State="running", LastPath="";
        internal bool Snap=true, Restore=false, LoseReply=false, StopAllowed=true, DifferentUid=false;
        internal int Writes, ActualOperations;
        internal Row Body;
        readonly HashSet<string> requests=new HashSet<string>();
        Row Detail()
        {
            return new Row{{"uid",Uid},{"id",48},{"kind",Kind},{"name",Name},{"status",State},{"result",State=="completed"?"failed":null},{"result_reason",State=="completed"?"SMTAlignmentError":null},{"desired_state","running"},
                {"capabilities",new Row{{"stop",StopAllowed}}},
                {"snapshot",Snap?new Row{{"enabled",true},{"lifecycle_revision",3},{"can_checkpoint",!Restore},{"can_restore",Restore}}:null}};
        }
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage r,CancellationToken ct)
        {
            string path=r.RequestUri.AbsolutePath.Substring(8);
            object data;
            var image=new Row{{"id",2},{"status","ready"},{"repository","demo"},{"tag","v1"},{"reference","demo:v1"}};
            if(r.Method==HttpMethod.Post)
            {
                LastPath=path;Writes++;
                Body=Api.Object(Api.Json.DeserializeObject(await r.Content.ReadAsStringAsync()));
                if(requests.Add(Api.Text(Body,"idempotency_key"))) ActualOperations++;
                if(LoseReply){LoseReply=false;throw new HttpRequestException("simulated timeout after commit");}
                data=new Row{{"workload_uid",DifferentUid?Op:Uid},{"operation_uid",Op},{"replayed",false}};
            }
            else if(path=="resources/clusters/") data=Page(new Row{{"id",1},{"name","fixture"}});
            else if(path=="resources/gpu-configurations/") data=Page(new Row{{"id",3},{"name","NVIDIA L40"},{"enabled",true},{"count_min",1},{"count_max",8},{"count_step",1},{"tags",new[]{"whole"}}});
            else if(path=="workloads/snapshot-capabilities/") data=new Row{{"enabled",Snap},{"cluster_ids",Snap?new[]{1}:new int[0]}};
            else if(path=="images/") data=Page(image);
            else if(path=="images/2/") data=image;
            else if(path=="workloads/") data=Page(Detail());
            else if(path=="workloads/"+Uid+"/") data=Detail();
            else throw new InvalidOperationException("Unexpected fixture route "+path);
            return new HttpResponseMessage(HttpStatusCode.OK){Content=new StringContent(Api.Json.Serialize(data),Encoding.UTF8,"application/json")};
        }
        static Row Page(Row row){return new Row{{"items",new[]{row}},{"next_after",null}};}
    }
    static void Assert(bool condition,string message){if(!condition)throw new Exception(message);}
    static void Reject(Action action)
    {
        try{action();}catch(ArgumentException){return;}catch(InvalidOperationException){return;}catch(NotSupportedException){return;}catch(InvalidDataException){return;}
        throw new Exception("Invalid request accepted");
    }
    static Row Def(Row intent){return Api.Object(intent["definition"]);}
    public static void Main(string[] args)
    {
        CultureInfo.CurrentCulture=CultureInfo.InvariantCulture;
        var h=new Fixture();
        string dir=args.Single();
        using(var api=new Api("https://fixture.invalid",h))
        {
            api.Username="fixture";
            var gpu=new[]{"--name","smoke","--image","demo:v1","--gpu-type","L40","--command","echo ok","--cpu","0.25","--hour","0.1","--use-ib"};
            var d=Def(CreateOptions.Parse("task",gpu).Intent(api));
            var res=Api.Object(d["resources"]);
            Assert(Convert.ToInt32(res["gpu_configuration_id"])==3 && Convert.ToInt32(res["cpu_milli"])==250 && Convert.ToInt64(res["memory_bytes"])==32L*1073741824 && Convert.ToInt32(d["duration_minutes"])==6 && Equals(Api.Object(d["network"])["ib"],true) && !Api.Object(d["network"]).ContainsKey("external_ssh"),"task resources / SSH default");
            string[] job={"--name","smoke","--image-id","2","--gpu-per-worker","0","--workers","2","--command","echo A;;echo B","--launch-mode","distributed"};
            var dist=Api.Object(Def(CreateOptions.Parse("job",job).Intent(api))["distributed"]);
            Assert(((string[])dist["worker_commands"]).SequenceEqual(new[]{"echo A","echo B"}) && Equals(dist["mpi"],false),"distributed");
            job[job.Length-1]="centralized";dist=Api.Object(Def(CreateOptions.Parse("job",job).Intent(api))["distributed"]);
            Assert(Equals(dist["mpi"],true) && ((string[])dist["worker_commands"]).Length==0,"centralized");
            var create=new[]{"--name","smoke","--image-id","2","--gpu","0","--outer-ssh"};
            d=Def(CreateOptions.Parse("exp",create).Intent(api));Assert(Equals(Api.Object(d["network"])["external_ssh"],true),"external SSH");
            d=Def(CreateOptions.Parse("exp",create.Concat(new[]{"--snapshot"}).ToArray()).Intent(api));
            Assert(Equals(Api.Object(d["snapshot"])["enabled"],true) && Api.Text(Api.Object(d["execution"]),"working_directory")=="/" && Convert.ToInt64(d["shared_memory_bytes"])==0,"snapshot");
            Reject(()=>CreateOptions.Parse("exp",create.Concat(new[]{"--password","example"}).ToArray()));
            h.LoseReply=true;
            try{Mutations.Run(api,"exp","create",create,dir);throw new Exception("Missing network error");}catch(HttpRequestException){}
            Mutations.Run(api,"exp","create",create,dir);
            Assert(h.Writes==2 && h.ActualOperations==1 && Directory.GetFiles(dir).Length==0,"lost reply / idempotency");
            Mutations.Run(api,"exp","stop",new[]{"48"},dir);
            Assert(h.LastPath.EndsWith("/checkpoint/") && Convert.ToInt32(h.Body["expected_revision"])==3,"checkpoint");
            h.Restore=true;Mutations.Run(api,"exp","start",new[]{Uid},dir);Assert(h.LastPath.EndsWith("/restore/"),"restore");
            int prior=h.Writes;h.Snap=false;
            Reject(()=>Mutations.Run(api,"exp","stop",new[]{Uid},dir));
            Reject(()=>Mutations.Run(api,"exp","restart",new[]{Uid},dir));
            Reject(()=>CreateOptions.Parse("exp",create.Concat(new[]{"--snapshot"}).ToArray()).Intent(api));
            h.StopAllowed=false;Reject(()=>Mutations.Run(api,"exp","delete",new[]{Uid},dir));h.StopAllowed=true;
            h.Kind="task";h.State="completed";Reject(()=>Mutations.Run(api,"task","delete",new[]{Uid,"--record"},dir));
            Assert(h.Writes==prior,"forbidden or unsupported command performed a write");
            foreach(var family in new[]{"task","job","exp"})
            {
                h.Kind=Extra.Kind(family);h.State="running";Mutations.Run(api,family,"delete",new[]{Uid},dir);
                Assert(h.LastPath=="workloads/"+Uid+"/stop/","release path "+family);
            }
            h.Kind="experiment";h.State="completed";
            Reject(()=>Mutations.Run(api,"exp","create",create,dir));
            Assert(Directory.GetFiles(dir).Length==0,"definitive create failure left pending receipt");
            h.State="running";h.DifferentUid=true;Reject(()=>Mutations.Run(api,"exp","delete",new[]{Uid},dir));
        }
        Console.WriteLine("PASS create payloads, state guards, checkpoint/restore revisions, releases, lost-reply replay and receipt validation.");
    }
}
