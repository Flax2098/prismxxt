// 临时题目缓存：Markdown 与随附图片写在安装目录，设置页负责查看和清理。
import {useCallback,useEffect,useState,type CSSProperties} from "react";
import {RefreshCw,Trash2} from "lucide-react";
import {
  friendlyBridgeError,xuexitongCacheClear,xuexitongCacheStatus,type XuexitongCacheStatus,
} from "../bridge";
import {ConfirmDialog} from "../ui/ConfirmDialog";

const PATH_STYLE:CSSProperties={
  margin:"6px 0 0",fontSize:12,lineHeight:1.55,wordBreak:"break-all",color:"var(--muted)",
};
const DANGER_BUTTON_STYLE:CSSProperties={color:"#c0392b",borderColor:"rgba(192,57,43,.45)"};
const ACTIONS_STYLE:CSSProperties={display:"flex",gap:8,flexWrap:"wrap"};

function formatBytes(bytes:number):string{
  const value=Number.isFinite(bytes)&&bytes>0?bytes:0;
  if(value<1024)return value+" B";
  if(value<1024*1024)return (value/1024).toFixed(1)+" KB";
  if(value<1024*1024*1024)return (value/1024/1024).toFixed(1)+" MB";
  return (value/1024/1024/1024).toFixed(2)+" GB";
}

export function CacheSettingsPanel({desktop,dark}:{desktop:boolean;dark:boolean}){
  const [status,setStatus]=useState<XuexitongCacheStatus|null>(null);
  const [busy,setBusy]=useState(false);
  const [confirming,setConfirming]=useState(false);
  const [notice,setNotice]=useState("");
  const [error,setError]=useState("");

  const load=useCallback(async()=>{
    if(!desktop)return;
    setBusy(true);setError("");
    try{
      setStatus(await xuexitongCacheStatus());
    }catch(cause){
      setError(friendlyBridgeError(cause)||"临时缓存读取失败。");
    }finally{
      setBusy(false);
    }
  },[desktop]);

  useEffect(()=>{void load();},[load]);

  async function clear(){
    setBusy(true);setError("");setNotice("");
    try{
      const result=await xuexitongCacheClear();
      setConfirming(false);
      setNotice("已删除 "+result.removed_files+" 个文件，释放 "+formatBytes(result.removed_bytes)+"。"
        +(result.failed>0?"另有 "+result.failed+" 个文件未能删除。":""));
      await load();
    }catch(cause){
      setError(friendlyBridgeError(cause)||"临时缓存清理失败。");
    }finally{
      setBusy(false);
    }
  }

  const empty=Boolean(status&&status.files===0);
  return <section className="settings-card" aria-label="临时缓存">
    <h3>临时缓存</h3>
    <p className="sf-muted">答题时生成的题目 Markdown 与图片暂存在安装目录。课程完成且服务端逐章确认后，带课程归属的文件会移入软件回收站。这里的按钮只处理软件管理的临时题目文件，不影响登录、题库和答题记录。</p>
    {!desktop&&<p className="sf-muted">临时缓存管理只在 Windows 桌面版可用。</p>}
    {desktop&&<>
      <div className="sf-settings-line">
        <div style={{minWidth:0}}>
          <strong>缓存位置</strong>
          <p style={PATH_STYLE}>{status?.path||"读取中…"}</p>
        </div>
      </div>
      <div className="sf-settings-line">
        <div>
          <strong>占用空间</strong>
          <p className="sf-muted">{status
            ?status.files+" 个文件 · "+formatBytes(status.bytes)+" · "+status.markdown+" 个 Markdown · "+status.images+" 张图片"
            :"读取中…"}</p>
        </div>
        <div style={ACTIONS_STYLE}>
          <button type="button" className="secondary" disabled={busy} onClick={()=>void load()}>
            <RefreshCw size={14}/>刷新
          </button>
          <button type="button" className="secondary" style={DANGER_BUTTON_STYLE}
            disabled={busy||!status||status.files===0||status.symlink}
            onClick={()=>setConfirming(true)}>
            <Trash2 size={14}/>清除缓存
          </button>
        </div>
      </div>
      {status?.symlink&&<p className="sf-muted">缓存目录是符号链接，已拒绝清理。</p>}
      {empty&&<p className="sf-muted">当前没有临时文件。</p>}
      {notice&&<p className="sf-muted" role="status">{notice}</p>}
      {error&&<p role="alert" style={{margin:0,color:"#c0392b",fontSize:12,lineHeight:1.5}}>{error}</p>}
    </>}
    <ConfirmDialog open={confirming} dark={dark} danger title="清除临时缓存？"
      description={status
        ?"将删除 "+status.files+" 个临时文件（"+formatBytes(status.bytes)+"），包括题目 Markdown 和随附图片。"
        :"将删除临时题目文件。"}
      warning="此操作不可撤销；登录、题库和答题记录不会被删除。"
      confirmLabel="清除缓存" busy={busy}
      onConfirm={()=>void clear()} onCancel={()=>{if(!busy)setConfirming(false);}}/>
  </section>;
}
