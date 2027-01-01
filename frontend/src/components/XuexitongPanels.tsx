import {Fragment,useCallback,useEffect,useId,useLayoutEffect,useRef,useState} from "react";
import type {Course} from "../types";
import {
  friendlyBridgeError,request,xuexitongOfficialLoginOpen,xuexitongOfficialLoginPoll,xuexitongOfficialLoginCancel,
  xuexitongQrCancel,xuexitongQrPoll,xuexitongQrStart,xuexitongSessionAccount,xuexitongSessionLogin,
  type XuexitongQrReply,type XuexitongSessionAccount,type XuexitongSettings,type XuexitongTaskItem
} from "../bridge";
import {
  TASK_KIND_LABELS,chapterOverview,filterXuexitongChapters,filterXuexitongTasks,
  type XuexitongChapter,type ChapterFilter,type TaskFilter,type CompletionFilter
} from "../xuexitongCatalog";
import {
  CheckCircle2,ChevronRight,Circle,CircleDashed,Eye,EyeOff,KeyRound,Lock,QrCode,RefreshCw,ScanSearch
} from "lucide-react";
import {isXuexitongPendingScan,type XuexitongPendingScan} from "../xuexitongPending";
import "./XuexitongPanels.css";

type Chapter = XuexitongChapter;
type PendingTask={id:string;type:string;title:string;chapter_title?:string};
type PendingResult=XuexitongPendingScan&{tasks:PendingTask[]};
const initialSettings:XuexitongSettings={
  playback_speed:1,concurrency:2,skip_completed:true,verify_after_run:true
};
const taskLabels:Record<string,string>=TASK_KIND_LABELS;

type OfficialLoginView=
  | {phase:"idle"|"opening"|"closed"}
  | {phase:"pending";hint?:string}
  | {phase:"confirmed";uid?:string}
  | {phase:"error";message:string};
type OfficialLoginRun={attemptId?:string;timer?:number};
const OFFICIAL_LOGIN_POLL_MS=2000;
const discardOfficialAttempt=(attemptId:string)=>{void xuexitongOfficialLoginCancel(attemptId).catch(()=>{});};

function officialLoginError(error:unknown,fallback:string){
  const code=error instanceof Error?error.message:error;
  switch(code){
    case "XUEXITONG_NATIVE_WINDOW_FAILED": return "无法打开学习通官方登录窗口。请检查 WebView2 是否可用，或导入 Cookie。";
    case "XUEXITONG_NATIVE_ALREADY_OPEN": return "已有官方登录窗口。请在该窗口继续登录，或关闭后重试。";
    case "XUEXITONG_NATIVE_COOKIES_UNAVAILABLE": return "学习通返回了登录页面，但未提供可同步的账号会话。请重新打开官方登录并试用扫码。";
    case "XUEXITONG_NATIVE_VERIFY_FAILED": return "已收到学习通会话，但官方个人空间未能核实账号。请重新打开官方登录重试。";
    case "XUEXITONG_CREDENTIAL_STORAGE_FAILED": return "无法安全保存本机登录会话，请检查本机凭据存储后重试。";
    case "XUEXITONG_TASK_STOP_TIMEOUT": return "学习通任务尚未停止，请等任务结束后重试。";
    case "CONSENT_REQUIRED": return "请先阅读并同意使用条款。";
    default: return fallback;
  }
}

export function useXuexitongOfficialLogin(
  enabled:boolean,onConfirmed:(account:XuexitongSessionAccount|null)=>void,ownerUid?:string
){
  const [view,setView]=useState<OfficialLoginView>({phase:"idle"});
  const active=useRef<OfficialLoginRun|null>(null);
  const onConfirmedRef=useRef(onConfirmed);
  useLayoutEffect(()=>{onConfirmedRef.current=onConfirmed;},[onConfirmed]);

  const stop=useCallback(()=>{
    const run=active.current;
    active.current=null;
    if(run?.timer!==undefined)window.clearTimeout(run.timer);
    if(run?.attemptId)discardOfficialAttempt(run.attemptId);
  },[]);

  useLayoutEffect(()=>{
    setView(previous=>enabled&&previous.phase==="confirmed"&&
      (ownerUid===undefined||previous.uid===undefined||previous.uid===ownerUid)
      ?previous:{phase:"idle"});
    return stop;
  },[enabled,ownerUid,stop]);

  const cancel=()=>{
    stop();
    setView({phase:"closed"});
  };

  const start=async()=>{
    if(!enabled||active.current)return;
    const run:OfficialLoginRun={};
    active.current=run;
    setView({phase:"opening"});
    try{
      const reply=await xuexitongOfficialLoginOpen();
      const attemptId=reply?.attempt_id;
      if(typeof attemptId!=="string"||!attemptId.trim())throw new Error("INVALID_IPC_RESPONSE");
      // If we left during open, this is the first time we can cancel the window.
      if(active.current!==run){discardOfficialAttempt(attemptId);return;}
      run.attemptId=attemptId;
      setView({phase:"pending"});

      const tick=async()=>{
        run.timer=undefined;
        if(active.current!==run)return;
        try{
          const poll=await xuexitongOfficialLoginPoll(attemptId);
          if(active.current!==run)return;
          if(poll?.state==="pending"){
            if(poll.stage==="scanned")setView({phase:"pending",hint:"已检测到扫码，正在确认学习通会话…"});
            run.timer=window.setTimeout(()=>void tick(),OFFICIAL_LOGIN_POLL_MS);
          }else if(poll?.state==="confirmed"){
            active.current=null;
            const account=poll.account??null;
            setView({phase:"confirmed",uid:account?.uid});
            onConfirmedRef.current(account);
          }else if(poll?.state==="closed"){
            active.current=null;
            setView({phase:"closed"});
          }else throw new Error("INVALID_IPC_RESPONSE");
        }catch(error){
          if(active.current!==run)return;
          stop();
          setView({phase:"error",message:officialLoginError(error,
            "无法确认登录状态，请重新打开官方登录窗口或导入 Cookie。")});
        }
      };
      run.timer=window.setTimeout(()=>void tick(),OFFICIAL_LOGIN_POLL_MS);
    }catch(error){
      if(active.current!==run)return;
      stop();
      setView({phase:"error",message:officialLoginError(error,"无法打开官方登录窗口，请重试或导入 Cookie。")});
    }
  };
  return {view,start,stop,cancel};
}

type EmbeddedQrView={phase:"idle"|"starting"|"pending"|"confirmed"|"expired"|"error";image:string;attemptId:string;account?:XuexitongSessionAccount;message?:string};
type EmbeddedQrRun={attemptId?:string;timer?:number};
const EMBEDDED_QR_POLL_MS=1500;
function qrImageSource(image:string){
  if(!image)return "";
  return image.startsWith("data:image/")?image:`data:image/png;base64,${image}`;
}
function useEmbeddedQrLogin(enabled:boolean,onConfirmed:(account:XuexitongSessionAccount|null)=>void){
  const [view,setView]=useState<EmbeddedQrView>({phase:"idle",image:"",attemptId:""});
  const active=useRef<EmbeddedQrRun|null>(null);
  const callback=useRef(onConfirmed);
  useLayoutEffect(()=>{callback.current=onConfirmed;},[onConfirmed]);
  const stop=useCallback(()=>{
    const run=active.current;
    active.current=null;
    if(run?.timer!==undefined)window.clearTimeout(run.timer);
    if(run?.attemptId)void xuexitongQrCancel(run.attemptId).catch(()=>{});
  },[]);
  useEffect(()=>{
    if(!enabled){stop();setView({phase:"idle",image:"",attemptId:""});}
    return stop;
  },[enabled,stop]);
  const start=useCallback(async()=>{
    if(!enabled||active.current)return;
    const run:EmbeddedQrRun={};
    active.current=run;
    setView({phase:"starting",image:"",attemptId:""});
    try{
      const reply=await xuexitongQrStart();
      if(active.current!==run){if(reply?.attempt_id)void xuexitongQrCancel(reply.attempt_id).catch(()=>{});return;}
      if(!reply?.attempt_id||!reply.image)throw new Error("XUEXITONG_QR_UNAVAILABLE");
      run.attemptId=reply.attempt_id;
      setView({phase:"pending",image:reply.image,attemptId:reply.attempt_id});
      const tick=async()=>{
        run.timer=undefined;
        if(active.current!==run||!run.attemptId)return;
        try{
          const next:XuexitongQrReply=await xuexitongQrPoll(run.attemptId);
          if(active.current!==run)return;
          if(next.state==="pending"){
            setView(previous=>({...previous,phase:"pending",image:next.image||previous.image}));
            run.timer=window.setTimeout(()=>void tick(),EMBEDDED_QR_POLL_MS);
          }else if(next.state==="confirmed"){
            active.current=null;
            setView({phase:"confirmed",image:"",attemptId:run.attemptId,account:next.account});
            callback.current(next.account??null);
          }else{
            active.current=null;
            setView({phase:"expired",image:"",attemptId:run.attemptId});
          }
        }catch(error){
          if(active.current!==run)return;
          stop();
          setView({phase:"error",image:"",attemptId:"",message:friendlyBridgeError(error)});
        }
      };
      run.timer=window.setTimeout(()=>void tick(),EMBEDDED_QR_POLL_MS);
    }catch(error){
      if(active.current!==run)return;
      stop();
      setView({phase:"error",image:"",attemptId:"",message:friendlyBridgeError(error)});
    }
  },[enabled,stop]);
  return {view,start,stop};
}

export function XuexitongOfficialLoginControls({desktop,login,onAccountConfirmed}:{
  desktop:boolean;login:ReturnType<typeof useXuexitongOfficialLogin>;
  onAccountConfirmed?:(account:XuexitongSessionAccount|null)=>void;
}){
  const [method,setMethod]=useState<"qr"|"password">("qr");
  const [phone,setPhone]=useState("");
  const [password,setPassword]=useState("");
  const [showPassword,setShowPassword]=useState(false);
  const [remember,setRemember]=useState(false);
  const [passwordBusy,setPasswordBusy]=useState(false);
  const [passwordMessage,setPasswordMessage]=useState("");
  const accountChanged=useCallback((account:XuexitongSessionAccount|null)=>{
    if(account)setPasswordMessage("已登录 "+(account.display_name||"学习通账号"));
    onAccountConfirmed?.(account);
  },[onAccountConfirmed]);
  const {view,start,cancel}=login;
  const [qrFallbackMessage,setQrFallbackMessage]=useState("");
  const fallbackStarted=useRef(false);
  const openNativeFallback=useCallback(()=>{
    if(!desktop||fallbackStarted.current)return;
    fallbackStarted.current=true;
    setQrFallbackMessage("内嵌二维码暂时不可用，已打开学习通官方登录窗口。请在该窗口扫码确认。");
    void start();
  },[desktop,start]);
  const qr=useEmbeddedQrLogin(desktop&&method==="qr",accountChanged);
  useEffect(()=>{
    if(qr.view.phase==="error")openNativeFallback();
  },[openNativeFallback,qr.view.phase]);
  const submitPassword=async()=>{
    if(!desktop||passwordBusy||!phone.trim()||!password)return;
    setPasswordBusy(true);setPasswordMessage("");
    try{
      const account=await xuexitongSessionLogin(phone.trim(),password,remember);
      accountChanged(account);
    }catch(error){setPasswordMessage(friendlyBridgeError(error));}
    finally{setPasswordBusy(false);setPassword("");}
  };
  const qrBusy=qr.view.phase==="starting"||qr.view.phase==="pending";
  const nativeBusy=view.phase==="pending"||view.phase==="opening";
  return <div className="sf-official-login sf-embedded-login">
    <div className="sf-login-intro">
      <div><strong>学习通账号登录</strong><span>登录、二维码和账号状态都在当前窗口完成</span></div>
      <span className="sf-login-safe"><KeyRound size={13}/>密码只在本机处理</span>
    </div>
    <div className="sf-login-methods" role="tablist" aria-label="学习通登录方式">
      <button type="button" role="tab" aria-selected={method==="qr"} className={method==="qr"?"active":""}
        onClick={()=>{cancel();setMethod("qr");}}>扫码登录</button>
      <button type="button" role="tab" aria-selected={method==="password"} className={method==="password"?"active":""}
        onClick={()=>{qr.stop();setMethod("password");}}>账号密码</button>
    </div>
    {method==="qr"?<div className="sf-embedded-qr" aria-label="学习通二维码登录">
      <div className="sf-embedded-qr-image">
        {qr.view.image?<img src={qrImageSource(qr.view.image)} alt="学习通扫码登录二维码"/>:
          <div className="sf-embedded-qr-placeholder"><QrCode size={34}/><span>{qr.view.phase==="starting"?"正在生成二维码…":qr.view.phase==="expired"?"二维码已失效，请刷新":qr.view.phase==="confirmed"?"登录已确认":"点击下方按钮生成二维码"}</span></div>}
      </div>
      <p className="sf-login-feedback" role="status">
        {!desktop?"请在 prismxxt Windows 桌面版登录。":(qrFallbackMessage||
          (qr.view.phase==="pending"?"请使用学习通 APP 扫码，扫码后会自动确认。":
           qr.view.phase==="confirmed"?"学习通登录成功。":
           qr.view.phase==="error"?qr.view.message:"在当前窗口使用扫码或手机号登录，二维码失效后可重新生成。"))}
      </p>
      <div className="actions">
        <button type="button" disabled={!desktop||qrBusy} onClick={()=>void qr.start()}><QrCode size={14}/>{qr.view.phase==="expired"?"刷新二维码":"显示二维码"}</button>
        {qr.view.phase==="error"&&<button type="button" className="secondary" disabled={!desktop||nativeBusy} onClick={openNativeFallback}>打开官方登录窗口</button>}
        {qrBusy&&<button type="button" className="secondary" onClick={qr.stop}>取消扫码</button>}
      </div>
    </div>:<form className="sf-embedded-password" onSubmit={event=>{event.preventDefault();void submitPassword();}}>
      <label className="sf-login-field"><span>账号名 / 手机号</span><input type="text" autoComplete="username" value={phone}
        onChange={event=>setPhone(event.target.value)} placeholder="输入学习通手机号或超星号" disabled={!desktop||passwordBusy}/></label>
      <label className="sf-login-field"><span>学习通密码</span><span className="sf-password-input"><input type={showPassword?"text":"password"} autoComplete="current-password"
        value={password} onChange={event=>setPassword(event.target.value)} placeholder="密码不会写入日志" disabled={!desktop||passwordBusy}/>
        <button type="button" className="sf-password-toggle" aria-label={showPassword?"隐藏密码":"显示密码"} onClick={()=>setShowPassword(value=>!value)}>{showPassword?<EyeOff size={15}/>:<Eye size={15}/>}</button></span></label>
      <label className="sf-remember-line"><input type="checkbox" checked={remember} onChange={event=>setRemember(event.target.checked)} disabled={!desktop||passwordBusy}/><span>使用 Windows 安全存储记住账号</span></label>
      <p className="sf-login-feedback" role="status">{passwordMessage||"账号密码只在本机内存中处理，登录后会清空密码输入。"}</p>
      <div className="actions"><button type="submit" disabled={!desktop||passwordBusy||!phone.trim()||!password}>{passwordBusy?"正在登录…":"登录学习通"}</button></div>
    </form>}
    <details className="sf-login-native-fallback"><summary>官方网页备用登录</summary>
      <p className="sf-login-feedback" role="status">{!desktop?"请在 prismxxt Windows 桌面版登录。":view.phase==="opening"?"正在打开官方登录窗口…":view.phase==="pending"?(view.hint||"请在官方窗口内完成登录。"):view.phase==="confirmed"?"学习通登录成功。":view.phase==="closed"?"本次登录已结束。可以重新打开官方登录窗口。":view.phase==="error"?view.message:"需要时可打开学习通官方页面完成登录。"}</p>
      <div className="actions"><button type="button" className="secondary" disabled={!desktop||nativeBusy} onClick={()=>void start()}>打开官方登录</button>{nativeBusy&&<button type="button" className="secondary" onClick={cancel}>取消登录</button>}</div>
    </details>
  </div>;
}

export function XuexitongCookieImport({desktop,onConnected,onBusyChange}:{
  desktop:boolean;onConnected:()=>void;onBusyChange?:(busy:boolean)=>void;
}){
  const formId=useId();
  const [cookie,setCookie]=useState("");
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const action=useRef<symbol|null>(null);
  const callbacks=useRef({onConnected,onBusyChange});
  useLayoutEffect(()=>{callbacks.current={onConnected,onBusyChange};},[onConnected,onBusyChange]);
  useLayoutEffect(()=>{
    if(!desktop){setCookie("");setBusy(false);setMessage("");callbacks.current.onBusyChange?.(false);}
    return ()=>{action.current=null;};
  },[desktop]);

  const saveSession=async(clear=false)=>{
    if(!desktop||action.current||(!clear&&!cookie.trim()))return;
    const token=Symbol();
    action.current=token;
    setBusy(true);callbacks.current.onBusyChange?.(true);
    setMessage(clear?"正在清除会话…":"正在保存会话…");
    try{
      if(clear)await request<{cleared:boolean}>({operation:"xuexitong.session.clear"});
      else await request<{saved:boolean}>({operation:"xuexitong.session.configure",cookie:cookie.trim()});
      if(action.current!==token)return;
      setCookie("");
      setMessage(clear?"已清除本机学习通会话。":"会话已保存，正在检查连接。");
      callbacks.current.onConnected();
    }catch(error){
      if(action.current===token)setMessage(friendlyBridgeError(error));
    }finally{
      if(action.current===token){
        action.current=null;
        setBusy(false);callbacks.current.onBusyChange?.(false);
      }
    }
  };

  return <div className="sf-account-cookie">
    {!desktop&&<p className="sf-muted">请在prismxxt 桌面版导入 Cookie。</p>}
    <form className="sf-login-form" onSubmit={event=>{event.preventDefault();void saveSession();}}>
      <label className="sf-login-field" htmlFor={formId+"-cookie"}><span>学习通 Cookie</span>
        <input id={formId+"-cookie"} type="password" autoComplete="off" spellCheck={false}
          placeholder="粘贴本人有效的学习通 Cookie" value={cookie}
          onChange={event=>setCookie(event.target.value)} disabled={!desktop||busy}/>
      </label>
      <div className="actions">
        <button type="submit" disabled={!desktop||busy||!cookie.trim()}>保存登录会话</button>
        <button type="button" className="secondary" disabled={!desktop||busy} onClick={()=>void saveSession(true)}>
          退出并清除
        </button>
      </div>
    </form>
    <p className="sf-login-feedback" role="status">{message}</p>
  </div>;
}

export function XuexitongLoginPanel({desktop,onConnected}:{desktop:boolean;onConnected:()=>void}){
  const [mode,setMode]=useState<"official"|"cookie">("official");
  const [busy,setBusy]=useState(false);
  const [account,setAccount]=useState<XuexitongSessionAccount|null>(null);
  const [accountError,setAccountError]=useState("");
  const [accountRevision,refreshAccount]=useState(0);
  useEffect(()=>{
    if(!desktop)return;
    let live=true;
    void xuexitongSessionAccount().then(next=>{
      if(live){setAccount(next);setAccountError("");}
    }).catch(error=>{if(live)setAccountError(friendlyBridgeError(error));});
    return ()=>{live=false;};
  },[desktop,accountRevision]);
  const accountChanged=(next:XuexitongSessionAccount|null)=>{
    setAccount(next);
    refreshAccount(revision=>revision+1);
    onConnected();
  };
  const login=useXuexitongOfficialLogin(desktop&&mode==="official",accountChanged);
  const switchMode=(next:typeof mode)=>{
    if(next===mode||busy)return;
    login.stop();
    setMode(next);
  };
  return <div className="sf-platform-settings-view" aria-label="学习通账号与连接">
    <p className="sf-muted" role="status">
      {desktop&&account?.connected?"已连接学习通。":"未连接学习通。"}{desktop&&account?.remembered?" 本机已记住账号。":""}
    </p>
    {desktop&&accountError&&<p className="sf-muted">{accountError}</p>}
    <div className="sf-login-tabs" role="group" aria-label="登录方式">
      <button type="button" aria-pressed={mode==="official"}
        className={"sf-login-tab"+(mode==="official"?" active":"")} disabled={busy}
        onClick={()=>switchMode("official")}>官方登录</button>
      <button type="button" aria-pressed={mode==="cookie"}
        className={"sf-login-tab"+(mode==="cookie"?" active":"")} disabled={busy}
        onClick={()=>switchMode("cookie")}>导入 Cookie</button>
    </div>
    {mode==="official"?<XuexitongOfficialLoginControls desktop={desktop} login={login} onAccountConfirmed={accountChanged}/>
      :<XuexitongCookieImport desktop={desktop} onConnected={()=>accountChanged(null)} onBusyChange={setBusy}/>}
  </div>;
}

export function XuexitongSettingsPanel({desktop,onDraftChange}:{
  desktop:boolean;
  onDraftChange?:(state:{dirty:boolean;saving:boolean})=>void;
}){
  const [settings,setSettings]=useState<XuexitongSettings>(initialSettings);
  const [baseline,setBaseline]=useState<XuexitongSettings|null>(null);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [loaded,setLoaded]=useState(false);
  const dirty=baseline!==null&&JSON.stringify(settings)!==JSON.stringify(baseline);
  useEffect(()=>{onDraftChange?.({dirty,saving:busy});},[dirty,busy,onDraftChange]);

  useEffect(()=>{
    if(!desktop)return;
    let live=true;
    void request<XuexitongSettings>({operation:"xuexitong.settings.get"})
      .then(result=>{if(live){setSettings(result);setBaseline(result);setLoaded(true);}})
      .catch(error=>{if(live)setNotice(friendlyBridgeError(error));});
    return ()=>{live=false;};
  },[desktop]);

  const save=async()=>{
    if(!desktop||busy||!loaded)return;
    setBusy(true);setNotice("");
    try{
      const saved=await request<XuexitongSettings>({operation:"xuexitong.settings.save",settings});
      const confirmed=await request<XuexitongSettings>({operation:"xuexitong.settings.get"});
      if(JSON.stringify(confirmed)!==JSON.stringify(saved))throw new Error("XUEXITONG_SETTINGS_VERIFY_FAILED");
      setSettings(confirmed);setBaseline(confirmed);
      setNotice("参数预设已保存在本机，后续课程任务会读取这些默认参数。");
    }catch(error){setNotice(friendlyBridgeError(error));}
    finally{setBusy(false);}
  };
  return <section className="sf-platform-settings-view" aria-label="学习通参数预设">
    <p className="sf-muted">保存本机任务参数预设；课程工作台启动任务时也会同步保存速度与并发。</p>
    <div className="sf-settings-line">
      <label htmlFor="xxt-speed">播放速度预设</label>
      <select id="xxt-speed" disabled={!desktop||!loaded||busy}
        value={settings.playback_speed}
        onChange={e=>setSettings(previous=>({...previous,playback_speed:Number(e.target.value)}))}>
        <option value={1}>1×</option><option value={1.25}>1.25×</option>
        <option value={1.5}>1.5×</option><option value={2}>2×</option>
      </select>
    </div>
    <div className="sf-settings-line">
      <label htmlFor="xxt-concurrency">独立章节并发预设</label>
      <select id="xxt-concurrency" disabled={!desktop||!loaded||busy}
        value={settings.concurrency}
        onChange={e=>setSettings(previous=>({...previous,concurrency:Number(e.target.value)}))}>
        <option value={1}>1</option><option value={2}>2</option>
        <option value={3}>3</option><option value={4}>4</option>
      </select>
    </div>
    <label className="sf-settings-line">
      <span>跳过服务器确认已完成的任务</span>
      <input type="checkbox" disabled={!desktop||!loaded||busy}
        checked={settings.skip_completed}
        onChange={e=>setSettings(previous=>({...previous,skip_completed:e.target.checked}))}/>
    </label>
    <label className="sf-settings-line">
      <span>任务结束后核验</span>
      <input type="checkbox" disabled={!desktop||!loaded||busy}
        checked={settings.verify_after_run}
        onChange={e=>setSettings(previous=>({...previous,verify_after_run:e.target.checked}))}/>
    </label>
    {dirty&&<p className="sf-muted" role="status">存在尚未保存的修改。</p>}
    <div className="actions">
      <button type="button" disabled={!desktop||!loaded||busy} onClick={()=>void save()}>
        {busy?"保存中…":"保存参数预设"}
      </button>
    </div>
    {notice&&<p role="status">{notice}</p>}
  </section>;
}

export function XuexitongCourseDetailPanel({course,desktop}:{
  course:Course;desktop:boolean;
}){
  const [chapters,setChapters]=useState<Chapter[]>([]);
  const [loading,setLoading]=useState(desktop);
  const [message,setMessage]=useState("");
  const [chapterError,setChapterError]=useState("");
  const [revision,setRevision]=useState(0);
  const [expanded,setExpanded]=useState<string|null>(null);
  const [taskLoading,setTaskLoading]=useState(false);
  const [tasks,setTasks]=useState<XuexitongTaskItem[]>([]);
  const [taskError,setTaskError]=useState("");
  const [pending,setPending]=useState<PendingResult|null>(null);
  const [pendingBusy,setPendingBusy]=useState(false);
  const [pendingError,setPendingError]=useState("");
  const [chapterSearch,setChapterSearch]=useState("");
  const [chapterFilter,setChapterFilter]=useState<ChapterFilter>("all");
  const [taskSearch,setTaskSearch]=useState("");
  const [taskFilter,setTaskFilter]=useState<TaskFilter>("all");
  const [taskCompletion,setTaskCompletion]=useState<CompletionFilter>("all");
  // 单元默认全部折叠：只有用户点开的单元才记录为 true。
  const [expandedUnits,setExpandedUnits]=useState<Record<string,boolean>>({});
  const taskCache=useRef(new Map<string,{items:XuexitongTaskItem[];readAt:number}>());
  useEffect(()=>{
    taskCache.current.clear();
    setChapterSearch("");
    setChapterFilter("all");
    setExpandedUnits({});
  },[course.course_id]);

  const probePending=useCallback(async()=>{
    if(!desktop||pendingBusy)return;
    setPendingBusy(true);setPendingError("");setPending(null);
    try{
      const result=await request<unknown>({operation:"xuexitong.course.pending",course_id:course.course_id});
      if(!isXuexitongPendingScan(result))throw new Error("INVALID_IPC_RESPONSE");
      const {tasks:sample}=result as XuexitongPendingScan&{tasks?:PendingTask[]};
      const samples=Array.isArray(sample)?sample.filter(task=>task&&typeof task.id==="string"
        &&typeof task.type==="string"&&typeof task.title==="string"
        &&(task.chapter_title===undefined||typeof task.chapter_title==="string")):[];
      setPending({...result,tasks:samples});
    }catch(error){setPendingError(friendlyBridgeError(error));}
    finally{setPendingBusy(false);}
  },[desktop,pendingBusy,course.course_id]);
  const overview=chapterOverview(chapters);
  const visibleChapters=filterXuexitongChapters(chapters,chapterSearch,chapterFilter);
  const visibleTasks=filterXuexitongTasks(tasks,taskSearch,taskFilter,taskCompletion);
  const chapterGroups=visibleChapters.reduce<{unit:string;items:Chapter[]}[]>((groups,entry)=>{
    const unit=(entry.unit??"").trim();
    const last=groups[groups.length-1];
    if(!last||last.unit!==unit)groups.push({unit,items:[entry]});
    else last.items.push(entry);
    return groups;
  },[]);

  useEffect(()=>{
    if(!desktop){setLoading(false);return;}
    let live=true;
    setLoading(true);setMessage("");setChapterError("");
    setChapters([]);
    setExpandedUnits({});
    taskCache.current.clear();
    setExpanded(null);setTasks([]);setTaskError("");
    void request<Chapter[]>({operation:"xuexitong.chapters.list",course_id:course.course_id})
      .then(list=>{
        if(!live)return;
        if(!Array.isArray(list))throw Error("INVALID_IPC_RESPONSE");
        setChapters(list);
        if(!list.length)setMessage("当前课程未返回可读取的章节。");
      }).catch(error=>{if(live)setChapterError(friendlyBridgeError(error));})
      .finally(()=>{if(live)setLoading(false);});
    return ()=>{live=false;};
  },[desktop,course.course_id,revision]);

  useEffect(()=>{
    if(!desktop||expanded===null){setTaskLoading(false);return;}
    let live=true;
    const key=course.course_id+":"+expanded;
    const cached=taskCache.current.get(key);
    setTaskError("");
    if(cached&&Date.now()-cached.readAt<120000){
      setTasks(cached.items);setTaskLoading(false);
      return;
    }
    setTasks([]);setTaskLoading(true);
    void request<XuexitongTaskItem[]>({
      operation:"xuexitong.chapter.tasks",course_id:course.course_id,chapter_id:expanded
    }).then(items=>{
      if(!live)return;
      if(!Array.isArray(items))throw Error("INVALID_IPC_RESPONSE");
      taskCache.current.set(key,{items,readAt:Date.now()});
      setTasks(items);
    }).catch(error=>{if(live)setTaskError(friendlyBridgeError(error));})
      .finally(()=>{if(live)setTaskLoading(false);});
    return ()=>{live=false;};
  },[desktop,course.course_id,expanded,revision]);

  const refresh=()=>{
    setLoading(true);setExpanded(null);setTasks([]);setTaskError("");
    setChapterError("");taskCache.current.clear();setRevision(value=>value+1);
  };
  return <section aria-label="学习通章节与任务点" className="sf-xxt-catalog">
    <div className="sf-xxt-heading">
      <div className="sf-xxt-heading-copy">
        <h3>章节与任务点</h3>
        <p className="sf-muted">
          {loading?"正在读取章节…":chapterError?"章节读取失败":!desktop?"请在 Windows 桌面版读取":`共 ${overview.total} 章 · 完成 ${overview.completed} · 待学习 ${overview.pending}${overview.locked>0?` · 未解锁 ${overview.locked}`:""}`}
        </p>
      </div>
      <div className="sf-xxt-heading-actions">
        <button type="button" className="sf-xxt-icon-button" title="刷新章节" aria-label="刷新章节"
          disabled={!desktop||loading} onClick={refresh}>
          <RefreshCw size={14} className={loading?"sf-xxt-spin":undefined} aria-hidden="true"/>
        </button>
        <button type="button" className="sf-xxt-icon-button" title="探测未完成任务点" aria-label="探测未完成任务点"
          disabled={!desktop||pendingBusy} onClick={()=>void probePending()}>
          {pendingBusy?<span className="sf-xxt-spin-dot" aria-hidden="true"/>:<ScanSearch size={14} aria-hidden="true"/>}
        </button>
      </div>
    </div>
    {pendingError&&<p role="alert">{pendingError}</p>}
    {pending&&<div className="sf-xxt-pending" role="status">
      <strong>{pending.source==="course_counter"?`平台剩余 ${pending.pending} 个任务点`:
        pending.pending>0?`已确认至少 ${pending.pending} 个未完成任务点`:"剩余任务点总数未知"}</strong>
      <p className="sf-muted">
        {pending.source==="course_counter"?"来源：学习通课程统计":<>
          已检查 {pending.checked_chapters} / {pending.pending_chapters} 个可读取的待学习章节
          {pending.errors>0?` · ${pending.errors} 个章节读取失败`:""}
          {pending.pending>0?" · 课程总数待核实":""}
        </>}
      </p>
      {pending.tasks.length>0&&<ul className="sf-xxt-pending-list">
        {pending.tasks.slice(0,6).map(task=><li key={task.chapter_title+":"+task.id}>
          <span className={"sf-xxt-state pending"}>{taskLabels[task.type]??task.type}</span>
          <span>{task.title||task.id}</span>
          {task.chapter_title&&<em className="sf-muted">{task.chapter_title}</em>}
        </li>)}
      </ul>}
    </div>}
    {!desktop?<p role="status" className="sf-muted">请在 Windows 桌面版读取真实章节。</p>
      :<>
        <div className="sf-xxt-filters" role="group" aria-label="章节筛选">
          <label className="sf-xxt-search"><span className="sf-sr-only">搜索章节</span>
            <input type="search" value={chapterSearch} placeholder="搜索章节" aria-label="搜索章节"
              onChange={event=>setChapterSearch(event.target.value)}/>
          </label>
          <label className="sf-xxt-select"><span className="sf-sr-only">章节状态</span>
            <select aria-label="章节状态" value={chapterFilter}
              onChange={event=>setChapterFilter(event.target.value as ChapterFilter)}>
              <option value="all">全部</option>
              <option value="pending">待学习</option>
              <option value="completed">已完成</option>
              <option value="locked">未解锁</option>
            </select>
          </label>
        </div>
        {loading&&<p role="status" className="sf-muted">正在读取真实章节…</p>}
        {chapterError&&<p role="alert">{chapterError}</p>}
        {!loading&&!chapterError&&message&&<p role="status" className="sf-muted">{message}</p>}
        {!loading&&chapters.length>0&&visibleChapters.length===0&&
          <p className="sf-muted" role="status">没有符合当前筛选条件的章节。</p>}
        <div className="sf-xxt-chapters">
          {chapterGroups.map((group,groupIndex)=>{
            const unitNo=chapterGroups
              .filter((entry,index)=>index<=groupIndex&&entry.unit).length;
            const unitKey=group.items[0].id;
            const collapsed=!expandedUnits[unitKey];
            return <Fragment key={"unit-"+groupIndex}>
              {group.unit&&<button type="button" className="sf-xxt-unit"
                aria-expanded={!collapsed}
                aria-label={group.unit+"："+(collapsed?"展开小节":"折叠小节")}
                onClick={()=>setExpandedUnits(current=>({...current,[unitKey]:!current[unitKey]}))}>
                <ChevronRight size={13} className="sf-xxt-unit-chevron" aria-hidden="true"/>
                <span className="sf-xxt-unit-no" aria-hidden="true">{unitNo}</span>
                <strong title={group.unit}>{group.unit}</strong>
                <em>{group.items.filter(entry=>entry.completed).length}/{group.items.length} 节</em>
              </button>}
              {!collapsed&&group.items.map(item=>{
              const open=expanded===item.id;
              return <article key={item.id} className={"sf-xxt-chapter"+(group.unit?" is-child":"")+(open?" is-open":"")}>
              <button type="button" className="sf-xxt-chapter-toggle"
                disabled={!desktop||loading||item.locked}
                aria-expanded={open}
                aria-label={item.title+"："+(open?"收起任务点":"查看任务点")}
                onClick={()=>{
                  const next=open?null:item.id;
                  setTasks([]);setTaskError("");setTaskLoading(next!==null);setExpanded(next);
                  setTaskSearch("");setTaskFilter("all");setTaskCompletion("all");
                }}>
                <ChevronRight size={14} className="sf-xxt-chevron" aria-hidden="true"/>
                <strong title={item.title+" · ID: "+item.id}>{item.title}</strong>
                <span className={"sf-xxt-state "+(item.locked?"locked":item.completed?"completed":"pending")}>
                  {item.locked?<Lock size={11} aria-hidden="true"/>
                    :item.completed?<CheckCircle2 size={12} aria-hidden="true"/>
                    :<Circle size={11} aria-hidden="true"/>}
                  {item.locked?"未解锁":item.completed?"已完成":"待学习"}
                </span>
              </button>
              {open&&<div className="sf-xxt-task-panel" aria-label={item.title+"的任务点"}>
                <label className="sf-xxt-search"><span className="sf-sr-only">搜索任务</span>
                  <input type="search" value={taskSearch} placeholder="搜索本章任务" aria-label="搜索任务"
                    onChange={event=>setTaskSearch(event.target.value)}/>
                </label>
                <div className="sf-xxt-task-filters">
                  <label className="sf-xxt-select"><span className="sf-sr-only">任务类型</span>
                    <select aria-label="任务类型" value={taskFilter}
                      onChange={event=>setTaskFilter(event.target.value as TaskFilter)}>
                      <option value="all">全部类型</option><option value="video">视频</option>
                      <option value="audio">音频</option><option value="document">文档</option>
                      <option value="workid">测验</option><option value="practice">练习</option>
                      <option value="read">阅读</option>
                      <option value="live">直播</option><option value="flash">交互课件</option>
                      <option value="other">其他</option>
                    </select>
                  </label>
                  <label className="sf-xxt-select"><span className="sf-sr-only">任务状态</span>
                    <select aria-label="任务状态" value={taskCompletion}
                      onChange={event=>setTaskCompletion(event.target.value as CompletionFilter)}>
                      <option value="all">全部状态</option><option value="pending">未完成</option>
                      <option value="completed">已完成</option><option value="unknown">待核验</option>
                    </select>
                  </label>
                </div>
                {taskLoading&&<p role="status" className="sf-muted">读取本章节任务点…</p>}
                {taskError&&<p role="alert">{taskError}</p>}
                {!taskLoading&&!taskError&&
                  <p className="sf-xxt-task-summary">{visibleTasks.length}/{tasks.length} 项任务
                    {tasks.length>0?" · 已完成 "+tasks.filter(task=>task.completed===true).length+" · 待核验 "+tasks.filter(task=>task.completed===null).length:""}
                  </p>}
                {!taskLoading&&!taskError&&visibleTasks.length===0&&
                  <p className="sf-muted" role="status">
                    {tasks.length===0?"本章节未返回可识别的任务点。":"没有符合筛选条件的任务。"}
                  </p>}
                <ul className="sf-xxt-task-list">
                  {!taskLoading&&!taskError&&visibleTasks.map(task=><li key={task.id} className="sf-xxt-task-item">
                    <span className="sf-xxt-task-type">{taskLabels[task.type]??"其他"}</span>
                    <strong title={task.title}>{task.title}</strong>
                    {task.completed===true
                      ?<span className="sf-xxt-task-status completed" title="已标记完成">
                        <CheckCircle2 size={15} aria-hidden="true"/><span className="sf-sr-only">已标记完成</span>
                      </span>
                      :task.completed===false
                        ?<span className="sf-xxt-task-status pending" title="未完成">
                          <Circle size={15} aria-hidden="true"/><span className="sf-sr-only">未完成</span>
                        </span>
                        :<span className="sf-xxt-task-status unknown" title="待核验">
                          <CircleDashed size={14} aria-hidden="true"/>待核验
                        </span>}
                  </li>)}
                </ul>
              </div>}
              </article>
              ;})}
            </Fragment>;
          })}
        </div>
        <details className="sf-technical-note"><summary>数据口径</summary><p className="sf-muted sf-xxt-evidence-note">章节与任务状态来自学习通页面返回的标记，不等于官方课程总进度。</p></details>
      </>}
  </section>;
}
