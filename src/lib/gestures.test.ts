import { describe, expect, it } from "vitest";
import { Dwell, HOLD_S, type Act, type Context, type HandState } from "./gestures";

const DT = 1 / 60;
const HUD: Context = { collapsed: false, menu: false };
const hand = (over: Partial<HandState>): HandState => ({ pose: "", steady: 1, busy: false, aiming: false, ...over });

/** Hold one state for a while; returns everything it triggered. */
function hold(dwell: Dwell, seconds: number, state: HandState | null, at = HUD): Act[] {
  const out: Act[] = [];
  for (let t = 0; t < seconds; t += DT) {
    const act = dwell.update(DT, state, at);
    if (act) out.push(act);
  }
  return out;
}
const ready = () => {
  const dwell = new Dwell();
  hold(dwell, 1, hand({}));
  return dwell;
};

describe("held poses", () => {
  it.each<[HandState["pose"], Context, Act[]]>([
    ["palm", HUD, ["menu"]],
    ["fist", HUD, ["hide"]],
    ["fist", { collapsed: false, menu: true }, ["close"]],
    ["palm", { collapsed: true, menu: false }, ["show"]],
    ["fist", { collapsed: true, menu: false }, []],
    ["palm", { collapsed: false, menu: true }, []],
  ])("%s in %o gives %o, once, however long it is held", (pose, at, want) => {
    expect(hold(ready(), 4, hand({ pose }), at)).toEqual(want);
  });

  it("needs the full hold, and starts again if you let go early", () => {
    const dwell = ready();
    expect(hold(dwell, HOLD_S.menu * 0.8, hand({ pose: "palm" }))).toEqual([]);
    expect(dwell.progress).toBeGreaterThan(0.6);
    hold(dwell, 0.3, hand({}));
    expect(dwell.progress).toBe(0);
    expect(hold(dwell, HOLD_S.menu * 0.8, hand({ pose: "palm" }))).toEqual([]);
  });

  it("asks for more frames from the first moment of a hold until it is let go", () => {
    const dwell = ready();
    expect(dwell.pending).toBe(false);
    dwell.update(DT, hand({ pose: "palm" }), HUD);
    expect(dwell.pending).toBe(true);
    hold(dwell, 2, hand({ pose: "palm" }));
    expect(dwell.pending).toBe(true);
    hold(dwell, 0.3, null);
    expect(dwell.pending).toBe(false);
  });

  it("rides out a couple of missed frames", () => {
    const dwell = ready();
    hold(dwell, 0.4, hand({ pose: "palm" }));
    hold(dwell, 0.08, hand({}));
    expect(hold(dwell, 0.3, hand({ pose: "palm" }))).toEqual(["menu"]);
  });

  it("ignores an open hand that is moving or aiming at something", () => {
    expect(hold(ready(), 2, hand({ pose: "palm", steady: 0.2 }))).toEqual([]);
    expect(hold(ready(), 2, hand({ pose: "palm", aiming: true }))).toEqual([]);
  });

  it("does not take letting go of something for a request", () => {
    const dwell = ready();
    hold(dwell, 1, hand({ busy: true }));
    expect(hold(dwell, 0.6, hand({ pose: "palm" }))).toEqual([]);
  });

  it("does not turn the fist that shut the menu into hiding the HUD", () => {
    const dwell = ready();
    expect(hold(dwell, 0.4, hand({ pose: "fist" }), { collapsed: false, menu: true })).toEqual(["close"]);
    expect(hold(dwell, 3, hand({ pose: "fist" }))).toEqual([]);
    hold(dwell, 0.3, hand({}));
    expect(hold(dwell, 1, hand({ pose: "fist" }))).toEqual(["hide"]);
  });
});
