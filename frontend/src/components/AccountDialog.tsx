import {useCallback,useEffect,useId,useLayoutEffect,useRef,useState,type KeyboardEvent} from "react";
import {createPortal} from "react-dom";
import {BookOpen,Cookie,ShieldCheck,X} from "lucide-react";
import type {XuexitongSessionAccount} from "../bridge";
import {acquireModalScrollLock,trapDialogTab} from "../ui/modalInteraction";
import {useXuexitongOfficialLogin,XuexitongCookieImport,XuexitongOfficialLoginControls} from "./XuexitongPanels";
import "./AccountDialog.css";

type Tab="official"|"cookie";

export function AccountDialog({open,dark,desktop,account,onClose,onChanged,onEnterCourses}:{
  open:boolean;dark:boolean;desktop:boolean;account:XuexitongSessionAccount|null;
  onClose:()=>void;onChanged:(account:XuexitongSessionAccount|null)=>void;
  onEnterCourses?:()=>void;
}){
  const titleId=useId();
  const tabsId=useId();
  const [tab,setTab]=useState<Tab>("official");
  const [failedAvatar,setFailedAvatar]=useState("");
  const [accountBusy,setAccountBusy]=useState(false);
  const connected=account?.connected===true;
  const login=useXuexitongOfficialLogin(open&&desktop&&tab==="official",onChanged,connected?account.uid:"");
  const stopLogin=login.stop;
  const officialTabRef=useRef<HTMLButtonElement>(null);
  const cookieTabRef=useRef<HTMLButtonElement>(null);
  const panelRef=useRef<HTMLDivElement>(null);
  const closeRef=useRef<HTMLButtonElement>(null);
  const openerRef=useRef<HTMLElement|null>(null);

  const close=useCallback(()=>{stopLogin();onClose();},[stopLogin,onClose]);

  useEffect(()=>{
    if(!open)return;
    openerRef.current=document.activeElement instanceof HTMLElement?document.activeElement:null;
    const release=acquireModalScrollLock();
    const frame=window.requestAnimationFrame(()=>closeRef.current?.focus());
    const onKey=(event:globalThis.KeyboardEvent)=>{
      if(event.key==="Escape"){
        event.preventDefault();
        close();
      }
    };
    window.addEventListener("keydown",onKey);
    return ()=>{
      window.cancelAnimationFrame(frame);
      window.removeEventListener("keydown",onKey);
      if(release()&&openerRef.current?.isConnected)openerRef.current.focus();
    };
  },[open,close]);

  useLayoutEffect(()=>{
    if(!open){setTab("official");setFailedAvatar("");setAccountBusy(false);}
  },[open]);

  const switchTab=(next:Tab)=>{
    if(next===tab||accountBusy)return;
    stopLogin();
    setTab(next);
  };

  if(!open)return null;

  const name=(connected?account.display_name||"":"").trim();
  const source=connected?account.avatar_url||"":"";
  const avatarKey=source?JSON.stringify([account?.uid,source]):"";
  const avatar=avatarKey===failedAvatar?"":source;
  const initials=name?name.slice(-2):"";
  const tabId=(kind:Tab)=>tabsId+"-"+kind;
  const paneId=tabId(tab)+"-pane";

  return createPortal(
    <div className={"sf-account-overlay"+(dark?" dark":"")}
      onMouseDown={event=>{if(event.target===event.currentTarget)close();}}>
      <div ref={panelRef} className="sf-account-dialog" role="dialog" aria-modal="true"
        aria-labelledby={titleId} tabIndex={-1}
        onKeyDown={(event:KeyboardEvent<HTMLElement>)=>trapDialogTab(event,panelRef.current)}>
        <header className="sf-account-head">
          <div className="sf-account-identity">
            <span className="sf-account-avatar" aria-hidden="true">
              {avatar?<img src={avatar} alt="" referrerPolicy="no-referrer"
                  onError={()=>setFailedAvatar(avatarKey)}/>
                :initials?<span className="sf-account-initials">{initials}</span>
                :<ShieldCheck size={20}/>}
            </span>
            <div>
              <strong id={titleId}>{name||"学习通账号"}</strong>
              <small>{connected?(account?.remembered?"已登录 · 本机记住账号":"已登录"):"未登录"}</small>
            </div>
          </div>
          <div className="sf-account-head-actions">
            {connected&&onEnterCourses&&
              <button type="button" className="sf-account-enter" onClick={()=>{stopLogin();onEnterCourses();}}>
                <BookOpen size={15}/>进入课程
              </button>}
            <button ref={closeRef} type="button" className="sf-account-close" onClick={close}
              aria-label="关闭账号窗口"><X size={17}/></button>
          </div>
        </header>

        <div className="sf-account-tabs" role="tablist" aria-label="登录方式" onKeyDown={event=>{
          if(accountBusy||!["ArrowLeft","ArrowRight","Home","End"].includes(event.key))return;
          event.preventDefault();
          const next=event.key==="Home"?"official":event.key==="End"?"cookie":tab==="official"?"cookie":"official";
          switchTab(next);
          (next==="official"?officialTabRef:cookieTabRef).current?.focus();
        }}>
          <button ref={officialTabRef} type="button" role="tab" id={tabId("official")} aria-selected={tab==="official"}
            aria-controls={tab==="official"?paneId:undefined} tabIndex={tab==="official"?0:-1} disabled={accountBusy}
            className={tab==="official"?"active":""} onClick={()=>switchTab("official")}>
            <ShieldCheck size={15} aria-hidden="true"/>官方登录
          </button>
          <button ref={cookieTabRef} type="button" role="tab" id={tabId("cookie")} aria-selected={tab==="cookie"}
            aria-controls={tab==="cookie"?paneId:undefined} tabIndex={tab==="cookie"?0:-1} disabled={accountBusy}
            className={tab==="cookie"?"active":""} onClick={()=>switchTab("cookie")}>
            <Cookie size={15} aria-hidden="true"/>导入 Cookie
          </button>
        </div>

        <section className="sf-account-pane" id={paneId} role="tabpanel" aria-labelledby={tabId(tab)}>
          {tab==="official"?<XuexitongOfficialLoginControls desktop={desktop} login={login} onAccountConfirmed={onChanged}/>
            :<XuexitongCookieImport desktop={desktop} onConnected={()=>onChanged(null)} onBusyChange={setAccountBusy}/>}
        </section>
      </div>
    </div>,
    document.body
  );
}
