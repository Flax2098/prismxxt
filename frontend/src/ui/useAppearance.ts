import {useEffect,useLayoutEffect,useState} from "react";
import {wallpaperTone} from "./wallpaper";
import {DEFAULT_THEME_PALETTE,paletteForAccent} from "./themePalettes";

const STORAGE_KEY="studyflow.appearance.v3";
const SKIN_STORAGE_KEY=STORAGE_KEY+"-skin";
const WALLPAPER_STORAGE_KEY=STORAGE_KEY+"-wallpaper";
const ACCENT_STORAGE_KEY=STORAGE_KEY+"-accent";
const MAX_WALLPAPER_CHARS=3_600_000;
export type ThemeMode="light"|"dark"|"system";
export type ThemeSkin="classic"|"liquid-glass";
function loadMode():ThemeMode{
  try{
    const stored=window.localStorage.getItem(STORAGE_KEY);
    return stored==="light"||stored==="dark"||stored==="system"?stored:"light";
  }catch{return "light";}
}
function loadSkin():ThemeSkin{
  try{
    return window.localStorage.getItem(SKIN_STORAGE_KEY)==="liquid-glass"?"liquid-glass":"classic";
  }catch{return "classic";}
}
function applySkin(skin:ThemeSkin){
  if(typeof document==="undefined")return;
  document.documentElement.dataset.sfSkin=skin;
}
function loadWallpaper(){
  try{
    const stored=window.localStorage.getItem(WALLPAPER_STORAGE_KEY);
    return stored&&stored.startsWith("data:image/")&&stored.length<=MAX_WALLPAPER_CHARS?stored:"";
  }catch{return "";}
}
function applyWallpaper(image:string){
  if(typeof document==="undefined")return;
  const root=document.documentElement;
  root.dataset.sfWallpaper=image?"custom":"aurora";
  if(image)root.style.setProperty("--sf-wallpaper-image",`url(${image})`);
  else root.style.removeProperty("--sf-wallpaper-image");
}
function normalizeAccent(value:string|null|undefined){
  return value&&/^#[0-9a-f]{6}$/i.test(value)?value.toLowerCase():"";
}
function loadAccent(){
  try{return paletteForAccent(normalizeAccent(window.localStorage.getItem(ACCENT_STORAGE_KEY)))?.accent||DEFAULT_THEME_PALETTE.accent;}
  catch{return DEFAULT_THEME_PALETTE.accent;}
}
function accentInk(red:number,green:number,blue:number){
  const linear=(value:number)=>{const channel=value/255;return channel<=.03928?channel/12.92:((channel+.055)/1.055)**2.4;};
  const luminance=.2126*linear(red)+.7152*linear(green)+.0722*linear(blue);
  const onBlack=(luminance+.05)/.05;
  const onWhite=1.05/(luminance+.05);
  return onBlack>=onWhite?"#06140f":"#f4fffa";
}
function applyAccent(accent:string){
  if(typeof document==="undefined")return;
  const root=document.documentElement;
  const palette=paletteForAccent(accent);
  const paletteProperties=["--sf-palette-a","--sf-palette-b","--sf-palette-c"];
  if(palette){
    root.dataset.sfPalette=palette.id;
    root.dataset.sfAccent="palette";
    palette.colors.forEach((color,index)=>root.style.setProperty(paletteProperties[index],color));
    for(const property of ["--sf-user-accent","--sf-user-accent-rgb","--sf-user-accent-ink"])root.style.removeProperty(property);
    return;
  }
  delete root.dataset.sfPalette;
  if(!accent){
    delete root.dataset.sfAccent;
    for(const property of [...paletteProperties,"--sf-user-accent","--sf-user-accent-rgb","--sf-user-accent-ink"])root.style.removeProperty(property);
    return;
  }
  const red=Number.parseInt(accent.slice(1,3),16);
  const green=Number.parseInt(accent.slice(3,5),16);
  const blue=Number.parseInt(accent.slice(5,7),16);
  root.dataset.sfAccent="custom";
  root.style.setProperty("--sf-user-accent",accent);
  root.style.setProperty("--sf-user-accent-rgb",`${red},${green},${blue}`);
  root.style.setProperty("--sf-user-accent-ink",accentInk(red,green,blue));
}
export function useAppearance(){
  const [mode,setMode]=useState<ThemeMode>(loadMode);
  const [skin,setSkin]=useState<ThemeSkin>(loadSkin);
  const [wallpaper,setWallpaperState]=useState<string>(loadWallpaper);
  const [accent,setAccentState]=useState<string>(loadAccent);
  const [wallpaperToneState,setWallpaperToneState]=useState<"light"|"dark">("dark");
  const [wallpaperStored,setWallpaperStored]=useState(true);
  const [systemDark,setSystemDark]=useState(()=>{
    try{return window.matchMedia("(prefers-color-scheme: dark)").matches;}
    catch{return true;}
  });
  useEffect(()=>{
    try{window.localStorage.setItem(STORAGE_KEY,mode);}
    catch{/* Appearance remains available for this session. */}
  },[mode]);
  useLayoutEffect(()=>{
    applySkin(skin);
    try{window.localStorage.setItem(SKIN_STORAGE_KEY,skin);}
    catch{/* The selected skin remains active for this session. */}
  },[skin]);
  useLayoutEffect(()=>{
    applyWallpaper(wallpaper);
  },[wallpaper]);
  useLayoutEffect(()=>{
    applyAccent(accent);
    try{
      if(accent)window.localStorage.setItem(ACCENT_STORAGE_KEY,accent);
      else window.localStorage.removeItem(ACCENT_STORAGE_KEY);
    }catch{/* The accent remains active for this session. */}
  },[accent]);
  useEffect(()=>{
    if(!wallpaper){setWallpaperToneState("dark");return;}
    let cancelled=false;
    void wallpaperTone(wallpaper).then(tone=>{
      if(!cancelled)setWallpaperToneState(tone);
    }).catch(()=>{/* Keep the safe dark tint when a photo cannot be sampled. */});
    return ()=>{cancelled=true;};
  },[wallpaper]);
  useLayoutEffect(()=>{
    if(typeof document==="undefined")return;
    document.documentElement.dataset.sfWallpaperTone=wallpaper?wallpaperToneState:"none";
  },[wallpaper,wallpaperToneState]);
  useEffect(()=>{
    if(typeof window.matchMedia!=="function")return;
    const media=window.matchMedia("(prefers-color-scheme: dark)");
    const update=()=>setSystemDark(media.matches);
    update();media.addEventListener("change",update);
    return ()=>media.removeEventListener("change",update);
  },[]);
  const dark=mode==="system"?systemDark:mode==="dark";
  useLayoutEffect(()=>{
    if(typeof document==="undefined")return;
    document.documentElement.dataset.studyflowStartupTheme=dark?"dark":"light";
  },[dark]);
  function setWallpaper(image:string){
    setWallpaperState(image);
    try{
      if(image)window.localStorage.setItem(WALLPAPER_STORAGE_KEY,image);
      else window.localStorage.removeItem(WALLPAPER_STORAGE_KEY);
      setWallpaperStored(true);
    }catch{setWallpaperStored(false);}
  }
  function setAccent(value:string){
    setAccentState(normalizeAccent(value));
  }
  return {
    dark,mode,setMode,skin,setSkin,wallpaper,wallpaperStored,setWallpaper,
    accent,setAccent,
    toggleTheme:()=>setMode(current=>current==="dark"?"light":"dark"),
    toggleSkin:()=>setSkin(current=>current==="classic"?"liquid-glass":"classic")
  };
}
