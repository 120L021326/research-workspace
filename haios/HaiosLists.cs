using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Row = System.Collections.Generic.Dictionary<string,object>;

internal static class Lists
{
    internal static string Num(object value, decimal scale)
    {
        return value == null ? "-" : (Convert.ToDecimal(value, CultureInfo.InvariantCulture) / scale).ToString("0.###", CultureInfo.InvariantCulture);
    }
    internal static string Joined(object value)
    {
        var list = value as object[];
        return list == null ? "" : String.Join(",", list.Select(Convert.ToString));
    }
    internal static void Table(string[] header, IEnumerable<string[]> values)
    {
        var rows = new List<string[]> { header };
        rows.AddRange(values);
        int[] widths = header.Select((s,i) => rows.Max(r => r[i].Length)).ToArray();
        foreach (var row in rows)
            Console.WriteLine(String.Join("  ", row.Select((s,i) => i == row.Length - 1 ? s : s.PadRight(widths[i]))));
    }
    internal static void Nodes(Api api)
    {
        var nodes = api.Pages("resources/nodes/");
        var display = new List<string[]>();
        foreach (Row node in nodes)
        {
            var free = Api.Object(node["available"]);
            var total = Api.Object(node["capacity"]);
            Func<string,decimal,string> pair = (key,scale) => Num(Api.Get(free,key),scale) + "/" + Num(Api.Get(total,key),scale);
            display.Add(new[] {Api.Text(node,"name"), Joined(Api.Get(node,"gpu_models")), pair("gpu_count",1),
                pair("cpu_milli",1000), pair("memory_bytes",1073741824), Api.Text(node,"status"),
                Api.Get(node,"unschedulable") == null ? "?" : ((bool)node["unschedulable"] ? "no" : "yes")});
        }
        Table(new[] {"Node","GPU Type","GPU free/total","CPU free/total","GiB free/total","Status","Schedulable"}, display);
    }
    internal static void Tasks(Api api, string[] options)
    {
        if (options.Any(o => o != "--all" && o != "--done" && o != "--pending" && o != "--json"))
            throw new ArgumentException("Usage: haios task list [--all | --pending | --done] [--json]");
        bool all = options.Contains("--all"), done = options.Contains("--done"), pending = options.Contains("--pending");
        if (new[]{all,done,pending}.Count(v=>v)>1) throw new ArgumentException("Choose one of --all, --pending and --done.");
        var rows = new Dictionary<string,Row>(StringComparer.Ordinal);
        foreach (string lifecycle in all ? new[]{"active","completed"} : new[]{done ? "completed" : "active"})
        {
            foreach (Row item in api.Pages("workloads/", "kind=task&lifecycle=" + lifecycle))
            {
                if (Api.RequiredText(item,"kind") != "task") throw new InvalidDataException("Unexpected workload kind.");
                string status = Api.RequiredText(item,"status");
                if (!all && !done && !pending && status != "running") continue;
                if (pending && status != "queued" && status != "starting") continue;
                rows[Api.RequiredText(item,"uid")] = TaskRow(item);
            }
        }
        var sorted = rows.Values.OrderByDescending(r => Convert.ToInt64(r["id"])).ToList();
        if (options.Contains("--json")) Console.WriteLine(Api.Json.Serialize(sorted));
        else Table(new[] {"ID","Name","Owner","Status","GPU","Node","Created"},
            sorted.Select(r => new[]{Api.Text(r,"container_id"),Api.Text(r,"lab_name"),Api.Text(r,"username"),Api.Text(r,"status"),
                Api.Text(r,"num_gpu"),Api.Text(r,"node_name"),Api.Text(r,"create_time")}));
    }
    internal static Row TaskRow(Row item)
    {
        var row = new Row(item);
        string state = Api.Text(item,"status");
        string result = Api.Text(item,"result");
        string status = state == "completed" && result != "" ? result : state;
        if (state == "queued" || state == "starting") status = "Pending";
        else if (status.Length > 0) status = Char.ToUpperInvariant(status[0]) + status.Substring(1);
        row["api_status"] = state;
        row["status"] = status;
        row["container_id"] = Api.RequiredText(item,"id");
        row["lab_name"] = Api.RequiredText(item,"name");
        row["username"] = Api.Get(item,"owner_username");
        row["node_name"] = Joined(Api.Get(item,"node_names"));
        row["create_time"] = Api.Get(item,"created_at");
        row["num_gpu"] = Api.Get(item,"gpu_total");
        row["gputype"] = Api.Get(item,"gpu_configuration_name");
        row["cpu"] = Convert.ToDecimal(item["cpu_milli_total"]) / 1000m;
        row["memory"] = Num(item["memory_bytes_total"],1073741824m) + "Gi";
        row["duration"] = Convert.ToDecimal(item["duration_minutes"]) / 60m;
        return row;
    }
}
