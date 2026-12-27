using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Windows.UI.Notifications;
using Windows.UI.Notifications.Management;

// Stdin is the private channel from the Python parent. Closing it stops every watch.
class Receiver {
    static readonly object writer = new object(), reads = new object();
    static readonly List<FileSystemWatcher> watches = new List<FileSystemWatcher>();
    static readonly DateTimeOffset started = DateTimeOffset.UtcNow;
    static UserNotificationListener listener;
    static string[] groups;
    static string[] qqWatch = new string[0];
    static Timer afterChange;
    static readonly Dictionary<uint,long> seen = new Dictionary<uint,long>();
    static void Send(object data) {
        lock(writer) {
            Console.WriteLine(new JavaScriptSerializer().Serialize(data));
            Console.Out.Flush();
        }
    }
    static void Status(string state) { Send(new {kind="status", state}); }
    static string Origin(string identity, string name) {
        var lower=identity.ToLowerInvariant();
        if(name=="QQ" || name=="腾讯QQ" || lower=="qq" || lower.StartsWith("tencent.qq."))return "QQ";
        if(name=="微信" || name=="WeChat" || name=="Weixin" || lower.Contains("wechat") || lower.Contains("weixin"))return "微信";
        if(lower.StartsWith("microsoft.yourphone_"))return "手机连接";
        return "";
    }
    // Only suggest a previously unknown group by its course-like header.
    // Do not pass senders, private titles, or the message body to the discovery path.
    static void Candidate(string origin, List<string> parts) {
        if(parts.Count<2 || parts[0].Length>90) return;
        var title=Regex.Replace(parts[0].Trim(),@"^\[\d+条\]\s*|\s*[(（]\d+(条(新消息|消息)?)?[)）]$","");
        if(!Regex.IsMatch(title,@"(课程群|教学群|同学群|课堂群|通知群|班级群|[0-9]+班$|学习群|作业群|实验群|课程交流|实训群)"))return;
        if(!Regex.IsMatch(parts[1],@"^[^：:]{1,42}[：:]"))return;
        if(Regex.IsMatch(title,@"[:：/@\\]"))return;
        Send(new {kind="candidate",source=origin,group=title});
    }
    static void Read(UserNotification n,bool replay=false) {
        if(n==null || n.CreationTime<(replay?DateTimeOffset.UtcNow.AddDays(-14):started)) return;
        long stamp=n.CreationTime.UtcTicks;
        if(!replay && seen.TryGetValue(n.Id,out var old) && old==stamp)return;
        var info=n.AppInfo;
        string origin=Origin(info.AppUserModelId,info.DisplayInfo.DisplayName);
        if(origin=="" || (replay && origin=="微信"))return;
        var binding=n.Notification.Visual.GetBinding(KnownNotificationBindings.ToastGeneric);
        if(binding==null)return;
        var parts=binding.GetTextElements().Select(t=>t.Text??"").Where(t=>t.Length>0).ToList();
        if(origin=="手机连接") {
            if(parts.Count<2)return;
            origin=Origin("",parts[0].Split('（','(')[0].Trim());
            if(origin=="")return;
            parts.RemoveAt(0);
        }
        if(replay && origin!="QQ")return;
        if(parts.Count>0 && (parts[0]==origin || parts[0]=="腾讯QQ" || parts[0]=="WeChat" || parts[0]=="Weixin"))
            parts.RemoveAt(0);
        if(parts.Count==0)return;
        if(!replay){
            if(seen.Count>4096)seen.Clear();
            seen[n.Id]=stamp;
        }
        var heading=Regex.Replace(parts[0],@"\s+","");
        bool qqHit=origin=="QQ" && qqWatch.Any(g=>heading.IndexOf(Regex.Replace(g,@"\s+",""),StringComparison.OrdinalIgnoreCase)>=0);
        if(!qqHit && !groups.Any(g=>heading.IndexOf(Regex.Replace(g,@"\s+",""),StringComparison.OrdinalIgnoreCase)>=0)){
            if(!replay)Candidate(origin,parts);
            return;
        }
        Send(new {kind=replay?"qqRetained":"notice",source=origin,id=n.Id,at=n.CreationTime.ToString("o"),parts});
    }
    // Catch up only when QQ opens, is restored or becomes active. No periodic scans.
    static readonly object qqGate=new object();
    static Timer qqEvent;
    static string reason;
    static void QueueQQ(string why) {
        lock(qqGate) {
            if(qqEvent==null)return;
            if(reason==null || why=="手动回查")reason=why;
            qqEvent.Change(why=="手动回查"?0:1150,Timeout.Infinite);
        }
    }
    static void Recheck(object unused) {
        string why;
        lock(qqGate){why=reason;reason=null;}
        if(why==null)return;
        lock(reads){
            bool ok=false;
            string problem="listener unavailable";
            Send(new {kind="qqStart",reason=why});
            try{
                // WinRT's listener belongs to the calling apartment. Never reuse the STA
                // subscription object from a worker (RPC_E_WRONG_THREAD).
                var current=UserNotificationListener.Current;
                var access=current.GetAccessStatus();
                problem=access.ToString();
                if(access==UserNotificationListenerAccessStatus.Allowed){
                    var all=current.GetNotificationsAsync(NotificationKinds.Toast).AsTask().GetAwaiter().GetResult();
                    foreach(var n in all.OrderBy(x=>x.CreationTime)){
                        try{Read(n,true);}catch(Exception){ /* a removed toast is not readable */ }
                    }
                    ok=true;
                }
            }catch(Exception e){problem=e.GetType().Name+" "+e.HResult.ToString("X");}
            Send(new {kind="qqEnd",ok,problem=ok?"":problem});
        }
    }
    // Out-of-context OS window events. No input capture, injection or window changes.
    delegate void WinEvent(IntPtr handle,uint ev,IntPtr hwnd,int obj,int child,uint thread,uint stamp);
    [DllImport("user32.dll",SetLastError=true)]
    static extern IntPtr SetWinEventHook(uint lo,uint hi,IntPtr dll,WinEvent fn,uint pid,uint tid,uint flags);
    [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
    [DllImport("user32.dll")]static extern IntPtr GetAncestor(IntPtr hwnd,uint kind);
    static readonly WinEvent callback=QQWindow;
    static void QQWindow(IntPtr handle,uint ev,IntPtr hwnd,int obj,int child,uint thread,uint stamp){
        if(hwnd==IntPtr.Zero || obj!=0 || child!=0 || GetAncestor(hwnd,2)!=hwnd)return;
        try {
            uint pid;
            if(GetWindowThreadProcessId(hwnd,out pid)==0)return;
            using(var p=Process.GetProcessById((int)pid)){
                if(!String.Equals(p.ProcessName,"QQ",StringComparison.OrdinalIgnoreCase))return;
            }
            QueueQQ(ev==3?"QQ 切回前台":ev==0x17?"QQ 窗口恢复":"QQ 窗口打开");
        }catch(Exception){ /* windows can disappear before the callback runs */ }
    }
    static void QQEvents() {
        try{
            var ids=new uint[]{3,0x17,0x8002}; // foreground, minimize end, object show
            int n=ids.Count(i=>SetWinEventHook(i,i,IntPtr.Zero,callback,0,0,2)!=IntPtr.Zero);
            Send(new {kind="qqEvents",count=n});
            if(n>0)System.Windows.Forms.Application.Run();
        }catch(Exception){Send(new {kind="qqEvents",count=0});}
    }
    static void StartQQ(){
        qqEvent=new Timer(Recheck,null,Timeout.Infinite,Timeout.Infinite);
        var t=new Thread(QQEvents){IsBackground=true};
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        var active=Process.GetProcessesByName("QQ");
        QueueQQ(active.Length>0?"助手启动时 QQ 已运行":"助手启动");
        foreach(var p in active)p.Dispose();
    }
    static void Snapshot(object ignored) {
        lock(reads) {
            try{
                var all=UserNotificationListener.Current.GetNotificationsAsync(NotificationKinds.Toast).AsTask().GetAwaiter().GetResult();
                foreach(var n in all.OrderBy(x=>x.CreationTime)) {
                    try{Read(n);}catch(Exception){ /* a toast can disappear during enumeration */ }
                }
            }catch(Exception e){Status("读取失败 "+e.HResult.ToString("X"));}
        }
    }
    static void Changed(UserNotificationListener sender, UserNotificationChangedEventArgs e) {
        if(e.ChangeKind!=UserNotificationChangedKind.Added)return;
        lock(reads) {
            try{Read(sender.GetNotification(e.UserNotificationId));}
            catch(Exception){afterChange.Change(200,Timeout.Infinite);}
        }
    }
    static void Watch(string path,bool notifications,bool recurse) {
        var w=new FileSystemWatcher(path);
        w.IncludeSubdirectories=recurse;
        w.Filter=notifications?"wpndatabase.db*":"*";
        w.NotifyFilter=NotifyFilters.FileName|NotifyFilters.LastWrite|NotifyFilters.Size;
        w.InternalBufferSize=32768;
        Action<string> handle=p=>{
            if(notifications) {
                if(!p.EndsWith("-shm",StringComparison.OrdinalIgnoreCase))afterChange.Change(250,Timeout.Infinite);
            } else if(!recurse) {
                // Downloads is mixed. Report a change only, never any names or paths.
                Send(new {kind="download"});
            } else Send(new {kind="file",path=p});
        };
        w.Created+=(s,e)=>handle(e.FullPath);
        w.Changed+=(s,e)=>handle(e.FullPath);
        w.Renamed+=(s,e)=>handle(e.FullPath);
        w.Error+=(s,e)=>Send(new {kind="error",target=notifications?"notifications":"files"});
        w.EnableRaisingEvents=true;
        watches.Add(w);
    }
    static void StartNotices(bool authorize) {
        listener=UserNotificationListener.Current;
        var access=listener.GetAccessStatus();
        if(authorize && access!=UserNotificationListenerAccessStatus.Allowed)
            access=listener.RequestAccessAsync().AsTask().GetAwaiter().GetResult();
        if(access!=UserNotificationListenerAccessStatus.Allowed) {Status("须授权 · "+access);return;}
        afterChange=new Timer(Snapshot,null,Timeout.Infinite,Timeout.Infinite);
        try{
            listener.NotificationChanged+=Changed;
            Status("系统通知事件已订阅");
        }catch(Exception){
            // A desktop app without package identity may not support NotificationChanged.
            // Observe only filename events. All notification data comes from UserNotificationListener.
            var dir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                 @"Microsoft\Windows\Notifications");
            Watch(dir,true,false);
            Status("已监听通知中心变化 · 兼容模式");
        }
    }
    [STAThread]
    public static void Main(string[] args) {
        Console.OutputEncoding=new UTF8Encoding(false);
        Console.InputEncoding=new UTF8Encoding(false);
        try {
            var opts=new JavaScriptSerializer().Deserialize<Options>(Console.ReadLine());
            groups=opts.groups;
            qqWatch=opts.qqWatch??new string[0];
            int count=0;
            foreach(var folder in opts.paths) {
                try{Watch(folder,false,true);count++;}
                catch(Exception){Send(new {kind="error",target="files"});}
            }
            if(!String.IsNullOrEmpty(opts.downloadTop)){
                try{Watch(opts.downloadTop,false,false);count++;}
                catch(Exception){Send(new {kind="error",target="downloads"});}
            }
            Send(new {kind="folders",count});
            if(groups.Length>0 || qqWatch.Length>0 || opts.authorize) {
                try{StartNotices(opts.authorize);}
                catch(Exception e){Status("系统通知不可用 "+e.HResult.ToString("X"));}
            } else Status("未启用或未指定群");
            if(opts.catchQQ)StartQQ();
            string line;
            while((line=Console.ReadLine())!=null){
                if(line=="recheck" && opts.catchQQ)QueueQQ("手动回查");
            }
        }catch(Exception e){Status("监听退出 "+e.HResult.ToString("X"));}
    }
    public class Options {
        public string[] groups {get;set;}
        public string[] qqWatch {get;set;}
        public string[] paths {get;set;}
        public string downloadTop {get;set;}
        public bool authorize {get;set;}
        public bool catchQQ {get;set;}
    }
}
