import "./themeAccentPicker.css";
import {DEFAULT_THEME_PALETTE,THEME_PALETTES,paletteForAccent} from "./themePalettes";

export function ThemeAccentPicker({value,onChange}:{value:string;onChange:(next:string)=>void}){
  return <div className="sf-accent-picker">
    <p className="sf-accent-heading">撞色系列主题</p>
    <div className="sf-accent-swatches" role="radiogroup" aria-label="主题色">
      {THEME_PALETTES.map(preset=><button key={preset.id} type="button" role="radio"
        aria-checked={value===preset.accent}
        aria-label={`${preset.name} ${preset.description}`}
        className={value===preset.accent?"sf-accent-swatch active":"sf-accent-swatch"}
        onClick={()=>onChange(preset.accent)}>
        <span className="sf-accent-swatch-dot" style={{background:`linear-gradient(135deg,${preset.colors.join(",")})`}} aria-hidden="true"/>
        <span><strong>{preset.name}</strong><small>{preset.description}</small></span>
      </button>)}
    </div>
    <details className="sf-accent-custom-fallback">
      <summary>高级自定义颜色</summary>
      <label>自定义强调色
        <input type="color" value={value||DEFAULT_THEME_PALETTE.accent} aria-label="自定义主题色"
          onChange={event=>onChange(event.target.value)}/>
      </label>
      <button type="button" className="sf-accent-reset" onClick={()=>onChange(DEFAULT_THEME_PALETTE.accent)}>恢复默认</button>
    </details>
    <div className="sf-accent-meta">
      <span>{(paletteForAccent(value)||DEFAULT_THEME_PALETTE).name} · {(paletteForAccent(value)||DEFAULT_THEME_PALETTE).description}</span>
      <button type="button" className="sf-accent-reset" onClick={()=>onChange(DEFAULT_THEME_PALETTE.accent)}>恢复霓虹轨道</button>
    </div>
  </div>;
}
