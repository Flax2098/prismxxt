export type ThemePalette={
  id:string;
  name:string;
  description:string;
  colors:[string,string,string];
  accent:string;
};

// The UI uses three coordinated colors per theme. The first color carries
// primary actions, the second marks confirmed progress, and the third is used
// for warnings and secondary highlights.
export const THEME_PALETTES:ThemePalette[]=[
  {id:"neon-orbit",name:"霓虹轨道",description:"紫红 × 电蓝 × 亮青",colors:["#ff2ea6","#635bff","#16e0ff"],accent:"#ff2ea6"},
  {id:"solar-pulse",name:"太阳脉冲",description:"熔金 × 湖蓝 × 深紫",colors:["#ffb000","#16c7c9","#7048e8"],accent:"#ffb000"},
  {id:"acid-orchid",name:"酸性兰花",description:"电紫 × 青柠 × 冰蓝",colors:["#9b5cff","#c8f34a","#45caff"],accent:"#9b5cff"},
  {id:"crimson-tide",name:"绯红潮汐",description:"绯红 × 海蓝 × 琥珀",colors:["#ff3d63","#19c7ff","#ffb454"],accent:"#ff3d63"},
  {id:"mint-coral",name:"薄荷珊瑚",description:"薄荷 × 珊瑚 × 靛蓝",colors:["#00d5b0","#ff657a","#5964ff"],accent:"#00d5b0"},
  {id:"cobalt-flare",name:"钴蓝焰",description:"钴蓝 × 橙焰 × 紫粉",colors:["#2f6bff","#ff7a18","#e952ff"],accent:"#2f6bff"},
  {id:"ultraviolet-lime",name:"紫外青柠",description:"紫外 × 青柠 × 珊瑚",colors:["#7c3cff","#baf238","#ff6b5b"],accent:"#7c3cff"},
  {id:"aurora-red",name:"极光红",description:"极光绿 × 赤红 × 深蓝",colors:["#35e58c","#ff426e","#3155d9"],accent:"#35e58c"}
];

export const DEFAULT_THEME_PALETTE=THEME_PALETTES[0];

export function paletteForAccent(value:string|null|undefined):ThemePalette|undefined{
  return THEME_PALETTES.find(palette=>palette.accent===value?.toLowerCase());
}
