// Out-of-process portable updater. All changes are confined to the program volume.
using System;
using System.IO;
using System.Text;
using System.Net;
using System.Threading;
using System.Diagnostics;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;

internal sealed class UpdateJob {
    public string target {get;set;}
    public string version {get;set;}
    public string data {get;set;}
    public string cwd {get;set;}
    public int parent {get;set;}
    public string[] args {get;set;}
}

internal sealed class OwnedProcess : IDisposable {
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    private struct Startup {
        internal int cb;
        internal IntPtr reserved, desktop, title;
        internal int x,y,xSize,ySize,xCount,yCount,fill,flags;
        internal short show,reserved2;
        internal IntPtr reservedBytes,input,output,error;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInfo {
        internal IntPtr process,thread;
        internal int pid,tid;
    }
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    private static extern IntPtr CreateJobObject(IntPtr attr,string name);
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    private static extern bool CreateProcess(string app,StringBuilder args,IntPtr processAttr,IntPtr threadAttr,
        bool inherit,uint flags,IntPtr env,string cwd,ref Startup startup,out ProcessInfo info);
    [DllImport("kernel32",SetLastError=true)] private static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32")] private static extern bool TerminateProcess(IntPtr process,uint code);
    [DllImport("kernel32")] private static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32")] private static extern bool IsProcessInJob(IntPtr process, IntPtr job,out bool member);
    [DllImport("kernel32")] private static extern bool TerminateJobObject(IntPtr job,uint code);
    [StructLayout(LayoutKind.Sequential)]
    private struct JobStats {
        internal long user,kernel,periodUser,periodKernel;
        internal uint pageFaults,total,active,terminated;
    }
    [DllImport("kernel32")] private static extern bool QueryInformationJobObject(IntPtr job,int mode,out JobStats info,int size,IntPtr actual);
    internal bool Exited {
        get {JobStats info; return QueryInformationJobObject(handle,1,out info,Marshal.SizeOf(typeof(JobStats)),IntPtr.Zero) && info.active==0;}
    }
    [DllImport("kernel32")] private static extern bool CloseHandle(IntPtr handle);
    private IntPtr handle;

    // Quote an argv token using the Windows CommandLineToArgvW backslash rules.
    internal static string Quote(string value) {
        var q=new StringBuilder("\"");
        int backslashes=0;
        foreach(char ch in value) {
            if(ch=='\\') {++backslashes; continue;}
            q.Append('\\', ch=='"' ? 2*backslashes+1 : backslashes).Append(ch);
            backslashes=0;
        }
        return q.Append('\\',backslashes*2).Append('"').ToString();
    }

    internal OwnedProcess(string exe, IEnumerable<string> args,string cwd) {
        handle=CreateJobObject(IntPtr.Zero,null);
        if(handle==IntPtr.Zero) throw new IOException("无法创建更新进程组");
        try {
            var command=new StringBuilder(Quote(exe));
            foreach(var arg in args) command.Append(' ').Append(Quote(arg));
            var startup=new Startup(); startup.cb=Marshal.SizeOf(typeof(Startup));
            ProcessInfo info;
            if(!CreateProcess(exe,command,IntPtr.Zero,IntPtr.Zero,false,4,IntPtr.Zero,cwd,ref startup,out info))
                throw new IOException("新版程序无法启动");
            try {
                if(!AssignProcessToJobObject(handle,info.process) || ResumeThread(info.thread)==0xffffffff) {
                    TerminateProcess(info.process,1);
                    throw new IOException("无法跟踪刚启动的程序");
                }
            } finally {CloseHandle(info.thread); CloseHandle(info.process);}
        } catch {Dispose(); throw;}
    }
    internal bool Contains(int pid,string exe) {
        try {
            using (var p=Process.GetProcessById(pid)) {
                bool member;
                return IsProcessInJob(p.Handle,handle,out member) && member &&
                    String.Equals(p.MainModule.FileName,exe,StringComparison.OrdinalIgnoreCase);
            }
        } catch {return false;}
    }
    internal void Stop() {if(handle!=IntPtr.Zero) TerminateJobObject(handle,1);}
    public void Dispose() {if(handle!=IntPtr.Zero) {CloseHandle(handle); handle=IntPtr.Zero;}}
}

internal static class UpdateWorker {
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer();
    static readonly string Stage=AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
    static readonly string Root=Directory.GetParent(Stage).FullName;
    static readonly string[] Notices={"LICENSE","第三方许可.txt","版本说明.md","使用说明.md"};
    static string InStage(string name) {return Path.Combine(Stage,name);}
    static string InRoot(string name) {return Path.Combine(Root,name);}
    static readonly Encoding Utf8=new UTF8Encoding(false);
    static void Text(string path,string value) {File.WriteAllText(path,value,Utf8);}
    static void SafeFile(string path) {
        if(File.Exists(path) && (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)
            throw new IOException("发现重解析文件，已停止更新");
    }
    static void Retry(Action action) {
        for(int i=0;;i++) {
            try {action(); return;}
            catch(IOException) {if(i>=39) throw;}
            catch(UnauthorizedAccessException) {if(i>=39) throw;}
            Thread.Sleep(250);
        }
    }
    static void Replace(string source,string target,string backup) {
        SafeFile(target);
        Retry(delegate {File.Replace(source,target,backup,true);});
    }
    static void SaveResult(UpdateJob j,string status,string message) {
        try {
            var path=Path.Combine(j.data,"update-result.json");
            string tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
            Text(tmp,Json.Serialize(new {status=status,message=message,version=j.version,time=DateTime.UtcNow.ToString("o")}));
            if(File.Exists(path)) File.Replace(tmp,path,null); else File.Move(tmp,path);
        } catch { /* The program volume can still be recovered if data storage is offline. */ }
    }
    static void Finish() {
        foreach(var name in new[]{"job.json","ready","port","old.exe","Infinite Token.exe"}) File.Delete(InStage(name));
        foreach(var name in Notices) {File.Delete(InStage(name)); File.Delete(InStage(name+".old"));}
        Text(InStage("finished"),"1");
    }
    static List<string> Args(UpdateJob j, out string callerPort) {
        var args=new List<string>();
        callerPort=null;
        for(int i=0;i<j.args.Length;i++) {
            string s=j.args[i];
            if(s=="--port-file" && i+1<j.args.Length) callerPort=j.args[++i];
            else if(s.StartsWith("--port-file=")) callerPort=s.Substring(12);
            else args.Add(s);
        }
        args.Add("--port-file"); args.Add(InStage("port"));
        return args;
    }
    static bool Healthy(OwnedProcess child,string target,UpdateJob j,string previous, out string address) {
        address=null;
        try {
            Uri uri;
            if(!Uri.TryCreate(File.ReadAllText(InStage("port")).Trim(),UriKind.Absolute,out uri) ||
                uri.Scheme!="http" || uri.Host!="127.0.0.1" || uri.Port<1) return false;
            var instance=Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(j.data,"instance.json")));
            if(Convert.ToInt32(instance["port"])!=uri.Port || Equals(previous,instance["instance"])) return false;
            var req=(HttpWebRequest)WebRequest.Create(new Uri(uri,"/api/health"));
            req.Proxy=null; req.AllowAutoRedirect=false; req.Timeout=800; req.ReadWriteTimeout=800;
            using(var response=req.GetResponse())
            using(var reader=new StreamReader(response.GetResponseStream())) {
                var data=Json.Deserialize<Dictionary<string,object>>(reader.ReadToEnd());
                if(!Equals(data["instance"],instance["instance"]) || !Equals(data["version"],j.version) ||
                    !Equals(data["name"],"Infinite Token") || !child.Contains(Convert.ToInt32(data["pid"]),target)) return false;
            }
            address=uri.GetLeftPart(UriPartial.Authority); return true;
        } catch {return false;}
    }

    static bool Install(UpdateJob j,string target,string previous) {
        var changed=new List<string>();
        var created=new HashSet<string>();
        OwnedProcess child=null;
        try {
            Replace(InStage("Infinite Token.exe"),target,InStage("old.exe"));
            foreach(string name in Notices) {
                if(!File.Exists(InStage(name))) continue;
                string dest=InRoot(name);
                if(File.Exists(dest)) Replace(InStage(name),dest,InStage(name+".old"));
                else {File.Move(InStage(name),dest); created.Add(name);}
                changed.Add(name);
            }
            string callerPort;
            var args=Args(j,out callerPort);
            child=new OwnedProcess(target,args,j.cwd);
            string address=null;
            var watch=Stopwatch.StartNew();
            while(watch.Elapsed.TotalSeconds<75) {
                if(Healthy(child,target,j,previous,out address)) break;
                if(child.Exited) break;
                Thread.Sleep(250);
            }
            if(address==null) throw new IOException("新版启动验证未通过");
            if(!String.IsNullOrEmpty(callerPort))
                Text(Path.GetFullPath(Path.Combine(j.cwd,callerPort)),address);
            SaveResult(j,"ok","已安装并验证新版");
            return true;
        } catch(Exception error) {
            if(child!=null) child.Stop();   // Only processes created in this worker's private Job.
            try {
                for(int i=changed.Count-1;i>=0;i--) {
                    string name=changed[i];
                    if(created.Contains(name)) File.Delete(InRoot(name));
                    else Replace(InStage(name+".old"),InRoot(name),null);
                }
                if(File.Exists(InStage("old.exe"))) {
                    if(File.Exists(target)) Replace(InStage("old.exe"),target,null);
                    else File.Move(InStage("old.exe"),target);
                }
                SaveResult(j,"failed","更新未完成，已保留原版本。"+error.Message);
                var arguments=Array.ConvertAll(j.args,OwnedProcess.Quote);
                var restart=new ProcessStartInfo(target,String.Join(" ",arguments)) {
                    UseShellExecute=false, WorkingDirectory=j.cwd
                };
                using(var old=Process.Start(restart)) {}
                return true;
            } catch {
                SaveResult(j,"failed","自动恢复未完成。请关闭程序，检查备份目录："+Stage);
                return false;
            }
        } finally {if(child!=null) child.Dispose();}
    }

    [STAThread]
    static int Main() {
        UpdateJob j=null;
        try {
            if(!Path.GetFileName(Stage).StartsWith(".infinite-token-update-",StringComparison.Ordinal)) return 2;
            j=Json.Deserialize<UpdateJob>(File.ReadAllText(InStage("job.json")));
            if(j==null || String.IsNullOrEmpty(j.target) || Path.GetFileName(j.target)!=j.target ||
                !j.target.EndsWith(".exe",StringComparison.OrdinalIgnoreCase)) return 2;
            var target=InRoot(j.target);
            var hash=System.Security.Cryptography.SHA256.Create().ComputeHash(Utf8.GetBytes(target.ToUpperInvariant()));
            using(var mutex=new Mutex(false,@"Local\InfiniteTokenUpdate-"+BitConverter.ToString(hash)))
            using(var parent=Process.GetProcessById(j.parent)) {
                bool acquired;
                try {acquired=mutex.WaitOne(0);} catch(AbandonedMutexException) {acquired=true;}
                if(!acquired) return 3;
                string previous="";
                try {previous=(string)Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(j.data,"instance.json")))["instance"];} catch {}
                SafeFile(target);
                Text(InStage("ready"),"1");
                if(!parent.WaitForExit(120000)) {
                    SaveResult(j,"failed","旧版仍在运行，请关闭其他窗口后重试");
                    Finish(); return 4;
                }
                if(Install(j,target,previous)) Finish();
            }
            return 0;
        } catch(Exception e) {
            if(j!=null) SaveResult(j,"failed","更新未完成。"+e.Message);
            return 1;
        }
    }
}
