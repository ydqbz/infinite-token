using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Windows.Media.Ocr;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Storage;

// Local OCR. The picker supplies the only file path. The ledger receives the quota lines, never the image.
internal static class QuotaScreenshot
{
    private static T Wait<T>(Windows.Foundation.IAsyncOperation<T> job)
    {
        for(int i=0;i<400;i++) {
            if(job.Status!=Windows.Foundation.AsyncStatus.Started)return job.GetResults();
            Thread.Sleep(25);
        }
        job.Cancel();
        throw new TimeoutException();
    }

    internal static string Read(string path)
    {
        if(new FileInfo(path).Length>24*1024*1024)throw new InvalidDataException();
        var engine=OcrEngine.TryCreateFromLanguage(new Language("zh-CN")) ?? OcrEngine.TryCreateFromUserProfileLanguages();
        if(engine==null)throw new NotSupportedException();
        var file=Wait(StorageFile.GetFileFromPathAsync(path));
        using(var stream=Wait(file.OpenReadAsync())) {
            var decoder=Wait(BitmapDecoder.CreateAsync(stream));
            uint max=Math.Max(decoder.PixelWidth,decoder.PixelHeight);
            if(max==0||max>8192)throw new InvalidDataException();
            double scale=Math.Min(2,OcrEngine.MaxImageDimension/(double)max);
            var transform=new BitmapTransform{ ScaledWidth=(uint)(decoder.PixelWidth*scale),ScaledHeight=(uint)(decoder.PixelHeight*scale) };
            using(var bmp=Wait(decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8,BitmapAlphaMode.Ignore,transform,
                ExifOrientationMode.IgnoreExifOrientation,ColorManagementMode.DoNotColorManage)))
            {
                var lines=new List<OcrLine>(Wait(engine.RecognizeAsync(bmp)).Lines);
                lines.RemoveAll(line=>line.Words.Count==0);
                lines.Sort((a,b)=>a.Words[0].BoundingRect.Y.CompareTo(b.Words[0].BoundingRect.Y));
                var text=new StringBuilder();
                // OCR returns one column at a time. Join labels and their corresponding values by row.
                for(int i=0;i<lines.Count;) {
                    var box=lines[i].Words[0].BoundingRect;
                    int end=i+1;
                    while(end<lines.Count && lines[end].Words[0].BoundingRect.Y-box.Y<box.Height*.65) end++;
                    var row=lines.GetRange(i,end-i);
                    row.Sort((a,b)=>a.Words[0].BoundingRect.X.CompareTo(b.Words[0].BoundingRect.X));
                    foreach(var line in row) {
                        string s=Regex.Replace(line.Text.Normalize(NormalizationForm.FormKC),@"\s+","");
                        if(s.Length<120 && Regex.IsMatch(s,@"^(?:Gemini|Claude|GPT|每周|每週|周限|5小时|五小时|5小時|五小時|weekly|5[- ]?hour|five[- ]?hour|resets?\s*in|refreshes?\s*in|剩余|剩餘|remaining|left|不到|几|<1|刷新|更新|[0-9]{1,3}(?:[.,][0-9]+)?(?:%|天|小时|小時|分钟|分鐘|秒|d|h|m))", RegexOptions.IgnoreCase))
                            text.AppendLine(s);
                    }
                    i=end;
                }
                return text.Length<=2000 ? text.ToString() : "";
            }
        }
    }
}

internal sealed partial class LedgerWindow
{
    private bool importing;
    private async void PickQuotaImage()
    {
        if(importing || quitting || !Visible)return;
        importing=true;
        try {
            using(var picker=new OpenFileDialog{Title="选择Antigravity的用量截图",Filter="用量截图|*.png;*.jpg;*.jpeg;*.bmp",RestoreDirectory=true,CheckFileExists=true}) {
                if(picker.ShowDialog(this)!=DialogResult.OK)return;
                string path=picker.FileName;
                if(path.StartsWith(@"\\",StringComparison.Ordinal))throw new InvalidDataException();
                double observedAt=(File.GetLastWriteTimeUtc(path)-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds;
                string text=await Task.Run(()=>QuotaScreenshot.Read(path));
                if(String.IsNullOrWhiteSpace(text)){Tell("未识别到额度，请选择包含模型额度周期的清晰截图。");return;}
                if(!quitting)Post(new {type="desktop-ag-image",text,observedAt});
            }
        } catch(NotSupportedException){Tell("系统缺少相应的文字识别语言包，请手动记录额度。");}
        catch(Exception){Tell("无法识别这张图片，请选择清晰的本地用量截图，或手动记录。");}
        finally { importing=false; }
    }
}
