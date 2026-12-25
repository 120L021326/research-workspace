using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.RegularExpressions;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal sealed class CreateOptions
{
    private readonly Dictionary<string,string> values = new Dictionary<string,string>(StringComparer.Ordinal);
    private readonly string family;
    private const decimal GiB = 1073741824m;
    private const long MaxJsonInteger = 9007199254740991L;

    private CreateOptions(string family) { this.family = family; }

    internal static CreateOptions Parse(string family, string[] args)
    {
        var opts = new CreateOptions(family);
        var allowed = new HashSet<string>("name image image-id gpu-type gpu-memory hour use-ib cluster-id".Split(' '));
        foreach (var key in (family == "job" ? "workers gpu-per-worker cpu-per-worker memory-per-worker shm-per-worker launch-mode" : "gpu cpu memory shm").Split(' '))
            allowed.Add(key);
        if (family != "exp") allowed.Add("command");
        if (family == "exp") foreach (var key in new[]{"password","outer-ssh","snapshot"}) allowed.Add(key);
        for (int i=0; i<args.Length; i++)
        {
            var token = args[i];
            if (!token.StartsWith("--")) throw new ArgumentException("Expected a named create option. See haios "+family+" create --help.");
            var pair = token.Substring(2).Split(new[]{'='},2);
            var key = pair[0];
            if (!allowed.Contains(key)) throw new ArgumentException("Unknown create option: --"+key);
            if (opts.values.ContainsKey(key)) throw new ArgumentException("Duplicate --"+key);
            bool flag = key=="outer-ssh" || key=="use-ib" || key=="snapshot";
            if (flag && pair.Length!=1) throw new ArgumentException("--"+key+" takes no value.");
            string value;
            if (flag) value="true";
            else if (pair.Length==2) value=pair[1];
            else if (i+1<args.Length && !args[i+1].StartsWith("--")) value=args[++i];
            else throw new ArgumentException("Missing value for --"+key);
            opts.values.Add(key,value);
        }
        if (opts.Has("password")) throw new ArgumentException("API v2 takes SSH authentication from your account settings. Omit --password; the server has no per-instance password field.");
        if (opts.Has("image")==opts.Has("image-id")) throw new ArgumentException("Specify exactly one of --image NAME:TAG and --image-id ID.");
        if (opts.Has("image") && !Regex.IsMatch(opts.Value("image"),@"^[^\s]+:[^/:\s]+$"))
            throw new ArgumentException("--image requires an exact NAME:TAG reference.");
        if (opts.Has("image-id")) opts.Number("image-id","",1,1,MaxJsonInteger);
        if (opts.Has("cluster-id")) opts.Number("cluster-id","",1,1,MaxJsonInteger);
        var name=opts.Required("name");
        if (name.Length>128 || name.Any(Char.IsControl)) throw new ArgumentException("Invalid workload name.");
        if (family!="exp")
        {
            var command=opts.Required("command");
            if (command.IndexOf('\0')>=0) throw new ArgumentException("Invalid command.");
        }
        return opts;
    }

    internal bool Has(string key) { return values.ContainsKey(key); }
    private string Value(string key,string fallback="") { string value; return values.TryGetValue(key,out value)?value:fallback; }
    private string Required(string key)
    {
        string value=Value(key);
        if(String.IsNullOrWhiteSpace(value)) throw new ArgumentException("--"+key+" is required.");
        return value;
    }
    private long Number(string key,string fallback,decimal scale,long min,long max)
    {
        decimal number;
        if(!Decimal.TryParse(Value(key,fallback),NumberStyles.AllowDecimalPoint|NumberStyles.AllowLeadingSign,
            CultureInfo.InvariantCulture,out number) || number<min/scale || number>max/scale)
            throw new ArgumentException("Invalid --"+key+" value.");
        decimal output=number*scale;
        if(output!=Decimal.Truncate(output)) throw new ArgumentException("--"+key+" exceeds the precision supported by API v2.");
        return (long)output;
    }
    private long Cluster(Api api)
    {
        var clusters=api.Pages("resources/clusters/");
        var choices=Has("cluster-id")?clusters.Where(r=>Convert.ToInt64(r["id"])==Number("cluster-id","",1,1,MaxJsonInteger)).ToList():clusters;
        if(choices.Count!=1) throw new ArgumentException("Select an available cluster with --cluster-id. Available: "+
            String.Join(", ",clusters.Select(c=>Api.Text(c,"id")+" "+Api.Text(c,"name"))));
        return Convert.ToInt64(choices[0]["id"]);
    }
    private Row Image(Api api)
    {
        Row image;
        if(Has("image-id"))
        {
            long id=Number("image-id","",1,1,MaxJsonInteger);
            image=api.Request("GET","images/"+id+"/");
            if(Convert.ToInt64(image["id"])!=id) throw new InvalidOperationException("Image ID mismatch.");
        }
        else
        {
            string reference=Value("image");
            var matches=api.Pages("images/").Where(r=>
                (Api.Text(r,"reference")==reference || Api.Text(r,"repository")+":"+Api.Text(r,"tag")==reference) &&
                Api.Text(r,"status")=="ready" && Api.Get(r,"registry_missing_at")==null).ToList();
            if(matches.Count!=1) throw new ArgumentException("Image reference matched "+matches.Count+" ready images. Select an exact --image-id from haios image list.");
            image=matches[0];
        }
        if(Api.Text(image,"status")!="ready" || Api.Get(image,"registry_missing_at")!=null)
            throw new InvalidOperationException("The selected image is unavailable.");
        return image;
    }
    private static string GpuName(string name)
    {
        return Regex.Replace(Regex.Replace(name.Trim(),@"^NVIDIA[\s_-]+","",RegexOptions.IgnoreCase),@"[^a-zA-Z0-9]","").ToUpperInvariant();
    }
    private Row GpuConfig(Api api,long cluster,long count,bool snapshot)
    {
        if(count==0)
        {
            if(Has("gpu-type") || Has("gpu-memory")) throw new ArgumentException("CPU-only workloads take no --gpu-type or --gpu-memory.");
            return null;
        }
        var configs=api.Pages("resources/gpu-configurations/","cluster_id="+cluster)
            .Where(r=>Equals(Api.Get(r,"enabled"),true)).ToList();
        string name=GpuName(Value("gpu-type"));
        var matches=configs.Where(r=>name!="" && GpuName(Api.Text(r,"name"))==name).ToList();
        if(matches.Count==0 && name!="") matches=configs.Where(r=>GpuName(Api.Text(r,"name")).StartsWith(name,StringComparison.Ordinal)).ToList();
        if(Has("gpu-memory"))
        {
            long mib=Number("gpu-memory","",1,1,Int32.MaxValue);
            matches=matches.Where(r=>HasTag(r,"vgpu") && Api.Get(r,"memory_mib")!=null && Convert.ToInt64(r["memory_mib"])==mib).ToList();
        }
        if(matches.Count!=1) throw new ArgumentException("Select one available --gpu-type"+(Has("gpu-memory")?" matching --gpu-memory":"")+
            ". Configurations: "+String.Join(", ",configs.Select(r=>Api.Text(r,"name")+(Api.Get(r,"memory_mib")==null?"":" ("+Api.Text(r,"memory_mib")+" MiB)"))));
        Row chosen=matches[0];
        if(HasTag(chosen,"vgpu") && !Has("gpu-memory")) throw new ArgumentException("Specify --gpu-memory in MiB for this vGPU configuration.");
        long min=Convert.ToInt64(chosen["count_min"]), max=Convert.ToInt64(chosen["count_max"]), step=Convert.ToInt64(chosen["count_step"]);
        if(step<1 || count<min || count>max || (count-min)%step!=0) throw new ArgumentException("GPU count is outside the selected configuration range.");
        if(snapshot && (count!=1 || !HasTag(chosen,"whole"))) throw new ArgumentException("Snapshot experiments require CPU or one whole DRA GPU.");
        return chosen;
    }
    private static bool HasTag(Row config,string name)
    {
        var tags=Api.Get(config,"tags") as object[];
        return tags!=null && tags.Any(t=>String.Equals(t as string,name,StringComparison.OrdinalIgnoreCase));
    }
    internal Row Intent(Api api)
    {
        bool job=family=="job", snapshot=Has("snapshot");
        string suffix=job?"-per-worker":"";
        long gpu=Number("gpu"+suffix,"1",1,0,1024);
        long cpu=Number("cpu"+suffix,"4",1000,1,MaxJsonInteger);
        long memory=Number("memory"+suffix,"32",GiB,1,MaxJsonInteger);
        long shm=Number("shm"+suffix,snapshot?"0":"1",GiB,0,memory);
        long minutes=Number("hour","8",60,1,Int32.MaxValue);
        string command=Value("command");
        Row distributed=null;
        if(job)
        {
            bool mpi=Value("launch-mode","centralized")=="centralized";
            if(!mpi && Value("launch-mode")!="distributed") throw new ArgumentException("--launch-mode must be centralized or distributed.");
            long workers=Number("workers","1",1,1,1024);
            var commands=mpi?new string[0]:command.Split(new[]{";;"},StringSplitOptions.None).Select(s=>s.Trim()).ToArray();
            if(!mpi && (commands.Length!=workers || commands.Any(s=>String.IsNullOrWhiteSpace(s) || s.Length>8192)))
                throw new ArgumentException("Supply one non-empty command per worker, separated by ;;.");
            distributed=new Row{{"worker_count",workers},{"mpi",mpi},{"worker_commands",commands},
                {"coordinator_resources",new Row{{"cpu_milli",1000},{"memory_bytes",1073741824}}}};
            if(!mpi) command="";
        }
        if(command.Length>8192) throw new ArgumentException("Command is longer than 8192 characters.");
        if(snapshot && (Has("use-ib") || shm!=0 || gpu>1)) throw new ArgumentException("Snapshot experiments require zero shared memory, no IB, and at most one GPU.");
        long cluster=Cluster(api);
        if(snapshot)
        {
            Row caps=api.Request("GET","workloads/snapshot-capabilities/");
            var ids=Api.Get(caps,"cluster_ids") as object[];
            if(!Equals(Api.Get(caps,"enabled"),true) || ids==null || !ids.Any(id=>Convert.ToInt64(id)==cluster))
                throw new InvalidOperationException("Cluster "+cluster+" has not enabled checkpoint/restore. No experiment submitted.");
        }
        var image=Image(api);
        if(snapshot && Api.Text(image,"tag").Length>119) throw new ArgumentException("Image tag is too long for a snapshot.");
        var config=GpuConfig(api,cluster,gpu,snapshot);
        var resources=new Row{{"cpu_milli",cpu},{"memory_bytes",memory},{"gpu_count",gpu},
            {"gpu_provider",snapshot && gpu>0?"dra":null},{"gpu_mode",snapshot && gpu>0?"whole":null},
            {"gpu_configuration_id",config==null?null:config["id"]}};
        var network=new Row{{"ib",Has("use-ib")}};
        if(Has("outer-ssh")) network["external_ssh"]=true;
        var def=new Row{{"kind",Extra.Kind(family)},{"image_id",image["id"]},
            {"execution",new Row{{"command",command},{"working_directory",snapshot?"/":"/workspace"}}},
            {"resources",resources},{"duration_minutes",minutes},{"shared_memory_bytes",shm},
            {"placement",new Row{{"mode","auto"},{"node_id",null}}},{"mounts",new object[0]},
            {"network",network},
            {"security",new Row{{"capabilities",new string[0]}}},{"software",new object[0]},
            {"experiment",family=="exp"?new Row{{"auto_save_on_finish",false}}:null},{"distributed",distributed}};
        if(snapshot) def["snapshot"]=new Row{{"enabled",true}};
        return new Row{{"name",Required("name")},{"cluster_id",cluster},{"group_id",null},{"payer_kind","user"},{"definition",def}};
    }
}
