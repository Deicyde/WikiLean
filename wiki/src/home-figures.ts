// Three original textbook figures for the front page. The diagrams are links, not
// claims about a particular match. The numbers are stable English Wikipedia page IDs.
// No canvas, remote images, animation timer or per-visitor store reads.
const TAU = 2 * Math.PI;
const num = (x: number) => String(Math.round(x * 10) / 10);
const point = (x: number, y: number) => num(x) + " " + num(y);
function label(x: number, y: number, text: string, size = 18) {
  return `<text x="${x}" y="${y}" font-size="${size}" stroke="none" fill="currentColor">${text}</text>`;
}
function dot(x: number, y: number, r = 3) {
  return `<circle cx="${x}" cy="${y}" r="${r}" stroke="none" fill="currentColor"/>`;
}

// Orthographic projection of a sphere tipped towards the reader. Front and
// back halves of every meridian meet at the silhouette. The tilted equator
// and latitude circles have the same ratio of minor to major axis.
function sphere() {
  const r = 142, pitch = 0.39;
  const sin = Math.sin(pitch), cos = Math.cos(pitch);
  let grid = "", back = "";
  for (let i = -8; i <= 8; i++) {
    const a = i * TAU / 36;
    const radius = r * Math.cos(a);
    const y = -r * cos * Math.sin(a);
    // Visible longitudes satisfy cos(longitude) >= -tan(pitch) tan(latitude).
    const t = -Math.tan(pitch) * Math.tan(a);
    const theta = Math.acos(Math.min(1, Math.max(-1, t)));
    const x = num(radius * Math.sin(theta)), yy = num(y + radius * sin * Math.cos(theta));
    const rx = num(radius), ry = num(radius * sin);
    const circle = `<ellipse rx="${rx}" ry="${ry}" cy="${num(y)}"/>`;
    if (t <= -1) grid += circle;
    else if (t >= 1) back += circle;
    else {
      const arc = `M-${x} ${yy}A${rx} ${ry} 0 `;
      grid += `<path d="${arc}${theta > Math.PI/2 ? 1 : 0} 0 ${x} ${yy}"/>`;
      back += `<path d="${arc}${theta > Math.PI/2 ? 0 : 1} 1 ${x} ${yy}"/>`;
    }
  }
  for (let i = -8; i <= 8; i++) {
    const lon = i * TAU / 34;
    const a = Math.atan2(-cos * Math.cos(lon), sin);
    const x = r * Math.sin(lon) * Math.cos(a);
    const y = r * (sin * Math.cos(lon) * Math.cos(a) - cos * Math.sin(a));
    // Each great circle projects to an ellipse with major radius r. Its minor
    // radius is the component of the plane normal along the viewing direction.
    const arc = `M${point(x, y)} A${r} ${num(r * Math.abs(cos * Math.sin(lon)))} ${num(Math.atan2(y,x)*360/TAU)} 0 `;
    grid += `<path d="${arc}${lon < 0 ? 1 : 0} ${point(-x,-y)}"/>`;
    back += `<path d="${arc}${lon < 0 ? 0 : 1} ${point(-x,-y)}"/>`;
  }
  return `<g transform="translate(242 185)">
    <g transform="rotate(-19)">
      <g class="construction"><path d="M-202 0H204 M0 -180V177"/>
        <circle r="159" stroke-dasharray="1 5"/></g>
      <g stroke-width=".85"><g opacity=".22">${back}</g>${grid}</g>
      <circle r="142" stroke-width="1.65"/>
      <path d="M-142 0A142 ${num(r*sin)} 0 0 0 142 0" stroke-width="2.1"/>
      <g class="vermilion" stroke-width="2">
        <path d="M0 0L119 -44"/>${dot(119,-44,4.3)}${dot(0,0,3.5)}
      </g>
      ${dot(0,-r*cos)}${dot(142,0)}${dot(-142,0)}
    </g>
    <g class="vermilion">${label(128,-86,"P",21)}${label(151,-85,"(x, y, z)",17)}</g>
    ${label(-10,20,"O",16)}${label(-70,-148,"N")}${label(56,164,"S")}
    <path class="construction" d="M98 -81H121"/>
    ${label(-225,145,"x² + y² + z² = r²",19)}
  </g>`;
}

// The central 3:4:5 triangle and the external squares on its three sides.
function pythagoras() {
  return `<g transform="translate(179 220) rotate(-9) scale(.89)" stroke-width="1.6">
    <path class="construction" d="M-126 0H160 M0 -167V127"/>
    <path fill="url(#wl-hatch)" d="M0 0H-93V-93H0Z"/>
    <path fill="url(#wl-hatch)" d="M0 0V124H124V0Z"/>
    <path class="vermilion" fill="url(#wl-ruling)" d="M0 -93L93 -217L217 -124L124 0Z"/>
    <path d="M0 -93V0H124Z M0 -11H11V0" stroke-width="2.2"/>
    ${dot(0,0)}${dot(0,-93)}${dot(124,0)}
    ${label(-57,-37,"a²",26)}${label(50,73,"b²",26)}
    <g class="vermilion">${label(96,-99,"c²",26)}</g>
    ${label(7,-39,"a",17)}${label(53,-7,"b",17)}${label(64,-58,"c",17)}
  </g>`;
}
function fourier() {
  // The odd harmonics of a square wave. Each successive curve adds terms.
  const wave = (n: number) => Array.from({length: 205}, (_, i) => {
    const t = (i - 102) * TAU / 102;
    let y = 0;
    for (let k = 1; k <= n; k += 2) y += Math.sin(k*t) / k;
    return (i ? "L" : "M") + point(36 + i*2, 179 - 91*y);
  }).join("");
  return `<path class="construction" d="M36 250.47H444 M36 107.53H444 M138 60V302 M342 60V302"/>
    <path stroke-width="1" d="M21 179H464l-8 -4m8 4l-8 4 M240 321V31l-4 8m4 -8l4 8"/>
    <path opacity=".45" stroke-width="1.5" d="${wave(1)}"/>
    <path stroke-width="1.6" d="${wave(3)}"/>
    <path class="vermilion" stroke-width="2.3" d="${wave(13)}"/>
    ${label(252,42,"f (x)")}${label(453,204,"x")}${label(109,201,"−π")}${label(357,201,"π")}
    ${label(25,339,"sin x  +  ⅓ sin 3x  +  ⅕ sin 5x  +  …",20)}`;
}

const FIGURES = [
  { title: "Sphere", page: 27859, drawing: sphere() },
  { title: "Pythagorean theorem", page: 26513034, drawing: pythagoras() },
  { title: "Fourier series", page: 59038, drawing: fourier() },
];

export const HOME_FIGURES = `<section class="plates" aria-label="Illustrated articles">
  <div id="plate-set" aria-live="polite" aria-atomic="true">
  ${FIGURES.map((f, i) => `<figure${i ? " hidden" : ""}>
    <a href="/articles/${f.page}/${f.title.replaceAll(" ", "_")}" aria-label="Read ${f.title}">
      <svg class="draft" aria-hidden="true" viewBox="0 0 480 370" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
        ${i === 1 ? `<defs><pattern id="wl-hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(38)"><path stroke="currentColor" opacity=".6" d="M0 0V5" stroke-width="1.5"/></pattern><pattern id="wl-ruling" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(-38)"><path class="vermilion" opacity=".55" stroke="currentColor" d="M0 0V5" stroke-width="1.5"/></pattern></defs>` : ""}
        ${f.drawing}
      </svg>
      <span class="plate-title"><span>Fig. 0${i+1}</span> ${f.title}<span aria-hidden="true">↗</span></span>
    </a>
  </figure>`).join("")}</div>
  <div class="plate-controls" hidden>
    ${[-1,1].map(n=>`<button type="button" data-step="${n}" aria-controls="plate-set" aria-label="${n<0?"Previous":"Next"} illustration"><svg viewBox="0 0 20 20" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path transform="rotate(${n<0?180:0} 10 10)" d="M3 10h14m-6 -6 6 6-6 6"/></svg></button>`).join("")}
  </div>
</section>
<script>
(function(){
  const frames = document.querySelectorAll('#plate-set figure');
  const controls = document.querySelector('.plate-controls');
  let shown = 0;
  for (const button of controls.querySelectorAll('button')) {
    button.addEventListener('click', function(){
      frames[shown].hidden = true;
      shown = (shown + Number(button.dataset.step) + frames.length) % frames.length;
      frames[shown].hidden = false;
    });
  }
  controls.hidden = false;
})();
</script>`;
