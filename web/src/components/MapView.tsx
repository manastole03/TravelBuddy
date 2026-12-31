import "maplibre-gl/dist/maplibre-gl.css";
import { type GeoJSONSource, LngLatBounds, Map as MapLibre, Marker, NavigationControl, setWorkerUrl } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import { useEffect, useRef, useState } from "react";
import type { Plan } from "../types";

setWorkerUrl(workerUrl);

const styleFor = (dark: boolean) =>
  `https://tiles.openfreemap.org/styles/${dark ? "dark" : "positron"}`;

interface Props {
  plan: Plan;
  /** null shows the whole trip */
  day: number | null;
  active: string | null;
  dark: boolean;
  onSelect: (itemId: string, day: number) => void;
}

export default function MapView({ plan, day, active, dark, onSelect }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MapLibre | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const shown = useRef(dark); // the constructor already loads the first style
  // isStyleLoaded() is also false while tiles load, so remember when the style itself is usable.
  const styled = useRef(false);
  const select = useRef(onSelect);
  select.current = onSelect;

  useEffect(() => {
    let created: MapLibre;
    try {
      created = new MapLibre({
        container: box.current!,
        style: styleFor(dark),
        center: [plan.stops[0]!.lon, plan.stops[0]!.lat],
        zoom: 11,
        attributionControl: { compact: true },
        cooperativeGestures: matchMedia("(pointer: coarse)").matches,
      });
    } catch {
      setFailed(true); // no WebGL
      return;
    }
    created.addControl(new NavigationControl({ showCompass: false }), "top-right");
    created.on("style.load", () => (styled.current = true));
    // "idle" means every visible tile has arrived and been drawn.
    created.on("idle", () => setLoading(false));
    created.on("dataloading", (e) => e.dataType === "source" && setLoading(true));
    setMap(created);
    return () => {
      setMap(null);
      styled.current = false;
      created.remove();
    };
    // The map is created once; the effects below keep it up to date.
  }, []);

  useEffect(() => {
    if (!map || shown.current === dark) return;
    shown.current = dark;
    styled.current = false;
    map.setStyle(styleFor(dark), { diff: false });
  }, [map, dark]);

  // Pins
  useEffect(() => {
    if (!map) return;
    const markers: Marker[] = [];
    const bounds = new LngLatBounds();
    const route: [number, number][] = [];
    for (const d of plan.days) {
      if (day !== null && d.day !== day) continue;
      let number = 0;
      for (const item of d.items) {
        if (!item.place) continue;
        number += 1;
        const at: [number, number] = [item.place.lon, item.place.lat];
        const pin = document.createElement("button");
        pin.className = "pin";
        pin.dataset.item = item.id;
        // One day: visiting order. Whole trip: which day.
        pin.textContent = String(day === null ? d.day : number);
        pin.setAttribute("aria-label", `Day ${d.day}, ${item.time}: ${item.title}`);
        pin.title = item.title;
        pin.onclick = () => select.current(item.id, d.day);
        markers.push(new Marker({ element: pin }).setLngLat(at).addTo(map));
        bounds.extend(at);
        if (day !== null) route.push(at);
      }
    }
    const stop = day === null ? null : plan.days.find((d) => d.day === day)?.stop;
    for (const stay of plan.stays) {
      if (stop != null && stay.stop !== stop) continue;
      const pin = document.createElement("div");
      pin.className = "pin stay";
      pin.textContent = "H";
      pin.title = stay.name;
      markers.push(new Marker({ element: pin }).setLngLat([stay.lon, stay.lat]).addTo(map));
    }
    if (bounds.isEmpty()) for (const s of plan.stops) bounds.extend([s.lon, s.lat]);
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    map.fitBounds(bounds, { padding: 60, maxZoom: 15, duration: still ? 0 : 700 });

    const draw = () => {
      const data = {
        type: "Feature" as const,
        properties: {},
        geometry: { type: "LineString" as const, coordinates: route },
      };
      const source = map.getSource<GeoJSONSource>("route");
      if (source) return void source.setData(data);
      map.addSource("route", { type: "geojson", data });
      map.addLayer({
        id: "route",
        type: "line",
        source: "route",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": dark ? "#7cb8f5" : "#0b5cad", "line-width": 3, "line-dasharray": [1, 2] },
      });
    };
    if (styled.current) draw();
    map.on("style.load", draw);
    return () => {
      map.off("style.load", draw);
      for (const marker of markers) marker.remove();
    };
  }, [map, plan, day, dark]);

  useEffect(() => {
    for (const pin of box.current?.querySelectorAll<HTMLElement>(".pin[data-item]") ?? [])
      pin.toggleAttribute("data-active", pin.dataset.item === active);
  }, [active, map, plan, day]);

  if (failed) return <p className="map-missing">This browser can't draw the map.</p>;
  return (
    <>
      <div ref={box} className="map" role="region" aria-label="Trip map" />
      {loading && <p className="map-loading">Loading map…</p>}
    </>
  );
}
