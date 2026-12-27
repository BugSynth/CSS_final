import test from "node:test";
import assert from "node:assert/strict";
import { conflicts, defaults, parse, simulate } from "./src/api.ts";

const pair = { ...defaults, count: 2, quiet: false, budget: 180 };

test("喜恶只影响个人得分，冲突不另扣分", () => {
  const q = parse("成员2不喜欢火锅", parse("成员1喜欢火锅", pair));
  assert.equal(q.cuisine, "不限");
  assert.equal(conflicts(q).length, 1);
  const pot = simulate(q).find(s => s.cuisine === "火锅");
  assert.deepEqual(pot.scores, [100, 0]);
  assert.equal(pot.score, 25);
  assert.equal(pot.group, 0);
});

test("硬限制累积，明确违规优先于待核实", () => {
  const q = parse("成员2不吃火锅", parse("成员2花生过敏", pair));
  const rows = simulate(q);
  assert.ok(rows.every(s => s.group !== 0));
  assert.equal(rows.find(s => s.cuisine === "火锅").group, 2);
  assert.ok(rows.filter(s => s.group === 1).every(s => s.reason.includes("成员 2 花生过敏")));
});

test("期望与上限分开，未知价格不能通过上限", () => {
  const q = parse("期望人均80元，最高100元", pair);
  assert.equal(q.target, 80);
  assert.equal(q.budget, 100);
  const rows = simulate(q);
  assert.equal(rows.find(s => s.cost === null).group, 1);
  assert.equal(rows.find(s => s.cost === 76).score, 100);
  assert.equal(rows.find(s => s.cost === 98).score, 100 * (80 / 98));
  assert.equal(rows.find(s => s.cost === 112).group, 2);
});
