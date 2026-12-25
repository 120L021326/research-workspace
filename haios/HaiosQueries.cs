using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal static class Extra
{
    internal static void Dispatch(Api api, string family, string cmd, string[] args)
    {
        if (family=="image" && cmd=="list") { Images(api,args); return; }
        if (family=="node" && cmd=="usage" && args.Length<=1) { Usage(api,args.FirstOrDefault()); return; }
        if ((family=="exp" || family=="job") && cmd=="list") { Workloads(api,family,args); return; }
        if (new[]{"task","job","exp"}.Contains(family) && cmd=="log") { Logs.Print(api,family,args); return; }
        if (family=="task" && cmd=="events" && args.Length==1) { Logs.Events(api,args[0]); return; }
        throw new ArgumentException("Invalid arguments. See haios " + family + " " + cmd + " --help.");
    }
    internal static string Kind(string family) { return family=="exp" ? "experiment" : family=="job" ? "distributed" : "task"; }
    internal static string Owner(Row w) {return Api.Text(w,"owner_username")!="" ? Api.Text(w,"owner_username") : Api.Text(w,"owner_group_name");}
    internal static string WorkloadPath(Row w)
    {
        Guid uid;
        if (!Guid.TryParseExact(Api.RequiredText(w,"uid"),"D",out uid)) throw new InvalidDataException("Invalid workload UID.");
        return "workloads/"+uid.ToString("D")+"/";
    }
    internal static List<Row> Runs(Api api, Row w)
    {
        var snapshot=Api.Get(w,"snapshot") as Row;
        var query=snapshot == null ? "" : "execution_generation="+Api.RequiredText(snapshot,"execution_generation");
        return api.Pages(WorkloadPath(w)+"runs/",query,20);
    }
    internal static Row Resolve(Api api, string family, string id)
    {
        Guid uid; string kind=Kind(family);
        if (Guid.TryParseExact(id,"D",out uid))
        {
            var item=api.Request("GET","workloads/"+uid.ToString("D")+"/");
            if(Api.Text(item,"kind")==kind && String.Equals(Api.Text(item,"uid"),id,StringComparison.OrdinalIgnoreCase)) return item;
        }
        else
        {
            long number;
            if(!Int64.TryParse(id, NumberStyles.None,CultureInfo.InvariantCulture,out number) || number<=0)
                throw new ArgumentException("Expected a numeric workload ID or UUID.");
            foreach(string view in new[]{"active","completed"})
            {
                var matches=api.Pages("workloads/","kind="+kind+"&lifecycle="+view)
                    .Where(w=>Api.Text(w,"id")==number.ToString() && Api.Text(w,"kind")==kind).ToList();
                if(matches.Count==1) return matches[0];
                if(matches.Count>1) throw new InvalidDataException("Ambiguous workload ID.");
            }
        }
        throw new ArgumentException("No visible "+kind+" with ID "+id+".");
    }
    internal static void Dashboard(Api api)
    {
        var nodes=api.Pages("resources/nodes/");
        Console.WriteLine("Visible cluster capacity (" + nodes.Count + " nodes)");
        var rows=new List<string[]>();
        foreach(var spec in new[]{new[]{"GPU","gpu_count","1"},new[]{"CPU cores","cpu_milli","1000"},new[]{"Memory GiB","memory_bytes","1073741824"}})
        {
            string field=spec[1]; decimal total=0,free=0; int reported=0;
            foreach(var n in nodes)
            {
                var cap=Api.Get(Api.Object(n["capacity"]),field); var avail=Api.Get(Api.Object(n["available"]),field);
                if(cap==null || avail==null) continue;
                total+=Convert.ToDecimal(cap); free+=Convert.ToDecimal(avail); reported++;
            }
            decimal scale=Decimal.Parse(spec[2]);
            rows.Add(new[]{spec[0],reported==0?"-":Lists.Num(total-free,scale),reported==0?"-":Lists.Num(free,scale),
                reported==0?"-":Lists.Num(total,scale),reported+"/"+nodes.Count});
        }
        Lists.Table(new[]{"Resource","Used","Free","Total","Reporting nodes"},rows);
        var active=api.Pages("workloads/","lifecycle=active");
        Console.WriteLine("\nVisible active workloads");
        Lists.Table(new[]{"Owner","Workloads","Requested GPUs"},
            active.GroupBy(Owner).Select(g=>new[]{g.Key,g.Count().ToString(),g.Sum(w=>Convert.ToDecimal(w["gpu_total"])).ToString()}));
    }
    private static void Usage(Api api,string filter)
    {
        var nodes=api.Pages("resources/nodes/").Where(n=>filter==null || String.Equals(Api.Text(n,"name"),filter,StringComparison.OrdinalIgnoreCase)).ToList();
        if(nodes.Count==0 && filter!=null) throw new ArgumentException("Unknown node: "+filter);
        var names=new HashSet<string>(nodes.Select(n=>Api.Text(n,"name")));
        var data=new List<Row>();
        foreach(var w in api.Pages("workloads/","lifecycle=active"))
        {
            var placed=Api.Get(w,"node_names") as object[];
            if(placed!=null && placed.Length>0 && !placed.Any(n=>names.Contains(Convert.ToString(n)))) continue;
            foreach(var run in Runs(api,w))
            {
                string node=Api.Text(run,"node_name");
                if(Api.Text(run,"state")!="running" || !names.Contains(node)) continue;
                var entry=new Row(run); entry["owner"]=Owner(w); data.Add(entry);
            }
        }
        Console.WriteLine("Running allocations visible to this account");
        var display=data.GroupBy(r=>new{node=Api.Text(r,"node_name"),owner=Api.Text(r,"owner")})
            .Select(g=>new[]{g.Key.node,g.Key.owner,g.Count().ToString(),Sum(g,"gpu_count",1),Sum(g,"cpu_milli",1000),Sum(g,"memory_bytes",1073741824m)}).ToList();
        foreach(var n in nodes) if(!display.Any(r=>r[0]==Api.Text(n,"name"))) display.Add(new[]{Api.Text(n,"name"),"-","0","0","0","0"});
        Lists.Table(new[]{"Node","Owner","Runs","GPU","CPU","GiB"},display.OrderBy(r=>r[0]).ThenBy(r=>r[1]));
    }
    private static string Sum(IEnumerable<Row> rows,string field,decimal scale)
    {
        if(rows.Any(r=>Api.Get(r,field)==null)) return "-";
        return Lists.Num(rows.Sum(r=>Convert.ToDecimal(r[field])),scale);
    }
    private static string TypeOption(List<string> args,string fallback)
    {
        string found=null;
        for(int i=0;i<args.Count;)
        {
            string option=args[i];
            if(option=="-t" || option=="--type")
            {
                if(found!=null || i+1>=args.Count) throw new ArgumentException("Expected one --type value.");
                found=args[i+1]; args.RemoveRange(i,2);
            }
            else if(option.StartsWith("--type=",StringComparison.Ordinal))
            {
                if(found!=null) throw new ArgumentException("Duplicate --type.");
                found=option.Substring(7);args.RemoveAt(i);
            }
            else i++;
        }
        return found??fallback;
    }
    private static void Images(Api api,string[] opts)
    {
        var args=opts.ToList();string type=TypeOption(args,"temp");
        if(args.Count>0 || !new[]{"temp","public","user"}.Contains(type)) throw new ArgumentException("Usage: haios image list [-t temp|user|public]");
        var source=api.Pages("images/");
        var rows=source.Where(r => type=="temp" ? Api.Text(r,"kind")=="snapshot" :
            type=="public" ? Equals(Api.Get(r,"public"),true) && Api.Text(r,"kind")=="container" :
            String.Equals(Api.Text(r,"owner_username"),api.Username,StringComparison.OrdinalIgnoreCase) && Api.Text(r,"kind")=="container");
        Lists.Table(new[]{"ID","Image","Owner","Kind","GiB","Status"},rows.Select(r=>new[]{Api.Text(r,"id"),
            Api.Text(r,"reference"),Api.Text(r,"owner_username"),Api.Text(r,"kind"),Lists.Num(Api.Get(r,"size_bytes"),1073741824),Api.Text(r,"status")}));
    }
    private static bool Paused(Row w)
    {
        var snap=Api.Get(w,"snapshot") as Row;
        return snap!=null && (Equals(Api.Get(snap,"can_restore"),true) ||
            new[]{"checkpointed","paused"}.Contains(Api.Text(snap,"phase")));
    }
    private static void Workloads(Api api,string family,string[] opts)
    {
        var args=opts.ToList(); bool json=args.Remove("--json");
        bool ports=false;
        string type="active";
        if(family=="exp")
        {
            ports=args.Remove("--oport") || args.Remove("-o");
            type=TypeOption(args,"active");
        }
        if(args.Remove("--done")) type="done";
        if(args.Count>0 || !new[]{"active","done","paused"}.Contains(type)) throw new ArgumentException("Invalid list options.");
        string kind=Kind(family);
        var sources=api.Pages("workloads/","kind="+kind+"&lifecycle="+(type=="done"?"completed":"active"));
        var rows=new List<Row>();
        foreach(var w in sources.OrderByDescending(r=>Convert.ToInt64(r["id"])))
        {
            if(Api.Text(w,"kind")!=kind) throw new InvalidDataException("Unexpected workload kind.");
            if(family=="exp" && type!="done" && Paused(w)!=(type=="paused")) continue;
            var row=Lists.TaskRow(w); if(family=="job") row["job_id"]=row["container_id"];
            if(family=="exp" && (ports || json)) AddConnections(api,w,row);
            rows.Add(row);
        }
        if(json) {Console.WriteLine(Api.Json.Serialize(rows));return;}
        var hdr=new List<string>{"ID","Name","Owner","Status","GPU","Node"};
        if(ports) hdr.Add("External SSH port");
        Lists.Table(hdr.ToArray(),rows.Select(r=>{
            var fields=new List<string>{Api.Text(r,"id"),Api.Text(r,"name"),Owner(r),Api.Text(r,"status"),Api.Text(r,"num_gpu"),Api.Text(r,"node_name")};
            if(ports) fields.Add(Api.Text(r,"outer_port")); return fields.ToArray();}));
    }
    private static void AddConnections(Api api,Row w,Row row)
    {
        row["outer_port"]=null; row["outer_ip"]=null;
        row["node_ip"]=null; row["port"]=null;
        if(Api.Text(w,"status")!="running") return;
        try
        {
            var run=Runs(api,w).Where(r=>Api.Text(r,"state")=="running")
                .OrderByDescending(r=>Convert.ToInt64(r["id"])).FirstOrDefault();
            if(run==null) return;
            var connections=api.Request("GET",WorkloadPath(w)+"runs/"+Convert.ToInt64(run["id"])+"/connections/");
            row["ssh_connection_status"]=Api.Text(connections,"state");
            var choices=((object[])connections["items"]).Select(Api.Object)
                .Where(r=>new[]{"openssh","ssh"}.Contains(Api.Text(r,"kind")))
                .OrderByDescending(r=>Api.Text(r,"kind")=="openssh").ToList();
            var external=choices.FirstOrDefault(r=>Api.Text(r,"scope")=="public");
            if(external!=null) { row["outer_ip"]=Api.Get(external,"host"); row["outer_port"]=Api.Get(external,"port"); }
            var inside=choices.FirstOrDefault(r=>Api.Text(r,"scope")=="internal" && Api.Text(r,"route")=="direct");
            if(inside!=null) { row["node_ip"]=Api.Get(inside,"host"); row["port"]=Api.Get(inside,"port"); }
        }
        catch(ApiError e)
        {
            if(e.Status!=403 && e.Status!=404) throw;
            row["ssh_connection_status"]=e.Status==403?"forbidden":"not_found";
        }
    }
}
