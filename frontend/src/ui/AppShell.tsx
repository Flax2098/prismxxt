import type {ConnectionStatus} from "../types";
import type {PlatformProgressOverview} from "../presentation";
import {useEffect,useRef,useState,type KeyboardEvent,type ReactNode} from "react";
import {
  Activity,BookOpen,History,
  LayoutDashboard,Layers3,Moon,Minus,Maximize2,X,
  Check,ChevronDown,RefreshCw,Settings,Sparkles,Sun,ShieldCheck,Monitor
} from "lucide-react";
import type {LucideIcon} from "lucide-react";
import {getCurrentWindow} from "@tauri-apps/api/window";
import {invoke} from "@tauri-apps/api/core";
import type {XuexitongSessionAccount} from "../bridge";
import {AccountEntry} from "../components/AccountEntry";
import {NoticeBanner} from "./NoticeBanner";
import {PageSurface} from "./PageSurface";
import type {ThemeSkin} from "./useAppearance";
import {installGlassLighting} from "./glassLighting";
import "./foundation.css";
import "./liquidGlass.css";
import "./wallpaper.css";
import "./workspaceRefresh.css";
import "./accent.css";

export type Page="home"|"platform-xuexitong"|"records"|"logs";
const workspaceNavigation:{id:Page;label:string;icon:LucideIcon}[]=[
  {id:"home",label:"首页",icon:LayoutDashboard},
  {id:"platform-xuexitong",label:"学习通",icon:BookOpen},
  {id:"records",label:"学习记录",icon:History},
  {id:"logs",label:"日志中心",icon:Activity}
];
const titles:Record<Page,string>={
  home:"学习总览",
  "platform-xuexitong":"学习通",
  records:"学习记录",logs:"日志中心"
};

type CourseOption={id:string;title:string};

/**
 * 原生 <select> 的展开层由系统绘制，无法跟随深色 / 液态玻璃主题；
 * 这里用按钮 + 列表复刻选择行为，弹层完全继承主题变量。
 */
function CoursePicker({options,value,disabled,onSelect}:{
  options:CourseOption[];value:string;disabled:boolean;onSelect?:(id:string)=>void;
}){
  const [open,setOpen]=useState(false);
  const [active,setActive]=useState(0);
  const rootRef=useRef<HTMLDivElement|null>(null);
  const triggerRef=useRef<HTMLButtonElement|null>(null);
  const listRef=useRef<HTMLDivElement|null>(null);
  const entries=[{id:"",title:options.length?"全部课程 · "+options.length+" 门":"请先同步课程"},...options];
  const selectedIndex=Math.max(0,entries.findIndex(entry=>entry.id===value));
  const selected=entries[selectedIndex]??entries[0];

  useEffect(()=>{
    if(!open)return;
    setActive(selectedIndex);
    const onPointerDown=(event:PointerEvent)=>{
      if(rootRef.current&&!rootRef.current.contains(event.target as Node))setOpen(false);
    };
    document.addEventListener("pointerdown",onPointerDown);
    const frame=window.requestAnimationFrame(()=>listRef.current?.focus());
    return()=>{
      document.removeEventListener("pointerdown",onPointerDown);
      window.cancelAnimationFrame(frame);
    };
  },[open,selectedIndex]);

  const commit=(index:number)=>{
    const entry=entries[index];
    if(!entry)return;
    setOpen(false);
    triggerRef.current?.focus();
    if(entry.id!==value)onSelect?.(entry.id);
  };

  const onKeyDown=(event:KeyboardEvent<HTMLDivElement>)=>{
    if(event.key==="Escape"){event.preventDefault();setOpen(false);triggerRef.current?.focus();return;}
    if(event.key==="Tab"){setOpen(false);return;}
    const last=entries.length-1;
    if(event.key==="ArrowDown"){event.preventDefault();setActive(index=>Math.min(last,index+1));}
    else if(event.key==="ArrowUp"){event.preventDefault();setActive(index=>Math.max(0,index-1));}
    else if(event.key==="Home"){event.preventDefault();setActive(0);}
    else if(event.key==="End"){event.preventDefault();setActive(last);}
    else if(event.key==="Enter"||event.key===" "){event.preventDefault();commit(active);}
  };

  return <div className="sf-header-course-picker" ref={rootRef} onKeyDown={onKeyDown}>
    <button ref={triggerRef} type="button" className="sf-course-picker-trigger"
      aria-label="选择课程或全部课程" aria-haspopup="listbox" aria-expanded={open}
      disabled={disabled} onClick={()=>setOpen(current=>!current)}>
      <span title={selected?.title}>{selected?.title??"请先同步课程"}</span>
      <ChevronDown size={14} aria-hidden="true"/>
    </button>
    {open&&<div ref={listRef} className="sf-course-picker-menu" role="listbox"
      aria-label="课程列表" aria-activedescendant={"sf-course-option-"+active}
      tabIndex={-1}>
      {entries.map((entry,index)=><button key={entry.id||"__all"} id={"sf-course-option-"+index}
        type="button" role="option" aria-selected={index===selectedIndex}
        className={["sf-course-picker-option",index===selectedIndex?"is-selected":"",index===active?"is-active":"",index===0?"is-all":""].filter(Boolean).join(" ")}
        onPointerMove={()=>setActive(index)} onClick={()=>commit(index)}>
        <span title={entry.title}>{entry.title}</span>
        {index===selectedIndex&&<Check size={13} aria-hidden="true"/>}
      </button>)}
    </div>}
  </div>;
}

interface Props {
  page:Page;onNavigate:(next:Page)=>void;settingsOpen:boolean;onOpenSettings:()=>void;dark:boolean;onThemeToggle:()=>void;
  skin:ThemeSkin;onSkinToggle:()=>void;
  onRefresh:()=>void;refreshBusy?:boolean;refreshing?:boolean;desktop:boolean;notice:string;onDismissNotice:()=>void;
  compact:boolean;children:ReactNode;
  headerTitle?:string;
  currentPlatform?:string;
  currentCourseTitle?:string;
  courseProgress?:number|null;platformOverview?:PlatformProgressOverview|null;selectedCourseId?:string;
  courseOptions?:{id:string;title:string}[];onCourseSelect?:(id:string)=>void;
  metricLabel?:string;currentPlatformStatus?:ConnectionStatus;
  account?:XuexitongSessionAccount|null;onOpenAccount?:()=>void;
}
export function AppShell({
  page,onNavigate,settingsOpen,onOpenSettings,dark,onThemeToggle,skin,onSkinToggle,onRefresh,refreshBusy=false,refreshing=false,desktop,notice,onDismissNotice,compact,children,headerTitle,currentPlatform,currentCourseTitle,courseProgress,platformOverview,selectedCourseId="",courseOptions=[],onCourseSelect,metricLabel,currentPlatformStatus,account=null,onOpenAccount
}:Props){
  useEffect(()=>{
    if(skin!=="liquid-glass")return;
    return installGlassLighting();
  },[skin]);
  useEffect(()=>{
    const root=document.documentElement;
    let frame=0;
    let x=0;
    let y=0;
    const move=(event:PointerEvent)=>{
      x=event.clientX;
      y=event.clientY;
      if(frame)return;
      frame=window.requestAnimationFrame(()=>{
        root.style.setProperty("--sf-pointer-x",`${x}px`);
        root.style.setProperty("--sf-pointer-y",`${y}px`);
        frame=0;
      });
    };
    window.addEventListener("pointermove",move,{passive:true});
    return()=>{
      window.removeEventListener("pointermove",move);
      if(frame)window.cancelAnimationFrame(frame);
    };
  },[]);
  const renderItem=(item:{id:Page;label:string;icon:LucideIcon})=>
    <button key={item.id} type="button" title={item.label} aria-label={item.label}
      aria-current={page===item.id?"page":undefined}
      className={["nav",page===item.id?"active":""].filter(Boolean).join(" ")}
      onClick={()=>onNavigate(item.id)}>
      <item.icon size={18}/>
      <span className="nav-label">{item.label}</span>
      {page===item.id&&<span className="sf-floating-nav__active-dot" aria-hidden="true"/>}
    </button>;
  const renderItems=(items:typeof workspaceNavigation)=><nav className="sf-floating-nav__nav" aria-label="主导航">
    {items.map(renderItem)}
  </nav>;

  return <div className={["app","sf-shell",dark?"dark":"",compact?"sf-compact":""].filter(Boolean).join(" ")} data-skin={skin} data-runtime="windows-desktop">
    <div className="sf-window-titlebar" data-tauri-drag-region aria-label="窗口标题栏">
      <div className="sf-window-titlebar-brand" data-tauri-drag-region>
        <Layers3 size={15} aria-hidden="true"/>
        <span data-tauri-drag-region>prismxxt</span>
      </div>
      <div className="sf-window-titlebar-actions">
        <button className={skin==="liquid-glass"?"sf-window-control sf-skin-toggle active":"sf-window-control sf-skin-toggle"} type="button"
          title={skin==="liquid-glass"?"切换到经典界面":"切换到液态玻璃界面"}
          aria-label={skin==="liquid-glass"?"切换到经典界面":"切换到液态玻璃界面"}
          aria-pressed={skin==="liquid-glass"} onClick={onSkinToggle}><Sparkles size={14}/></button>
        <button className="sf-window-control sf-settings-button" type="button"
          title="应用设置（外观、更新与关于）" aria-label="应用设置" aria-haspopup="dialog" aria-expanded={settingsOpen}
          onClick={onOpenSettings}><Settings size={15}/></button>
        <span className="sf-window-control-separator" aria-hidden="true"/>
        <button className="sf-window-control" type="button" disabled={!desktop}
          title="最小化" aria-label="最小化窗口"
          onClick={()=>{if(desktop)void getCurrentWindow().minimize();}}><Minus size={15}/></button>
        <button className="sf-window-control" type="button" disabled={!desktop}
          title="最大化或还原" aria-label="最大化或还原窗口"
          onClick={()=>{if(desktop)void getCurrentWindow().toggleMaximize();}}><Maximize2 size={14}/></button>
        <button className="sf-window-control sf-window-close" type="button" disabled={!desktop}
          title="关闭软件并退出后台服务" aria-label="关闭软件"
          onClick={()=>{if(desktop)void invoke("studyflow_exit");}}><X size={17}/></button>
      </div>
    </div>
    <header className="sf-header sf-workspace-header">
      <div className="sf-workspace-platform" aria-label="当前学习平台">
        <span className="sf-workspace-platform-icon" aria-hidden="true"><Layers3 size={21}/></span>
        <div className="sf-workspace-platform-copy">
          <strong>{currentPlatform??"全部平台"}</strong>
          {currentPlatform&&<small className={currentPlatformStatus==="connected"?"sf-connection-confirmed":"sf-connection-pending"}>{currentPlatformStatus==="connected"?"已连接":currentPlatformStatus==="error"?"连接异常":currentPlatformStatus==="connecting"?"连接中":"未连接"}</small>}
        </div>
      </div>
      <div className="sf-workspace-progress" aria-label={currentCourseTitle?"当前课程进度":"平台进度概览"}>
        {page.startsWith("platform-")?<div className="sf-workspace-progress-layout">
          <div className="sf-workspace-progress-summary">
            <div className="sf-workspace-progress-head">
              {currentCourseTitle&&<div className="sf-workspace-progress-course">
                <small>{metricLabel??"当前课程进度"}</small>
                <strong title={currentCourseTitle}>{currentCourseTitle}</strong>
              </div>}
              <strong className="sf-workspace-progress-value">
                {(currentCourseTitle?courseProgress:platformOverview?.percent)==null
                  ?"—":(currentCourseTitle?courseProgress!:platformOverview!.percent!).toFixed(1)+"%"}
              </strong>
            </div>
            {(currentCourseTitle?courseProgress:platformOverview?.percent)!=null&&
              <div className="sf-workspace-progress-track" role="progressbar"
                aria-label={currentCourseTitle?metricLabel??"当前课程进度":platformOverview?.label??"平台课程进度"}
                aria-valuemin={0} aria-valuemax={100}
                aria-valuenow={(currentCourseTitle?courseProgress:platformOverview?.percent)??0}>
                <span style={{width:((currentCourseTitle?courseProgress:platformOverview?.percent)??0)+"%"}}/>
              </div>}
          </div>
          <CoursePicker options={courseOptions} value={selectedCourseId}
            disabled={!courseOptions.length} onSelect={onCourseSelect}/>
        </div>:<div className="sf-workspace-empty-progress">
          <div><strong>{titles[page]}</strong></div>
        </div>}
      </div>
      <div className="sf-workspace-status-strip" aria-label="工作状态">
        <span className={currentPlatformStatus==="connected"?"is-ok":"is-pending"}>
          <ShieldCheck size={13} aria-hidden="true"/>{currentPlatformStatus==="connected"?"已连接":currentPlatformStatus==="connecting"?"连接中":currentPlatformStatus==="error"?"连接异常":"待连接"}
        </span>
        <span><BookOpen size={13} aria-hidden="true"/>{currentCourseTitle?"已选课":"未选课"}</span>
        <span><Monitor size={13} aria-hidden="true"/>Windows</span>
      </div>
      <div className="sf-header-actions">
        <button className="theme-button" type="button" title={refreshing?"正在检测平台连接":"检测平台连接"}
          aria-label={refreshing?"正在检测平台连接":"检测平台连接"} aria-busy={refreshing} disabled={!desktop||refreshBusy} onClick={onRefresh}>
          <RefreshCw size={17}/>
        </button>
        <button className="theme-button" type="button"
          aria-label={dark?"切换浅色主题":"切换深色主题"}
          onClick={onThemeToggle}>{dark?<Sun size={18}/>:<Moon size={18}/>}</button>
        {desktop&&<AccountEntry account={account} onOpen={()=>onOpenAccount?.()}/>}
      </div>
    </header>
    <aside className="sf-floating-nav" aria-label="主导航">
      <div className="sf-floating-nav__heading">功能菜单</div>
      {renderItems(workspaceNavigation)}
    </aside>
    <main className="main" id="main-content">
      <div className="sf-page-heading sf-sr-only"><h1>{headerTitle??titles[page]}</h1></div>
      <NoticeBanner message={notice} onDismiss={onDismissNotice}/>
      <PageSurface page={page}>{children}</PageSurface>
    </main>
  </div>;
}
