import { createResource, createSignal, Show } from "solid-js";
import { fetchCandles, fetchDbSymbols } from "../services/api";

// A local walkthrough also works on a new installation with no market data.
const practiceCloses = [5000, 4999.75, 5000.5, 5001, 5000.25];

async function loadSample() {
  const symbols = (await fetchDbSymbols()).filter((item) => item.rows > 0);
  const source = symbols.find((item) => item.symbol === "MES") ?? symbols[0];
  if (source) {
    const bars = await fetchCandles({ symbol: source.symbol, interval: "1min", limit: 5, startDate: source.start_date });
    if (bars.length) {
      return {
        source: source.symbol + " · Historical one-minute bars",
        bars: bars.sort((a, b) => a.time - b.time).map((bar) => ({
          close: bar.close, time: new Date(bar.time * 1000).toISOString().replace("T", " ").slice(0, 16) + " UTC",
        })),
      };
    }
  }
  return {
    source: "Practice data · Illustrative one-minute bars",
    bars: practiceCloses.map((close, index) => ({ close, time: "Minute " + (index + 1) })),
  };
}

export default function PaperReplaySample() {
  const [sample, { refetch }] = createResource(loadSample);
  const [cursor, setCursor] = createSignal(0);
  return (
    <section aria-label="Sample replay" class="app-panel px-5 py-5 sm:px-7">
      <h2 class="text-lg font-semibold tracking-tight text-stone-100">Sample replay</h2>
      <p class="mt-1 text-sm leading-6 text-stone-400">Step through the bars. This example flags a close above the previous close.</p>
      <Show when={!sample.error} fallback={<p role="alert" class="mt-4 text-sm">Sample data could not load. <button class="underline" onClick={() => void refetch()}>Try again</button></p>}>
        <Show when={sample()} fallback={<p role="status" class="mt-4 text-sm text-stone-400">Loading sample bars…</p>}>
          {(data) => {
            const bar = () => data().bars[cursor()];
            const decision = () => cursor() === 0 ? "Waiting for a second close" :
              bar().close > data().bars[cursor() - 1].close ? "Higher close observed" : "No higher close";
            return <>
              <p class="mt-5 border-t border-white/10 pt-4 text-xs text-stone-400">{data().source}</p>
              <div aria-live="polite" class="my-4 space-y-1">
                <p class="app-data text-2xl text-stone-100">{bar().close.toLocaleString(undefined, { minimumFractionDigits: 2 })}</p>
                <p class="text-sm text-stone-300">{decision()}</p>
                <p class="app-data text-xs text-stone-400">{bar().time} · Bar {cursor() + 1} of {data().bars.length}</p>
              </div>
              <button class="app-button-secondary" onClick={() => setCursor((i) => (i + 1) % data().bars.length)}>
                {cursor() + 1 === data().bars.length ? "Replay again" : "Next bar"}
              </button>
            </>;
          }}
        </Show>
      </Show>
    </section>
  );
}
