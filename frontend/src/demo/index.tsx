import { batch, createEffect, createMemo, createSignal, For, onCleanup, Show } from "solid-js";
import { render } from "solid-js/web";
import { ChartCandlestick, Pause, Play, RotateCcw, StepForward } from "lucide-solid";
import PriceChart from "../components/PriceChart";
import type { ReplayAction } from "../services/replaySimulator";
import { entry, replay, syntheticSession } from "./session";
import "./style.css";

const bars = syntheticSession();
const start = 89;
const last = bars.length - 1;
const price = (n: number) => n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (n: number) => (n < 0 ? "−$" : "$") + price(Math.abs(n));
const clock = (iso: string) => iso.slice(11, 16);

function Demo() {
  const [index, setIndex] = createSignal(start);
  const [actions, setActions] = createSignal<ReplayAction[]>([]);
  const [playing, setPlaying] = createSignal(false);
  const [speed, setSpeed] = createSignal(1);
  const [stop, setStop] = createSignal(12);
  const [target, setTarget] = createSignal(24);
  const [vwap, setVwap] = createSignal(true);
  const current = () => bars[index()];
  const done = () => index() === last;
  const session = createMemo(() => replay(bars, index(), actions()));
  const position = () => session().position;
  const evaluation = () => {
    const e = session().propEvaluation;
    if (e.daily_loss_breached || e.drawdown_breached) return "Limit breached";
    return e.passed ? "Passed" : "In progress";
  };
  const time = () => new Date(Number(current().time) * 1000).toISOString().slice(11, 16);
  function advance() {
    if (!done()) setIndex(i => i + 1);
    if (done()) setPlaying(false);
  }
  createEffect(() => {
    if (!playing()) return;
    const timer = window.setInterval(advance, 1000 / speed());
    onCleanup(() => clearInterval(timer));
  });
  function open(long: boolean) {
    if (position() || done()) return;
    setActions(a => [...a, ...entry(index(), long, current().close, stop(), target(), a.length)]);
  }
  function close() {
    setActions(a => [...a, { type: "flatten", id: String(a.length), createdAt: a.length, barIndex: index() }]);
  }
  function reset() {
    batch(() => {
      setPlaying(false);
      setIndex(start);
      setActions([]);
      setSpeed(1);
      setStop(12);
      setTarget(24);
      setVwap(true);
    });
  }
  return <main>
    <header><ChartCandlestick size={25}/>Trading Lab <small>Synthetic demo</small>
      <a href="https://github.com/cflores124568/trading-lab" target="_blank" rel="noopener noreferrer">View source ↗</a>
    </header>
    <section class="heading"><div><h1>Market replay</h1>
      <p>Choose a direction, then press play to see how your trade unfolds.</p></div>
      <button class="control" onClick={reset}><RotateCcw size={15}/> Reset session</button>
    </section>
    <div class="workspace">
      <article>
        <div class="toolbar"><strong>MNQ</strong> <span>1 min</span><b>{price(current().close)}</b>
          <button class="control" aria-pressed={vwap()} onClick={() => setVwap(!vwap())}>VWAP</button></div>
        <PriceChart candles={bars} visibleIndex={index()} followLatest initialVisibleBars={85}
          class="plot" indicatorLegend="hidden" indicators={{ema20:false, volume:true, vwap:vwap()}}
          markers={actions().filter(a => a.type === "lift_ask" || a.type === "hit_bid").map(a => ({
            time: Number(bars[a.barIndex].time), position: a.type === "lift_ask" ? "belowBar" : "aboveBar",
            shape: a.type === "lift_ask" ? "arrowUp" : "arrowDown", color: "#ece6c8", text: "",
          }))}/>
        <progress value={index()+1} max={bars.length} aria-label="Session progress"/>
        <div class="toolbar">
          <button class="control primary" disabled={done()} onClick={() => setPlaying(!playing())}>
            {playing() ? <Pause size={15}/> : <Play size={15}/>}{done() ? "Finished" : playing() ? "Pause" : "Play"}
          </button>
          <button class="control" disabled={done()} onClick={() => {setPlaying(false); advance();}}><StepForward size={15}/> Step</button>
          <select aria-label="Playback speed" value={speed()} onChange={e => setSpeed(+e.currentTarget.value)}>
            <For each={[1,2,5,10]}>{n => <option value={n}>{n}×</option>}</For>
          </select>
          <span>{time()} UTC</span>
        </div>
      </article>
      <aside>
        <label>Session P&amp;L</label>
        <h2 classList={{loss:session().totalPnl < 0}}>{money(session().totalPnl)}</h2>
        <div class="row">Realized<b>{money(session().realizedPnl)}</b></div>
        <div class="row">Open P&amp;L<b>{money(session().unrealizedPnl)}</b></div>
        <hr/>
        <Show when={position()} fallback={<>
          <strong>{done() ? "Session complete" : "Order ticket"}</strong>
          <p>1 MNQ · Distances from last close</p>
          <For each={["Stop", "Target"]}>{(name,i) =>
            <label class="row">{name}
              <select value={i() ? target() : stop()} disabled={done()} onChange={e => (i() ? setTarget : setStop)(+e.currentTarget.value)}>
                <For each={[6,12,18,24,36,48]}>{n => <option value={n}>{n} pts</option>}</For>
              </select>
            </label>}
          </For>
          <div class="orders"><button disabled={done()} onClick={() => open(true)}>Buy long</button>
            <button disabled={done()} onClick={() => open(false)}>Sell short</button></div>
        </>}>{pos => <>
          <strong>{pos().side === "buy" ? "Long" : "Short"} · 1 MNQ</strong>
          <div class="row">Entry<b>{price(pos().entry_price)}</b></div>
          <For each={session().activeOrders}>{o => <div class="row">{o.bracket_role}<b>{price(o.price)}</b></div>}</For>
          <button class="control primary exit" onClick={close}>Close position</button>
        </>}</Show>
        <hr/>
        <div class="row">Practice rules<b>{evaluation()}</b></div>
        <p>$50k account · $500 goal · $500 daily loss limit · $1k trailing drawdown</p>
      </aside>
    </div>
    <article class="history"><strong>Closed trades · {session().trades.length}</strong>
      <Show when={session().trades.length} fallback={<p>Closed trades appear here. Reset or refresh to start over.</p>}>
        <table><thead><tr><th>Side</th><th>Entry</th><th>Exit</th><th>Net P&amp;L</th></tr></thead>
          <tbody><For each={[...session().trades].reverse()}>{t => <tr><td>{t.side === "buy" ? "Long" : "Short"}</td>
            <td>{price(t.entry_price)} <span>{clock(t.entry_time)}</span></td>
            <td>{price(t.exit_price)} <span>{clock(t.exit_time)}</span></td>
            <td classList={{loss:t.pnl<0}}>{money(t.pnl)}</td></tr>}</For></tbody></table>
      </Show>
    </article>
    <footer>Fictional prices · Simulated fills with spread and $1 commission · Browser memory only · Charts by <a href="https://www.tradingview.com/">TradingView</a></footer>
  </main>;
}
render(Demo, document.getElementById("root")!);
