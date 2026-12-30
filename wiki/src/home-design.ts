// The front page is a reading desk. Keep its rules out of the article reader and
// Contribute, and inherit the site's font stacks, colour scheme and theme toggle.
export const HOME_STYLE = `
:root { --plate:#244eb5; --red-pencil:#b34025; --page:1192px; }
[data-theme="dark"] { --plate:#9fbcff; --red-pencil:#ff977e; }
@media (prefers-color-scheme:dark) {
  :root:not([data-theme="light"]) { --plate:#9fbcff; --red-pencil:#ff977e; }
}
body { --accent:var(--plate); --rule:color-mix(in srgb,var(--ink) 21%,var(--paper)); }
.wl-header { border-color:var(--rule); }
.wl-title { max-width:var(--page); margin:auto; padding:19px var(--s5); align-items:center; }
.wl-brand { display:inline-flex; align-items:center; font:600 1.68rem/1 var(--serif); letter-spacing:-.045em; gap:10px; }
.wl-brand::before { content:""; display:inline-block; width:31px; height:30px; background:var(--plate);
  clip-path:polygon(0 22%, 9% 25%, 9% 9%, 47% 24%, 47% 81%, 15% 69%, 15% 75%, 50% 89%, 85% 75%, 85% 69%, 53% 81%, 53% 24%, 91% 9%, 91% 25%, 100% 22%, 100% 80%, 50% 97%, 0 80%); }
.wl-nav { gap:clamp(18px,3.05vw,44px); align-items:center; }
.wl-navlink { color:var(--ink); font-size:.94rem; }
.wl-theme-toggle { border:none; color:var(--ink); width:36px; height:36px; font-size:0; padding:0; }
.wl-theme-toggle::before { content:""; height:17px; width:17px; box-sizing:border-box; border-radius:50%; border:1.7px solid currentColor; background:linear-gradient(90deg,currentColor 50%,transparent 50%); transform:rotate(32deg); }
main { padding-top:0; }
.opening { display:grid; grid-template-columns:1.1fr 1fr; align-items:center; column-gap:5%; padding:clamp(34px,4.4vw,64px) 0 clamp(40px,4.6vw,68px); }
.opening > * { min-width:0; }
h1 { font:400 clamp(3rem,6.1vw,5.15rem)/1.015 var(--serif); letter-spacing:-.055em; max-width:none; margin:0; }
h1 em { font-weight:400; color:var(--plate); letter-spacing:-.046em; }
.intro { font:400 clamp(1.14rem,1.55vw,1.34rem)/1.49 var(--serif); color:var(--muted); max-width:41ch; margin:22px 0 28px; text-wrap:pretty; }
.find-article { display:flex; background:var(--surface); border:1px solid color-mix(in srgb,var(--ink) 45%,transparent); border-radius:6px; padding:5px; align-items:center; max-width:510px; }
.find-article:focus-within { outline:2px solid var(--plate); outline-offset:3px; }
.find-article svg { flex:none; margin-left:12px; color:var(--muted); }
.find-article input { color:var(--ink); background:transparent; width:100%; min-width:0; padding:10px 12px; font:1.02rem/1.3 var(--sans); border:0; outline:none; }
.find-article input::placeholder { color:var(--muted); opacity:1; }
.find-article button { flex:none; border:none; padding:14px 25px; background:var(--plate); color:var(--on-accent); font:550 .96rem/1.2 var(--sans); border-radius:3px; cursor:pointer; }
.find-article button:hover { filter:brightness(1.14); }
.quick { display:flex; flex-wrap:wrap; gap:5px 15px; font:var(--t-s)/1.6 var(--sans); color:var(--muted); margin:15px 0 0; }
.quick a { text-decoration-color:color-mix(in srgb,var(--accent) 40%,transparent); }
.plates { position:relative; margin:0; }
.plates figure { margin:0; }
.plates figure a { display:block; text-decoration:none; color:var(--plate); }
.plates .draft { display:block; width:100%; overflow:visible; font:italic 1rem var(--serif); }
.draft text { paint-order:stroke; stroke:var(--paper); stroke-width:3px; }
.draft .construction { stroke:currentColor; fill:none; stroke-dasharray:4 5; stroke-width:1; opacity:.55; }
.draft .vermilion { color:var(--red-pencil); stroke:currentColor; }
.plate-title { display:flex; flex-wrap:wrap; align-items:baseline; gap:0 8px; margin:8px 94px 0 0; color:var(--ink); font-size:1.16rem; line-height:1.4; min-height:36px; padding:5px 0; }
.plate-title span:first-child { margin-right:7px; color:var(--muted); font:italic 1rem var(--serif); }
.plate-title span:last-child { color:var(--plate); font:1rem var(--sans); }
.plates a:hover .plate-title { color:var(--plate); text-decoration:underline; }
.plate-controls:not([hidden]) { display:flex; gap:7px; position:absolute; bottom:0; right:0; }
.plate-controls button { display:grid; place-items:center; width:38px; height:38px; border-radius:50%; border:1px solid var(--rule); background:transparent; color:var(--ink); cursor:pointer; }
.plate-controls button:hover { background:var(--surface); color:var(--plate); border-color:currentColor; }
.collection { border-block:1px solid var(--rule); padding:19px 0; display:flex; gap:26px; align-items:baseline; justify-content:space-between; }
.collection p { margin:0; max-width:none; display:flex; flex-wrap:wrap; gap:10px clamp(24px,4.4vw,76px); }
.collection span { color:var(--muted); font:var(--t-s) var(--sans); }
.collection b { margin-right:5px; color:var(--ink); font:400 1.75rem/1 var(--serif); letter-spacing:-.025em; font-variant-numeric:lining-nums; }
.route { font:550 .96rem/1.5 var(--sans); white-space:nowrap; text-decoration:none; color:var(--plate); }
.route::after { content:" →" / ""; font-size:1.12em; }
.route:hover { text-decoration:underline; }
.example { margin:30px 0 10px; }
.example-tools { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:14px; }
#example-h { scroll-margin-top:100px; color:var(--muted); font:italic 1.1rem/1.35 var(--serif); }
#roll-annotation:not([hidden]) { display:inline-flex; align-items:center; gap:9px; padding:9px 15px; border:1px solid var(--plate); color:var(--plate); background:transparent; border-radius:5px; font:600 .94rem/1.3 var(--sans); cursor:pointer; }
#roll-annotation:hover { color:var(--on-accent); background:var(--plate); }
#roll-annotation:focus-visible { outline:2px solid var(--plate); outline-offset:3px; }
@media (prefers-reduced-motion:no-preference) {
  #roll-annotation svg { transition:transform .25s ease-out; }
  #roll-annotation:active svg { transform:rotate(105deg); transition-duration:.08s; }
}
.example-current { min-width:0; overflow-wrap:anywhere; }
.example-head { display:flex; gap:12px; align-items:baseline; justify-content:space-between; flex-wrap:wrap; }
.example h2 { font:400 clamp(1.8rem,2.8vw,2.5rem)/1.2 var(--serif); letter-spacing:-.039em; margin:0; }
.example h2 a { text-decoration:none; color:var(--ink); }
.example h2 a:hover { color:var(--plate); }
.example-pair { margin:20px 0; display:grid; grid-template-columns:minmax(0,1.1fr) minmax(0,1fr); gap:32px; }
.example-text { margin:0; }
.example-text blockquote { font-size:1.23rem; line-height:1.62; margin:0 0 14px; text-wrap:pretty; overflow-wrap:anywhere; }
.example-text mark { color:var(--ink); background:var(--c-formalized-bg); border-bottom:1px solid var(--c-formalized); }
.example figcaption,.example .note { color:var(--muted); font:var(--t-s)/1.5 var(--sans); }
.example-card { align-self:start; padding:17px 20px; background:var(--surface); border-left:3px solid var(--c-formalized); }
.example-card code { display:block; color:var(--ink); font:550 .96rem/1.5 var(--mono); overflow-wrap:anywhere; }
.example-card .note { margin:7px 0 0; }
.paths { margin-top:42px; padding:22px 0 0; border-top:1px solid var(--rule); display:grid; grid-template-columns:1fr 1fr; gap:32px; }
.paths h2 { margin:0; font-size:1.5rem; }
.paths p { margin:6px 0; color:var(--muted); max-width:46ch; }
footer { border-color:var(--rule); }
footer p { max-width:none; }
@media (max-width:920px) {
  .collection b { display:block; margin:0 0 5px; font-size:1.55rem; }
  .opening { column-gap:3%; }
  .quick { gap:3px 10px; }
  .quick, .wl-navlink { font-size:.87rem; }
  .find-article button { padding:12px 18px; }
}
@media (max-width:750px) {
  .opening { display:block; padding:38px 0 24px; }
  .opening h1 { font-size:clamp(2.9rem,10.5vw,4.3rem); }
  .intro { margin:16px 0 20px; max-width:45ch; }
  .quick { margin-top:11px; font-size:.817rem; gap:4px 10px; }
  .plates { max-width:440px; margin:26px auto 0; }
  .plate-title { font-size:1.05rem; }
  .plate-title span:first-child { margin-right:0; font-size:.9rem; }
  .collection { flex-wrap:wrap; gap:14px; }
  .collection p { width:100%; justify-content:space-between; gap:14px; }
  .collection span { font-size:.8rem; }
  .example { margin-top:20px; }
  .example-tools { margin-bottom:12px; }
  #roll-annotation:not([hidden]) { padding:9px 11px; font-size:.875rem; }
  #example-h { font-size:1rem; }
  .example-pair,.paths { grid-template-columns:1fr; gap:20px; }
  .wl-title { gap:10px; padding:14px var(--s4); }
  .wl-brand { font-size:1.37rem; gap:5px; }
  .wl-brand::before { width:25px; height:24px; }
  .wl-nav { gap:10px 18px; }
}
@media (max-width:560px) {
  .wl-title { position:relative; gap:14px; padding-bottom:12px; }
  .wl-brand { margin-right:46px; }
  .wl-nav { width:100%; justify-content:space-between; gap:6px; }
  .wl-theme-toggle { position:absolute; top:8px; right:10px; }
  .find-article svg { margin-left:7px; width:19px; }
  .find-article input { padding:9px; font-size:1rem; }
  .find-article button { padding:12px 15px; }
  .collection p { display:grid; grid-template-columns:.85fr 1fr 1fr; gap:10px; }
  .collection span { font-size:.76rem; line-height:1.3; }
  .collection b { font-size:1.37rem; }
}
@media (max-width:370px) {
  .plate-title { margin-right:84px; gap:0 5px; }
  .plate-title span:first-child { width:100%; }
  .find-article button { padding-inline:10px; }
}
`;
