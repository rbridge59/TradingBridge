// A small line chart: up to three series on one scale, with a readout under the pointer.
import { h } from "./dom.js";

const NS = "http://www.w3.org/2000/svg";
const LEFT = 58, RIGHT = 12, TOP = 10, BOTTOM = 26;

function s(tag, attrs = {}, text) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}

function ticks(lo, hi, count = 6) {
  const rough = (hi - lo) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((v) => v >= rough);
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(v);
  return out;
}

const shortDate = (d) =>
  new Date(`${d}T12:00`).toLocaleDateString(undefined, { month: "short", year: "numeric" });
const longDate = (d) =>
  new Date(`${d}T12:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

/** series: [{ name, values }], format: number -> string, label: what the chart shows */
export function lineChart({ dates, series, format, label }) {
  const figure = h("figure", { class: "chart" });
  if (dates.length < 2) {
    return h("p", { class: "muted" }, "The chart starts once there are two days of prices.");
  }
  if (series.length > 1) {
    figure.append(h("div", { class: "legend" }, series.map((line, i) => {
      const key = s("svg", { viewBox: "0 0 18 10", "aria-hidden": "true" });
      key.append(s("path", { d: "M1 5H17", class: `line s${i + 1}` }));
      return h("span", {}, key, line.name);
    })));
  }
  const plot = h("div", { class: "chart" });
  figure.append(plot);

  function draw() {
    const width = Math.max(280, plot.clientWidth || 700);
    const height = Math.round(Math.min(320, Math.max(210, width * 0.42)));
    const all = series.flatMap((line) => line.values);
    let lo = Math.min(...all), hi = Math.max(...all);
    const pad = (hi - lo || Math.abs(hi) || 1) * 0.06;
    lo -= pad; hi += pad;
    const x = (i) => LEFT + (i / (dates.length - 1)) * (width - LEFT - RIGHT);
    const y = (v) => TOP + (1 - (v - lo) / (hi - lo)) * (height - TOP - BOTTOM);

    const svg = s("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label });
    for (const v of ticks(lo, hi)) {
      svg.append(s("line", { x1: LEFT, x2: width - RIGHT, y1: y(v), y2: y(v), class: "grid" }));
      svg.append(s("text", { x: LEFT - 8, y: y(v) + 4, "text-anchor": "end" }, format(v)));
    }
    const marks = Math.min(width < 480 ? 3 : 5, dates.length);
    for (let k = 0; k < marks; k++) {
      const i = Math.round((k / (marks - 1)) * (dates.length - 1));
      const anchor = k === 0 ? "start" : k === marks - 1 ? "end" : "middle";
      const text = dates.length < 90 ? longDate(dates[i]) : shortDate(dates[i]);
      svg.append(s("text", { x: x(i), y: height - 6, "text-anchor": anchor }, text));
    }
    // The first series is the subject, so it is drawn last and sits on top.
    [...series.entries()].reverse().forEach(([k, line]) => {
      const d = line.values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`);
      svg.append(s("path", { d: d.join(""), class: `line s${k + 1}` }));
    });

    const cross = s("line", { y1: TOP, y2: height - BOTTOM, class: "cross", visibility: "hidden" });
    svg.append(cross);
    const tip = h("div", { class: "tip", hidden: true });
    svg.addEventListener("pointermove", (event) => {
      const box = svg.getBoundingClientRect();
      const at = ((event.clientX - box.left) / box.width) * width;
      const share = (at - LEFT) / (width - LEFT - RIGHT);
      const i = Math.max(0, Math.min(dates.length - 1, Math.round(share * (dates.length - 1))));
      cross.setAttribute("x1", x(i));
      cross.setAttribute("x2", x(i));
      cross.setAttribute("visibility", "visible");
      tip.replaceChildren(
        h("div", { class: "muted" }, longDate(dates[i])),
        ...series.map((line) => h("div", {},
          series.length > 1 ? `${line.name}: ` : "", h("strong", {}, format(line.values[i])))),
      );
      tip.hidden = false;
      const room = plot.clientWidth - tip.offsetWidth;
      const left = (x(i) / width) * plot.clientWidth;
      tip.style.left = `${left + 12 > room ? Math.max(0, left - tip.offsetWidth - 12) : left + 12}px`;
    });
    svg.addEventListener("pointerleave", () => {
      tip.hidden = true;
      cross.setAttribute("visibility", "hidden");
    });
    plot.replaceChildren(svg, tip);
  }

  let last = 0;
  new ResizeObserver(() => {
    if (plot.clientWidth && plot.clientWidth !== last) {
      last = plot.clientWidth;
      draw();
    }
  }).observe(plot);
  return figure;
}
