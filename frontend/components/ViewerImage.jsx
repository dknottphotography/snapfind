import { useEffect, useState } from "react";

// Fullscreen photo: show the (already grid-cached) 900px preview
// instantly at full contain size, load the full-size copy behind it,
// swap only when fully decoded. Neighbours preload so next/prev is
// instant. Fixes black cut strip while full JPEG streams in.
export function preloadViewerNeighbours(items, index) {
  if (typeof window === "undefined" || !items?.length) return;
  [-1,1].forEach((d)=>{
    const i=(index+d+items.length)%items.length;
    if(i===index)return;
    const it=items[i];
    if(!it||it.media_type==="video")return;
    // Preview only — the full copy loads when actually opened.
    const src=it.display_url||it.thumb_url;
    if(!src)return;
    const img=new window.Image(); img.decoding="async"; img.src=src;
  });
}
export default function ViewerImage({item,zoom=false,onDoubleClick,onError,fallbackSrc=""}) {
  const preview=fallbackSrc||item?.display_url||"";
  const full=item?.url&&item.url!==preview?item.url:"";
  const [fullReady,setFullReady]=useState(false);
  const [fullFailed,setFullFailed]=useState(false);
  useEffect(()=>{setFullReady(false);setFullFailed(false);
    if(!full)return; let live=true; const img=new window.Image();
    img.decoding="async"; img.fetchPriority="high";
    img.onload=()=>{const done=()=>live&&setFullReady(true);
      if(img.decode)img.decode().then(done).catch(done);else done();};
    img.onerror=()=>live&&setFullFailed(true);
    img.src=full; return ()=>{live=false;};
  },[item?.id,full]);
  const showFull=fullReady&&!fullFailed;
  const hdLoading=!!(full&&!showFull&&!fullFailed&&preview);
  return (
    <div onDoubleClick={onDoubleClick} role="img" aria-label={item?.filename||""}
      className={`flex h-full w-full select-none flex-col ${zoom?"cursor-zoom-out":"cursor-zoom-in"}`}
      style={zoom?{transform:"scale(2)",transformOrigin:"center"}:undefined}>
      <div className="relative min-h-0 w-full flex-1">
        {preview&&<img src={preview} alt="" draggable={false} decoding="async"
          onError={onError}
          className="absolute inset-0 h-full w-full rounded-[12px] object-contain"
          style={{opacity:showFull?0:1,transition:"opacity 180ms ease"}}/>}
        {showFull&&<img src={full} alt={item?.filename||""} draggable={false}
          decoding="async" fetchPriority="high"
          className="absolute inset-0 h-full w-full rounded-[12px] object-contain"/>}
        {!preview&&!showFull&&<div className="absolute inset-0 flex items-center justify-center text-sm text-[rgba(250,247,242,0.8)]">Loading photo…</div>}
      </div>
      {/* Reserved strip below the photo: the HD pill lives here, never
          over the image. Height is always held so the photo does not
          resize/jump when the full copy arrives. */}
      <div aria-live="polite"
        className="pointer-events-none flex h-10 w-full shrink-0 items-center justify-end px-1 pt-2">
        {hdLoading&&!zoom&&(
          <span className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-semibold leading-none tracking-wide"
            style={{backgroundColor:"rgba(23,18,20,0.88)",borderColor:"rgba(250,247,242,0.28)",color:"#FAF7F2"}}>
            <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full" style={{backgroundColor:"#E8B4C4"}}/>
            HD loading…
          </span>)}
      </div>
    </div>
  );
}
